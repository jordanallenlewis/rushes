from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import cv2  # type: ignore[import-not-found]
import numpy as np
import pytest
from PIL import Image, ImageDraw

from rushes.thumbs.compositor import (
    BriefError,
    _face_zone,
    _face_zone_from_landmarks,
    _match_plate_grade,
    _retouch,
    render_brief,
)
from scripts.thumb_compare import main as compare_main
from scripts.thumb_compare import retouch_diff

DATA = Path(__file__).parent / "data"


def _brief(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def _synthetic_assets(path: Path) -> None:
    yy, xx = np.mgrid[:360, :640]
    plate = np.dstack([20 + xx * 0.08, 24 + yy * 0.12, 50 + xx * 0.18]).clip(0, 255).astype(np.uint8)
    Image.fromarray(plate).save(path / "plate.png")
    panel = Image.new("RGB", (300, 180), (18, 22, 32))
    draw = ImageDraw.Draw(panel)
    for y in range(20, 170, 25):
        draw.rounded_rectangle((20, y, 280, y + 12), radius=4, fill=(30 + y // 2, 180, 225))
    panel.save(path / "panel.png")
    subject = Image.new("RGB", (220, 300), (45, 58, 78))
    draw = ImageDraw.Draw(subject)
    draw.ellipse((42, 8, 178, 145), fill=(174, 112, 88))
    draw.ellipse((70, 55, 90, 69), fill=(30, 20, 18))
    draw.ellipse((130, 55, 150, 69), fill=(30, 20, 18))
    draw.ellipse((92, 96, 130, 109), fill=(90, 40, 35))
    draw.ellipse((70, 35, 79, 44), fill=(220, 35, 35))
    subject.save(path / "subject.png")
    alpha = Image.new("L", (220, 300), 0)
    draw = ImageDraw.Draw(alpha)
    draw.ellipse((38, 5, 182, 155), fill=255)
    draw.rounded_rectangle((25, 125, 195, 320), radius=45, fill=255)
    alpha.save(path / "subject-alpha.png")


def test_schema_reports_missing_invalid_and_unknown_fields(tmp_path):
    _synthetic_assets(tmp_path)
    brief = _brief("thumb_brief_screen_panel.json")
    del brief["canvas"]["width"]
    with pytest.raises(BriefError, match=r"canvas.*width.*required"):
        render_brief(brief, base_dir=tmp_path)
    brief = _brief("thumb_brief_screen_panel.json")
    brief["plate"]["zoom"] = 0
    with pytest.raises(BriefError, match=r"plate.zoom"):
        render_brief(brief, base_dir=tmp_path)
    brief = _brief("thumb_brief_screen_panel.json")
    brief["mystery"] = True
    with pytest.raises(BriefError, match=r"Additional properties.*mystery"):
        render_brief(brief, base_dir=tmp_path)


def test_synthetic_panel_gradient_text_retouch_and_determinism(tmp_path):
    _synthetic_assets(tmp_path)
    brief = _brief("thumb_brief_screen_panel.json")
    first = render_brief(brief, base_dir=tmp_path)
    second = render_brief(brief, base_dir=tmp_path)
    assert first.image.tobytes() == second.image.tobytes()
    assert first.image.size == (640, 360)
    assert len(first.metrics["text_visible_fraction"]) == 3
    assert 0 < min(first.metrics["text_visible_fraction"]) <= 1
    assert first.metrics["subject_match_gain"] == 1.0
    assert first.metrics["subject_match_cast"] == [0.0, 0.0]
    pixels = np.asarray(first.image)
    assert pixels.std() > 25 and pixels[180:, :300, 2].mean() > pixels[180:, :300, 0].mean()


def test_retouch_heals_a_planted_blemish_and_preserves_elsewhere():
    image = np.full((180, 180, 3), (174, 112, 88), np.uint8)
    image[70:77, 75:82] = (235, 45, 50)
    spec = {"enabled": True, "strength": 1.0}
    zone = np.zeros(image.shape[:2], np.float32)
    zone[15:165, 15:165] = 1
    fixed = _retouch(image, spec, zone)
    original = image.astype(np.float32) / 255
    target = original[55:65, 75:82].mean(axis=(0, 1))
    assert np.linalg.norm(fixed[70:77, 75:82].mean(axis=(0, 1)) - target) < np.linalg.norm(
        original[70:77, 75:82].mean(axis=(0, 1)) - target
    )
    outside = np.ones(image.shape[:2], bool)
    outside[55:95, 60:100] = False
    assert np.abs(fixed[outside] - original[outside]).mean() < 0.01


def test_retouch_matches_hand_frequency_separation_on_synthetic_skin():
    rng = np.random.default_rng(7)
    image = np.full((220, 240, 3), (176, 116, 91), np.float32)
    texture = rng.normal(0, 2.0, image.shape[:2])[..., None]
    image = np.uint8(np.clip(image + texture, 0, 255))
    image[92:99, 104:111] = (236, 42, 48)
    zone = np.zeros(image.shape[:2], np.float32)
    cv2.ellipse(zone, (120, 110), (85, 82), 0, 0, 360, 1, -1)

    automatic = _retouch(image, {"enabled": True, "strength": 1.0}, zone)
    # The hand recipe uses the same thresholds and frequency bands.  This
    # compact reference intentionally omits only its clip-specific zone.
    rgb = image.astype(np.float32) / 255
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    light, red = lab[..., 0], lab[..., 1]
    eroded = cv2.erode(np.uint8(zone > 0.5), np.ones((5, 5), np.uint8)).astype(np.float32)
    red_blur = cv2.GaussianBlur(red, (0, 0), 14)
    light_blur = cv2.GaussianBlur(light, (0, 0), 14)
    spots = (((red - red_blur) > 3.2) | (((light_blur - light) > 7) & ((red - red_blur) > 1.5))) & (eroded > 0.5)
    spots = cv2.morphologyEx(spots.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(spots, 8)
    keep = np.zeros(image.shape[:2], np.uint8)
    for index in range(1, count):
        if 4 <= stats[index, cv2.CC_STAT_AREA] <= 700:
            keep[labels == index] = 1
    mask = cv2.GaussianBlur(cv2.dilate(keep, np.ones((9, 9), np.uint8)).astype(np.float32), (0, 0), 2)[..., None]
    low = cv2.GaussianBlur(rgb, (0, 0), 3)
    high = rgb - low
    clear = 1 - np.clip(cv2.dilate(keep, np.ones((15, 15), np.uint8)), 0, 1).astype(np.float32)
    surround = (
        cv2.GaussianBlur(low * clear[..., None], (0, 0), 9) / np.maximum(cv2.GaussianBlur(clear, (0, 0), 9), 0.05)[..., None]
    )
    reference = np.clip(low * (1 - mask) + surround * mask + high * (1 - 0.6 * mask), 0, 1)
    reference_lab = cv2.cvtColor(reference, cv2.COLOR_RGB2LAB)
    cheek = cv2.GaussianBlur(eroded, (0, 0), 20)
    median = float(np.median(reference_lab[..., 1][eroded > 0.5]))
    reference_lab[..., 1] -= 0.30 * np.clip(reference_lab[..., 1] - median, 0, None) * cheek
    reference = cv2.cvtColor(reference_lab, cv2.COLOR_LAB2RGB)

    assert np.abs(automatic - reference).mean() < 0.006
    assert np.linalg.norm(automatic[92:99, 104:111].mean((0, 1)) - rgb[80:88, 104:111].mean((0, 1))) < 0.12
    untouched = zone < 0.05
    assert np.abs(automatic[untouched] - rgb[untouched]).mean() < 0.002


def test_comparison_tool_and_retouch_diff_run_on_synthetic_images(tmp_path, capsys):
    first = np.full((120, 180, 3), 80, np.uint8)
    second = first.copy()
    second[20:40, 30:50] = 100
    zone = np.zeros(first.shape[:2], np.float32)
    zone[10:60, 20:70] = 1
    difference = retouch_diff(first, second, zone)
    assert difference["mean_abs_rgb"] > 0
    assert difference["changed_fraction"] == pytest.approx(400 / 2500)

    first_path, second_path = tmp_path / "first.png", tmp_path / "second.png"
    Image.fromarray(first).save(first_path)
    Image.fromarray(second).save(second_path)
    assert compare_main([str(first_path), str(second_path)]) == 0
    output = capsys.readouterr().out
    assert "face luma median" in output and "bottom gap" in output


def test_clipped_skin_is_reported_and_strict_fails(tmp_path):
    _synthetic_assets(tmp_path)
    brief = _brief("thumb_brief_screen_panel.json")
    subject = np.asarray(Image.open(tmp_path / "subject.png")).copy()
    subject[15:130, 45:175] = 255
    Image.fromarray(subject).save(tmp_path / "subject.png")
    result = render_brief(brief, base_dir=tmp_path)
    assert result.metrics["skin_clipped_fraction"] > 0.005
    with pytest.raises(BriefError, match="skin_clipped_fraction"):
        render_brief(brief, base_dir=tmp_path, strict=True)


def test_straight_source_edge_fails_inside_canvas_but_passes_on_canvas_edge(tmp_path):
    _synthetic_assets(tmp_path)
    alpha = Image.new("L", (220, 300), 0)
    ImageDraw.Draw(alpha).polygon(((0, 0), (210, 0), (100, 299), (0, 299)), fill=255)
    alpha.save(tmp_path / "subject-alpha.png")
    brief = _brief("thumb_brief_screen_panel.json")
    brief["subject"]["scale"] = 1.2
    brief["subject"]["placement"][1] = 90
    brief["subject"]["placement"][0] = 256
    result = render_brief(brief, base_dir=tmp_path)
    assert result.metrics["subject_straight_vertical_edge_px"] >= 0.12 * brief["canvas"]["height"]
    with pytest.raises(BriefError, match="subject_vertical_edge"):
        render_brief(brief, base_dir=tmp_path, strict=True)

    brief["subject"]["placement"][0] = 127
    result = render_brief(brief, base_dir=tmp_path, strict=True)
    assert result.metrics["subject_straight_vertical_edge_px"] < 0.12 * brief["canvas"]["height"]


def test_horizontal_source_edge_and_seven_pixel_bottom_gap_are_hard_gates(tmp_path):
    _synthetic_assets(tmp_path)
    alpha = Image.new("L", (220, 300), 0)
    ImageDraw.Draw(alpha).rectangle((20, 0, 200, 292), fill=255)
    alpha.save(tmp_path / "subject-alpha.png")
    brief = _brief("thumb_brief_screen_panel.json")
    brief["subject"]["placement"][1] = 151  # source top lands at y=76
    result = render_brief(brief, base_dir=tmp_path)
    assert result.metrics["subject_straight_horizontal_edge_px"] >= brief["canvas"]["width"] * 0.12
    assert result.metrics["subject_bottom_gap"] == 0  # the subject is not close enough to imply bottom contact
    with pytest.raises(BriefError, match="subject_horizontal_edge"):
        render_brief(brief, base_dir=tmp_path, strict=True)

    brief["subject"]["placement"][1] = 135  # bottom lands seven pixels above the 360 px canvas
    result = render_brief(brief, base_dir=tmp_path)
    assert result.metrics["subject_bottom_gap"] == 7
    with pytest.raises(BriefError, match="subject_bottom_gap"):
        render_brief(brief, base_dir=tmp_path, strict=True)


def test_text_block_and_plate_contrast_metrics(tmp_path):
    _synthetic_assets(tmp_path)
    Image.fromarray(np.random.default_rng(4).integers(130, 256, (360, 640, 3), dtype=np.uint8)).save(tmp_path / "plate.png")
    brief = _brief("thumb_brief_screen_panel.json")
    result = render_brief(brief, base_dir=tmp_path)
    assert result.metrics["text_block_area_fraction"] > 0
    assert result.metrics["text_block_width_fraction"] > 0
    assert result.metrics["text_block_height_fraction"] > 0
    assert result.metrics["plate_text_contrast"] >= 2.4


@pytest.mark.parametrize("plate_color", [(0.86, 0.78, 0.18), (0.18, 0.42, 0.86)])
def test_match_plate_lifts_subject_without_moving_skin_hue_or_clipping(tmp_path, plate_color):
    height, width = 180, 240
    subject = np.full((height, width, 3), (0.16, 0.13, 0.19), np.float32)
    background = np.full_like(subject, plate_color)
    alpha = np.ones((height, width), np.float32)
    face = np.zeros((height, width), np.float32)
    cv2 = pytest.importorskip("cv2")
    cv2.ellipse(face, (120, 58), (42, 50), 0, 0, 360, 1, -1)
    subject[face > 0.5] = (0.62, 0.38, 0.29)
    before_lab = cv2.cvtColor(subject, cv2.COLOR_RGB2LAB)
    before_a, before_b = np.median(before_lab[face > 0.5, 1:3], axis=0)

    matched, gain, cast, clipped, chroma_shift, hue_shift = _match_plate_grade(subject, background, alpha, face, 1.0)
    after_lab = cv2.cvtColor(matched, cv2.COLOR_RGB2LAB)
    after_a, after_b = np.median(after_lab[face > 0.5, 1:3], axis=0)
    assert 0.8 <= gain <= 1.25
    assert matched[face < 0.1].mean() > subject[face < 0.1].mean()
    before_hue = np.degrees(np.arctan2(before_b, before_a))
    after_hue = np.degrees(np.arctan2(after_b, after_a))
    assert len(cast) == 2 and all(-2.5 <= value <= 2.5 for value in cast)
    assert abs((after_hue - before_hue + 180) % 360 - 180) <= 3
    assert hue_shift <= 3
    assert np.isfinite(chroma_shift)
    assert clipped <= 0.005

    _synthetic_assets(tmp_path)
    Image.new("RGB", (640, 360), (190, 200, 180)).save(tmp_path / "plate.png")
    brief = _brief("thumb_brief_screen_panel.json")
    brief["subject"]["grade"]["match_plate"] = {"strength": 1.0}
    result = render_brief(brief, base_dir=tmp_path)
    assert 1 < result.metrics["subject_match_gain"] <= 1.25
    assert len(result.metrics["subject_match_cast"]) == 2
    assert "face_chroma_shift" in result.metrics
    assert "face_hue_shift_deg" in result.metrics
    assert result.metrics["skin_clipped_fraction"] <= 0.005


def test_whole_grade_keeps_smooth_skin_change_feathered_and_hue_stable(tmp_path):
    cv2 = pytest.importorskip("cv2")
    _synthetic_assets(tmp_path)
    yy, xx = np.mgrid[:300, :220]
    smooth = (
        np.dstack(
            [
                132 + 0.12 * xx + 0.055 * yy,
                82 + 0.08 * xx + 0.045 * yy,
                66 + 0.06 * xx + 0.035 * yy,
            ]
        )
        .clip(0, 255)
        .astype(np.uint8)
    )
    Image.fromarray(smooth).save(tmp_path / "subject.png")
    brief = _brief("thumb_brief_screen_panel.json")
    brief["subject"]["retouch"]["enabled"] = False
    brief["subject"]["grade"]["match_plate"] = {"strength": 1.0}
    full = np.asarray(render_brief(brief, base_dir=tmp_path).image)

    neutral = copy.deepcopy(brief)
    grade = neutral["subject"]["grade"]
    for key in (
        "local_contrast",
        "face_local_sharpen",
        "eye_mouth_sharpen",
        "global_sharpen",
        "skin_vibrance",
        "body_darken",
        "body_saturation",
        "body_s_curve",
        "s_curve",
    ):
        grade[key] = 0.0
    grade.update(black_point=0.0, black_floor=0.0, contrast=1.0, warmth=[0.0, 0.0], body_cast=[0.0, 0.0, 0.0])
    grade["match_plate"] = {"strength": 0.0}
    neutral["subject"]["rims"].update(opacity=0.0, bounce=0.0)
    neutral["subject"]["edge_cleanup"].update(band_darken=0.0, light_wrap=0.0)
    before = np.asarray(render_brief(neutral, base_dir=tmp_path).image)

    luma_before = cv2.cvtColor(before, cv2.COLOR_RGB2GRAY).astype(np.float32)
    luma_after = cv2.cvtColor(full, cv2.COLOR_RGB2GRAY).astype(np.float32)
    change = luma_after - luma_before
    cx, cy, rx, ry = 490, 105, 62 * 0.96, 68
    distance = np.sqrt(((xx := np.arange(640)[None, :]) - cx) ** 2 / rx**2 + ((yy := np.arange(360)[:, None]) - cy) ** 2 / ry**2)
    face = distance < 0.82
    gy, gx = np.gradient(change)
    change_range = max(float(np.ptp(change[distance < 1.25])), 1.0)
    assert float(np.hypot(gx, gy)[face].max()) < 0.12 * change_range
    inner, outer = (distance >= 0.96) & (distance < 1.0), (distance >= 1.0) & (distance < 1.04)
    max_boundary_step = 7.0
    assert abs(float(np.median(change[inner])) - float(np.median(change[outer]))) < max_boundary_step
    hsv_before = cv2.cvtColor(before, cv2.COLOR_RGB2HSV)
    hsv_after = cv2.cvtColor(full, cv2.COLOR_RGB2HSV)
    hue_delta = np.abs((hsv_after[..., 0].astype(float) - hsv_before[..., 0] + 90) % 180 - 90) * 2
    assert float(np.median(hue_delta[face])) <= 3.0


def test_landmark_retouch_zone_keeps_nose_side_cheeks_and_excludes_features():
    cv2 = pytest.importorskip("cv2")
    image = np.full((200, 200, 3), (174, 112, 88), np.uint8)
    points = np.array(
        [
            (40, 30),
            (100, 20),
            (160, 30),
            (175, 100),
            (150, 170),
            (50, 170),
            (25, 100),
            (55, 72),
            (72, 65),
            (82, 72),
            (118, 72),
            (128, 65),
            (145, 72),
            (55, 53),
            (82, 52),
            (118, 52),
            (145, 53),
            (78, 125),
            (100, 120),
            (122, 125),
            (100, 134),
            (100, 62),
            (100, 78),
            (100, 94),
            (100, 108),
            (95, 108),
            (105, 108),
        ],
        np.float32,
    )
    parts = {
        "oval": list(range(7)),
        "left_eye": [7, 8, 9],
        "right_eye": [10, 11, 12],
        "left_brow": [13, 14],
        "right_brow": [15, 16],
        "lips": [17, 18, 19, 20],
        "nose_ridge": [21, 22, 23, 24],
        "nostrils": [25, 26],
    }
    found = _face_zone_from_landmarks(image, points, parts)
    assert found is not None
    zone, _ = found
    assert zone.any()
    assert zone[98, 82] > 0 and zone[98, 118] > 0
    assert zone[70, 68] == 0 and zone[52, 68] == 0 and zone[125, 100] == 0

    old_keep_out = np.zeros(zone.shape, np.uint8)
    nose_hull = cv2.convexHull(points[[21, 22, 23, 24, 25, 26]].astype(np.int32))
    cv2.fillConvexPoly(old_keep_out, nose_hull, 1)
    old_keep_out = cv2.dilate(old_keep_out, np.ones((8, 8), np.uint8))
    old_zone = zone * (1 - old_keep_out)
    assert np.count_nonzero(zone) > np.count_nonzero(old_zone)


def test_nasa_portrait_face_zone_is_nonempty_when_landmarker_is_available():
    root = os.environ.get("RUSHES_THUMB_ASSETS")
    asset = Path(root) / "portrait-1.png" if root else None
    if asset is None or not asset.exists():
        pytest.skip("NASA public test asset is unavailable")
    found = _face_zone(np.asarray(Image.open(asset).convert("RGB")))
    if found is None:
        pytest.skip("MediaPipe face landmarker is unavailable")
    zone, _ = found
    assert zone.any()


def test_harden_edge_recentres_a_soft_ramp_and_keeps_solid_pixels():
    from rushes.thumbs.compositor import harden_edge

    ramp = np.tile(np.linspace(0.0, 1.0, 41, dtype=np.float32), (4, 1))  # a 40 px soft model edge
    hard = harden_edge(ramp, 2.0)
    translucent = ((hard > 0.02) & (hard < 0.98)).sum(1)
    assert translucent.max() <= 3  # about edge_px wide, not 40
    assert hard[0, 0] == 0.0 and hard[0, -1] == 1.0
    assert abs(float(hard[0, 20]) - 0.5) < 0.01  # centred on the 0.5 contour
    assert np.array_equal(harden_edge(ramp, 0.0), ramp)


def test_soft_matte_over_a_bright_source_leaves_no_halo_with_a_crisp_edge(tmp_path):
    cv2 = pytest.importorskip("cv2")
    _synthetic_assets(tmp_path)
    # the source background behind the subject was a bright wall, and the model matte is soft: its ramp carries the wall
    subject = np.asarray(Image.open(tmp_path / "subject.png").convert("RGB")).copy()
    alpha = np.asarray(Image.open(tmp_path / "subject-alpha.png"), np.float32) / 255
    soft = cv2.GaussianBlur(alpha, (0, 0), 6)
    wall = (soft < 0.97) & (soft > 0.0)
    subject[wall] = (subject[wall] * soft[wall, None] + 245 * (1 - soft[wall, None])).astype(np.uint8)
    Image.fromarray(subject).save(tmp_path / "subject.png")
    Image.fromarray(np.uint8(soft * 255)).save(tmp_path / "subject-alpha.png")
    brief = _brief("thumb_brief_screen_panel.json")
    brief["subject"]["edge_cleanup"]["light_wrap"] = 0.0
    soft_halo = render_brief(brief, base_dir=tmp_path).metrics["edge_halo"]
    brief["subject"]["edge_cleanup"]["edge_px"] = 1.5
    crisp_halo = render_brief(brief, base_dir=tmp_path).metrics["edge_halo"]
    assert soft_halo > 4.0
    assert crisp_halo < soft_halo * 0.5


def test_head_bleed_ignores_shoulders_below_the_frame_and_flags_a_cut_head():
    from rushes.thumbs.compositor import _head_bleeds

    alpha = np.zeros((300, 200), np.float32)
    alpha[20:300, 40:160] = 1.0  # head and body; the body runs off the canvas bottom
    assert not _head_bleeds(alpha, (100, 100), (640, 360), chin_y=100 + 140)
    assert _head_bleeds(alpha, (100, -40), (640, 360), chin_y=-40 + 140)  # the crown above the canvas
    assert _head_bleeds(alpha, (520, 100), (640, 360), chin_y=100 + 140)  # the head off the right edge
    assert not _head_bleeds(np.zeros((10, 10), np.float32), (0, 0), (640, 360), chin_y=5)
    # a shoulder rising above the chin line at the right edge is framing; the head itself stays inside
    wide = np.zeros((300, 300), np.float32)
    wide[20:300, 100:200] = 1.0  # head
    wide[200:300, 0:300] = 1.0  # shoulders, up above the chin line
    assert _head_bleeds(wide, (400, 0), (640, 360), chin_y=240)
    assert not _head_bleeds(wide, (400, 0), (640, 360), chin_y=240, head_x=(400 + 90, 400 + 210))


def test_rim_on_the_head_is_neutral_not_purple(tmp_path):
    pytest.importorskip("cv2")
    _synthetic_assets(tmp_path)
    brief = _brief("thumb_brief_screen_panel.json")
    brief["subject"]["rims"].update(hot=[0.78, 0.3, 1.0], cool=[0.78, 0.3, 1.0], opacity=[0.9, 0.9], bounce=0.0)
    lit = np.asarray(render_brief(brief, base_dir=tmp_path).image, np.float32)
    dark = copy.deepcopy(brief)
    dark["subject"]["rims"].update(opacity=[0.0, 0.0])
    plain = np.asarray(render_brief(dark, base_dir=tmp_path).image, np.float32)
    added = lit - plain
    spec = brief["subject"]
    chin = (
        spec["placement"][1]
        + (spec["grade"]["face"]["cy"] + spec["grade"]["face"]["ry"] - spec["head_anchor"][1]) * spec["scale"]
    )
    head_rows = added[: max(0, int(chin) - 10)]
    lifted = head_rows.sum(2) > 6
    assert lifted.any()
    tint = head_rows[lifted]
    assert float(np.median(tint[:, 2] - tint[:, 1])) < 3.0  # no blue/purple cast added on the head


def _dark_ui(path: Path) -> np.ndarray:
    image = Image.new("RGB", (1600, 1000), (22, 24, 30))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1600, 70), fill=(36, 40, 52))
    for y in range(140, 940, 90):
        draw.rounded_rectangle((80, y, 1100, y + 50), radius=10, fill=(40, 46, 60))
        draw.rectangle((110, y + 18, 520, y + 32), fill=(200, 204, 214))
        draw.rounded_rectangle((1180, y, 1520, y + 50), radius=10, fill=(56, 132, 230))
    image.save(path)
    return np.asarray(image, np.float32) / 255


def test_screen_panel_keeps_a_dark_interface_dark_and_its_own_colours(tmp_path):
    from rushes.thumbs.compositor import _panel

    source = _dark_ui(tmp_path / "ui.png")
    spec = {"file": "ui.png", "crop": [0, 0, 1600, 1000], "tilt": 0, "perspective": 0, "x": 0, "y": 0, "width": 1600}
    spec["glow"] = [0.2, 0.6, 1.0]
    rgba = _panel(spec, tmp_path)
    inner = rgba[40:-40, 40:-40, :3]
    src = source[40:-40, 40:-40]
    luma = lambda rgb: rgb @ np.float32([0.299, 0.587, 0.114])  # noqa: E731
    # the background stays as dark as the source (it was lifted to a pale grey before #131)
    assert float(np.median(luma(inner))) == pytest.approx(float(np.median(luma(src))), abs=0.03)
    # contrast is kept, not flattened toward mid-grey
    assert float(np.percentile(luma(inner), 99) - np.percentile(luma(inner), 1)) >= 0.95 * float(
        np.percentile(luma(src), 99) - np.percentile(luma(src), 1)
    )
    # no colour cast: the neutral background keeps its hue balance (no purple tint)
    background = inner[luma(src) < 0.13]
    assert float(np.abs(background.mean(0) - src[luma(src) < 0.13].mean(0)).max()) < 0.03


def test_lifting_a_dark_face_keeps_its_highlights_and_shadows():
    """A lift moves the midtone. It must not stretch the face: highlights stay off white, shadows off black."""
    from rushes.thumbs.compositor import _match_plate_grade

    h, w = 240, 240
    ramp = np.linspace(0.18, 0.62, w, dtype=np.float32)
    rgb = np.repeat(np.repeat(ramp[None, :, None], h, 0), 3, 2) * np.float32([1.0, 0.82, 0.72])
    alpha = np.ones((h, w), np.float32)
    face = np.zeros((h, w), np.float32)
    face[20:150] = 1
    plate = np.full((h, w, 3), 0.45, np.float32)
    out, *_ = _match_plate_grade(rgb, plate, alpha, face, 0.6)

    def light(img):
        return cv2.cvtColor(np.float32(img), cv2.COLOR_RGB2LAB)[60:110, :, 0]

    before, after = np.percentile(light(rgb), [5, 50, 95]), np.percentile(light(out), [5, 50, 95])
    assert after[1] > before[1]
    assert after[2] - after[0] < 1.15 * (before[2] - before[0])


@pytest.mark.parametrize("left", [True, False])
def test_type_shade_is_smooth_full_height_and_preserves_hue(left):
    from rushes.thumbs.compositor import _plate_for_type

    mask = np.zeros((360, 640), np.float32)
    mask[90:210, 20:315] = 1
    layers = [(Image.new("RGBA", (640, 360)), mask if left else mask[:, ::-1], {})]
    lines = [{"style": "hot"}]
    plate = np.random.default_rng(42).uniform(0.42, 1, (360, 640, 3)).astype(np.float32)
    shaded, contrast = _plate_for_type(plate, layers, lines)
    assert contrast >= 2.5
    gain = shaded / plate
    assert np.max(np.abs(np.diff(gain, axis=1))) < 0.005
    assert np.max(np.abs(gain - gain[:1, :, :1])) < 1e-6
    assert gain[0, 0 if left else -1, 0] < 0.5
    assert gain[0, -1 if left else 0, 0] == 1
    dark = plate * 0.05
    np.testing.assert_array_equal(_plate_for_type(dark.copy(), layers, lines)[0], dark)
