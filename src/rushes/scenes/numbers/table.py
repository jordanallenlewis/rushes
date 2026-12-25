"""A table of numbers from a file or a paste (#1098): read as text, never run, and small enough to look at.

The file lies in the ``data`` folder of the take under a plain name. A document keeps its checksum, so that a picture is
only ever drawn from the numbers somebody looked at.

A number is shown only when it was surely read. Which of ``1,234`` and ``1.234`` has decimals differs from country to
country: each column is read by what its own cells prove, then by what the rest of the file proves, and when nothing does,
`Column.ask` holds the question (the line, the cell, both readings) until somebody answers it (`Table.told`). A cell that is
no number among numbers is never passed over: `Column.bad` says on which line it is.

Invariants:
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
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

FOLDER = "data"
MOST_BYTES, MOST_ROWS, MOST_COLUMNS = 2 << 20, 20_000, 60
MOST_DECIMALS = 12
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
    rf"(?P<sign>[{_SIGN}])?\s*(?P<before>[$\u20ac\u00a3\u00a5\u20b9])?\s*(?P<sign2>[{_SIGN}])?"
    rf"(?P<body>\d(?:[\d.,{_SPACE}]*[\d.])?|[.,]\d+)(?P<exp>[eE][+-]?\d{{1,3}})?"
    r"(?P<unit>\s*(?:[%\u2030]|[$\u20ac\u00a3\u00a5\u20b9]|\u00b0\s?[A-Za-z]?|[^\W\d_]{1,12}\.?(?:/[^\W\d_]{1,6})?[\u00b2\u00b3]?))?"
)
_ISO = re.compile(r"(\d{4})-(\d{2})(?:-(\d{2})(?:[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?Z?)?)?")
_SEASON = re.compile(r"(\d{4})\s?[-/\u2013]\s?(\d{2}|\d{4})")
_LOCAL = re.compile(r"(\d{1,2})([./])(\d{1,2})\2(\d{4})(?:[ T](\d{1,2}):(\d{2})(?::\d{2})?)?")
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
    months: bool = False


@dataclass(frozen=True)
class Table:
    name: str
    sha256: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    lines: tuple[int, ...] = ()  # where each row stands in the file
    mark: str = ","  # between the cells
    decimal: str = ""  # what somebody answered: "." or ","
    _kept: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    def told(self, decimal: str | None) -> Table:
        """The table when somebody has said which mark its decimals have. Only what is unclear is read by it."""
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

    def line(self, row: int) -> str:
        """A row as it stands in the file, for a message."""
        n = self.lines[row] if self.lines else row + 2
        return f"Line {n} of {self.name}"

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
        self._kept["about"] = {
            "file": self.name, "sha256": self.sha256, "rows": len(self.rows), "columns": out,
            "first": [list(r) for r in self.rows[:5]],
        }  # fmt: skip
        return self._kept["about"]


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
    if when := _dates([cells[r] for r in full]):
        places, names, months = when
        at, called = dict(zip(full, places)), dict(zip(full, names))
        return Column(
            "date", places=tuple(at.get(r) for r in range(len(cells))),
            names=tuple(called.get(r, c) for r, c in enumerate(cells)), months=months,
        )  # fmt: skip
    got = {r: c for r in full if (c := cell(cells[r]))}
    round_it = Counter((c.before, c.unit.strip()) for c in got.values())
    usual, many = round_it.most_common(1)[0] if round_it else (("", ""), 0)
    if many < 0.5 * len(full):
        return Column(
            "text", names=tuple(cells), places=tuple(map(float, range(len(cells)))),
            bad={r: f"{t.line(r)} says {cells[r]!r}" for r in full if r not in got or (got[r].before, got[r].unit.strip()) != usual} if got else {},
        )  # fmt: skip
    return _numbers(t, name, cells, full, got, usual)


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
        decimal = next(iter(proof)) if len(proof) == 1 else _of_file(t, name) or t.decimal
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
    small = min((abs(v) for v in values if v), default=1.0)
    room = min(MOST_DECIMALS, max(6, 2 - math.floor(math.log10(small))))
    most = max((max(0, -int(v.as_tuple().exponent)) for r, v in exact.items() if values[r] is not None), default=0)
    unit = next((c.unit for c in sure.values()), "")
    return Column(
        "number", tuple(values), tuple(values), tuple(cells), min(most, room), usual[0], unit.replace("\u00a0", " "), ask, bad
    )  # fmt: skip


def _missing(t: Table, name: str, cells: list[str], values: list[float | None], bad: dict[int, str]) -> None:
    """-999 among small numbers is how many offices write "not measured": it is asked, never drawn."""
    marks = {r for r, c in enumerate(cells) if values[r] is not None and re.fullmatch(r"[-\u2212]99+(?:[.,]9+)?", c.strip())}
    rest = [v for r, v in enumerate(values) if v is not None and r not in marks]
    for r in marks:
        v = values[r]
        if v is not None and rest and min(rest) > v / 2:
            values[r] = None
            bad[r] = (
                f"{t.line(r)} says {cells[r]!r} in the column {name!r}, which often means that nothing was measured. "
                f"Leave the cell empty, or write {cells[r]}{'0' if '.' in cells[r] or ',' in cells[r] else '.0'} if it is the value"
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


def _proof(t: Table, k: int) -> set[str]:
    if (key := f"proof {k}") not in t._kept:
        cells = [r[k] for r in t.rows if not gap(r[k])]
        got = [c for v in cells if (c := cell(v))]
        t._kept[key] = {c.proves for c in got if c.proves} if len(got) >= 0.5 * len(cells) and not _dates(cells) else set()
    return t._kept[key]


# ---------------------------------------------------------------------------------------------------------- dates
def _dates(cells: Sequence[str]) -> tuple[list[float], list[str], bool] | None:
    """Where the cells of a column stand in time and how they are said, when every one of them is a date or a season;
    and whether they are whole months."""
    seasons = [_SEASON.fullmatch(c) for c in cells]
    if all(m and str(int(m[1]) + 1).endswith(m[2]) for m in seasons) and len(cells) > 1:
        return [float(m[1]) for m in seasons if m], list(cells), False  # 2008-09 is no September
    iso = list(cells)
    if all(re.fullmatch(r"\d{4}/\d{2}(?:/\d{2}.*)?", c) for c in cells):
        iso = [c.replace("/", "-") for c in cells]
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
    return [v for v in at if v is not None], [day_of(c) for c in iso], all(len(c) == 7 for c in iso)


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
_LETTERS = {  # the letters beyond a to z of the languages a page of Windows letters was made for
    "cp1252": ("äöüß", "àâçèéêëîïôùûüÿœæ", "áéíñóúüïç", "áàãâçéêíóôõúü", "àèéìíîòóù", "äåæøöéüá", "éëïöüáè"),
    "cp1254": ("çğıöşüâîûi̇",),
    "cp1250": ("ąćęłńóśźż", "áčďéěíňóřšťúůýžäôĺľŕ", "áéíóöőúüű", "čćđšž", "ăâîşţ"),
    "cp1251": ("абвгдежзийклмнопрстуфхцчшщъыьэюяёіїєґў",),
    "cp1253": ("αβγδεζηθικλμνξοπρστυφχψωάέήίόύώϊϋΐΰς",),
    "cp1252 ": ("áéíóúýþæöð",),
}


_ODD = re.compile(
    r"[^\W\d_][\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\u2039\u2022\u02dc\u2122\u203a\u00ac\u00a4\u00a6\u00a8\u00af\u00b8\u00d7\u00f7][^\W\d_]"
)


def decode(raw: bytes, name: str = "the file") -> str:
    """The text of a file: UTF-8, UTF-16 as Excel writes "Unicode text", or one of the older Windows pages, told apart
    by which language its letters make."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            raise BadTable(f"{name} is damaged: its text ends in the middle of a letter") from None
    if b"\0" in raw:
        raise BadTable(f"{name} is not a table in plain text. Save it as CSV")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    if b"\r" in raw and b"\n" not in raw:  # as a spreadsheet saves it for an old Macintosh
        return raw.decode("mac_roman")
    for page, languages in _LETTERS.items():
        try:
            text = raw.decode(page.strip())
        except UnicodeDecodeError:
            continue
        high = {c.lower() for c in text if ord(c) > 127 and c.isalpha()} - {"µ", "º", "ª"}
        if any(a.islower() and b.isupper() and ord(b) > 127 for a, b in zip(text, text[1:])):
            continue  # a capital in the middle of a word: another page
        if not _ODD.search(text) and any(high <= set(x) for x in languages):
            return text
    raise BadTable(f'The letters of {name} cannot be read for sure. Save it again as "CSV UTF-8"')


