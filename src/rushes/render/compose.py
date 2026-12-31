"""Compose one window, join the windows, encode once (ADR 0006 decisions 3-4, video-use rules).

Every read conforms to CFR first (``media.cfr_filter``, exact rational rate, so a frame's PTS is its frame index) and
cuts by frame index with ``trim=start_pts:end_pts``; input seeking (``-ss`` with ``-copyts``) only skips decoding and
never moves a cut. Inside a window: base picture (mezzanine or source pieces, redaction blurs on the source frame first, then the picture filter plan,
then the camera moves of ``work/moves.json`` per run, at source resolution before the fit, ``rushes.render.camera``),
then the camera picture-in-picture, then the overlays bottom to top, each PTS-shifted so its own frame 0 lands on its
``out0``, then captions (ASS, output time) last. Temporary parts use lossless FFV1. The joined picture is encoded once.
"""

from __future__ import annotations

import functools
import re
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from math import ceil
from pathlib import Path
from types import MappingProxyType

from .. import exposure_match, sdr
from .. import redact as redact_mod
from ..hardware import EncoderChoice
from ..holds import split as split_holds
from ..media import (
    Colour,
    audio_streams,
    cfr_filter,
    conformed_frame_count,
    count_frames,
    fps_rational,
    grid_start_s,
    last_picture,
    output_colour,
    picture_end,
    probe,
    seek_args,
    video_stream,
)
from ..pipeline import StageFailed
from ..stages.picture import fit_chain
from ..timeline import TAIL_CLONE
from ..util import any_of, filter_script_flag, log, put_in_place
from . import ff, sound_peaks
from .aside import Framing, framing_filter
from .camera import Seg, move_filter
from .windows import Window

SEEK_MARGIN_S = (
    0.5  # the read starts from a keyframe shown this long before the first needed frame, or earlier (`media.seek_args`)
)

PAST_END_S = 0.5  # a plan may ask for this much past a file's end (containers round their lengths): more is another file


@dataclass(frozen=True)
class Source:
    """A run of frames from one file: frames ``[start, start + frames)`` of its CFR-conformed stream, or with ``hold``
    frame ``start`` repeated ``frames`` times (a still over kept speech that runs on over another shot, ``rushes.holds``)."""

    path: str
    start: int
    frames: int
    tail_clone: int = TAIL_CLONE
    hold: bool = False
    plain: str = ""  # `sdr.filters` of a file `ingest` did not see (an intro inside a Short)


@dataclass
class WindowSources:
    """Everything a window reads. ``base`` (and ``cam``) are runs placed back to back on the output from frame 0:
    ``(output frame where the run starts, Source)``, one per kept piece."""

    fps: float
    rate: str  # the exact output rate, e.g. "30000/1001"
    width: int
    height: int
    pix_fmt: str
    base: list[tuple[int, Source]]
    overlays: dict[str, dict] = field(default_factory=dict)  # id -> overlay manifest entry
    pre: list[str] = field(default_factory=list)  # picture plan filters (denoise, LUT, grade)
    cam_pre: list[str] = field(default_factory=list)  # the measured grade for the semantic camera role
    match: list[tuple] = field(default_factory=list)
    cam_match: list[tuple] = field(default_factory=list)
    fit: str = "pad"
    cam: list[tuple[int, Source]] | None = None
    pip: dict | None = None
    fontsdir: str | None = None
    colour: Colour | None = None  # decided once per render; None: untagged default for the output height
    redact: dict[str, dict] = field(default_factory=dict)  # id -> blur box (redact.as_windows), box in source coordinates
    src_size: tuple[int, int] | None = None  # source frame size the redaction boxes are normalised to
    base_rush: str = "main"  # the rush the base runs read (a Short of a screen + camera take: "cam"), whose boxes blur it
    cam_size: tuple[int, int] | None = None  # the camera rush's frame size, for its own redaction boxes
    # a derived picture (a Short): the fit makes the base ``base_size`` (default width x height), then ``post`` (filters
    # on the assembled base, frames stamped in output time) makes it width x height before overlays and captions
    base_size: tuple[int, int] | None = None
    post: list[str] = field(default_factory=list)
    framing: list[Framing] = field(default_factory=list)  # the speaker moved aside for large type (output frames)
    moves: list[Seg] = field(default_factory=list)  # camera moves on the base picture only (output frames)
    dissolves: Mapping[int, int] | frozenset[int] = field(default_factory=dict)  # cut frame -> mixed frames on each side
    hwdec: dict[str, tuple[list[str], str]] = field(default_factory=dict)  # recordings the GPU decodes (`render.hwdec`)
    warn: Callable[[str], None] | None = None  # tells the user something while the step goes on (the run's event stream)
    held: set[str] = field(default_factory=set)  # recordings whose early end the user was told

    @property
    def col(self) -> Colour:
        return self.colour or output_colour(None, self.height)

    def runs(self, which: str, f0: int, f1: int) -> list[Source]:
        """The parts of the ``base`` or ``cam`` runs that fall in output frames ``[f0, f1)``, in order."""
        out: list[Source] = []
        for at, s in getattr(self, which) or []:
            a, b = max(f0, at), min(f1, at + s.frames)
            if b > a:
                out.append(Source(s.path, s.start if s.hold else s.start + (a - at), b - a, s.tail_clone, s.hold, s.plain))
        return out


def held_runs(at: int, path: str, start: int, frames: int, hold, tail_clone: int = TAIL_CLONE) -> list[tuple[int, Source]]:
    """One piece placed on output frame ``at``, read from frame ``start`` of ``path``, as ``(output frame, Source)``
    runs: its own frames, and each held stretch (``Piece.hold``) as a still (``rushes.holds.split``)."""
    return [(at + k, Source(path, a, n, tail_clone, held)) for k, a, n, held in split_holds(start, frames, hold)]


def _fan(src: str, names: list[str]) -> str:
    return f"{src}split={len(names)}" + "".join(f"[{x}]" for x in names) if len(names) > 1 else f"{src}null[{names[0]}]"


