"""Is the finished video in step with the recording? Measured, not taken from the plan (#1145).

Every step works on ``work/voice.wav`` and on the pictures ``ingest`` chose. A fault there (sound that starts later than the
picture, a hole in it, joined clips that drift) is the same in every one of them, so no check between two steps sees it.
Here the master is held against the person's own files: at a few places of the edit, the sound that is heard and the
movement that is seen are looked for in the recording, by the recording's own clock. The sound is compared as a wave, so
music, noise removal and a voice finish do not matter; the picture by how much changes from frame to frame, so its size, crop
and colours do not. What is not clearly found is "not measured" and never a fault.

Invariants:
- A video whose sound or picture is moved against the recording is found, by how much. Test: tests/test_recording_sync.py::test_a_moved_sound_or_picture_is_measured
- A picture counts as moved only when two places say by how much. Test: tests/test_recording_sync.py::test_one_chance_likeness_is_no_moved_picture
- Silence, a still picture and a recording that is gone are no fault. Test: tests/test_recording_sync.py::test_what_cannot_be_heard_or_seen_is_not_judged
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from . import sound_clock
from .media import cfr_filter
from .timeline import heard_pieces, video_offset_s

RATE = 8000  # Hz: enough for a voice
LOOKS = 6  # places in the edit where the sound is compared, from its start to its end; drift grows towards the end
PICTURES = 3  # and where the picture is: reading a large recording takes longer
LOOK_S = 4.0  # how much is compared at each place
LEAST_S = 1.5  # a shorter part of the edit says too little
SOUND_ROOM_S = 12.0  # the sound is looked for this far to each side
PICTURE_ROOM_S = 2.0
TOLERANCE_MS = 67.0  # two frames at 30 fps, as for the lips (``stages.qa.LIP_SYNC_TOLERANCE_MS``)
FINER_S = 0.015
SAME = 0.4  # how alike two stretches of sound are, 0..1, to be the same one (unrelated speech: 0.1; a finished mix: 0.8)
SAME_MOVES = 0.7
AS_GOOD = 0.9  # the planned place counts when it is nearly as alike as the best one: a repeated sound fits in many places
CLEARER = 1.25  # a place other than the planned one has to be this much more alike than all the rest
PITCH_HZ = 40.0
SMALL = (64, 36)


def _ffmpeg(*args: Any) -> bytes:
    cmd = ["ffmpeg", "-v", "error", "-nostdin", *map(str, args)]
    return subprocess.run(cmd, capture_output=True, check=False).stdout


def _sound(path: Path, start: float, seconds: float, track: int = 0) -> np.ndarray:
    """The sound from ``start`` (it may lie before the file) on, by its time stamps, silence where the file has none."""
    n, before = round(seconds * RATE), max(0.0, -start)
    cut = ["-ss", f"{max(0.0, start):.6f}", "-t", f"{max(0.0, seconds - before):.6f}", "-i", path]
    af = f"ashowinfo,aresample={RATE},aformat=sample_fmts=s16:channel_layouts=mono"
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-v", "info", *cut, "-map", f"0:a:{track}", "-af", af]
    done = subprocess.run([*map(str, cmd), "-f", "s16le", "-"], capture_output=True, check=False, env=sound_clock.quiet_env())
    got = np.frombuffer(done.stdout[: len(done.stdout) // 2 * 2], np.int16) / 32768.0
    # finer than the voice of the edit is laid, so that what is left over there is seen here
    return sound_clock.laid(got, RATE, sound_clock.steps(*sound_clock.frames(done.stderr), FINER_S), -before, n)


def _moves(path: Path, start: float, seconds: float, fps: float) -> np.ndarray:
    """How much of the picture changes from each frame to the next, at ``fps``, from ``start`` on (0 before the file)."""
    n, before = round(seconds * fps), max(0, round(-start * fps))
    w, h = SMALL
    raw = _ffmpeg(
        *("-ss", f"{max(0.0, start):.6f}", "-t", f"{max(0.0, seconds - before / fps):.6f}", "-i", path, "-map", "0:v:0", "-an"),
        *("-vf", f"{cfr_filter(fps)}:start_time=0,scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"),
    )
    seen = np.frombuffer(raw[: len(raw) // (w * h) * (w * h)], np.uint8).reshape(-1, h, w).astype(np.float64)
    out = np.zeros(n)
    steps = np.abs(np.diff(seen, axis=0)).mean(axis=(1, 2))[: max(0, n - before - 1)]
    out[before + 1 : before + 1 + len(steps)] = steps
    return out


def _place(part: np.ndarray, whole: np.ndarray, planned: int, slack: int, same: float) -> tuple[int, float] | None:
    """Where in ``whole`` ``part`` lies (samples from ``planned``) and how alike the two are there; None when it is nowhere."""
    from scipy.signal import correlate  # noqa: PLC0415

    part = part - part.mean()
    n, power = len(part), float((part**2).sum())
    if power <= 0 or len(whole) < n:
        return None
    sums = np.concatenate([[0.0], np.cumsum(whole)])
    squares = np.concatenate([[0.0], np.cumsum(whole**2)])
    there = np.maximum(squares[n:] - squares[:-n] - (sums[n:] - sums[:-n]) ** 2 / n, 0.0)
    alike = np.abs(correlate(whole, part, "valid")) / np.sqrt(np.maximum(there * power, 1e-4 * power * max(there.max(), 1e-12)))
    best = int(np.argmax(alike))
    a, b = max(0, planned - slack), min(len(alike), planned + slack + 1)
    if a < b and alike[near := a + int(np.argmax(alike[a:b]))] >= AS_GOOD * alike[best]:
        best = near
    elif max(alike[: max(0, best - slack)].max(initial=0.0), alike[best + slack + 1 :].max(initial=0.0)) * CLEARER > alike[best]:
        return None  # it fits in several places: nothing says which of them it is
    return (best - planned, float(alike[best])) if alike[best] >= same else None


def _flat(x: np.ndarray) -> np.ndarray:
    """A voice with its spectrum made level (``PITCH_HZ`` wide), 200 to 3400 Hz: a vowel is then no longer like every other
    vowel, and a finish that makes it brighter or warmer changes nothing."""
    if not len(x):
        return x
    from scipy.ndimage import uniform_filter1d  # noqa: PLC0415

    wave, hz = np.fft.rfft(x), np.fft.rfftfreq(len(x), 1 / RATE)
    level = uniform_filter1d(np.abs(wave), max(3, round(PITCH_HZ * len(x) / RATE)))
    wave = wave / np.maximum(level, 1e-3 * max(float(level.max()), 1e-12))
    wave[(hz < 200) | (hz > 3400)] = 0
    return np.fft.irfft(wave, len(x))


def _spread(rows: list, most: int) -> list:
    """At most ``most`` of ``rows``, the first and the last with them."""
    if len(rows) <= most:
        return rows
    return [rows[round(k * (len(rows) - 1) / (most - 1))] for k in range(most)]


def _confirmed(rows: list[dict], limit: float) -> list[dict]:
    """The places whose picture is off by the same amount as at another one. In a still screen a graphic of the video can look
    like the one change of the recording: that is another amount at every place, a picture out of step is not."""
    return [r for r in rows if any(q is not r and abs(q["picture_ms"] - r["picture_ms"]) <= limit for q in rows)]


def places(pieces: list[dict]) -> list[tuple[float, float, float, bool]]:
    """``(second of the edit, second of the take, how long, whether a picture is held there)`` for the places to look at, each inside one part of the edit
    and away from its ends, where fades and split joins are."""
    rows = []
    for p, h in zip(pieces, heard_pieces(pieces)):
        a = max(float(p["src0"]), float(h["src0"])) + 0.1
        b = min(float(p["src1"]), float(h["src1"])) - 0.1
        most = max(1, min(LOOKS, int((b - a) / LOOK_S)))  # a long part is looked at in more than one place
        for k in range(most):
            t0, t1 = a + (b - a) * k / most, a + (b - a) * (k + 1) / most
            seconds = min(LOOK_S, t1 - t0)
            if seconds >= LEAST_S:
                t = t0 + (t1 - t0 - seconds) / 2
                rows.append((float(p["out0"]) + t - float(p["src0"]), t, seconds, bool(p.get("hold"))))
    return rows


def own_file(ing: dict, take: Path, t: float, role: str) -> tuple[Path, float] | None:
    """The person's own file behind second ``t`` of the take for the sound (``sound``) or the picture (``main``), and the
    second of that file."""
    if role == "sound" and ing.get("audio_file"):
        return Path(ing["audio_file"]), t
    at = t + (video_offset_s(ing, "main") if role == "main" else 0.0)
    clips, files = ing.get("clips") or [], ing.get("clip_files") or []
    for i, c in enumerate(clips):
        if float(c["t0"]) <= at < float(c["t1"]):
            named = Path(files[i]) if i < len(files) else None
            path = named if named is not None and named.is_file() else Path(take) / str(c["file"])
            return path, at - float(c["t0"])
    return None if clips else (Path(ing["main"]), at)


def measure(master: Path, fps: float, head: float, pieces: list[dict], ing: dict, take: Path) -> dict:
    """``{status, tolerance_ms, places: [{t, file, at, sound_ms, picture_ms}], wrong}``. ``head``: seconds in front of the
    edit. Positive: later in the video than in the recording."""
    rows = []
    looked = _spread(places(pieces), LOOKS)
    pictures = {id(x) for x in _spread([x for x in looked if not x[3]], PICTURES)}
    track = int((ing.get("audio_track") or {}).get("index") or 0)
    for x in looked:
        out, t, seconds, _held = x
        row: dict[str, Any] = {"t": round(out + head, 3), "sound_ms": None, "picture_ms": None}
        own = own_file(ing, take, t, "sound")
        if own and own[0].is_file():
            row |= {"file": own[0].name, "at": round(own[1], 3)}
            heard = _sound(master, out + head, seconds)
            if float(np.abs(heard).max(initial=0.0)) > 0.003:  # -50 dBFS
                field = _sound(own[0], own[1] - SOUND_ROOM_S, seconds + 2 * SOUND_ROOM_S, track)
                slack = round(TOLERANCE_MS / 1000 * RATE)
                if found := _place(_flat(heard), _flat(field), round(SOUND_ROOM_S * RATE), slack, SAME):
                    row |= {"sound_ms": round(-found[0] * 1000 / RATE, 1), "sound_alike": round(found[1], 2)}
        own = own_file(ing, take, t, "main") if id(x) in pictures else None
        if own and own[0].is_file():
            wide = np.ones(max(1, round(fps / 8)))  # frames shown twice or left out by another rate are no movement
            seen = np.convolve(_moves(master, out + head, seconds, fps), wide, "same")
            if float(seen.std()) > 0.05 * len(wide):
                field = np.convolve(_moves(own[0], own[1] - PICTURE_ROOM_S, seconds + 2 * PICTURE_ROOM_S, fps), wide, "same")
                slack = max(1, round(TOLERANCE_MS / 1000 * fps))
                edge = len(wide)  # what the smoothing did not fill at both ends
                part = seen[edge : len(seen) - edge]
                if found := _place(part, field, round(PICTURE_ROOM_S * fps) + edge, slack, SAME_MOVES):
                    row |= {"picture_ms": round(-found[0] * 1000 / fps, 1), "picture_alike": round(found[1], 2)}
        rows.append(row)
    limit = max(TOLERANCE_MS, 1500.0 / fps)  # a slow picture cannot be told more exactly than its frames
    off = lambda r, k: r[k] is not None and abs(r[k]) > (limit if k == "picture_ms" else TOLERANCE_MS)  # noqa: E731
    moved = _confirmed([r for r in rows if off(r, "picture_ms")], limit)
    wrong = [r for r in rows if off(r, "sound_ms") or r in moved]
    known = sum(r["sound_ms"] is not None or r["picture_ms"] is not None for r in rows)
    return {
        "status": "measured" if known else "not checked",
        "tolerance_ms": TOLERANCE_MS,
        "sounds_measured": sum(r["sound_ms"] is not None for r in rows),
        "pictures_measured": sum(r["picture_ms"] is not None for r in rows),
        "places": rows,
        "wrong": wrong,
    }
