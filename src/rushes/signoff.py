"""Staged sign-off gates (review loop, design point 5): ``cut``, then ``look``, then ``package``.

Each sign-off records the stage keys (``state.json``) of the stages it approves. A later change re-keys the stages it
touches (keys cascade through the files a stage reads), so a sign-off goes stale exactly when one of its own stages'
keys changed; the others stay signed. A change in ``edits.json`` that no run has made yet comes first (``waiting``): the
steps it touches run, then the sign-off asks about their result. With ``review.signoff = true`` the runner asks for the cut
as soon as it is made: no step after it starts before the cut is signed, so nobody waits for a cut-out or a blur to say no
to the cut. It starts the render (the final, expensive pass) once all three are signed for the current keys (``before`` is
the one rule for both). ``rushes run --no-signoff`` overrides both.
Each sign-off says who signed: a ``person`` or an ``agent``, which may only where ``agent_rights`` lets it.

What a person asked for once (hands-on in the studio, ``--set review.signoff=true``) is kept per take and profile in
``<take>/_rushes/signoff-modes.json``. It holds every later run of an agent session, which cannot take it back; a person's
own run does what it says itself, and ``--no-signoff`` or ``--set review.signoff=false`` takes the request back. In a
style that asks by itself these two are about that one run, and what was taken back before counts no more.

A sign-off is for the keys it was given for. One that was given for these keys before (``earlier``) counts again when they
come back, by an undone edit or an earlier version.

The record is ``<run>/signoff.json`` (``rushes.signoff/1``). Title/description drafts and thumbnails are made after the
master in the stage order (they read qa.json and meta.json), so the package sign-off records their keys as ``drafts``
when they exist and reports a change, but they never hold the render that produces them.

Invariants:
- The cut is asked for before any step after it works. Test: tests/test_cut_first.py::test_the_cut_is_asked_for_before_the_slow_steps
- A run that waits for its person is recorded as waiting, not as failed. Test: tests/test_cut_first.py::test_a_run_that_waits_is_recorded_as_waiting
- An agent session never renders past a sign-off a person asked for. Test: tests/test_signoff.py::test_an_agent_never_runs_past_a_sign_off_a_person_asked_for
- No earlier ``--no-signoff`` leads an agent past a style that asks. Test: tests/test_signoff.py::test_an_old_hands_off_opens_no_style_that_asks
"""

from __future__ import annotations

import hashlib
import importlib
import json
import threading
from collections.abc import Collection
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__
from .artifacts import read_artifact, schema_id, write_artifact
from .contract import RushesError

if TYPE_CHECKING:
    from .pipeline import Ctx

ORDER: tuple[str, ...] = ("cut", "look", "package")
GROUPS: dict[str, tuple[str, ...]] = {
    # everything up to and including the EDL and its chapters (plan, cut); scan rewrites edl.json (redactions)
    "cut": ("ingest", "analyze", "transcribe", "retakes", "plan", "cut", "scan"),
    # look and sound: grade/picture plan, the mix (audio; its key holds the qa loudness thresholds it checks), matte,
    # skin, bokeh, camera overlay
    "look": ("picture", "audio", "matte", "skin", "bokeh", "camoverlay"),
    # what is packaged before the master: graphics, the chapter strip and captions
    "package": ("graphics", "chapterstrip", "scenes", "spokentype", "captions"),
}
# What else makes the video. It is noted with the last sign-off (``beside``) and holds only an agent session, which has to
# make exactly what was signed: the other steps, the sound effects, the settings and the blurred areas (``agent_rights.steps``).
BESIDE: tuple[str, ...] = ("broll", "cards", "layout", "moves", "effects", "settings", "vertical cuts", "redactions")
DRAFTS: dict[str, tuple[str, ...]] = {"package": ("package", "thumbnails")}  # after the master: recorded, not gating
GATED_STAGE = "render"
VIDEOS = ("render", "shorts")  # what an agent session makes only when it is signed; a person's sign-off holds the first
FILE = "signoff.json"
HISTORY_MAX = 200
EARLIER_MAX = 60
MODES_FILE = "signoff-modes.json"  # <take>/_rushes: per profile whether a person asked for the sign-offs
SAYS = "review.signoff is on"  # how the reason of a held render starts
_LOCK = threading.Lock()


