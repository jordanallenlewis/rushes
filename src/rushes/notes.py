"""Timecoded notes in plain words (``feedback.json`` ``notes``): a small deterministic phrasebook turns a note into a
patch, so the common ones need no model and no review-pack id.

A note is ``{t, text, scope}``: ``t`` in output seconds, ``scope`` ``video`` (this video, the default) or ``always``.
The first phrase that matches names the note's **intent**:

- **local** intents act on what is at ``t``: cut the sentence there, keep the removed sentence at the cut there, hide
  the caption, zoom, graphic or b-roll there. They patch ``edits.json`` for this video only.
- **style** intents change one profile key from the value the profile gives it (so applying a note twice sets the
  same value): ``video`` writes a per-take value into ``edits.json`` ``profile``; ``always`` writes a locked key with
  provenance into the profile file (``rushes.profile_edit``).

``resolve`` is pure. A note no phrase matches is ``not_understood``; one that matches but finds nothing at ``t``
is ``no_target``; one with several candidates is ``needs_pick`` (with the options). Both are listed in the report.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

SCOPES = ("video", "always")

# (intent, pattern): the first match wins, so specific phrases come before general ones.
PHRASES: tuple[tuple[str, str], ...] = (
    ("no_music", r"\b(no|cut|drop|remove|lose|kill|without)( the)? music\b"),
    ("music_quieter", r"\bmusic\b.*\b(too loud|louder than|quieter|down)\b|\b(quieter|lower) music\b"),
    ("music_louder", r"\bmusic\b.*\b(too quiet|too soft|louder|up)\b|\blouder music\b|\bcan'?t hear (the )?music\b"),
    ("no_sfx", r"\bno (sound effects|sfx)\b|\b(drop|remove|lose|cut) (the |all )?(sound effects|sfx)\b"),
    ("fewer_sfx", r"\b(too many|fewer|less) (sound effects|sfx)\b"),
    ("fewer_zooms", r"\b(too many|fewer|less) (zooms|zooming|punch[- ]ins)\b|\bzooms? too often\b"),
    ("captions_smaller", r"\bcaptions?\b.*\btoo (big|large)\b|\bsmaller captions?\b|\bcaptions?\b.*\bsmaller\b"),
    ("captions_bigger", r"\bcaptions?\b.*\btoo (small|tiny)\b|\b(bigger|larger) captions?\b|\bcaptions?\b.*\b(bigger|larger)\b"),
    ("captions_higher", r"\bcaptions?\b.*\b(higher|up)\b"),
    ("captions_lower", r"\bcaptions?\b.*\b(lower|down)\b"),
    ("hide_caption", r"\b(hide|remove|drop|no|lose)\b.*\bcaption\b"),
    ("no_zoom", r"\b(no|don'?t|remove|drop|lose|kill)\b.*\b(zoom|punch[- ]in)\b"),
    ("no_broll", r"\b(no|remove|drop|lose|kill)\b.*\bb[- ]?roll\b"),
    ("no_graphic", r"\b(no|remove|drop|lose|kill|hide)\b.*\b(graphic|lower third|title card|card)\b"),
    ("keep_this", r"\b(put|bring) (this|that|it) back\b|\bkeep (this|that|it)\b|\brestore\b|\bdon'?t cut\b"),
    ("tighter", r"\btoo slow\b|\bpauses? (are |is )?too long\b|\btighter\b|\bspeed (it |this )?up\b|\bdrags\b"),
    ("looser", r"\btoo (fast|tight|rushed)\b|\brushed\b|\bbreathing room\b|\bpauses? (are |is )?too short\b"),
    (
        "cut_this",
        r"^(cut|remove|drop|lose|delete)\b|\b(cut|remove|drop|lose|delete) (this|that|it|the (sentence|line|bit|part))\b"
        r"|\b(don'?t|do not) need (this|that|it)\b|\bunnecessary\b",
    ),
)
_COMPILED = tuple((i, re.compile(p)) for i, p in PHRASES)

# local intent -> the review-pack section whose entry at t is rejected
LOCAL = {
    "cut_this": "cuts",
    "keep_this": "removed",
    "hide_caption": "captions",
    "no_zoom": "moves",
    "no_graphic": "graphics",
    "no_broll": "broll",
}
# style intent -> (profile key, op, amount): mul / add on the profile's value (clamped to the schema), set, or fewer
# (half, at least 1; 0 means the style's preset, so it becomes FEWER_FROM_PRESET)
STYLE: dict[str, tuple[str, str, Any]] = {
    "captions_smaller": ("captions.size", "mul", 0.85),
    "captions_bigger": ("captions.size", "mul", 1.15),
    "captions_higher": ("captions.position", "add", -0.03),
    "captions_lower": ("captions.position", "add", 0.03),
    "music_quieter": ("sound.music_under_db", "add", 3),
    "music_louder": ("sound.music_under_db", "add", -3),
    "no_music": ("sound.music", "set", "none"),
    "tighter": ("cut.max_pause", "mul", 0.8),
    "looser": ("cut.max_pause", "mul", 1.25),
    "fewer_zooms": ("moves.max_per_min", "fewer", 4),
    "fewer_sfx": ("sound.sfx_max_per_min", "fewer", 2),
    "no_sfx": ("sound.sfx", "set", "off"),
}
EDGE_S = 1.5  # s: how far from a cut a "keep this" note may be


def normal(text: str) -> str:
    return " ".join(str(text).lower().replace("\u2019", "'").replace("\u2018", "'").split())


def intent(text: str) -> str | None:
    """The note's intent, or None when no phrase matches."""
    t = normal(text)
    return next((i for i, p in _COMPILED if p.search(t)), None)


