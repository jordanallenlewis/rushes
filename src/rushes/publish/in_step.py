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

from .. import kept, pipeline
from ..contract import RushesError
from ..util import jload

if TYPE_CHECKING:
    from ..pipeline import Ctx

PARTS = {"package": ["the title", "the description", "the chapters"], "thumbnails": ["the thumbnails"]}
FILES = {"package": "out/meta.json", "thumbnails": "out/thumbnail_1.jpg"}  # the thumbnail that is uploaded
VIDEO = "out/master.mp4"
# What says which edit a result is of: the cut, the words, the recording, what is blurred, the picture and the added
# clips. Not the cards and the camera moves. A step that was made again counts as changed, also when it came out the same
# (the added clips are laid around the captions): then one short command too many, never a clip that is no longer there.
EDIT = [f"work/{n}.json" for n in ("edl", "words", "ingest", "redact", "picture", "broll")]
OTHER = "are from a different edit than the finished video"
UNKNOWN = "were made by an older Rushes, which did not note the edit they belong to"
SAME_S = 0.25  # the length of the file and the length of the edit differ by less than this


def outdated(ctx: Ctx, command: str) -> dict | None:
    """None when they belong to the finished video, else ``why`` (one plain sentence), ``fix`` (the one command that
    brings them up to date, made from ``command``, the ``rushes run`` of this project) and, unless a setting is in the
    way, ``run``: the same as the body of the studio's own run. Only for a video that passed its check."""
    try:
        return _outdated(ctx, command)
    except (AttributeError, LookupError, TypeError, ValueError):  # records that are damaged, or were changed by hand
        why = f"{_listed([*PARTS['package'], *PARTS['thumbnails']])} cannot be compared with the video, because state.json is damaged"
        return {"why": why, "fix": f"{command} --force", "run": {"force": True}}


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
    video = {**_inputs(film["stages"].get("qa")), **_inputs(film["stages"].get("render"))}
    text_s, film_s = _runtime(out / FILES["package"]), _runtime(out / "out/master.json")
    same_length = text_s is None or film_s is None or abs(text_s - film_s) <= SAME_S
    if not film_known and _size_differs(out, VIDEO, now):  # a version that was kept without its records: the lengths say it
        if same_length:
            return None
        left = kept.finished(ctx, pipeline.load_stages()["cut"])  # the runner sees no difference
        return _answer(ctx, {"package": OTHER}, command, only=False, force=left)
    unsure = "work/edl.json" not in video
    if unsure:  # an older Rushes made the video: it is of the cut that is there, unless that came later
        if _cut_at(film) <= _at(film, "render"):
            video, unsure = {rel: fp for rel in EDIT if (fp := _now(out, now, rel))}, False
    moved = unsure or any(_now(out, now, rel) != video[rel] for rel in EDIT if rel in video)
    faults, force = {}, False
    for name, rel in FILES.items():
        if name != "package" and not (out / rel).is_file():
            continue
        state, _ = _state_of(out, rel, known)
        why = UNKNOWN if unsure else _fault(ctx, now, state, name, video, moved)
        if why:
            faults[name] = why
            # where the runner itself would find nothing to do
            force = force or state is not now or not _inputs(state["stages"].get(name))
    if moved:  # with an older render that the runner would leave as it is, nothing would be noted
        force = unsure and kept.finished(ctx, pipeline.load_stages()["render"])
    return _answer(ctx, faults, command, only=not moved, force=force) if faults else None


def _answer(ctx: Ctx, faults: dict[str, str], command: str, *, only: bool, force: bool) -> dict:
    parts: dict[str, list[str]] = {}
    for n, why in faults.items():
        parts.setdefault(why, []).extend(PARTS[n])
    said = ", and ".join(f"{_listed(what)} {why}" for why, what in parts.items())
    skip = ctx.p("stages.skip") or []
    if off := [n for n in skip if n in PARTS]:  # the last --set counts
        said += f" ({_listed(off)} {'is' if len(off) == 1 else 'are'} switched off in stages.skip)"
        word = f"stages.skip={json.dumps([n for n in skip if n not in PARTS])}"
        command += " --set " + (subprocess.list2cmdline([word]) if os.name == "nt" else shlex.quote(word))
    run: dict[str, Any] = ({"only": list(PARTS)} if only else {}) | ({"force": True} if force else {})
    fix = command + (f" --only {' '.join(PARTS)}" if only else "") + (" --force" if force else "")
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


def _state_of(run: Path, rel: str, known: list[dict]) -> tuple[dict, bool]:
    """The records that describe the file ``rel`` as it is there now, and whether there are any: `rushes version revert`
    puts an earlier file in its place. Else the records of the last run: a file changed by hand, or a copied project."""
    there = pipeline._file_id(run / rel)
    for state in known:
        if there and ((state.get("files") or {}).get(rel) or {}).get("id") == there:
            return state, True
    return known[0], False


def _size_differs(run: Path, rel: str, state: dict) -> bool:
    """By the size alone: a copied project has new times."""
    made, there = ((state.get("files") or {}).get(rel) or {}).get("id"), pipeline._file_id(run / rel)
    return bool(made and there) and made[0] != there[0]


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


def _fault(ctx: Ctx, now: dict, state: dict, name: str, video: dict[str, str], moved: bool) -> str:
    """What is wrong with what the step ``name`` made, as the end of a sentence; "" when it belongs to the video.
    ``now``: the records of the last run; ``state``: those that describe the file; ``moved``: the project is at a later
    edit than the video by now."""
    record = state["stages"].get(name) or {}
    if record.get("status") not in ("done", "skipped"):  # skipped: an earlier run made it, and it can still be right
        return "are not finished"
    made = _inputs(record)
    if not made:  # an older Rushes: then only the times can say that the cut came first, and only the cut that is there
        return UNKNOWN if moved or _at(state, name) < _cut_at(state) else ""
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
