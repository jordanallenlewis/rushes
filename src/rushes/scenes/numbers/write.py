"""A request in plain words to the document of a data picture (#1098): "show the yearly temperature while I say this, and
mark 2023".

`by_rule` reads the request without a model: which kind, which column, what is pointed out, from the words of the request
and what the table holds. `write` lets a model improve that (``llm``: a local one, an API or a signed-in program); its
answer passes the same check, and without one the rules' document stands.

Invariants:
- No model, no answer or a wrong one: the rules' document stays. Test: tests/test_numbers_write.py::test_a_wrong_answer_leaves_the_rules_document
- A source is only ever the one the person or the file names. Test: tests/test_numbers_write.py::test_a_model_cannot_name_a_source
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Sequence
from typing import Any

from .. import say as Y
from . import doc as D
from .table import MONTHS, Table, day_of

SECONDS = 60.0
BEFORE_S, AFTER_S = 1.3, 2.9  # a mark needs as long before it, and after it to be read
SAY = "Say where the numbers come from, for example: source NASA GISTEMP v4"
_KINDS = (
    ("globe", r"\bglobe\b|\bearth\b|\breach(es)?\b"),
    ("map", r"\bmaps?\b|\bwhere\b|\bplaces\b"),
    ("record", r"\brecords?\b|\bso far\b|\bcounter\b"),
    ("averages", r"\baverages?\b|\bcompare\b|\bmeans?\b"),
    ("lines", r"\blines?\b|\bcurves?\b"),
    ("bars", r"\bbars?\b|\bcolumns?\b"),
)
# a day, a month or season, a year, or another number; 2021 of 2021-06 is none of them, and 1990-2020 are two years
_ONE = r"(\d{4}-\d{2}-\d{2}|\d{4}-\d{2}(?![\d-])|\d{4}(?!\d|-\d{2}(?!\d))|(?<!\d-)(?<!\d)\d{1,3}(?!\d)|\d{5,})"
_RANGE = re.compile(rf"\b(?<!\d-)(?:{_ONE}\s*(?:to|until|through|-|\u2013)|(?<=between ){_ONE}\s+and)\s*{_ONE}\b", re.IGNORECASE)
_SINCE = re.compile(rf"\b(?:since|from|after)\s+{_ONE}\b(?!\s*(?:to|until|through|and|-|\u2013)\s*\d)", re.IGNORECASE)
_UNTIL = re.compile(rf"\b(?:until|till|up\s+to|before)\s+{_ONE}\b", re.IGNORECASE)
_COUNTS = {w: k for k, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_COUNTS |= {"fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "hundred": 100, "a hundred": 100}
_LATEST = re.compile(
    rf"\b(last|latest|past|first)\s+(?:(\d+|{'|'.join(_COUNTS)})\s+(years?|months?|days?|seasons?|quarters?|weeks?|rows?|values?)|(decade|century))\b",
    re.IGNORECASE,
)
_NINETIES = re.compile(r"\b(?:in|during|of)\s+the\s+(\d{3}0)s\b", re.IGNORECASE)
# what is left of a request after everything was read, and would be a wish nobody followed
_UNREAD = re.compile(
    r"\b(only|just the|first|last|top|bottom|without|except|excluding|second|third|decades?|century|drops?|falls?|declines?|decreases?|increases?|"
    r"rises?|jumps?)\b|\d+",
    re.IGNORECASE,
)
_LEAVE_OUT = re.compile(
    rf"\b(?:without|except(?:\s+for)?|(?:do\s+not|don.t|never)\s+\w+(?:\s+(?:out|at))?)\s+{_ONE}\b", re.IGNORECASE
)
_QUOTED = re.compile(r"[\"\u201c]([^\"\u201d]{2,60})[\"\u201d]")
_LABELLED = re.compile(
    r"\b(?:mark|point\s+out|highlight)\b[^;.\"]*\b(?:as|with|saying)\s+$", re.IGNORECASE
)  # mark 1990 as "a dry year"
_COUNTED = re.compile(
    r"\b\d+(?=\s+(?:highest|warmest|hottest|largest|biggest|strongest|lowest|coldest|smallest|weakest)\b)", re.IGNORECASE
)
_POINT = r"mark(?:ed|ing|s)?|point(?:ing)?\s+(?:out|at)|highlight(?:ing)?|emphasi[sz]e"
# what follows a source in the same breath and is no part of its name
_NEXT = (
    rf"(?:(?:\s*,\s*|\s+[-\u2013]\s+|\s+(?:and|then|please)\s+)(?:and\s+|then\s+|please\s+)*(?:{_POINT}|show|draw|compare|use|call(?:ed)?|titled?|"
    r"label|start|begin|only|without|until\s+\d+|\d{4}\s*(?:to|until|-|\u2013)\s*\d{4}|(?:for\s+|of\s+)?the\s+(?:last|first|past)|with\s+(?:a\s+)?decimal|"
    r"(?:as|in|on|with)\s+(?:an?\s+|the\s+)?(?:bars?|columns?|lines?|curves?|map|globe|record|averages?|\d+))\b"
    r"|\s*,?\s+(?:from|since|between|until)\s+\d+\b)"
)
_SOURCE = re.compile(
    rf"\b(?:source\b(?!\s+of\b)|sources?\s*(?=:|=|is\b|are\b))\s*(?::|=|\bis\b|\bare\b)?\s*(\S.*?)(?={_NEXT}|[;\n]|(?<!\b[A-Za-z])\.\s|\.?$)",
    re.IGNORECASE,
)
SYSTEM = (
    "You turn a request into the document of one animated chart or map for a video. Reply with JSON only, the same fields as the "
    "first version you are given. Rules: one idea. title: the idea in at most seven plain words, no colon. note: what is measured. "
    "Never write a value: a row is named by its x, and its figure is read from the file. A number in title, note or label must be "
    "in the table or in the words. marks: at most three rows, only ones the request asks for, or that the words talk about, each with "
    "the word it is said on, taken from the words. averages needs two groups from .. to and no marks. map and globe need columns "
    "of latitude and longitude. Do not change file and source."
)


def _norm(text: str) -> set[str]:
    return set(re.findall(r"\d+|[^\W\d_]{3,}", text.lower()))


def _alike(a: str, want: set[str]) -> bool:
    return any(min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)) for b in want)


def _columns(text: str, table: Table) -> list[str]:
    """The columns of numbers the request names, the best match first. "rainfall" names a column called rain, and a number
    tells GDP 2019 from GDP 2020."""
    want, rows = _norm(text), []
    want |= {short for short, long in (("max", "maximum"), ("min", "minimum"), ("avg", "average")) if long in want}
    for k, c in enumerate(table.columns):
        mine = _norm(c)
        words = {w for w in mine if not w.isdigit()}
        same = len(words & want) + 0.5 * sum(_alike(w, want) for w in words - want)
        if re.search(rf"(?<!\w){re.escape(c)}(?!\w)", text, re.IGNORECASE):  # the whole name, also one of two letters
            same += 1 + len(c.split())
        if table.kind(c) == "number" and (same or (mine and not words and mine <= want)):
            rows.append((same + len((mine - words) & want), -k, c))
    rows.sort(reverse=True)
    if len(rows) > 1 and rows[0][0] == rows[1][0] and not all(_norm(c) <= want for _, _, c in rows[:2]):
        raise ValueError(
            f"several columns fit that. Say which one to show: {', '.join(c for n, _, c in rows if n == rows[0][0])}"
        )
    return [c for _, _, c in rows]


def source_of(text: str, raw: str = "") -> str:
    """The source as the request names it, or a line ``# source: ...`` of the file."""
    m = _SOURCE.search(text)
    if m is None:
        m = re.search(r"^#\s*source\s*:\s*(.+)$", raw, re.IGNORECASE | re.MULTILINE)
    return " ".join(m[1].split()).strip(" .,\"'\u201c\u201d")[: D.SOURCE] if m else ""


