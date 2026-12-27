"""The wanted length of a storyboard with speech: which whole sentences stay.

``hold`` brings a plan down to about the length asked for (``wanted``). What a sentence is worth, what it needs beside it
and the search come from the earned-value selector of the cut (``rushes.selector``); this module adds what only a
storyboard has: the words somebody wrote about the video, and beats whose length is the one shown (``board._length``).

Invariants:
- Only whole sentences go, and none stays without the one it leans on. Test: tests/test_storyboard_length.py::test_only_whole_sentences_go_and_none_is_left_hanging
- What the person wrote decides before any other value; what they do not want goes first. Test: tests/test_storyboard_length.py::test_the_words_about_the_video_decide_what_stays
- Exclusions apply even without a length. Test: tests/test_storyboard_length.py::test_exclusions_come_before_length
- If exclusions leave nothing, the plan stays and says why. Test: tests/test_storyboard_length.py::test_rejecting_everything_leaves_the_story_alone_and_says_why
- After exclusions, a plan that is about as long as wanted, or shorter, is not touched. Test: tests/test_storyboard_length.py::test_material_no_longer_than_wanted_is_left_alone
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from .. import edit_log
from ..contract import RushesError
from ..direct.select import Redundant, Requires, Section, solve
from ..direct.select.signals import sections
from ..salience import rules_salience
from ..selector import windowed
from . import board
from .board import Plan

WHY = "left out for the length you chose"
BAND = 0.15  # a storyboard this close to the wanted length has it
DENSITY = 0.015  # the price of a second (``cut.selector_density`` as shipped): the window decides how many there are
STEPS = 300  # the search counts the wanted length in at most this many steps, so a long talk takes no longer
ABOUT = 1000  # more than any sentence is worth on its own (``net_value``), so the person's words come first
TRIES = 12

_OF_A_VIDEO = {"video", "clip", "film", "movie", "short", "secon", "minut", "about", "pleas", "want", "show", "focus"}
_TIME = re.compile(r"\b\d+(?:[.,]\d+)?[\s-]*(?:s|secs?|seconds?|m|mins?|minutes?)\b", re.I)
_CLAUSES = re.compile(r"[.;!?,\n]+|\b(?:but|instead|and\s+(?=keep|include|show|focus))\b", re.I)
_WITHOUT = re.compile(r"\b(?:not(?! only)|no|never|without|don['’]t|do not|avoid|skip|leave out|cut out|except)\b", re.I)
# What is taken out is named in one of these forms at the start of a clause. Any other "not" takes nothing out.
_LEAD = r"^\W*(?:(?:please|and|also|then|just|maybe|so|but|can|could|would|you|we|i|i['’]d|want|like|to|let['’]s|make|it|a|video|clip|film|show|use|keep|everything|all)\W+)*"
_NOT = r"(?:don['’]t|do not|never|without)"
_OUT = r"(?:skip(?:ping)?|avoid|omit|exclude|remove|drop(?:ping)?|(?:leav(?:e|ing)|cut(?:ting)?|tak(?:e|ing)) out)"
_STAYS = re.compile(rf"{_LEAD}{_NOT} (?:{_OUT}|cut(?:ting)?|los(?:e|ing)|forget(?:ting)?|miss(?:ing)?)\b", re.I)
_GOES = re.compile(
    rf"{_LEAD}(?:{_OUT}|{_NOT} (?:mention|includ|show|us|keep|talk about|say|want(?! (?:it|to|you|this|that|them)\b))(?:e|ing)?|without|except|no)\b(?P<what>.*)",
    re.I,
)
_GOES_ROUND = re.compile(rf"{_LEAD}(?:leave|cut|take) (?P<what>.+?) out\b", re.I)
# "skip the welcome, the thanks and the logo"
_ONE_MORE = re.compile(
    r"^\W*(?:and |or )?(?:the|my|our|your|any|all)(?: [\w'’-]+){1,3}(?: (?:and|or)(?: [\w'’-]+){1,3})?\W*$", re.I
)
_SAYS = re.compile(r"\b(?:is|are|was|were|should|must|can|has|have|needs?|matters?|stays?|goes|keep|include|show)\b", re.I)
_PART = re.compile(
    r"\b(?:parts?|bits?|sections?|sentences?|scenes?|mentions?|talk|stuff|things?|anything|everything|mention(?:ing)?)\b", re.I
)
_TAIL = re.compile(
    r"\b(?:because|since|if|as|so that|for now|at the (?:start|beginning|end)|(?:in|from) (?:it|(?:the|this|my) (?:video|clip|film)))\b.*",
    re.I,
)
# Words about how a video is made or feels: they name nothing that is said in it.
_MADE_OF = {
    w[:5]
    for w in "music song sound sounds noise caption captions subtitle subtitles text title titles cut cuts jump transition transitions "
    "effect effects zoom zooms filter filters pause pauses silence silences filler fillers um ums uh uhs boring slow long short fast "
    "quick loud quiet bright dark flashy first last next start beginning end middle repeat repeats repetition mistake mistakes logo "
    "watermark voiceover animation animations b-roll broll".split()
}


def asked(take: Any) -> float:
    """The length somebody asked for on the storyboard itself ("make it 3 minutes"), 0 = nobody did."""
    if take is None or not (Path(take) / edit_log.LOG).is_file():
        return 0.0
    try:
        return float((edit_log.snapshot(Path(take)).get("strategy/length") or {}).get("seconds", 0) or 0)
    except RushesError:  # said once already, where the brief is read
        return 0.0


def wanted(prof: Any, speech: bool, take: Any = None) -> float:
    """Seconds the storyboard should have, 0 = as long as it needs. What was asked for this ``take`` goes before the profile."""
    if own := asked(take):
        return own
    if not speech:
        return float(prof.get("cut.target_s", 0) or 0)
    return float(prof.get("cut.selector_target_s", 0) or 0) if prof.get("cut.selector", "off") != "off" else 0.0


def seconds(plan: Plan, by_n: dict[int, dict]) -> float:
    """The length the storyboard shows for a plan."""
    return sum(board._length(by_n, part) for part in board.group(by_n, plan))


def near(s: float, target: float) -> bool:
    return abs(s - target) <= BAND * target


def leaves(old: Plan, new: Plan, by_n: dict[int, dict], target: float) -> bool:
    """Whether a change takes a storyboard that has the wanted length away from it."""
    return bool(target) and near(seconds(old, by_n), target) and not near(seconds(new, by_n), target)


def about_words(about: str) -> tuple[set[str], list[set[str]]]:
    """Stems of what the person wants in the video, and per thing to leave out the stems a sentence about it has. "It is
    not original" is no wish: what follows a "not" in the middle counts for neither. "Don't cut the robot" wants it in."""
    from .promise import stems  # noqa: PLC0415

    yes, no, out = set(), [], False
    for clause in _CLAUSES.split(_TIME.sub(" ", about)):
        if m := _STAYS.search(clause):
            yes |= stems(clause[m.end() :])
            out = False
        elif (m := _GOES_ROUND.search(clause) or _GOES.search(clause)) or (
            out and _ONE_MORE.match(clause) and not _SAYS.search(clause)
        ):
            for what in re.split(r"\b(?:and|or|nor)\b", _TAIL.sub("", m["what"] if m else clause)):
                named = stems(_PART.sub(" ", what)) - _OF_A_VIDEO
                if named and not named & _MADE_OF:
                    no.append(named)
            out = True
        elif clause.strip():
            cut = _WITHOUT.search(clause)
            yes |= stems(clause[: cut.start()] if cut else clause)
            out = False
    return yes - set().union(*no) - _OF_A_VIDEO, no


