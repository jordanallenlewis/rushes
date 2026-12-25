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
from .table import Table, day_of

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
_ONE = r"(\d{4}(?:-\d{2}(?:-\d{2})?)?|\d+)"
_RANGE = re.compile(rf"\b(?:{_ONE}\s*(?:to|until|through|-|\u2013)|(?<=between ){_ONE}\s+and)\s*{_ONE}\b", re.IGNORECASE)
_SINCE = re.compile(rf"\b(?:since|from|after)\s+{_ONE}\b(?!\s*(?:to|until|through|and|-|\u2013)\s*\d)", re.IGNORECASE)
_POINT = r"mark(?:ed|ing|s)?|point(?:ing)?\s+(?:out|at)|highlight(?:ing)?|emphasi[sz]e"
# what follows a source in the same breath and is no part of its name
_NEXT = (
    rf"(?:\s*,\s*(?:and\s+|then\s+|please\s+)*|\s+(?:and|then|please)\s+)(?:{_POINT}|show|draw|compare|use|call(?:ed)?|titled?|label|"
    r"start|begin|(?:from|since|between)\s+\d+|with\s+(?:a\s+)?decimal|(?:as|in|on|with)\s+(?:an?\s+|the\s+)?(?:bars?|columns?|lines?|curves?|map|globe|record|averages?))\b"
)
_SOURCE = re.compile(rf"\bsources?\b\s*(?::|\bis\b|=)?\s*(\S.*?)(?={_NEXT}|[;\n]|\.\s|\.?$)", re.IGNORECASE)
SYSTEM = (
    "You turn a request into the document of one animated chart or map for a video. Reply with JSON only, the same fields as the "
    "first version you are given. Rules: one idea. title: the idea in at most seven plain words, no colon. note: what is measured. "
    "Never write a value: a row is named by its x, and its figure is read from the file. A number in title, note or label must be "
    "in the table or in the words. marks: at most three rows, only ones the request asks for, or that the words talk about, each with "
    "the word it is said on, taken from the words. averages needs two groups from .. to and no marks. map and globe need columns "
    "of latitude and longitude. Do not change file and source."
)


def _norm(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W\d_]{3,}", text.lower())}


def _columns(text: str, table: Table) -> list[str]:
    """The columns of numbers the request names, the best match first."""
    want = _norm(text)
    rows = [(len(_norm(c) & want), -k, c) for k, c in enumerate(table.columns) if table.kind(c) == "number"]
    return [c for n, _, c in sorted(rows, reverse=True) if n]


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
    lat, lon = D._whereabouts({}, table)  # noqa: SLF001
    x, first = D._columns({"kind": "bars"}, table)  # noqa: SLF001
    named = [c for c in _columns(asked, table) if c not in (x, lat, lon)]
    kind = next((k for k, pattern in _KINDS if re.search(pattern, asked, re.IGNORECASE)), "")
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
        if not y:
            raise ValueError(f"{table.name} has no column of numbers")
        doc["y"] = y[: D.LINES] if kind == "lines" else y[:1]
    doc["x"] = x
    if ask := next((q for c in dict.fromkeys((x, *(doc.get("y") or []))) if (q := D.question(table, c))), ""):
        raise ValueError(f'{ask}. In words: "with a decimal comma" or "with a decimal point"')
    pointed, rest = _parted(asked)
    spans = [(a or b, c) for a, b, c in _RANGE.findall(rest) if _there(table, x, a or b) and _there(table, x, c)]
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
        elif (m := _SINCE.search(rest)) and _there(table, x, m[1]):
            doc["from"] = m[1]
            rest = _SINCE.sub(" ", rest, count=1)
        marks = [v for v in re.findall(rf"\b{_ONE}\b", pointed or rest) if _there(table, x, v)]
        marks += _extremes(pointed or rest, table, doc)
        if marks := list(dict.fromkeys(marks))[: 1 if kind == "globe" else D.MARKS]:
            doc["marks"] = [_on(words, v) for v in marks]
            doc["marks"].sort(key=lambda m: m.get("t", 0.0))
    quoted = re.search(r"[\"\u201c]([^\"\u201d]{2,60})[\"\u201d]", asked)
    what = " and ".join(doc.get("y") or [re.sub(r"\.\w+$", "", table.name).replace("-", " ").replace("_", " ")])
    doc["title"] = quoted[1].strip() if quoted else (what[:1].upper() + what[1:])[: D.TITLE]
    if not source:
        raise ValueError(SAY)
    return doc | {"source": source}


def _parted(text: str) -> tuple[str, str]:
    """What stands behind "mark" or "point out", to the end of that wish, and the rest: "mark 1998 and 2024" is no stretch."""
    pointed = re.findall(rf"\b(?:{_POINT})\b([^;\n]*?)(?=[;\n]|{_NEXT}|\.\s|\.?$)", text, re.IGNORECASE)
    rest = re.sub(rf"\b(?:{_POINT})\b[^;\n]*?(?=[;\n]|{_NEXT}|\.\s|\.?$)", " ; ", text, flags=re.IGNORECASE)
    return " ; ".join(pointed), rest


def _there(table: Table, x: str, value: str) -> bool:
    return any(D.same(table, r, x, value) for r in range(len(table.rows)))


def _extremes(text: str, table: Table, doc: dict) -> list[str]:
    """The rows "the highest" and "the lowest" and "the last" name."""
    if not (y := doc.get("y") or []) or doc["kind"] == "record":
        return []
    try:  # of the rows that are shown, in their order
        s = D.resolve({k: v for k, v in doc.items() if k != "marks"} | {"title": "", "source": ""}, table)
    except ValueError:
        return []
    rows = [(v, r) for r in s.rows if (v := table.number(r, y[0])) is not None]
    out = []
    for words, pick in (
        (r"highest|warmest|hottest|largest|strongest|most|maximum|peak", max),
        (r"lowest|coldest|smallest|least|minimum", min),
    ):
        if re.search(rf"\b(?:{words})\b", text, re.IGNORECASE):
            out.append(table.text(pick(rows, key=lambda q: q[0])[1], doc["x"]))
    if re.search(r"\b(?:last|latest|today|now)\b", text, re.IGNORECASE):
        out.append(table.text(rows[-1][1], doc["x"]))
    return out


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
        got.pop("decimal", None)  # how the file is written is not a model's to say either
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
