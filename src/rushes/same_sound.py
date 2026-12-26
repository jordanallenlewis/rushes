"""Whether the sound behind a cut in a recording is still the word before it (#995).

The voice's level alone cannot tell: a whoosh, applause or the noise of the next shot that starts on the cut is as loud as
a word that runs on. So the sound itself is compared: its pitch, its colour (how loud each part of the spectrum is against
the others) and whether something new sets in. The colour is compared with the word's last letters too, because a transition
sound often starts a moment before the cut.

It says yes only when it is sure; else the edit ends on the cut in the recording. Measured once, outside the tests, on read speech of 38 people
with a cut laid at most 0.3 s before the end of a phrase: six in ten of those ends are kept (nine by the level alone), and of whooshes,
applause, engines, music and other voices that start on the cut or a little before it, 2 to 10 in a hundred pass for the
word (40 to 70 by the level alone).

Invariants:
- Another sound that starts on or just before a cut is not the word. Test: tests/test_same_sound.py::test_another_sound_on_the_cut_is_not_the_word
- A voice that runs over the cut is. Test: tests/test_same_sound.py::test_a_voice_that_runs_on_is_the_word
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from .edges import HOP

Sound = Callable[
    [float, float], tuple[np.ndarray, int]
]  # the samples from one second of the recording to another, and their rate

RATE = 16000  # enough for a voice's pitch and colour
PITCH_S = 0.041  # a pitch is read from this much sound
PITCH_HZ = (70, 400)
VOICED = 0.65  # how well one period has to repeat in the next to count as a voice
SAME_PITCH = 0.15  # octaves a voice's pitch moves across a cut
WORD_PITCH = 0.3  # octaves it moves within the end of a word
BEFORE_S = 0.04  # a transition sound may start this long before the cut
BANDS = 16
COLOUR_DB = 25.0  # what is this far under the loudest band says nothing
SAME_SOUND, SAME_VOICE = 0.15, 0.25  # how far two colours may be apart (0 to 1), and two at the pitch of one voice
SET_IN_DB = 9.0  # a rise like this within a few hundredths is something new


def goes_on(sound: Sound, env: np.ndarray, spoken: float, cut: float, stop: float) -> bool:
    """Whether what is heard from ``cut`` to ``stop`` is the word whose last letters are heard at ``spoken`` (seconds of the
    recording). ``env``: the voice's level per ``HOP``."""
    letters = min(spoken, cut - BEFORE_S)
    start = max(0.0, letters - 0.25)
    x = _mono(*sound(start, stop + 0.1))
    a, b, c = letters - start, cut - start, stop - start
    if _follows(x, env, b, b, start) and _follows(x, env, a, b, start):
        return True
    # one letter after another sounds different: then the voice itself has to come back, at the pitch it had
    word, after = _pitches(x, a - 0.2, a), _pitches(x, b + 0.008, c)
    voiced = {t: f for t, f in after.items() if f}
    pitch = float(np.median([f for f in word.values() if f] or [1.0]))
    same = [t for t, f in voiced.items() if abs(np.log2(f / pitch)) < WORD_PITCH]
    if len(same) < max(2, 0.6 * len(voiced), 0.2 * len(after)):
        return False
    return (
        _apart(*(np.mean([_colour(x, t) for t in ts], axis=0) for ts in ([t for t, f in word.items() if f], same))) < SAME_VOICE
    )


