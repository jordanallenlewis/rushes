"""Typed directions (#453): a reviewer's words about the selected decision or the playhead, as a proposed change.

A small strict grammar reads the common requests: longer or shorter by N seconds, or N seconds long (a graphic's hold,
a B-roll span's length, a piece of the cut), remove this, put this back (a removed sentence), and move the camera or
the captions to a place. The grammar must account for the WHOLE direction, after "please" and end punctuation; one
word it cannot account for ("do not", "why", "maybe", "if", "than") means it is not understood. A named target ("the
map", "the lower third") must name a real decision, never the selected one instead. Two requests joined by "and" or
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

from . import caption_scope, notes, subtitles
from . import feedback as fb
from .trims import norm

MAX_TEXT = 2000  # characters: a direction is a sentence or two; anything longer is not a direction (and with
# --propose it would go to the language model whole)
NOT_APPLIED = "NOT applied"
KEPT = "It stays a note for whoever drives Rushes."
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
    "“take out the uh at 1:44”, “move the camera to the top left”, “put the captions at the top” and “subtitles off”, "
    "about the selected decision, the one at "
    "the playhead or one named by its name"
)

# ------------------------------------------------------------------------------------------------------- grammar
# A direction (or each part of one joined by "and" / "then") must match one clause below as a whole.
_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}
_NUM |= {"nine": 9, "ten": 10}
# "this <noun>" must be a decision of that kind; a name may use the noun too ("the map insert", "the insert")
NOUNS = {"piece": "cuts", "insert": "broll", "clip": "broll", "shot": "broll", "b-roll": "broll", "broll": "broll"}
NOUNS |= {"graphic": "graphics", "card": "graphics", "sentence": "removed", "caption": "captions", "move": "moves"}
_A = (
    r"(?P<amt>half an? second|a half second|(?:\d+(?:\.\d+)?|"
    + "|".join(sorted(_NUM, key=len, reverse=True))
    + r")(?: and a half)? ?(?:s|secs?|seconds?))"
)
# the target: this (of a kind), or a name of at most four words (the shortest that lets the rest match), or piece N
_T = rf"(?P<t>(?:this|that)(?: (?:{'|'.join(NOUNS)}))?|it|the [a-z0-9-]+(?: [a-z0-9-]+){{0,3}}?|piece \d+)"
_CORNER = r"the (?P<v>top|upper|bottom|lower)[ -](?P<h>left|right)(?: corner)?"
_PLACE = r"(?P<where>top|middle|centre|center|bottom)"
# one word of the recording: in quotation marks (or "the word uh"), or bare with where it is ("take out the uh at 1:44")
_QUOTED = r"(?:the |a |one )?(?P<spoken>spoken )?(?:(?:word )?[\"“'](?P<word>[^\s\"“”]+?)[,.]?[\"”']|word (?P<named>[^\s\"“”]+))"
_BARE = r"(?:the |a |one )?(?P<word>[^\W\d_][\w'-]*)"
_AT = r" (?:at|around|near) (?P<when>\d+:\d\d(?:\.\d+)?|\d+(?:\.\d+)? ?(?:s|secs?|seconds?))"
WORD_NEAR_S = 1.5  # s: a word said to be at 1:44 may be this far from it
_CAPTION = re.compile(
    r"""(?:please )?(?:change|correct|fix) (?:this|the|that) caption(?: ["“](?P<old>.+?)["”])? to ["“](?P<new>.+?)["”][.!]?""",
    re.I,
)
CAMERA = ("camera", "webcam", "facecam")


_SUBS = r"(?:the |my |any )?(?:sub[ ‐‑–-]?titles|subs|(?:closed )?captions|on[ -]screen words)"
_CLOCK = r"(?:\d+:[0-5]\d(?:\.\d+)?|\d+(?:\.\d+)? ?(?:s|secs?|seconds?)?|the start|the beginning|the end)"
_PART = (
    rf"(?: (?:from )?(?P<a>{_CLOCK}) (?:to|until|till) (?P<b>{_CLOCK})| (?:from|after) (?P<since>{_CLOCK})(?: on| onwards?)?"
    rf"| (?:until|till|before) (?P<till>{_CLOCK})| (?:for|in) the (?P<side>first|last) {_A}"
    r"| (?P<here>here|(?:in|for|during) this (?:part|piece))| (?:in|on|for|from) (?:the|this) (?:whole |entire )?video)?"
)
_BETWEEN = re.compile(rf"\bbetween ({_CLOCK}) and ({_CLOCK})")  # "and" joins two requests everywhere else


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
        (
            "subtitles",
            rf"(?:(?:can you )?turn|switch|put|set|leave|keep) {_SUBS}(?: back)?(?: to)? (?P<show>on|off|automatic){_PART}",
        ),
        ("subtitles", rf"(?:turn|switch) (?P<show>on|off) {_SUBS}{_PART}"),
        ("subtitles", rf"{_SUBS} (?P<show>on|off|automatic){_PART}"),
        ("subtitles", rf"make {_SUBS} (?P<show>automatic)"),
        ("subtitles", rf"(?P<on>add|show|use|bring back|put back|i want) {_SUBS}{_PART}"),
        (
            "subtitles",
            rf"(?:disable|remove|hide|drop|delete|lose|get rid of|take out|take away|no|(?:do not|don't) (?:show|use|add)"
            rf"|i (?:do not|don't) want) {_SUBS}{_PART}",
        ),
        *_word_clauses(_QUOTED, f"(?:{_AT})?"),
        ("by", rf"(?:(?:make|hold|keep) )?(?:{_T} )?{_A} (?P<dir>longer|shorter)"),
        ("by", rf"(?:make|hold|keep) {_T} (?P<dir>longer|shorter) by {_A}"),
        ("by", rf"(?P<verb>lengthen|extend|shorten|trim) {_T} by {_A}"),
        ("to", rf"(?P<verb>make|hold|keep|extend|lengthen|shorten|trim) {_T} to {_A}"),
        ("to", rf"make {_T} {_A} long"),
        ("to", rf"(?:hold|keep) {_T} (?:on screen )?for {_A}"),
        ("remove", rf"(?:remove|delete|drop|cut|hide|lose|get rid of) {_T}"),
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
_POLITE = re.compile(r"^(?:please|kindly),? |,? (?:please|thanks|thank you)$")
_JOIN = re.compile(r",? (?:and then|and|then) (?!a half\b)")
# every word the grammar knows (what is left is said back as unknown)
VOCAB = frozenset(
    re.findall(r"[a-z]+(?:-[a-z]+)?", " ".join(re.sub(r"\(\?P<\w+>|\\[a-z]|\[[^]]*\]", " ", p.pattern) for _, p in CLAUSES))
) | {"please", "kindly", "thanks", "thank", "you", "and", "then"}


def _words(text: str) -> tuple[str, bool]:
    """The direction in lower case without end punctuation and politeness words; True when it is a question."""
    s = re.sub(r"\s+", " ", text.lower().replace("’", "'").replace("‘", "'")).strip()
    question = s.rstrip(".! ").endswith("?")
    s = re.sub(r"[.!]+$", "", s).strip()
    while (t := _POLITE.sub("", s).strip()) != s:
        s = t
    return s, question


def _seconds(amt: str) -> float:
    """An amount the grammar matched ("two seconds", "2s", "half a second", "1.5 seconds", "one and a half s")."""
    plus = " and a half" in amt
    if "half" in amt and not plus:
        return 0.5
    n = re.match(r"\d+(?:\.\d+)?|[a-z]+", amt)[0]  # type: ignore[index]
    return float(_NUM[n] if n in _NUM else n) + (0.5 if plus else 0.0)


def _fmt(t: float) -> str:
    minutes, ms = divmod(round(t * 1000), 60000)
    return f"{minutes}:{ms / 1000:06.3f}" if ms % 100 else f"{minutes}:{ms / 1000:04.1f}"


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


def parse(
    text: str, pack: dict, *, at: float | None = None, selected: str | None = None, scene: Any = None, shows: Any = None
) -> dict:
    """``text`` about the ``selected`` decision id or the playhead ``at`` (output seconds) -> ``{"understood", "changes",
    "message"}``. Each change is ``{"decision": <feedback entry>}`` or ``{"profile": {key: value}}`` with ``say`` (plain
    words), ``stage`` (where a re-run starts) and ``t``. ``scene(moves_camera)`` gives the captions and faces of the edit
    (`caption_scene`); with it a named place for the captions becomes the nearest line there that stays clear of faces,
    and one that would cover a face is ``refused``: understood, not proposed, with ``message`` saying what works. ``shows``:
    the profile with this video's own values, for the subtitles it has now. Pure: nothing is written."""
    s, question = _words(text)

    def no(why: str) -> dict:
        return {"understood": False, "changes": [], "message": why} | ({} if caption_scope.accepts(text) else {"refused": True})

    if question:
        return no(f"“{text.strip()}” reads as a question, not a direction")
    if match := _CAPTION.fullmatch(" ".join(text.split())):
        got = _caption_text(match, pack, at, selected)
        return no(got) if isinstance(got, str) else {"understood": True, "changes": got, "message": got[0]["say"]}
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
        mode = {"key lines only": "emphasis", "every sentence": "running"}.get(match[1])
        say = f"Captions: {match[1]}"
        chosen = {subtitles.KEY: "off"} if mode is None else {"captions.mode": mode, subtitles.KEY: "on"}
        change = {"profile": chosen, "say": say, "stage": "captions", "t": None}
        return {"understood": True, "changes": [change], "message": say}
    parts = _JOIN.split(_BETWEEN.sub(r"from \1 to \2", s))
    changes: list[dict] = []
    for part in parts:
        got = _clause(part, pack, at, selected, s)
        if isinstance(got, str):
            return no(got + ("; nothing in this direction is proposed" if len(parts) > 1 else ""))
        changes += got
    if shows is not None and any("spans" in c and "subtitles" in c for c in changes):
        legacy = subtitles.legacy(shows)
        if legacy == "off" or (legacy == "shorts" and subtitles.upright(shows)):
            return no("Choose subtitles for the whole video before changing one part")
    changes = [_subtitles_now(c, shows) if "subtitles" in c else c for c in changes]
    keys = [c["decision"]["id"] if "decision" in c else next(iter(c["profile"])) for c in changes]
    if len(set(keys)) < len(keys):
        return no("two parts of this direction change the same thing; say them one at a time")
    moves_camera = any("camoverlay.corner" in c.get("profile", {}) for c in changes)
    for i, c in enumerate(changes):
        if "where" in c:
            got = _settled(c, scene, moves_camera)
            if isinstance(got, str):
                return no(got + ("; nothing in this direction is proposed" if len(parts) > 1 else "")) | {"refused": True}
            changes[i] = got
    return {"understood": True, "changes": changes, "message": "; ".join(c["say"] for c in changes)}


