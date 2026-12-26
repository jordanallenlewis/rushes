"""ffprobe / ffmpeg helpers. ffmpeg is always an external program (never linked), whatever its build licence.

Invariants:
- Sound that starts late, or lacks a piece, stays with its picture. Test: tests/test_hard_sync.py::test_the_sound_stays_with_its_picture
- A clock that only shakes moves nothing. Test: tests/test_hard_sound.py::test_no_word_is_cut_where_only_the_clock_of_a_recorder_shakes
- An ordinary recording is decoded sample for sample as before. Test: tests/test_hard_sync.py::test_an_ordinary_recording_is_left_as_it_is
"""

from __future__ import annotations

import functools
import json
import math
import os
import re
import struct
import subprocess
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any, BinaryIO

from .contract import RushesError, readable_name
from .util import out, run, stderr_of

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mts", ".mxf"}
AUDIO_EXT = {".wav", ".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus"}


# ffmpeg/ffprobe options for an input that may come from another machine (the worker's engines): only the containers
# above and those of older cameras. ffmpeg goes by content, not by name, so without this a sent HLS, DASH or concat list
# is followed to the files it names. Each format here reads nothing but its own file; a list format never goes in.
MEDIA_INPUT = ("-format_whitelist", "mov,matroska,avi,mpegts,mxf,mpeg,dv,asf,flv,wav,flac,mp3,aac,ogg")


class Unreadable(RushesError, ValueError):
    """A file that is no recording, or no longer a whole one. A ``ValueError`` too: whoever looks through many files goes
    on with the next one."""


def _unreadable(p: str | Path) -> Unreadable:
    """What a person is told of a file ffprobe cannot open."""
    path, name = Path(p), readable_name(Path(p).name)
    fix = "copy the file again from the camera, the card or the computer it came from, then run again"
    try:
        empty = path.stat().st_size == 0
        with open(path, "rb"):
            pass
    except FileNotFoundError:
        why, fix = f"{name} is not there any more", "put it back, then run again"
    except OSError as e:
        why, fix = f"{name} cannot be read ({e.strerror})", "check the disk and the permissions of the file, then run again"
    else:
        if "_rushes" in path.parts:  # one of our own files, left behind by a run that was stopped or a full disk
            fix = "run again with --force"
        if empty:
            why = f"{name} is empty"
        else:
            why = f"{name} cannot be opened: it is damaged, cut off or not a recording"
    return Unreadable("bad_input", why, file=str(p), fix=fix)


def probe(p: str | Path, *options: str) -> dict:
    """What ffprobe says of a file; `Unreadable` when it is damaged, empty or no recording at all."""
    try:
        pr = json.loads(out(["ffprobe", "-v", "error", *options, "-show_streams", "-show_format", "-of", "json", p]))
    except (subprocess.CalledProcessError, ValueError) as e:
        raise _unreadable(p) from e
    return pr


CUT_OFF_S = 1.0  # less than this missing at the end is a container's rounding


