from __future__ import annotations

import numpy as np
import pytest
from scipy.ndimage import gaussian_filter, uniform_filter1d

from rushes.picture.alpha_health import FRAGMENT_FRACTION_LIMIT, fragment_residue, interior_dips, repair_interior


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
    assert repair_interior(alpha, picture)[110, 160] == alpha[110, 160]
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


def _soft_blob(h: int, w: int, ry: float, rx: float, floor: float) -> np.ndarray:
    """A soft dip: ``floor`` at its centre, rising smoothly to 1 at its rim, like a matte's uncertain pocket."""
    y, x = np.mgrid[:h, :w].astype(np.float32)
    d = np.sqrt(((y - h / 2) / ry) ** 2 + ((x - w / 2) / rx) ** 2)
    return np.clip(floor + (1 - floor) * np.clip(d - 0.4, 0, 0.6) / 0.6, 0, 1).astype(np.float32)


def test_enclosed_soft_pocket_on_dark_cloth_is_repaired():
    # The shape of a real failure (a soft pocket between arm, mic and a black shirt near the bottom edge), made up.
    pocket = np.ones((1000, 1000), np.float32)
    pocket[-180:-20, 400:550] = _soft_blob(160, 150, 70, 65, 0.18)
    black = np.zeros((1000, 1000, 3), np.uint8)
    assert interior_dips(pocket, black)["dip_pixels"] > 10_000
    assert interior_dips(repair_interior(pocket, black), black)["dip_pixels"] == 0


def test_border_notch_is_open_only_at_the_frame_edge():
    alpha = np.ones((200, 200), np.float32)
    alpha[145:, 80:120] = 0.7
    alpha[150:-3, 90:110] = 0.2
    black = np.zeros_like(alpha)
    for _ in range(4):
        assert interior_dips(alpha, black)["dip_pixels"] == 0
        np.testing.assert_array_equal(repair_interior(alpha, black), alpha)
        alpha = np.rot90(alpha)
    alpha[-4, 90:110] = 0.7  # Still touches the border, but its core is outside the 3 px margin.
    assert interior_dips(alpha, black)["dip_pixels"] == 55 * 40
    alpha[-4, 90:110] = 0.2
    alpha[-1] = 1
    visible = np.ones_like(alpha, bool)
    visible[-1] = False
    assert interior_dips(alpha, black, visible=visible)["dip_pixels"] == 54 * 40


def test_repair_preserves_background_inside_black_pocket():
    alpha = np.ones((128, 128), np.float32)
    alpha[20:100, 30:95] = 0.18
    alpha[40:70, 60:80] = 0.0
    picture = np.zeros((128, 128, 3), np.uint8)
    picture[40:70, 60:80] = [198, 170, 120]
    repaired = repair_interior(alpha, picture)
    assert np.all(repaired[25:95, 35:55] == 1)
    assert np.all(repaired[40:70, 60:80] == 0)


def test_repair_matches_nearest_material_on_mixed_ring():
    alpha = np.ones((100, 100), np.float32)
    alpha[25:75, 25:75] = 0.2
    picture = np.full((100, 100, 3), [120, 65, 45], np.uint8)
    picture[:, :40] = [55, 80, 100]
    repaired = repair_interior(alpha, picture)
    assert repaired[50, 30] == repaired[50, 65] == 1


def test_repair_ignores_near_black_chroma_noise():
    alpha = np.ones((64, 64), np.float32)
    alpha[20:44, 20:44] = 0.2
    picture = np.full((64, 64, 3), [2, 3, 1], np.uint8)
    # The exterior happens to share the pocket's noisy hue, but the cloth matches its brightness.
    alpha[:5] = 0
    picture[:5] = [4, 1, 2]
    picture[20:44, 20:44] = [3, 1, 2]
    assert np.all(repair_interior(alpha, picture)[20:44, 20:44] == 1)


def test_repair_preserves_pixels_closer_to_exterior_than_cloth():
    alpha = np.ones((64, 64), np.float32)
    alpha[:10] = 0
    alpha[20:44, 20:44] = 0.2
    picture = np.full(alpha.shape, 100, np.uint8)
    picture[:10] = 90
    picture[20:44, 20:32] = 91
    picture[20:44, 32:44] = 99
    repaired = repair_interior(alpha, picture)
    assert repaired[32, 25] == alpha[32, 25]
    assert repaired[32, 38] == 1


