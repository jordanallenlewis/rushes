"""Head-crop geometry and luma-guided matte refinement."""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi
from scipy.spatial import ConvexHull, QhullError

CROWN_OPEN_SHARE = 0.012
CROWN_ARC_SHARE = 0.35


def head_crop_box(
    size: tuple[int, int], face: list[float], *, aspect: float = 16 / 9, head_share: float = 0.38
) -> tuple[int, int, int, int]:
    """Wide upper-body crop: crown above the eyes and both shoulders remain in frame.

    The matte path uses a downscaled full frame, but this helper is also used by
    diagnostics and optional engines.  A face occupies at most 38% of this
    window's height; putting the eyes at 30% leaves roughly 0.78 face-heights
    above them (the crown estimate needs about 0.70).
    """
    width, height = size
    x, y, w, h = map(float, face[:4])
    crop_h = min(float(height), max(h / head_share, 1.55 * h))
    crop_w = min(float(width), crop_h * aspect)
    crop_h = min(crop_h, crop_w / aspect)
    eye_y = y + 0.38 * h
    cy0 = np.clip(eye_y - crop_h * 0.30, 0, height - crop_h)
    face_cx = x + 0.5 * w
    # Centre the upper body.  Offsetting a face to a third is useful for final
    # layout, but at matte time it spends half the shoulder allowance on empty
    # background and can cut the opposite arm.
    cx0 = np.clip(face_cx - 0.5 * crop_w, 0, width - crop_w)
    return tuple(int(round(v)) for v in (cx0, cy0, crop_w, crop_h))


def guided_filter(guide: np.ndarray, src: np.ndarray, radius: int = 10, eps: float = 0.003) -> np.ndarray:
    g, p = np.asarray(guide, np.float32), np.asarray(src, np.float32)
    size = 2 * int(radius) + 1
    mean = lambda v: ndi.uniform_filter(v, size=size, mode="reflect")  # noqa: E731
    mg, mp = mean(g), mean(p)
    aa = (mean(g * p) - mg * mp) / (mean(g * g) - mg * mg + eps)
    bb = mp - aa * mg
    return np.clip(mean(aa) * g + mean(bb), 0, 1)


def _disk(radius: int) -> np.ndarray:
    yy, xx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
    return xx * xx + yy * yy <= radius * radius


def _head_box(alpha: np.ndarray, face: list[float] | None) -> tuple[int, int, int, int]:
    H, W = alpha.shape
    if face:
        x, y, w, h = map(float, face[:4])
        return (
            max(0, int(round(x - 0.22 * w))),
            max(0, int(round(y - 0.32 * h))),
            min(W, int(round(x + 1.22 * w))),
            min(H, int(round(y + 1.20 * h))),
        )
    solid = alpha > 0.5
    if not solid.any():
        return 0, 0, W, H
    ys, xs = np.nonzero(solid)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _convex_mask(mask: np.ndarray) -> np.ndarray:
    """Filled convex hull of a binary mask without adding a heavyweight image dependency."""
    ys, xs = np.nonzero(mask)
    if len(xs) < 3:
        return mask.copy()
    points = np.column_stack([xs, ys])
    try:
        vertices = points[ConvexHull(points).vertices]
    except QhullError:
        return mask.copy()
    image = Image.new("L", (mask.shape[1], mask.shape[0]), 0)
    ImageDraw.Draw(image).polygon([(int(x), int(y)) for x, y in vertices], fill=255)
    return np.asarray(image) > 0


def crown_reference(alpha: np.ndarray, face: list[float] | None = None) -> tuple[np.ndarray, tuple[int, int, int, int], int]:
    """Return the opened convex head silhouette used to clamp thin crown protrusions."""
    a = np.clip(np.asarray(alpha, np.float32), 0, 1)
    x0, y0, x1, y1 = _head_box(a, face)
    head_h = max(1, y1 - y0)
    radius = max(1, round(CROWN_OPEN_SHARE * head_h))
    roi = a[y0:y1, x0:x1] > 0.5
    opened = ndi.binary_opening(roi, structure=_disk(radius))
    if not opened.any():
        opened = roi
    return _convex_mask(opened), (x0, y0, x1, y1), radius