def dissolve_pair(
    a: str,
    b: str,
    na: int,
    tag: str,
    nb: int = 2,
    keep: str = "both",
    mix: int = 1,
) -> tuple[list[str], str | None, str | None]:
    """Crossfade the last/first ``mix`` frames of two runs in place, adding or losing no frames."""
    n = tag
    mix = max(1, min(int(mix), na, nb))
    use_a, use_b = keep in ("both", "a"), keep in ("both", "b")
    head, tail = use_a and na > mix, use_b and nb > mix
    used = [u for u in (use_a, use_b) if u]
    last = [f"{n}al{i}" for i in range(len(used))]
    first = [f"{n}bf{i}" for i in range(len(used))]
    lines = [_fan(a, ([f"{n}ah"] if head else []) + [f"{n}al"]), _fan(b, [f"{n}bf"] + ([f"{n}bt"] if tail else []))]
    if head:
        lines.append(f"[{n}ah]trim=end_frame={na - mix},setpts=PTS-STARTPTS[{n}head]")
    # A previous concat rounded timestamps to microseconds. Pair frames by index on the same clock
    # or blend can emit an extra picture between ticks. The joined runs get their output times later.
    lines.append(f"[{n}al]trim=start_frame={na - mix},settb=AVTB,setpts=N,{_fan('', last).lstrip()}")
    lines.append(f"[{n}bf]trim=end_frame={mix},settb=AVTB,setpts=N,{_fan('', first).lstrip()}")
    if tail:
        lines.append(f"[{n}bt]trim=start_frame={mix},setpts=PTS-STARTPTS[{n}tail]")
    denominator = 2 * mix + 1
    j = 0
    if use_a:
        lines.append(f"[{n}al{j}][{n}bf{j}]blend=all_expr='A*({2 * mix + 1}-N)/{denominator}+B*N/{denominator}'[{n}m0]")
        j += 1
    if use_b:
        lines.append(f"[{n}al{j}][{n}bf{j}]blend=all_expr='A*({mix + 1}-N)/{denominator}+B*({mix}+N)/{denominator}'[{n}m1]")
    out_a = out_b = None
    if use_a:
        lines.append(f"[{n}head][{n}m0]concat=n=2:v=1:a=0[{n}A]" if head else f"[{n}m0]null[{n}A]")
        out_a = f"[{n}A]"
    if use_b:
        lines.append(f"[{n}m1][{n}tail]concat=n=2:v=1:a=0[{n}B]" if tail else f"[{n}m1]null[{n}B]")
        out_b = f"[{n}B]"
    return lines, out_a, out_b


def apply_dissolves(
    g: list[str], labels: list[str], frames: list[int], at: int, cuts: Mapping[int, int] | frozenset[int], tag: str,
    drop_first: bool = False, drop_last: bool = False,
) -> list[str]:  # fmt: skip
    """Dissolve the joins of consecutive runs (output frame of each join in ``cuts``). ``drop_first`` / ``drop_last``:
    the first / last run is a single neighbouring frame read only for its join, and is not part of the result."""
    labels = list(labels)
    pos = at
    last = len(labels) - 2
    for k in range(len(labels) - 1):
        pos += frames[k]
        if pos in cuts:
            keep = "b" if drop_first and k == 0 else "a" if drop_last and k == last else "both"
            mix = int(cuts[pos]) if isinstance(cuts, Mapping) else 1
            lines, la, lb = dissolve_pair(labels[k], labels[k + 1], frames[k], f"{tag}d{k}_", frames[k + 1], keep, mix)
            g += lines
            labels[k] = la or labels[k]
            labels[k + 1] = lb or labels[k + 1]
    return labels[int(drop_first) : len(labels) - int(drop_last)]


def _labels(chain: str, prefix: str) -> str:
    return re.sub(r"\[(\w+)\]", lambda m: f"[{prefix}{m.group(1)}]", chain)


def _esc(p: str | Path) -> str:
    """``p`` as it goes between the single quotes of a filter option. The graph parser takes no escape inside quotes, so
    an apostrophe closes them, stands escaped (once for each of ffmpeg's two parsers) and opens them again."""
    return str(p).replace("\\", "/").replace(":", "\\:").replace("'", "\\'\\''")


def ass_filter(ass: Path, fontsdir: str | None) -> str:
    return f"ass='{_esc(ass)}'" + (f":fontsdir='{_esc(fontsdir)}'" if fontsdir else "")


def run_chain(
    inp: str,
    start: int,
    frames: int,
    fps: float,
    out: str,
    colour: Colour | None = None,
    *,
    tail_clone: int = TAIL_CLONE,
    hold: bool = False,
    plain: str = "",
) -> str:
    """``[inp]`` -> exactly ``frames`` frames from index ``start`` of the CFR stream -> ``[out]`` (PTS from 0).

    Start the CFR clock before the requested frame so ffmpeg holds the first picture if video starts late,
    keeping enough preroll to clone the last frame even for a run entirely past EOF.
    ``tpad`` clones the last frame through the caller's delay-aware tail allowance so a run that ends on or just past
    the file's last frame is never short;
    ``colour`` tags the frames with the master's colour (and converts full range to limited).
    ``hold``: frame ``start`` alone, cloned to ``frames`` frames (a still).
    ``plain``: the filters that bring the file to ordinary colours first (``Source.plain``)."""
    tag = (f",{plain}" if plain else "") + (f",{colour.setparams() if plain else colour.tag()}" if colour else "")
    start_s = grid_start_s(start - tail_clone - 1, fps)
    end, still = (start + 1, f",tpad=stop_mode=clone:stop={frames - 1}") if hold else (start + frames, "")
    return (
        f"[{inp}]{cfr_filter(fps)}:start_time={start_s:.9f},tpad=stop_mode=clone:stop={max(0, int(tail_clone))},"
        f"trim=start_pts={start}:end_pts={end},setpts=PTS-STARTPTS{still}{tag}[{out}]"
    )


def output_pts(rate: str, f0: int) -> str:
    """Frame N of a window that starts on output frame ``f0`` is stamped with its output time (captions, overlays)."""
    # Concat uses microseconds, CFR inputs use frame ticks. Dividing through seconds can truncate
    # an overlay PTS one tick early, making framesync pass the base through at the window end.
    r = Fraction(rate)
    return f"settb=1/{r.numerator},setpts=(N+{f0})*{r.denominator}"


MIN_FADE_S = 1e-6  # a shorter fade is no fade
FRAME_EPS_S = 1e-4  # far below half a frame at any rate: a frame-exact boundary compared with a frame's own time

EASE_STEPS = 6  # an eased fade is this many linear pieces through the smoothstep curve


def ease_knots(t0: float, d: float, kind: str, steps: int = EASE_STEPS) -> list[tuple[float, float]]:
    """``(time, alpha)`` knots of a smoothstep fade over ``[t0, t0 + d]`` (``kind`` ``in`` rises 0 -> 1, ``out`` falls)."""
    out = []
    for k in range(steps + 1):
        x = k / steps
        v = 3 * x * x - 2 * x**3
        out.append((t0 + d * x, v if kind == "in" else 1 - v))
    return out