def path(outdir: Path) -> Path:
    return Path(outdir) / FILE


def load(outdir: Path) -> dict:
    """The run's sign-off record, or an empty one."""
    p = path(outdir)
    if not p.exists():
        return {"signoffs": {}, "history": []}
    doc = read_artifact(p, "signoff")  # a user file: bad JSON, a wrong schema id or shape is a usage error
    if not isinstance(doc, dict) or doc.get("schema") != schema_id("signoff"):
        # read_artifact passes a file without "schema" through as it is (old cache files); a sign-off record must have it
        raise RushesError(
            "usage",
            f"{p.name}: not a rushes.signoff record (no schema, or not a JSON object)",
            fix=f"delete {p} to clear every sign-off, then sign again",
            file=p.name,
        )
    doc.setdefault("signoffs", {})
    doc.setdefault("history", [])
    return doc


def save(outdir: Path, doc: dict) -> None:
    write_artifact(path(outdir), "signoff", doc)


def fingerprints(stages: dict) -> dict[str, str | None]:
    """Fingerprint of every grouped and draft stage from a ``state.json`` ``stages`` map: the recorded key of a done
    stage, ``"skipped"`` for a skipped one, None for anything else (never run, failed, running)."""
    out: dict[str, str | None] = {}
    for g in ORDER:
        for n in (*GROUPS[g], *DRAFTS.get(g, ())):
            s = stages.get(n) or {}
            if s.get("status") == "done" and s.get("key"):
                out[n] = str(s["key"])
            elif s.get("status") == "skipped":
                out[n] = "skipped"
            else:
                out[n] = None
    return out


def waiting(ctx: Ctx) -> set[str]:
    """The grouped stages that the next run makes again, though they are finished: ``edits.json`` changed since they ran, or
    a step they are made from has another result (a run that stopped at a new cut made nothing after it). That is the ones
    that read the change, and every one after them. A change that changes nothing (a default repeated, a value set back) is
    not one; and a run that reuses a result records the edits and the files it answers (``pipeline._edits_seen``), so one
    build always ends the waiting. A stage finished by an older Rushes says nothing about its edits: not known, so it is
    not among them."""
    skip = set(ctx.p("stages.skip") or [])
    return (to_make_again(ctx) & {n for g in ORDER for n in GROUPS[g]}) - skip


def to_make_again(ctx: Ctx) -> set[str]:
    """Every finished stage the next run makes again for what changed since it ran (``waiting``), and what comes after it."""
    # by name, not by statement: what this imports counts as code of every stage
    edit_log = importlib.import_module(".edit_log", __package__)
    from .pipeline import STAGE_NAMES, load_stages, load_state, own_values, reads_others, stage_graph, still_asks  # noqa: PLC0415

    coming = None  # an edit made while another project of the take builds: edits.json has it when that is done
    try:
        if not edit_log.settle(ctx.take):
            coming = edit_log.document(edit_log.snapshot(ctx.take))
        elif own_values(ctx, now := ctx.edits()) != ctx.own:  # it was done since ``ctx`` read the file
            coming = now
    except (OSError, RushesError):  # a history that cannot be read: edits.json is used as it is (Ctx says so)
        pass
    stages, records, skip = load_stages(), load_state(ctx)["stages"], set(ctx.p("stages.skip") or [])
    direct = {
        n
        for n, r in records.items()
        if n in stages
        and n not in skip
        and r.get("status") == "done"
        and (still_asks(ctx, stages[n], r, coming) or reads_others(ctx, stages[n], r))
    }
    if not direct:
        return set()
    graph, again = stage_graph(ctx.profile, stages), set(direct)
    for n in STAGE_NAMES:  # in this order every stage comes after what it uses
        if graph[n] & again:
            again.add(n)
    return again


