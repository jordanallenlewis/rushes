"""What the words name (#1048): numbers, shares, years, places and things that can be drawn. Rules only, English.

Everything found points at the words it was found in, so a scene can show nothing that was not said.

Invariants:
- A number is read as it was said, or not at all. Test: tests/test_scenes_say.py::test_numbers_as_said
- A number below zero is known as one. Test: tests/test_scenes_say.py::test_a_number_below_zero_is_said_to_be_one
- A range or a denied number is not a number. Test: tests/test_scenes_say.py::test_what_is_not_a_number
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, TypeVar

from ..phrases import is_function
from . import shapes as S

_ONES = dict(zip("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
                 "eighteen nineteen".split(), range(20)))  # fmt: skip
_TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))
_SCALE = {"hundred": 100, "thousand": 1000, "million": 10**6, "billion": 10**9, "trillion": 10**12}
_LARGE = {"million", "billion", "trillion"}  # read better as said: "3.5 million"
_DIGITS = re.compile(r"^([$£€]?)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(%|k|m|bn)?$", re.I)
_CENTS = {"cents", "cent"}
_MONEY = {"dollar": "$", "dollars": "$", "bucks": "$", "euro": "€", "euros": "€", "pounds": "£"}
_MORE = {"over", "than"}  # "more than", "over"
_LESS = {"about", "around", "nearly", "almost", "roughly", "approximately", "some"}
_MINUS = {"minus", "negative"}
_DASH = "\\-\u2010-\u2013\u2212\ufe63\uff0d"  # everything that is written for a minus
_HEDGE = _LESS | set(
    "exactly just more less than something like a full only over under at least most close to maybe perhaps even as much".split()
)
_BEFORE_POINT = _LESS | set(
    "was is were are be of to at by just only hit reached minus negative from under over than exactly up down then still mere another".split()
)
_MEASURE = set("degree degrees celsius fahrenheit centigrade kelvin percent c f points".split())
_NOT = {"not", "no", "never", "isn't", "wasn't", "aren't", "without", "don't", "didn't", "doesn't"}
_PARTS = {"third": 3, "thirds": 3, "quarter": 4, "quarters": 4, "fifth": 5, "fifths": 5, "tenth": 10, "tenths": 10}
_THE = {"the", "those", "these", "our", "my", "all"}
_YEAR_BEFORE = {"in", "by", "since", "until", "from", "of", "year", "to", "around", "before", "after", "and", ""}
UNITS = frozenset(
    "kilometers kilometres kilometer kilometre km miles mile meters metres meter metre feet foot inches inch degrees degree seconds "
    "second minutes minute hours hour days day weeks week months month years year decades decade centuries tons tonnes ton kilos "
    "kilograms kilogram kg grams gram pounds pound litres liters litre liter gallons gallon watts kilowatts megawatts gigabytes "
    "terabytes megabytes times calories steps points acres hectares knots volts".split()
)
_TIME = frozenset("second minute hour day week month year night time person head trip".split())
_STOP = frozenset(  # words that are rarely the thing a sentence is about, though a picture would match them
    "thing things way lot lots bit kind part point end side place line number group set list time times day days week month year "
    "years hour hours minute minutes second seconds right left back top use look watch play see note link like love help share "
    "check star change order case face hand hands power light table record order trip start stop close open turn work need want "
    "tag target sign fan well fall spring second park bat bar state box shot run walk drive fly fire question answer man guy "
    "world model paper cell cost price class study order report shape space free hot cold high low small big new old good bad play copy stack step steps cross link note notes log plug image stamp path mask seal "
    "percent upload download exam pulse exit record records question warning touch lead".split()
)
_LEAD = frozenset(
    "a an the this that these those my your our their his her its every each one two three some any many most few all no another "
    "of to in on at for with from by about into over under through between and or than as per inside onto across".split()
)
_DOERS = frozenset(
    "i you he she it we they who that which then now also always never still often usually just will would can could should to".split()
)
_IRREGULAR = {"people": "people", "children": "child", "men": "man", "women": "woman", "feet": "foot", "teeth": "tooth", "mice": "mouse",
              "leaves": "leaf", "knives": "knife", "loaves": "loaf", "wolves": "wolf", "buses": "bus", "geese": "goose", "lives": "life"}  # fmt: skip


@dataclass(frozen=True)
class Word:
    """One spoken word in scene time (seconds)."""

    t0: float
    t1: float
    text: str


@dataclass(frozen=True)
class Amount:
    """A number as said, on words ``i0..i1`` (both counted)."""

    i0: int
    i1: int
    value: float  # as shown
    size: float  # what it stands for, to compare and to count with
    format: dict = field(hash=False)
    label: tuple[int, int] | None = None
    icon: str = ""
    noun: int = -1
    below: bool = False  # said to be below zero: a drawing of ``value`` would say something else, so there is none


@dataclass(frozen=True)
class Share:
    """``part`` of ``whole``, on words ``i0..i1``; ``at`` is the word the whole is said on."""

    i0: int
    i1: int
    part: int
    whole: int
    at: int
    icon: str = ""
    noun: int = -1
    label: tuple[int, int] | None = None
    times: int = 1  # drawn as this many times as many: half of ten things, not of two


@dataclass(frozen=True)
class Year:
    i0: int
    i1: int
    value: int


@dataclass(frozen=True)
class Thing:
    i: int
    j: int
    icon: str
    noun: bool = True  # False: what somebody does ("adults sleep"), which makes a picture and no label


@dataclass(frozen=True)
class Place:
    i: int
    j: int
    name: str
    lon: float
    lat: float
    land: str


_T = TypeVar("_T")
_forms: ContextVar[dict | None] = ContextVar("word_forms", default=None)


@contextmanager
def word_cache() -> Generator[None, None, None]:
    """Share word lookups across overlapping scene candidates in one request."""
    token = _forms.set({read: functools.cache(read) for read in (_bare, _ends, _stops, _single)})
    try:
        yield
    finally:
        _forms.reset(token)


def _lookup(read: Callable[[str], _T], text: str) -> _T:
    forms = _forms.get()
    return (forms[read] if forms is not None else read)(text)


def bare(text: str) -> str:
    return _lookup(_bare, text)


def _bare(text: str) -> str:
    return re.sub(r"^[^\w$£€]+|[^\w%]+$", "", text.replace("\u2019", "'")).lower()


def ends(text: str) -> bool:
    """Whether the speaker's phrase ends here (a comma, a full stop)."""
    return _lookup(_ends, text)


