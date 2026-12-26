"""The character of a video's sound: music under the voice and how far under, and hits where the picture changes.

Read from the level and the spectrum in the pauses of the voice. The music itself is never named, kept or compared.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .frames import Video

HOP = 0.05
UNEVEN = 2.5  # dB: a room is steadier than this
RATE = 16000
TONAL = 0.46  # flatness of the pauses under this is music, over ``NOISE`` a room: noise of any colour lies at 0.5 to 0.6
NOISE = 0.55


def levels(a: np.ndarray, rate: int = RATE) -> np.ndarray:
    n = round(rate * HOP)
    a = a[: len(a) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt(np.mean(np.square(a, dtype=np.float64), axis=1)) + 1e-7)


def flatness(a: np.ndarray) -> float:
    """0: a few clear tones; near 1: noise. The middle one of many moments, so that a drum or a knock among them does not count."""
    n = 2048
    if len(a) < n:
        return 1.0
    parts = np.lib.stride_tricks.sliding_window_view(a, n)[:: n // 2] * np.hanning(n)
    power = np.abs(np.fft.rfft(parts, axis=1)) ** 2
    f = np.fft.rfftfreq(n, 1 / RATE)
    p = power[:, (f >= 170) & (f <= 4000)]
    p = p[p.sum(axis=1) > 0.02 * np.median(p.sum(axis=1))] + 1e-12  # over the hum of the mains
    if not len(p):
        return 1.0
    # against what lies round each tone: a street rumbles, but has no tones
    k = 25
    c = np.cumsum(np.pad(p, ((0, 0), (k // 2 + 1, k // 2)), mode="reflect"), axis=1)
    p = p / ((c[:, k:] - c[:, :-k]) / k + 1e-15)
    return float(np.median(np.exp(np.mean(np.log(p + 1e-6), axis=1)) / np.mean(p, axis=1)))


def pauses(db: np.ndarray, voice: float) -> list[tuple[int, int]]:
    """Stretches without voice, in steps of ``HOP``: well under it for a while, without the ends of the words round them."""
    soft = np.convolve(np.pad(db, 1, mode="edge"), np.ones(3) / 3, "valid") < voice - 9
    edge = np.diff(np.pad(soft.astype(np.int8), 1))
    runs = zip(np.nonzero(edge == 1)[0].tolist(), np.nonzero(edge == -1)[0].tolist())
    return [(a + 2, b - 2) for a, b in runs if b - a >= 7]


def strikes(a: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """How suddenly the sound swells, every 20 ms: in the treble, where a strike shows over a voice, and in all of it."""
    n = round(RATE * 0.02)
    out = []
    for b in (np.diff(a, prepend=0.0), a):
        e = np.sqrt(np.mean(np.square(b[: len(b) // n * n].reshape(-1, n), dtype=np.float64), axis=1)) + 1e-6
        out.append(np.maximum(0.0, np.diff(np.log(e), prepend=np.log(e[0]))) * e)
    return out[0], out[1]


def hits(a: np.ndarray, changes: list[float], t0: float) -> list[tuple[float, float]]:
    """For each change of the picture: which share of the other moments strikes less than it, in the treble and in all."""
    some = []
    at = [k for t in changes if 5 <= (k := round((t - t0) / 0.02)) < len(a) // round(RATE * 0.02) - 6]
    for s in strikes(a):
        wide = np.lib.stride_tricks.sliding_window_view(np.pad(s, 4), 9).max(axis=1)
        other = np.ones(len(wide), bool)
        for k in at:
            other[max(0, k - 12) : k + 13] = False
        rest = np.sort(wide[other][::3])
        some.append([float(np.searchsorted(rest, wide[k])) / max(1, len(rest)) for k in at])
    return list(zip(*some))


def read(v: Video, seen: dict[str, dict]) -> dict[str, tuple[Any, float, str]]:
    if not v.sound:
        return {"sound.music": (False, 0.3, "the video has no sound"), "sound.hits": (False, 0.3, "the video has no sound")}
    changes = seen["rhythm.cuts_per_min"].get("changes") or []
    parts, struck = [], []
    for t0, t1 in v.windows():
        a = v.voice(t0, t1)
        if len(a) >= RATE:
            parts.append((a, levels(a)))
            struck += hits(a, [t for t in changes if t0 <= t < t1], t0)
    if not parts:
        return {"sound.music": (False, 0.3, "the sound cannot be read"), "sound.hits": (False, 0.3, "the sound cannot be read")}
    return {**_music(parts), "sound.hits": _hits(struck)}


def _hits(struck: list[tuple[float, float]]) -> tuple[bool, float, str]:
    if len(struck) < 3:
        return False, 0.4, "too few changes of the picture to tell"
    share = max(float(np.mean([s[q] for s in struck])) for q in (0, 1))  # half of the moments, for changes that are silent
    many = sum(max(s) >= 0.9 for s in struck)
    on = share >= 0.82
    clear = (share - 0.82) / 0.1 if on else (0.82 - share) / 0.14
    return on, (0.45 + 0.5 * min(1.0, clear)) * min(1.0, (len(struck) + 3) / 8), f"on {many} of {len(struck)} changes"


def _music(parts: list[tuple[np.ndarray, np.ndarray]]) -> dict[str, tuple[Any, float, str]]:
    db = np.concatenate([d for _, d in parts])
    said = np.convolve(10 ** (db / 10), np.ones(8) / 8, "valid")  # over 0.4 s, as loudness is measured
    voice = float(10 * np.log10(np.mean(said[said >= np.percentile(said, 90) / 4])))
    if voice < -60:
        return {"sound.music": (False, 0.9, "the video is silent")}
    n = round(RATE * HOP)
    quiet = [(a[x * n : y * n], d[x:y]) for a, d in parts for x, y in pauses(d, voice)]
    long = sum(len(d) for _, d in quiet) * HOP
    if long < 1.0:
        # music as loud as the voice, or a voice that never rests
        return {"sound.music": (False, 0.4, "the voice hardly rests, so what lies under it cannot be heard")}
    bed = np.concatenate([d for _, d in quiet])
    under = voice - float(10 * np.log10(np.mean(10 ** (np.minimum(bed, np.percentile(bed, 95)) / 10))))
    flat = float(np.median([flatness(a) for a, _ in quiet if len(a) >= 2048] or [1.0]))
    told = min(1.0, long / 3)
    if under >= 45:
        return {"sound.music": (False, 0.95 * told, "the pauses are quiet")}
    near = f"{round(under)} dB under the voice"
    if flat <= TONAL:
        clear = min(1.0, (TONAL - flat) / 0.08)
        return {
            "sound.music": (True, (0.55 + 0.4 * clear) * told * (1.0 if under < 38 else 0.6), near),
            "sound.under_db": (round(under, 1), 0.85 * told if 6 <= under < 38 else 0.4, "in the pauses of the voice"),
        }
    clear = min(1.0, (flat - TONAL) / (NOISE - TONAL))
    if float(np.median([np.std(d) for _, d in quiet])) > UNEVEN:
        return {"sound.music": (False, 0.5 * told, "something comes and goes in the pauses: drums, perhaps")}
    said_as = "there is sound in the pauses" + (", more like a room than music" if clear > 0.5 else "")
    return {"sound.music": (False, (0.4 + 0.5 * clear) * told, said_as)}