def _follows(x: np.ndarray, env: np.ndarray, a: float, b: float, start: float) -> bool:
    """Whether the sound right after ``b`` is the one right before ``a`` (seconds into ``x``, which begins at ``start``)."""
    before, after = _colour(x, a - 0.06), _colour(x, b + 0.02)
    i, k = round((start + a) / HOP), round((start + b) / HOP)
    louder = _top(env, k, k + 8) - _top(env, i - 5, i)
    if louder >= SET_IN_DB:
        return False
    apart = _apart(before, after)
    f, g = _pitch(x, a - 0.045), _pitch(x, b + 0.008)
    if f and g and abs(np.log2(g / f)) < SAME_PITCH:
        return apart < SAME_VOICE
    shape = [np.maximum(10 * np.log10(p / p.max()), -COLOUR_DB) for p in (before, after)]
    shape = [s - s.mean() for s in shape]
    sets_in = max(_top(env, j, j + 1) + _top(-env, j - 4, j) for j in range(k - 2, k + 8))
    return apart < SAME_SOUND and float(np.sqrt(np.mean((shape[0] - shape[1]) ** 2))) < 9.0 and sets_in < SET_IN_DB


def _apart(a: np.ndarray, b: np.ndarray) -> float:
    """How different two colours are, whatever their loudness: 0 the same, 1 nothing in common."""
    a, b = a**0.3, b**0.3
    return 1.0 - float(a @ b) / float(np.sqrt((a @ a) * (b @ b)))


def _top(env: np.ndarray, i: int, k: int) -> float:
    return float(np.max(env[max(0, i) : max(0, k)], initial=-180.0))


def _mono(x: np.ndarray, rate: int) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    x = x if x.ndim == 1 else x.mean(axis=1)
    if rate == RATE or not len(x):
        return x
    from scipy.signal import resample_poly  # noqa: PLC0415

    return resample_poly(x, RATE, rate)


def _part(x: np.ndarray, t: float, n: int) -> np.ndarray:
    i = round(t * RATE)
    got = x[max(0, i) : max(0, i + n)]
    return np.pad(got, (0, n - len(got)))


def _colour(x: np.ndarray, t: float) -> np.ndarray:
    """The power in each of ``BANDS`` parts of the spectrum, over the 50 ms that start at ``t``."""
    n = round(0.032 * RATE)
    frames = np.stack([_part(x, t + i * HOP - n / 2 / RATE, n) for i in range(5)])
    power = np.mean(np.abs(np.fft.rfft(frames * np.hanning(n), axis=1)) ** 2, axis=0)
    hz = np.fft.rfftfreq(n, 1 / RATE)
    limits = np.geomspace(100, 7000, BANDS + 1)
    inside = [(hz >= lo) & (hz < hi) for lo, hi in zip(limits, limits[1:])]
    return np.array([power[m].sum() if m.any() else power[np.argmin(np.abs(hz - lo))] for m, lo in zip(inside, limits)]) + 1e-12


def _pitches(x: np.ndarray, a: float, b: float) -> dict[float, float]:
    """Time -> pitch every 20 ms from ``a`` to ``b``, 0 where no voice sounds."""
    return (
        {t: _pitch(x, t) for t in (a + 0.02 * i for i in range(int((b - a - 0.04) / 0.02 + 1e-6) + 1))} if b - a >= 0.04 else {}
    )


def _pitch(x: np.ndarray, t: float) -> float:
    """The pitch (Hz) of the ``PITCH_S`` that start at ``t``, 0 where no voice sounds."""
    s = _part(x, t, round(PITCH_S * RATE))
    s = s - s.mean()
    n, lo, hi = len(s), RATE // PITCH_HZ[1], RATE // PITCH_HZ[0]
    power = np.concatenate([[0.0], np.cumsum(s * s)])
    lags = np.arange(lo, hi)
    fit = np.correlate(s, s, "full")[n - 1 + lo : n - 1 + hi] / (np.sqrt(power[n - lags] * (power[n] - power[lags])) + 1e-9)
    if fit.max() <= VOICED:
        return 0.0
    tops = np.flatnonzero((fit[1:-1] >= fit[:-2]) & (fit[1:-1] >= fit[2:]) & (fit[1:-1] > 0.9 * fit.max())) + 1
    return RATE / int(lags[tops[0] if len(tops) else int(np.argmax(fit))])  # the first good one: the others are its multiples