def _differs(rec: dict, group: str, fps: dict, strict: bool = False) -> list[str]:
    signed, beside = rec.get("stages") or {}, rec.get("beside") or {}
    more = [n for n in BESIDE if beside.get(n) != fps.get(n)] if strict and group == ORDER[-1] else []
    if "vertical cuts" in more and "vertical cuts" not in fps:
        more.remove("vertical cuts")  # this is about the final video
    if "effects" in more and beside and "effects" not in beside and fps.get("effects made with") == beside.get("settings"):
        more.remove("effects")  # signed before that step ran, which was then made with the signed settings
    return [*(n for n in GROUPS[group] if signed.get(n) != fps.get(n)), *more]


def _one(doc: dict, group: str, fps: dict, waits: Collection[str]) -> dict:
    """The sign-off that is for these keys, else the newest one with what changed since."""
    stages, rec, strict = GROUPS[group], (doc.get("signoffs") or {}).get(group), bool(doc.get("strict"))
    if not rec or _differs(rec, group, fps, strict):
        before = [r for r in doc.get("earlier") or [] if r.get("group") == group]
        rec = next((r for r in reversed(before) if not _differs(r, group, fps, strict)), rec)
    missing = [n for n in stages if fps.get(n) is None]
    row: dict[str, Any] = {
        "group": group,
        "stages": list(stages),
        "missing": missing,
        "waiting": [n for n in stages if n in waits],
    }
    if not rec:
        return {**row, "state": "unsigned", "changed": [], "drafts_changed": [], "at": None, "by": None, "note": "", "sample": ""}
    changed = _differs(rec, group, fps, strict)
    drafts = rec.get("drafts") or {}
    drafts_changed = [n for n in DRAFTS.get(group, ()) if n in drafts and drafts[n] != fps.get(n)]
    return {
        **row,
        "state": "stale" if changed else "signed",
        "changed": changed,
        "drafts_changed": drafts_changed,
        "at": rec.get("at"),
        "by": rec.get("by"),
        "note": rec.get("note", ""),
        "sample": rec.get("sample", ""),
    }


def group_status(doc: dict, fps: dict, waits: Collection[str] = ()) -> list[dict]:
    """Per group, in order: ``state`` unsigned | signed | stale, the ``changed`` stages, ``missing`` (no fingerprint
    yet), ``waiting`` (made again by the next run, of ``waits``), ``drafts_changed`` and ``can_sign`` (members all have
    fingerprints, nothing waits here or in an earlier group, and every earlier group is signed)."""
    rows, earlier_ok = [], True
    for g in ORDER:
        r = _one(doc, g, fps, waits)
        r["can_sign"] = earlier_ok and not r["missing"] and not r["waiting"]
        earlier_ok = earlier_ok and r["state"] == "signed" and not r["waiting"]
        rows.append(r)
    return rows


