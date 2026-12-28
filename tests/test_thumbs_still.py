"""A presenter-supplied still as the preferred thumbnail subject (thumbnails.subject_still, rushes#282)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes.engines.matte import MATTE
from rushes.engines.matte import fake_engine as fake_matte
from rushes.thumbs import still

from .test_thumbs import _stage_ctx, ffmpeg_only

GOOD_SIZE, SQUINT_SIZE = (1600, 1000), (1600, 1100)  # the fake face measure tells the two stills apart by their size


def _photo(path: Path, size: tuple[int, int]) -> Path:
    """Textured grey noise (a sharp, skin-free image) at ``size``."""
    rng = np.random.default_rng(7)
    grey = rng.integers(60, 200, (size[1], size[0]), dtype=np.uint8)
    Image.fromarray(np.stack([grey] * 3, -1)).save(path)
    return path


def _measure(t, rgb):  # noqa: ANN001, ANN202
    """Eyes open on the take's frames and the good still; the squint still has its eyes nearly shut."""
    height, width = rgb.shape[:2]
    squint = height == round(960 * SQUINT_SIZE[1] / SQUINT_SIZE[0])
    return {
        "ear": 0.1 if squint else 0.3,
        "mar": 0.02,
        "gaze": 0.05,
        "eye_symmetry": 0.95,
        "smile": 0.6,
        "smile_method": "blendshape",
        "cheek": 0.1,
        "jaw_open": 0.0,
        "brow_raise": 0.0,
        "brow_down": 0.0,
        "brow_distance": 0.5,
        "brow_height": 0.3,
        "pucker": 0.0,
        "blink": 0.0,
        "box": [width * 0.31, height * 0.33, width * 0.69, height * 0.83],
    }


def test_validate_names_why_a_still_is_unusable(tmp_path):
    assert still.validate(_photo(tmp_path / "ok.png", GOOD_SIZE)) == (True, None)
    small = _photo(tmp_path / "small.png", (400, 300))
    assert "too small" in still.validate(small)[1]
    text = tmp_path / "notes.png"
    text.write_text("not an image")
    assert "cannot be read" in still.validate(text)[1]
    pdf = tmp_path / "photo.pdf"
    pdf.write_bytes(b"%PDF")
    assert "not an image file type" in still.validate(pdf)[1]


def test_resolve_reads_relative_paths_beside_the_profile_then_the_take(tmp_path):
    beside, take = tmp_path / "profile", tmp_path / "take"
    beside.mkdir()
    take.mkdir()
    _photo(beside / "a.png", GOOD_SIZE)
    _photo(take / "b.png", GOOD_SIZE)
    found = dict(still.resolve(["a.png", "b.png", "gone.png"], [beside, take]))
    assert found["a.png"] == (beside / "a.png").resolve()
    assert found["b.png"] == (take / "b.png").resolve()
    assert found["gone.png"] is None
    assert still.as_list("x.png") == ["x.png"] and still.as_list(None) == []


def test_score_applies_the_frame_gates(tmp_path):
    baseline = {"open_level": 0.3, "sharp_level": 100.0}
    good = still.score(_photo(tmp_path / "g.png", GOOD_SIZE), _measure, baseline)
    assert good["pass"] and good["reason"] is None and good["eye_open"] == pytest.approx(1.0)
    assert good["face_box_px"][2] > 0 and good["whole_head"]
    bad = still.score(_photo(tmp_path / "b.png", SQUINT_SIZE), _measure, baseline)
    assert not bad["pass"] and "eyes narrowed" in bad["reason"]
    assert "no face found" in still.score(tmp_path / "g.png", lambda t, rgb: None, baseline)["reason"]
    assert "landmark engine" in still.score(tmp_path / "g.png", None, baseline)["reason"]


def _run(ctx_factory, tmp_path, monkeypatch, stills):  # noqa: ANN001, ANN202
    from rushes.pipeline import load_stages, run_stage
    from rushes.stages import thumbnails as thumbnail_stage

    monkeypatch.setattr(thumbnail_stage, "default_measure", lambda: _measure)
    monkeypatch.setattr("rushes.thumbs.pick.default_measure", lambda: _measure)
    engine = fake_matte("disc", id="matte/fake-still")
    MATTE.register(engine)
    try:
        ctx = _stage_ctx(
            ctx_factory,
            tmp_path,
            face=True,
            **{"matte.engine": "matte/fake-still", "thumbnails.subject_still": [str(path) for path in stills]},
        )
        assert run_stage(ctx, load_stages()["thumbnails"])
    finally:
        MATTE._engines.pop(engine.manifest.id, None)  # noqa: SLF001
    return json.loads(ctx.o("thumbnails.json").read_text())  # the raw file: read_artifact hands back only the items


@ffmpeg_only
def test_a_passing_still_leads_and_a_failing_one_leaves_the_take_frames(ctx_factory, tmp_path, monkeypatch):
    photos = tmp_path / "photos"
    photos.mkdir()
    good, squint = _photo(photos / "good.png", GOOD_SIZE), _photo(photos / "squint.png", SQUINT_SIZE)

    cards = _run(ctx_factory, tmp_path / "with-good", monkeypatch, [good])
    first = cards["items"][0]
    assert first["subject_source"]["kind"] == "still" and first["subject_source"]["path"] == str(good)
    assert first["source_t"] is None and first["layout"] == "subject"
    assert first["gates"]["face_present"] and first["gates"]["eyes_open"]
    # the still card is scored at feed size and ranked with the take-frame cards (rushes.thumb-score/1, #289)
    assert first["score"]["scheme"] == "rushes.thumb-score/1" and 0.0 <= first["score"]["total"] <= 1.0
    assert sorted(item["score"]["rank"] for item in cards["items"]) == list(range(1, len(cards["items"]) + 1))
    assert set(first["score"]["gates"]) <= set(first["gates"])  # its scorer gates count with the card's gates
    # the test take has one distinct frame, so the third slot repeats a candidate; the take frame still fills slot two
    assert cards["items"][1]["subject_source"]["kind"] == "frame" and cards["items"][1]["source_t"] is not None
    record = cards["subject_stills"][0]
    assert record["accepted"] and record["path"] == str(good) and len(record["sha256"]) == 64

    cards = _run(ctx_factory, tmp_path / "with-squint", monkeypatch, [squint])
    assert all(item["subject_source"]["kind"] == "frame" for item in cards["items"])
    assert all(item["source_t"] is not None for item in cards["items"])
    record = cards["subject_stills"][0]
    assert not record["accepted"] and "eyes narrowed" in record["reason"]
    passed_over = cards["items"][0]["subject_source"]["stills_passed_over"]
    assert passed_over[0]["path"] == str(squint) and "eyes narrowed" in passed_over[0]["reason"]

    cards = _run(ctx_factory, tmp_path / "with-missing", monkeypatch, [photos / "gone.png"])
    assert not cards["subject_stills"][0]["accepted"] and "not found" in cards["subject_stills"][0]["reason"]
    assert all(item["subject_source"]["kind"] == "frame" for item in cards["items"])
