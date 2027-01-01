"""Clean plate: the background of a shot with the subject taken out (DESIGN 10.8, ADR 0009).

Blurring a frame that still holds the subject smears the subject's colours into the background around it (the glow
round every segmentation blur). The bokeh stage therefore blurs a **plate** that never contains the subject:

- `clean_plate`: one plate per shot from sampled frames and their alphas. Each pixel is the **temporal median** of the
  frames on which it was background (outside the subject's *hole*: alpha above `HOLE_ALPHA`, grown by `grow_px`), so
  wherever the subject moved, the real background behind it comes back; pixels the subject never uncovered are filled
  by **push-pull** (pyramid) interpolation from the background around them (Gortler et al. 1996).
- `fill_background`: the background of one frame: the frame itself outside the hole, the clean plate inside it (or a
  push-pull fill of the frame's own background when there is no plate, e.g. a moving camera), blended over a soft seam.

Arrays: float32 frames (H, W, C) in any one unit, alphas float (H, W) in [0, 1]. OpenCV when available for local colour ranges, otherwise SciPy.

Invariants:
- A softened recovery mask may only read verified background. Test: tests/test_bokeh.py::test_recovered_gap_never_blurs_subject_colour_into_plate
- Exclude subject colour from the clean plate even where the subject never moves. Test: tests/test_bokeh.py::test_no_subject_colour_in_plate
- One clean plate only serves a shot whose background keeps its light; a step in the background level (an exposure jump, damaged or black frames) means per-frame fill. Test: tests/test_bokeh.py::test_lighting_steps_are_found_from_the_background_levels
- One clean plate only serves a shot whose sampled frames show its background wherever they show background; a plate that holds part of the subject (a matte that missed it while it stood still) means per-frame fill. Test: tests/test_bokeh.py::test_the_background_layer_never_shows_the_subject_where_he_is_not
- Recover visible background in a soft matte gap without changing the opaque subject. Test: tests/test_bokeh.py::test_unseen_plate_fill_does_not_make_a_seam_across_a_bright_background_gap
"""

from __future__ import annotations

from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from scipy import ndimage as ndi

from .. import native
from ..compute import thread_count

__all__ = [
    "HOLE_ALPHA",
    "clean_plate",
    "edge_background",
    "fill_background",
    "frame_agrees",
    "grow_for",
    "lighting_steady",
    "hole_mask",
    "plate_agrees",
    "push_pull",
    "recover_unseen_background",
    "resize",
]

HOLE_ALPHA = 0.02  # alpha above this is subject (its colour would show in the plate)
BAND_ROWS = 32  # rows per thread job of the plate's median
LIGHT_SPREAD = 0.08  # background levels of one shot may differ by at most this share of their median
GHOST_DIFF = 0.08  # a visible background pixel this far (share of full level) from the plate is not the plate's
GHOST_SHARE = 0.001  # more such pixels than this share of the frame: the plate holds something the frame does not
GHOST_SIZE = 0.02  # ... in patches at least this share of the frame width across (a chair arm that shifts is thinner)
GROW_SHARE = 0.004  # the hole grows by this share of the frame width (4 px at 960 wide), at least 2 px


def grow_for(width: int) -> int:
    return max(2, round(GROW_SHARE * width))


