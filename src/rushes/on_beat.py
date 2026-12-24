"""Cuts on the beat of the music (``cut.on_beat``, rushes#223): the shots of a highlights edit laid on a list of beats.

The highlights engine says which moments are good; this module says exactly how long each one plays. In the output the
length of a shot is a whole number of beats, but where it starts in the recording is free, so every shot keeps its
moment while each of its cuts lands on a beat:

- the first frame of the edit is a beat (the music is started there), and every later cut is the frame nearest to its
  beat, counted from the beat itself: the rounding of one cut never adds to the next;
- a shot lasts a whole number of beats between ``shot_min_s`` and ``shot_max_s`` (longer only when a moment asked for by
  name or a whole sentence needs it), stays inside its own scene and its share of the room beside its neighbours, touches
  no blocked stretch and splits no sentence;
- the peak of the moment, its best score step, is always in the picture;
- all lengths are chosen together (dynamic programming): near the lengths the engine asked for, cuts between different
  places on the first beat of a bar rather than inside one, the end on a beat, best a bar, within a bar of the target.

A shot with no room for a whole number of beats is left out unless it was asked for by name. Pure functions; the cut stage
reads the files (``rushes.stages.cut``), the beats come from ``rushes.audio.beats``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from .highlights import STEP
from .util import mmss

BAR = 4  # beats
OFF_BAR = 1.0  # cost of a cut to another place that is not on the bar
OFF_BAR_SAME = 0.3  # and of one inside the same scene
OFF_BAR_END = 2.0  # and of an ending
LENGTH = 0.12  # cost of a length one beat away from the one the engine chose, growing with the square
LEFT_OUT = 4.0  # cost of a shot that is not used
JUMP_S = 1.0  # s of the recording left out between two shots of one scene: less does not read as a cut
FAR = 50.0  # cost of an edit more than a bar from its target


@dataclass
class Fit:
    """``pieces``: ``{src0, src1}`` in source seconds, whole output frames; ``at``: the beat index of every boundary, the
    first (0) and the end included; ``frames``: the output frame of each; ``left_out``: shots that did not fit."""

    pieces: list[dict]
    at: list[int]
    frames: list[int]
    left_out: int
    scene_change: list[bool] = field(default_factory=list)  # per inner cut: another place


def beat_frames(times: Sequence[float], fps: float) -> list[int]:
    """The output frame each beat is cut on: the nearest one, from the beat's own time."""
    return [math.floor(float(t) * fps + 0.5) for t in times]


def whole_beats(period: float, shot_min_s: float, shot_max_s: float, fps: float) -> tuple[float, float] | None:
    """The shortest and the longest shot of whole beats within the profile's limits, or None when no number of beats
    fits between them."""
    tol = _tolerance(fps)
    lo, hi = math.ceil((shot_min_s - tol) / period), math.floor((max(shot_max_s, shot_min_s) + tol) / period)
    return (lo * period, hi * period) if 1 <= lo <= hi else None


def _tolerance(fps: float) -> float:
    """A length this near a limit is at it: half a frame, and the jitter of a measured beat."""
    return 0.5 / fps + 0.004


class _Shot:
    """One chosen moment: where it may lie, what it must show, and its best place for a length in frames."""

    def __init__(self, shot: dict, room: tuple[int, int], score: np.ndarray, fps: float, edges: np.ndarray):
        self.room, self.fps = room, fps
        self.src = (float(shot["src0"]), float(shot["src1"]))
        self.want = self.src[1] - self.src[0]
        self.named = bool(shot.get("must"))
        self.peak = _peak(shot, score)
        if self.named:
            self.must = (max(room[0], round(shot["must"][0] * fps)), min(room[1], round(shot["must"][1] * fps)))
        else:
            f = min(max(room[0], math.floor(self.peak * fps)), room[1] - 1)
            self.must = (f, f + 1)
        self.edges = edges  # per frame: a cut here would split a sentence
        self.total = np.concatenate([[0.0], np.cumsum(score)]) * STEP
        self.memo: dict[int, tuple[int, float] | None] = {}

    def _sum(self, t: np.ndarray) -> np.ndarray:
        """The score up to each time, in score-seconds."""
        return np.interp(t, np.arange(len(self.total)) * STEP, self.total)

    def place(self, length: int) -> tuple[int, float] | None:
        """``(first source frame, mean score)`` of the best place for ``length`` frames, or None."""
        if length not in self.memo:
            lo = max(self.room[0], self.must[1] - length)
            hi = min(self.room[1] - length, self.must[0])
            got = None
            if hi >= lo:
                a = np.arange(lo, hi + 1)
                ok = ~(self.edges[a] | self.edges[a + length])
                if ok.any():
                    a = a[ok]
                    mean = (self._sum((a + length) / self.fps) - self._sum(a / self.fps)) * self.fps / length
                    middle = (self.src[0] + self.src[1]) / 2 * self.fps - length / 2
                    k = int(np.argmax(mean - 0.01 * np.abs(a - middle) / self.fps))
                    got = (int(a[k]), float(mean[k]))
            self.memo[length] = got
        return self.memo[length]