def said_on(words: Sequence[Y.Word], name: str) -> str | None:
    """The word on which a row's name (a year, a day, a place) is said."""
    want = {w for w in re.findall(r"\w+", name.lower()) if len(w) > 2 or w.isdigit()}
    for i, w in enumerate(words):
        if (year := Y._year(words, i)) and str(year.value) in want:  # noqa: SLF001
            return w.text
        if set(re.findall(r"\w+", w.text.lower())) & want:
            return w.text
    return None


def by_rule(text: str, table: Table, words: Sequence[Y.Word], raw: str = "") -> dict:
    """The document the request asks for, as far as rules can read it. ``ValueError`` says what is missing."""
    source = source_of(text, raw)
    asked = _SOURCE.sub(" ; ", text)
    doc: dict[str, Any] = {"kind": "bars", "file": table.name}
    if m := re.search(r"\bdecimal\s+(comma|point)\b", asked, re.IGNORECASE):
        doc["decimal"] = decimal = "," if m[1].lower() == "comma" else "."
        table = table.told(decimal)
    kinds = {c: table.kind(c) for c in table.columns}
    if m := _LEAVE_OUT.search(asked):
        raise ValueError(f"{m[0]!r}: a row cannot be left out in words. Say which stretch to show, or take it out of the table")
    lat, lon = D._whereabouts({}, table)  # noqa: SLF001
    x, first = D._columns({"kind": "bars"}, table)  # noqa: SLF001
    quoted = next((m for m in _QUOTED.finditer(asked) if not _LABELLED.search(asked[: m.start()])), None)
    bare = _QUOTED.sub(" ", asked)  # what stands in the title, or beside a value, is no wish
    bare = re.sub(r"\bnot\s+(?:the\s+)?[\w-]+", " ", bare, flags=re.IGNORECASE)  # "deaths, not births"
    if m := re.search(r"\bwith\s+(\d|no|one|two|three)\s+decimals?\b", bare, re.IGNORECASE):
        doc["decimals"] = int(m[1]) if m[1].isdigit() else {"no": 0, "one": 1, "two": 2, "three": 3}[m[1].lower()]
        bare = bare.replace(m[0], " ")
    named = [c for c in _columns(bare, table) if c not in (x, lat, lon)]
    kinds_said = [k for k, pattern in _KINDS if re.search(pattern, bare, re.IGNORECASE)]
    kind = next(iter(kinds_said), "")
    if (
        kind == "averages"
        and len(_RANGE.findall(bare)) < 2
        and not re.search(r"\bcompare\b.*\baverage|\baverages\b", bare, re.IGNORECASE)
    ):
        # "the average temperature as bars", "compare births and deaths"
        kind = next((k for k in kinds_said if k != "averages"), "lines" if len(named) > 1 else "")
    far = next((c for c in table.columns if kinds[c] == "number" and re.search(r"\bkm\b|reach|radius", c, re.IGNORECASE)), "")
    if kind in D.PLACES and not (lat and lon) or (not kind and lat and lon):
        kind = ("globe" if far else "map") if lat and lon else ""
    if not kind:
        have = [v for r in range(len(table.rows)) if first and (v := table.number(r, first[0])) is not None]
        kind = "lines" if have and min(have) >= 0 and kinds[x] != "text" and len(have) > 12 else "bars"
    doc["kind"] = kind
    if kind in D.PLACES:
        doc |= {k: c for k, c in (("lat", lat), ("lon", lon)) if c}
        if name := next((c for c, k in kinds.items() if k == "text" and c != x), ""):
            doc["name"] = name
        if kind == "globe" and far:
            doc["reach"] = far
        if size := [c for c in named if c != doc.get("reach")][:1]:
            doc["y"] = size
    else:
        y = named or [c for c in first if c not in (lat, lon)]
        others = [c for c, k in kinds.items() if k == "number" and c not in (x, lat, lon)]
        if not named and len(others) > 1:
            raise ValueError(f"{table.name} has several columns of numbers. Say which one to show: {', '.join(others[:8])}")
        if not y:
            raise ValueError(f"{table.name} has no column of numbers")
        together = [c for c in named if re.search(rf"(?<!\w){re.escape(c)}(?!\w)", bare, re.IGNORECASE)]
        if (
            kind != "lines"
            and len(together) > 1
            and not any(a != b and a.lower() in b.lower() for a in together for b in together)
        ):
            raise ValueError(f"{kind} shows one column. Say which one, or ask for lines: {', '.join(together)}")
        doc["y"] = y[: D.LINES] if kind == "lines" else y[:1]
    doc["x"] = x
    if ask := next((q for c in dict.fromkeys((x, *(doc.get("y") or []))) if (q := D.question(table, c))), ""):
        raise ValueError(f'{ask}. In words: "with a decimal comma" or "with a decimal point"')
    pointed, rest = _parted(bare)
    if m := re.search(rf"\b(?:since|until|from|between)\s+(?:{'|'.join(MONTHS)})\b", rest, re.IGNORECASE):
        raise ValueError(f"{m[0]!r}: name the first and the last row as the column {x!r} does, for example {table.text(0, x)}")
    if _SINCE.search(pointed) or _UNTIL.search(pointed) or _RANGE.search(pointed):
        raise ValueError("Say the stretch by itself, for example: from 2000 to 2020, mark the highest")
    spans = [_stretch(table, x, a or b, c) for a, b, c in _RANGE.findall(rest)]
    if kind == "averages":
        if len(spans) < 2:
            raise ValueError(
                "Say which two stretches to compare, for example: compare the average of 1900 to 1930 with 1990 to 2020"
            )
        doc["groups"] = [_group(words, a, b, n) for n, (a, b) in enumerate(spans[:2])]
    else:
        if spans:
            doc |= {"from": spans[0][0], "to": spans[0][1]}
            rest = _RANGE.sub(" ", rest, count=1)
        elif m := _NINETIES.search(rest):
            doc |= dict(zip(("from", "to"), _stretch(table, x, m[1], str(int(m[1]) + 9))))
            rest = _NINETIES.sub(" ", rest, count=1)
        else:
            rest = _open_end(rest, table, x, doc)
        # a number that is asked to be marked is a row; a small one elsewhere is a count of something
        numbers = re.findall(rf"\b{_ONE}\b", _COUNTED.sub(" ", pointed) if pointed else rest)
        marks = [(v, "") for v in numbers if (pointed or len(v) >= 4) and _there(table, x, v)]
        marks += _extremes(pointed or rest, table, doc)
        if pointed:
            marks += _named(pointed, table, doc, bool(marks))
        _all_read(rest, table, doc, [v for v, _ in marks], bool(pointed))
        if marks := list(dict.fromkeys(marks))[: 1 if kind == "globe" else D.MARKS]:
            shares = [0.72] if len(marks) == 1 else [0.42 + 0.34 * k / (len(marks) - 1) for k in range(len(marks))]
            doc["marks"] = [{**_on(words, v, u), **({"name": name[:80]} if name else {})} for (v, name), u in zip(marks, shares)]
            _each_its_own(doc["marks"], words)
            if len(marks) == 1 and (
                label := next((m for m in _QUOTED.finditer(asked) if _LABELLED.search(asked[: m.start()])), None)
            ):
                doc["marks"][0]["label"] = label[1].strip()[: D.LABEL]
            doc["marks"].sort(key=lambda m: m.get("t", 0.0))
    what = " and ".join(doc.get("y") or [re.sub(r"\.\w+$", "", table.name).replace("-", " ").replace("_", " ")])
    doc["title"] = quoted[1].strip() if quoted else (what[:1].upper() + what[1:])[: D.TITLE]
    if not source:
        raise ValueError(SAY)
    return doc | {"source": source}