def resize(a: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Bilinear resize of a float (H, W) or (H, W, C) array to ``size`` (w, h); area-weighted when shrinking."""
    from PIL import Image  # noqa: PLC0415

    a = np.asarray(a, np.float32)
    if (a.shape[1], a.shape[0]) == tuple(size):
        return a.copy()
    if a.ndim == 2:
        return np.asarray(Image.fromarray(a, "F").resize(size, Image.BILINEAR), np.float32)
    return np.dstack([resize(a[..., c], size) for c in range(a.shape[2])])


def _surroundings(mask: np.ndarray, pad: int) -> tuple[slice, slice]:
    """The smallest box around a nonempty mask, plus the pixels its filter can reach."""
    rows, cols = np.flatnonzero(mask.any(1)), np.flatnonzero(mask.any(0))
    return (
        slice(max(0, int(rows[0]) - pad), int(rows[-1]) + pad + 1),
        slice(max(0, int(cols[0]) - pad), int(cols[-1]) + pad + 1),
    )


def hole_mask(alpha: np.ndarray, grow_px: int) -> np.ndarray:
    """Where the subject is or may bleed: alpha > `HOLE_ALPHA`, grown by ``grow_px`` (a round dilation)."""
    on = np.asarray(alpha) > HOLE_ALPHA
    if not on.any() or grow_px <= 0:
        return on
    # Outside this box the closest mark is already too far away. All the marks stay inside it.
    box = _surroundings(on, int(grow_px)) if on.ndim == 2 and np.isfinite(grow_px) else (...,)
    part = on[box]
    on[box] = native.pick(
        "grow", lambda: native.grow(part, grow_px), lambda: ndi.distance_transform_edt(~part) <= grow_px, strict=True
    )
    return on


def _down(a: np.ndarray) -> np.ndarray:
    h, w = a.shape[:2]
    ph, pw = h + (h & 1), w + (w & 1)
    if (ph, pw) != (h, w):
        pad = ((0, ph - h), (0, pw - w)) + ((0, 0),) * (a.ndim - 2)
        a = np.pad(a, pad, mode="edge")
    return a.reshape(ph // 2, 2, pw // 2, 2, *a.shape[2:]).mean(axis=(1, 3))


def push_pull(img: np.ndarray, weight: np.ndarray, levels: int = 12, confidence: float = 4.0) -> np.ndarray:
    """Fill pixels of ``img`` (H, W, C) whose ``weight`` (H, W, 0..1) is low from the weighted ones around them.

    Pull: halve the weighted image and the weights level by level; push: from the coarsest level back up, each level
    keeps its own normalised colour where it is confident (weight * ``confidence`` >= 1) and blends toward the
    upsampled coarser fill below that (``confidence = 1``: a pixel's own colour counts exactly by its weight). Pixels with weight 1 come back unchanged; with no weight anywhere the image is returned as it is."""
    img = np.asarray(img, np.float32)
    w = np.clip(np.asarray(weight, np.float32), 0.0, 1.0)
    if not (w > 0).any():
        return img.copy()
    pyr: list[tuple[np.ndarray, np.ndarray]] = []
    cur_i, cur_w = img * w[..., None], w
    for _ in range(levels):
        pyr.append((cur_i, cur_w))
        if min(cur_w.shape) <= 2 or (cur_w > 0).all():
            break
        cur_i, cur_w = _down(cur_i), _down(cur_w)
    fill = None
    for i_l, w_l in reversed(pyr):
        own = i_l / np.maximum(w_l, 1e-8)[..., None]
        if fill is None:
            fill = np.where((w_l > 0)[..., None], own, own[w_l > 0].mean(0) if (w_l > 0).any() else 0.0)
            continue
        up = resize(fill, (w_l.shape[1], w_l.shape[0]))
        a = np.clip(w_l * confidence, 0.0, 1.0)[..., None]
        fill = a * own + (1.0 - a) * up
    assert fill is not None
    out = np.where((w >= 1.0)[..., None], img, fill)
    return out.astype(np.float32)


def _hidden_median(F: np.ndarray, hide: np.ndarray) -> np.ndarray:
    """The median over the frames of ``F`` (N, H, W, C) that ``hide`` (N, H, W) leaves in; every pixel keeps one at
    least. The values are those of ``np.nanmedian``, which takes ten seconds on one core for a 4K shot's samples: this
    sorts bands of rows on every core."""
    out = np.empty(F.shape[1:], F.dtype)

    def sort(rows: slice) -> np.ndarray:
        s = np.where(hide[:, rows, :, None], np.inf, F[:, rows])
        s.sort(axis=0)
        n = (~hide[:, rows]).sum(0)[None, ..., None]
        lo, hi = (np.take_along_axis(s, i, axis=0)[0] for i in ((n - 1) // 2, n // 2))
        return (lo + hi) / F.dtype.type(2)

    def band(y: int) -> None:
        rows = slice(y, y + BAND_ROWS)
        out[rows] = native.pick("median", lambda: native.median(F, hide, rows), lambda: sort(rows))

    with ThreadPoolExecutor(thread_count(), thread_name_prefix="rushes-plate") as pool:
        list(pool.map(band, range(0, F.shape[1], BAND_ROWS)))
    return out


def clean_plate(
    frames: Iterable[np.ndarray],
    alphas: Iterable[np.ndarray],
    grow_px: int | None = None,
    *,
    return_unseen: bool = False,
):  # noqa: ANN201
    """The shot's background without the subject (H, W, C), from frames and their alphas (same size).

    Temporal median where the subject moved (each pixel over the frames on which it was outside the subject's hole;
    with four or more frames a pixel needs two such frames, so one bad matte frame cannot place the subject in the
    plate), push-pull fill where the subject never left."""
    F = np.stack([np.asarray(f, np.float32) for f in frames])
    A = [np.asarray(a, np.float32) for a in alphas]
    if len(A) != len(F) or not len(F):
        raise ValueError(f"clean_plate needs as many alphas as frames ({len(A)} vs {len(F)}), at least one")
    grow = grow_for(F.shape[2]) if grow_px is None else int(grow_px)
    with ThreadPoolExecutor(thread_count(), thread_name_prefix="rushes-plate") as pool:
        holes = np.stack(list(pool.map(lambda a: hole_mask(a, grow), A)))
    seen = (~holes).sum(0)
    need = 2 if len(F) >= 4 else 1
    # a pixel never seen keeps its own values (no all-NaN column, so no warning: stages overlap, ADR 0020, and the
    # process-wide warning filters are never swapped); it is not valid below and is filled by push-pull
    hide = holes & (seen > 0)[None]
    med = _hidden_median(F, hide)
    valid = seen >= need
    med = np.where(valid[..., None], med, 0.0).astype(np.float32)
    plate = push_pull(med, valid.astype(np.float32))
    return (plate, ~valid) if return_unseen else plate


def lighting_steady(
    frames: Iterable[np.ndarray], alphas: Iterable[np.ndarray], grow_px: int | None = None, spread: float = LIGHT_SPREAD
) -> bool:
    """Whether the background of the sampled frames keeps one light, so one clean plate can serve them all.

    The level of a frame is the mean luma of the pixels outside the subject's hole. A shot whose level steps or
    ramps (an exposure jump, a light switched on, black or damaged frames) has a plate that mixes the lightings: the
    dominant one everywhere and the other where the subject uncovered the background, which shows as a ghost of the
    subject. Levels spread over more than ``spread`` of their median are not steady."""

    def level(sample: tuple[np.ndarray, np.ndarray]) -> float | None:
        f, a = (np.asarray(v, np.float32) for v in sample)
        out = ~hole_mask(a, grow_for(f.shape[1]) if grow_px is None else int(grow_px))
        if not out.any():
            return None
        if f.ndim == 3:
            # Gather whole pixels in the same order as f[out], keeping both means separate.
            return float(np.compress(out.ravel(), f.reshape(out.size, -1), axis=0).mean(-1).mean())
        return float(f[out].mean())

    with ThreadPoolExecutor(thread_count(), thread_name_prefix="rushes-plate") as pool:
        levels = [v for v in pool.map(level, zip(frames, alphas, strict=True)) if v is not None]
    if len(levels) < 2:
        return True
    med = max(float(np.median(levels)), 1e-3)
    return (max(levels) - min(levels)) <= spread * med


def plate_agrees(
    frames: Iterable[np.ndarray],
    alphas: Iterable[np.ndarray],
    plate: np.ndarray,
    grow_px: int | None = None,
    *,
    white: float = 1.0,
) -> bool:
    """Whether every sampled frame's visible background (outside the subject's hole) is the plate's, so the plate holds
    nothing of the subject.

    The plate is a median: where the matte missed part of a subject that stood still on most samples, that part is in
    the plate, and once the subject moves away it shows there as a duplicate of it. The frame then shows background
    where the plate shows the subject. A sample disagrees when more than `GHOST_SHARE` of the frame differs from
    the plate by more than `GHOST_DIFF` of ``white`` (the unit's full level) in some channel, counting only patches at
    least `GHOST_SIZE` of the frame width across: a seated speaker nudges the chair all the time, and those slivers
    are no duplicate of them."""

    def agrees(sample: tuple[np.ndarray, np.ndarray]) -> bool:
        f, a = sample
        grow = grow_for(f.shape[1]) if grow_px is None else int(grow_px)
        return frame_agrees(f, a, plate, grow, white)

    with ThreadPoolExecutor(thread_count(), thread_name_prefix="rushes-plate") as pool:
        return all(pool.map(agrees, zip(frames, alphas, strict=True)))


def frame_agrees(frame: np.ndarray, alpha: np.ndarray, plate: np.ndarray, grow: int, white: float = 1.0) -> bool:
    """Apply the same ghost check to an individual frame on a composite worker."""
    diff = np.asarray(frame, np.float32) - np.asarray(plate, np.float32)
    np.abs(diff, out=diff)
    if diff.ndim == 3:
        # Two array operations avoid a separate short reduction at every RGB pixel.
        diff = np.maximum(np.maximum(diff[..., 0], diff[..., 1]), diff[..., 2]) if diff.shape[-1] == 3 else diff.max(-1)
    far = diff > GHOST_DIFF * white
    far &= ~hole_mask(np.asarray(alpha, np.float32), grow)
    side = max(3, round(GHOST_SIZE * plate.shape[1])) | 1
    return far.mean() <= GHOST_SHARE or _patches(far, side).mean() <= GHOST_SHARE


def _patches(on: np.ndarray, side: int) -> np.ndarray:
    """``ndi.binary_opening(on, np.ones((side, side)))`` for an odd ``side``, one axis at a time: the same mask, with
    work per pixel that does not grow with ``side``."""
    kept = ndi.minimum_filter(on.astype(np.uint8), side, mode="constant")
    return ndi.maximum_filter(kept, side, mode="constant") > 0


def _verified_background(scene: np.ndarray, seen: np.ndarray, candidate: np.ndarray, reach: int) -> np.ndarray:
    """Test only candidate colours against the local range of visible background."""
    try:
        import cv2  # type: ignore[import-not-found]  # noqa: PLC0415
    except ImportError:
        cv2 = None

    at = np.nonzero(candidate)
    side = 2 * reach + 1
    low = np.where(seen[..., None], scene, np.inf)
    high = np.where(seen[..., None], scene, -np.inf)
    # Repeating a border value cannot change an extremum. Keep SciPy's treatment of NaNs.
    if cv2 is not None and scene.shape[2] == 3 and np.isfinite(scene).all():
        kernel = np.ones((side, side), np.uint8)
        lo = cv2.erode(low, kernel, borderType=cv2.BORDER_REPLICATE)[at]
        hi = cv2.dilate(high, kernel, borderType=cv2.BORDER_REPLICATE)[at]
    else:
        lo = ndi.minimum_filter(low, (side, side, 1))[at]
        hi = ndi.maximum_filter(high, (side, side, 1))[at]
    values = scene[at]
    safe = np.zeros_like(candidate)
    safe[at] = np.all((values >= lo - 0.05) & (values <= hi + 0.05), axis=-1)
    return safe


def recover_unseen_background(
    frame: np.ndarray,
    alpha: np.ndarray,
    plate: np.ndarray,
    unseen: np.ndarray,
    grow_px: int | None = None,
) -> tuple[np.ndarray, bool]:
    """Put visible background back into an unseen part of a clean plate.

    A plate pixel hidden by the subject in every sample is a push-pull guess. Sometimes a narrow real background gap
    carries a soft matte lobe on every sample, so the plate calls it hidden and the guess has the wrong brightness.
    Recover only soft-band pixels below alpha 0.5 whose RGB colour occurs in definite visible background nearby.
    A Gaussian transition followed by the lens blur avoids exposing the hard edge of the plate's seen/unseen map.
    A subject-coloured edge does not match that background envelope and keeps the clean plate, so it cannot make a
    halo; a narrow real gap remains recoverable even when it is close to solid subject on both sides.
    """
    I = np.asarray(frame, np.float32)
    a = np.asarray(alpha, np.float32)
    p = np.asarray(plate, np.float32)
    missing = np.asarray(unseen, bool)
    if a.shape != missing.shape or I.shape[:2] != a.shape or p.shape != I.shape:
        raise ValueError("recover_unseen_background needs matching frame, alpha, plate and unseen shapes")
    grow = grow_for(I.shape[1]) if grow_px is None else int(grow_px)
    candidate = missing & (a >= HOLE_ALPHA) & (a < 0.5)
    if not candidate.any():
        return p, False
    reach = max(6, round(24 * I.shape[1] / 1920))
    box = _surroundings(candidate, reach)
    candidate[box] = _verified_background(I[box], a[box] < HOLE_ALPHA, candidate[box], reach)
    safe = candidate
    if not safe.any():
        return p, False
    # SciPy truncates its Gaussian at four sigma. Include all that support, even beyond the colour test's box.
    sigma = max(1.0, grow / 2.0)
    box = _surroundings(safe, int(4 * sigma + 0.5))
    safe = safe[box]
    weight = ndi.gaussian_filter(safe.astype(np.float32), sigma, mode="nearest")
    support = ndi.gaussian_filter(missing[box].astype(np.float32), sigma, mode="nearest")
    # Normalise at the hard seen/unseen boundary. Smoothing spreads confidence across the subject edge,
    # so only read the frame at verified pixels. Elsewhere keep the original zero-weight arithmetic
    # for signed zeros and non-finite inputs.
    at = np.nonzero(safe)
    num, den = weight[at], support[at]
    k = np.clip(np.divide(num, den, out=np.zeros_like(num), where=den > 1e-4), 0.0, 1.0)[:, None]
    out = 0.0 * I
    out += p
    out[box][at] = k * I[box][at] + (1.0 - k) * p[box][at]
    return out, True


def fill_background(
    frame: np.ndarray, alpha: np.ndarray, plate: np.ndarray | None = None, grow_px: int | None = None
) -> np.ndarray:
    """One frame's background (H, W, C): the frame outside the subject's hole, ``plate`` inside it (or a push-pull
    fill from the frame's own background without a plate), over a soft seam just outside the hole."""
    frame = np.asarray(frame, np.float32)
    grow = grow_for(frame.shape[1]) if grow_px is None else int(grow_px)
    hole = hole_mask(alpha, grow)
    if not hole.any():
        return frame.copy()
    keep = 1.0 - ndi.gaussian_filter(hole.astype(np.float32), max(1.0, grow / 2.0))
    keep = np.clip(keep, 0.0, 1.0) * ~hole
    fill = plate if plate is not None else push_pull(frame, keep**2)
    k = keep[..., None]
    return (k * frame + (1.0 - k) * np.asarray(fill, np.float32)).astype(np.float32)


def edge_background(frame: np.ndarray, alpha: np.ndarray, fallback: np.ndarray, pad: int = 64, own: bool = True) -> np.ndarray:
    """The old background under the subject's soft edge, from the frame itself, at full resolution: a push-pull fill
    over the bounding box of the soft band (``HOLE_ALPHA <= a < 1``) plus ``pad``, every pixel weighted continuously
    by ``(1 - a) ** 4`` (no erosion, no threshold: a dark chair back right behind a shoulder is kept, and a pixel's
    own colour counts exactly by its weight); ``fallback`` everywhere else. ``own=False`` leaves the band's own
    pixels out (weight 0), which gives the background *around* the edge: the reference `refine_alpha` checks a band
    pixel against."""
    a = np.asarray(alpha, np.float32)
    band = (a >= HOLE_ALPHA) & (a < 1.0)
    out = np.array(fallback, np.float32, copy=True)
    if not band.any():
        return out
    ys, xs = np.nonzero(band)
    H, W = a.shape
    y0, y1 = max(0, int(ys.min()) - pad), min(H, int(ys.max()) + pad + 1)
    x0, x1 = max(0, int(xs.min()) - pad), min(W, int(xs.max()) + pad + 1)
    ac = a[y0:y1, x0:x1]
    w = (1.0 - ac) ** 4
    if not own:
        w = np.where(ac >= HOLE_ALPHA, 0.0, w).astype(np.float32)
    if not (w > 0).any():
        return out
    out[y0:y1, x0:x1] = push_pull(np.asarray(frame, np.float32)[y0:y1, x0:x1], w, confidence=1.0)
    return out