def hold(plan: Plan, by_n: dict[int, dict], target: float, about: str = "") -> bool:
    """Leave out rejected sentences first, then fit the rest to the target. True if the plan changed."""
    yes, no = about_words(about)
    if not no and (not target or seconds(plan, by_n) <= (1 + BAND) * target):
        return False
    rows = _sentences(plan, by_n)
    if not rows:
        return False
    base = _section(rows, yes)
    removed = False
    if no:
        from .promise import stems  # noqa: PLC0415

        out = {u.id for r, u in zip(rows, base.units) if any(what <= stems(r["text"]) for what in no)}
        while more := {r.unit for r in base.relations if isinstance(r, Requires) and r.needs in out} - out:
            out.update(more)
        if len(out) == len(rows):
            plan.problem = "Rushes kept the parts you asked to skip because nothing else would be left."
            return False
        if out:
            plan.drop.update(
                {n: "you asked to leave this out" for r, u in zip(rows, base.units) if u.id in out for n in r["parts"]}
            )
            removed = True
        if not target or seconds(plan, by_n) <= (1 + BAND) * target:
            return removed
        if removed:
            rows = _sentences(plan, by_n)
            base = _section(rows, yes)
    best: tuple[float, Plan] | None = None
    # the first and the last sentence and what is so loud stay; only when that cannot have the length do they compete too
    for fixed in ("all", "ends", "none"):
        held = _hold(plan, by_n, rows, base, target, fixed)
        if held and (best is None or held[0] < best[0]):
            best = held
        if best and best[0] <= BAND * target:
            break
    if best is None:
        return removed
    plan.drop = best[1].drop
    return True


def _sentences(plan: Plan, by_n: dict[int, dict]) -> list[dict]:
    """The kept parts by sentence, as the selector reads them: on a clock on which only they play."""
    whole: dict[Any, list[int]] = {}
    for n in plan.order:
        if n not in plan.drop:
            whole.setdefault(by_n[n]["sentence"] or ("part", n), []).append(n)
    out, t = [], 0.0
    for k, part in enumerate(whole.values()):
        s = board._length(by_n, part)
        text = " ".join(by_n[n]["text"] for n in part)
        loud, again = any(by_n[n].get("loud") for n in part), by_n[part[0]].get("again")
        out.append({"id": k, "parts": part, "t0": t, "t1": t + s, "text": text, "loud": loud, "again": again})
        t += s
    return out


