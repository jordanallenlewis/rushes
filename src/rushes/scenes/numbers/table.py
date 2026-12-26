"""A table of numbers from a file or a paste (#1098): read as text, never run, and small enough to look at.

The file lies in the ``data`` folder of the take under a plain name. A document keeps its checksum, so that a picture is
only ever drawn from the numbers somebody looked at.

A number is shown only when it was surely read. Which of ``1,234`` and ``1.234`` has decimals differs from country to
country: each column is read by what its own cells prove, then by what the rest of the file proves, and when nothing does,
`Column.ask` holds the question (the line, the cell, both readings) until somebody answers it (`Table.told`). A cell that is
no number among numbers is never passed over: `Column.bad` says on which line it is.

Invariants:
- A measurement that would lose digits is refused. Test: tests/test_numbers_doc.py::test_a_measurement_that_needs_more_digits_is_refused
- Only a plain file in the take's ``data`` folder is read. Test: tests/test_numbers_table.py::test_only_a_file_of_the_folder
- What is no number is a gap and never a zero. Test: tests/test_numbers_table.py::test_a_gap_is_no_zero
- What can be read in two ways is asked, not guessed. Test: tests/test_numbers_reader.py::test_what_is_unclear_is_asked
- Every table is read as a person reads it. Test: tests/test_numbers_reader.py::test_read_as_by_hand
"""

from __future__ import annotations

import csv
import datetime as dt
import functools
import hashlib
import io
import math
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

FOLDER = "data"
MOST_BYTES, MOST_ROWS, MOST_COLUMNS = 2 << 20, 20_000, 60
MOST_DECIMALS = 12
MOST_NAME = 240  # bytes: a disk takes 255, and a new file is first written under a name that is 14 longer
NAME = re.compile(r"[^\W_][\w .()+-]{0,118}\.(?:csv|tsv|txt)", re.IGNORECASE)
GAPS = {
    "", "-", "--", "\u2013", "\u2014", "\u2026", "na", "n/a", "n.a.", "nan", "null", "none", "nil", ".", "..", "...", ":", "***", "****",
    "*", "#n/a", "#nv", "k.a.",
}  # fmt: skip
WHERE = {"latitude": ("lat", "latitude"), "longitude": ("lon", "lng", "long", "longitude")}
MONTHS = "January February March April May June July August September October November December".split()

_SPACE = " \u00a0\u202f\u2009'\u2019"  # what stands between thousands besides a comma or a point
_SIGN = "+\\-\u2212\u2013"
_CELL = re.compile(
    rf"(?P<sign>[{_SIGN}])?\s*(?P<before>(?:US|A|C|NZ|HK|R)?[$]|[\u20ac\u00a3\u00a5\u20b9]|(?:EUR|USD|GBP|CHF|JPY|SEK|NOK|DKK|PLN|CZK|HUF|INR|CNY)\s)?\s*(?P<sign2>[{_SIGN}])?"
    rf"(?P<body>\d(?:[\d.,{_SPACE}]*[\d.])?|[.,]\d+)(?P<exp>[eE][+-]?\d{{1,3}})?"
    r"(?P<unit>\s*(?:[%\u2030]|[$\u20ac\u00a3\u00a5\u20b9]|\u00b0\s?[A-Za-z]?|[^\W\d_]{1,12}\.?(?:/[^\W\d_]{1,6})?[\u00b2\u00b3]?))?"
)
_ISO = re.compile(r"(\d{4})-(\d{2})(?:-(\d{2})(?:[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?Z?)?)?")
_SEASON = re.compile(r"(\d{4})\s?[-/\u2013]\s?(\d{2}|\d{4})")
_LOCAL = re.compile(r"(\d{1,2})([./-])(\d{1,2})\2(\d{4})(?:[ T](\d{1,2}):(\d{2})(?::\d{2})?)?")
_MONTH = re.compile(r"(0?[1-9]|1[0-2])[./]((?:1[5-9]|20)\d\d)")
_NAMED = re.compile(r"(?:(\d{1,2})\.?[ -])?([^\W\d_]{3,10})\.?[ -](?:(\d{1,2}),? )?(\d{4})")
_QUARTER = re.compile(r"(\d{4})[ -]?Q([1-4])|Q([1-4])[ -]?(\d{4})", re.IGNORECASE)
_NINES = re.compile(r"[-\u2212](?:99+(?:[.,]9*0*)?|9[.,]99+0*)|999+(?:[.,]9*0*)?|99[.,]99+0*")  # how "not measured" is written
_DAY_CODE = re.compile(r"(\d{1,2})[.,](\d{2})")  # 30.11 can be a day, 12.30 an hour
_REMARK = re.compile(r"#(?!\s*(?:$|[,;\t|\"])|\d|n/a|nv\b|null!|div/0!|ref!|value!|name\?|num!)", re.IGNORECASE)


class BadTable(ValueError):
    """Why a table cannot be used, in words for a person."""


@dataclass(frozen=True)
class Cell:
    """One number as it is written: what it is with a decimal point and with a decimal comma (the same, when it is clear)."""

    point: Decimal
    comma: Decimal
    proves: str = ""  # the decimal mark this cell can only have been written with
    before: str = ""
    unit: str = ""

    @property
    def clear(self) -> bool:
        return self.point == self.comma


@dataclass(frozen=True)
class Column:
    """What was read in a column. ``places``: where each row stands when the column orders the rows."""

    kind: str  # number, date or text: what its cells are
    values: tuple[float | None, ...] = ()
    places: tuple[float | None, ...] = ()
    names: tuple[str, ...] = ()
    decimals: int = 0
    before: str = ""
    unit: str = ""
    ask: dict[str, Any] | None = None  # {line, text, cell, point, comma}
    bad: dict[int, str] = field(default_factory=dict)  # row: why its cell cannot be read
    step: str = ""  # what a column of dates counts: season, quarter, month, week or day

    @property
    def months(self) -> bool:
        return self.step == "month"


