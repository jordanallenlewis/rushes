"""ffprobe / ffmpeg helpers. ffmpeg is always an external program (never linked), whatever its build licence."""

from __future__ import annotations

import functools
import json
import math
import os
import re
import struct
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, BinaryIO

from .contract import RushesError
from .util import out, stderr_of

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mts", ".mxf"}
AUDIO_EXT = {".wav", ".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus"}


# ffmpeg/ffprobe options for an input that may come from another machine (the worker's engines): only the containers
# above and those of older cameras. ffmpeg goes by content, not by name, so without this a sent HLS, DASH or concat list
# is followed to the files it names. Each format here reads nothing but its own file; a list format never goes in.
MEDIA_INPUT = ("-format_whitelist", "mov,matroska,avi,mpegts,mxf,mpeg,dv,asf,flv,wav,flac,mp3,aac,ogg")


# `probe` for any file: those, pictures and a few more. Nobody edits a list of other files, however it is named.
_NO_LISTS = (
    "-format_whitelist",
    MEDIA_INPUT[1]
    + ",aiff,caf,w64,au,ac3,eac3,dts,dtshd,truehd,mlp,amr,ape,wv,tta,tak,dsf,mpc,mpc8,nut,ivf,obu,h264,hevc,m4v,mjpeg"
    + ",mpegvideo,vc1,rm,wtv,yuv4mpegpipe,dnxhd,dirac,gif,apng,image2,png_pipe,jpeg_pipe,jpegls_pipe,jpegxl_pipe,j2k_pipe"
    + ",webp_pipe,bmp_pipe,tiff_pipe,dpx_pipe,exr_pipe,hdr_pipe,psd_pipe,dds_pipe,sgi_pipe,qoi_pipe,pbm_pipe,pgm_pipe,ppm_pipe,pam_pipe",
)


def probe(p: str | Path, *options: str) -> dict:
    if "-format_whitelist" not in options:
        options = (*_NO_LISTS, *options)
    return json.loads(out(["ffprobe", "-v", "error", *options, "-show_streams", "-show_format", "-of", "json", p]))


def probe_media(p: str | Path) -> dict:
    """`probe` for a file that may come from another machine: refuses everything outside `MEDIA_INPUT`."""
    return probe(p, *MEDIA_INPUT)


def format_duration(pr: dict, p: str | Path) -> float:
    """The container duration, or an error naming the file if ffprobe could not read it."""
    raw = (pr.get("format") or {}).get("duration")
    try:
        return float(raw)
    except (TypeError, ValueError):
        raise RushesError(
            "bad_input",
            f"{Path(p).name}: ffprobe reports no duration (the file is truncated, still being written, or not a media file)",
            file=str(p),
            fix="copy or export the complete recording and try again",
        ) from None


def duration(p: str | Path) -> float:
    return format_duration(probe(p), p)


# A recorder can give several packets one timestamp. Leave the repeats unstamped so FFmpeg keeps their samples.
ON_FILE_CLOCK = "asetpts='if(eq(PTS,PREV_INPTS),NAN,PTS)',aresample=async=1:first_pts=0"


def voice_filter() -> str:
    """Mix to mono in float at 48 kHz before either the edit or the storyboard changes the sample rate."""
    return f"{ON_FILE_CLOCK},aformat=sample_fmts=flt:sample_rates=48000:channel_layouts=mono"


TAIL_LOOK_S = 2.0  # the last packets are looked for from this long before the end a file claims


def open_recording(p: str | Path) -> dict:
    """`probe_media`, or a ``bad_input`` error that says in plain words why the file does not open."""
    p = Path(p)
    if not p.stat().st_size:
        raise RushesError("bad_input", f"{p.name} is empty (0 bytes)", file=str(p), fix="copy it again from the camera")
    try:
        return probe_media(p)
    except subprocess.CalledProcessError as e:
        if "moov atom not found" in (e.stderr or "") and _is_mp4(p):
            why = f"{p.name} is not complete: the recording or the copy stopped before the end was written"
            fix = "copy the recording again from the camera"
        else:
            why = f"{p.name} is damaged or not a video or sound file"
            fix = "check that it plays, then copy or export it again"
        raise RushesError("bad_input", why, file=str(p), fix=fix) from e


