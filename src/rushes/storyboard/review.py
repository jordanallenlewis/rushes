"""Compare whole ideas, then review the best one again after each winning change.

A viewer sees only the finished sequence. The editor, fact checker and (with permission)
picture reviewer work independently. Code checks repairs before a blind vote in both orders.

Invariants:
- A repair that code refuses, or that the comparison does not prefer, leaves the storyboard as it was. Test: tests/test_storyboard_review.py::test_a_worse_board_is_not_kept
- The second look never sees the reasons of the first. Test: tests/test_storyboard_review.py::test_the_second_look_does_not_see_the_reasons
- A clean round must cover the version handed over. Test: tests/test_storyboard_ideas.py::test_last_win_needs_another_round
- A title and an opening that do not fit are mended as a pair, and the title never becomes raw speech. Test: tests/test_storyboard_review.py::test_a_title_that_does_not_fit_gets_another_title
- The same fault is written down once. Test: tests/test_storyboard_review.py::test_the_same_fault_is_noted_once
- At most two questions are asked. Test: tests/test_storyboard_review.py::test_at_most_two_questions
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from typing import Any

from .. import broll
from ..phrases import is_function
from . import board, eyes, fit_length, ideas, promise
from .board import Plan
from .propose import NEEDS_MOST, Story, _obj, _text, mend, no_numbers, sentence_case, unsupported

QUESTIONS_MOST = 2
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
        if not first["first"] and not promise.stands(by_n, first.get("again") or first["n"]):
            add("opening", 1, "the first line begins in the middle of a sentence", 2.0)
        if why := promise.leans(line):
            add("opening", 1, f"the first line needs something before it: it {why}", 0.8)
    if eyes.INTRO.search(text[0][:100]):
        add("opening", 1, "a greeting or sound check delays the point")
    if eyes.OUTRO.search(text[-1]):
        add("ending", len(groups), "the closing words trail on after the story has ended")
    if by_n[groups[-1][-1]].get("no_end"):
        add("ending", len(groups), board.NO_END)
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
        if by_n[first]["text"] and min(back) < (plan.opening or 0) and not by_n[kept[0]].get("again"):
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


FIX_TASK = """Repair this concrete fault in the finished video: {fault}
Use rebuild to replace the point or change several passages. Do not repeat a failed repair: {tried}.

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
"""


def _fix(story: Story, plan: Plan, fault: dict, tried: list[str]) -> dict | None:
    """Only the repairer sees earlier attempts. Reviewers start from the video every time."""
    options = story.options()
    n = {"type": "integer", "minimum": 0, "maximum": story.recorded[-1]["n"]}
    beat = {"type": "integer", "minimum": 0, "maximum": len(board.group(story.by_n, plan))}
    schema = _obj(
        fix={"enum": ["rebuild", *(FIXES if story.speech else LOOK_FIXES)]},
        first=n,
        last=n,
        after=beat,
        picture={"enum": ["", "filmed", "missing", *options]},
        from_word=_text(30),
        say=_text(160),
    )
    other = "\n".join(f"{k}: {v['says']}" for k, v in options.items())
    openers = better_openings(story, plan) if story.speech else list(story.by_n)
    request = f"beat {fault['beat']}, {fault['what']}"
    task = FIX_TASK.format(fault=request, openers=", ".join(map(str, openers)) or "none", tried=", ".join(tried[-4:]) or "none")
    material = "" if story.small else story.material()
    user = f"{material}\n{board_text(story, plan)}\nOther pictures:\n{other}\n{task}"
    return story.ask("repair", user, schema, most=200)


def prefers(story: Story, old: Plan, new: Plan) -> bool | None:
    return eyes.compare(story, *(board.lay_out(story.look, story.units, p, story.prof) for p in (old, new)), True)


def _safe(story: Story, old: Plan, new: Plan) -> bool:
    """No vote can overrule the recording, protected moments or the requested length."""
    if not board.group(story.by_n, new) or fit_length.leaves(old, new, story.by_n, story.target()):
        return False
    if any(story.loud(n) for n in new.drop.keys() - old.drop.keys()) or story.mend(new.copy()):
        return False
    if any(f["check"] in ("truth", "order", "joins and cards") for f in faults(story, new)):
        return False
    return weight(story, new) <= weight(story, old) + 1


def _keeps_opening(story: Story, old: dict, new: dict) -> bool:
    """The rules can rank two openings, but cannot tell whether moving the first point changes its meaning."""

    def first_point(doc: dict) -> int | None:
        return next((n for b in doc["beats"] for n in b["units"] if not eyes.greeting(story.by_n[n]["text"])), None)

    if first_point(old) == first_point(new):
        return True
    reason = "The opening stayed because moving it could change the meaning."
    if reason not in story.refused:
        story.refuse(reason)
    return False


def choose(story: Story, sketch: Plan, first: Plan, document: Callable[..., dict], maker: Any, current: dict) -> dict:
    """Round robin. Even the winner must have beaten the board already on the page."""
    restarting = bool(current["made"].get("source"))
    maker.tell("reviewing", doing="Trying different openings and storylines")
    plans = ideas.drafts(story, sketch, first, model=bool(story.who or story.no_room))
    model = bool(story.who)
    count = len(plans)
    incumbent = ideas.resume(story, current) if restarting else sketch
    if restarting and not model and incumbent.by == "model":
        # Losing a connection cannot silently replace a reviewed film with a rules pass.
        weak = [*current["made"].get("weak", []), "No model answered. The previous version is still here."]
        current["made"].update(ready=False, weak=list(dict.fromkeys(weak)))
        return current
    docs = [document(p) for p in plans]
    held = next((i for i, d in enumerate(docs) if eyes.playback(d) == eyes.playback(current)), len(plans))
    if held == len(plans):
        plans.append(incumbent)
        docs.append(current)
    elif restarting:
        plans[held], docs[held] = incumbent, current
    for i, d in enumerate(docs):
        if i != held:
            maker.remember(d)
    maker.write(docs[held])
    maker.tell("reviewing", doing="Comparing the stories in both orders")
    wins = [set() for _ in plans]
    for i in range(len(plans)):
        for j in range(i):
            vote = eyes.compare(story, docs[j], docs[i], model)
            if vote is not None:
                winner, loser = (i, j) if vote else (j, i)
                wins[winner].add(loser)
    eligible = [
        i
        for i, p in enumerate(plans)
        if (model or _keeps_opening(story, docs[held], docs[i])) and held in wins[i] and _safe(story, incumbent, p)
    ]
    best = max([held, *eligible], key=lambda i: len(wins[i]))
    plan = plans[best]
    if best != held:
        maker.remember(docs[held])
        maker.tell("story", board=maker.write(docs[best]))
    return improve(
        story,
        plan,
        document,
        maker,
        model=model,
        alternatives=[p for p in plans if p is not plan],
        sketch=sketch,
        count=count,
        current=docs[best] if restarting and best == held else None,
    )


def _rules(story: Story, plan: Plan) -> tuple[Plan | None, dict]:
    """Try a whole trailing sign-off or a flash. Even these must win the comparison."""
    new = plan.copy()
    groups = board.group(story.by_n, new)
    ending = fit_length._sentences(new, story.by_n)
    for k, row in enumerate(ending):
        if (
            k
            and eyes.signoff(row["text"])
            and all(
                eyes.signoff(r["text"]) or re.fullmatch(r"(?:ok(?:ay)?|yeah|um)[.! ]*", r["text"], re.I) for r in ending[k + 1 :]
            )
        ):
            last = ending[k - 1]["parts"][-1]
            if story.by_n[last]["text"].endswith("?"):
                continue
            story._close(new, last, fit_length.seconds(new, story.by_n), story.target())
            if new.drop != plan.drop:
                story.settle(new)
                return new, dict(
                    check="ending",
                    beat=len(groups),
                    what="the sign-off goes on after the last point",
                    did="ended on the last point",
                    by="rules",
                )
    done = tidy(story, new)
    return (new, done[-1]) if done else (None, {})


def _repairs(
    story: Story,
    plan: Plan,
    pending: list[dict],
    tried: list[str],
    asks: list[str],
    base: Plan,
    alternatives: list[Plan],
    model: bool,
) -> Iterator[tuple[Plan | None, dict]]:
    """One loss should not hide the other readers' findings."""
    new, row = _rules(story, plan)
    if new and row["did"] not in tried:
        yield new, row
    if not model:
        return
    rebuild = None
    for fault in pending:
        if story.expired:
            return
        row = {**fault, "by": "model", "eye": fault["by"], "kept": False}
        if fault["check"] == "promise":
            new = plan.copy()
            promise.name(story, new, {"what": plan.promise or plan.point})
            if new.title and new.title != plan.title and not promise.mismatch(story, new):
                yield new, {**row, "did": f'called "{new.title}"'}
                continue
        got = _fix(story, plan, fault, tried)
        if not got or got["fix"] == "none":
            continue
        row["fix"] = got["fix"]
        if got["fix"] == "ask":
            ask = " ".join(got["say"].split())
            if (
                ask.endswith("?")
                and len(ask) > 12
                and not re.search(r"\b(he|she|his|her|him|the speaker)\b", ask, re.I)
                and not unsupported(ask, story.source())
            ):
                asks.append(ask)
            continue
        if got["fix"] == "rebuild":
            rebuild = fault
            break
        new, row["did"] = repair(story, plan, {**fault, **got})
        yield new, row

    # If none of the local fixes won, try a different story before handing a fault to the maker.
    if pending and not story.expired and (rebuild or (alternatives and not asks)):
        fault = rebuild or pending[0]
        ids = ideas.passages(story, base)
        other = "\n".join(f"{p.point}: {[n for n in p.order if n in ids and n not in p.drop]}" for p in alternatives)
        task = f"Rebuild the story to fix {fault['what']}. You can borrow from these outlines:\n{other}"
        outline = ideas.outline(story, base, task)
        new = ideas.build(story, base, outline) if outline else None
        if new:
            yield new, {**fault, "by": "model", "eye": fault["by"], "fix": "rebuild", "did": "rebuilt the story"}


