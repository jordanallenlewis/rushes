"""Health measurements for subject alpha mattes."""

from __future__ import annotations

import numpy as np
from scipy.ndimage import binary_fill_holes, distance_transform_edt, label

DIP_FRACTION_LIMIT = 0.0005


def _largest(mask: np.ndarray) -> int:
    labels, count = label(mask)
    if not count:
        return 0
    return int(np.bincount(labels.ravel())[1:].max(initial=0))


def interior_dips(alpha: np.ndarray) -> dict[str, float | int]:
    """Measure suspicious low alpha well inside a subject silhouette.

    The silhouette is ``alpha > 0.5`` with enclosed holes filled, then eroded by 1.5% of the short image side so an
    ordinary soft subject edge cannot count. Fully transparent enclosed regions are reported as holes and excluded
    from dips; this preserves legitimate gaps between limbs and the torso.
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
    dips = interior & (a < 0.9) & ~holes_mask
    interior_pixels = int(np.count_nonzero(interior & ~holes_mask))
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
