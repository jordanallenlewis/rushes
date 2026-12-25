"""The document of a data picture (#1098, docs/design/data-pictures.md): which file, which rows, what is pointed out and
on which word. No value is ever written in it: a row is named, and its figure is read from the file.

`problems` says in plain words what is wrong; `resolve` reads the rows it names from the table for the drawing.

Invariants:
- A number in a title, a note or a label is in the file or was said. Test: tests/test_numbers_doc.py::test_no_number_of_its_own
- A file that is not the one the document was made for is refused. Test: tests/test_numbers_doc.py::test_a_changed_file_is_refused
- The source is always named. Test: tests/test_numbers_doc.py::test_the_source_is_required
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .. import say as Y
from .table import Table, day_of, gap, moment

KINDS = ("bars", "record", "averages", "lines", "map", "globe")
PLACES = ("map", "globe")
MARKS = 3
LINES = 4
REACH_MOST = 9000  # km: a little less than to where the other half of the globe begins
TITLE, NOTE, LABEL, SOURCE = 60, 90, 40, 80
_COLUMN = {"type": "string", "minLength": 1, "maxLength": 90}
_X = {"anyOf": [{"type": "number"}, {"type": "string", "minLength": 1, "maxLength": 80}]}
_WHEN: dict[str, Any] = {
    "word": {"type": "string", "maxLength": 60, "description": "the word it happens on"},
    "t": {"type": "number", "minimum": 0, "description": "when that word starts, on the clock of the row"},
}


def _text(most: int, about: str, least: int = 1) -> dict:
    return {"type": "string", "minLength": least, "maxLength": most, "description": about}


SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kind", "file", "title", "source"],
    "properties": {
        "kind": {"enum": list(KINDS), "description": "bars: one bar a row, above and below zero; record: the highest value so far, with a counter; averages: "
            "two stretches of rows and their averages; lines: up to four columns as lines; map: "
            "a dot for every place, over the years; globe: the same on a globe, with how far each one reaches"},
        "file": _text(125, "a table in the project's data folder"),
        "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$", "description": "its checksum when the picture was made"},
        "x": {**_COLUMN, "description": "the column that orders the rows, such as the year (default: the first that fits)"},
        "y": {"type": "array", "items": _COLUMN, "minItems": 1, "maxItems": LINES, "uniqueItems": True, "description": "the column to draw; for lines up to four; map: what the size of a dot stands for"},
        "lat": {**_COLUMN, "description": "map, globe: the column of the latitude (default: found by its name)"},
        "lon": {**_COLUMN, "description": "map, globe: the column of the longitude"},
        "name": {**_COLUMN, "description": "map, globe: the column of what a place is called"},
        "reach": {**_COLUMN, "description": "globe: the column of how far a place reaches, in km"},
        "stay": {"type": "number", "minimum": 0, "description": "map, globe: how long a dot stays, in x (years, days); 0: to the end"},
        "trail": {"type": "boolean", "description": "map, globe: a small dot is left where one was"},
        "from": {**_X, "description": "the first row, by its x"},
        "to": {**_X, "description": "the last row, by its x"},
        "title": _text(TITLE, "the one idea, in a few words"),
        "note": _text(NOTE, "what is measured"),
        "unit": _text(12, "written after a value, with its space, such as ' °C'"),
        "source": _text(SOURCE, "where the numbers come from; always shown", 3),
        "decimals": {"type": "integer", "minimum": 0, "maximum": 6, "description": "fewer than the file has"},
        "start": {
            "type": "object", "additionalProperties": False, "required": ["word"], "properties": _WHEN,
            "description": "the word on which the numbers begin to come in; without it, at once",
        },
        "marks": {
            "type": "array", "maxItems": MARKS, "description": "the rows that are pointed out, each on its word",
            "items": {
                "type": "object", "additionalProperties": False, "required": ["x"],
                "properties": {"x": {**_X, "description": "the row, by its x"}, "label": _text(LABEL, "words beside the value"),
                               "name": _text(80, "map: which row of that x, by a part of its name"), **_WHEN},
            },
        },
        "groups": {
            "type": "array", "minItems": 2, "maxItems": 2, "description": "averages: the two stretches of rows, each on its word",
            "items": {
                "type": "object", "additionalProperties": False, "required": ["from", "to"],
                "properties": {
                    "from": {**_X, "description": "its first row, by its x"}, "to": {**_X, "description": "its last row, by its x"},
                    "label": _text(LABEL, "words beside the average"), **_WHEN,
                },
            },
        },
    },
}  # fmt: skip


@dataclass
class Series:
    """The rows of a document in the order they are drawn."""

    table: Table
    x: str
    y: list[str]
    rows: list[int]  # of the table
    at: list[float]  # where each stands on the x axis
    names: list[str]  # what each is called
    decimals: int = 0
    lat: str = ""
    lon: str = ""
    reach: str = ""
    marks: list[dict] = field(default_factory=list)  # {k: which of the rows, label, word, t}
    groups: list[dict] = field(default_factory=list)  # {rows: which of the rows, names: first and last, mean, label}

    def value(self, k: int, column: str = "") -> float | None:
        return self.table.number(self.rows[k], column or self.y[0])


def _columns(doc: dict, table: Table) -> tuple[str, list[str]]:
    kinds = {c: table.kind(c) for c in table.columns}
    x = doc.get("x") or next(
        (c for c in table.columns if c.strip().lower() in ("year", "date", "time", "month", "day")),
        next((c for c, k in kinds.items() if k == "date"), table.columns[0]),
    )
    if doc["kind"] in PLACES:
        return x, list(doc.get("y") or [])
    y = doc.get("y") or [c for c, k in kinds.items() if k == "number" and c != x][:1]
    return x, list(y)


def _whereabouts(doc: dict, table: Table) -> tuple[str, str]:
    """The columns of latitude and longitude: the named ones, or the ones that are called so."""

    def find(key: str, names: tuple[str, ...]) -> str:
        if key in doc:
            return doc[key]
        return next((c for c in table.columns if c.strip().lower() in names), "")

    return find("lat", ("lat", "latitude")), find("lon", ("lon", "lng", "long", "longitude"))


def _wrong_places(doc: dict, table: Table) -> list[str]:
    if doc["kind"] not in PLACES:
        extra = [k for k in ("lat", "lon", "name", "reach", "stay", "trail") if k in doc]
        return [f"{doc['kind']} has no {extra[0]}"] if extra else []
    found = []
    for name, c, most in zip(("latitude", "longitude"), _whereabouts(doc, table), (90, 180)):
        if not c or c not in table.columns:
            found.append(f"{table.name} has no column of the {name}" + (f" called {c!r}" if c else ". Name it"))
        elif bad := [r for r in range(len(table.rows)) if (v := table.number(r, c)) is not None and abs(v) > most]:
            found.append(f"the {name} {table.text(bad[0], c)} is not on the globe")
    if doc["kind"] == "globe" and len(doc.get("marks", [])) > 1:
        found.append("globe points out one place, on which it comes to rest")
    if (c := doc.get("reach")) is not None:
        if doc["kind"] != "globe":
            found.append("only a globe shows how far something reaches")
        elif c not in table.columns or table.kind(c) != "number":
            found.append(f"{table.name} has no column of numbers called {c!r}")
        elif any(not 0 <= (table.number(r, c) or 0.0) <= REACH_MOST for r in range(len(table.rows))):
            found.append(f"a reach is a distance from 0 to {REACH_MOST:,} km")
    if "name" in doc and doc["name"] not in table.columns:
        found.append(f"{table.name} has no column {doc['name']!r}")
    return found


def place(table: Table, row: int, column: str, kind: str) -> float | None:
    cell = table.text(row, column)
    if gap(cell):
        return None
    return table.number(row, column) if kind == "number" else moment(cell) if kind == "date" else float(row)


def same(table: Table, row: int, column: str, x: Any) -> bool:
    """Whether a row's x is the one that was named: 2023, "2023" and "2023.0" are the same year."""
    cell = table.text(row, column)
    if str(x).strip().lower() == cell.lower():
        return True
    if table.kind(column) == "date":
        return str(x).strip().lower() == day_of(cell).lower() or cell.startswith(str(x).strip() + " ")
    try:
        return table.number(row, column) == float(x)
    except (TypeError, ValueError):
        return False