def _all_read(rest: str, table: Table, doc: dict, marks: list[str], pointed: bool) -> None:
    """A wish that was not understood is said: a picture of something else would look like an answer."""
    left = rest
    for name in sorted({*table.columns, *marks}, key=len, reverse=True):
        left = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " ", left, flags=re.IGNORECASE)
    if not pointed:  # "the highest", "the last" are marks without the word
        left = re.sub(
            r"\b(?:the\s+)?(?:second|third|last|latest)\b(?!\s+\w+\s+(?:years?|days?|rows?))", " ", left, flags=re.IGNORECASE
        )
    if m := _UNREAD.search(left):
        after = " ".join(left[m.start() :].split()[:4]).strip(" ;,.")
        raise ValueError(
            f'"{after}" was not understood. Say which stretch to show (from 1990 to 2000), which rows to mark, or which column'
        )


def _parted(text: str) -> tuple[str, str]:
    """What stands behind "mark" or "point out", to the end of that wish, and the rest: "mark 1998 and 2024" is no stretch."""
    pointed = re.findall(rf"\b(?:{_POINT})\b([^;\n]*?)(?=[;\n]|{_NEXT}|\.\s|\.?$)", text, re.IGNORECASE)
    rest = re.sub(rf"\b(?:{_POINT})\b[^;\n]*?(?=[;\n]|{_NEXT}|\.\s|\.?$)", " ; ", text, flags=re.IGNORECASE)
    return " ; ".join(pointed), rest