def style_value(key: str, op: str, amount: Any, base: Any, bounds: tuple[float | None, float | None] = (None, None)) -> Any:
    """The new value of ``key`` for a style intent, from the profile's ``base`` value, clamped to ``bounds``."""
    if op == "set":
        return amount
    if op == "fewer":
        v = amount if not base else max(1, int(base) // 2)
        return type(base)(v) if isinstance(base, (int, float)) and not isinstance(base, bool) else v
    v = float(base) * amount if op == "mul" else float(base) + amount
    v = round(v, 4) if isinstance(base, float) or op == "mul" else float(round(v))
    lo, hi = bounds
    v = min(hi, v) if hi is not None else v
    v = max(lo, v) if lo is not None else v
    return v if isinstance(base, float) or op == "mul" else type(base)(v)


def _at(entries: list[dict], t: float, sec: str) -> list[dict]:
    a, b = ("t0", "t1") if sec == "captions" else ("out0", "out1")
    return [e for e in entries if e.get(a) is not None and float(e[a]) <= t < float(e[b])]


def _sentence_at(pack: dict, t: float, sentences: list[dict] | None) -> tuple[list[dict], dict | None]:
    """(candidates, piece): the kept sentence(s) of the piece on screen at ``t``."""
    pieces = _at(pack.get("cuts") or [], t, "cuts")
    if not pieces:
        return [], None
    p = pieces[0]
    sids = [int(s) for s in p.get("sids") or []]
    if sentences:
        src = float(p["src0"]) + (t - float(p["out0"]))
        S = {int(s["id"]): s for s in sentences}
        hit = [S[s] for s in sids if s in S and float(S[s]["t0"]) - 0.05 <= src < float(S[s]["t1"]) + 0.05]
        if hit:
            return hit[:1], p
        return [S[s] for s in sids if s in S], p
    return [{"id": s} for s in sids], p


def _removed_at(pack: dict, t: float) -> list[dict]:
    """Removed sentences at the cut nearest ``t`` (within ``EDGE_S``): those between the two pieces it joins."""
    cuts = sorted(pack.get("cuts") or [], key=lambda c: float(c["out0"]))
    best = None
    for i in range(len(cuts) + 1):
        at = float(cuts[i]["out0"]) if i < len(cuts) else float(cuts[-1]["out1"]) if cuts else 0.0
        if abs(at - t) <= EDGE_S and (best is None or abs(at - t) < best[0]):
            best = (abs(at - t), i)
    if best is None:
        return []
    i = best[1]
    lo = float(cuts[i - 1]["src1"]) if i > 0 else float("-inf")
    hi = float(cuts[i]["src0"]) if i < len(cuts) else float("inf")
    return [r for r in pack.get("removed") or [] if float(r["src0"]) >= lo - 0.05 and float(r["src1"]) <= hi + 0.05]


def resolve(
    note: dict,
    pack: dict,
    sentences: list[dict] | None,
    base: Callable[[str], Any],
    bounds: Callable[[str], tuple[float | None, float | None]] = lambda k: (None, None),
) -> dict:
    """What one note does: ``{status, intent, scope, ...}``. ``applied`` notes carry either ``reject`` (a review-pack
    decision id to reject), ``cut``/``keep`` (sentence ids) or ``key``/``value`` (a style key)."""
    t, scope = float(note["t"]), str(note.get("scope") or "video")
    out: dict = {"t": t, "text": note["text"], "scope": scope}
    i = intent(note["text"])
    if i is None:
        return out | {"status": "not_understood", "why": "no phrase in the phrasebook matches it"}
    out["intent"] = i
    if i in STYLE:
        key, op, amount = STYLE[i]
        return out | {"status": "applied", "key": key, "value": style_value(key, op, amount, base(key), bounds(key))}
    if scope == "always":
        out["warning"] = "a note about one moment applies to this video only"
    if i == "cut_this":
        cands, _p = _sentence_at(pack, t, sentences)
        if len(cands) == 1:
            return out | {"status": "applied", "cut": [int(cands[0]["id"])]}
        if not cands:
            return out | {"status": "no_target", "why": "no kept sentence is on screen there"}
        return out | {"status": "needs_pick", "options": [{"cut": [int(c["id"])], "text": c.get("text", "")} for c in cands]}
    if i == "keep_this":
        cands = _removed_at(pack, t)
        if len(cands) == 1:
            return out | {"status": "applied", "keep": [int(cands[0]["sid"])]}
        if not cands:
            return out | {"status": "no_target", "why": f"no removed sentence at a cut within {EDGE_S} s"}
        return out | {"status": "needs_pick", "options": [{"keep": [int(c["sid"])], "text": c.get("text", "")} for c in cands]}
    sec = LOCAL[i]
    cands = _at(pack.get(sec) or [], t, sec)
    if len(cands) == 1:
        return out | {"status": "applied", "reject": cands[0]["id"]}
    if not cands:
        return out | {"status": "no_target", "why": f"nothing in {sec} is on screen there"}
    return out | {"status": "needs_pick", "options": [{"reject": c["id"]} for c in cands]}