def figures(text: str) -> list[float]:
    """The numbers written in a text; the 2 of CO2 is part of a name."""
    found = re.findall(r"(?<![^\W\d_])\d[\d,]*(?:\.\d+)?", text)
    return [float(v.replace(",", "")) for v in found]


def spoken(words: Sequence[Y.Word]) -> set[float]:
    out = {v for w in words for v in figures(w.text)}
    for i in range(len(words)):
        if year := Y._year(words, i):  # noqa: SLF001
            out.add(float(year.value))
        if a := Y.amount(words, i):
            out |= {float(a.value), float(a.size)}
    return out


def problems(doc: Any, table: Table | None, words: Sequence[Y.Word] = ()) -> list[str]:
    """What is wrong with ``doc``, in words; empty when it can be drawn. ``table``: None when the file cannot be read
    (whoever read it says why)."""
    import jsonschema  # noqa: PLC0415

    errors = sorted(jsonschema.Draft202012Validator(SCHEMA).iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))
    if errors:
        return [f"{'/'.join(map(str, e.absolute_path)) or 'data'}: {e.message[:160]}" for e in errors][:6]
    if table is None:
        return ["the file cannot be read"]
    if doc.get("sha256") not in (None, table.sha256):
        return [f"{doc['file']} was changed after this picture was made. Look at it again and save it"]
    x, y = _columns(doc, table)
    if missing := [c for c in (x, *y) if c not in table.columns]:
        return [f"{table.name} has no column {c!r}. It has {', '.join(table.columns[:12])}" for c in missing]
    if found := _wrong_places(doc, table):
        return found
    if not y and doc["kind"] not in PLACES:
        return [f"{table.name} has no column of numbers"]
    found = [f"the column {c!r} holds no numbers" for c in y if table.kind(c) != "number"]
    if len(y) > 1 and doc["kind"] != "lines":
        found.append(f"{doc['kind']} draws one column, not {len(y)}")
    if found:
        return found
    if ("groups" in doc) != (doc["kind"] == "averages"):
        return ["averages needs groups: two stretches from .. to" if doc["kind"] == "averages" else "only averages has groups"]
    if doc["kind"] == "averages" and doc.get("marks"):
        return ["averages points out its two groups and no single rows"]
    try:
        s = resolve(doc, table)
    except ValueError as e:
        return [str(e)]
    if len(s.rows) < 2:
        found.append("there are fewer than two rows to draw")
    if doc["kind"] in PLACES and s.rows and s.at[0] == s.at[-1]:
        found.append(f"all rows are at {s.names[0]}: there is nothing to run through")
    elif len(set(s.at)) < len(s.at) and doc["kind"] not in PLACES:
        twice = next(n for n, a in zip(s.names, s.at) if s.at.count(a) > 1)
        found.append(f"two rows are called {twice!r}. This picture needs one row for each")
    if doc.get("decimals", 0) > max((table.decimals(c) for c in y), default=0):
        found.append(f"the file has only {max((table.decimals(c) for c in y), default=0)} decimals")
    if len(s.groups) == 2 and set(s.groups[0]["rows"]) & set(s.groups[1]["rows"]):
        found.append("the two groups share rows")
    known = spoken(words) | {
        v
        for c in {x, *y, *([doc["name"]] if "name" in doc else [])}
        for r in range(len(table.rows))
        for v in figures(table.text(r, c))
    }
    texts = [
        ("title", doc["title"]),
        ("note", doc.get("note", "")),
        *(("label", m.get("label", "")) for m in [*doc.get("marks", []), *doc.get("groups", [])]),
    ]
    for name, text in texts:
        if strange := [v for v in figures(text) if v not in known]:
            found.append(f"the {name} says {strange[0]:g}, which is neither in the file nor said here")
    return found[:8]


