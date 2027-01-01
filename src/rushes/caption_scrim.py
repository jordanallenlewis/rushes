"""Caption scrim: a soft dark box behind a caption over a busy picture.

A burned caption sits in the fixed caption band (``rushes.caption_band``). Over the speaker that band is calm, but a
B-roll clip can carry its own graphics there (a year counter, a chart's axis, a timeline): the caption's glyphs then
collide with them. With ``captions.scrim = "auto"`` the captions stage measures the composited picture
under each cue's box (the B-roll clip while one shows, else the base picture) and draws a rounded, low-alpha dark box
behind the cue when the box holds detail (``busy``, the share of strong-edge pixels, above ``captions.scrim_busy``).
``"always"`` draws it behind every cue, ``"off"`` never. The baseline never moves: only the backdrop changes.

qa gate ``caption_legibility`` re-measures the same pixels and fails a cue that is busy and whose text-to-background
contrast, after the scrim it was given (none, or ``captions.scrim_opacity``), is under ``qa.caption_legible_contrast``.
The highlighted word is measured with its own colour (`WordLook`, ``rushes.caption_colour``).

Boxes are normalised ``(x, y, w, h)`` of the frame; times are output seconds.
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .caption_colour import CLOSE_SHARE, close_share, rgb_of
from .captions_place import EDGE_STRONG, Box
from .picture_cache import PictureCache

SCRIM_MODES = ("auto", "always", "off")
SCRIM_BUSY = 0.12  # strong-edge share in the caption box above which auto draws a scrim (a speaker's band: ~0.04-0.07)
SCRIM_OPACITY = 0.55  # the scrim's opacity (0..1)
LEGIBLE_CONTRAST = 3.0  # text against the brightest background detail (WCAG large-text minimum)
CLIP_FPS = 4.0  # a B-roll clip is sampled at this rate (the base picture at the captions probe rate)
LUMA = np.array([0.299, 0.587, 0.114])  # the gray of a colour picture (what ffmpeg writes for standard footage)
EDGE_S = 0.2  # a cue over B-roll is sampled this far inside its start and end, and at its middle


def scrim_cfg(C: dict) -> tuple[str, float, float]:
    """``(mode, busy threshold, opacity)`` from the ``[captions]`` keys."""
    mode = str(C.get("scrim", "off"))
    return (
        mode if mode in SCRIM_MODES else "off",
        float(C.get("scrim_busy", SCRIM_BUSY)),
        min(1.0, max(0.0, float(C.get("scrim_opacity", SCRIM_OPACITY)))),
    )


def scrim_for(busy: float | None, C: dict) -> float:
    """The scrim opacity for a cue whose box measured ``busy`` (None: not measured), 0 for none."""
    mode, limit, opacity = scrim_cfg(C)
    if mode == "off":
        return 0.0
    if mode == "always":
        return opacity
    return opacity if busy is not None and busy > limit else 0.0


def crop(gray: np.ndarray, box: Box) -> np.ndarray:
    """The pixels of a normalised box (at least one)."""
    h, w = gray.shape[:2]
    x0, y0 = int(box[0] * w), int(box[1] * h)
    x1 = max(x0 + 1, int(np.ceil((box[0] + box[2]) * w)))
    y1 = max(y0 + 1, int(np.ceil((box[1] + box[3]) * h)))
    return gray[y0:y1, x0:x1]


def busy_share(reg: np.ndarray) -> float:
    """Share of pixels with a strong edge."""
    r = np.asarray(reg, dtype=np.float32)
    if r.ndim != 2 or r.shape[0] < 2 or r.shape[1] < 2:
        return 0.0
    gx = np.abs(np.diff(r, axis=1))[:-1]
    gy = np.abs(np.diff(r, axis=0))[:, :-1]
    return float(((gx + gy) > EDGE_STRONG).mean())


def _lum(v: float) -> float:
    """Relative luminance of a gray level 0..255 (sRGB, approximate gamma 2.2)."""
    return (max(0.0, min(255.0, v)) / 255.0) ** 2.2


def contrast(a: float, b: float) -> float:
    """WCAG contrast ratio of two gray levels."""
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def legibility(reg: np.ndarray, opacity: float = 0.0, text: float = 255.0, scrim: float = 16.0) -> dict:
    """``busy`` and ``contrast`` of a caption box's background ``reg`` (gray) under a scrim of ``opacity`` and gray
    level ``scrim``: the text gray level against the background detail nearest it (the 98th percentile for light text,
    the 2nd for dark text), so a white year counter under white glyphs reads as the collision it is."""
    r = np.asarray(reg, dtype=np.float32) * (1.0 - opacity) + scrim * opacity
    near = float(np.percentile(r, 98 if text >= 128 else 2)) if r.size else 0.0
    return {"busy": round(busy_share(r), 4), "contrast": round(contrast(text, near), 2)}


def illegible(leg: dict, busy_max: float, min_contrast: float) -> bool:
    """A busy background whose detail comes too close to the text's brightness."""
    return float(leg["busy"]) > busy_max and float(leg["contrast"]) < min_contrast


