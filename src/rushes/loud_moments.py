"""Something much louder than the voice in a stretch where nobody speaks: an engine lights, a crowd roars, a wall falls.

An edit by words closes every wait, and used to close these too. ``find`` reads the voice track: a stretch without words
whose sound stays at least ``OVER_DB`` over the voice's own median level (as the mean of 1 s) for ``LEAST_S`` or longer is
such a moment. It starts where the sound rises and ends where it has fallen. ``held`` limits a very long one.

Invariants:
- A cough, a door or a clap (under 1 s) and speech the recogniser missed at the voice's own level are no moments.
  Test: tests/test_loud_moments.py::test_short_or_ordinary_sound_is_no_moment
- The lead of quiet before the sound never reaches into a word. Test: tests/test_loud_moments.py::test_the_lead_stays_out_of_the_word_before

Pure functions, numpy only.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

OVER_DB = 8.0  # measured on 11 takes with speech: at most +4 dB between their words; engines lighting: +29 dB
LEAST_S = 1.0
LEAD_S = 0.3  # quiet kept before the sound rises
CLEAR_S = 0.15  # the edges of a word are the voice's, not the moment's
RISE_DB = 6.0  # the sound has risen when it is this far over the quiet before it
RISE_S = 1.5  # the longest rise (and fall) looked for
HOP = 0.05

WHY = "something much louder than the voice happens here"

Span = tuple[float, float]


def _levels(y: np.ndarray, rate: int) -> np.ndarray:
    n = max(1, int(rate * HOP))
    m = len(y) // n
    return 20 * np.log10(np.sqrt((np.asarray(y[: m * n], np.float32).reshape(m, n) ** 2).mean(1)) + 1e-6)


def _edge(level: np.ndarray, k: int, stop: int, step: int) -> int:
    """From loud frame ``k`` towards ``stop``: the last frame whose sound is still clearly over the quiet beyond it."""
    beyond = level[stop:k] if step < 0 else level[k + 1 : stop]
    if not len(beyond):
        return k
    over = float(np.percentile(beyond, 20)) + RISE_DB
    for _ in range(round(RISE_S / HOP)):
        if not (stop <= k + step if step < 0 else k + step < stop) or level[k + step] <= over:
            break
        k += step
    return k


def find(y: np.ndarray, rate: int, words: Sequence[dict]) -> list[tuple[Span, Span]]:
    """``[((start, end), (gap start, gap end))]`` in seconds: each moment, and the stretch without words it lies in."""
    level = _levels(y, rate)
    spoken = np.zeros(len(level), bool)
    for w in words:
        spoken[int(w["t0"] / HOP) : int(w["t1"] / HOP) + 1] = True
    if not spoken.any():
        return []
    over = float(np.median(level[spoken])) + OVER_DB
    win, clear = round(LEAST_S / HOP), round(CLEAR_S / HOP)
    ends, gaps = 0.0, []
    for w in sorted(words, key=lambda w: w["t0"]):
        gaps.append((ends, float(w["t0"])))
        ends = max(ends, float(w["t1"]))
    gaps.append((ends, len(y) / rate))
    out = []
    for g0, g1 in gaps:
        lo, hi = int(round(g0 / HOP)) + clear, min(len(level), int(g1 / HOP) - clear)
        if hi - lo < win:
            continue
        mean = np.convolve(level[lo:hi], np.ones(win) / win, "valid")
        hot = np.zeros(hi - lo, bool)
        for k in np.flatnonzero(mean >= over):
            hot[k : k + win] = True
        hot &= level[lo:hi] >= over
        at = np.flatnonzero(hot)
        if not len(at):
            continue
        for run in np.split(at, np.flatnonzero(np.diff(at) > win) + 1):  # a lull under 1 s does not end it
            if run[-1] + 1 - run[0] < win:
                continue
            a, b = _edge(level, lo + int(run[0]), lo, -1), _edge(level, lo + int(run[-1]), hi, 1) + 1
            out.append(((max(g0 + CLEAR_S if g0 else 0.0, a * HOP - LEAD_S), b * HOP), (g0, g1)))
    return out


def held(y: np.ndarray, rate: int, span: Span, most: float) -> float:
    """Where a moment ends in the edit: its own end, or for one longer than ``most`` seconds the quietest instant in the
    last second before that."""
    a, b = span
    if b - a <= most + LEAD_S:
        return b
    end = a + LEAD_S + most
    first = max(0, round((end - min(1.0, most / 4)) * rate))
    level = _levels(y[first : round(end * rate)], rate)
    return end if not len(level) else first / rate + (int(np.argmin(level)) + 0.5) * HOP
