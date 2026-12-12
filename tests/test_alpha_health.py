from __future__ import annotations

import numpy as np

from rushes.picture.alpha_health import interior_dips


def _silhouette() -> np.ndarray:
    yy, xx = np.mgrid[:240, :320]
    return ((((xx - 160) / 92) ** 2 + ((yy - 125) / 108) ** 2) < 1).astype(np.float32)


def test_clean_soft_silhouette_has_no_interior_dips():
    alpha = _silhouette()
    assert interior_dips(alpha)["dip_fraction"] == 0.0


def test_thin_contour_and_blob_are_interior_dips():
    alpha = _silhouette()
    alpha[92:95, 105:215] = 0.72
    alpha[130:145, 145:165] = 0.42
    got = interior_dips(alpha)
    assert got["dip_pixels"] == 630
    assert got["largest_dip_component"] == 330
    assert got["dip_fraction"] > 0.0005


def test_enclosed_transparent_gap_is_a_hole_not_a_dip():
    alpha = _silhouette()
    alpha[105:145, 175:185] = 0.0
    got = interior_dips(alpha)
    assert got["holes"] == 1
    assert got["hole_pixels"] == 400
    assert got["largest_hole_component"] == 400
    assert got["dip_pixels"] == 0
