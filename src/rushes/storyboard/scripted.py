"""A storyboard made from a script (``rushes.idea.script``, #904): every line is a part, in the order it was written.

There is nothing to find out in such recordings: which words are said, in which order and what is seen was decided when the
script was written. So no rule and no model chooses, cuts or renames here. It is the same storyboard document, with the same
page, edits and approval; only where its plan comes from is different.

A line's drawing is no picture of the storyboard. Like every drawn scene it follows the words, here (``scenes``) and in the
``scenes`` step, by the same function.

Invariants:
- Every line is a part of its own, in the order of the script, with its reason. Test: tests/test_storyboard_scripted.py::test_every_line_is_a_part
- Every part of a split line carries its mark. Test: tests/test_idea_faults.py::test_each_part_of_a_split_line_needs_approval
- A line that changes leaves the parts, edits and approvals of the others. Test: tests/test_storyboard_scripted.py::test_another_line_keeps_its_part_its_edits_and_its_approval
- A project without a script is read as before. Test: tests/test_storyboard_scripted.py::test_without_a_script_nothing_changes
- A change of the script is not drawn before its storyboard was made. Test: tests/test_storyboard_scripted.py::test_a_change_waits_for_its_storyboard
- What somebody laid over a line hides its drawing. Test: tests/test_storyboard_scripted.py::test_a_picture_over_a_line_hides_its_drawing
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..artifacts import write_artifact
from ..contract import RushesError
from ..idea import script, speak
from ..util import log, vhash

if TYPE_CHECKING:
    from ..scenes import plan
    from ..scenes import say as Y
    from .board import Plan

WHY = "It is a line of the script."
LETTERS = str.maketrans("0123456789", "ghijklmnop")  # digits in a row look like a telephone number, which no agent is sent
CUT_S = 0.5  # the first word of a line comes this soon after its cut
CLIP_S = 8.0  # a clip over a line shows at most this long
NOTE = {
    "rules": "Every part is a line of the script.",
    "model": "An AI service wrote the script. Read every line: Rushes looks for numbers without a source, and in English for names, not whether it is true.",
    "agent": "Your agent wrote the script. Read every line: Rushes looks for numbers without a source, and in English for names, not whether it is true.",
}


def path(take: Path | str) -> Path | None:
    """The script as it was when its lines were last spoken (``keep``). The person may have changed it since: that is not in
    the recordings, was on no storyboard, and is not drawn before both are made again. None: the project has no script."""
    kept = Path(take) / "_rushes" / ".idea" / "made.json"
    if kept.is_file() and script.path(Path(take)).is_file():
        return kept
    return script.path(Path(take)) if script.there(Path(take)) else None


def keep(take: Path, doc: dict) -> None:
    write_artifact(Path(take) / "_rushes" / ".idea" / "made.json", "script", doc)


def of(take: Path | str) -> dict | None:
    """The script a project was made from, or None. A damaged one says so and counts as none."""
    if (p := path(take)) is None:
        return None
    try:
        doc, ledger = script.read(p), speak.Ledger(Path(take))
        for ln in doc["lines"]:  # what lies there for the line now
            ln["_heard"] = ledger.heard(ln["n"])
            ln["_seen"] = _print(Path(take), ln)
            if str(ln["n"]) in ledger.hand:
                ln["_hand"] = True
        return doc
    except (RushesError, KeyError, TypeError, AttributeError) as e:
        log(f"storyboard: the script cannot be read, so it is not followed ({e})")
        return None


def made(take: Path | str) -> dict | None:
    """The script the recordings were made from, or None before the first time."""
    try:
        return script.read(Path(take) / "_rushes" / ".idea" / "made.json")
    except (RushesError, OSError, KeyError, TypeError, AttributeError):
        return None


def mark(ln: dict) -> str:
    """What was approved about a line: its words, its picture and its sound, whatever their files are called."""
    found = vhash([ln["say"], ln["picture"], ln.get("_heard"), ln.get("_seen")])[:16]
    return found.translate(LETTERS)


def _print(take: Path, ln: dict) -> str:
    """The content of the picture a line names, told from its size, its start and its end: a clip can be very long."""
    import hashlib  # noqa: PLC0415

    from ..idea.pictures import made_file  # noqa: PLC0415

    kind = ln["picture"]["kind"]
    name = ln["picture"].get("file") if kind == "file" else made_file(ln) if kind == "make" else None
    try:
        with open(take / str(name), "rb") as f:
            size = f.seek(0, 2)
            f.seek(0)
            head = f.read(1 << 20)
            f.seek(max(0, size - (1 << 20)))
            return hashlib.sha256(head + f.read(1 << 20) + str(size).encode()).hexdigest()
    except OSError:
        return ""


def shown(take: Path | str, doc: dict, board: dict) -> bool:
    """Whether a storyboard shows this script with what lies there for its lines now. Work can stop between the two."""
    if doc != made(take) or (now := of(take)) is None:
        return False
    expected = {script.file_of(ln): mark(ln) for ln in now["lines"]}
    there = {(b["at"]["file"], b.get("line")) for b in [*board["beats"], *board["left_out"]]}
    return {(name, stamp) for name, stamp in there if name in expected} == expected.items()


def on_ground(take: Path | str, file: str) -> bool:
    """Whether a recording is a line that Rushes put on its plain ground: nobody is to be seen in it."""
    if (doc := of(take)) is None or (ln := by_file(doc).get(file)) is None or script.filmed(ln):
        return False
    return speak.ours(Path(take), file)


def by_file(doc: dict) -> dict[str, dict]:
    """Recording -> its line."""
    return {script.file_of(ln): ln for ln in doc["lines"]}


def dress(look: dict, doc: dict) -> None:
    """Say what the recordings of the lines are: speech, however few words, with nobody on camera and the line's own picture."""
    lines = by_file(doc)
    for r in look["files"]:
        if (ln := lines.get(r["name"])) is None or not r["words"]:
            continue
        r["role"] = "talk"
        if script.filmed(ln):
            continue
        for s in r["shots"]:
            s |= {"face": 0.0, "shows": _shows(ln, doc)}


