"""Word references for pages. Rules, hand edits and model answers meet here."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .. import doc, say, shapes

TEXT = ("heading", "grid", "flow", "list", "check", "type", "frame")
FIGURES = ("bars", "counter", "split", "row")
SWITCH = ("panel", "full", "screen")
ACTS = (*TEXT, *FIGURES, "device", "clear", *SWITCH)
STEP = {
    "type": "object",
    "required": ["word", "do"],
    "additionalProperties": False,
    "properties": {
        "word": {"type": "integer", "minimum": 0},
        "do": {"enum": list(ACTS)},
        "of": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,23}$"},
        "label": doc._SPAN,
        "number": doc._SPAN,
        "state": {"enum": ["open", "closed"]},
        "icon": {"type": "string", "maxLength": 40},
        "text": {"type": "string", "minLength": 1, "maxLength": 100},
        "file": {"type": "string", "pattern": r"^[\w -]{1,80}\.(jpg|jpeg|png|mp4|mov)$"},
    },
}
SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["page", "steps"],
    "additionalProperties": False,
    "properties": {
        "page": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "side": {"enum": ["left", "right", "auto"]},
                "layout": {"enum": ["panel", "full", "chapter", "screen"]},
                "subject": {"type": "string", "maxLength": 36},
                "topic": {"type": "string", "maxLength": 36},
            },
        },
        "steps": {"type": "array", "minItems": 1, "maxItems": 40, "items": STEP},
    },
}


def problems(data: Any, words: Sequence[say.Word], hand: bool = False) -> list[str]:
    import jsonschema  # noqa: PLC0415

    if err := next(jsonschema.Draft202012Validator(SCHEMA).iter_errors(data), None):
        return [err.message[:160]]
    if not hand and {"subject", "topic"} & data["page"].keys():
        return ["only the editor can add running heads"]
    groups: dict[str, str] = {}
    last = -1
    for s in data["steps"]:
        i, kind = s["word"], s["do"]
        if type(i) is not int or i < last or i >= len(words):
            return ["choose kept words in the order they are said"]
        last = i
        if not hand and {"text", "file", "icon"} & s.keys():
            return ["only the editor can add words or pictures"]
        if "file" in s and kind != "frame":
            return ["a picture needs a frame"]
        if "icon" in s and s["icon"] not in shapes.icons():
            return ["choose a picture from the icon set"]
        if kind in SWITCH:
            if data["page"].get("layout", "panel") != "panel" and kind != "screen":
                return ["start beside the speaker to change the layout"]
            if not groups and data["page"].get("layout") != "screen":
                return ["put a drawing on the page before changing the layout"]
            continue
        if kind == "clear":
            if not groups:
                return ["there is nothing to clear"]
            groups.clear()
            continue
        key = s.get("of", kind)
        if groups.setdefault(key, kind) != kind or len(groups) > 6:
            return ["use up to six blocks with different names"]
        if kind == "device":
            if not s.get("state"):
                return ["say whether the device is open or closed"]
            if not hand and say.bare(words[i].text) not in (
                ("laptop", "open", "opens") if s["state"] == "open" else ("close", "closed", "closes", "shut", "shuts")
            ):
                return ["choose the word that describes the laptop"]
        if kind in TEXT and "label" not in s and not s.get("text", "").strip():
            return ["point to the words for each label"]
        if ref := s.get("label"):
            a, b = ref
            if type(a) is not int or type(b) is not int or not 0 <= a <= b < len(words) or b - a >= 20:
                return ["choose up to twenty words for a label"]
            if kind in ("heading", "type", "flow", "frame", "grid", "check") and a > i and "text" not in s:
                return ["start the drawing on the words it shows"]
            if not all(doc.text_of(words, a, b)):
                return ["the label needs words"]
        if kind in FIGURES:
            ref = s.get("number")
            if not ref or any(type(v) is not int for v in ref) or ref[1] > i:
                return ["point to the whole number before showing it"]
            value = doc._number(ref, words, kind == "split")
            if not value or isinstance(value, say.Amount) and value.below:
                return ["the words do not give this number"]
            if isinstance(value, say.Share):
                if kind != "split" or value.whole * value.times > 24:
                    return ["a split can show up to twenty-four things"]
            elif kind == "row" and (value.size != int(value.size) or not 1 <= value.size <= 16 or value.format["after"]):
                return ["a row can hold one to sixteen things"]
            elif kind == "bars" and (value.format["after"] != "%" or not 0 <= value.value <= 100):
                return ["a bar needs a percentage up to one hundred"]
    if data["page"].get("layout") == "chapter" and (len(data["steps"]) != 1 or kind != "heading"):
        return ["use one heading for a chapter"]
    if data["page"].get("layout") == "screen":
        return [] if len(data["steps"]) == 1 and kind == "screen" else ["a screen page needs just the screen step"]
    return [] if groups else ["finish with a drawing"]


def read(data: dict, words: Sequence[say.Word], hand: bool = False) -> dict:
    if wrong := problems(data, words, hand):
        raise ValueError(wrong[0])
    steps = []
    for s in data["steps"]:
        i, kind = s["word"], s["do"]
        step = {**s, "of": s.get("of", kind), "words": []}
        if "text" in s:
            step["words"] = [(w, i) for w in s["text"].split()]
        elif "label" in s:
            a, b = s["label"]
            step["words"] = [(w, a + j) for j, w in enumerate(doc.text_of(words, a, b))]
            if kind in ("grid", "flow", "frame") and "icon" not in s:
                if hit := next((t for k in range(a, b + 1) if (t := say.thing(words, k)) and t.j <= b), None):
                    step.update(icon=hit.icon, icon_word=hit.j)
                elif a == b and (icon := say._names().get(say.single(say.bare(words[a].text)))) in shapes.icons():
                    step.update(icon=icon, icon_word=a)
        if kind in FIGURES:
            step["amount"] = doc._number(s["number"], words, kind == "split")
        steps.append(step)
    return {"objects": {}, "steps": steps, "page": data["page"]}
