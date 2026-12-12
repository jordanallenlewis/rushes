"""Health measurements for subject alpha mattes."""

from __future__ import annotations

import numpy as np
from scipy.ndimage import binary_fill_holes, distance_transform_edt, label, minimum

DIP_FRACTION_LIMIT = 0.0005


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


def interior_dips(alpha: np.ndarray) -> dict[str, float | int]:
    """Measure suspicious low alpha well inside a subject silhouette.

    The silhouette is ``alpha > 0.5`` with enclosed holes filled, then eroded by 1.5% of the short image side so an
    ordinary soft subject edge cannot count. A region below 0.9 that reaches the real exterior and has a core below
    0.5 is an opening between body parts, not an interior dip. Fully transparent enclosed regions are reported as
    holes and excluded too. Enclosed thin contours and broad soft holes remain dips.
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
    subject = a > 0.5
    filled = binary_fill_holes(subject)
    margin = max(1.0, 0.015 * min(a.shape))
    interior = distance_transform_edt(filled) > margin
    holes_mask = interior & ~subject & (a < 0.05)
    _, holes = label(holes_mask)
    low_labels, low_count = label(a < 0.9)
    exterior = ~filled
    opening_labels = np.unique(low_labels[exterior & (a < 0.5)])
    opening = np.isin(low_labels, opening_labels[opening_labels > 0]) if low_count else np.zeros_like(interior)
    openings_mask = interior & opening
    dips = interior & (a < 0.9) & ~holes_mask & ~openings_mask
    measured_interior = interior & ~holes_mask & ~openings_mask
    interior_pixels = int(np.count_nonzero(measured_interior))
    dip_pixels = int(np.count_nonzero(dips))
    return {
        "dip_fraction": float(dip_pixels / interior_pixels) if interior_pixels else 0.0,
        "dip_pixels": dip_pixels,
        "largest_dip_component": _largest(dips),
        "interior_pixels": interior_pixels,
        "hole_pixels": int(np.count_nonzero(holes_mask)),
        "largest_hole_component": _largest(holes_mask),
        "holes": int(holes),
    }
