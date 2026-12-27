"""The document of a data picture (#1098, docs/design/data-pictures.md): which file, which rows, what is pointed out and
on which word. No value is ever written in it: a row is named, and its figure is read from the file.

`problems` says in plain words what is wrong; `resolve` reads the rows it names from the table for the drawing.

Invariants:
- An average covers the whole stretch it names. Test: tests/test_numbers_doc.py::test_an_average_never_loses_rows_outside_the_picture
- A unit is only written beside the column it belongs to. Test: tests/test_numbers_doc.py::test_a_unit_belongs_to_its_column
- A title uses numbers from the table. Notes and labels can also use spoken numbers. Test: tests/test_numbers_doc.py::test_no_number_of_its_own
- A file that is not the one the document was made for is refused. Test: tests/test_numbers_doc.py::test_a_changed_file_is_refused
- The source is always named. Test: tests/test_numbers_doc.py::test_the_source_is_required
- A column nobody named is drawn only when it is sure which one is meant, and never one the title does not name while it names
  another. Test: tests/test_numbers_doc.py::test_long_beside_short_is_no_longitude
  Test: tests/test_numbers_doc.py::test_a_title_that_names_another_column_is_asked
- A picture that was kept without the names of its columns draws what it drew. Where earlier versions drew different ones, the
  title decides, or somebody is asked. Test:
  tests/test_numbers_doc.py::test_a_saved_picture_of_a_place_is_drawn_or_asked_and_never_another
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

from ...phrases import is_function
from .. import say as Y
from .table import (
    MONTHS,
    MOST_DECIMALS,
    SIDES,
    WHERE,
    Table,
    axis,
    cell,
    comes_again,
    gap,
    is_place,
    listed,
    month_of,
    turns,
    whole_place,
)

KINDS = ("bars", "record", "averages", "lines", "map", "globe")
PLACES = ("map", "globe")
MARKS = 3
LINES = 4
MOST_DRAWN = {"bars": 5000, "averages": 5000, "record": 5000, "lines": 5000, "map": 2000, "globe": 2000}
REACH_MOST = 9000  # km: a little less than to where the other half of the globe begins
TITLE, NOTE, LABEL, SOURCE = 60, 90, 40, 80
_COLUMN = {"type": "string", "minLength": 1, "maxLength": 90}
_X = {"anyOf": [{"type": "number"}, {"type": "string", "minLength": 1, "maxLength": 80}]}
_WHEN: dict[str, Any] = {
    "word": {"type": "string", "maxLength": 60, "description": "the word it happens on"},
    "t": {"type": "number", "minimum": 0, "description": "when that word starts, on the clock of the row"},
}


def _text(most: int, about: str, least: int = 1) -> dict:
    return {"type": "string", "minLength": least, "maxLength": most, "pattern": r"\S", "description": about}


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
        "unit": {
            "anyOf": [
                _text(12, "written after a value, with its space, such as ' °C'"),
                {"type": "array", "minItems": 1, "maxItems": LINES, "items": {"type": "string", "maxLength": 12}},
            ],
            "description": "written after a value; for several lines a list with one for each of them ('': the one in the file)",
        },
        "source": _text(SOURCE, "where the numbers come from; always shown", 2),
        "decimals": {"type": "integer", "minimum": 0, "maximum": MOST_DECIMALS, "description": "fewer than the file has (default: as many; an average has one more)"},
        "decimal": {"enum": [".", ","], "description": "the mark before the decimals in the file; only when it can be read in two ways, such as 1,234"},
        "letters": {"type": "string", "maxLength": 20, "description": "in which letters an old file is written; only when its names can be read in several ways"},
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
    most: int | None = None  # decimals a value is written with
    lat: str = ""
    lon: str = ""
    reach: str = ""
    marks: list[dict] = field(default_factory=list)  # {k: which of the rows, label, word, t}
    places: dict[int, int] | None = None  # row of the table: which of the rows, once it was asked for
    most_value: float | None = None
    groups: list[dict] = field(default_factory=list)  # {rows: which of the rows, names: first and last, mean, label}

    def value(self, k: int, column: str = "") -> float | None:
        return self.table.number(self.rows[k], column or self.y[0])

    def decimals(self, column: str = "") -> int:
        """As many as the file has; lines that stand beside one another have the same number of them."""
        have = max(self.table.decimals(c) for c in (self.y if column in ("", *self.y) else [column]))
        return have if self.most is None else min(have, self.most)


def places_of(table: Table) -> tuple[set[str], set[str]]:
    """(the columns that surely hold a latitude or a longitude, the ones that are called so and can be something else).
    A short name ("long", "lat") is a place only beside its partner, and every value has to lie on the globe."""
    if "places" not in table._kept:
        called = {c: axis(c) for c in table.columns if table.kind(c) == "number" and is_place(c) and not _is_measured(c)}
        fit = {c for c, (way, _) in called.items() if way and _on_globe(table, c, way)}
        paired = {c for c in fit for d in fit if called[c][1] == called[d][1] and called[c][0] != called[d][0]}
        sure = {c for c in fit if c in paired or whole_place(c)}
        table._kept["places"] = (sure, set(called) - sure)
    return table._kept["places"]


def _is_measured(column: str) -> bool:
    """Whether a name says that it is no place: how long, or a unit that no place has: long (min), lat (ms)."""
    if re.search(r"\bhow\b", column.replace("_", " "), re.IGNORECASE):
        return True
    m = re.search(r"[(\[]([^()\[\]]*)[)\]]\s*$", column)
    return bool(m) and is_unit(m[1])


def _on_globe(table: Table, c: str, way: str) -> bool:
    col, most = table.column(c), SIDES[way][1]
    if col.before or col.unit.strip(" \u00b0"):
        return False
    if col.ask:  # 41.902 is no 41902 there
        got = [v for r in range(len(table.rows)) if (v := cell(table.text(r, c)))]
        return all(abs(v.point) <= most for v in got) or all(abs(v.comma) <= most for v in got)
    return all(v is None or abs(v) <= most for v in col.values)


def lies_on(table: Table, c: str, way: str) -> bool:
    """Whether a column that is called after a place holds a latitude (or a longitude: ``way``)."""
    return axis(c)[0] == way and _on_globe(table, c, way)


_ORDERS = ("year", "date", "time", "month", "day")  # a column that is called so orders the rows


def _default(doc: dict, table: Table, skip: Iterable[str], orders: Sequence[str] = _ORDERS) -> tuple[str, list[str]]:
    """The columns of a document, and the first that fit where it names none; one of ``skip`` never does by itself."""
    kinds = {c: table.kind(c) for c in table.columns}
    first, texts = table.columns[0], [c for c, k in kinds.items() if k == "text"]
    ranks = first.strip().lower().strip("#.") in ("", "rank", "no", "nr", "id", "pos", "position", "place", "platz", "index")
    if ranks and kinds[first] == "number" and texts and "x" not in doc and doc["kind"] not in PLACES:
        doc = {**doc, "x": texts[0]}  # who is on a rank is what a bar is called
    x = doc.get("x") or next(
        (c for c in table.columns if c.strip().lower() in orders),
        next((c for c, k in kinds.items() if k == "date"), next(iter(texts), first) if first in skip else first),
    )
    if doc["kind"] in PLACES:
        return x, list(doc.get("y") or [])
    return x, list(doc.get("y") or [c for c, k in kinds.items() if k == "number" and c != x and c not in skip][:1])


def _columns(doc: dict, table: Table) -> tuple[str, list[str]]:
    """The columns that order the rows and that are drawn. `unsure` says when somebody has to name them."""
    if "sha256" in doc:  # a picture that was kept draws what it drew
        return _kept(doc, table) or _drew(doc, table)[0]
    x, y = _default(doc, table, places_of(table)[0], (*_ORDERS, "time_period", "time period", "timeperiod"))
    if "y" not in doc and y and doc["kind"] not in PLACES and y[0] not in (begun := _begun(doc, table, x)) and len(begun) == 1:
        y = list(begun)
    return x, y


def _drew(doc: dict, table: Table) -> tuple[tuple[str, list[str]], tuple[str, list[str]]]:
    """What a kept document without names of columns can have been drawn from. Versions differed in whether a column that is
    called after a place could be the first that fits."""
    called = [c for c in table.columns if table.kind(c) == "number" and is_place(c)]
    first, (x, y) = _default(doc, table, ()), _default(doc, table, called)
    refused = ("x" not in doc and x in called) or (table.kind(x) == "text" if doc["kind"] in PLACES else not y)
    return first, first if refused else (x, y)


def _kept(doc: dict, table: Table) -> tuple[str, list[str]] | None:
    """What a kept document was drawn from: the same in every version, or the one whose column the title names. None when
    neither tells."""
    first, later = _drew(doc, table)
    if first == later:
        return first
    both = {*first[1], *later[1]} if first[1] != later[1] else set()
    title = str(doc.get("title", "")).lower()  # "v by lat" may name both
    named = both and (
        _named(doc, table, later[0]) | {c for c in both if re.search(rf"(?<!\w){re.escape(c.lower())}(?!\w)", title)}
    )
    named = named & both
    return next((d for d in (first, later) if named and named == set(d[1])), None)


def _words_of(name: str) -> str:
    """A name as it is read, however it is written: birthRate, birth_rate and birth-rate are one."""
    name = unicodedata.normalize("NFC", name)
    return " ".join(re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=\d)(?=[A-Z][a-z])|[_.\u2010-\u2014-]", " ", name).split())


def _named(doc: dict, table: Table, x: str) -> set[str]:
    """The columns of numbers a title names. What it says word for word counts before a name that is only like it: first the
    whole names ("births in towns" is no "births"), also in another order ("the max temp" for "temp (max)"), then the ones
    without their brackets ("wind" for "wind (knots)"), then one for many (death, deaths)."""
    raw = str(doc.get("title", "")).strip()
    title, out = _words_of(raw), set()
    able = [c for c in table.columns if c != x and table.kind(c) == "number"]
    if raw in able:
        return {raw}
    full: dict[str, set[str]] = {}
    for c in able:
        full.setdefault(_words_of(c), set()).add(c)
    if one := next((cs for n, cs in full.items() if n.lower() == title.lower()), None):
        return set(one)
    short: dict[str, set[str]] = {}
    for c in able:
        name = _words_of(_BRACKETS.sub("", c))
        if name and name not in full:
            short.setdefault(name, set()).add(c)

    if one := next((cs for n, cs in short.items() if n.lower() == title.lower()), None):
        return set(one)

    def take(names: dict[str, set[str]], find: Callable[[str, str], tuple[int, int] | None]) -> None:
        nonlocal title
        for name in sorted((n for n in names if len(n) > 1 or _NO_SPACES.search(n)), key=lambda n: (-len(n), n)):
            while at := find(name, title):
                out.update(names[name])
                title = f"{title[: at[0]]}\n{title[at[1] :]}"

    take(full, lambda n, text: _said_at(n, text) or _said_near(n, text))
    take(short, _said_at)
    take({**short, **full}, lambda n, text: _said_at(n, text, True))
    return out


_COUNTS = set(  # a name that begins with one of these does not say yet what it is of
    "a an the of in top bottom net gross other first last year years month months week weeks day days quarter quarters time season number numbers count total totals sum share rate ratio percent percentage average mean median value values amount level change "
    "max min maximum minimum highest lowest new all no per".split()
)


def _begun(doc: dict, table: Table, x: str, beside: bool = False) -> dict[str, str]:
    """The columns whose names begin with what the title says, when it names none in full: "Deaths are falling" for "deaths per
    1000 people". Column -> the words the title has of it; the longest beginning counts. ``beside``: also when it names others
    in full, from what it says besides them."""
    title, out, most = _words_of(str(doc.get("title", ""))), {}, 0
    if (whole := _named(doc, table, x)) and not beside:
        return {}
    for c in whole:
        for name in (_words_of(c), _words_of(_BRACKETS.sub("", c))):
            while name and (at := _said_at(name, title, True)):
                title = f"{title[: at[0]]}\n{title[at[1] :]}"
    small = {w.lower().rstrip("s") for name in (x, *MONTHS) for w in _words_of(name).split()}

    def says(w: str) -> bool:
        """Whether a word names a thing: "is", "on", "not", a year or what the rows are called do not."""
        b = w.lower()
        if len(w) < 2 or w[0].isdigit() or b in _COUNTS or b.rstrip("s") in small:
            return False
        return not is_function(b) or (w.isupper() and re.search(rf"(?<!\w){re.escape(w)}(?!\w)", title) is not None)  # US, IT

    for c in table.columns:
        if c == x or table.kind(c) != "number" or any(c in cs for cs in places_of(table)):
            continue
        words = _words_of(_BRACKETS.sub("", c)).split()
        for k in range(len(words) - 1, 0, -1):
            said = " ".join(words[:k])
            if any(map(says, words[:k])) and _said_at(said, title, True):
                out[c], most = said, max(most, k)
                break
    return {c: said for c, said in out.items() if len(said.split()) == most}


_BRACKETS = re.compile(r"\s*[(\[][^()\[\]]*[)\]]\s*$")
_NO_SPACES = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")  # Chinese and Japanese put none between words


def _said_at(name: str, text: str, many: bool = False) -> tuple[int, int] | None:
    """Where a name stands in a text (``many``: death for deaths too); a short one ("US") is written as it is."""
    stem = re.escape(name[:-1] if many and re.search(r"\w{3}[^\Wsui]s$", name) else name) + ("s?" if many else "")
    bounds = ("", "") if _NO_SPACES.search(name) else (r"(?<!\w)", r"(?!\w)")
    m = re.search(f"{bounds[0]}{stem}{bounds[1]}", text, re.IGNORECASE if len(name) > 2 else 0)
    return m.span() if m else None


def _said_near(name: str, text: str) -> tuple[int, int] | None:
    """Where the words of a name stand together in another order, with one more between them at most: GDP in EUR."""
    want = {w.lower() for w in re.findall(r"\w+", name)}
    words = list(re.finditer(r"\w+", text))
    for k in range(len(words) if len(want) > 1 else 0):
        for some in (words[k : k + len(want)], words[k : k + len(want) + 1]):
            if want <= {m[0].lower() for m in some}:
                return some[0].start(), some[-1].end()
    return None


def _can_be(table: Table, c: str) -> str:
    return f"the column {c!r} of {table.name} can be a {axis(c)[0]} or something else"


def unordered(doc: dict, table: Table) -> str:
    """Why nobody can tell which column orders the rows; empty when one is named, or sure."""
    x, _ = _columns(doc, table)
    sure, unsure_ = places_of(table)
    if "x" in doc or x not in sure | unsure_:
        return ""
    if x in sure:
        return f"{table.name} has no year, date or name that orders the rows. Name it as x"
    return f"{_can_be(table, x)}. Name the column that orders the rows as x"


def unsure(doc: dict, table: Table) -> str:
    """What has to be answered before a column that nobody named is taken; empty when it is sure."""
    if "sha256" in doc:
        if _kept(doc, table) is not None:
            return ""
        (x, y), (x2, y2) = _drew(doc, table)
        same = y == y2
        both = (x, x2) if same else (y[0], y2[0])
        return (
            f"this picture was kept without the names of its columns, and can have shown {both[0]!r} or {both[1]!r}. "
            f"Name the column that {'orders the rows as x' if same else 'is drawn as y'}"
        )
    if ask := unordered(doc, table):
        return ask
    x, y = _columns(doc, table)
    if "y" in doc or doc["kind"] in PLACES or not y:
        return ""
    if (named := _named(doc, table, x)) and y[0] not in named:
        return _other(table, named, y[0])
    if alike := [c for c in table.columns if c in named and c != y[0] and _BRACKETS.sub("", c) == _BRACKETS.sub("", y[0])]:
        return f"the title can name {' or '.join(repr(c) for c in (y[0], *alike))}. Name the column to draw as y"
    begun = _begun(doc, table, x)
    if alike := [c for c in begun if c != y[0] and (y[0] not in begun or begun[c].lower() == begun[y[0]].lower())]:
        return (
            f"the title can name {' or '.join(repr(c) for c in begun if c == y[0] or c in alike)}. Name the column to draw as y"
        )
    if doc["kind"] == "lines" and len(named := named | set(_begun(doc, table, x, True))) > 1:
        return f"the title names {listed([repr(c) for c in table.columns if c in named])}. Name the lines to draw as y"
    others = [c for c in table.columns if table.kind(c) == "number" and c not in (x, y[0]) and c not in places_of(table)[0]]
    if y[0] in places_of(table)[1] and others and not named:
        return f"{_can_be(table, y[0])}. Name the one to draw as y: {', '.join([y[0], *others][:8])}"
    return ""


def _other(table: Table, named: set[str], drawn: str) -> str:
    one = next(c for c in table.columns if c in named)
    return f"the title names the column {one!r}, and without a name {drawn!r} would be drawn. Name the column to draw as y"


def settled(doc: dict, table: Table) -> dict:
    """A document that can be drawn, with the names of the columns it is drawn from: another version of Rushes, which may
    choose otherwise, draws the same ones."""
    table = table.told(doc.get("decimal"), doc.get("letters"))
    x, y = _columns(doc, table)
    out = {**doc, "x": x, **({"y": y} if y else {})}
    if doc["kind"] in PLACES:
        out |= {k: c for k, c in zip(("lat", "lon"), _whereabouts(doc, table)) if c}
    return out


def _whereabouts(doc: dict, table: Table) -> tuple[str, str]:
    """The columns of latitude and longitude: the named ones, or the ones that are called so."""

    def find(key: str, names: tuple[str, ...]) -> str:
        if key in doc:
            return doc[key]
        return next((c for c in table.columns if c.strip().lower() in names), "")

    return find("lat", WHERE["latitude"]), find("lon", WHERE["longitude"])


_KM = re.compile(r"(?<![a-z])(?:km|kilomet(?:re|er)s?)(?![a-z/])", re.IGNORECASE)
_NO_KM = re.compile(
    r"(?<![a-z])(?:mi|miles?|nm|nmi|nautical|m|met(?:re|er)s?|ft|feet|yards?|kn|knots|diameter|width|across|\d+\s*km)(?![a-z])",
    re.IGNORECASE,
)


def _wrong_places(doc: dict, table: Table) -> list[str]:
    if doc["kind"] not in PLACES:
        extra = [k for k in ("lat", "lon", "name", "reach", "stay", "trail") if k in doc]
        return [f"{doc['kind']} has no {extra[0]}"] if extra else []
    found = []
    for name, c, most in zip(("latitude", "longitude"), _whereabouts(doc, table), (90, 180)):
        if not c or c not in table.columns:
            found.append(f"{table.name} has no column of the {name}" + (f" called {c!r}" if c else ". Name it"))
        elif (unit := table.column(c).unit.strip(" \u00b0")) and unit.upper() in SIDES[name][0] and (
            far := [r for r in range(len(table.rows)) if abs(table.number(r, c) or 0.0) > most]
        ):  # fmt: skip
            found.append(f"{table.line(*far)}: the {name} {table.text(far[0], c)} is not on the globe")
        elif unit and (odd := [r for r in range(len(table.rows)) if (table.number(r, c) or 0.0) < 0]) and unit.upper() in "NE":
            found.append(
                f"{table.line(*odd)}: {table.text(odd[0], c)!r} in the column {c!r} has a minus and a letter that says the other side"
            )
        elif unit:  # a letter for the side of the globe that was not understood
            found.append(f"the {name} in {table.name} has {unit!r} beside it. Write places south and west of zero with a minus")
        elif bad := [r for r in range(len(table.rows)) if (v := table.number(r, c)) is not None and abs(v) > most]:
            found.append(f"{table.line(*bad)}: the {name} {table.text(bad[0], c)} is not on the globe")
    if lines := [
        f for f in found if f.startswith(("Line ", "Lines "))
    ]:  # the other column was only not understood because of these
        return lines
    if doc["kind"] == "globe" and len(doc.get("marks", [])) > 1:
        found.append("globe points out one place, on which it comes to rest")
    if (c := doc.get("reach")) is not None:
        if doc["kind"] != "globe":
            found.append("only a globe shows how far something reaches")
        elif c not in table.columns or table.kind(c) != "number":
            found.append(f"{table.name} has no column of numbers called {c!r}")
        elif (unit := table.column(c).unit.strip().lower()) != "km" and (unit or not _KM.search(c) or _NO_KM.search(c)):
            found.append(
                f"a reach is counted in km from the middle, and the column {c!r} "
                + (f"has {unit}" if unit else "does not say so")
                + '. Work it out in km, and call the column "reach (km)"'
            )
        elif any(not 0 <= (table.number(r, c) or 0.0) <= REACH_MOST for r in range(len(table.rows))):
            found.append(f"a reach is a distance from 0 to {REACH_MOST:,} km")
    if "name" in doc and doc["name"] not in table.columns:
        found.append(f"{table.name} has no column {doc['name']!r}")
    return found


def unit_of(doc: dict, column: str, y: Sequence[str]) -> str | None:
    """The unit the document gives a column, or None when it leaves that to the file."""
    if isinstance(unit := doc.get("unit"), list):
        unit = unit[y.index(column)] if column in y and len(unit) == len(y) else ""
        return unit if unit.strip() else None
    return unit


# what a column can be counted in, as people write it behind (or before) its name
_COUNTED = {
    "\u00b0c": "\u00b0c", "celsius": "\u00b0c", "degc": "\u00b0c", "\u2103": "\u00b0c", "\u00b0f": "\u00b0f", "fahrenheit": "\u00b0f", "degf": "\u00b0f", "\u2109": "\u00b0f", "kelvin": "kelvin",
    "%": "%", "percent": "%", "pct": "%", "\u2030": "\u2030", "ppm": "ppm", "ppb": "ppb", "$": "$", "usd": "$", "us$": "$", "dollar": "$", "dollars": "$", "\u20ac": "\u20ac", "eur": "\u20ac", "euro": "\u20ac",
    "euros": "\u20ac", "\u00a3": "\u00a3", "gbp": "\u00a3", "pounds": "\u00a3", "\u00a5": "\u00a5", "jpy": "\u00a5", "yen": "\u00a5", "chf": "chf", "sek": "sek", "nok": "nok", "dkk": "dkk", "pln": "pln", "inr": "\u20b9", "\u20b9": "\u20b9",
    "mm": "mm", "millimetres": "mm", "millimeters": "mm", "cm": "cm", "centimetres": "cm", "centimeters": "cm", "km": "km", "kilometres": "km", "kilometers": "km", "metres": "m", "meters": "m", "metre": "m",
    "miles": "mi", "mile": "mi", "mi": "mi", "inches": "in", "inch": "in", "feet": "ft", "ft": "ft", "\u00b5g": "\u00b5g", "\u03bcg": "\u00b5g", "ug": "\u00b5g", "mg": "mg", "kg": "kg", "kilograms": "kg", "tons": "t", "tonnes": "t", "ton": "t", "tonne": "t", "mt": "Mt", "gt": "Gt", "kt": "kt",
    "lb": "lb", "lbs": "lb", "km/h": "km/h", "kph": "km/h", "kmh": "km/h", "mph": "mph", "m/s": "m/s", "knots": "kn", "knot": "kn", "kn": "kn", "kwh": "kWh", "mwh": "MWh", "gwh": "GWh", "twh": "TWh", "kw": "kW", "mw": "MW", "gw": "GW",
    "kj": "kJ", "mj": "MJ", "kcal": "kcal", "hpa": "hPa", "mbar": "hPa", "kpa": "kPa", "pa": "Pa", "bar": "bar", "km\u00b2": "km\u00b2", "km2": "km\u00b2", "m\u00b2": "m\u00b2", "m2": "m\u00b2", "m\u00b3": "m\u00b3", "m3": "m\u00b3",
    "hours": "h", "hour": "h", "minutes": "min", "minute": "min", "seconds": "s", "second": "s", "litres": "l", "liters": "l", "mmhg": "mmHg",
    "thousand": "thousand", "thousands": "thousand", "million": "million", "millions": "million", "mio": "million", "mn": "million", "billion": "billion", "billions": "billion", "bn": "billion",
}  # fmt: skip
_IN_BRACKETS = {
    "m": "m",
    "g": "g",
    "t": "t",
    "l": "l",
    "h": "h",
    "s": "s",
    "c": "\u00b0c",
    "f": "\u00b0f",
    "k": "k",
    "in": "in",
    "min": "min",
    "ha": "ha",
    "ml": "ml",
    "ms": "ms",
    "db": "db",
}
_SHARES = {
    "m\u00b3",
    "m3",
    "l",
    "per",
    "/",
    "day",
    "week",
    "month",
    "year",
    "person",
    "capita",
    "head",
    "hour",
    "h",
    "s",
    "second",
    "a",
    "of",
    "gdp",
    "total",
    "km\u00b2",
    "km2",
    "m\u00b2",
    "m2",
    "km",
    "kg",
    "ha",
    "inhabitant",
    "inhabitants",
    "people",
}


def _counted(text: str, bracket: bool = False) -> str:
    """One spelling of a unit, or nothing when the words are no unit: "deg C" and "Celsius" are one, "male" is none."""
    text = re.sub(r"(?i)\bparts per (million|billion)\b", lambda m: f"pp{m[1][0].lower()}", text)
    text = re.sub(r"(?i)\bdeg(?:rees?)?\.?\s*([cf])\b", "\u00b0\\1", re.sub(r"\u00b0\s+", "\u00b0", text.strip(" .")))
    if m := re.fullmatch(r"(?i)(k|m|mn|bn|t)\s?(eur|usd|gbp|chf|\u20ac|\$|\u00a3)", text):  # kEUR
        size = {"k": "thousand", "t": "thousand", "m": "million", "mn": "million", "bn": "billion"}[m[1].lower()]
        return " ".join(sorted([size, _COUNTED[m[2].lower()]]))
    one = {**_COUNTED, **(_IN_BRACKETS if bracket else {})}

    def word(w: str) -> str:
        got = one.get(w.lower(), "")
        if got and w[:1].lower() == "m" and w not in one and w.lower() not in ("mio", "mn") and len(w) <= 3 and got[:1] != w[:1]:
            return w  # mW is no MW, and Mm no mm
        return got

    if whole := word(text):
        return whole
    parts = [w for w in re.split(r"\s+|(/)", text) if w]
    first = next((k for k, w in enumerate(parts) if w.lower() in ("/", "per", "of")), len(parts))
    head = [word(w) for w in parts[:first] if w.lower() != "in"]
    if not head or not all(head) or any(w.lower() not in _SHARES for w in parts[first:]):
        return ""
    return " ".join([*sorted(head), *("per" if w == "/" else w.lower() for w in parts[first:])])


def is_unit(text: str) -> bool:
    return bool(_counted(text, True))


def _own_unit(table: Table, column: str) -> str:
    """What the file says a column is counted in: beside its values, or in its name: "rain (mm)", "price EUR", "temp_c"."""
    col = table.column(column)
    if unit := (col.before + col.unit).strip():
        return unit
    if (m := re.search(r"[(\[]([^()\[\]]{1,24})[)\]]\s*((?:per|/)\s*\w+)?\s*$", column)) and _counted(
        said := f"{m[1]} {m[2] or ''}".strip(), True
    ):
        return said
    if re.search(r"(?i)temp\w*[_ ][cf]$", column):
        return f"\u00b0{column[-1].upper()}"
    words = re.sub(r"_|,", " ", re.sub(r"(?<=[a-z])(?=[A-Z]{2,}$)", " ", column)).split()
    if _counted(" ".join(words)):  # "parts per million"
        return " ".join(words)
    if m := re.search(r"(?i)\bper\s+[\d,.]+$", column):
        return m[0]
    if any(w.lower() in ("per", "/") for w in words):
        return ""  # "price per kg" is counted in no kg
    for some in (words[-2:], words[-1:], words[:1]) if len(words) > 1 else ():
        if len(some) < len(words) and _counted(said := re.sub(r"(?i)^in ", "", " ".join(some))):
            return said
    return ""


def _one_unit(own: str, given: str) -> bool:
    """Whether two ways to write a unit mean the same. What nobody knows has to be written the same."""
    a, b = (_counted(v, True) for v in (own, given))
    return a == b if a and b else re.sub(r"[\s.]", "", own) == re.sub(r"[\s.]", "", given)


def has_unit(table: Table, column: str) -> bool:
    return bool(_own_unit(table, column))


def unit_said(table: Table, column: str, unit: str) -> bool:
    """Whether a unit is the one the file gives a column."""
    own = _own_unit(table, column)
    return not unit.strip() or bool(own) and _one_unit(own, unit)


def _wrong_unit(doc: dict, table: Table, y: Sequence[str]) -> list[str]:
    """A unit that is not the one of the column, or one that would be written on every line without anybody having said so."""
    if (given := doc.get("unit")) is None:
        return []
    if isinstance(given, list) and len(given) != len(y):
        return [f"unit names {len(given)}, and {len(y)} column{'s are' if len(y) != 1 else ' is'} drawn. Give one for each"]
    if odd := next(
        (
            u
            for u in ([given] if isinstance(given, str) else given)
            if re.search(r"(?<![^\W\d_])\d|^\s*[+\-\u2212.,eE]\d|^[.,\-\u2212+]", u)
        ),
        "",
    ):
        return [f"the unit {odd.strip()!r} has figures or signs that would change the value beside it"]
    own = {c: _own_unit(table, c) for c in y}
    for c in y:
        if own[c] and (said := unit_of(doc, c, y)) is not None and not _one_unit(own[c], said):
            return [f"the column {c!r} is counted in {own[c]}, not in {said.strip()!r}. Leave the unit out, or correct it"]
    if isinstance(given, str) and len(y) > 1 and not all(own.values()):
        each = ", ".join(repr(given) if n == 0 else '" ..."' for n in range(len(y))).replace("'", '"')
        return [
            f'the unit {given.strip()!r} would stand beside every line. Give one for each of {", ".join(y)}: "unit": [{each}]'
        ]
    return []


def same(table: Table, row: int, column: str, x: Any) -> bool:
    """Whether a row's x is the one that was named: 2023, "2023" and "2023.0" are the same year."""
    cell = table.text(row, column)
    if str(x).strip().lower() == cell.lower():
        return True
    if table.kind(column) == "date":
        return str(x).strip().lower() == table.column(column).names[row].lower() or cell.startswith(str(x).strip() + " ")
    try:
        return table.number(row, column) == float(x)
    except (TypeError, ValueError, OverflowError):
        return False


