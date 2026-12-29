"""Timecoded notes in plain words (``feedback.json`` ``notes``): a small deterministic phrasebook turns a note into a
patch, so the common ones need no model and no review-pack id.

A note is ``{t, text, scope}``: ``t`` in output seconds, ``scope`` ``video`` (this video, the default) or ``always``.
Check the whole note for a sentence cut first. Otherwise the first matching phrase gives the intent.

- **local** intents act on what is at ``t``: cut the sentence there (one that the note names, "remove the last sentence",
  is that one wherever ``t`` is: `rushes.sentence_ref`), keep the removed sentence at the cut there, hide
  the caption, zoom, graphic or b-roll there, hold the b-roll insert or graphic there longer or shorter. They patch
  ``edits.json`` for this video only. A note drawn on the frame (``mark``, #601) goes to the decision it marks.
- **style** intents change one profile key from its current value: ``video`` writes a per-take value into ``edits.json``
  ``profile``; ``always`` writes a locked key with provenance into the profile file (``rushes.profile_edit``).

``resolve`` is pure. A note no phrase matches is ``not_understood``; one that matches but finds nothing at ``t``
is ``no_target``; one with several candidates is ``needs_pick`` (with the options). Both are listed in the report.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

from . import sentence_ref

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
    ("hold_longer", r"\b(hold|keep|leave|show|stay)s?\b.*\blonger\b"),
    ("hold_shorter", r"\b(hold|keep|leave|show|stay)s?\b.*\bshorter\b"),
    ("keep_this", r"\b(put|bring) (this|that|it) back\b|\bkeep (this|that|it)\b|\brestore\b|\bdon'?t cut\b"),
    (
        "tighter",
        r"\bshorter pauses\b|\btoo slow\b|\bpauses? (are |is )?too long\b|\btighter\b|\bspeed (it |this )?up\b|\bdrags\b",
    ),
    ("looser", r"\blooser\b|\btoo (fast|tight|rushed)\b|\brushed\b|\bbreathing room\b|\bpauses? (are |is )?too short\b"),
    (
        "cut_this",
        r"^(?:please,? )?(?:cut|remove|drop|lose|delete) "
        r"(?:(?:this|that)(?: (?:sentence|line|bit|part))?|it|the (?:sentence|line|bit|part))(?:,? please)?[.!]*$",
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
    "remove_fillers": ("cut.fillers", "set", "remove"),
    "tighter": ("cut.max_pause", "mul", 0.8),
    "looser": ("cut.max_pause", "mul", 1.25),
    "fewer_zooms": ("moves.max_per_min", "fewer", 4),
    "fewer_sfx": ("sound.sfx_max_per_min", "fewer", 2),
    "no_sfx": ("sound.sfx", "set", "off"),
}
# hold intents -> the sign of the change to the length on screen of the b-roll insert or graphic at t
HOLD = {"hold_longer": 1, "hold_shorter": -1}
HOLD_SECTIONS = ("broll", "graphics")
HOLD_DEFAULT_S = 1.0  # s: "a little longer", with no number
HOLD_MIN_S = 0.5  # s: the shortest length a note sets
_NUMBER = {"a": 1.0, "an": 1.0, "one": 1.0, "two": 2.0, "three": 3.0, "four": 4.0, "five": 5.0, "half a": 0.5}
_NUMBER |= {"six": 6.0, "seven": 7.0, "eight": 8.0, "nine": 9.0, "ten": 10.0}
_SECONDS = re.compile(r"\b(\d+(?:\.\d+)?|half a|an?|one|two|three|four|five|six|seven|eight|nine|ten) ?(?:s|secs?|seconds?)\b")
ONE_MOMENT = "a note about one moment applies to this video only"
EDGE_S = 1.5  # s: how far from a cut a "keep this" note may be


def normal(text: str) -> str:
    return " ".join(str(text).lower().replace("\u2019", "'").replace("\u2018", "'").split())


def cleanup(text: str) -> str | None:
    """Only whole requests for the entire video. A single “uh” can name a spoken word."""
    t = re.sub(r"^please,? |,? please$", "", normal(text).rstrip(".! "), count=1)
    fillers = ("remove filler words", "remove the filler words", "remove fillers", "remove the fillers")
    sounds = ("remove the ums", "remove the uhs", "cut the ums", "take out the uhs and ums")
    if t in fillers or t in sounds:
        return "remove_fillers"
    if t in ("cut the dead air", "remove the dead air", "remove pauses", "remove the pauses", "remove silences"):
        return "tighter"
    return None


def intent(text: str) -> str | None:
    """The note's intent, or None when no phrase matches."""
    if style := cleanup(text):
        return style
    t = normal(text)
    if sentence_ref.points_here(t) or re.fullmatch(r"(?:(?:we|i|you) )?(?:don'?t|do not) need (?:this|that|it)[.!]*", t):
        return "cut_this"
    if re.search(r"\b(?:not|don'?t|never)\b", t):
        if re.search(
            r"\b(?:not|don'?t|never) (?:cut|remove|drop|delete) "
            r"(?:(?:this|that|it)(?: (?:bit|line|sentence|part))?|the (?:sentence|line|bit|part))[.!?]*$",
            t,
        ):
            return "keep_this"
        if re.search(r"\b(?:don'?t|do not) (?:zoom|punch[- ]in)(?: here)?[.!?]*$", t):
            return "no_zoom"
        return "negated" if re.search(r"\bunnecessary\b", t) or any(p.search(t) for _, p in _COMPILED) else None
    return next((i for i, p in _COMPILED if p.search(t)), None)


