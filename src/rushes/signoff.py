"""Staged sign-off gates (review loop, design point 5): ``cut``, then ``look``, then ``package``.

Each sign-off records the stage keys (``state.json``) of the stages it approves. A later change re-keys the stages it
touches (keys cascade through the files a stage reads), so a sign-off goes stale exactly when one of its own stages'
keys changed; the others stay signed. With ``review.signoff = true`` the runner refuses to start the render (the
final, expensive pass) until all three are signed for the current keys; ``rushes run --no-signoff`` overrides it.
Each sign-off says who signed: a ``person`` or an ``agent``, which may only where ``agent_rights`` lets it.

What a person asked for once (hands-on in the studio, ``--set review.signoff=true``) is kept per take and profile in
``<take>/_rushes/signoff-modes.json``. It holds every later run of an agent session, which cannot take it back; a person's
own run does what it says itself, and ``--no-signoff`` or ``--set review.signoff=false`` takes the request back.

The record is ``<run>/signoff.json`` (``rushes.signoff/1``). Title/description drafts and thumbnails are made after the
master in the stage order (they read qa.json and meta.json), so the package sign-off records their keys as ``drafts``
when they exist and reports a change, but they never hold the render that produces them.

Invariants:
- An agent session never renders past a sign-off a person asked for. Test: tests/test_signoff.py::test_an_agent_never_runs_past_a_sign_off_a_person_asked_for
"""

from __future__ import annotations

import hashlib
import json
import threading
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
DRAFTS: dict[str, tuple[str, ...]] = {"package": ("package", "thumbnails")}  # after the master: recorded, not gating
GATED_STAGE = "render"
FILE = "signoff.json"
HISTORY_MAX = 200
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


def _one(rec: dict | None, group: str, fps: dict) -> dict:
    stages = GROUPS[group]
    missing = [n for n in stages if fps.get(n) is None]
    row: dict[str, Any] = {"group": group, "stages": list(stages), "missing": missing}
    if not rec:
        return {**row, "state": "unsigned", "changed": [], "drafts_changed": [], "at": None, "by": None, "note": "", "sample": ""}
    signed = rec.get("stages") or {}
    changed = [n for n in stages if signed.get(n) != fps.get(n)]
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


def group_status(doc: dict, fps: dict) -> list[dict]:
    """Per group, in order: ``state`` unsigned | signed | stale, the ``changed`` stages, ``missing`` (no fingerprint
    yet), ``drafts_changed`` and ``can_sign`` (members all have fingerprints and every earlier group is signed)."""
    rows, earlier_ok = [], True
    for g in ORDER:
        r = _one((doc.get("signoffs") or {}).get(g), g, fps)
        r["can_sign"] = earlier_ok and not r["missing"]
        earlier_ok = earlier_ok and r["state"] == "signed"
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
) -> dict:
    """Record ``group`` as signed for the current fingerprints (pure: returns the new record). Usage errors: an unknown
    group, an earlier group not signed for the current fingerprints, a member stage that has not run."""
    if group not in GROUPS:
        raise RushesError(
            "usage", f"unknown sign-off {group!r}; sign-offs: {', '.join(ORDER)}", fix="rushes signoff cut|look|package"
        )
    rows = {r["group"]: r for r in group_status(doc, fps)}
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
    if leave:
        rec["leave"] = True  # an agent, with the person's leave to sign for them
    if review_pack:
        rec["review_pack"] = review_pack
    out = {**doc, "signoffs": {**(doc.get("signoffs") or {}), group: rec}}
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


def remember(take: Path, prof: str, asks: bool) -> None:
    """Keep whether a person wants to sign off before the final video of this take and profile."""
    from .cache import atomic_write  # noqa: PLC0415
    from .util import log  # noqa: PLC0415

    with _LOCK:
        modes = _modes(take)
        new = {**(modes or {}), prof: asks}
        if new == modes or modes is None and asks:  # a damaged note holds everything already, and says no less
            return
        try:
            with atomic_write(Path(take) / "_rushes" / MODES_FILE) as tmp:
                tmp.write_text(json.dumps(new, indent=1), encoding="utf-8")
        except OSError as e:  # recordings on a disk nobody can write to: the run itself goes on
            log(f"sign-off: the request could not be kept for later runs ({type(e).__name__})")


def _waits(run: Path, take: Path, prof: str) -> bool:
    """Whether the last run of a person's project asked for the sign-offs, by its style or before requests were kept, and
    nobody took that back for the style it was made in."""
    from .agent_rights import started_by_agent  # noqa: PLC0415
    from .projects import _read_json  # noqa: PLC0415

    state = _read_json(Path(run) / "state.json")
    stages, values = state.get("stages"), state.get("profile_values")
    held = stages.get(GATED_STAGE) if isinstance(stages, dict) else None
    waits = isinstance(held, dict) and held.get("status") == "held" and str(held.get("error") or "").startswith(SAYS)
    if not waits and not (isinstance(values, dict) and values.get("review.signoff") is True):
        return False
    return (_modes(take) or {}).get(str(state.get("profile") or prof)) is not False and not started_by_agent(run)