def one_picture(p: str | Path) -> bool:
    """Whether a video holds a single picture: a photo with a sound under it, or a recording that stopped at once."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", "V:0", "-read_intervals", "%+#2", "-show_entries", "packet=pts"]
    return len(out([*cmd, "-of", "csv=p=0", p]).split()) == 1


def _is_mp4(p: Path) -> bool:
    with p.open("rb") as f:
        return f.read(12)[4:8] in (b"ftyp", b"mdat", b"wide", b"free", b"skip")


_ENDS_EARLY = (b"partial file", b"File ended prematurely")  # what FFmpeg says of a file that is shorter than it should be


def _packet_ends(
    p: str | Path, audio: dict[str, dict], start: float | None, video_frame: float = 0.0
) -> tuple[dict[str, float], bool]:
    """Last whole packet end per stream, on the file's timestamps, and whether the file stops mid-packet."""
    part = [] if start is None else ["-read_intervals", f"{max(0.0, start):.3f}%"]
    cmd = [
        "ffprobe",
        "-v",
        "error",
        *part,
        "-show_entries",
        "packet=codec_type,stream_index,pts_time,dts_time,duration_time,flags:packet_side_data=discard_padding",
        "-of",
        "csv=p=0",
        str(p),
    ]
    ends: dict[str, float] = {}
    half = False
    with tempfile.TemporaryFile() as said:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=said, text=True, encoding="utf-8", errors="replace") as proc:
            for line in proc.stdout or ():  # one line a packet: an hour of them is never held in memory
                kind, *fields = line.strip().split(",")
                if kind not in ("audio", "video") or len(fields) < 5:
                    continue
                stream, at, coded, lasts, flags, *padding = fields
                half = "C" in flags
                if half:
                    continue
                try:
                    # H.264 in Matroska may omit packet durations. A join knows how long a picture lasts.
                    fallback = video_frame if kind == "video" else 0.0
                    end = float(at if at not in ("", "N/A") else coded) + (float(lasts) if lasts not in ("", "N/A") else fallback)
                except ValueError:
                    continue
                if padding and (discard := _seconds(padding[0])) and (track := audio.get(stream)):
                    # FFmpeg can mark AAC padding on either a full packet or an already shortened one.
                    # The stream end tells how much of that padding is still in the packet duration.
                    if rate := _seconds(track.get("sample_rate")):
                        trimmed = end - discard / rate
                        if (duration := _seconds(track.get("duration"))) is not None:
                            declared = (_seconds(track.get("start_time")) or 0.0) + duration
                            trimmed = max(trimmed, declared)
                        end = min(end, trimmed)
                ends[stream] = max(ends.get(stream, end), end)
        said.seek(0)
        text = said.read(1 << 20)
    return ends, half or any(x in text for x in _ENDS_EARLY)


def _last_packet(p: str | Path, audio: dict[str, dict], start: float | None = None) -> tuple[float | None, bool]:
    ends, half = _packet_ends(p, audio, start)
    return max(ends.values(), default=None), half


def stream_durations(pr: dict, p: str | Path, expected: float, video_frame: float) -> dict[int, float]:
    """Measure each joined stream from its own start. Matroska can report only the longest track's length.
    A stream missing from the expected tail cannot establish a good join."""
    zero = _seconds((pr.get("format") or {}).get("start_time")) or 0.0
    audio = {str(s["index"]): s for s in audio_streams(pr)}
    ends, cut_off = _packet_ends(p, audio, zero + expected - TAIL_LOOK_S, video_frame)
    if cut_off:
        return {}
    return {
        s["index"]: ends[str(s["index"])] - (_seconds(s.get("start_time")) or 0.0)
        for s in pr["streams"]
        if str(s["index"]) in ends
    }


def real_duration(pr: dict, p: str | Path) -> tuple[float, bool]:
    """``(seconds, cut off)``: how long the file really is. A recorder that crashed or a copy that stopped leaves a
    file that claims no length, or its old one; then the last packet says it."""
    fmt = pr.get("format") or {}
    zero = _seconds(fmt.get("start_time")) or 0.0
    claimed = _seconds(fmt.get("duration"))
    start = zero + claimed - TAIL_LOOK_S if claimed else None
    audio = {str(s.get("index")): s for s in pr.get("streams", []) if s.get("codec_type") == "audio"}
    end, half = _last_packet(p, audio, start)
    if end is None and start is not None:  # no index, or the claimed end is past the last packet
        end, half = _last_packet(p, audio)
    seconds = round(end - zero, 6) if end is not None and end > zero else format_duration(pr, p)
    if pr.get("streams") and audio_streams(pr) and (picture := picture_end(pr) or picture_end(pr, p)):
        check_sound_length(seconds, picture, p)
    return seconds, half or claimed is None