def _records(text: str, mark: str) -> list[tuple[int, list[str]]]:
    reader, out, before = csv.reader(io.StringIO(text), delimiter=mark, skipinitialspace=True, strict=True), [], 0
    for r in reader:
        row = [c.strip() for c in r]
        while row and not row[-1]:
            row.pop()
        if row and not (row[0].startswith("#") and _REMARK.match(row[0]) and len(row) == 1):
            out.append((before + 1, row))
        before = reader.line_num
    return out


def _header(rows: list[tuple[int, list[str]]]) -> int:
    """Which record names the columns: the first as wide as most of them. Titles above it are passed over."""
    wide = [len(r) for _, r in rows if not _REMARK.match(r[0])]
    usual = max(set(wide), key=lambda n: (wide.count(n), n)) if wide else 0
    if usual < 2:
        return -1
    return next(k for k, (_, r) in enumerate(rows) if len(r) >= usual and not _REMARK.match(r[0]))


def _split(name: str, text: str) -> tuple[str, list[tuple[int, list[str]]], int]:
    """(what stands between the cells, the records with their lines, which one names the columns)"""
    marks = ",;\t|"
    first, _, rest = text.partition("\n")
    if m := re.fullmatch(r'"?sep=([,;\t|])"?', first.strip(" ")):  # how a spreadsheet is told
        marks, text = m[1], "\n" + rest
    found, why = [], None
    for mark in marks:
        try:
            rows = _records(text, mark)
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
        found.append((mark != "," and share >= 0.7 and len(rows[head][1]) >= width, share, width, mark, rows, head))
    if not found:
        if why is not None:
            raise BadTable(f"{name} cannot be read as a table: a quote mark that begins a cell has no end ({why})")
        if len([x for x in text.splitlines() if x.strip()]) < 2:
            raise BadTable(f"{name} has no rows under its first line")
        raise BadTable(f"{name} has only one column. A picture needs at least two")
    *_, mark, rows, head = max(found, key=lambda f: f[:3])
    return mark, rows, head