@dataclass(frozen=True)
class Table:
    name: str
    sha256: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    lines: tuple[int, ...] = ()  # where each row stands in the file
    mark: str = ","  # between the cells
    decimal: str = ""  # what somebody answered: "." or ","
    texts: dict[str, str] = field(default_factory=dict, compare=False, repr=False)  # what an old file can say: letters -> text
    _kept: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    def told(self, decimal: str | None, letters: str | None = None) -> Table:
        """The table when somebody has said which mark its decimals have, and in which letters it is written. Only what is
        unclear is read by it."""
        if letters and letters in self.texts:
            if (key := f"letters {letters}") not in self._kept:
                self._kept[key] = _table(self.name, self.texts[letters], self.sha256)
            return self._kept[key].told(decimal or self.decimal)
        if not decimal or decimal == self.decimal:
            return self
        if (key := f"told {decimal}") not in self._kept:
            self._kept[key] = replace(self, decimal=decimal, _kept={})
        return self._kept[key]

    def column(self, name: str) -> Column:
        if (key := f"column {name}") not in self._kept:
            self._kept[key] = _column(self, name)
        return self._kept[key]

    def number(self, row: int, column: str) -> float | None:
        values = self.column(column).values
        return values[row] if values else None

    def text(self, row: int, column: str) -> str:
        return self.rows[row][self.columns.index(column)]

    def kind(self, column: str) -> str:
        """``number``, ``date`` or ``text``: what most of a column's cells are."""
        return self.column(column).kind

    def decimals(self, column: str) -> int:
        """The most decimals a cell of the column is written with, as far as they can be shown."""
        return self.column(column).decimals

    def spelled(self, columns: Sequence[str]) -> dict[str, str]:
        """How a word in these columns, or one of their names, reads in each kind of letters; empty when that is sure."""
        if not self.texts:
            return {}
        if (key := f"spelled {sorted(columns)}") not in self._kept:
            each = {n: self.told(None, n) for n in self.texts}
            self._kept[key] = {}
            for k in [self.columns.index(c) for c in columns]:
                for cells in zip(*([t.columns[k], *(row[k] for row in t.rows)] for t in each.values())):
                    if len(set(cells)) > 1:
                        self._kept[key] = dict(zip(each, cells))
                        return self._kept[key]
        return self._kept[key]

    def line(self, *rows: int) -> str:
        """Rows as they stand in the file, for a message: "Line 3 of a.csv", "Lines 3, 5 and 9 of a.csv"."""
        at = [str(self.lines[r] if self.lines else r + 2) for r in rows]
        return f"Line{'s' if len(at) > 1 else ''} {listed(at)} of {self.name}"

    def about(self) -> dict[str, Any]:
        """What a person or a model needs to choose: the columns with what was read in them, and the first rows."""
        if "about" in self._kept:
            return self._kept["about"]
        out = []
        for c in self.columns:
            col = self.column(c)
            row: dict[str, Any] = {"name": c, "kind": col.kind}
            if col.ask:
                row["asks"] = col.ask
            elif have := [v for v in col.values if v is not None]:
                row |= {"least": min(have), "most": max(have), "gaps": len(self.rows) - len(have) - len(col.bad)}
                row |= {"unit": col.before + col.unit.strip()} if col.before or col.unit else {}
            if col.kind != "text" and col.bad:
                row["problem"] = next(iter(col.bad.values()))
            out.append(row)
        told = self.spelled([c for c in self.columns if self.column(c).kind == "text"] or self.columns[:1])
        self._kept["about"] = {
            "file": self.name, "sha256": self.sha256, **({"letters": told} if told else {}), "rows": len(self.rows), "columns": out,
            "first": [list(r) for r in self.rows[:5]],
        }  # fmt: skip
        return self._kept["about"]


def listed(names: Sequence[str], most: int = 12) -> str:
    """Names in a row, for a message: "a, b and c"; a long list ends in how many more there are."""
    if len(names) > most:
        return f"{', '.join(names[:most])} and {len(names) - most} more"
    return " and ".join([*([", ".join(names[:-1])] if len(names) > 1 else []), names[-1]])


def gap(cell: str) -> bool:
    return cell.strip().lower() in GAPS


# ------------------------------------------------------------------------------------------------------- one cell
def _body(s: str) -> tuple[str, str, str] | None:
    """The digits of a number as they read with a decimal point and with a decimal comma, and the mark they prove."""
    spaces = {c for c in s if c in _SPACE}
    if spaces:
        if len(spaces) > 1 or not re.fullmatch(rf"\d{{1,3}}(?:[{_SPACE}]\d{{3}})+(?:[.,]\d+)?", s):
            return None
        s = s.replace(spaces.pop(), "")
        mark = next((c for c in s if c in ".,"), "")
        return (v := s.replace(",", ".")), v, mark
    marks = [c for c in s if c in ".,"]
    if not marks:
        return s, s, ""
    if len(set(marks)) == 2:  # 1,234.5 or 1.234,5
        last, first = marks[-1], marks[0]
        if marks.count(last) > 1:
            return None
        whole, _, rest = s.rpartition(last)
        if not _grouped(whole, first) or not rest:
            return None
        return (v := f"{whole.replace(first, '')}.{rest}"), v, last
    c = marks[0]
    if len(marks) > 1:  # 1,234,567 or 1.234.567
        return ((v := s.replace(c, "")), v, "." if c == "," else ",") if _grouped(s, c) else None
    a, _, b = s.partition(c)
    as_mark, as_group = f"{a or '0'}.{b or '0'}", a + b
    if len(b) == 3 and 1 <= len(a) <= 3 and a[0] != "0":  # the one that can be both
        return (as_mark, as_group, "") if c == "." else (as_group, as_mark, "")
    return (as_mark, as_mark, c) if b or c == "." else None


def _grouped(s: str, by: str) -> bool:
    return bool(
        re.fullmatch(rf"\d{{1,3}}(?:{re.escape(by)}\d{{3}})+", s) or (by == "," and re.fullmatch(r"\d{1,2}(?:,\d{2})+,\d{3}", s))
    )


@functools.lru_cache(maxsize=65536)
def cell(text: str) -> Cell | None:
    """A cell as a number with what stands round it, or None."""
    m = _CELL.fullmatch(text.strip())
    if (
        m is None
        or any(c.isnumeric() and c not in "\u00b2\u00b3" for c in m["unit"] or "")
        or (m["sign"] and m["sign2"])
        or (m["before"] and m["unit"] and m["unit"].strip() in "$\u20ac\u00a3\u00a5\u20b9")
    ):
        return None
    if (got := _body(m["body"])) is None:
        return None
    point, comma, proves = got
    if m["exp"] and point != comma:  # nobody groups thousands before an exponent
        c = next(c for c in m["body"] if c in ".,")
        point = comma = m["body"].replace(c, ".")
        proves = c
    minus = "-" if (m["sign"] or m["sign2"] or "+") != "+" else ""
    a, b = (Decimal(f"{minus}{v}{m['exp'] or ''}") for v in (point, comma))
    return Cell(a, b, proves, m["before"] or "", m["unit"] or "")


def _meant(text: str) -> str:
    """How a cell nobody can be sure of would be read, for the message."""
    t = text.strip()
    if (m := re.fullmatch(r"\((.+)\)", t)) and (c := cell(m[1])):
        return _plain(-c.point)
    if (m := re.fullmatch(r"(.+)[-\u2212]", t)) and (c := cell(m[1])):
        return _plain(-c.point)
    return ""


def _plain(v: Decimal) -> str:
    return f"{v:f}"


