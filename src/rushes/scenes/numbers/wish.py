"""What a request in plain words asks a data picture to show (#1098), read without a model.

Every rule that understands a piece of the request takes it away (`Rest.take`) and leaves a mark of what it was. At the end
only small words may be left (`SMALL`: "show", "the", "of"), and they carry no wish. Anything else, a word, a figure or a
sign, is asked about with these very words: Rushes never lists what it cannot do, it knows only what it used.

Words that were used can still say something else together ("births over deaths", "the highest in 2020"), so what stands
between two of them is looked at too (`_together`).

Invariants:
- No word of a request is left out in silence. Test: tests/test_numbers_wish.py::test_a_word_nothing_used_is_asked_about,
  ::test_what_is_made_is_what_was_asked_for
- A row is only shown or marked when the request names it. Test: tests/test_numbers_wish.py::test_the_same_wish_as_somebody_reads_it
"""

from __future__ import annotations

import calendar
import datetime as dt
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from . import doc as D
from .table import MONTHS, Table

# what a piece that was used leaves behind, one sign for each of its letters
COLUMN, ROW, STRETCH, KIND, X, SOURCE, DONE = (chr(0xE000 + k) for k in range(7))
_MARKS = f"{COLUMN}-{DONE}"  # as a range in a pattern
_USED = {chr(0xE000 + k) for k in range(7)}

SAY = "Say where the numbers come from, for example: source NASA GISTEMP v4"
QUOTE_IT = 'Put the source in quotes: source "NASA GISTEMP v4"'