def resolve(doc: dict, table: Table) -> Series:
    """The rows the document names. ``ValueError`` says which one is not there."""
    x, y = _columns(doc, table)
    kind, spots = table.kind(x), doc["kind"] in PLACES
    lat, lon = _whereabouts(doc, table) if spots else ("", "")
    rows = [(p, r) for r in range(len(table.rows)) if (p := place(table, r, x, kind)) is not None]
    if spots and kind == "text":
        raise ValueError(f"the column {x!r} is no year and no date")
    if kind != "text":
        rows.sort(key=lambda q: q[0])

    def find(what: Any, name: str, last: bool = False, called: str = "") -> int:
        got = [k for k, (_, r) in enumerate(rows) if same(table, r, x, what)]
        if called and doc.get("name"):
            got = [k for k in got if called.lower() in table.text(rows[k][1], doc["name"]).lower()]
        if not got:
            raise ValueError(f"{name}: there is no row {what!r}{f' called {called!r}' if called else ''} in the column {x!r}")
        return got[-1 if last else 0]

    first = find(doc["from"], "from") if "from" in doc else 0
    last = find(doc["to"], "to", last=True) if "to" in doc else len(rows) - 1
    if last < first:
        raise ValueError(f"{doc['from']} comes after {doc['to']}")
    needed = [*y, lat, lon, *([doc["reach"]] if "reach" in doc else [])] if spots else []
    rows = [
        q for q in rows[first : last + 1]
        if (all(table.number(q[1], c) is not None for c in needed) if spots else any(table.number(q[1], c) is not None for c in y))
    ]  # fmt: skip
    s = Series(
        table, x, y, [r for _, r in rows], [p for p, _ in rows],
        [day_of(c) if kind == "date" else c for c in (table.text(r, x) for _, r in rows)],
        min(max((table.decimals(c) for c in y), default=0), doc.get("decimals", 6)), lat, lon, doc.get("reach", ""),
    )  # fmt: skip
    for m in doc.get("marks", []):
        s.marks.append({**m, "k": find(m["x"], "marks", called=m.get("name", ""))})
    for g in doc.get("groups", []):
        a, b = find(g["from"], "groups"), find(g["to"], "groups", last=True)
        have = [k for k in range(a, b + 1) if s.value(k) is not None]
        if not have:
            raise ValueError(f"groups: there is no value from {g['from']} to {g['to']}")
        mean = math.fsum(s.value(k) or 0.0 for k in have) / len(have)
        s.groups.append({"rows": have, "names": (s.names[a], s.names[b]), "mean": mean, "label": g.get("label", "")})
    return s