def _stretch(table: Table, x: str, a: str, b: str) -> tuple[str, str]:
    """The first and the last row from ``a`` to ``b``: a table that begins later begins there, and nothing outside is shown."""
    if _there(table, x, a) and _there(table, x, b):
        return a, b
    col = table.column(x)
    if col.kind != "number":
        raise ValueError(f"there is no row {a if not _there(table, x, a) else b!r} in the column {x!r}")
    inside = sorted((v, r) for r, v in enumerate(col.values) if v is not None and float(a) <= v <= float(b))
    if not inside:
        raise ValueError(f"there are no rows from {a} to {b} in the column {x!r}")
    return table.text(inside[0][1], x), table.text(inside[-1][1], x)


def _open_end(rest: str, table: Table, x: str, doc: dict) -> str:
    """Reads "since 1950", "until 1990" and "the last 10 years"; what is left of the request without them."""
    col = table.column(x)
    rows = sorted((p, r) for r, p in enumerate(col.places) if p is not None)
    for pattern, key in ((_SINCE, "from"), (_UNTIL, "to")):
        if m := pattern.search(rest):
            beyond = {"after": 1, "before": -1}.get(m[0].split()[0].lower(), 0)
            if beyond and col.kind == "number" and m[1].isdigit():  # not that year itself
                first, last = (
                    (str(int(m[1]) + 1), f"{rows[-1][0]:.0f}") if beyond > 0 else (f"{rows[0][0]:.0f}", str(int(m[1]) - 1))
                )
                doc[key] = _stretch(table, x, first, last)[key == "to"]
            elif _there(table, x, m[1]):
                doc[key] = m[1]
            elif col.kind == "number":
                first, last = (m[1], f"{rows[-1][0]:.0f}") if key == "from" else (f"{rows[0][0]:.0f}", m[1])
                doc[key] = _stretch(table, x, first, last)[key == "to"]
            else:
                raise ValueError(f"there is no row {m[1]!r} in the column {x!r}")
            rest = pattern.sub(" ", rest, count=1)
    if m := _LATEST.search(rest):
        n = {"decade": 10, "century": 100}.get((m[4] or "").lower()) or (int(m[2]) if m[2].isdigit() else _COUNTS[m[2].lower()])
        years, first = (m[3] or "years").lower().startswith("year"), m[1].lower() == "first"
        if years and col.kind == "date":  # rows are days or months, and years were asked for
            raise ValueError(
                f"say from which row on, as the column {x!r} writes it, for example: since {table.text(rows[0][1], x)}"
            )
        if col.kind == "text" and D.backwards([table.text(r, x) for _, r in rows]):
            raise ValueError(
                f"the rows of {table.name} run from new to old. Say from which row to which, as the column {x!r} writes them"
            )
        if years and col.kind == "number":
            some = [r for p, r in rows if (p < rows[0][0] + n if first else p > rows[-1][0] - n)]
        else:
            some = [r for _, r in (rows[:n] if first else rows[-n:])]
        doc["to" if first else "from"] = table.text(some[-1 if first else 0], x)
        rest = _LATEST.sub(" ", rest, count=1)
    return rest