# words that carry no wish of their own. "not", "only", "or", "by", "per", "over", "other", "every" and "without" do
SMALL = set(
    "a an the this that these those there here it its i we you me us our my your they them is are was were be of in on for as with at and "
    "from show shows showing shown draw draws drawing drawn display make makes create give let see use using please thanks also then "
    "can could will chart charts graph graphs plot picture diagram numbers data table file values figures".split()
)
_THINGS = set("table file data numbers values figures chart charts graph graphs plot picture diagram".split())
_COUNTS = {w: k for k, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_COUNTS |= {"fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "hundred": 100, "a hundred": 100}
_COUNT = rf"(?:\d+|{'|'.join(sorted(_COUNTS, key=len, reverse=True))})"
_UNITS = r"(?:years?|months?|weeks?|days?|hours?|seasons?|quarters?|rows?|values?)"

# a day, a month or season, a year, or another number; 2021 of 2021-06 is none of them, and 1990-2020 are two years
_ONE = r"(\d{4}-\d{2}-\d{2}|\d{4}-\d{2}(?![\d-])|\d{4}(?!\d|-\d{2}(?!\d))|(?<!\d-)(?<![\d.,])\d{1,3}(?![\d%]|[.,]\d)|\d{5,})"
_END = r"(?![\w%\u00b0'])(?!\s*[%\u00b0/*+]|[.,]\d)"
_YEARS = r"(?:(?:the\s+)?(?:years?|months?|days?|seasons?|weeks?)\s+)?"
_RANGE = re.compile(
    rf"(?<![\w.,-])(?:(?:from|in|between|of|during|for)\s+)?{_YEARS}(?:{_ONE}\s*(?:to|until|till|through|-|\u2013|\u2014)|(?<=between ){_ONE}\s+and|(?<=between the years ){_ONE}\s+and)"
    rf"\s*{_YEARS}{_ONE}{_END}",
    re.IGNORECASE,
)
_SINCE = re.compile(
    rf"\b(?:(since|after)\s+{_YEARS}{_ONE}|(from)\s+{_YEARS}{_ONE}\s+(?:on|onwards?)){_END}(?!\s*(?:to|until|till|through|and|-|\u2013)\s*\d)",
    re.IGNORECASE,
)
_UNTIL = re.compile(rf"\b(until|till|up\s+to|before)\s+{_YEARS}{_ONE}{_END}", re.IGNORECASE)
_LATEST = re.compile(
    rf"(?:\b(?:of|in|for|from|during|over)\s+)?\b(?:the\s+)?(last|latest|past|first)\s+(?:({_COUNT})\s+({_UNITS})|(decade|century))\b(?!\s*['-])",
    re.IGNORECASE,
)
_NINETIES = re.compile(
    r"\b(?:in|during|of|from|for)\s+the\s+(?:years?\s+)?(\d{3}0)s\b(?!\s*(?:to|until|till|through|and|-|\u2013|on|onwards?)\b)",
    re.IGNORECASE,
)

_POINT = r"(?:mark(?:ing)?|point(?:ing)?\s+(?:out|at)|highlight(?:ing)?|emphasi[sz](?:e|ing))"
_POINTED = r"(?:marked|pointed\s+out|highlighted|emphasi[sz]ed)"
_UP = r"highest|largest|biggest|strongest|greatest|warmest|hottest|most(?!\s+recent)|maximum|peak"
_DOWN = r"lowest|smallest|weakest|coldest|least|minimum"
_ORDER = {"second": 1, "2nd": 1, "third": 2, "3rd": 2}
_MORE_ORDER = r"fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(?:st|nd|rd|th)"
_EXTREME = re.compile(
    rf"\b(?:the\s+)?(?:({'|'.join(_ORDER)}|{_MORE_ORDER}|{_COUNT})[ -]+)?(?:({_UP})|({_DOWN}))\b(?!-)", re.IGNORECASE
)
_LAST = re.compile(
    rf"\b(?:the\s+(last|latest|first)|(latest|most\s+recent)|(last|first)(?!\s+(?:{_UNITS})))\b(?!-)(?!\s+(?:{_COUNT})\b)",
    re.IGNORECASE,
)
_WARM = re.compile(r"warmest|hottest|coldest", re.IGNORECASE)
_HEAT = re.compile(r"temp|warm|heat|celsius|fahrenheit|kelvin|\u00b0", re.IGNORECASE)
_SUMS = re.compile(
    r"(?:(?:grand|sub)[ -]?)?totals?(?:\s.*)?|sums?|means?|averages?|overall|median|altogether|(?:the\s+)?world|all(?:\s.*)?|insgesamt|gesamt|summe|"
    r"mittel(?:wert)?|durchschnitt|(?:sum|mean|average|total)\s+of\s.*",
    re.IGNORECASE,
)
_QUOTED = (
    r"(?:\"([^\"\n]*)\"|\u201c([^\u201d\"\n]*)[\u201d\"]|\u201e([^\u201c\u201d\n]*)[\u201c\u201d]|\u00ab([^\u00bb\n]*)\u00bb)"
)
_TITLE = re.compile(
    rf"\b(?:(?:with\s+)?(?:the\s+|a\s+)?(?:title|headline)(?:\s+(?:is|as)|\s*[:=])?|titled|(?:call|name)\s+(?:it|this)|called|named)\s*{_QUOTED}",
    re.IGNORECASE,
)
_LABEL = re.compile(rf"\b(?:as|with|saying|with\s+the\s+(?:label|words?))\s+{_QUOTED}", re.IGNORECASE)

# ---------------------------------------------------------------------------------------------------------- the source
_SOURCE = re.compile(
    r"\b(?:the\s+)?(?:source\b(?!\s+of\b)|sources?\b(?=\s*[:=]|\s+(?:is|are)\b))\s*(?:[:=]|\b(?:is|are)\b)?\s*", re.IGNORECASE
)
_JOINS = set("of the and for in on & / de la le les des du der die das und f\u00fcr van von y e et i".split())
_WHOSE = {"the", "a", "an", "my", "our", "your", "their"}
_SHORT = re.compile(r"(?:[^\W\d_]\.)+|St\.|Dr\.|Inc\.|Univ\.|Inst\.|Dept\.|Nat\.", re.IGNORECASE)
# what may follow a source without a comma; every other word could be a part of its name
_THEN = re.compile(
    rf"(?:and\s+|then\s+|please\s+)*(?:as|in|on|with|from|since|between|until|till|before|after|for|of|please|{_POINT}|show|draw|compare|use|called|titled|title|"
    r"starting|only|just|but|not|without|except|the\s+(?:last|first|past))\b",
    re.IGNORECASE,
)
_WISHES = set(
    "bar bars line lines curve curves globe map maps record records counter average averages mean compare mark highlight point show draw "
    "display use only just all every each since until before after between last first past highest lowest but except excluding without not no never "
    "leave omit hide skip drop exclude remove ignore keep other than instead or per by than as with from to title called".split()
)


@dataclass
class Wish:
    """What was read: the document as far as the request goes, and what in it was asked for in so many words."""

    doc: dict[str, Any]
    marks: list[dict] = field(default_factory=list)  # {x, name?, label?}, in the order they are named
    asked: set[str] = field(default_factory=set)


class Rest:
    """What of the request nothing has used yet. Places stay where they are: a used piece is written over."""

    def __init__(self, text: str):
        self.text = text

    def used(self, a: int, b: int, by: str = DONE) -> None:
        self.text = self.text[:a] + by * (b - a) + self.text[b:]

    def take(
        self, pattern: str | re.Pattern[str], by: str = DONE, within: Iterable[tuple[int, int]] | None = None
    ) -> list[re.Match[str]]:
        """Every place the pattern fits (inside ``within``, when given), taken away."""
        rx = re.compile(pattern, re.IGNORECASE) if isinstance(pattern, str) else pattern
        spots = [(0, len(self.text))] if within is None else within
        found = [m for a, b in spots for m in rx.finditer(self.text) if a <= m.start() and m.end() <= b and m.end() > m.start()]
        for m in found:
            self.used(*m.span(), by)
        return found

    def outside(self, spots: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
        out, at = [], 0
        for a, b in sorted(spots):
            out.append((at, a))
            at = max(at, b)
        return [*out, (at, len(self.text))]


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("\u2019", "'").replace("\u00a0", " ").replace("\t", " ").replace("\r", "\n")
    return re.sub(f"[{_MARKS}]", "\ufffd", text)


def _inside(m: re.Match[str]) -> str:
    return " ".join(next((g for g in m.groups() if g is not None), "").split())


def _not_understood(what: str, how: str = "") -> ValueError:
    how = how or "Say which stretch to show (from 1990 to 2000), which rows to mark (mark 1998), or which column"
    return ValueError(f'"{what}" was not understood. {how}')


# ------------------------------------------------------------------------------------------------------- where it is from
def _named(word: str) -> bool:
    """Whether a word can be a part of a name: NASA, v4, stats.gov, and what is written without capitals at all."""
    letters = [c for c in word if c.isalpha()]
    if not letters:
        return word in ("&", "/")
    small = all(c == c.lower() and c != c.upper() for c in letters)
    return not small or bool(re.search(r"\d|[^\W\d_]\.[^\W\d_]{2}", word))


_WORD = re.compile(r"[ ]*([^\s,;()\"]+)")
_VERSION = re.compile(
    r",[ ]*([A-Z][\w-]*(?:[ ][A-Z][\w-]*)*[ ][^\W\d_]+\d(?:[\w.]*\w)?)(?=[ ]*(?:[;\n),]|\.?$|\.\s))"
)  # ", GISTEMP v4"


def _source_end(text: str, at: int, table: Table | None) -> int:
    """Where the name of a source that begins at ``at`` ends (``at``: there is none). Only what looks like a name belongs to
    it: words with a capital or a figure in them, or a single one without. What could be a name or a wish is asked about."""
    end, i, some, small = at, at, 0, False
    if (m := _WORD.match(text, i)) and m[1].lower() in _WHOSE:
        i = m.end()
        if (m := _WORD.match(text, i)) and m[1].lower() == "own":
            i = m.end()
    while m := _WORD.match(text, i):
        word = m[1] if _SHORT.fullmatch(m[1]) else m[1].rstrip(".:!?")
        low, stops = word.lower(), word != m[1]
        if some and low in _JOINS and word == low:
            if small and low != "of":
                break
            i, small = m.end(), False
            if stops:
                break
            continue
        if some and (small or not _named(word)):
            break
        if low in _WISHES | SMALL and low not in ("me", "us"):
            if some:
                raise ValueError(f'"{word}" can be a wish or a part of the source. {QUOTE_IT}')
            break
        if not re.search(r"[^\W\d_]", word) or (not _named(word) and re.search(r"\d", word)):
            break
        end, i, some, small = m.start(1) + len(word), m.end(), some + 1, not _named(word)
        if stops:
            break
    if end == at:
        return at
    if (more := _VERSION.match(text, end)) and not _known(more[1], table):
        if not any(w.lower() in _WISHES | SMALL for w in more[1].split()):
            end = more.end(1)
    after = text[end:]
    if (
        (m := re.match(r"[.:!?]?[ ]+(?=[^\s,;.()!?])(?![-\u2013\u2014]\s)", after))
        and after[0] == " "
        and after[m.end()] not in _USED
    ):
        if not _THEN.match(after, m.end()):
            raise ValueError(f'"{" ".join(after.split()[:3])}" after the source was not understood. {QUOTE_IT}')
    words = text[at:end].split()
    if len(words) > 1:
        around = text[:at] + after
        loud = re.findall(r"[^\W\d_]{2,}", re.sub(_SOURCE, " ", around))
        shouted = all(w.isupper() for w in loud) and any(w.lower() in _WISHES | SMALL for w in loud)
        titled = [w for w in re.findall(r"(?<=[\w,] )[A-Z][a-z]+", around) if w.lower() in _WISHES | SMALL - {"i"}]
        if shouted or titled or _known(" ".join(words[1:]), table):
            raise ValueError(f'It is not clear where the source ends ("{" ".join(words)[:60]}"). {QUOTE_IT}')
    return end


def _known(text: str, table: Table | None) -> bool:
    """Whether a row or a column of the table is named in a text."""
    if table is None:
        return False
    names = {c for c in table.columns if table.kind(c) == "number"}
    names |= {table.text(r, c) for c in table.columns if table.kind(c) == "text" for r in range(len(table.rows))}
    return any(len(n) > 1 and n in text and re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text) for n in names if n[:1].isupper())


def in_file(raw: str) -> str:
    """The source as a line ``# source: ...`` of the file names it."""
    m = re.search(r"^#\s*source\s*:\s*(.+)$", raw, re.IGNORECASE | re.MULTILINE)
    return " ".join(m[1].split()).strip(" .,\"'\u201c\u201d")[: D.SOURCE] if m else ""


def take_source(rest: Rest, table: Table | None = None) -> str:
    """The source as the request names it."""
    quoted = re.compile(_SOURCE.pattern + _QUOTED, re.IGNORECASE)
    if m := quoted.search(rest.text):
        rest.used(*m.span(), SOURCE)
        name = _inside(m)
    elif m := _SOURCE.search(rest.text):
        end = _source_end(rest.text, m.end(), table)
        if end == m.end():
            return ""
        name = " ".join(rest.text[m.end() : end].split())
        name = name if _SHORT.fullmatch(name.split()[-1]) else name.strip(" .,'")
        rest.used(m.start(), end, SOURCE)
    else:
        return ""
    if len(name) > D.SOURCE:
        raise ValueError(f"the source has more than {D.SOURCE} letters. Make it shorter")
    return name


# --------------------------------------------------------------------------------------------------------------- the rows
def there(table: Table, x: str, value: str) -> list[int]:
    return [r for r in range(len(table.rows)) if D.same(table, r, x, value)]


def _day(place: float) -> dt.date:
    return dt.date.fromordinal(int(place))


def steps(table: Table, x: str) -> str:
    """What the rows of ``x`` count: year, month, week, day, season, quarter, hour, or nothing that is known."""
    col = table.column(x)
    if col.kind == "date":
        return col.step
    have = [v for v in col.values if v is not None] if col.kind == "number" else []
    name = x.strip().lower()
    if have and all(v == int(v) and 1000 <= abs(v) <= 2500 for v in have) and not re.search(r"month|week|day|hour|quarter", name):
        return "year"
    return next(
        (u for u in ("year", "month", "week", "day", "hour", "season", "quarter") if have and re.search(rf"\b{u}s?\b", name)), ""
    )


def _covers(table: Table, x: str, said: str) -> tuple[float, float] | None:
    """From where to where on ``x`` a name goes: 2021 among days is all of that year."""
    col = table.column(x)
    if rows := there(table, x, said):
        at = [p for r in rows if (p := col.places[r]) is not None]
        return (min(at), max(at)) if at else None
    if col.kind == "number":
        return (float(said), float(said)) if said.isdigit() else None
    if col.kind != "date" or not (m := re.fullmatch(r"(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?", said)):
        return None
    if col.step == "quarter" and not m[2]:
        return int(m[1]) * 4.0 + 1, int(m[1]) * 4.0 + 4
    if col.step not in ("month", "week", "day"):
        return None
    try:
        first = dt.date(int(m[1]), int(m[2] or 1), int(m[3] or 1))
        month = int(m[2] or 12)
        last = first if m[3] else dt.date(first.year, month, calendar.monthrange(first.year, month)[1])
    except ValueError:
        return None
    return float(first.toordinal()), last.toordinal() + 0.99999


def _by_place(table: Table, x: str) -> list[tuple[float, int]]:
    return sorted((p, r) for r, p in enumerate(table.column(x).places) if p is not None)


def _from_to(table: Table, x: str, low: float | None, high: float | None, said: str) -> dict:
    """The first and the last row between two places: a table that begins later begins there, and nothing outside is shown."""
    rows = _by_place(table, x)
    some = [r for p, r in rows if (low is None or p >= low) and (high is None or p <= high)]
    if not some:
        raise ValueError(f"there are no rows {said} in the column {x!r}")
    if len(some) < 2:
        raise ValueError(f"there is only one row {said} in the column {x!r}. A picture needs two")
    out = {"from": table.text(some[0], x)} if low is not None else {}
    return out | ({"to": table.text(some[-1], x)} if high is not None else {})


def _span(table: Table, x: str, said: str) -> tuple[float, float]:
    if (got := _covers(table, x, said)) is None:
        raise ValueError(f"there is no row {said!r} in the column {x!r}")
    return got


def between(table: Table, x: str, a: str, b: str) -> dict:
    low, high = _span(table, x, a)[0], _span(table, x, b)[1]
    if low > high:
        raise ValueError(f"{a} comes after {b}")
    return _from_to(table, x, low, high, f"from {a} to {b}")


def _months_on(day: dt.date, n: int) -> dt.date:
    k = day.year * 12 + day.month - 1 + n
    y, m = divmod(k, 12)
    if not 1 <= y <= 9999:
        raise ValueError("that is further back than a calendar goes")
    return dt.date(y, m + 1, min(day.day, calendar.monthrange(y, m + 1)[1]))


def _lately(table: Table, x: str, first: bool, n: int, unit: str) -> dict:
    """The rows of "the last 3 months": counted in time, not in rows, unless rows were asked for."""
    rows, col, step = _by_place(table, x), table.column(x), steps(table, x)
    said = f"of the {'first' if first else 'last'} {n} {unit}{'s' if n != 1 else ''}"
    if n < 1 or not rows:
        raise ValueError(f"there are no rows {said}")
    if col.kind == "text" and D.backwards([table.text(r, x) for _, r in rows]):
        raise ValueError(
            f"the rows of {table.name} run from new to old. Say from which row to which, as the column {x!r} writes them"
        )
    begin, end = rows[0][0], rows[-1][0]
    if unit in ("row", "value"):
        some = rows[:n] if first else rows[-n:]
        return _from_to(table, x, None if first else some[0][0], some[-1][0] if first else None, said)
    times = {("quarter", "year"): 4, ("quarter", "quarter"): 1, ("season", "season"): 1}
    if col.kind == "number" and step == unit:
        many: float | None = n
    elif col.kind == "date" and step in ("season", "quarter"):
        many = n * times[(step, unit)] if (step, unit) in times else None
    elif col.kind == "date" and unit == "week":
        many = 7.0 * n if step in ("day", "week") else None
    elif col.kind == "date" and unit in ("day", "hour"):
        many = n / (1 if unit == "day" else 24) if step == "day" else None
    elif col.kind == "date" and unit in ("month", "quarter", "year"):
        months = n * {"month": 1, "quarter": 3, "year": 12}[unit]
        edge = _months_on(_day(begin if first else end), months if first else -months).toordinal() + (begin if first else end) % 1
        return _from_to(table, x, None if first else edge + 1e-6, edge - 1e-6 if first else None, said)
    else:
        many = None
    if many is None:
        raise ValueError(
            f"the rows of the column {x!r} cannot be counted in {unit}s. Say from which row on, as it writes them, for example: since {table.text(rows[0][1], x)}"
        )
    return _from_to(table, x, None if first else end - many + 1e-6, begin + many - 1e-6 if first else None, said)


def _take_stretch(rest: Rest, table: Table, x: str, spots: list[tuple[int, int]]) -> dict:
    """The one stretch the request names. A second one stays, and is asked about."""

    def one(rx: re.Pattern[str]) -> re.Match[str] | None:
        m = next((m for m in rx.finditer(rest.text) if any(a <= m.start() and m.end() <= b for a, b in spots)), None)
        if m:
            rest.used(*m.span(), STRETCH)
        return m

    if m := one(_RANGE):
        a, b = [g for g in m.groups() if g]
        return between(table, x, a, b)
    if m := one(_NINETIES):
        return between(table, x, m[1], str(int(m[1]) + 9))
    if m := one(_LATEST):
        n = {"decade": 10, "century": 100}.get((m[4] or "").lower()) or (int(m[2]) if m[2].isdigit() else _COUNTS[m[2].lower()])
        return _lately(table, x, m[1].lower() == "first", n, (m[3] or "years").lower().rstrip("s"))
    low = high = None
    said = []
    if m := one(_SINCE):
        a, b = _span(table, x, m[2] or m[4])
        low = b + 1e-6 if (m[1] or "").lower() == "after" else a
        said.append(f"{(m[1] or m[3]).lower()} {m[2] or m[4]}")
    if m := one(_UNTIL):
        a, b = _span(table, x, m[2])
        high = a - 1e-6 if m[1].lower() == "before" else b
        said.append(f"{m[1].lower()} {m[2]}")
    return _from_to(table, x, low, high, " and ".join(said)) if said else {}


# ------------------------------------------------------------------------------------------------------------ the columns
_WRITTEN = {
    "max": "maximum", "min": "minimum", "avg": "average", "temp": "temperature", "temps": "temperature", "pop": "population",
    "precip": "precipitation", "mag": "magnitude", "pct": "percent", "qty": "quantity",
}  # fmt: skip


def alike(a: str, b: str) -> bool:
    """Two ways to write one word: rain, rainfall; country, countries; max, maximum."""
    a, b = (_WRITTEN.get(w, w) for w in (a.lower(), b.lower()))
    if a == b:
        return True
    a, b = sorted((a, b), key=len)
    if len(a) < 3 or a.isdigit():
        return False
    return b in (f"{a}s", f"{a}es") or (len(a) > 3 and b == f"{a}fall") or (a.endswith("y") and b == f"{a[:-1]}ies")


def _words(text: str) -> list[str]:
    return re.findall(r"\d+|[^\W\d_]+", text)


def _exactly(name: str) -> re.Pattern[str]:
    """A name as it stands in a text; "US" and "It" are no "us" and "it"."""
    small = name.lower() in SMALL or len(name) == 1
    return re.compile(rf"(?<![\w.,-]){re.escape(name)}(?![\w%]|[.,]\d|-\w)", 0 if small else re.IGNORECASE)


def _take_columns(rest: Rest, table: Table, but: set[str], pointed: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
    """Where the request names which column of numbers."""
    able = [c for c in table.columns if table.kind(c) == "number" and c not in but]
    found: list[tuple[int, int, str]] = []
    for c in sorted(able, key=len, reverse=True):  # "population density" before "population"
        if c.isdigit():  # a column that is called 2020: not where a row or a stretch is named
            spots = rest.outside([*pointed, *(m.span() for rx in (_RANGE, _SINCE, _UNTIL) for m in rx.finditer(rest.text))])
        else:
            spots = [(0, len(rest.text))]
        found += [(*m.span(), c) for m in rest.take(_exactly(c), COLUMN, spots)]
    token = re.compile(r"(?<![\w.,-])(?:\d+|[^\W\d_]+)(?![\w%]|[.,]\d|-\w)")
    while True:
        have = {c for *_, c in found}
        left = [m for m in token.finditer(rest.text) if m[0].lower() not in SMALL or m[0].lower() in _THINGS]
        fits = []
        for c in able:
            mine = [w for w in _words(c) if w.lower() not in SMALL or w.lower() in _THINGS]
            hit = [m for m in left if any(alike(m[0], w) for w in mine)]
            if letters := {m[0].lower() for m in hit if not m[0].isdigit()}:
                spare = sum(not any(alike(m[0], w) for m in hit) for w in mine)
                fits.append((len(letters) + len({m[0] for m in hit if m[0].isdigit()}), c in have, -spare, c, hit))
        if not fits:
            break
        fits.sort(key=lambda f: f[:3], reverse=True)
        *rank, column, hit = fits[0]
        if same := [c for *k, c, other in fits[1:] if k == rank and {m.start() for m in hit} & {m.start() for m in other}]:
            raise ValueError(f"several columns fit that. Say which one to show: {', '.join([column, *same])}")
        found += [(*m.span(), column) for m in hit]
        for m in hit:
            rest.used(*m.span(), COLUMN)
    return sorted(found)


def _take_not(rest: Rest, table: Table) -> tuple[int, str] | None:
    """ "deaths, not births": a column that is named to say that it is not meant."""
    for c in sorted(table.columns, key=len, reverse=True):
        if table.kind(c) == "number" and (
            m := re.search(
                rf"\s*,?\s*(?:and\s+)?\bnot\s+(?:the\s+)?{re.escape(c)}(?=\s*(?:[,;.\n]|$)|\s+as\b)", rest.text, re.IGNORECASE
            )
        ):
            rest.used(*m.span())
            return m.start(), c
    return None


# ------------------------------------------------------------------------------------------------------- what is pointed out
@dataclass
class Named:
    at: int
    x: str = ""
    name: str = ""
    label: str = ""
    way: tuple[str, int, int] | None = None  # (up, down, last, first; which one; how many) until the rows are known


def _regions(rest: Rest) -> list[tuple[int, int]]:
    """What stands behind "mark", to the end of that wish."""
    stop = (
        rf"(?=[;\n{SOURCE}]|\.\s|\.?$|\s+[-\u2013\u2014]\s|(?:\s*,\s*|\s+)(?:and\s+|then\s+|please\s+)*(?:{_POINT}|show|draw|compare|use|called|titled|title|with\s+\S+\s+decimal|"
        r"(?:as|in)\s+(?:an?\s+|the\s+)?(?:bars?|columns?|lines?|curves?|map|globe)|on\s+(?:a|the)\s+(?:map|globe))\b"
        rf"|(?:\s*,\s*|\s+(?={_STRETCH_WORDS}))(?:and\s+|then\s+)?(?:for\s+|of\s+|in\s+|over\s+)?(?:{_STRETCH_WORDS}))"
    )
    out = []
    for m in re.finditer(rf"\b{_POINT}\b", rest.text, re.IGNORECASE):
        end = re.compile(stop, re.IGNORECASE).search(rest.text, m.end())
        out.append((m.end(), end.start() if end else len(rest.text)))
        rest.used(*m.span())
    for m in re.finditer(rf"\bwith\s+([^,;.\n]{{1,80}}?)\s+({_POINTED})\b", rest.text, re.IGNORECASE):
        out.append(m.span(1))
        rest.used(m.start(), m.start(1))
        rest.used(*m.span(2))
    return sorted(out)


_STRETCH_WORDS = r"(?:from|between)\s+(?:the\s+)?(?:years?\s+)?\d|(?:since|until|till|after|before|up\s+to)\s+(?:the\s+)?(?:years?\s+)?\d|the\s+(?:last|past|first)\s+\w+\s+(?:years?|months?|weeks?|days?|hours?|seasons?|quarters?|rows?|values?)\b"


def _take_names(rest: Rest, table: Table, x: str, by: str, pointed: list[tuple[int, int]]) -> list[Named]:
    """The rows that are pointed out by what they are called: "Germany", or on a map "the 1960 earthquake in Chile"."""
    out: list[Named] = []
    names: dict[str, list[int]] = {}
    if table.kind(x) != "number":
        for r, n in enumerate(table.column(x).names):
            names.setdefault(n, []).append(r)
            names.setdefault(table.text(r, x), []).append(r)
    if by:
        for r in range(len(table.rows)):
            names.setdefault(table.text(r, by), []).append(r)
    year = r"(?:\s*\(?\s*(?:of|in|from)?\s*(\d{4})\)?(?![\w-]))?"

    def one(m: re.Match[str], rows: list[int]) -> None:
        rows = list(dict.fromkeys(rows))
        a, b = m.span()
        if by and (y := re.compile(year).match(rest.text, b)) and y[1]:
            if some := [r for r in rows if D.same(table, r, x, y[1])]:
                rows, b = some, y.end()
        if (
            by
            and (y := re.search(r"(?<![\w-])(\d{4})\s+$", rest.text[:a]))
            and (some := [r for r in rows if D.same(table, r, x, y[1])])
        ):
            rows, a = some, y.start()
        if len({table.text(r, x) for r in rows}) > 1:
            when = ", ".join(table.text(r, x) for r in rows[:4])
            raise ValueError(f'"{m[0]}" is the name of {len(rows)} rows. Say which one: {when}')
        out.append(Named(a, table.text(rows[0], x), table.text(rows[0], by) if by else ""))
        rest.used(a, b, ROW)

    low = rest.text.lower()  # a table can have 20,000 names, and a request a few
    for n in sorted((n for n in names if n and n.lower() in low), key=len, reverse=True):  # South Sudan before Sudan
        rx = _exactly(n)
        while m := next((m for a, b in pointed for m in rx.finditer(rest.text, a, b)), None):
            one(m, names[n])
    if by:  # a part of a name: "Chile" of "1960 Great Chilean Earthquake"
        while m := next((m for m in _capitals(rest.text, pointed) if _part_of(m[0], table, by)), None):
            one(m, _part_of(m[0], table, by))
    return out


def _capitals(text: str, spots: list[tuple[int, int]]) -> list[re.Match[str]]:
    rx = re.compile(r"(?<![\w-])[A-Z][^\W\d_]{3,}(?:\s+[A-Z][^\W\d_]{2,})*(?![\w-])")
    return [m for a, b in spots for m in rx.finditer(text, a, b)]


def _part_of(said: str, table: Table, by: str) -> list[int]:
    """The rows whose name has these words in it; Chile is in "Chilean", and Niger is not in "Nigeria"."""
    want = said.lower().split()

    def fits(name: str) -> bool:
        have = re.findall(r"[^\W\d_]+", name.lower())
        return all(any(h in (w, f"{w}n", f"{w}an", f"{w}s") for h in have) for w in want)

    return [r for r in range(len(table.rows)) if fits(table.text(r, by))]


def _take_ways(rest: Rest, table: Table, pointed: list[tuple[int, int]], columns: str) -> list[Named]:
    """ "the highest", "the two lowest", "the last": which rows these are is seen once the stretch is known."""
    out: list[Named] = []
    here = [rest.text[a:b] for a, b in pointed]
    for part in here:
        if re.search(r"\b\w+[ -]to[ -](?:the[ -])?last\b|\bnext[ -]to\b", part, re.IGNORECASE):
            raise ValueError("a row before the last one cannot be marked in words. Name the row")
        if (
            m := re.search(
                rf"\b(?:{_UP}|{_DOWN})\s+(?:\w+\s+)?(drops?|falls?|declines?|decreases?|loss|losses|increases?|rises?|gains?|jumps?|changes?)\b",
                part,
                re.IGNORECASE,
            )
        ) and not any(alike(m[1], w) for w in _words(columns)):
            raise ValueError(f"which row has the largest {m[1].lower()} cannot be told in words. Name the row")
    for m in rest.take(_EXTREME, ROW, pointed):
        rank = (m[1] or "").lower()
        many = int(rank) if rank.isdigit() else _COUNTS.get(rank, 1)
        if (rank and re.fullmatch(_MORE_ORDER, rank) and rank not in _ORDER) or not 1 <= many <= D.MARKS:
            raise ValueError(f"{m[0].strip()!r} cannot be marked in words. Name the row")
        if _WARM.search(m[0]) and not _HEAT.search(columns):
            raise ValueError(
                f"{m[0].strip()!r} is said of temperatures, and nothing in the table says it holds any. Say the highest or the lowest"
            )
        out.append(Named(m.start(), way=("up" if m[2] else "down", _ORDER.get(rank, 0), many)))
        out[-1].name = m[0]
    for m in rest.take(_LAST, ROW, pointed):
        first = "first" in m[0].lower()
        out.append(Named(m.start(), way=("first" if first else "last", 0, 1)))
    return out


def _find(n: Named, table: Table, doc: dict) -> list[dict]:
    """The rows of "the highest" among the ones that are shown."""
    assert n.way is not None
    way, rank, many = n.way
    said, y, x = n.name, doc.get("y") or [], doc["x"]
    s = D.resolve({k: v for k, v in doc.items() if k != "marks"} | {"title": "", "source": ""}, table)
    if way in ("last", "first"):
        c = y[0] if y else ""
        rows = [r for r in s.rows if not c or table.number(r, c) is not None]
        if table.kind(x) == "text" and D.backwards([table.text(r, x) for r in rows]):
            raise ValueError(f"the rows of {table.name} run from new to old: name the row to mark, as the column {x!r} writes it")
        return [_row(table, doc, rows[-1 if way == "last" else 0])]
    if len(y) != 1:
        raise ValueError(
            f"{said.strip()!r}: of which column? Name the row to mark" if y else f"{said.strip()!r}: say of which column"
        )
    if table.kind(x) == "text":
        names = [table.text(r, x) for r in s.rows] + ([table.text(r, doc["name"]) for r in s.rows] if doc.get("name") else [])
        if odd := next((v for v in names if _SUMS.fullmatch(v.strip())), ""):
            raise ValueError(
                f"{odd!r} looks like a row that adds up others. Name the row to mark, or take {odd!r} out of the table"
            )
    rows_ = [(v, r) for r in s.rows if (v := table.number(r, y[0])) is not None]
    least, most = min(v for v, _ in rows_), max(v for v, _ in rows_)
    if least < 0 and re.search(r"largest|biggest|strongest|greatest|smallest|weakest|most|least", said, re.IGNORECASE):
        if not (re.search(r"largest|biggest|strongest|greatest|most", said, re.IGNORECASE) and most > -least):
            raise ValueError(f"{said.strip()!r} can be two things where values lie below zero. Say the highest or the lowest")
    order = sorted(rows_, key=lambda q: -q[0] if way == "up" else q[0])
    return [_row(table, doc, r) for _, r in order[rank : rank + many]]


def _row(table: Table, doc: dict, r: int) -> dict:
    return {"x": table.text(r, doc["x"]), **({"name": table.text(r, doc["name"])[:80]} if doc.get("name") else {})}


# ------------------------------------------------------------------------------------------------------------- the picture
_FORM = r"(?:\s+(?:chart|graph|plot|diagram)s?)?"
_KIND_OF = (
    ("globe", r"\b(?:(?:on|as)\s+)?(?:an?\s+|the\s+)?globe\b"),
    ("map", r"\b(?:(?:on|as)\s+)?(?:an?\s+|the\s+)?maps?\b"),
    ("where", r"\bwhere(?:\s+(?:they|it|these|those)\s+(?:were|was|are|is|happened|hit))?\b|\bplaces\b"),
    ("record", rf"\b(?:the\s+)?(?:highest|largest|biggest|maximum)(?:\s+(?:values?|{COLUMN}+))?\s+so\s+far\b|\brecords?(?:\s+so\s+far)?\b|\b(?:with\s+)?(?:a\s+|the\s+)?counter\b"),
    ("bars", rf"\b(?:as|in)\s+(?:a\s+|the\s+)?columns?{_FORM}(?!\s*{COLUMN})\b|\bbars?{_FORM}\b"),
    ("lines", rf"\b(?:as\s+)?(?:an?\s+|the\s+)?(?:lines?|curves?){_FORM}\b"),
)  # fmt: skip


def _take_kind(rest: Rest) -> str:
    found: list[str] = []
    for kind, pattern in _KIND_OF:
        if rest.take(pattern, KIND):
            found.append(kind)
    if "where" in found:
        found.remove("where")
        found += [] if {"globe", "map"} & set(found) else ["map"]
    if len(found) > 1:
        raise ValueError(f"these are several kinds of picture ({', '.join(found)}). Say one of them")
    return found[0] if found else ""


def _x_words(table: Table, x: str) -> str:
    """What the rows can be called: "years", "countries"."""
    out = {w.lower() for w in _words(x) if len(w) > 2 and w.lower() not in SMALL}
    out |= {u} if (u := steps(table, x)) else set()
    every = {f for w in out for f in (w, f"{w}s", f"{w}es", *([f"{w[:-1]}ies"] if w.endswith("y") else []))}
    return "|".join(sorted(map(re.escape, every), key=len, reverse=True)) or r"(?!)"


_PACE = {
    "year": r"yearly|annual",
    "month": "monthly",
    "week": "weekly",
    "day": "daily",
    "quarter": "quarterly",
    "season": "seasonal",
    "hour": "hourly",
}


def _take_x(rest: Rest, table: Table, x: str, pointed: list[tuple[int, int]]) -> None:
    """Words that say what a row is: "yearly", "per year", "by country", "all the years", "over time"."""
    words, step = _x_words(table, x), steps(table, x)
    out = rest.outside(pointed)
    rest.take(
        rf"\b(?:(?:by|per|each|every|for\s+(?:each|every)|of\s+(?:each|every)|all(?:\s+of)?(?:\s+the)?|over\s+(?:the|all)|across\s+(?:the|all))\s+)?(?:{words})\b",
        X,
        out,
    )
    if step:
        rest.take(rf"\b(?:{_PACE[step]})\b|\bover\s+time\b", X, out)
    rest.take(r"\ball\s+(?:of\s+)?(?:the\s+)?(?:values|numbers|rows|data)\b", DONE, out)
    if pointed:
        rest.take(rf"\b(?:{words}|rows?|value)\b", X, pointed)


# ------------------------------------------------------------------------------------------------------------ what is left
_HARMLESS = (
    r"\b(?:while|when|as)\s+(?:I|we)\s+(?:say|talk|speak|explain|read)(?:\s+(?:this|that|it))?\b",
    r"\b(?:on|over|in|for|during|under)\s+this\s+(?:part|sentence|scene|video|clip|bit)\b",
    r"\b(?:I|we)(?:\s+would|'d)\s+like(?:\s+to\s+(?:see|show|have))?\b|\b(?:I|we)\s+(?:want|need)(?:\s+to\s+(?:see|show|have))?\b",
    rf"\b(?:number|amount|level)s?\s+of\s+(?:the\s+)?(?={COLUMN})",
    rf"\bcolumns?\s+(?={COLUMN})|(?<={COLUMN})\s+columns?\b",
    rf"\b(?:only|just)\s+(?=(?:the\s+|as\s+|a\s+)*[{COLUMN}{STRETCH}{KIND}{ROW}])",
)


def _together(text: str, columns: list[tuple[int, int, str]], pointed: list[tuple[int, int]], comparing: bool) -> None:
    """What was used has to stand together as it was read: two columns, or two marks, are joined by "and" or a comma."""
    joins = r"\band\b|[,;&]|\bvs\b|\bversus\b|\bwith\b" + (r"|\bto\b|\bagainst\b" if comparing else "")
    for (_, a, one), (b, _, two) in zip(columns, columns[1:]):
        gap = text[a:b]
        apart = not re.search(joins, gap, re.IGNORECASE) or re.search(
            r"\b(?:in|of|on|for|from|at)\s+(?:the\s+)?$", gap, re.IGNORECASE
        )
        if one != two and apart:
            said = " ".join(re.sub(f"[{_MARKS}]", " ", gap).split())
            raise _not_understood(f"{one} {said} {two}".replace("  ", " "), 'Join two columns with "and", or name one of them')
    for a, b in pointed:
        rows = [m.span() for m in re.finditer(f"{ROW}+", text[a:b])]
        for (_, p), (q, _) in zip(rows, rows[1:]):
            gap = text[a:b][p:q]
            if not re.search(r"\band\b|[,&]", gap, re.IGNORECASE) or re.search(
                r"\band\s+(?:in|of|at|from|on|for)\b", gap, re.IGNORECASE
            ):
                said = " ".join(re.sub(f"[{_MARKS}]", " ", gap).split())
                raise _not_understood(said or "two rows beside one another", 'Join the rows to mark with "and"')
    if (m := re.search(f"{X}+\\s+with\\s+(?:the\\s+)?{COLUMN}", text)) and not any(a <= m.start() < b for a, b in pointed):
        raise _not_understood("with", "Which rows are shown is said as a stretch: from 1990 to 2000")


_OUT = re.compile(
    r"leav\w+|left|hid(?:e|ing)|skip\w*|drop\w*|omit\w*|exclud\w+|remov\w+|ignor\w+|without|except\w*|but|not|never|don|dont|no",
    re.IGNORECASE,
)


def _left(text: str) -> list[re.Match[str]]:
    """The words, figures and signs nothing has used."""
    loud = bool(re.search(r"[a-z]", text))  # US is no "us", unless everything is written so
    out = []
    for m in re.finditer(rf"[^\W{_MARKS}]+|[^\s\w{_MARKS}]", text):
        w, before = m[0], text[: m.start()]
        if w in ",.;:!?()&" or (w in "-\u2013\u2014" and not re.search(r"\S$", before) and not re.match(r"\S", text[m.end() :])):
            continue
        shout = loud and w.isupper() and w != "I" and (len(w) > 1 or bool(re.search(r"[^.;\n\s]\s*$", before)))
        if w.lower() not in SMALL or shout:
            out.append(m)
    return out


def _said(whole: str, at: int) -> str:
    """The words from ``at`` on, to the next comma: how a message names what was not understood."""
    return " ".join(re.split(r"[,;\n]|\.\s", whole[at:])[0].split()[:4]).strip(" .") or whole[at : at + 1]


def _nothing_left(text: str, whole: str, table: Table, x: str, pointed: list[tuple[int, int]]) -> None:
    """A wish that was not understood is said: a picture of something else would look like an answer."""
    if not (left := _left(text)):
        return
    if out := next((m for m in left if _OUT.fullmatch(m[0])), None):
        raise _not_understood(
            _said(whole, out.start()),
            "A row cannot be left out in words. Say which stretch to show, or take the row out of the table",
        )
    w, at = left[0][0], left[0].start()
    if any(a <= at < b for a, b in pointed) and (w[:1].isupper() or re.fullmatch(r"\d{4,}", w)):
        raise ValueError(f'"{w}" is no row that can be marked. Name it as the column {x!r} does, for example {table.text(0, x)}')
    said, day = _said(whole, at), re.match(_ONE, whole[at:])
    if row := next((v for v in (day[1] if day else "", w) if v and there(table, x, v)), ""):
        raise _not_understood(
            said, f'To point a row out, say "mark {row}". Which rows are shown is said as a stretch: from one row to another'
        )
    raise _not_understood(said)


def read(text: str, table: Table, raw: str = "") -> Wish:
    """What the request asks for. ``ValueError`` says what of it was not understood, or what is missing."""
    whole = _plain(text)
    rest = Rest(whole)
    asked: set[str] = set()
    doc: dict[str, Any] = {"kind": "bars", "file": table.name}

    titles = rest.take(_TITLE)
    if len(titles) > 1:
        raise ValueError("there are two titles. Give one")
    title = _inside(titles[0]) if titles else ""
    if titles and not 1 <= len(title) <= D.TITLE:
        raise ValueError(f"a title has 1 to {D.TITLE} letters, and this one has {len(title)}")
    source = take_source(rest, table)
    if m := rest.take(r"\b(?:with\s+)?(?:a\s+|the\s+)?decimal\s+(comma|point)\b"):
        if len(m) > 1:
            raise ValueError("say once which mark has the decimals")
        doc["decimal"] = "," if m[0][1].lower() == "comma" else "."
        table = table.told(doc["decimal"])
    if m := rest.take(r"\bwith\s+(\d|no|one|two|three)\s+decimals?\b(?!\s+(?:comma|point))"):
        if len(m) > 1:
            raise ValueError("say once how many decimals to show")
        doc["decimals"] = int(m[0][1]) if m[0][1].isdigit() else {"no": 0, "one": 1, "two": 2, "three": 3}[m[0][1].lower()]
        asked.add("decimals")
    if m := re.search(rf"\b(?:since|until|from|between)\s+(?:{'|'.join(MONTHS)})\b", rest.text, re.IGNORECASE):
        x0, _ = D._columns({"kind": "bars"}, table)  # noqa: SLF001
        raise ValueError(f"{m[0]!r}: name the first and the last row as the column {x0!r} does, for example {table.text(0, x0)}")

    kinds = {c: table.kind(c) for c in table.columns}
    lat, lon = D._whereabouts({}, table)  # noqa: SLF001
    x, first = D._columns({"kind": "bars"}, table)  # noqa: SLF001
    by = next((c for c, k in kinds.items() if k == "text" and c != x), "") if lat and lon else ""
    far = next((c for c in table.columns if kinds[c] == "number" and re.search(r"\bkm\b|reach|radius", c, re.IGNORECASE)), "")

    labels = [(m.start(), _inside(m)) for m in rest.take(_LABEL)]
    pointed = _regions(rest)
    if lost := next((v for p, v in labels if not any(a <= p < b for a, b in pointed)), ""):
        raise _not_understood(lost, 'A title is said as: title "..."; and words beside a row as: mark 1998 as "..."')
    for a, b in pointed:
        part = rest.text[a:b]
        if any(rx.search(part) for rx in (_RANGE, _SINCE, _UNTIL, _NINETIES, _LATEST)):
            raise ValueError("Say the stretch by itself, for example: from 2000 to 2020, mark the highest")
    rest.text = re.sub(r"[\"\u201c\u201d\u201e\u00ab\u00bb]", " ", rest.text)  # another quoted word is a word
    named = _take_names(rest, table, x, by, pointed)
    ways = _take_ways(rest, table, pointed, " ".join([table.name, *(c + table.column(c).unit for c in table.columns if c != x)]))
    named += ways
    for m in rest.take(re.compile(rf"(?<![\w.,-]){_ONE}(?![\w-]|[.,]\d)"), ROW, _rows_in(rest, table, x, pointed)):
        named.append(Named(m.start(), m[1]))

    excluded = _take_not(rest, table)
    spots = _take_columns(rest, table, {x, lat, lon}, pointed)
    columns = list(dict.fromkeys(c for *_, c in spots))
    if excluded:
        at, c = excluded
        if not columns or c in columns or {c for *_, c in spots} != {c for p, _, c in spots if p < at}:
            raise _not_understood(f"not {c}", "Say which column to show")
    beside = {c for a, _, c in spots if any(p <= a < q for p, q in pointed)} - {
        c for a, _, c in spots if not any(p <= a < q for p, q in pointed)
    }
    if beside and len(columns) > len(beside):
        raise ValueError(
            f"{', '.join(sorted(beside))}: a row is pointed out in the columns that are shown. Name every column to show before what is marked"
        )
    kind = _take_kind(rest)
    ranges = [m for m in _RANGE.finditer(rest.text)]
    averages = re.search(r"\baverages\b|\bmeans\b|\bcompar\w+\b.*\b(?:average|mean)\b", rest.text, re.IGNORECASE)
    comparing = bool(re.search(r"\bcompar(?:e|ing)\b", rest.text, re.IGNORECASE))
    if not kind and (
        averages or (len(ranges) > 1 and (comparing or re.search(r"\b(?:average|mean)\b", rest.text, re.IGNORECASE)))
    ):
        kind = "averages"
        rest.take(r"\b(?:the\s+)?(?:averages?|means?)\b|\bcompar(?:e|ing)\b", KIND)
    elif comparing and len(columns) > 1:
        rest.take(r"\bcompar(?:e|ing)\b", KIND)
        kind = kind or "lines"
    if kind:
        asked.add("kind")
    if kind in D.PLACES and not (lat and lon):
        raise ValueError(f"{table.name} has no columns of latitude and longitude, and a {kind} needs them")
    if not kind and lat and lon:
        kind = "globe" if far else "map"
    if not kind:
        have = [v for r in range(len(table.rows)) if first and (v := table.number(r, first[0])) is not None]
        kind = "lines" if len(columns) > 1 or (have and min(have) >= 0 and kinds[x] != "text" and len(have) > 12) else "bars"
        asked |= {"kind"} if len(columns) > 1 else set()
    doc["kind"] = kind

    if kind in D.PLACES:
        doc |= {"lat": lat, "lon": lon}
        if by:
            doc["name"] = by
        if kind == "globe" and far:
            doc["reach"] = far
            rest.take(r"\breach(?:es)?\b", COLUMN)
        size = [c for c in columns if c != doc.get("reach")]
        if len(size) > 1:
            raise ValueError(f"the size of a dot stands for one column. Say which one: {', '.join(size)}")
        if size:
            doc["y"] = size
            asked.add("y")
    else:
        others = [c for c, k in kinds.items() if k == "number" and c not in (x, lat, lon)]
        if not others:
            raise ValueError(f"{table.name} has no column of numbers")
        if not columns and len(others) > 1:
            raise ValueError(f"{table.name} has several columns of numbers. Say which one to show: {', '.join(others[:8])}")
        if kind != "lines" and len(columns) > 1:
            raise ValueError(f"{kind} shows one column. Say which one, or ask for lines: {', '.join(columns)}")
        if len(columns) > D.LINES:
            raise ValueError(f"lines shows at most {D.LINES} columns, not {len(columns)}")
        doc["y"] = columns or others
        asked.add("y")
    doc["x"] = x
    if ask := next((q for c in dict.fromkeys((x, *(doc.get("y") or []))) if (q := D.question(table, c))), ""):
        raise ValueError(f'{ask}. In words: "with a decimal comma" or "with a decimal point"')
    # the file's own name says what is in it: "the yearly temperature" of temperature.csv
    own = [w for w in _words(re.sub(r"\.\w+$", "", table.name)) if len(w) > 2 and not w.isdigit()]
    alone = not columns or list(kinds.values()).count("number") - (kinds[x] == "number") == 1
    for word in {f for w in own if w.lower() not in _WISHES for f in (w, f"{w}s")}:
        rest.take(rf"\b{re.escape(word)}\b" + ("" if alone else rf"(?=\s+{COLUMN})"))

    if kind == "averages":
        if len(ranges) < 2:
            raise ValueError(
                "Say which two stretches to compare, for example: compare the average of 1900 to 1930 with 1990 to 2020"
            )
        doc["groups"] = []
        for m in ranges[:2]:
            doc["groups"].append(between(table, x, *[g for g in m.groups() if g]))
            rest.used(*m.span(), STRETCH)
        asked.add("groups")
        rest.take(r"\b(?:to|against|versus|vs)\b")
        if pointed:
            raise ValueError("averages points out its two stretches and no single rows")
    else:
        doc |= _take_stretch(rest, table, x, rest.outside(pointed))
    asked |= {"from", "to"}
    _take_x(rest, table, x, pointed)
    for pattern in _HARMLESS:
        rest.take(pattern)
    _together(rest.text, spots, pointed, comparing)
    if kind == "lines" and len(columns) > 1:
        rest.take(r"\b(?:versus|vs|against|to)\b" if comparing else r"\b(?:versus|vs)\b")
    _nothing_left(rest.text, whole, table, x, pointed)
    for a, b in pointed:
        if not any(a <= n.at < b for n in named):
            raise _not_understood(
                " ".join(whole[a:b].split())[:60] or "mark",
                f"Name the row to mark as the column {x!r} does, for example {table.text(0, x)}",
            )

    marks: list[dict] = []
    for n in sorted(named, key=lambda n: n.at):
        rows = _find(n, table, doc) if n.way else [{"x": n.x, **({"name": n.name[:80]} if n.name else {})}]
        after = [(p, v) for p, v in labels if n.at < p and not any(n.at < o.at < p for o in named)]
        if after:
            if len(rows) > 1 or len(after) > 1:
                raise ValueError(f'"{after[-1][1]}": say beside which one row this stands')
            if not 1 <= len(after[0][1]) <= D.LABEL:
                raise ValueError(f"the words beside a value have 1 to {D.LABEL} letters")
            rows[0]["label"] = after[0][1]
        marks += [r for r in rows if r not in marks]
    most = 1 if kind == "globe" else D.MARKS
    if len(marks) > most:
        raise ValueError(f"{kind} points out at most {most} row{'s' if most > 1 else ''}, not {len(marks)}")
    if marks:
        asked.add("marks")
    what = " and ".join(doc.get("y") or [re.sub(r"\.\w+$", "", table.name).replace("-", " ").replace("_", " ")])
    doc["title"] = title or (what[:1].upper() + what[1:])[: D.TITLE]
    if title:
        asked.add("title")
    source = source or in_file(raw)
    if not source:
        raise ValueError(SAY)
    return Wish(doc | {"source": source}, marks, asked)


def _rows_in(rest: Rest, table: Table, x: str, pointed: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Where a pointed out number is a row."""
    rx = re.compile(rf"(?<![\w.,-]){_ONE}(?![\w-]|[.,]\d)")
    return [m.span() for a, b in pointed for m in rx.finditer(rest.text, a, b) if there(table, x, m[1])]