def sign(
    doc: dict,
    group: str,
    fps: dict,
    *,
    at: str,
    note: str = "",
    sample: str = "",
    review_pack: str | None = None,
    run_args: str = "<take>",
    by: str = "person",
    leave: bool = False,
    record: dict | None = None,
    waits: Collection[str] = (),
) -> dict:
    """Record ``group`` as signed for the current fingerprints (pure: returns the new record). Usage errors: an unknown
    group, an earlier group not signed for the current fingerprints, a member stage that has not run, and a stage up to
    this group that a change makes again (``waits``). ``record``: the whole record, where ``doc`` is only what counts of it."""
    if group not in GROUPS:
        raise RushesError(
            "usage", f"unknown sign-off {group!r}; sign-offs: {', '.join(ORDER)}", fix="rushes signoff cut|look|package"
        )
    rows = {r["group"]: r for r in group_status(doc, fps, waits)}
    if again := [n for g in ORDER[: ORDER.index(group) + 1] for n in rows[g]["waiting"]]:
        raise RushesError(
            "usage",
            f"your changes are not in the edit yet: {', '.join(again)} will be made again, so {group} cannot be signed yet",
            fix=f"rushes run {run_args} --to {again[-1]}, review it, then sign",
        )
    for g in ORDER[: ORDER.index(group)]:
        if rows[g]["state"] != "signed":
            why = "not signed" if rows[g]["state"] == "unsigned" else f"stale ({', '.join(rows[g]['changed'])} changed)"
            raise RushesError(
                "usage",
                f"sign-offs go in order {' -> '.join(ORDER)}: {g} is {why}, so {group} cannot be signed yet",
                fix=f"review and sign {g} first: rushes signoff {g} {run_args}",
            )
    r = rows[group]
    if r["missing"]:
        last = GROUPS[group][-1]
        raise RushesError(
            "usage",
            f"{group} covers stages that have not finished: {', '.join(r['missing'])}",
            fix=f"rushes run {run_args} --to {last}, review it, then sign",
        )
    rec: dict[str, Any] = {
        "at": at,
        "by": by,
        "stages": {n: fps[n] for n in GROUPS[group]},
        "drafts": {n: fps[n] for n in DRAFTS.get(group, ()) if fps.get(n) is not None},
        "note": note,
        "sample": sample,
        "rushes": __version__,
    }
    if group == ORDER[-1] and (beside := {n: fps[n] for n in BESIDE if fps.get(n)}):
        rec["beside"] = beside
    if leave:
        rec["leave"] = True  # an agent, with the person's leave to sign for them
    if review_pack:
        rec["review_pack"] = review_pack
    doc = doc if record is None else record  # what does not count for this session is not taken away
    old = (doc.get("signoffs") or {}).get(group)
    same = lambda a, b: all(a.get(k) == b.get(k) for k in ("group", "stages", "beside"))  # noqa: E731
    out = {**doc, "signoffs": {**(doc.get("signoffs") or {}), group: rec}}
    out.pop("strict", None)
    if old and not same({**old, "group": group}, {**rec, "group": group}):  # it stays good for the video it was given for
        kept = [r for r in doc.get("earlier") or [] if not any(same(r, {**s, "group": group}) for s in (old, rec))]
        out["earlier"] = [*kept, {**old, "group": group}][-EARLIER_MAX:]
    out["history"] = [*(doc.get("history") or []), {"at": at, "group": group, "action": "sign", "by": by}][-HISTORY_MAX:]
    return out


def review_pack_hash(outdir: Path) -> str | None:
    """``sha256:<hex>`` of R2's review pack (``work/draft/review.json``) when the run has one, else None."""
    p = Path(outdir) / "work" / "draft" / "review.json"
    return "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def where(ctx: Ctx) -> str:
    """``<take> --profile <name> [--out <run>]``: the arguments that name this run in a fix line."""
    w = f"{ctx.take} --profile {ctx.profile.name}"
    default = Path(ctx.take) / "_rushes" / ctx.profile.name
    return w if Path(ctx.outdir).resolve() == default.resolve() else f"{w} --out {ctx.outdir}"


def _modes(take: Path) -> dict[str, bool] | None:
    """What was asked for, per profile. None: the file is there and cannot be read."""
    path = Path(take) / "_rushes" / MODES_FILE
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return {k: v for k, v in got.items() if isinstance(v, bool)} if isinstance(got, dict) else None


def remember(take: Path, prof: str, asks: bool | None) -> None:
    """Keep whether a person wants to sign off before the final video of this take and profile (None: nothing was said)."""
    from .cache import atomic_write  # noqa: PLC0415
    from .util import log  # noqa: PLC0415

    with _LOCK:
        modes = _modes(take)
        new = {k: v for k, v in (modes or {}).items() if k != prof} | ({} if asks is None else {prof: asks})
        if new == modes or modes is None and asks is not False:  # a damaged note holds everything already, and says no less
            return
        try:
            with atomic_write(Path(take) / "_rushes" / MODES_FILE) as tmp:
                tmp.write_text(json.dumps(new, indent=1), encoding="utf-8")
        except OSError as e:  # recordings on a disk nobody can write to: the run itself goes on
            log(f"sign-off: the request could not be kept for later runs ({type(e).__name__})")


