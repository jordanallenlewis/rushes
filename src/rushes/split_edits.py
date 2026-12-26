"""J-cuts and L-cuts (``cut.split_edits``, #159): at a join the sound may lead or trail the picture by a few frames.

J: the sound of the next piece starts while the picture of the last one still shows. L: the next picture comes first and the
sound of the last piece runs on under it. ``plan`` looks at every join of the edit by itself, picks J, L or a straight cut
and says why. Only the picture's cut moves. What is heard stays exactly as it was: every word, every pause, the
length and the captions. ``split`` on the piece after the join keeps the two apart (``rushes.timeline``).

Where: from the speaker to another picture and back (a screen recording, a cutaway in the recording), and where a new
thought starts. Never inside a sentence or where the recording runs straight on.

The offset lies in the pause at the join, between the end of the last word and the start of the next one, so no word is heard
under the wrong picture. The picture that stays may show a face only with its mouth closed all that time (``mouth``); where
nobody can look, the cut stays straight. It never shows the other side of a scene cut, damage, or anything private.

B-roll and the presenter's full-frame appearances are laid over the edit later: ``voice_lead.overlay_lead`` gives their steps how many
frames the voice leads there (``rushes.voice_lead``).

Invariants:
- A J or L offset covers no word, and two voices never overlap. Test: tests/test_split_edits.py::test_no_offset_covers_a_word_or_overlaps_two_voices
- Between two views of a speaker the cut is straight unless the mouth that stays is closed. Test: tests/test_split_edits.py::test_the_mouth_in_the_picture_that_stays_has_to_be_closed
- What is heard does not change. Test: tests/test_split_edits.py::test_what_is_heard_and_the_length_do_not_change
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field

import numpy as np

from . import edges
from .cold_open import points_back
from .decision_id import decision_key, ms
from .timeline import sound_shift
from .trims import norm
from .voice_lead import SAME_S, frames
from .word_over_scene import said, word_starts

LEAST_S, LEAST_FRAMES = 0.1, 3  # a smaller offset is not seen as one: straight
CLEAR_S = 0.03  # the offset keeps this far from the words on both sides
KEEP_S = 0.6  # every piece shows its own picture for at least this long
MOUTH_CLOSED = 0.06  # jaw opening (0..1) of a mouth at rest; speech opens it to 0.1 and more
NEAR_S = 0.5  # a side of a join shows a face when most of its samples this close to it do
GOES_ON = frozenset({"and", "but", "so", "because", "or", "then", "which", "also", "plus"})


@dataclass
class Sight:
    """What is known about the picture. ``faces``: per camera whose picture may show, its face samples (``t`` in take
    seconds, ``box``), None where nobody looked. ``mouth(t0, t1)``: the widest the mouth opens there, None when unknown."""

    faces: list[list[dict] | None] = field(default_factory=list)
    mouth: Callable[[float, float], float | None] = lambda a, b: None  # noqa: E731

    def __post_init__(self) -> None:
        self.faces = [None if track is None else sorted(track, key=lambda s: float(s["t"])) for track in self.faces]
        self._at = [[float(s["t"]) for s in track or []] for track in self.faces]

    def face(self, t0: float, t1: float) -> bool:
        """Whether a face may show there. A camera nobody looked at may show one."""
        for track, at in zip(self.faces or [None], self._at or [[]]):
            if track is None:
                return True
            near = track[bisect_left(at, t0 - 1e-6) : bisect_right(at, t1 + 1e-6)]
            if not near and track:
                k, middle = bisect_left(at, (t0 + t1) / 2), (t0 + t1) / 2
                near = [min(track[max(0, k - 1) : k + 1], key=lambda s: abs(float(s["t"]) - middle))]
            if 2 * sum(bool(s.get("box")) for s in near) >= max(1, len(near)):
                return True
        return False


def new_thought(last: dict, first: dict, first_sentence: list[str], *, ends: bool, chapter: bool) -> str | None:
    """Why something new starts with ``first``, or None: a chapter does, or a sentence that ended is followed by one that
    does not lean on it."""
    if chapter:
        return "a new chapter starts"
    if not ends:
        return None
    toks = [t for t in map(norm, first_sentence) if t]
    if not toks or toks[0] in GOES_ON or points_back(toks[:12], " ".join(first_sentence)):
        return None
    return "a new thought starts"


def plan(
    pieces: list[dict],
    words: list[dict],
    playing: Callable[[dict], bool],
    sents: list[dict],
    env: np.ndarray,
    floor: float,
    fps: float,
    mode: str,
    sight: Sight,
    *,
    duration: float,
    scenes: Iterable[float] = (),
    blocked: Iterable[tuple[float, float]] = (),
    chapters: Collection[int] = (),
    straight: Collection[str] = (),
) -> list[dict]:
    """Split the joins of placed ``pieces`` (in place) and return a row per join: ``{piece, out, kind, frames, reason}``,
    ``kind`` J, L or straight, with ``id`` and ``key`` where one was or could be split. ``blocked``: stretches of the
    recording no picture may show; ``chapters``: the sentences a chapter starts with; ``straight``: ids taken back."""
    if mode not in SAME_S:
        return []
    cuts, blocked = sorted(float(s) for s in scenes), [(float(a), float(b)) for a, b in blocked]
    sent_of = {i: s for s in sents for i in range(int(s["w0"]), int(s["w1"]) + 1)}
    least, starts = max(LEAST_FRAMES, round(LEAST_S * fps)), word_starts(words)
    rows = []
    for k in range(1, len(pieces)):
        p, q = pieces[k - 1], pieces[k]
        row = {"piece": k, "out": round(float(q["out0"]), 3), "kind": "straight", "frames": 0}
        rows.append(row)
        last, first = said(words, starts, p, playing, last=True), said(words, starts, q, playing, last=False)
        why = _no_place(p, q, last, first, sent_of, fps)
        if why or last is None or first is None:
            row["reason"] = why or "there are no words on one side"
            continue
        key = [
            str(q.get("rush", "main")),
            ms(float(last["t1"])),
            ms(float(first["t0"])),
            *(["cold_open"] if q.get("cold_open") else []),
        ]
        row |= {"key": key, "id": decision_key("split", key)}
        if row["id"] in straight:
            row["reason"] = "you asked for a straight cut here"
            continue
        a, b = float(p["src1"]), float(q["src0"])
        here, there = sight.face(max(float(p["src0"]), a - NEAR_S), a), sight.face(b, min(float(q["src1"]), b + NEAR_S))
        s1, s2 = sent_of[last["i"]], sent_of[first["i"]]
        thought = new_thought(
            last, first, [str(w["w"]) for w in words[int(first["i"]) : int(s2["w1"]) + 1]],
            ends=s1["id"] != s2["id"] and bool(edges.SENTENCE_END.search(str(last["w"]))), chapter=s2["id"] in chapters,
        )  # fmt: skip
        if here != there:
            order, away = (("L", "J") if here else ("J", "L")), True
            what = "the picture goes from the speaker to something else" if here else "the picture comes back to the speaker"
        elif thought:
            order, away, what = ("J", "L"), False, thought
        else:
            row["reason"] = "the next words go on with the same thought"
            continue
        want, no = frames(mode, fps, away=away), []
        for kind in order:
            n, short = _room(kind, p, q, last, first, env, floor, fps, cuts, blocked, duration)
            n = min(n, want)
            if n < least:
                no.append(f"{kind}: {short}")
                continue
            stays = (a, a + n / fps) if kind == "J" else (b - n / fps, b)
            if (here if kind == "J" else there) or sight.face(*stays):
                wide = sight.mouth(*stays)
                if wide is None or wide > MOUTH_CLOSED:
                    seen = "nobody can tell whether the mouth is closed" if wide is None else "the mouth moves"
                    no.append(f"{kind}: {seen} in the picture that stays")
                    continue
            how = "the sound comes first" if kind == "J" else "the picture comes first and the sound runs on"
            row |= {"kind": kind, "frames": n, "reason": f"{what}: {how}, {n} frames in the pause"}
            _split(p, q, row, fps)
            break
        else:
            row["reason"] = f"{what}, but there is no clean place for an offset ({'; '.join(no)})"
    return rows


def _no_place(p: dict, q: dict, last: dict | None, first: dict | None, sent_of: dict[int, dict], fps: float) -> str | None:
    if p.get("loud") or q.get("loud"):
        return "a loud moment without words starts or ends here"
    if bool(p.get("cold_open")) != bool(q.get("cold_open")) or int(p["f1"]) != int(q["f0"]):
        return "another section of the video starts here"
    if q.get("split"):
        return "a word already sounds on over this cut"
    if 0 <= float(q["src0"]) - float(p["src1"]) <= 0.5 / fps:
        return "the recording runs straight on"
    if last is None or first is None or last["i"] not in sent_of or first["i"] not in sent_of:
        return "there are no words on one side"
    if sent_of[last["i"]]["id"] == sent_of[first["i"]]["id"]:
        return "it is inside a sentence"
    return None


def _room(
    kind: str, p: dict, q: dict, last: dict, first: dict, env: np.ndarray, floor: float, fps: float, cuts: list[float],
    blocked: list[tuple[float, float]], duration: float,
) -> tuple[int, str]:  # fmt: skip
    """How many frames the pause and the recording leave for this kind of offset, and what is in the way of more."""
    a, b = float(p["src1"]), float(q["src0"])
    if kind == "J":  # the picture of ``p`` goes on past its end, over the quiet before the next word
        onset = min(float(first["t0"]), edges.onset_back(env, float(first["t0"]), floor, lo=b))
        rest = (
            min(
                duration,
                *(c - edges.SCENE_END_GUARD for c in cuts if c > a - 1.5 / fps),
                *(x for x, y in blocked if y > a),
                math.inf,
            )
            - a
        )
        pause, own = onset - CLEAR_S - b, float(q["src1"]) - b - KEEP_S
    else:  # the picture of ``q`` comes earlier, over the quiet after the last word
        quiet = max(float(last["t1"]), edges.voice_end(env, float(last["t1"]), floor, hi=a))
        rest = b - max(0.0, *(c for c in cuts if c < b + 1e-6), *(y for x, y in blocked if x < b), 0.0)
        pause, own = a - quiet - CLEAR_S, a - float(p["src0"]) - KEEP_S
    n = max(0, math.floor(min(pause, rest, own) * fps + 1e-6))
    least = min(pause, rest, own)
    return n, (
        "the pause is too short" if pause == least else "the recording shows something else there" if rest == least
        else "the shot is too short"
    )  # fmt: skip


def _split(p: dict, q: dict, row: dict, fps: float) -> None:
    n = row["frames"] if row["kind"] == "J" else -row["frames"]
    by = sound_shift(n, fps)
    for piece, edge in ((p, "1"), (q, "0")):
        piece[f"src{edge}"] = round(float(piece[f"src{edge}"]) + by, 9)
        piece[f"out{edge}"] = round(float(piece[f"out{edge}"]) + by, 9)
        piece[f"f{edge}"] = int(piece[f"f{edge}"]) + n
    q["split"] = {
        "id": row["id"],
        "kind": row["kind"],
        "frames": row["frames"],
        "s": -by,
        "cause": "style",
        "reason": row["reason"],
    }
