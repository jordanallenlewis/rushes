"""Something much louder than the voice in a stretch where nobody speaks: an engine lights, a crowd roars, a wall falls.

An edit by words closes every wait, and used to close these too. ``find`` reads the voice track: a stretch without words
whose sound stays at least ``OVER_DB`` over the voice's own median level (as the mean of 1 s) for ``LEAST_S`` or longer is
such a moment. It starts where the sound rises and ends where it has fallen. ``chosen`` limits a very long one, and
``moments`` is the one rule for what an edit keeps of them: the cut and the storyboard both ask it.

Invariants:
- A cough, a door or a clap (under 1 s) and speech the recogniser missed at the voice's own level are no moments.
  Test: tests/test_loud_moments.py::test_short_or_ordinary_sound_is_no_moment
- The lead of quiet before the sound never reaches into a word. Test: tests/test_loud_moments.py::test_the_lead_stays_out_of_the_word_before
- A picture that is black for ``BLACK_S`` or longer is never kept, even when nothing else remains. A short fade may stay.
  Test: tests/test_loud_moments.py::test_black_alone_or_with_only_a_flash_is_never_kept
- Measure visible time before snapping to frames. Test: tests/test_loud_moments.py::test_a_visible_second_between_black_runs_survives
- Rank usable parts before limiting their length. Test: tests/test_loud_moments.py::test_rank_the_whole_visible_part_before_limiting_it
- Short quiet replies do not set the speech level. Test: tests/test_loud_moments.py::test_quiet_replies_do_not_make_ordinary_speech_a_loud_moment
- A few lines heard into the noise do not raise the level of the voice.
  Test: tests/test_loud_moments.py::test_words_heard_into_the_noise_do_not_raise_the_level_of_the_voice
- Doubtful fragments can lie inside a loud moment without changing the transcript.
  Test: tests/test_made_up_words.py::test_words_in_noise_cannot_move_the_loud_moment_into_black
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import NamedTuple

import numpy as np

from .cut_spans import minus
from .voice_activity import lines

OVER_DB = 8.0  # measured on 11 takes with speech: at most +4 dB between their words; engines lighting: +29 dB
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


def find(y: np.ndarray, rate: int, words: Sequence[dict]) -> list[tuple[Span, Span]]:
    """``[((start, end), (gap start, gap end))]`` in seconds: each moment, and the stretch without words it lies in."""
    level = _levels(y, rate)
    spoken = np.zeros(len(level), bool)
    for w in words:
        spoken[int(w["t0"] / HOP) : int(w["t1"] / HOP) + 1] = True
    if not len(level):
        return []
    win, clear = round(LEAST_S / HOP), round(CLEAR_S / HOP)
    # Weight lines by spoken time. A line surrounded by equally loud sound may be part of a roar, so count it once.
    said = []
    for line in lines(words):
        part = slice(int(line[0]["t0"] / HOP), int(line[-1]["t1"] / HOP) + 1)
        voice = level[part][spoken[part]]
        if len(voice):
            mid = float(np.median(voice))
            around = np.concatenate((level[max(0, part.start - win) : part.start], level[part.stop : part.stop + win]))
            ongoing = len(around) >= win and np.percentile(around, 20) >= mid - RISE_DB
            said.extend([mid] * (1 if ongoing else len(voice)))
    over = float(np.median(said or level)) + OVER_DB  # nobody speaks: louder than the rest of it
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


def measured_by(
    y: np.ndarray, rate: int, words: list[dict], sure: list[dict], heard: Callable[[float, float], float] | None = None
) -> list[dict]:
    """Use confirmed speech for the reference level. A short, isolated fragment over sustained noise need not
    split the moment if neither listen nor the aligner confirms it. This changes only the search for moments."""
    if len(sure) == len(words):
        return words
    there = {id(w) for w in sure}
    spans = [span for span, _ in find(y, rate, sure)]
    over = {id(w) for w in words if id(w) not in there and any(w["t0"] < b and a < w["t1"] for a, b in spans)}
    if not over:
        return sure
    if heard is None:
        return words
    doubtful = set()
    for line in lines(words):
        if len(line) <= 2 and all(id(w) in over and not w.get("aligned") for w in line):
            if not heard(line[0]["t0"], line[-1]["t1"]):
                doubtful.update(id(w) for w in line)
    return [w for w in words if id(w) not in doubtful]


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


def _limit(y: np.ndarray, rate: int, span: Span, most: float) -> Span:
    """What an edit plays of a moment: from its start, for at most ``most`` seconds. A sound that rises once more too late
    to be seen through moves it on, so that this is in the middle. It ends before the picture goes black."""
    a, b = span
    if b - a <= most + LEAD_S:
        return a, b
    late = [t for t in _surges(y, rate, (a, b)) if a + LEAD_S + most / 2 < t < a + LEAD_S + most]
    if late:
        a = min(late[-1] - most / 2, b - most) - LEAD_S
    return a, held(y, rate, (a, b), most)


def chosen(
    y: np.ndarray, rate: int, span: Span, most: float, black: Sequence[Span] = (), avoid: Sequence[Span] = ()
) -> Span | None:
    """Rank whole usable parts by their loudest sustained second. Keep the earlier one on a tie."""
    n = round(LEAST_S / HOP)
    best = -np.inf
    kept = None
    for a, b in minus([span], [*black, *avoid]):
        level = _levels(y[round(a * rate) : round(b * rate)], rate)
        if len(level) < n:
            continue
        if not black and not avoid and np.isfinite(level).all():
            return _limit(y, rate, span, most)
        mean = np.convolve(level, np.ones(n) / n, "valid")
        mean[~np.isfinite(mean)] = -np.inf
        k = int(np.argmax(mean))
        if mean[k] <= best:
            continue
        best = mean[k]
        peak = a + k * HOP
        kept = _limit(y, rate, (a, b), most)
        if peak < kept[0] or peak + LEAST_S > kept[1]:
            start = max(a, min(peak - (most - LEAST_S) / 2, b - most))
            kept = start, min(b, start + most)
    return kept


def moments(
    y: np.ndarray,
    rate: int,
    words: Sequence[dict],
    most: float,
    black: Callable[[float, float], list[Span]],
    avoid: Sequence[Span] = (),
) -> list[Moment]:
    """Every loud moment with what an edit keeps of it. ``black``: the stretches of a span with a black picture,
    however short."""
    out = []
    for span, gap in find(y, rate, words):
        dark: list[Span] = []
        for a, b in sorted(black(*span)):
            if dark and a - dark[-1][1] < FLASH_S:
                a = dark.pop()[0]
            dark.append((a, b))
        dark = [(a, b) for a, b in dark if b - a + 1e-6 >= BLACK_S]
        damaged = [(max(a, span[0]), min(b, span[1])) for a, b in avoid if a < span[1] and b > span[0]]
        kept = chosen(y, rate, span, most, dark, damaged)
        if kept is None:
            continue
        rest = [(a, b, MORE) for a, b in minus([span], [kept, *dark, *damaged])]
        rest += [(a, b, BLACK) for a, b in minus(dark, damaged)]
        out.append(Moment(span, gap, kept, sorted(r for r in rest if r[1] - r[0] + 1e-6 >= LEAST_S)))
    return out