def _ends(text: str) -> bool:
    return bool(re.search(r"[.!?,;:…][\"'\u201d\u2019)]*$", text))


def stops(text: str) -> bool:
    return _lookup(_stops, text)


def _stops(text: str) -> bool:
    return bool(re.search(r"[.!?…][\"'\u201d\u2019)]*$", text))


def single(word: str) -> str:
    return _lookup(_single, word)


def _single(word: str) -> str:
    if word in _IRREGULAR:
        return _IRREGULAR[word]
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes", "zes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


@functools.lru_cache(maxsize=1)
def _names() -> dict[str, str]:
    """Word (or two words) -> pictogram, only where one is clearly meant: a pictogram's own name, and our list. The
    pictograms' search tags are looser than that ("pump" would draw a charging station), so a writer sees them and the
    rules do not."""
    known = S.icons()
    out: dict[str, str] = {}
    for name in known:
        base = name.replace("-", " ")
        out[single(base)] = name
        if " " not in base:
            out[base] = name
    for name, words in json.loads((S.DATA / "words.json").read_text(encoding="utf-8")).items():
        for w in words:
            out[w] = name
    return out


_PLAIN = re.compile(r"^[a-z][a-z'-]*$")


def thing(words: Sequence[Word], i: int) -> Thing | None:
    """The thing named by word ``i`` (or ``i`` and the next), when it stands where a noun stands."""
    b = bare(words[i].text)
    if not _PLAIN.match(b):
        return None
    names = _names()
    if i + 1 < len(words) and not ends(words[i].text):
        two = f"{single(b)} {single(bare(words[i + 1].text))}"
        if two in names and names[two] in S.icons():
            return Thing(i, i + 1, names[two])
    one = single(b)
    if i and not ends(words[i - 1].text) and bare(words[i - 1].text) in _DOERS:
        return None  # "it pumps", "then drives": what is done
    if b in _STOP or one in _STOP or is_function(b) or one not in names or b in UNITS:
        return None
    if b != one and i and not ends(words[i - 1].text):
        p = bare(words[i - 1].text)
        if single(p) == p and p in names and not is_function(p):
            return None  # "a tree gives": what a thing does
    if i and not ends(words[i - 1].text):
        p = bare(words[i - 1].text)
        if single(p) != p and not is_function(p) and p not in _LEAD:
            return Thing(i, i, names[one], False)  # "three adults sleep"
    # a noun: after an article, a preposition, a number, or an adjective that follows one; or a plural
    k, near = i - 1, 0
    while k >= 0 and near < 3 and not ends(words[k].text):
        p = bare(words[k].text)
        if p in _LEAD or p in _ONES or p in _TENS or p in _SCALE or _DIGITS.match(p) or p.endswith("'s"):
            return Thing(i, i, names[one])
        if is_function(p):
            break
        k, near = k - 1, near + 1
    if b != one and (i == 0 or ends(words[i - 1].text) or near == 0):
        return Thing(i, i, names[one])
    return None