def parse(name: str, raw: bytes) -> Table:
    """The table in a file's bytes: with commas, semicolons, tabs or bars; lines above the header are passed over."""
    if len(raw) > MOST_BYTES:
        raise BadTable(f"{name} is larger than {MOST_BYTES >> 20} MB")
    text = decode(raw, name).replace("\r\n", "\n").replace("\r", "\n")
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
    mark, rows, k = _split(name, text)
    (at, head), above, body = rows[k], rows[:k], rows[k + 1 :]
    said = functools.partial(_said, name, mark)
    if not body:
        raise BadTable(f"{name} has no rows under its first line")
    if above and len(above[-1][1]) > 1 and any(cell(c) and not _year(c) for c in head):
        raise BadTable(_too_wide(name, mark, at, head, len(above[-1][1]), above[-1][0]))
    if len(head) > MOST_COLUMNS or len(body) > MOST_ROWS:
        raise BadTable(f"{name} has more than {MOST_ROWS:,} rows or {MOST_COLUMNS} columns. Keep what the picture needs")
    for line, r in body:
        if len(r) > len(head):
            raise BadTable(_too_wide(name, mark, line, r, len(head), at))
        if _REMARK.match(r[0]) and len(r) == len(head):
            raise BadTable(f"{said(line, r)}. Is that a row or a remark? Take the # away, or the line")
        if any("\n" in c for c in r):
            raise BadTable(f"{said(line, r)}: a quote mark there takes in the next lines. Correct it")
    body = [(line, r) for line, r in body if not _REMARK.match(r[0])]
    if all(cell(c) for c in head):
        raise BadTable(f"The first line of {name} has to name the columns")
    for c in head:
        if cell(c) and not _year(c):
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
    return Table(name, hashlib.sha256(raw).hexdigest(), tuple(names), full, tuple(line for line, _ in body), mark)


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
    return isinstance(name, str) and bool(NAME.fullmatch(name)) and ".." not in name


def path_of(take: Path, name: str) -> Path:
    """The file ``name`` in the take's folder of tables, or why it is none."""
    if not name_ok(name):
        raise BadTable(f"{str(name)[:80]!r} is not the name of a table. Use a plain name such as temperature.csv")
    folder = Path(take) / FOLDER
    path = folder / name
    if folder.is_symlink() or path.is_symlink() or not path.is_file():
        raise BadTable(f"There is no {name} in the project's {FOLDER} folder")
    return path


def read(take: Path, name: str) -> Table:
    path = path_of(take, name)
    st = path.stat()
    if st.st_size > MOST_BYTES:
        raise BadTable(f"{name} is larger than {MOST_BYTES >> 20} MB")
    return _read(str(path), name, st.st_mtime_ns, st.st_size, st.st_ino)


def fresh(take: Path | None, name: str) -> Table:
    """The file read once more, whatever was kept of it."""
    if take is None:
        raise BadTable("there is no project to read the file from")
    return parse(name, path_of(take, name).read_bytes())


@functools.lru_cache(maxsize=32)
def _read(path: str, name: str, *_stamp: int) -> Table:
    return parse(name, Path(path).read_bytes())


def names(take: Path) -> list[str]:
    folder = Path(take) / FOLDER
    if folder.is_symlink() or not folder.is_dir():
        return []
    return sorted(p.name for p in folder.iterdir() if name_ok(p.name) and p.is_file() and not p.is_symlink())


def room(take: Path, name: str, raw: bytes) -> bool:
    """Whether a table still has to be written: False when it is there. Another one under the same name is refused, for a
    picture may be drawn from the one that is there."""
    if not name_ok(name):
        raise BadTable(f"{str(name)[:80]!r} cannot be the name of a table. Use letters and digits, and .csv at the end")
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


def pasted(take: Path, text: str) -> Table:
    """A table somebody pasted, kept as a file named after what is in it."""
    # an empty first name (a tab at the very start) is part of the table
    raw = text.strip("\r\n").rstrip().encode("utf-8", "replace") + b"\n"
    return keep(take, f"table-{hashlib.sha256(raw).hexdigest()[:8]}.csv", raw)
