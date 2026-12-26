"""B-roll placement (``docs/stages/broll.md``): where a short clip covers the A-roll picture, on the output timeline.

Pure: no file access. The ``broll`` stage feeds it the kept words (take time, mapped onto the cut), the sentences, the
EDL pieces and chapters and the profile's inserts, and writes what it returns to ``work/broll.json``.

Rules, in order:

1. **Match.** A phrase matches a run of kept words, case-insensitively: every phrase word but the last equals its
   word, the last is a prefix of its word (``"temperature anomal"`` matches "temperature anomalies").
2. **Span.** It starts ``lead_s`` before the first matched word and runs to the end of that word's sentence (its last
   kept word). A ``data`` insert (the default ``kind``: a chart or map to read) runs on through the following
   sentences until it has been up ``min_read_s`` (8 s by default), then through every further sentence that speaks
   one of its phrases again (the same thought), while that stays within the clip's length. It is then clamped to
   ``[min_s, max_s]``, to the chapter it starts in and to the runtime; a data span still shorter than ``min_read_s``
   is left out (too quick to read). ``footage`` inserts keep the sentence and ``min_s``. A start within
   ``join_guard_s`` of a cut join moves to just after the join. Edges snap to output frames.
   **On-screen floor** (``broll.min_on_screen_s``, 2.5 s): no span is shorter than ``on_screen_floor`` (the floor, a
   little longer for a busy or detailed picture), nor than the insert's ``min_s`` when that is larger; a smaller
   ``max_s`` is raised to it. A span that ends before its floor runs on to the next phrase boundary (a sentence end
   or a pause of ``PAUSE_S``) past the floor, padded to the floor only when no boundary is in reach; one that still
   cannot reach it (a chapter, a section break or the video ends) is left out, never cut short. So is a short span
   whose floor would run into the next insert's phrase: it is dropped rather than flash by, unless the profile lets
   pictures run back to back (``min_gap_s`` 0): then it is a **montage** shot that cuts straight to the next picture
   (it ends where that one starts; no floor, never dropped for being short).
   **Never against the words** (#694): where the span's sentence names known places or things (``PLACES``, and what
   any insert ``shows``) and none the clip ``shows``, the clip is left out; a span ends before a later sentence like
   that (or is left out when it then cannot be read). An insert without ``shows`` is not checked.
3. **Merge.** Spans of one insert that overlap or sit within ``merge_gap_s`` of each other become one (at most
   ``max_s`` long).
4. **Spacing.** In time order, a span is kept only ``min_gap_s`` or more after the previous kept span ends, and while
   fewer than ``max_per_min`` spans start in the 60 s before it. A clip shows once per video (``clip_ids``: inserts
   of one file are one clip) unless its insert sets ``repeat`` (or ``playback = "continue"``).
5. **Vetoes** (edits.json ``broll``, from a review reject) come off last, so every other span keeps its place and id.

After placement each span picks its **window** of the clip: ``at_s`` (a clip-time hint) first; else, with
``years = [first, last]`` (the years the clip runs through), the latest time spoken in the span, or else in its sentence, sets
where the window ends: a year, a decade, "forty years ago", or the end for words about now (``rushes.clip_time``); else ``window = "end"`` (or ``"auto"`` on a ``cumulative`` animation) shows the clip's end; else the
clip plays from its ``playback`` position. A window shorter than the span holds its last frame (``hold``), slows down
to fill it (``slow``, never below ``MIN_SPEED``, then holds) or loops (``loop``). Data spans ease in and out over
``transition_s`` (1 s by default, smoothstep); footage keeps ``broll.transition_s`` and a linear crossfade.

Ids are R2 decision ids, ``broll:<hash>`` over the insert name and the Take time of the first matched word: the
length and window choices never change them, so a review veto still finds its span. A review change (edits.json
``broll`` ``{insert, t, hold, time}``) sets that span's length in seconds and its start in output seconds last, inside
the room between the spans next to it, so every other span keeps its place.
"""

from __future__ import annotations

import fnmatch
import math
import re
from collections.abc import Callable, Collection
from dataclasses import dataclass, field

from . import clip_time as CT
from . import voice_lead as VL
from .decision_id import decision_key, ms
from .phrases import pick_phrase, tokens
from .timeline import Piece, words_in_pieces

WINDOW_S = 60.0
VETO_TOL = 0.0015  # a veto's take time (3 decimals in edits.json) matches the span anchored within this
DEFAULTS = {
    "max_per_min": 2.0,
    "min_gap_s": 15.0,
    "lead_s": 0.2,
    "merge_gap_s": 2.0,
    "join_guard_s": 0.3,
    "min_on_screen_s": 2.5,
}
# The floor rises with how much a picture holds: BUSY_EXTRA_S more at DATA_DETAIL detail and above, linearly below it
# (a smooth globe at 0.01 gets about 0.25 s more). Data visuals also keep their read time, which is longer.
BUSY_EXTRA_S = 1.5
PAUSE_S = 0.25  # a silence this long between two kept words is a phrase boundary a span may end on
FLASH_S = 1.0  # a return to the speaker shorter than this between two B-roll spans is a flicker: the spans butt-join
MIN_SPEED = 0.5  # ``slow`` overrun: the slowest a window plays before it holds
DATA_READ_S = 8.0  # a declared data visual's default min_read_s
DATA_TRANSITION_S = 0.2  # and its eased crossfade: about six frames (a long one is a muddy double exposure)
# A picture's read time from what it shows (``detail``): any insert whose clip is dense with fine high-contrast detail
# (text, axes, legends, a map's outlines) is a data visual, whatever its declared kind, and stays fully visible (fades
# not counted) for at least ``read_time(detail)``: READ_FLOOR_S, plus READ_PER_DETAIL s per unit of detail over
# DATA_DETAIL, at most READ_MAX_S. Speaker footage and a smooth globe measure about 0.01-0.02, a chart 0.12 and up.
DATA_DETAIL = 0.06
READ_FLOOR_S = 2.5
READ_PER_DETAIL = 20.0
READ_MAX_S = 8.0
DETAIL_W = 640  # detail is measured on gray frames this wide
STROKE = 60.0  # a luma step this large between neighbouring pixels is a stroke edge (text, a line, an outline)
BLOCK = 8  # detail = share of BLOCK x BLOCK blocks that hold some stroke edges but are not all texture
CLAUSE_WORDS = frozenset({"a", "an", "the", "in", "on", "of", "at", "to", "for", "with", "by", "from", "and", "or", "into"})
CLAUSE_GAP_S = 0.8  # a function word at most this far before the phrase belongs to it ("in heat waves")
INSERT_DEFAULTS = {
    "kind": "data",
    "phrases": [],
    "min_s": 4.0,
    "max_s": 14.0,
    "playback": "restart",
    "overrun": "hold",
    "layout": "screen+cam",
    "min_read_s": None,
    "window": "auto",
    "at_s": None,
    "years": [],
    "cumulative": False,
    "transition_s": None,
    "focus": None,
    "screen": None,
    "shows": [],
    "repeat": False,
}
# Names a span's words are checked against (#694), with every insert's ``shows``: places a clip of somewhere else
# contradicts when the speaker names them and none of what the clip shows.
PLACES = (
    "Africa", "Alaska", "Alps", "Amazon", "Andes", "Antarctica", "Antarctic", "Arctic", "Asia", "Atlantic", "Australia",
    "Europe", "Greenland", "Himalaya", "Indian Ocean", "Jupiter", "Mars", "Mediterranean", "North America", "North Pole",
    "Pacific", "Rockies", "Sahara", "Saturn", "Siberia", "South America", "South Pole", "Southern Ocean", "Venus",
)  # fmt: skip
KINDS = ("data", "footage")
WINDOWS = ("auto", "start", "end")
PLAYBACK = ("restart", "continue")
OVERRUN = ("hold", "slow", "loop")
LAYOUTS = ("screen+cam", "screen")