def _hand_blurred_over_stripes() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A fast hand, motion-blurred, crossing a busy striped object beside the body (#301), made up: the matte keeps
    the hand solid but leaves thin low-alpha contours along the stripes' edges seen through the blur."""
    yy, xx = np.mgrid[:400, :400]
    stripes = (xx // 6) % 2 == 0
    picture = np.where(stripes, 230.0, 40.0)[..., None] * np.array([1.0, 0.95, 0.8])
    body = (((xx - 200) / 120) ** 2 + ((yy - 300) / 160) ** 2) < 1
    hand = (yy > 120) & (yy < 200) & (xx > 140) & (xx < 260)
    picture = np.where(body[..., None], np.array([60.0, 70.0, 110.0]), picture)
    cover = 0.7 * uniform_filter1d(hand.astype(np.float32), 60, axis=1)[..., None]  # the blur's exposure share
    picture = (picture * (1 - cover) + np.array([200.0, 150.0, 120.0]) * cover).astype(np.uint8)
    alpha = np.clip(gaussian_filter((body | hand).astype(np.float32), 1.0), 0, 1)
    alpha[alpha > 0.99] = 1.0
    edges = np.abs(np.diff(stripes.astype(np.int8), axis=1, prepend=0)) > 0
    contours = edges & (yy > 130) & (yy < 190) & (xx > 160) & (xx < 240)
    alpha[contours] = 0.35
    return alpha.astype(np.float32), picture, contours


def test_repair_fills_thin_contours_inside_a_hand_blurred_over_a_busy_object():
    """Each contour pixel sits on a stripe edge of the camera picture, so its nearest solid neighbour shows the other
    stripe: judged pixel by pixel it looked like different material and stayed a see-through line in the hand. A
    contour that never reaches background alpha and has no core thick enough to be an opening is not one (#301)."""
    alpha, picture, contours = _hand_blurred_over_stripes()
    assert interior_dips(alpha, picture)["dip_fraction"] > 0.0005
    repaired = repair_interior(alpha, picture)
    assert interior_dips(repaired, picture)["dip_pixels"] == 0
    assert np.all(repaired[contours] == 1.0)
    np.testing.assert_array_equal(repaired[~contours], alpha[~contours])  # the hand's own soft edge is untouched


def test_repair_fills_a_thumb_over_a_gap_only_while_the_hand_covers_it():
    """The thumb base matches the hand, but the closest solid pixels on the left are in shadow (#301)."""
    alpha = np.ones((180, 240), np.float32)
    picture = np.full((*alpha.shape, 3), [87, 57, 48], np.uint8)
    picture[:, :100] = [60, 48, 46]
    patch = np.s_[60:120, 100:132]
    for low, covered in ((0.0, False), (0.52, True), (0.15, False), (0.52, False)):
        alpha[patch] = low
        picture[patch] = [87, 57, 48] if covered else [130, 136, 141]
        repaired = repair_interior(alpha, picture)
        if covered:
            assert interior_dips(alpha, picture)["dip_pixels"] == 60 * 32
            assert np.all(repaired == 1.0)
        else:
            np.testing.assert_array_equal(repaired, alpha)


def test_repair_fills_a_thin_covered_patch_with_a_few_blended_pixels():
    """At a 1024 px model input the thumb's patch is thin, and a tenth of it blends light and shaded skin (#301)."""
    alpha = np.ones((1024, 1024), np.float32)
    skin = np.full((1024, 1024, 3), [87, 57, 48], np.uint8)
    skin[:, :700] = [60, 48, 46]
    patch, blend = np.s_[820:860, 700:706], np.s_[820:824, 700:706]
    alpha[patch] = 0.53
    skin[blend] = [120, 80, 68]  # like neither side, 10 % of the patch
    assert np.all(repair_interior(alpha, skin) == 1.0)
    weak = np.where(alpha < 1, np.float32(0.45), alpha)
    assert np.any(repair_interior(weak, skin)[blend] < 1.0)  # the matte leans to the room: not filled whole
    room = skin.copy()
    room[patch] = [130, 136, 141]
    np.testing.assert_array_equal(repair_interior(alpha, room), alpha)


def test_repair_keeps_a_thin_see_through_slit_inside_the_subject():
    """The same thin shape with a clear core (alpha 0, the room's colour in the picture) is a real slit between
    fingers, not a contour: it stays open."""
    alpha, picture, _ = _hand_blurred_over_stripes()
    alpha[150:170, 200:202] = 0.0  # 2 px wide: no thick core either
    picture[150:170, 200:202] = [230, 218, 184]
    repaired = repair_interior(alpha, picture)
    assert np.all(repaired[150:170, 200:202] == 0.0)


def test_repair_keeps_a_narrow_soft_gap_that_shows_the_wall():
    """A thin gap between an arm and the body, soft all the way (alpha never below 0.2): the wall behind it looks like
    neither side, so it stays open. Seen on a real interview, where filling it left a sharp strip of wall in the speaker."""
    yy, xx = np.mgrid[:400, :400]
    picture = np.where((xx < 200)[..., None], [60, 70, 110], [48, 48, 52]).astype(np.uint8)  # shirt, and a darker sleeve
    alpha = np.ones((400, 400), np.float32)
    alpha[:, :60] = 0.0
    picture[:, :60] = [150, 130, 95]
    gap = (np.abs(xx - 200) <= 1) & (yy > 150) & (yy < 210)
    picture[gap] = [150, 130, 95]
    alpha[gap] = np.where(xx == 200, 0.2, 0.7)[gap]  # too thin to have a thick core
    np.testing.assert_array_equal(repair_interior(alpha, picture), alpha)


def test_lit_wall_with_the_hue_of_the_shirt_is_a_gap_only_where_the_core_is_open():
    def dips(gap: int, low: float) -> dict:  # 4K, so that the edge itself is a small part of the ring around the slot
        alpha, picture = np.ones((2160, 2160), np.float32), np.full((2160, 2160, 3), 38, np.uint8)
        slot = np.s_[900:1300, 1000:1060]
        alpha[slot], picture[slot] = low, gap
        return interior_dips(alpha, picture)

    wall = dips(125, 0.0)
    assert wall["dip_pixels"] == 0 and wall["holes"] == 1
    assert dips(125, 0.6)["dip_pixels"] == 24000  # mostly subject: a weak matte on a lit fold
    assert dips(75, 0.0)["dip_pixels"] == 24000  # a fold, somewhat lighter than the cloth: a fault in the matte


def test_moving_gap_needs_matching_picture():
    cloth = np.full((240, 320, 3), [110, 65, 50], np.uint8)
    patch = np.s_[100:130, 150:160]
    room = cloth.copy()
    room[patch] = [35, 160, 210]
    opened = _silhouette()
    opened[patch] = 0
    soft = _silhouette()
    soft[patch] = 0.8
    # A one-frame fault in solid cloth, even exactly where an arm just covered the room.
    for neighbour in [(opened, cloth), (opened, room), (_silhouette(), room)]:
        assert interior_dips(soft, cloth, neighbours=(neighbour,))["dip_pixels"] == 300
    # A wider fringe of room colour makes the soft patch ambiguous on its own.
    blurred = cloth.copy()
    blurred[94:136, 144:166] = [35, 160, 210]
    assert interior_dips(soft, blurred)["dip_pixels"] == 300
    assert interior_dips(soft, blurred, neighbours=((opened, cloth),))["dip_pixels"] == 300
    assert interior_dips(soft, blurred, neighbours=((opened, room),))["dip_pixels"] == 0


def test_cloth_fault_touching_a_moving_gap_counts_even_in_the_same_component():
    opened = _silhouette()
    opened[100:130, 140:160] = 0
    soft = _silhouette()
    soft[100:130, 140:165] = 0.7
    room = np.full((240, 320, 3), 120, np.uint8)
    room[100:130, 140:160] = 20
    blurred = room.copy()
    blurred[94:136, 134:160] = 20
    got = interior_dips(soft, blurred, neighbours=((opened, room),))
    assert got["dip_pixels"] == 150
    assert got["hole_pixels"] == 600


def test_picture_scale_uses_single_precision_before_the_threshold():
    alpha = np.ones((41, 53), np.float32)
    alpha[15:25, 15:25] = 0
    picture = np.full(alpha.shape, 0.7)
    picture[15:25, 15:25] = 0.1
    picture[0, 0] = np.nextafter(1.5, 2.0)
    assert interior_dips(alpha, picture)["hole_pixels"] == 100


def test_picture_must_match_even_without_a_thick_dip():
    for picture in (np.zeros((4, 3)), np.zeros((3, 3, 2))):
        with pytest.raises(ValueError, match="matching alpha"):
            interior_dips(np.ones((3, 3)), picture)


def test_opencv_and_scipy_measure_the_same_dips(monkeypatch):
    """The fast silhouette is the same mask, on frames with many soft regions, gaps and cut-off subjects."""
    from rushes.picture import alpha_health

    pytest.importorskip("cv2")
    rng = np.random.default_rng(7)
    frames = []
    for n in range(24):
        a = gaussian_filter(rng.random((160, 220)).astype(np.float32), 2 + n % 5)
        a = np.clip((a - a.min()) / np.ptp(a) * 2.5 - 0.4, 0, 1).astype(np.float32)
        colour = np.stack([gaussian_filter(rng.random(a.shape), 4) for _ in range(3)], -1)
        frames.append((a, (np.clip((colour - 0.4) * 5, 0, 1) * 255).astype(np.uint8)))
    fast = [interior_dips(a, p) for a, p in frames]
    monkeypatch.setattr(alpha_health, "cv2", None)
    assert fast == [interior_dips(a, p) for a, p in frames]
    assert any(m["dip_pixels"] for m in fast) and any(m["hole_pixels"] for m in fast)
