"""Staged-scene composites: placement, light match, edge cleanup, type, the before/after layout and the checks.

Scenes are fixed synthetic images (a fake generator), the person a drawn cut-out with a bright backlit fringe."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw

from rushes.thumbs.score import study
from rushes.thumbs.staged import (
    LIMITS,
    Person,
    checks,
    clean_edges,
    compose_before_after,
    compose_scene,
    free_side,
    key_light,
)

SIZE = (640, 360)


def _scene(colour=(255, 120, 0), hero_side="right", lit_from="left") -> Image.Image:
    """A flat colour field, lit from one side, with a big blue disc (the hero) on one side."""
    width, height = 1280, 720
    ramp = np.linspace(1.0, 0.75, width) if lit_from == "left" else np.linspace(0.75, 1.0, width)
    field = np.clip(np.asarray(colour, np.float32)[None, None, :] * ramp[None, :, None], 0, 255)
    image = Image.fromarray(np.repeat(field, height, axis=0).astype(np.uint8))
    cx = 960 if hero_side == "right" else 320
    ImageDraw.Draw(image).ellipse((cx - 260, 160, cx + 260, 680), fill=(30, 90, 200))
    return image


def _person(fringe: bool = True) -> Person:
    """A head-and-shoulders cut-out: skin-tone head, grey shirt, a soft matte whose ramp holds a bright old background."""
    height, width = 900, 800
    alpha_image = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(alpha_image)
    draw.ellipse((260, 100, 540, 440), fill=255)  # head
    draw.rectangle((360, 400, 440, 520), fill=255)  # neck
    draw.ellipse((80, 480, 720, 1300), fill=255)  # shoulders, running off the bottom
    alpha = np.asarray(alpha_image, np.float32) / 255
    soft = np.asarray(alpha_image.resize((80, 90)).resize((width, height), Image.Resampling.BILINEAR), np.float32) / 255
    alpha = np.maximum(alpha * 0.0, soft)
    rgb = np.zeros((height, width, 3), np.float32)
    rgb[:] = (120, 125, 135)  # shirt
    yy, xx = np.mgrid[0:height, 0:width]
    head = ((xx - 400) / 140) ** 2 + ((yy - 270) / 170) ** 2 <= 1
    rgb[head] = (205, 150, 120)
    if fringe:  # the backlit window the matte kept in its ramp
        ramp = (alpha > 0.02) & (alpha < 0.9)
        rgb[ramp] = (250, 250, 250)
    return Person(rgb.astype(np.uint8), alpha, (290.0, 130.0, 220.0, 300.0))


def test_the_person_is_placed_on_the_free_side_with_the_face_a_third_high():
    staged = compose_scene(_scene(hero_side="right"), _person(), "", "left", SIZE)
    x, y, w, h = staged.metrics["face_box"]
    assert staged.side == "left" and x + w / 2 < SIZE[0] * 0.4
    assert h / SIZE[1] == pytest.approx(0.36, abs=0.01)
    assert (staged.masks["subject"][-1] > 0.5).any()  # the bust runs off the bottom edge: a deliberate crop


def test_the_person_moves_off_the_hero():
    staged = compose_scene(_scene(hero_side="left"), _person(), "", "left", SIZE)
    assert staged.side == "right" and "hero is on the left" in staged.notes[0]
    assert free_side(np.asarray(_scene(hero_side="right"), np.float32) / 255, "left") == ("left", None)


def test_light_direction_and_colour_come_from_the_scene():
    direction, key = key_light(np.asarray(_scene(lit_from="left"), np.float32) / 255)
    assert direction < -0.15 and key[0] == pytest.approx(1.0)
    direction, _ = key_light(np.asarray(_scene(lit_from="right"), np.float32) / 255)
    assert direction > 0.15


def test_edge_cleanup_removes_the_backlit_fringe():
    person = _person()
    rgb, alpha = clean_edges(person.rgb.astype(np.float32) / 255, person.alpha, person.face)
    band = (person.alpha > 0.3) & (person.alpha < 0.9)
    assert rgb[band].mean() < 0.85 * (person.rgb[band].mean() / 255)
    assert ((alpha > 0.02) & (alpha < 0.98)).sum() < ((person.alpha > 0.02) & (person.alpha < 0.98)).sum()


def test_a_staged_scene_with_words_passes_every_check():
    staged = compose_scene(_scene(), _person(), "found out", "left", SIZE)
    gates = checks(staged)
    assert all(gates.values()), (gates, staged.metrics)
    assert staged.metrics["edge_halo"] <= LIMITS["max_edge_halo"]
    text = staged.masks["text"]
    assert np.nonzero(text.any(axis=1))[0].mean() < SIZE[1] * 0.3  # the words sit near the top


def test_the_face_is_not_burnt_out_on_a_bright_scene():
    staged = compose_scene(_scene(colour=(255, 255, 240)), _person(fringe=False), "", "left", SIZE)
    assert staged.metrics["face_clipped_fraction"] <= LIMITS["max_face_clipped"]
    assert checks(staged)["face_not_burnt_out"]


def test_the_checks_fail_what_they_must():
    staged = compose_scene(_scene(), _person(), "found out", "left", SIZE)
    for key, value, gate in (
        ("text_px_at_320", 6.0, "text_readable_at_320"),
        ("face_covered", 0.3, "face_not_covered"),
        ("face_clipped_fraction", 0.05, "face_not_burnt_out"),
        ("edge_halo", 9.0, "no_cutout_halo"),
        ("words", 4, "words_within_limit"),
    ):
        broken = type(staged)(
            staged.image, staged.layout, staged.words, staged.side, staged.masks, {**staged.metrics, key: value}
        )
        assert not checks(broken)[gate]


def test_type_shades_the_picture_when_neither_colour_reads(monkeypatch):
    orange = compose_scene(_scene(), None, "it is fine", "none", SIZE)
    assert not orange.metrics["pill"] and orange.metrics["text_contrast_320"] >= 4.5  # navy reads on orange: no box
    readings = iter([2.0, 2.5, 9.0])  # white, navy, then white on the shaded picture
    monkeypatch.setattr("rushes.thumbs.staged.text_contrast", lambda tile, mask: next(readings))
    staged = compose_scene(_scene(), None, "it is fine", "none", SIZE)
    assert not staged.metrics["pill"] and staged.metrics["text_contrast_320"] == 9.0
    box = staged.metrics["text_box"]
    assert np.asarray(staged.image)[box[1] - 2, (box[0] + box[2]) // 2].max() < 100  # a darker picture behind the type


def test_before_after_is_two_panels_and_a_seam():
    before, after = Image.new("RGB", (800, 800), (240, 240, 255)), Image.new("RGB", (800, 800), (255, 90, 0))
    staged = compose_before_after(before, after, "2023", SIZE)
    image = np.asarray(staged.image)
    assert staged.layout == "before_after" and "subject" not in staged.masks
    assert image[-5, 10].tolist() == [240, 240, 255] and image[-5, -10].tolist() == [255, 90, 0]
    assert image[-5, SIZE[0] // 2].tolist() == [255, 255, 255]
    assert all(checks(staged).values())


def test_no_words_is_allowed_and_readable():
    staged = compose_scene(_scene(), _person(), "", "left", SIZE)
    assert staged.metrics["words"] == 0 and checks(staged)["text_readable_at_320"]


def test_study_score_prefers_colour_scene_few_words_near_top():
    never = lambda rgb, text: 0  # noqa: E731 - OCR stand-in: no stray lettering
    bright = compose_scene(_scene(), None, "found out", "none", SIZE)
    good = study(bright.image, layout="scene", words=bright.words, text=bright.masks["text"], stray_text=never)
    black = Image.new("RGB", SIZE, (8, 8, 8))
    bad = study(black, layout="subject", words="one two three four five", stray_text=lambda rgb, text: 2)
    assert good["parts"]["colour"] == 1.0 and good["parts"]["words"] == 1.0 and good["parts"]["no_logo"] == 1.0
    assert bad["parts"]["colour"] == 0.0 and bad["parts"]["words"] == 0.0 and bad["parts"]["no_logo"] == 0.0
    assert good["total"] > bad["total"] + 0.5
    without_ocr = study(bright.image, layout="scene", words="", stray_text=lambda rgb, text: None)
    assert without_ocr["parts"]["no_logo"] is None and without_ocr["parts"]["words"] == 1.0
