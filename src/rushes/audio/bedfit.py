"""A piece of music made to fit one video (rushes#1080, #1089): what is silent in it goes, it starts where somebody
said, or late enough that its own ending falls on the last sentence, and a repeat joins on the beat.

A generated bed can fall silent for half a minute, and its file is as long as a good one, so the length says nothing:
``quiet`` measures the loudness over time. ``fit`` returns the samples for the whole video and says in plain facts what
was done (work/audio.json ``music_bed``); it returns None for them when the file can be used as it is.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from . import beats as beatlib
from .dsp import db

HOP_S = 0.1  # s between two measurements
LOOK_S = 0.5  # s of music one measurement hears
HOLE_S = 3.0  # s: a shorter rest belongs to the music
GONE_DB = {
    True: 24.0,
    False: 40.0,
}  # dB under the loud parts: silent (generated: nobody wrote a soft passage; a file: only real silence)
END_S = 0.5  # s: a shorter silence at the start or the end stays
LEAST_S = 10.0  # s of music that must be left
XFADE_S = 0.08  # s: a join on a beat
XFADE_FREE_S = 0.6  # s: and one in music without a clear beat
HIT_RISE_DB = 6.0  # dB: a hit is this much louder than just before it
HIT_NEAR_DB = 6.0  # dB: and at most this far under the loudest hits
HIT_AFTER_S = 0.15  # s before and after a place that are compared for a hit
WAVE = 240  # points of the outline the studio draws


def _mono(y: np.ndarray) -> np.ndarray:
    return y.mean(1) if y.ndim > 1 else y


def _power(y: np.ndarray) -> np.ndarray:
    """Running sum of the power over the channels, so that sound out of phase does not count as silence."""
    from ..native.audio import pick, power  # noqa: PLC0415

    if y.shape[1:] not in ((), (1,), (2,)):
        return _power_python(y)
    return pick("power", lambda: power(y), lambda: _power_python(y))


def _power_python(y: np.ndarray) -> np.ndarray:
    p = np.square(y.astype(np.float64))
    return np.concatenate([[0.0], np.cumsum(p.mean(1) if p.ndim > 1 else p)])


def _level(c: np.ndarray, sr: int, times: np.ndarray, before: float, after: float) -> np.ndarray:
    """RMS level (dB) from ``before`` s before each time to ``after`` s after it."""
    n = len(c) - 1
    a = np.clip(np.round((times - before) * sr).astype(int), 0, n)
    b = np.clip(np.round((times + after) * sr).astype(int), 0, n)
    return np.asarray(db(np.sqrt((c[b] - c[a]) / np.maximum(1, b - a))))


def _runs(on: np.ndarray) -> list[tuple[int, int]]:
    edge = np.flatnonzero(np.diff(np.concatenate([[False], on, [False]]).astype(int)))
    return list(zip(edge[::2].tolist(), edge[1::2].tolist(), strict=True))


@dataclass
class Quiet:
    start: float  # s: where the sound begins
    end: float  # s: and where it is over
    holes: list[tuple[float, float]]  # the silent stretches between them
    loud: float  # dB: the loud parts


def quiet(y: np.ndarray, sr: int, generated: bool = False) -> Quiet | None:
    """Where the music is silent; None when all of it is."""
    dur = len(y) / sr
    t = np.arange(0.0, max(dur, HOP_S), HOP_S)
    c = _power(y)
    lv = _level(c, sr, t, 0.0, HOP_S)
    if not len(lv) or lv.max() < -60:
        return None
    loud = float(np.percentile(lv[lv > lv.max() - 40], 75))
    off = _level(c, sr, t, LOOK_S / 2, LOOK_S / 2) < loud - GONE_DB[generated]
    runs = [(a * HOP_S, min(b * HOP_S, dur)) for a, b in _runs(off)]
    head = next((b for a, b in runs if a <= 0), 0.0)
    tail = next((a for a, b in runs if b >= dur - HOP_S), dur)
    head, tail = head if head > END_S else 0.0, tail if dur - tail > END_S else dur
    inside = [(round(a, 2), round(b, 2)) for a, b in runs if a > 0 and b < dur - HOP_S and b - a >= HOLE_S]
    return Quiet(round(head, 2), round(tail, 2), inside, loud)


def _ramp(k: int, y: np.ndarray, up: bool) -> np.ndarray:
    r = np.sin((np.arange(k) + 0.5) / max(1, k) * np.pi / 2)
    return (r if up else r[::-1]).reshape(-1, *([1] * (y.ndim - 1))).astype(np.float32)


def join(y: np.ndarray, sr: int, parts: Sequence[tuple[float, float]], xfade: float) -> np.ndarray:
    """The ``parts`` (s) of ``y`` one after the other. Each part comes in under the end of the one before it, so the parts
    keep their lengths and a beat at a join stays on its time."""
    out: list[np.ndarray] = []
    for i, (a, b) in enumerate(parts):
        i0, i1 = round(a * sr), min(len(y), round(b * sr))
        part = y[i0:i1].astype(np.float32).copy()
        k = min(round(xfade * sr), i0, len(out[-1]) if out else 0)
        if i and k > 0:
            out[-1][-k:] = out[-1][-k:] * _ramp(k, y, False) + y[i0 - k : i0] * _ramp(k, y, True)
        out.append(part)
    return np.concatenate(out) if out else y[:0]


def _bars(y: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray] | None:
    """``(beats, starts of a bar)`` (s), or None when the music has no clear beat."""
    found = beatlib.track(y, sr)
    if found is None or not found.reliable:
        return None
    return found.times, found.times[found.down]


def without_silence(y: np.ndarray, sr: int, q: Quiet) -> tuple[np.ndarray, list[dict]]:
    """``y`` without its silent start, holes and end, and what was cut (s of the file). A hole goes from the last bar
    before it to the first one after it."""
    cuts = [{"from": 0.0, "to": q.start}] if q.start else []
    parts, at, on_bar = [], q.start, True
    bars = _bars(y, sr) if q.holes else None
    for a, b in q.holes:
        c0, c1 = a, b
        if bars is not None:
            before, after = bars[1][(bars[1] > at) & (bars[1] <= a)], bars[1][(bars[1] >= b) & (bars[1] < q.end)]
            if len(before) and len(after):
                c0, c1 = float(before[-1]), float(after[0])
            else:
                on_bar = False
        parts.append((at, c0))
        cuts.append({"from": round(c0, 3), "to": round(c1, 3)})
        at = c1
    parts.append((at, q.end))
    if q.end < len(y) / sr - 1e-6:
        cuts.append({"from": q.end, "to": round(len(y) / sr, 3)})
    return join(y, sr, [p for p in parts if p[1] - p[0] > 0.05], XFADE_S if bars and on_bar else XFADE_FREE_S), cuts


def last_hit(y: np.ndarray, sr: int, q: Quiet) -> float | None:
    """When the last loud hit of the music falls (s), or None when it ends without one: a place that is clearly louder
    than what came just before it, about as loud as the loudest of them, with nothing as loud struck after it."""
    x = y[: round(q.end * sr)]
    t = np.arange(0.2, len(x) / sr - 0.05, 0.01)
    if not len(t):
        return None
    c = _power(x)
    after, before = _level(c, sr, t, 0.0, HIT_AFTER_S), _level(c, sr, t, HIT_AFTER_S, 0.0)
    rise = after - before
    on = (rise >= HIT_RISE_DB) & (after >= np.percentile(after, 99.5) - HIT_NEAR_DB)
    runs = _runs(on)
    if not runs:
        return None
    a, b = runs[-1]
    # the steepest place of a finer look: the attack itself
    fine = np.arange(t[a] - 0.05, t[min(b, len(t) - 1)] + 0.05, 0.002)
    return round(float(fine[int(np.argmax(_level(c, sr, fine, 0.0, 0.02) - _level(c, sr, fine, 0.02, 0.0)))]), 3)


def lay(y: np.ndarray, sr: int, start: float, n: int) -> tuple[np.ndarray, list[float]]:
    """``n`` samples of ``y`` from ``start``; repeated from bar to bar when it is too short. Also where a repeat begins."""
    i0 = round(start * sr)
    if len(y) - i0 >= n:
        return y[i0 : i0 + n], []
    bars, dur = _bars(y, sr), len(y) / sr
    a, b, xfade = 0.0, dur, XFADE_FREE_S
    if bars is not None and len(bars[1]) > 2 and bars[1][-1] - bars[1][0] >= dur / 2 and bars[1][-1] > start:
        a, b, xfade = float(bars[1][0]), float(bars[1][-1]), XFADE_S
    else:
        a = min(xfade, dur / 4)  # the part before it comes in under the end
    parts, seams, have = [(start, b)], [], b - start
    while have * sr < n + 1:
        seams.append(round(have, 3))
        parts.append((a, b))
        have += b - a
    return join(y, sr, parts, xfade)[:n], seams


def silent_parts(y: np.ndarray, sr: int, under: float, upto: float | None = None) -> list[list[float]]:
    """The stretches of the music as it plays (s) that nobody hears: over ``HOLE_S`` long and ``under`` dB below its loud
    parts. ``upto``: where it is meant to be over. The closing fade is no gap."""
    end = min(len(y) / sr, upto if upto is not None else np.inf)
    t = np.arange(0.0, end, HOP_S)
    if not len(t):
        return []
    c = _power(y)
    lv = _level(c, sr, t, 0.0, HOP_S)
    if lv.max() < -80:
        return [[0.0, round(float(end), 2)]]
    loud = float(np.percentile(lv[lv > lv.max() - 40], 75))
    off = _level(c, sr, t, LOOK_S / 2, LOOK_S / 2) < loud - under
    return [[round(a * HOP_S, 2), round(min(b * HOP_S, end), 2)] for a, b in _runs(off) if (b - a) * HOP_S > HOLE_S]


def outline(y: np.ndarray, sr: int) -> list[int]:
    """How loud the music is over its length, 0 to 100, for the studio."""
    n = min(WAVE, max(1, len(y) // max(1, sr // 10)))
    c = _power(y)
    at = np.linspace(0, len(y), n + 1).astype(int)
    v = np.sqrt((c[at[1:]] - c[at[:-1]]) / np.maximum(1, np.diff(at)))
    return np.round(100 * v / max(float(v.max()), 1e-9)).astype(int).tolist()


def fit(
    y: np.ndarray,
    sr: int,
    length: float,
    *,
    generated: bool = False,
    start: float = 0.0,
    ending_at: float | None = None,
) -> tuple[np.ndarray | None, dict]:
    """``(the bed for a video of ``length`` s, what was done)``. ``ending_at``: when the music's last hit should fall, or
    None to let it play on and fade. The samples are None when the file can be used as it is, from its beginning."""
    n, dur = round(length * sr), len(y) / sr
    q = quiet(y, sr, generated)
    facts: dict = {"length_s": round(dur, 3), "steps": []}
    if q is None or q.end - q.start - sum(b - a for a, b in q.holes) < LEAST_S and (q.holes or generated and dur >= LEAST_S):
        facts["unusable"] = "it is silent" if q is None else f"less than {LEAST_S:g} s of it can be heard"
        return None, facts
    steps, work = facts["steps"], y
    ends = q.end < dur or q.start > 0
    # a file that plays on past the video keeps its silent start, so that ``start`` stays a time of the file
    if q.holes or ends and (generated or dur < start + length and ending_at is None):
        work, facts["cut"] = without_silence(y, sr, q)
        for c in facts["cut"]:
            steps.append(f"silent from {c['from']:.1f} to {c['to']:.1f} s: cut out")
        q = quiet(work, sr, generated) or q
    dur = len(work) / sr
    facts |= {"used_s": round(dur, 3), "wave": outline(work, sr)}
    over = None
    if ending_at is not None:
        hit = last_hit(work, sr, q)
        mark, aim = (hit, ending_at) if hit is not None else (q.end, length)
        facts["ending"] = {"of": "last hit" if hit is not None else "end", "track_s": round(mark, 3), "asked_s": round(aim, 3)}
        if mark < aim:
            facts["ending"]["skipped"] = f"the music is {aim - mark:.1f} s too short to end there"
        else:
            start = mark - aim
            bars = _bars(work, sr)
            later = bars[0][bars[0] >= start - 0.02] if bars is not None else np.array([])
            start = float(later[0]) if len(later) and later[0] < mark else start  # so it ends at most a beat early
            facts["ending"]["film_s"] = round(mark - start, 3)
            over = q.end - start
            steps.append(f"started at {start:.2f} s, so its {facts['ending']['of']} falls at {mark - start:.2f} s of the video")
    start = start % dur if dur else 0.0
    facts["start_s"] = round(start, 3)
    loops = dur - start < length - 1e-3 and over is None
    if over is not None and (dur - start) * sr < n:
        i0 = round(start * sr)
        laid = np.concatenate([work[i0:], np.zeros((n - (len(work) - i0), *work.shape[1:]), work.dtype)])
    elif loops and work is y and not generated:
        laid = None  # a file made to loop, or used that way so far: it repeats as it is
    else:
        laid, seams = lay(work, sr, start, n)
        if seams:
            facts["repeats_at"] = seams
            steps.append("repeated from bar to bar" if _bars(work, sr) else "repeated with a crossfade")
    if over is not None and over < length:
        facts["over_s"] = round(over, 3)
    if laid is not None:
        facts["silent"] = silent_parts(laid, sr, GONE_DB[generated], over)
    if work is y and over is None and not facts.get("repeats_at"):
        laid = None  # nothing to repair: the chain plays the file itself
    facts["end_s"] = round(min(dur, start + length), 3) if not loops else None
    return laid, facts
