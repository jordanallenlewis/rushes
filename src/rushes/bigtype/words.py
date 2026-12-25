"""Which words stand together, how large each one is and where the lines break (#1047). Pure rules, no model.

A sentence is cut into groups of a few words (`split_groups`), each a block of 1 to ``MAX_LINES`` centred lines
(`set_lines`). A word is ``quiet`` (articles, prepositions, auxiliaries), ``plain``, ``strong`` or ``big``; `levels`
gives at most one ``big`` in a group, to the word that carries the most (`weights`: a figure, an absolute, a
comparison, a negation, the end of the thought, a word the speaker stretched).

Invariants:
- A line and a group never end inside a name or between a number and its unit. Test: tests/test_bigtype_words.py::test_names_and_numbers_stay_together
- At most one big word in a group, so never two on a line. Test: tests/test_bigtype_words.py::test_one_big_word
- Every word is set once, in order. Test: tests/test_bigtype_words.py::test_every_word_once_in_order
"""

from __future__ import annotations

import itertools
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from statistics import median

from ..phrases import is_function

MAX_LINES = 4
MAX_WORDS = 10
MAX_GROUP_S = 5.5
SIZES = {"quiet": 0.86, "plain": 1.0, "strong": 1.26, "big": 2.15}  # times the block's base size
LEADING = (0.27, 0.80)  # baseline to baseline: this much of the line above plus this much of the line below

_NUMBER = re.compile(r"^[$£€]?\d[\d.,:]*(?:%|st|nd|rd|th|s|x|k|m|bn)?$", re.I)
_NUMBER_WORDS = frozenset(
    "two three four five six seven eight nine ten eleven twelve twenty thirty forty fifty sixty seventy eighty ninety "
    "hundred hundreds thousand thousands million millions billion billions trillion half twice double triple zero".split()
)
_UNITS = frozenset(
    "percent % degree degrees celsius fahrenheit dollars euros pounds seconds minutes hours days weeks months years year "
    "decades centuries kilometers kilometres miles meters metres feet tons tonnes gigatons people times points "
    "hundred thousand million billion trillion per".split()
)
_SAID_TOGETHER = frozenset(
    tuple(p.split())
    for p in ("little bit", "a little", "a lot", "lot of", "kind of", "sort of", "at least", "as well", "of course", "no one")
)
_ABSOLUTE = frozenset(
    "never always every everything everyone nothing nobody none only best worst most least biggest largest highest lowest "
    "fastest impossible entire whole".split()
)
_NEGATIVE = frozenset(
    "no not don't doesn't didn't can't cannot won't isn't aren't wasn't weren't couldn't wouldn't shouldn't".split()
)
_WEAK = frozenset(
    "thing things stuff kind sort lot lots bit way ways time times one ones really very just quite pretty much many "
    "going gonna wanna get gets got getting go goes went come comes came say says said saying know knows think thought "
    "look looks looking see sees seen all want wants need needs like okay ok right well actually basically maybe perhaps "
    "something anything somebody someone put puts take takes make makes made let lets still even also".split()
)
_BOUND = frozenset(  # a line or a group that ends on one of these leaves the reader hanging
    "a an the my our your their his her its this that these those of to in on at for with from by about into over under "
    "and or but so because if when while as than is are was were be been am has have had will would can could should may "
    "might must do does did not no very we i you he she they it we're i'm you're they're it's that's who which what how".split()
)
_OPENERS = frozenset(
    "and or but so because if when while although though that which who where then than until unless with".split()
)


@dataclass(frozen=True)
class Word:
    """One spoken word: its index in the transcript, output times, and how it is set."""

    i: int
    t0: float
    t1: float
    text: str
    level: str = "plain"
    line: int = 0


def bare(text: str) -> str:
    return re.sub(r"^[^\w$£€]+|[^\w%]+$", "", text.replace("\u2019", "'")).lower()


def is_number(text: str) -> bool:
    b = bare(text)
    return bool(_NUMBER.match(b)) or b in _NUMBER_WORDS


def _capital(text: str) -> bool:
    b = re.sub(r"^\W+", "", text)
    return b[:1].isupper() and bare(text) not in ("i", "i'm", "i've", "i'll", "i'd")


def ends_sentence(text: str) -> bool:
    return bool(re.search(r"[.!?…]['\"\u201d\u2019)]*$", text))


def _comma(text: str) -> bool:
    return bool(re.search(r"[,;:]$", text))