# Only a time written in the request limits a setting. Every note has a playhead time.
_DIGITS = r"\d+(?:\.\d+)?"
_UNIT = r"(?:s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?)"
_EDGE = r"(?:the )?(?:first|last)"
# A digit can touch its unit ("1m30s"). A word needs a space, or "as" reads as "a second".
_DURATION = rf"(?:(?:{_DIGITS} ?|(?:{'|'.join(_NUMBER)}) ){_UNIT})+"
_TIME = re.compile(
    rf"\b(?:from {_DIGITS} to {_DIGITS}|between {_DIGITS} and {_DIGITS})(?: ?{_UNIT})?\b"
    r"|\b(?:(?:from|to|at|around|near|after|before|until|for|during|between|and|in) )?"
    rf"(?:\d+:\d\d(?::\d\d)?(?:\.\d+)?|{_EDGE} (?:second|minute|hour)|(?:{_EDGE} )?{_DURATION})\b"
)
_WHOLE = {
    "captions_bigger": "make the captions bigger",
    "captions_smaller": "make the captions smaller",
    "captions_higher": "move the captions higher",
    "captions_lower": "move the captions lower",
    "music_louder": "make the music louder",
    "music_quieter": "make the music quieter",
    "no_music": "remove the music",
    "no_sfx": "remove the sound effects",
    "fewer_sfx": "use fewer sound effects",
    "fewer_zooms": "use fewer zooms",
    "tighter": "make the pacing tighter",
    "looser": "make the pacing looser",
    "remove_fillers": "remove filler words",
}


def timed_style(text: str) -> dict | None:
    """Offer a setting without the requested time. The option is an ordinary video note."""
    rest, times = _TIME.subn(" ", normal(text))
    if not times:
        return None
    i = intent(rest.strip(" ,.-–—"))
    if i not in STYLE:
        return None
    proposal = _WHOLE[i]
    why = f"Rushes can {proposal} for the whole video only. Would you like that?"
    return {"intent": i, "status": "needs_pick", "why": why, "options": [{"text": proposal}]}


def relative(note: dict) -> bool:
    i = intent(note["text"])
    return note.get("scope") != "always" and i in STYLE and STYLE[i][1] != "set"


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


def _style_change(i: str, before: Any, value: Any) -> str:
    """Say the step that fits within the limits of this setting."""
    key, _, _ = STYLE[i]
    if key == "captions.size":
        if not before or value == before:
            return f"Caption size at {value * 100:g} % of the frame height"
        return f"Captions {abs(value / before - 1) * 100:.0f} % {'larger' if value > before else 'smaller'}"
    if key == "captions.position":
        where = "" if value == before else " higher" if value < before else " lower"
        return f"Captions{where} at {value * 100:g} % of the frame height"
    if key == "sound.music_under_db":
        how = "" if value == before else " quieter," if value > before else " louder,"
        return f"Music{how} {value:g} dB below the voice"
    if key == "cut.max_pause":
        return f"Pause limit set to {value:g} seconds"
    if key == "moves.max_per_min":
        return f"At most {value:g} zooms per minute"
    if key == "sound.sfx_max_per_min":
        return f"At most {value:g} sound effects per minute"
    return {"no_music": "Music off", "no_sfx": "Sound effects off", "remove_fillers": "Trim filler words where timing allows"}[i]