# ----------------------------------------------------------------------------------------------------- one column
def _column(t: Table, name: str) -> Column:
    k = t.columns.index(name)
    cells = [r[k] for r in t.rows]
    full = [r for r, c in enumerate(cells) if not gap(c)]
    if not full:
        return Column("text", names=tuple(cells), places=tuple(map(float, range(len(cells)))))
    if when := _dates([cells[r] for r in full], name):
        places, names, step = when
        at, called = dict(zip(full, places)), dict(zip(full, names))
        return Column(
            "date", places=tuple(at.get(r) for r in range(len(cells))),
            names=tuple(called.get(r, c) for r, c in enumerate(cells)), step=step,
        )  # fmt: skip
    got = {} if _codes([cells[r] for r in full]) else {r: c for r in full if (c := cell(cells[r]))}
    if any(
        month_of(u) or u in ("AM", "PM") for c in got.values() if (u := c.unit.strip(" .\u00a0")) and len(u) < 10 and u != "mag"
    ):
        got = {}  # 30 Jan and 10 AM are no numbers of anything
    if _sides(t, name, list(got.values())):  # 78.6W lies west of Greenwich
        got = {r: _side(c) for r, c in got.items()}
    round_it = Counter((c.before, c.unit.strip()) for c in got.values())
    usual, many = round_it.most_common(1)[0] if round_it else (("", ""), 0)
    if many < 0.5 * len(full):
        return Column(
            "text", names=tuple(cells), places=tuple(map(float, range(len(cells)))),
            bad={r: f"{t.line(r)} says {cells[r]!r}" for r in full if r not in got or (got[r].before, got[r].unit.strip()) != usual} if got else {},
        )  # fmt: skip
    return _numbers(t, name, cells, full, got, usual)


def _points(c: Cell) -> str:
    return c.unit.strip("\u00b0 \u00a0").upper()


_PLACE = re.compile(
    r"(?<![^\W\d])(?:rec|cen|center|c|intpt|geo)?(?:lats?|lons?|lng)(?:deg|dd)?(?![^\W\d])|(?:latitud|longitud)(?!inal)|(?<![^\W\d])(?:rec|cen|center|c|intpt|geo)?long\.?(?:\s*\(.*\))?$|"
    r"(?:breiten|l\u00e4ngen|bredde|lengde)grad|[\u7eac\u7def\u7ecf\u7d93]\u5ea6",
    re.IGNORECASE,
)


_AXIS = re.compile(
    r"(lat|breiten|bredde|[\u7eac\u7def])(?:itude?)?|(lon|lng|l\u00e4ngen|lengde|[\u7ecf\u7d93])g?(?:itude?)?", re.IGNORECASE
)
_WHOLE = re.compile(r"latitud|longitud|grad|\u5ea6", re.IGNORECASE)  # a name that can mean nothing else


def _spaced(name: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])|_", " ", name.strip())


def is_place(name: str) -> bool:
    """Whether a column of numbers can hold latitudes or longitudes, by its name. A short one ("long") can be something else."""
    words = _spaced(name)
    return bool(_PLACE.search(words)) and not re.search(r"(?i)\bms\b|\bp\d\d", words)  # the latency of a server


def axis(name: str) -> tuple[str, str]:
    """(latitude or longitude, the rest of the name) of a column that is called after a place: ``start_lat`` and ``start_lng`` have
    the same rest."""
    words = re.sub(r"\(.*?\)|\[.*?\]|\.", " ", _spaced(name))
    found = _PLACE.search(words)
    m = _AXIS.search(words, found.start() if found else 0)
    if m is None:
        return "", ""
    rest = re.sub(r"(?i)\s+[nsew]$", "", f"{words[: m.start()]}@{words[m.end() :]}".strip())
    return "latitude" if m[1] else "longitude", "".join(rest.lower().split()).rstrip("s")


def whole_place(name: str) -> bool:
    """Whether a name says latitude or longitude in full."""
    return is_place(name) and bool(_WHOLE.search(name))


SIDES = {"latitude": ({"N", "S"}, 90), "longitude": ({"E", "W"}, 180)}


def _sides(t: Table, name: str, cells: list[Cell]) -> bool:
    """Whether letters behind the numbers of a column of places are sides of the globe. 120 s are seconds."""
    called, units = name.strip().lower(), {_points(c) for c in cells}
    if any(c.point < 0 and _points(c) in ("N", "E") for c in cells):
        return False  # -25.1N says two things
    for key, (sides, most) in SIDES.items():
        if units and units <= sides and all(abs(c.point) <= most for c in cells):
            return (is_place(name) or called in ("breite", "l\u00e4nge")) and (
                len(units) == 2 or (called in WHERE[key] and (all(c.unit.isupper() for c in cells) or _other_side(t, key)))
            )
    return False


def _other_side(t: Table, key: str) -> bool:
    """Whether the other half of a place stands beside it with its side: 25.1n and 78.6w. Alone, 30 s can be seconds."""
    other = "longitude" if key == "latitude" else "latitude"
    sides, most = SIDES[other]
    for k, name in enumerate(t.columns):
        if name.strip().lower() in WHERE[other]:
            got = [cell(r[k]) for r in t.rows if not gap(r[k])]
            if got and all(c is not None and _points(c) in sides and abs(c.point) <= most for c in got):
                return True
    return False


def _side(c: Cell) -> Cell:
    back = -1 if _points(c) in ("S", "W") else 1
    return replace(c, point=back * abs(c.point), comma=back * abs(c.comma), unit="")