def _clause(s: str, pack: dict, at: float | None, selected: str | None, request: str) -> list[dict] | str:
    """One request matched whole by the grammar -> its changes, or why there are none."""
    for kind, pat in CLAUSES:
        if m := pat.fullmatch(s):
            result = _HANDLE[kind](m, pack, at, selected)
            if isinstance(result, str):
                return result
            # A pronoun alone does not name a separate object in a compound request.
            target = m.groupdict().get("t", s)
            scope = request if target in (None, "this", "that", "it") else s
            for c in result:
                keys = [subtitles.KEY] if "subtitles" in c else list(c.get("profile", {}))
                if "decision" in c:
                    keys.append(fb._section(c["decision"]["id"]) or "")
                if not caption_scope.accepts(scope, *keys, spoken=bool(m.groupdict().get("spoken"))):
                    return caption_scope.REFUSAL
            return result
    if not caption_scope.accepts(s):
        if "only" in s and "shorts" in s:
            return "Automatic shows subtitles in Shorts and other upright videos. It cannot exclude an upright master"
        return caption_scope.REFUSAL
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
    if m["t"] in ("this sentence", "that sentence"):
        hit = _this(pack, ("cuts",), selected, at)
        if not isinstance(hit, str) and len(hit[1].get("sids") or []) != 1:
            return "This piece does not identify a single sentence. Ask for the cut separately"
    else:
        hit = _resolve(m["t"], ON_SCREEN, pack, selected, at)
    if isinstance(hit, str):
        # "take out the uh" can name a word. "remove the background" must never guess a spoken word.
        if not m[0].startswith("take "):
            return hit
        name_ = re.fullmatch(r"the (?P<word>[^\s]+)", m["t"])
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


