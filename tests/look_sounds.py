"""Made sounds with a known bed under a known voice, for `rushes.look.sound` (#1049).

Voices: syllables made here, and the speech of the sample take. Beds: rooms, a hum, a street (no music); pads, plucked notes, a
beat with a bass (music), made here; and the beds Rushes' own sound pack makes, by other code.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from .look_set import REPO, folder

SR = 48000


@dataclass(frozen=True)
class Sound:
    name: str
    voice: str  # syllables or speech
    bed: str
    under: float = 0.0  # dB under the voice
    hits: str = ""  # at the cuts: noise, thump; or "between" them
    seed: int = 1
    seconds: float = 24.0

    @property
    def music(self) -> bool:
        return self.bed in ("pad", "pluck", "beat", "piano", "calm-pad", "warm-keys", "upbeat-pulse", "focus-drone")

    @property
    def cuts(self) -> list[float]:
        return [2.2 + 2.9 * k for k in range(7)]


@lru_cache(maxsize=4)
def _speech(seconds: float) -> np.ndarray:
    take = REPO / "examples/sample-take/take.mp4"
    cmd = ["ffmpeg", "-v", "error", "-i", str(take), "-t", str(seconds), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    return np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.float32)


def _syllables(n: int, seed: int) -> np.ndarray:
    t = np.arange(n) / SR
    g = np.random.default_rng(seed)
    pitch = 115 + 25 * np.sin(2 * np.pi * 0.35 * t) + 12 * np.sin(2 * np.pi * 1.3 * t + seed)
    phase = 2 * np.pi * np.cumsum(pitch) / SR
    voice = sum(np.sin(k * phase) / k * (1 + 0.8 * np.sin(2 * np.pi * 2.1 * t + k)) for k in range(1, 22)) * 0.1
    hiss = np.diff(g.normal(0, 0.12, n + 1)) * (np.sin(2 * np.pi * 2.3 * t) > 0.93)
    return (voice * np.clip(np.sin(2 * np.pi * 3.7 * t), 0, 1) ** 0.6 + hiss) * (((t + 0.3 * seed) % 3.1) < 2.2)


def _bed(s: Sound, n: int) -> np.ndarray:
    g, t = np.random.default_rng(s.seed + 7), np.arange(n) / SR
    noise = g.normal(0, 1, n)

    def low(x: np.ndarray, k: int) -> np.ndarray:
        c = np.cumsum(np.concatenate([np.zeros(k), x]))
        return (c[k:] - c[:-k]) / k

    if s.bed == "room":
        return low(noise, 6) + 0.3 * low(noise[::-1], 60) * 5
    if s.bed == "street":
        slow = 1 + 0.6 * np.sin(2 * np.pi * 0.13 * t)
        return low(noise, 90) * 9 * slow + 0.25 * noise
    if s.bed == "hum":
        return sum(np.sin(2 * np.pi * 50 * k * t) / k for k in (1, 2, 3)) * 0.4 + 0.5 * low(noise, 4)
    if "-" in s.bed:  # made by Rushes' own sound pack
        from rushes.audio import soundpack

        got = np.asarray(soundpack.render(s.bed), dtype=np.float64)
        got = got.mean(axis=1) if got.ndim > 1 else got
        return np.tile(got, n // len(got) + 1)[:n]
    chords = [(220, 277.2, 329.6), (174.6, 220, 261.6), (196, 246.9, 293.7), (164.8, 207.7, 246.9)]
    out = np.zeros(n)
    beat = 0.5
    for k in range(int(s.seconds / beat)):
        a = round(k * beat * SR)
        m = min(n - a, round((2.0 if s.bed == "pad" else 0.9) * SR))
        u = np.arange(m) / SR
        c = chords[(k // 4 + s.seed) % 4]
        if s.bed == "pad" and k % 4 == 0:
            env = np.clip(u / 0.3, 0, 1) * np.clip((2.0 - u) / 0.3, 0, 1)
            out[a : a + m] += env * sum(np.sin(2 * np.pi * f * u) + 0.4 * np.sin(4 * np.pi * f * u) for f in c)
        elif s.bed == "pluck":
            f = c[(k * 2 + k // 3) % 3] * (2 if k % 3 == 0 else 1)
            out[a : a + m] += np.exp(-u / 0.35) * sum(np.sin(2 * np.pi * f * q * u) / q for q in range(1, 7))
        elif s.bed == "piano":
            for f in c if k % 2 == 0 else c[:1]:
                out[a : a + m] += np.exp(-u / 0.6) * sum(
                    np.sin(2 * np.pi * f * q * (1 + 4e-4 * q * q) * u) / q**1.4 for q in range(1, 9)
                )
        elif s.bed == "beat":
            out[a : a + m] += 0.9 * np.exp(-u / 0.25) * np.sin(2 * np.pi * c[0] / 2 * u)
            if k % 2 == 0:
                out[a : a + m] += 2.2 * np.exp(-u / 0.09) * np.sin(2 * np.pi * (55 * u + 6 * (1 - np.exp(-u / 0.03))))
            out[a : a + m] += 0.35 * np.exp(-u / 0.03) * np.diff(g.normal(0, 1, m + 1))
    return out


def loud(x: np.ndarray) -> float:
    """As loudness is measured: over 0.4 s, without what is far under the rest."""
    k = SR * 2 // 5
    e = np.mean(x[: len(x) // k * k].reshape(-1, k) ** 2, axis=1)
    e = e[e > 0]
    return float(np.sqrt(np.mean(e[e >= 0.1 * np.mean(e)])))


def make(s: Sound) -> np.ndarray:
    n = round(s.seconds * SR)
    voice = _speech(s.seconds)[:n].astype(np.float64) if s.voice == "speech" else _syllables(n, s.seed)
    voice = np.pad(voice, (0, n - len(voice)))
    voice = voice / loud(voice) * 0.12
    g = np.random.default_rng(s.seed)
    out = voice + g.normal(0, 10 ** (-72 / 20), n)
    if s.bed:
        bed = _bed(s, n)
        out += bed / loud(bed) * 0.12 * 10 ** (-s.under / 20)
    for c in s.cuts:
        a = round((c + (1.3 if s.hits == "between" else 0.0)) * SR)
        m = min(n - a, SR // 3)
        u = np.arange(m) / SR
        if s.hits in ("noise", "between"):
            out[a : a + m] += g.normal(0, 0.3, m) * np.exp(-u / 0.06)
        elif s.hits == "thump":
            out[a : a + m] += (
                0.55 * np.exp(-u / 0.08) * (np.sin(2 * np.pi * 70 * u) + 0.6 * np.sin(2 * np.pi * 900 * u) * np.exp(-u / 0.02))
            )
    return np.clip(out, -0.98, 0.98).astype(np.float32)


VERSION = 2


def file(s: Sound) -> Path:
    """The sound with a black picture, packed as a video's sound is."""
    import soundfile as sf

    out = folder() / f"sound-{s.name}-{VERSION}.mp4"
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        wav = out.with_suffix(".wav")
        sf.write(wav, make(s), SR)
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=black:s=64x36:r=5:d={s.seconds}", "-i", str(wav)]
        subprocess.run([*cmd, "-c:v", "libx264", "-c:a", "aac", "-b:a", "128k", "-shortest", str(out)], check=True)
        wav.unlink()
    return out