_NUMBER = r"(?:\d+(?:[.,]\d+)*|[.,]\d+)(?:[Ee][+-]?\d{1,3})?"
_SIGN = r"(?<![^\s(\[{:])[+−–-]"
_FALL = r"\b(?:down|fell|fall(?:s|en|ing)?|drop(?:s|ped|ping)?|lost|loss|declines?|declined|decreases?|decreased|lower|minus|negative)\b"


def figures(text: str, *, title: bool = False) -> list[set[float]]:
    """Each figure with its possible readings. The 2 of CO2 is part of a name."""
    out = []
    sign = _SIGN + (r"(?=\d)" if title else "")
    for m in re.finditer(rf"(?<![^\W\d_])({sign})?{_NUMBER}", text):
        if c := cell(m[0]):
            values = {float(c.point), float(c.comma)}
            if title and not m[1]:
                left, right = text[: m.start()], text[m.end() :]
                if re.search(rf"{_FALL}(?:\s+(?:by|of))?\s+$", left, re.I) or re.match(rf"(%| percent)?\s+{_FALL}", right, re.I):
                    values |= {-v for v in values}
            out.append(values)
        else:
            out += [{float(v)} for v in re.findall(r"[-+]?\d+", m[0].replace("−", "-"))]
    return out


def _all(texts: Iterable[str]) -> set[float]:
    return {v for t in texts for f in figures(t) for v in f}


