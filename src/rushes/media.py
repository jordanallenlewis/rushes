"""ffprobe / ffmpeg helpers. ffmpeg is always an external program (never linked), whatever its build licence."""

from __future__ import annotations

import functools
import json
import math
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from .contract import RushesError
from .util import out, stderr_of

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mts", ".mxf"}
AUDIO_EXT = {".wav", ".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus"}


# ffmpeg/ffprobe options for an input that may come from another machine (the worker's engines): only the containers
# above and those of older cameras. ffmpeg goes by content, not by name, so without this a sent HLS, DASH or concat list
# is followed to the files it names. Each format here reads nothing but its own file; a list format never goes in.
MEDIA_INPUT = ("-format_whitelist", "mov,matroska,avi,mpegts,mxf,mpeg,dv,asf,flv,wav,flac,mp3,aac,ogg")


def probe(p: str | Path, *options: str) -> dict:
    return json.loads(out(["ffprobe", "-v", "error", *options, "-show_streams", "-show_format", "-of", "json", p]))


def probe_media(p: str | Path) -> dict:
    """`probe` for a file that may come from another machine: refuses everything outside `MEDIA_INPUT`."""
    return probe(p, *MEDIA_INPUT)


def format_duration(pr: dict, p: str | Path) -> float:
    """The container duration from an ffprobe result, or a ``bad_input`` error naming the file when ffprobe found none
    (a truncated or still-being-written file has no ``format.duration``)."""
    raw = (pr.get("format") or {}).get("duration")
    try:
        return float(raw)
    except (TypeError, ValueError):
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


def picture_end(pr: dict) -> float | None:
    """Seconds from the file's start (what a decode counts from) to the end of its picture: the video stream's start
    plus its duration. None when the container does not say (the picture is then taken to run as long as the file)."""
    vs = video_stream(pr)
    try:
        dur = float((vs or {})["duration"])
    except (KeyError, TypeError, ValueError):
        return None
    start = float(vs.get("start_time") or 0.0) - float((pr.get("format") or {}).get("start_time") or 0.0)
    return round(max(0.0, start) + dur, 6)


def audio_streams(pr: dict) -> list[dict]:
    return [s for s in pr["streams"] if s.get("codec_type") == "audio"]


CANCELS = 0.3  # a mono mix this much quieter than one of its two channels (about 10 dB) lost what both of them hold


def lone_channel(blocks: Iterable[Any]) -> int | None:
    """The channel to listen to alone when the two channels of a recording cancel each other out in a mono mix, else
    None. A cable or an adapter that turns one side upside down does that: each side alone sounds right, their sum is
    silence. ``blocks``: arrays of samples, two columns."""
    import numpy as np  # noqa: PLC0415

    power = np.zeros(3)
    for x in blocks:
        x = np.asarray(x, np.float64)
        power += [np.square(x[:, 0]).sum(), np.square(x[:, 1]).sum(), np.square(x.mean(axis=1)).sum()]
    left, right, mixed = np.sqrt(np.nan_to_num(power))
    if mixed >= CANCELS * max(left, right):
        return None
    return int(right > left)


# Silence where a stream has a hole (a damaged place the decoder leaves out), so what comes after stays at its time. A
# stream without one passes as it is. Holes under 0.1 s stay: some recorders write times that shake by that much.
KEEP_TIME = "aresample=async=1"


def mono_args(p: str | Path, track: int = 0) -> list[str]:
    """ffmpeg output options that turn audio stream ``track`` of ``p`` into one channel, every sound at its time: the
    plain mix, or one side alone where the mix would be silent (`lone_channel`)."""
    k = one_side(p, track)
    return ["-af", KEEP_TIME if k is None else f"pan=mono|c0=c{k},{KEEP_TIME}", "-ac", "1"]


def one_side(p: str | Path, track: int = 0) -> int | None:
    """`lone_channel` of a file's audio stream. Only a stereo stream is listened to, at a low rate, and once per file."""
    try:
        st = Path(p).stat()
    except OSError:
        return None
    return _one_side(str(p), track, st.st_size, st.st_mtime_ns)


@functools.lru_cache(maxsize=256)
def _one_side(p: str, track: int, _size: int, _mtime: int) -> int | None:
    import subprocess  # noqa: PLC0415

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


def fps_of(stream: dict) -> float:
    r = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "30/1"
    try:
        f = float(Fraction(r))
    except (ZeroDivisionError, ValueError):
        f = 0.0
    return f if f > 0 else 30.0


SLOWEST_FPS = 14.5  # a slower picture cannot carry captions, cuts and moves: one frame is longer than a word is off
SMOOTH_FPS = 24.0


def edit_fps(stream: dict) -> float:
    """The constant rate a recording is edited at: its own, or, for a very slow one (a time-lapse, a screen recorder that
    only writes changes, a webcam in the dark), the first whole multiple of it that reaches ``SMOOTH_FPS``. Its pictures
    are then shown several frames long and nothing else changes; cuts and captions stay exact."""
    fps = fps_of(stream)
    return fps if fps >= SLOWEST_FPS else fps * math.ceil(SMOOTH_FPS / fps - 1e-6)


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