def improve(
    story: Story,
    plan: Plan,
    document: Callable[..., dict],
    maker: Any,
    *,
    model: bool = True,
    alternatives: list[Plan] | None = None,
    sketch: Plan | None = None,
    count: int = 1,
    current: dict | None = None,
) -> dict:
    """Review the same board with every reader before acting on any one finding."""
    if plan.waiting:
        return document(plan)
    started = time.monotonic()
    found: list[dict] = []
    asks: list[str] = []
    tried: list[str] = []
    if model:
        plan = _reasons(story, plan)
    rounds = 0
    gaps: list[str] = []
    pending: list[dict] = []
    clean = False
    doc = current or document(plan)
    visited = {eyes.playback(doc)}
    while not story.expired:
        rounds += 1
        maker.tell("reviewing", doing="Checking the opening, order and facts")
        pending = [dict(f, by="rules") for f in faults(story, plan) if "give no reason" not in f["what"]]
        if model:
            if sketch is not None and not plan.title:
                pending.append(dict(check="promise", what="the opening needs a matching title", beat=1, by="rules"))
            if not plan.point and sketch is not None:
                pending.append(dict(check="one point", what="the main point is unclear", beat=1, by="rules"))
            seen, gaps = eyes.read(story, doc)
            pending = [*seen, *pending]
        else:
            gaps = ["No model answered. Only the built-in checks ran."]
        if story.expired:
            break
        before = len(tried)
        for new, row in _repairs(story, plan, pending, tried, asks, sketch or plan, alternatives or [], model):
            row["kept"] = False
            found.append(row)
            if new is None or not _safe(story, plan, new):
                continue
            maker.tell("reviewing", doing=f"Checking a change to {row['check']}")
            if model:
                new.by = "model"
                new = _reasons(story, new)
            candidate = document(story.apply_house(new))
            view = eyes.playback(candidate)
            if view in visited:
                continue
            visited.add(view)
            if eyes.compare(story, doc, candidate, model) is not True or (
                not model and not _keeps_opening(story, doc, candidate)
            ):
                tried.append(row["did"])
                continue
            maker.remember(doc)
            plan, doc = new, candidate
            tried.clear()
            asks.clear()
            pending = []
            row.update(kept=True, at=round(time.monotonic() - maker.reader.started, 2))
            doc["review"] = list(found)
            maker.tell("improved", fault=row, board=maker.write(doc))
            break
        else:
            # Ask for another approach after a loss. With no new, safe proposal there is nothing to vote on.
            if model and len(tried) > before:
                continue
            clean = not pending and not gaps and not tried
            break

    if story.expired:
        gaps.append("Time ran out before a complete clean review.")
    if story.incomplete:
        gaps.append("A comparison could not be completed in both orders.")
    if count < 3 and sketch is not None:
        gaps.append(
            "Only one story had a usable opening and order."
            if count == 1
            else "Only two distinct stories had usable openings and orders."
        )
    if tried and not pending:
        gaps.append("The proposed repairs did not win in both orders.")
    if not plan.point and (not model or sketch is None):
        gaps.append("The main point is still unclear.")
    if not plan.title and model and sketch is None:
        gaps.append("The opening still needs a matching title.")
    gaps.extend(doc["problems"])
    doc_questions = questions(story, plan, asks)
    for q in doc_questions:
        if q["beat"]:
            gaps.append(f"Beat {q['beat']} is missing a shot.")
    for f in pending:
        found.append(dict(f, eye=f["by"], by="rules" if f["by"] == "rules" else "model", kept=False, did="still open"))
    weak = [f"Beat {f['beat']}: {f['what']}" if f["beat"] else f["what"] for f in pending]
    maker.seconds["improving"] = round(time.monotonic() - started, 2)
    result: dict = document(plan, review=_once(found), questions=doc_questions)
    # A recovered plan may have been laid out by an older release. Only a vote can change the actual cut.
    if current is doc:
        result = {
            **current,
            "made": {**current["made"], **result["made"]},
            "review": result["review"],
            "questions": doc_questions,
        }
    result["made"].update(
        ideas=count, rounds=rounds, ready=clean and not gaps and not doc_questions, weak=list(dict.fromkeys([*weak, *gaps]))
    )
    return result


