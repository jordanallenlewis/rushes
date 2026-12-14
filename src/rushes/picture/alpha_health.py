"""Health measurements for subject alpha mattes."""

from __future__ import annotations

import math

import numpy as np
from scipy.ndimage import (
    binary_dilation,
    binary_fill_holes,
    binary_opening,
    distance_transform_edt,
    label,
    minimum,
    uniform_filter,
)

DIP_FRACTION_LIMIT = 0.0005
FRAGMENT_FRACTION_LIMIT = 0.005
CHROMA_STEP = 0.03
BRIGHTNESS_STEP = 0.08
MIN_CHROMA_SHIFT = 0.015


def _largest(mask: np.ndarray) -> int:
    labels, count = label(mask)
    if not count:
        return 0
    return int(np.bincount(labels.ravel())[1:].max(initial=0))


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
    minima = minimum(a, labels, np.arange(1, count + 1))
    repair = np.zeros(count + 1, bool)
    repair[1:] = minima >= core
    out = a.copy()
    out[repair[labels]] = 1.0
    return out


def _picture_array(picture: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """RGB float picture at ``shape``; health callers already have matching frames, so never resample evidence."""
    p = np.asarray(picture)
    if p.ndim == 2:
        p = np.repeat(p[..., None], 3, axis=2)
    if p.ndim != 3 or p.shape[:2] != shape or p.shape[2] < 3:
        raise ValueError("interior_dips: picture must be an HxW, HxWx3, or HxWx4 array matching alpha")
    p = p[..., :3].astype(np.float32)
    if np.issubdtype(np.asarray(picture).dtype, np.integer):
        p /= np.float32(np.iinfo(np.asarray(picture).dtype).max)
    elif p.size and float(np.nanmax(p)) > 1.5:
        p /= np.float32(255)
    return np.clip(p, 0.0, 1.0)


def _looks_like_gap(component: np.ndarray, alpha: np.ndarray, picture: np.ndarray, texture: np.ndarray) -> bool:
    """Whether one enclosed soft region contains a coherent, visibly non-subject opening.

    The component's deepest half must be thick enough not to be a contour or scattered model noise. Its camera pixels
    must then differ from the nearby solid subject in chroma and brightness, or in texture. The caller excludes the
    component as a whole, including its antialiased edge. This deliberately uses no learned labels: the alpha proposes
    a region and the picture only answers whether that region really shows different material.
    """
    minimum = float(alpha[component].min(initial=1.0))
    core = component & (alpha < (minimum + 1.0) / 2.0)
    core_pixels = int(np.count_nonzero(core))
    minimum_pixels = max(9, round(alpha.size * 0.00001))
    if core_pixels < minimum_pixels:
        return False
    depth = distance_transform_edt(core)
    minimum_radius = max(2.0, 0.0032 * min(alpha.shape))
    thickest = float(depth.max(initial=0.0))
    if thickest < minimum_radius:
        return False

    radius = max(2, round(0.006 * min(alpha.shape)))
    ring = binary_dilation(component, iterations=radius) & ~component & (alpha >= 0.95)
    if np.count_nonzero(ring) < minimum_pixels:
        return False
    core_sample = core & (depth >= max(1.0, min(3.0, thickest / 2.0)))
    if not core_sample.any():
        core_sample = core

    core_colour = np.median(picture[core_sample], axis=0)
    subject_colour = np.median(picture[ring], axis=0)
    core_chroma = core_colour / max(float(core_colour.sum()), 1e-6)
    subject_chroma = subject_colour / max(float(subject_colour.sum()), 1e-6)
    chroma_difference = float(np.linalg.norm(core_chroma - subject_chroma))
    brightness_difference = abs(float(np.mean(core_colour) - np.mean(subject_colour)))

    texture_difference = abs(float(np.median(texture[core_sample])) - float(np.median(texture[ring])))
    # Chroma and brightness add up as one distance. Two separate cliffs rejected a dark gap whose chroma differed by
    # 0.02 (limit 0.03) although it was half as bright as the subject, and a pale wall whose brightness differed by 0.02
    # (limit 0.03) although its chroma was five times the limit. A hue shift is still required for a brightness-only
    # difference: a shadowed fold in the same cloth has the cloth's chroma and must stay a fault.
    colour_difference = math.hypot(chroma_difference / CHROMA_STEP, brightness_difference / BRIGHTNESS_STEP) >= math.sqrt(
        2.0
    ) and (chroma_difference >= MIN_CHROMA_SHIFT or brightness_difference < BRIGHTNESS_STEP)
    return colour_difference or texture_difference >= 0.02


def interior_dips(
    alpha: np.ndarray, picture: np.ndarray | None = None, *, visible: np.ndarray | None = None
) -> dict[str, float | int]:
    """Measure suspicious low alpha well inside a subject silhouette.

    The silhouette is ``alpha > 0.5`` with enclosed holes filled, then eroded by 1.5% of the short image side so an
    ordinary soft subject edge cannot count. A region below 0.9 that reaches the real exterior and has a core below
    0.5 is an opening between body parts, not an interior dip.

    With alpha alone, an enclosed component with a core below 0.05 is treated as a real hole. With a matching optional
    camera ``picture``, every enclosed component instead needs a coherent deepest half whose colour or texture differs
    from the surrounding solid subject. Its whole connected soft region then counts as a gap. Thin contours, scattered
    low samples and a low-alpha patch whose picture still contains the surrounding clothing remain dips.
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
    p = _picture_array(picture, a.shape) if picture is not None else None
    subject = a > 0.5
    filled = binary_fill_holes(subject)
    margin = max(1.0, 0.015 * min(a.shape))
    interior = distance_transform_edt(filled) > margin
    low_labels, low_count = label(a < 0.9)
    exterior = ~filled
    opening_labels = np.unique(low_labels[exterior & (a < 0.5)])
    opening = np.isin(low_labels, opening_labels[opening_labels > 0]) if low_count else np.zeros_like(interior)
    openings_mask = interior & opening
    texture = None
    if p is not None:
        grey = p @ np.array([0.299, 0.587, 0.114], np.float32)
        mean = uniform_filter(grey, size=7, mode="nearest")
        variance = uniform_filter(grey * grey, size=7, mode="nearest") - mean * mean
        texture = np.sqrt(np.maximum(variance, 0.0))
    gap_labels: list[int] = []
    candidate_labels = np.unique(low_labels[interior])
    for k in candidate_labels[candidate_labels > 0]:
        component = low_labels == k
        if not np.any(component & interior) or np.any(component & exterior & (a < 0.5)):
            continue
        if p is not None:
            assert texture is not None
            is_gap = _looks_like_gap(component, a, p, texture)
        else:
            is_gap = bool(np.any(component & (a < 0.05)))
        if is_gap:
            gap_labels.append(int(k))
    holes_mask = interior & np.isin(low_labels, gap_labels)
    _, holes = label(holes_mask)
    exempt = holes_mask | openings_mask
    dips = interior & (a < 0.9) & ~exempt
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