def phrase(words: Sequence[Word], t: Thing) -> tuple[int, int] | None:
    """The speaker's own words for a thing: "coffee tree", "cup of coffee"; None for what is done."""
    if not t.noun:
        return None
    k = t.i
    while k and t.i - k < 2 and not ends(words[k - 1].text):
        b = bare(words[k - 1].text)
        if b in _LEAD or b in _ONES or b in _TENS or is_function(b) or not _PLAIN.match(b) or b.endswith("ly"):
            break
        k -= 1
    first = k if k < t.i and k and bare(words[k - 1].text) in _LEAD | _ONES.keys() and not ends(words[k - 1].text) else t.i
    last = t.j
    if last + 2 < len(words) and not ends(words[last].text) and bare(words[last + 1].text) == "of":
        b = bare(words[last + 2].text)
        if _PLAIN.match(b) and not is_function(b) and b not in _LEAD:
            last += 2
    return first, last


_LINKS = frozenset(
    "into becomes become became becoming gives give gave makes make produces produce produced yields yield creates create created "
    "causes cause caused leads lead led feeds holds hold contains contain powers forms builds".split()
)
_IT = frozenset("it they this these that those each which".split())
_NOBODY = frozenset("takes took is was costs needs".split())  # "it" before these is often nobody
_BREAK = frozenset("and but while or than if because whereas though although so yet".split())
_ONE_OF = frozenset("each every a an one single".split())


def speaks_of(words: Sequence[Word], at: int, icon: str) -> bool:
    """Whether the clause that word ``at`` is in names ``icon``, or goes on about it ("it", "she", "they")."""
    names = _names()
    start = next((k + 1 for k in range(at - 1, -1, -1) if ends(words[k].text) or bare(words[k].text) in _BREAK - {"than"}), 0)
    for k in range(start, at):
        b = bare(words[k].text)
        if icon in (names.get(b), names.get(single(b))) or (icon == "users-three" and b == "people"):
            return True
        if b in ("it", "he", "she", "they") and bare(words[k + 1].text) not in _NOBODY:
            return True
    return False