def _named(pointed: str, table: Table, doc: dict, some: bool) -> list[tuple[str, str]]:
    """The rows that are pointed out by their names ("mark Germany"); one that is not there is said."""
    x, by = doc["x"], doc.get("name", "")
    out: list[tuple[str, str]] = []
    left = pointed
    names = [(n, r, "") for r, n in enumerate(table.column(x).names)] if table.kind(x) != "number" else []
    names += [(table.text(r, by), r, table.text(r, by)) for r in range(len(table.rows))] if by else []
    for name, r, called in sorted(names, key=lambda q: -len(q[0])):  # South Sudan before Sudan
        pattern = rf"(?<!\w){re.escape(name)}(?!\w)"
        if len(name) > 1 and re.search(pattern, left, re.IGNORECASE):
            out.append((table.text(r, x), called))
            left = re.sub(pattern, " ", left, flags=re.IGNORECASE)
    if by and not out:  # a part of a name: "Chile" of "1960 Great Chilean Earthquake"
        for w in re.findall(r"(?<!\w)[A-Z][^\W\d_]{3,}", pointed):
            rows = [r for r in range(len(table.rows)) if w.lower()[:5] in table.text(r, by).lower()]
            said = re.findall(r"\d{4}", pointed)
            rows = [r for r in rows if any(D.same(table, r, x, v) for v in said)] or rows
            if len(rows) == 1:
                out.append((table.text(rows[0], x), table.text(rows[0], by)))
                left = left.replace(w, " ")
    gone = [v for v in re.findall(rf"\b{_ONE}\b", left) if len(v) >= 4 and not _there(table, x, v)]
    gone += re.findall(r"(?<![\w-])[A-Z][^\W\d_]{2,}", left)
    if gone or not (out or some):
        what = gone[0] if gone else " ".join(pointed.split())[:60]
        raise ValueError(
            f'"{what}" is no row that can be marked. Name it as the column {x!r} does, for example {table.text(0, x)}'
        )
    return out