def held_for_sign_off(stage: str, record: Any) -> bool:
    """Whether the record of a step says that it waits for a sign-off. One of an older Rushes says it only in words: there
    a video waited for the sign-offs, or for the storyboard like any other step."""
    if not isinstance(record, dict) or record.get("status") != "held":
        return False
    if (asks := record.get("waits_for")) is not None:
        return asks in ORDER
    return stage in VIDEOS and str(record.get("error") or SAYS).startswith(SAYS)


def _waits(run: Path, take: Path, prof: str) -> bool:
    """Whether the last run of a person's project asked for the sign-offs, by its style or before requests were kept, and
    nobody took that back for the style it was made in."""
    from .agent_rights import asked_itself, recorded, started_by_agent  # noqa: PLC0415

    state = recorded(run, "state.json")
    stages, values = state.get("stages"), state.get("profile_values")
    rows = stages.items() if isinstance(stages, dict) else ()
    waits = any(n != "shorts" and held_for_sign_off(n, r) for n, r in rows)
    if not waits and not (isinstance(values, dict) and values.get("review.signoff") is True):
        return False
    taken_back = (_modes(take) or {}).get(str(state.get("profile") or prof)) is False
    return not taken_back and not started_by_agent(run) and not asked_itself(run)


def asked(take: Path, prof: str, run: Path) -> bool:
    """Whether a person asked for the sign-offs here: of this take and profile, or of what is made in this run folder or
    in the one around it, whatever take and profile a call names with it. A note that cannot be read counts as yes."""
    from . import agent_rights  # noqa: PLC0415

    run, own = Path(run), _modes(take)
    if own is None or own.get(prof):
        return True
    for folder, style in agent_rights.run_folders(run):
        if agent_rights.asks_sign_off(folder):
            return True
        if style:  # the folder of a take and a profile of its own
            owner = _modes(folder.parents[1 if folder.name == style else 2])
            if owner is None or owner.get(style) or agent_rights.style_asks(style):
                return True
        made_in = agent_rights.recorded(folder, "state.json").get("profile")
        if made_in != style and isinstance(made_in, str) and agent_rights.style_asks(made_in) or _waits(folder, take, prof):
            return True
    return _waits(Path(take) / "_rushes" / prof, take, prof)


def _note(write: Any, folder: Path, *said: bool) -> None:
    from .util import log  # noqa: PLC0415

    try:
        write(folder, *said)
    except (OSError, RushesError) as e:
        log(f"sign-off: the request could not be kept in the project ({type(e).__name__})")


def settle_request(take: Path, run: Path, prof: Any, *, no_signoff: bool = False) -> None:
    """At the start of a run: keep what a person says about the sign-offs, and give the run of an agent session what a
    person asked for, as if it said so itself (the cut reads the setting, so without it the agent would make another one)."""
    from . import agent_rights  # noqa: PLC0415

    key = "review.signoff"
    if agent_rights.origin.guarded():
        theirs = asked(take, prof.name, run)
        if not prof.get(key) and theirs:
            prof.values[key], prof.source[key] = True, MODES_FILE
        elif prof.get(key) and prof.source.get(key) == "--set" and not theirs:
            _note(agent_rights.note_own_request, run, True)
        if prof.name not in (_modes(take) or {}) and _waits(Path(take) / "_rushes" / prof.name, take, prof.name):
            remember(take, prof.name, True)  # so far only the held render says so
        return
    if prof.get(key) and agent_rights.asked_itself(run):
        _note(agent_rights.note_own_request, run, False)  # now a person's run waits for them
    said = prof.source.get(key) == "--set"
    asks = False if no_signoff else bool(prof.get(key)) if said else None
    home = Path(take) / "_rushes" / prof.name
    if prof.get(key) and not said:  # the style asks, each time anew: hands-off is about this run only
        if no_signoff or (_modes(take) or {}).get(prof.name) is False:
            remember(take, prof.name, None)
        if no_signoff:
            for folder in {Path(run), home}:
                _note(agent_rights.note_request, folder, False)
        return
    if asks is None or not asks and not asked(take, prof.name, run):
        return
    remember(take, prof.name, asks)
    for folder in {Path(run)} if asks else {Path(run), home}:
        _note(agent_rights.note_request, folder, asks)
    if asks:
        _note(agent_rights.hand_over, run)