def linked(words: Sequence[Word], to: int, icon: str) -> str:
    """Whether the words say that ``icon`` leads to, becomes or holds what is named at word ``to``: "" when they do not,
    "each" when they say it of a single one ("each cherry holds two beans"), else "yes". Only this earns an arrow."""
    names = _names()
    start = next((k + 1 for k in range(to - 1, -1, -1) if stops(words[k].text)), 0)
    for v in range(to - 1, max(start, to - 6) - 1, -1):
        b = bare(words[v].text)
        if ends(words[v].text) or b in _NOT or b in _BREAK:
            return ""
        if b not in _LINKS:
            continue
        for k in range(v - 1, max(start, v - 7) - 1, -1):
            b = bare(words[k].text)
            if ends(words[k].text) or b in _NOT:
                return ""
            if names.get(single(b)) == icon or names.get(b) == icon:
                near = {bare(w.text) for w in words[max(start, k - 2) : k]}
                return "each" if near & _ONE_OF else "yes"
            if b == "it" and bare(words[k + 1].text) in _NOBODY:
                return ""  # "it takes ten eggs to make a cake"
            if b in _IT:
                return "each" if b == "each" else "yes"
        return ""
    return ""


def _figure(words: Sequence[Word], i: int) -> tuple[int, float, float, str, str, int] | None:
    """The number that starts at word ``i``: (last word, value shown, size, before, after, decimals)."""
    n = len(words)
    b = bare(words[i].text)
    if re.match(r"[^\w$\u00a3\u20ac.]*[$\u00a3\u20ac]?[^\w.]?\.\d", words[i].text):  # .5% is a half; ...17% is not
        b = re.sub(r"^([$\u00a3\u20ac]?)\.?", r"\g<1>0.", b)
    before, after, decimals = "", "", 0
    if m := _DIGITS.match(b):
        value = float(m[2].replace(",", "") + (m[3] or ""))
        before, decimals = m[1], len(m[3]) - 1 if m[3] else 0
        scale = {"k": 1e3, "m": 1e6, "bn": 1e9}.get((m[4] or "").lower(), 1)
        size, j = value * scale, i
        if m[4] == "%":
            after = "%"
        elif m[4]:
            after = m[4]
        if not ends(words[i].text) and i + 1 < n and (s := _SCALE.get(bare(words[i + 1].text))) and scale == 1:
            j = i + 1
            size = value * s
            if s >= 10**6:
                after = " " + bare(words[j].text)
            else:
                value, decimals = size, 0
        return j, value, size, before, after, decimals
    if b == "half" and i + 2 < n and bare(words[i + 1].text) == "a" and bare(words[i + 2].text) in _LARGE:
        s = _SCALE[bare(words[i + 2].text)]
        return i + 2, 0.5 * s, 0.5 * s, "", "", 0
    total, group, half, j, seen, large = 0.0, 0.0, 0.0, i, False, ""
    k = i
    if b in ("a", "an"):
        if i + 1 < n and bare(words[i + 1].text) in _SCALE:
            group, k, seen = 1.0, i + 1, True
        else:
            return None
    while k < n:
        w = bare(words[k].text)
        parts = w.split("-") if "-" in w else [w]
        if all(p in _ONES or p in _TENS for p in parts):
            if seen and group % 100 and not (len(parts) == 1 and parts[0] in _ONES and _ONES[parts[0]] < 10 and group % 10 == 0):
                break  # "twenty ten": two numbers beside each other
            group += sum(_ONES.get(p, _TENS.get(p, 0)) for p in parts)
        elif w == "hundred" and seen:
            group *= 100
        elif w == "and" and seen and not total and [bare(x.text) for x in words[k + 1 : k + 3]] == ["a", "half"]:
            j = k + 2
            if k + 3 < n and bare(words[k + 3].text) in _LARGE:  # "two and a half billion"
                j, large = k + 3, bare(words[k + 3].text)
            half = 0.5
            break
        elif w in _SCALE and seen:
            if w in _LARGE and total == 0:
                large = w
                j = k
                break
            total += group * _SCALE[w]
            group = 0.0
        elif (
            w == "and"
            and seen
            and (group >= 100 or total)
            and k + 1 < n
            and (set(bare(words[k + 1].text).split("-")) & (_ONES.keys() | _TENS.keys()))
        ):
            k += 1
            continue
        else:
            break
        seen, j = True, k
        k += 1
        if ends(words[k - 1].text):
            break
    if not seen:
        return None
    value = total + group + half
    decimals = 1 if half else 0
    if large:
        return j, value, value * _SCALE[large], "", " " + large, decimals
    return j, value, value, "", "", decimals