def seconds_in(text: str) -> float:
    """The seconds a note names ("two seconds longer", "2.5 s"), else ``HOLD_DEFAULT_S``."""
    m = _SECONDS.search(normal(text))
    if not m:
        return HOLD_DEFAULT_S
    w = m.group(1)
    return _NUMBER[w] if w in _NUMBER else float(w)


def marked_ids(note: dict) -> list[str]:
    """The decision ids a note drawn on the frame points at (its ``mark``), the one it was drawn on first."""
    return [str(d) for d in ((note.get("mark") or {}).get("decisions") or [])]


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
        for sid in sids:
            if sid in S and float(S[sid]["t0"]) <= src < float(S[sid]["t1"]):
                return [S[sid]], p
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
    said = [r for r in pack.get("removed") or [] if r.get("sid") is not None]
    return [r for r in said if float(r["src0"]) >= lo - 0.05 and float(r["src1"]) <= hi + 0.05]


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
    if len(note["text"]) > sentence_ref.MAX_TEXT:
        return out | {"status": "not_understood", "why": "Please write a shorter note."}
    i = intent(note["text"])
    named = sentence_ref.find(note["text"], pack, sentences, at=t)
    if named is None:
        if offer := timed_style(note["text"]):
            return out | offer
        if sentence_ref.points_here(note["text"]):
            i = "cut_this"
        elif sentence_ref.asks_to_cut(note["text"]) and not re.fullmatch(
            r"(?:don't|do not|never) (?:cut|remove|drop|delete) (?:this|that|it)(?: (?:sentence|line|part|bit))?"
            r"|(?:remove|drop|lose|kill) this (?:graphic|caption|card|zoom|b-?roll|title card|lower third)",
            sentence_ref.normal(note["text"]),
        ):
            named = sentence_ref.unclear(note["text"], pack, sentences)
        elif i == "keep_this" and sentence_ref.names_one(note["text"]):
            named = sentence_ref.Found(ask="Say “put it back” at the cut where the sentence was, or select it under Removed.")
    if named is not None:  # the words say which sentence: never the one at ``t`` instead
        out["intent"] = i = "keep_this" if i == "keep_this" else "cut_this"
        if scope == "always":
            out["warning"] = ONE_MOMENT
        if named.row:
            return out | {"status": "applied", "cut": [named.row.sid], "target": named.row.piece.get("id")}
        options = [{"cut": [r.sid], "text": r.text} for r in named.options]
        return out | {"status": "needs_pick", "why": named.ask, "options": options}
    if i is None:
        return out | {"status": "not_understood", "why": "no phrase in the phrasebook matches it"}
    if i == "negated":
        return out | {"status": "needs_pick", "why": "clarify which change to make before applying a negated note"}
    out["intent"] = i
    if i in STYLE:
        key, op, amount = STYLE[i]
        before = base(key)
        if op == "mul" and before is None:
            return out | {"status": "no_target", "why": f"Load a profile to change {key}."}
        value = style_value(key, op, amount, before, bounds(key))
        return out | {"status": "applied", "key": key, "value": value, "say": _style_change(i, before, value)}
    if scope == "always":
        out["warning"] = ONE_MOMENT
    if i == "cut_this":
        if not sentence_ref.points_here(note["text"]):  # "remove the intro", "cut to the chase"
            del out["intent"]
            return out | {"status": "not_understood", "why": "it does not say which sentence: “cut this” cuts the one on screen"}
        cands, piece = _sentence_at(pack, t, sentences)
        if len(cands) == 1:
            return out | {"status": "applied", "cut": [int(cands[0]["id"])], "target": (piece or {}).get("id")}
        if not cands:
            return out | {"status": "no_target", "why": "no kept sentence is on screen there"}
        return out | {"status": "needs_pick", "options": [{"cut": [int(c["id"])], "text": c.get("text", "")} for c in cands]}
    if i == "keep_this":
        cands = _removed_at(pack, t)
        if len(cands) == 1:
            return out | {"status": "applied", "keep": [int(cands[0]["sid"])], "target": cands[0].get("id")}
        if not cands:
            return out | {"status": "no_target", "why": f"no removed sentence at a cut within {EDGE_S} s"}
        return out | {"status": "needs_pick", "options": [{"keep": [int(c["sid"])], "text": c.get("text", "")} for c in cands]}
    secs = HOLD_SECTIONS if i in HOLD else (LOCAL[i],)
    cands = [c for sec in secs for c in _at(pack.get(sec) or [], t, sec)]
    # a note drawn on the frame names what it points at (#601): of the candidates, the first one it marks
    marked = [c for m in marked_ids(note) for c in cands if c["id"] == m]
    if marked:
        cands = marked[:1]

    def act(c: dict) -> dict:
        if i not in HOLD:
            return {"reject": c["id"]}
        length = float(c["out1"]) - float(c["out0"])
        return {"change": c["id"], "hold": round(max(HOLD_MIN_S, length + HOLD[i] * seconds_in(note["text"])), 3)}

    if len(cands) == 1:
        return out | {"status": "applied", **act(cands[0])}
    if not cands:
        return out | {"status": "no_target", "why": f"nothing in {' or '.join(secs)} is on screen there"}
    return out | {"status": "needs_pick", "options": [act(c) for c in cands]}