def _clock(said: str, end: float) -> float:
    if said in ("the start", "the beginning", "the end"):
        return end if said == "the end" else 0.0
    mins, _, secs = said.rpartition(":")
    return int(mins or 0) * 60 + float(re.match(r"[\d.]+", secs)[0])  # type: ignore[index]


def _recorded(pack: dict, a: float, b: float) -> list[tuple[float, float]] | None:
    """The seconds of the recording that play from ``a`` to ``b`` of the video. What the cut left out in between belongs to
    them too, unless another part of the video shows it: words put back later are then treated like those around them."""
    cuts = sorted(pack.get("cuts") or [], key=lambda c: float(c["out0"]))
    got: list[list[float]] = []
    rest: list[tuple[float, float]] = []
    for c in cuts:
        o0, o1, s0, s1 = (float(c[k]) for k in ("out0", "out1", "src0", "src1"))
        x, y = max(a, o0), min(b, o1)
        if y - x > 1e-6:
            got.append([s0 + x - o0, s0 + y - o0])
            rest += [(s0, s0 + x - o0), (s0 + y - o0, s1)]
        else:
            rest.append((s0, s1))
    if any(min(y, q) - max(x, p) > 1e-6 for x, y in got for p, q in rest):
        return None
    out: list[list[float]] = []
    for s0, s1 in sorted(got):
        if out and not any(p < s0 - 1e-6 and out[-1][1] + 1e-6 < q for p, q in rest if q - p > 1e-6):
            out[-1][1] = max(out[-1][1], s1)
        else:
            out.append([s0, s1])
    return [(round(x, 3), round(y, 3)) for x, y in out]