def spoken(words: Sequence[Y.Word]) -> set[float]:
    out: set[float] = set()
    for i, w in enumerate(words):
        a = Y.amount(words, i)
        if a and a.below:
            out |= {-a.value, -a.size}
            continue
        out |= _all([w.text])
        if year := Y._year(words, i):  # noqa: SLF001
            out.add(float(year.value))
        if a:
            out |= {a.value, a.size}
    return out


def in_file(table: Table, columns: Iterable[str]) -> set[float]:
    """The numbers of these columns as they were read, and the ones inside their names and dates."""
    out: set[float] = set()
    for c in columns:
        col = table.column(c)
        out |= {v for v in col.values if v is not None}
        if col.kind != "number":
            out |= _all(col.names) | _all(table.text(r, c) for r in range(len(table.rows)))
    return out


def question(table: Table, column: str) -> str:
    """What has to be answered before a column can be shown; empty when it was surely read."""
    if (ask := table.column(column).ask) is None:
        return ""
    return (
        f'Line {ask["line"]} of {table.name} says "{ask["text"]}". Its {ask["cell"]} can be {ask["point"]} or {ask["comma"]}, and nothing '
        f'in the file settles it. Say which mark has the decimals: "decimal": "." reads {ask["point"]}, "decimal": "," reads {ask["comma"]}'
    )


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
    table = table.told(doc.get("decimal"), doc.get("letters"))
    x, y = _columns(doc, table)
    if missing := [c for c in (x, *y) if c not in table.columns]:
        return [f"{table.name} has no column {c!r}. It has {', '.join(table.columns[:12])}" for c in missing]
    if ask := unsure(doc, table):
        return [ask]
    used = [
        c
        for c in dict.fromkeys((x, *y, *(_whereabouts(doc, table) if doc["kind"] in PLACES else ()), doc.get("reach", "")))
        if c in table.columns
    ]
    if asks := [q for c in used if (q := question(table, c))]:
        return asks[:1]
    if ask := spelling(doc, table, x, y):
        return [ask]
    if found := _wrong_places(doc, table):
        return found
    if not y and doc["kind"] not in PLACES:
        return [
            f"{table.name} has no column of numbers to draw"
            + (" besides its places. Name one as y" if places_of(table)[0] else "")
        ]
    if side := next((q for c in (x, *y) if (q := _side_or_unit(table, c))), ""):
        return [side]
    found = [
        f"the column {c!r} holds no numbers" + "".join(f" ({w})" for w in list(table.column(c).bad.values())[:1])
        for c in y if table.kind(c) != "number"
    ]  # fmt: skip
    if len(y) > 1 and doc["kind"] != "lines":
        found.append(f"{doc['kind']} draws one column, not {len(y)}")
    found += _wrong_unit(doc, table, y)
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
    columns = [c for c in (x, *y, doc.get("name"), doc.get("reach")) if c]
    known = in_file(table, columns) | _all(columns)
    for part in re.split(r"(?<=[\d%])\s*(?:[,;|/&]|\band\b)(?=\s|[\w ]+[:=])", doc["title"], flags=re.I):
        amounts = figures(part, title=True)
        if odd := next((v for v in amounts if not v & known), None):
            return [*found, f"the title says {max(odd):g}, which is missing from the table"]
        if y and (pair := re.fullmatch(rf"(.+?)\s*[:=]\s*[+−–-]?{_NUMBER}%?\.?", part.strip())):
            for r in range(len(table.rows)):
                if same(table, r, x, pair[1]) and not amounts[-1].intersection(table.number(r, c) for c in y):
                    return [*found, f"the title gives the wrong value for {pair[1]}"]
    known |= spoken(words)
    texts = [("note", doc.get("note", ""), None), *(("label", m.get("label", ""), m.get("k")) for m in [*s.marks, *s.groups])]
    for name, text, k in texts:
        for choices in figures(text):
            if not choices & known:
                found.append(f"the {name} says {min(choices):g}, which is neither in the file nor said here")
                break
            if k is not None and not choices.intersection(s.value(k, c) for c in [x, *y]):
                if any(-v == s.value(k, c) or v in table.column(c).values for c in y for v in choices):
                    found.append(f"the {name} gives the wrong value for {s.names[k]}")
                    break
    return found[:8]