def keep_request(take: Path, prof: str) -> None:
    """Before a project goes to the trash: a request only its held render tells of holds for a new one too."""
    from . import agent_rights  # noqa: PLC0415

    if agent_rights.origin.guarded() and asked(take, prof, Path(take) / "_rushes" / prof):
        remember(take, prof, True)


def enforced(ctx: Ctx, stage: str = GATED_STAGE) -> bool:
    """Whether ``stage`` waits for the sign-offs. The vertical cuts wait only in an agent session, where they are the
    person's: beside a signed video it puts no other one."""
    from . import agent_rights  # noqa: PLC0415

    if stage != GATED_STAGE:
        guarded = agent_rights.origin.guarded()
        return stage in VIDEOS and guarded and agent_rights.videos_wait(ctx.take, ctx.profile, ctx.outdir)

    if ctx.p("review.signoff", False) or agent_rights.reserved():
        return True
    return agent_rights.origin.guarded() and asked(ctx.take, ctx.profile.name, ctx.outdir)


def count(doc: dict, *, agents: bool) -> dict:
    """The record without the signatures that do not count. ``agents``: an agent may sign here. Where it may not, only what
    it signed with the person's leave (``rushes mcp --sign-off all``) counts."""
    from . import agent_rights  # noqa: PLC0415

    if agents:
        return doc
    leave = not agent_rights.reserved()  # a session that keeps every sign-off for the person knows no leave
    good = lambda r: r.get("by") != agent_rights.origin.AGENT or leave and bool(r.get("leave"))  # noqa: E731
    out = {**doc, "signoffs": {g: r for g, r in (doc.get("signoffs") or {}).items() if good(r)}}
    out["earlier"] = [r for r in doc.get("earlier") or [] if good(r)]
    return out | ({"strict": True} if agent_rights.origin.guarded() else {})  # it makes exactly what was signed (``BESIDE``)


def counted(ctx: Ctx, doc: dict) -> dict:
    """The record without the signatures that do not count here: an agent's counts where an agent may give one
    (``agent_rights.agents``), whenever and through whatever folder it came."""
    from . import agent_rights  # noqa: PLC0415

    return count(doc, agents=agent_rights.agents(ctx.outdir, ctx.take, ctx.profile))


def waits_now(ctx: Ctx) -> set[str]:
    """``waiting``, but for an earlier version somebody went back to: it is there with the edits it was made with."""
    from . import agent_rights  # noqa: PLC0415

    return waiting(ctx) if agent_rights.put_back_steps(ctx.outdir) is None else set()


def standing(ctx: Ctx, doc: dict | None = None, *, known: bool = True) -> tuple[dict, list[dict]]:
    """``(keys, rows)`` of what there is to sign now: the edit as the last run made it, or after somebody went back to an
    earlier version the steps of that one. What was signed for another version is never shown beside it.
    ``known``: the style is there, so that changes that wait for a run can be told."""
    from . import agent_rights  # noqa: PLC0415

    back = agent_rights.put_back_steps(ctx.outdir)
    doc = counted(ctx, load(ctx.outdir)) if doc is None else doc
    if back is None:
        written = agent_rights.recorded(ctx.outdir, "state.json").get("made_with")
        fps = agent_rights.steps(ctx.outdir, ctx.take, None if written else ctx.profile.values)
        return fps, group_status(doc, {n: k for n, k in fps.items() if n != "vertical cuts"}, waiting(ctx) if known else ())
    fps = {**fingerprints({}), **back}
    return fps, group_status(doc if back else {}, fps)


