"""The wanted length of a storyboard with speech: which whole sentences stay.

``hold`` brings a plan down to about the length asked for (``wanted``). What a sentence is worth, what it needs beside it
and the search come from the earned-value selector of the cut (``rushes.selector``); this module adds what only a
storyboard has: the words somebody wrote about the video, and beats whose length is the one shown (``board._length``).

Invariants:
- Only whole sentences go, and none stays without the one it leans on. Test: tests/test_storyboard_length.py::test_only_whole_sentences_go_and_none_is_left_hanging
- What the person wrote decides before any other value; what they do not want goes first. Test: tests/test_storyboard_length.py::test_the_words_about_the_video_decide_what_stays
- A plan that is about as long as wanted, or shorter, is not touched. Test: tests/test_storyboard_length.py::test_material_no_longer_than_wanted_is_left_alone
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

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
_CLAUSES = re.compile(r"[.;!?,\n]+|\b(?:but|instead)\b", re.I)
_WITHOUT = re.compile(r"\b(?:not(?! only)|no|never|without|don['’]t|do not|avoid|skip|leave out|cut out|except)\b", re.I)
_LEAVE_OUT = re.compile(r"\b(?:avoid|skip|leave out|cut out)\b", re.I)  # a wish wherever it stands; "not" only in front


def wanted(prof: Any, speech: bool) -> float:
    """Seconds the storyboard should have, 0 = as long as it needs."""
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


def about_words(about: str) -> tuple[set[str], set[str]]:
    """Stems of what the person wants in the video and of what they do not. "It is not original" is no wish: what follows
    a "not" in the middle counts for neither."""
    from .promise import stems  # noqa: PLC0415

    yes, no = set(), set()
    for clause in _CLAUSES.split(_TIME.sub(" ", about)):
        cut = _WITHOUT.search(clause)
        yes |= stems(clause[: cut.start()] if cut else clause)
        if cut and (_LEAVE_OUT.search(clause) or clause[: cut.start()].strip().lower() in ("", "please", "and")):
            no |= stems(clause[cut.end() :])
    return yes - no - _OF_A_VIDEO, no - _OF_A_VIDEO


def hold(plan: Plan, by_n: dict[int, dict], target: float, about: str = "") -> bool:
    """Take sentences out of ``plan`` until it is about ``target`` seconds long. False: it was already, or nothing can go."""
    if not target or seconds(plan, by_n) <= (1 + BAND) * target:
        return False
    rows = _sentences(plan, by_n)
    base = _section(rows, about)
    best: tuple[float, Plan] | None = None
    # the first and the last sentence and what is so loud stay; only when that cannot have the length do they compete too
    for fixed in ("all", "ends", "none"):
        held = _hold(plan, by_n, rows, base, target, fixed)
        if held and (best is None or held[0] < best[0]):
            best = held
        if best and best[0] <= BAND * target:
            break
    if best is None:
        return False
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


def _section(rows: list[dict], about: str) -> Section:
    """The sentences with their worth and what each needs beside it."""
    from ..stages.plan import keywords_of  # noqa: PLC0415
    from .promise import leans, stems  # noqa: PLC0415

    ids = {r["id"] for r in rows}
    salience = rules_salience(rows, set(), keywords_of([r["text"] for r in rows]))
    section = sections(rows, ids, salience=salience, keep=set(), chapter_starts=set(), density=DENSITY)[0]
    said = [stems(r["text"]) for r in rows]
    yes, no = about_words(about)
    # a word in nearly every sentence tells none of them apart (nor does a small word of a language we have no list for)
    yes = {w for w in yes if 0 < sum(w in s for s in said) <= max(2, 0.5 * len(rows))}
    value = {u.id: u.value + ABOUT * (min(3, len(s & yes)) - 3 * bool(s & no)) for u, s in zip(section.units, said)}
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