def asked(take: Path, prof: str, run: Path) -> bool:
    """Whether a person asked for the sign-offs here: of this take and profile, or of what is made in this run folder,
    whatever take and profile a call names with it. A note that cannot be read counts as yes."""
    from .agent_rights import asks_sign_off  # noqa: PLC0415

    run, own = Path(run), _modes(take)
    if own is None or own.get(prof) or asks_sign_off(run):
        return True
    if run.parent.name == "_rushes":  # the folder of a take and a profile of its own
        owner = _modes(run.parent.parent)
        if owner is None or owner.get(run.name):
            return True
    return any(_waits(r, take, prof) for r in (run, Path(take) / "_rushes" / prof))


def settle_request(take: Path, run: Path, prof: Any, *, no_signoff: bool = False) -> None:
    """At the start of a run: keep what a person says about the sign-offs, and give the run of an agent session what a
    person asked for, as if it said so itself (the cut reads the setting, so without it the agent would make another one)."""
    from . import agent_rights, origin  # noqa: PLC0415
    from .util import log  # noqa: PLC0415

    key = "review.signoff"
    if origin.guarded():
        if not prof.get(key) and asked(take, prof.name, run):
            prof.values[key], prof.source[key] = True, MODES_FILE
        if prof.name not in (_modes(take) or {}) and _waits(Path(take) / "_rushes" / prof.name, take, prof.name):
            remember(take, prof.name, True)  # so far only the held render says so
        return
    asks = False if no_signoff else bool(prof.get(key)) if prof.source.get(key) == "--set" else None
    if asks is None or not asks and not asked(take, prof.name, run):
        return
    remember(take, prof.name, asks)
    try:
        for folder in {Path(run)} if asks else {Path(run), Path(take) / "_rushes" / prof.name}:
            agent_rights.note_request(folder, asks)
        if asks:
            agent_rights.hand_over(run)
    except (OSError, RushesError) as e:
        log(f"sign-off: the request could not be kept in the project ({type(e).__name__})")


def keep_request(take: Path, prof: str) -> None:
    """Before a project goes to the trash: a request only its held render tells of holds for a new one too."""
    from . import origin  # noqa: PLC0415

    if origin.guarded() and asked(take, prof, Path(take) / "_rushes" / prof):
        remember(take, prof, True)


def enforced(ctx: Ctx) -> bool:
    from . import agent_rights, origin  # noqa: PLC0415

    if ctx.p("review.signoff", False) or agent_rights.reserved():
        return True
    return origin.guarded() and asked(ctx.take, ctx.profile.name, ctx.outdir)


def counted(ctx: Ctx, doc: dict) -> dict:
    """The record without the signatures that do not count here: where a person asked to sign off, an agent's counts only
    when the person let it sign for them (``rushes mcp --sign-off all``), whenever and through whatever folder it came."""
    from . import agent_rights, origin  # noqa: PLC0415

    key = "review.signoff"
    own = origin.guarded() and ctx.profile.source.get(key) == "--set"  # an agent that asks itself for a hands-on run
    theirs = bool(ctx.p(key, False)) and not own or agent_rights.reserved()
    if not theirs and not asked(ctx.take, ctx.profile.name, ctx.outdir):
        return doc
    good = {g: r for g, r in (doc.get("signoffs") or {}).items() if r.get("by") != origin.AGENT or r.get("leave")}
    return {**doc, "signoffs": good}


def holding(ctx: Ctx) -> list[dict]:
    """The sign-offs that are not signed for the current stage keys (enforcement and ``--no-signoff`` aside)."""
    from .pipeline import load_state  # noqa: PLC0415

    rows = group_status(counted(ctx, load(ctx.outdir)), fingerprints(load_state(ctx)["stages"]))
    return [r for r in rows if r["state"] != "signed"]


def describe(bad: list[dict]) -> str:
    """``look (not signed); package (stale: captions changed)``."""
    return "; ".join(
        r["group"] + (" (not signed)" if r["state"] == "unsigned" else f" (stale: {', '.join(r['changed'])} changed)")
        for r in bad
    )


def gate(ctx: Ctx, *, override: bool = True) -> RushesError | None:
    """Why the render may not start, or None: enforcement off (``review.signoff``), overridden (``--no-signoff``, unless
    ``override=False``), or all three signed for the current stage keys."""
    if not enforced(ctx) or (override and getattr(ctx, "no_signoff", False)):
        return None
    bad = holding(ctx)
    if not bad:
        return None
    first = bad[0]["group"]
    at = where(ctx)
    return RushesError(
        "gate_failed",
        f"{SAYS} and the final render needs cut, look and package signed for the current stage keys: {describe(bad)}",
        stage=GATED_STAGE,
        fix=f"review, then `rushes signoff {first} {at}` (see `rushes signoff status {at}`), or pass --no-signoff",
    )
