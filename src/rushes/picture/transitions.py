"""Matched seams: transitions chosen from the frames themselves (rushes#297).

A seam between the A-roll and a B-roll insert is usually a short opacity fade. A **matched seam** instead carries the
outgoing shot's key region (a UI panel, a bright shape, a dominant colour) into the incoming shot's matching region:
the incoming picture starts scaled and moved so its region sits on the outgoing region, its colour shifted to the
outgoing region's colour, and eases to rest while it fades up. The way out of an insert is the same move backwards.

Everything here is pure (numpy and OpenCV on frames, no file access) and deterministic:

- ``salient_region(frame)``: the region that stands out, from colour contrast against the frame's median colour (70 %)
  plus spectral-residual saliency (30 %) (``thumbs.score.spectral_residual``): the strongest connected blob, its box, mean colour
  and how clearly it stands out (``clarity``). None for a flat frame.
- ``focus_region(frame, box)``: an author-given focus box (the clip's focus track, read by ``rushes.broll_focus``:
  its profile ``focus`` box, else its ``.focus.json``) as a region.
- ``choose(a, b, min_match)``: the seam for regions ``a`` (A-roll) and ``b`` (the insert), or None when the match
  scores below ``min_match`` (the side then cuts directly). Two focus boxes always map box to box.
- ``layer(b, u, seam)``: the insert's frame as an RGBA overlay at progress ``u`` (0 = on the A region, invisible;
  1 = at rest, opaque). ``enter(a, b, t, seam)`` / ``leave(b, a, t, seam)`` composite it over the A-roll frame:
  ``enter`` is exactly ``a`` at ``t = 0`` and exactly ``b`` at ``t = 1``, ``leave`` the reverse.

Invariants:
- Both transition directions reproduce the exact input frames at their endpoints. Test: tests/test_transitions.py::test_enter_and_leave_are_exact_at_the_ends
- A flat frame supplies no salient region for a matched seam. Test: tests/test_transitions.py::test_flat_frame_has_no_region_and_no_seam
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2  # type: ignore[import-not-found]
import numpy as np

from ..render.camera import ease

STYLES = ("dissolve", "cut", "material")
ANALYSIS_W = 160  # regions are found on a copy this wide
MIN_CONTRAST = 24.0  # a frame whose most distinct pixel is this close (RGB distance) to its median colour is flat
MASK_LEVEL = 0.5  # a pixel belongs to a blob at this share of the peak of the combined map
MAX_SCALE = 4.0  # a seam never scales the insert by more than this (or less than its inverse)
ALPHA_SHARE = 0.5  # the insert is fully opaque after this share of the seam; the rest is the move settling
EASE = "ease-in-out"
MIN_FRAMES, MAX_FRAMES = 6, 30  # a matched seam's documented frame range (transitions.match_frames)
RGB_SPAN = math.sqrt(3) * 255.0


@dataclass(frozen=True)
class Region:
    """A box in normalised frame coordinates, the mean colour inside it, and how clearly it stands out (0..1)."""

    x: float
    y: float
    w: float
    h: float
    colour: tuple[float, float, float]
    clarity: float
    source: str = "saliency"  # or "focus" (an author-given focus box)

    @property
    def centre(self) -> tuple[float, float]:
        return (self.x + self.w / 2, self.y + self.h / 2)

    def as_dict(self) -> dict:
        return {
            "box": [round(self.x, 4), round(self.y, 4), round(self.w, 4), round(self.h, 4)],
            "colour": [round(c, 1) for c in self.colour],
            "clarity": round(self.clarity, 4),
            "source": self.source,
        }


@dataclass(frozen=True)
class Seam:
    """A matched seam: the A-roll region ``a``, the insert region ``b`` and the match score."""

    a: Region
    b: Region
    score: float

    def as_dict(self) -> dict:
        return {"kind": "match", "score": round(self.score, 4), "a": self.a.as_dict(), "b": self.b.as_dict()}


def _small(frame: np.ndarray) -> np.ndarray:
    h, w = frame.shape[:2]
    if w <= ANALYSIS_W:
        return frame
    return cv2.resize(frame, (ANALYSIS_W, max(2, round(h * ANALYSIS_W / w))), interpolation=cv2.INTER_AREA)


def _mean_colour(frame: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> tuple[float, float, float]:
    px = frame[y0:y1, x0:x1].reshape(-1, 3).astype(np.float64)
    m = px.mean(axis=0) if len(px) else np.zeros(3)
    return (float(m[0]), float(m[1]), float(m[2]))


def salient_region(frame: np.ndarray) -> Region | None:
    """The region of an RGB frame that stands out most, or None when nothing does (a flat frame)."""
    from ..thumbs.score import spectral_residual  # noqa: PLC0415  (one saliency helper for the whole repo)

    small = _small(frame)
    sh, sw = small.shape[:2]
    f = small.astype(np.float32)
    med = np.median(f.reshape(-1, 3), axis=0)
    dist = np.linalg.norm(f - med, axis=2)
    peak = float(dist.max())
    if peak < MIN_CONTRAST:
        return None
    combined = 0.7 * dist / peak + 0.3 * spectral_residual(small)  # contrast leads: a flat panel stays whole
    mask = (combined >= MASK_LEVEL * float(combined.max())).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n < 2:
        return None
    mass = np.bincount(labels.ravel(), weights=combined.ravel(), minlength=n)
    best = 1 + int(np.argmax(mass[1:]))  # the strongest blob; argmax keeps the first on a tie (deterministic)
    x, y, w, h = (int(v) for v in stats[best, :4])
    area = (w * h) / float(sw * sh)
    # clear = the blob holds the frame's standout mass alone (no rival blobs) and is not most of the frame
    share = float(mass[best]) / max(1e-9, float(mass[1:].sum()))
    clarity = max(0.0, min(1.0, share * (1.0 - area)))
    sel = labels == best
    col = small[sel].astype(np.float64).mean(axis=0)
    return Region(x / sw, y / sh, w / sw, h / sh, (float(col[0]), float(col[1]), float(col[2])), clarity)


def focus_region(frame: np.ndarray, box: tuple[float, float, float, float]) -> Region | None:
    """An author-given focus box (normalised ``x, y, w, h``) on ``frame`` as a region (clarity 1)."""
    x, y, w, h = (float(v) for v in box)
    x0, y0 = max(0.0, x), max(0.0, y)
    x1, y1 = min(1.0, x + w), min(1.0, y + h)
    if x1 - x0 <= 0.0 or y1 - y0 <= 0.0:
        return None
    small = _small(frame)
    sh, sw = small.shape[:2]
    px0, py0 = int(x0 * sw), int(y0 * sh)
    px1, py1 = max(px0 + 1, math.ceil(x1 * sw)), max(py0 + 1, math.ceil(y1 * sh))
    return Region(x0, y0, x1 - x0, y1 - y0, _mean_colour(small, px0, py0, px1, py1), 1.0, "focus")


def _scale(a: Region, b: Region) -> float:
    """The uniform scale that maps region ``b`` onto region ``a`` (equal areas; both are in the same output frame)."""
    return math.sqrt((a.w * a.h) / max(1e-9, b.w * b.h))


def match_score(a: Region, b: Region) -> float:
    """How well region ``b`` (the insert) can carry region ``a`` (the A-roll): their clarity times shape, size and
    colour similarity, 0..1; 0 when the move would scale by more than ``MAX_SCALE``."""
    s = _scale(a, b)
    if not 1 / MAX_SCALE <= s <= MAX_SCALE:
        return 0.0
    ar_a, ar_b = a.w / max(1e-9, a.h), b.w / max(1e-9, b.h)
    shape = min(ar_a, ar_b) / max(ar_a, ar_b)
    size = math.sqrt(min(s, 1 / s))
    colour = 1.0 - math.dist(a.colour, b.colour) / RGB_SPAN
    clarity = math.sqrt(max(0.0, a.clarity) * max(0.0, b.clarity))
    return round(clarity * (0.5 * shape + 0.25 * size + 0.25 * colour), 4)


def choose(a: Region | None, b: Region | None, min_match: float) -> Seam | None:
    """The matched seam for A-roll region ``a`` and insert region ``b``, or None (cut directly). Two
    focus boxes map box to box whatever their colours (the author placed them), within ``MAX_SCALE``."""
    if a is None or b is None:
        return None
    if a.source == b.source == "focus":
        s = _scale(a, b)
        return Seam(a, b, 1.0) if 1 / MAX_SCALE <= s <= MAX_SCALE else None
    score = match_score(a, b)
    return Seam(a, b, score) if score > 0 and score >= float(min_match) else None


def transform(u: float, seam: Seam, size: tuple[int, int]) -> np.ndarray:
    """The 2 x 3 affine (output pixels) that draws the insert at eased progress ``u``: at 0 its region sits on the
    A-roll region (uniform scale, centre on centre), at 1 it is the identity. The scale eases geometrically."""
    W, H = size
    s = _scale(seam.a, seam.b) ** (1.0 - u)
    (ax, ay), (bx, by) = seam.a.centre, seam.b.centre
    cx, cy = (ax + (bx - ax) * u) * W, (ay + (by - ay) * u) * H
    return np.array([[s, 0.0, cx - s * bx * W], [0.0, s, cy - s * by * H]], dtype=np.float64)


def house_layer(b: np.ndarray, u: float, style: str) -> tuple[np.ndarray, np.ndarray]:
    """Insert over live A-roll, from transparent to opaque. Reverse progress on exit."""
    h, w = b.shape[:2]
    g = ease(EASE, u)
    if style == "dip":
        # Fade the background to black, then brighten the opaque insert.
        rgb = cv2.convertScaleAbs(b, alpha=max(0.0, 2 * g - 1))
        return rgb, np.full((h, w), round(255 * min(1.0, 2 * g)), np.uint8)
    if style == "zoom":
        matrix = cv2.getRotationMatrix2D((w / 2, h / 2), 0, 1 + 0.25 * (1 - g))
        return cv2.warpAffine(b, matrix, (w, h)), np.full((h, w), round(255 * g), np.uint8)
    if style not in ("slide", "whip"):
        raise ValueError(f"Unknown B-roll effect {style!r}")
    offset = round(w * (1 - g))
    if style == "whip":
        # Horizontal shutter blur peaks at maximum speed and vanishes at rest.
        radius = round(w * 0.06 * math.sin(math.pi * u))
        b = cv2.blur(b, (2 * radius + 1, 1))
    alpha = np.zeros((h, w), np.uint8)
    alpha[:, offset:] = 255
    return np.roll(b, offset, axis=1), alpha


def layer(b: np.ndarray, u: float, seam: Seam) -> tuple[np.ndarray, np.ndarray]:
    """The insert's RGB frame ``b`` as an overlay at progress ``u`` (0..1): ``(rgb, alpha)``, both uint8. At ``u = 1``
    it is ``b`` itself, fully opaque; at ``u = 0`` fully transparent."""
    u = min(1.0, max(0.0, float(u)))
    H, W = b.shape[:2]
    if u >= 1.0:
        return b.copy(), np.full((H, W), 255, np.uint8)
    g = ease(EASE, u)
    a = ease(EASE, min(1.0, u / ALPHA_SHARE))
    shift = (1.0 - g) * (np.asarray(seam.a.colour) - np.asarray(seam.b.colour))
    tinted = np.clip(b.astype(np.float32) + shift.astype(np.float32), 0, 255).astype(np.uint8)
    m = transform(g, seam, (W, H))
    rgb = cv2.warpAffine(tinted, m, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    cover = cv2.warpAffine(
        np.full((H, W), 255, np.uint8), m, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0
    )
    alpha = np.clip(np.rint(cover.astype(np.float32) * a), 0, 255).astype(np.uint8)
    return rgb, alpha


def composite(a: np.ndarray, rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Straight-alpha ``over`` in integers: exactly ``a`` where alpha is 0, exactly ``rgb`` where it is 255."""
    al = alpha.astype(np.uint32)[..., None]
    return ((a.astype(np.uint32) * (255 - al) + rgb.astype(np.uint32) * al + 127) // 255).astype(np.uint8)


def enter(a: np.ndarray, b: np.ndarray, t: float, seam: Seam) -> np.ndarray:
    """The seam from A-roll frame ``a`` into insert frame ``b`` at ``t`` (0..1): ``a`` at 0, ``b`` at 1."""
    return composite(a, *layer(b, t, seam))


def leave(b: np.ndarray, a: np.ndarray, t: float, seam: Seam) -> np.ndarray:
    """The seam from insert frame ``b`` back to A-roll frame ``a`` at ``t`` (0..1): ``b`` at 0, ``a`` at 1."""
    return composite(a, *layer(b, 1.0 - float(t), seam))


def seam_frames(want: int, span_frames: int) -> int:
    """Frames a matched seam takes: ``want`` (``transitions.match_frames``) within ``[MIN_FRAMES, MAX_FRAMES]``, at
    most a third of the span; 0 when the span is too short for ``MIN_FRAMES``."""
    m = max(MIN_FRAMES, min(MAX_FRAMES, int(want)))
    m = min(m, int(span_frames) // 3)
    return m if m >= MIN_FRAMES else 0