def _once(found: list[dict]) -> list[dict]:
    """Every fault once: what was seen again and again is written down with what came of it last."""
    last = {(f["check"], f["beat"], f["what"].casefold().rstrip(".")): f for f in sorted(found, key=lambda f: f["kept"])}
    return [f for f in found if any(f is x for x in last.values())]


def _reasons(story: Story, plan: Plan, numbers: list[int] | None = None) -> Plan:
    """Beats that lost or never had a reason get one, written for the words they hold now."""
    from .propose import plainly, text_problem  # noqa: PLC0415

    groups = board.group(story.by_n, plan)
    bare = [i for i, g in enumerate(groups, 1) if not all(plan.notes.get(g[0], {}).get(k) for k in ("why", "title"))]
    if numbers is not None:
        bare = [i for i in bare if i in numbers]
    if not bare or story.expired:
        return plan
    if story.small and len(bare) > 5:
        for k in range(0, len(bare), 5):
            plan = _reasons(story, plan, bare[k : k + 5])
        return plan
    lines = "\n".join(story.beat_line(i, g, plan) for i, g in enumerate(groups, 1) if not story.small or i in bare)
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


def questions(story: Story, plan: Plan, asks: list[str]) -> list[dict]:
    """What only the person can settle: the shots that are wanted come first, then what the second look asked."""
    out = []
    if plan.waiting:
        return [board.waiting_question(plan)]
    for i, g in enumerate(board.group(story.by_n, plan), 1):
        seen = plan.notes.get(g[0], {}).get("seen") or {}
        if seen.get("kind") == "missing" and len(out) < QUESTIONS_MOST:
            say = seen["say"][:1].lower() + seen["say"][1:]
            out.append({"beat": i, "ask": f"Do you have this shot, or can you film it: {say}?"})
    out += [{"beat": 0, "ask": a} for a in dict.fromkeys(asks)]
    return out[:QUESTIONS_MOST]


__all__ = ["CHECKS", "faults", "improve", "prefers", "repair", "tidy"]
