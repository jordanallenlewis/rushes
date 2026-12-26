"""Rushes looks at its own storyboard: one concrete fault at a time, fixed, compared, and only a better one kept.

First the faults code can see (``faults``): a line that leans on something cut away, a beat gone before it is heard, two
beats that say the same, a view that never changes. Then a second look by the model, which gets the words and the
storyboard but not the reasons the first pass gave. It names one fault from ``CHECKS`` and one repair; code carries the
repair out and checks it, and then the old and the new are compared twice, in both orders, without saying which is new.
What cannot be repaired becomes at most two questions to the person.

``rounds`` sets several storyboards against each other and calls this for a model that takes one small question at a time.

A model's opinion of its own work is no measure of quality, so no score is ever written down.

Invariants:
- A repair that code refuses, or that the comparison does not prefer, leaves the storyboard as it was. Test: tests/test_storyboard_review.py::test_a_worse_board_is_not_kept
- The second look never sees the reasons of the first. Test: tests/test_storyboard_review.py::test_the_second_look_does_not_see_the_reasons
- It ends: after ``MISSES`` looks in a row without a gain, or ``ROUNDS`` looks. Test: tests/test_storyboard_review.py::test_it_stops_when_nothing_gets_better
- A title and an opening that do not fit are mended as a pair, and the title never becomes raw speech. Test: tests/test_storyboard_review.py::test_a_title_that_does_not_fit_gets_another_title
- The same fault is written down once. Test: tests/test_storyboard_review.py::test_the_same_fault_is_noted_once
- At most two questions are asked. Test: tests/test_storyboard_review.py::test_at_most_two_questions
- One view is never held for long where the camera may move. Test: tests/test_storyboard_review.py::test_a_long_view_gets_a_slow_move
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from .. import broll
from ..cold_open import points_back
from ..phrases import is_function
from ..util import log
from . import board, promise
from .board import Plan
from .propose import NEEDS_MOST, Story, _obj, _text, mend, no_numbers, sentence_case, unsupported

ROUNDS, MISSES, QUESTIONS_MOST = 12, 4, 2
FACELESS_S = 20.0  # somebody who tells something should be seen at least this often
SAME_VIEW_S = 25.0  # one unchanged picture for longer than this is a fault
FLASH_S = 1.6  # a spoken beat shorter than this is gone before it is heard

CHECKS = {
    "promise": "the title names something true that a stranger wants to know, the first beats lead to it and the video keeps it",
    "opening": "the first line makes somebody want the next one, and makes sense with nothing before it",
    "one point": "there is one clear point and every part serves it",
    "earns its place": "every beat adds something new; take it out and the video would lose something",
    "repeats": "nothing is said twice, nothing rambles",
    "order": "each beat builds on the one before; nothing is used before it is explained, and every answer has its question before it",
    "pictures": "the picture changes for a reason and shows exactly what is being said, no more and no less",
    "missing shots": "the shots asked for are the right ones, few, and somebody could go and film them",
    "joins and cards": "joins and music serve the moment; no title, end or chapter card and no text on the picture unless the maker asked",
    "ending": "the last picture and the last sentence close the story; it does not just stop",
    "house style": "it does what the maker asked for",
    "truth": "nothing is distorted, taken out of its context or missing a condition that belongs to it",
}
LOOK_FIXES = ("drop", "restore", "open_on", "end_on", "move", "retitle", "none")  # without speech there are no words to work on
FIXES = (
    "drop",
    "restore",
    "open_on",
    "end_on",
    "move",
    "split",
    "join_beats",
    "picture",
    "remove_text",
    "retitle",
    "ask",
    "none",
)


# ------------------------------------------------------------------------------------------------- what code can see
def faults(story: Story, plan: Plan) -> list[dict]:
    """``{check, beat, what, weight}`` for every fault code can prove, worst first. ``beat`` counts from 1."""
    by_n = story.by_n
    groups = board.group(by_n, plan)
    out: list[dict] = []

    def add(check: str, beat: int, what: str, weight: float = 1.0) -> None:
        out.append({"check": check, "beat": beat, "what": what, "weight": weight})

    if not groups:
        return [{"check": "one point", "beat": 0, "what": "nothing is left", "weight": 100.0}]
    text = [" ".join(by_n[n]["text"] for n in g) for g in groups]
    if problem := promise.mismatch(story, plan):
        add("promise", 1, problem, 1.0)
    speech = story.speech
    if text[0]:
        line = board._opening(text[0], board.no_starts([by_n[n] for n in groups[0]]))[0]
        first = by_n[groups[0][0]]
        toks = [t for t in (broll.norm(w) for w in line.split()) if t]
        if not first["first"] and not promise.stands(by_n, first.get("again") or first["n"]):
            add("opening", 1, "the first line begins in the middle of a sentence", 2.0)
        if why := points_back(toks[:12], line):
            add("opening", 1, f"the first line needs something before it: it {why}", 0.8)
    if not by_n[groups[-1][-1]]["last"]:
        add("ending", len(groups), "the last line stops in the middle of a sentence", 3.0)
    where: dict[Any, tuple[int, int]] = {}  # sentence -> (beat, unit) of its last part so far
    at = 0
    for i, g in enumerate(groups, 1):
        for n in g:
            at += 1
            key = by_n[n]["sentence"]
            if key is not None and key in where and where[key][1] != at - 1:
                add("order", i, f"a sentence is torn apart: its beginning plays in beat {where[key][0]}", 2.0)
            where[key] = (i, at)
    row = [(i, n) for i, g in enumerate(groups, 1) for n in g]
    plays = {n: i for i, n in row}
    for (_, a), (i, n) in zip(row, row[1:]):
        if a != n - 1 and plays.get(n - 1, i) != i and by_n[n]["file"] == by_n[n - 1]["file"] and promise.leans(by_n[n]["text"]):
            add("order", i, f"it leans on what is said in beat {plays[n - 1]} and does not follow it", 1.0)
    said: list[tuple[int, set[tuple[str, ...]]]] = []
    for i, (g, t) in enumerate(zip(groups, text), 1):
        length = board._length(by_n, g)
        if t and length < FLASH_S:
            add("earns its place", i, f"it is over after {length:.1f} s", 1.0)
        words = [w for w in (broll.norm(x) for x in t.split()) if w and not is_function(w)]
        runs = {tuple(words[k : k + 3]) for k in range(len(words) - 2)}
        for j, other in said:
            if (
                not any(by_n[n].get("again") for n in groups[j - 1])
                and runs
                and len(runs & other) >= max(1, 0.34 * min(len(runs), len(other)))
            ):
                add("repeats", i, f"it says what beat {j} already said", 1.5)
        said.append((i, runs))
        for a, b in zip(g, g[1:]):
            if (
                b != a + 1
                and not (by_n[a]["last"] and by_n[b]["first"])
                and any(by_n[n]["flag"] is None for n in range(a + 1, b))
            ):
                add("truth", i, f'words are missing inside a sentence after "{by_n[a]["text"][-40:]}"', 1.0)
    same, since = 0.0, 1
    for i, g in enumerate(groups, 1):
        note = plan.notes.get(g[0], {})
        shot = by_n[g[0]]["shot"]
        changed = note.get("seen") or note.get("push") or note.get("cards") or (i > 1 and shot != by_n[groups[i - 2][0]]["shot"])
        if changed:
            same, since = 0.0, i
        same += board._length(by_n, g)
        if speech and same > SAME_VIEW_S:
            add("pictures", since, f"the same picture for {same:.0f} s, from beat {since} to beat {i}", 1.0)
            same, since = 0.0, i + 1
    away, start = 0.0, 1
    talks = any((s["face"] or 0) >= 0.5 for r in story.look["files"] if r["role"] == "talk" for s in r["shots"])
    for i, g in enumerate(groups, 1):
        shown = plan.notes.get(g[0], {}).get("seen") or {}
        length = board._length(by_n, g)
        if shown.get("kind") in ("clip", "still") and shown.get("hold", length) >= length - 1.0:
            start = start if away else i
            away += length
        else:
            away = 0.0
        if talks and away > FACELESS_S:
            add("pictures", start, f"nobody is seen speaking for {away:.0f} s, from beat {start} to beat {i}", 1.2)
            away = 0.0
    if not speech:
        shots = [by_n[g[0]]["shot"] for g in groups]
        for i, s in enumerate(shots[1:], 2):
            if s in shots[: i - 1]:
                add("repeats", i, f"it is the same picture as beat {shots.index(s) + 1}", 3.5)  # worse than a short video
    for i, g in enumerate(groups, 1):
        for card in plan.notes.get(g[0], {}).get("cards", []):
            if card["kind"] not in story.cards:
                add("joins and cards", i, f'nobody asked for the card "{card["text"]}"', 2.0)
    needs = [i for i, g in enumerate(groups, 1) if (plan.notes.get(g[0], {}).get("seen") or {}).get("kind") == "missing"]
    if len(needs) > NEEDS_MOST:
        add("missing shots", needs[-1], f"{len(needs)} shots asked for are too many", 1.0)
    target = story.target()
    total = sum(board._length(by_n, g) for g in groups)
    there = sum(u["s"] for u in story.recorded if u["flag"] is None)  # nobody can fill a minute with half a minute
    if target and not 0.7 * min(target, there) <= total <= 1.3 * target:
        add("house style", 0, f"{total:.0f} s long, and about {target:.0f} s were wanted", 2.0)
    if whys := [i for i, g in enumerate(groups, 1) if not (plan.notes.get(g[0], {}).get("why") or story.loud(g[0]))]:
        add("earns its place", whys[0], f"{len(whys)} beats give no reason", 0.3 * len(whys))
    return sorted(out, key=lambda f: -f["weight"])


def weight(story: Story, plan: Plan) -> float:
    """How much is provably wrong. Missing reasons do not count: they are written anew after a repair."""
    return round(sum(f["weight"] for f in faults(story, plan) if "give no reason" not in f["what"]), 2)


def tidy(story: Story, plan: Plan) -> list[dict]:
    """Repairs that need no opinion: a flash of a beat joins its neighbour."""
    done = []
    for _ in range(20):
        groups = board.group(story.by_n, plan)
        hit = None
        for k, g in enumerate(groups):
            if not story.by_n[g[0]]["text"] or board._length(story.by_n, g) >= FLASH_S:
                continue
            for a, b in ((k, k + 1), (k - 1, k)):  # it leads into what comes next, or closes what came before
                if a < 0 or b >= len(groups):
                    continue
                both = [*groups[a], *groups[b]]
                if not all(story.by_n[n]["text"] for n in both):
                    continue
                one_file = len({story.by_n[n]["file"] for n in both}) == 1
                if one_file and both == sorted(both) and board._length(story.by_n, both) <= board.BEAT_GOOD_S:
                    hit = (k, a, b)
                    break
            if hit:
                break
        if hit is None:
            break
        k, a, b = hit
        done.append({"check": "earns its place", "beat": k + 1, "what": "it was over before it could be heard",
                     "did": f"joined beats {a + 1} and {b + 1}", "kept": True, "by": "rules"})  # fmt: skip
        merge(plan, groups[a][0], groups[b][0])
    return done


def merge(plan: Plan, first: int, second: int) -> None:
    """Two neighbouring beats become one; what the longer-lived first one lacks comes from the second."""
    gone = plan.notes.pop(second, {})
    plan.starts.discard(second)
    note = plan.notes.setdefault(first, {})
    for key, value in gone.items():
        note.setdefault(key, value)
    if second in plan.chapters:
        plan.chapters.setdefault(first, plan.chapters.pop(second))


# -------------------------------------------------------------------------------------------------------- the repairs
def _beside_its_own(by_n: dict[int, dict], order: list[int], out: dict, n: int) -> list[int]:
    """Where a shot that comes back goes: next to its nearest neighbour from the same recording, never past the ending."""
    kept = [m for m in order if m not in out]
    own = [m for m in kept if by_n[m]["file"] == by_n[n]["file"]]
    near = min(own, key=lambda m: abs(m - n), default=kept[-1])
    at = order.index(near) + (near < n and near != kept[-1])
    return [*order[:at], n, *order[at:]]


def repair(story: Story, plan: Plan, fault: dict) -> tuple[Plan | None, str]:
    """(the plan with the repair a look proposed, what was done) or (None, why it cannot be done)."""
    new = plan.copy()
    by_n, groups = story.by_n, board.group(story.by_n, plan)
    kind, first, last = fault["fix"], fault["first"], fault["last"]
    kept = [n for g in groups for n in g]
    span = [n for n in range(first, last + 1) if n in by_n]
    what = no_numbers(" ".join(fault["what"].split()).rstrip("."))
    if story.unconfirmed(what):
        what = "left out of this sequence"
    if kind in ("drop", "restore") and not span:
        return None, "there are no such parts"
    if kind == "drop":
        gone = [n for n in span if n in kept and not story.loud(n)]
        if not gone and any(n in kept for n in span):
            return None, "what is so loud there belongs in the video"
        if not gone:
            return None, "those parts are out already"
        if sum(by_n[n]["s"] for n in gone) > 0.35 * sum(by_n[n]["s"] for n in kept):
            return None, "too much would go at once"
        new.drop |= dict.fromkeys(gone, what)
        promise.moved_for_good(story, new)
        did = f'left out "{_short(by_n, gone)}"'
    elif kind == "restore":
        back = [n for n in span if n in new.drop and by_n[n]["flag"] is None]
        if not back:
            return None, "those parts are in already, or cannot be used"
        if by_n[span[0]]["text"] and min(back) < (plan.opening or 0) and not by_n[kept[0]].get("again"):
            return None, "the video starts after that on purpose"
        for n in back:
            if not by_n[n]["text"]:
                new.order = _beside_its_own(by_n, [m for m in new.order if m != n], new.drop, n)
            new.drop.pop(n)
        did = f'brought back "{_short(by_n, back)}"'
    elif kind == "open_on":
        if first not in by_n or by_n[first]["flag"]:
            return None, "there is no such part to open on"
        if first == kept[0]:
            return None, "it opens there already"
        if by_n[first]["text"]:
            if first not in better_openings(story, plan):
                return None, "that line holds no more of the promise than this one"
            rows = [n for n in kept if not by_n[n].get("again")]
            spare = sum(by_n[n]["s"] for n in rows) - story.least(
                sum(u["s"] for u in story.recorded if not u["flag"]), story.target()
            )
            new.drop.pop(first, None)
            if not (way := promise.ways(story, new, spare).get(first)):
                return None, "that line needs the words before or after it"
            promise.open_with(story, new, way)
        else:
            new.drop.pop(first, None)
            new.order = [first, *(n for n in new.order if n != first)]
        did = f'opens on "{_short(by_n, [first])}"'
    elif kind == "end_on":
        if first not in by_n or by_n[first]["flag"] or not by_n[first]["last"]:
            return None, "that part does not close a sentence"
        if first == kept[-1]:
            return None, "it ends there already"
        new.drop.pop(first, None)
        if not by_n[first]["text"]:  # a picture has no place in a sentence: it can simply go last
            new.order = [*(n for n in new.order if n != first), first]
        order = [n for n in new.order if n not in new.drop]
        if first not in order:
            return None, "there is no such part to end on"
        after = order[order.index(first) + 1 :]
        if any(story.loud(n) for n in after):
            return None, "what is so loud after it belongs in the video"
        if by_n[first].get("no_end"):
            return None, board.NO_END
        if sum(by_n[n]["s"] for n in after) > 0.25 * sum(by_n[n]["s"] for n in order):
            return None, "too much would be lost after it"
        new.drop |= dict.fromkeys(after, "the ending is stronger one line earlier")
        did = f'ends on "{_short(by_n, [first])}"'
    elif kind == "retitle":
        title = sentence_case(" ".join(fault["say"].split()).strip(' ."'), story.source())
        if not title or title.casefold() == plan.title.casefold():
            return None, "that is its title"
        if why := promise.title_problem(story, title):
            return None, f'"{title}" cannot be the title: {why}'
        if (why := promise.mismatch(story, plan, title)) and not promise.mismatch(story, plan):
            return None, why
        new.alternative_titles = [t for t in [plan.title, *plan.alternative_titles] if t and t != title][:2]
        new.title, did = title, f'called "{title}"'
    else:
        if not 1 <= fault["beat"] <= len(groups):
            return None, "there is no such beat"
        part = groups[fault["beat"] - 1]
        note = new.notes.setdefault(part[0], {})
        if kind == "move":
            if not 0 <= fault["after"] <= len(groups) or fault["after"] in (fault["beat"], fault["beat"] - 1):
                return None, "that is where it is"
            rest = [g for g in groups if g is not part]
            at = fault["after"] - (fault["after"] > fault["beat"])
            rows = [*rest[:at], part, *rest[at:]]
            flat = [n for g in rows for n in g]
            new.order = [*flat, *(n for n in new.order if n not in set(flat))]
            did = f'moved "{_short(by_n, part)}" ' + (f"after beat {fault['after']}" if fault["after"] else "to the start")
        elif kind == "split":
            if first not in part[1:]:
                return None, "there is nothing to split there"
            new.starts.add(first)
            did = f'a new beat begins at "{_short(by_n, [first])}"'
        elif kind == "join_beats":
            if fault["beat"] >= len(groups):
                return None, "it is the last beat"
            nxt = groups[fault["beat"]]
            if part[-1] >= nxt[0]:
                return None, "those lines play in a different order"
            if story.loud(part[0]) or story.loud(nxt[0]):
                return None, "the loud moment is a beat of its own"
            if board._length(by_n, [*part, *nxt]) > board.BEAT_MAX_S or by_n[nxt[0]]["file"] != by_n[part[0]]["file"]:
                return None, "together they would be too long"
            merge(new, part[0], nxt[0])
            did = f"joined beats {fault['beat']} and {fault['beat'] + 1}"
        elif kind == "remove_text":
            if not note.pop("cards", None):
                return None, "there are no words on the screen there"
            did = "took the words off the screen"
        elif kind == "picture":
            old = note.pop("seen", None)
            if old and "your profile" in old.get("why", ""):
                return None, "the profile puts that clip there"
            if old and old["kind"] == "missing" and fault["picture"] != "missing":
                return None, "the maker is asked for that shot; without it the recording is shown anyway"
            held = len(story.refused)
            if not story.set_picture(
                new, part, fault["picture"], fault["from_word"], fault["say"], story.options(), story.source()
            ):
                return None, story.refused[held:][-1] if story.refused[held:] else "that picture does not fit"
            if note.get("seen") == old:
                return None, "that is what it shows already"
            seen = note.get("seen")
            did = (
                ("asks for " + seen["say"] if seen["kind"] == "missing" else "shows " + seen["file"])
                if seen
                else "shows what was filmed"
            )
        else:
            return None, "no repair"
    told = mend(new, story.units)
    if kind == "drop" and told:
        return None, told[0]
    if kind in ("drop", "restore", "open_on", "end_on"):
        _keep_starts(by_n, plan, new)
    story.settle(new)
    changed = board.group(by_n, new)
    if (
        kind != "open_on"
        and changed
        and by_n[kept[0]]["text"]
        and changed[0][0] != kept[0]
        and promise.leans(by_n[changed[0][0]]["text"])
    ):
        return None, "the opening needs the words before it"
    if changed == groups and new.notes == plan.notes and new.title == plan.title:
        return None, "it changes nothing"
    return new, did


def better_openings(story: Story, plan: Plan) -> list[int]:
    """The openings were compared once, on their own. Later only a line that holds more of the promise may take over."""
    groups = board.group(story.by_n, plan)
    line = [n for n in groups[0] if story.by_n[n]["sentence"] == story.by_n[groups[0][0]]["sentence"]] if groups else []
    now_ = promise.carries(story, plan, line)
    found = promise.ways(story, plan, float("inf"))
    return [n for n, w in found.items() if not plan.promise or promise.carries(story, plan, w["units"]) > now_]


def _keep_starts(by_n: dict[int, dict], old: Plan, new: Plan) -> None:
    """A beat that lost its first part keeps its title and picture; parts brought back join the beat they belong to."""
    for g in board.group(by_n, old):
        left = [n for n in g if n not in new.drop]
        if left and left[0] != g[0]:
            new.starts.add(left[0])
            if g[0] in new.notes:
                note = new.notes.pop(g[0])
                note.pop("why", None)  # it was written for the words that went
                new.notes.setdefault(left[0], note)
            if g[0] in new.chapters:
                new.chapters.setdefault(left[0], new.chapters.pop(g[0]))
    row = [n for n in new.order if n not in new.drop]
    was = {n for n in old.order if n not in old.drop}
    for a, n in zip([None, *row], row):
        if n not in was and (a is None or by_n[a]["last"] or a + 1 != n):
            new.starts.add(n)


def _short(by_n: dict[int, dict], part: list[int]) -> str:
    text = " ".join(by_n[n]["text"] for n in part).strip() or f"{by_n[part[0]]['file']} {board.clock_text(by_n[part[0]]['t0'])}"
    return text if len(text) <= 60 else text[:57].rsplit(" ", 1)[0] + " ..."


# --------------------------------------------------------------------------------------------------- the second look
def board_text(story: Story, plan: Plan) -> str:
    """The storyboard as the second look gets it: what is heard, seen and written on the picture, and no reasons."""
    rows = [f"Title: {plan.title}"] if plan.title else []
    shots = {s["n"]: s for r in story.look["files"] for s in r["shots"]}
    if not story.speech:
        shots = {n: dict(s, shows=board.visible(s)) for n, s in shots.items()}
    files = {r["name"]: r for r in story.look["files"]}
    before = None
    for i, g in enumerate(board.group(story.by_n, plan), 1):
        us = [story.by_n[n] for n in g]
        note = plan.notes.get(g[0], {})
        length = board._length(story.by_n, g)
        seen = board.seen(note.get("seen"), us, shots, files, length)
        text = board.spell(" ".join(u["text"] for u in us), plan.spelling)
        ids = [story.by_n[n].get("again") or n for n in g]
        text = board._opening(text, board.no_starts(us))[0] if i == 1 else text  # as it will be heard
        parts = f"part {ids[0]}" if len(g) == 1 else "parts " + ", ".join(map(str, ids))
        parts += ", plays first here and again in its place" if us[0].get("again") else ""
        rows.append(f"{i}. ({length:.0f} s, {parts})" + (f' heard: "{text}"' if text else ""))
        rows.append("   seen: " + board.seen_text(seen, before).replace("\n", "; "))
        if note.get("cards"):
            rows.append("   on the screen: " + " / ".join(c["text"] for c in note["cards"]))
        before = seen
    return "\n".join(rows)


LOOK_TASK = """You did not make this storyboard. Read it as somebody with little time who may stop watching at any \
second, and who also knows everything that was recorded. Check it against this list:
{checks}

