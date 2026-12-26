"""Something much louder than the voice in a stretch where nobody speaks: an engine lights, a crowd roars, a wall falls.

An edit by words closes every wait, and used to close these too. ``find`` reads the voice track: a stretch without words
whose sound stays at least ``OVER_DB`` over the voice's own median level (as the mean of 1 s) for ``LEAST_S`` or longer is
such a moment. It starts where the sound rises and ends where it has fallen. ``chosen`` limits a very long one, and
``moments`` is the one rule for what an edit keeps of them: the cut and the storyboard both ask it.

Invariants:
- A cough, a door or a clap (under 1 s) and speech the recogniser missed at the voice's own level are no moments.
  Test: tests/test_loud_moments.py::test_short_or_ordinary_sound_is_no_moment
- The lead of quiet before the sound never reaches into a word. Test: tests/test_loud_moments.py::test_the_lead_stays_out_of_the_word_before
- A picture that is black for ``BLACK_S`` or longer is never in what is kept while there is anything to see; a short fade in
  the footage may stay. Test: tests/test_loud_moments.py::test_what_is_kept_has_a_picture
- A doubtful line cannot put a black picture back. Test: tests/test_one_speech_rule.py::test_a_doubtful_line_does_not_bring_back_black_video
- The footage around doubtful words counts too. Test: tests/test_one_speech_rule.py::test_the_room_around_a_doubtful_line_stays_out_of_black_video

Pure functions, numpy only.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from typing import NamedTuple

import numpy as np

from .cut_spans import minus
from .edges import room_of

OVER_DB = 8.0  # measured on 11 takes with speech: at most +4 dB between their words; engines lighting: +29 dB
OVER_QUIET_DB = 20.0  # a room, a street or a hum all through a recording stays under this
LEAST_S = 1.0
LEAD_S = 0.3  # quiet kept before the sound rises
CLEAR_S = 0.15  # the edges of a word are the voice's, not the moment's
RISE_DB = 6.0  # the sound has risen when it is this far over the quiet before it
BLACK_S = 1.0  # a picture black for this long is no part of an event; a shorter fade in the footage may stay
FLASH_S = 0.3  # a picture this short between two black stretches is nothing to look at
RISE_S = 1.5  # the longest rise (and fall) looked for
HOP = 0.05

WHY = "something much louder than the voice happens here"
AROUND_OUT = "something much louder than the voice happens here, but the words around it are left out"
MORE = "the rest of the loud moment"
BLACK = "the picture is black while the loud moment goes on"

Span = tuple[float, float]


class Moment(NamedTuple):
    span: Span  # all of it
    gap: Span  # the stretch without words it lies in
    kept: Span  # what an edit plays of it
    rest: list[tuple[float, float, str]]  # what it leaves out, with why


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


def find(y: np.ndarray, rate: int, words: Sequence[dict], over: float | None = None) -> list[tuple[Span, Span]]:
    """``[((start, end), (gap start, gap end))]`` in seconds: each moment, and the stretch without words it lies in.
    ``over``: the level (dB) it must reach, instead of ``OVER_DB`` over the voice."""
    level = _levels(y, rate)
    spoken = np.zeros(len(level), bool)
    for w in words:
        spoken[int(w["t0"] / HOP) : int(w["t1"] / HOP) + 1] = True
    if not len(level):
        return []
    if over is None:  # nobody speaks: louder than the rest
        over = float(np.median(level[spoken] if spoken.any() else level)) + OVER_DB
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


def over_the_voice(y: np.ndarray, rate: int, heard: Sequence[dict]) -> float:
    """The level (dB) a loud moment reaches beside the voice of ``heard``."""
    at = [_levels(y[int(w["t0"] * rate) : int(w["t1"] * rate) + round(HOP * rate)], rate) for w in heard]
    return float(np.median(np.concatenate(at))) + OVER_DB


def hides_a_voice(y: np.ndarray, rate: int, heard: Sequence[dict], over: float | None = None) -> list[Span]:
    """Where it is so loud that the speech detector can miss somebody. ``heard``: the words with a voice under them. With
    none there is no voice to measure against: then it is what stands far over the quiet of the recording itself. ``over``: the level that is loud beside the voice of
    the take this recording is a clip of; then it counts by itself."""
    level = _levels(y, rate)
    if not len(level):
        return []
    if over is not None:
        return [span for span, _ in find(y, rate, [], over)]
    return [span for span, _ in find(y, rate, heard, None if heard else float(np.percentile(level, 10)) + OVER_QUIET_DB)]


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


def _surges(y: np.ndarray, rate: int, span: Span) -> list[float]:
    """Where the sound rises once more inside a moment: the engines run, and then the rocket lifts off."""
    level = _levels(y[round(span[0] * rate) : round(span[1] * rate)], rate)
    n = round(LEAST_S / HOP)
    if len(level) < 2 * n:
        return []
    mean = np.convolve(level, np.ones(n) / n, "valid")
    rise = mean[n:] - mean[:-n]  # the second after an instant against the second before it
    out: list[int] = []
    for k in np.flatnonzero(rise >= RISE_DB):
        if out and k - out[-1] < n:
            out[-1] = int(k) if rise[k] > rise[out[-1]] else out[-1]
        else:
            out.append(int(k))
    return [span[0] + (k + n) * HOP for k in out]


def chosen(y: np.ndarray, rate: int, span: Span, most: float, black: Sequence[Span] = ()) -> Span:
    """What an edit plays of a moment: from its start, for at most ``most`` seconds. A sound that rises once more too late
    to be seen through moves it on, so that this is in the middle. It ends before the picture goes black."""
    dark = [(a - HOP, b + HOP) for a, b in sorted(black)]
    seen = [(a, b) for a, b in minus([span], dark) if b - a >= LEAST_S]
    a, b = seen[0] if seen else span
    if b - a <= most + LEAD_S:
        return a, b
    late = [t for t in _surges(y, rate, (a, b)) if a + LEAD_S + most / 2 < t < a + LEAD_S + most]
    if late:
        a = min(late[-1] - most / 2, b - most) - LEAD_S
    return a, held(y, rate, (a, b), most)


def moments(
    y: np.ndarray,
    rate: int,
    words: Sequence[dict],
    most: float,
    black: Callable[[float, float], list[Span]],
    *,
    sound: list[Span] | None = None,
) -> list[Moment]:
    """Every loud moment with what an edit keeps of it. ``black``: the stretches of a span with a black picture,
    however short. Without a voice to measure against, keep the stretches the sound alone would select."""
    out = []
    spans = find(y, rate, words) if sound is None else [(s, s) for s in sound]
    for span, gap in spans:
        dark: list[Span] = []
        for a, b in sorted(black(*span)):
            if dark and a - dark[-1][1] < FLASH_S:
                a = dark.pop()[0]
            dark.append((a, b))
        dark = [(a, b) for a, b in dark if b - a >= BLACK_S]
        kept = chosen(y, rate, span, most if sound is None else span[1] - span[0], dark)
        rest = [(a, b, MORE) for a, b in minus([span], sorted([kept, *dark]))]
        rest += [(a, b, BLACK) for a, b in minus(dark, [kept])]
        out.append(Moment(span, gap, kept, sorted(r for r in rest if r[1] - r[0] >= LEAST_S)))
    return out


def over_black(sents: list[dict], doubted: Collection[int], parts: list[Moment], heard: list[dict], get: Callable) -> set[int]:
    """Doubtful lines that would put a long stretch of black picture back into the edit."""
    dark = [(a, b) for m in parts for a, b, why in m.rest if why == BLACK]
    if not dark or not doubted:
        return set()
    room = room_of(get)
    lead = max(room["lead_in"], float(get("cut.pre_roll", 0.35)))
    tail = max(room["tail"], room["post_roll"])
    known = {w["i"] for w in heard}
    return {
        s["id"]
        for s in sents
        if s["id"] in doubted
        and any(s["t0"] - lead < b and s["t1"] + tail > a for a, b in dark)
        and known.isdisjoint(range(s["w0"], s["w1"] + 1))
    }
