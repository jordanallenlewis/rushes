"""A table of numbers from a file or a paste (#1098): read as text, never run, and small enough to look at.

The file lies in the ``data`` folder of the take under a plain name. A document keeps its checksum, so that a picture is
only ever drawn from the numbers somebody looked at.

Invariants:
- Only a plain file in the take's ``data`` folder is read. Test: tests/test_numbers_table.py::test_only_a_file_of_the_folder
- What is no number is a gap and never a zero. Test: tests/test_numbers_table.py::test_a_gap_is_no_zero
"""

from __future__ import annotations

import csv
import functools
import hashlib
import io
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FOLDER = "data"
MOST_BYTES, MOST_ROWS, MOST_COLUMNS = 2 << 20, 5000, 60
NAME = re.compile(r"[^\W_][\w .()+-]{0,118}\.(?:csv|tsv|txt)", re.IGNORECASE)
GAPS = {"", "-", "--", "na", "n/a", "nan", "null", "none", "nil", ".", "..", "***", "****", "*"}
_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_GROUPS = re.compile(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?")
_DATE = re.compile(r"(\d{4})-(\d{2})(?:-(\d{2})(?:[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?Z?)?)?")
MONTHS = "January February March April May June July August September October November December".split()


class BadTable(ValueError):
    """Why a table cannot be used, in words for a person."""


@dataclass(frozen=True)
class Table:
    name: str
    sha256: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    comma: bool = False  # 1,5 is one and a half

    def number(self, row: int, column: str) -> float | None:
        return to_number(self.text(row, column), self.comma)

    def text(self, row: int, column: str) -> str:
        return self.rows[row][self.columns.index(column)]

    def kind(self, column: str) -> str:
        """``number``, ``date`` or ``text``: what most of a column's cells are."""
        cells = [c for r in range(len(self.rows)) if not gap(c := self.text(r, column))]
        if not cells:
            return "text"
        if sum(to_number(c, self.comma) is not None for c in cells) >= 0.8 * len(cells):
            return "number"
        return "date" if all(_DATE.fullmatch(c) for c in cells) else "text"

    def decimals(self, column: str) -> int:
        """The most decimals a cell of the column is written with."""
        point = "," if self.comma else "."
        cells = [c for r in range(len(self.rows)) if to_number(c := self.text(r, column), self.comma) is not None]
        return min(6, max((len(re.split("[eE]", c.partition(point)[2])[0]) for c in cells), default=0))

    def about(self) -> dict[str, Any]:
        """What a person or a model needs to choose: the columns with what is in them, and the first rows."""
        out = []
        for c in self.columns:
            kind = self.kind(c)
            row: dict[str, Any] = {"name": c, "kind": kind}
            if kind == "number":
                have = [v for r in range(len(self.rows)) if (v := self.number(r, c)) is not None]
                row |= {"least": min(have), "most": max(have), "gaps": len(self.rows) - len(have)}
            out.append(row)
        return {
            "file": self.name, "sha256": self.sha256, "rows": len(self.rows), "columns": out,
            "first": [list(r) for r in self.rows[:5]],
        }  # fmt: skip


def gap(cell: str) -> bool:
    return cell.lower() in GAPS


def to_number(cell: str, comma: bool = False) -> float | None:
    s = cell.replace("\u2212", "-").replace("\u00a0", "").replace("\u202f", "")
    if comma:
        s = s.replace(".", "").replace(",", ".") if "," in s else s
    elif _GROUPS.fullmatch(s):
        s = s.replace(",", "")
    s = s.removesuffix("%").strip()
    if not _NUMBER.fullmatch(s):
        return None
    v = float(s)
    return v if math.isfinite(v) else None


def moment(cell: str) -> float | None:
    """A date as a number that grows evenly: days."""
    import datetime as dt  # noqa: PLC0415

    m = _DATE.fullmatch(cell)
    if m is None:
        return None
    try:
        day = dt.date(int(m[1]), int(m[2]), int(m[3] or 1))
    except ValueError:
        return None
    return day.toordinal() + int(m[4] or 0) / 24 + int(m[5] or 0) / 1440


def day_of(cell: str) -> str:
    """A date as it is read: "29 October 2012", "October 2012"."""
    m = _DATE.fullmatch(cell)
    if m is None:
        return cell
    return f"{int(m[3])} {MONTHS[int(m[2]) - 1]} {m[1]}" if m[3] else f"{MONTHS[int(m[2]) - 1]} {m[1]}"


def parse(name: str, raw: bytes) -> Table:
    """The table in a file's bytes: with commas, semicolons, tabs or bars; lines above the header are passed over."""
    if len(raw) > MOST_BYTES:
        raise BadTable(f"{name} is larger than {MOST_BYTES >> 20} MB")
    if b"\0" in raw:
        raise BadTable(f"{name} is not a table in plain text. Save it as CSV")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    lines = [x for x in text.splitlines() if x.strip() and not x.lstrip().startswith("#")]
    if len(lines) < 2:
        raise BadTable(f"{name} has no rows under its first line")
    best: tuple[int, str, list[list[str]]] | None = None
    for mark in ",;\t|":
        try:
            got = [[c.strip() for c in r] for r in csv.reader(io.StringIO("\n".join(lines)), delimiter=mark)]
        except csv.Error as e:
            raise BadTable(f"{name} cannot be read as a table ({e})") from None
        wide = [len(r) for r in got]
        usual = max(set(wide), key=lambda n: (wide.count(n), n))
        score = 0 if usual < 2 else wide.count(usual) * 100 + usual
        if best is None or score > best[0]:
            best = (score, mark, got)
    assert best is not None
    score, mark, got = best
    if not score:
        raise BadTable(f"{name} has only one column. A picture needs at least two")
    wide = [len(r) for r in got]
    usual = max(set(wide), key=lambda n: (wide.count(n), n))
    while got and len(got[0]) != usual:
        got.pop(0)
    while len(got) > 1 and not any(got[0]):
        got.pop(0)
    head, body = got[0], [r for r in got[1:] if any(r)]
    if usual > MOST_COLUMNS or len(body) > MOST_ROWS:
        raise BadTable(f"{name} has more than {MOST_ROWS:,} rows or {MOST_COLUMNS} columns. Keep what the picture needs")
    if not body:
        raise BadTable(f"{name} has no rows under its first line")
    comma = mark != "," and any(re.fullmatch(r"[+-]?\d+,\d+", c) for r in body for c in r)
    if all(to_number(c, comma) is not None for c in head):
        raise BadTable(f"The first line of {name} has to name the columns")
    names: list[str] = []
    for k, c in enumerate(head):
        base = one = " ".join(c.split())[:80] or f"column {k + 1}"
        n = 1
        while one in names:
            n += 1
            one = f"{base} ({n})"
        names.append(one)
    rows = tuple(tuple((r + [""] * usual)[:usual]) for r in body)
    return Table(name, hashlib.sha256(raw).hexdigest(), tuple(names), rows, comma)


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


def keep(take: Path, name: str, raw: bytes) -> Table:
    """Put a table into the take's folder. The same one again is fine; another one under the same name is refused, for a
    picture may be drawn from the one that is there."""
    from ...cache import atomic_write  # noqa: PLC0415

    if not name_ok(name):
        raise BadTable(f"{str(name)[:80]!r} cannot be the name of a table. Use letters and digits, and .csv at the end")
    table = parse(name, raw)
    folder = Path(take) / FOLDER
    if folder.is_symlink():
        raise BadTable(f"The project's {FOLDER} folder is a link")
    folder.mkdir(exist_ok=True)
    path = folder / name
    if path.is_symlink() or path.exists():
        if not path.is_symlink() and path.is_file() and path.read_bytes() == raw:
            return table
        raise BadTable(f"There is another {name} in this project already. Give this one another name")
    with atomic_write(path) as tmp:
        tmp.write_bytes(raw)
    return table


def pasted(take: Path, text: str) -> Table:
    """A table somebody pasted, kept as a file named after what is in it."""
    raw = text.strip().encode("utf-8") + b"\n"
    return keep(take, f"table-{hashlib.sha256(raw).hexdigest()[:8]}.csv", raw)
