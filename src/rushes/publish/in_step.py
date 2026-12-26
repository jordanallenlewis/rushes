"""Whether the title, the description, the chapters and the thumbnails belong to the finished video (#1117).

A run may end at the check (``--to qa``) or make some steps only (``--only``). The video is then new and what is written
about it is not. Nothing extra is recorded for this: ``state.json`` has, for every finished step, the ``inputs`` it was
made from, and here those of the text and the thumbnails are held against those of the video. A kept version has the
``state.json`` of its files beside them, so one that was put back is judged by its own records.

Invariants:
- Text and thumbnails that belong to the video are not refused because the video alone was made again, or because an edit waits that no run has made. Test: tests/test_publish_in_step.py::test_still_right_when_only_the_video_was_made_again
- The command in the answer can be run as it is, and ends the refusal. Test: tests/test_publish_in_step.py::test_the_command_ends_the_refusal
- What an older Rushes left without records is never called right because nothing speaks against it. Test: tests/test_publish_in_step.py::test_an_older_project_whose_cut_moved_on
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import kept, pipeline, toolreport
from ..contract import RushesError
from ..util import jload

if TYPE_CHECKING:
    from ..pipeline import Ctx

PARTS = {"package": ["the title", "the description", "the chapters"], "thumbnails": ["the thumbnails"]}
FILES = {"package": "out/meta.json", "thumbnails": "out/thumbnail_1.jpg"}  # the thumbnail that is uploaded
VIDEO = "out/master.mp4"
EDL = "work/edl.json"
# What says which edit a result is of: the cut, the words, the recording, what is blurred, the picture and the added
# clips. Not the cards and the camera moves. A step that was made again counts as changed, also when it came out the same
# (the added clips are laid around the captions): then one short command too many, never a clip that is no longer there.
EDIT = [f"work/{n}.json" for n in ("edl", "words", "ingest", "redact", "picture", "broll")]
OTHER = "are from a different edit than the finished video"
UNKNOWN = "were made by an older Rushes, which did not note the edit they belong to"
SAME_S = 0.25  # the length of the file and the length of the edit differ by less than this


def outdated(ctx: Ctx, command: str) -> dict | None:
    """None when they belong to the finished video, else ``why`` (one plain sentence), ``fix`` (the one command that
    brings them up to date, made from ``command``, the ``rushes run`` of this project) and, unless a setting or a
    damaged file is in the way, ``run``: the same as the body of the studio's own run. Only for a video that passed its check."""
    try:
        return _outdated(ctx, command)
    except (AttributeError, LookupError, TypeError, ValueError):  # records that are damaged, or were changed by hand
        why = f"{_listed([*PARTS['package'], *PARTS['thumbnails']])} cannot be compared with the video, because state.json is damaged"
        return {"why": why, "fix": f"delete {ctx.outdir / 'state.json'}, then {command}"}  # a run stops at it as well


def before_publishing(ctx: Ctx, command: str) -> dict | None:
    """``outdated`` for what only shows a project; None as well while there is no video to publish."""
    from .gate import check_publishable  # noqa: PLC0415

    try:
        check_publishable(ctx.outdir)
        return outdated(ctx, command)
    except (AttributeError, LookupError, OSError, TypeError, ValueError, RushesError):
        return None


def _outdated(ctx: Ctx, command: str) -> dict | None:
    out = ctx.outdir
    if not (out / FILES["package"]).is_file():
        return None  # nothing is written about the video yet: publish says that itself
    now = pipeline.load_state(ctx)
    known = [now, *_versions(out)]
    film, film_known = _state_of(out, VIDEO, known)
    text_s, film_s = _runtime(out / FILES["package"]), _runtime(out / "out/master.json")
    same_length = text_s is None or film_s is None or abs(text_s - film_s) <= SAME_S
    if not film_known:  # a version that was kept without its records: the lengths say it
        if same_length:
            return None
        return _answer(ctx, {"package": OTHER}, command, only=False, force=_stands(ctx))
    video = {**_inputs(film["stages"].get("qa")), **_inputs(film["stages"].get("render"))}
    if (
        EDL not in video and film is now and _cut_at(now) <= _at(now, "render")
    ):  # made by an older Rushes, of the cut that is there
        video = {rel: fp for rel in EDIT if (fp := _now(out, now, rel))}
    moved = EDL not in video or any(_now(out, now, rel) != video[rel] for rel in EDIT if rel in video)
    faults, force = {}, False
    for name, rel in FILES.items():
        if name != "package" and not (out / rel).is_file():
            continue
        state, _ = _state_of(out, rel, known)
        why = _fault(ctx, now, film, state, name, video, moved)
        # it came back with a version without records, and another file of that size, or none, was found for it
        if name == "package" and not why and not same_length and pipeline._file_id(out / rel) != _made(state, rel):
            why, state = OTHER, {"stages": {}}
        if why:
            faults[name] = why
            # where the runner itself would find nothing to do
            force = force or state is not now or not _inputs(state["stages"].get(name))
    if not faults:
        return None
    if moved:
        force = (film is not now or EDL not in video) and _stands(ctx)
    return _answer(ctx, faults, command, only=not moved, force=force)


