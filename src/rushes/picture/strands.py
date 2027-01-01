"""Low-alpha strands the camera picture does not support, dropped from a finished matte (issue 179).

On fast hand gestures in front of a bright window the matte keeps thin lines of partial alpha where the hand has just
been, and faint wisps beside the shoulders: the model's and the temporal filter's leftovers. Over a blurred or black
background they show as ghost outlines. They share one property: the camera shows background there. A pixel the matte
calls partly subject must differ from the background behind it (``I = a F + (1 - a) B``), unless the subject's colour
happens to equal the background's; a pixel whose colour lies inside the range of the visible background around it
carries no evidence of the subject.

`strand_keep` returns a factor per pixel, 1 where the matte is left alone and down to 0 for a low-alpha pixel
(``a < STRAND_ALPHA``) that is

- farther than `STRAND_GAP_PX` from the subject's core (``a >= STRAND_ALPHA``; the soft edge and hair close to the
  body are never touched), fading in over `STRAND_RAMP_PX` so no hard edge appears, and
- inside the range of the visible background (``a < BACKGROUND_ALPHA``) within `STRAND_REACH_PX`, per channel, give
  or take `STRAND_TOL`; the factor rises to 1 as the colour leaves that range by `STRAND_TOL`, so the motion-blurred
  tail of a hand, whose colour is a mix of skin and window, keeps its alpha.

All distances are at 1920 px wide and scale with the frame. The work runs at `WORK_WIDTH` and the factor is resized
back, so a 4K frame costs the same as a 1080p one. `strand_residue` measures what is left, for QA.

Invariants:
- Remove unsupported ghost lines while preserving the subject core and soft edge. Test: tests/test_strands.py::test_ghost_strand_over_the_background_is_dropped_and_real_alpha_is_kept
- Large-frame cleanup leaves samples with alpha at least 0.5 unchanged. Test: tests/test_strands.py::test_drop_strands_works_on_a_large_frame_and_changes_only_the_box
"""

from __future__ import annotations

import numpy as np
from scipy import ndimage as ndi

from .. import native

STRAND_VERSION = 1  # cache boundary: bump when a kept alpha can change
STRAND_ALPHA = 0.5  # at or above: the subject's core; below: a candidate
BACKGROUND_ALPHA = 0.02  # below: visible background, the colour reference
STRAND_GAP_PX = 3.0  # px at 1920 wide of soft edge beside the core that is never touched
STRAND_RAMP_PX = 8.0  # px at 1920 wide over which the drop fades in beyond the gap
STRAND_REACH_PX = 12  # px at 1920 wide: the visible background a pixel is compared with
STRAND_TOL = 0.04  # colour distance (0..1 per channel) outside the background range that counts as full evidence
WORK_WIDTH = 960
_DROP_THRESHOLD = 1e-3
RESIDUE_ALPHA = 0.05  # QA: a strand fainter than this is not counted
RESIDUE_LIMIT = 0.0002  # QA: alpha-weighted share of the frame in visible unsupported strands


try:
    import cv2 as _cv2  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - the matte extra brings OpenCV
    _cv2 = None