def _last_moment(p: str | Path, since: float | None = None, kinds: tuple[str, ...] = ("video", "audio")) -> float | None:
    """When the last picture or sound that is really in a file ends, on the file's clock; ``since``: look only from there
    on, which is quick where the file has an index."""
    part = ["-read_intervals", f"{since:.3f}%"] if since is not None else []
    show = ["-show_entries", "packet=codec_type,pts_time,dts_time,duration_time", "-of", "compact=p=0"]
    last = None
    with subprocess.Popen(
        ["ffprobe", "-v", "error", *part, *show, str(p)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace",
    ) as proc:  # fmt: skip
        for line in proc.stdout or ():
            k = dict(x.split("=", 1) for x in line.strip().split("|") if "=" in x)
            at, lasts = (k.get(x, "N/A") for x in ("pts_time", "duration_time"))
            at = k.get("dts_time", "N/A") if at == "N/A" else at
            if k.get("codec_type") in kinds and at != "N/A":
                last = max(last or 0.0, float(at) + (0.0 if lasts == "N/A" else float(lasts)))
    return last


def _shorter_than_written(p: Path) -> float | None:
    """The share of a WAV or AVI file that is there, by the size in its first bytes; None when it is whole or does not say.
    ffprobe takes the length of a cut-off one from what is left, and says nothing."""
    try:
        with open(p, "rb") as f:
            head = f.read(8)
        size = p.stat().st_size
    except OSError:
        return None
    says = int.from_bytes(head[4:8], "little") + 8
    # a recorder that was switched off, or a program that wrote into a pipe, leaves nothing or one of the largest numbers
    if head[:4] != b"RIFF" or says <= 8 or says >= 0xFFFF0000 or 0x7FFF0000 <= says <= 0x80010000:
        return None
    return size / says if size < says else None


def check_whole(p: str | Path, pr: dict) -> None:
    """`Unreadable` when the end of a file is missing. A copy that stopped keeps the length of the whole recording in its
    first bytes, and every step would wait for pictures that are not there. Reads the last second; all of the file only
    when that does not find an end."""
    streams = [s for s in (video_stream(pr), *audio_streams(pr)) if s]
    known = [float(s["duration"]) + float(s.get("start_time") or 0.0) for s in streams if s.get("duration") not in (None, "N/A")]
    zero = float((pr.get("format") or {}).get("start_time") or 0.0)
    try:  # a file that names only its own length counts it from its first moment, or from zero: the shorter reading
        says = max(known) if known else float(pr["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        return  # a recorder that was switched off writes no length: what is there is all there is
    whole = says - (zero if known else 0.0)
    if share := _shorter_than_written(Path(p)):
        there, whole = whole, whole / share
        if whole - there < CUT_OFF_S:
            return
    else:
        if whole < 2 * CUT_OFF_S:
            return
        kinds = ("video", "audio") if known else ("video", "audio", "subtitle", "data")  # the file's length counts them all
        end = _last_moment(p, max(zero, says - CUT_OFF_S), kinds)
        if end is None or end < says - CUT_OFF_S:
            end = _last_moment(p, None, kinds)
        if (end is not None and end >= says - CUT_OFF_S) or _only_estimated(p):
            return
        there = max(0.0, (end or zero) - zero)
    raise Unreadable(
        "bad_input",
        f"{readable_name(Path(p).name)} is cut off: only {there:.0f} of its {whole:.0f} s are there",
        file=str(p),
        fix="copy the file again from the camera, the card or the computer it came from, then run again; if there is no whole "
        "copy, save what is there as a new file: ffmpeg -i old.mp4 -c copy new.mp4",
    )


def _only_estimated(p: str | Path) -> bool:
    """Whether the length of a file is a guess from its first seconds (an MP3 or AAC file without a header says none)."""
    return "Estimating duration" in stderr_of(["ffprobe", "-v", "warning", str(p)])


def probe_media(p: str | Path) -> dict:
    """`probe` for a file that may come from another machine: refuses everything outside `MEDIA_INPUT`."""
    return probe(p, *MEDIA_INPUT)


def format_duration(pr: dict, p: str | Path) -> float:
    """The container duration from an ffprobe result, else the time of the last picture or sound in the file, or a
    ``bad_input`` error naming the file when there is none."""
    raw = (pr.get("format") or {}).get("duration")
    try:
        return float(raw)
    except (TypeError, ValueError):
        # a recorder that was switched off writes no length: the file ends with its last picture or sound
        if (end := _last_moment(p)) is not None:
            return end - float((pr.get("format") or {}).get("start_time") or 0.0)
        raise RushesError(
            "bad_input",
            f"{Path(p).name}: ffprobe reports no duration (the file is truncated, still being written, or not a media file)",
            file=str(p),
            fix="re-export or re-copy the file once it is complete, then run again",
        ) from None


def duration(p: str | Path) -> float:
    return format_duration(probe(p), p)


def video_stream(pr: dict) -> dict | None:
    return next(
        (s for s in pr["streams"] if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None
    )


def picture_end(pr: dict, path: str | Path | None = None) -> float | None:
    """Seconds from the file's start (what a decode counts from) to the end of its picture: the video stream's start
    plus its duration. None when the container does not say (the picture is then taken to run as long as the file).

    With ``path`` the last picture itself is asked (`last_picture`), because the container may say too much: Matroska
    keeps no length per stream (ffprobe answers with the file's, which the sound runs on to), and a screen recorder
    writes a last picture and then nothing for as long as nothing changes. A picture that starts more than a frame and a
    half before the said end ends there."""
    vs = video_stream(pr)
    if vs is None:
        return None
    file_start = _seconds((pr.get("format") or {}).get("start_time")) or 0.0
    said = _seconds(vs.get("duration"))
    if said is not None:
        said = round(max(0.0, (_seconds(vs.get("start_time")) or 0.0) - file_start) + said, 6)
    last = last_picture(path, pr) if path is not None else None
    if last is None:
        return said
    frame = 1.0 / max(_rate(vs.get("r_frame_rate")), fps_of(vs))
    end = round(max(0.0, last - file_start) + frame, 6)
    return said if said is not None and said - end <= 0.5 * frame else end


TAIL_READ_S = 10.0  # the last pictures are looked for in this much of the file's end (and back to the keyframe before)


def last_picture(path: str | Path, pr: dict) -> float | None:
    """The time stamp (seconds, as the container counts) of the last picture in the file, from its packets without a
    decode; None when it cannot be told."""
    fmt = pr.get("format") or {}
    length = _seconds(fmt.get("duration"))
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0"]
    at = (_seconds(fmt.get("start_time")) or 0.0) + (length or 0.0) - TAIL_READ_S
    for part in ([["-read_intervals", f"{at:.3f}%"]] if length and at > 0 else []) + [[]]:
        try:
            raw = out([*cmd, *part, path])
        except (OSError, subprocess.CalledProcessError):
            return None
        times = [t for line in raw.splitlines() if (t := _seconds(line.strip().strip(","))) is not None]
        if times:
            return max(times)
    return None


def _seconds(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


LEAST_S = 0.5  # shorter than this nothing can be cut, and no loudness can be measured


def picture_seconds(pr: dict) -> float:
    """How long the picture of a file runs, as far as it says."""
    vs = video_stream(pr) or {}
    tagged = str((vs.get("tags") or {}).get("DURATION") or "").split(":")  # Matroska: when it ends
    try:
        if len(tagged) == 3:
            return int(tagged[0]) * 3600 + int(tagged[1]) * 60 + float(tagged[2]) - float(vs.get("start_time") or 0.0)
        if vs.get("duration") not in (None, "N/A"):
            return float(vs["duration"])
        return float(pr["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        return math.inf  # it does not say


def check_moves(p: str | Path, pr: dict) -> None:
    """A ``bad_input`` error when a file holds one picture, or so few that there is no video to edit."""
    show = ["-select_streams", "v:0", "-read_intervals", "%+#2", "-show_entries", "packet=codec_type", "-of", "csv=p=0"]
    first = run(["ffprobe", "-v", "error", *show, str(p)], capture_output=True, check=False).stdout.split()
    if len(first) == 1:  # however long it stands
        why = "holds only one picture, so there is no video to edit"
    elif (seconds := picture_seconds(pr)) < LEAST_S:
        why = f"lasts only {seconds:.2f} s, which is too short to edit"
    else:
        return
    raise RushesError(
        "bad_input",
        f"{readable_name(Path(p).name)} {why}",
        file=str(p),
        fix="choose the recording itself; for a sound recording with one picture, first save it as a video that shows the "
        "picture all the time",
    )


def audio_streams(pr: dict) -> list[dict]:
    return [s for s in pr["streams"] if s.get("codec_type") == "audio"]


CANCELS = 0.3  # a voice this much quieter in a mono mix than in one of its two channels (about 10 dB) is lost in it
VOICE_BAND = (300.0, 3400.0)  # Hz: what makes a voice understood; under it lies the hum of a cable


def lone_channel(blocks: Iterable[Any], rate: int = 8000) -> int | None:
    """The channel to listen to alone when the voice in the two channels of a recording cancels itself out in a mono mix,
    else None. A cable or an adapter that turns one side upside down does that: each side alone sounds right, their sum is
    silence. Hum can lie upside down in one channel too, and there the mix is the cure: so only what comes and goes in the
    band of speech counts. ``blocks``: arrays of samples, two columns."""
    import numpy as np  # noqa: PLC0415
    from scipy.signal import butter, sosfilt  # noqa: PLC0415

    band = butter(4, [VOICE_BAND[0], min(VOICE_BAND[1], 0.45 * rate)], "bandpass", fs=rate, output="sos")
    band = band.astype(np.float32)
    state, hop = np.zeros((len(band), 2, 2), np.float32), rate // 40
    rest, levels = np.zeros((0, 2), np.float32), []
    for x in blocks:
        x = np.asarray(x, np.float32)
        x = np.where(np.abs(x) <= 4, x, np.float32(0))  # louder than a recording can be: a damaged packet, not a voice
        y, state = sosfilt(band, x, axis=0, zi=state)
        y = np.concatenate([rest, y])
        n = len(y) // hop
        z = y[: n * hop].reshape(n, hop, 2)
        both = np.einsum("nhc,nhd->ncd", z, z) / hop  # the power of each side, and what they have in common
        levels.append(np.stack([both[:, 0, 0], both[:, 1, 1], (both[:, 0, 0] + both[:, 1, 1] + 2 * both[:, 0, 1]) / 4], axis=1))
        rest = y[n * hop :]
    level = np.maximum(np.concatenate(levels), 0).astype(np.float64) if levels else np.zeros((0, 3))
    if not len(level):
        return None
    steady = 2 * np.quantile(level, 0.1, axis=0)  # what is there between the words as well
    spoken, whole = np.maximum(level - steady, 0).mean(axis=0), level.mean(axis=0)
    left, right, mixed = np.sqrt(spoken if spoken.max() > 0.05 * whole.max() else whole)  # all of it, where nothing pauses
    if mixed >= CANCELS * max(left, right):
        return None
    return int(right > left)


def mono_args(p: str | Path, track: int = 0) -> list[str]:
    """ffmpeg output options that turn audio stream ``track`` of ``p`` into one channel: the plain mix, or one side alone
    where the mix would be silent (`lone_channel`)."""
    k = one_side(p, track)
    return ["-ac", "1"] if k is None else ["-af", f"pan=mono|c0=c{k}"]


def one_side(p: str | Path, track: int = 0) -> int | None:
    """`lone_channel` of a file's audio stream. Only a stereo stream is listened to, at a low rate, and once per file."""
    try:
        st = Path(p).stat()
    except OSError:
        return None
    return _one_side(str(p), track, st.st_size, st.st_mtime_ns)


@functools.lru_cache(maxsize=256)
def _one_side(p: str, track: int, _size: int, _mtime: int) -> int | None:
    import numpy as np  # noqa: PLC0415

    look = ["ffprobe", "-v", "error", "-select_streams", f"a:{track}", "-show_entries", "stream=channels", "-of", "csv=p=0"]
    r = subprocess.run([*look, str(p)], capture_output=True, check=False)
    if r.stdout.split()[:1] != [b"2"]:
        return None
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(p), "-map", f"0:a:{track}", "-ar", "8000", "-f", "f32le", "-"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        out = proc.stdout
        assert out is not None

        def blocks() -> Iterator[Any]:
            while data := out.read(1 << 20):
                yield np.frombuffer(data[: len(data) // 8 * 8], "<f4").reshape(-1, 2)

        return lone_channel(blocks())


# ---- the sound of a recording on the recording's own clock, so that a word stays with its picture. A decoder gives samples
# one after the other. The file says when each packet of them belongs, and the two part when the sound starts after the
# picture, when a recorder or a damaged card left a piece out, or when a sound card runs a little slower than the clock of
# the computer. Every player goes by the file's times; so does everything that listens to a recording here.
VOICE = ("-ar", "48000", "-c:a", "pcm_f32le")
HOLE_S = 0.015  # less than one packet of any codec
DRIFT_S = 0.03  # sound that ends up this far from its picture, a little more with every packet, is stretched
REAL_DRIFT = 0.015  # share: two clocks differ by far less, but many small gaps add up to this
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
    import numpy as np  # noqa: PLC0415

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
    low, high = np.quantile(apart, (0.02, 0.1))
    shake = float(high - low)
    step = np.diff(gained)
    even = float(step[np.abs(step) < HOLE_S / 2].mean()) if (np.abs(step) < HOLE_S / 2).any() else 0.0  # another clock
    if shake >= 0.002 or abs(even) >= 0.002 * float(np.median(n / rate)):
        even = 0.0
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


def sound_holes(src: Path, track: int, pr: dict | None = None) -> Clock:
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
    return _from_the_start(read_clock(stderr_of(cmd).splitlines()), src, track, pr)[0]


def _from_the_start(clock: Clock, src: Path, track: int, pr: dict | None = None) -> tuple[Clock, float]:
    """``clock``, counted from the start of the file, and how much was missing: in a camcorder's file ffmpeg counts every
    stream it reads alone from its own start."""
    pr = pr or probe(src)
    zero = (pr.get("format") or {}).get("start_time") or 0.0
    more = float(audio_streams(pr)[track].get("start_time") or zero) - float(zero) - clock.late
    if more <= 0.005:
        return clock, 0.0
    return Clock(clock.late + more, [(t + more, s) for t, s in clock.holes], clock.drift, clock.odd), more


def on_clock(mono: Sequence[str]) -> list[str]:
    """The output options ``mono`` (`mono_args`) for a short piece of a recording (``-ss``, ``-t``): what is missing
    at its start or inside it is silence."""
    side = "".join(f"{x}," for x in mono if x.startswith("pan="))
    return ["-af", f"{side}aresample=async=1:first_pts=0", "-ac", "1"]


def sound_on_clock(
    src: Path, track: int, mono: Sequence[str], outs: Sequence[tuple[Path, Sequence[str]]], mixed: str = ""
) -> tuple[Clock, str]:
    """Write an audio stream of ``src`` as one channel on the file's clock, silence where it holds nothing, to every
    ``(file, output options)`` of ``outs``, and return its clock and what the decoder said of errors. ``mono``:
    `mono_args`; ``mixed``: a filter for how several channels are mixed. Raises ``CalledProcessError`` when ffmpeg
    gives up."""
    side = "".join(f",{x}" for x in (*(x for x in mono if x.startswith("pan=")), mixed) if x)
    clock, said = _sound_decode(src, track, f"ashowinfo{side}", outs)
    clock, more = _from_the_start(clock, src, track)
    if clock.drift and not clock.odd:  # ffmpeg stretches the samples to the times of their packets, and fills the holes
        _sound_decode(src, track, f"aresample=async=1000:min_hard_comp={HOLE_S}:first_pts=0{side}", outs)
        silent = [(0.0, more)]
    else:
        silent = [(0.0, clock.late), *clock.holes]
    for wav, _ in outs:
        fill_holes(wav, [(t, s) for t, s in silent if s > 0])
    return clock, said


def _sound_decode(src: Path, track: int, how: str, outs: Sequence[tuple[Path, Sequence[str]]]) -> tuple[Clock, str]:
    cmd: list[object] = ["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-v", "level+info", "-y", "-i", src]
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
    import numpy as np  # noqa: PLC0415
    import soundfile as sf  # noqa: PLC0415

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


def fps_of(stream: dict) -> float:
    r = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "30/1"
    try:
        f = float(Fraction(r))
    except (ZeroDivisionError, ValueError):
        f = 0.0
    return f if f > 0 else 30.0


SLOWEST_FPS = 14.5  # a slower picture cannot carry captions, cuts and moves: one frame is longer than a word is off
SMOOTH_FPS = 24.0


def edit_fps(stream: dict, asked: float = 0.0) -> float:
    """The constant rate a recording is edited at: its own, or, for a very slow one (a time-lapse, a screen recorder that
    only writes changes, a webcam in the dark), the first whole multiple of it that reaches ``SMOOTH_FPS``. Its pictures
    are then shown several frames long and nothing else changes; cuts and captions stay exact. Somebody who ``asked`` for a slow film (``render.fps``) gets the
    recording as it is."""
    fps = fps_of(stream)
    return fps if fps >= SLOWEST_FPS or 0 < asked < SLOWEST_FPS else fps * math.ceil(SMOOTH_FPS / fps - 1e-6)


def _rate(r: str | None) -> float:
    try:
        return float(Fraction(r or "0/1"))
    except (ZeroDivisionError, ValueError):
        return 0.0


REORDER_MAX = 16  # frames a codec may hold back to show them later


def detect_vfr(path: str | Path, stream: dict | None = None, packets: int = 300, spread: float = 0.1) -> tuple[bool, dict]:
    """Variable frame rate? True when the container rate (r_frame_rate) and the average rate disagree by more than 1 %,
    or when frame durations over the first ``packets`` frames spread by more than ``spread`` of their median
    (less one timebase tick of rounding). Returns the verdict and the evidence."""
    vs = stream if stream is not None else video_stream(probe(path))
    if vs is None:
        return False, {}
    r, avg = _rate(vs.get("r_frame_rate")), _rate(vs.get("avg_frame_rate"))
    raw = out(
        [
            *("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,dts_time"),
            *("-of", "csv=p=0", "-read_intervals", f"%+#{packets}", path),
        ]
    )
    rows = [[float(x) if re.fullmatch(r"-?[\d.]+", x) else None for x in s.strip(",").split(",")] for s in raw.split()]
    pts = sorted(r[0] for r in rows if r and r[0] is not None)
    if len(rows) >= packets:  # cut off among frames stored out of their order: later ones are shown between the last of these
        stored = [r[1] for r in rows if len(r) > 1 and r[1] is not None]
        pts = [t for t in pts if t <= max(stored)] if stored else pts[: -REORDER_MAX or None]
    d = sorted(b - a for a, b in zip(pts, pts[1:]) if b > a)
    med = d[len(d) // 2] if d else 0.0
    tick = _rate(vs.get("time_base"))  # one timebase tick of rounding is not variation (1 ms in Matroska)
    jitter = max(0.0, d[-1] - d[0] - tick) / med if med > 0 else 0.0
    rate_gap = abs(r - avg) / avg if r > 0 and avg > 0 else 0.0
    ev = {"r_frame_rate": round(r, 4), "avg_frame_rate": round(avg, 4), "duration_spread": round(jitter, 4)}
    return rate_gap > 0.01 or jitter > spread, ev


def count_frames(p: str | Path) -> int:
    """Video frames in a file, counted from packets (no decode): exact for intra-only FFV1 and for H.264/HEVC/AV1."""
    raw = out(
        [
            *("ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets"),
            *("-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", p),
        ]
    )
    return int(raw.strip().strip(",") or 0)


NTSC_BASES = (24, 30, 48, 60, 120, 240)  # n * 1000/1001 rates (23.976, 29.97, 47.952, 59.94, 119.88, 239.76)
SNAP = 0.001  # a float rate within 0.1 % of a standard rate is that rate


def fps_rational(fps: float) -> Fraction:
    """The exact rate behind a float frame rate: the nearest integer or NTSC rate (``n * 1000/1001``) when one lies
    within 0.1 % (29.97 and 29.97002997 -> 30000/1001, 23.976 -> 24000/1001, 25.0 -> 25/1), else the closest fraction
    with a denominator of at most 1001 (an averaged variable rate such as 26.89)."""
    if fps <= 0:
        return Fraction(fps).limit_denominator(1001)
    cands = [Fraction(round(fps))] + [Fraction(n * 1000, 1001) for n in NTSC_BASES]
    best = min((c for c in cands if c > 0), key=lambda c: abs(float(c) - fps))
    if abs(float(best) - fps) <= SNAP * fps:
        return best
    return Fraction(fps).limit_denominator(1001)


RATE_FIT = 0.01  # a clip's rate within this share of a whole step of the video's: at most one picture off in 100


def even_rates(clip: float, video: float) -> bool:
    """Whether a clip at ``clip`` fps plays in a video at ``video`` fps with every picture on screen equally long (or
    every n-th left out). 24 in 30 does not: each fourth picture is shown twice, and a slow move stutters (#1082)."""
    if clip <= 0 or video <= 0:
        return True
    n = max(clip, video) / min(clip, video)
    return abs(n / round(n) - 1) <= RATE_FIT


def play_rate(made: float, video: float) -> float:
    """The rate at which a generated clip made at ``made`` fps plays evenly in a video at ``video`` fps, as near to its own
    as that goes: 24 in 30 plays at 30, in 60 at 30 (each picture twice), 16 in 30 at 15."""
    if even_rates(made, video) or made > 1.5 * video:
        return made
    n = max(1, int(video / made + RATE_FIT))
    return video / n if video / n <= 1.5 * made else video / (n + 1)


def cfr_filter(fps: float) -> str:
    """The conform to constant frame rate, applied at the first decode that needs frames (render, picture stages).

    The rate is exact (``fps=30000/1001``), so the output timebase is one frame: after this filter a frame's PTS is
    its frame index, and ``trim=start_pts=a:end_pts=b`` cuts frames ``[a, b)`` exactly, with or without input seeking.
    """
    r = fps_rational(fps)
    return f"fps={r.numerator}/{r.denominator}"


LEAST_SEEK_S = 1.0  # nearer to the start nothing is saved, and an AVI file may land on its second keyframe


@dataclass(frozen=True)
class _Clock:
    """What a seek in a file has to know: where its own clock starts, whether it has an index, its video codec, and whether
    it plays its pictures in one stretch (`_stretches`)."""

    start: float
    index: bool
    codec: str
    one: bool = True


def _stretches(path: str) -> int:
    """How many stretches of its recorded pictures an MP4 or MOV file plays, by its edit list: one, unless an editor took
    something out without encoding again. Where two meet, FFmpeg drops and stamps pictures by what it decoded before, so
    after a seek they come out otherwise than in a decode from the start."""

    def boxes(f: BinaryIO, at: int, end: int) -> Iterator[tuple[bytes, int, int]]:
        while at + 8 <= end:
            f.seek(at)
            size, kind = struct.unpack(">I4s", f.read(8))
            head = 8
            if size == 1:
                size, head = struct.unpack(">Q", f.read(8))[0], 16
            elif size == 0:
                size = end - at
            if size < head:
                return
            yield kind, at + head, min(at + size, end)
            at += size

    most = 1
    with open(path, "rb") as f:
        tracks = [t for k, a, b in boxes(f, 0, os.path.getsize(path)) if k == b"moov" for t in boxes(f, a, b) if t[0] == b"trak"]
        for _, a, b in tracks:
            parts = {k: (x, y) for k, x, y in boxes(f, a, b)}
            media = {k: x for k, x, _y in boxes(f, *parts.get(b"mdia", (0, 0)))}
            edits = {k: (x, y) for k, x, y in boxes(f, *parts.get(b"edts", (0, 0)))}
            if b"hdlr" not in media:
                continue
            f.seek(media[b"hdlr"] + 8)
            if f.read(4) != b"vide":
                continue
            x, y = edits.get(b"elst", (0, 0))
            f.seek(x)
            raw = f.read(y - x)
            if len(raw) < 8:
                break
            step, form = (20, ">Qq") if raw[0] == 1 else (12, ">Ii")
            count = min(struct.unpack_from(">I", raw, 4)[0], (len(raw) - 8) // step)
            rows = [struct.unpack_from(form, raw, 8 + k * step) for k in range(count)]
            most = max(1, sum(1 for length, begins in rows if length > 0 and begins >= 0))  # (-1: nothing is shown yet)
            break  # the first video track is the one that is read
    return most


@functools.lru_cache(maxsize=64)
def _clock(path: str, size: int, mtime_ns: int) -> _Clock:  # noqa: ARG001 - the last two: the same file still
    """An MPEG stream (.mts, .ts, .mpg, whatever its name says) has no index: FFmpeg lands on any packet, and the first
    picture it can decode may be seconds later. Every other container lands on a keyframe."""
    entries = "format=format_name,start_time:stream=codec_name"
    doc = json.loads(out(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", entries, "-of", "json", path]))
    fmt, streams = doc["format"], doc.get("streams") or [{}]
    index = not str(fmt.get("format_name")).startswith("mpeg")
    one = not str(fmt.get("format_name")).startswith("mov") or _stretches(path) == 1
    return _Clock(_seconds(fmt.get("start_time")) or 0.0, index, str(streams[0].get("codec_name")), one)


def _keyframes(path: str | Path, interval: str) -> list[tuple[float, float]]:
    """The keyframes in a stretch of the file (an ffprobe interval), from its packets: when each is shown and when it is
    decoded. Where the file gives one of the two only (AVI), both are that one."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", interval]
    raw = out([*cmd, "-show_entries", "packet=pts_time,dts_time,flags", "-of", "csv=p=0", path])
    found = []
    for r in (line.split(",") for line in raw.splitlines()):
        if len(r) > 2 and r[2].startswith("K"):
            pts, dts = _seconds(r[0]), _seconds(r[1])
            if (t := pts if pts is not None else dts) is not None:
                found.append((t, dts if dts is not None else t))
    return found


def _lands_on(path: str, clock: _Clock, at: float) -> tuple[float, float, bool] | None:
    """The keyframe a seek to ``at`` lands on: when it is shown, when it is decoded, and whether every picture from it on
    is known to come out right. Not known: a keyframe the edit list hides, a file that does not say when a picture is shown (AVI), and an H.264 keyframe
    that is no whole picture (a recorder that renews the picture strip by strip: the decoder drops all pictures until
    every strip is new). None: no keyframe there."""
    entries = "packet=pts_time,dts_time,flags" + (":frame=pict_type" if clock.codec == "h264" else "")
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", f"{clock.start + at:.6f}%+#1"]
    doc = json.loads(out([*cmd, "-show_entries", entries, "-of", "json", path]))
    both = doc.get("packets_and_frames") or [
        *(doc.get("packets") or []),
        *({"type": "frame"} | f for f in doc.get("frames") or []),
    ]
    packet = next((x for x in both if x.get("type") != "frame"), {})
    pts, dts = _seconds(packet.get("pts_time")), _seconds(packet.get("dts_time"))
    shown, decoded = pts if pts is not None else dts, dts if dts is not None else pts
    if not str(packet.get("flags")).startswith("K") or shown is None or decoded is None:
        return None
    whole = "D" not in str(packet.get("flags")) and (
        clock.codec != "h264" or any(x.get("pict_type") == "I" for x in both if x.get("type") == "frame")
    )
    return shown - clock.start, min(shown, decoded) - clock.start, whole and pts is not None


MOST_HELD = 16  # pictures an H.264 decoder may keep back to put them in order


@functools.lru_cache(maxsize=64)
def _settled_until(path: str, size: int, mtime_ns: int) -> float:  # noqa: ARG001 - the last two: the same file still
    """When the last keyframe may be shown that a decode can start from: more pictures than a decoder keeps back follow it.
    FFmpeg's H.264 decoder loses the last picture of a file when it starts from an open group of pictures nearer to the
    end than that."""
    fmt = probe(path).get("format") or {}
    end = (_seconds(fmt.get("start_time")) or 0.0) + (_seconds(fmt.get("duration")) or 0.0)
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,dts_time", "-of", "csv=p=0"]
    for back in (TAIL_READ_S, 12 * TAIL_READ_S, math.inf):
        part = ["-read_intervals", f"{end - back:.3f}%"] if back < end else []
        rows = ([_seconds(x) for x in line.split(",")] for line in out([*cmd, *part, path]).split())
        times = sorted(t for row in rows if (t := next((x for x in row if x is not None), None)) is not None)
        if len(times) > MOST_HELD:
            return times[-MOST_HELD - 1]
        if not part:
            break
    return -math.inf


def _seek(at: float) -> list[str]:
    return ["-noaccurate_seek", "-ss", f"{at:.6f}"] if at > 0 else []


def _first_shown(path: str, at: float) -> float:
    """When the first picture is shown that FFmpeg gives after a seek to ``at``, by doing it; infinite when none comes."""
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-v", "info", "-copyts", "-start_at_zero", *_seek(at), "-i", path]
    said = stderr_of([*cmd, "-map", "0:v:0", "-an", "-vf", "showinfo", "-frames:v", "1", "-f", "null", "-"])
    m = re.search(r"\] n: *0 .*?pts_time:(-?[\d.]+)", said)
    return float(m[1]) if m else math.inf


STEPS_BACK = 40  # keyframes asked, one before the other, until the file is read from its start


@functools.lru_cache(maxsize=4096)
def _landing(path: str, size: int, mtime_ns: int, at: float) -> float:
    """Where to seek so that the picture standing at ``at`` is decoded, and as a decode from the start gives it: a place
    before a keyframe that is shown at or before ``at``; 0, the start, when none is proven.

    The place is not ``at`` itself: FFmpeg finds it in MP4, MOV and MPEG streams by when pictures are decoded. With
    B-frames and long gaps that is seconds before they are shown, so the keyframe it lands on may be shown after ``at``."""
    clock = _clock(path, size, mtime_ns)
    latest = min(at, _settled_until(path, size, mtime_ns) - clock.start) if clock.codec == "h264" else at
    if latest <= 0 or not clock.one:
        return 0.0
    if not clock.index:
        for back in (15.0, 120.0):
            here = _keyframes(path, f"{clock.start + max(0.0, latest - back):.3f}%{clock.start + latest:.3f}")
            for shown, decoded in sorted((k for k in here if k[0] <= clock.start + latest), reverse=True)[:STEPS_BACK]:
                t = min(shown, decoded) - clock.start - 0.5
                if t <= 0:
                    return 0.0
                if _first_shown(path, t) <= at:
                    return t
            if latest <= back:
                break
        return 0.0
    t = latest
    for _ in range(STEPS_BACK):
        key = _lands_on(path, clock, t)
        if key is None:
            break
        shown, decoded, sure = key
        if shown <= latest and (sure or _first_shown(path, t) <= at):
            return t
        t = min(t, decoded) - 0.002  # the keyframe before (two steps of a clock that counts in milliseconds)
        if t <= 0:
            break
    return 0.0


def read_from_the_start(path: str | Path) -> bool:
    """Whether every read of this file starts at its beginning, because no other place is proven right (`_stretches`)."""
    try:
        st = Path(path).stat()
        return not _clock(str(path), st.st_size, st.st_mtime_ns).one
    except (OSError, ValueError, KeyError, IndexError, struct.error, subprocess.CalledProcessError):
        return False


def keyframe_gap_s(path: str | Path, look_s: float = 30.0) -> float:
    """Seconds from one keyframe to the next at the start of the file; infinite when ``look_s`` holds only one, and for a
    file that is always read from its start."""
    try:
        if read_from_the_start(path):
            return math.inf
        keys = sorted(t for t, _ in _keyframes(path, f"%+{look_s:g}"))
    except (OSError, subprocess.CalledProcessError):
        return math.inf
    return max((b - a for a, b in zip(keys, keys[1:])), default=math.inf)


def seek_args(path: str | Path, at: float) -> list[str]:
    """Input options that start reading ``path`` early enough for `cfr_filter` to show the picture that stands ``at``
    seconds into it: from a keyframe shown before it, with every picture from there on handed over. FFmpeg's default drops
    those before ``at``; in a recording with uneven frame times the picture that stands there may be many seconds older,
    and the next one would be shown for it."""
    if at <= LEAST_SEEK_S:
        return []
    try:
        st = Path(path).stat()
        return _seek(_landing(str(path), st.st_size, st.st_mtime_ns, round(at, 6)))
    except (OSError, ValueError, KeyError, IndexError, struct.error, subprocess.CalledProcessError):
        return []  # a file ffprobe cannot read fails where it is decoded; from its start nothing is missed


def grid_start_s(frame: int, fps: float) -> float:
    """The last moment up to ``frame`` that is a whole second and a whole frame: where the conform's clock may start
    (``fps=...:start_time=``). From anywhere else it rounds a picture that lies halfway between two frames the other way
    than a decode from the file's start does."""
    r = fps_rational(fps)
    return float(max(0, frame) // r.numerator * r.denominator)


def conformed_read(path: str | Path, f0: int, fps: float, preroll_s: float, tail_clone: int) -> tuple[list[str], str]:
    """``(options before -i, start of the filter chain)`` to read ``path`` from frame ``f0`` of its constant-rate stream:
    a seek ``preroll_s`` before it, and the conform on the file's own clock (``-copyts``), so frame ``k`` comes out with
    time stamp ``k`` whatever was skipped. ``tail_clone``: how far past the picture's end the caller holds the last one."""
    chain = f"{cfr_filter(fps)}:start_time={grid_start_s(f0 - tail_clone - 1, fps):.0f}"
    return ["-copyts", "-start_at_zero", *seek_args(path, f0 / fps - preroll_s)], chain


def conformed_frame_count(path: str | Path, fps: float) -> int:
    """Frames produced by the same CFR conform used by every picture renderer.

    Decode timestamps are authoritative: a container duration can include a longer audio stream, and VFR frame
    timestamps do not in general reduce to ``round(stream_duration * fps)``.
    """
    progress = out(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            path,
            "-map",
            "0:v:0",
            "-vf",
            cfr_filter(fps),
            "-an",
            "-progress",
            "pipe:1",
            "-nostats",
            "-f",
            "null",
            "-",
        ]
    )
    frames = [int(x) for x in re.findall(r"(?m)^frame=(\d+)$", progress)]
    return frames[-1] if frames else 0


# colour space -> (primaries, transfer, scale matrix name); the defaults when only the matrix is tagged
_SPACES = {
    "bt709": ("bt709", "bt709", "bt709"),
    "smpte170m": ("smpte170m", "smpte170m", "smpte170m"),
    "bt470bg": ("bt470bg", "smpte170m", "bt470"),
    "bt2020nc": ("bt2020", "bt2020-10", "bt2020"),
}


@dataclass(frozen=True)
class Colour:
    """The master's colour, decided once per render: every picture run is tagged with it, every RGB(A) overlay is
    converted into it, and the delivery encode carries it. Range is always limited (tv) on the output."""

    space: str = "bt709"
    primaries: str = "bt709"
    trc: str = "bt709"
    src_range: str = "tv"  # range of the source picture (pc sources are converted to tv)

    @property
    def matrix(self) -> str:
        """The matrix name ``scale`` understands (``out_color_matrix``)."""
        return _SPACES.get(self.space, ("", "", "bt709"))[2]

    def setparams(self, rng: str = "tv") -> str:
        return f"setparams=colorspace={self.space}:color_primaries={self.primaries}:color_trc={self.trc}:range={rng}"

    def tag(self) -> str:
        """Filter fragment for a picture run: tag the frames, convert full range to limited when needed."""
        f = self.setparams(self.src_range)
        return f + (",scale=out_range=tv,setparams=range=tv" if self.src_range == "pc" else "")

    def to_rgb_overlay(self) -> str:
        """Options for the ``scale`` that brings an overlay clip into this colour (RGB -> YUV with the right matrix)."""
        return f"out_color_matrix={self.matrix}:out_range=tv"

    def args(self) -> list[str]:
        """Encoder tags (H.264/HEVC VUI, Matroska colour elements)."""
        return [
            *("-colorspace", self.space, "-color_primaries", self.primaries),
            *("-color_trc", self.trc, "-color_range", "tv"),
        ]


def output_colour(stream: dict | None, height: int | None = None) -> Colour:
    """The source's tags when it has a known matrix; untagged: BT.709 for HD (height >= 720), BT.601 (smpte170m) for SD."""
    vs = stream or {}
    rng = "pc" if vs.get("color_range") in ("pc", "jpeg", "full") else "tv"
    space = vs.get("color_space")
    if space not in _SPACES:
        h = int(vs.get("height") or height or 1080)
        space = "bt709" if h >= 720 else "smpte170m"
        prim, trc, _m = _SPACES[space]
        return Colour(space, prim, trc, rng)
    prim, trc, _m = _SPACES[space]
    tagged_p, tagged_t = vs.get("color_primaries"), vs.get("color_transfer")
    ok = lambda v: bool(v) and v not in ("unknown", "reserved", "unspecified")  # noqa: E731
    return Colour(space, tagged_p if ok(tagged_p) else prim, tagged_t if ok(tagged_t) else trc, rng)


NOTHING_DBFS = -60.0  # dBFS sample peak: a track that never gets over it has nothing on it (no microphone, only its hiss)


def holds_nothing(path: str | Path) -> bool:
    """Whether the sound never gets over ``NOTHING_DBFS``: digital silence or faint hiss, nothing to hear, to transcribe
    or to line up. Read in blocks."""
    import numpy as np  # noqa: PLC0415
    import soundfile as sf  # noqa: PLC0415

    most = 10 ** (NOTHING_DBFS / 20)
    return all(float(np.abs(b).max(initial=0.0)) <= most for b in sf.blocks(str(path), blocksize=1 << 18, dtype="float32"))


def r128(path: str | Path) -> dict:
    """EBU R128 integrated loudness, LRA, true peak and momentary/short-term series via ffmpeg ebur128."""
    e = stderr_of(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-v",
            "verbose",
            "-i",
            path,
            "-af",
            "ebur128=peak=true:framelog=verbose",
            "-f",
            "null",
            "-",
        ]
    )
    M = [float(v) for v in re.findall(r"\bM:\s*(-?[\d.]+)", e)]
    S = [float(v) for v in re.findall(r"\bS:\s*(-?[\d.]+)", e)]
    summ = e[e.rfind("Summary:") :]

    def g(k: str) -> float:
        m = re.search(k + r":\s+(-?[\d.]+|-inf)", summ)
        return float(m.group(1)) if m and m.group(1) != "-inf" else -70.0

    return {
        "I": g("I"),
        "LRA": g("LRA"),
        "TP": g("Peak"),
        "M_max": max(M) if M else None,
        "S_max": max(S) if S else None,
        "M": M,
        "S": S,
    }


def black_runs(path: str | Path, t0: float, t1: float, least: float = 0.1) -> list[tuple[float, float]]:
    """Where the picture of a file is black for ``least`` seconds or longer between ``t0`` and ``t1`` (its own seconds)."""
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-ss", f"{max(0.0, t0):.3f}", "-t", f"{t1 - t0:.3f}", "-i", str(path)]
    cmd += ["-map", "0:v:0?", "-an", "-vf", f"scale=320:-2,blackdetect=d={least:.2f}:pix_th=0.06", "-f", "null", "-"]
    found = re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", stderr_of(cmd))
    return [(max(0.0, t0) + float(a), max(0.0, t0) + float(b)) for a, b in found]


def detect_runs(path: str | Path, vf: str) -> str:
    return stderr_of(["ffmpeg", "-hide_banner", "-i", path, "-vf", vf, "-an", "-f", "null", "-"])
