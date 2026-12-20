from __future__ import annotations

import os
from pathlib import Path

import cv2  # type: ignore[import-not-found]
import numpy as np
import pytest
from jsonschema import Draft202012Validator
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from rushes.thumbs import assemble as assembler
from rushes.thumbs.assemble import AssembleInputs, assemble, choose_panel_crop, detect_landmarks, plain_brief
from rushes.thumbs.compositor import BRIEF_SCHEMA, FONT, render_brief
from rushes.thumbs.matte_head import head_crop_box


def _synthetic_inputs(tmp_path: Path, *, landmarks: np.ndarray | None = None) -> AssembleInputs:
    width, height = 1600, 1000
    frame = np.full((height, width, 3), (38, 48, 68), np.uint8)
    draw_rgb = ImageDraw.Draw(image := Image.fromarray(frame))
    draw_alpha = ImageDraw.Draw(matte := Image.fromarray(np.zeros((height, width), np.uint8)))
    draw_rgb.ellipse((570, 90, 1030, 550), fill=(170, 108, 82))
    draw_rgb.rounded_rectangle((390, 430, 1210, 1000), radius=190, fill=(35, 52, 80))
    draw_alpha.ellipse((560, 80, 1040, 560), fill=255)
    draw_alpha.rounded_rectangle((380, 420, 1220, 1000), radius=200, fill=255)
    frame = np.asarray(image)
    alpha = np.asarray(matte, np.float32) / 255
    plate = tmp_path / "plate.png"
    Image.new("RGB", (1600, 900), (25, 45, 70)).save(plate)
    return AssembleInputs(
        frame_rgb=frame,
        alpha=alpha,
        landmarks=landmarks,
        plates={"first": {"path": plate, "kind": "image"}},
        panels={},
        canvas=(1280, 720),
        workdir=tmp_path / "assembled",
    )


def test_fallback_assembly_is_valid_deterministic_and_plain(tmp_path):
    inputs = _synthetic_inputs(tmp_path)
    creative = {
        "schema": "rushes.thumb-creative/1",
        "lines": [
            {"text": "BUILD IT", "emphasis": False, "color": "white"},
            {"text": "NOW", "emphasis": True, "color": "hot"},
        ],
        "subject_side": "left",
        "plate": "first",
        "panel": None,
        "mood": "cool",
    }
    first = assemble(creative, inputs)
    second = assemble(creative, inputs)
    assert first.brief == second.brief
    assert first.notes == second.notes
    assert first.notes and "28%" in first.notes[0]
    assert not list(Draft202012Validator(BRIEF_SCHEMA).iter_errors(first.brief))
    rendered = render_brief(first.brief, base_dir=inputs.workdir, strict=True)
    assert not rendered.metrics["text_clipped"]
    assert rendered.metrics["subject_straight_vertical_edge_px"] < inputs.canvas[1] * 0.12
    sizes = [line["start_size"] for line in first.brief["headline"]["lines"]]
    assert sizes[1] >= sizes[0]
    assert first.brief["subject"]["grade"]["match_plate"] == {"strength": 0.6}
    plain = plain_brief("A PLAIN TITLE", inputs)
    assert plain.brief["subject"]["rims"]["side"] == 1
    assert "panel" not in plain.brief


def test_wide_head_window_contains_crown_shoulders_and_assembled_edges(tmp_path):
    source_size = (3840, 2160)
    face = [1710.0, 590.0, 420.0, 540.0]
    x, y, width, height = head_crop_box(source_size, face)
    eye_y = face[1] + 0.38 * face[3]
    assert y <= eye_y - 0.70 * face[3]
    assert x <= 1030 and x + width >= 2810
    assert y + height >= face[1] + 1.8 * face[3]

    inputs = _synthetic_inputs(tmp_path)
    result = assemble(_creative("left"), inputs)
    rendered = render_brief(result.brief, base_dir=inputs.workdir, strict=True)
    assert rendered.metrics["subject_straight_vertical_edge_px"] < inputs.canvas[1] * 0.12
    assert rendered.metrics["subject_straight_horizontal_edge_px"] < inputs.canvas[0] * 0.12
    assert rendered.metrics["subject_bottom_gap"] == 0
    assert not rendered.metrics["text_clipped"]


