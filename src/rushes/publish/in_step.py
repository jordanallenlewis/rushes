"""Whether the title, the description, the chapters, the captions and the thumbnails belong to the finished video (#1117).

A run may end at the check (``--to qa``) or make some steps only (``--only``). The video is then new and what is written
about it is not. ``state.json`` has, for every finished step, the ``inputs`` it was made from, and here those of the text,
the captions and the thumbnails are held against those of the video. A kept version has the ``state.json`` of its files
beside them, so one that was put back is judged by its own records.

One rule for a change of the edits that no run has made yet. Does the video need it (a cut, a blur, a caption)? Then it
refuses nothing: the video goes up as it was before it, with what belongs to it, and ``waits`` says so. Is it a wish for
the text or the thumbnails alone? Then those are not what was asked for, and ``outdated`` refuses them with that reason.

Invariants:
- Text and thumbnails that belong to the video are not refused because the video alone was made again, or because an edit waits that no run has made. Test: tests/test_publish_in_step.py::test_still_right_when_only_the_video_was_made_again
- A change that waits is said until a run has made it, and refuses only what it alone is about. Test: tests/test_publish_in_step.py::test_a_change_that_waits_is_said_and_refuses_nothing
- A request for the title still counts when a video step reads it too. Test: tests/test_publish_in_step.py::test_an_older_run_still_checks_the_text_and_thumbnails
- Only captions the render put in the picture have to stay in step with that picture. Test: tests/test_publish_in_step.py::test_separate_captions_can_be_updated
- When subtitles are enabled and captions are not skipped, a recorded subtitle file must still be there. Test: tests/test_publish_in_step.py::test_missing_subtitle_file
- A step that ended early is not finished, also when it took its file with it. Test: tests/test_publish_in_step.py::test_a_step_that_ended_early_took_its_file_with_it
- The command in the answer can be run as it is, and ends the refusal. Test: tests/test_publish_in_step.py::test_the_command_ends_the_refusal
- What an older Rushes left without records is never called right because nothing speaks against it. Test: tests/test_publish_in_step.py::test_an_older_project_whose_cut_moved_on
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import edit_log, kept, pipeline, toolreport
from ..contract import RushesError
from ..storyboard import approve
from ..util import jload

if TYPE_CHECKING:
    from ..pipeline import Ctx

PARTS = {
    "package": ["the title", "the description", "the chapters"],
    "captions": ["the captions"],
    "thumbnails": ["the thumbnails"],
}
FILES = {"package": "out/meta.json", "captions": "out/captions.srt", "thumbnails": "out/thumbnail_1.jpg"}  # what is uploaded
VIDEO = "out/master.mp4"
EDL = "work/edl.json"
# What says which edit a result is of: the cut, the words, the recording, what is blurred, the picture and the added
# clips. Not the cards and the camera moves. A step that was made again counts as changed, also when it came out the same
# (the added clips are laid around the captions): then one short command too many, never a clip that is no longer there.
EDIT = [f"work/{n}.json" for n in ("edl", "words", "ingest", "redact", "picture", "broll")]
BURNED = "work/captions.ass"
OTHER = "are from a different edit than the finished video"
MAYBE = "may be from a different edit than the finished video"
AGAIN = "were made again after the finished video"
UNKNOWN = "were made by an older Rushes, which did not note the edit they belong to"
UNFINISHED = "are not finished"
MISSING = "are missing their subtitle file (out/captions.srt)"
UNREADABLE = "cannot be read"
WISH = "were made before your last change to them"
WAITS = "your last changes wait for the next run, so this video does not have them yet"
SAME_S = 0.25  # the length of the file and the length of the edit differ by less than this
DAMAGED = (AttributeError, LookupError, TypeError, ValueError, RecursionError)  # by records that somebody changed


def outdated(ctx: Ctx, command: str) -> dict | None:
    """None when they belong to the finished video, else ``why`` (one plain sentence), ``fix`` (the one command that
    brings them up to date, made from ``command``, the ``rushes run`` of this project) and, unless a setting, the
    storyboard or a damaged file is in the way, ``run``: the same as the body of the studio's own run. Only for a video that
    passed its check."""
    try:
        return _outdated(ctx, command)
    except DAMAGED:
        why = f"{_listed([x for what in PARTS.values() for x in what])} cannot be compared with the video, because state.json is damaged"
        return {
            "why": why,
            "fix": f"delete {typed([str(ctx.outdir / 'state.json')])}, then {command}",
        }  # a run stops at it as well


def waits(ctx: Ctx, command: str) -> dict | None:
    """What publish says without refusing: a change of the edits is not in the finished video, because no run has made it
    yet. In the form of ``outdated``; None when there is none, and where an older Rushes did not record it."""
    try:
        found = _waits(ctx)
    except (*DAMAGED, OSError, RushesError):  # it is a note: what is wrong there is said by the step that needs it
        return None
    if not found:
        return None
    fix, run = (command + " --force", {"force": True}) if found["force"] else (command, {})
    return _with_storyboard(ctx, {"why": found["why"], "fix": fix, "run": run})


def before_publishing(ctx: Ctx, command: str) -> dict[str, dict]:
    """``outdated``, the same for the Shorts, and ``waits`` for what only shows a project, by the name of their field;
    empty while there is no video to publish."""
    from . import shorts_in_step  # noqa: PLC0415
    from .gate import check_publishable  # noqa: PLC0415

    try:
        check_publishable(ctx.outdir)
        old, shorts = outdated(ctx, command), shorts_in_step.outdated(ctx, command)
    except (*DAMAGED, OSError, RushesError):
        return {}
    # a whole run makes what waits as well: then one thing to do is said, not two
    more = waits(ctx, command) if old is None or " --only " in old["fix"] else None
    said = {"publish_outdated": old, "shorts_outdated": shorts, "publish_waits": more}
    return {name: about for name, about in said.items() if about}


def _outdated(ctx: Ctx, command: str) -> dict | None:
    out = ctx.outdir
    now = pipeline.load_state(ctx)
    faults: dict[str, str] = {}
    skip = ctx.p("stages.skip") or []
    for name, rel in FILES.items():  # its step took the file away and did not get to the new one
        if not (out / rel).is_file() and name not in skip and _record(now, name).get("status") not in (None, "done", "skipped"):
            faults[name] = UNFINISHED
    if not (out / FILES["package"]).is_file() and "package" not in faults:
        return None  # nothing is written about the video yet: publish says that itself
    meta = _report(out / FILES["package"])
    if "package" not in faults and meta is None:
        faults["package"] = UNREADABLE
    known = [now, *_versions(out)]
    film, film_known = _film(out, known)
    master = _report(out / "out/master.json") or {}
    text_s, film_s = _runtime(meta or {}), _runtime(master)
    same_length = text_s is None or film_s is None or abs(text_s - film_s) <= SAME_S
    if not film_known:  # a version that was kept without its records: the lengths say it
        if not same_length:
            faults["package"] = OTHER
        return _answer(ctx, faults, command, only=False, force=_stands(ctx)) if faults else None
    srt = FILES["captions"]
    if "captions" not in skip and ctx.p("captions.srt") and not (out / srt).is_file() and _made(film, srt):
        faults.setdefault("captions", MISSING)
    video = {**_inputs(film["stages"].get("qa")), **_inputs(film["stages"].get("render"))}
    if (
        EDL not in video and film is now and _cut_at(now) <= _at(now, "render")
    ):  # made by an older Rushes, of the cut that is there
        video = {rel: fp for rel in EDIT if (fp := _now(out, now, rel))}
    moved = EDL not in video or any(_now(out, now, rel) != video[rel] for rel in EDIT if rel in video)
    force, left = UNREADABLE in faults.values(), False  # `left`: the runner would leave the file of another version where it is
    for name, rel in FILES.items():
        if name in faults or not (out / rel).is_file():
            continue
        state, found = _state_of(out, rel, known)
        why = _fault(ctx, now, film, state, name, video, moved)
        if name == "captions" and not why and master.get("captions_burned") is not False:
            made = (state.get("files") or {}).get(rel) if found else None
            burned = str(video.get(BURNED, "")).rpartition(":")  # "captions.ass:captions:<key>"
            if burned[0] == "captions.ass:captions" and burned[2] != (made or _record(state, name)).get("key"):
                why = AGAIN if state is now else OTHER
            elif video.get(BURNED) and burned[0] != "captions.ass:captions" and found and _at(state, name) > _at(film, "render"):
                why = AGAIN  # the video has captions that were changed by hand, and the step ran after it
        # it came back with a version without records, and another file of that size, or none, was found for it
        if name == "package" and not why and not same_length and pipeline._file_id(out / rel) != _made(state, rel):
            why, state = OTHER, {"stages": {}}
        if why:
            faults[name] = why
            # where the runner itself would find nothing to do
            force = force or state is not now or not _inputs(_record(state, name))
            left = left or (state is not now and kept.finished(ctx, pipeline.load_stages()[name]))
    if not faults:
        return None
    if whole := moved or "captions" in faults:
        # The optional SRT is outside the outputs the runner checks on a cache hit.
        force = (
            left
            or faults.get("captions") == MISSING
            or ((film is not now or EDL not in video or "captions" in faults) and _stands(ctx))
        )
    return _answer(ctx, {n: faults[n] for n in PARTS if n in faults}, command, only=not whole, force=force)


def _waits(ctx: Ctx) -> dict | None:
    run, now = ctx.outdir, pipeline.load_state(ctx)
    known = [now, *_versions(run)]
    film, known_film = _film(run, known)
    if not known_film:
        return None
    caption_edits = None
    if (_report(run / "out/master.json") or {}).get("captions_burned") is False:
        track, _ = _state_of(run, FILES["captions"], known)
        caption_edits = _record(track, "captions").get("edits")
    # two versions can have the same video, made for different edits: it waits for nothing when one of them fits
    films = _matching(run, VIDEO, known) or [film]
    if all(_asks(ctx, state, state is now, caption_edits) for state in films):
        # the runner goes by the steps and does not see that an earlier video was put back
        return {"why": WAITS, "force": film is not now and _stands(ctx)}
    return None


def _asks(ctx: Ctx, state: dict, last: bool, caption_edits: str | None) -> bool:
    """Whether the edits or the approved storyboard ask something that the video of the records ``state`` does not have.
    ``last``: they are those of the last run, not of a version that was put back."""
    stages, render = pipeline.load_stages(), _record(state, "render")
    needed, made_for = _needed(ctx, stages), render.get("made_for")
    if isinstance(made_for, dict):
        edits = made_for
    else:  # an older Rushes: as the steps are now, which a run that ended before the video has moved on
        edits = {n: _record(state, n).get("edits") for n in needed}
        read = _inputs(render)
        if last and EDL in read and read[EDL] != _now(ctx.outdir, state, EDL):
            return True
    if caption_edits:
        edits = {**edits, "captions": caption_edits}
    if any(pipeline.still_asks(ctx, stages[n], {"edits": e}) for n, e in edits.items() if n in needed):
        return True
    if not (last or isinstance(made_for, dict)) or not (approve.run_folder(ctx) / approve.FILE).is_file():
        return False
    asks = {n: pipeline.asked_rev(rows) for n, rows in approve.wanted(ctx, edit_log.snapshot(Path(ctx.take)))[0].items()}
    was = {n: pipeline.asked_rev(rows) for n, rows in approve.asked(ctx).items()} if last else {}
    text = {"package", "thumbnails"}  # made after the video, and by themselves; a version that was put back has its own
    if isinstance(made_for, dict):
        film = {n.partition("/")[2]: rev for n, rev in made_for.items() if n.startswith("storyboard/")}
        was = {n: rev for n, rev in was.items() if n in text} | {n: rev for n, rev in film.items() if n not in text}
    return any(asks.get(n) != was.get(n) for n in (asks.keys() | was.keys()) - {"qa"} - (set() if last else text))


def _with_storyboard(ctx: Ctx, answer: dict) -> dict:
    """A run stops at a storyboard that a person has to approve first, so the answer says that."""
    try:
        mode = approve.mode_of(ctx)
        there = mode != "off" or (approve.run_folder(ctx) / approve.FILE).is_file()
        gate = approve.Gate(ctx, mode) if there else None
        first = gate._refusal(ctx) if gate and gate.closed else None
    except (*DAMAGED, OSError, RushesError):
        first = None
    return {"why": answer["why"], "fix": f"the storyboard comes first: {first.fix}; then {answer['fix']}"} if first else answer


def _needed(ctx: Ctx, stages: dict) -> set[str]:
    """The steps the video is made with."""
    todo, seen, skip = ["render"], set(), set(ctx.p("stages.skip") or [])
    deps = pipeline.stage_graph(ctx.profile, stages)
    while todo:
        if (n := todo.pop()) not in seen | skip:
            seen.add(n)
            todo += deps[n]
    return seen


def _stands(ctx: Ctx) -> bool:
    """Whether a run would leave the video as it is: the runner goes by the steps, and sees no file that was put back."""
    if "tool_ready" not in ctx._shared:  # a run looks at the tools first, and the sound effects are keyed by them
        ctx._shared["tool_ready"] = toolreport.machine(ctx.p, ctx.profile.section)
    stages = pipeline.load_stages()
    return all(kept.finished(ctx, stages[n]) for n in _needed(ctx, stages))


def _answer(ctx: Ctx, faults: dict[str, str], command: str, *, only: bool, force: bool) -> dict:
    parts: dict[str, list[str]] = {}
    for n, why in faults.items():
        parts.setdefault(why, []).extend(PARTS[n])
    said = ", and ".join(f"{_listed(what)} {why}" for why, what in parts.items())
    skip = ctx.p("stages.skip") or []
    steps = [n for n in ("package", "thumbnails") if n in faults or n not in skip]
    if off := [n for n in skip if n in faults]:  # the last --set counts
        said += f" ({_listed(off)} {'is' if len(off) == 1 else 'are'} switched off in stages.skip)"
        command += " --set " + typed([f"stages.skip={json.dumps([n for n in skip if n not in off])}"])
    run: dict[str, Any] = ({"only": steps} if only else {}) | ({"force": True} if force else {})
    fix = command + (f" --only {' '.join(steps)}" if only else "") + (" --force" if force else "")
    return _with_storyboard(ctx, {"why": said, "fix": fix} | ({} if off else {"run": run}))


def typed(words: list[str], windows: bool = os.name == "nt") -> str:
    """A command as it is typed. On Windows in quotes wherever the command prompt or PowerShell would read a character
    as its own: ``&`` ends a command there."""
    if not windows:
        return shlex.join(words)
    return " ".join(map(_typed_on_windows, words))


def _typed_on_windows(word: str) -> str:
    line = subprocess.list2cmdline([word])  # right for the program that reads it, but it knows only spaces and quotes
    if line.startswith('"') or not re.search(r"[^\w.:/\\=+~@-]", word):
        quoted = line
    else:
        quoted = f'"{line}{line[len(line.rstrip(chr(92))) :]}"'  # a backslash before a quote counts double
    if '"' in word and re.search(r"[&|<>^()]", word):  # a quote inside ends the quotes for the prompt: then a ^ before each sign
        return re.sub(r'[&|<>^()"]', r"^\g<0>", quoted)
    return quoted


def _listed(what: list[str]) -> str:
    return " and ".join(x for x in (", ".join(what[:-1]), what[-1]) if x)


def _versions(run: Path) -> list[dict]:
    """The records of the kept versions, the newest first."""
    out = []
    for p in sorted((run / "versions").glob("*/state.json"), key=lambda p: (len(p.parent.name), p.parent.name), reverse=True):
        try:
            if _readable(doc := jload(p)):
                out.append(doc)
        except (OSError, *DAMAGED):
            continue
    return out


def _readable(doc: Any) -> bool:
    """Whether the records of a kept version have the form that is read here. A version whose records are damaged is one
    without records: the project's own are not to blame."""
    if (
        not isinstance(doc, dict)
        or not isinstance(stages := doc.get("stages"), dict)
        or not isinstance(files := doc.get("files", {}), dict)
    ):
        return False
    steps = [*stages.values(), *(s.get("before") or {} for s in stages.values() if isinstance(s, dict))]
    if not all(isinstance(x, dict) for x in (*steps, *files.values())):
        return False
    ids = [f["id"] for f in files.values() if f.get("id") is not None]
    made = [s["inputs"] for s in steps if s.get("inputs") is not None]
    return all(isinstance(i, list) and len(i) == 2 and all(isinstance(n, int) for n in i) for i in ids) and all(
        isinstance(m, dict) and all(isinstance(fp, str) for fp in m.values()) for m in made
    )