def _set(name: str, seed: int, beds: list[tuple[str, float]]) -> list[Sound]:
    out = []
    for v in ("syllables", "speech"):
        for k, (bed, under) in enumerate(beds):
            hits = ("", "noise", "thump", "between")[(k + seed) % 4]
            out.append(Sound(f"{name}-{v}-{k:02d}-{bed or 'quiet'}-{under:g}", v, bed, under, hits, seed + k))
    return out


TUNE = _set(
    "tune",
    1,
    [
        ("", 0),
        ("room", 28),
        ("room", 40),
        ("street", 24),
        ("hum", 30),
        ("pad", 14),
        ("pad", 26),
        ("pluck", 18),
        ("beat", 16),
        ("beat", 26),
    ],
)
FRESH = _set("fresh", 5, [("", 0), ("room", 22), ("room", 34), ("room-air", 28), ("street", 30), ("hum", 24), ("pad", 20), ("piano", 16), ("piano", 24), ("pluck", 24), ("beat", 21), ("calm-pad", 18), ("warm-keys", 22), ("upbeat-pulse", 15), ("focus-drone", 20)])  # fmt: skip


def judge(s: Sound) -> dict[str, tuple[bool, float, object, object]]:
    from rushes.look import sound
    from rushes.look.frames import Video

    got = sound.read(Video.open(file(s)), {"rhythm.cuts_per_min": {"changes": s.cuts}})
    out = {"sound.music": (got["sound.music"][0] == s.music, got["sound.music"][1], got["sound.music"][0], s.music)}
    if s.music and "sound.under_db" in got:
        v, sure, _ = got["sound.under_db"]
        out["sound.under_db"] = (abs(v - s.under) <= 4, sure, v, s.under)
    on = s.hits in ("noise", "thump")
    out["sound.hits"] = (got["sound.hits"][0] == on, got["sound.hits"][1], got["sound.hits"][0], on)
    return out