def norm(word: str) -> str:
    """A word as phrases compare it: lower case, letters, digits and inner apostrophes only."""
    return re.sub(r"[^\w']+", "", str(word).casefold()).strip("'")


def phrase_tokens(phrase: str) -> list[str]:
    return [t for t in (norm(x) for x in str(phrase).split()) if t]


def matches(tokens: list[str], words: list[str]) -> bool:
    """``tokens`` against the same number of normalised ``words``: exact except the last, which is a prefix."""
    if not tokens or len(words) < len(tokens):
        return False
    *head, last = tokens
    return all(a == b for a, b in zip(head, words)) and words[len(tokens) - 1].startswith(last)


def _said(name: list[str], words: list[str]) -> bool:
    """Name tokens ``name`` against as many words: each equal, the last also with a plural or possessive ending."""
    if not name or len(words) < len(name):
        return False
    *head, last = name
    return all(a == b for a, b in zip(head, words)) and words[len(name) - 1] in (last, last + "s", last + "'s")


def _same_name(a: str, b: str) -> bool:
    """Two names for one thing: equal tokens, or one the other's prefix ("Antarctic" and "Antarctica")."""
    x, y = phrase_tokens(a), phrase_tokens(b)
    return bool(x and y) and (matches(x, y) or matches(y, x)) and len(x) == len(y)


def contradiction(toks: list[str], a: int, b: int, names: list[str], shows: list[str]) -> list[str]:
    """The ``names`` said in kept words ``toks[a..b]`` when none of them is one the clip ``shows`` (its metadata):
    the words are about something else. Empty when nothing known is named, one named thing is shown, or the clip has
    nothing on record (no ``shows``: never judged)."""
    if not shows:
        return []
    said = [n for n in names if any(_said(phrase_tokens(n), toks[i : i + len(phrase_tokens(n))]) for i in range(a, b + 1))]
    if not said or any(_same_name(n, s) for n in said for s in shows):
        return []
    return said


@dataclass
class Kept:
    """A kept word: its index in words.json, take start, output interval, normalised text."""

    i: int
    src: float
    out0: float
    out1: float
    tok: str
    raw: str = ""


def kept_words(words: list[dict], pieces: list[Piece]) -> list[Kept]:
    """The words the output plays (``timeline.words_in_pieces`` rules), with their take index and time."""
    out = []
    for k, w in enumerate(words):
        got = words_in_pieces([w], pieces)
        if got:
            t0, t1, _ = got[-1]  # in the body: a cold open's copy of the word comes before it
            out.append(Kept(int(w.get("i", k)), float(w["t0"]), float(t0), float(t1), norm(w["w"]), str(w["w"])))
    return out


@dataclass
class Plan:
    spans: list[dict] = field(default_factory=list)
    suggestions: list[dict] = field(default_factory=list)
    dropped: list[dict] = field(default_factory=list)
    considered: list[dict] = field(default_factory=list)  # agent-mind records (``considering`` / ``decided``)
    warnings: list[str] = field(default_factory=list)  # review changes that could not be placed as set


def gap_suggestions(kept: list[Kept], spans: list[dict], runtime: float, fps: float) -> list[dict]:
    """Suggest footage for each bare minute, in output time. Never offer a rejected clip or place a span."""
    suggestions = []
    start = 0.0
    for span in [*spans, {"f0": round(runtime * fps), "f1": round(runtime * fps)}]:
        end = span["f0"] / fps
        count = int((end - start + 1e-6) / WINDOW_S)
        for i in range(count):
            width = (end - start) / count
            a, b = start + i * width, start + (i + 1) * width
            mid = (a + b) / 2
            window = {"out0": round(a, 6), "out1": round(b, 6)}
            # Keep a query inside one uninterrupted utterance, even across cuts in the transcript.
            runs: list[list[Kept]] = []
            for w in kept:
                if w.out0 < a or w.out1 > b:
                    continue
                prev = runs[-1][-1] if runs else None
                if not prev or w.i != prev.i + 1 or w.out0 - prev.out1 > PAUSE_S or prev.raw.endswith((".", "!", "?")):
                    runs.append([])
                runs[-1].append(w)
            runs.sort(key=lambda run: abs((run[0].out0 + run[-1].out1) / 2 - mid))
            for run in runs:
                text = " ".join(w.raw for w in run)
                phrase = pick_phrase([text], max_words=5) or pick_phrase([text], min_words=2, max_words=2)
                if phrase:
                    timed = [(token, w.out0) for w in run for token in tokens(w.raw)]
                    copy = tuple(token for token, _ in timed)
                    at = next(t for k, (_, t) in enumerate(timed) if copy[k : k + len(phrase.words)] == phrase.words)
                    suggestions.append(window | {"kind": "search", "at": round(at, 6), "query": phrase.text})
                    break
            else:
                suggestions.append(window | {"kind": "crop", "at": round(mid, 6)})
        start = max(start, span["f1"] / fps)
    return suggestions


def insert_cfg(raw: dict | None, measured: float | None = None) -> dict:
    """An insert's settings with the defaults filled in. ``measured``: the read time its picture needs
    (``read_time``; 0 or None: not a data visual by what it shows). A data visual's read time wins over a smaller
    ``max_s`` (``max_s`` is raised to it): shown for less, it cannot be read."""
    c = {**INSERT_DEFAULTS, **(raw or {})}
    c["min_s"], c["max_s"] = float(c["min_s"]), float(c["max_s"])
    if c["max_s"] < c["min_s"]:
        c["max_s"] = c["min_s"]
    seen = float(measured or 0.0)
    # a min_read_s the profile sets (0 or more) is the editor's call (a fast montage of busy screens): it wins over the
    # measured read time; unset or -1 keeps the measured floor
    declared = c["min_read_s"] is not None and float(c["min_read_s"]) >= 0
    c["read_measured_s"] = round(seen, 3)
    c["read_declared"] = declared
    if declared:
        seen = 0.0
    data = c["kind"] == "data" or seen > 0
    if not declared:
        c["min_read_s"] = DATA_READ_S if c["kind"] == "data" else 0.0
    c["min_read_s"] = max(min(float(c["min_read_s"]), c["max_s"]), seen)
    c["max_s_set"] = c["max_s"]
    c["max_s"] = max(c["max_s"], c["min_read_s"])
    if c["at_s"] is not None and float(c["at_s"]) < 0:
        c["at_s"] = None
    if c["transition_s"] is not None and float(c["transition_s"]) < 0:
        c["transition_s"] = None
    if c["transition_s"] is None and data:
        c["transition_s"] = DATA_TRANSITION_S
    c["ease"] = "smooth" if data else "linear"
    c["data"] = data
    c["shows"] = [str(x) for x in c["shows"] or [] if str(x).strip()]
    c["repeat"] = bool(c["repeat"]) or c["playback"] == "continue"  # resuming across spans asks for more than one
    return c


def insert_for(inserts: dict | None, file: str, word: str = "", insert: str = "") -> dict | None:
    """The settings the profile has for a clip that a storyboard shows, by the clip's file name: of several inserts of one
    file the one it was chosen by (``insert``), else the one whose phrase is said there (``word``). None: the clip is not the profile's."""
    mine = inserts_of(inserts, file)
    name = insert if insert in mine else insert_said(mine, word) or next(iter(mine), "")
    return mine.get(name)


def inserts_of(inserts: dict | None, file: str) -> dict[str, dict]:
    """The inserts of the profile whose ``file`` is this one, by name in the order they are looked at."""
    rows = sorted((k, v or {}) for k, v in (inserts or {}).items())
    return {k: v for k, v in rows if fnmatch.fnmatch(file.lower(), str(v.get("file") or "").lower())}


