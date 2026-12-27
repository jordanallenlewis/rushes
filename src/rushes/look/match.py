"""How close an edit came to a look: two readings compared part by part, each 0 to 100, with what differs.

The edit is read the same way as the video whose look it follows, from its finished picture and sound, so the score holds
what a viewer sees and not what the settings promised. A trait nearly every video has (plain letters, a wide picture, no
music) counts little when both have it: agreeing there proves little. From the whole, what two unrelated videos agree on by
chance is taken off, so that 0 is a stranger and 100 the video itself.

Invariants:
- A video scores 100 against itself; two unlike looks score under 40. Test: tests/test_look_match.py::test_the_score_is_honest
- What could not be read or was asked and not answered is unknown: it is no difference wanted, and where little is left to
  compare there is no score. Test: tests/test_look_match.py::test_a_look_that_could_hardly_be_read_gives_no_score
- What the person chose differently, or Rushes has no setting for, is listed as kept on purpose and not held against the
  edit. Test: tests/test_look_match.py::test_a_difference_kept_on_purpose_is_named_and_not_counted
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .read import apart, rgb_of

SCHEMA = "rushes.look-match/1"
ENOUGH = 0.5  # with less of the look compared than this share of its weight, a score would say nothing
CHANCE = 0.3  # what two videos that have nothing to do with each other agree on (`python -m tests.look_set strangers`)
COMMON = 0.25  # the weight of agreeing on what nearly every video has
TITLES = {
    "words": "How words are shown", "letters": "Letters", "case": "Capitals", "size": "Size of the letters", "place": "Where they stand", "amount": "How much at once",
    "ink": "Colour of the words", "accent": "Second colour", "edge": "Edge of the letters", "entrance": "How they come in",
    "shape": "Shape of the picture", "changes": "From one picture to the next", "pace": "Pace", "music": "Music", "hits": "Sounds on changes",
}  # fmt: skip
WEIGHT = {"words": 3, "letters": 4, "ink": 3, "accent": 2, "place": 2, "amount": 2, "entrance": 2, "case": 1.5, "edge": 1, "size": 1, "shape": 1, "changes": 0.5, "pace": 0.5, "music": 1, "hits": 0.5}  # fmt: skip

# what each part is judged by: where one of these could not be told in either video, the part is not counted
FROM = {
    "words": ["text.kind"], "letters": ["text.serif"], "case": ["text.upper"], "size": ["text.size"], "place": ["text.side"], "ink": ["colour.ink"],
    "accent": ["colour.accent"], "edge": ["text.outline", "text.box"], "entrance": ["text.entrance"], "music": ["sound.music"], "hits": ["sound.hits"], "changes": ["change.kind"], "amount": ["text.single", "text.lines"], "pace": ["rhythm.cuts_per_min"],
}  # fmt: skip
TOLD = 0.7  # as in `rushes.look.read.SURE`: what would be asked is not counted either


def _fall(x: float, full: float, none: float) -> float:
    """1 up to ``full``, 0 from ``none`` on, straight between."""
    return min(1.0, max(0.0, (none - x) / (none - full)))


def _ratio(a: float, b: float) -> float:
    return max(a, b) / max(1e-6, min(a, b))


def _colour(a: str, b: str) -> float:
    return _fall(apart(rgb_of(a), rgb_of(b)), 10, 40)


def _letters(a: Callable, b: Callable) -> tuple[float, bool]:
    def like(pre: str) -> float:
        pen = _fall(_ratio(a(f"{pre}.pen", 0.12), b(f"{pre}.pen", 0.12)), 1.15, 1.7)
        same = [a(f"{pre}.{k}", False) == b(f"{pre}.{k}", False) for k in ("serif", "narrow", "italic")]
        return pen if all(same) else 0.0

    score = like("text")
    if a("text.kind") == "large" and a("text.big.pen") is not None:
        score = (score + (like("text.big") if b("text.big.pen") is not None else 0.0)) / 2
    plain = not any(a(f"text.{k}", False) for k in ("serif", "narrow", "italic"))
    return score, plain


def _part(name: str, a: Callable, b: Callable) -> tuple[float, bool] | None:  # noqa: PLR0911, PLR0912
    """(how alike 0..1, whether agreeing is common); None where the look has nothing to compare."""
    words = a("text.kind") != "none"
    both = words and b("text.kind") != "none"
    if name == "words":
        return float(a("text.kind") == b("text.kind")), a("text.kind") == "captions"
    if name in ("amount", "letters", "case", "size", "place", "ink", "accent", "edge", "entrance") and not both:
        return (0.0, False) if words else None
    if name == "letters":
        return _letters(a, b)
    if name == "case":
        return float(a("text.upper", False) == b("text.upper", False)), not a("text.upper", False)
    if name == "size":
        return _fall(_ratio(a("text.size", 0.05), b("text.size", 0.05)), 1.12, 1.6), False
    if name == "place":
        if a("text.kind") != b("text.kind"):
            return 0.0, False
        if a("text.kind") == "large":
            return float(a("text.side") == b("text.side")), a("text.side") == "both"
        beside = a("text.side", "middle") == b("text.side", "middle")
        return _fall(abs(a("text.y") - b("text.y")), 0.03, 0.16) * (1.0 if beside else 0.5), a("text.y") > 0.84 and beside
    if name == "amount":
        if "large" in (a("text.kind"), b("text.kind")):
            return None
        if bool(a("text.single")) != bool(b("text.single")):
            return 0.0, False
        same = bool(a("text.single")) or a("text.lines", 1) == b("text.lines", 1)
        return (1.0 if same else 0.3), not a("text.single") and a("text.lines", 1) == 1
    if name == "ink":
        light = all(v > 225 for v in rgb_of(a("colour.ink")))
        return _colour(a("colour.ink"), b("colour.ink")), light
    if name == "accent":
        x, y = a("colour.accent", ""), b("colour.accent", "")
        if not x:
            return float(not y), True
        return (0.75 * _colour(x, y) + 0.25 * float(a("colour.job") == b("colour.job")) if y else 0.0), False
    if name == "edge":
        if a("text.kind") == "large":
            return None
        x, y = a("text.box", 0.0), b("text.box", 0.0)
        if x or y:
            p, q = a("text.plate", "#000000"), b("text.plate", "#000000")
            return (_fall(abs(x - y), 0.15, 0.6) * _colour(p, q) if x and y else 0.0), False
        x, y = a("text.outline", 0.0), b("text.outline", 0.0)
        if x and y:
            return _fall(_ratio(x, y), 1.4, 3.0) * _colour(
                a("text.edge_colour", "#0a0a0a"), b("text.edge_colour", "#0a0a0a")
            ), False
        return float(bool(x) == bool(y)), not x
    if name == "entrance":
        x, y = a("text.entrance"), b("text.entrance")
        soft = {"fade", "rise"}
        return (1.0 if x == y else 0.5 if {x, y} <= soft else 0.0), x == "none"
    if name == "shape":
        return _fall(_ratio(a("frame.shape"), b("frame.shape")), 1.03, 1.3), abs(a("frame.shape") - 16 / 9) < 0.03
    if name == "changes":
        x, y = a("change.kind", "cut"), b("change.kind", "cut")
        return (1.0 if x == y else 0.4 if "cut" not in (x, y) else 0.0), x == "cut"
    if name == "pace":
        x, y = a("rhythm.cuts_per_min", 0.0), b("rhythm.cuts_per_min", 0.0)
        return _fall(abs(x - y) / max(4.0, x), 0.2, 1.0), False
    if name == "music":
        x, y = a("sound.music", False), b("sound.music", False)
        if x and y and a("sound.under_db") is not None and b("sound.under_db") is not None:
            return _fall(abs(a("sound.under_db") - b("sound.under_db")), 4, 16), False
        return float(x == y), not x
    x, y = a("sound.hits", False), b("sound.hits", False)
    return float(x == y), not x


def compare(look: dict, edit: dict, kept: list[dict] | None = None) -> dict:
    """``{schema, score, parts, kept}``: the reading of an edit held against the reading of the look it follows. ``kept``:
    ``[{part, what, why}]``, the differences wanted, and with ``unknown`` what nobody could tell (`rushes.look.save`)."""

    def of(doc: dict) -> Callable:
        return lambda name, default=None: doc["values"][name]["value"] if name in doc["values"] else default

    a, b = of(look), of(edit)
    wanted: dict[str, dict] = {k["part"]: k for k in kept or [] if k.get("part") and not k.get("unknown")}
    asked = {k["part"] for k in kept or [] if k.get("unknown")}
    parts, total, full, compared, might = [], 0.0, 0.0, 0.0, 0.0
    for name, title in TITLES.items():
        got = _part(name, a, b)
        if got is None:
            continue
        like, common = got
        needs = FROM.get(name, [])
        if name == "edge" and (a("text.box", 0.0) or b("text.box", 0.0)):
            needs = ["text.box"]  # nobody can tell an outline under a box, and it is the box that is seen
        told = all(x["values"][k]["sure"] >= TOLD for x in (look, edit) for k in needs if k in x["values"])
        might += WEIGHT[name]
        if name in asked or (not told and name not in wanted):
            parts.append({"part": name, "title": title, "score": None, "on_purpose": False})
            continue
        on_purpose = name in wanted and like < 0.95
        row: dict[str, Any] = {"part": name, "title": title, "score": round(100 * like), "on_purpose": on_purpose}
        if on_purpose:
            row["why"] = wanted[name]["why"]
        else:
            w = WEIGHT[name] * (COMMON if common and like > 0.5 else 1.0)
            total, full, compared = total + w * like, full + w, compared + WEIGHT[name]
        parts.append(row)
    out = {
        "schema": SCHEMA,
        "score": round(100 * max(0.0, total / full - CHANCE) / (1 - CHANCE)) if full else None,
        "parts": parts,
        "kept": list(kept or []),
    }
    known = {p["part"] for p in parts if p["score"] is not None and not p["on_purpose"]}
    if compared < ENOUGH * might or "words" not in known:
        out |= {"score": None, "why": "Too little of the look could be read, or is wanted, to give a score."}
    return out


def text_report(d: dict) -> str:
    lines = [f"look: {d['score']}/100" if d["score"] is not None else f"look: no score. {d['why']}"]
    lines += [
        f"  {p['title']}: {'could not be told' if p['score'] is None else p['score']}"
        + (f" (not counted: {p['why']})" if p["on_purpose"] else "")
        for p in d["parts"]
    ]
    more = [k for k in d["kept"] if not any(p["part"] == k.get("part") for p in d["parts"])]
    lines += [f"  not counted: {k['what']}. {k['why']}" for k in more]
    return "\n".join(lines)