def before(ctx: Ctx, stage: str) -> tuple[str, ...]:
    """The sign-offs ``stage`` waits for, whoever runs it: all of them for the final video (for an agent also for the
    vertical cuts, ``enforced``), the cut for every other step after it. An agent whose person keeps every sign-off, and
    asked for no question on the way (``agent_rights.reserved``), works up to the final video."""
    from .pipeline import REGISTRY, load_stages, stage_enabled  # noqa: PLC0415

    if stage in GROUPS["cut"]:
        return ()
    if stage in VIDEOS and enforced(ctx, stage):
        st = REGISTRY.get(stage) or load_stages().get(stage)
        if st is None or stage_enabled(ctx, st):  # vertical cuts that are switched off are no video
            return ORDER
    return ("cut",) if asks_for_the_cut(ctx) else ()


def overridden(ctx: Ctx) -> bool:
    """Whether this run goes past the sign-offs (``--no-signoff``). An agent session cannot take back with it what is the
    person's to sign."""
    return bool(getattr(ctx, "no_signoff", False)) and _may_override(ctx)


def _may_override(ctx: Ctx) -> bool:
    from . import agent_rights  # noqa: PLC0415

    return not (agent_rights.origin.guarded() and agent_rights.videos_wait(ctx.take, ctx.profile, ctx.outdir))


def asks_for_the_cut(ctx: Ctx) -> bool:
    """Whether a run stops right after the cut: the run or its style says so, or a person asked for the sign-offs here."""
    from .agent_rights import origin  # noqa: PLC0415

    return bool(ctx.p("review.signoff", False)) or origin.guarded() and asked(ctx.take, ctx.profile.name, ctx.outdir)


def holding(ctx: Ctx, stage: str = GATED_STAGE, groups: Collection[str] = ORDER) -> list[dict]:
    """The sign-offs that are not signed for the current stage keys (enforcement and ``--no-signoff`` aside)."""
    from . import agent_rights  # noqa: PLC0415

    now = agent_rights.steps(ctx.outdir, ctx.take, ctx.profile.values)
    if stage == GATED_STAGE:
        now.pop("vertical cuts", None)
    rows = group_status(counted(ctx, load(ctx.outdir)), now)
    return [r for r in rows if r["state"] != "signed" and r["group"] in groups]


def describe(bad: list[dict]) -> str:
    """``look (not signed); package (stale: captions changed)``."""
    return "; ".join(
        r["group"] + (" (not signed)" if r["state"] == "unsigned" else f" (stale: {', '.join(r['changed'])} changed)")
        for r in bad
    )


def gate(ctx: Ctx, stage: str = GATED_STAGE, *, override: bool = True) -> RushesError | None:
    """Why ``stage`` may not start, or None: enforcement off (``review.signoff``), overridden (``--no-signoff``, unless
    ``override=False``), or everything it waits for signed for the current stage keys."""
    if not (groups := before(ctx, stage)) or (override and overridden(ctx)):
        return None
    bad = holding(ctx, stage, groups)
    if not bad:
        return None
    first = bad[0]["group"]
    at, flag = where(ctx), ", or pass --no-signoff" if _may_override(ctx) else ""
    if groups != ORDER:
        return RushesError(
            "gate_failed",
            f"The cut is ready, and the steps after it wait for its sign-off: {describe(bad)}.",
            stage=stage,
            fix=f"look at the cut in the studio, or `rushes draft {at}`, then `rushes signoff cut {at}`{flag}",
        )
    return RushesError(
        "gate_failed",
        f"{SAYS} and the final render needs cut, look and package signed for the current stage keys: {describe(bad)}",
        stage=stage,
        fix=f"review, then `rushes signoff {first} {at}` (see `rushes signoff status {at}`){flag}",
    )