def _eased(t0: float, d: float, kind: str) -> str:
    """Linear ``fade`` pieces, each enabled over its own stretch only, that together follow ``ease_knots``: outside
    its stretch a piece passes the frame through, so exactly one piece shapes the alpha at any time. The first fade-in
    piece also covers everything before the fade (transparent), the last fade-out piece everything after it."""
    ks = ease_knots(t0, d, kind)
    spans = []
    for (ta, va), (tb, vb) in zip(ks, ks[1:]):
        slope = abs(vb - va) / (tb - ta)
        st = ta - (va if kind == "in" else 1 - va) / slope
        spans.append((ta, va, tb, vb, slope, st))
    if any(st < 0 for _ta, _va, _tb, _vb, _slope, st in spans):
        # ffmpeg rejects a negative fade start. This happens only for a smooth fade at the very beginning of the
        # timeline, whose later chord mathematically intercepts before zero; use one legal linear fade there.
        return f",fade=t={kind}:st={t0:.6f}:d={d:.6f}:alpha=1"
    out = ""
    n = len(ks) - 1
    for k, (ta, _va, tb, _vb, slope, st) in enumerate(spans):
        if kind == "in" and k == 0:
            en = f"lt(t,{tb:.6f})"
        elif kind == "out" and k == n - 1:
            en = f"gte(t,{ta:.6f})"
        else:
            en = f"gte(t,{ta:.6f})*lt(t,{tb:.6f})"
        out += f",fade=t={kind}:st={st:.6f}:d={1 / slope:.6f}:alpha=1:enable='{en}'"
    return out


def fade_filters(o: dict) -> str:
    """Alpha fades of an overlay (``fade = {in, out}`` seconds, inside ``[out0, out1)``), in output time: a crossfade
    with what lies under it; ``ease = "smooth"`` follows a smoothstep curve (``_eased``) instead of a straight line.
    "" without fades, so every other overlay's graph is unchanged."""
    fd = o.get("fade") or {}
    a, b = float(fd.get("in") or 0), float(fd.get("out") or 0)
    smooth = fd.get("ease") == "smooth"
    out0, out1 = float(o["out0"]), float(o["out1"])
    shown = out1 - max(out0, 0.0)  # the stretch of the span that lies on the timeline (a Short starts mid-span)
    out = ""
    if a > 0 and out0 >= 0:  # a span that began before the timeline is already on screen at frame 0: no fade-in
        d = min(a, shown)
        if d > MIN_FADE_S:
            out += _eased(out0, d, "in") if smooth else f",fade=t=in:st={out0:.6f}:d={d:.6f}:alpha=1"
    if b > 0 and out1 > 0:
        d = min(b, shown)
        if d > MIN_FADE_S:
            t0 = out1 - d
            out += _eased(t0, d, "out") if smooth else f",fade=t=out:st={t0:.6f}:d={d:.6f}:alpha=1"
    return out


STILL_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def _is_still(path: str) -> bool:
    return Path(path).suffix.lower() in STILL_SUFFIXES


def _input(path: str, start: int, fps: float, seek: bool = True) -> list[str]:
    t = start / fps - SEEK_MARGIN_S if seek else 0.0
    return seek_args(path, t) + ["-i", path]


class WindowFailed(StageFailed):
    """ffmpeg did not finish a window. ``returncode`` tells a program the system stopped from one that failed."""

    def __init__(self, message: str, returncode: int) -> None:
        super().__init__(message)
        self.returncode = returncode


def compose_window(
    w: Window, sources: WindowSources, ass: Path | None, enc: EncoderChoice, dst: Path, *, threads: int | None = None
) -> None:
    """Write window ``w`` as exactly ``w.frames`` frames: base, picture-in-picture, overlays, then captions last.

    A recording whose picture ends earlier than its file does (uneven frame times, a project read by an older version)
    leaves the window short. It is then made once more, read from the start and with that recording's last picture held to
    the planned length, and the log and the event stream say so. A picture is not held past the end of its file (``PAST_END_S``): a plan
    that asks for more (a recording replaced by a shorter one) fails, and so does a read that reports errors, which is
    damage, not an early end. ``threads``: at most this many for each decoder, the filters and the encoder (windows side
    by side, `rushes.render.several`)."""
    n, card = w.frames, sources.hwdec
    asked, held = sources, []
    # the count is right too without the other half of a dissolve, and without the camera in the corner
    if read_span(w, sources, "base") != (w.f0, w.f1) or (sources.cam and sources.pip):
        sources, held = _held_to_the_end(w, asked)
    r, got = _write_window(w, sources, ass, enc, dst, threads=threads, hwdec=card)
    # At -v error, stderr can flag a damaged decode even when ffmpeg writes the expected count and exits successfully.
    if card and (r.returncode != 0 or got != n or r.stderr.strip()):
        log(f"render: window {w.f0}-{w.f1} did not come out with the GPU's decoder; the rest is decoded in software")
        asked.hwdec = {}
        r, got = _write_window(w, sources, ass, enc, dst, threads=threads)
    if r.returncode == 0 and got < n:
        dst.unlink(missing_ok=True)
        sources, held = _held_to_the_end(w, asked)
        again, whole = _write_window(w, sources, ass, enc, dst, threads=threads, seek=False)
        if again.returncode == 0 and whole == n and not again.stderr.strip():
            _say_held(held, asked)
            return
        if again.returncode == 0 and whole == n:
            names = sorted({Path(h.path).name for h in held})
            raise StageFailed(
                f"window {w.f0}-{w.f1}: wrote {got} frames, the plan needs {n}, and {' and '.join(names) or 'a recording'} has "
                f"parts that cannot be read:\n{again.stderr[-800:]}",
                kind="gate_failed",
                fix="copy the recording from the camera again, or convert it once, then run the edit again",
            )
        raise StageFailed(f"window {w.f0}-{w.f1}: wrote {got} frames, the plan needs {n}", kind="gate_failed")
    if r.returncode != 0:
        raise WindowFailed(f"window {w.f0}-{w.f1} failed:\n{r.stderr[-1500:]}", r.returncode)
    if got != n:
        raise StageFailed(f"window {w.f0}-{w.f1}: wrote {got} frames, the plan needs {n}", kind="gate_failed")
    _say_held(held, asked)


@dataclass(frozen=True)
class _Held:
    """Output frames ``[f0, f1)`` that show the last picture of a recording, which comes ``ends_s`` seconds into it."""

    path: str
    ends_s: float
    f0: int
    f1: int


def read_span(w: Window, sources: WindowSources, which: str) -> tuple[int, int]:
    """The output frames window ``w`` reads of the ``base`` or ``cam`` runs. A window that intersects a crossfade reads the
    whole crossfade; it is trimmed back after the mix. This also makes a many-frame dissolve identical whether an overlay
    split put its cut on a window boundary or inside it."""
    lo, hi = w.f0, w.f1
    if which == "base" and sources.dissolves:
        cuts = sources.dissolves
        spans = list(cuts.items() if isinstance(cuts, Mapping) else ((f, 1) for f in cuts))
        changed = True
        while changed:
            changed = False
            for cut, side in spans:
                if int(cut) - int(side) < hi and lo < int(cut) + int(side):
                    nlo, nhi = min(lo, int(cut) - int(side)), max(hi, int(cut) + int(side))
                    changed = changed or (nlo, nhi) != (lo, hi)
                    lo, hi = nlo, nhi
    return lo, hi


