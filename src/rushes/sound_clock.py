"""The sound of a recording on the recording's own clock, so that a word stays with its picture.

A decoder gives samples one after the other. The file says when each packet of them belongs, and the two part when the
sound starts after the picture, when a recorder or a damaged card left a piece out, or when a sound card runs a little
slower than the clock of the computer. Every player goes by the file's times; so does everything that listens here.

Invariants:
- Sound that starts late, or lacks a piece, stays with its picture. Test: tests/test_hard_sync.py::test_the_sound_stays_with_its_picture
- A clock that only shakes moves nothing. Test: tests/test_hard_sound.py::test_no_word_is_cut_where_only_the_clock_of_a_recorder_shakes
- An ordinary recording is decoded sample for sample as before. Test: tests/test_hard_sync.py::test_an_ordinary_recording_is_left_as_it_is
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryFile

import numpy as np
import soundfile as sf

from .media import audio_streams, probe
from .util import run, stderr_of

VOICE = ("-ar", "48000", "-c:a", "pcm_f32le")
HOLE_S = 0.015  # less than one packet of any codec
DRIFT_S = 0.03  # sound that ends up this far from its picture, a little more with every packet, is stretched
REAL_DRIFT = 0.005  # share: the clocks of two devices differ by a tenth of this
STEADY_S = 0.01  # ... when its clock goes evenly: a clock that shakes more than this says nothing
_ROW = re.compile(r" pts_time:(\S+) .*? rate:(\d+) nb_samples:(\d+)")
_ERROR = re.compile(r"\[(?:error|fatal|panic)\] ")


@dataclass
class Clock:
    """How the samples of a sound lie on the clock of its file (seconds)."""

    late: float = 0.0  # the sound starts this much after the file does
    holes: list[tuple[float, float]] = field(default_factory=list)  # (when, on the file's clock; how much is missing)
    drift: float = 0.0  # what the clock gains over the whole sound besides, a little with every packet
    odd: bool = False  # ... so much that no two clocks differ like that: the times of the packets are not to be believed


def read_clock(lines: Iterable[str]) -> Clock:
    """What ffmpeg's ``ashowinfo`` says of every decoded packet. A hole moves the file's clock away from the samples for
    good. A packet that comes late, or a clock that shakes, is caught up with, so only what is still there at every later
    packet counts, and never more is found than that adds up to."""
    rows = [m.groups() for ln in lines if (m := _ROW.search(ln))]
    if not rows:
        return Clock()
    pts, rate, n = (np.array([x.replace("NOPTS", "nan") for x in c], np.float64) for c in zip(*rows))
    late = max(0.0, float(pts[0])) if np.isfinite(pts[0]) else 0.0
    if len(rows) < 4 or not np.isfinite(pts).all():
        return Clock(late)
    played = np.concatenate([[0.0], np.cumsum(n / rate)[:-1]])  # when each packet comes in the samples alone
    gained = pts - pts[0] - played
    lag = min(12, len(gained) // 2)
    apart = gained[lag:] - gained[:-lag]  # its low values: stretches without a hole in them
    low, mid, high = np.quantile(apart, (0.02, 0.05, 0.1))
    shake = float(high - low)
    even = float(mid) / lag if shake < 0.002 and abs(mid) / lag < 0.002 * float(np.median(n / rate)) else 0.0
    behind = gained - even * np.arange(len(gained))
    rise = np.diff(np.minimum.accumulate(behind[::-1])[::-1])
    if shake >= 0.002:
        rise[-48:] = 0  # too close to the end to tell
    found, filled, steps = [], 0.0, np.zeros(len(gained))
    for k in np.flatnonzero(rise >= max(HOLE_S, 2 * shake)).tolist():
        found.append((late + float(played[k + 1]) + filled, float(rise[k])))
        filled += float(rise[k])
        steps[k + 1 :] += rise[k]
    at = np.arange(len(gained)) - (len(gained) - 1) / 2
    left = gained - steps
    slope = float(at @ (left - left.mean()) / (at @ at))
    uneven = float(np.abs(left - left.mean() - slope * at).max())
    drift, whole = slope * len(gained), float(played[-1] + n[-1] / rate[-1])
    if abs(drift) < DRIFT_S or uneven >= STEADY_S:
        return Clock(late, found)
    return Clock(late, found, drift, odd=abs(drift) > REAL_DRIFT * whole)


def sound_holes(src: Path, track: int) -> Clock:
    """The clock of an audio stream, without keeping its sound."""
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-nostdin",
        "-i",
        src,
        "-map",
        f"0:a:{track}",
        "-af",
        "ashowinfo",
        "-f",
        "null",
        "-",
    ]
    return _from_the_start(read_clock(stderr_of(cmd).splitlines()), src, track)[0]


def _from_the_start(clock: Clock, src: Path, track: int) -> tuple[Clock, float]:
    """``clock``, counted from the start of the file, and how much was missing: in a camcorder's file ffmpeg counts every
    stream it reads alone from its own start."""
    pr = probe(src)
    zero = (pr.get("format") or {}).get("start_time") or 0.0
    more = float(audio_streams(pr)[track].get("start_time") or zero) - float(zero) - clock.late
    if more <= 0.005:
        return clock, 0.0
    return Clock(clock.late + more, [(t + more, s) for t, s in clock.holes], clock.drift, clock.odd), more


def on_clock(mono: Sequence[str]) -> list[str]:
    """The output options ``mono`` (`media.mono_args`) for a short piece of a recording (``-ss``, ``-t``): what is missing
    at its start or inside it is silence."""
    side = "".join(f"{x}," for x in mono if x.startswith("pan="))
    return ["-af", f"{side}aresample=async=1:first_pts=0", "-ac", "1"]


def decode(
    src: Path, track: int, mono: Sequence[str], outs: Sequence[tuple[Path, Sequence[str]]], mixed: str = ""
) -> tuple[Clock, str]:
    """Write an audio stream of ``src`` as one channel on the file's clock, silence where it holds nothing, to every
    ``(file, output options)`` of ``outs``, and return its clock and what the decoder said of errors. ``mono``:
    `media.mono_args`; ``mixed``: a filter for how several channels are mixed. Raises ``CalledProcessError`` when ffmpeg
    gives up."""
    side = "".join(f",{x}" for x in (*(x for x in mono if x.startswith("pan=")), mixed) if x)
    clock, said = _decode(src, track, f"ashowinfo{side}", outs)
    clock, more = _from_the_start(clock, src, track)
    if clock.drift and not clock.odd:  # ffmpeg stretches the samples to the times of their packets, and fills the holes
        _decode(src, track, f"aresample=async=1000:min_hard_comp={HOLE_S}:first_pts=0{side}", outs)
        silent = [(0.0, more)]
    else:
        silent = [(0.0, clock.late), *clock.holes]
    for wav, _ in outs:
        fill_holes(wav, [(t, s) for t, s in silent if s > 0])
    return clock, said


def _decode(src: Path, track: int, how: str, outs: Sequence[tuple[Path, Sequence[str]]]) -> tuple[Clock, str]:
    cmd: list[object] = ["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-loglevel", "level+info", "-y", "-i", src]
    for wav, options in outs:
        cmd += ["-map", f"0:a:{track}", "-af", how, "-ac", "1", *options, wav]
        how = how.replace("ashowinfo", "anull")  # one of them tells the times
    with TemporaryFile() as told:
        try:
            run(cmd, stderr=told)
        except subprocess.CalledProcessError as e:
            told.seek(0)
            e.stderr = "\n".join(_errors(ln.decode("utf-8", "replace") for ln in told))
            raise
        told.seek(0)
        errors: list[str] = []
        clock = read_clock(_watch((ln.decode("utf-8", "replace") for ln in told), errors))
    return clock, "\n".join(errors)


def _errors(lines: Iterable[str]) -> list[str]:
    return [_ERROR.sub("", ln.strip()) for ln in lines if _ERROR.search(ln)]


def _watch(lines: Iterable[str], errors: list[str]) -> Iterable[str]:
    for ln in lines:
        errors += _errors([ln])
        yield ln


def fill_holes(wav: Path, holes: list[tuple[float, float]]) -> None:
    """Put silence into ``wav`` where nothing was found (`Clock.holes`), so that what follows stays at its time."""
    if not holes:
        return
    whole = wav.with_name(f".{wav.stem}.whole.wav")
    kind = "int16" if sf.info(wav).subtype == "PCM_16" else "float32"
    try:
        with sf.SoundFile(wav) as f, sf.SoundFile(whole, "w", f.samplerate, f.channels, f.subtype, format="WAV") as out:

            def copy(left: int) -> None:
                while left > 0 and len(block := f.read(min(left, 1 << 20), dtype=kind)):
                    out.write(block)
                    left -= len(block)

            for t, seconds in holes:
                copy(round(t * f.samplerate) - out.tell())
                missing = round(seconds * f.samplerate)
                for _ in range(0, missing, 1 << 20):  # a recorder can have paused for hours
                    out.write(np.zeros(min(missing, 1 << 20), kind))
                    missing -= 1 << 20
            copy(f.frames)
        os.replace(whole, wav)
    finally:
        whole.unlink(missing_ok=True)
