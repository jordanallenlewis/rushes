from __future__ import annotations

import numpy as np
from scipy.ndimage import gaussian_filter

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


def _sleeve_gap() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    alpha = np.zeros((240, 320), np.float32)
    alpha[20:220, 35:285] = 1.0
    alpha[90:140, 130:190] = 0.65
    alpha[100:130, 140:180] = 0.1
    yy, xx = np.mgrid[:240, :320]
    weave = ((xx // 3 + yy // 4) % 2)[..., None]
    shirt = np.where(weave, np.array([118, 68, 52]), np.array([105, 58, 45])).astype(np.uint8)
    background = shirt.copy()
    background[90:140, 130:190] = [35, 160, 210]
    return alpha, background, shirt


def test_picture_evidence_accepts_a_sleeve_gap_and_its_soft_edge():
    alpha, picture, _shirt = _sleeve_gap()
    got = interior_dips(alpha, picture)
    assert got["dip_pixels"] == 0
    assert got["hole_pixels"] == 3000


def test_picture_evidence_uses_the_component_depth_when_alpha_never_crosses_half():
    alpha, picture, _shirt = _sleeve_gap()
    alpha[90:140, 130:190] = 0.78
    alpha[100:130, 140:180] = 0.62
    got = interior_dips(alpha, picture)
    assert got["dip_pixels"] == 0
    assert got["hole_pixels"] == 3000


def test_same_low_shape_filled_with_shirt_texture_remains_a_fault():
    alpha, _background, shirt = _sleeve_gap()
    got = interior_dips(alpha, shirt)
    assert got["dip_pixels"] == 3000
    assert got["hole_pixels"] == 0


def test_a_dark_fold_with_the_shirts_chroma_remains_a_fault():
    alpha = _silhouette()
    alpha[110:113, 100:220] = 0.1
    shirt = np.full((*alpha.shape, 3), [110, 65, 50], np.uint8)
    dark_fold = shirt.copy()
    dark_fold[110:113, 100:220] //= 2
    got = interior_dips(alpha, dark_fold)
    assert got["dip_pixels"] == 360
    assert got["hole_pixels"] == 0


def test_texture_difference_can_identify_a_same_colour_background():
    alpha, _background, _shirt = _sleeve_gap()
    yy, xx = np.mgrid[:240, :320]
    weave = ((xx // 3 + yy // 4) % 2)[..., None]
    picture = np.where(weave, np.array([160, 100, 80]), np.array([62, 26, 16])).astype(np.uint8)
    picture[90:140, 130:190] = [111, 63, 48]  # same median colour, unlike the woven subject texture
    got = interior_dips(alpha, picture)
    assert got["dip_pixels"] == 0
    assert got["hole_pixels"] == 3000


def test_picture_difference_does_not_excuse_a_thin_contour():
    alpha = _silhouette()
    alpha[110:112, 100:220] = 0.1
    picture = np.full((*alpha.shape, 3), [110, 65, 50], np.uint8)
    picture[110:112, 100:220] = [30, 170, 220]
    got = interior_dips(alpha, picture)
    assert got["dip_pixels"] == 240
    assert got["hole_pixels"] == 0


def _enclosed_patch() -> tuple[np.ndarray, np.ndarray]:
    """A subject in a flat shirt colour with a thick, enclosed, nearly transparent patch and a soft edge."""
    alpha = _silhouette()
    alpha[95:150, 120:200] = 0.6
    alpha[102:143, 128:192] = 0.04
    shirt = np.full((*alpha.shape, 3), [111, 63, 48], np.uint8)  # flat, so only colour can tell a gap from cloth
    return alpha, shirt


def _soft_patch(shirt: np.ndarray, colour: list[int]) -> np.ndarray:
    """``colour`` inside the patch, blended in softly so the picture has no hard edge that would read as texture."""
    mask = np.zeros(shirt.shape[:2], np.float32)
    mask[102:143, 128:192] = 1.0
    mask = gaussian_filter(mask, 3)[..., None]
    return (shirt * (1.0 - mask) + np.array(colour, np.float32) * mask).astype(np.uint8)


def _chroma_and_brightness(picture: np.ndarray) -> tuple[float, float]:
    core = picture[102:143, 128:192].reshape(-1, 3).astype(np.float32).mean(axis=0) / 255
    subject = picture[60:90, 120:200].reshape(-1, 3).astype(np.float32).mean(axis=0) / 255
    chroma = float(np.linalg.norm(core / core.sum() - subject / subject.sum()))
    return chroma, abs(float(core.mean() - subject.mean()))


def test_a_dark_gap_with_a_small_hue_shift_is_a_gap():
    # Half as bright as the shirt with chroma 0.02 away: below the old chroma limit of 0.03, but not a fold.
    alpha, shirt = _enclosed_patch()
    picture = _soft_patch(shirt, [46, 26, 18])
    chroma, brightness = _chroma_and_brightness(picture)
    assert 0.015 <= chroma < 0.03 and brightness > 0.08
    got = interior_dips(alpha, picture)
    assert got["dip_pixels"] == 0
    assert got["hole_pixels"] == 55 * 80


def test_a_pale_wall_with_a_strong_hue_shift_and_a_small_brightness_step_is_a_gap():
    alpha, shirt = _enclosed_patch()
    picture = _soft_patch(shirt, [78, 90, 56])  # brightness 0.02 from the shirt, chroma 0.14 away
    chroma, brightness = _chroma_and_brightness(picture)
    assert chroma >= 0.08 and brightness < 0.03
    got = interior_dips(alpha, picture)
    assert got["dip_pixels"] == 0
    assert got["hole_pixels"] == 55 * 80


def test_a_thick_shadow_with_the_shirts_chroma_remains_a_fault():
    alpha, shirt = _enclosed_patch()
    picture = _soft_patch(shirt, [55, 31, 24])  # the shirt's own chroma at half the brightness
    chroma, brightness = _chroma_and_brightness(picture)
    assert chroma < 0.015 and brightness > 0.08
    got = interior_dips(alpha, picture)
    assert got["hole_pixels"] == 0
    assert got["dip_pixels"] == 55 * 80