def _side_or_unit(table: Table, c: str) -> str:
    """The question whether a letter beside the numbers of a place is its side (78w) or a unit (30 s)."""
    col = table.column(c)
    unit = col.unit.strip(" \u00b0")
    if table.kind(c) != "number" or not unit or not is_place(c) or _is_measured(c):
        return ""
    for key, (sides, most) in SIDES.items():
        if axis(c)[0] == key and unit.upper() in sides and all(v is None or abs(v) <= most for v in col.values):
            return (
                f"the column {c!r} has {unit!r} beside its numbers, which can be a side of the globe or a unit. Write places south "
                "and west of zero with a minus, or give the column a name that says what it counts"
            )
    return ""


def spelling(doc: dict, table: Table, x: str, y: list[str]) -> str:
    """The question which letters an old file has, when a name that is shown depends on it."""
    shown = [c for c in (x, doc.get("name", "")) if c in table.columns and table.kind(c) == "text"]
    if not (ways := table.spelled([*shown, *(y if doc["kind"] == "lines" else [])])):
        return ""
    each = ", ".join(f'"letters": "{page}" reads {word!r}' for page, word in ways.items())
    return (
        f"An old kind of letters is used in {table.name}, and a name can be read in several ways. Say which one is right: {each}"
    )


def resolve(doc: dict, table: Table) -> Series:
    """The rows the document names. ``ValueError`` says which one is not there, or cannot be read."""
    table = table.told(doc.get("decimal"), doc.get("letters"))
    x, y = _columns(doc, table)
    col, spots = table.column(x), doc["kind"] in PLACES
    kind = col.kind
    lat, lon = _whereabouts(doc, table) if spots else ("", "")
    needed = [*y, lat, lon, *([doc["reach"]] if "reach" in doc else [])] if spots else y
    if ask := next((q for c in dict.fromkeys((x, *needed)) if (q := question(table, c))), ""):
        raise ValueError(ask)
    if spots and kind == "text":
        raise ValueError(f"the column {x!r} is no year and no date. Write dates as 2012-10-29")
    # a row that says something and has no place among the others is never passed over
    rows, lost_x = [], []
    for r in range(len(table.rows)):
        p, named = col.places[r], bool(table.text(r, x)) if kind == "text" else col.places[r] is not None
        if named and p is not None:
            rows.append((p, r))
        elif any(table.number(r, c) is not None for c in needed) or _says(table, r, x):
            if r in col.bad:
                raise ValueError(_each(col.bad, [r for r in range(len(table.rows)) if r in col.bad]))
            lost_x.append(r)
    if lost_x:
        is_, has = ("is", "has") if len(lost_x) == 1 else ("are", "have")
        raise ValueError(f"{table.line(*lost_x)} {is_} filled in, but {has} nothing in the column {x!r}")
    if kind == "number" and (again := turns(x, [table.number(r, x) or 0.0 for _, r in rows])):
        year = (
            ", or write the year with each: 2021-W52, 2021-12, 2021-12-31 or 2021-12-31 23:00"
            if comes_again(x)
            else " in the file"
        )
        raise ValueError(
            f"the rows are not in the order of the column {x!r} ({again[0]:g}, then {again[1]:g}), and which came first is not "
            f"said. Sort them{year}"
        )
    if kind != "text":
        rows.sort(key=lambda q: q[0])

    def called_so(what: Any, name: str, called: str = "") -> list[int]:
        got = [k for k, (_, r) in enumerate(rows) if same(table, r, x, what)]
        if called and doc.get("name"):
            got = [k for k in got if called.lower() in table.text(rows[k][1], doc["name"]).lower()]
        if not got:
            raise ValueError(f"{name}: there is no row {what!r}{f' called {called!r}' if called else ''} in the column {x!r}")
        return got

    first = called_so(doc["from"], "from")[0] if "from" in doc else 0
    last = called_so(doc["to"], "to")[-1] if "to" in doc else len(rows) - 1
    if last < first:
        raise ValueError(f"{doc['from']} comes after {doc['to']}")
    for c in needed:
        if wrong := sorted(r for _, r in rows[first : last + 1] if r in table.column(c).bad):
            raise ValueError(_each(table.column(c).bad, wrong))
    if spots and (lost := _left_out(table, [r for _, r in rows[first : last + 1]], x, (*dict.fromkeys((lat, lon, *needed)),))):
        raise ValueError(lost)
    full = [(all if spots else any)(table.number(r, c) is not None for c in needed) for _, r in rows]
    kept = [k for k in range(first, last + 1) if full[k]]
    if kind == "text" and kept:  # a line stays open above a name; anywhere else the name would only be missing
        empty = [
            rows[k][1] for k in range(first, last + 1)
            if not full[k] and not (doc["kind"] == "lines" and kept[0] < k < kept[-1])
        ]  # fmt: skip
        if empty:
            raise ValueError(
                f"{_nothing(table, empty, y[0])} {listed([repr(table.text(r, x)) for r in empty])}. "
                f"Write it there, or take the line{'s' * (len(empty) > 1)} out"
            )
    if spots and y and (most := max((table.number(rows[k][1], y[0]) or 0.0 for k in kept), default=0.0)):
        size = {rows[k][1]: table.number(rows[k][1], y[0]) or 0.0 for k in kept}
        if small := [r for r, v in size.items() if 0 <= v < most / 1200]:  # less than a unit of the page wide
            has = "has" if len(small) == 1 else "have"
            what = listed(sorted({f"{size[r]:g}" for r in small}, key=float), 6)
            raise ValueError(
                f"{table.line(*sorted(small))} {has} {what} in the column {y[0]!r}, and a dot of that size cannot be seen beside the "
                f"largest. Take the line{'s' * (len(small) > 1)} out, or leave {y[0]!r} out of the picture"
            )
    if kind == "text" and doc["kind"] in ("record", "lines") and backwards([table.text(rows[k][1], x) for k in kept]):
        raise ValueError(f"the rows of {table.name} run from new to old. Sort them, or write dates as 2012-10-29")
    if (
        kind == "text"
        and doc["kind"] in ("record", "lines", "averages")
        and (why := unsorted([table.text(rows[k][1], x) for k in kept], x))
    ):
        raise ValueError(why)
    places = [col.places[r] or 0.0 for r in sorted(rows[k][1] for k in kept)]
    if kind == "number" and not spots and table.decimals(x) and places not in (sorted(places), sorted(places, reverse=True)):
        raise ValueError(f"the rows are not in the order of the column {x!r}. If these are days, write them as 2012-11-30")
    if len(kept) > MOST_DRAWN[doc["kind"]]:
        raise ValueError(
            f"{len(kept):,} rows are too many for one picture. Show a part of them (from, to), at most {MOST_DRAWN[doc['kind']]:,}"
        )
    if not kept:
        raise ValueError("there is no value in these rows")
    if doc["kind"] == "lines":  # a line stays open where nothing was measured
        kept = list(range(kept[0], kept[-1] + 1))
    s = Series(
        table, x, y, [rows[k][1] for k in kept], [rows[k][0] for k in kept], [col.names[rows[k][1]] for k in kept],
        None if doc.get("decimals") is None else int(doc["decimals"]), lat, lon, doc.get("reach", ""),
    )  # fmt: skip
    if kind == "date" and not spots and len(set(s.names)) < len(s.names):  # several in a day: with their hour
        s.names = [f"{n}, {round(a % 1 * 1440) // 60:02d}:{round(a % 1 * 1440) % 60:02d}" for n, a in zip(s.names, s.at)]
    said = [m["t"] for m in [*doc.get("marks", []), *doc.get("groups", [])] if "t" in m]
    if len(set(said)) < len(said):
        raise ValueError("two things are pointed out on the same word. Give each one its own")
    for m in doc.get("marks", []):
        got = called_so(m["x"], "marks", m.get("name", ""))
        if not (there := [kept.index(k) for k in got if k in kept]):
            shown = any(first <= k <= last for k in got)
            raise ValueError(f"marks: {m['x']} {'has no value' if shown else 'is not among the rows that are shown'}")
        if len(there) > 1:  # which of them is meant is for somebody to say
            by = doc.get("name") or next((c for c in table.columns if c != x and table.kind(c) == "text"), "")
            rows_ = ", ".join(table.text(s.rows[k], by) if by else str(s.value(k, y[0] if y else lat)) for k in there[:4])
            how = (
                "a part of its name"
                if doc.get("name")
                else f"the column of the names as name ({by!r}), and a part of the one"
                if by
                else "its full date"
            )
            raise ValueError(f"marks: {len(there)} rows are called {m['x']}: {rows_}. Say which one with {how}")
        s.marks.append({**m, "k": there[0]})
    for g in doc.get("groups", []):
        a, b = called_so(g["from"], "groups")[0], called_so(g["to"], "groups")[-1]
        if a < first or b > last:
            raise ValueError(f"the average from {g['from']} to {g['to']} includes rows outside the picture")
        mine = [n for n, k in enumerate(kept) if a <= k <= b and s.value(n) is not None]
        if not mine:
            raise ValueError(f"groups: there is no value from {g['from']} to {g['to']}")
        names = (col.names[rows[a][1]], col.names[rows[b][1]])
        s.groups.append({"rows": mine, "names": names, "mean": average(s, mine), "label": g.get("label", "")})
    return s


