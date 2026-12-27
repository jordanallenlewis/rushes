"""What a request in plain words asks a data picture to show (#1098), read without a model.

Every rule that understands a piece of the request takes it away (`Rest.take`) and leaves a mark of what it was. At the end
only small words may be left (`SMALL`: "show", "the", "of"), and they carry no wish. Anything else, a word, a figure or a
sign, is asked about with these very words: Rushes never lists what it cannot do, it knows only what it used.

Words that were used can still say something else together ("births over deaths", "the highest in 2020"), so what stands
between two of them is looked at too (`_together`).

Invariants:
- No word of a request is left out in silence. Test: tests/test_numbers_wish.py::test_a_word_nothing_used_is_asked_about
  Test: tests/test_numbers_wish.py::test_what_is_made_is_what_was_asked_for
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
from .table import MONTHS, Table, is_place

# what a piece that was used leaves behind, one sign for each of its letters
COLUMN, ROW, STRETCH, KIND, X, SOURCE, DONE = (chr(0xE000 + k) for k in range(7))
_MARKS = f"{COLUMN}-{DONE}"  # as a range in a pattern
_USED = {chr(0xE000 + k) for k in range(7)}

SAY = "Say where the numbers come from, for example: source NASA GISTEMP v4"
QUOTE_IT = 'Put the source in quotes: source "NASA GISTEMP v4"'

# words that carry no wish of their own, wherever they stand. A verb or a pronoun only does so in `_PHRASES`: "us" can be a
# country, "let" and "draws" the end of a column's name. "not", "only", "or", "by", "per", "over", "other", "every" and "without" do
SMALL = set(
    "a an the this that these those here my our is are be of in on for as with at and from please thanks also chart graph plot picture diagram".split()
)
# and words that are small or a name: a column or a row that is called so is asked about, unless it is written as a name
_EITHER = SMALL | set(
    "us it its me you your we i them they there let see use using can could will was were show shows draw draws make makes give charts graphs".split()
)
# the few of them that say nothing more inside "mark ...": there "us" and "it" are no pronouns
SMALL_IN_MARK = set("a an the and of in on at for with also please that".split())
_COUNTS = {w: k for k, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_COUNTS |= {"fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "hundred": 100, "a hundred": 100}
_COUNT = rf"(?:\d+|{'|'.join(sorted(_COUNTS, key=len, reverse=True))})"
_UNITS = r"(?:years?|months?|weeks?|days?|hours?|seasons?|quarters?|rows?|values?)"

# a day, a month or season, a year, or another number; 2021 of 2021-06 is none of them, and 1990-2020 are two years
_ONE = r"(\d{4}-\d{2}-\d{2}|\d{4}-\d{2}(?![\d-])|\d{4}(?!\d|-\d{2}(?!\d))|(?<!\d-)(?<![\d.,])\d{1,3}(?![\d%]|[.,]\d)|\d{5,})"
# "since 10 years" and "up to 2000 births" count something, and name no row
_END = rf"(?![\w%\u00b0'])(?!\s*[%\u00b0/*+]|[.,]\d)(?!\s+(?:{_UNITS}\b|(?:the\s+)?{COLUMN}))"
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
    rf"(?:\b(?:of|in|for|from|during|over)\s+)?\b(?:the\s+)?(last|latest|past|first)\s+(?:({_COUNT})\s+({_UNITS})|(decade))\b(?!\s*['-])",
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
_FORCE = re.compile(r"mag|strength|force|power|wind|intens", re.IGNORECASE)
_SUMS = re.compile(
    r"(?:.*[\s-])?(?:sub)?totals?(?:\s.*)?|sums?|means?|averages?|overall|median|altogether|(?:the\s+)?world|all(?:\s.*)?|others?|the\s+rest|rest|insgesamt|gesamt|summe|totaal|totale|ensemble|"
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
_JOINS = set("of the and in on & / de la le les des du der die das und f\u00fcr van von y e et i".split())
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
    "leave omit hide skip drop exclude remove ignore keep other than instead or per by than as with from to title called percent percentage total sum share median pie donut smooth smoothed horizontal vertical log logarithmic "
    "sorted reversed inverted stacked cumulative sideways upside".split()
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
_VERSION = re.compile(r",[ ]*([A-Z]{2,}[\w-]*[ ][^\W\d_]+\d(?:[\w.]*\w)?)(?=[ ]*(?:[;\n),]|\.?$|\.\s))")  # ", GISTEMP v4"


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
        if low in _WISHES | SMALL and low not in ("me", "us") and not (some and low in ("chart", "charts")):
            if some:
                raise ValueError(f'"{word}" can be a wish or a part of the source. {QUOTE_IT}')
            break
        if not some and not _named(word) and low not in ("me", "us") and i == at:
            raise ValueError(f'"{word}" after the source is not clear. {QUOTE_IT}')  # source unknown, source below
        if some and D.is_unit(word) and len(word) > 1:
            raise ValueError(f'"{word}" can be a unit or a part of the source. {QUOTE_IT}')
        if some and low.endswith(("ed", "ing")) and len(low) > 4:
            raise ValueError(f'"{word}" can be a wish or a part of the source. {QUOTE_IT}')  # Reversed, Sorted
        if not re.search(r"[^\W\d_]", word) or (not _named(word) and re.search(r"\d", word)):
            break
        end, i, some, small = m.start(1) + len(word), m.end(), some + 1, not _named(word)
        if stops:
            break
    if end == at:
        return at
    if text[at:end].strip(" .").lower() in ("tbd", "n/a", "na", "none", "unknown", "missing", "tba", "?"):
        raise ValueError(SAY)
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
    names = {c for c in table.columns if table.kind(c) == "number" and len(c) > 2}
    if any(re.search(rf"(?<!\w){re.escape(c)}(?!\w)", text, re.IGNORECASE) for c in names):
        return True
    names = {table.text(r, c) for c in table.columns if table.kind(c) == "text" for r in range(len(table.rows))}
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
    if have and all(v == int(v) and 1000 <= abs(v) <= 2500 for v in have) and _YEARLY.search(name):
        return "year"
    return next((u for u in ("month", "week", "day", "hour", "season", "quarter") if have and re.search(rf"\b{u}s?\b", name)), "")


_YEARLY = re.compile(r"year|jahr|ann|a\u00f1o|\bano\b|\brok\b|\u00e5r|jaar|date|time|when|season|period|^fy$|^column \d+$")


_TIMES = {"year", "month", "week", "day", "hour", "season", "quarter", "minute"}


def pace(table: Table, x: str) -> str:
    """How far the rows of ``x`` stand from one another: days that lie a week apart are weekly."""
    if table.kind(x) == "text" and x.strip().lower() in _TIMES:
        return x.strip().lower()  # January, February in a column that is called month
    if (step := steps(table, x)) != "day" or table.column(x).kind != "date":
        return step
    at = sorted({p for p in table.column(x).places if p is not None})
    if any(p % 1 for p in at):
        return "hour"
    gaps = [int(b - a) for a, b in zip(at, at[1:])]
    usual = max(set(gaps), key=gaps.count) if gaps else 0
    return next(
        (
            u
            for u, days in (
                ("day", (1,)),
                ("week", (7,)),
                ("month", (28, 29, 30, 31)),
                ("quarter", (90, 91, 92)),
                ("year", (365, 366)),
            )
            if usual in days
        ),
        "",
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
    last = calendar.monthrange(y, m + 1)[1]
    if day.day == calendar.monthrange(day.year, day.month)[1]:  # from the end of a month to the end of a month
        return dt.date(y, m + 1, last)
    return dt.date(y, m + 1, min(day.day, last))


def _lately(table: Table, x: str, y: str, first: bool, n: int, unit: str) -> dict:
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
        rows = [q for q in rows if unit == "row" or not y or table.number(q[1], y) is not None]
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


def _take_stretch(rest: Rest, table: Table, x: str, y: str, spots: list[tuple[int, int]]) -> dict:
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
        if m[1].endswith("00"):
            raise ValueError(f"the {m[1]}s can be ten years or a hundred. Say the years: from {m[1]} to {int(m[1]) + 9}")
        return between(table, x, m[1], str(int(m[1]) + 9))
    if m := one(_LATEST):
        n = 10 if m[4] else int(m[2]) if m[2].isdigit() else _COUNTS[m[2].lower()]
        return _lately(table, x, y, m[1].lower() == "first", n, (m[3] or "years").lower().rstrip("s"))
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


_KINDS = {"bar", "bars", "line", "lines", "curve", "curves", "map", "maps", "globe", "record", "records", "places"}
_OTHERS = _KINDS | {"none", "all", "other", "others", "any", "no"}


def _exactly(name: str) -> re.Pattern[str]:
    """A name as it stands in a text; "US" and "It" are no "us" and "it"."""
    small = name.lower() in _EITHER | _OTHERS or len(name) == 1
    return re.compile(rf"(?<![\w.,-]){re.escape(name)}(?![\w%]|[.,]\d|-\w)", 0 if small else re.IGNORECASE)


def _small_names(rest: Rest, table: Table, x: str, by: str) -> None:
    """A column or a row that is called US, It or Will: a small letter leaves open whether it is meant."""
    names = {c for c in table.columns if table.kind(c) == "number"}
    names |= {table.text(r, c) for c in (x, by) if c and table.kind(c) == "text" for r in range(len(table.rows))}
    for c in (c for c in names if len(c.split()) > 1 and c.split()[0].lower() in ("us", "it")):  # "show us sales"
        if m := re.search(rf"(?<!\w){re.escape(c)}(?!\w)", rest.text, re.IGNORECASE):
            if m[0].split()[0].islower():
                raise ValueError(f'"{m[0]}" can be the column {c!r} or a small word before another one. Write {c!r}')
    if m := re.search(r"\b(?:in|for|of|from|with)\s+(?:us|it|them|me|you)\b", rest.text):
        raise _not_understood(m[0])
    for name in (n for n in names if n.lower() in _EITHER | _OTHERS):
        for m in re.finditer(rf"(?<![\w]){re.escape(name)}(?![\w])", rest.text, re.IGNORECASE):
            before, after = rest.text[: m.start()], rest.text[m.end() :]
            if re.search(r"[\"\u201c]$", before) and re.match(r"[\"\u201d]", after):
                rest.text = before + name + after  # in quotes it is the name
            elif m[0] == name and name != name.lower() and name.lower() not in _KINDS:
                continue
            elif re.search(r"\b(?:show|give|let|draw|make)\s+$", before, re.IGNORECASE) and not re.match(
                r"\s*(?:and\b|[,;]|$)", after
            ):
                continue
            else:
                raise ValueError(
                    f'"{m[0]}" can be {name!r} of the table or a small word. Put it in quotes if you mean the name: "{name}"'
                )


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
    short = {c: re.sub(r"\s*[(\[]([^()\[\]]*)[)\]]\s*$", lambda m: "" if D.is_unit(m[1]) else m[0], c) for c in able}
    for c, name in short.items():  # "CO2" of the column "CO2 (ppm)"
        if name and name != c and list(short.values()).count(name) == 1:
            found += [(*m.span(), c) for m in rest.take(_exactly(name), COLUMN)]
    token = re.compile(r"(?<![\w.,-])(?:\d+|[^\W\d_]+)(?![\w%]|[.,]\d|-\w)")
    while True:
        have = {c for *_, c in found}
        left = [m for m in token.finditer(rest.text) if m[0].lower() not in SMALL]
        fits = []
        for c in able:
            mine = _words(re.sub(r"[(\[](.*?)[)\]]", lambda m: " " if D.is_unit(m[1]) else m[0], c))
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
        if rank[2] < 0:
            said = " ".join(m[0] for m in hit)
            raise ValueError(f'"{said}" is a part of the name of the column {column!r}. Say its whole name if you mean it')
        found += [(*m.span(), column) for m in hit]
        for m in hit:
            rest.used(*m.span(), COLUMN)
    found.sort()
    for (_, b, one), (c, _, two) in zip(found, found[1:]):  # "birth and death rate" are two rates
        tail = _words(two)[-1]
        if (
            one != two
            and len(_words(two)) > 1
            and re.fullmatch(r"\s*(?:and|,|&|vs|versus|with|to)\s*(?:and\s+)?(?:the\s+)?", rest.text[b:c], re.IGNORECASE)
        ):
            short = _words(one)
            if other := next(
                (
                    n
                    for n in able
                    if n not in (one, two)
                    and len(_words(n)) == len(short) + 1
                    and alike(_words(n)[-1], tail)
                    and all(alike(v, w) for v, w in zip(_words(n), short))
                ),
                "",
            ):
                raise ValueError(f"is {one!r} or {other!r} meant? Say the whole name of both columns")
        first = _words(one)
        if (
            one != two
            and len(first) > 1
            and re.fullmatch(r"\s*(?:and|,|&|vs|versus|with|to)\s*(?:and\s+)?(?:the\s+)?", rest.text[b:c], re.IGNORECASE)
        ):
            whole = [w.lower() for w in (first[0], *_words(two))]  # "new cases and deaths" are new deaths too
            if other := next((n for n in able if n not in (one, two) and [w.lower() for w in _words(n)] == whole), ""):
                raise ValueError(f"is {two!r} or {other!r} meant? Say the whole name of both columns")
    return found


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
    end: int = 0
    way: tuple[str, int, int] | None = None  # (up, down, last, first; which one; how many) until the rows are known


def _regions(rest: Rest) -> list[tuple[int, int]]:
    """What stands behind "mark", to the end of that wish."""
    stop = (
        rf"(?=[;\n{SOURCE}]|\.\s|\.?$|\s+[-\u2013\u2014]\s|(?:\s*,\s*|\s+)(?:and\s+|then\s+|please\s+)*(?:{_POINT}|show|draw|compare|use|called|titled|title|with\s+\S+\s+decimal|"
        r"(?:as|in)\s+(?:an?\s+|the\s+)?(?:bars?|columns?|lines?|curves?|map|globe)|on\s+(?:a|the)\s+(?:map|globe)|(?:the\s+)?record\s+so\s+far)\b"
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
    out.sort()
    for _, b in out:
        after = rest.text[b:]
        if not (
            m := re.match(
                rf"\s*(,)?\s*(and\s+)?(?:then\s+)?(?:for\s+|of\s+|in\s+|over\s+)?(?:{_STRETCH_WORDS})", after, re.IGNORECASE
            )
        ):
            continue
        # "mark the highest before 2000": the highest of these years, or a picture that ends there?
        if m[2] or not m[1]:
            raise ValueError("Is that the stretch to show? Say it by itself, for example: from 2000 to 2020, mark the highest")
    return out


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
        out.append(Named(a, table.text(rows[0], x), table.text(rows[0], by) if by else "", b))
        rest.used(a, b, ROW)

    low = rest.text.lower()  # a table can have 20,000 names, and a request a few
    for n in sorted((n for n in names if n and n.lower() in low), key=len, reverse=True):  # South Sudan before Sudan
        rx = _exactly(n)
        while m := next((m for a, b in pointed for m in rx.finditer(rest.text, a, b)), None):
            one(m, names[n])
    if by:  # a part of a name: "Chile" of "1960 Great Chilean Earthquake"
        while m := next((m for m in _capitals(rest.text, pointed) if _part_of(m[0], table, by)), None):
            rows = _part_of(m[0], table, by)
            near = [v for v in re.findall(r"(?<![\w-])\d{4}(?![\w-])", " ".join(rest.text[a:b] for a, b in pointed))]
            sure = [r for r in rows if any(D.same(table, r, x, v) for v in near)]
            if len(sure) != 1:
                r = (sure or rows)[0]
                raise ValueError(
                    f'"{m[0]}" is a part of {table.text(r, by)!r}. If you mean it, say when: mark {m[0]} in {table.text(r, x)}'
                )
            one(m, sure)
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
        out.append(Named(m.start(), end=m.end(), way=("up" if m[2] else "down", _ORDER.get(rank, 0), many)))
        out[-1].name = m[0]
    for m in rest.take(_LAST, ROW, pointed):
        first = "first" in m[0].lower()
        out.append(Named(m.start(), end=m.end(), way=("first" if first else "last", 0, 1)))
    return out


def _sums(names: Iterable[str]) -> str:
    """The first name that adds up other rows."""
    return next((v for v in names if _SUMS.fullmatch(v.strip(" :.*")) or "\u03a3" in v or "\u2211" in v), "")


def _find(n: Named, table: Table, doc: dict) -> list[dict]:
    """The rows of "the highest" among the ones that are shown."""
    assert n.way is not None
    way, rank, many = n.way
    said, y, x = n.name, doc.get("y") or [], doc["x"]
    s = D.resolve({k: v for k, v in doc.items() if k != "marks"} | {"title": "", "source": ""}, table)
    names = [table.text(r, x) for r in s.rows] + ([table.text(r, doc["name"]) for r in s.rows] if doc.get("name") else [])
    if table.kind(x) == "text" and way != "first" and (odd := _sums(names)):
        raise ValueError(f"{odd!r} looks like a row that adds up others. Name the row to mark, or take {odd!r} out of the table")
    if way in ("last", "first"):
        c = y[0] if y else ""
        rows = [r for r in s.rows if not c or table.number(r, c) is not None]
        if table.kind(x) == "text" and D.backwards([table.text(r, x) for r in rows]):
            raise ValueError(f"the rows of {table.name} run from new to old: name the row to mark, as the column {x!r} writes it")
        if table.kind(x) == "text" and (why := D.unsorted([table.text(r, x) for r in rows], x)):
            raise ValueError(why)
        return [_row(table, doc, rows[-1 if way == "last" else 0])]
    if len(y) != 1:
        raise ValueError(
            f"{said.strip()!r}: of which column? Name the row to mark" if y else f"{said.strip()!r}: say of which column"
        )
    rows_ = [(v, r) for r in s.rows if (v := table.number(r, y[0])) is not None]
    least, most = min(v for v, _ in rows_), max(v for v, _ in rows_)
    if least < 0 and re.search(r"largest|biggest|strongest|greatest|smallest|weakest|most|least", said, re.IGNORECASE):
        if not (re.search(r"largest|biggest|strongest|greatest|most", said, re.IGNORECASE) and most > -least):
            raise ValueError(f"{said.strip()!r} can be two things where values lie below zero. Say the highest or the lowest")
    drawn = f"{y[0]} {table.column(y[0]).unit} {table.name if sum(table.kind(c) == 'number' for c in table.columns if c != x) == 1 else ''}"
    if _WARM.search(said) and not _HEAT.search(drawn):
        raise ValueError(f"{said.strip()!r} is said of temperatures, and {y[0]!r} is drawn. Say the highest or the lowest")
    if (
        re.search(r"strongest|weakest", said, re.IGNORECASE)
        and not _FORCE.search(drawn)
        and any(_FORCE.search(c) for c in table.columns)
    ):
        raise ValueError(f"{said.strip()!r} can be said of another column than {y[0]!r}. Say the highest or the lowest")
    if re.search(r"\b(?:rank|ranks|ranking|position)\b", y[0], re.IGNORECASE):
        raise ValueError(f"the highest {y[0]} can be the first or the last. Name the row to mark")
    order = sorted(rows_, key=lambda q: -q[0] if way == "up" else q[0])
    inside, beyond = {v for v, _ in order[rank : rank + many]}, [q for k, q in enumerate(order) if not rank <= k < rank + many]
    if equal := [r for v, r in beyond if v in inside]:
        same = ", ".join(table.text(r, x) for r in sorted([*equal, *(r for _, r in order[rank : rank + many])])[:4])
        raise ValueError(f"{said.strip()!r}: {same} have the same value. Name the row to mark")
    return [_row(table, doc, r) for _, r in order[rank : rank + many]]


def _row(table: Table, doc: dict, r: int) -> dict:
    return {"x": table.text(r, doc["x"]), **({"name": table.text(r, doc["name"])[:80]} if doc.get("name") else {})}


# ------------------------------------------------------------------------------------------------------------- the picture
_FORM = r"(?:\s+(?:chart|graph|plot|diagram)s?)?"
_ANY_MEASURE = set("change changes value values v amount number count anomaly mean average data y".split())
_KIND_OF = (
    ("globe", r"\b(?:(?:on|as)\s+)?(?:an?\s+|the\s+)?globe\b"),
    ("map", r"\b(?:(?:on|as)\s+)?(?:an?\s+|the\s+)?maps?\b"),
    ("where", r"\bwhere(?:\s+(?:they|it|these|those)\s+(?:were|was|are|is|happened|hit))?\b|(?<!decimal )\bplaces\b"),
    ("record", rf"\b(?:the\s+)?(?:highest|largest|biggest|maximum)(?:\s+(?:values?|{COLUMN}+))?\s+so\s+far\b|\brecords?\s+so\s+far\b"),
    ("bars", rf"\b(?:as|in)\s+(?:a\s+|the\s+)?columns?{_FORM}(?!\s*{COLUMN})\b|\bbars{_FORM}\b|\bbar\s+(?:chart|graph|plot|diagram)s?\b"),
    ("lines", rf"\b(?:as\s+)?(?:an?\s+|the\s+)?(?:lines?|curves?){_FORM}\b"),
)  # fmt: skip


def _take_kind(rest: Rest, spots: list[tuple[int, int]]) -> str:
    """The kind of picture, from what stands outside of a mark: in "mark 2003 as a record year" it is no kind."""
    found: list[str] = []
    for kind, pattern in _KIND_OF:
        if rest.take(pattern, KIND, spots):
            found.append(kind)
    if "where" in found:
        found.remove("where")
        found += [] if {"globe", "map"} & set(found) else ["map"]
    if len(found) > 1:
        raise ValueError(f"these are several kinds of picture ({', '.join(found)}). Say one of them")
    return found[0] if found else ""


def _x_words(table: Table, x: str) -> str:
    """What the rows can be called: "years", "countries". The rows of "Country or Area" are no areas."""
    name = [w.lower() for w in _words(x) if w.lower() not in ("name", "names", "code")]
    out = {name[0]} if len(name) == 1 and len(name[0]) > 2 and name[0] not in SMALL | _TIMES else set()
    out |= {u} if (u := pace(table, x)) else set()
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


def _take_x(rest: Rest, table: Table, x: str, pointed: list[tuple[int, int]]) -> bool:
    """Words that mean every row: "yearly", "per year", "by country", "all the years", "over time". A single one ("this
    year", "a quarter of the sales", "in my city") names a row, or a share, and stays. Whether the rows were spoken of as time."""
    words, step = _x_words(table, x), pace(table, x)
    many = "|".join(w for w in words.split("|") if w.endswith("s")) or r"(?!)"
    out = rest.outside(pointed)
    each = rest.take(rf"\b(?:by|per|each|every|(?:for|of)\s+(?:each|every))\s+(?:{words})\b(?!\s+of\b)", X, out)
    rest.take(
        rf"(?:\b(?:all(?:\s+of)?(?:\s+the)?|(?:over|across)\s+(?:the|all)|of\s+the|the)\s+|(?<!{COLUMN} )\b)(?:{many})\b(?!\s+of\b)",
        X,
        out,
    )
    if step:
        each += rest.take(rf"\b(?:{_PACE[step]})\b", X, out)
    if step or table.kind(x) == "date":
        each += rest.take(r"\bover\s+time\b", X, out)
    if pointed:
        rest.take(rf"\b(?:{words}|rows?|value)\b", X, pointed)
    return bool(each)


# ------------------------------------------------------------------------------------------------------------ what is left
_PHRASES = (  # what a wish is wrapped in; each has to go on with something
    r"\b(?:can|could)\s+(?:you|we|I)\b(?=\s+(?:please\s+)?(?:show|draw|display|plot|create|make|give|see))",
    r"(?:(?<=^)|(?<=[,;.\n(]))\s*(?:and\s+)?(?:please\s+)?(?:show|draw|display|plot|create|make|give|use|let\s+(?:me|us)\s+see)(?:\s+(?:me|us|it|them)(?!\s*(?:and\b|[,;.&]|$)))?\b(?=\s*\S)(?!\s*(?:and\b|[,;.&]))",
    rf"(?<={DONE})\s+(?:please\s+)?(?:show|draw|display|plot|create|make|give|see)(?:\s+(?:me|us|it))?\b(?=\s+\S)(?!\s*(?:and\b|[,;.&]))",
    rf"\band\s+(?:show|draw|display|plot|make|use)\s+(?:it\s+)?(?=(?:the\s+|a\s+|as\s+)*[{COLUMN}{KIND}{STRETCH}])",
    r"\blet's\s+see\b",
)
_HARMLESS = (
    rf"\bthen\s+(?={DONE})",  # "then mark 2003"; "births, then deaths" would be one after the other
    r"\b(?:while|when|as)\s+(?:I|we)\s+(?:say|talk|speak|explain|read)(?:\s+(?:this|that|it))?\b",
    r"\b(?:on|over|in|for|during|under)\s+this\s+(?:part|sentence|scene|video|clip|bit)\b",
    r"\b(?:I|we)(?:\s+would|'d)\s+like(?:\s+to\s+(?:see|show|have))?\b|\b(?:I|we)\s+(?:want|need)(?:\s+to\s+(?:see|show|have))?\b",
    rf"\b(?:number|amount|level|value|figure)s?\s+(?:of|for)\s+(?:the\s+)?(?={COLUMN})|\bdata\s+(?:of|for|on)\s+(?:the\s+)?(?={COLUMN})",
    rf"(?<={COLUMN})\s+only\b(?=\s*(?:[,;.]|$|{SOURCE}))",
    rf"\bboth\s+(?=(?:the\s+)?{COLUMN}+\s+and\s+(?:the\s+)?{COLUMN})|\b(?:only|just)\s+(?={DONE}+\s+(?:the\s+)?{ROW})",
    rf"\bcolumns?\s+(?={COLUMN})|(?<={COLUMN})\s+columns?\b",
    rf"\b(?:only|just)\s+(?=(?:the\s+|as\s+|a\s+)*[{COLUMN}{STRETCH}{KIND}{ROW}])",
)


_THE_FILE = (
    r"\b(?:(?:from|of|in|with|using)\s+)?(?:this|that|the|my|our)\s+(?:file|table|data)\b(?!\s+(?:of|for|on)\b)",
    r"^\s*(?:please\s+)?(?:show|draw|display|plot)\s+(?:me\s+|us\s+)?(?:the|these|this|my|our)\s+(?:numbers|figures)\b(?!\s+(?:of|for|on)\b)",
    r"\b(?:from|of|with)\s+these\s+numbers\b",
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
    if m := re.search(rf"{X}\s+(?:on|over|by|to|in)\s+(?:the\s+)?{X}", text):  # year on year
        raise _not_understood(
            "one row beside another", "The values are shown as the file has them. Work a change out in the table"
        )
    for a, b in pointed:
        if m := re.search(rf"{ROW}.*\b(?:in|of|on)\s+(?:(?:the|this|that)\s+)?{X}", text[a:b]):
            raise _not_understood("the row in another row", "Name the rows to mark")
    if (m := re.search(f"{X}+\\s+with\\s+(?:the\\s+)?{COLUMN}", text)) and not any(a <= m.start() < b for a, b in pointed):
        raise _not_understood("with", "Which rows are shown is said as a stretch: from 1990 to 2000")


_OUT = re.compile(
    r"leav\w+|hid(?:e|ing)|skip\w*|drop\w*|omit\w*|exclud\w+|remov\w+|ignor\w+|without|except\w*|but|not|never|don|dont|no",
    re.IGNORECASE,
)


def _left(text: str, pointed: list[tuple[int, int]]) -> list[re.Match[str]]:
    """The words, figures and signs nothing has used."""
    loud = bool(re.search(r"[a-z]", text))  # US is no "us", unless everything is written so
    out = []
    for m in re.finditer(rf"[^\W{_MARKS}]+|[^\s\w{_MARKS}]", text):
        w, before = m[0], text[: m.start()]
        if (w in "!?" and re.match(rf"[\w{_MARKS}]", text[m.end() :])) or (
            w in "-\u2013\u2014" and re.search(r"[,;:]\s*$", before)
        ):
            out.append(m)  # "births, !deaths" and "births, - deaths" say something
            continue
        if w in ",.;:!?()&" or (w in "-\u2013\u2014" and not re.search(r"\S$", before) and not re.match(r"\S", text[m.end() :])):
            continue
        shout = loud and w.isupper() and w != "I" and (len(w) > 1 or bool(re.search(r"[^.;\n\s]\s*$", before)))
        small = SMALL_IN_MARK if any(a <= m.start() < b for a, b in pointed) else SMALL
        if w.lower() not in small or shout:
            out.append(m)
    return out


def _said(whole: str, at: int) -> str:
    """The words from ``at`` on, to the next comma: how a message names what was not understood."""
    return " ".join(re.split(r"[,;\n]|\.\s", whole[at:])[0].split()[:4]).strip(" .") or whole[at : at + 1]


def _take_place(rest: Rest, table: Table) -> str:
    """The latitude or longitude that orders the rows, when the request says so: "by latitude". On a map it does not."""
    if re.search(r"\b(?:maps?|globe|where|places)\b", rest.text, re.IGNORECASE):
        return ""
    able = [c for c in table.columns if table.kind(c) == "number" and is_place(c)]
    for c in sorted(able, key=len, reverse=True):
        short = re.escape(re.sub(r"\s*[(\[][^()\[\]]*[)\]]\s*$", "", c) or c)
        rx = rf"\bby\s+(?:the\s+)?(?:{re.escape(c)}|{short})(?![\w(])(?!\s*(?:and|or|,|&|/)\s*(?:by\s+)?(?:the\s+)?\w*l(?:at|on|ng))"
        if m := re.search(rx, rest.text, re.IGNORECASE):
            rest.used(*m.span(), X)
            return c
    if m := re.search(
        r"\bby\s+(?:the\s+)?(latitude|longitude)s?(?![\w(])(?!\s*(?:and|or|,|&|/)\s*(?:by\s+)?(?:the\s+)?\w*l(?:at|on|ng))",
        rest.text,
        re.IGNORECASE,
    ):
        meant = [c for c in able if c in set().union(*D.places_of(table)) and D.lies_on(table, c, m[1].lower())]  # "lat"
        if len(meant) > 1:
            raise ValueError(f'"{m[0]}": say which column orders the rows, {" or ".join(meant)}')
        if meant:
            rest.used(*m.span(), X)
            return meant[0]
    return ""


def _nothing_left(text: str, whole: str, table: Table, x: str, pointed: list[tuple[int, int]]) -> None:
    """A wish that was not understood is said: a picture of something else would look like an answer."""
    if not (left := _left(text, pointed)):
        return
    if out := next((m for m in left if _OUT.fullmatch(m[0])), None):
        raise _not_understood(
            _said(whole, out.start()),
            "A row cannot be left out in words. Say which stretch to show, or take the row out of the table",
        )
    w, at = left[0][0], left[0].start()
    if any(a <= at < b for a, b in pointed) and (w[:1].isupper() or re.fullmatch(r"\d{4,}", w)):
        raise ValueError(f'"{w}" is no row that can be marked. Name it as the column {x!r} does, for example {table.text(0, x)}')
    if re.fullmatch(r"records?", w, re.IGNORECASE):
        raise _not_understood(_said(whole, at), 'For the highest value so far, step by step, say "the record so far"')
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

    for m in _TITLE.finditer(rest.text):  # mark 2008 called "crash": the row, or the picture?
        if re.search(rf"\b{_POINT}\b[^;.\n]*$", rest.text[: m.start()], re.IGNORECASE) and not re.match(
            r"title|headline", m[0], re.IGNORECASE
        ):
            raise ValueError(f'does "{_inside(m)}" name the row or the picture? Say it as: mark 1998 as "...", or: title "..."')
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
        table_, table = table, table.told(doc["decimal"])
        if not any(table_.column(c).ask for c in table.columns):
            raise ValueError(
                "the decimals of this file are already clear, and a picture always has a decimal point. Leave that out"
            )
    if m := rest.take(r"\bwith\s+(\d|no|one|two|three)\s+(?:decimals?(?:\s+places?)?)\b(?!\s+(?:comma|point))"):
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
    sure = D.places_of(table)[0]
    ordered = _take_place(rest, table)
    if ordered:  # "the temperature by latitude"
        x, first = ordered, [c for c, k in kinds.items() if k == "number" and c != ordered and c not in sure][:1]
    # the two columns of a map: "long" beside "short" is none of them, nor is a place that orders the rows
    spot = bool(lat and lon) and {lat, lon} <= sure and not ordered
    by = next((c for c, k in kinds.items() if k == "text" and c != x), "") if spot else ""
    far = next(
        (c for c in table.columns if kinds[c] == "number" and re.search(r"^km$|(?<![^\W\d_])(?:reach|radius)", c, re.IGNORECASE)),
        "",
    )

    if titles and re.match(r"(?:called|named|titled)\b", titles[0][0], re.IGNORECASE):  # "the line called "deaths""
        names = [c for c in table.columns] + [table.text(r, c) for c in (x, by) if c for r in range(len(table.rows))]
        if any(title.lower() == n.lower() for n in names):
            raise ValueError(f'"{title}" is a name in the table. If it is the title, say: title "{title}"')
    for pattern in _THE_FILE:
        rest.take(pattern)
    labels = [(m.start(), _inside(m)) for m in rest.take(_LABEL)]
    pointed = _regions(rest)
    if lost := next((v for p, v in labels if not any(a <= p < b for a, b in pointed)), ""):
        raise _not_understood(lost, 'A title is said as: title "..."; and words beside a row as: mark 1998 as "..."')
    for a, b in pointed:
        part = rest.text[a:b]
        if any(rx.search(part) for rx in (_RANGE, _SINCE, _UNTIL, _NINETIES, _LATEST)):
            raise ValueError("Say the stretch by itself, for example: from 2000 to 2020, mark the highest")
    _small_names(rest, table, x, by)
    rest.text = re.sub(r"[\"\u201c\u201d\u201e\u00ab\u00bb]", " ", rest.text)  # another quoted word is a word
    named = _take_names(rest, table, x, by, pointed)
    ways = _take_ways(rest, table, pointed, " ".join([table.name, *(c + table.column(c).unit for c in table.columns if c != x)]))
    named += ways
    for m in rest.take(re.compile(rf"(?<![\w.,-]){_ONE}(?![\w-]|[.,]\d)"), ROW, _rows_in(rest, table, x, pointed)):
        named.append(Named(m.start(), m[1], end=m.end()))

    excluded = _take_not(rest, table)
    spots = _take_columns(rest, table, {x, lat, lon} if spot else {x}, pointed)
    columns = list(dict.fromkeys(c for *_, c in spots))
    if excluded:
        at, c = excluded
        if not columns or c in columns or {c for *_, c in spots} != {c for p, _, c in spots if p < at}:
            raise _not_understood(f"not {c}", "Say which column to show")
    beside = {c for a, _, c in spots if any(p <= a < q for p, q in pointed)} - {
        c for a, _, c in spots if not any(p <= a < q for p, q in pointed)
    }
    if len(columns) > 1 and any(c != columns[0] and any(p <= a < q for p, q in pointed) for a, _, c in spots):
        raise ValueError(
            f"with several lines a row is marked on the first one, {columns[0]!r}. Name another one first, or show one line"
        )
    if beside and len(columns) > len(beside):
        raise ValueError(
            f"{', '.join(sorted(beside))}: a row is pointed out in the columns that are shown. Name every column to show before what is marked"
        )
    if len(columns) > 1 and re.search(rf"[;,.\n]\s*(?:and\s+|then\s+)?(?:use|show|draw)\s+(?:the\s+)?{COLUMN}", rest.text):
        raise ValueError(f"which columns to show is said twice. Name them once: {', '.join(columns)}")
    kind = _take_kind(rest, rest.outside(pointed))
    ranges = [m for m in _RANGE.finditer(rest.text)]
    averages = re.search(r"\baverages\b|\bcompar\w+\b.*\b(?:average|mean)\b", rest.text, re.IGNORECASE)
    comparing = bool(re.search(r"\bcompar(?:e|ing)\b", rest.text, re.IGNORECASE))
    if not kind and (
        averages or (len(ranges) > 1 and (comparing or re.search(r"\b(?:average|mean)\b", rest.text, re.IGNORECASE)))
    ):
        kind = "averages"
        rest.take(r"\b(?:the\s+)?(?:averages?|means?)\b|\bcompar(?:e|ing)\b", KIND)
    elif comparing and len(columns) > 1:
        rest.take(r"\bcompar(?:e|ing)\b", KIND)
        kind = kind or "lines"
    if kind == "record" and (
        re.search(rf"{KIND}\s+{COLUMN}", rest.text)
        or {w.lower() for c in columns for w in _words(c)} & {"low", "lows", "lowest", "min", "minimum"}
    ):
        raise ValueError("record shows the highest value so far, step by step. If you mean that, say: the record so far")
    if kind == "record" and kinds[x] == "text" and (odd := _sums([table.text(r, x) for r in range(len(table.rows))])):
        raise ValueError(f"{odd!r} looks like a row that adds up others, and would be the record. Take it out of the table")
    if kind:
        asked.add("kind")
    if kind in D.PLACES and not (lat and lon):
        raise ValueError(f"{table.name} has no columns of latitude and longitude, and a {kind} needs them")
    if not kind and spot:
        kind = "globe" if far else "map"
    if not kind:
        have = [v for r in range(len(table.rows)) if first and (v := table.number(r, first[0])) is not None]
        kind = "lines" if len(columns) > 1 or (have and min(have) >= 0 and kinds[x] != "text" and len(have) > 12) else "bars"
        asked |= {"kind"} if len(columns) > 1 else set()
    doc["kind"] = kind

    others = [c for c, k in kinds.items() if k == "number" and c != x and c not in sure]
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
        if not columns and title and (ask := D.unsure({"kind": kind, "x": x, "title": title}, table)):
            raise ValueError(ask)
    if not ordered and (ask := D.unordered(doc, table)):
        raise ValueError(ask + ("" if kind in D.PLACES else f", or say it: by {x}"))
    doc["x"] = x
    if ask := next((q for c in dict.fromkeys((x, *(doc.get("y") or []))) if (q := D.question(table, c))), ""):
        raise ValueError(f'{ask}. In words: "with a decimal comma" or "with a decimal point"')
    # the file's own name says what is in it: "the yearly temperature" of temperature.csv
    own = _words(re.sub(r"\.\w+$", "", table.name))
    rows_ = {table.text(r, x).lower() for r in range(len(table.rows))}
    if len("".join(own)) > 2 and not {w.lower() for w in own} & (
        _WISHES | rows_ | set("yearly annual monthly weekly daily quarterly hourly".split())
    ):  # all of the name, and not a word of it
        plain = columns or len(others) != 1 or D.is_unit(others[0]) or {w.lower() for w in _words(others[0])} <= _ANY_MEASURE
        whole_name = r"[\s-]+".join(map(re.escape, own))
        if not plain and re.search(rf"\b{whole_name}s?\b", rest.text, re.IGNORECASE):  # sales.csv with a column cost
            raise ValueError(f"{table.name} has no column of that name. Say its column: {others[0]}")
        rest.take(rf"\b{whole_name}s?\b" + ("" if not columns else rf"(?=\s+{COLUMN})"))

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
        doc |= _take_stretch(rest, table, x, (doc.get("y") or [""])[0], rest.outside(pointed))
    asked |= {"from", "to"}
    at = [m.start() for m in re.finditer(f"{STRETCH}+", rest.text)]
    if len(columns) > 1 and any(
        min(a for a, _, c in spots if c == columns[0]) < p < max(min(a for a, _, c in spots if c == d) for d in columns)
        for p in at
    ):
        raise ValueError("a stretch holds for all the lines. Say it behind the last column: births and deaths since 2000")
    said_each = _take_x(rest, table, x, pointed)
    fresh = {"new", "daily", "weekly", "monthly", "yearly", "annual"}
    if said_each and (
        new := next(
            (
                n
                for n in others
                for c in columns
                if len(_words(n)) > 1
                and _words(n)[0].lower() in fresh
                and [w.lower() for w in _words(n)[1:]] == [w.lower() for w in _words(c)]
            ),
            "",
        )
    ):
        raise ValueError(f"is {new!r} meant? Say the name of the column")
    if counts := re.search(rf"\bnumbers?\s+of\s+(?:the\s+)?{COLUMN}", rest.text, re.IGNORECASE):
        c = next((c for _, b, c in spots if b >= counts.end()), columns[0])
        if D.has_unit(table, c):
            raise ValueError(f"{c!r} is no number of things: it has a unit. Say its name alone")
    if said_each and kind in D.PLACES and "kind" not in asked:  # "quakes per year": a count, a chart?
        raise ValueError("this table holds places. Say what to draw: on a map, as bars, or as a line")
    if len(columns) > 1 and re.search(rf"{COLUMN}.*\b(?:only|just)\s+(?:the\s+)?{COLUMN}", rest.text, re.DOTALL):
        raise _not_understood("only", "Name the columns to show once")
    for pattern in _PHRASES:
        rest.take(pattern)
    if m := re.search(
        rf"(?:\band\b|[,&])\s+(?:the\s+)?([^\W{_MARKS}]+)(?=\s*(?:$|[,;.\n&{SOURCE}]|and\b))", rest.text, re.IGNORECASE
    ):
        if m[1].lower() in SMALL - {"please", "thanks", "also", "here"}:  # "vitamin C and A", "home wins and draws"
            raise _not_understood(m[1], "Say the whole name of every column and row")
    for pattern in _HARMLESS:
        rest.take(pattern)
    _together(rest.text, spots, pointed, comparing)
    if kind != "averages" and re.search(rf"\bwith\s+{STRETCH}", rest.text):
        raise _not_understood("with", "Which rows are shown is said as a stretch: from 1990 to 2000")
    _one_or_many(named, whole, rest.text, bool(pace(table, x)) or table.kind(x) == "text")
    if table.kind(x) == "number" and steps(table, x) != "year":  # "a weight of 30" of a table by age is no age
        own_ = [n for n in named if not n.way and not n.name]
        beside_ = any(
            re.search(rf"{COLUMN}\s+(?:of\s+)?$", rest.text[: n.at]) or re.match(rf"\s+(?:of\s+)?{COLUMN}", rest.text[n.end :])
            for n in own_
        )
        if beside_ or re.search(rf"{COLUMN}\s+(?:(?:is|of)\s+)?{STRETCH}", rest.text):
            raise ValueError(
                f"is the figure a value, or a row of {x!r}? Say it as: {x} 5 to 10. Rows are not chosen by their values"
            )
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
    order = sorted(named, key=lambda n: n.at)
    for one, two in zip(order, order[1:]):  # mark 1998 and 2010 as "dry": one of them, or both?
        if [a for a, b in pointed if a <= one.at < b] == [a for a, b in pointed if a <= two.at < b]:
            if not any(one.at < p < two.at for p, _ in labels) and any(
                two.at < p and not any(two.at < o.at < p for o in order) for p, _ in labels
            ):
                raise ValueError("beside which row do these words stand? Give each row its own, or mark them in two wishes")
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
    if (
        len(order) == 2
        and bool(order[1].way) != bool(order[0].way)
        and len(marks) > 1
        and not re.search(r"\band\b|&", whole[order[0].end : order[1].at], re.IGNORECASE)
    ):
        one, way = sorted(order, key=lambda n: bool(n.way))
        raise ValueError(f'{one.x} is not {whole[way.at : way.end].strip()}. Mark one of them, or both with "and"')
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


def _one_or_many(named: list[Named], whole: str, text: str, sure: bool) -> None:
    """ "the last years" and "most countries" are several rows, and nobody said how many."""
    ways = sorted((n for n in named if n.way), key=lambda n: n.at)
    for n in named:  # "mark 3 floors" are three of them
        after = re.match(r"\s+([^\W\d_]+)", whole[n.end :])
        if not n.way and n.x.isdigit() and after and after[1].lower().endswith("s") and text[n.end + after.start(1)] == X:
            raise _not_understood(f"{n.x} {after[1]}", f"Name the rows to mark: mark {n.x}")
    for n in ways:
        after = re.match(r"\s+(?:of\s+(?:the\s+)?)?([^\W\d_]+)", whole[n.end :])
        after = None if after and after[1].lower() in SMALL else after
        used = text[n.end + after.start(1)] if after else ""
        if (
            n.way
            and n.way[2] == 1
            and after
            and after[1].lower().endswith("s")
            and used in (X, DONE, after[1][0])
            and used != COLUMN
        ):
            raise _not_understood(f"{whole[n.at : n.end]} {after[1]}", "Say how many: mark the two highest")
        size = re.search(r"(?:larg|small|bigg|great)\w+$", whole[n.at : n.end].strip(), re.IGNORECASE)
        if (
            used == X
            and after
            and after[1].lower() not in ("value", "row")
            and whole[n.at : n.end].lower().split()[-1] not in ("last", "first", "latest", "recent")
        ):
            if not sure or (size and after[1].lower().rstrip("s") not in _TIMES):  # the highest floor, the largest lake
                raise _not_understood(
                    f"{whole[n.at : n.end].strip()} {after[1]}", "Say of which value: mark the highest value, or name the row"
                )
        if re.search(r"\b(?:most|least)$", whole[n.at : n.end].strip(), re.IGNORECASE) and used != COLUMN:
            raise _not_understood(whole[n.at : n.end].strip(), "Say the highest or the lowest")
    for n in ways:  # "the years with the highest rain" are several
        before = re.search(r"([^\W\d_]+s)\s+(?:with|of)\s*$", whole[: n.at], re.IGNORECASE)
        if n.way and n.way[2] == 1 and before and text[before.start(1)] == X:
            raise _not_understood(f"{before[1]} with {whole[n.at : n.end].strip()}", "Say how many: mark the two highest")
    for a, b in zip(ways, ways[1:]):
        if a.way and b.way and a.way[2] > 1 and b.way[2] == 1 and not re.match(r"the\b", whole[b.at :], re.IGNORECASE):
            raise _not_understood(whole[a.at : b.end], "Say how many of each: mark the two highest and the lowest")


def _rows_in(rest: Rest, table: Table, x: str, pointed: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Where a pointed out number is a row."""
    rx = re.compile(rf"(?<![\w.,-]){_ONE}(?![\w-]|[.,]\d|\s+{_UNITS}\b)", re.IGNORECASE)  # "3 months" are no March
    return [m.span() for a, b in pointed for m in rx.finditer(rest.text, a, b) if there(table, x, m[1])]
