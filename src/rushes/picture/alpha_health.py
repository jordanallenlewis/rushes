"""Health measurements for subject alpha mattes.

Invariants:
- Judge the picture scale at float32 precision. Test: tests/test_alpha_health.py::test_picture_scale_uses_single_precision_before_the_threshold
- A moving gap needs overlapping camera and alpha evidence in an adjacent frame. Test: tests/test_alpha_health.py::test_moving_gap_needs_matching_picture
- A clean soft silhouette must score zero interior dips. Test: tests/test_alpha_health.py::test_clean_soft_silhouette_has_no_interior_dips
- Repair weak alpha on dark clothing while preserving visible background inside it. Test: tests/test_alpha_health.py::test_repair_preserves_background_inside_black_pocket
- Repair an enclosed hand patch above half alpha without filling the gap beside it. Test: tests/test_alpha_health.py::test_repair_fills_a_thumb_over_a_gap_only_while_the_hand_covers_it
- Fill a thin enclosed contour that never reaches clear alpha when it shows the solid subject on any side of it. Test: tests/test_alpha_health.py::test_repair_fills_thin_contours_inside_a_hand_blurred_over_a_busy_object
"""

from __future__ import annotations

import math

import numpy as np
from scipy.ndimage import (
    binary_dilation,
    binary_fill_holes,
    binary_opening,
    distance_transform_edt,
    find_objects,
    label,
    uniform_filter,
)

try:  # the matte extra brings it
    import cv2
except ImportError:  # pragma: no cover - depends on the environment
    cv2 = None

DIP_FRACTION_LIMIT = 0.0005
FRAGMENT_FRACTION_LIMIT = 0.005
CHROMA_STEP = 0.03
BRIGHTNESS_STEP = 0.08
MIN_CHROMA_SHIFT = 0.015
NEAR_BLACK = 0.05
OPEN_BRIGHTNESS_STEPS = 3.0  # in a core below 0.5, this much brighter or darker than the subject is a gap at any hue
CLEAR_ALPHA = 0.05  # below this the matte shows the room: an enclosed component reaching it may be a real hole
THIN_UNLIKE_SHARE = 0.05  # a thin contour is filled when at most this share of it looks like none of its sides
COVERED_UNLIKE_SHARE = 0.15  # ... or this much, when the matte says subject (over 0.5) and the patch as a whole looks like it
TEXTURE_SIZE = 7  # px of the box the local contrast is measured in
EDGE_STEP = 0.25  # added_edge_steps: a jump between neighbouring soft-edge samples at least this big is a hard step
EDGE_STEP_GAIN = 0.10  # ... counted only where it is this much steeper than the same neighbours in the matte given
# ... after scaling the matte's own jump by the steepest slope a smooth, monotonic alpha remap may have: the cut-out's
# edge raise (`camoverlay.smooth_raise`) at its full lift (3 log-odds) is at most 2.65x as steep as the matte it remaps
# (tests pin it), so a crisp 1-2 px matte edge whose body is raised steepens in proportion (0.20 -> 0.45 a pixel, the
# same edge, narrower) and is no step. Only pairs the matte already moved more than 0.055 between are judged
# differently from the plain +0.10 test: a cliff on a smooth blur (0.03 -> 0.45, #301) counts exactly as before.
EDGE_STEP_SLOPE = 2.7
EDGE_STEP_MARGIN = 0.02  # ... soft edge: alpha inside (margin, 1 - margin), so a crisp anti-aliased line is not one
ADDED_STEP_FRACTION_LIMIT = 0.001  # cutout_edge_steps gate: added steps per soft-edge sample in a drawn cut-out frame
MIN_ADDED_STEPS = 8  # ... and at least this many in that frame: one isolated step on a small edge is no visible patch


def _largest(mask: np.ndarray) -> int:
    if not mask.any():
        return 0
    labels, count = label(mask)
    if not count:
        return 0
    return int(np.bincount(labels.ravel())[1:].max(initial=0))