def _subtitles(m: re.Match, pack: dict, at: float | None, selected: str | None) -> list[dict] | str:
    """Subtitles on, off or automatic, for the whole video or one part of it."""
    if re.search(r"\d{10}", m[0]):
        return "Use a shorter time for subtitles"
    g = m.groupdict()
    choice = {"automatic": "auto"}.get(g.get("show") or "", g.get("show")) or ("on" if g.get("on") else "off")
    end = max([float(pack.get("runtime") or 0.0), *(float(c["out1"]) for c in pack.get("cuts") or [])])
    a, b = 0.0, end
    if g.get("a"):
        a, b = _clock(g["a"], end), _clock(g["b"], end)
    elif g.get("since"):
        a = _clock(g["since"], end)
    elif g.get("till"):
        b = _clock(g["till"], end)
    elif g.get("side"):
        a, b = (0.0, _seconds(g["amt"])) if g["side"] == "first" else (max(0.0, end - _seconds(g["amt"])), end)
    elif g.get("here"):
        hit = _index(pack).get(selected) if selected else None
        got = hit if hit and _span(*hit) else _this(pack, ("cuts",), None, at)
        if isinstance(got, str):
            return "say from when to when, or move the playhead onto the part you mean"
        a, b = _span(*got) or (a, b)
    else:
        what = {"on": "Put subtitles on", "off": "Turn the subtitles off", "auto": "Subtitles: automatic"}[choice]
        return [{"subtitles": choice, "say": what, "stage": fb.rerun_from([{"path": f"profile.{subtitles.KEY}"}]), "t": None}]
    if choice == "auto":
        return "automatic is a choice for the whole video; a part can have its subtitles on or off"
    if b <= a:
        return f"{_fmt(a)} to {_fmt(b)} is no part of a video"
    spans = _recorded(pack, a, b)
    if spans is None:
        return "This passage repeats elsewhere. I can only change subtitles for both copies together"
    if not spans:
        return f"the video ends at {_fmt(end)}"
    if any(x >= y for x, y in spans):
        return "Choose a part at least a millisecond long"
    say = f"{'Put subtitles on' if choice == 'on' else 'Turn the subtitles off'} from {_fmt(a)} to {_fmt(min(b, end))}"
    stage = fb.rerun_from([{"path": f"profile.{subtitles.PARTS}"}])
    return [{"subtitles": choice, "spans": spans, "say": say, "stage": stage, "t": a}]


def _subtitles_now(c: dict, shows: Any) -> dict:
    """The change as this video's own values, over what it has now (``shows``: its profile; None: nothing of its own)."""
    choice, spans = c.pop("subtitles"), c.pop("spans", None)
    old = list(shows.get(subtitles.PARTS) or []) if shows is not None else []
    if spans is None:
        return c | {"profile": {subtitles.KEY: choice, **({subtitles.PARTS: []} if old else {})}}
    if shows is not None and shows.get(subtitles.KEY, subtitles.AS_SET) == subtitles.AS_SET:
        # a part needs a choice for the rest: the one this video has in effect
        rest = subtitles.said(shows)
    else:
        rest = None
    parts = [{"from": a, "to": b, "show": choice == "on"} for a, b in spans]
    return c | {"profile": {subtitles.PARTS: parts, **({subtitles.KEY: rest} if rest else {})}}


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


