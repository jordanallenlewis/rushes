"""Staged sign-off gates (review loop, design point 5): ``cut``, then ``look``, then ``package``.

Each sign-off records the stage keys (``state.json``) of the stages it approves. A later change re-keys the stages it
touches (keys cascade through the files a stage reads), so a sign-off goes stale exactly when one of its own stages'
keys changed; the others stay signed. A change in ``edits.json`` that no run has
made yet comes first (``waiting``): the steps it touches run, then the sign-off asks about their result. With ``review.signoff = true`` the runner asks for the cut as soon as it is made:
no step after it starts before the cut is signed, so nobody waits for a cut-out or a blur to say no to the cut. It
starts the render (the final, expensive pass) once all three are signed for the current keys. ``rushes run
--no-signoff`` overrides both.
Each sign-off says who signed: a ``person`` or an ``agent``, which may only where ``agent_rights`` lets it.

Invariants:
- The cut is asked for before any step after it works. Test: tests/test_cut_first.py::test_the_cut_is_asked_for_before_the_slow_steps
- A run that waits for its person is recorded as waiting, not as failed. Test: tests/test_cut_first.py::test_a_run_that_waits_is_recorded_as_waiting

The record is ``<run>/signoff.json`` (``rushes.signoff/1``). Title/description drafts and thumbnails are made after the
master in the stage order (they read qa.json and meta.json), so the package sign-off records their keys as ``drafts``
when they exist and reports a change, but they never hold the render that produces them.
"""

from __future__ import annotations

import hashlib
import importlib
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
DRAFTS: dict[str, tuple[str, ...]] = {"package": ("package", "thumbnails")}  # after the master: recorded, not gating
GATED_STAGE = "render"
FILE = "signoff.json"
HISTORY_MAX = 200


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
    """The grouped stages that the next run makes again because ``edits.json`` changed since they ran: the ones that read
    the change, and every one after them. A change that changes nothing (a default repeated, a value set back) is not
    one; and a run that reuses a result records the edits it answers (``pipeline._edits_seen``), so one build always ends
    the waiting. A stage finished by an older Rushes says nothing about its edits: not known, so it is not among them."""
    # by name, not by statement: what this imports counts as code of every stage
    edit_log = importlib.import_module(".edit_log", __package__)
    from .pipeline import STAGE_NAMES, load_stages, load_state, own_values, stage_graph, still_asks  # noqa: PLC0415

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
        if n in stages and n not in skip and r.get("status") == "done" and still_asks(ctx, stages[n], r, coming)
    }
    if not direct:
        return set()
    graph, again = stage_graph(ctx.profile, stages), set(direct)
    for n in STAGE_NAMES:  # in this order every stage comes after what it uses
        if graph[n] & again:
            again.add(n)
    return (again & {n for g in ORDER for n in GROUPS[g]}) - skip


def _one(rec: dict | None, group: str, fps: dict, waits: Collection[str]) -> dict:
    stages = GROUPS[group]
    missing = [n for n in stages if fps.get(n) is None]
    row: dict[str, Any] = {
        "group": group,
        "stages": list(stages),
        "missing": missing,
        "waiting": [n for n in stages if n in waits],
    }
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


def group_status(doc: dict, fps: dict, waits: Collection[str] = ()) -> list[dict]:
    """Per group, in order: ``state`` unsigned | signed | stale, the ``changed`` stages, ``missing`` (no fingerprint
    yet), ``waiting`` (made again by the next run, of ``waits``), ``drafts_changed`` and ``can_sign`` (members all have
    fingerprints, nothing waits here or in an earlier group, and every earlier group is signed)."""
    rows, earlier_ok = [], True
    for g in ORDER:
        r = _one((doc.get("signoffs") or {}).get(g), g, fps, waits)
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
    waits: Collection[str] = (),
) -> dict:
    """Record ``group`` as signed for the current fingerprints (pure: returns the new record). Usage errors: an unknown
    group, an earlier group not signed for the current fingerprints, a member stage that has not run, and a stage up to
    this group that a change makes again (``waits``)."""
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


def enforced(ctx: Ctx) -> bool:
    from .agent_rights import reserved  # noqa: PLC0415

    return bool(ctx.p("review.signoff", False)) or reserved()


def before(ctx: Ctx, stage: str) -> tuple[str, ...]:
    """The sign-offs ``stage`` waits for: all of them for the render, the cut for every other step after it. An agent
    whose person signs at the end (``agent_rights``) works up to the render."""
    if not enforced(ctx) or stage in GROUPS["cut"]:
        return ()
    return ORDER if stage == GATED_STAGE else ("cut",) if ctx.p("review.signoff", False) else ()


def holding(ctx: Ctx, groups: tuple[str, ...] = ORDER) -> list[dict]:
    """The sign-offs that are not signed for the current stage keys (enforcement and ``--no-signoff`` aside)."""
    from .pipeline import load_state  # noqa: PLC0415

    rows = group_status(load(ctx.outdir), fingerprints(load_state(ctx)["stages"]))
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
    if not (groups := before(ctx, stage)) or (override and getattr(ctx, "no_signoff", False)):
        return None
    bad = holding(ctx, groups)
    if not bad:
        return None
    first = bad[0]["group"]
    at = where(ctx)
    if stage != GATED_STAGE:
        return RushesError(
            "gate_failed",
            f"The cut is ready, and the steps after it wait for its sign-off: {describe(bad)}.",
            stage=stage,
            fix=f"look at the cut in the studio, or `rushes draft {at}`, then `rushes signoff cut {at}`, or pass --no-signoff",
        )
    return RushesError(
        "gate_failed",
        f"review.signoff is on and the final render needs cut, look and package signed for the current stage keys: "
        f"{describe(bad)}",
        stage=GATED_STAGE,
        fix=f"review, then `rushes signoff {first} {at}` (see `rushes signoff status {at}`), or pass --no-signoff",
    )
