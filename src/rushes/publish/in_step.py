"""Whether the title, the description, the chapters and the thumbnails belong to the finished video (#1117).

A run may end at the check (``--to qa``) or make some steps only (``--only``). The video is then new and what is written
about it is not. Nothing extra is recorded for this: ``state.json`` has, for every finished step, the ``inputs`` it was
made from, and here those of the text and the thumbnails are held against those of the video.

Invariants:
- Text and thumbnails that belong to the video are never refused: not after the video alone was made again, not while an edit waits that no run has made. Test: tests/test_publish_in_step.py::test_still_right_when_only_the_video_was_made_again
- The command in the answer always ends the refusal. Test: tests/test_publish_in_step.py::test_the_command_ends_the_refusal
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .. import kept, pipeline
from ..contract import RushesError
from ..util import jload

if TYPE_CHECKING:
    from ..pipeline import Ctx

PARTS = {"package": ["the title", "the description", "the chapters"], "thumbnails": ["the thumbnails"]}
OTHER = "are from a different edit than the finished video"
SAME_S = 0.25  # the length of the file and the length of the edit differ by less than this


def outdated(ctx: Ctx, command: str) -> dict | None:
    """None when they belong to the finished video, else ``why`` (one plain sentence) and ``fix`` (the one command that
    brings them up to date, made from ``command``, the ``rushes run`` of this project). Only for a video that passed its
    check (``gate.check_publishable``)."""
    out = ctx.outdir / "out"
    if not (out / "meta.json").is_file():
        return None  # nothing is written about the video yet: publish says that itself
    state = pipeline.load_state(ctx)
    records = state["stages"]
    text, film = _runtime(out / "meta.json"), _runtime(out / "master.json")
    same = text is None or film is None or abs(text - film) <= SAME_S
    if _put_back(ctx, state, "out/master.mp4"):  # the records are those of another video
        if same:
            return None
        force = " --force" if kept.finished(ctx, pipeline.load_stages()["cut"]) else ""  # the runner looks at no video
        return {"why": f"{_listed(PARTS['package'])} {OTHER}", "fix": command + force}
    # what the video was made from, and what was there when it was checked
    video = {**_inputs(records.get("qa")), **_inputs(records.get("render"))}
    names = [n for n in PARTS if n == "package" or (out / "thumbnail_1.jpg").is_file()]  # the one that is uploaded
    faults = {n: why for n in names if (why := _fault(ctx, state, n, video))}
    if back := not same and _put_back(ctx, state, "out/meta.json"):  # with an earlier version of this same video
        faults = {"package": OTHER, **faults}
    if not faults:
        return None
    parts: dict[str, list[str]] = {}
    for n, why in faults.items():
        parts.setdefault(why, []).extend(PARTS[n])
    said = ", and ".join(f"{_listed(what)} {why}" for why, what in parts.items())
    if any(_moved_on(ctx, state, n, video) for n in faults):  # the project is at a later edit than the video by now
        return {"why": said, "fix": command}
    fix = f"{command} --only {' '.join(PARTS)}"
    if back or any(not _inputs(records.get(n)) for n in faults):  # the runner itself would find nothing to do
        fix += " --force"
    if off := [n for n in faults if n in (ctx.p("stages.skip") or [])]:
        fix = f"take {' and '.join(off)} out of stages.skip, then {fix}"
    return {"why": said, "fix": fix}


def before_publishing(ctx: Ctx, command: str) -> dict | None:
    """``outdated`` for what only shows a project; None as well while there is no video to publish."""
    from .gate import check_publishable  # noqa: PLC0415

    try:
        check_publishable(ctx.outdir)
        return outdated(ctx, command)
    except (OSError, ValueError, RushesError):
        return None


def _listed(what: list[str]) -> str:
    return " and ".join(x for x in (", ".join(what[:-1]), what[-1]) if x)


def _inputs(record: dict | None) -> dict[str, str]:
    got = (record or {}).get("inputs")
    return got if isinstance(got, dict) else {}


def _now(ctx: Ctx, state: dict, rel: str, name: str) -> str | None:
    p = ctx.outdir / rel
    return pipeline.run_file_fp(ctx.outdir, state.get("files") or {}, p, name) if p.is_file() else None


def _moved_on(ctx: Ctx, state: dict, name: str, video: dict[str, str]) -> bool:
    """Whether a file the step reads was made again since the video was."""
    rels = {"work/edl.json", *_inputs(state["stages"].get(name))} & video.keys()
    return any(_now(ctx, state, rel, name) != video[rel] for rel in rels)


def _fault(ctx: Ctx, state: dict, name: str, video: dict[str, str]) -> str:
    """What is wrong with what the step ``name`` made, as the end of a sentence; "" when it belongs to the video."""
    records = state["stages"]
    record = records.get(name) or {}
    if record.get("status") not in ("done", "skipped"):  # skipped: an earlier run made it, and it can still be right
        return "are not finished"
    made = _inputs(record)
    if not made:  # an older Rushes did not note it: then only the times can say that the cut came first
        cut = max(str((records.get(n) or {}).get("at") or "") for n in ("cut", "scan"))
        known = record.get("status") == "done" and cut and str(record.get("at") or "") >= cut
        return "" if known else "were made by an older Rushes, which did not note the edit they belong to"
    if any(made[rel] != video[rel] for rel in made.keys() & video.keys()):
        return OTHER
    title = made.get("out/meta.json", "")  # the thumbnails have the title on them
    if title.startswith("meta.json:package:"):  # else it was changed by hand
        if title.rpartition(":")[2] != (records.get("package") or {}).get("key"):
            return "were made before the title"
    if not _moved_on(ctx, state, name, video):  # what the video does not read itself: the topic, and what the storyboard asks
        rels = ["work/plan.json"] * ("work/plan.json" in made) + [f"work/pins/{name}.json"]
        if any(made.get(rel) != _now(ctx, state, rel, name) for rel in rels):
            return OTHER
    still_asks = getattr(pipeline, "still_asks", None)  # comes with #1118: what edits.json asked of a finished step
    if still_asks and still_asks(ctx, pipeline.load_stages()[name], record):
        return "were made before your last change to them"
    return ""


def _put_back(ctx: Ctx, state: dict, rel: str) -> bool:
    """Whether ``rel`` is not the file of the last run: ``rushes version revert`` puts the files of an earlier version in
    their place, and no records. By the size alone: a copied project has new times."""
    made, p = ((state.get("files") or {}).get(rel) or {}).get("id"), ctx.outdir / rel
    return bool(made) and p.is_file() and p.stat().st_size != made[0]


def _runtime(p: Path) -> float | None:
    try:
        return float(jload(p)["runtime"])
    except (OSError, ValueError, LookupError, TypeError):
        return None
