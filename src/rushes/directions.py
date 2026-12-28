"""Typed directions (#453): a reviewer's words about the selected decision or the playhead, as a proposed change.

A small strict grammar reads the common requests: longer or shorter by N seconds, or N seconds long (a graphic's hold,
a B-roll span's length, a piece of the cut), remove this, put this back (a removed sentence), and move the camera or
the captions to a place, select pieces or output times, or set a whole-video option. The grammar must account for the WHOLE direction, after
"please" and end punctuation. Any unaccounted word ("why", "maybe", "if", "than") leaves it unrecognised.
A named target ("the map", "the lower third") must name a real decision. Two requests joined by "and" or
"then" are both understood or neither is. A length is kept to what is possible (the take, the next span or piece, the
end of the video, half a second at least) and the words say so.

Each request becomes a normal feedback entry (``rushes.feedback/1``) or per-take profile value, said in plain words,
that the reviewer sees before Apply; nothing is written here. Anything it does not understand goes to the language
model through the feedback ``propose`` path when the profile sets one up (``rushes feedback parse --propose``);
otherwise it stays a note, and the answer says plainly that it was NOT applied (ADR 0002: a model only proposes, and
code checks every proposal like a feedback entry).
"""

from __future__ import annotations

import copy
import math
import re
from pathlib import Path
from typing import Any

from . import feedback as fb
from . import notes
from .trims import norm

MAX_TEXT = 2000  # characters: a direction is a sentence or two; anything longer is not a direction (and with
# --propose it would go to the language model whole)
NOT_APPLIED = "NOT applied"
KEPT = "It stays a note for whoever drives Rushes."
UNCHANGED = "I left the video unchanged."
ZOOMS = r"zoom(?:s|ing)?|camera moves?|camera movement|punch[- ]ins?"
EFFECTS = r"sfx|sound effects?|whoosh(?:es)?|clicks?|swoosh(?:es)?"
INVALID_POSITION = "That selection does not identify a part of this cut I can change"
# where the captions' last line usually sits (captions.position, a share of the height from the top) for a named place;
# on a real edit `caption_faces.settle` takes the nearest line there that stays clear of faces
CAPTION_PLACES = {"top": 0.2, "middle": 0.55, "bottom": 0.879}
# the stage that draws each kind of decision (what a re-run starts from; feedback.EDIT_STAGE for what apply writes)
STAGE = {"cuts": "cut", "removed": "cut", "graphics": "graphics", "broll": "broll", "moves": "moves"}
STAGE |= {"captions": "captions", "chapters": "plan", "cards": "cards", "layout": "layout", "intro": "cut", "cold_open": "cut"}
# on screen at the playhead, in the order a "this" picks them: what lies on top first, the piece of the cut last
ON_SCREEN = ("graphics", "broll", "cards", "moves", "overlays", "layout", "captions", "cuts")
LENGTHS = ("graphics", "broll", "cuts")
MIN_S = 0.5  # the shortest a direction makes a graphic, an insert or a piece
UNDERSTANDS = (
    "it understands “2 seconds longer” or “shorter”, “5 seconds long”, “remove this”, “put this back”, "
    "“take out the uh at 1:44”, “move the camera to the top left” and “put the captions at the top”, about the selected decision, the one at "
    "the playhead or one named by its name"
)

# ------------------------------------------------------------------------------------------------------- grammar
# A direction (or each part of one joined by "and" / "then") must match one clause below as a whole.
_ONES = "one two three four five six seven eight nine".split()
_TEENS = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_NUM = {"a": 1, "an": 1, **{word: n for n, word in enumerate(_ONES + _TEENS, 1)}}
_NUM.update({word: n * 10 for n, word in enumerate(_TENS, 2)})
_COUNT = rf"(?:[0-9]+|(?:{'|'.join(_TENS)})(?:[ -](?:{'|'.join(_ONES)}))?|{'|'.join(_TEENS + _ONES)})"
# "this <noun>" must be a decision of that kind; a name may use the noun too ("the map insert", "the insert")
NOUNS = {"piece": "cuts", "insert": "broll", "clip": "broll", "shot": "broll", "b-roll": "broll", "broll": "broll"}
NOUNS |= {"graphic": "graphics", "card": "graphics", "sentence": "removed", "caption": "captions", "move": "moves"}
_A = rf"(?P<amt>half an? second|a half second|(?:\d+\.\d+|an?|{_COUNT})(?: and a half)? ?(?:s|secs?|seconds?))"
# the target: this (of a kind), or a name of at most four words (the shortest that lets the rest match), or piece N
_T = rf"(?P<t>(?:this|that)(?: (?:{'|'.join(NOUNS)}))?|it|the [a-z0-9-]+(?: [a-z0-9-]+){{0,3}}?|piece \d+)"
_CORNER = r"the (?P<v>top|upper|bottom|lower)[ -](?P<h>left|right)(?: corner)?"
_PLACE = r"(?P<where>top|middle|centre|center|bottom)"
# one word of the recording: in quotation marks (or "the word uh"), or bare with where it is ("take out the uh at 1:44")
_QUOTED = r"(?:the |a |one )?(?:(?:word )?[\"“'](?P<word>[^\s\"“”]+?)[,.]?[\"”']|word (?P<named>[^\s\"“”]+))"
_BARE = r"(?:the |a |one )?(?P<word>[^\W\d_][\w'-]*)"
_AT = r" (?:at|around|near) (?P<when>\d+:\d\d(?:\.\d+)?|\d+(?:\.\d+)? ?(?:s|secs?|seconds?))"
WORD_NEAR_S = 1.5  # s: a word said to be at 1:44 may be this far from it
_CAPTION = re.compile(
    r"""(?:please )?(?:change|correct|fix) (?:this|the|that) caption(?: ["“](?P<old>.+?)["”])? to ["“](?P<new>.+?)["”][.!]?""",
    re.I,
)
CAMERA = ("camera", "webcam", "facecam")
_SWITCHES = {
    "captions": ("captions.mode", "running", "off"),
    "subtitles": ("captions.mode", "running", "off"),
    "chapters": ("plan.chapters", True, False),
    "zooms": ("moves.style", "subtle", "off"),
    "camera moves": ("moves.style", "subtle", "off"),
    "camera movement": ("moves.style", "subtle", "off"),
    "ambience": ("sound.ambience", "auto", "none"),
    "background ambience": ("sound.ambience", "auto", "none"),
    "background blur": ("bokeh.enabled", True, False),
    "skin smoothing": ("skin.enabled", True, False),
    "music": ("sound.music", "auto", "none"),
    "background music": ("sound.music", "auto", "none"),
    "sound effects": ("sound.sfx", "subtle", "off"),
    "sfx": ("sound.sfx", "subtle", "off"),
    "chapter cards": ("graphics.chapter_cards", True, False),
    "graphics": ("graphics.enabled", True, False),
}
_SETTING = "(?:all )?(?:the )?(" + "|".join(_SWITCHES) + ")"