_HANDLE = {"by": _by, "to": _to, "remove": _remove, "back": _back, "word": _word, "camera": _camera}
_HANDLE |= {"captions": _captions, "subtitles": _subtitles}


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
    through ``feedback.propose``, each proposal checked like a feedback entry; it gets the person's rules, what is
    decided and the ``messages`` of the thread so far (``rushes.standing``). Refuses a text over ``MAX_TEXT``
    characters and an ``at`` that is not a finite number of seconds. Writes no feedback and no edits; building the pack
    rewrites ``work/draft/review.json`` and ``review.md``, as ``rushes review-pack`` and GET review-pack do."""
    from . import disclosure, job_report, review_pack  # noqa: PLC0415
    from .artifacts import read_artifact  # noqa: PLC0415
    from .contract import RushesError  # noqa: PLC0415
    from .llm import Provider  # noqa: PLC0415
    from .overlays import live  # noqa: PLC0415
    from .profiles import with_take_values  # noqa: PLC0415
    from .standing import standing  # noqa: PLC0415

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
    intent = notes.intent(text)
    removal = notes.removal(text)
    style = notes.STYLE.get(intent or "")
    if (
        (style and style[0].startswith("captions.") and not _JOIN.search(text.lower()) and "?" not in text)
        or intent == "remove_fillers"
        or (intent == "tighter" and removal)
    ):
        # Preview the same style change as a feedback note, before a named target or a model can claim it.
        note = {"text": text, "t": float(at or 0)}
        row = notes.resolve(note, pack, None, base_profile.get, fb._bounds, ctx.own)
        if "why" not in row:
            row["why"] = f"Set {row['key']} to {row['value']}"
        answer = {"understood": True, "via": "rules", "text": text, "message": row["why"], "changes": []}
        if row["status"] == "already":
            return answer
        key = row["key"]
        if key in (base_profile.get("locks") or []):
            return {**answer, "message": f"The profile locks this setting ({key}). Nothing changed."}
        stage = fb.rerun_from([{"path": f"profile.{key}"}], ctx)
        change = {"profile": {key: row["value"]}, "say": row["why"], "stage": stage, "t": None}
        return {**answer, "changes": [change]}
    scene = lambda moves_camera: caption_scene(ctx, moves_camera=moves_camera)  # noqa: E731
    r = parse(text, pack, at=at, selected=selected, scene=scene, shows=ctx.profile)
    if r["understood"]:
        for c in r["changes"]:  # this take's own answer: its cut may not read the music
            if fb._section(str((c.get("decision") or {}).get("id", ""))) == "sound":
                c["stage"] = stage_of("sound", _index(pack).get(c["decision"]["id"], ("", {}))[1], ctx)
        return {**r, "via": "rules", "text": text}
    why = r["message"]
    if r.get("refused"):  # it was understood: a language model must not do it anyway, and no note asks for it again
        return {**r, "via": "rules", "text": text, "message": f"{NOT_APPLIED}: {why}."}
    if intent is None and removal:
        why = notes.NOT_UNDERSTOOD.rstrip(".")
    if not llm or (removal and intent is not None):
        return {**r, "via": None, "text": text, "message": f"{NOT_APPLIED}: {why}. {KEPT}"}
    # edits.json never picks where notes go.
    provider = Provider({**base_profile.section("llm"), "job": "notes"})
    if not getattr(provider, "enabled", False):
        msg = f"{NOT_APPLIED}: {why}. There is no language model set up ([llm] in the profile) to read it. {KEPT}"
        return {**r, "via": None, "text": text, "message": msg}
    ep = take / "edits.json"
    take_prof = with_take_values(
        base_profile, (read_artifact(ep, "edits") if ep.exists() else {}).get("profile") or {}, "edits.json"
    )
    t = float(at or 0.0)
    for_agent = {"notes": [{"t": t, "text": text, "near": fb._near(pack, t)}], "text": None, "unmapped": []}
    context = standing(take, run, pack, base_profile, messages, structure_only=structure_only)
    if structure_only:
        # Automatic directions expose only validated references and times to the proposer.
        # Keep the real pack for validation and human-readable explanations.
        for_agent["structure_only"] = True
        if selected and selected in _index(pack):
            for_agent["notes"][0]["near"] = [selected]
    try:
        with disclosure.bound(ctx):
            props, prof, warns = fb.propose(provider, pack, for_agent, take_prof, context)
    finally:
        job_report.keep_notes(ctx)
    # A valid piece id alone does not make it the object of an unknown removal request.
    if removal and any(fb._section(p["id"]) == "cuts" for p in props):
        props, prof, warns = [], {}, ["the request did not identify a piece to cut"]
    changes = []
    for p in props:
        entry = {k: v for k, v in p.items() if k not in ("why", "proposed")}
        sec = fb._section(str(entry["id"])) or ""
        e = _index(pack).get(entry["id"], ("", {}))[1]
        say = describe(entry, pack) + f" (proposed by the language model{': ' + p['why'] if p.get('why') else ''})"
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
        msg = f"{NOT_APPLIED}: {why}, and the language model proposed nothing that checks out ({'; '.join(warns) or 'no proposal'}). {KEPT}"
        return {"understood": False, "changes": [], "message": msg, "via": None, "text": text, "warnings": warns}
    return {
        "understood": True,
        "changes": copy.deepcopy(changes),
        "message": "; ".join(c["say"] for c in changes),
        "via": "model",
        "text": text,
        "warnings": warns,
    }