def _peak(shot: dict, score: np.ndarray) -> float:
    """The middle of the best score step of a shot (source seconds)."""
    a, b = float(shot["src0"]), float(shot["src1"])
    k0 = int(a / STEP + 1e-9)
    k1 = min(len(score), max(k0 + 1, math.ceil(b / STEP - 1e-9)))
    k0 = min(k0, k1 - 1)
    return min(max((k0 + int(np.argmax(score[k0:k1])) + 0.5) * STEP, a), b)


def _divide(one: dict, two: dict, score: np.ndarray, same_scene: bool) -> tuple[float, float]:
    """``(where the first of two neighbours has to end, where the second may start)``: half way between them. In one
    scene ``JUMP_S`` of the recording is left out there, so the cut shows; it gives way to a moment asked for by name and
    never covers a peak."""
    a, b = float(one["src1"]), float(two["src0"])
    middle = (a + b) / 2
    if not same_scene:
        return middle, middle
    left = float(one["must"][1]) if one.get("must") else _peak(one, score) + STEP
    right = float(two["must"][0]) if two.get("must") else _peak(two, score) - STEP
    if right - left <= JUMP_S:
        return (left, right) if right > left else (middle, middle)
    start = min(max(middle - JUMP_S / 2, left), right - JUMP_S)
    return start, start + JUMP_S


def _rooms(
    shots: Sequence[dict],
    score: np.ndarray,
    spans: Sequence[tuple[float, float]],
    blocked: Sequence[tuple[float, float]],
    fps: float,
) -> tuple[list[tuple[int, int]], list[int]]:
    """``(source frames [a, b) each shot may use, the scene it is in)``: its scene (or scenes, for a sentence that ran on),
    up to the blocked stretches on either side and its share of the room beside its neighbours."""
    held = [
        [i for i, (x, y) in enumerate(spans) if min(float(s["src1"]), y) - max(float(s["src0"]), x) > 0.5 / fps] for s in shots
    ]
    split = [
        _divide(one, two, score, bool(h and g and h[-1] == g[0])) for one, two, h, g in zip(shots, shots[1:], held, held[1:])
    ]
    rooms, scene = [], []
    for k, (s, inside) in enumerate(zip(shots, held)):
        a, b = float(s["src0"]), float(s["src1"])
        lo, hi = (min(a, spans[inside[0]][0]), max(b, spans[inside[-1]][1])) if inside else (a, b)
        for x, y in blocked:
            if y <= a + 0.5 / fps:
                lo = max(lo, y)
            elif x >= b - 0.5 / fps:
                hi = min(hi, x)
        if k:
            lo = max(lo, split[k - 1][1])
        if k + 1 < len(shots):
            hi = min(hi, split[k][0])
        first, end = math.ceil(lo * fps - 1e-4), math.floor(hi * fps + 1e-4)
        rooms.append((max(0, first), max(0, first, end)))
        scene.append(inside[-1] if inside else -1)
    for k in range(1, len(rooms)):  # half way between two frames is one frame for both
        rooms[k] = (max(rooms[k][0], rooms[k - 1][1]), max(rooms[k][1], rooms[k - 1][1]))
    return rooms, scene