@dataclass(frozen=True)
class WordLook:
    """How a caption's coloured words are drawn, for measuring them against the picture under them (#998)."""

    em: float  # the font size as a share of the frame height
    edge: str  # the colour of the outline, a box and a scrim
    crisp: bool  # a solid outline of a pixel or more, without a box
    box: float = 0.0  # the opacity of ``captions.box``
    text: str = "#FFFFFF"  # the plain text colour, which a word keeps when its own does not read

    def fault(
        self, gray: np.ndarray, rgb: np.ndarray, cue: dict, colour: str, scrim: float, busy_max: float, min_contrast: float
    ) -> dict | None:
        """What makes a word in ``colour`` hard to read on the picture (whole frames, ``gray`` and ``rgb``) under ``cue``'s box: the
        ground has nearly its colour and the plain one reads clearly better (``caption_colour.close_share``: an outline
        does not save that word), or it fails the measure of the plain text (`illegible`) with its own brightness. None
        when it reads."""
        box = tuple(cue["box"])
        opacity = max(scrim, self.box)
        leg = legibility(crop(gray, box), opacity, _gray(colour), _gray(self.edge))
        if self.crisp and cue.get("style") != "halo":
            leg["contrast"] = max(leg["contrast"], round(contrast(_gray(colour), _gray(self.edge)), 2))
        em = self.em * float(cue.get("scale") or 1.0) * rgb.shape[0]
        close = close_share(crop(rgb, box), colour, em, opacity, self.edge, self.text)
        if close < CLOSE_SHARE and not illegible(leg, busy_max, min_contrast):
            return None
        return {"word_colour": colour, "close": close, **leg}


def _gray(hexs: str) -> float:
    """Gray level (0..255, Rec. 709 luma) of a ``#RRGGBB`` colour."""
    r, g, b = rgb_of(hexs)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def scrim_at(cue: dict, t: float) -> float:
    """The opacity of the scrim behind ``cue`` at ``t``: it may live with part of the cue (``scrim_t0``..``scrim_t1``)."""
    inside = float(cue.get("scrim_t0", cue["t0"])) <= t < float(cue.get("scrim_t1", cue["t1"]))
    return float(cue.get("scrim") or 0.0) if inside else 0.0


def sample_times(t0: float, t1: float, spans: Sequence[tuple[float, float]]) -> list[float]:
    """Where to look under a cue: its middle; over a B-roll span also near its start and end (a clip's graphics
    change while the cue shows)."""
    mid = (t0 + t1) / 2
    if not any(a < t1 and t0 < b for a, b in spans):
        return [round(mid, 4)]
    e = min(EDGE_S, (t1 - t0) / 4)
    return [round(t, 4) for t in (t0 + e, mid, t1 - e)]


def _nearest(frames: dict[int, Any], i: int) -> Any:
    if not frames:
        return None
    return frames[i] if i in frames else frames[min(frames, key=lambda k: abs(k - i))]