def _each(bad: dict[int, str], rows: Sequence[int]) -> str:
    """What is wrong with each of these rows; of many, the first three and how many there are."""
    more = f"; and {len(rows) - 3} more like these" if len(rows) > 3 else ""
    return "; ".join(bad[r] for r in rows[:3]) + more


def _nothing(table: Table, rows: Sequence[int], column: str) -> str:
    has = "has" if len(rows) == 1 else "have"
    return f"{table.line(*rows)} {has} nothing in the column {column!r}, and the picture would leave out"


def _says(table: Table, r: int, x: str) -> bool:
    """Whether a row has anything beside its year."""
    return not all(gap(table.text(r, c)) for c in table.columns if c != x)


def _left_out(table: Table, rows: Sequence[int], x: str, needed: Sequence[str]) -> str:
    """Why rows of a map would not be seen on it, first for want of a place (``needed``: its two columns come first). One that
    has nothing beside its year says nothing."""
    said, found = sorted(r for r in rows if _says(table, r, x)), []
    for n, c in enumerate(needed):
        if lost := [r for r in said if table.number(r, c) is None]:
            gone = set(lost)
            said = [r for r in said if r not in gone]
            some = len(lost) > 1
            line = f"take the line{'s' * some} out"
            fix = f"or {line}" if n < 2 else f"{line}, or leave {c!r} out of the picture"
            found.append(f"{_nothing(table, lost, c)} {'these places' if some else 'this place'}. Write it there, {fix}")
    return "; ".join(found)