def _held_to_the_end(w: Window, sources: WindowSources) -> tuple[WindowSources, list[_Held]]:
    """``sources`` with the last picture of each recording that ends too early in window ``w`` held as long as the window
    asks, and where that is. Raises StageFailed when the window asks for more than the recording's file holds; the camera
    in the corner may stop before the main recording does and is held to its end, as the ingest plans it."""
    fps, held = sources.fps, []
    longer: dict[str, list[tuple[int, Source]] | None] = {"base": sources.base, "cam": sources.cam}
    for which, runs in longer.items():
        new = []
        lo, hi = read_span(w, sources, which)
        for at, s in runs or []:
            a, b = max(lo, at), min(hi, at + s.frames)  # the part of the run this window reads
            first, last = (s.start, s.start + 1) if s.hold else (s.start + a - at, s.start + b - at)
            if b > a:
                st = Path(s.path).stat()
                sure, pictures, whole, length = _frames_in(s.path, st.st_size, st.st_mtime_ns, fps)
                if which == "base" and last > whole + s.tail_clone:
                    name = Path(s.path).name
                    raise StageFailed(
                        f"window {w.f0}-{w.f1}: the plan needs {name} up to {last / fps:.1f} s, but it is {length:.1f} s long",
                        kind="gate_failed",
                        fix="if the recording was replaced by another one, run the edit again from the ingest step",
                    )
                if last > pictures + s.tail_clone:
                    k = a if s.hold else max(a, a + sure - first)
                    held.append(_Held(s.path, sure / fps, k, b))
                if last > sure + s.tail_clone:
                    s = replace(s, tail_clone=last - sure + s.tail_clone)  # more than enough: the run is cut to length
            new.append((at, s))
        longer[which] = new if runs is not None else None
    return replace(sources, base=longer["base"] or [], cam=longer["cam"], hwdec={}), held


@functools.lru_cache(maxsize=256)
def _frames_in(path: str, size: int, mtime_ns: int, fps: float) -> tuple[int, int, int, float]:  # noqa: ARG001 - the same file still
    """``(frames before the last picture, frames to its end, frames a plan may ask for, the file's length in seconds)`` at
    ``fps``. FFmpeg gives the last picture its time on screen only where the file says how long it is. A file that does not
    say when its pictures are shown (H.264 in AVI) is taken to show them for as
    long as it says its picture is."""
    pr = probe(path)
    fmt = pr.get("format") or {}
    length = float(fmt.get("duration") or 0.0)
    last = last_picture(path, pr)
    if last is None:
        sure = pictures = round((picture_end(pr) or length) * fps) or sys.maxsize
        return sure, pictures, max(pictures, ceil((length + PAST_END_S) * fps)), length
    sure = round(max(0.0, last - float(fmt.get("start_time") or 0.0)) * fps)
    pictures = max(sure, ceil((picture_end(pr, path) or 0.0) * fps - 0.01))
    return sure, pictures, max(pictures, ceil((length + PAST_END_S) * fps)), max(length, pictures / fps)


def runs_past(path: str, last: int, tail_clone: int, fps: float) -> bool:
    """Whether a plan that reads ``path`` up to frame ``last`` asks for more than its picture and the planned hold give."""
    st = Path(path).stat()
    return last > _frames_in(path, st.st_size, st.st_mtime_ns, fps)[1] + tail_clone


def _say_held(held: list[_Held], sources: WindowSources) -> None:
    for h in held:
        text = f"the last picture of {Path(h.path).name} comes at {h.ends_s:.2f} s; the edit needs it for longer, so it is held"
        log(f"WARNING: render: {text} for {(h.f1 - h.f0) / sources.fps:.2f} s (frames {h.f0}-{h.f1})")
        if sources.warn is not None and h.path not in sources.held:  # once for each recording, not for each window
            sources.held.add(h.path)
            sources.warn(f"{text} from there on")


def _part(dst: Path) -> Path:
    return dst.with_name(dst.stem + ".part" + dst.suffix)


def _box(o: dict, sources: WindowSources, gx: int, gy: int) -> tuple[int, int, int, int]:
    box = o.get("box") or {"x": 0, "y": 0, "w": 1, "h": 1}
    W, H = sources.width, sources.height
    bw, bh = max(2, round(float(box["w"]) * W / 2) * 2), max(2, round(float(box["h"]) * H / 2) * 2)
    bx, by = round(float(box["x"]) * W) // gx * gx, round(float(box["y"]) * H) // gy * gy
    return bx, by, bw, bh


