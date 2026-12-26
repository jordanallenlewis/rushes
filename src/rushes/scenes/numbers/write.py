"""A request in plain words to the document of a data picture (#1098): "show the yearly temperature while I say this, and
mark 2023".

`by_rule` reads the request without a model: which kind, which column, what is pointed out, from the words of the request
and what the table holds. `write` lets a model improve that (``llm``: a local one, an API or a signed-in program); its
answer passes the same check, and without one the rules' document stands.

Invariants:
- Only columns the picture uses supply sample values. Test: tests/test_numbers_storyboard.py::test_a_preview_sends_only_the_columns_it_uses
- A spoken year keeps the position where it was heard. Test: tests/test_numbers_write.py::test_a_repeated_word_stays_on_the_year_it_names
- What the request asked for in so many words stays as it was asked, whatever a model answers. Test: tests/test_numbers_write.py::test_a_model_cannot_change_what_was_asked_for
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
from . import wish
from .table import Table, day_of

SECONDS = 60.0
BEFORE_S, AFTER_S = 1.3, 2.9  # a mark needs as long before it, and after it to be read
SYSTEM = (
    "You turn a request into the document of one animated chart or map for a video. Reply with JSON only, the same fields as the "
    "first version you are given. Rules: one idea. title: the idea in at most seven plain words, no colon. note: what is measured. "
    "Never write a value: a row is named by its x, and its figure is read from the file. Title numbers must be in the table. "
    "A note or label can also use a number in the words. marks: the rows of the first version, no other ones, each with "
    "the word it is said on, taken from the words. averages needs two groups from .. to and no marks. map and globe need columns "
    "of latitude and longitude. Do not change file, source, nor what the request asks for: its kind, columns, stretch and rows."
)


def source_of(text: str, raw: str = "") -> str:
    """The source as the request names it, or a line ``# source: ...`` of the file."""
    return wish.take_source(wish.Rest(text)) or wish.in_file(raw)


def said_on(words: Sequence[Y.Word], name: str) -> int | None:
    """The word on which a row's name (a year, a day, a place) is said."""
    want = {w for w in re.findall(r"\w+", name.lower()) if len(w) > 2 or w.isdigit()}
    for i, w in enumerate(words):
        if (year := Y._year(words, i)) and str(year.value) in want:  # noqa: SLF001
            return i
        if set(re.findall(r"\w+", w.text.lower())) & want:
            return i
    return None


def by_rule(text: str, table: Table, words: Sequence[Y.Word], raw: str = "") -> dict:
    """The document the request asks for. ``ValueError`` says what of it was not understood, or what is missing."""
    return _timed(wish.read(text, table, raw), words)


def _timed(got: wish.Wish, words: Sequence[Y.Word]) -> dict:
    """The document of a wish, with each moment on the word that says it."""
    doc = dict(got.doc)
    if "groups" in doc:
        doc["groups"] = [_group(words, g["from"], g["to"], n) for n, g in enumerate(doc["groups"])]
    if n := len(got.marks):
        shares = [0.72] if n == 1 else [0.42 + 0.34 * k / (n - 1) for k in range(n)]
        doc["marks"] = [{**_on(words, m["x"], u), **{k: v for k, v in m.items() if k != "x"}} for m, u in zip(got.marks, shares)]
        _each_its_own(doc["marks"], words)
        doc["marks"].sort(key=lambda m: m.get("t", 0.0))
    return doc


def _on(words: Sequence[Y.Word], x: str, share: float = 0.72) -> dict:
    """A row that is pointed out: on the word that says it, else late in the words, and early enough to be read when
    something else needs the frame right after them."""
    out: dict[str, Any] = {"x": x}
    if words:
        i = said_on(words, day_of(x))
        if i is None:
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
            name = str(m["x"]) if "x" in m else f"{m.get('from', '')} {m.get('to', '')}"
            matches = [i for i, w in enumerate(words) if Y.bare(w.text) == want]
            if len(matches) == 1:
                m["t"] = words[matches[0]].t0
            else:
                m |= {k: v for k, v in _on(words, name).items() if k != "x"}
    return doc