def _there(table: Table, x: str, value: str) -> bool:
    return any(D.same(table, r, x, value) for r in range(len(table.rows)))


def _extremes(text: str, table: Table, doc: dict) -> list[tuple[str, str]]:
    """The rows "the highest", "the second lowest" and "the last" name: their x, and on a map what they are called."""
    if not (y := doc.get("y") or []) or doc["kind"] == "record":
        return []
    try:  # of the rows that are shown, in their order
        s = D.resolve({k: v for k, v in doc.items() if k != "marks"} | {"title": "", "source": ""}, table)
    except ValueError:
        return []
    rows = [(v, r) for r in s.rows if (v := table.number(r, y[0])) is not None]
    if m := re.search(r"\b(?:drop|fall|decline|decrease|loss|increase|rise|gain|jump|change)\b", text, re.IGNORECASE):
        if (
            re.search(rf"(?:est|most|least|maximum|minimum|peak)\s+(?:\w+\s+)?{m[0]}\b", text)
            and m[0].lower() not in " ".join(y).lower()
        ):
            raise ValueError(f"which row has the largest {m[0].lower()} cannot be told in words. Name the row")
    ranks, picked = {"second": 1, "2nd": 1, "third": 2, "3rd": 2}, []
    if re.search(r"\b\w+[ -]to[ -](?:the[ -])?last\b", text, re.IGNORECASE):
        raise ValueError("a row before the last one cannot be marked in words. Name the row")
    for words, down in (
        (r"highest|warmest|hottest|largest|biggest|strongest|most(?!\s+recent)|maximum|peak", True),
        (r"lowest|coldest|smallest|weakest|least|minimum", False),
    ):
        if m := re.search(rf"\b(?:(second|2nd|third|3rd|\w+th|two|three|\d+)[ -]+)?(?:{words})\b", text, re.IGNORECASE):
            rank = (m[1] or "").lower()
            many = {"two": 2, "2": 2, "three": 3, "3": 3}.get(rank, 1)
            if rank and rank not in ranks and many == 1:
                raise ValueError(f"{m[0]!r} cannot be marked in words. Name the row")
            order = sorted(rows, key=lambda q: -q[0] if down else q[0])
            n = ranks.get(rank, 0)
            picked += [r for _, r in order[n : n + many]]
    if re.search(r"\b(?:last|latest|most\s+recent|today|now)\b", text, re.IGNORECASE):
        if table.kind(doc["x"]) == "text" and D.backwards([table.text(r, doc["x"]) for _, r in rows]):
            raise ValueError(
                f"the rows of {table.name} run from new to old: name the row to mark, as the column {doc['x']!r} writes it"
            )
        picked.append(rows[-1][1])
    return [(table.text(r, doc["x"]), table.text(r, doc["name"]) if doc.get("name") else "") for r in picked]


def _at(words: Sequence[Y.Word], word: str) -> int:
    return next((i for i, w in enumerate(words) if w.text == word), len(words))