def _word_clauses(word: str, at: str) -> list[tuple[str, str]]:
    ways = (
        rf"(?:remove|delete|drop|cut|lose|get rid of|take out) {word}{at}",
        rf"take {word} out{at}",
        rf"(?P<back>put|bring) {word} back(?: in)?{at}",
        rf"(?P<back>put back|bring back|restore) {word}{at}",
    )
    return [("word", w) for w in ways]


CLAUSES = [
    (kind, re.compile(pat))
    for kind, pat in [
        *_word_clauses(_QUOTED, f"(?:{_AT})?"),
        ("by", rf"(?:(?:make|hold|keep) )?(?:{_T} )?{_A} (?P<dir>longer|shorter)"),
        ("by", rf"(?:make|hold|keep) {_T} (?P<dir>longer|shorter) by {_A}"),
        ("by", rf"(?P<verb>lengthen|extend|shorten|trim) {_T} by {_A}"),
        ("to", rf"(?P<verb>make|hold|keep|extend|lengthen|shorten|trim) {_T} to {_A}"),
        ("to", rf"make {_T} {_A} long"),
        ("to", rf"(?:hold|keep) {_T} (?:on screen )?for {_A}"),
        ("remove", rf"(?:remove|delete|drop|cut|hide|lose|ditch|get rid of) {_T}"),
        ("remove", rf"take {_T} out"),
        ("remove", rf"take out {_T}"),
        ("back", rf"(?:put|bring) {_T} back"),
        ("back", rf"(?:put|bring) back {_T}"),
        ("back", rf"restore {_T}"),
        *_word_clauses(_BARE, _AT),
        ("camera", rf"(?:(?:move|put) )?(?:the )?(?:{'|'.join(CAMERA)}) (?:to|in|into|at) {_CORNER}"),
        ("captions", rf"(?:(?:move|put) )?(?:the )?(?:captions|subtitles) (?P<exact>exactly )?(?:to|at|in) the {_PLACE}"),
    ]
]
_JOIN = re.compile(r",? (?:and then|and|then) (?!a half\b)")
# every word the grammar knows (what is left is said back as unknown)
VOCAB = frozenset(
    re.findall(r"[a-z]+(?:-[a-z]+)?", " ".join(re.sub(r"\(\?P<\w+>|\\[a-z]|\[[^]]*\]", " ", p.pattern) for _, p in CLAUSES))
) | {"please", "kindly", "thanks", "thank", "you", "and", "then"}


def suggestion(text: str) -> str:
    """Suggest a supported example about the subject the reviewer named."""
    examples = {
        r"captions?|subtitles?": "add subtitles",
        r"music|track|song": "turn off the music",
        EFFECTS: "turn off sound effects",
        ZOOMS + r"|camera": "disable zooms",
        r"thumbnails?": "make three thumbnails",
        r"shorts?": "make two shorts",
        r"chapters?": "turn on chapters",
        r"graphics?": "switch off graphics",
        r"pauses?": "keep pauses under half a second",
        r"ambience|room tone": "mute the ambience",
        r"skin|smoothing": "skip the skin smoothing",
        r"blur|background": "blur the background",
        r"clips?|pieces?|seconds?|cut|skip|trim|intro": "skip the first clip",
    }
    for pattern, example in examples.items():
        if re.search(rf"\b(?:{pattern})\b", text, re.I):
            return f"try “{example}”"
    return "try one change like “skip the first clip”"


def noted(text: str) -> str:
    return f"I didn't understand the request, so I saved a note — {suggestion(text)}."


def _seconds(amt: str) -> float:
    """An amount the grammar matched ("two seconds", "2s", "half a second", "1.5 seconds", "one and a half s")."""
    plus = " and a half" in amt
    if "half" in amt and not plus:
        return 0.5
    n = re.sub(r" ?(?:s|secs?|seconds?)$", "", amt).removesuffix(" and a half")
    if n == "a full":
        return 1.0
    return (float(n) if n[0].isdigit() else _count(n)) + (0.5 if plus else 0.0)