def _write_window(
    w: Window,
    sources: WindowSources,
    ass: Path | None,
    enc: EncoderChoice,
    dst: Path,
    *,
    threads: int | None = None,
    seek: bool = True,
    hwdec: Mapping[str, tuple[list[str], str]] = MappingProxyType({}),
) -> tuple[subprocess.CompletedProcess, int]:
    """One attempt at `compose_window`: ffmpeg's result and the frames it wrote. ``dst`` stands only when both are right.
    ``seek``: False reads every recording from its start."""
    S, n = sources, w.frames
    W, H, fps = S.width, S.height, S.fps
    inputs: list[list[str]] = []
    g: list[str] = []

    def add(path: str, start: int = 0, still: bool = False) -> int:
        # a still image is looped at the output rate (no seek: every frame is the same picture)
        inputs.append(["-loop", "1", "-framerate", S.rate, "-i", path] if still else _input(path, start, fps, seek))
        return len(inputs) - 1

    def picture(which: str, per_run: str | Callable[[int, int], str]) -> str:
        lo, hi = read_span(w, S, which)
        runs = S.runs(which, lo, hi)
        if sum(r.frames for r in runs) != hi - lo:
            raise StageFailed(f"window {w.f0}-{w.f1}: the {which} runs cover {sum(r.frames for r in runs)} of {hi - lo} frames")
        labels, counts = [], []
        at = lo
        for k, r in enumerate(runs):  # per run: exact frames, then the plan (fit, LUT...) to a common W x H for concat
            i, pfx = add(r.path, r.start), f"{which}{k}_"
            inp = f"{i}:v"
            if r.path in hwdec:  # back from the card in its own layout: the file's format again, bit for bit
                inputs[i] = [*hwdec[r.path][0], *inputs[i]]
                g.append(f"[{i}:v]format={hwdec[r.path][1]}[{pfx}sw]")
                inp = f"{pfx}sw"
            held = {"tail_clone": r.tail_clone, "hold": r.hold, "plain": r.plain}
            g.append(run_chain(inp, r.start, r.frames, fps, f"{pfx}in", S.col, **held))
            g.append(_labels(per_run(at, r.frames) if callable(per_run) else per_run, pfx))
            labels.append(f"[{pfx}out]")
            counts.append(r.frames)
            at += r.frames
        if which == "base" and S.dissolves:  # cut covers: the camera picture never dissolves
            labels = apply_dissolves(g, labels, counts, lo, S.dissolves, "base")
        joined = "".join(labels)
        if len(labels) > 1:
            g.append(f"{joined}concat=n={len(labels)}:v=1:a=0[{which}c]")
        else:
            g.append(f"{joined}null[{which}c]")
        trim = f"trim=start_frame={w.f0 - lo}:end_frame={w.f1 - lo},setpts=PTS-STARTPTS," if (lo, hi) != (w.f0, w.f1) else ""
        g.append(f"[{which}c]{trim}{output_pts(S.rate, w.f0)}[{which}]")
        return which

    pre = "".join("," + f for f in S.pre)
    blurs = [i for i in w.overlays if i in S.redact and S.redact[i].get("rush", "main") == S.base_rush]
    head, last = [], "in"  # redaction blurs run on the source picture, before the plan and the fit
    if blurs:
        if not S.src_size:
            raise StageFailed("redaction boxes need the source size", kind="internal", fix="re-run the ingest stage")
        for k, oid in enumerate(blurs):
            head += redact_mod.blur_filters(last, f"rb{k}", S.redact[oid]["box"], *S.src_size, f"rd{k}")
            last = f"rb{k}"
    cam_blurs = [i for i in w.overlays if i in S.redact and S.redact[i].get("rush") == "cam"]
    cam_head, cam_last = [], "in"  # the camera's own boxes, on the camera picture before its grade and scale
    if cam_blurs and S.cam and S.pip:
        if not S.cam_size:
            raise StageFailed("camera redaction boxes need the camera size", kind="internal", fix="re-run the ingest stage")
        for k, oid in enumerate(cam_blurs):
            cam_head += redact_mod.blur_filters(cam_last, f"cb{k}", S.redact[oid]["box"], *S.cam_size, f"cd{k}")
            cam_last = f"cb{k}"

    def base_chain(at: int, frames: int) -> str:  # the move (if any) after the plan, before the fit's one scale
        mv = move_filter(S.moves, at, frames)
        return (
            ";".join([*head, f"[{last}]null{pre}{exposure_match.filters(S.match, at, frames)}{',' + mv if mv else ''}[pre]"])
            + ";"
            + fit_chain(S.fit, *(S.base_size or (W, H))).replace("[in]", "[pre]")
        )

    cur = picture("base", base_chain)
    if S.post:
        g.append(f"[{cur}]" + ",".join(S.post) + "[post]")
        cur = "post"
    if aside := framing_filter(S.framing, w.f0, n):
        g.append(f"[{cur}]{aside}[aside]")
        cur = "aside"
    if S.cam and S.pip:
        pp = S.pip
        cw = int(W * pp["size"]) // 2 * 2
        m = int(W * pp["margin"])
        x = f"W-w-{m}" if pp["corner"].endswith("right") else f"{m}"
        y = f"H-h-{m}" if pp["corner"].startswith("bottom") else f"{m}"
        cp = "".join("," + f for f in S.cam_pre)

        def camera_chain(at: int, frames: int) -> str:
            correction = exposure_match.filters(S.cam_match, at, frames)
            return ";".join([*cam_head, f"[{cam_last}]null{cp}{correction},scale={cw}:-2:flags=lanczos,setsar=1[out]"])

        cam = picture("cam", camera_chain)
        g.append(f"[{cur}][{cam}]overlay={x}:{y}:eof_action=pass[pip]")
        cur = "pip"
    # Overlays blend in 4:4:4 at the delivery depth and the picture is converted to its delivery format once, at the
    # tail: a card's sharpest pixels (small text, brand colours) never have their chroma subsampled before the blend.
    # A 4:2:0 picture goes up by repeating each chroma sample and comes back down by averaging the same 2x2 block, so
    # everything outside the cards is returned bit for bit.
    out_fmt = enc.pix_fmt or S.pix_fmt or ""
    deep = re.search(r"p1[0-6]", out_fmt) is not None
    blend, ov_fmt = ("yuv444p10", "yuva444p10le") if deep else ("yuv444", "yuva444p")
    shown = [i for i in w.overlays if i not in S.redact]
    exact = bool(shown) and "420" in out_fmt
    # A card sits on the delivery's chroma grid: at an odd row (or column) of a 4:2:0 (4:2:2) picture its edge rows
    # would share each chroma sample with the picture beside them, and a thin brand-colour edge comes out half its
    # colour. Rounded down, as the 4:2:0 blend before #386 placed it (a 480p draft puts a 720p lower third at y=281).
    gx, gy = (2, 2 if "420" in out_fmt else 1) if re.search(r"42[02]", out_fmt) else (1, 1)
    if exact:
        g.append(f"[{cur}]scale=flags=neighbor,format={'yuv444p10le' if deep else 'yuv444p'}[full]")
        cur = "full"
    for k, oid in enumerate(shown):
        o = S.overlays[oid]
        plate = o.get("plate") or {}
        if plate:
            sigma = float(plate.get("blur") or 0.0)
            dim = float(plate.get("dim") or 0.0)
            gain = max(0.0, 1.0 - dim)
            blur = f",gblur=sigma={sigma:.3f}:steps=2" if sigma > 0 else ""
            g.append(f"[{cur}]colorchannelmixer=rr={gain:.4f}:gg={gain:.4f}:bb={gain:.4f}{blur}[plate{k}]")
            cur = f"plate{k}"
        clip = o.get("clip")
        if not clip or not Path(clip).exists():
            raise StageFailed(f"overlay {oid!r}: clip {clip!r} not found", fix="re-run the stage that registered the overlay")
        k0 = w.f0 - round(float(o["out0"]) * fps)  # the overlay's own frame 0 sits on its out0 (PTS shift)
        i = add(str(clip), k0, still=_is_still(str(clip)))
        bx, by, bw, bh = _box(o, S, gx, gy)
        g.append(
            f"[{i}:v]{cfr_filter(fps)},trim=start_pts={k0}:end_pts={k0 + n},{output_pts(S.rate, w.f0)},"
            f"scale={bw}:{bh}:flags=lanczos:{S.col.to_rgb_overlay()},format={ov_fmt}{fade_filters(o)}[ov{k}]"
        )
        g.append(f"[{cur}][ov{k}]overlay={bx}:{by}:eof_action=pass:format={blend}[c{k}]")
        cur = f"c{k}"
    tail = [ass_filter(ass, S.fontsdir)] if ass is not None else []  # captions last, in output time
    tail.append(("scale=flags=area," if exact else "") + f"format={enc.pix_fmt or S.pix_fmt}")
    g.append(f"[{cur}]" + ",".join(tail) + "[v]")
    dst.parent.mkdir(parents=True, exist_ok=True)
    gf = dst.with_suffix(".filter")
    gf.write_text(";\n".join(g), encoding="utf-8")
    tmp = _part(dst)
    cmd = ["ffmpeg", "-v", "error", "-y", "-copyts", "-start_at_zero"]
    each = [] if threads is None else ["-threads", str(threads)]
    if threads is not None:
        cmd += ["-filter_complex_threads", str(threads)]
    for i in inputs:
        cmd += [*each, *i]
    cmd += [filter_script_flag(), str(gf), "-map", "[v]", "-an", *enc.cargs, *each, *S.col.args()]
    cmd += ["-pix_fmt", enc.pix_fmt or S.pix_fmt, "-fps_mode", "passthrough", "-frames:v", str(n), str(tmp)]
    r = ff.ffmpeg(cmd)
    try:
        got = count_frames(tmp) if r.returncode == 0 else 0
    except (OSError, subprocess.CalledProcessError):  # not one frame: ffmpeg left no video stream to count
        got = 0
    if r.returncode == 0 and got == n:
        put_in_place(tmp, dst)
    else:
        tmp.unlink(missing_ok=True)
    return r, got