def _film(run: Path, known: list[dict]) -> tuple[dict, bool]:
    """The records that describe the video, and whether they do. A video that is of no run was changed by hand, and is
    judged by the step that made it, unless it can be of a version that was kept without records."""
    film, found = _state_of(run, VIDEO, known)
    return film, found or len(known) > sum(1 for p in (run / "versions").glob("*") if (p / "out").is_dir())


def _made(state: dict, rel: str) -> list[int] | None:
    return ((state.get("files") or {}).get(rel) or {}).get("id")


def _state_of(run: Path, rel: str, known: list[dict]) -> tuple[dict, bool]:
    """The records that describe the file ``rel`` as it is there now (`rushes version revert` puts an earlier one in its
    place), and whether they do. By size and time, then by the size alone: a copied project has new times. Else the
    records of the last run: it was changed by hand, or came back with a version without records."""
    there = _matching(run, rel, known)
    return (there[0], True) if there else (known[0], not _made(known[0], rel))


def _matching(run: Path, rel: str, known: list[dict]) -> list[dict]:
    there = pipeline._file_id(run / rel) or [0, 0]
    made = [(state, m) for state in known if (m := _made(state, rel))]
    return [state for state, m in made if m == there] or [state for state, m in made if m[0] == there[0]]


def _record(state: dict, name: str) -> dict:
    """What is known of the step; a step that is held made nothing, so what it finished before still counts."""
    record = state["stages"].get(name) or {}
    return pipeline.finished_record(record) or record