def insert_said(mine: dict[str, dict], word: str) -> str:
    """The name of the first of these inserts whose phrase is said in ``word``, from its beginning; "" for none."""
    said = [norm(w) for w in word.split()]
    return next((k for k, v in mine.items() if any(matches(phrase_tokens(p), said) for p in v.get("phrases") or [])), "")


def generated_insert(raw: dict | None) -> dict:
    """An insert whose clip was generated (``generate`` prompt, rushes#259) as placement uses it: footage unless the
    profile says otherwise, and always ``screen+cam``, so the speaker's own camera stays on screen in its card while a
    generated clip shows. Generated media illustrates; it never stands in for real footage of the speaker."""
    c = {k: v for k, v in (raw or {}).items() if k not in ("generate", "generate_s", "generate_as")}
    c.setdefault("kind", "footage")
    c["layout"] = "screen+cam"
    return c


def detail(frames) -> float:  # noqa: ANN001 - (n, h, w) gray uint8 / float array
    """How much there is to read in a picture, 0..1: the median over the frames of the share of ``BLOCK``-pixel blocks
    that hold stroke edges (a luma step of ``STROKE`` or more) on 3-45 % of their pixels, as text, axes, legends and
    outlines do; a flat block has none, a block of pure texture more. Pure and deterministic (no OCR)."""
    import numpy as np  # noqa: PLC0415

    f = np.asarray(frames, dtype=np.float32)
    if f.ndim != 3 or f.shape[1] < BLOCK + 1 or f.shape[2] < BLOCK + 1:
        return 0.0
    out = []
    for x in f:
        g = np.maximum(np.abs(np.diff(x, axis=1))[:-1, :], np.abs(np.diff(x, axis=0))[:, :-1]) > STROKE
        h, w = (g.shape[0] // BLOCK) * BLOCK, (g.shape[1] // BLOCK) * BLOCK
        share = g[:h, :w].reshape(h // BLOCK, BLOCK, w // BLOCK, BLOCK).mean(axis=(1, 3))
        out.append(float(((share > 0.03) & (share < 0.45)).mean()))
    return round(float(np.median(out)), 4)


def read_time(d: float) -> float:
    """Seconds a picture of detail ``d`` must be fully visible to be read: 0 under ``DATA_DETAIL`` (not a data
    visual), else ``READ_FLOOR_S`` plus ``READ_PER_DETAIL`` s per unit of detail over it, at most ``READ_MAX_S``."""
    if d < DATA_DETAIL:
        return 0.0
    return round(min(READ_MAX_S, READ_FLOOR_S + READ_PER_DETAIL * (d - DATA_DETAIL)), 2)


def on_screen_floor(base: float, d: float | None = None) -> float:
    """Seconds a B-roll span of a picture of detail ``d`` stays on screen at least: ``base``
    (``broll.min_on_screen_s``; 0 = no floor) plus up to ``BUSY_EXTRA_S`` for a busy or detailed picture."""
    if base <= 0:
        return 0.0
    return round(base + BUSY_EXTRA_S * min(1.0, max(0.0, float(d or 0.0)) / DATA_DETAIL), 2)


def _boundary_after(kept: list[Kept], k: int, t: float, sent_of: dict[int, int]) -> float | None:
    """The output end of the first phrase boundary at or after ``t``, from kept word ``k`` on: a word that ends its
    sentence, or is followed by a pause of ``PAUSE_S`` or more (or by nothing). None when there is none."""
    for j in range(k, len(kept)):
        w = kept[j]
        if w.out1 < t - 1e-9:
            continue
        nxt = kept[j + 1] if j + 1 < len(kept) else None
        if nxt is None or nxt.out0 - w.out1 >= PAUSE_S - 1e-9:
            return w.out1
        sid = sent_of.get(w.i)
        if sid is not None and sent_of.get(nxt.i) != sid:
            return w.out1
    return None


def fades_s(ic: dict, xfade: float, xfade_out: float | None = None) -> float:
    """The fade in plus the fade out a span of insert settings ``ic`` gets (``xfade`` in, ``xfade_out`` out, default
    the same: ``rushes.join_style.join_s`` of ``broll_in`` / ``broll_out``; the insert's own ``transition_s`` wins on
    both sides): none of it counts as read time."""
    if ic.get("transition_s") is not None:
        return 2 * max(0.0, float(ic["transition_s"]))
    return max(0.0, xfade) + max(0.0, xfade if xfade_out is None else xfade_out)


def clause_start(kept: list[Kept], k: int, sent_of: dict[int, int]) -> int:
    """The kept index the phrase starting at kept word ``k`` is said from: back over up to three function words
    (``CLAUSE_WORDS``) of the same sentence said just before it ("in heat waves"), so the picture changes as the
    spoken item starts, with its caption, not mid-phrase."""
    j = k
    while (
        j > 0
        and k - j < 3
        and kept[j - 1].tok in CLAUSE_WORDS
        and sent_of.get(kept[j - 1].i) == sent_of.get(kept[k].i)
        and kept[j].out0 - kept[j - 1].out1 <= CLAUSE_GAP_S
    ):
        j -= 1
    return j


def _sentence_end(kept: list[Kept], k: int, sent_of: dict[int, int]) -> float:
    """Output end of the sentence of kept word ``k``: its last kept word (the word itself without sentences)."""
    sid = sent_of.get(kept[k].i)
    end = kept[k].out1
    for w in kept[k + 1 :]:
        if sid is None or sent_of.get(w.i) != sid:
            break
        end = w.out1
    return end


def _sentences_after(kept: list[Kept], k: int, sent_of: dict[int, int]) -> list[tuple[float, int, int]]:
    """``(output end, first kept index, last kept index)`` of each kept sentence after the one of kept word ``k``."""
    sid = sent_of.get(kept[k].i)
    out: list[tuple[float, int, int]] = []
    j = k + 1
    while j < len(kept) and sid is not None and sent_of.get(kept[j].i) == sid:
        j += 1
    while j < len(kept):
        cur, a = sent_of.get(kept[j].i), j
        while j + 1 < len(kept) and cur is not None and sent_of.get(kept[j + 1].i) == cur:
            j += 1
        out.append((kept[j].out1, a, j))
        j += 1
    return out


def _guard(f0: int, joins: list[float], guard: float, fps: float) -> int:
    """The first frame at or after ``f0`` that is not within ``guard`` seconds of a join."""
    moved = True
    while moved:
        moved = False
        for j in joins:
            if abs(f0 / fps - j) < guard - 1e-9:
                f0 = max(f0, math.ceil((j + guard) * fps - 1e-9))
                moved = True
    return f0


def _record(subject: str, chosen: dict | None, reason: str, decision_id: str | None, cand: dict) -> dict:
    return {
        "subject": subject,
        "candidates": [{"insert": cand["insert"], "out0": cand["out0"], "out1": cand["out1"]}, {"insert": None}],
        "criteria": [
            "phrase spoken",
            "sentence length",
            "min_s / max_s / min_on_screen_s",
            "chapter and join edges",
            "spacing",
            "review vetoes",
        ],
        "scores": [1.0 if chosen else 0.0, 0.0 if chosen else 1.0],
        "chosen": chosen,
        "reason": reason,
        "rejected": [] if chosen else [{"insert": cand["insert"]}],
        "confidence": 1.0,
        "decision_id": decision_id,
    }


def plan(
    words: list[dict],
    sentences: list[dict],
    pieces: list[Piece],
    chapters: list[dict],
    runtime: float,
    fps: float,
    inserts: dict[str, dict],
    cfg: dict | None = None,
    vetoes: list[dict] | None = None,
    clip_frames: dict[str, int] | None = None,
    reads: dict[str, float] | None = None,
    xfade: float = 0.2,
    details: dict[str, float] | None = None,
    clip_ids: dict[str, str] | None = None,
    voice_lead: int = 0,
    xfade_out: float | None = None,
    split: bool = False,
    straight: Collection[str] = (),
    late: Callable[[float], float] = VL.written,
) -> Plan:
    """Place the B-roll spans of ``inserts`` (name -> settings) on the output of ``pieces`` (see the module rules).

    ``words``: words.json (take time, ``i``); ``sentences``: ``{id, w0, w1}`` word-index ranges; ``chapters``: the
    EDL's (output ``t``); ``vetoes``: edits.json ``broll`` entries ``{insert, t, hide}`` (or ``hold`` s / ``time`` take s); ``clip_frames``: each insert
    clip's length in output frames (``continue`` playback carries the position across spans); ``reads``: each insert's
    measured read time (``read_time``, from its picture); ``xfade`` / ``xfade_out``: the fade in and out a span without
    its own ``transition_s`` gets (``xfade_out`` defaults to ``xfade``) (fades never count as read time); ``details``: each insert's measured picture detail
    (``detail``), which lengthens its on-screen floor; ``clip_ids``: the clip file each insert shows (inserts of one
    file are one clip, shown once per video unless ``repeat``; by default each insert is its own clip); ``voice_lead``:
    ``cut.voice_lead_frames``, which then places a span's start instead of ``lead_s`` and ``join_guard_s``
    (``rushes.voice_lead``); ``split``: the lead comes from ``cut.split_edits``, so the way back leads as well and every
    lead has an id and a reason, ``straight`` the ids a person took back."""
    c = {**DEFAULTS, **{k: v for k, v in (cfg or {}).items() if v is not None}}
    guard, lead, merge_gap = float(c["join_guard_s"]), float(c["lead_s"]), float(c["merge_gap_s"])
    min_gap, per_min = float(c["min_gap_s"]), float(c["max_per_min"])
    on_screen = float(c["min_on_screen_s"])
    total = round(float(runtime) * fps)
    out = Plan()
    if total <= 0 or (not inserts and runtime < WINDOW_S):
        return out
    kept = kept_words(words, pieces)
    if not inserts:
        out.suggestions = gap_suggestions(kept, [], runtime, fps)
        return out
    toks = [w.tok for w in kept]
    sent_of = {}
    for s in sentences or []:
        for i in range(int(s["w0"]), int(s["w1"]) + 1):
            sent_of[i] = int(s["id"])
    joins = sorted({edge for a, b in zip(pieces, pieces[1:]) for edge in (a.out1, b.out0)})
    gaps = [(a.f1, b.f0) for a, b in zip(pieces, pieces[1:]) if b.f0 > a.f1]
    ch_starts = sorted(float(ch["t"]) for ch in chapters or [])

    def chapter_end(t: float) -> float:
        nxt = [x for x in ch_starts if x > t + 1e-9]
        return nxt[0] if nxt else float(runtime)

    # what a span's words may name (#694): the known places and everything an insert shows
    names = sorted({*PLACES, *(x for v in inserts.values() for x in insert_cfg(v)["shows"])})
    # 1-2: every match becomes a candidate span
    cands: list[dict] = []
    for name in sorted(inserts):
        ic = insert_cfg(inserts[name], (reads or {}).get(name))
        fade_s = fades_s(ic, xfade, xfade_out) + 2 / fps if ic["min_read_s"] > 0 else 0.0
        screen = on_screen_floor(on_screen, (details or {}).get(name))
        floor = max(ic["min_s"], screen)  # the stricter of the profile floor and the insert's own min_s
        floor_note = f"min_on_screen_s ({screen:g} s)" if screen > ic["min_s"] else f"min_s ({ic['min_s']:g} s)"
        for phrase in ic["phrases"]:
            pt = phrase_tokens(phrase)
            for k in range(len(kept) - len(pt) + 1 if pt else 0):
                if not matches(pt, toks[k : k + len(pt)]):
                    continue
                w = kept[k]
                c0 = clause_start(kept, k, sent_of)
                t0 = kept[c0].out0 - lead
                onset, before = kept[c0].out0 + late(kept[c0].src), kept[c0 - 1].out1 if c0 else None
                if before is not None and any(before <= a / fps + 1e-6 and b / fps <= onset + 1e-6 for a, b in gaps):
                    before = None  # an inserted intro lies between: nothing said before it finishes here
                told = VL.overlay_row(["broll", name, ms(w.src), "in"], INTO) if split else {}
                at = None if told.get("id") in straight else VL.switch(before, onset, voice_lead, fps)
                f0 = _guard(max(0, round(t0 * fps)), joins, guard, fps) if at is None else at
                end = _sentence_end(kept, k + len(pt) - 1, sent_of)
                own_end = end  # a later match merged into an earlier span extends it to this sentence's end only
                start = f0 / fps
                length = "to the end of its sentence"
                read = float(ic["min_read_s"])
                need = read + fade_s if read > 0 else 0.0  # on screen: the read time fully visible, plus its fades
                mx = max(ic["max_s"], need, floor)  # the fades never come out of the read time; nor below the floor
                nfr = int((clip_frames or {}).get(name) or 0)
                useful = (nfr / fps / (MIN_SPEED if ic["overrun"] == "slow" else 1.0)) if nfr else ic["max_s"]
                # the words must not name something else (#694): its own sentence refuses it, a later one stops it
                last = k + len(pt) - 1
                while (
                    last + 1 < len(kept)
                    and sent_of.get(kept[last].i) is not None
                    and sent_of.get(kept[last + 1].i) == sent_of.get(kept[last].i)
                ):
                    last += 1
                against = contradiction(toks, c0, last, names, ic["shows"])
                stop, stop_note = math.inf, ""
                for _e, a, b in _sentences_after(kept, k + len(pt) - 1, sent_of):
                    if kept[a].out0 > start + mx + 1e-9:
                        break
                    if said := contradiction(toks, a, b, names, ic["shows"]):
                        stop = kept[a].out0
                        stop_note = f"the words move on at {stop:.2f} s to {', '.join(said)}, which it does not show"
                        break
                if read > 0:
                    limit = min(start + mx, chapter_end(start), float(runtime), stop)  # output time
                    more = _sentences_after(kept, k + len(pt) - 1, sent_of)
                    n_on = 0
                    while end - start < need - 1e-9 and n_on < len(more) and more[n_on][0] <= limit + 1e-9:
                        end = more[n_on][0]
                        n_on += 1
                    if n_on:
                        length = f"on through {n_on} more sentence(s) to stay up min_read_s ({read:g} s)"
                    n_topic = 0
                    for e, a, b in more[n_on:]:
                        said = any(
                            matches(q, toks[i : i + len(q)]) for q in map(phrase_tokens, ic["phrases"]) for i in range(a, b + 1)
                        )
                        if not said or e > min(limit, start + max(need, useful)) + 1e-9:
                            break
                        end, n_topic = e, n_topic + 1
                    if n_topic:
                        length += f"; on through {n_topic} more sentence(s) that speak of it again"
                    if end - start < need - 1e-9 and end < limit - 1e-9:
                        end = start + need  # no sentence end in reach: pad to min_read_s
                        length += f"; padded to min_read_s ({read:g} s)"
                limit = min(start + mx, chapter_end(start), float(runtime), stop)
                if end < start + floor - 1e-9:  # end on the next phrase boundary past the floor, never mid-phrase
                    snap = _boundary_after(kept, k + len(pt) - 1, start + floor, sent_of)
                    if snap is not None and snap <= limit + 1e-9:
                        end = snap
                        length += f"; on to a phrase boundary to stay up {floor_note}"
                    else:
                        end = start + floor
                        length += f"; padded to {floor_note}"
                if end >= stop - 1e-9:
                    length += f"; ends where {stop_note}"
                end = min(end, limit)
                f1 = min(total, round(end * fps))
                f1 = min([f1, *(a for a, _b in gaps if f0 < a < f1)])
                cand = {"insert": name, "phrase": phrase, "src": round(w.src, 6), "word_out": round(w.out0, 6)}
                cand |= {
                    "f0": f0,
                    "f1": f1,
                    "out0": round(f0 / fps, 6),
                    "out1": round(f1 / fps, 6),
                    "max_f": round(max(min(mx, max(need, useful)) if read > 0 else ic["max_s"], floor) * fps),
                    "own_f": min(f1, round(own_end * fps)) if read > 0 else f1,
                }
                cand |= {"layout": ic["layout"], "playback": ic["playback"], "overrun": ic["overrun"], "kind": ic["kind"]}
                cand |= {"transition_s": ic["transition_s"], "ease": ic["ease"], "length": length}
                if ic["read_measured_s"] > 0 and ic["read_declared"]:
                    cand["length"] += (
                        f"; its picture measures a read time of {ic['read_measured_s']:g} s,"
                        f" the profile's min_read_s {ic['min_read_s']:g} s wins"
                    )
                cand |= {"min_on_screen_s": round(floor, 3), "floor_f": round(floor * fps)}
                if floor > max(ic["max_s"], need) + 1e-9:
                    cand["length"] += f"; max_s {ic['max_s_set']:g} s raised to {floor_note}"
                if read > 0:
                    cand |= {"read_s": round(read, 3), "need_f": round(need * fps)}
                    if ic["read_measured_s"] > 0 and not ic["read_declared"]:
                        cand["length"] += f"; a data visual by its picture: read time {ic['read_measured_s']:g} s"
                    if ic["max_s"] > ic["max_s_set"] + 1e-9:
                        cand["length"] += f"; max_s {ic['max_s_set']:g} s raised to its read time"
                if at is not None:
                    cand["voice"] = VL.record(at, voice_lead, onset, before) | told
                cand["key"] = [name, ms(w.src)]
                cand["id"] = decision_key("broll", cand["key"])
                if against:
                    shown = ", ".join(ic["shows"])
                    why = f"contradicts the words: they name {', '.join(against)}, the clip shows {shown}"
                    out.dropped.append(cand | {"reason": why})
                    continue
                stopped = end >= stop - 1e-9  # the words moving on set its end
                if split:
                    cand["stopped"] = stopped
                if f1 - f0 < round(floor * fps):
                    why = "the chapter, a section break or the video ends" if f0 < total else "no clean start before the end"
                    out.dropped.append(
                        cand | {"reason": f"cannot stay up {floor_note} inside its phrase: {stop_note if stopped else why}"}
                    )
                    continue
                if f1 - f0 < round(need * fps):
                    why = stop_note if stopped else "the chapter or video ends"
                    out.dropped.append(
                        cand | {"reason": f"shorter than min_read_s ({read:g} s) fully visible, too quick to read: {why}"}
                    )
                    continue
                cand["reason"] = f"{phrase!r} spoken at {w.out0:.2f} s; runs {cand['length']}"
                cands.append(cand)
    cands.sort(key=lambda x: (x["f0"], x["insert"], x["src"]))
    # dedupe: one candidate per (insert, anchor word); two phrases on the same words keep the first
    seen: set[tuple] = set()
    uniq = []
    for x in cands:
        if (x["insert"], x["src"]) in seen:
            continue
        seen.add((x["insert"], x["src"]))
        uniq.append(x)
    # 2b: narration order. A data visual that cannot be read before the next B-roll's item is spoken is left out. A
    # span that cannot stay up its on-screen floor before the next one is a montage shot when the profile lets
    # pictures run back to back (``min_gap_s`` 0): it cuts straight to the next picture, so the speaker never flashes
    # between and the floor (which keeps a picture up before the speaker returns) does not apply; with spacing asked
    # for, it is left out (it would flash by). Latest first, so a later one that is itself left out frees the room;
    # the later one never moves earlier.
    kept_c: list[dict] = []
    for x in sorted(uniq, key=lambda x: (x["f0"], x["insert"]), reverse=True):
        room = max(int(x.get("need_f") or 0), int(x.get("floor_f") or 0))
        if room:
            nxt = [y for y in kept_c if y["insert"] != x["insert"] and x["f0"] < y["f0"] < x["f0"] + room]
            if nxt:
                y = min(nxt, key=lambda y: y["f0"])
                if x.get("need_f") and x["need_f"] >= room:
                    why = f"too quick to read: needs {x['read_s']:g} s fully visible"
                elif min_gap <= 0:
                    x["f1"] = min(x["f1"], y["f0"])  # a montage shot: up until the next picture, never left out
                    x["out1"] = round(x["f1"] / fps, 6)
                    x["own_f"] = min(x["own_f"], x["f1"])
                    x["max_f"] = min(x["max_f"], x["f1"] - x["f0"])
                    x |= {"montage": True, "min_on_screen_s": 0.0, "floor_f": 0}
                    x["reason"] += f"; a montage shot: cuts straight to {y['insert']!r} at {y['word_out']:.2f} s (no floor)"
                    kept_c.append(x)
                    continue
                else:
                    why = f"would flash by: needs {x['min_on_screen_s']:g} s on screen"
                out.dropped.append(x | {"reason": f"{why}, but {y['insert']!r} is spoken at {y['word_out']:.2f} s"})
                continue
        kept_c.append(x)
    uniq = sorted(kept_c, key=lambda x: (x["f0"], x["insert"], x["src"]))
    # 3: merge one insert's nearby spans
    merged: list[dict] = []
    for x in uniq:
        last = next((m for m in reversed(merged) if m["insert"] == x["insert"]), None)
        across_gap = last is not None and any(last["f1"] <= a and b <= x["f0"] for a, b in gaps)
        if last is not None and not across_gap and x["f0"] <= last["f1"] + round(merge_gap * fps):
            last["f1"] = min(max(last["f1"], x["own_f"]), last["f0"] + last["max_f"])
            last["out1"] = round(last["f1"] / fps, 6)
            last.setdefault("merged", []).append(x["id"])
            last["reason"] += f"; merged with {x['phrase']!r} at {x['word_out']:.2f} s"
            continue
        merged.append(x)
    merged.sort(key=lambda x: (x["f0"], x["insert"]))
    # 4: spacing and the per-minute cap, in time order; a clip shows once per video unless its insert repeats (#694)
    taken: list[dict] = []
    shown: dict[str, dict] = {}
    for x in merged:
        prev = taken[-1] if taken else None
        if prev is not None and x["f0"] < prev["f1"]:
            out.dropped.append(x | {"reason": f"overlaps {prev['id']}"})
            continue
        if prev is not None and (x["f0"] - prev["f1"]) / fps < min_gap - 1e-9:
            out.dropped.append(x | {"reason": f"within broll.min_gap_s ({min_gap:g} s) of {prev['id']}"})
            continue
        if per_min > 0 and sum(x["f0"] - t["f0"] < WINDOW_S * fps for t in taken) + 1 > per_min:
            out.dropped.append(x | {"reason": f"over broll.max_per_min ({per_min:g} per minute)"})
            continue
        clip = str((clip_ids or {}).get(x["insert"]) or x["insert"])
        if clip in shown and not insert_cfg(inserts[x["insert"]])["repeat"]:
            first = shown[clip]
            out.dropped.append(
                x | {"reason": f"already shown at {first['out0']:.2f} s ({first['id']}): a clip shows once per video "
                     "(repeat = true allows more)"}
            )  # fmt: skip
            continue
        taken.append(x)
        shown.setdefault(clip, x)

    # 5: review vetoes and changes last, so every other span keeps its place and id
    def set_in_review(v: dict) -> bool:
        return not v.get("hide") and ("hold" in v or "time" in v)

    vs = [(str(v.get("insert")), float(v["t"])) for v in vetoes or [] if not set_in_review(v)]
    spans = []
    for x in taken:
        if any(n == x["insert"] and abs(t - x["src"]) < VETO_TOL for n, t in vs):
            out.dropped.append(x | {"reason": f"vetoed in review ({x['id']})"})
            continue
        spans.append(x)

    # 5a: a length (``hold``, s) or start (``time``, take s: it follows its words through any later recut) set in
    # review, inside the room between its neighbours and never under the span's on-screen floor (min_on_screen_s)
    def out_frame(t: float) -> int | None:
        p = next((p for p in pieces if p.src0 - 1e-6 <= t < p.src1), None)
        return None if p is None else p.f0 + round((t - p.src0) * fps)

    for k, x in enumerate(spans):
        v = next(
            (
                v
                for v in vetoes or []
                if set_in_review(v) and v.get("insert") == x["insert"] and abs(float(v["t"]) - x["src"]) < VETO_TOL
            ),
            None,
        )
        if v is None:
            continue
        lo = spans[k - 1]["f1"] if k else 0
        hi = spans[k + 1]["f0"] if k + 1 < len(spans) else total
        floor = max(1, int(x.get("need_f") or 0), int(x["floor_f"]) if x.get("floor_f") is not None else round(on_screen * fps))
        f0 = x["f0"]
        if "time" in v:
            at = out_frame(float(v["time"]))
            if at is None:
                out.warnings.append(
                    f"{x['id']}: the start set in review (take {float(v['time']):g} s) is no longer in the edit; "
                    "it keeps its own start"
                )
            else:
                f0 = at
        n = round(float(v["hold"]) * fps) if "hold" in v else x["f1"] - x["f0"]
        if n < floor:
            out.warnings.append(
                f"{x['id']}: the length set in review ({n / fps:g} s) is under its on-screen floor "
                f"({floor / fps:g} s, including reading time); it gets the floor"
            )
            n = floor
        if hi - lo < floor:
            out.warnings.append(f"{x['id']}: no room for its on-screen floor between its neighbours; the change is left out")
            continue
        if not lo <= f0 <= hi - floor:
            out.warnings.append(
                f"{x['id']}: the start set in review stops at {min(max(lo, f0), hi - floor) / fps:g} s, "
                f"{'the span before' if f0 < lo else 'its floor before the next span or the end'}"
            )
        f0 = min(max(lo, f0), hi - floor)
        f1 = min(hi, f0 + n)
        stop = " (stopped at the next span)" if f1 < f0 + n and hi < total else " (stopped at the end)" if f1 < f0 + n else ""
        x |= {"f0": f0, "f1": f1, "out0": round(f0 / fps, 6), "out1": round(f1 / fps, 6), "own_f": f1}
        x["max_f"] = max(int(x["max_f"]), f1 - f0)
        x["reason"] += f"; set in review: {(f1 - f0) / fps:g} s from {f0 / fps:g} s{stop}"
    if split and voice_lead > 0:
        _lead_back(
            spans,
            kept,
            gaps,
            voice_lead,
            fps,
            total,
            inserts,
            clip_frames or {},
            xfade if xfade_out is None else xfade_out,
            straight,
            late,
        )
    for x in spans:
        x.pop("stopped", None)
    # 5b: butt joins. A sliver of A-roll (under FLASH_S) between two spans flashes the speaker:
    # the earlier span runs on to the next one's first frame, unless an output gap (a section break) lies between.
    for a, b in zip(spans, spans[1:]):
        gap = b["f0"] - a["f1"]
        if 0 < gap < round(FLASH_S * fps) and not any(a["f1"] <= g0 and g1 <= b["f0"] for g0, g1 in gaps):
            a["f1"] = b["f0"]
            a["out1"] = round(a["f1"] / fps, 6)
            a["reason"] += f"; runs on {gap} frame(s) to butt-join {b['id']} (no flash of the speaker between)"
    for a, b in zip(spans, spans[1:]):
        if a["f1"] == b["f0"]:
            a["join_out"] = b["id"]  # a cut between two B-roll shots: no fade to the A-roll on either side
            b["join_in"] = a["id"]
    # the clip window: a time hint, a spoken year, the end of a cumulative animation, else the playback position
    pos: dict[str, int] = {}
    marks = CT.times(
        [(w.raw or w.tok, w.out0) for w in kept],
        [k for k, w in enumerate(kept[:-1]) if sent_of.get(w.i) != sent_of.get(kept[k + 1].i)] if sent_of else None,
    )
    for x in spans:
        if x.get("voice") and x["voice"]["f"] != x["f0"]:
            del x["voice"]  # its start was set in review
        ic = insert_cfg(inserts[x["insert"]])
        n = int((clip_frames or {}).get(x["insert"]) or 0)
        need = x["f1"] - x["f0"]
        p = pos.get(x["insert"], 0) if x["playback"] == "continue" else 0
        if n and p >= n:
            p = 0
        stop = n  # the window's end (exclusive clip frame): past it the clip holds, slows or loops
        win = {"mode": "start", "reason": "from the clip's start" if p == 0 else f"continues at clip frame {p}"}
        named = CT.counted(CT.heard(marks, x["out0"], x["out1"])) if n and ic["window"] != "start" else []
        run = CT.running(ic.get("years"), "")
        if ic["at_s"] is not None:
            p = max(0, min(round(float(ic["at_s"]) * fps), max(0, n - 1))) if n else round(float(ic["at_s"]) * fps)
            win = {"mode": "at_s", "reason": f"the insert's time hint at_s = {float(ic['at_s']):g} s"}
        elif run and (years := CT.meant(run, named)):
            y0, y1 = (int(v) for v in ic["years"][:2])
            first, ylast = years
            stop = max(1, round(CT.share_at(run, ylast) * n))
            said = " to ".join(repr(w) for w in _said_then(kept, marks, x))
            several = len({tuple(v) for v in named}) > 1  # "from 1990 to 2000": it starts no earlier than the first
            p = max(round(CT.share_at(run, first) * n), stop - need) if several else max(0, stop - need)
            p = min(p, stop - 1)
            now = all(v[1] == CT.NOW for v in named)
            win = {"mode": "end" if now else "year", "reason": f"{said} spoken: the window ends at {ylast:g} of {y0}-{y1}"}
            if several:
                win["reason"] = f"{said} spoken: the window runs {first:g}-{ylast:g} of {y0}-{y1}"
        elif n and (ic["window"] == "end" or (ic["window"] == "auto" and ic["cumulative"])):
            p = max(0, n - need)
            why = "window = end" if ic["window"] == "end" else "a cumulative animation"
            win = {"mode": "end", "reason": f"{why}: shows the clip's end, where the data is latest"}
        x["clip_f0"] = p
        if n:
            x["clip_f1"] = stop
        if n and x["overrun"] == "slow" and stop - p < need:
            x["speed"] = round(max(MIN_SPEED, (stop - p) / need), 6)
            win["reason"] += f"; slowed to {x['speed']:.2f}x to fill the span"
        if n and stop - p < need and x["overrun"] != "loop":
            win["reason"] += f"; holds clip frame {stop - 1} past the window"
        win |= {"clip_f0": p, "speed": x.get("speed", 1.0)} | ({"clip_f1": stop} if n else {})
        x["window"] = win
        x["reason"] += f"; window: {win['reason']}"
        pos[x["insert"]] = p + need
        for k in ("max_f", "own_f", "need_f", "floor_f"):
            x.pop(k, None)
    for x in out.dropped:
        for k in ("max_f", "own_f", "need_f", "floor_f"):
            x.pop(k, None)
    out.spans = spans
    out.suggestions = gap_suggestions(kept, spans, runtime, fps)
    for x in spans:
        out.considered.append(
            _record(f"B-roll {x['insert']} at {x['out0']:.2f} s", {"insert": x["insert"]}, x["reason"], x["id"], x)
        )
    for x in out.dropped:
        out.considered.append(_record(f"B-roll {x['insert']} at {x['out0']:.2f} s", None, "no B-roll: " + x["reason"], None, x))
    return out


def _said_then(kept: list[Kept], marks: list[list[float]], span: dict) -> list[str]:
    """The words that name a time for this span (``clip_time.heard``), for its reason."""
    named = CT.counted(CT.heard(marks, span["out0"], span["out1"]))
    at = [
        m[0] for m in marks if (m[3], m[4]) in named and abs(m[0] - span["out0"]) <= CT.SENTENCE_S + span["out1"] - span["out0"]
    ]
    return list(dict.fromkeys(w.tok for w in kept if w.out0 in at))


def opaque_frames(span: dict, fps: float) -> tuple[int, int] | None:
    """Output frames ``[a, b)`` where the span's picture is fully opaque as rendered: from two frames after the first
    frame at or after ``out0 + fade``, through the last frame at or before ``out1 - fade``. None when the fades meet. One rule for moves, bokeh and captions (a symmetric frame rounding of the fade would call a still
    translucent frame opaque at a fractional rate such as 29.97)."""
    f0, f1 = int(span["f0"]), int(span["f1"])
    fade = float(span.get("fade") or 0.0)
    if fade <= 0:
        return (f0, f1) if f1 > f0 else None
    out0 = float(span.get("out0", f0 / fps))
    out1 = float(span.get("out1", f1 / fps))
    # ffmpeg's fade evaluates its ramp on coarse timestamps: the rendered alpha lags the ideal curve by up to two
    # frames at a fade-in's end (measured: 243/255 two frames past it at 59.94, 246/255 one frame past it at 29.97),
    # and a fade-out never starts early. So the entry keeps two frames of margin; the exit is exact.
    # (``tests/test_broll.py`` measures the rendered alpha at 23.976, 29.97 and 59.94 fps.)
    a = max(f0, math.ceil((out0 + fade) * fps - 1e-4) + 2)
    b = min(f1, math.floor((out1 - fade) * fps + 1e-4) + 1)
    return (a, b) if b > a else None


INTO = "the voice names it before its picture comes"
BACK = "the speaker is heard again before his picture comes back"
BACK_PAUSE_S = 0.2  # the way back lies in a pause at least this long, never inside running speech
BACK_MOST_S = 1.6  # a picture stays at most this much longer: the longest pause an edit keeps, the lead and a fade


def _lead_back(  # noqa: PLR0913
    spans: list[dict], kept: list[Kept], gaps: list[tuple[int, int]], lead: int, fps: float, total: int, inserts: dict[str, dict],
    clip_frames: dict[str, int], fade_s: float, straight: Collection[str], late: Callable[[float], float] = VL.written,
) -> None:  # fmt: skip
    """``cut.split_edits`` on the way back: a picture that ends in a pause stays until the next words have led it by
    ``lead`` frames (its fade out starts there). Not where the words moved on to something else, where its clip or the video
    ends, or where another picture comes."""
    for k, x in enumerate(spans):
        told = VL.overlay_row(["broll", x["insert"], ms(x["src"]), "out"], BACK)
        i = next((i for i, w in enumerate(kept) if w.out0 * fps >= x["f1"] - 1), None)
        if x.get("stopped") or "set in review" in x["reason"] or told["id"] in straight or not i:
            continue
        onset, before = kept[i].out0 + late(kept[i].src), kept[i - 1].out1
        if onset - before < BACK_PAUSE_S:
            continue
        own = insert_cfg(inserts[x["insert"]])["transition_s"]
        fade = round((fade_s if own is None or own < 0 else float(own)) * fps)
        at = VL.switch(before, onset, lead, fps)
        f1 = (at or 0) + fade
        n, nxt = int(clip_frames.get(x["insert"]) or 0), spans[k + 1]["f0"] if k + 1 < len(spans) else total
        if at is None or not x["f1"] < f1 <= x["f1"] + round(BACK_MOST_S * fps) or f1 > nxt - round(FLASH_S * fps):
            continue
        if any(x["f1"] <= a < f1 for a, _b in gaps) or (n and x["playback"] != "continue" and f1 - x["f0"] > n):
            continue
        x["f1"], x["out1"] = f1, round(f1 / fps, 6)
        x["max_f"] = max(int(x["max_f"]), f1 - x["f0"])
        x["voice_out"] = VL.record(at, lead, onset, before) | told
        x["reason"] += f"; stays {lead} frames into the next words"


def flashes(spans: list[dict], fps: float, gaps: list[tuple[int, int]] | None = None) -> list[dict]:
    """A-roll runs shorter than ``FLASH_S`` between two B-roll spans (``{after, before, frames}``), and butt joins
    that still fade to the A-roll (``frames`` 0): either shows the speaker for a moment between two shots."""
    out = []
    ss = sorted(spans, key=lambda x: int(x["f0"]))
    for a, b in zip(ss, ss[1:]):
        gap = int(b["f0"]) - int(a["f1"])
        if any(int(a["f1"]) <= g0 and g1 <= int(b["f0"]) for g0, g1 in gaps or []):
            continue
        if 0 < gap < round(FLASH_S * fps):
            out.append({"after": a.get("id"), "before": b.get("id"), "frames": gap})
        elif gap == 0 and (float(a.get("fade_out", a.get("fade") or 0)) > 0 or float(b.get("fade_in", b.get("fade") or 0)) > 0):
            out.append({"after": a.get("id"), "before": b.get("id"), "frames": 0})
    return out


def covered(spans: list[dict], f0: int, f1: int) -> dict | None:
    """The span covering output frames ``[f0, f1)`` entirely, if any."""
    return next((s for s in spans if int(s["f0"]) <= f0 and f1 <= int(s["f1"])), None)


def touching(spans: list[dict], f0: int, f1: int) -> dict | None:
    """A span that shares any frame with ``[f0, f1)``, if any."""
    return next((s for s in spans if int(s["f0"]) < f1 and f0 < int(s["f1"])), None)


# ------------------------------------------------------------------------------------------------ an insert's picture
# The stage measures each span's window of its clip on small gray frames (8-bit, about 320 px wide) and plans the fit
# and a slow push-in from these; qa measures the same on the master. Pure: numpy arrays in, numbers out.

BAR_LUMA = 24.0  # a column or row whose brightest pixels stay under this over the window is a black bar
BAR_MIN = 0.03  # a dark edge narrower than this share of the frame is not a pillarbox or letterbox
BAR_SYM = 0.015  # the two bars of a pillarbox (letterbox) differ by at most this share: a fit centres the picture
BAR_ACROSS = 0.06  # and the picture reaches within this share of the other two edges
BAR_EDGE_DEPTH = 0.01  # straight_bars: how far inside a bar's edge, as a share of the frame, the picture is checked
BAR_EDGE_LIT = 0.4  # and the share of that line which is picture; a circle filling the frame lights 0.2 of it there
COVER_MAX_CROP = 0.12  # fit = auto: content that fills the frame losing at most this share is cropped to fill
STATIC_MOTION = 10.0  # broll.static_motion default: mean luma change over 1 s under this is a still picture
PUSH_IN = 1.06  # broll.push_in default: a still insert's slow push-in ends at this scale
PUSH_RATE = 0.02  # the push-in never runs faster than this much scale per second (a short insert pushes less)
MAX_STATIC_S = 3.0  # broll.max_static_s default: qa fails a still B-roll picture (no push) on screen longer than this
FITS = ("auto", "cover", "blur", "contain")


def bar_shares(frames) -> dict[str, float]:  # noqa: ANN001 - (n, h, w) uint8 / float array
    """Share of the frame each black bar takes (``left``, ``right``, ``top``, ``bottom``; 0 = none): the run of
    columns / rows from that edge whose brightest pixels (99.5th percentile) stay under ``BAR_LUMA`` in the typical
    (median) frame, so a crossfade's few frames do not hide a bar; only a pillarbox or letterbox pair counts
    (``boxed``)."""
    import numpy as np  # noqa: PLC0415

    f = np.asarray(frames, dtype=np.float32)
    if f.ndim != 3 or not f.size:
        return {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0}
    _, h, w = f.shape
    cols = np.median(np.percentile(f, 99.5, axis=1), axis=0) >= BAR_LUMA  # per frame, then the typical frame
    rows = np.median(np.percentile(f, 99.5, axis=2), axis=0) >= BAR_LUMA

    def run(lit, n: int) -> float:
        k = int(np.argmax(lit)) if lit.any() else n
        return round(k / n, 4) if k / n >= BAR_MIN else 0.0

    if not cols.any():  # an all-black window: nothing to fit, no bars to report
        return {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0}
    return boxed({"left": run(cols, w), "right": run(cols[::-1], w), "top": run(rows, h), "bottom": run(rows[::-1], h)})


def boxed(edges: dict[str, float]) -> dict[str, float]:
    """The dark edges that are a pillarbox or letterbox: a matched pair (both at least ``BAR_MIN``, within ``BAR_SYM``
    of each other, as a fit pads) while the other axis' picture all but reaches the frame (under ``BAR_ACROSS``). A
    chart or globe on its own black background, with margins all round or off-centre, has none."""
    out = {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0}
    for a, b, c, d in (("left", "right", "top", "bottom"), ("top", "bottom", "left", "right")):
        pair = edges[a] >= BAR_MIN and edges[b] >= BAR_MIN and abs(edges[a] - edges[b]) <= BAR_SYM
        if pair and max(edges[c], edges[d]) < BAR_ACROSS:
            out[a], out[b] = edges[a], edges[b]
    return out


def straight_bars(frames, bars: dict[str, float]) -> dict[str, float]:  # noqa: ANN001 - (n, h, w)
    """``bars`` without a pair whose inner edge is not a straight line across the picture.

    For frames whose own dark margins were cut away on one axis: a globe on black then reaches both cut edges and its
    margins on the other axis look like a letterbox (#147). A real bar ends in a full row or column of picture; a round
    subject starts as a short arc. The row (column) `BAR_EDGE_DEPTH` inside each bar must be lit across at least
    `BAR_EDGE_LIT` of its length in the typical frame, on at least one of the two sides (one side may be a dark sky)."""
    import numpy as np  # noqa: PLC0415

    f = np.asarray(frames, dtype=np.float32)
    out = dict(bars)
    for a, b, lines in (("top", "bottom", f), ("left", "right", f.swapaxes(-1, -2) if f.ndim == 3 else f)):
        if not (out[a] and out[b]):
            continue
        n = lines.shape[1]
        depth = max(1, round(BAR_EDGE_DEPTH * n))
        first, last = round(out[a] * n) + depth, n - 1 - round(out[b] * n) - depth
        if first >= last:
            continue
        lit = [float(np.median((lines[:, i] >= BAR_LUMA).mean(axis=-1))) for i in (first, last)]
        if max(lit) < BAR_EDGE_LIT:
            out[a] = out[b] = 0.0
    return out


def content_box(bars: dict[str, float]) -> tuple[float, float, float, float]:
    """``(x, y, w, h)``, normalised: the picture inside the bars."""
    x, y = float(bars["left"]), float(bars["top"])
    return x, y, max(0.05, 1.0 - x - float(bars["right"])), max(0.05, 1.0 - y - float(bars["bottom"]))


def motion(frames, fps: float) -> float:  # noqa: ANN001
    """Median mean-absolute luma change between frames one second apart (or first to last when shorter)."""
    import numpy as np  # noqa: PLC0415

    f = np.asarray(frames, dtype=np.float32)
    if len(f) < 2:
        return 0.0
    lag = max(1, min(len(f) - 1, round(fps)))
    return round(float(np.median([np.abs(f[i + lag] - f[i]).mean() for i in range(len(f) - lag)])), 3)


def side_fill(samples, axis: str, *, cropped: bool = False) -> dict:  # noqa: ANN001
    """Compare both exposed edges in every sampled YUV frame (n, 3, h, w). Allow a small
    amount of compression noise and isolated detail such as a globe touching the edge."""
    import numpy as np  # noqa: PLC0415

    blur = {"mode": "blur", "axis": axis}
    if not len(samples):
        return blur | {"reason": "no border samples"}
    if axis == "y":
        samples = samples.swapaxes(-1, -2)
    edges = samples[..., [0, -1]].astype(float)
    colours = np.median(edges, axis=2)
    # A tight bar crop may intersect the rim of a round subject near the
    # midpoint. Require the rest of that border to agree on both sides.
    if cropped:
        h = edges.shape[2]
        edges = np.concatenate((edges[:, :, : h // 3], edges[:, :, 2 * h // 3 :]), axis=2)
    if np.percentile(abs(edges - colours[:, :, None, :]), 90, axis=2).max() > 8:
        return blur | {"reason": "textured border"}
    if abs(colours[..., 0] - colours[..., 1]).max() > 6:
        return blur | {"reason": "opposite borders differ"}
    if np.ptp(colours, axis=0).max() > 6:
        return blur | {"reason": "border changes over time"}
    yuv = np.median(colours, axis=(0, 2)).round().astype(int).tolist()
    return {"mode": "solid", "axis": axis, "yuv": yuv, "reason": "matching steady plain borders"}


def picture_plan(bars: dict[str, float], mot: float, dur_s: float, src: tuple[int, int], out: tuple[int, int], cfg: dict) -> dict:
    """How one span's clip is fitted and moved. ``cfg``: ``fit`` (auto | cover | blur | contain), ``push_in`` (the end
    scale of a still picture's push-in; 1 = none), ``static_motion``.

    * ``fit``: ``contain`` keeps the profile's ``picture.fit`` and any bars. Otherwise a clip with bars is cropped to
      its picture first; ``auto`` then fills the frame (``cover``) when that loses at most ``COVER_MAX_CROP`` of it,
      else puts it over a blurred fill of itself (``blur``); ``cover`` / ``blur`` force one.
    * ``push``: a still picture (``motion`` under ``static_motion``) eases in from 1.0 to ``push_in``, never faster
      than ``PUSH_RATE`` per second, so a still never sits on screen without moving."""
    fit = str(cfg.get("fit") or "auto")
    has_bars = any(v > 0 for v in bars.values())
    box = content_box(bars)
    if fit == "contain" or not has_bars:
        how, box_out = None, None
    else:
        ca = (box[2] * src[0]) / max(1e-6, box[3] * src[1])
        ta = out[0] / max(1, out[1])
        loss = 1.0 - min(ca / ta, ta / ca)
        how = fit if fit in ("cover", "blur") else ("cover" if loss <= COVER_MAX_CROP else "blur")
        box_out = [round(v, 4) for v in box]
    still = mot < float(cfg.get("static_motion", STATIC_MOTION))
    target = float(cfg.get("push_in", PUSH_IN))
    push = None
    if still and target > 1.0 and dur_s > 0:
        push = [1.0, round(min(target, 1.0 + PUSH_RATE * dur_s), 4)]
        if push[1] <= 1.001:
            push = None
    return {"bars": bars, "motion": mot, "still": still, "fit": how, "box": box_out, "push": push}


def still_spans(shown: list[dict], max_static_s: float) -> list[dict]:
    """qa: the spans (``{"id", "seconds", "still", "push", "focus"}``) that show a still picture without a push-in
    (or a focus push) for longer than ``max_static_s``."""
    return [s for s in shown if s["seconds"] > max_static_s and s["still"] and not s.get("push") and not s.get("focus")]
