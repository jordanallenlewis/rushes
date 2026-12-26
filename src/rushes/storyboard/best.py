"""The best storyboard so far: what is on disk stays until something better is there, whatever happens in between.

``proposal.json`` is the best version so far and the page shows it. ``versions.json`` beside it lists each version that was
the best at its time, newest first, and ``boards/<rev>.json`` holds them, so the page can open an earlier one
(``serve.storyboard``). A storyboard that is made again meets the one from before: as long as the question is the same (the
same recordings, style and purpose) a new one has to win against it (``judge.blind``), and the old one can be worked on
again (``plan_of``).

Invariants:
- A sketch of the rules never takes the place of a finished storyboard. Test: tests/test_storyboard_best.py::test_a_restart_without_a_model_keeps_the_better_board
- Being stopped at any moment leaves the best version so far. Test: tests/test_storyboard_best.py::test_stopped_at_any_moment_the_best_version_is_there
- A storyboard read back is the same storyboard. Test: tests/test_storyboard_best.py::test_a_board_read_back_is_the_same_plan
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..cache import atomic_write, read_text_shared
from ..contract import RushesError
from ..decision_id import rev_of
from ..util import jsonable, now
from . import board, run_on
from .board import Plan

if TYPE_CHECKING:
    from .propose import Story

FILE, FOLDER = "versions.json", "boards"
MOST = 20  # versions in the list
ROW = ("rev", "at", "title", "seconds", "parts", "say")
MOVED = ("Moved to the start.", "Moved from its original place.")
TWICE = "It plays first here and again in its own place."


# ------------------------------------------------------------------------------------------------------- what is there
def there(folder: Path) -> dict | None:
    """The storyboard on disk, or None: none, a damaged one, or one of another version of Rushes."""
    from ..artifacts import read_artifact  # noqa: PLC0415

    path = folder / "proposal.json"
    try:
        doc = read_artifact(path, "storyboard") if path.is_file() else None
        return doc if doc and "by" in doc["made"] and isinstance(doc["beats"], list) else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RushesError):
        return None


def prints(look: dict) -> dict[str, str]:
    """File -> what tells its content apart: the name of its folder of the light read holds the hash."""
    return {r["name"]: Path(r["dir"]).name for r in look["files"] if r.get("dir")}


def finished(doc: dict | None, look: dict) -> bool:
    """Whether ``doc`` is worth keeping: a model worked on it, it tells something, and every file it plays is still the same."""
    if doc is None or doc["made"]["by"] == "rules" or doc.get("waiting") or not doc["beats"]:
        return False
    here, was = prints(look), doc["made"].get("prints") or {}
    length = {r["name"]: float(r["duration"]) for r in [*look["files"], *look.get("library", [])]}
    seen = [s for b in doc["beats"] for s in (b["seen"], *b["seen"].get("more", [])) if s["kind"] in ("clip", "still", "screen")]
    used = {b["at"]["file"] for b in doc["beats"]} | {s["file"] for s in seen}
    return all(f in length and was.get(f, here.get(f)) == here.get(f) for f in used) and all(
        b["at"]["t1"] <= length[b["at"]["file"]] + 0.1 for b in doc["beats"] if length[b["at"]["file"]]
    )


def question(look: dict, about: str, style: dict) -> str:
    """What a storyboard answers: these recordings, for this purpose, in this style. Another one starts anew."""
    return rev_of(jsonable([prints(look), sorted(r["name"] for r in look["files"]), " ".join(about.split()), style]))


# ------------------------------------------------------------------------------------------------------- the versions
def rev(doc: dict) -> str:
    """The version of a storyboard as the page names it (``serve.storyboard.Boards``): what it says, not how it was made."""
    return rev_of({k: v for k, v in doc.items() if k != "made"})


def versions(folder: Path) -> list[dict]:
    """``{rev, at, title, seconds, parts, say}`` of every version that can still be opened, newest first."""
    try:
        rows = json.loads(read_text_shared(folder / FILE))
        return [r for r in rows if r.keys() >= set(ROW) and (folder / FOLDER / f"{r['rev']}.json").is_file()]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def keep(folder: Path, say: str, words: dict[str, list[dict]] | None = None) -> None:
    """Note the storyboard on disk as the newest version. The same video with other notes takes the place of the last one.
    ``words``: file -> its words, for the length as the page counts it."""
    from . import edits  # noqa: PLC0415
    from .judge import watched  # noqa: PLC0415 - it reads storyboards itself

    doc = there(folder)
    if doc is None:
        return
    name, rows = rev(doc), versions(folder)
    if rows and rows[0]["rev"] == name:
        return
    with atomic_write(folder / FOLDER / f"{name}.json") as tmp:
        tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    seconds = edits.resolve(doc, edits.words_of(doc, words), {})["seconds"] if words else doc["seconds"]
    row = {"rev": name, "at": now(), "title": doc["title"], "seconds": seconds, "parts": len(doc["beats"]), "say": say}
    row["video"] = rev_of(watched(doc))
    if rows and rows[0].get("video") == row["video"]:
        row["say"] = rows.pop(0)["say"]
    rows = [row, *(r for r in rows if r["rev"] != name)][:MOST]
    with atomic_write(folder / FILE) as tmp:
        tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


def changed(old: dict | None, new: dict) -> str:
    """What somebody who knows the old version notices first in the new one, in one line."""
    if old is None or old["made"]["by"] == "rules" or not old["beats"]:
        return "The first version"
    a, b = ([x["heard"]["text"] or x["title"] or x["at"]["file"] for x in d["beats"]] for d in (old, new))
    out = []
    if a[0] != b[0]:
        words = b[0].split()
        out.append(f"Opens on “{' '.join(words[:8])}{' …' if len(words) > 8 else ''}”")
    ids = [[x["at"]["t0"] for x in d["beats"][1:]] for d in (old, new)]
    both = [[t for t in row if t in ids[1 - k]] for k, row in enumerate(ids)]
    if both[0] != both[1]:
        out.append("another order")
    if a[-1] != b[-1]:
        out.append("another ending")
    if abs(new["seconds"] - old["seconds"]) >= 3:
        out.append(f"{abs(new['seconds'] - old['seconds']):.0f} s {'shorter' if new['seconds'] < old['seconds'] else 'longer'}")
    if old["title"] != new["title"]:
        out.append("another title")
    shown = [{x["seen"].get("file") for x in d["beats"] if x["seen"]["kind"] in ("clip", "still", "screen")} for d in (old, new)]
    if shown[0] != shown[1]:
        out.append("other pictures")
    said = ", ".join(out) or "Small changes"
    return said[:1].upper() + said[1:]


# ---------------------------------------------------------------------------------------------------- a board as a plan
def plan_of(story: Story, doc: dict) -> Plan | None:
    """The plan a storyboard was laid out from, or None when these recordings no longer fall into the same parts."""
    by_n, real = story.by_n, {u["n"] for u in story.recorded}
    plan = Plan(by="model", fixed=True, title=doc["title"], promise=doc["point"], point=doc["point"])
    plan.alternative_titles, plan.openings = list(doc.get("alternative_titles") or []), list(doc.get("openings") or [])
    plan.opening = doc.get("opening")
    plan.spelling = {s["heard"]: s["write"] for s in doc.get("spelling") or []}
    if thumb := doc.get("thumbnail"):
        plan.thumbnail = {"shot": thumb["shot"], "idea": thumb["idea"]}
    chapters = {c["beat"]: c["title"] for c in doc["chapters"]}
    groups, seen_parts = [], set()
    for b in doc["beats"]:
        part = list(b.get("units") or [])
        if not part or not set(part) <= real or any(by_n[n]["file"] != b["at"]["file"] for n in part):
            return None
        if (
            not by_n[part[0]]["t0"] - 0.02 <= b["at"]["t0"] <= by_n[part[0]]["t1"]
            or abs(by_n[part[-1]]["t1"] - b["at"]["t1"]) > 0.02
        ):
            return None
        part = story.again(part) if b.get("again") else part
        if seen_parts & set(part):
            return None
        seen_parts |= set(part)
        groups.append(part)
        note: dict[str, Any] = {"title": b["title"]} if b["title"] and b["title"] != board.LOUD_TITLE else {}
        why = run_on.reason(b["why"]).removesuffix(TWICE).strip()
        for lead in MOVED:
            why = why.removeprefix(lead).strip() if b.get("moved") else why
        if why and not by_n[part[0]].get("loud"):
            note["why"] = why
        seen = run_on.own(b["seen"])
        if "otherwise" in seen or "until_then" in seen:  # chosen; without a choice it shows what was filmed
            note["seen"] = {k: v for k, v in seen.items() if k not in ("otherwise", "until_then")}
        if b.get("camera"):
            note["push"] = True
        if b["cards"]:
            note["cards"] = list(b["cards"])
        plan.notes[part[0]] = note
        if b["id"] in chapters:
            plan.chapters[part[0]] = chapters[b["id"]]
    plan.starts = {g[0] for g in groups}
    for b in doc["left_out"]:
        plan.drop |= dict.fromkeys(b.get("units") or [], b["why"])
    played = [n for g in groups for n in g]
    if {by_n[n].get("again") or n for n in played} | set(plan.drop) != real or set(plan.drop) & set(played):
        return None  # a part this read has and that storyboard did not know, or the other way round
    plan.order = [*played, *(n for n in sorted(real) if n not in seen_parts)]
    return plan if board.group(by_n, plan) == groups else None
