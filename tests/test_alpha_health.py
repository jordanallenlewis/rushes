from __future__ import annotations

import numpy as np

from rushes.picture.alpha_health import FRAGMENT_FRACTION_LIMIT, fragment_residue, interior_dips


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


def _swaying_samples(with_arm: bool = False) -> list[np.ndarray]:
    yy, xx = np.mgrid[:180, :320]
    out = []
    for dx in (-4, -2, 0, 2, 4, 2, 0, -2):
        distance = np.sqrt(((xx - (160 + dx)) / 60) ** 2 + ((yy - 100) / 76) ** 2)
        alpha = np.clip((1.08 - distance) / 0.18, 0.0, 1.0).astype(np.float32)
        if with_arm:
            alpha[114:122, 200:290] = 1.0
        out.append(alpha)
    return out


def test_fragment_qa_passes_a_clean_swaying_subject_and_a_solid_microphone_arm():
    assert fragment_residue(_swaying_samples())["fragment_fraction"] <= FRAGMENT_FRACTION_LIMIT
    assert fragment_residue(_swaying_samples(with_arm=True))["fragment_fraction"] <= FRAGMENT_FRACTION_LIMIT


def test_fragment_qa_fails_fixed_edge_scraps_and_detached_speckles():
    samples = _swaying_samples()
    for alpha in samples:
        alpha[35:55, 215:235] = 1.0  # fixed chair scrap near the shoulder
        alpha[120:124, 226:230] = 1.0  # detached fragment near the moving arm
    got = fragment_residue(samples)
    assert got["fragment_fraction"] > FRAGMENT_FRACTION_LIMIT
    assert got["fixed_pixels"] and got["detached_pixels"]