Name the ONE fault that hurts the video most and one repair for it. Faults must be concrete: which words or which \
picture, and why that is wrong here. Do not name a fault for the sake of it: if nothing would make the video clearly \
better, answer fix "none". Do not repeat these, they were tried and did not help:
{tried}

The repairs, and what they need (fill the rest with 0 and ""):
- drop: leave out parts first..last.   - restore: bring back parts first..last from the parts left out.
- open_on: part first becomes the opening; only these can: {openers}.   - end_on: part first becomes the ending.
- move: beat goes to the place after beat "after" (0 = the start).   - split: a new beat begins at part first.
- retitle: say = a better title, 3 to 9 words, that names the thing itself and fits the first line.
- join_beats: beat and the next one become one.   - remove_text: no words on the screen in that beat.
- picture: show another picture over beat: picture = "filmed", a code from the list, or "missing" with say = the shot to \
film; from_word = the word it starts on.
- ask: something is missing that is nowhere in the recordings and only the maker knows or has: say = one short question to him \
or her with a question mark, using "you", never "he" or "she".
"what" says the fault in at most 20 plain words."""


def second_look(story: Story, plan: Plan, tried: list[str], closed: set[str], hint: str = "") -> dict | None:
    """``closed``: points of the list whose last repair did not help; they come back once something else got better.
    ``hint``: what somebody who saw it for the first time stumbled over."""
    ids = [u["n"] for u in story.recorded]
    options = story.options()
    n = {"type": "integer", "minimum": 0, "maximum": ids[-1]}
    count = len(board.group(story.by_n, plan))
    beat = {"type": "integer", "minimum": 0, "maximum": count}
    schema = _obj(
        check={"enum": [k for k in CHECKS if k not in closed]}, beat=beat, what=_text(160), fix={"enum": list(FIXES if story.speech else LOOK_FIXES)}, first=n, last=n, after=beat,
        picture={"enum": ["", "filmed", "missing", *options]}, from_word=_text(30), say=_text(160),
    )  # fmt: skip
    other = "\n".join(f"{k}: {v['says']} ({v['length']:.0f} s)" for k, v in options.items()) or "none"
    checks = "\n".join(f"- {k}: {v}" for k, v in CHECKS.items() if k not in closed)
    out = [u for u in story.recorded if u["n"] in plan.drop]
    openers = better_openings(story, plan) if story.speech else ids
    user = (
        f"{story.brief()}\n\nEverything that was recorded, in numbered parts:\n{story.parts_text(story.units)}\n\n"
        f"Other pictures there are:\n{other}\n\nThe point it should make: {plan.point or 'not decided'}\n\n"
        f"The storyboard:\n{board_text(story, plan)}\n\nParts left out: {', '.join(str(u['n']) for u in out) or 'none'}\n\n"
        + (f"Somebody who saw it for the first time stumbled here:\n{hint}\n\n" if hint else "")
        + LOOK_TASK.format(
            checks=checks,
            openers=", ".join(map(str, openers)) or "none",
            tried="\n".join(f"- {t}" for t in tried[-8:]) or "- nothing yet",
        )
    )
    return story.ask("second look", user, schema, most=400)


def prefers(story: Story, old: Plan, new: Plan) -> bool | None:
    """Whether the new storyboard is the better one: asked twice, each shown first once, never told which is new.
    None when the two answers disagree or none came."""
    votes = []
    lines = {id(p): board_text(story, p).split("\n") for p in (old, new)}
    bare = {k: {x.split(". ", 1)[-1] for x in v} for k, v in lines.items()}  # a beat that only got another number is the same
    only = {id(p): [x for x in lines[id(p)] if x.split(". ", 1)[-1] not in bare[id(q)]] for p, q in ((old, new), (new, old))}
    for flip in (False, True):
        a, b = (new, old) if flip else (old, new)
        user = (
            f"{story.brief()}\n\nEverything that was recorded:\n{story.parts_text(story.units)}\n\nTwo storyboards for the same "
            f"video.\n\nSTORYBOARD A\n{board_text(story, a)}\n\nSTORYBOARD B\n{board_text(story, b)}\n\nOnly in A:\n"
            + ("\n".join(only[id(a)]) or "(nothing; the order or the parts left out differ)")
            + "\n\nOnly in B:\n"
            + ("\n".join(only[id(b)]) or "(nothing; the order or the parts left out differ)")
            + "\n\nSHOT NEEDED is a shot the maker is asked for: judge as if he had it. Think of somebody who sees only the finished video and never this page. Where A and B differ: which one "
            "would he rather go on watching, understand better, and be told the truth by? First one short sentence about what "
            'the difference does to him, then decide: "A", "B", or "same" when he would not notice.'
        )
        got = story.ask("comparison", user, _obj(difference=_text(160), better={"enum": ["A", "B", "same"]}), most=150)
        if got is None or got["better"] == "same":
            votes.append(None)
        else:
            votes.append((got["better"] == "A") == flip)
        if got:
            log(
                f"storyboard: {'the new one' if votes[-1] else 'no gain' if votes[-1] is None else 'the old one'}: {got['difference']}"
            )
        if votes[0] is False:  # the old one won already: a second vote cannot make the new one the clear winner
            return False
    return votes[0] if votes[0] == votes[1] else None


# --------------------------------------------------------------------------------------------------------- the loop
def askable(story: Story, ask: str) -> bool:
    """Whether the maker can answer this: a question to him or her, about something in the recordings."""
    about_you = not re.search(r"\b(he|she|his|her|him|the speaker)\b", ask, re.I)
    return ask.endswith("?") and len(ask) > 12 and about_you and not unsupported(ask, story.source())


def vary(story: Story, plan: Plan) -> None:
    """One face or view for too long gets a slow move closer in the middle, where nothing better can be shown."""
    if not story.speech or story.prof.get("moves.enabled", True) is False:
        return
    for _ in range(12):
        fault = next((f for f in faults(story, plan) if f["what"].startswith("the same picture for")), None)
        if fault is None:
            return
        groups = board.group(story.by_n, plan)
        first, at = fault["beat"] - 1, 0.0
        for g in groups[first + 1 :]:
            at += board._length(story.by_n, g)
            if at >= SAME_VIEW_S / 3 or g is groups[-1]:
                plan.notes.setdefault(g[0], {})["push"] = True
                break
        else:
            return


def improve(
    story: Story,
    plan: Plan,
    document: Callable[..., dict],
    maker: Any,
    *,
    looks: int = ROUNDS,
    hint: str = "",
    wins: Callable[[Plan, Plan], bool] | None = None,
) -> dict:
    """Look, repair, compare, keep the better one; every kept repair is an event with the new document. This is the round of a
    small model (``rounds``): one fault and one repair in each question. ``hint``: what its readers found; ``wins``: whether
    the second plan is the better one, when somebody else than ``prefers`` is to say it."""
    named = wins or (lambda old, new: True)  # a title that does not fit is a fault code can prove
    wins = wins or (lambda old, new: prefers(story, old, new) is True)
    if plan.waiting:
        return document(plan)
    started = time.monotonic()
    found = tidy(story, plan)
    asks: list[str] = []
    tried: list[str] = []

    def doc() -> dict:
        return document(plan, review=found, questions=questions(story, plan, asks))

    if found:
        maker.tell("improved", fault=found[-1], board=maker.write(doc()))
    plan = _reasons(story, plan)
    misses, closed = 0, set()
    turned_down: set[tuple] = set()
    for _ in range(looks):
        if misses >= MISSES:
            break
        got = second_look(story, plan, tried, closed, hint)
        if got is None or got["fix"] == "none":
            break
        row = {"check": got["check"], "beat": got["beat"], "what": got["what"], "fix": got["fix"], "kept": False, "by": "model"}
        if got["fix"] == "ask":
            ask = " ".join(got["say"].split())
            if askable(story, ask):
                asks.append(ask)
                row["did"] = "asks you"
            else:
                row["did"] = "the question was not one you could answer"
            misses += 1
            closed.add(got["check"])
            tried.append(f"{got['what']} (the maker is asked)")
            found.append(row)
            continue
        same = tuple(got[k] for k in ("fix", "beat", "first", "last", "after", "picture"))
        new, did = (None, "that was tried already") if same in turned_down else repair(story, plan, got)
        row["did"] = did
        if new is not None:
            tidy(story, new)
            a, b = weight(story, plan), weight(story, new)
            if b > a + 1.0:
                row["did"] = f"{did}: not kept, it makes a new fault ({faults(story, new)[0]['what']})"
            else:
                row["kept"] = wins(plan, new)
                if not row["kept"]:
                    row["did"] = f"{did}: not kept, it was no better"
        found.append(row)
        tried.append(f"{got['fix']} at beat {got['beat']} ({got['what']}): {row['did']}")
        if row["kept"]:
            plan, misses = new, 0
            closed.clear()
            row["at"] = round(time.monotonic() - maker.reader.started, 2)
            maker.tell("improved", fault=row, board=maker.write(doc()))
        else:
            misses += 1
            turned_down.add(same)
            closed.add(got["check"])
            maker.tell("checked", fault=row)
    plan = _reasons(story, _reasons(story, story.apply_house(plan)))  # what is still bare gets one more try
    plan = _pair(story, plan, found, named)
    found += [dict(f, kept=False, by="rules", did="still open") for f in faults(story, plan)]
    maker.seconds["improving"] = round(time.monotonic() - started, 2)
    found[:] = _once(found)
    return doc()


def _once(found: list[dict]) -> list[dict]:
    """Every fault once: what was seen again and again is written down with what came of it last."""
    last = {(f["check"], f["what"].casefold().rstrip(".")): f for f in sorted(found, key=lambda f: f["kept"])}
    return [f for f in found if any(f is x for x in last.values())]


def _pair(story: Story, plan: Plan, found: list[dict], wins: Callable[[Plan, Plan], bool]) -> Plan:
    """The title and the opening still do not fit: another title for the video as it is now, if that mends it."""
    problem = promise.mismatch(story, plan)
    if not problem:
        return plan
    new = plan.copy()
    promise.name(story, new, {"what": plan.promise or plan.point})
    better = not promise.mismatch(story, new) and wins(plan, new)
    found.append({"check": "promise", "beat": 1, "what": problem, "by": "rules", "kept": better,
                  "did": f'called "{new.title}"' if better else "no other title fits better"})  # fmt: skip
    return new if better else plan


def _reasons(story: Story, plan: Plan) -> Plan:
    """Beats that lost or never had a reason get one, written for the words they hold now."""
    from .propose import plainly, text_problem  # noqa: PLC0415

    groups = board.group(story.by_n, plan)
    bare = [i for i, g in enumerate(groups, 1) if not all(plan.notes.get(g[0], {}).get(k) for k in ("why", "title"))]
    if not bare:
        return plan
    lines = "\n".join(story.beat_line(i, g, plan) for i, g in enumerate(groups, 1))
    starts = {"starts": _text(40)} if story.speech else {}
    rows = _obj(beat={"enum": bare}, **starts, title=_text(44), why=_text(120))
    user = (
        f"{story.brief()}\nThe point of the video: {plan.point}\n\nThe video, beat by beat:\n{lines}\n\nFor beats "
        f"{', '.join(map(str, bare))} {'copy the first three words (starts) and ' if starts else ''}write a title (2 to 5 words, naming the thing itself) and why the beat is there: one "
        "plain sentence of at most 16 words on what it is good for here: what we learn, feel or finally see. Name the thing. Not "
        '"He says that ...": that only tells the line again. No word about editing, no number or name '
        "that is not in the beat."
    )
    if turned_down := [r for r in story.refused if r.startswith("the reason")][-6:]:
        user += "\nThese were turned down; write something else, about the thing itself:\n" + "\n".join(
            f"- {r}" for r in turned_down
        )
    got = story.ask(
        "reasons", user, _obj(beats={"type": "array", "maxItems": len(bare), "items": rows}), most=100 + 80 * len(bare)
    )
    new, source = plan.copy(), story.source()
    for row in story.on_their_beat(
        (got or {}).get("beats", []), groups, bare
    ):  # a reason that only retells the line may stand here: it is the second try
        note = new.notes.setdefault(groups[row["beat"] - 1][0], {})
        if not note.get("title"):
            story.set_title(new, groups[row["beat"] - 1][0], row["title"], source)
        why = plainly(" ".join(row["why"].split()))
        if not note.get("why"):
            if bad := text_problem(why, source, 120) or story.overclaims(why) or story.unconfirmed(why):
                story.refuse(f'the reason "{why}": {bad}')
            else:
                note["why"] = why
    return new


def questions(story: Story, plan: Plan, asks: list[str], first: bool = False) -> list[dict]:
    """What only the person can settle: the shots that are wanted come first, then what the second look asked. ``first``: the
    other way round, when an answer would mend what is still weak."""
    out = []
    if plan.waiting:
        return [board.waiting_question(plan)]
    for i, g in enumerate(board.group(story.by_n, plan), 1):
        seen = plan.notes.get(g[0], {}).get("seen") or {}
        if seen.get("kind") == "missing" and len(out) < QUESTIONS_MOST:
            say = seen["say"][:1].lower() + seen["say"][1:]
            out.append({"beat": i, "ask": f"Do you have this shot, or can you film it: {say}?"})
    asked = [{"beat": 0, "ask": a} for a in dict.fromkeys(asks)]
    return ([*asked, *out] if first else [*out, *asked])[:QUESTIONS_MOST]


__all__ = ["CHECKS", "faults", "improve", "prefers", "repair", "second_look", "tidy"]