def _fmt(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def name(sec: str, e: dict) -> str:
    """A decision in plain words: "the lower third", "the map insert", "piece 2"."""
    if sec == "graphics":
        return f"the {str(e.get('kind', 'graphic')).replace('-', ' ')}"
    if sec == "broll":
        return f"the {e.get('insert', 'B-roll')} insert"
    if sec == "cuts":
        return f"piece {e.get('n', '')}".strip()
    if sec == "removed":
        return f"“{e['text']}”" if e.get("text") else f"the part from {_fmt(e['src0'])} to {_fmt(e['src1'])} of the recording"
    if sec == "captions":
        return f"the caption “{e.get('text', '')}”"
    if sec == "chapters":
        return f"the chapter “{e.get('title', '')}”"
    if sec == "moves":
        return f"the camera {str(e.get('kind', 'move')).replace('-', ' ')}"
    if sec == "overlays":
        return f"the {str(e.get('kind', '')).replace('-', ' ')} overlay"
    return f"the {sec.rstrip('s')}"


def _span(sec: str, e: dict) -> tuple[float, float] | None:
    a, b = (e.get("t0"), e.get("t1")) if sec == "captions" else (e.get("out0"), e.get("out1"))
    return (float(a), float(b)) if a is not None and b is not None else None


def _index(pack: dict) -> dict[str, tuple[str, dict]]:
    return {e["id"]: (sec, e) for sec in fb.KINDS for e in pack.get(sec) or []}


def _resolve(t: str | None, kinds: tuple[str, ...], pack: dict, selected: str | None, at: float | None) -> tuple[str, dict] | str:
    """The decision a target means. "this" ("this piece"): the selected one, else the one on screen at the playhead.
    A name ("the map", "piece 2"): a decision of that name, never another one; the selected or the one on screen
    when several share it. A string says why there is none."""
    w = (t or "this").split()
    if w[0] in ("this", "that", "it"):
        kinds = tuple(k for k in kinds if len(w) == 1 or k == NOUNS[w[1]])
        return _this(pack, kinds, selected, at) if kinds else f"“{t}” cannot be changed that way"
    want = set(w) - {"the"}
    if not want - set(CAMERA):  # "the camera" is the camera overlay (its corner), not one camera move
        return f"“{t}” names no one decision: say “move the camera to the top left”, or select the camera move"

    def called(sec: str, e: dict) -> bool:
        own = set(re.findall(r"[a-z0-9-]+", re.sub(r"“[^”]*”", "", name(sec, e)).lower()))
        return want <= own | {n for n, s in NOUNS.items() if s == sec}

    found = [(sec, e) for sec in kinds for e in pack.get(sec) or [] if called(sec, e)]
    if not found:
        return f"nothing in this video that can be changed that way is called “{t}”"
    on = [x for x in found if x[1]["id"] == selected]
    on = on or [x for x in found if at is not None and (s := _span(*x)) and s[0] <= at < s[1]]
    if on or len(found) == 1:
        return (on or found)[0]
    return f"{len(found)} decisions are called “{t}”: select the one you mean, or say which by its full name"


def _this(pack: dict, kinds: tuple[str, ...], selected: str | None, at: float | None) -> tuple[str, dict] | str:
    if selected:
        hit = _index(pack).get(selected)
        if hit is None:
            return f"the selected decision {selected} is not in the current review pack"
        # the reviewer picked it (the studio sends a pick only while the playhead is on it): never another one instead
        return hit if hit[0] in kinds else f"{name(*hit)} cannot be changed that way"
    if at is None:
        return "select a decision, or move the playhead onto it"
    on = [(sec, e) for sec in kinds for e in pack.get(sec) or [] if (s := _span(sec, e)) and s[0] <= at < s[1]]
    return on[0] if on else f"nothing that can be changed that way is on screen at {_fmt(at)}"


def _removed_at(pack: dict, at: float) -> list[dict]:
    """The removed sentences at the cut nearest the playhead (within a second): between the two pieces that meet there."""
    cuts = sorted(pack.get("cuts") or [], key=lambda c: c["out0"])
    joins = [(abs(b["out0"] - at), a, b) for a, b in zip(cuts, cuts[1:]) if abs(b["out0"] - at) <= 1.0]
    if not joins:
        return []
    _, a, b = min(joins, key=lambda j: j[0])
    return [r for r in pack.get("removed") or [] if a["src1"] - 1e-6 <= r["src0"] and r["src1"] <= b["src0"] + 1e-6]


def _change(entry: dict, sec: str, say: str, t: float | None = None, e: dict | None = None) -> dict:
    return {"decision": entry, "say": say, "stage": stage_of(sec, e or {}), "t": t}


def stage_of(sec: str, e: dict, ctx: Any = None) -> str | None:
    """Where a re-run starts for a decision of section ``sec``; overlays and sounds by the profile key apply writes."""
    if sec in STAGE:
        return STAGE[sec]
    if sec == "overlays":
        return fb.rerun_from([{"path": f"profile.{e.get('owner')}.enabled"}])
    if sec == "sound":
        return fb.rerun_from([{"path": "profile.sound.sfx_mute" if e.get("kind") == "sfx" else "profile.sound.music"}], ctx)
    return None


def _say(*parts: str) -> str:
    s = " ".join(p for p in parts if p)
    return s[:1].upper() + s[1:]


def parse(text: str, pack: dict, *, at: float | None = None, selected: str | None = None, scene: Any = None) -> dict:
    """``text`` about the ``selected`` decision id or the playhead ``at`` (output seconds) -> ``{"understood", "changes",
    "message"}``. Each change is ``{"decision": <feedback entry>}`` or ``{"profile": {key: value}}`` with ``say`` (plain
    words), ``stage`` (where a re-run starts) and ``t``. ``scene(moves_camera)`` gives the captions and faces of the edit
    (`caption_scene`); with it a named place for the captions becomes the nearest line there that stays clear of faces,
    and one that would cover a face is ``refused``: understood, not proposed, with ``message`` saying what works. Pure:
    nothing is written."""
    no = lambda why: {"understood": False, "changes": [], "message": why}  # noqa: E731
    s, _ = notes.request_words(text)
    if match := _CAPTION.fullmatch(" ".join(text.split())):
        got = _caption_text(match, pack, at, selected)
        return no(got) if isinstance(got, str) else {"understood": True, "changes": got, "message": got[0]["say"]}
    if notes.leave_alone(text):
        return no(UNCHANGED) | {"refused": True}
    if selected and (
        match := re.fullmatch(r"remove (zoom|camera move|dissolve|all music|background sound)(?: at [0-9]+:[0-5][0-9])?", s)
    ):
        hit = _index(pack).get(selected)
        sound = {"all music": "music", "background sound": "ambience"}.get(match[1])
        if not hit or hit[1].get("stale") or hit[0] != ("sound" if sound else "moves") or (sound and hit[1]["kind"] != sound):
            return {**no("The selected choice is no longer available"), "unavailable": True}
        sec, item = hit
        entry = {"id": selected, "rev": item["rev"], "action": "reject"}
        change = _change(entry, sec, text, item.get("out0"), item)
        return {"understood": True, "changes": [change], "message": text}
    if match := re.fullmatch(
        r"captions: (key lines only|every sentence|off)(?:, instead of (?:every sentence|key lines only|off))?", s
    ):
        mode = {"key lines only": "emphasis", "every sentence": "running", "off": "off"}[match[1]]
        say = f"Captions: {match[1]}"
        change = {"profile": {"captions.mode": mode}, "say": say, "stage": "captions", "t": None}
        return {"understood": True, "changes": [change], "message": say}
    parts = _JOIN.split(s)
    joins = _JOIN.findall(s)
    changes: list[dict] = []
    i = 0
    while i < len(parts):
        # A conjunction may belong to a target ("first and last clips") or
        # a setting ("start and end"). Try it intact before separate clauses.
        if i + 1 < len(parts) and (joined := _compound(parts[i] + joins[i] + parts[i + 1], pack, selected)):
            got = joined
            i += 2
        else:
            got = _clause(parts[i], pack, at, selected)
            i += 1
        if isinstance(got, str):
            if got in (fb.WHOLE, fb.SPEECH, INVALID_POSITION):
                return no(got) | {"refused": True}
            return no(got + ("; nothing in this direction is proposed" if len(parts) > 1 else ""))
        changes += got
    keys = [c["decision"]["id"] if "decision" in c else next(iter(c["profile"])) for c in changes]
    if len(set(keys)) < len(keys):
        return no("two parts of this direction change the same thing; say them one at a time")
    rejected = {d["id"] for c in changes if (d := c.get("decision")) and d["action"] == "reject"}
    if rejected and (reason := fb.reject_problem(pack, rejected)):
        return no(reason) | {"refused": True}
    moves_camera = any("camoverlay.corner" in c.get("profile", {}) for c in changes)
    for i, c in enumerate(changes):
        if "where" in c:
            got = _settled(c, scene, moves_camera)
            if isinstance(got, str):
                return no(got + ("; nothing in this direction is proposed" if len(parts) > 1 else "")) | {"refused": True}
            changes[i] = got
    return {"understood": True, "changes": changes, "message": "; ".join(c["say"] for c in changes)}


# Positions refer to pieces of the cut in playback order. "This clip" still
# names a selected insert. Only a numbered/ordered clip means a cut here.
_ORDINALS: dict[str, int] = {
    word: n
    for n, word in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth".split(), 1)
}
_ORD = rf"(?:{'|'.join(_ORDINALS)}|last|[1-9]\d*(?:st|nd|rd|th))"
_PIECE = r"(?:piece|clip)"
_REMOVE = r"(?:skip|ditch|lose|drop|remove|delete|cut(?: out)?|trim(?: off)?|chop off|leave out|take out|omit|get rid of)"
_KEEP = (
    r"(?:all i need is|i only need|(?:only |just )?(?:keep|use)(?: only| just)?|i (?:only want|want only|just want|want just))"
)
_TIME = rf"(?:\d+\.\d+|{_COUNT})(?: ?(?:s|secs?|seconds?))?"


def _count(n: str) -> int:
    return int(n) if n.isdigit() else sum(_NUM[word] for word in n.replace("-", " ").split())


def _ordinal(word: str, total: int) -> int:
    if word == "last":
        return total
    if word in _ORDINALS:
        return _ORDINALS[word]
    n = int(word[:-2])
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return n if word.endswith(suffix) else 0


def _pieces(target: str, total: int) -> set[int] | None:
    """One-based positions. An explicit middle group must have equal margins.
    Plural 'the middle ones' leaves out both ends. A single middle needs an odd count."""
    if m := re.fullmatch(rf"({_ORD}) {_PIECE}", target):
        return {_ordinal(m[1], total)}
    if m := re.fullmatch(rf"{_PIECE} (?:number )?({_COUNT})", target):
        return {_count(m[1])}
    if m := re.fullmatch(rf"({_ORD})(?: {_PIECE})? and (?:the )?({_ORD}) {_PIECE}s?", target):
        return {_ordinal(m[1], total), _ordinal(m[2], total)}
    if m := re.fullmatch(rf"{_PIECE}s ({_COUNT}) and ({_COUNT})", target):
        return {_count(m[1]), _count(m[2])}
    if m := re.fullmatch(rf"(first|last|middle) ({_COUNT}) {_PIECE}s", target):
        side, count = m[1], _count(m[2])
    elif m := re.fullmatch(rf"middle ({_PIECE}|one)(s?)", target):
        side, count = "middle", total - 2 if m[2] else 1
    else:
        return None
    margin = total - count
    if count <= 0 or margin < 0 or (side == "middle" and margin % 2):
        return set()
    start = {"first": 1, "last": margin + 1, "middle": 1 + margin // 2}[side]
    return set(range(start, start + count))


def _interval(target: str, end: float) -> tuple[float, float] | None:
    """Half-open output seconds, measured from the start of the video, never the playhead."""
    if m := re.fullmatch(rf"(first|last) (?:{_A}|second)", target):
        length = _seconds(m["amt"] or "one second")
        return (0, length) if m[1] == "first" else (end - length, end)
    if m := re.fullmatch(rf"(?:(?:bit|part|section) )?between ({_TIME}) and ({_TIME})", target):
        return _seconds(m[1]), _seconds(m[2])
    if m := re.fullmatch(rf"(?:(?:bit|part|section) )?from ({_TIME}) to ({_TIME})", target):
        return _seconds(m[1]), _seconds(m[2])
    if m := re.fullmatch(rf"(?:everything|all|what comes) (before|after) ({_TIME})", target):
        at = _seconds(m[2])
        return (0, at) if m[1] == "before" else (at, end)
    return None


def _trim(c: dict, left: float, right: float, keep: bool) -> dict | None:
    """An interval partly overlapping a piece, in output seconds. Convert
    each boundary here so gaps and reordered takes never count as elapsed time."""
    x, y = c["out0"], c["out1"]
    lo = c["src0"] if left == x else round(c["src0"] + left - x, 3)
    hi = c["src1"] if right == y else round(c["src0"] + right - x, 3)
    if not (c["src0"] <= lo < hi <= c["src1"]):
        return None
    if (left > x and lo == c["src0"]) or (right < y and hi == c["src1"]):
        return None
    words = [w for w in c.get("words", []) if not w.get("out")]
    if c.get("words"):
        # Speech follows whole words, using the same midpoint as word_cuts.
        out = [w["ref"] for w in words if (lo <= (w["src0"] + w["src1"]) / 2 < hi) != keep]
        if not out or len(out) == len(words):
            return None
        return {"words": {"out": out}}
    if c.get("sids") or (not keep and left > x and right < y):
        # A dragged edge rounds to a sentence and can never leave two pieces.
        # Without timed words, name the exact stretch for those two cases.
        return {"params": {"retain" if keep else "exclude": [lo, hi]}}
    edges = {}
    if left > x:
        edges["src0" if keep else "src1"] = lo
    if right < y:
        edges["src1" if keep else "src0"] = hi
    return {"edges": edges}


def _position(s: str, pack: dict) -> list[dict] | str | None:
    """Start with and end after include the named piece. Keep only/use
    selects the target. Remove selects its complement. An unqualified
    'keep the second clip' needn't mean discarding all other clips."""
    boundary = re.fullmatch(r"(start with|start on|begin with|begin at|end after|stop after) (?:the )?(.+)", s)
    if boundary:
        target, keep = boundary[2], True
    elif m := re.fullmatch(rf"({_KEEP}|{_REMOVE}) (?:the )?(.+)", s):
        target, keep = m[2], bool(re.fullmatch(_KEEP, m[1]))
    elif m := re.fullmatch(r"take (?:the )?(.+) out", s):
        target, keep = m[1], False
    elif m := re.fullmatch(r"(?:the )?(.+) can go", s):
        target, keep = m[1], False
    else:
        return None
    if not keep:
        if re.fullmatch(r"everything|(?:whole|entire) video|all (?:the )?(?:clips|pieces|footage)", target):
            return fb.WHOLE
        if re.fullmatch(r"all (?:the )?(?:speech|dialogue|spoken words)", target):
            return fb.SPEECH
    target = re.sub(r"\b(?:very first|opening) ", "first ", target)
    target = re.sub(r"\bfinal ", "last ", target)
    pieces = pack.get("cuts") or []
    total = len(pieces)
    wanted = _pieces(target, total)
    if wanted is not None:
        if not wanted or min(wanted) < 1 or max(wanted) > total:
            return INVALID_POSITION
        if boundary:
            if len(wanted) != 1:
                return INVALID_POSITION
            n = min(wanted)
            wanted = set(range(1, n + 1) if boundary[1].endswith("after") else range(n, total + 1))
        elif s.startswith("keep ") and len(wanted) == 1 and not s.startswith(("keep only ", "keep just ")):
            return None
    elif boundary or not pieces:
        return None
    else:
        end = float(pack.get("runtime") or max(c["out1"] for c in pieces))
        span = _interval(target, end)
        if span is None:
            return None
        a, b = span
        if not (0 <= a < b <= end):
            return INVALID_POSITION

    changes = []
    rejected = set()
    cuts = sorted(pieces, key=lambda c: c["out0"])
    for i, c in enumerate(cuts, 1):
        x, y = c["out0"], c["out1"]
        entry = {"id": c["id"], "rev": c["rev"]}
        if wanted is None:
            left, right = max(x, a), min(y, b)
            if left < right and (left > x or right < y):
                trim = _trim(c, left, right, keep)
                if not trim or c.get("stale") or c.get("cold_open"):
                    return INVALID_POSITION
                say = f"{'Keep' if keep else 'Remove'} {_fmt(left)} to {_fmt(right)} of piece {i}"
                changes.append(_change({**entry, "action": "change", **trim}, "cuts", say, left, c))
                continue
            selected = right > left
        else:
            selected = i in wanted
        if selected != keep:
            if c.get("stale") or c.get("cold_open"):
                return INVALID_POSITION
            rejected.add(i)
            changes.append(_change({**entry, "action": "reject"}, "cuts", f"Remove piece {i}", x, c))
    if len(rejected) == total and total:
        return fb.WHOLE
    if not changes:
        return INVALID_POSITION
    # Rejecting a sentence that continues in a retained piece would cut that too.
    kept = {sid for i, c in enumerate(cuts, 1) if i not in rejected for sid in c.get("sids", [])}
    if any(kept.intersection(cuts[i - 1].get("sids", [])) for i in rejected):
        return INVALID_POSITION
    return changes


def _setting(s: str, selected: str | None) -> list[dict] | str | None:
    """A whole setting clause. Numeric limits come from the same profile spec as proposals."""
    target = None
    if (
        m := re.fullmatch(rf"(add|enable|turn on|switch on|disable|turn off|switch off|no|remove|skip|leave out) {_SETTING}", s)
    ) or (m := re.fullmatch(rf"(?:(?:turn|switch) )?{_SETTING} (on|off)", s)):
        verb, target = m.groups() if m[1] not in _SWITCHES else m.groups()[::-1]
        if selected and target == "music" and verb in ("remove", "add"):
            return None
        enable = verb in ("add", "enable", "turn on", "switch on", "on")
    elif m := re.fullmatch(rf"(?:take|leave) {_SETTING} out(?: entirely)?", s):
        target, enable = m[1], False
    elif m := re.fullmatch(r"mute (?:the )?((?:background )?(?:music|ambience)|sound effects|sfx)", s):
        target, enable = m[1], False
    if target:
        key, on, off = _SWITCHES[target]
        value = on if enable else off
        say = f"Turn {target} {'on' if enable else 'off'}"
    elif re.fullmatch(r"blur (?:the )?background", s):
        key, value, say = "bokeh.enabled", True, "Blur the background"
    elif re.fullmatch(
        r"(?:only (?:caption|subtitle)|(?:caption|subtitle) only) (?:the )?(?:key|important) (?:lines|sentences)", s
    ):
        key, value, say = "captions.mode", "emphasis", "Caption key lines only"
    elif re.fullmatch(
        r"show every (?:spoken )?(?:line|sentence) as a (?:caption|subtitle)|(?:caption|subtitle) every (?:spoken )?(?:line|sentence)",
        s,
    ):
        key, value, say = "captions.mode", "running", "Caption every sentence"
    elif m := re.fullmatch(rf"(?:allow|use|show) ({_COUNT}) lines? of (?:captions|subtitles)", s):
        key, value, say = "captions.lines", _count(m[1]), _say(s)
    elif m := re.fullmatch(rf"limit (?:the )?(?:zooms|camera moves|sound effects|sfx) to ({_COUNT}) (?:per|a) minute", s):
        key = "sound.sfx_max_per_min" if "sound effects" in s or "sfx" in s else "moves.max_per_min"
        value, say = _count(m[1]), _say(s)
    elif m := re.fullmatch(rf"(?:keep pauses under|limit pauses to) {_A}", s):
        key, value, say = "cut.max_pause", _seconds(m["amt"]), _say(s)
    elif m := re.fullmatch(rf"leave (a full second|{_A}) of (lead[- ]in|tail)", s):
        key = "cut.tail" if m[3] == "tail" else "cut.lead_in"
        value, say = _seconds(m[1]), _say(s)
    elif m := re.fullmatch(r"(?:use|play|add|i'd like) (?:a |an )?(warm|upbeat|calm|focus) (?:background )?music(?: bed)?", s):
        key, value, say = "sound.music_mood", m[1], f"Use {m[1]} music"
    elif re.fullmatch(
        r"(?:use|play|add) (?:the )?(?:background )?music (?:only |just )?at the (?:beginning|start) and (?:the )?end", s
    ):
        key, value, say = "sound.music_where", "bookends", "Play music at the start and end"
    elif m := re.fullmatch(
        rf"(?:give me|make|create|generate) ({_COUNT}) (shorts?|thumbnails?(?: options)?)(?: from this video)?", s
    ):
        key = "shorts.count" if m[2].startswith("short") else "thumbnails.count"
        value, say = _count(m[1]), _say(s)
    else:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        lo, hi = fb._bounds(key)
        if (lo is not None and value < lo) or (hi is not None and value > hi) or not math.isfinite(value):
            return f"That value is outside the range for {key}"
    stage = fb.rerun_from([{"path": f"profile.{key}"}])
    return [{"profile": {key: value}, "say": say, "stage": stage, "t": None}]


def mixed_settings(text: str) -> dict:
    """If a cut still needs interpretation, constrain any separate, fully read setting clauses."""
    s, question = notes.request_words(text)
    parts = _JOIN.split(s)
    if question or len(parts) < 2:
        return {}
    values = {}
    has_cut = False
    for part in parts:
        got = _setting(part, None)
        if isinstance(got, list):
            if values.keys() & got[0]["profile"].keys():
                return {}
            values.update(got[0]["profile"])
        elif got is None and re.match(rf"(?:{_REMOVE}|{_KEEP}|start (?:with|on)|(?:stop|end) after) ", part):
            has_cut = True
        else:
            return {}
    return values if has_cut else {}


def _compound(s: str, pack: dict, selected: str | None) -> list[dict] | str | None:
    return _setting(s, selected) or _position(s, pack)


def _clause(s: str, pack: dict, at: float | None, selected: str | None) -> list[dict] | str:
    """One request matched whole by the grammar -> its changes, or why there are none."""
    if got := _compound(s, pack, selected):
        return got
    for kind, pat in CLAUSES:
        if m := pat.fullmatch(s):
            return _HANDLE[kind](m, pack, at, selected)
    names = {w for sec, e in _index(pack).values() for w in re.findall(r"[a-z0-9-]+", name(sec, e).lower())}
    unknown = [w for w in re.findall(r"[^\s,]+", s) if w not in VOCAB | names and not re.fullmatch(r"[\d.]+s?", w)]
    said = f" (it does not know {', '.join(f'“{w}”' for w in dict.fromkeys(unknown))})" if unknown else ""
    return f"Rushes did not understand “{s}”{said}; {UNDERSTANDS}"


def _by(m: re.Match, pack: dict, at: float | None, selected: str | None) -> list[dict] | str:
    n = _seconds(m["amt"])
    longer = m.groupdict().get("dir") == "longer" or m.groupdict().get("verb") in ("lengthen", "extend")
    return _length(m, pack, at, selected, by=n if longer else -n)


def _to(m: re.Match, pack: dict, at: float | None, selected: str | None) -> list[dict] | str:
    verb = m.groupdict().get("verb")
    way = "longer" if verb in ("extend", "lengthen") else "shorter" if verb in ("shorten", "trim") else None
    return _length(m, pack, at, selected, to=_seconds(m["amt"]), way=way)


def _remove(m: re.Match, pack: dict, at: float | None, selected: str | None) -> list[dict] | str:
    hit = _resolve(m["t"], ON_SCREEN, pack, selected, at)
    if isinstance(hit, str):
        name_ = re.fullmatch(r"the (?P<word>[^\s]+)", m["t"])  # "take out the uh" names no decision, but may name a word
        got = _word(name_, pack, at, selected) if name_ and at is not None else hit
        return hit if isinstance(got, str) else got
    sec, e = hit
    when = f" at {_fmt(s[0])}" if (s := _span(sec, e)) else ""
    say = _say("remove", name(sec, e)) + when
    return [_change({"id": e["id"], "rev": e["rev"], "action": "reject"}, sec, say, s and s[0], e)]


def _word(m: re.Match, pack: dict, at: float | None, selected: str | None) -> list[dict] | str:
    """One word of a kept piece to take out, or to put back, by what it says and about where it is."""
    said, when = m.groupdict().get("word") or m.groupdict().get("named") or "", m.groupdict().get("when")
    if when:
        mins, _, secs = when.rpartition(":")
        at = int(mins or 0) * 60 + float(re.match(r"[\d.]+", secs)[0])  # type: ignore[index]
    whole = 1.0 if when and "." not in when else 0.0  # 1:44 is all of that second
    back = bool(m.groupdict().get("back"))
    rows = [(e, w) for e in pack.get("cuts") or [] for w in e.get("words") or []]
    found, rests = [], []
    same = lambda k: 0 <= k < len(rows) and norm(rows[k][1]["text"]) == norm(said)  # noqa: E731
    for k, (e, w) in enumerate(rows):
        rest = bool(w.get("rest")) and not back  # it is out, but a part of its sound can still be heard
        if not same(k) or bool(w.get("out")) != back and not rest:
            continue
        t = min(max(float(w["src0"]), float(e["src0"])), float(e["src1"])) - float(e["src0"]) + float(e["out0"])
        row = (max(at - t, t - at - whole, 0.0) if at is not None else 0.0, t, e, w)
        if not back and same(k - 1) and rows[k - 1][1].get("rest"):
            continue  # "in, in" with the first one cut: what is left of that one is meant, not the word that stays
        twice = same(k + 1) and not rows[k + 1][1].get("out")
        (rests if rest and not twice else found).append(row)
    found = found or rests
    if when:
        found = [f for f in found if f[0] <= WORD_NEAR_S]
    elif selected and (own := [f for f in found if f[2]["id"] == selected]):
        found = own
    elif at is not None and (near := [f for f in found if f[0] <= WORD_NEAR_S]):
        found = near
    state = "was taken out" if back else "is said"
    if not found:
        return f"no “{said}” {state}" + (f" near {_fmt(at)}" if at is not None else " in this video")
    if at is None and len(found) > 1:
        places = ", ".join(_fmt(f[1]) for f in found[:6])
        return f"“{said}” {state} {len(found)} times ({places}): say which, as in “take out “{said}” at {_fmt(found[0][1])}”"
    _, t, e, w = min(found, key=lambda f: f[0])
    entry = {"id": e["id"], "rev": e["rev"], "action": "change", "words": {"back" if back else "out": [w["ref"]]}}
    return [_change(entry, "cuts", f"{'Put back' if back else 'Take out'} “{w['text']}” at {_fmt(t)}", t, e)]


def _caption_text(m: re.Match, pack: dict, at: float | None, selected: str | None) -> list[dict] | str:
    """New words for the selected caption, the one at the playhead, or the one that reads ``old`` now."""
    new = " ".join(m["new"].split())
    plain = lambda x: " ".join(norm(w) for w in str(x).split())  # noqa: E731
    if m["old"]:
        hits = [c for c in pack.get("captions") or [] if plain(c["text"]) == plain(m["old"])]
        hits = [c for c in hits if c["id"] == selected] or sorted(hits, key=lambda c: abs(float(c["t0"]) - (at or 0.0)))
        if not hits:
            return f"no caption reads “{m['old']}”"
        e = hits[0]
    else:
        hit = _this(pack, ("captions",), selected, at)
        if isinstance(hit, str):
            return hit
        e = hit[1]
    if str(e["text"]) == new:
        return f"the caption reads “{new}” already"
    entry = {"id": e["id"], "rev": e["rev"], "action": "change", "text": new}
    return [_change(entry, "captions", f"Change the caption “{e['text']}” to “{new}”", float(e["t0"]), e)]


def _back(m: re.Match, pack: dict, at: float | None, selected: str | None) -> list[dict] | str:
    w = m["t"].split()
    if w[0] not in ("this", "that", "it") or (len(w) > 1 and NOUNS[w[1]] != "removed"):
        return "only a sentence the cut left out can be put back: select it under Removed and say “put this back”"
    hit = _index(pack).get(selected) if selected else None
    if hit is not None and hit[0] == "removed":
        found = [hit[1]]
    elif selected and at is None:
        return "only a sentence the cut left out can be put back: select it under Removed"
    elif at is not None:
        found = _removed_at(pack, at)
        if not found:
            return f"no sentence was left out at the cut nearest {_fmt(at)}"
    else:
        return "select the removed sentence, or move the playhead to the cut where it was"
    return [
        _change({"id": r["id"], "rev": r["rev"], "action": "reject"}, "removed", f"Put back {name('removed', r)}") for r in found
    ]


def _camera(m: re.Match, *_: Any) -> list[dict]:
    v, h = ("top" if m["v"] in ("top", "upper") else "bottom"), m["h"]
    stage = fb.rerun_from([{"path": "profile.camoverlay.corner"}])
    return [
        {"profile": {"camoverlay.corner": f"{v}-{h}"}, "say": f"Move the camera to the {v} {h} corner", "stage": stage, "t": None}
    ]


def _at(where: str) -> str:
    return "in" if where == "middle" else "at"


def _captions(m: re.Match, *_: Any) -> list[dict]:
    where = {"centre": "middle", "center": "middle"}.get(m["where"], m["where"])
    stage = fb.rerun_from([{"path": "profile.captions.position"}])
    say = f"Put the captions {_at(where)} the {where}"
    change = {"profile": {"captions.position": CAPTION_PLACES[where]}, "say": say, "stage": stage, "t": None}
    return [change | {"where": where, "exact": bool(m["exact"])}]


def _settled(c: dict, scene: Any, moves_camera: bool) -> dict | str:
    """The captions' named place on this edit (`caption_faces.settle`), or why it would cover a face there."""
    where, exact = c.pop("where"), c.pop("exact")
    if exact:
        c["say"] = f"Put the captions exactly {_at(where)} the {where}"
    if scene is None:
        return c
    from .caption_faces import WARN_SHARE, settle  # noqa: PLC0415

    now = scene(moves_camera)
    got = settle(now, where, CAPTION_PLACES, exact=exact)
    if "refused" in got:
        return f"{got['refused']}. To have them there anyway, say “put the captions exactly {_at(where)} the {where}”"
    c["profile"] = {"captions.position": got["position"]}
    if now.place == "auto":  # a named place is one steady line, not a new one for each caption
        c["profile"]["captions.place"] = "band"
    over = exact and got["over"] > WARN_SHARE
    if over != now.allowed:
        c["profile"]["captions.over_faces"] = over
    c["say"] += got["say"]
    return c


def caption_scene(ctx: Any, *, moves_camera: bool = False) -> Any:
    """The captions of the run's last edit with the faces and the pictures around them (`caption_faces.Scene`).
    ``moves_camera``: the same direction moves the camera picture, so where it is now does not count."""
    from . import overlays as overlays_mod  # noqa: PLC0415
    from .artifacts import read_artifact  # noqa: PLC0415
    from .caption_band import band_for, resolve, vertical_limit  # noqa: PLC0415
    from .caption_faces import Scene, look  # noqa: PLC0415
    from .stages.broll import load_spans  # noqa: PLC0415
    from .stages.captions import visible_faces  # noqa: PLC0415
    from .timeline import from_dicts, output_fps  # noqa: PLC0415

    edl = read_artifact(ctx.w("edl.json"), "edl")
    fps = output_fps(edl)
    pieces = from_dicts(edl["pieces"], fps)
    W, H = int(ctx.p("render.width")), int(ctx.p("render.height"))
    platforms = list(ctx.profile.platforms.values())
    doc = read_artifact(ctx.w("captions.json"), "captions") if ctx.w("captions.json").exists() else {}
    cues = [c for c in (doc.get("placement") or {}).get("cues") or [] if c.get("box")]
    if not cues and pieces:  # no captions placed yet: the widest line they can draw, for the whole video
        band = band_for(resolve(ctx.profile.section("captions"), platforms, W, H), W, H)
        cues = [{"t0": 0.0, "t1": pieces[-1].out1, "baseline": band.baseline, "box": list(band.box)}]
    faces = visible_faces(ctx, pieces, load_spans(ctx), fps)
    fixed, loose = [], []
    for o in overlays_mod.floating(overlays_mod.load(ctx)):
        b = o.get("box")
        if not b or o.get("layer") == "caption" or b["w"] * b["h"] > 0.9:
            continue
        camera = o.get("kind") == "camera"
        if camera and (moves_camera or o.get("style") == "cutout"):  # captions step beside a cut-out
            continue
        (fixed if camera else loose).append((float(o["out0"]), float(o["out1"]), (b["x"], b["y"], b["w"], b["h"])))
    lowest = vertical_limit(platforms, W, H)
    return Scene(
        look(cues, (faces or {}).get("samples") or []),
        fixed=tuple(fixed),
        loose=tuple(loose),
        lowest=1.0 if lowest is None else lowest,
        checked=faces is not None,
        place=str(ctx.p("captions.place", "band")),
        allowed=bool(ctx.p("captions.over_faces", False)),
    )


_HANDLE = {"by": _by, "to": _to, "remove": _remove, "back": _back, "word": _word, "camera": _camera, "captions": _captions}


def _room(pack: dict, sec: str, e: dict) -> tuple[float, float, str]:
    """A decision's length now, the longest it can be, and what stops it there (seconds)."""
    if sec == "cuts":  # a piece: from its start in the take up to the take's end or the next piece of the same rush
        s0, s1 = float(e["src0"]), float(e["src1"])
        end = float(pack.get("source_duration") or s1)
        why = f"the take ends at {_fmt(end)}"
        nxt = [c for c in pack.get("cuts") or [] if c is not e and c.get("rush") == e.get("rush") and c["src0"] >= s1 - 1e-6]
        if nxt and (c := min(nxt, key=lambda c: c["src0"]))["src0"] < end:
            end, why = float(c["src0"]), f"{name('cuts', c)} starts at {_fmt(float(c['src0']))} of the take"
        return s1 - s0, end - s0, why
    o0, o1 = float(e["out0"]), float(e["out1"])
    end = float(pack.get("runtime") or o1)
    why = f"the video ends at {_fmt(end)}"
    nxt = [b for b in pack.get("broll") or [] if sec == "broll" and b is not e and b["out0"] >= o1 - 1e-6]
    if nxt and (b := min(nxt, key=lambda b: b["out0"]))["out0"] < end:  # an insert stops at the next one (the stage)
        end, why = float(b["out0"]), f"{name('broll', b)} starts at {_fmt(float(b['out0']))}"
    return o1 - o0, end - o0, why


def _length(
    m: re.Match,
    pack: dict,
    at: float | None,
    selected: str | None,
    *,
    by: float | None = None,
    to: float | None = None,
    way: str | None = None,
) -> list[dict] | str:
    """A length change by ``by`` seconds or to ``to`` seconds, kept to what is possible and saying so."""
    if (by or to or 0.0) == 0.0:
        return "say an amount of time more than zero"
    hit = _resolve(m["t"], LENGTHS, pack, selected, at)
    if isinstance(hit, str):
        return hit
    sec, e = hit
    cur, hi, why = _room(pack, sec, e)
    cur = round(cur, 3)
    want = cur + by if by is not None else float(to or 0.0)
    if abs(want - cur) < 1e-3:
        return f"{name(sec, e)} is {cur:g} s already"
    more = "longer" if want > cur else "shorter"
    if way and way != more:
        return f"{to:g} s would make {name(sec, e)} {more}, not {way} (it is {cur:g} s now)"
    short = f"{MIN_S:g} s is the shortest it can be"
    new = round(min(max(want, MIN_S), max(hi, MIN_S)), 3)
    if abs(new - cur) < 1e-3 or (new > cur) != (want > cur):
        return f"{name(sec, e)} cannot be {more}: {why if more == 'longer' else short}"
    asked = f"{abs(by):g} s {more}" if by is not None else f"{to:g} s"
    note = "" if abs(new - want) < 1e-6 else f"; you asked for {asked}, but {why if new < want else short}"
    amt = f"{abs(new - cur):g} s {more}"
    if sec in ("graphics", "broll"):
        entry = {"id": e["id"], "rev": e["rev"], "action": "change", "hold": new}
        say = (
            f"Hold {name(sec, e)} {amt} ({new:g} s on screen)"
            if sec == "graphics"
            else f"Keep {name(sec, e)} on screen {amt} ({new:g} s)"
        )
        return [_change(entry, sec, say + note, float(e["out0"]))]
    # a piece of the cut: its end moves; the cut keeps whole sentences, so check there is an effect first
    entry = {"id": e["id"], "rev": e["rev"], "action": "change", "edges": {"src1": round(float(e["src0"]) + new, 3)}}
    ch, no_effect, warn = fb._edges(e, entry, {}, pack)
    if no_effect:
        return f"making {name(sec, e)} {amt} would change nothing: {no_effect}"
    removed = {int(r["sid"]): r for r in pack.get("removed") or [] if r.get("sid") is not None}
    back = next((c["value"] for c in ch if c["path"] == "keep" and c["op"] == "add"), [])
    gone = next((c["value"] for c in ch if c["path"] == "cut" and c["op"] == "add"), [])
    what = [
        f"brings back “{removed[back[0]]['text']}”"
        if len(back) == 1 and back[0] in removed
        else f"brings back {len(back)} sentences"
        if back
        else "",
        f"leaves out {len(gone)} sentence{'s' if len(gone) > 1 else ''}" if gone else "",
        "" if e.get("sids") else f"it lasts {new:g} s",
    ]
    did = ", ".join(w for w in what if w)  # nothing more to say when only the wait after the piece comes in
    say = _say(f"make {name(sec, e)} {amt}" + (f": {did}" if did else "")) + (f" ({'; '.join(warn)})" if warn else "")
    return [_change(entry, sec, say + note, float(e["out1"]))]


def describe(entry: dict, pack: dict) -> str:
    """Any feedback entry in plain words (a model's proposal, before the reviewer takes it)."""
    hit = _index(pack).get(str(entry.get("id")))
    sec, e = hit if hit else (fb._section(str(entry.get("id"))) or "decision", {})
    what = name(sec, e)
    act = entry.get("action")
    if act == "approve":
        return _say("keep", what, "as it is")
    if act == "reject":
        return f"Put back {what}" if sec == "removed" else _say("remove", what)
    parts = []
    if "text" in entry:
        parts.append(f"change {what} to “{entry['text']}”")
    if "title" in entry:
        parts.append(f"rename {what} to “{entry['title']}”")
    if "hold" in entry:
        parts.append(f"hold {what} {float(entry['hold']):g} s")
    if "time" in entry:
        parts.append(f"start {what} at {_fmt(float(entry['time']))}")
    if "place" in entry:
        parts.append(f"move {what} to the {str(entry['place']).replace('-', ' ')}")
    if "params" in entry:
        parts.append(f"set {what}: " + ", ".join(f"{k} {v}" for k, v in entry["params"].items()))
    if "words" in entry:
        text = {w["ref"]: w["text"] for w in e.get("words") or []}
        for k, do in (("out", "take out"), ("back", "put back")):
            if refs := entry["words"].get(k):
                parts.append(f"{do} “{' '.join(text.get(r, r) for r in refs)}”")
    if "edges" in entry:
        parts.append(f"move the edges of {what} to " + ", ".join(f"{k} {float(v):g} s" for k, v in entry["edges"].items()))
    if "move" in entry:
        parts.append(f"move {what} to {entry['move'].get('out0')}-{entry['move'].get('out1')} s")
    return _say("; ".join(parts) or f"change {what}")


def parse_to_run(
    ctx: Any,
    base_profile: Any,
    text: str,
    *,
    at: float | None = None,
    selected: str | None = None,
    llm: bool = False,
    messages: list[dict] | None = None,
    structure_only: bool = False,
) -> dict:
    """``rushes feedback parse``: the current review pack of the run, then ``parse``; with ``llm`` and a language model
    set up in the profile (``[llm]``; never from edits.json), what the parser does not understand goes to the model
    through ``feedback.propose``, each proposal checked like a feedback entry. Typed directions only need the
    current request, its targets and the available settings. Refuses a text over ``MAX_TEXT``
    characters and an ``at`` that is not a finite number of seconds. Writes no feedback and no edits; building the pack
    rewrites ``work/draft/review.json`` and ``review.md``, as ``rushes review-pack`` and GET review-pack do."""
    from . import disclosure, job_report, review_pack  # noqa: PLC0415
    from .artifacts import read_artifact  # noqa: PLC0415
    from .contract import RushesError  # noqa: PLC0415
    from .llm import Provider  # noqa: PLC0415
    from .overlays import live  # noqa: PLC0415
    from .profiles import with_take_values  # noqa: PLC0415

    if len(text) > MAX_TEXT:
        raise RushesError("usage", f"the direction is over {MAX_TEXT} characters", fix="say it in a sentence or two")
    if at is not None and not (math.isfinite(at) and at >= 0):
        raise RushesError("usage", f"at must be a finite number of seconds, 0 or more (got {at})", fix="--at 12.5")
    take, run = Path(ctx.take), Path(ctx.outdir)
    pack = review_pack.build(
        run,
        take=take,
        max_chars=int(ctx.p("captions.max_chars", 32)),
        lines=int(ctx.p("captions.lines", 1)),
        live=lambda owner: live(ctx, owner),
    )
    r = parse(text, pack, at=at, selected=selected, scene=lambda moves_camera: caption_scene(ctx, moves_camera=moves_camera))
    if r["understood"]:
        for c in r["changes"]:  # this take's own answer: its cut may not read the music
            if set(c.get("profile") or {}) & set(base_profile.get("locks") or []):
                msg = f"{NOT_APPLIED} because this setting is locked — unlock it in the profile first."
                return {"understood": False, "changes": [], "refused": True, "via": "rules", "text": text, "message": msg}
            if fb._section(str((c.get("decision") or {}).get("id", ""))) == "sound":
                c["stage"] = stage_of("sound", _index(pack).get(c["decision"]["id"], ("", {}))[1], ctx)
        return {**r, "via": "rules", "text": text}
    why = r["message"]
    if r.get("refused") and why in (UNCHANGED, fb.WHOLE, fb.SPEECH):
        return {**r, "via": "rules", "text": text}
    if r.get("refused"):  # it was understood: a language model must not do it anyway, and no note asks for it again
        return {**r, "via": "rules", "text": text, "message": f"{NOT_APPLIED}: {why}."}
    if not llm or notes.intent(text) or r.get("unavailable"):
        return {**r, "via": None, "text": text, "message": f"{NOT_APPLIED}: {why}. {KEPT}"}
    # edits.json never picks where notes go.
    provider = Provider({**base_profile.section("llm"), "job": "notes"})
    if not getattr(provider, "enabled", False):
        msg = f"{NOT_APPLIED} because no language model is set up — {suggestion(text)}."
        return {**r, "via": None, "text": text, "message": msg}
    ep = take / "edits.json"
    take_prof = with_take_values(
        base_profile, (read_artifact(ep, "edits") if ep.exists() else {}).get("profile") or {}, "edits.json"
    )
    note: dict = {"text": text, "near": [selected] if selected else []}
    if at is not None:
        note["t"] = float(at)
    for_agent = {"direction": True, "notes": [note], "text": None, "unmapped": []}
    if structure_only:
        # The automatic route omits file text when the request could leave this computer.
        for_agent["structure_only"] = True
    try:
        with disclosure.bound(ctx):
            props, prof, warns = fb.propose(provider, pack, for_agent, take_prof)
    finally:
        job_report.keep_notes(ctx)
    reason = fb.reject_problem(pack, {p["id"] for p in props if p["action"] == "reject"})
    if not props and not prof and (not warns or warns[0] in (fb.WHOLE, fb.SPEECH)):
        reason = warns[0] if warns else f"I didn't understand the request — {suggestion(text)}."
    if reason:
        return {"understood": False, "changes": [], "refused": True, "via": "model", "text": text, "message": reason}
    changes: list[dict] = []
    index = _index(pack)
    for p in props:
        entry = {k: v for k, v in p.items() if k not in ("why", "proposed")}
        sec = fb._section(str(entry["id"])) or ""
        e = index.get(entry["id"], ("", {}))[1]
        what = _say("remove", name(sec, e)) if sec == "cuts" and p["action"] == "reject" else describe(entry, pack)
        say = what + f" (proposed by the language model{': ' + p['why'] if p.get('why') else ''})"
        span = _span(sec, e)
        changes.append(_change(entry, sec, say, span[0] if span else None, e))
    for k, v in prof.items():
        changes.append(
            {
                "profile": {k: v},
                "say": f"Set {k} to {v} (proposed by the language model)",
                "stage": fb.rerun_from([{"path": f"profile.{k}"}], ctx),
                "t": None,
            }
        )
    if not changes:
        msg = f"{NOT_APPLIED} because I didn't understand the request — {suggestion(text)}."
        return {"understood": False, "changes": [], "message": msg, "via": None, "text": text, "warnings": warns}
    return {
        "understood": True,
        "changes": copy.deepcopy(changes),
        "message": "; ".join(c["say"] for c in changes),
        "via": "model",
        "text": text,
        "warnings": warns,
    }