def _shallow(alpha: np.ndarray, labels: np.ndarray, count: int, core: float) -> np.ndarray:
    """Labels whose minimum is at least core. Both callers label by a strict upper bound, excluding NaN."""
    keep = np.ones(count + 1, bool)
    keep[0] = False
    keep[labels[~(alpha >= core)]] = False  # one counterexample suffices, without sorting the pixels
    return keep


def solidify_shallow_interior(alpha: np.ndarray, solid: float = 0.99, core: float = 0.6) -> np.ndarray:
    """Lift enclosed shallow uncertainty to solid subject without closing a real opening.

    Components below ``solid`` are lifted only when every sample stays at or above ``core``.  Thus a shallow region
    surrounded by solid subject (or by solid subject and the image border) is repaired, while the outer background,
    a limb gap and an ordinary soft edge all keep their low-alpha core.  The component solve is linear in the number
    of pixels and has no frame history or random state.
    """
    a = np.asarray(alpha, np.float32)
    if a.ndim != 2:
        raise ValueError("solidify_shallow_interior: alpha must be a 2-D array")
    if not a.size:
        return a.copy()
    labels, count = label(a < solid)
    if not count:
        return a.copy()
    repair = _shallow(a, labels, count, core)
    out = a.copy()
    out[repair[labels]] = 1.0
    return out


def _picture_scale(picture: np.ndarray) -> float:
    """What a picture's values are divided by to reach 0..1, judged on the whole frame."""
    p = np.asarray(picture)
    if np.issubdtype(p.dtype, np.integer):
        return float(np.iinfo(p.dtype).max)
    return 255.0 if p.size and np.float32(np.nanmax(p[..., :3] if p.ndim == 3 else p)) > 1.5 else 1.0


def _picture_array(picture: np.ndarray, shape: tuple[int, ...], scale: float | None = None) -> np.ndarray:
    """RGB float picture at ``shape``; health callers already have matching frames, so never resample evidence.
    ``scale``: `_picture_scale` of the whole frame, when ``picture`` is a crop of it."""
    p = np.asarray(picture)
    if p.ndim == 2:
        p = np.repeat(p[..., None], 3, axis=2)
    if p.ndim != 3 or p.shape[:2] != shape or p.shape[2] < 3:
        raise ValueError("interior_dips: picture must be an HxW, HxWx3, or HxWx4 array matching alpha")
    p = p[..., :3].astype(np.float32)
    scale = _picture_scale(picture) if scale is None else scale
    if scale != 1.0:
        p /= np.float32(scale)
    return np.clip(p, 0.0, 1.0)


def soft_components(a: np.ndarray, margin: float) -> tuple[np.ndarray, np.ndarray]:
    """Mark openings by label, including notches whose soft lip reaches a cut frame edge."""
    labels, count = label(a < 0.9)
    opening = np.zeros(count + 1, bool)
    band = int(margin) + 1
    for edge, values in ((labels, a), (labels[::-1], a[::-1]), (labels.T, a.T), (labels.T[::-1], a.T[::-1])):
        # Require the same component to touch this edge and have a low core nearby.
        near = edge[:band][values[:band] < 0.5]
        opening[np.intersect1d(edge[0], near)] = True
    return labels, opening


def _texture(picture: np.ndarray) -> np.ndarray:
    grey = picture @ np.array([0.299, 0.587, 0.114], np.float32)
    mean = uniform_filter(grey, size=TEXTURE_SIZE, mode="nearest")
    variance = uniform_filter(grey * grey, size=TEXTURE_SIZE, mode="nearest") - mean * mean
    return np.sqrt(np.maximum(variance, 0.0))


