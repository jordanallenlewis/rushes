"""The character of a video's sound: music under the voice and how far under, and hits where the picture changes.

Read from the level and the spectrum in the pauses of the voice. The music itself is never named, kept or compared.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .frames import Video

HOP = 0.05
RATE = 16000
SILENT = -62.0  # dB: a pause at or under this holds nothing
TONAL = 0.09  # spectral flatness of a pause under this is music, over ``NOISE`` a room
NOISE = 0.25


def levels(a: np.ndarray, rate: int = RATE) -> np.ndarray:
    n = round(rate * HOP)
    a = a[: len(a) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt(np.mean(np.square(a, dtype=np.float64), axis=1)) + 1e-7)


def flatness(a: np.ndarray) -> float:
    """0: a few clear tones; near 1: noise."""
    n = 2048
    if len(a) < n:
        return 1.0
    parts = np.lib.stride_tricks.sliding_window_view(a, n)[:: n // 2] * np.hanning(n)
    power = np.mean(np.abs(np.fft.rfft(parts, axis=1)) ** 2, axis=0)
    f = np.fft.rfftfreq(n, 1 / RATE)
    p = power[(f >= 100) & (f <= 4000)] + 1e-12
    return float(np.exp(np.mean(np.log(p))) / np.mean(p))


def _pause(a: np.ndarray, db: np.ndarray, under: float) -> np.ndarray:
    n = round(RATE * HOP)
    quiet = db <= under
    runs = [k for k in range(len(quiet)) if quiet[k]]
    return np.concatenate([a[k * n : (k + 1) * n] for k in runs]) if runs else a[:0]


def hits(a: np.ndarray, changes: list[float], t0: float) -> list[bool]:
    """For each change of the picture: does something strike with it?"""
    n = round(RATE * 0.02)
    b = np.diff(a, prepend=0.0)  # the treble, where a strike shows over a voice
    e = np.sqrt(np.mean(np.square(b[: len(b) // n * n].reshape(-1, n), dtype=np.float64), axis=1)) + 1e-7
    rise = np.maximum(0.0, np.diff(np.log(e), prepend=np.log(e[0])))
    strength = rise * e
    out = []
    usual = np.percentile(strength, 97)
    for t in changes:
        k = round((t - t0) / 0.02)
        if 4 <= k < len(e) - 6:
            out.append(bool(strength[k - 4 : k + 5].max() > 1.3 * usual and e[k - 4 : k + 6].max() > 1.6 * np.percentile(e, 85)))
    return out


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
    db = np.concatenate([d for _, d in parts])
    said = np.convolve(10 ** (db / 10), np.ones(8) / 8, "valid")  # over 0.4 s, as loudness is measured
    voice = float(10 * np.log10(np.mean(said[said >= np.percentile(said, 90) / 4])))
    low = float(np.percentile(db, 10))
    out: dict[str, tuple[Any, float, str]] = {}
    pause = np.concatenate([_pause(a, d, low + 2.0) for a, d in parts])
    flat = flatness(pause)
    under = voice - low
    if voice < -60:
        out["sound.music"] = (False, 0.9, "the video is silent")
    elif low <= SILENT or under >= 45:
        out["sound.music"] = (False, 0.95, "the pauses are quiet")
    elif flat <= TONAL:
        out["sound.music"] = (True, 0.95 if under < 38 else 0.6, f"{round(under)} dB under the voice")
        out["sound.under_db"] = (round(under, 1), 0.85 if 6 <= under < 38 else 0.4, "in the pauses of the voice")
    else:
        sure = min(1.0, (flat - TONAL) / (NOISE - TONAL))
        out["sound.music"] = (
            False,
            0.4 + 0.5 * sure,
            "there is sound in the pauses" + (", more like a room than music" if sure > 0.5 else ""),
        )
    if len(struck) >= 2:
        share = sum(struck) / len(struck)
        out["sound.hits"] = (
            share >= 0.5,
            max(share, 1 - share) * min(1.0, (len(struck) + 1) / 4),
            f"on {sum(struck)} of {len(struck)} changes",
        )
    else:
        out["sound.hits"] = (False, 0.4, "too few changes of the picture to tell")
    return out