def ties(texts: Sequence[str], sentence_start: Sequence[bool] | None = None) -> list[bool]:
    """``ties[k]``: word ``k`` may not be parted from word ``k + 1`` (a number and its unit, the parts of a name)."""
    out = []
    for k in range(len(texts) - 1):
        a, b = texts[k], texts[k + 1]
        if _comma(a) or ends_sentence(a):
            out.append(False)
            continue
        opens = (k == 0) if sentence_start is None else bool(sentence_start[k])
        name = _capital(a) and _capital(b) and not (opens and is_function(bare(a)))
        unit = bool(out and out[-1]) and bare(a) in _UNITS and bare(b) in _UNITS  # "1.5 degrees Celsius"
        out.append(
            name
            or unit
            or (bare(a), bare(b)) in _SAID_TOGETHER
            or (is_number(a) and (bare(b) in _UNITS or is_number(b)))
            or (bare(a) == "per" and bare(b) in _UNITS)
        )
    return out


def weights(ws: Sequence[Word], ends: Sequence[bool] | None = None) -> list[float]:
    """How much each word carries, 0..1.5. ``ends[k]``: word ``k`` ends its sentence."""
    ends = ends or [ends_sentence(w.text) for w in ws]
    pace = [(w.t1 - w.t0) / max(2, len(bare(w.text))) for w in ws]
    usual = median(pace) if pace else 0.0
    out = []
    for k, w in enumerate(ws):
        b = bare(w.text)
        negative = b in _NEGATIVE
        if is_number(b):
            s = 0.75
        elif not b or (is_function(b) and not negative and b not in _ABSOLUTE):
            out.append(0.0)
            continue
        elif b in _WEAK:
            s = 0.08
        else:
            s = 0.25 + 0.03 * min(len(b), 10)
        if b in _ABSOLUTE:
            s += 0.12
        if negative:
            s += 0.1
        if len(b) > 5 and b.endswith("est"):
            s += 0.2
        elif len(b) > 4 and b.endswith("er") and k + 1 < len(ws) and bare(ws[k + 1].text) == "than":
            s += 0.25
        # the end of the thought: the last word that means something before the full stop
        rest = [bare(x.text) for x in ws[k + 1 :]]
        stop = next((j for j, x in enumerate(ends[k:]) if x), None)
        if stop is not None and all(is_function(x) or x in _WEAK for x in rest[:stop]):
            s += 0.22 if b not in _WEAK else 0.05
        if usual > 0 and len(b) > 3:  # the speaker leans on it
            s += 0.18 * min(1.0, max(0.0, pace[k] / usual - 1.25))
        out.append(round(s, 4))
    return out


def split_groups(ws: Sequence[Word], max_words: int = MAX_WORDS) -> list[list[Word]]:
    """One sentence as consecutive groups: broken where the speaker breaks (punctuation, a pause, a conjunction),
    never inside a name or a number, few enough words to be read at a glance."""
    n = len(ws)
    if n == 0:
        return []
    tied = ties([w.text for w in ws])
    best: list[tuple[float, int]] = [(0.0, 0)] + [(math.inf, 0)] * n
    for j in range(1, n + 1):
        for i in range(max(0, j - max_words - 3), j):
            m = j - i
            secs = ws[j - 1].t1 - ws[i].t0
            cost = best[i][0] + 0.9 + 0.045 * (m - 6) ** 2 + (1.2 if m < 3 and n >= 3 else 0.0)
            cost += 3.0 * max(0, m - max_words) + 1.5 * max(0.0, secs - MAX_GROUP_S)
            if j < n:
                cost += _break(ws, j - 1, tied)
            if cost < best[j][0]:
                best[j] = (cost, i)
    cuts, j = [], n
    while j:
        cuts.append((best[j][1], j))
        j = best[j][1]
    return [list(ws[a:b]) for a, b in reversed(cuts)]


def halfway(ws: Sequence[Word]) -> int:
    """Where a group is best parted in two: after how many words."""
    tied = ties([w.text for w in ws])
    n = len(ws)
    edge = 2 if n >= 4 else 1  # never one word alone
    return min(range(edge, n - edge + 1), key=lambda k: _break(ws, k - 1, tied) + 2.5 * abs(k - n / 2) / n)


def _break(ws: Sequence[Word], k: int, tied: Sequence[bool]) -> float:
    """What it costs to end a group after word ``k``."""
    if tied[k]:
        return 1e6
    a, b = ws[k], ws[k + 1]
    if ends_sentence(a.text):
        return -1.0
    gap = b.t0 - a.t1
    cost = 1.6
    if _comma(a.text):
        cost -= 1.3
    elif bare(b.text) in _OPENERS:
        cost -= 0.8
    cost -= min(0.9, 2.5 * max(0.0, gap - 0.08))
    if bare(a.text) in _BOUND and not _comma(a.text):
        cost += 1.6
    return cost


