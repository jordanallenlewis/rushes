"""The scene document (``rushes.scene/1``, #1048): objects, and the steps that change them, each on a spoken word.

::

    {"objects": {"tree": {"icon": "tree"}, "acorn": {"icon": "acorn"}},
     "steps": [{"word": 3, "do": "show", "of": "tree"},
               {"word": 5, "do": "become", "of": "acorn", "from": "tree"},
               {"word": 7, "do": "count", "of": "acorn", "number": [5, 6], "label": [7, 9]}]}

Words are counted from the scene's first word. A number, a label and a place are never written down: they are *pointed
at*, ``[first word, last word]``, and read from there, so a scene cannot say what the speaker did not. The one other way
in is a named source: ``{"value": 12, "after": "%", "source": "..."}`` and ``{"text": "...", "source": "..."}``; the
source is then written into the scene.

What a step can ``do``:

- ``show``: the first picture;
- ``next``: another one beside the last, which it comes ``from``, with an arrow; ``become``: one in its place. Both claim
  that one leads to, becomes or holds the other, so the words have to say it;
- ``beside``: another one beside the last, and nothing is claimed; ``fresh``: the stage is cleared for it;
- ``count``: as many of them as the number says; ``share``: "nine out of ten" of them stay, the rest step back;
- ``number``: a number that is not a count of the picture; ``label``: words for it;
- ``map`` / ``place``: a map with the first place, and every next one; ``bar``: one more value of a chart. What the values
  are of is read from the sentence of the first one (`headed`) and written over the chart.

`problems` says in plain words what is wrong with a document; `resolve` reads the numbers and words into it for `build`.

Invariants:
- A chart says what its values are of, in the words that were said, or there is none.
  Test: tests/test_scenes_doc.py::test_a_chart_says_what_it_is_of
- A number or a name that was not said is refused, and so is one shown before it is said. Test: tests/test_scenes_doc.py::test_nothing_that_was_not_said
- An arrow stands only where the words say one thing leads to the next. Test: tests/test_scenes_doc.py::test_an_arrow_needs_the_words
- Every picture but the first comes out of one that is on the stage. Test: tests/test_scenes_doc.py::test_nothing_comes_from_nowhere
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from . import say as Y
from . import shapes as S

LABEL_WORDS = 5
STEPS = 14
MANY = 30  # a crowd from here on stands alone on the stage
ROW = 2  # pictures side by side
ACTS = ("show", "next", "become", "beside", "fresh", "count", "share", "number", "label", "map", "place", "bar")
_SPAN = {"type": "array", "items": {"type": "integer", "minimum": 0}, "minItems": 2, "maxItems": 2}
_ID = "^[a-z][a-z0-9_]{0,23}$"
SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["objects", "steps"],
    "properties": {
        "objects": {
            "type": "object",
            "minProperties": 1,
            "maxProperties": 8,
            "propertyNames": {"pattern": _ID},
            "additionalProperties": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"icon": {"type": "string"}, "kind": {"enum": ["icon", "map", "chart"]}},
            },
        },
        "steps": {
            "type": "array",
            "minItems": 1,
            "maxItems": STEPS,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["word", "do", "of"],
                "properties": {
                    "word": {"type": "integer", "minimum": 0},
                    "do": {"enum": list(ACTS)},
                    "of": {"type": "string"},
                    "from": {"type": "string"},
                    "number": {
                        "anyOf": [
                            _SPAN,
                            {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["value", "source"],
                                "properties": {
                                    "value": {"type": "number", "minimum": 0, "maximum": 1e15},
                                    "before": {"type": "string", "maxLength": 3},
                                    "after": {"type": "string", "maxLength": 9},
                                    "source": {"type": "string", "minLength": 3, "maxLength": 60},
                                },
                            },
                        ]
                    },
                    "label": {
                        "anyOf": [
                            _SPAN,
                            {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["text", "source"],
                                "properties": {
                                    "text": {"type": "string", "minLength": 1, "maxLength": 40},
                                    "source": {"type": "string", "minLength": 3, "maxLength": 60},
                                },
                            },
                        ]
                    },
                    "place": _SPAN,
                },
            },
        },
    },
}
NEEDS = {
    "count": "number",
    "share": "number",
    "number": "number",
    "label": "label",
    "map": "place",
    "place": "place",
    "bar": "number",
}


def _number(ref: Any, words: Sequence[Y.Word], share: bool) -> Any:
    """What a ``number`` points at: an Amount, a Share, or None."""
    i, j = ref
    if not 0 <= i <= j < len(words):
        return None
    got = Y._share(words, i)
    if share or (got and got.i1 == j):
        return got if got and got.i1 == j else None
    a = Y.amount(words, i)
    return a if a and a.i1 == j else None


def text_of(words: Sequence[Y.Word], i: int, j: int) -> list[str]:
    """Spoken words as a label shows them: without the punctuation round them."""
    return [re.sub(r"^[^\w$£€]+|[^\w%]+$", "", w.text) for w in words[i : j + 1]]


def headed(doc: dict, words: Sequence[Y.Word]) -> dict[str, tuple[int, int]] | None:
    """What the chart of ``doc`` is about, as words: its ``subject``, and what a percentage is ``of`` where that is said.
    Empty when nobody says it, None without a chart."""
    first = next((s for s in doc["steps"] if s["do"] == "bar"), None)
    if first is None:
        return None
    if not isinstance(first["number"], list) or not isinstance(a := _number(first["number"], words, False), Y.Amount):
        return {}
    if (got := Y.subject(words, a)) is None:
        return {}
    return {"subject": got, **({"of": a.label} if a.label and "%" in a.format["after"] else {})}


def opens(doc: dict, words: Sequence[Y.Word]) -> int:
    """The word a scene begins on: that of its first picture, or the one that says what its chart is about."""
    return min([doc["steps"][0]["word"], *(headed(doc, words) or {}).get("subject", ())[:1]])


def problems(doc: Any, words: Sequence[Y.Word]) -> list[str]:
    """What is wrong with ``doc``, each with its place; empty when it can be drawn."""
    import jsonschema  # noqa: PLC0415

    found = [
        f"{'/'.join(map(str, e.absolute_path)) or 'scene'}: {e.message[:160]}"
        for e in sorted(jsonschema.Draft202012Validator(SCHEMA).iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))
    ]
    if found:
        return found[:6]
    objects = doc["objects"]
    for id_, o in objects.items():
        kind = o.get("kind", "icon")
        if kind == "icon" and o.get("icon") not in S.icons():
            found.append(f"objects/{id_}: there is no picture called {o.get('icon')!r}")
    there: list[str] = []
    counted: set[str] = set()
    last = -1
    for k, s in enumerate(doc["steps"]):
        at, do, of, w = f"steps/{k}", s["do"], s["of"], s["word"]
        if of not in objects:
            found.append(f"{at}: no object is called {of!r}")
            continue
        kind = objects[of].get("kind", "icon")
        if w >= len(words):
            found.append(f"{at}: the scene has {len(words)} words, not {w + 1}")
            continue
        if w < last:
            found.append(f"{at}: the steps are not in the order they are said")
        last = max(last, w)
        if (need := NEEDS.get(do)) and need not in s:
            found.append(f"{at}: {do} needs a {need}")
            continue
        if do == "show" and there:
            found.append(f"{at}: only the first picture is shown; the others come from one that is there (next, become)")
        elif do in ("next", "become"):
            if s.get("from") not in there:
                found.append(f"{at}: {of} comes from {s.get('from')!r}, which is not on the stage")
            elif not Y.linked(words, w, objects[s["from"]].get("icon", "")):
                found.append(f"{at}: the words do not say that {s['from']} leads to, becomes or holds {of} (use beside or fresh)")
            if of in there or kind != "icon":
                found.append(f"{at}: {of} cannot come in here")
        elif do in ("beside", "fresh"):
            if of in there or kind != "icon" or not there:
                found.append(f"{at}: {of} cannot come in here")
        elif do == "map":
            if kind != "map" or of in there:
                found.append(f"{at}: {of} is not a new map")
        elif do == "bar":
            if kind != "chart":
                found.append(f"{at}: {of} is not a chart")
        elif do != "show" and of not in there:
            found.append(f"{at}: {of} is not on the stage")
        if do in ("count", "share") and kind != "icon":
            found.append(f"{at}: a {kind} cannot be counted")
        if do == "place" and kind != "map":
            found.append(f"{at}: {of} is not a map")
        ref = s.get("number")
        if isinstance(ref, list):
            got = _number(ref, words, do == "share")
            if got is None:
                found.append(f"{at}: no number is said on words {ref[0]} to {ref[1]}")
            else:
                if w < ref[0]:
                    found.append(f"{at}: the number would be seen before it is said")
                if isinstance(got, Y.Amount) and got.below:
                    found.append(f"{at}: the number is said to be below zero, and would be shown without its minus")
                if do in ("number", "bar") and isinstance(got, Y.Share):
                    found.append(f"{at}: a share needs do = share")
                elif do == "count" and isinstance(got, Y.Amount) and (got.size < 2 or got.size != int(got.size)):
                    found.append(f"{at}: {got.value:g} is not a count")
        if do == "share" and of not in counted:
            found.append(f"{at}: count {of} first, then show the share")
        if do == "count":
            counted.add(of)
        ref = s.get("label")
        if isinstance(ref, list) and not (0 <= ref[0] <= ref[1] < len(words) and ref[1] - ref[0] < LABEL_WORDS):
            found.append(f"{at}: a label is 1 to {LABEL_WORDS} of the words said")
        if "place" in s:
            p = Y.place(words, s["place"][0]) if s["place"][0] < len(words) else None
            if p is None or p.j != s["place"][1]:
                found.append(f"{at}: no place is named on words {s['place'][0]} to {s['place'][1]}")
            elif w < p.i:
                found.append(f"{at}: the place would be seen before it is said")
        # what is on the stage after it
        if do == "become" and s.get("from") in there:
            there[there.index(s["from"])] = of
        elif do == "fresh" or (do in ("map", "bar") and of not in there):
            there = [of]
        elif (
            do == "count"
            and isinstance(s.get("number"), list)
            and (got := _number(s["number"], words, False))
            and getattr(got, "size", 0) >= MANY
        ):
            there = [of]  # a crowd takes the whole stage
        elif do in ("show", "next", "beside") and of not in there:
            there = [*there, of][-ROW:]
    if not found and headed(doc, words) == {}:
        found.append("the words do not say what the values of the chart are of")
    return found[:8]


def resolve(doc: dict, words: Sequence[Y.Word]) -> dict:
    """The document with its numbers, labels and places read from the words: what `build` takes."""
    steps, sources = [], []
    for s in doc["steps"]:
        out: dict[str, Any] = {"word": s["word"], "do": {"next": "flow"}.get(s["do"], s["do"]), "of": s["of"]}
        if "from" in s:
            out["from"] = s["from"]
            out["each"] = Y.linked(words, s["word"], doc["objects"][s["from"]].get("icon", "")) == "each"
        ref = s.get("number")
        if isinstance(ref, dict):
            v = float(ref["value"])
            fmt = {
                "before": ref.get("before", ""),
                "after": ref.get("after", ""),
                "decimals": 0 if v == int(v) else 1,
                "group": v >= 1000,
            }
            out |= {"value": v, "size": v, "n": int(v), "format": fmt, "until": s["word"]}
            sources.append(ref["source"])
        elif ref is not None:
            got = _number(ref, words, s["do"] == "share")
            out["until"] = got.i1
            if isinstance(got, Y.Share) and s["do"] == "count":
                out["n"] = got.whole * got.times
            elif isinstance(got, Y.Share):
                out["n"] = got.part * got.times
                if got.times == 1:
                    out["value"] = float(got.part)
                out["format"] = {"before": "", "after": f" of {got.whole}", "decimals": 0, "group": False}
            else:
                out |= {"value": got.value, "size": got.size, "n": int(got.size), "format": got.format}
        ref = s.get("label")
        if isinstance(ref, dict):
            out["label"] = {"words": ref["text"].split(), "on": [s["word"]] * len(ref["text"].split())}
            sources.append(ref["source"])
        elif ref is not None:
            year = Y._year(words, ref[0])
            if year and year.i1 == ref[1]:
                out["label"] = {"words": [str(year.value)], "on": [ref[1]]}
            else:
                out["label"] = {"words": text_of(words, *ref), "on": list(range(ref[0], ref[1] + 1))}
                if s["do"] == "share" and (what := Y.fate(words, ref[1])):
                    out["what"] = {"words": text_of(words, *what), "word": what[0]}
        if "place" in s:
            p = Y.place(words, s["place"][0])
            assert p is not None
            out["place"] = {"lon": p.lon, "lat": p.lat, "land": p.land}  # a country lights up when it is named itself
            out.setdefault("label", {"words": text_of(words, p.i, p.j), "on": list(range(p.i, p.j + 1))})
        steps.append(out)
    objects = {k: {"kind": "icon", **v} for k, v in doc["objects"].items()}
    for name, (i, j) in (headed(doc, words) or {}).items():
        of = next(s["of"] for s in doc["steps"] if s["do"] == "bar")
        objects[of][name] = {"words": text_of(words, i, j), "word": i}
    return {
        "objects": objects,
        "steps": steps,
        "sources": list(dict.fromkeys(sources)),
    }