# --------------------------------------------------------------------------------------------------- repeats

PROPOSE_AFTER = 2  # earlier videos with the same note: the second repeat raises a proposal


def signature(note: dict) -> str:
    """What makes two notes "the same note" across videos: the phrasebook intent, else the normalized text."""
    match = intent(note["text"])
    return match if match and match != "negated" else "text:" + normal(note["text"])


def record(
    log: dict, video: str, notes: list[dict], at: str, locks: set[str] | frozenset[str] = frozenset()
) -> tuple[dict, dict]:
    """Record one video's notes in a profile's notes log (pure). Returns the new log and the repeat report: ``rate``
    (the share of this video's notes that repeat a note from an earlier video), ``repeated`` and ``proposals`` (a
    style note seen in at least ``PROPOSE_AFTER`` earlier videos and not yet locked: write it with scope always).
    Recording the same video again replaces its entry; "earlier" is the order videos were first recorded in."""

    def video_id(key: str) -> str:
        if PurePosixPath(key).is_absolute() or PureWindowsPath(key).is_absolute():
            return hashlib.sha256(key.encode()).hexdigest()
        return key

    # Convert legacy path keys before constructing either the log or the public repeat report.
    video = video_id(video)
    videos = {video_id(k): v for k, v in (log.get("videos") or {}).items()}
    order = list(videos)
    earlier_videos = order[: order.index(video)] if video in videos else order
    seen: dict[str, list[str]] = {}
    for v in earlier_videos:
        for s in dict.fromkeys(n["sig"] for n in videos[v]["notes"]):
            seen.setdefault(s, []).append(v)
    rows = [{"t": float(n["t"]), "text": n["text"], "sig": signature(n), "scope": n.get("scope") or "video"} for n in notes]
    repeated = [r for r in rows if r["sig"] in seen]
    rate = round(len(repeated) / len(rows), 4) if rows else 0.0
    proposals = []
    for s in dict.fromkeys(r["sig"] for r in repeated):
        key = STYLE[s][0] if s in STYLE and s != "remove_fillers" else None
        mine = [r for r in rows if r["sig"] == s]
        if key is None or key in locks or len(seen[s]) < PROPOSE_AFTER or all(r["scope"] == "always" for r in mine):
            continue
        proposals.append(
            {
                "intent": s,
                "key": key,
                "videos": [*seen[s], video],
                "note": {"t": mine[0]["t"], "text": mine[0]["text"], "scope": "always"},
                "why": f"the same note in {len(seen[s]) + 1} videos: set scope always to lock {key} in the profile",
            }
        )
    old = videos.get(video)
    entry = {"notes": rows, "repeat_rate": rate, "at": at}
    if old and {k: v for k, v in old.items() if k != "at"} == {k: v for k, v in entry.items() if k != "at"}:
        entry["at"] = old["at"]  # nothing changed: the log stays byte-identical
    videos[video] = entry
    report = {
        "video": order.index(video) + 1 if video in order else len(order) + 1,
        "rate": rate,
        "repeated": [{"t": r["t"], "text": r["text"], "earlier": seen[r["sig"]]} for r in repeated],
        "proposals": proposals,
    }
    return {"videos": videos}, report