def concat_windows(parts: list[tuple[Path, int]], fps: float, dst: Path) -> None:
    """Join the lossless parts: an ffconcat list (``dst``) with each part's explicit duration (frames / fps), read by
    the delivery encode as one stream (no joined copy on disk). Every part's frame count is checked first."""
    lines = ["ffconcat version 1.0"]
    for p, frames in parts:
        got = count_frames(p)
        if got != frames:
            raise StageFailed(f"{Path(p).name} has {got} frames, the plan needs {frames}", kind="gate_failed")
        lines += [f"file '{str(Path(p).resolve())}'".replace("\\", "/"), f"duration {frames / fps:.9f}"]
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    put_in_place(tmp, dst)


def soften_part_join(
    a: Path,
    na: int,
    b: Path,
    nb: int,
    mix: int,
    fps: float,
    enc: EncoderChoice,
    col: Colour,
    dst_a: Path,
    dst_b: Path,
) -> int:
    """Crossfade a butt join in place: each side keeps its frame count, and ``2 * mix`` frames share the dissolve.

    Frames are counted here, never timed: both parts have the exact rate already. FFmpeg 6.1's ``blend`` ends its stream at
    the start of its last frame, so an ``fps`` filter behind it dropped that frame and a clone of the one before took its
    place; and two frames with one stamp (``output_pts``) are blended with the wrong frame of the other side."""
    mix = max(1, min(int(mix), na, nb))
    den = 2 * mix + 1
    rate = fps_rational(fps)
    count = output_pts(f"{rate.numerator}/{rate.denominator}", 0)
    graphs = (
        (
            f"[0:v]split=2[h][t];[h]trim=end_frame={na - mix},{count}[head];"
            f"[t]trim=start_frame={na - mix},{count}[at];"
            f"[1:v]trim=end_frame={mix},{count}[bh];"
            f"[at][bh]blend=all_expr='A*({2 * mix}-N)/{den}+B*(N+1)/{den}'[m];"
            f"[head][m]concat=n=2:v=1:a=0[joined]"
            if na > mix
            else f"[0:v]{count}[at];[1:v]trim=end_frame={mix},{count}[bh];"
            f"[at][bh]blend=all_expr='A*({2 * mix}-N)/{den}+B*(N+1)/{den}'[joined]"
        ),
        (
            f"[0:v]trim=start_frame={na - mix},{count}[at];"
            f"[1:v]split=2[h][t];[h]trim=end_frame={mix},{count}[bh];"
            f"[t]trim=start_frame={mix},{count}[tail];"
            f"[at][bh]blend=all_expr='A*({mix}-N)/{den}+B*({mix + 1}+N)/{den}'[m];"
            f"[m][tail]concat=n=2:v=1:a=0[joined]"
            if nb > mix
            else f"[0:v]trim=start_frame={na - mix},{count}[at];[1:v]{count}[bh];"
            f"[at][bh]blend=all_expr='A*({mix}-N)/{den}+B*({mix + 1}+N)/{den}'[joined]"
        ),
    )
    for graph, dst, frames in zip(graphs, (dst_a, dst_b), (na, nb), strict=True):
        graph += f";[joined]{count}[v]"
        tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(a), "-i", str(b), "-filter_complex", graph, "-map", "[v]"]
        cmd += [
            "-an",
            "-frames:v",
            str(frames),
            *enc.cargs,
            *col.args(),
            "-pix_fmt",
            enc.pix_fmt or "yuv420p",
            "-r",
            f"{rate.numerator}/{rate.denominator}",
            str(tmp),
        ]
        res = ff.ffmpeg(cmd)
        if res.returncode != 0:
            tmp.unlink(missing_ok=True)
            raise StageFailed(f"softening insert join {a.name}/{b.name} failed:\n{res.stderr[-1500:]}")
        if count_frames(tmp) != frames:
            tmp.unlink(missing_ok=True)
            raise StageFailed(f"softening insert join changed {dst.name}'s frame count", kind="gate_failed")
        put_in_place(tmp, dst)
    return mix


def conform_bumper(src: Path, sources: WindowSources, enc: EncoderChoice, dst: Path) -> int:
    """An intro/outro clip as a lossless part like the windows: plan size (fit inside, padded), exact rate, the master's
    colour and pixel format. A YUV clip is converted from its own matrix (its tags, or the HD/SD convention when
    untagged), an RGB one with the master's. Returns its frame count (counted, not assumed)."""
    S = sources
    planned = conformed_frame_count(src, S.fps)
    W, H = S.width, S.height
    vs = video_stream(probe(src)) or {}
    conv, plain = S.col.to_rgb_overlay(), sdr.then(src)
    if plain:  # HDR or 10 bits: brought to ordinary colours first
        conv = f"in_color_matrix=bt709:in_range=tv:{conv}"
    elif str(vs.get("pix_fmt", "")).startswith(("yuv", "nv", "p0", "p2")):  # YUV in: read it with its own matrix and range
        own = output_colour(vs)  # tagged, or BT.709 for HD / BT.601 for SD when untagged (as the master decides)
        conv = f"in_color_matrix={own.matrix}:in_range={'pc' if own.src_range == 'pc' else 'tv'}:{conv}"
    vf = (
        f"{cfr_filter(S.fps)},trim=end_frame={planned},{output_pts(S.rate, 0)}{plain},"
        f"scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos:{conv},"
        f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,{S.col.setparams()},"
        f"format={enc.pix_fmt or S.pix_fmt}"
    )
    tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map", "0:v:0", "-vf", vf, "-an", *enc.cargs, *S.col.args()]
    cmd += ["-pix_fmt", enc.pix_fmt or S.pix_fmt, "-fps_mode", "passthrough", "-frames:v", str(planned), str(tmp)]
    r = ff.ffmpeg(cmd)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise StageFailed(f"conforming {src.name} failed:\n{r.stderr[-1500:]}")
    n = count_frames(tmp)
    if n <= 0:
        tmp.unlink(missing_ok=True)
        raise StageFailed(f"{src.name} has no video frames")
    if n != planned:
        tmp.unlink(missing_ok=True)
        raise StageFailed(
            f"conforming {src.name} wrote {n} frames; the shared CFR count is {planned}",
            kind="gate_failed",
        )
    put_in_place(tmp, dst)
    return n