def check_sound_length(seconds: float, picture: float, p: str | Path) -> None:
    """Check timestamps before FFmpeg can fill a damaged track with hours of silence."""
    if seconds > 2 * picture:
        raise RushesError(
            "bad_input",
            f"{Path(p).name}: the sound would last more than twice as long as the picture",
            fix="check the sound timing and export the recording again",
        )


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


def picture_start(pr: dict) -> float:
    """Seconds from the file's start to its first picture (above zero when its sound begins first)."""
    start = _seconds((video_stream(pr) or {}).get("start_time")) or 0.0
    return max(0.0, start - (_seconds((pr.get("format") or {}).get("start_time")) or 0.0))


def frame_from(path: str | Path, at: float) -> tuple[float, float]:
    """When the picture that ``-ss at`` gives is on screen, ``(from, to)`` in seconds from the file's start. FFmpeg says
    which one it is, asked the way the cover asks: the first at or after ``at`` in most files, but the next key frame in a
    transport stream, and a much later one where the screen stood still. ``to`` is where the next picture begins (``inf``
    after the last)."""
    at = max(0.0, at)
    said = stderr_of(
        ["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-v", "info", "-copyts", "-ss", f"{at:.3f}", "-i", path]
        + ["-map", "0:v:0", "-an", "-vf", "showinfo", "-frames:v", "1", "-f", "null", "-"]
    )
    unit, shown = re.search(r"config in time_base: *(\d+)/(\d+)", said), re.search(r"\] n: *0 pts: *(-?\d+)", said)
    if not unit or not shown:
        return at, math.inf
    start = _seconds((probe(path).get("format") or {}).get("start_time")) or 0.0
    first = int(shown[1]) * int(unit[1]) / int(unit[2]) - start  # ``pts_time`` is printed to six digits only
    begin, last = f"{start + first:.6f}", f"{start + first + 30:.6f}"
    # ffprobe can seek to a key frame after the time asked for: then read from the file's beginning.
    for part in (f"{begin}%+1", f"{begin}%+30", f"%{last}", ""):
        cmd = ["ffprobe", "-v", "error", *_NO_LISTS, "-select_streams", "v:0", *(["-read_intervals", part] if part else [])]
        lines = out([*cmd, "-show_entries", "packet=pts_time", "-of", "csv=p=0", path]).split()
        times = sorted({t - start for line in lines if (t := _seconds(line.strip(","))) is not None})
        later = [t for t in times if t > first + 0.0015]
        if later and (times[0] <= first + 0.0015 or part[:1] in ("%", "")):
            break
    return first, later[0] if later else math.inf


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


def last_seek(path: str | Path, end: float) -> float:
    """The ``-ss`` that gives a file's last picture, whose ``end`` ingest recorded. Asked of the picture itself: where frame
    times are uneven, a distance counted in frames from the end is an earlier one."""
    pr = probe(path)
    last = last_picture(path, pr)
    if last is None:
        return max(0.0, end - 1.6 / fps_of(video_stream(pr) or {}))
    return max(0.0, last - (_seconds((pr.get("format") or {}).get("start_time")) or 0.0) - 0.002)


def _seconds(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def audio_streams(pr: dict) -> list[dict]:
    return [s for s in pr["streams"] if s.get("codec_type") == "audio"]


def fps_of(stream: dict) -> float:
    r = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "30/1"
    try:
        f = float(Fraction(r))
    except (ZeroDivisionError, ValueError):
        f = 0.0
    return f if f > 0 else 30.0


def _rate(r: str | None) -> float:
    try:
        return float(Fraction(r or "0/1"))
    except (ZeroDivisionError, ValueError):
        return 0.0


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
            *("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time"),
            *("-of", "csv=p=0", "-read_intervals", f"%+#{packets}", path),
        ]
    )
    pts = sorted(float(x) for x in (s.strip(",") for s in raw.split()) if re.fullmatch(r"-?[\d.]+", x))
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


def source_rate(fps: float) -> Fraction:
    """Recover the recording's fraction from ffprobe without snapping it to a delivery rate."""
    return Fraction(fps).limit_denominator(1_000_000)


def source_frame(src0: float, offset: float, fps: float) -> int:
    """First frame of a piece after the rush is conformed to the render rate."""
    return max(0, round((Fraction(str(src0)) + Fraction(str(offset))) * source_rate(fps)))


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