def _label(words: Sequence[Word], j: int) -> tuple[int, int] | None:
    """The words that say what a number counts: up to its noun, with "of ..." or "per ..." after it."""
    n = len(words)
    if j < 0 or j + 1 >= n or ends(words[j].text):
        return None
    k = j + 1
    if bare(words[k].text) == "of" and k + 1 < n:
        k += 1
        while (
            k + 1 < n
            and bare(words[k].text) in ("the", "all", "our", "its", "their", "those", "these", "my", "your")
            and not ends(words[k].text)
        ):
            k += 1
    first = k
    many = (
        bare(words[j].text) not in ("one", "1", "a", "an", "half") and bare(words[j + 1].text) != "of"
    )  # else a verb: "one cow drinks"
    while k < n and k - first < 3:
        b = bare(words[k].text)
        if (is_function(b) and b not in ("a", "per")) or not _PLAIN.match(b):
            return None
        t = thing(words, k)
        noun = b in UNITS or t is not None or (single(b) != b)
        if t is not None and t.j < n:
            k = t.j  # "swimming pools"
        if b in ("a", "per") or b.endswith("'s"):  # "the town's power"
            noun = False
        if noun and many and single(b) == b and b not in (*UNITS, *_IRREGULAR) and k + 1 < n and not ends(words[k].text):
            nxt = bare(words[k + 1].text)
            if single(nxt) != nxt and _PLAIN.match(nxt) and not is_function(nxt):
                k += 1  # "a hundred lightning bolts"
        if noun or ends(words[k].text):
            break
        k += 1
    else:
        return None
    if k >= n:
        return None
    if (
        not ends(words[k].text)
        and k + 2 < n
        and bare(words[k + 1].text) in ("a", "per", "every", "each")
        and bare(words[k + 2].text) in _TIME
    ):
        k += 2
    elif (
        not ends(words[k].text)
        and k + 2 < n
        and bare(words[k + 1].text) == "of"
        and _PLAIN.match(bare(words[k + 2].text))
        and not is_function(bare(words[k + 2].text))
    ):
        k += 2
    return first, k


_IS = frozenset(  # between what a value is said of and the value
    "is was are were made makes make has have had got gets reached reaches hit hits stood stands rose rises fell falls grew grows "
    "dropped drops climbed climbs jumped jumps went goes came comes cost costs earned earns sold sells produced produces used uses "
    "covered covers took takes accounted accounts supplied supplies delivered delivers brought brings generated generates".split()
)


def subject(words: Sequence[Word], a: Amount) -> tuple[int, int] | None:
    """The words that say what ``a`` is a value of: "solar" in "solar made four percent of it". What is counted, when
    nobody does it: "in 2010 there were four whales". None when the sentence does not say."""
    start = next((k + 1 for k in range(a.i0 - 1, -1, -1) if stops(words[k].text)), 0)
    parts, k = [], start  # what stands between the commas
    for i in range(start, a.i0):
        if ends(words[i].text) or i == a.i0 - 1:
            parts.append((k, i))
            k = i + 1
    for lo, hi in reversed(parts):
        verb = next((i for i in range(lo, hi + 1) if bare(words[i].text) in _IS), None)
        if verb is None and hi == a.i0 - 1:
            continue  # nothing there says what it did
        i, j = lo, (hi if verb is None else verb - 1)
        for q in range(lo, j + 1):  # "in 2010 solar was ..."
            if y := _year(words, q):
                i = y.i1 + 1
        while i <= j and (is_function(bare(words[i].text)) or bare(words[i].text) in _LEAD):
            i += 1
        while j >= i and is_function(bare(words[j].text)):
            j -= 1
        if i <= j <= i + 3 and not {bare(w.text) for w in words[i : j + 1]} & _DOERS:
            return i, j
    return a.label if a.label and "%" not in a.format["after"] and not set(bare(words[a.label[1]].text).split()) & UNITS else None