def test_skin_profile_controls_compositor_retouch(tmp_path):
    inputs = _synthetic_inputs(tmp_path)
    off = assemble(_creative("left"), inputs)
    assert off.brief["subject"]["retouch"] == {"enabled": False, "strength": 0.0}
    enabled = AssembleInputs(**{**inputs.__dict__, "skin_enabled": True, "skin_strength": 0.21})
    on = assemble(_creative("left"), enabled)
    assert on.brief["subject"]["retouch"] == {"enabled": True, "strength": pytest.approx(0.21)}


def _panel_fixture(path: Path, text: str) -> None:
    image = Image.new("RGB", (1800, 1200), (18, 24, 36))
    draw = ImageDraw.Draw(image)
    draw.text((100, 80), text, fill="white", font_size=52)
    for y in range(220, 1100, 55):
        draw.rounded_rectangle((90, y, 1690, y + 24), radius=8, fill=(30 + y // 8, 150, 210))
    image.save(path)


def test_panel_privacy_is_fail_closed_and_crop_is_sharp(tmp_path, monkeypatch):
    panel = tmp_path / "panel.png"
    _panel_fixture(panel, "account@example.com")
    monkeypatch.setattr(assembler, "_ocr_rows", lambda _image: [("account@example.com", 0.99, 0.02)])
    choice = choose_panel_crop(panel)
    assert choice.crop is None and "private" in choice.reason

    _panel_fixture(panel, "PUBLIC DASHBOARD")
    monkeypatch.setattr(assembler, "_ocr_rows", lambda _image: [("PUBLIC DASHBOARD", 0.99, 0.02)])
    choice = choose_panel_crop(panel)
    assert choice.crop is not None
    assert choice.crop[2] - choice.crop[0] >= 1200
    assert (choice.crop[2] - choice.crop[0]) / (choice.crop[3] - choice.crop[1]) == pytest.approx(1.6, rel=0.002)

    Image.open(panel).filter(ImageFilter.GaussianBlur(30)).save(panel)
    assert choose_panel_crop(panel).crop is None


def test_panel_is_omitted_when_ocr_is_unavailable(tmp_path, monkeypatch):
    panel = tmp_path / "panel.png"
    _panel_fixture(panel, "PUBLIC")
    monkeypatch.setattr(assembler, "_ocr_rows", lambda _image: None)
    assert choose_panel_crop(panel).reason == "ocr unavailable: not using the panel"


@pytest.mark.parametrize("text", ["2026-12-11 14:32", "$1,234.50 18/24", "counter 123 456"])
def test_panel_privacy_allows_dates_times_money_and_counters(tmp_path, monkeypatch, text):
    panel = tmp_path / "panel.png"
    _panel_fixture(panel, text)
    monkeypatch.setattr(assembler, "_ocr_rows", lambda _image: [(text, 0.99, 0.02)])
    assert choose_panel_crop(panel).crop is not None


@pytest.mark.parametrize("text", ["account@example.com", "sk-" + "secret-token-" + "12345678", "(212) 555-1212"])
def test_panel_privacy_rejects_real_private_shapes(tmp_path, monkeypatch, text):
    panel = tmp_path / "panel.png"
    _panel_fixture(panel, text)
    monkeypatch.setattr(assembler, "_ocr_rows", lambda _image: [(text, 0.99, 0.02)])
    choice = choose_panel_crop(panel)
    assert choice.crop is None
    assert "private" in choice.reason


def _creative(side: str) -> dict:
    return {
        "schema": "rushes.thumb-creative/2",
        "plate_topic": None,
        "lines": [
            {"text": "BUILD", "emphasis": True, "color": "hot"},
            {"text": "MOON BASE", "emphasis": False, "color": "white"},
        ],
        "claim": "build moon base",
        "subject_side": side,
        "plate": "first",
        "panel": None,
        "mood": "cool",
    }


@pytest.mark.parametrize(("cut_side", "requested_side"), [("left", "left"), ("right", "right"), ("left", "right")])
def test_source_frame_cut_edge_never_appears_inside_canvas(tmp_path, monkeypatch, cut_side, requested_side):
    monkeypatch.setattr(assembler, "_likely_text_bearing", lambda _frame, _alpha: False)
    inputs = _synthetic_inputs(tmp_path)
    alpha = inputs.alpha.copy()
    if cut_side == "left":
        alpha[420:, :600] = np.maximum(alpha[420:, :600], 1)
    else:
        alpha[420:, 1000:] = np.maximum(alpha[420:, 1000:], 1)
    inputs = AssembleInputs(**{**inputs.__dict__, "alpha": alpha})
    result = assemble(_creative(requested_side), inputs)
    subject = result.brief["subject"]
    scale_x = subject["scale"] * subject["squeeze"]
    left = subject["placement"][0] - subject["head_anchor"][0] * scale_x
    right = left + subject["crop"][2] * scale_x
    assert not (1 < (left if cut_side == "left" and not subject["flip"] else right) < inputs.canvas[0] - 1)
    rendered = render_brief(result.brief, base_dir=inputs.workdir, strict=False)
    assert rendered.metrics["subject_straight_vertical_edge_px"] < inputs.canvas[1] * 0.12
    if cut_side != requested_side:
        assert subject["flip"]
        assert any("flipped subject horizontally" in note for note in result.notes)


def test_headroom_uses_matte_hair_top_and_reduces_to_minimum_scale(tmp_path):
    inputs = _synthetic_inputs(tmp_path)
    alpha = inputs.alpha.copy()
    alpha[:80] = 0
    alpha[20:100, 700:900] = 1
    landmarks = np.full((478, 2), (800, 430), np.float32)
    landmarks[10] = (800, 350)
    landmarks[152] = (800, 650)
    landmarks[[33, 133]] = (730, 400)
    landmarks[[362, 263]] = (870, 400)
    inputs = AssembleInputs(**{**inputs.__dict__, "alpha": alpha, "landmarks": landmarks})
    result = assemble(_creative("left"), inputs)
    subject = result.brief["subject"]
    rendered_head = (landmarks[152, 1] - landmarks[10, 1]) * subject["scale"]
    assert rendered_head / inputs.canvas[1] == pytest.approx(0.34)
    hair_y = subject["placement"][1] + (20 - subject["head_anchor"][1]) * subject["scale"]
    assert hair_y >= inputs.canvas[1] * 0.03 - 1


def test_source_cropped_hair_is_noted(tmp_path):
    inputs = _synthetic_inputs(tmp_path)
    alpha = inputs.alpha.copy()
    alpha[:90, 700:900] = 1
    result = assemble(_creative("left"), AssembleInputs(**{**inputs.__dict__, "alpha": alpha}))
    assert "source crops the hair" in result.notes
    subject = result.brief["subject"]
    placed_top = subject["placement"][1] - subject["head_anchor"][1] * subject["scale"]
    assert placed_top == pytest.approx(0, abs=0.01)
    render = render_brief(result.brief, base_dir=inputs.workdir, strict=True)
    assert render.metrics["subject_straight_horizontal_edge_px"] < inputs.canvas[0] * 0.12
    assert render.metrics["subject_bottom_gap"] == 0


def test_close_face_and_wide_cutout_stay_within_scale_caps(tmp_path):
    inputs = _synthetic_inputs(tmp_path)
    alpha = inputs.alpha.copy()
    alpha[360:, :] = 1
    landmarks = np.full((478, 2), (800, 500), np.float32)
    landmarks[10] = (800, 120)
    landmarks[152] = (800, 820)
    landmarks[[33, 133]] = (700, 390)
    landmarks[[362, 263]] = (900, 390)
    inputs = AssembleInputs(**{**inputs.__dict__, "alpha": alpha, "landmarks": landmarks})
    result = assemble(_creative("left"), inputs)
    subject = result.brief["subject"]
    head_scale = inputs.canvas[1] * 0.415 / 700
    assert subject["scale"] <= min(head_scale * 1.25, inputs.canvas[1] * 0.60 / 700, 1.0)
    assert 0.34 <= 700 * subject["scale"] / inputs.canvas[1] <= 0.60
    assert "source edge visible: needs a look" in result.notes
    rendered = render_brief(result.brief, base_dir=inputs.workdir, strict=False)
    assert not rendered.metrics["text_clipped"]


def test_content_inset_removes_elliptical_black_corners_and_legend_but_keeps_full_frame():
    image = Image.new("RGB", (1000, 700), "black")
    draw = ImageDraw.Draw(image)
    draw.ellipse((60, 20, 940, 610), fill=(90, 150, 190))
    draw.rectangle((220, 625, 780, 685), fill=(14, 14, 14))
    inset = assembler._content_inset(image)
    assert inset is not None
    cropped = np.asarray(
        image.convert("L").crop(
            tuple(round(value * dimension) for value, dimension in zip(inset, (1000, 700, 1000, 700), strict=True))
        )
    )
    patch_h, patch_w = max(1, round(cropped.shape[0] * 0.06)), max(1, round(cropped.shape[1] * 0.06))
    assert (
        min(
            cropped[:patch_h, :patch_w].mean(),
            cropped[:patch_h, -patch_w:].mean(),
            cropped[-patch_h:, :patch_w].mean(),
            cropped[-patch_h:, -patch_w:].mean(),
        )
        > 25
    )
    assert inset[3] < 0.9
    assert assembler._content_inset(Image.new("RGB", (1000, 700), (80, 120, 160))) is None


def test_plate_usable_rejects_persistent_dark_corner_wedges(tmp_path):
    clean = tmp_path / "clean.png"
    Image.new("RGB", (1000, 700), (80, 120, 160)).save(clean)
    assert assembler.plate_usable(clean) == (True, "usable")

    wedged = Image.new("RGB", (1000, 700), (80, 120, 160))
    draw = ImageDraw.Draw(wedged)
    draw.polygon(((0, 0), (700, 0), (0, 504)), fill="black")
    wedge_path = tmp_path / "wedge.png"
    wedged.save(wedge_path)
    assert assembler.plate_usable(wedge_path) == (False, "dark corners")
    assert assembler.plate_usable(wedge_path, footage=False) == (True, "usable")

    inputs = _synthetic_inputs(tmp_path)
    inputs.plates["first"]["path"] = wedge_path
    inputs.plates["first"]["kind"] = "footage"
    assert "plate rejected: dark corners" in assemble(_creative("left"), inputs).notes

    inputs.plates["first"]["kind"] = "provider"
    assert "plate rejected: dark corners" not in assemble(_creative("left"), inputs).notes


def test_headline_stack_stays_above_safe_bottom(tmp_path):
    inputs = _synthetic_inputs(tmp_path)
    creative = _creative("right")
    creative["lines"] = [
        {"text": "MISSION WORKS", "emphasis": False, "color": "white"},
        {"text": "AT", "emphasis": True, "color": "hot"},
        {"text": "MOON BASE", "emphasis": False, "color": "cyan"},
    ]
    result = assemble(creative, inputs)
    for line in result.brief["headline"]["lines"]:
        bbox = ImageFont.truetype(FONT, line["start_size"]).getbbox(line["text"])
        rendered_bottom = line["y"] + bbox[3] + line["stroke"] + line["depth"]
        assert rendered_bottom <= inputs.canvas[1] * 0.94 + 1
    assert not render_brief(result.brief, base_dir=inputs.workdir, strict=False).metrics["text_clipped"]


def test_selected_panel_renders_as_large_hero_without_overlapping_face(tmp_path, monkeypatch):
    inputs = _synthetic_inputs(tmp_path)
    panel = tmp_path / "panel.png"
    _panel_fixture(panel, "PUBLIC DASHBOARD")
    monkeypatch.setattr(assembler, "choose_panel_crop", lambda _path: assembler.PanelChoice((0, 0, 1600, 1000), "safe"))
    inputs = AssembleInputs(**{**inputs.__dict__, "panels": {"panel-1": panel}})
    creative = _creative("right")
    creative["panel"] = "panel-1"
    result = assemble(creative, inputs)
    assert "panel" in result.brief
    panel_spec = result.brief["panel"]
    assert inputs.canvas[0] * 0.50 <= panel_spec["width"] <= inputs.canvas[0] * 0.55
    panel_left, panel_right = panel_spec["x"], panel_spec["x"] + panel_spec["width"] + 240
    subject = result.brief["subject"]
    face = subject["grade"]["face"]
    face_left = subject["placement"][0] - face["rx"] * subject["scale"] * subject["squeeze"]
    face_right = subject["placement"][0] + face["rx"] * subject["scale"] * subject["squeeze"]
    assert panel_right < face_left or panel_left > face_right
    render_brief(result.brief, base_dir=inputs.workdir, strict=False)


@pytest.fixture(scope="module")
def public_assets() -> tuple[Path, np.ndarray, np.ndarray, np.ndarray]:
    value = os.environ.get("RUSHES_THUMB_ASSETS")
    if not value:
        pytest.skip("set RUSHES_THUMB_ASSETS to the public thumbnail asset directory")
    base = Path(value)
    frame = np.asarray(Image.open(base / "portrait-1.png").convert("RGB"))
    alpha = np.asarray(Image.open(base / "portrait-1-alpha.png").convert("L"), np.float32) / 255
    landmarks = detect_landmarks(frame)
    if landmarks is None:
        pytest.skip("MediaPipe face landmarker and model are required for public-asset geometry checks")
    return base, frame, alpha, landmarks


@pytest.mark.parametrize("side", ["left", "right"])
def test_public_asset_assembly_geometry_and_render(tmp_path, public_assets, side):
    base, frame, alpha, landmarks = public_assets
    inputs = AssembleInputs(
        frame_rgb=frame,
        alpha=alpha,
        landmarks=landmarks,
        plates={"plate": {"path": base / "bg_a.png", "kind": "image"}},
        panels={},
        workdir=tmp_path,
    )
    creative = {
        "schema": "rushes.thumb-creative/1",
        "lines": [
            {"text": "ORBIT SHIFTED", "emphasis": False, "color": "white"},
            {"text": "FAST", "emphasis": True, "color": "hot"},
        ],
        "subject_side": side,
        "plate": "plate",
        "panel": None,
        "mood": "warm",
    }
    result = assemble(creative, inputs)
    duplicate = assemble(creative, inputs)
    assert result.brief == duplicate.brief
    assert result.notes == []
    assert not list(Draft202012Validator(BRIEF_SCHEMA).iter_errors(result.brief))
    render = render_brief(result.brief, base_dir=tmp_path, strict=True)
    assert render.metrics["skin_clipped_fraction"] <= 0.005
    assert not render.metrics["text_clipped"]

    subject = result.brief["subject"]
    source_head_height = float(landmarks[152, 1] - landmarks[10, 1])
    rendered_head_height = source_head_height * subject["scale"]
    assert 0.38 <= rendered_head_height / inputs.canvas[1] <= 0.45
    forehead_y = subject["placement"][1] - rendered_head_height / 2
    chin_y = forehead_y + rendered_head_height
    assert forehead_y >= 0 and chin_y <= inputs.canvas[1]

    face_center_x = subject["placement"][0]
    face_radius = result.brief["subject"]["grade"]["face"]["rx"] * subject["scale"] * subject["squeeze"]
    for line in result.brief["headline"]["lines"]:
        assert line["x"] + line["max_width"] < face_center_x - face_radius or line["x"] > face_center_x + face_radius

    sizes = [line["start_size"] for line in result.brief["headline"]["lines"]]
    assert sizes[1] >= sizes[0]
    emphasis = result.brief["headline"]["lines"][1]
    assert ImageFont.truetype(FONT, emphasis["start_size"]).getlength(emphasis["text"]) >= inputs.canvas[0] * 0.36

    assert subject["rims"]["side"] == (-1 if side == "left" else 1)
    bottom_row = np.where(np.asarray(Image.open(tmp_path / "subject-alpha.png")) > 12)[0].max() + 1
    placed_bottom = subject["placement"][1] + (bottom_row - subject["head_anchor"][1]) * subject["scale"]
    assert placed_bottom >= inputs.canvas[1] * 0.99


def test_public_nasa_face_tone_matches_v9a_without_clipping(tmp_path, public_assets):
    base, frame, alpha, landmarks = public_assets
    result = assemble(
        _creative("left"),
        AssembleInputs(
            frame_rgb=frame,
            alpha=alpha,
            landmarks=landmarks,
            plates={"first": {"path": base / "bg_a.png", "kind": "image"}},
            panels={},
            workdir=tmp_path,
        ),
    )
    rendered = render_brief(result.brief, base_dir=tmp_path, strict=True)
    automatic = np.asarray(rendered.image)

    def face_metrics(image: np.ndarray, points: np.ndarray) -> tuple[float, float, float, float]:
        mask = np.zeros(image.shape[:2], np.uint8)
        cv2.fillConvexPoly(mask, cv2.convexHull(points.astype(np.int32)), 1)
        values = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)[mask > 0]
        lab = cv2.cvtColor(image, cv2.COLOR_RGB2LAB).astype(np.float32)
        chroma = np.linalg.norm(lab[..., 1:3] - 128, axis=2)[mask > 0]
        return (
            float(np.percentile(values, 10)),
            float(np.median(values)),
            float(np.percentile(values, 90)),
            float(np.median(chroma)),
        )

    subject = result.brief["subject"]
    center = np.array(
        (
            (landmarks[:, 0].min() + landmarks[:, 0].max()) / 2,
            (landmarks[10, 1] + landmarks[152, 1]) / 2,
        )
    )
    automatic_points = np.empty_like(landmarks)
    automatic_points[:, 0] = subject["placement"][0] + (landmarks[:, 0] - center[0]) * subject["scale"] * subject["squeeze"]
    automatic_points[:, 1] = subject["placement"][1] + (landmarks[:, 1] - center[1]) * subject["scale"]
    auto_p10, auto_median, auto_p90, auto_chroma = face_metrics(automatic, automatic_points)
    # Measured once from the reference image's own MediaPipe landmark hull.
    reference_p10, reference_median, reference_p90, reference_chroma = 46.0, 137.0, 208.0, 28.178
    assert auto_p10 == pytest.approx(reference_p10, abs=4.0)
    assert auto_median == pytest.approx(reference_median, rel=0.08)
    assert reference_p90 - 18 <= auto_p90 <= reference_p90
    assert auto_chroma == pytest.approx(reference_chroma, rel=0.15)
    assert rendered.metrics["skin_clipped_fraction"] <= 0.005


def test_panel_crop_zooms_to_fewer_larger_elements():
    from rushes.thumbs.assemble import _ranked_panel_crops

    # a 4K screen with the same dense widgets everywhere: the best crop is a tighter region (bigger in the panel)
    image = Image.new("RGB", (3840, 2160), (20, 22, 28))
    draw = ImageDraw.Draw(image)
    for y in range(40, 2120, 60):
        for x in range(40, 3800, 240):
            draw.rounded_rectangle((x, y, x + 200, y + 36), radius=8, fill=(60 + (x // 40) % 140, 150, 220))
    best = _ranked_panel_crops(image)[0]
    widest = round(2160 * 16 / 10)
    assert best[2] - best[0] < 0.6 * widest
    assert best[2] - best[0] >= 1200

    # a screen whose structure sits in one corner and is empty elsewhere: the crop follows the content
    image = Image.new("RGB", (3840, 2160), (20, 22, 28))
    draw = ImageDraw.Draw(image)
    for y in range(1300, 2100, 50):
        draw.rectangle((2400, y, 3760, y + 20), fill=(220, 220, 230))
    x0, y0, x1, y1 = _ranked_panel_crops(image)[0]
    assert x1 > 2400 and y1 > 1300


@pytest.mark.parametrize("support", ["WARMED", "COLDER", "TEMPERATURE"])
def test_support_fits_the_same_column_and_centres_visible_ink(support):
    headline, bottom = assembler._headline([{"text": "2 DEGREES", "emphasis": True}, {"text": support}], "left", (1280, 720))
    main, other = headline["lines"]
    assert main["start_size"] * 0.6 <= other["start_size"] <= main["start_size"]
    font = ImageFont.truetype(FONT, other["start_size"])
    assert other["start_size"] == main["start_size"] or font.getlength(support) >= other["max_width"] * 0.98
    top = main["y"] + ImageFont.truetype(FONT, main["start_size"]).getbbox(main["text"])[1] - main["stroke"]
    assert (top + bottom) / 2 == pytest.approx(720 * 0.485)
    assert bottom - top > 720 * 0.38