def _inputs(record: dict | None) -> dict[str, str]:
    got = (record or {}).get("inputs")
    return got if isinstance(got, dict) else {}


def _now(run: Path, state: dict, rel: str) -> str | None:
    p = run / rel
    return pipeline.run_file_fp(run, state.get("files") or {}, p) if p.is_file() else None


def _unclear(run: Path, state: dict, rel: str, a: str, b: str) -> bool:
    """Whether two different notes of an input can still mean the same file. A step notes a file by the step that made it,
    and by its content where the file has another time than that step left: in a copied project, but after a change by hand
    as well. When it is as long as before, nothing tells the two apart."""
    made, there = (state.get("files") or {}).get(rel) or {}, pipeline._file_id(run / rel)
    if not there or (made.get("id") or [None])[0] != there[0]:
        return False
    return {a, b} == {f"{Path(rel).name}:{made.get('stage')}:{made.get('key')}", pipeline.fhash([run / rel])}


def _report(p: Path) -> dict | None:
    try:
        doc = jload(p)
        return doc if isinstance(doc, dict) else None
    except (OSError, *DAMAGED):
        return None


def _at(state: dict, name: str) -> str:
    return str((state["stages"].get(name) or {}).get("at") or "")


def _cut_at(state: dict) -> str:
    """When the cut was last made ("~", after every time, when nothing says it)."""
    return max(_at(state, "cut"), _at(state, "scan")) or "~"