def _shows(ln: dict, script_: dict) -> str:
    from ..idea import draw  # noqa: PLC0415

    pic = ln["picture"]
    if pic["kind"] in ("auto", "drawn"):
        doc = draw.document(draw.timed(ln["say"]), pic, english(script_))
        if doc is not None:
            return "A drawing: " + _things(doc, ln["say"].split())
    if len(ln["say"].split()) == 1 and not script.short_word(ln["say"]):
        return "The words, as a caption on the plain ground"  # a text without spaces is not set large
    return "The words, large"


def english(doc: dict) -> bool:
    """Whether the rules that look for things to draw can read the script."""
    return str(doc.get("language") or "en").split("-")[0] in ("en", "auto")


def _things(doc: dict, words: list[str]) -> str:
    """The things of a drawing: the first stands from the start of the line, each other one comes on its word."""
    out = {}
    for s in doc["steps"]:
        o = doc["objects"][s["of"]]
        out.setdefault(
            s["of"], f"{(o.get('icon') or o.get('kind', '')).replace('-', ' ')} on “{words[s['word']].strip('.,;:!?')}”"
        )
    return ", ".join(out.values())


def fill(plan: Plan, look: dict, units: list[dict], doc: dict) -> Plan:
    """The plan the script stands for: its lines in order, nothing left out, each with its picture and its reason."""
    lines = by_file(doc)
    rows = {r["name"]: r for r in look["files"]}
    plan.drop = {u["n"]: "it is not a line of the script" for u in units if u["file"] not in lines}
    plan.order = [u["n"] for u in units]
    plan.waiting, plan.fixed, plan.notes, plan.starts = False, True, {}, set()
    done: set[str] = set()
    for u in units:
        ln = lines.get(u["file"])
        if ln is None:
            continue
        u["rank"] = round(ln["n"] + u["t0"] / 100, 4)  # its place in the script: a longer line before it changes nothing
        plan.notes[u["n"]] = {"line": mark(ln)}
        if u["file"] in done:
            continue
        done.add(u["file"])
        plan.starts.add(u["n"])
        why = [ln.get("why") or "", f"Source: {ln['source']}." if ln.get("source") else ""]
        note: dict[str, Any] = {"title": ln.get("title") or "", "why": " ".join(w for w in why if w) or WHY}
        if seen := _over(ln, rows):
            note["seen"] = seen
        plan.notes[u["n"]].update(note)
    plan.title, plan.point, plan.by = doc["title"], doc.get("point", ""), "script"
    return plan