def write(cfg: dict[str, Any] | None, text: str, table: Table, words: Sequence[Y.Word], raw: str = "") -> tuple[dict, dict]:
    """(document, who wrote it). ``cfg``: the profile's ``[llm]``, or None for the rules alone."""
    wanted = wish.read(text, table, raw)
    start = _timed(wanted, words)
    if cfg is None:
        return start, {"by": "rules", "why": ""}
    from ...llm import TierBudget, ask_tiers  # noqa: PLC0415

    def check(data: Any) -> list[str]:
        if not isinstance(data, dict):
            return ["not a document"]
        doc = finished(data)
        return _changed(start, doc, wanted.asked, wanted.marks) or D.problems(doc, table, words)

    def finished(data: dict) -> dict:
        got = json.loads(json.dumps(data))
        got.pop("sha256", None)
        for k in ("decimal", "letters"):  # how the file is written is not a model's to say either
            got.pop(k, None)
        given = got.get("unit") or []  # what it is counted in is not its to say either
        y = got.get("y") or start.get("y") or []
        each = [given] if isinstance(given, str) else given
        if (
            not isinstance(y, list)
            or len(each) != len(y)
            or not all(isinstance(u, str) and c in table.columns and D.unit_said(table, c, u) for u, c in zip(each, y))
        ):
            got.pop("unit", None)
        kept = {k: start[k] for k in ("source", "decimal") if k in start}
        return _times({**got, "file": table.name, **kept}, words)

    def kind(column: str) -> str:
        if table.kind(column) != "number":
            return "text"
        return "year" if wish.steps(table, column) == "year" else "number"

    table = table.told(start.get("decimal"))
    used = [start[k] for k in ("x", "lat", "lon", "reach") if k in start] + start.get("y", [])
    about = {
        "columns": {c: kind(c) for c in table.columns},
        "first": [{c: table.text(r, c) for c in used} for r in range(min(5, len(table.rows)))],
    }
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


_CREDIT = re.compile(r"\b(?:sources?|courtesy|according\s+to|data\s*:|data\s+(?:by|from))\b|\bdata\s*:", re.IGNORECASE)


def _changed(start: dict, doc: dict, asked: set[str], marks: Sequence[dict]) -> list[str]:
    """What a model made of a wish that was plain: a kind, a column, a stretch or a row that nobody asked for."""

    def same(a: Any, b: Any) -> bool:
        return str(a).strip().lower() == str(b).strip().lower() if a is not None and b is not None else a is b

    found = [
        f"{k} was asked for as {start.get(k)!r}" for k in ("kind", "title") if k in asked and not same(start.get(k), doc.get(k))
    ]
    found += [
        f"{k} is {start.get(k)!r}, as the request says"
        for k in ("from", "to", "decimals", "stay")
        if not same(start.get(k), doc.get(k))
    ]
    if (doc.get("y") or []) != start.get("y", []):
        found.append(f"y is {start.get('y')!r}")
    if "kind" not in asked and {doc.get("kind"), start["kind"]} - {"bars", "lines"} and doc.get("kind") != start["kind"]:
        found.append("nobody asked for this kind: bars or lines show every value")
    if not same(doc.get("x", start.get("x")), start.get("x")):
        found.append(f"x is {start.get('x')!r}")
    if "groups" in asked and [(str(g.get("from")), str(g.get("to"))) for g in doc.get("groups") or []] != [
        (str(g["from"]), str(g["to"])) for g in start["groups"]
    ]:
        found.append("the two stretches are the ones the request names")
    for k in ("lat", "lon", "name", "reach", "trail", "start"):
        if doc.get(k, start.get(k)) != start.get(k):
            found.append(f"{k} is {start.get(k)!r}")
    got = doc.get("marks") or []
    if sorted((str(m.get("x")), str(m.get("name", ""))) for m in got) != sorted(
        (str(m["x"]), str(m.get("name", ""))) for m in marks
    ):
        found.append(f"marks are the rows the request names, with their name: {json.dumps(list(marks), ensure_ascii=False)}")
    elif any(
        m["label"] not in [g.get("label") for g in got if same(g.get("x"), m["x"]) and g.get("name", "") == m.get("name", "")]
        for m in marks
        if "label" in m
    ):
        found.append("a label the request gives stays as it is")
    texts = [
        str(doc.get("note", "")),
        str(doc.get("title", "")) if "title" not in asked else "",
        *(str(m.get("label", "")) for m in [*got, *(doc.get("groups") or [])]),
    ]
    if any(_CREDIT.search(t) for t in texts):
        found.append("the source stands under the picture. Do not name one in another text")
    return found[:4]


def _plain(doc: dict) -> dict:
    """Without times: a model names words."""
    out = json.loads(json.dumps(doc))
    for m in [*out.get("marks", []), *out.get("groups", [])]:
        m.pop("t", None)
    return out