def _resize(a: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Area-weighted when shrinking, bilinear when growing; any dtype in, the same dtype (float32 for floats) out."""
    if _cv2 is not None:
        x = np.ascontiguousarray(a if a.dtype in (np.uint8, np.uint16) else np.asarray(a, np.float32))
        grow = size[0] > x.shape[1]
        return _cv2.resize(x, size, interpolation=_cv2.INTER_LINEAR if grow else _cv2.INTER_AREA)
    from .plate import resize  # noqa: PLC0415

    return resize(np.asarray(a, np.float32) if a.dtype != np.uint8 else a.astype(np.float32), size)


def _work(alpha: np.ndarray, rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """Alpha (0..1) and colour (0..1) at the working width, and that width."""
    a = np.asarray(alpha, np.float32)
    H, W = a.shape
    w = min(W, WORK_WIDTH)
    if w == W:
        return a, _unit(rgb), w
    h = max(1, round(H * w / W))
    x = np.asarray(rgb)
    small = _resize(x, (w, h))
    if x.dtype == np.uint8 and small.dtype != np.uint8:  # the PIL fallback works in float on the 0..255 scale
        small = small / np.float32(255)
    return _resize(a, (w, h)), _unit(small), w


def _unit(rgb: np.ndarray) -> np.ndarray:
    x = np.asarray(rgb)
    if x.dtype == np.uint8:
        return x.astype(np.float32) / np.float32(255)
    if x.dtype == np.uint16:
        return x.astype(np.float32) / np.float32(65535)
    return x.astype(np.float32)


def _limits(width: int) -> tuple[tuple[float, float, float, float, float], int]:
    s = width / 1920.0
    # At least 1.5 px of untouched soft edge and a 2 px fade at any working size: the matte's own feather and upsampling
    # band never gets narrower than that.
    gap, fade = max(STRAND_GAP_PX * s, 1.5), max(STRAND_RAMP_PX * s, 2.0)
    r = max(2, round(STRAND_REACH_PX * s))
    limits = STRAND_ALPHA, BACKGROUND_ALPHA, gap, fade, STRAND_TOL
    return limits, r


def _evidence(alpha: np.ndarray, rgb: np.ndarray, width: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """At the given working arrays: (candidate ramp 0..1, colour support 0..1, background known)."""
    core = alpha >= STRAND_ALPHA
    if not core.any():
        z = np.zeros(alpha.shape, np.float32)
        return z, np.ones_like(z), np.zeros(alpha.shape, bool)
    limits, r = _limits(width)
    gap, fade = limits[2:4]
    return native.pick(
        "strand_evidence",
        lambda: native.strand_evidence(alpha, rgb, limits, r),
        lambda: _evidence_python(alpha, rgb, core, gap, fade, r),
    )


def _evidence_python(
    alpha: np.ndarray, rgb: np.ndarray, core: np.ndarray, gap: float, fade: float, r: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if _cv2 is None:
        dist = ndi.distance_transform_edt(~core)
    else:
        # The precise transform returns float32. Recover the integer squared
        # distance before taking scipy's double-precision root inside the ramp.
        d = _cv2.distanceTransform((~core).astype(np.uint8), _cv2.DIST_L2, _cv2.DIST_MASK_PRECISE)
        dist = np.sqrt(np.rint(d * d).astype(np.float64))
    ramp = np.clip((dist - gap) / fade, 0.0, 1.0).astype(np.float32)
    ramp[core] = 0.0
    bg = alpha < BACKGROUND_ALPHA
    size = (2 * r + 1, 2 * r + 1)
    kernel = np.ones(size, np.uint8)
    excess = np.zeros(alpha.shape, np.float32)
    known = np.ones(alpha.shape, bool)
    for c in range(rgb.shape[2]):
        ch = rgb[..., c]
        lower, upper = np.where(bg, ch, np.inf), np.where(bg, ch, -np.inf)
        if _cv2 is None:
            lo = ndi.minimum_filter(lower, size, mode="nearest")
            hi = ndi.maximum_filter(upper, size, mode="nearest")
        else:
            lo = _cv2.erode(lower, kernel, borderType=_cv2.BORDER_REPLICATE)
            hi = _cv2.dilate(upper, kernel, borderType=_cv2.BORDER_REPLICATE)
        known &= np.isfinite(lo)
        # Where the neighbourhood is empty, +inf clips to full support.
        np.subtract(lo, ch, out=lo)
        np.subtract(ch, hi, out=hi)
        np.maximum(excess, lo, out=excess)
        np.maximum(excess, hi, out=excess)
    support = np.clip(excess / STRAND_TOL, 0.0, 1.0)
    support[~known] = 1.0  # no visible background in reach: no evidence either way, keep
    return ramp, support, known


def _drops_python(aw: np.ndarray, iw: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    ramp, support, _ = _evidence(aw, iw, aw.shape[1])
    # A pixel that holds alpha gets its own factor. Empty background takes the largest factor of its neighbours that
    # hold alpha, so resizing the factor back neither bleeds onto the subject's supported edge nor leaves the rim of a
    # dropped strand behind as a faint outline.
    own = np.where(aw > 0, ramp * (1.0 - support), 0.0).astype(np.float32)
    neighbours = _cv2.dilate(own, None) if _cv2 is not None else ndi.maximum_filter(own, size=3, mode="nearest")
    drop = np.where(aw > 0, own, neighbours)
    hit = drop > _DROP_THRESHOLD
    if not hit.any():
        return drop, np.zeros(4, np.uint32)
    ys, xs = np.nonzero(hit)
    return drop, np.array([ys.min(), ys.max() + 1, xs.min(), xs.max() + 1], np.uint32)


def _drop_box(alpha: np.ndarray, rgb: np.ndarray) -> tuple[tuple[int, int, int, int], np.ndarray] | None:
    """The full-resolution box ``(Y0, Y1, X0, X1)`` holding every dropped pixel and the keep factor over it, or None.
    ``alpha`` is float 0..1 or uint16 (65535 = 1); only the working-width copy is converted."""
    x = np.asarray(alpha)
    H, W = x.shape
    full = np.float32(65535) if x.dtype == np.uint16 else np.float32(1)
    w = min(W, WORK_WIDTH)
    h = max(1, round(H * w / W))
    small = _resize(x, (w, h)) if w != W else x
    aw = np.asarray(small, np.float32) / full
    if not ((aw > 0) & (aw < STRAND_ALPHA)).any():
        return None

    def picture() -> np.ndarray:
        rgb_small = np.asarray(rgb)
        if w != W:
            rgb_small = _resize(rgb_small, (w, h))
            if np.asarray(rgb).dtype == np.uint8 and rgb_small.dtype != np.uint8:
                rgb_small = rgb_small / np.float32(255)
        return _unit(rgb_small)

    def compiled() -> tuple[np.ndarray, np.ndarray] | None:
        src = np.asarray(rgb)
        if src.shape != (H, W, 3) or (src.dtype.kind == "f" and not np.isfinite(src).all()):
            return None
        limits, reach = _limits(w)
        found = native.strand_candidates(aw, limits, reach)
        if found is None:
            return None
        ramp, region = found
        top, bottom, left, right = region.tolist()
        drop = np.zeros_like(aw)
        if not bottom:
            return drop, region
        box = np.s_[top:bottom, left:right]
        # With whole source blocks per output pixel the area resize reads exactly this crop.
        # For fractional ratios the original frame sets the sampling grid.
        if w != W and _cv2 is not None and src.dtype == np.uint8 and W % w == H % h == 0:
            dy, dx = H // h, W // w
            patch = src[top * dy : bottom * dy, left * dx : right * dx]
            colour = _unit(_resize(patch, (right - left, bottom - top)))
        else:
            colour = picture()[box]
        got = native.strand_drops(aw[box], colour, ramp[box], limits, reach, _DROP_THRESHOLD)
        if got is None:
            return None
        part, hits = got
        drop[box] = part
        if hits[1]:
            hits += np.array([top, top, left, left], np.uint32)
        return drop, hits

    drop, bounds = native.pick("strand_drops", compiled, lambda: _drops_python(aw, picture()))
    y0, y1, x0, x1 = bounds.tolist()
    if not y1:
        return None
    if w == W:
        return (y0, y1, x0, x1), (1.0 - drop[y0:y1, x0:x1]).astype(np.float32)
    # Grow only the part that drops anything, plus a margin for the bilinear kernel.
    y0, y1, x0, x1 = max(0, y0 - 2), min(h, y1 + 2), max(0, x0 - 2), min(w, x1 + 2)
    fy, fx = H / h, W / w
    Y0, Y1, X0, X1 = round(y0 * fy), min(H, round(y1 * fy)), round(x0 * fx), min(W, round(x1 * fx))
    part = np.ascontiguousarray(1.0 - drop[y0:y1, x0:x1], np.float32)
    return (Y0, Y1, X0, X1), np.clip(_resize(part, (X1 - X0, Y1 - Y0)), 0.0, 1.0)


def strand_keep(alpha: np.ndarray, rgb: np.ndarray) -> np.ndarray | None:
    """The keep factor (H, W) float32 for ``alpha`` (H, W; float 0..1 or uint16) and the frame ``rgb`` (H, W, 3;
    uint8, uint16 or float 0..1), or None when nothing is dropped. Only pixels below `STRAND_ALPHA` get a factor
    below 1."""
    found = _drop_box(alpha, rgb)
    if found is None:
        return None
    (Y0, Y1, X0, X1), part = found
    x = np.asarray(alpha)
    a = x[Y0:Y1, X0:X1].astype(np.float32) / (np.float32(65535) if x.dtype == np.uint16 else np.float32(1))
    keep = np.ones(x.shape, np.float32)
    keep[Y0:Y1, X0:X1] = np.where(a >= STRAND_ALPHA, 1.0, part)
    return keep


def drop_strands(alpha_u16: np.ndarray, rgb: np.ndarray) -> np.ndarray:
    """``alpha_u16`` (uint16, 65535 = subject) with unsupported strands faded out; unchanged where kept. Full-resolution
    work is limited to the box around the dropped pixels."""
    q = np.asarray(alpha_u16)
    found = _drop_box(q, rgb)
    if found is None:
        return q
    (y0, _, x0, _), part = found
    low = round(STRAND_ALPHA * 65535)
    return native.pick(
        "strand_thin",
        lambda: native.strand_thin(q, part, (y0, x0), low),
        lambda: _thin_python(q, *found, low),
    )


def _thin_python(q: np.ndarray, where: tuple[int, int, int, int], part: np.ndarray, limit: int) -> np.ndarray:
    Y0, Y1, X0, X1 = where
    out = q.copy()
    box = q[Y0:Y1, X0:X1]
    low = box < np.uint16(limit)
    part = np.rint(part * box)
    np.copyto(out[Y0:Y1, X0:X1], part, where=low, casting="unsafe")
    return out


def strand_residue(alpha: np.ndarray, rgb: np.ndarray) -> dict[str, float | int]:
    """QA: the alpha-weighted share of the frame in strands the picture does not support (what `drop_strands` would
    still remove), and their pixel count at the working width."""
    aw, iw, w = _work(alpha, rgb)
    ramp, support, _ = _evidence(aw, iw, w)
    # Visible strands only: beyond the ramp, colour well inside the background range, alpha high enough to see.
    strands = (ramp >= 1.0) & (support <= 0.25) & (aw > RESIDUE_ALPHA) & (aw < STRAND_ALPHA)
    return {
        "strand_fraction": round(float(aw[strands].sum()) / aw.size, 7),
        "strand_pixels": int(strands.sum()),
    }