def hold_frame(one: Path, dst: Path, frames: int, fps: float, enc: EncoderChoice, col: Colour) -> None:
    """``frames`` copies of the single frame in ``one``, as a lossless part like the windows (the lead-in hold)."""
    r = fps_rational(fps)
    rate = f"{r.numerator}/{r.denominator}"
    vf = f"loop=loop={frames - 1}:size=1:start=0,{output_pts(rate, 0)}"
    tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(one), "-vf", vf, "-an", "-frames:v", str(frames), *enc.cargs, *col.args()]
    res = ff.ffmpeg([*cmd, "-pix_fmt", enc.pix_fmt or "yuv420p", "-r", rate, str(tmp)])
    if res.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise StageFailed(f"holding the first frame failed:\n{res.stderr[-1500:]}")
    if count_frames(tmp) != frames:
        tmp.unlink(missing_ok=True)
        raise StageFailed(f"the held first frame has the wrong length (need {frames} frames)")
    put_in_place(tmp, dst)


def join_audio(segments: list[tuple], fps: float, dst: Path, channels: int = 1) -> None:
    """PCM audio for the whole master: each segment (a bumper's audio, the finished mix; None = silence) padded or cut
    to exactly its frames' duration, sample boundaries placed cumulatively so nothing drifts. Encoded once later."""
    sr = 48000
    layout = "stereo" if channels >= 2 else "mono"
    cmd = ["ffmpeg", "-v", "error", "-y"]
    g, labels, done, k = [], [], 0, 0
    total = 0
    for segment in segments:
        path, frames = segment[:2]
        start_frame = int(segment[2]) if len(segment) > 2 else 0
        total += frames
        end = round(total * sr / fps)
        ns, done = end - done, end
        if path is not None and audio_streams(probe(path)):
            cmd += ["-i", str(path)]
        else:
            cmd += ["-f", "lavfi", "-i", f"anullsrc=r={sr}:cl={layout}"]
        start_sample = round(start_frame * sr / fps)
        g.append(
            f"[{k}:a]aresample={sr},aformat=sample_fmts=flt:sample_rates={sr}:channel_layouts={layout},"
            f"apad,atrim=start_sample={start_sample}:end_sample={start_sample + ns},asetpts=N/SR/TB[a{k}]"
        )
        labels.append(f"[a{k}]")
        k += 1
    g.append("".join(labels) + f"concat=n={k}:v=0:a=1[a]")
    tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
    r = ff.ffmpeg([*cmd, "-filter_complex", ";".join(g), "-map", "[a]", "-c:a", "pcm_f32le", str(tmp)])
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise StageFailed(f"joining the audio failed:\n{r.stderr[-1500:]}")
    put_in_place(tmp, dst)


def trim_audio(src: Path, start: float, frames: int, fps: float, dst: Path) -> None:
    """Cut one output-frame range from ``src`` to PCM, padding its tail so delivery gets exactly ``frames / fps``.

    Showcase uses this beside :func:`compose_window`: picture keeps its original output timestamps while the selected
    audio range starts at zero for the range delivery encode.
    """
    duration = frames / fps
    tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
    dst.parent.mkdir(parents=True, exist_ok=True)
    result = ff.ffmpeg(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            f"{start:.9f}",
            "-i",
            str(src),
            "-af",
            f"apad,atrim=end={duration:.9f},asetpts=N/SR/TB",
            "-c:a",
            "pcm_f32le",
            str(tmp),
        ]
    )
    if result.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise StageFailed(f"trimming {src.name} for a render range failed:\n{result.stderr[-1500:]}")
    put_in_place(tmp, dst)


def edge_fades(
    fade_in: float, fade_out: float, start_s: float, edit_s: float, *, intro: bool = False, outro: bool = False
) -> list[str]:
    """The picture fade-up and fade-down of the edit (``edl.json`` ``fade_in_s`` / ``fade_out_s``: the source had no room
    for the lead-in or tail beat), as ffmpeg filters on the output timeline: the edit runs ``start_s`` (an intro or a held
    lead-in before it) for ``edit_s`` seconds. Empty when both are 0. ``intro`` / ``outro``: a bumper clip plays before
    / after the edit, so the fade shapes the edit's own frames only (ffmpeg's fade is black outside its span otherwise).
    """
    out = []
    end_s = start_s + edit_s
    if fade_in > 0:
        on = f":enable='gte(t,{start_s - FRAME_EPS_S:.6f})'" if intro else ""
        out.append(f"fade=t=in:st={start_s:.6f}:d={min(fade_in, edit_s / 2):.6f}{on}")
    if fade_out > 0:
        d = min(fade_out, edit_s / 2)
        on = f":enable='lt(t,{end_s - FRAME_EPS_S:.6f})'" if outro else ""
        out.append(f"fade=t=out:st={end_s - d:.6f}:d={d:.6f}{on}")
    return out


def card_box(windows: list[Window], sources: WindowSources) -> tuple[str, str] | None:
    """Cards of one size can share a stream. Place each at its own position in the final encode."""
    if sources.pix_fmt != "yuv420p":
        return None
    boxes = []
    for w in windows:
        if not w.overlays:
            continue
        o = sources.overlays[w.overlays[0]]
        if len(w.overlays) != 1 or o.get("plate") or o.get("fade") or not o.get("clip") or _is_still(o["clip"]):
            return None
        box = _box(o, sources, 2, 2)
        x, y, width, height = box
        if x + width > sources.width or y + height > sources.height:
            return None
        boxes.append((w, box))
    if len({box[2:] for _, box in boxes}) != 1:
        return None
    _, _, width, height = boxes[0][1]
    if width * height >= sources.width * sources.height:
        return None

    def position(axis: int) -> str:
        if len({box[axis] for _, box in boxes}) == 1:
            return str(boxes[0][1][axis])
        # Some overlay versions count positions from one and enabled frames from zero.
        return any_of([f"between(round(t*{sources.rate}),{w.f0},{w.f1 - 1})*{box[axis]}" for w, box in boxes])

    return position(0), position(1)