def fit(
    shots: Sequence[dict],
    score: np.ndarray,
    times: Sequence[float],
    down: Sequence[bool],
    *,
    fps: float,
    target_s: float,
    shot_min_s: float,
    shot_max_s: float,
    spans: Sequence[tuple[float, float]],
    sentences: Sequence[dict] = (),
    blocked: Sequence[tuple[float, float]] = (),
) -> Fit | None:
    """``shots`` (``{src0, src1}``, source order; ``must``: a ``(start, end)`` that has to be shown whole) on the beats at
    ``times`` (seconds of the edit, the first at 0; ``down``: which start a bar). ``fps``: the output's. ``spans``: the
    scenes (``highlights.scene_spans``). None when the shots cannot be laid on these beats at all."""
    if len(times) < 2 or not shots:
        return None
    frame = beat_frames(times, fps)
    period = float(np.median(np.diff(times)))
    bar = BAR * period
    score = np.asarray(score, float)
    rooms, scene = _rooms(shots, score, spans, blocked, fps)
    end = max(b for _, b in rooms) + 2
    edges = np.zeros(end + 1, dtype=bool)
    for s in sentences:
        a, b = math.floor(float(s["t0"]) * fps + 1.0), math.ceil(float(s["t1"]) * fps - 1.0)
        edges[max(0, a) : max(0, min(end, b)) + 1] = True
    able = [_Shot(s, r, score, fps, edges) for s, r in zip(shots, rooms)]
    tol = _tolerance(fps)
    last = next((j for j, t in enumerate(times) if t > target_s + 2 * bar), len(times))
    INF = math.inf
    best = [[INF] * last for _ in range(len(able) + 1)]
    back: list[list[tuple[int, int] | None]] = [[None] * last for _ in range(len(able) + 1)]
    best[0][0] = 0.0
    for k, shot in enumerate(able):
        most = max(shot_max_s, shot.want + (2 * period if shot.named or shot.want > shot_max_s + tol else 0.0))
        cut_cost = OFF_BAR if k + 1 < len(able) and scene[k + 1] != scene[k] else OFF_BAR_SAME
        usual = shot.place(max(1, round(min(shot.want, (shot.room[1] - shot.room[0]) / fps) * fps)))
        for j0 in range(last):
            cost = best[k][j0]
            if cost == INF:
                continue
            if not shot.named and cost + LEFT_OUT < best[k + 1][j0]:
                best[k + 1][j0], back[k + 1][j0] = cost + LEFT_OUT, (j0, -1)
            for j1 in range(j0 + 1, last):
                secs = float(times[j1] - times[j0])
                if secs < shot_min_s - tol:
                    continue
                if secs > most + tol:
                    break
                got = shot.place(frame[j1] - frame[j0])
                if got is None:
                    continue
                c = cost + LENGTH * ((secs - shot.want) / period) ** 2 + (0.0 if down[j1] else cut_cost)
                if usual is not None:
                    c += max(0.0, usual[1] - got[1])
                if c < best[k + 1][j1]:
                    best[k + 1][j1], back[k + 1][j1] = c, (j0, got[0])

    def ending(j: int) -> float:
        off = abs(float(times[j]) - target_s) / bar
        return (0.0 if down[j] else OFF_BAR_END) + (0.5 * off**2 if off <= 1.0 else FAR + 10 * off)

    ends = [(best[-1][j] + ending(j), j) for j in range(1, last) if best[-1][j] < INF]
    if not ends:
        return None
    j = min(ends)[1]
    used: list[tuple[int, int, int, int]] = []  # shot, first beat, last beat, first source frame
    for k in range(len(able), 0, -1):
        step = back[k][j]
        assert step is not None
        j0, a = step
        if a >= 0:
            used.append((k - 1, j0, j, a))
        j = j0
    used.reverse()
    pieces = [{"src0": a / fps, "src1": (a + frame[j1] - frame[j0]) / fps} for _, j0, j1, a in used]
    at = [0, *(j1 for _, _, j1, _ in used)]
    places = [scene[k] for k, *_ in used]
    return Fit(pieces, at, [frame[i] for i in at], len(able) - len(used), [x != y for x, y in zip(places, places[1:])])


