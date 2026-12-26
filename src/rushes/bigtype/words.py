"""Which words stand together, how large each one is and where the lines break (#1047). Pure rules, no model.

A sentence is cut into groups of a few words (`split_groups`), each a block of 1 to ``MAX_LINES`` centred lines
(`set_lines`). A word is ``quiet`` (articles, prepositions, auxiliaries), ``plain``, ``strong`` or ``big``; `levels`
gives at most one ``big`` in a group, to the word that carries the most (`weights`: a figure, an absolute, a
comparison, a negation, a word set against another, the end of the thought, a word the speaker stretched).

Invariants:
- A line and a group never end inside a name or between a number and its unit. Test: tests/test_bigtype_words.py::test_names_and_numbers_stay_together
- That holds for titles, "of" in a name, spoken numbers and "page 12" too. Test: tests/test_bigtype_words.py::test_names_and_numbers_of_every_kind_stay_on_one_line
- A name has one size, and so has a number of several spoken words. Test: tests/test_bigtype_words.py::test_a_name_or_a_spoken_number_has_one_size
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
SIZES = {"quiet": 0.86, "plain": 1.0, "strong": 1.18, "big": 2.4}  # times the block's base size: big is 2 to 3 times the rest
LEADING = (0.27, 0.80)  # baseline to baseline: this much of the line above plus this much of the line below

_NUMBER = re.compile(r"^[$£€]?\d[\d.,:]*(?:%|st|nd|rd|th|s|x|k|m|bn)?$", re.I)
_NUMBER_WORDS = frozenset(
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
    "nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred hundreds thousand thousands million millions billion billions trillion half twice double triple zero".split()
)
_TENS = frozenset("twenty thirty forty fifty sixty seventy eighty ninety".split())
_UNITS = frozenset(
    "percent % degree degrees celsius fahrenheit dollar dollars cent cents euro euros pound pounds bucks second seconds "
    "minute minutes hour hours day days week weeks month months year years decade decades century centuries kilometer "
    "kilometers kilometre kilometres mile miles meter meters metre metres centimeters centimetres inch inches foot feet "
    "ton tons tonnes gigatons gram grams kilo kilos ounces liter liters litre litres watt watts kilowatts megawatts "
    "gigabyte gigabytes megabytes terabytes mm cm m km kg g mg ml mph kph w kw gb mb tb fps am pm a.m p.m "
    "km/h m/s o'clock prozent grad jahr jahre jahren monat monate monaten woche wochen tag tage tagen stunde stunden "
    "minuten sekunden million millionen milliarde milliarden tausend hundert kilometern metern uhr mal leute menschen "
    "pour cent ans mois semaines jours heures minutes secondes mille milliers milliards fois personnes "
    "por ciento grados años año meses semanas días horas minutos segundos mil millones veces personas kilómetros metros "
    "people times points half thirds quarters fifths tenths hundred thousand million billion trillion per".split()
)
_TITLES = frozenset("dr mr mrs ms prof st mt ft gen sen rep lt sgt capt col rev fr".split())  # "Dr." ends no sentence
_JOINERS = frozenset("of the da de del della der den di do dos du el la le van von ten ter bin al y".split())  # inside a name
_COUNTED = frozenset(  # "page 12", "version 2.1"
    "page chapter part step level day week year version number no figure volume episode season phase stage type room gate "
    "route line lane track floor act scene section article question rule lesson game round".split()
)
_BYNAMES = frozenset("great terrible conqueror magnificent younger elder first second third fourth fifth sixth".split())
_LEADS = frozenset("van von da di del della al ibn bin ter".split())  # "van Gogh" without a first name
_PARTS = frozenset("half thirds quarters fifths tenths".split())
_MONTHS = frozenset("january february march april may june july august september october november december".split())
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
    parts = re.split(r"[-\u2013]", b)  # "twenty-five", "20-30"
    return all(
        _NUMBER.match(p)
        or p in _NUMBER_WORDS
        or k
        and p in ("one", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth")
        for k, p in enumerate(parts)
    )


def _capital(text: str) -> bool:
    b = re.sub(r"^\W+", "", text)
    return b[:1].isupper() and bare(text) not in ("i", "i'm", "i've", "i'll", "i'd")


def ends_sentence(text: str) -> bool:
    if text[:1].isupper() and text.endswith(".") and bare(text) in _TITLES:
        return False
    return bool(re.search(r"[.!?…]['\"\u201d\u2019)]*$", text))


def _initials(text: str) -> bool:
    """ "J.", "U.S.": the full stop belongs to the letters."""
    return bool(re.match(r"^\W*(?:[A-Z]\.)+$", text))


def _digits(text: str) -> bool:
    return is_number(text) and bare(text)[:1] in "$£€0123456789"


def _comma(text: str) -> bool:
    return bool(re.search(r"[,;:]$", text))


def ties(texts: Sequence[str], sentence_start: Sequence[bool] | None = None) -> list[bool]:
    """``ties[k]``: word ``k`` may not be parted from word ``k + 1`` (a number and its unit, the parts of a name)."""
    low = [bare(t) for t in texts]
    n = len(texts)
    out: list[bool] = []
    for k in range(n - 1):
        a, b, x, y = texts[k], texts[k + 1], low[k], low[k + 1]
        if _comma(a) or (ends_sentence(a) and not (x == "no" and _digits(b)) and not (_initials(a) and _capital(b))):
            out.append(False)
            continue
        opens = (k == 0) if sentence_start is None else bool(sentence_start[k])
        named = _named(a, x, opens)
        name = (named or x in _LEADS and a[:1].islower()) and _capital(b)
        unit = bool(out and out[-1]) and x in _UNITS and y in _UNITS  # "1.5 degrees Celsius"
        counted = _digits(b) and (x in _COUNTED or named or re.match(r"^[a-z]+[A-Z]", a) is not None)  # "page 12", "Apollo 11"
        after = _digits(a) and _capital(b) and (y in _MONTHS or bool(out and out[-1]))  # "4 July", "iPhone 15 Pro"
        out.append(
            name
            or unit
            or counted
            or after
            or (x, y) in _SAID_TOGETHER
            or (is_number(a) and (y in _UNITS or is_number(b)))
            or (x in _TENS and y == "one")
            or (x == "one" and y in _UNITS)
            or (x == "per" and y in _UNITS)
            or (x == "no" and a.endswith(".") and _digits(b))
        )
    # what stands between two halves: "Battle of Anghiari", "one hundred and ten", "three point five"
    for k in range(1, n - 1):
        if _comma(texts[k - 1]) or _comma(texts[k]):
            continue
        if (
            low[k] in ("and", "a") and is_number(texts[k - 1]) and low[k : k + 3] == ["and", "a", "half"]
        ):  # "two and a half times"
            out[k - 1] = out[k] = out[k + 1] = True
            if k + 2 < n - 1 and low[k + 3] in _UNITS:
                out[k + 2] = True
            continue
        if low[k] in ("to", "or") and is_number(texts[k - 1]) and is_number(texts[k + 1]):  # "3 to 4 dollars"
            out[k - 1] = out[k] = True
            continue
        opens = (k == 1) if sentence_start is None else bool(sentence_start[k - 1])
        if (
            (low[k] == "and" or texts[k] == "&")
            and low[k - 1] == low[k + 1]
            and _named(texts[k - 1], low[k - 1], opens)
            and _capital(texts[k + 1])
        ):
            out[k - 1] = out[k] = True
        if (
            low[k] in ("and", "point")
            and (is_number(texts[k + 1]) or low[k + 1] == "one")
            and (is_number(texts[k - 1]) or low[k - 1] == "one")
        ):
            joined = low[k] == "point" or low[k - 1] in ("hundred", "thousand", "million")
            if joined:
                out[k - 1] = out[k] = True
        end = next((j for j in range(k, min(n, k + 3)) if low[j] not in _JOINERS), k)
        if low[k] == "the" and _named(texts[k - 1], low[k - 1], opens) and _capital(texts[k + 1]) and low[k + 1] in _BYNAMES:
            out[k - 1] = out[k] = True
        if end > k and low[k] != "the" and _named(texts[k - 1], low[k - 1], opens) and _capital(texts[end]):
            out[k - 1 : end] = [True] * (end - k + 1)
    return out


def _named(text: str, low: str, opens: bool) -> bool:
    """Whether a word can be the first half of a name: a capital that is not only there because a sentence starts."""
    return _capital(text) and low not in _JOINERS and not (opens and is_function(low)) and not ends_after(text)


def ends_after(text: str) -> bool:
    return ends_sentence(text) and not _initials(text)


def wholes(ws: Sequence[Word]) -> list[tuple[int, int]]:
    """The stretches ``[a, b)`` read as one thing and so set in one size: names, and numbers of several spoken words.
    A figure stays apart from its unit: "25" may be large before "million"."""
    texts = [w.text for w in ws]
    tied = ties(texts)
    small = ("one", "and", "a", "point", "to", "or")
    spoken = lambda t: (is_number(t) or bare(t) in small or bare(t) in _PARTS) and not _digits(t)  # noqa: E731
    out, k = [], 0
    while k < len(ws):
        j = k
        while j < len(tied) and tied[j]:
            j += 1
        part = texts[k : j + 1]
        if len(part) > 1:
            low = [bare(t) for t in part]
            if (
                len(part) > 2 and low[1] in ("to", "or") and is_number(part[0]) and is_number(part[2])
            ):  # "5 to 10": neither end alone
                out.append((k, k + 3))
            elif (
                sum(map(_capital, part)) >= 2
                or low[0] in _LEADS
                and _capital(part[-1])
                or _capital(part[0])
                and _digits(part[-1])
            ):
                out.append((k, j + 1))
            elif (n := next((q for q, t in enumerate(part) if not spoken(t)), len(part))) > 1:
                out.append((k, k + n))
        k = j + 1
    return out


def weights(ws: Sequence[Word], ends: Sequence[bool] | None = None) -> list[float]:
    """How much each word carries, 0..1.5. ``ends[k]``: word ``k`` ends its sentence."""
    ends = ends or [ends_sentence(w.text) for w in ws]
    pace = [(w.t1 - w.t0) / max(2, len(bare(w.text))) for w in ws]
    usual = median(pace) if pace else 0.0
    against = contrasted(ws)
    out = []
    for k, w in enumerate(ws):
        b = bare(w.text)
        negative = b in _NEGATIVE
        if is_number(b):
            s = 0.2 if k and _digits(ws[k - 1].text) and b in _UNITS else 0.75  # "25 million": the figure
        elif not b or (is_function(b) and not negative and b not in _ABSOLUTE and k not in against):
            out.append(0.0)
            continue
        elif b in _WEAK and k not in against:
            s = 0.08
        else:
            s = 0.25 + 0.03 * min(len(b), 10)
        if b in _ABSOLUTE:
            s += 0.12
        if negative:
            s += 0.1
        s += against.get(k, 0.0)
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


def contrasted(ws: Sequence[Word]) -> dict[int, float]:
    """The words set against each other, "not about the money, about the people": different words after the same ones,
    with a "not", "but" or another negation in the sentence. The second carries the point."""
    low = [bare(w.text) for w in ws]
    if not any(b in _NEGATIVE or b in ("but", "instead", "never", "nothing") for b in low):
        return {}
    heavy = [k for k, b in enumerate(low) if b and (b in _WEAK or not is_function(b))]
    out: dict[int, float] = {}
    for q, k in enumerate(heavy):
        for j in heavy[:q]:
            n = 0
            while n < min(j, k - j) and low[j - 1 - n] == low[k - 1 - n]:
                n += 1
            if low[j] != low[k] and (n >= 2 or n == 1 and low[k - 1] in ("more", "less", "a", "an", "can't", "won't", "don't")):
                out[k], out[j] = max(out.get(k, 0.0), 0.45), max(out.get(j, 0.0), 0.1)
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
    """Where a group is best parted in two: after how many words. 0: nowhere without tearing a name or a number."""
    tied = ties([w.text for w in ws])
    n = len(ws)
    edge = 2 if n >= 4 else 1  # never one word alone
    free = [k for k in range(edge, n - edge + 1) if not tied[k - 1]]
    return min(free, key=lambda k: _break(ws, k - 1, tied) + 2.5 * abs(k - n / 2) / n, default=0)


def _break(ws: Sequence[Word], k: int, tied: Sequence[bool]) -> float:
    """What it costs to end a group after word ``k``."""
    if tied[k]:
        return 1e6
    a, b = ws[k], ws[k + 1]
    if ends_sentence(a.text):
        return -1.0
    gap = b.t0 - a.t1
    hurried = 3.0 * max(0.0, 0.3 - (b.t0 - a.t0)) / 0.3  # the next block would take this word away as soon as it is there
    cost = hurried + 1.6 + (0.6 if is_number(a.text) else 0.0)  # "ten | campuses" leaves the reader waiting
    if _comma(a.text):
        cost -= 1.3
    elif bare(b.text) in _OPENERS:
        cost -= 0.8
    cost -= min(0.9, 2.5 * max(0.0, gap - 0.08))
    if bare(a.text) in _BOUND and not _comma(a.text):
        cost += 1.6
    return cost


def leading(ws: Sequence[Word], score: Sequence[float]) -> float:
    """What the heaviest word that can be large weighs: one that stands alone, not part of a name (`wholes`)."""
    inside = {k for ab in wholes(ws) for k in range(*ab)}
    return max((s for k, s in enumerate(score) if k not in inside), default=0.0)


def levels(ws: Sequence[Word], score: Sequence[float], big: bool = True) -> list[Word]:
    """The group's words with their levels: the heaviest is ``big`` (with ``big``), the next clearly heavy one of a
    longer group ``strong``. A name or a number of several words has one size (`wholes`)."""
    out = [replace(w, level="quiet" if is_function(bare(w.text)) and s <= 0 else "plain") for w, s in zip(ws, score)]
    order = sorted(range(len(ws)), key=lambda k: (-score[k], -k))
    if not order or score[order[0]] < 0.2:
        return out
    one = {k: ab for ab in wholes(ws) for k in range(*ab)}
    top = order[0]
    if top in one:  # nothing inside a name is larger than the rest of it
        for k in range(*one[top]):
            out[k] = replace(out[k], level="strong")
        top = next((k for k in order if k not in one and score[k] >= 0.48), -1)
        if top < 0 or not big:
            return out
    out[top] = replace(out[top], level="big" if big else "strong")
    if big and len(ws) >= 5:
        second = next((k for k in order if score[k] >= 0.42 and abs(k - top) > 1), None)
        if second is not None:
            for k in range(*one.get(second, (second, second + 1))):
                out[k] = replace(out[k], level="strong")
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
                    cost += 0.55 if last in _BOUND else 0.3 if is_number(last) and ln[-1].level != "big" else 0.0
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