def _numbers(t: Table, name: str, cells: list[str], full: list[int], got: dict[int, Cell], usual: tuple[str, str]) -> Column:
    bad: dict[int, str] = {}
    for r in full:
        said = f"{t.line(r)} says {cells[r]!r} in the column {name!r}"
        if r not in got:
            meant = _meant(cells[r])
            bad[r] = (
                f"{said}. Rushes would read {meant}, but is not sure. Write it as {meant}"
                if meant
                else f"{said}, which is no number. Correct it, or leave the cell empty"
            )
        elif (got[r].before, got[r].unit.strip()) != usual:
            other = "".join(usual) or "nothing"
            bad[r] = f"{said}, and other rows have {other} beside the number. Write all of them in one unit"
    sure = {r: c for r, c in got.items() if r not in bad}
    decimal, ask = "", None
    proof = Counter(c.proves for c in sure.values() if c.proves)
    if len(proof) == 2:
        less = min(proof, key=lambda m: (proof[m], m))
        for r in [r for r, c in sure.items() if c.proves == less]:
            bad[r] = (
                f"{t.line(r)} says {cells[r]!r}, and other rows of {name!r} have another decimal mark. Write all of them alike"
            )
            del sure[r]
    unclear = [r for r, c in sure.items() if not c.clear]
    if unclear:
        decimal = next(iter(proof)) if len(proof) == 1 else t.decimal or _of_file(t, name)
        if not decimal:
            c = sure[unclear[0]]
            ask = {
                "line": t.lines[unclear[0]] if t.lines else unclear[0] + 2, "text": t.mark.join(t.rows[unclear[0]])[:160],
                "cell": cells[unclear[0]], "point": _plain(c.point), "comma": _plain(c.comma),
            }  # fmt: skip
    values: list[float | None] = [None] * len(cells)
    exact = {r: c.comma if decimal == "," else c.point for r, c in sure.items()}
    for r, v in exact.items():
        f = float(v)
        if not math.isfinite(f) or (v and abs(f) < 1e-30) or abs(f) >= 1e15:
            bad[r] = (
                f"{t.line(r)} says {cells[r]!r}, which is too large or too small to write out. Give the column in another unit"
            )
        elif ask is None or sure[r].clear:
            values[r] = f
    _missing(t, name, cells, values, bad)
    most = 0
    for r, v in exact.items():
        if values[r] is None:
            continue
        if round(Decimal(str(values[r])), MOST_DECIMALS) != v:
            bad[r] = f"{t.line(r)} has more digits in {name!r} than Rushes can show exactly"
            values[r] = None
            most = max(most, 6)
        else:
            most = max(most, -int(v.as_tuple().exponent))
    unit = next((c.unit for c in sure.values()), "")
    way = -1 if usual[1].upper() in ("BC", "BCE") else 1  # 500 BC comes before 300 BC
    return Column(
        "number", tuple(values), tuple(None if v is None else v * way for v in values), tuple(cells), min(most, MOST_DECIMALS), usual[0], unit.replace("\u00a0", " "), ask, bad
    )  # fmt: skip


def _missing(t: Table, name: str, cells: list[str], values: list[float | None], bad: dict[int, str]) -> None:
    """-999 or 9999 among small numbers is how many offices write "not measured": it is asked, never drawn."""
    marks = {r for r, c in enumerate(cells) if values[r] is not None and _NINES.fullmatch(c.strip()) and c.count("9") >= 2}
    rest = [v for r, v in enumerate(values) if v is not None and r not in marks]
    for r in marks:
        v = values[r]
        if v is not None and rest and (min(rest) > v / 2 if v < 0 else max(rest) < v / 5):
            values[r] = None
            bad[r] = (
                f"{t.line(r)} says {cells[r]!r} in the column {name!r}, which often means that nothing was measured. "
                f"Leave the cell empty, or write {v:.12g}e0 if it is the value"
            )


def _of_file(t: Table, but: str) -> str:
    """The decimal mark that the clear cells of the other columns prove; none when they do not agree or cannot tell."""
    proof: set[str] = set()
    for k, c in enumerate(t.columns):
        if c != but and c.strip().lower() not in {n for names in WHERE.values() for n in names}:
            proof |= _proof(t, k)
    if len(proof) != 1 or (t.mark == ";" and proof == {"."}):
        return ""  # semicolons come from where a comma has the decimals: a point elsewhere does not settle it
    return proof.pop()


def _codes(cells: Sequence[str]) -> bool:
    """04.1 and 01.12 are codes or days: nobody writes a zero before a number."""
    return any(re.match(r"0\d+[.,]\d", c) for c in cells)


def _proof(t: Table, k: int) -> set[str]:
    if (key := f"proof {k}") not in t._kept:
        cells = [r[k] for r in t.rows if not gap(r[k])]
        got = [c for v in cells if (c := cell(v))]
        days = all((m := _DAY_CODE.fullmatch(v)) and int(m[1]) <= 31 and int(m[2]) <= 59 for v in cells)  # days or hours
        sure = len(got) >= 0.5 * len(cells) and not days and not _codes(cells) and not _dates(cells, t.columns[k])
        t._kept[key] = {c.proves for c in got if c.proves} if sure else set()
    return t._kept[key]


# ---------------------------------------------------------------------------------------------------------- dates
_WEEK = re.compile(r"(\d{4})[ -]?(?:W|KW|CW)[ -]?(\d{1,2})|(?:W|KW|CW)[ -]?(\d{1,2})[ -/](\d{4})", re.IGNORECASE)
_PLAIN_WEEK = re.compile(r"(\d{4})(?:[-/.]?(\d{2})|[-/.](\d))()|()(\d{1,2})[-/.](\d{4})")  # only in a column that is called week
_WEEKS = re.compile(
    r"(?<![^\W\d_])(?:(?:iso|calendar|year|epi)?-?week(?:s|ly|no|nr|num|number)?|yyyy[ -]?ww|(?:kalender)?wochen?(?:nr|nummer)|[kc]?wk?s?|(?:kalender)?wochen?|semaines?|semanas?|settiman[ae]|vecka|veckor|uger?|uker?|viikko|"
    r"tydzie\u0144|t\u00fdden|hafta)(?![^\W\d_])",
    re.IGNORECASE,
)
_MONTHLY = re.compile(r"(?<![^\W\d_])(?:months?|monate?|mois|mes|mese|m\u00eas|maand)(?![^\W\d_])", re.IGNORECASE)
_AGAIN = (  # what begins again and again
    _WEEKS.pattern
    + "|"
    + _MONTHLY.pattern
    + r"|(?<![^\W\d_])(?:fw|woy|doy|mo|mths?|mon|(?:kalender)?monat|m\u00e5ned|m\u00e5nad|miesi\u0105c|days?|hours?|hrs?|hh|minutes?|quarters?|qtrs?|"
    r"(?:week|month|day|hour|minute)of(?:the)?(?:year|month|week|day|hour)|tage?|stunden?|uhrzeit|quartale?|jours?|heures?|d\u00edas?|horas?|giorn[oi]|or[ae]|dag|time|period|when|date|zeit|datum)(?![^\W\d_])|[\u6708\u5468\u9031\u65e5\u6642\u65f6]"
)
_BESIDE = r"(?<![^\W\d_])(?:iso|calendar|epi|local|utc|gmt|start|starting|starts|begin|begins|beginning|commencing|end|ending|ends|no|n\u00ba|nr|num|number|index|id|h|of|the|in|year|a|im|du|de|del|a\u00f1o)(?![^\W\d_])"
_ALONE = re.compile(rf"(?:(?:{_AGAIN}|{_BESIDE})|[\W\d_])+", re.IGNORECASE)
# the fiscal week and the trading day, but not the day rate, wet days or sales per day
_LAST = re.compile(
    r"(?<!per )(?<![^\W\d_])(?:week|month|day|hour|minute|quarter)(?:\W+(?:no|n\u00ba|nr|number|index|id|ending))?\W*",
    re.IGNORECASE,
)