def cfr_filter(fps: float, *, duration_only: bool = False) -> str:
    """The conform to constant frame rate, applied at the first decode that needs frames (render, picture stages).

    The rate is exact (``fps=30000/1001``), so the output timebase is one frame: after this filter a frame's PTS is
    its frame index, and ``trim=start_pts=a:end_pts=b`` cuts frames ``[a, b)`` exactly, with or without input seeking.
    """
    r = source_rate(fps)
    rate = f"fps={r.numerator}/{r.denominator}"
    if duration_only:
        # At 60 -> 30 fps the last picture falls on the end boundary. It can be held there, but adds no playing time.
        return rate

    # FFmpeg can report EOF at the last picture's timestamp. Then fps drops it and tpad holds its predecessor.
    # Round to the frame grid first, then use three ticks per frame. setpts also runs on EOF. Give a repeated
    # timestamp one extra tick: fps still rounds pictures to the same frame, but eof_action=pass rounds EOF up.
    return (
        f"settb={r.denominator}/{r.numerator},settb=intb/3,setpts='if(lte(PTS,PREV_INPTS),PREV_INPTS+1,PTS)',"
        f"{rate}:eof_action=pass"
    )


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
    r = source_rate(fps)
    return float(max(0, frame) // r.numerator * r.denominator)


def conformed_read(path: str | Path, f0: int, fps: float, preroll_s: float, tail_clone: int) -> tuple[list[str], str]:
    """``(options before -i, start of the filter chain)`` to read ``path`` from frame ``f0`` of its constant-rate stream:
    a seek ``preroll_s`` before it, and the conform on the file's own clock (``-copyts``), so frame ``k`` comes out with
    time stamp ``k`` whatever was skipped. ``tail_clone``: how far past the picture's end the caller holds the last one."""
    chain = f"{cfr_filter(fps)}:start_time={grid_start_s(f0 - tail_clone - 1, fps):.0f}"
    return ["-copyts", "-start_at_zero", *seek_args(path, f0 / fps - preroll_s)], chain


def conformed_frame_count(path: str | Path, fps: float) -> int:
    """Length on the render's frame grid, before any hold of the last picture.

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
            cfr_filter(fps, duration_only=True),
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


# After a conversion to limited range: a frame that keeps a full-range pixel format is read as a full-range one by every filter
# after it. ``scale`` stretches it a second time, and ``lutyuv`` looks for grey at 0 and turns it magenta.
NOT_FULL = "noformat=yuvj420p|yuvj422p|yuvj444p|yuvj440p|yuvj411p"


@dataclass(frozen=True)
class Colour:
    """The master's colour, decided once per render: every picture run is tagged with it, every RGB(A) overlay is
    converted into it, and the delivery encode carries it. Range is always limited (tv) on the output."""

    space: str = "bt709"
    primaries: str = "bt709"
    trc: str = "bt709"
    src_range: str = "tv"  # range of the source picture (pc sources are converted to tv)

    def __post_init__(self) -> None:  # these go into ffmpeg filters, and another device may have sent them
        if not all(re.fullmatch(r"[A-Za-z0-9_-]+", str(v)) for v in (self.space, self.primaries, self.trc, self.src_range)):
            raise RushesError("bad_input", "not a colour name")

    @property
    def matrix(self) -> str:
        """The matrix name ``scale`` understands (``out_color_matrix``)."""
        return _SPACES.get(self.space, ("", "", "bt709"))[2]

    def setparams(self, rng: str = "tv") -> str:
        return f"setparams=colorspace={self.space}:color_primaries={self.primaries}:color_trc={self.trc}:range={rng}"

    def tag(self) -> str:
        """Filter fragment for a picture run: tag the frames, convert full range to limited when needed."""
        f = self.setparams(self.src_range)
        # without these the frames may stay in a full-range kind of picture and only the label changes
        return f + (f",scale=out_range=tv,{NOT_FULL},setparams=range=tv" if self.src_range == "pc" else "")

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
    # blackdetect ends a terminal run at the last frame's start. Give it one more frame, even at EOF.
    vf = f"scale=320:-2,tpad=stop=1:stop_mode=clone,blackdetect=d={least:.2f}:pix_th=0.06"
    cmd += ["-map", "0:v:0?", "-an", "-vf", vf, "-f", "null", "-"]
    found = re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", stderr_of(cmd))
    return [(max(0.0, t0) + float(a), min(t1, max(0.0, t0) + float(b))) for a, b in found]


def detect_runs(path: str | Path, vf: str) -> str:
    return stderr_of(["ffmpeg", "-hide_banner", "-i", path, "-vf", vf, "-an", "-f", "null", "-"])