def _fault(ctx: Ctx, now: dict, film: dict, state: dict, name: str, video: dict[str, str], moved: bool) -> str:
    """What is wrong with what the step ``name`` made, as the end of a sentence; "" when it belongs to the video. The
    records: ``now`` of the last run, ``film`` of the video, ``state`` of the file. ``moved``: the project is at a later
    edit than the video by now."""
    record = _record(state, name)
    if not state["stages"]:  # records in a form of long ago, which are begun anew
        return UNKNOWN
    if record.get("status") not in ("done", "skipped"):  # skipped: an earlier run made it, and it can still be right
        return UNFINISHED
    made = _inputs(record)
    if EDL not in made:  # an older Rushes: then only the times can say it, where all is of one run folder at one time
        one = state is film and _cut_at(state) <= min(_at(state, "render"), _at(state, name))
        if name == "captions":  # a run makes them before the video
            one = one and _at(state, name) <= _at(state, "render")
        return "" if one else UNKNOWN
    if EDL not in video:
        return UNKNOWN
    of = EDIT[:2] if name == "captions" else EDIT  # captions say the words of the cut, whatever is in the picture
    if other := [rel for rel in of if rel in made and rel in video and made[rel] != video[rel]]:
        return MAYBE if all(_unclear(ctx.outdir, now, rel, made[rel], video[rel]) for rel in other) else OTHER
    if name == "captions":
        return ""
    title = made.get("out/meta.json", "")  # the thumbnails have the title on them
    if title.startswith("meta.json:package:"):  # else it was changed by hand
        text, _ = _state_of(ctx.outdir, FILES["package"], [now, *_versions(ctx.outdir)])
        if title.rpartition(":")[2] != _record(text, "package").get("key"):
            return "were made before the title"
    if why := _wish(ctx, name, record):
        return why
    if state is not now:
        return ""
    # what the video does not read itself: the topic, and what the storyboard asks of the step
    plan, pins = "work/plan.json", f"work/pins/{name}.json"
    if plan in made and (not moved or _at(now, "plan") <= _at(now, "render")) and made[plan] != _now(ctx.outdir, now, plan):
        return OTHER
    if not moved and made.get(pins) != _now(ctx.outdir, now, pins):
        return WISH
    return ""