def fate(words: Sequence[Word], j: int) -> tuple[int, int] | None:
    """What is said of the things that word ``j`` names, when that ends the phrase: "were already broken"."""
    if j + 1 >= len(words) or ends(words[j].text) or bare(words[j + 1].text) not in ("is", "are", "was", "were"):
        return None
    last = next((k for k in range(j + 2, min(len(words), j + 6)) if ends(words[k].text) or k == len(words) - 1), None)
    if last is None or any(
        re.search(r"\d", w.text) or bare(w.text) in _ONES.keys() | _TENS.keys() for w in words[j + 1 : last + 1]
    ):
        return None
    return j + 1, last


def _tail(words: Sequence[Word], j: int) -> tuple[int, str, str]:
    """A currency or a percent sign said after the number: (last word, before, after)."""
    if j + 1 < len(words) and not ends(words[j].text):
        b = bare(words[j + 1].text)
        if b in ("percent", "%"):
            return j + 1, "", "%"
        if b == "per" and j + 2 < len(words) and bare(words[j + 2].text) == "cent":
            return j + 2, "", "%"
        if b in _CENTS:
            return j + 1, "", "¢"
        if b in _MONEY:
            return j + 1, _MONEY[b], ""
    return j, "", ""


def _year(words: Sequence[Word], i: int) -> Year | None:
    before = bare(words[i - 1].text) if i and not ends(words[i - 1].text) else ""
    if before not in _YEAR_BEFORE:
        return None
    b = bare(words[i].text)
    j, value = i, 0
    if re.fullmatch(r"(1[5-9]|20)\d\d", b):
        value = int(b)
    elif b in ("eighteen", "nineteen", "twenty") and i + 1 < len(words) and not ends(words[i].text):
        rest = bare(words[i + 1].text).split("-")
        if all(p in _TENS or p in _ONES for p in rest) and 10 <= (low := sum(_TENS.get(p, _ONES.get(p, 0)) for p in rest)):
            j, value = i + 1, {"eighteen": 1800, "nineteen": 1900, "twenty": 2000}[b] + low
            if j + 1 < len(words) and not ends(words[j].text) and bare(words[j + 1].text) in _ONES and low % 10 == 0:
                j, value = j + 1, value + _ONES[bare(words[j + 1].text)]
    if not value:
        return None
    if (
        j + 1 < len(words)
        and not ends(words[j].text)
        and (bare(words[j + 1].text) in UNITS or single(bare(words[j + 1].text)) != bare(words[j + 1].text))
    ):
        return None
    return Year(i, j, value)