def prepare_card(w: Window, sources: WindowSources, enc: EncoderChoice, dst: Path, threads: int) -> bool:
    """An opaque card needs no recording. For a translucent one, blend only the rectangle it covers."""
    oid = w.overlays[0]
    o = sources.overlays[oid]
    x, y, width, height = _box(o, sources, 2, 2)
    start = w.f0 - round(float(o["out0"]) * sources.fps)
    graph = (
        f"[0:v]{cfr_filter(sources.fps)},trim=start_pts={start}:end_pts={start + w.frames},setpts=PTS-STARTPTS,"
        f"scale={width}:{height}:flags=lanczos:{sources.col.to_rgb_overlay()},format=yuva444p,split[p][a];"
        "[a]alphaextract,signalstats,metadata=mode=print:key=lavfi.signalstats.YMIN:file=-,nullsink;"
        "[p]scale=flags=area,format=yuv420p[v]"
    )
    each = ["-threads", str(threads)]
    cmd = ["ffmpeg", "-v", "error", "-y", "-copyts", "-start_at_zero", "-filter_complex_threads", str(threads)]
    cmd += [*each, *_input(o["clip"], start, sources.fps), "-filter_complex", graph, "-map", "[v]", "-an"]
    result = ff.ffmpeg([*cmd, *enc.cargs, *each, *sources.col.args(), "-fps_mode", "passthrough", str(dst)])
    if result.returncode or result.stderr.strip():
        return False
    alpha = re.findall(r"^lavfi\.signalstats\.YMIN=(\d+)$", result.stdout, re.MULTILINE)
    if len(alpha) != w.frames or len(set(alpha)) != 1:
        return False
    if alpha[0] != "255":
        # Crop after fitting so the scaling and the 2x2 chroma samples match the full picture.
        patch = replace(
            sources,
            base_size=(sources.width, sources.height),
            width=width,
            height=height,
            post=[f"crop={width}:{height}:{x}:{y}"],
            overlays={oid: o | {"box": None}},
        )
        compose_window(w, patch, None, enc, dst, threads=threads)
    return True


def direct_picture(windows: list[Window], sources: WindowSources, box: tuple[str, str] | None = None) -> tuple[str, str]:
    """At the original output indices, insert a card's rectangle or an entire picture."""
    plain = [w for w in windows if not w.overlays]
    cards = [w for w in windows if w.overlays]
    runs = [r for _, r in sources.base] if box else [r for w in plain for r in sources.runs("base", w.f0, w.f1)]
    keep = any_of([f"between(n,{r.start},{r.start + r.frames - 1})" for r in runs])

    def times(parts: list[Window]) -> str:
        gaps, at, end = [], 0, 0
        for w in parts:
            if w.f0 > end:
                gaps.append(f"gte(N,{at})*{w.f0 - end}")
            at += w.frames
            end = w.f1
        return f"settb=1/({sources.rate}),setpts='N+{any_of(gaps) or '0'}'"

    last = runs[-1]
    base = run_chain("2:v", 0, last.start + last.frames, sources.fps, "take", sources.col, tail_clone=last.tail_clone)
    fit = fit_chain(sources.fit, sources.width, sources.height)
    graph = f"{base};[take]select='{keep}'[in];{fit};[out]format={sources.pix_fmt},"
    if box:
        active = any_of([f"between(n,{w.f0},{w.f1 - 1})" for w in cards])
        graph += f"{times(windows)}[film];[0:v]{times(cards)}[cards];"
        return last.path, graph + f"[film][cards]overlay='{box[0]}':'{box[1]}':eof_action=pass:enable='{active}',"
    return last.path, graph + f"{times(plain)}[plain];[0:v]{times(cards)}[cards];[plain][cards]interleave,"


def encode_delivery(
    src: Path,
    audio: Path,
    enc: EncoderChoice,
    dst: Path,
    *,
    fps: float,
    frames: int,
    audio_bitrate: str = "384k",
    colour: Colour | None = None,
    fades: list[str] | None = None,
    mark: str | None = None,
    direct: tuple[str, str] | None = None,
    filter_threads: int = 2,
) -> None:
    """The single lossy encode: the lossless picture (an ffconcat list of parts, or one file), re-stamped on the
    exact CFR grid, plus the finished audio padded or cut to the picture's duration; colour tags on the output.
    ``fades``: ``edge_fades`` filters, applied on the re-stamped picture. ``mark``: a `rushes.render.watermark.chain`
    (``[wm_in]`` to ``[wm_out]``) laid over the re-stamped picture before the fades. Runs under the stall watchdog
    (`rushes.render.ff.delivery_encode`): a stuck encode is retried or fails, it never hangs the run."""
    r = fps_rational(fps)
    rate = f"{r.numerator}/{r.denominator}"
    vf = [output_pts(rate, 0), *(fades or []), "format=yuv420p", *enc.vf_tail]
    if mark:
        vf = [f"{output_pts(rate, 0)}[wm_in];{mark};[wm_out]{vf[1]}", *vf[2:]]
    tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
    demux = ["-f", "concat", "-safe", "0"] if Path(src).suffix == ".ffconcat" else []
    cmd = ["ffmpeg", "-v", "error", "-y", *enc.pre, *demux, "-i", str(src), "-i", str(audio)]
    if direct:
        path, graph = direct
        script = src.with_suffix(".filter")
        script.write_text(graph + ",".join(vf) + "[v]", encoding="utf-8")
        if enc.accel == "cpu":
            cmd += ["-filter_complex_threads", str(filter_threads)]
        cmd += ["-i", path, filter_script_flag(), str(script), "-map", "[v]", "-map", "1:a"]
    else:
        cmd += ["-map", "0:v", "-map", "1:a", "-vf", ",".join(vf)]
    cmd += [*enc.cargs, *(colour.args() if colour else []), "-r", rate, "-frames:v", str(frames)]

    def build(bitrate: str) -> list[str]:
        aud = ["-af", "apad", *ff.AAC, "-b:a", bitrate, "-ar", "48000", "-ac", "2", "-t", f"{frames / float(r):.6f}"]
        return [*cmd, *aud, "-movflags", "+faststart", str(tmp)]

    res = ff.delivery_encode(build, audio_bitrate, f"delivery encode with {enc.encoder}")
    if res.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise StageFailed(f"delivery encode with {enc.encoder} failed:\n{res.stderr[-1500:]}")
    if direct:
        try:
            complete = not res.stderr.strip() and count_frames(tmp) == frames
        except (OSError, ValueError, subprocess.CalledProcessError):
            complete = False
        if not complete:
            tmp.unlink(missing_ok=True)
            raise StageFailed("Rushes could not verify the pictures read from the recording.")
    sound_peaks.hold(tmp, audio, frames / float(r), audio_bitrate)
    put_in_place(tmp, dst)