def _wish(ctx: Ctx, name: str, record: dict) -> str:
    """Why the step's own edits need a run. A blur or layout change alone only gives a warning."""
    stage, then = pipeline.load_stages()[name], str(record.get("edits") or "")
    separate = len(then) > 32
    if not pipeline.still_asks(ctx, stage, record, alone=separate):
        return ""
    # All per-take edits read by package are its own, including the title used to spell names in the video.
    if separate or name == "package":
        return WISH
    # Older thumbnail records combined the cover with the blur and layout. Recover the cover alone
    # only from edits whose full request matches the one the step recorded.
    cover = pipeline.edits_asked(ctx, stage)[32:48]
    if then[:16] == cover:
        return ""
    if then[:16] == pipeline.edits_asked(ctx, stage, {})[:16]:
        return WISH
    for path in (ctx.outdir / "versions").glob("*/edits.json"):
        saved = _report(path)
        if saved and isinstance(saved.get("profile", {}), dict):
            earlier = pipeline.edits_asked(ctx, stage, saved)
            if earlier[:16] == then[:16]:
                return WISH if earlier[32:48] != cover else ""
    return "may not include your latest changes"


def _runtime(doc: dict) -> float | None:
    try:
        return float(doc["runtime"])
    except DAMAGED:
        return None