def _share(words: Sequence[Word], i: int) -> Share | None:
    """ "nine out of ten", "one in four", "two thirds of", "half of"."""
    n = len(words)
    b = bare(words[i].text)

    def small(k: int) -> int | None:
        if k >= n:
            return None
        w = bare(words[k].text)
        return _ONES.get(w) or _TENS.get(w) or (100 if w == "hundred" else None) or (int(w) if w.isdigit() else None)

    part = small(i)
    found = None
    if part and i + 3 < n and [bare(words[i + 1].text), bare(words[i + 2].text)] == ["out", "of"] and (whole := small(i + 3)):
        found = (part, whole, i + 3)
        if bare(words[i + 3].text) == "every" and (whole := small(i + 4)):
            found = (part, whole, i + 4)
    elif (
        part and i + 2 < n and bare(words[i + 1].text) == "of" and (k := i + 3 if bare(words[i + 2].text) in _THE else i + 2) < n
    ):
        found = (part, whole, k) if (whole := small(k)) and whole > 2 else None
    elif part and i + 2 < n and bare(words[i + 1].text) == "in" and (whole := small(i + 2)) and part < whole <= 100:
        found = (part, whole, i + 2)
    elif (
        (part or b in ("a", "one"))
        and i + 2 < n
        and (whole := _PARTS.get(bare(words[i + 1].text)))
        and bare(words[i + 2].text) == "of"
    ):
        found = (part or 1, whole, i + 1)
    elif b == "half" and i + 1 < n and bare(words[i + 1].text) in ("of", "the", "all"):
        found = (1, 2, i)
    if found is None or not 0 < found[0] < found[1] <= 100:
        return None
    counted = bare(words[found[2]].text) not in _PARTS and b != "half"
    return Share(i, found[2], found[0], found[1], found[2], times=1 if counted else max(1, -(-8 // found[1])))


_ALSO_WORDS = {"Mobile", "Reading", "Nice", "Male", "Same", "Split", "March", "Orange", "Bath", "Police", "Victoria", "Buffalo",
               "Orlando", "Aurora", "Lincoln", "Madison", "Charlotte", "Jackson", "Salem", "Eugene", "Barry", "Moss", "Gary", "Mary", "Leon", "Hail", "Kota", "Naga", "Hull", "Pasto", "Most", "Sale"}  # fmt: skip


@functools.lru_cache(maxsize=1)
def _places() -> dict[str, tuple[str, float, float, str]]:
    w = S.world()
    out: dict[str, tuple[str, float, float, str]] = {}
    for name, (lon, lat) in w["cities"].items():
        if len(name) > 3 and name not in _ALSO_WORDS and not is_function(name.lower()):
            out[name.lower()] = (name, lon, lat, "")
    for land in w["lands"]:
        for name in land["names"]:
            out[name.lower()] = (name, *land["at"], land["names"][0])
    for short, name in {"usa": "United States of America", "america": "United States of America", "united states": "United States of America",
                        "uk": "United Kingdom", "britain": "United Kingdom", "england": "United Kingdom"}.items():  # fmt: skip
        if name.lower() in out:
            out[short] = out[name.lower()]
    return out


def place(words: Sequence[Word], i: int) -> Place | None:
    """A city or a country: written with a capital, up to three words."""
    known = _places()
    if not re.match(r"^\W*[A-Z]", words[i].text):
        return None
    for size in (3, 2, 1):
        if i + size > len(words) or any(ends(w.text) for w in words[i : i + size - 1]):
            continue
        name = " ".join(bare(w.text) for w in words[i : i + size]).removesuffix("'s")
        if name in known and not (size == 1 and i and stops(words[i - 1].text) and name in _names()):
            full, lon, lat, land = known[name]
            return Place(i, i + size - 1, full, lon, lat, land)
    return None


def _one(t: Thing | None) -> Thing | None:
    """The picture of a single one: counted people are drawn one by one, not as groups."""
    return Thing(t.i, t.j, "person") if t and t.icon == "users-three" else t


def _below(words: Sequence[Word], i: int, k: int) -> bool:
    """Whether the number on words ``i..k`` is said to be below zero: minus five, minus something like five, -5%, five degrees
    below zero. A dash in a sentence, a negative trend and "17 percent negative reviews" say nothing about the number."""
    if re.match(rf"[(\"'\u201c]*(?:[{_DASH}]\s*[$\u00a3\u20ac]?|[$\u00a3\u20ac][{_DASH}])\.?\d", words[i].text):
        return True
    q = i - 1
    if q >= 0 and words[q].text in ("-", "\u2212") and bare(words[i].text)[:1].isdigit():
        return True
    while q >= 0 and not ends(words[q].text) and bare(words[q].text) in _HEDGE:
        q -= 1
    if q >= 0 and not ends(words[q].text) and bare(words[q].text) in _MINUS:
        return True
    q = k
    while q + 1 < len(words) and not ends(words[q].text) and bare(words[q + 1].text) in _MEASURE:
        q += 1
    if ends(words[q].text) or q + 1 >= len(words):
        return False
    after, then = bare(words[q + 1].text), bare(words[q + 2].text) if q + 2 < len(words) else ""
    if after == "negative":
        return ends(words[q + 1].text) or not then or is_function(then)
    return after in ("below", "under") and then in ("zero", "freezing", "nought")


def _of_a_point(words: Sequence[Word], i: int) -> bool:
    """ "point five", "two point seven five": the figure at ``i`` is a part of one, and not five."""
    p = i - 1
    while p >= 0 and _ONES.get(bare(words[p].text), 10) < 10 and not ends(words[p].text):  # the digits before it
        p -= 1
    if p < 0 or bare(words[p].text) != "point" or ends(words[p].text):
        return False
    if p == 0:
        return True
    before = bare(words[p - 1].text)
    if before == "some" or (before == "one" and p > 1 and bare(words[p - 2].text) in ("at", "to", "from", "up")):
        return False  # at one point five people left
    return before in _BEFORE_POINT or _figure(words, p - 1) is not None


def amount(words: Sequence[Word], i: int) -> Amount | None:
    """The number said from word ``i`` on, with what it counts."""
    got = _figure(words, i)
    if got is None or _of_a_point(words, i):
        return None
    j, value, size, before, after, decimals = got
    if j + 2 < len(words) and _of_a_point(words, j + 2) and _figure(words, j + 2):
        return None  # "two point five" is not two
    before_word = bare(words[i - 1].text) if i and not ends(words[i - 1].text) else ""
    lead = [bare(w.text) for w in words[max(0, i - 3) : i]]
    if set(lead) & {*_NOT, "between"} or lead[-1:] == ["or"] or (lead[-1:] == ["to"] and i > 1 and _figure(words, i - 2)):
        return None
    if j + 2 < len(words) and not ends(words[j].text) and bare(words[j + 1].text) in ("to", "or") and _figure(words, j + 2):
        return None
    k, money, percent = _tail(words, j)
    before, after = money or before, after + percent
    if percent == "¢":
        size /= 100
    if before_word in _MORE and (before_word != "than" or lead[-2:-1] in (["more"], ["greater"])):
        after += "+" if after in ("", "%") else ""
    elif lead[-2:] in (["less", "than"], ["fewer", "than"]) or before_word == "under":
        before = "<" + before
    elif before_word in _LESS or lead[-2:] == ["close", "to"]:
        before = "~" + before
    group = value >= 1000
    fmt = {"before": before, "after": after, "decimals": decimals, "group": group}
    label = _label(words, k)
    if "%" in after:  # a share of something: "of your weight", or it says nothing
        label = (k + 1, label[1]) if label and bare(words[k + 1].text) == "of" and label[1] - k <= 5 else None
    icon, noun = "", -1
    if label and not money and not percent and "%" not in after:
        said = [bare(w.text) for w in words[label[0] : label[1] + 1]]
        last = next((k for k, b in enumerate(said) if k and b in ("a", "per", "of", "every", "each")), len(said)) - 1
        for q in range(label[0] + last, label[0] - 1, -1) if not set(said[: last + 1]) & UNITS else ():
            if t := _one(thing(words, q)):
                icon, noun = t.icon, q
                break
    return Amount(i, k, value, size, fmt, label, icon, noun, _below(words, i, k))


def found(words: Sequence[Word]) -> list[Any]:
    """Everything a scene could show, in the order it is said; no word is used twice."""
    out: list[Any] = []
    i = 0
    while i < len(words):
        got: Any = _share(words, i)
        if got:
            label = _label(words, got.i1)
            t = next((_one(t) for q in range(label[0], label[1] + 1) if (t := thing(words, q))), None) if label else None
            got = Share(got.i0, got.i1, got.part, got.whole, got.at, t.icon if t else "", t.i if t else -1, label, got.times)
            out.append(got)
            i = max(got.i1, got.noun) + 1
            continue
        if y := _year(words, i):
            out.append(y)
            i = y.i1 + 1
            continue
        a = amount(words, i)
        one = a is not None and a.value == 1 and not a.format["after"] and not a.format["before"]
        if a and not one:
            out.append(a)
            i = (max(a.i1, a.label[1]) if a.label else a.i1) + 1
            continue
        if p := place(words, i):
            out.append(p)
            i = p.j + 1
            continue
        if t := thing(words, i):
            if not ends(words[t.j].text) and t.j + 1 < len(words) and thing(words, t.j + 1):
                i = t.j + 1  # "a container ship" is a ship
                continue
            out.append(t)
            i = t.j + 1
            continue
        i += 1
    return out