_YEAR = re.compile(r"(?<!\d)(1[5-9]\d\d|20\d\d)(?!\d)")


def _keys(cell_: str) -> list[tuple[int, ...]]:
    """When a row could be that has no date Rushes knows: year, then month or half, in each order people write them."""
    year = _YEAR.search(cell_)
    rest = [int(v) for v in re.findall(r"\d+", _YEAR.sub(" ", cell_))]
    word = next((k for w in re.findall(r"[^\W\d_]{3,}", cell_) if (k := month_of(w))), 0)
    y = int(year[1]) if year else 0
    if not year and rest and (word or len(rest) == 3 or re.match(r"FY", cell_, re.IGNORECASE)):  # Dec-20, 31/12/20, FY24
        rest, y = rest[:-1], rest[-1]
    return [(y, word, *rest), (y, word, *reversed(rest))] if y or rest else []


def backwards(cells: Sequence[str]) -> bool:
    """Whether rows without a date Rushes knows run from new to old: FY2024, FY2023, or Dec-20, Nov-20. Rows in no order at all
    are shown as they stand."""
    ways = [_keys(c) for c in cells]
    if len(cells) < 2 or not all(ways):
        return False
    pairs = [[(a[n], b[n]) for a, b in zip(ways, ways[1:])] for n in (0, 1)]
    if len(cells) == 2 and not any(w[0][0] for w in ways):  # Week 52 and Week 1
        return False
    return not any(all(a <= b for a, b in p) for p in pairs) and any(all(a >= b for a, b in p) for p in pairs)