_WEEK_OF = re.compile(r"(?:the )?(?:week|month|day|hour|quarter) of \w.*", re.IGNORECASE)  # the month of sale
_YEARS_CALLED = re.compile(
    r"(?<!per )(?<![^\W\d_])(?:years?|yrs?|jahre?|ann[\u00e9e]es?|a\u00f1os?|anos?|ann[oi]|rok|\u00e5r|jaar|fy)(?![^\W\d_])",
    re.IGNORECASE,
)
_CLOCKS = re.compile(
    r"(?<![^\W\d_])(?:time|hours?|hrs?|hh(?:mm)?|when|uhrzeit|zeit|stunden?|heures?|horas?|or[ae])(?![^\W\d_])|[\u6642\u65f6]",
    re.IGNORECASE,
)


def _comes_again(name: str) -> bool:
    """Whether a column says when in a year, a month or a day: a week or an hour, and no hours of sleep and no kW."""
    if re.search(r"\bkW\b|\((?:m?s|sec\w*|min\w*|mm|cm|m)\)", name):
        return False
    words = " ".join(re.sub(r"(?<=[a-z])(?=[A-Z])|[_.,\d-]|\(.*?\)", " ", name).split())
    last = re.search(r"(?i)(?:week|month|day|hour|minute|quarter)\b", words)
    return bool(
        (re.search(_AGAIN, words, re.IGNORECASE) and _ALONE.fullmatch(words))
        or _WEEK_OF.fullmatch(words)
        or (last and _LAST.fullmatch(words, last.start()))
    )


def _called(name: str, what: re.Pattern[str]) -> bool:
    if what is _WEEKS and _MONTHLY.search(name.replace("_", " ")):
        return False  # "month (4 weeks)" holds months
    return bool(what.search(re.sub(r"(?<=[a-z])(?=[A-Z])|_", " ", name)))


def _clock(name: str, at: Sequence[float]) -> bool:
    """Whether the numbers of a column of hours can be times of a clock: 2345, then 15."""
    return bool(_CLOCKS.search(_spaced(name))) and all(v == int(v) and 0 <= v <= 2400 and v % 100 < 60 for v in at)


_PERIOD = re.compile(r"time(?: ?period)?", re.IGNORECASE)  # what statistics offices call the column of the years