def crown_spike(alpha: np.ndarray, face: list[float] | None = None) -> float:
    """Maximum crown protrusion beyond its opened convex silhouette, divided by head height."""
    a = np.asarray(alpha, np.float32)
    reference, (x0, y0, x1, y1), _radius = crown_reference(a, face)
    head_h = max(1, y1 - y0)
    crown_h = max(1, round(CROWN_ARC_SHARE * head_h))
    raw = a[y0 : y0 + crown_h, x0:x1] > 0.5
    ref = reference[:crown_h]
    protrusion = raw & ~ref
    if not protrusion.any():
        return 0.0
    # Distance to the accepted convex crown measures a spike's height rather
    # than merely counting its pixels.
    distance = ndi.distance_transform_edt(~ref)
    return float(distance[protrusion].max(initial=0.0) / head_h)


def smooth_crown(alpha: np.ndarray, face: list[float] | None = None) -> np.ndarray:
    """Opening plus convex-hull clamp on only the upper 35% of the head, followed by a small feather."""
    a = np.clip(np.asarray(alpha, np.float32), 0, 1)
    reference, (x0, y0, x1, y1), radius = crown_reference(a, face)
    crown_h = max(1, round(CROWN_ARC_SHARE * max(1, y1 - y0)))
    allowed = np.ones(a.shape, bool)
    allowed[y0 : y0 + crown_h, x0:x1] = reference[:crown_h]
    clamped = np.where(allowed, a, 0.0)
    return np.clip(ndi.gaussian_filter(clamped, max(0.55, 0.28 * radius)), 0, 1).astype(np.float32)


HAIR_SIGMA_SHARE = 0.025  # colour-sample radius of the hair band, as a share of the frame height
HAIR_REACH_AT_1080P = 12  # how far (px at 1080 lines) the band reaches beyond the model's own soft ramp
HAIR_MIN_CONTRAST = 0.10  # RGB distance between local hair and background colour below which the band is left alone
# How far the colours in one local sample may spread, as a share of the hair-to-background distance: up to the first the
# unmixing is trusted, from the second on the model matte stays (leaves and sky, a trunk, a lamp post behind the head).
HAIR_SPREAD = (0.15, 0.35)
HAIR_EYE_SHARE = 0.40  # the band stops at the eye line (face top + 40 % of its height): face edges keep the model matte


def hair_band(raw: np.ndarray, face: list[float], reach: int) -> np.ndarray:
    """The narrow band the hair refinement may change: the model's soft ramp plus ``reach`` px, above the eye line."""
    edge = (raw > 0.02) & (raw < 0.98)
    band = ndi.binary_dilation(edge, iterations=reach) & (ndi.maximum_filter(raw, size=2 * reach + 1) > 0.02)
    band[max(0, int(face[1] + HAIR_EYE_SHARE * face[3])) :] = False
    return band