@dataclass
class Nudged:
    """``spans``: the stretches with their moved edges; ``at``/``frames``: the boundaries on a beat, as in ``Fit``;
    ``kept``: the output frames of boundaries that stay off the beat; ``last``: the index of the last beat needed."""

    spans: list[tuple[float, float]]
    at: list[int]
    frames: list[int]
    kept: list[int]
    last: int


def nudge(
    spans: Sequence[tuple[float, float]],
    part: Sequence[object | None],
    times: Sequence[float],
    down: Sequence[bool],
    *,
    fps: float,
    reach_s: float,
    blocked: Sequence[tuple[float, float]] = (),
    ends: Sequence[float] = (),
) -> Nudged:
    """Stretches somebody approved, in their order, with as many boundaries as possible on a beat. A stretch gets longer or
    shorter by at most ``reach_s`` together with the others of its ``part`` (None: it may not change), and by no more than
    a quarter of itself; it never grows into ``blocked``, over one of ``ends`` (scenes) or into another stretch."""
    frame = beat_frames(times, fps)
    beat = {f: j for j, f in reversed(list(enumerate(frame)))}
    n = [max(1, round((b - a) * fps)) for a, b in spans]
    share = {k: sum(x is not None and x == k for x in part) for k in part if k is not None}
    room = []
    for i, (a, b) in enumerate(spans):
        walls = [*blocked, *(s for j, s in enumerate(spans) if j != i)]
        after = min([x for x, _ in walls if x >= b - 1e-6] + [x for x in ends if x >= b - 1e-6], default=b)
        before = max([y for _, y in walls if y <= a + 1e-6] + [x for x in ends if x <= a + 1e-6], default=a)
        room.append((math.floor((a - before) * fps + 1e-3), math.floor((after - b) * fps + 1e-3)))
    # position of the boundary -> (cost, how each stretch so far changed)
    best: dict[int, tuple[float, tuple[int, ...]]] = {0: (0.0, ())}
    for i, length in enumerate(n):
        reach = 0 if part[i] is None else math.floor(min(reach_s / share[part[i]], length / fps / 4) * fps - 1e-6)
        lo, hi = -reach, min(reach, sum(room[i]))
        new: dict[int, tuple[float, tuple[int, ...]]] = {}
        for at, (cost, changes) in best.items():
            for d in {0, *(f - at - length for f in frame if lo <= f - at - length <= hi)}:
                here = at + length + d
                j = beat.get(here)
                c = cost + (1.0 if j is None else 0.0 if down[j] else 0.1) + 0.2 * abs(d) / max(1, reach)
                if here not in new or c < new[here][0]:
                    new[here] = (c, (*changes, d))
        best = new
    changes = min(best.values())[1]
    out, at, kept, pos = [], [0], [], 0
    for (a, b), length, d, (_, after) in zip(spans, n, changes, room):
        if d:
            later = min(d, after)  # the end moves; the start only when there is no room behind
            a -= (d - later) / fps
            b = a + (length + d) / fps
        out.append((a, b))
        pos += length + d
        if pos in beat:
            at.append(beat[pos])
        else:
            kept.append(pos)
    last = next((j for j, f in enumerate(frame) if f >= pos), len(frame) - 1)
    return Nudged(out, at, [frame[j] for j in at], kept, last)


def say(fit: Fit, times: Sequence[float], down: Sequence[bool], fps: float) -> list[dict]:
    """The boundaries of the edit as decisions: ``{t, frame, beat_t, bar, off_ms, say}``, the ending last."""
    out = []
    for n, (j, f) in enumerate(zip(fit.at[1:], fit.frames[1:]), 1):
        what = "end" if n == len(fit.at) - 1 else "cut"
        where = "on the bar" if down[j] else "on the beat"
        t = f / fps
        out.append(
            {"t": round(t, 4), "frame": f, "beat_t": round(float(times[j]), 4), "bar": bool(down[j])}
            | {"off_ms": round((t - float(times[j])) * 1000, 1), "say": f"{what} {where}, {mmss(t)}"}
        )
    return out