def _colour_distance(colour: np.ndarray, reference: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Combined distance and its chroma and brightness differences, for either cloth or background."""
    chroma = colour / np.maximum(colour.sum(axis=-1, keepdims=True), 1e-6)
    reference_chroma = reference / np.maximum(reference.sum(axis=-1, keepdims=True), 1e-6)
    chroma_difference = np.linalg.norm(chroma - reference_chroma, axis=-1)
    brightness, reference_brightness = colour.mean(axis=-1), reference.mean(axis=-1)
    # Normalising nearly black RGB amplifies single-code-value noise into large hue shifts.
    chroma_difference = np.where(np.maximum(brightness, reference_brightness) < NEAR_BLACK, 0.0, chroma_difference)
    brightness_difference = np.abs(brightness - reference_brightness)
    distance = np.hypot(chroma_difference / CHROMA_STEP, brightness_difference / BRIGHTNESS_STEP)
    return distance, chroma_difference, brightness_difference


def _different_material(
    colour: np.ndarray,
    texture: np.ndarray,
    subject_colour: np.ndarray,
    subject_texture: np.ndarray | float,
    background: np.ndarray | None = None,
) -> np.ndarray:
    """Compare individual pixels or a component median with the solid ring."""
    distance, chroma_difference, brightness_difference = _colour_distance(colour, subject_colour)
    texture_difference = np.abs(texture - subject_texture)
    # Chroma and brightness add up as one distance. Two separate cliffs rejected a dark gap whose chroma differed by
    # 0.02 (limit 0.03) although it was half as bright as the subject, and a pale wall whose brightness differed by 0.02
    # (limit 0.03) although its chroma was five times the limit. A hue shift is still required for a brightness-only
    # difference: a shadowed fold in the same cloth has the cloth's chroma and must stay a fault.
    colour_difference = (distance >= math.sqrt(2.0)) & (
        (chroma_difference >= MIN_CHROMA_SHIFT) | (brightness_difference < BRIGHTNESS_STEP)
    )
    different = colour_difference | (texture_difference >= 0.02)
    if background is not None:
        different |= _colour_distance(colour, background)[0] < distance
    return different


def repair_interior(alpha: np.ndarray, picture: np.ndarray) -> np.ndarray:
    """Solidify only subject material inside soft pockets, preserving openings and visible background.

    A blurred hand can cross a colour boundary, so the nearest solid pixel may be on the wrong side (#301).
    Try all sides for thin contours above clear alpha, and for any patch where the matte stays on the subject side of
    0.5 and the core matches the solid ring; there a few pixels may be a blend of two parts of the subject. A real gap can show different material from every side."""
    a = np.asarray(alpha, np.float32)
    out = a.copy()
    labels, opening = soft_components(a, max(1.0, 0.015 * min(a.shape)))
    radius = max(2, round(0.006 * min(a.shape)))
    p = texture = background = None
    for k, bounds in enumerate(find_objects(labels), 1):
        if opening[k]:
            continue
        # Bound each dilation to the pocket and its ring, even on a noisy high-resolution matte.
        box = tuple(slice(max(0, b.start - radius), b.stop + radius) for b in bounds)
        component = labels[box] == k
        ring = binary_dilation(component, iterations=radius) & (a[box] >= 0.95)
        if np.count_nonzero(ring) < max(9, round(a.size * 0.00001)):
            continue
        if p is None:
            p = _picture_array(picture, a.shape)
            texture = _texture(p)
            exterior = opening[labels] & (a <= 0.05)
            if exterior.any():
                background = np.median(p[exterior], axis=0)
        assert texture is not None
        # A pocket can span multiple fabrics. Use the spatially closest solid sample for each pixel.
        indices = distance_transform_edt(~ring, return_distances=False, return_indices=True)
        nearest = tuple(indices[:, component])
        colour = p[box][component]
        solid = p[box][nearest]
        different = _different_material(colour, texture[box][component], solid, texture[box][nearest], background)
        if different.any() and (minimum_alpha := float(a[box][component].min())) >= CLEAR_ALPHA:
            core = _opening_core(component, a[box], a.shape)
            sample = component if core is None else core
            covered = minimum_alpha > 0.5 and not _different_material(
                np.median(p[box][sample], axis=0),
                np.median(texture[box][sample]),
                np.median(p[box][ring], axis=0),
                np.median(texture[box][ring]),
                background,
            )
            if core is None or covered:
                unlike = _unlike_every_side(component, a[box] >= 0.95, p[box], texture[box], radius, background)
                share = COVERED_UNLIKE_SHARE if covered else THIN_UNLIKE_SHARE
                if np.count_nonzero(unlike) <= share * len(unlike):  # whole or not at all: no speckles
                    different[:] = False
        out[box][component] = np.where(different, a[box][component], 1.0)
    return out


def _unlike_every_side(
    component: np.ndarray,
    solid: np.ndarray,
    picture: np.ndarray,
    texture: np.ndarray,
    reach: int,
    background: np.ndarray | None,
) -> np.ndarray:
    """For each pixel of ``component``: it shows other material than the first solid pixel in each of the eight
    directions, at most ``reach`` beyond the pocket's own width."""
    y, x = np.nonzero(component)
    colour, own = picture[y, x], texture[y, x]
    unlike = np.ones(len(y), bool)
    steps = reach + int(np.ceil(2.0 * float(distance_transform_edt(component).max(initial=0.0))))
    for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
        todo = np.arange(len(y))
        for step in range(1, steps + 1):
            ny, nx = y[todo] + dy * step, x[todo] + dx * step
            inside = (ny >= 0) & (nx >= 0) & (ny < solid.shape[0]) & (nx < solid.shape[1])
            todo, ny, nx = todo[inside], ny[inside], nx[inside]
            hit = solid[ny, nx]
            at, ny, nx = todo[hit], ny[hit], nx[hit]
            if len(at):
                unlike[at] &= _different_material(colour[at], own[at], picture[ny, nx], texture[ny, nx], background)
            todo = todo[~hit]
            if not len(todo):
                break
    return unlike


def _opening_core(component: np.ndarray, alpha: np.ndarray, shape: tuple[int, ...]) -> np.ndarray | None:
    """The deepest half of one enclosed soft region, sampled away from its rim, when it is thick enough to be an
    opening; None for a contour or scattered model noise. ``component`` and ``alpha`` may be a crop of a frame of
    ``shape``: the size limits follow the whole frame."""
    minimum = float(alpha[component].min(initial=1.0))
    core = component & (alpha < (minimum + 1.0) / 2.0)
    if np.count_nonzero(core) < max(9, round(math.prod(shape) * 0.00001)):
        return None
    depth = distance_transform_edt(core)
    thickest = float(depth.max(initial=0.0))
    if thickest < max(2.0, 0.0032 * min(shape)):
        return None
    sample = core & (depth >= max(1.0, min(3.0, thickest / 2.0)))
    return sample if sample.any() else core


def _looks_like_gap(
    component: np.ndarray,
    core_sample: np.ndarray,
    alpha: np.ndarray,
    picture: np.ndarray,
    texture: np.ndarray,
    shape: tuple[int, ...],
) -> bool:
    """Whether one enclosed soft region contains a coherent, visibly non-subject opening.

    The component's deepest half (``core_sample``, from `_opening_core`) is thick enough not to be a contour or scattered
    model noise. Its camera pixels
    must then differ from the nearby solid subject in chroma and brightness, or in texture. The caller excludes the
    component as a whole, including its antialiased edge. This deliberately uses no learned labels: the alpha proposes
    a region and the picture only answers whether that region really shows different material.

    Where the core is below 0.5, a large difference in brightness is enough: a lit grey wall behind a grey shirt has its hue.
    The arrays may be a crop, `_gap_reach` pixels around the component, of a frame of ``shape``.
    """
    radius = _gap_reach(shape)
    ring = binary_dilation(component, iterations=radius) & ~component & (alpha >= 0.95)
    if np.count_nonzero(ring) < max(9, round(math.prod(shape) * 0.00001)):
        return False

    return _gap_material(core_sample, ring, alpha, picture, texture)


def _gap_material(core_sample: np.ndarray, ring: np.ndarray, alpha: np.ndarray, picture: np.ndarray, texture: np.ndarray) -> bool:
    inside, around = np.median(picture[core_sample], axis=0), np.median(picture[ring], axis=0)
    if float(alpha[core_sample].min()) < 0.5:
        if abs(float(inside.mean() - around.mean())) >= OPEN_BRIGHTNESS_STEPS * BRIGHTNESS_STEP:
            return True
    return bool(_different_material(inside, np.median(texture[core_sample]), around, np.median(texture[ring])))


def _moving_gap_pixels(
    labels: np.ndarray,
    k: int,
    box: tuple[slice, slice],
    alpha: np.ndarray,
    picture: np.ndarray,
    scale: float,
    neighbours: tuple[tuple[np.ndarray, np.ndarray], ...],
) -> tuple[np.ndarray, np.ndarray] | None:
    """An opening can shrink to a soft sliver whose own rim already shows the room. Look for that same
    material in a wider opening one frame away. Only inspect the patch (label ``k``, in ``box``) and its immediate
    surroundings."""
    minimum = max(9, round(alpha.size * 0.00001))
    if np.count_nonzero(labels[box] == k) < minimum:
        return None
    radius = max(2, round(0.015 * min(alpha.shape)))
    crop = tuple(slice(max(0, b.start - radius), b.stop + radius) for b in box)
    patch = labels[crop] == k
    y, x = np.nonzero(patch)
    now = None
    for other, camera in neighbours:
        a = other[crop]
        if a.dtype == np.uint16:  # a stored matte as read
            a = a.astype(np.float32) / np.float32(65535)
        overlap = patch & (a < 0.5)
        if np.count_nonzero(overlap) <= len(y) / 2 or np.median(a[patch]) >= np.median(alpha[crop][patch]):
            continue
        core = _opening_core(overlap, a, alpha.shape)
        if core is None:
            continue
        ring = binary_dilation(patch, iterations=radius) & (a >= 0.95)
        if np.count_nonzero(ring) < minimum:
            continue
        p = _picture_array(camera[crop], a.shape)
        if now is None:
            now = _picture_array(np.asarray(picture)[crop], a.shape, scale)
        # Cloth covering the opening now must not inherit the previous frame's exemption.
        if np.median(np.abs(p[core] - now[core]).mean(axis=1)) > BRIGHTNESS_STEP:
            continue
        if _gap_material(core, ring, a, p, _texture(p)):
            # An adjoining fault can share the label. Keep counting pixels that were solid in the neighbour.
            soft = a[y, x] < 0.9
            return y[soft] + crop[0].start, x[soft] + crop[1].start
    return None


def _gap_reach(shape: tuple[int, ...]) -> int:
    """How far around a region `_looks_like_gap` reads the solid subject."""
    return max(2, round(0.006 * min(shape)))


def _silhouette(subject: np.ndarray, margin: float) -> tuple[np.ndarray, np.ndarray]:
    """``subject`` with its enclosed holes filled, and that eroded by ``margin``: `binary_fill_holes` and
    `distance_transform_edt`, through OpenCV when it is installed (the same masks, a tenth of the time at 4K)."""
    if cv2 is None:
        filled = binary_fill_holes(subject)
        return filled, distance_transform_edt(filled) > margin
    h, w = subject.shape
    outside = np.ones((h + 2, w + 2), np.uint8)
    np.logical_not(subject, out=outside[1:-1, 1:-1], casting="unsafe")
    cv2.floodFill(outside, None, (0, 0), 2)
    filled = outside[1:-1, 1:-1] != 2
    if filled.all():  # no exterior to measure from: scipy's own answer
        return filled, distance_transform_edt(filled) > margin
    d = cv2.distanceTransform(filled.astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    # squared distances are whole numbers: compare half-way between two, where single precision cannot matter
    return filled, d > np.float32(math.sqrt(math.floor(margin * margin) + 0.5))


def dip_bound(alpha: np.ndarray, visible: np.ndarray | None = None) -> float:
    """The largest ``dip_fraction`` that ``interior_dips`` can give for this frame, whatever its picture shows; about
    a twelfth of its cost. It takes the same silhouette and margin, counts every soft pixel inside, and leaves out only
    the regions that reach the frame edge through a pixel below 0.5: those are openings for certain."""
    import cv2  # noqa: PLC0415

    h, w = alpha.shape
    outside = np.ones((h + 2, w + 2), np.uint8)
    np.less_equal(alpha, 0.5, out=outside[1:-1, 1:-1])
    cv2.floodFill(outside, None, (0, 0), 2)
    filled = (outside[1:-1, 1:-1] != 2).astype(np.uint8)
    margin = max(1.0, 0.015 * min(h, w)) - 0.01  # the distances here are single precision: never a smaller interior
    interior = cv2.distanceTransform(filled, cv2.DIST_L2, cv2.DIST_MASK_PRECISE) > margin
    if visible is not None:
        interior &= visible
    soft = np.ones((h + 4, w + 4), np.uint8)
    np.less(alpha, 0.9, out=soft[2:-2, 2:-2])
    low = interior & (soft[2:-2, 2:-2] > 0)
    count = int(np.count_nonzero(low))
    if not count:
        return 0.0
    solid = int(np.count_nonzero(interior)) - count
    # flood from outside the frame through the edge pixels below 0.5
    soft[1, 1:-1] = soft[-2, 1:-1] = 0
    soft[1:-1, 1] = soft[1:-1, -2] = 0
    soft[1, 2:-2] = alpha[0] < 0.5
    soft[-2, 2:-2] = alpha[-1] < 0.5
    soft[2:-2, 1] = alpha[:, 0] < 0.5
    soft[2:-2, -2] = alpha[:, -1] < 0.5
    cv2.floodFill(soft, None, (0, 0), 0)
    return int(np.count_nonzero(low & (soft[2:-2, 2:-2] > 0))) / max(solid, 1)


def interior_dips(
    alpha: np.ndarray,
    picture: np.ndarray | None = None,
    *,
    visible: np.ndarray | None = None,
    neighbours: tuple[tuple[np.ndarray, np.ndarray], ...] = (),
) -> dict[str, float | int]:
    """Measure suspicious low alpha well inside a subject silhouette.

    The silhouette is ``alpha > 0.5`` with enclosed holes filled, then eroded by 1.5% of the short image side so an
    ordinary soft subject edge cannot count. A region below 0.9 that reaches the real exterior and has a core below
    0.5 is an opening between body parts, not an interior dip.

    With alpha alone, an enclosed component with a core below 0.05 is treated as a real hole. With a matching optional
    camera ``picture``, every enclosed component instead needs a coherent deepest half whose colour or texture differs
    from the surrounding solid subject. Its whole connected soft region then counts as a gap.
    Stored mattes can also supply adjacent (alpha, picture) pairs to confirm a shrinking opening at the same pixels.
    Thin contours, scattered low samples and patches that still show the surrounding clothing remain dips.
    """
    a = np.asarray(alpha, np.float32)
    if a.ndim != 2:
        raise ValueError("interior_dips: alpha must be a 2-D array")
    if not a.size:
        return {
            "dip_fraction": 0.0,
            "dip_pixels": 0,
            "largest_dip_component": 0,
            "interior_pixels": 0,
            "hole_pixels": 0,
            "largest_hole_component": 0,
            "holes": 0,
        }
    if picture is not None:
        picture = np.asarray(picture)
        if picture.shape[:2] != a.shape or not (picture.ndim == 2 or (picture.ndim == 3 and picture.shape[2] >= 3)):
            raise ValueError("interior_dips: picture must be an HxW, HxWx3, or HxWx4 array matching alpha")
    margin = max(1.0, 0.015 * min(a.shape))
    filled, interior = _silhouette(a > 0.5, margin)
    low_labels, opening = soft_components(a, margin)
    opening[low_labels[~filled & (a < 0.5)]] = True
    openings_mask = interior & opening[low_labels]
    gap = np.zeros(len(opening), bool)
    moving = np.zeros_like(interior)
    low = interior & (a < 0.9)
    inside = np.bincount(low_labels[low], minlength=len(opening)) > 0
    inside[0] = False
    candidates = np.flatnonzero(inside & ~opening)
    if len(candidates):  # each region is judged in its own box: a noisy 4K matte has hundreds
        scale = _picture_scale(picture) if picture is not None else 1.0
        reach = _gap_reach(a.shape) + 1 + TEXTURE_SIZE // 2
        boxes = find_objects(low_labels)
        for k in candidates:
            box = tuple(slice(max(0, b.start - reach), b.stop + reach) for b in boxes[k - 1])
            component = low_labels[box] == k
            if picture is not None:
                core = _opening_core(component, a[box], a.shape)
                if core is not None:  # only a region thick enough to be an opening needs the camera's pixels
                    p = _picture_array(np.asarray(picture)[box], component.shape, scale)
                    gap[k] = _looks_like_gap(component, core, a[box], p, _texture(p), a.shape)
                if not gap[k] and neighbours:
                    pixels = _moving_gap_pixels(low_labels, k, boxes[k - 1], a, picture, scale, neighbours)
                    if pixels is not None:
                        moving[pixels] = True
            else:
                gap[k] = bool(np.any(component & (a[box] < CLEAR_ALPHA)))
    holes_mask = interior & (gap[low_labels] | moving)
    _, holes = label(holes_mask)
    exempt = holes_mask | openings_mask
    dips = low & ~exempt
    measured_interior = interior & ~exempt
    # Classify openings using the full silhouette so cropping cannot turn an enclosed dip into a gap.
    outside = {}
    if visible is not None:
        outside = {"outside_pixels": int(np.count_nonzero(dips & ~visible))}
        dips &= visible
        measured_interior &= visible
    interior_pixels = int(np.count_nonzero(measured_interior))
    dip_pixels = int(np.count_nonzero(dips))
    return {
        **outside,
        "dip_fraction": float(dip_pixels / interior_pixels) if interior_pixels else 0.0,
        "dip_pixels": dip_pixels,
        "largest_dip_component": _largest(dips),
        "interior_pixels": interior_pixels,
        "hole_pixels": int(np.count_nonzero(holes_mask)),
        "largest_hole_component": _largest(holes_mask),
        "holes": int(holes),
    }


def fragment_residue(samples: list[np.ndarray]) -> dict[str, float | int]:
    """Area of suspicious fixed edge scraps or small detached components near the main subject.

    Fixed pixels must stay solid to within the 16-bit storage quantum across all samples and lie in the silhouette's
    narrow outer band. Exclude the solid interior of an attached object before measuring this band, then allow
    elongated arms too. Detached components are counted only when small next to the largest subject component.
    """
    if not samples:
        return {"fragment_fraction": 0.0, "fragment_pixels": 0, "fixed_pixels": 0, "detached_pixels": 0, "subject_pixels": 0}
    arrays = [np.asarray(a, np.float32) for a in samples]
    if any(a.ndim != 2 or a.shape != arrays[0].shape for a in arrays):
        raise ValueError("fragment_residue: samples must be equally sized 2-D arrays")
    stack = np.stack(arrays)
    h, w = stack.shape[1:]
    subject = np.median(stack, axis=0) >= 0.5
    edge = subject & (distance_transform_edt(subject) <= max(2.0, 0.02 * min(h, w)))
    fixed = np.max(stack, axis=0) - np.min(stack, axis=0) <= 2.0 / 65535.0
    fixed &= np.min(stack, axis=0) >= 0.98
    # Measure thickness before clipping to the edge. Keep detached scraps in the measurement.
    components, _ = label(subject)
    main_id = np.argmax(np.bincount(components.ravel())[1:]) + 1 if subject.any() else 0
    thick = binary_opening(fixed & (components == main_id), iterations=max(2, round(w / 100)))
    fixed &= edge & ~thick
    fixed_labels, fixed_count = label(fixed)
    suspicious_fixed = fixed.copy()
    for component in range(1, fixed_count + 1):
        region = fixed_labels == component
        ys, xs = np.where(region)
        if len(xs) < max(6, round(h * w * 0.00035)):
            continue
        coords = np.column_stack((xs, ys)).astype(np.float64)
        covariance = np.cov(coords, rowvar=False) if len(coords) > 1 else np.zeros((2, 2))
        eigenvalues = np.linalg.eigvalsh(covariance)
        elongation = np.sqrt(float(eigenvalues[-1]) / max(0.25, float(eigenvalues[0])))
        extent = max(int(np.ptp(xs)) + 1, int(np.ptp(ys)) + 1)
        if elongation >= 3.0 and extent >= max(8, round(w / 32)) and distance_transform_edt(region).max() >= 1.5:
            suspicious_fixed[region] = False

    detached = 0
    for alpha in stack:
        labels, count = label(alpha >= 0.5)
        if count < 2:
            continue
        sizes = np.bincount(labels.ravel())
        main_label = int(np.argmax(sizes[1:]) + 1)
        main = labels == main_label
        near = binary_dilation(main, iterations=max(2, round(min(h, w) * 0.03)))
        frame_detached = sum(
            int(sizes[component])
            for component in range(1, count + 1)
            if component != main_label and sizes[component] <= 0.03 * sizes[main_label] and np.any((labels == component) & near)
        )
        detached = max(detached, frame_detached)
    fixed_pixels = int(np.count_nonzero(suspicious_fixed))
    subject_pixels = int(np.count_nonzero(subject))
    pixels = fixed_pixels + detached
    return {
        "fragment_fraction": float(pixels / subject_pixels) if subject_pixels else 0.0,
        "fragment_pixels": pixels,
        "fixed_pixels": fixed_pixels,
        "detached_pixels": detached,
        "subject_pixels": subject_pixels,
    }


def edge_steps_fail(measure: dict) -> bool:
    """One drawn frame's `added_edge_steps` measure fails the ``cutout_edge_steps`` gate: over
    `ADDED_STEP_FRACTION_LIMIT` of its soft edge and at least `MIN_ADDED_STEPS` samples. A cliff on a contour adds one
    step per contour sample (159 on the NASA fingertip crop); a single isolated step on a small edge (1 of 269 soft
    samples is 0.37 %) is no block-edged patch. Judged per frame, never on a frame picked by one of the two."""
    return float(measure["added_fraction"]) > ADDED_STEP_FRACTION_LIMIT and int(measure["added_steps"]) >= MIN_ADDED_STEPS


def added_edge_steps(before: np.ndarray, after: np.ndarray) -> dict[str, float | int]:
    """Hard alpha steps ``after`` adds to the soft edge of ``before`` (both H x W, 0..1, the same frame): neighbouring
    pairs (right and down) whose samples are both inside the soft edge of ``after`` and whose jump is over
    `EDGE_STEP` and at least `EDGE_STEP_GAIN` more than `EDGE_STEP_SLOPE` times the same pair's jump in ``before``.
    A smooth edge remap adds none, also where it steepens a crisp matte edge in proportion (raising a hand's body
    over a window makes its 2 px edge narrower, never a step it did not have); a raise that stops at a contour (the
    0.5 line of a motion-blurred fingertip, neighbours 0.03 apart pushed 0.4 apart) adds one per contour sample.
    ``added_fraction`` is per soft-edge sample of ``after``."""
    a0 = np.asarray(before, np.float32)
    a1 = np.asarray(after, np.float32)
    if a0.shape != a1.shape or a1.ndim != 2:
        raise ValueError("added_edge_steps: before and after must be 2-D arrays of one shape")
    soft = (a1 > EDGE_STEP_MARGIN) & (a1 < 1.0 - EDGE_STEP_MARGIN)
    added = 0
    for axis in (0, 1):
        d1 = np.abs(np.diff(a1, axis=axis))
        d0 = np.abs(np.diff(a0, axis=axis))
        both = soft[1:] & soft[:-1] if axis == 0 else soft[:, 1:] & soft[:, :-1]
        added += int((both & (d1 > EDGE_STEP) & (d1 > EDGE_STEP_SLOPE * d0 + EDGE_STEP_GAIN)).sum())
    band = int(soft.sum())
    return {"added_steps": added, "soft_pixels": band, "added_fraction": round(added / band, 6) if band else 0.0}