def _section(rows: list[dict], yes: set[str]) -> Section:
    """The sentences with their worth and what each needs beside it."""
    from ..stages.plan import keywords_of  # noqa: PLC0415
    from .promise import leans, stems  # noqa: PLC0415

    ids = {r["id"] for r in rows}
    salience = rules_salience(rows, set(), keywords_of([r["text"] for r in rows]))
    section = sections(rows, ids, salience=salience, keep=set(), chapter_starts=set(), density=DENSITY)[0]
    said = [stems(r["text"]) for r in rows]
    # a word in nearly every sentence tells none of them apart (nor does a small word of a language we have no list for)
    yes = {w for w in yes if 0 < sum(w in s for s in said) <= max(2, 0.5 * len(rows))}
    value = {u.id: u.value + ABOUT * min(3, len(s & yes)) for u, s in zip(section.units, said)}
    # said twice, the weaker telling earns nothing. As a value and not as a relation: a talk recorded twice would leave the
    # search with a hundred open pairs
    for r in section.relations:
        if isinstance(r, Redundant):
            weaker = min(r.a, r.b, key=lambda i: value[i])
            value[weaker] = min(value[weaker], -1)
    needs = {(r.unit, r.needs) for r in section.relations if isinstance(r, Requires)}
    for a, b, u, v in zip(rows, rows[1:], section.units, section.units[1:]):
        if a["text"].endswith("?") and b["text"]:
            needs |= {(u.id, v.id), (v.id, u.id)}  # a question and its answer
        elif a["text"] and b["text"] and leans(b["text"]):
            needs.add((v.id, u.id))
    row_of = {n: u.id for r, u in zip(rows, section.units) for n in r["parts"]}
    for r, u in zip(rows, section.units):  # a line that plays first and once more in its place needs that place
        if r["again"] in row_of:
            needs.add((u.id, row_of[r["again"]]))
    return Section(
        tuple(replace(u, value=value[u.id], fixed=None) for u in section.units),
        tuple(Requires(a, b) for a, b in sorted(needs)),
    )


def _hold(
    plan: Plan, by_n: dict[int, dict], rows: list[dict], base: Section, target: float, fixed: str
) -> tuple[float, Plan] | None:
    """(seconds away from ``target``, the plan) of the best choice with these sentences fixed."""
    stay = {0, len(rows) - 1} if fixed != "none" else set()
    stay |= {r["id"] for r in rows if r["loud"]} if fixed == "all" else set()
    out: set[int] = set()  # sentences the video would start or end on and cannot
    best, aim = None, target
    for _ in range(TRIES):
        kept = _choose(rows, base, aim, stay, out)
        if not kept:
            break
        if fixed == "none" and (bad := _edge(rows, by_n, kept)) is not None:
            out.add(bad)
            continue
        new = plan.copy()
        new.drop |= {n: WHY for r in rows if r["id"] not in kept for n in r["parts"]}
        s = seconds(new, by_n)
        if best is None or abs(s - target) < best[0]:
            best = (abs(s - target), new)
        if abs(s - target) <= 0.1 * target:
            break
        aim = min(aim * min(1.5, max(0.5, target / s)), 0.99 * rows[-1]["t1"])  # the breaths inside a beat count too
    return best


def _choose(rows: list[dict], base: Section, aim: float, stay: set[int], out: set[int]) -> set[int]:
    scale = max(1.0, aim / (STEPS * 0.1))  # the selector counts in tenths of a second
    fixed = {**dict.fromkeys(out, "drop"), **dict.fromkeys(stay, "keep")}
    units = tuple(replace(u, ticks=max(1, round(u.ticks / scale)), fixed=fixed.get(r["id"])) for r, u in zip(rows, base.units))
    everything = {r["id"] for r in rows}
    clock = [{**r, "t0": r["t0"] / scale, "t1": r["t1"] / scale} for r in rows]
    section = windowed([replace(base, units=units)], clock, everything, aim / scale, 0.0)[0]
    found = solve(section)
    return {r["id"] for r, k in zip(rows, found.keep) if k} if found.status != "infeasible" else set()


def _edge(rows: list[dict], by_n: dict[int, dict], kept: set[int]) -> int | None:
    """The first or last kept sentence, when the video cannot start or end there."""
    from .promise import leans  # noqa: PLC0415

    some = [r for r in rows if r["id"] in kept]
    first, last = some[0], some[-1]
    if first["text"] and (leans(first["text"]) or not board.opens([by_n[n] for n in first["parts"]])):
        return first["id"]
    end = by_n[last["parts"][-1]]
    return last["id"] if end["text"] and (end.get("no_end") or not end["last"]) else None