def _gray_and_half(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """A colour picture as its gray one and a colour one of half the size: together a third of its memory, for the
    thousands of a long take."""
    h, w = rgb.shape[0] // 2 * 2, rgb.shape[1] // 2 * 2
    c = rgb.astype(np.uint16)
    gray = (77 * c[..., 0] + 150 * c[..., 1] + 29 * c[..., 2] + 128) >> 8  # LUMA in whole numbers: this runs per frame
    q = c[:h, :w]
    half = (q[::2, ::2] + q[1::2, ::2] + q[::2, 1::2] + q[1::2, 1::2] + 2) >> 2
    return gray.astype(np.uint8), half.astype(np.uint8)


def _decode(
    path: Path, fps: float, width: int, want: set[int], pix_fmt: str = "gray", keep: Callable[[np.ndarray], Any] = lambda f: f
) -> dict[int, Any]:
    from .engines.face import decode  # noqa: PLC0415

    got: dict[int, np.ndarray] = {}
    last = max(want, default=-1)
    for i, g in enumerate(decode(path, fps, width, pix_fmt)):
        if i in want:
            got[i] = keep(g)
        if i >= last:
            break
    return got


_SIZE = struct.Struct(">II")  # height and width after rotation and downscaling


def _pack_sample(picture: Any, colour: bool) -> bytes:
    gray, rgb = picture if colour else (picture, None)
    return _SIZE.pack(*gray.shape) + gray.tobytes() + (rgb.tobytes() if rgb is not None else b"")


def _unpack_sample(raw: bytes, width: int, colour: bool) -> Any:
    if len(raw) < _SIZE.size:
        return None
    h, w = _SIZE.unpack_from(raw)
    pixels = np.frombuffer(raw, np.uint8, offset=_SIZE.size)
    n = h * w
    if not n or w > width or pixels.size != n + (3 * (h // 2) * (w // 2) if colour else 0):
        return None
    gray = pixels[:n].reshape(h, w)
    return (gray, pixels[n:].reshape(h // 2, w // 2, 3)) if colour else gray


def _band_samples(path: Path, fps: float, width: int, want: set[int], colour: bool, work: Path | None) -> dict[int, Any]:
    """Share exact source samples only. Never save a nearest-frame substitute or use it to satisfy a miss."""
    how: tuple = ("rgb24", _gray_and_half) if colour else ()
    if work is None:
        return _decode(path, fps, width, want, *how)
    cache = PictureCache(work, path)
    # FFmpeg gray differs from gray calculated from rgb24. Keep the two conversions separate.
    conversion = "rgb24-gray-and-half-v1" if colour else "gray"
    keys = {i: cache.key("band", fps, i, width, "area", conversion) for i in want}
    got = {}
    for i, key in keys.items():
        raw = cache.read(key, 8 * 1024 * 1024)
        if raw and (picture := _unpack_sample(raw, width, colour)) is not None:
            got[i] = picture
    if missing := want - got.keys():
        fresh = _decode(path, fps, width, missing, *how)
        cache.save((keys[i], _pack_sample(frame, colour)) for i, frame in fresh.items())
        got.update(fresh)
    # _nearest breaks ties by insertion order, previously always the order of the stream.
    return dict(sorted(got.items()))


def picture_sampler(
    times: Sequence[float],
    spans: Sequence[dict],
    base: Path | None,
    to_base: Callable[[float], float | None],
    base_fps: float,
    width: int,
    colour: bool = False,
    *,
    work: Path | None = None,
) -> Callable[[float], np.ndarray | None]:
    """``frame_at(t)``: the gray picture at output time ``t`` among ``times``, as the viewer sees it under the
    captions: a B-roll span's rendered clip (``clip``, its frame 0 at the span's ``out0``) while one shows, else the
    base picture (``base`` at ``to_base(t)``, sampled at ``base_fps``). None where neither can be read. With ``colour``
    the pictures are read in colour once and ``frame_at.colour(t)`` gives them (RGB, half the size)."""
    in_span = lambda t: next((s for s in spans if float(s["out0"]) <= t < float(s["out1"]) and s.get("clip")), None)  # noqa: E731
    by_clip: dict[str, set[int]] = {}
    base_want: set[int] = set()
    for t in times:
        s = in_span(t)
        if s is not None:
            by_clip.setdefault(str(s["clip"]), set()).add(int(round((t - float(s["out0"])) * CLIP_FPS)))
        elif (bt := to_base(t)) is not None:
            base_want.add(int(round(bt * base_fps)))
    clips = {c: _band_samples(Path(c), CLIP_FPS, width, w, colour, work) for c, w in by_clip.items() if Path(c).is_file()}
    base_frames = _band_samples(base, base_fps, width, base_want, colour, work) if base is not None and base_want else {}

    def picture_at(t: float) -> Any:
        s = in_span(t)
        if s is not None:
            return _nearest(clips.get(str(s["clip"])) or {}, int(round((t - float(s["out0"])) * CLIP_FPS)))
        bt = to_base(t)
        return None if bt is None else _nearest(base_frames, int(round(bt * base_fps)))

    if not colour:
        return picture_at

    def frame_at(t: float) -> np.ndarray | None:
        f = picture_at(t)
        return None if f is None else f[0]

    def colour_at(t: float) -> np.ndarray | None:
        f = picture_at(t)
        return None if f is None else f[1]

    frame_at.colour = colour_at  # type: ignore[attr-defined]
    return frame_at


def composite_activity(frame_at: Callable[[float], np.ndarray | None], spans: Sequence[tuple[float, float]]) -> Callable:
    """An ``activity(t0, t1, box)`` callable (``captions_place``) over the composited picture: ``busy`` is the
    largest strong-edge share among the cue's samples (``sample_times``), ``luma`` their mean brightness."""

    def activity(t0: float, t1: float, box: Box) -> dict:
        regs = [crop(g, box) for t in sample_times(t0, t1, spans) if (g := frame_at(t)) is not None]
        if not regs:
            return {}
        return {"busy": max(busy_share(r) for r in regs), "luma": float(np.mean([r.mean() for r in regs]))}

    activity.frame_at = frame_at  # type: ignore[attr-defined]  # scrim_window re-reads the same pictures
    activity.spans = list(spans)  # type: ignore[attr-defined]
    return activity


def scrim_window(
    frame_at: Callable[[float], np.ndarray | None],
    spans: Sequence[tuple[float, float]],
    t0: float,
    t1: float,
    box: Box,
    limit: float,
) -> tuple[float, float]:
    """The part of the cue ``[t0, t1)`` that needs its scrim, for a cue whose box measured busy somewhere.

    The scrim is drawn only while the busy picture is behind the words. When every busy sample (``sample_times``) lies
    in a B-roll span and the base picture under the cue is calm, that is the cue's overlap with those spans (the
    scrim then follows the B-roll in and out); busy detail in the base picture itself, or nothing readable, keeps
    the whole cue."""
    inside = lambda t: next(((a, b) for a, b in spans if a <= t < b), None)  # noqa: E731
    busy_in: list[tuple[float, float]] = []
    for t in sample_times(t0, t1, spans):
        g = frame_at(t)
        if g is None:
            return t0, t1
        if busy_share(crop(g, box)) <= limit:
            continue
        span = inside(t)
        if span is None:
            return t0, t1
        busy_in.append(span)
    if not busy_in:
        return t0, t1
    a = max(t0, min(s[0] for s in busy_in))
    b = min(t1, max(s[1] for s in busy_in))
    return (a, b) if b > a else (t0, t1)


def rounded_rect(x0: float, y0: float, x1: float, y1: float, r: float) -> str:
    """An ASS drawing (``\\p1``) of a rectangle with corners rounded by ``r`` pixels."""
    r = max(0.0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    f = lambda v: str(int(round(v)))  # noqa: E731
    X0, Y0, X1, Y1, A0, A1, B0, B1 = (f(v) for v in (x0, y0, x1, y1, x0 + r, x1 - r, y0 + r, y1 - r))
    return (
        f"m {A0} {Y0} l {A1} {Y0} b {X1} {Y0} {X1} {Y0} {X1} {B0} l {X1} {B1} b {X1} {Y1} {X1} {Y1} {A1} {Y1} "
        f"l {A0} {Y1} b {X0} {Y1} {X0} {Y1} {X0} {B1} l {X0} {B0} b {X0} {Y0} {X0} {Y0} {A0} {Y0}"
    )