def refine_hair(rgb: np.ndarray, base: np.ndarray, raw: np.ndarray, face: list[float]) -> np.ndarray:
    """Edge-aware hair refinement on the hair band only (#116).

    A model matte computed at about 1 MP smears thin strands into a wide, pale ramp, so hair reads soft at 100 %.
    Inside the band, each pixel's colour is unmixed between the local hair colour (sampled from the model's sure
    foreground) and the local background colour (from its sure background): ``alpha = (I - B).(F - B) / |F - B|^2``.
    Where the two colours are too alike to tell apart, no sure sample is near, or either sample is not one colour (a
    background of leaves and sky: their average is neither, so leaves would count as hair), the model matte stays.
    Outside the band (face, shoulders, clear background) nothing changes, so the refinement adds no halo and no new cut edge, and
    it never edits a pixel's colour."""
    a = np.asarray(base, np.float32)
    height = a.shape[0]
    reach = max(2, round(height / 1080 * HAIR_REACH_AT_1080P))
    band = hair_band(np.asarray(raw, np.float32), face, reach)
    if not band.any():
        return a
    sigma = max(3.0, HAIR_SIGMA_SHARE * height)
    pad = int(3 * sigma) + 2
    ys, xs = np.nonzero(band)
    y0, y1 = max(0, int(ys.min()) - pad), min(height, int(ys.max()) + pad + 1)
    x0, x1 = max(0, int(xs.min()) - pad), min(a.shape[1], int(xs.max()) + pad + 1)
    f = np.asarray(rgb, np.float32)[y0:y1, x0:x1, :3]
    if f.max(initial=0) > 1:
        f = f / 255.0
    r = np.asarray(raw, np.float32)[y0:y1, x0:x1]

    # The local colour samples are smooth at this radius, so they are estimated on a reduced grid and scaled back.
    step = max(1, int(sigma // 6))
    shape = (f.shape[1], f.shape[0])

    power = (f * f).sum(-1)

    def local(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The mean colour of the masked pixels near each pixel, how many there are, and the variance of their colour."""
        planes = np.dstack([f * mask[..., None], power * mask, mask])
        small = cv2.resize(planes, None, fx=1 / step, fy=1 / step, interpolation=cv2.INTER_AREA)
        blurred = np.dstack([ndi.gaussian_filter(small[..., c], sigma / step) for c in range(5)])
        blurred = cv2.resize(blurred, shape, interpolation=cv2.INTER_LINEAR)
        weight = blurred[..., 4]
        blurred = blurred[..., :4] / np.maximum(weight, 1e-4)[..., None]
        mean = blurred[..., :3]
        return mean, weight, np.maximum(blurred[..., 3] - (mean * mean).sum(-1), 0)

    fg, fg_weight, fg_var = local((r > 0.95).astype(np.float32))
    bg, bg_weight, bg_var = local((r < 0.05).astype(np.float32))
    diff = fg - bg
    norm2 = (diff * diff).sum(-1)
    unmixed = np.clip(((f - bg) * diff).sum(-1) / np.maximum(norm2, 1e-4), 0, 1)
    unmixed = np.clip((unmixed - 0.04) / 0.92, 0, 1)  # sensor noise on the background stays clear, not a faint veil
    spread = np.sqrt((fg_var + bg_var) / np.maximum(norm2, 1e-4))
    low, high = HAIR_SPREAD
    confidence = (
        np.clip((np.sqrt(norm2) - HAIR_MIN_CONTRAST) / 0.15, 0, 1)
        * np.clip(fg_weight / 0.02, 0, 1)
        * np.clip(bg_weight / 0.02, 0, 1)
        * np.clip((high - spread) / (high - low), 0, 1)
    )
    weight = np.clip(ndi.gaussian_filter(band[y0:y1, x0:x1].astype(np.float32), 1.0), 0, 1)
    weight *= band[y0:y1, x0:x1] | (weight > 0.5)
    weight *= confidence
    out = a.copy()
    out[y0:y1, x0:x1] = weight * unmixed + (1 - weight) * a[y0:y1, x0:x1]
    return np.clip(out, 0, 1).astype(np.float32)


def refine_alpha(
    rgb: np.ndarray,
    raw: np.ndarray,
    *,
    pull_px: int = 8,
    face: list[float] | None = None,
) -> np.ndarray:
    f = np.asarray(rgb, np.float32)
    if f.max(initial=0) > 1:
        f /= 255.0
    luma = f[..., :3] @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    alpha = np.clip((guided_filter(luma, raw) - 0.10) / 0.80, 0, 1)
    if pull_px > 0:
        alpha = ndi.grey_erosion(alpha, size=(2 * pull_px + 1, 2 * pull_px + 1))
    alpha = np.clip(ndi.gaussian_filter(alpha, 0.7), 0, 1).astype(np.float32)
    # Do not force the crown through a convex hull.  A rounded head has a
    # single topmost hull vertex, so that rewrite can turn a sound model matte
    # into a pale point.  The final cut-out choke already removes 1--2 px.
    if face:
        alpha = refine_hair(f, alpha, raw, face)
    return alpha