_SLASHED = re.compile(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})(?:[ T].*)?")


def _evenly(days: Sequence[dt.date]) -> bool:
    """Whether days follow one another in even steps, of days or of months."""
    by_day = [b.toordinal() - a.toordinal() for a, b in zip(days, days[1:])]
    by_month = [(b.year - a.year) * 12 + b.month - a.month for a, b in zip(days, days[1:])]
    return min(by_day) > 0 and (len(set(by_day)) == 1 or (len(set(by_month)) == 1 and len({d.day for d in days}) == 1))


_DAYS = "mon tue wed thu fri sat sun".split()


def _in_order(cells: Sequence[str]) -> list[bool]:
    """Whether rows that count something ("Apr-21", "Week 10", "Q2 21", Monday) stand in that order, or run round once as
    November, December, January do; [] when they count nothing, and one answer when they do."""
    if len(cells) < 3:
        return []
    clean = [c.strip(" .") for c in cells]
    bare = [month_of(c) if re.fullmatch(r"[^\W\d_]+", c) else 0 for c in clean]
    days = [
        _DAYS.index(c[:3].lower()) + 1
        if re.fullmatch(r"(?i)(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?", c)
        else 0
        for c in clean
    ]
    for told, most in ((bare, 12), (days, 7)):
        if all(told) and len(set(told)) > 2:
            steps = [(b - a) % most for a, b in zip(told, told[1:])]
            return [told == sorted(set(told)) or (len(set(steps)) == 1 and 0 < steps[0] < most / 2)]
    if not all(re.search(r"\d", c) for c in clean):
        return []
    shapes = {re.sub(r"\d+", "#", re.sub(r"[^\W\d_]{3,}", lambda m: "M" if month_of(m[0]) else m[0].lower(), c)) for c in clean}
    if len(shapes) > 1:
        return []  # "Under 5" and "5 to 9" are names
    part = re.compile(r"(?i)(?<![^\W\d_])[QHTSM](\d{1,2})(?!\d)")
    ways = []
    for c in clean:
        small = [int(v) for v in part.findall(c)]
        rest = [int(v) for v in re.findall(r"\d+", part.sub(" ", c))]
        month = next((k for w in re.findall(r"[^\W\d_]{3,}", c) if (k := month_of(w))), 0)
        if month and len(rest) == 1:
            ways.append(((rest[0], month, *small), (month, rest[0], *small)))  # Apr-21 is a year, 1 Apr a day
        elif month or small:
            ways.append(((*reversed(rest), month, *small), (*rest, month, *small)))
        else:
            ways.append(((*rest,), (*reversed(rest),)))
    for n in (0, 1):
        keys = [w[n] for w in ways]
        turns = [k for k, (a, b) in enumerate(zip(keys, keys[1:])) if a >= b]
        if not turns:
            return [True]
        if (
            len(turns) == 1
            and len(keys[0]) == 1
            and all(b[0] - a[0] == 1 for k, (a, b) in enumerate(zip(keys, keys[1:])) if k != turns[0])
            and keys[turns[0] + 1][0] == 1
        ):
            return [True]  # week 51, 52, 1, 2
    return [False]