def levels(ws: Sequence[Word], score: Sequence[float], big: bool = True) -> list[Word]:
    """The group's words with their levels: the heaviest is ``big`` (with ``big``), the next clearly heavy one of a
    longer group ``strong``. A figure takes its unit along when both are short ("2 degrees" stays one thing to read)."""
    out = [replace(w, level="quiet" if is_function(bare(w.text)) and s <= 0 else "plain") for w, s in zip(ws, score)]
    order = sorted(range(len(ws)), key=lambda k: (-score[k], -k))
    if not order or score[order[0]] < 0.2:
        return out
    top = order[0]
    out[top] = replace(out[top], level="big" if big else "strong")
    if big and len(ws) >= 5:
        second = next((k for k in order[1:] if score[k] >= 0.42 and abs(k - top) > 1), None)
        if second is not None:
            out[second] = replace(out[second], level="strong")
    return out


def shown(ws: Sequence[Word]) -> list[Word]:
    """The words as they are set: no comma at the end of a block, straight apostrophes curled."""
    out = [replace(w, text=w.text.replace("'", "\u2019")) for w in ws]
    if out and _comma(out[-1].text):
        out[-1] = replace(out[-1], text=re.sub(r"[,;:]+$", "", out[-1].text))
    return out


def heights(lines: Sequence[Sequence[Word]]) -> list[float]:
    """The largest size on each line, in base sizes."""
    return [max(SIZES[w.level] for w in ln) for ln in lines]


def baselines(sizes: Sequence[float]) -> list[float]:
    """Each line's baseline below the first one, in base sizes."""
    out = [0.0]
    for a, b in itertools.pairwise(sizes):
        out.append(out[-1] + LEADING[0] * a + LEADING[1] * b)
    return out


def block_height(sizes: Sequence[float]) -> float:
    """From the first line's ascenders to the last line's descenders, in base sizes."""
    return 0.76 * sizes[0] + baselines(sizes)[-1] + 0.24 * sizes[-1]


def set_lines(
    ws: Sequence[Word], width: Callable[[Sequence[Word]], float], room: tuple[float, float], largest: float
) -> tuple[list[Word], float]:
    """The words with their lines, and the base size (in the unit of ``room``, at most ``largest``) that fits
    ``room`` (width, height). ``width(words)``: a line's width at base size 1. Every way to break the group into up to
    ``MAX_LINES`` lines is tried; the large, even, naturally broken one wins."""
    n = len(ws)
    tied = ties([w.text for w in ws])
    best: tuple[float, float, tuple[int, ...]] | None = None
    for k in range(min(MAX_LINES, n)):
        for cuts in itertools.combinations(range(1, n), k):
            if any(tied[c - 1] for c in cuts):
                continue
            edges = (0, *cuts, n)
            lines = [ws[a:b] for a, b in itertools.pairwise(edges)]
            wide = [width(ln) for ln in lines]
            sizes = heights(lines)
            base = min(largest, room[0] / max(wide), room[1] / block_height(sizes))
            cost = -3.2 * math.log(base / largest)
            small = [w for w, s in zip(wide, sizes) if s < SIZES["big"]]
            if len(small) > 1:
                cost += 0.5 * (max(small) - min(small)) / max(max(wide), 1e-6)
            cost += 0.12 * abs(k + 1 - min(3, max(1, round(n / 2.6))))
            for q, ln in enumerate(lines):
                at = next((j for j, w in enumerate(ln) if w.level == "big"), None)
                if at is not None:
                    cost += 0.7 * (len(ln) - 1 - at) + 0.45 * max(0, at - 1) + (0.0 if at == 0 or ln[0].level == "quiet" else 0.3)
                if q < len(lines) - 1:
                    last = bare(ln[-1].text)
                    cost += 0.55 if last in _BOUND else 0.0
                    cost -= 0.25 if _comma(ln[-1].text) else 0.0
                if len(ln) == 1 and at is None and n > 2:
                    cost += 0.5 if ln[0].level == "strong" else 0.9
            if best is None or cost < best[0] - 1e-9:
                best = (cost, base, edges)
    if best is None:  # everything is one name: it stays one line
        return [replace(w, line=0) for w in ws], min(largest, room[0] / width(ws), room[1] / block_height(heights([ws])))
    out = []
    for q, (a, b) in enumerate(itertools.pairwise(best[2])):
        out += [replace(w, line=q) for w in ws[a:b]]
    return out, best[1]