def _years(name: str, at: Sequence[float]) -> bool:
    """Whether the numbers of a column are years, by its name: in a year's own, and in one called TIME or TIME_PERIOD. A small
    "time" can hold the times of a clock: when all of them can be read so and go over more than one hour (2000, 2115, 1930), it is
    not sure that they are years."""
    called = _spaced(name)
    if not all(v == int(v) and 1000 <= v <= 2500 for v in at):
        return False
    if _YEARS_CALLED.search(called):
        return True
    if not _PERIOD.fullmatch(called) or min(at) < 1500 or max(at) >= 2200:
        return False
    hours = called.lower() == "time" and called != "TIME" and _clock(name, at)
    return not hours or len({v // 100 for v in at}) == 1


def comes_again(name: str) -> bool:
    """Whether the year beside each row would settle the order of a column."""
    return _comes_again(name)


def turns(name: str, at: Sequence[float]) -> tuple[float, float] | None:
    """Where rows do not stand in the order of their numbers, and it is not sure which came first: 52, then 1. In a column of
    weeks, months, days or hours that is so wherever they fall. In any other one, when they look like one run that was cut in
    two: they rise (or fall) all the time, but for one place, and go on beyond where they began, and there are two rows and more
    on either side of it: a single one is only out of its place. Years are sure."""
    if _years(name, at):
        return None
    steps = [b - a for a, b in zip(at, at[1:])]
    falls, rises = ([k for k, d in enumerate(steps) if d * way > 0] for way in (-1, 1))
    if not falls:
        return None
    back = steps.index(min(steps))
    named = _comes_again(name)
    inside = len(rises) == 1 and 0 < rises[0] < len(steps) - 1
    if len(rises) == 1 and min(at[rises[0] + 1 :]) > at[0] and (inside or (named and max(steps) > -2 * min(steps))):
        back = rises[0]  # from new to old over the turn of the year: 2, 1, 52, 51
    elif named and (max(at) <= 366 or _clock(name, at)):
        if not rises and (len(steps) > 1 or steps[0] == -1):
            return None  # from new to old
    elif not (len(falls) == 1 and 0 < back < len(steps) - 1 and max(at[back + 1 :]) < at[0]):
        return None
    return at[back], at[back + 1]


def _weeks(cells: Sequence[str], name: str) -> tuple[list[float], list[str], str] | None:
    """2021-W05, and 2021-05 in a column that is called week: weeks from Monday on, as ISO 8601 counts them."""
    of = [_WEEK.fullmatch(c) for c in cells]
    if not all(of) and _called(name, _WEEKS):
        plain = [_PLAIN_WEEK.fullmatch(c) for c in cells]
        told = [(int(m[1] or m[7]), int(m[2] or m[3] or m[6])) for m in plain if m]
    else:
        told = [(int(m[1] or m[4]), int(m[2] or m[3])) for m in of if m]
    if len(told) < len(cells):
        return None
    try:
        at = [float(dt.date.fromisocalendar(y, w, 1).toordinal()) for y, w in told]
    except ValueError:
        return None
    return at, [f"Week {w}, {y}" for y, w in told], "week"


def _dates(cells: Sequence[str], name: str = "") -> tuple[list[float], list[str], str] | None:
    """Where the cells of a column stand in time and how they are said, when every one of them is a date or a season;
    and what they count (`Column.step`). ``name``: what the column is called: 2021-05 is a month, unless it says week."""
    if weeks := _weeks(cells, name):
        return weeks
    if _called(name, _WEEKS) and all(_PLAIN_WEEK.fullmatch(c) for c in cells):
        return None  # there is no such week: shown as it is written, and never as a month
    seasons = [_SEASON.fullmatch(c) for c in cells]
    if all(m and str(int(m[1]) + 1).endswith(m[2]) for m in seasons) and len(cells) > 1 and not _called(name, _MONTHLY):
        return [float(m[1]) for m in seasons if m], list(cells), "season"  # 2008-09 is no September
    iso = list(cells)
    if all(quarters := [_QUARTER.fullmatch(c) for c in cells]):
        return [int(m[1] or m[4]) * 4.0 + int(m[2] or m[3]) for m in quarters if m], list(cells), "quarter"
    if all(re.fullmatch(r"\d{4}[-/]\d{1,2}(?:[-/]\d{1,2}(?:[T ].*)?)?", c) for c in cells):
        iso = [re.sub(r"^(\d{4})[-/](\d{1,2})(?:[-/](\d{1,2}))?", _padded, c) for c in cells]
    elif all(months := [_MONTH.fullmatch(c) for c in cells]) and len(cells) > 1:  # 01.2020 is January, and no number
        at = [int(m[2]) * 12 + int(m[1]) for m in months if m]
        sure = any(c[0] == "0" or "/" in c for c in cells) or {abs(b - a) for a, b in zip(at, at[1:])} == {1}
        if not sure:
            return None  # 1.1950 and 1.1932 are rates of exchange
        iso = [f"{m[2]}-{int(m[1]):02d}" for m in months if m]
    elif all(named := [_NAMED.fullmatch(c) for c in cells]) and all(month_of(m[2]) for m in named if m):
        iso = [f"{m[4]}-{month_of(m[2]):02d}" + (f"-{int(m[1] or m[3]):02d}" if m[1] or m[3] else "") for m in named if m]
    elif all(re.fullmatch(r"(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])", c) for c in cells) and len(cells) > 1:
        iso = [f"{c[:4]}-{c[4:6]}-{c[6:]}" for c in cells]
    elif all(re.fullmatch(r"(?:19|20)\d\d(?:0[1-9]|1[0-2])", c) for c in cells) and len(cells) > 1:
        months_ = [int(c[:4]) * 12 + int(c[4:]) for c in cells]
        steps = [b - a for a, b in zip(months_, months_[1:])]
        if not (all(0 < d <= 12 for d in steps) or all(-12 <= d < 0 for d in steps)):
            return None  # 202012 and 202101 follow one another; 201512 and 199011 are numbers
        iso = [f"{c[:4]}-{c[4:]}" for c in cells]
    elif all(local := [_LOCAL.fullmatch(c) for c in cells]):
        rows = [m for m in local if m]
        day = 1 if all(m[2] == "." for m in rows) or any(int(m[1]) > 12 for m in rows) else 0
        if not day and any(int(m[3]) > 12 for m in rows):
            day = 3
        if not day:
            return None  # 03/04/2021: shown as it is written
        iso = [
            f"{m[4]}-{int(m[4 - day]):02d}-{int(m[day]):02d}" + (f" {int(m[5]):02d}:{m[6]}" if m[5] else "") for m in rows
        ]  # fmt: skip
    at = [moment(c) for c in iso]
    if any(v is None for v in at):
        return None
    foreign = any((m := _NAMED.fullmatch(c)) and not any(n.lower().startswith(m[2].lower()[:4]) for n in MONTHS) for c in cells)
    names = list(cells) if foreign else [day_of(c) for c in iso]  # mars 2021 stays as it is written
    return [v for v in at if v is not None], names, "month" if all(len(c) == 7 for c in iso) else "day"


def _padded(m: re.Match[str]) -> str:
    return f"{m[1]}-{int(m[2]):02d}" + (f"-{int(m[3]):02d}" if m[3] else "")


_MONTHS_OF = (  # as they begin in German, French, Spanish, Italian, Portuguese, Dutch and Polish
    "jan ene gen sty", "feb fév fev lut", "mar mär mrz maa", "apr avr abr kwi", "may mai mag mei maj", "jun jui giu cze", "jul lug lip",
    "aug aoû aou ago sie", "sep set wrz", "oct okt out ott paź", "nov lis", "dec dez déc dic gru",
)  # fmt: skip


def month_of(said: str) -> int:
    """March, Mar and mars are the third month, and Sept the ninth."""
    said = said.lower()
    if said.startswith("juil"):
        return 7
    return next((k for k, starts in enumerate(_MONTHS_OF, 1) if said[:3] in starts.split()), 0) if 3 <= len(said) <= 11 else 0


def moment(cell: str) -> float | None:
    """A date as a number that grows evenly: days."""
    m = _ISO.fullmatch(cell)
    if m is None or int(m[4] or 0) > 23 or int(m[5] or 0) > 59:
        return None
    try:
        day = dt.date(int(m[1]), int(m[2]), int(m[3] or 1))
    except ValueError:
        return None
    return day.toordinal() + int(m[4] or 0) / 24 + int(m[5] or 0) / 1440


def day_of(cell: str) -> str:
    """A date as it is read: "29 October 2012", "October 2012"."""
    m = _ISO.fullmatch(cell)
    if m is None or not 1 <= int(m[2]) <= 12:
        return cell
    return f"{int(m[3])} {MONTHS[int(m[2]) - 1]} {m[1]}" if m[3] else f"{MONTHS[int(m[2]) - 1]} {m[1]}"


# ------------------------------------------------------------------------------------------------------- the file
_LETTERS = {  # the letters beyond a to z of the languages a page of Windows (or Macintosh) letters was made for
    "cp1252": ("äöüß", "àâçèéêëîïôùûüÿœæ", "áéíñóúüïç", "áàãâçéêíóôõúü", "àèéìíîòóù", "äåæøöéüá", "éëïöüáè"),
    "cp1254": ("çğıöşüâîûi̇",),
    "windows-1252": ("áéíóúýþæöð",),  # Icelandic: the letters of cp1252, but Turkish has more people
    "cp1250": ("ąćęłńóśźż", "áčďéěíňóřšťúůýžäôĺľŕ", "áéíóöőúüű", "čćđšž", "ăâîşţ"),
    "cp1257": ("āčēģīķļņšūž", "ąčęėįšųūž", "äõöüšž"),
    "mac_roman": ("äöüß", "àâçèéêëîïôùûüÿœæ", "áéíñóúüïç", "áàãâçéêíóôõúü", "àèéìíîòóù", "äåæøöéüá"),
    "cp1251": ("абвгдежзийклмнопрстуфхцчшщъыьэюяёіїєґў",),
    "cp1253": ("αβγδεζηθικλμνξοπρστυφχψωάέήίόύώϊϋΐΰς",),
    "cp1255": ("אבגדהוזחטיךכלםמןנסעףפץצקרשת",),
}
_OTHER = {"cp1251", "cp1253", "cp1255"}  # every letter of these is beyond a to z
_VOWELS = set("аеиоуыэюяёіїєαεηιουωάέήίόύώϊϋΐΰאהוי")
_SIGNS = (
    "\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\u2039\u2022\u02dc\u2122\u203a\u00a1-\u00a9\u00ab-\u00b4\u00b6-\u00b9\u00bb-\u00bf"
    "\u00d7\u00f7"
)
_HIGH = "[^\\W\\d_a-zA-Z]"
_ODD = re.compile(
    rf"[^\W\d_][{_SIGNS}][^\W\d_]|{_HIGH}[\u00a1-\u00a9\u00ac\u00ae-\u00b1\u00b4\u00b6\u00b8]|[\u00a1-\u00a6\u00a8\u00a9\u00ac\u00ae\u00b1\u00b6\u00b8]{_HIGH}"
)


def _fits(text: str, page: str) -> bool:
    """Whether a text could be one of the languages of a page: its letters, and how they stand together."""
    letters = [c for c in text if c.isalpha() and c not in "µºª"]
    beyond = [c for c in letters if ord(c) > 127]
    high = {c.lower() for c in beyond}
    if _ODD.search(text) or not any(high <= set(x) for x in _LETTERS[page]):
        return False
    if any(a.islower() and b.isupper() and ord(b) > 127 for a, b in zip(text, text[1:])):
        return False  # a capital in the middle of a word
    if page in ("cp1252", "windows-1252", "mac_roman") and re.search(r"[ñõ](?![aeiouáéíóú])", text, re.IGNORECASE):
        return False  # they stand before a vowel (Estonian has a page of its own)
    if page not in _OTHER:
        return len(beyond) <= 0.4 * len(letters)
    return 0.2 <= sum(c.lower() in _VOWELS for c in beyond) / max(1, len(beyond)) <= 0.75


def readings(raw: bytes) -> dict[str, str]:
    """Every text an old file can be: page -> text, the likeliest first. Pages that give the same text count once."""
    pages, out = list(_LETTERS), {}
    if b"\r" in raw and b"\n" not in raw:  # line ends of an old Macintosh
        pages.sort(key=lambda p: p != "mac_roman")
    for page in pages:
        try:
            text = raw.decode(page)
        except UnicodeDecodeError:
            continue
        if _fits(text, page) and text not in out.values():
            out[page] = text
    return out


def decode(raw: bytes, name: str = "the file") -> tuple[str, dict[str, str]]:
    """The text of a file, and every text it can be when that is not sure: UTF-8, UTF-16 as Excel writes "Unicode text", or
    one of the older pages, told apart by which language its letters make."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16"), {}
        except UnicodeDecodeError:
            raise BadTable(f"{name} is damaged: its text ends in the middle of a letter") from None
    if b"\0" in raw:
        raise BadTable(f"{name} is not a table in plain text. Save it as CSV")
    try:
        return raw.decode("utf-8-sig"), {}
    except UnicodeDecodeError:
        pass
    found = readings(raw)
    if not found:
        raise BadTable(f'The letters of {name} cannot be read for sure. Save it again as "CSV UTF-8"')
    return next(iter(found.values())), found if len(found) > 1 else {}


def _records(text: str, mark: str) -> tuple[list[tuple[int, list[str]]], dict[int, int]]:
    """The records without the empty cells at their end, each with its line, and how many cells each line had."""
    reader, out, before = csv.reader(io.StringIO(text), delimiter=mark, skipinitialspace=True, strict=True), [], 0
    wide: dict[int, int] = {}
    for r in reader:
        row = [c.strip() for c in r]
        while row and not row[-1]:
            row.pop()
        if row and not (row[0].startswith("#") and _REMARK.match(row[0]) and len(row) == 1):
            out.append((before + 1, row))
            wide[before + 1] = len(r)
        before = reader.line_num
    return out, wide


def _header(rows: list[tuple[int, list[str]]]) -> int:
    """Which record names the columns: the first as wide as most of them. Titles above it are passed over."""
    wide = [len(r) for _, r in rows if not _REMARK.match(r[0])]
    usual = max(set(wide), key=lambda n: (wide.count(n), n)) if wide else 0
    if usual < 2:
        return -1
    return next(k for k, (_, r) in enumerate(rows) if len(r) >= usual and not _REMARK.match(r[0]))


def _split(name: str, text: str) -> tuple[str, list[tuple[int, list[str]]], int, dict[int, int]]:
    """(what stands between the cells, the records with their lines, which one names the columns, the cells of each line)"""
    marks = ",;\t|"
    first, _, rest = text.partition("\n")
    if m := re.fullmatch(r'"?sep=([,;\t|])"?', first.strip(" ")):  # how a spreadsheet is told
        marks, text = m[1], "\n" + rest
    found, why = [], None
    for mark in marks:
        try:
            rows, cells = _records(text, mark)
        except csv.Error as e:
            why = why or e
            continue
        if len(rows) < 2:
            continue
        if (head := _header(rows)) < 0:
            continue
        below = [len(r) for _, r in rows[head:]]
        width = max(set(below), key=lambda n: (below.count(n), n))
        share = below.count(width) / len(rows)
        # a comma also stands in numbers and in names; the others hardly ever stand in every line for nothing
        found.append((mark != "," and share >= 0.7 and len(rows[head][1]) >= width, share, width, mark, rows, head, cells))
    if not found:
        if why is not None:
            raise BadTable(f"{name} cannot be read as a table: a quote mark that begins a cell has no end ({why})")
        if len([x for x in text.splitlines() if x.strip()]) < 2:
            raise BadTable(f"{name} has no rows under its first line")
        raise BadTable(f"{name} has only one column. A picture needs at least two")
    *_, mark, rows, head, cells = max(found, key=lambda f: f[:3])
    return mark, rows, head, cells


def parse(name: str, raw: bytes) -> Table:
    """The table in a file's bytes: with commas, semicolons, tabs or bars; lines above the header are passed over."""
    if len(raw) > MOST_BYTES:
        raise BadTable(f"{name} is larger than {MOST_BYTES >> 20} MB")
    text, texts = decode(raw, name)
    return replace(_table(name, text, hashlib.sha256(raw).hexdigest()), texts=texts)


def _table(name: str, text: str, sha256: str) -> Table:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if "\0" in text:
        raise BadTable(f"{name} is not a table in plain text. Save it as CSV")
    lines = text.split("\n")
    for n, x in enumerate(lines):  # remarks at the top may hold anything; their lines still count
        if x.strip() and not _REMARK.match(x.strip()):
            break
        lines[n] = ""
    text = "\n".join(lines)
    if len([x for x in lines if x.strip() and not _REMARK.match(x.strip())]) < 2:
        raise BadTable(f"{name} has no rows under its first line")
    mark, rows, k, wide = _split(name, text)
    (at, head), above, body = rows[k], rows[:k], rows[k + 1 :]
    said = functools.partial(_said, name, mark)
    if not body:
        raise BadTable(f"{name} has no rows under its first line")
    if above and len(above[-1][1]) > 1 and any(cell(c) and not _year(c) for c in head):
        raise BadTable(_too_wide(name, mark, at, head, len(above[-1][1]), above[-1][0]))
    if len(head) > MOST_COLUMNS or len(body) > MOST_ROWS:
        raise BadTable(f"{name} has more than {MOST_ROWS:,} rows or {MOST_COLUMNS} columns. Keep what the picture needs")
    spare = {wide[line] for line, _ in body}  # an empty cell at the end of every line alike means nothing
    for line, r in body:
        if len(r) > len(head) or (wide[line] > wide[at] and len(spare) > 1):
            raise BadTable(_too_wide(name, mark, line, r + [""] * (wide[line] - len(r)), len(head), at))
        if _REMARK.match(r[0]) and len(r) == len(head):
            raise BadTable(f"{said(line, r)}. Is that a row or a remark? Take the # away, or the line")
        if any("\n" in c for c in r):
            raise BadTable(f"{said(line, r)}: a quote mark there takes in the next lines. Correct it")
    body = [(line, r) for line, r in body if not _REMARK.match(r[0])]
    if len(body) > 2:
        first, rest = body[0][1], [r for _, r in body[1:]]
        for n, c in enumerate(first):
            below = [r[n] for r in rest if n < len(r) and not gap(r[n])]
            if (
                len(below) > 1
                and not gap(c)
                and not re.search(r"\d", c)
                and all(cell(v) for v in below)
                and not any(cell(v) for v in first)
            ):
                raise BadTable(f"Lines {at} and {body[0][0]} of {name} both look like names of columns. Leave one line of names")
    if all(cell(c) for c in head):
        raise BadTable(f"The first line of {name} has to name the columns")
    for n, c in enumerate(head):
        if (got := cell(c)) and got.unit and n:  # 100m names a column, unless the cells below it are written so too
            if not any((below := cell(r[n])) and below.unit.strip() == got.unit.strip() for _, r in body if n < len(r)):
                continue
        if got and (not _year(c) or n == 0):
            raise BadTable(f"{said(at, head)}, and has to name the columns. Is {c!r} a value? Then write the names above it")
    names: list[str] = []
    for n, c in enumerate(head):
        base = one = " ".join(c.split())[:80] or f"column {n + 1}"
        i = 1
        while one in names:
            i += 1
            one = f"{base} ({i})"
        names.append(one)
    full = tuple(tuple(r + [""] * (len(head) - len(r))) for _, r in body)
    return Table(name, sha256, tuple(names), full, tuple(line for line, _ in body), mark)


def _year(text: str) -> bool:
    return bool(re.fullmatch(r"[12]\d{3}", text))


def _said(name: str, mark: str, line: int, row: list[str]) -> str:
    return f"Line {line} of {name} says {' '.join(mark.join(row).split(chr(10)))[:120]!r}"


def _too_wide(name: str, mark: str, line: int, row: list[str], names: int, head: int) -> str:
    out = f"{_said(name, mark, line, row)}: that is {len(row)} cells, and line {head} names {names} columns"
    if mark == "," and (pair := next((f"{a},{b}" for a, b in zip(row, row[1:]) if cell(a) and re.fullmatch(r"\d+", b)), "")):
        return f'{out}. If {pair} is one number, put it in quotes: "{pair}"'
    return f"{out}. Give every column a name, or put a cell that has {'a tab' if mark == chr(9) else repr(mark)} in it in quotes"


def name_ok(name: object) -> bool:
    return isinstance(name, str) and bool(NAME.fullmatch(name)) and ".." not in name and len(name.encode()) <= MOST_NAME


def path_of(take: Path, name: str) -> Path:
    """The file ``name`` in the take's folder of tables, or why it is none."""
    if not name_ok(name):
        raise BadTable(f"{str(name)[:80]!r} is not the name of a table. Use a plain name such as temperature.csv")
    folder = Path(take) / FOLDER
    path = folder / name
    if folder.is_symlink() or path.is_symlink() or not path.is_file():
        raise BadTable(f"There is no {name} in the project's {FOLDER} folder")
    return path


_preview: ContextVar[tuple[Path, Table, bytes] | None] = ContextVar("table_preview", default=None)


@contextmanager
def preview(take: Path, name: str, raw: bytes) -> Iterator[Table]:
    """Only this request may read the new table, including the drawing's second read."""
    room(take, name, raw)
    table = parse(name, raw)
    token = _preview.set((take, table, raw))
    try:
        yield table
    finally:
        _preview.reset(token)


def contents(take: Path, name: str) -> bytes:
    if (draft := _preview.get()) and (take, name) == (draft[0], draft[1].name):
        return draft[2]
    return path_of(take, name).read_bytes()


def read(take: Path, name: str) -> Table:
    if (draft := _preview.get()) and (take, name) == (draft[0], draft[1].name):
        return draft[1]
    path = path_of(take, name)
    st = path.stat()
    if st.st_size > MOST_BYTES:
        raise BadTable(f"{name} is larger than {MOST_BYTES >> 20} MB")
    return _read(str(path), name, st.st_mtime_ns, st.st_size, st.st_ino)


def fresh(take: Path | None, name: str) -> Table:
    """The file read once more, whatever was kept of it."""
    if take is None:
        raise BadTable("there is no project to read the file from")
    return parse(name, contents(take, name))


@functools.lru_cache(maxsize=32)
def _read(path: str, name: str, *_stamp: int) -> Table:
    return parse(name, Path(path).read_bytes())


def names(take: Path) -> list[str]:
    folder = Path(take) / FOLDER
    found = set()
    if not folder.is_symlink() and folder.is_dir():
        found.update(p.name for p in folder.iterdir() if name_ok(p.name) and p.is_file() and not p.is_symlink())
    if (draft := _preview.get()) and draft[0] == take:
        found.add(draft[1].name)
    return sorted(found)


def room(take: Path, name: str, raw: bytes) -> bool:
    """Whether a table still has to be written: False when it is there. Another one under the same name is refused, for a
    picture may be drawn from the one that is there."""
    if not name_ok(name):
        raise BadTable(
            f"{str(name)[:80]!r} cannot be the name of a table. Use a shorter one of letters and digits, with .csv at the end"
        )
    folder = Path(take) / FOLDER
    if folder.is_symlink():
        raise BadTable(f"The project's {FOLDER} folder is a link")
    if folder.exists() and not folder.is_dir():
        raise BadTable(f"The project has a file called {FOLDER}, where its folder of tables should be. Rename that file")
    path = folder / name
    if path.is_symlink() or path.exists():
        if not path.is_symlink() and path.is_file() and path.read_bytes() == raw:
            return False
        raise BadTable(f"There is another {name} in this project already. Give this one another name")
    return True


def keep(take: Path, name: str, raw: bytes) -> Table:
    """Put a table into the take's folder. The same one again is fine."""
    from ...cache import atomic_write  # noqa: PLC0415

    new, table = room(take, name, raw), parse(name, raw)
    if new:
        path = Path(take) / FOLDER / name
        path.parent.mkdir(exist_ok=True)
        with atomic_write(path) as tmp:
            tmp.write_bytes(raw)
    return table


def paste(text: str) -> tuple[str, bytes]:
    # an empty first name (a tab at the very start) is part of the table
    raw = text.strip("\r\n").rstrip().encode("utf-8", "replace") + b"\n"
    return f"table-{hashlib.sha256(raw).hexdigest()[:8]}.csv", raw


def pasted(take: Path, text: str) -> Table:
    """A table somebody pasted, kept as a file named after what is in it."""
    return keep(take, *paste(text))