def _on(words: Sequence[Y.Word], x: str, share: float = 0.72) -> dict:
    """A row that is pointed out: on the word that says it, else late in the words, and early enough to be read when
    something else needs the frame right after them."""
    out: dict[str, Any] = {"x": x}
    if words:
        i = _at(words, said_on(words, day_of(x)) or "")
        if i >= len(words):
            i = min(len(words) - 1, int(share * len(words)))
            soon, late = words[0].t0 + BEFORE_S, words[-1].t1 - AFTER_S
            while i > 1 and words[i].t0 > late and words[i - 1].t0 > soon:
                i -= 1
        out |= {"word": words[i].text, "t": words[i].t0}
    return out


def _each_its_own(marks: list[dict], words: Sequence[Y.Word]) -> None:
    """Two things are never pointed out on one word: the second one goes to the next that is free."""
    taken: set[float] = set()
    for m in marks:
        if m.get("t") in taken and (free := next((w for w in words if w.t0 > m["t"] and w.t0 not in taken), None)):
            m |= {"word": free.text, "t": free.t0}
        taken.add(m.get("t", -1.0))


def _group(words: Sequence[Y.Word], a: str, b: str, n: int) -> dict:
    m = _on(words, f"{a} {b}", (0.35, 0.68)[n])
    return {"from": a, "to": b, **{k: v for k, v in m.items() if k != "x"}}


def _times(doc: dict, words: Sequence[Y.Word]) -> dict:
    """A model names words; when they are said is looked up here, never believed."""
    for m in [*(doc.get("marks") or []), *(doc.get("groups") or []), *([doc["start"]] if "start" in doc else [])]:
        m.pop("t", None)
        if "word" in m and words:
            want = Y.bare(str(m["word"]))
            i = next((i for i, w in enumerate(words) if Y.bare(w.text) == want), None)
            if i is None:
                m |= {k: v for k, v in _on(words, str(m.get("x", ""))).items() if k != "x"}
            else:
                m["t"] = words[i].t0
    return doc


def write(cfg: dict[str, Any] | None, text: str, table: Table, words: Sequence[Y.Word], raw: str = "") -> tuple[dict, dict]:
    """(document, who wrote it). ``cfg``: the profile's ``[llm]``, or None for the rules alone."""
    start = by_rule(text, table, words, raw)
    if cfg is None:
        return start, {"by": "rules", "why": ""}
    from ...llm import TierBudget, ask_tiers  # noqa: PLC0415

    def check(data: Any) -> list[str]:
        if not isinstance(data, dict):
            return ["not a document"]
        return D.problems(finished(data), table, words)

    def finished(data: dict) -> dict:
        got = json.loads(json.dumps(data))
        got.pop("sha256", None)
        for k in ("decimal", "letters"):  # how the file is written is not a model's to say either
            got.pop(k, None)
        unit = str(got.get("unit") or "").strip().lower()  # nor what it is counted in: only as the request or a column says it
        if (
            unit
            and unit not in f"{text} {' '.join(table.columns)}".lower()
            and unit != str(start.get("unit", "")).strip().lower()
        ):
            got.pop("unit")
        kept = {k: start[k] for k in ("source", "decimal") if k in start}
        return _times({**got, "file": table.name, **kept}, words)

    about = {k: v for k, v in table.told(start.get("decimal")).about().items() if k in ("columns", "rows", "first")}
    said = " ".join(w.text for w in words)
    user = (
        f"Request: {text}\n\nWords said while it is shown: {said}\n\nTable: {json.dumps(about, ensure_ascii=False)}\n\n"
        f"A first version made by rule: {json.dumps(_plain(start), ensure_ascii=False)}\n\nMake it tell the idea better, or return it unchanged."
    )
    try:
        got = ask_tiers(cfg, SYSTEM, user, D.SCHEMA, check, label="numbers", budget=TierBudget(2, time.monotonic() + SECONDS))
    except Exception as e:  # noqa: BLE001 - a request never fails for want of a model
        return start, {"by": "rules", "why": str(e)[:200]}
    if got.data is None or check(got.data):
        return start, {"by": "rules", "why": got.why}
    return finished(got.data), {"by": "model", "why": got.why, **got.choice()}


def _plain(doc: dict) -> dict:
    """Without times: a model names words."""
    out = json.loads(json.dumps(doc))
    for m in [*out.get("marks", []), *out.get("groups", [])]:
        m.pop("t", None)
    return out