def unsorted(cells: Sequence[str], x: str) -> str:
    """Why rows cannot be drawn one after the other in time: their dates can be read in two ways and stand in even steps in
    neither, or their months stand in another order, as they do when a table was sorted by the alphabet."""
    days = [m for c in cells if (m := _SLASHED.fullmatch(c))]
    if len(days) == len(cells) > 1:
        ways = []
        for day, month in ((1, 2), (2, 1)):
            try:
                ways.append([dt.date(int(m[3]) + (2000 if len(m[3]) == 2 else 0), int(m[month]), int(m[day])) for m in days])
            except ValueError:
                continue
        if not any(_evenly(w) for w in ways):
            m = next((m for m in days if m[1] != m[2]), days[0])
            read = " or the ".join(f"{w.day} {MONTHS[w.month - 1]}" for w in dict.fromkeys(w[days.index(m)] for w in ways))
            meant = f", which can be the {read}" if len(ways) == 2 and read else ""
            return f"the column {x!r} says {m[0]!r}{meant}, and rows on a line need their place in time. Write its dates as 2012-10-29"
    for ways in _in_order(cells):
        if ways:
            return ""
        return f"the rows in the column {x!r} are not in their order ({', '.join(cells[:3])}). Sort them, or write dates as 2012-10-29"
    return ""


def average(s: Series, rows: Sequence[int]) -> float:
    """Worked out on the decimals as they are written: 0.3 and 0.4 make 0.35, and not a little less."""
    have = [Fraction(repr(v)) for k in rows if (v := s.value(k)) is not None]
    return float(sum(have, Fraction(0)) / len(have))