def _stands(ctx: Ctx) -> bool:
    """Whether a run would leave the video as it is: the runner goes by the steps, and sees no file that was put back."""
    if "tool_ready" not in ctx._shared:  # a run looks at the tools first, and the sound effects are keyed by them
        ctx._shared["tool_ready"] = toolreport.machine(ctx.p, ctx.profile.section)
    stages, todo, seen = pipeline.load_stages(), ["render"], set(ctx.p("stages.skip") or [])
    deps = pipeline.stage_graph(ctx.profile, stages)
    while todo:
        if (n := todo.pop()) not in seen:
            seen.add(n)
            if not kept.finished(ctx, stages[n]):
                return False
            todo += deps[n]
    return True


def _answer(ctx: Ctx, faults: dict[str, str], command: str, *, only: bool, force: bool) -> dict:
    parts: dict[str, list[str]] = {}
    for n, why in faults.items():
        parts.setdefault(why, []).extend(PARTS[n])
    said = ", and ".join(f"{_listed(what)} {why}" for why, what in parts.items())
    skip = ctx.p("stages.skip") or []
    steps = [n for n in PARTS if n in faults or n not in skip]
    if off := [n for n in skip if n in faults]:  # the last --set counts
        said += f" ({_listed(off)} {'is' if len(off) == 1 else 'are'} switched off in stages.skip)"
        word = f"stages.skip={json.dumps([n for n in skip if n not in off])}"
        command += " --set " + (subprocess.list2cmdline([word]) if os.name == "nt" else shlex.quote(word))
    run: dict[str, Any] = ({"only": steps} if only else {}) | ({"force": True} if force else {})
    fix = command + (f" --only {' '.join(steps)}" if only else "") + (" --force" if force else "")
    return {"why": said, "fix": fix} | ({} if off else {"run": run})


def _listed(what: list[str]) -> str:
    return " and ".join(x for x in (", ".join(what[:-1]), what[-1]) if x)


def _versions(run: Path) -> list[dict]:
    """The records of the kept versions, the newest first."""
    out = []
    for p in sorted((run / "versions").glob("*/state.json"), key=lambda p: (len(p.parent.name), p.parent.name), reverse=True):
        try:
            if isinstance((doc := jload(p)).get("stages"), dict):
                out.append(doc)
        except (OSError, ValueError, AttributeError):
            continue
    return out


def _made(state: dict, rel: str) -> list[int] | None:
    return ((state.get("files") or {}).get(rel) or {}).get("id")


def _state_of(run: Path, rel: str, known: list[dict]) -> tuple[dict, bool]:
    """The records that describe the file ``rel`` as it is there now (`rushes version revert` puts an earlier one in its
    place), and whether they do. By size and time, then by the size alone: a copied project has new times. Else the
    records of the last run: it was changed by hand, or came back with a version without records."""
    there = pipeline._file_id(run / rel) or [0, 0]
    made = [_made(state, rel) for state in known]
    for same in (lambda m: m == there, lambda m: m[0] == there[0]):
        for state, m in zip(known, made):
            if m and same(m):
                return state, True
    return known[0], not made[0]


def _inputs(record: dict | None) -> dict[str, str]:
    got = (record or {}).get("inputs")
    return got if isinstance(got, dict) else {}


def _now(run: Path, state: dict, rel: str) -> str | None:
    p = run / rel
    return pipeline.run_file_fp(run, state.get("files") or {}, p) if p.is_file() else None


def _at(state: dict, name: str) -> str:
    return str((state["stages"].get(name) or {}).get("at") or "")


def _cut_at(state: dict) -> str:
    """When the cut was last made ("~", after every time, when nothing says it)."""
    return max(_at(state, "cut"), _at(state, "scan")) or "~"


def _fault(ctx: Ctx, now: dict, film: dict, state: dict, name: str, video: dict[str, str], moved: bool) -> str:
    """What is wrong with what the step ``name`` made, as the end of a sentence; "" when it belongs to the video. The
    records: ``now`` of the last run, ``film`` of the video, ``state`` of the file. ``moved``: the project is at a later
    edit than the video by now."""
    record = state["stages"].get(name) or {}
    if record.get("status") not in ("done", "skipped"):  # skipped: an earlier run made it, and it can still be right
        return "are not finished"
    made = _inputs(record)
    if EDL not in made:  # an older Rushes: then only the times can say it, where all is of one run folder at one time
        one = state is film and _cut_at(state) <= min(_at(state, "render"), _at(state, name))
        return "" if one else UNKNOWN
    if EDL not in video:
        return UNKNOWN
    if any(made[rel] != video[rel] for rel in EDIT if rel in made and rel in video):
        return OTHER
    title = made.get("out/meta.json", "")  # the thumbnails have the title on them
    if title.startswith("meta.json:package:"):  # else it was changed by hand
        text, _ = _state_of(ctx.outdir, FILES["package"], [now, *_versions(ctx.outdir)])
        if title.rpartition(":")[2] != (text["stages"].get("package") or {}).get("key"):
            return "were made before the title"
    if state is not now:
        return ""
    # what the video does not read itself: the topic, and what the storyboard asks of the step
    plan, pins = "work/plan.json", f"work/pins/{name}.json"
    if plan in made and (not moved or _at(now, "plan") <= _at(now, "render")) and made[plan] != _now(ctx.outdir, now, plan):
        return OTHER
    if not moved and made.get(pins) != _now(ctx.outdir, now, pins):
        return OTHER
    still_asks = getattr(pipeline, "still_asks", None)  # comes with #1118: what edits.json asked of a finished step
    if still_asks and still_asks(ctx, pipeline.load_stages()[name], record):
        return "were made before your last change to them"
    return ""


def _runtime(p: Path) -> float | None:
    try:
        return float(jload(p)["runtime"])
    except (OSError, ValueError, LookupError, TypeError):
        return None