def _over(ln: dict, rows: dict[str, dict]) -> dict | None:
    """What is laid over a line: a file of the project, or the shot that is still missing."""
    from ..idea.pictures import made_file  # noqa: PLC0415

    pic = ln["picture"]
    name = pic.get("file") if pic["kind"] == "file" else made_file(ln) if pic["kind"] == "make" else None
    row = rows.get(name or "")
    if row is not None and row["kind"] in ("still", "video"):
        still = row["kind"] == "still"
        start = 0.0 if still else min(float(pic.get("from") or 0.0), max(0.0, row["duration"] - 1.0))
        hold = 60.0 if still else min(CLIP_S, row["duration"] - start)
        return {"kind": "still" if still else "clip", "file": name, "from": round(start, 2), "hold": round(hold, 2)}
    if pic["kind"] in ("make", "find", "file"):
        return {"kind": "missing", "say": pic.get("say") or f"the picture {name}", "hold": 5.0}
    return None


def starts(take: Path | str) -> dict[str, float]:
    """Where each line starts when they are joined, as they were last made."""
    try:
        got = json.loads((Path(take) / "_rushes" / ".idea" / "starts.json").read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in got.items()}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


# ------------------------------------------------------------------------------------------------------- its drawings
def scenes(
    doc: dict, words: Sequence[Y.Word], files: Sequence[str], end: float, busy: Sequence[tuple[float, float]],
    fits: Callable[[plan.Scene], bool], cuts: Sequence[float] = (),
) -> list[plan.Scene]:  # fmt: skip
    """The drawings of the lines over the words of the video. ``files``: the recording each word is from; ``busy``: where
    another picture has the frame; ``fits``: whether a scene passes the check of the drawing; ``cuts``: where the parts
    start: a drawing is there from the cut to its line on, and no earlier."""
    from ..idea import draw  # noqa: PLC0415

    lines, out, k = by_file(doc), [], 0

    def begin(i: int) -> float:
        cut = max((c for c in cuts if c <= words[i].t0 + 0.02), default=words[i].t0)
        return cut if words[i].t0 - cut < CUT_S else words[i].t0

    while k < len(words):
        j = k
        while j + 1 < len(words) and files[j + 1] == files[k]:
            j += 1
        ln = lines.get(files[k])
        until = begin(j + 1) if j + 1 < len(words) else end
        over = any(words[k].t0 < b and a < words[j].t1 for a, b in busy)
        if ln is not None and not over and not script.filmed(ln) and ln["picture"]["kind"] in ("auto", "drawn"):
            if s := draw.scene(words, k, j, until, ln["picture"], fits, english(doc)):
                s.t0 = begin(k)
                out.append(s)
        k = j + 1
    return out


def files_at(times: Sequence[float], clips: Sequence[dict]) -> list[str]:
    """The recording that plays at each time of a take joined from several (``ingest.json`` ``clips``)."""
    out = []
    for t in times:
        row = next((c for c in clips if c["t0"] - 0.02 <= t < c["t1"]), clips[-1] if clips else None)
        out.append(row["file"] if row else "")
    return out
