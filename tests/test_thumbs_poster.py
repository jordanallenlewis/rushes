"""The poster thumbnail style: one real frame, one to three big words on it, in a bold, outline or thin look."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes.artifacts import read_artifact
from rushes.thumbs.poster import BUNDLED, detail_crop, render_poster, resolve_font, trim_words

from .test_thumbs import _stage_ctx, ffmpeg_only


def _frame(size=(1920, 1080)) -> np.ndarray:  # noqa: ANN001
    h, w = size[1], size[0]
    yy, xx = np.mgrid[0:h, 0:w]
    f = np.zeros((h, w, 3), np.uint8)
    f[..., 2] = (60 + 80 * yy / h).astype(np.uint8)
    f[..., 1] = (30 + 40 * xx / w).astype(np.uint8)
    rng = np.random.default_rng(0)
    for _ in range(300):  # a burst of bright sparks right of centre
        x, y = int(1400 + rng.normal(0, 60)), int(300 + rng.normal(0, 40))
        f[max(0, y - 3) : y + 3, max(0, x - 3) : x + 3] = (255, 220, 120)
    return f


@pytest.mark.parametrize("look", ["bold", "outline", "thin"])
def test_each_look_passes_its_gates_on_a_plain_frame(look):
    r = render_poster(_frame(), (1280, 720), ["OUTSIDE", "THE", "STATION"], {2}, look=look, ocr=False)
    assert r.image.size == (1280, 720)
    assert all(r.gates.values()), r.gates
    assert r.brief["schema"] == "rushes.thumb-poster/1" and r.metrics["look"] == look


def test_the_looks_differ_in_grade_and_type():
    frame = _frame()
    bold = render_poster(frame, (1280, 720), ["DEEP", "SPACE"], set(), look="bold", ocr=False)
    thin = render_poster(frame, (1280, 720), ["DEEP", "SPACE"], set(), look="thin", ocr=False)
    assert np.asarray(thin.image, np.float32).mean() < np.asarray(bold.image, np.float32).mean()  # the thin look is dark
    assert bold.metrics["font"] == "Anton-Regular.ttf" and thin.metrics["font"] == "Inter-400.woff2"
    assert bold.metrics["font_size"] > thin.metrics["font_size"]


def test_bold_words_go_on_two_lines_when_that_makes_them_bigger():
    r = render_poster(_frame(), (1280, 720), ["OUTSIDE", "THE", "STATION"], set(), look="bold", ocr=False)
    assert r.metrics["lines"] == 2


def test_a_long_headline_keeps_its_accent_words():
    words, accent = trim_words(["HOW", "TO", "WELD", "THE", "ORION", "HULL"], {4, 5}, 3)
    assert words == ["THE", "ORION", "HULL"] and accent == {1, 2}
    assert trim_words(["A", "B"], set(), 3) == (["A", "B"], set())


def test_the_words_keep_clear_of_a_face():
    face = [[800.0, 700.0, 300.0, 300.0]]  # low in the frame: the words go to the top
    r = render_poster(_frame(), (1280, 720), ["HELLO", "ORBIT"], set(), faces=face, ocr=False)
    assert r.metrics["position"] == "top" and r.gates["clear_of_faces"]


def test_detail_crops_in_on_the_busiest_part():
    x0, y0, w, h = detail_crop(_frame(), (1280, 720), [])
    assert h == round(1080 * 0.6) and abs(w / h - 16 / 9) < 0.01
    assert x0 <= 1400 <= x0 + w and y0 <= 300 <= y0 + h  # the sparks are in the crop


def test_a_number_badge_sits_in_the_corner_away_from_the_words():
    r = render_poster(_frame(), (1280, 720), ["NODES"], set(), number="3", position="top", accent="#33AAFF", ocr=False)
    px = np.asarray(r.image)[720 - 60, 60 + 50]  # inside the bottom-left badge
    assert px[2] > 200 and px[2] > px[0] + 60  # its fill is the accent blue (lifted towards white for contrast)
    assert r.brief["number"] == "3"


def test_resolve_font_takes_bundled_names_files_and_falls_back_with_a_notice(tmp_path):
    assert resolve_font("") == (BUNDLED["anton"], None)
    assert resolve_font("", look="thin") == (BUNDLED["inter-regular"], None)
    assert resolve_font("Inter") == (BUNDLED["inter"], None)
    font, note = resolve_font("missing.ttf", tmp_path)
    assert font == BUNDLED["anton"] and "not found" in note
    font, note = resolve_font("No Such Family Anywhere")
    assert font == BUNDLED["anton"] and "not installed" in note


@ffmpeg_only
def test_poster_stage_writes_poster_cards(ctx_factory, tmp_path):
    from rushes.pipeline import load_stages, run_stage

    flat = {  # as a profile file's [thumbnails.poster] table loads: flattened keys
        "thumbnails.style": "poster",
        "thumbnails.poster.look": "outline",
        "thumbnails.poster.text": "METAL *FIRE*",
        "thumbnails.poster.number": "2",
    }
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **flat)
    assert run_stage(ctx, load_stages()["thumbnails"])
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert len(cards) == 3
    for card in cards:
        assert card["layout"] == "poster" and card["text"] == "METAL FIRE"
        assert {"clear_of_faces", "text_contrast", "legible_at_168"} <= card["gates"].keys()
        assert Image.open(card["file"]).size == (1280, 720)
        brief = json.loads(Path(card["brief"]).read_text())
        assert brief["schema"] == "rushes.thumb-poster/1" and brief["look"] == "outline" and brief["number"] == "2"
