"""thumbnails: concepts follow the take's sources, copy is never empty, OCR never passes silently, images land in out/."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from rushes.artifacts import read_artifact, write_artifact
from rushes.engines.matte import MATTE
from rushes.engines.matte import fake_engine as fake_matte
from rushes.thumbs import score as score_mod
from rushes.thumbs.score import scorecard

from .test_thumbs import _spec, _stage_ctx, _text_image, ffmpeg_only

CAMERA = {"face-headline", "face-number", "face-keyword", "face-close"}
SCREEN = {"screen-grid", "screen-callout", "reaction-stat"}


def _run(ctx, matte_id: str | None = None) -> bool:  # noqa: ANN001
    from rushes.pipeline import load_stages, run_stage

    if matte_id is None:
        return run_stage(ctx, load_stages()["thumbnails"])
    eng = fake_matte("disc", id=matte_id)
    MATTE.register(eng)
    try:
        return run_stage(ctx, load_stages()["thumbnails"])
    finally:
        MATTE._engines.pop(eng.manifest.id, None)  # noqa: SLF001


def _model_failed(ctx) -> None:  # noqa: ANN001
    """package's record when a model tier is configured but produced no usable set (the home-build failure)."""
    write_artifact(ctx.w("thumb_text.json"), "thumb_text", [])
    write_artifact(
        ctx.w("copy.json"),
        "copy",
        {"thumb_scores": [], "thumb_source": {"tier": "none", "why": "model tier down", "llm_configured": True}},
    )


# ------------------------------------------------------------------------------------------------- sources
def test_take_sources_camera_only_screen_beside_camera_and_screen_only():
    from rushes.stages.thumbnails import take_sources

    face = {"rushes": {"main": {"faces": [{"t": 1.0, "box": [0.4, 0.2, 0.2, 0.4]}]}}}
    no_face = {"rushes": {"main": {"faces": []}}}
    cam_only = take_sources({"main": "a.mp4", "cam": None}, face)
    assert cam_only["screen"] is False and "camera" in cam_only["reason"]
    beside = take_sources({"main": "screen.mp4", "cam": "cam.mp4"}, face)
    assert beside["screen"] is True
    screen_only = take_sources({"main": "screen.mp4", "cam": None}, no_face)
    assert screen_only["screen"] is True


@ffmpeg_only
def test_camera_only_take_gets_only_distinct_face_plus_text_concepts_with_copy(ctx_factory, tmp_path):
    """One camera rush, no screen: no screen concept, distinct face layouts, real copy, every image in out/."""
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.text": "auto", "matte.engine": "matte/fake-cam-only"})
    _model_failed(ctx)
    assert _run(ctx, "matte/fake-cam-only")
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert len(cards) == 3
    concepts = [c["concept"] for c in cards]
    assert set(concepts) <= CAMERA and not set(concepts) & SCREEN
    assert len(set(concepts)) == 3  # several distinct layouts
    assert len({tuple(c["layout_signature"]["face"]) for c in cards}) == 3
    for c in cards:
        assert c["layout"] == "subject" and c["cutout"]
        assert c["context"] is None and c["context_t"] is None  # no screen context on a camera-only take
        assert c["backdrop"]["kind"] in ("camera-room", "brand")
        assert c["sources"]["screen"] is False
        assert not {"screen_context", "screen_grade", "callout_clear"} & set(c["gates"])
        assert c["gates"]["concept_matches_sources"] and c["gates"]["concept_layout"]
        # copy is required: the model tier failed, so it comes from the transcript, never empty
        assert c["text"].strip() and c["text_source"] in ("transcript", "rules")
        assert c["gates"]["text_from_llm_tier"] and c["gates"]["text_2_to_4_words"]
        assert c["ocr_engine"] not in ("none", "none (no text)")
    assert len({c["text"].lower() for c in cards}) == 3
    number = next(c for c in cards if c["concept"] in ("face-number", "face-keyword"))
    assert number["concept"] == "face-number" and number["text"].startswith("3 ") and number["gates"]["stat_grounded"]
    # every candidate's rendered image (and its feed/phone sizes) is written to out/, and the index points there
    for k, c in enumerate(cards, 1):
        assert Path(c["file"]) == ctx.o(f"thumbnail_{k}.jpg") and Image.open(c["file"]).size == (1280, 720)
        assert Path(c["feed"]) == ctx.o(f"thumbnail_{k}_320.jpg") and Image.open(c["feed"]).size[0] == 320
        assert Path(c["phone"]) == ctx.o(f"thumbnail_{k}_168.jpg") and Image.open(c["phone"]).size[0] == 168


@ffmpeg_only
def test_the_model_line_with_the_spoken_number_is_kept_for_the_number_slot(ctx_factory, tmp_path):
    """An earlier slot must not take the only model line that starts with the spoken quantity (that left the number
    slot without copy on a real camera-only run)."""
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.text": "auto", "matte.engine": "matte/fake-num"})
    lines = ["3 hidden costs", "Watch this detail", "Hidden change", "Quiet failure"]
    write_artifact(ctx.w("thumb_text.json"), "thumb_text", lines)
    write_artifact(
        ctx.w("copy.json"),
        "copy",
        {
            "thumb_scores": [{"text": t, "source": "local"} for t in lines],
            "thumb_source": {"tier": "local", "why": "synthetic model tier", "llm_configured": True},
        },
    )
    assert _run(ctx, "matte/fake-num")
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    number = next(c for c in cards if c["concept"] == "face-number")
    assert number["text"] == "3 hidden costs" and number["gates"]["stat_grounded"]
    assert all(c["text_source"] == "local" for c in cards) and len({c["text"] for c in cards}) == 3


@ffmpeg_only
def test_screen_concepts_only_when_a_screen_rush_exists(ctx_factory, tmp_path):
    """A main rush with no face track is a screen recording: the screen concepts stay."""
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.text": "auto"})
    assert _run(ctx)
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert {c["concept"] for c in cards} == SCREEN
    assert all(c["sources"]["screen"] and c["gates"]["concept_matches_sources"] for c in cards)
    assert all(c["text"].strip() for c in cards)


@ffmpeg_only
def test_a_slot_without_any_copy_fails_the_stage_loudly(ctx_factory, tmp_path, monkeypatch):
    import rushes.stages.thumbnails as thumbs_stage

    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.text": "auto"})
    _model_failed(ctx)
    write_artifact(ctx.w("words.json"), "words", [])
    # a title that shares a word with every deterministic angle line leaves nothing complementary to say
    monkeypatch.setattr(thumbs_stage, "_title", lambda ctx: "Look: the key detail changed the real start")
    assert not _run(ctx)
    from rushes.pipeline import load_state

    err = load_state(ctx)["stages"]["thumbnails"]["error"]
    assert "no thumbnail copy" in err and not ctx.o("thumbnails.json").exists()


def test_a_failed_rerun_never_leaves_a_stale_index_pointing_at_deleted_images(ctx_factory, tmp_path):
    from rushes.pipeline import load_stages

    ctx = ctx_factory(**{"thumbnails.count": 3, "thumbnails.width": 1280, "thumbnails.height": 720})
    ctx.o("thumbnails.json").parent.mkdir(parents=True, exist_ok=True)
    write_artifact(ctx.o("thumbnails.json"), "thumbnails", [{"file": str(ctx.o("thumbnail_1.jpg"))}])
    Image.new("RGB", (8, 8)).save(ctx.o("thumbnail_1.jpg"))
    with pytest.raises(Exception):  # noqa: B017, PT011  # no edl/ingest: the stage cannot run
        load_stages()["thumbnails"].fn(ctx)
    assert not ctx.o("thumbnail_1.jpg").exists()
    assert not ctx.o("thumbnails.json").exists()


# ------------------------------------------------------------------------------------------------- OCR
def test_empty_text_fails_readability_instead_of_passing_vacuously(tmp_path):
    im, _ = _text_image("x", 40, (40, 40))
    im.save(tmp_path / "blank.png")
    card = scorecard(tmp_path / "blank.png", [], _spec(""))
    assert card["ocr_320"] == 0 and card["ocr_168"] == 0
    assert "text_missing" in card["fails"] and card["pass"] is False
    assert card["ocr_engine"] == "none (no text)"


def test_no_ocr_engine_fails_with_the_install_hint(tmp_path, monkeypatch):
    monkeypatch.setattr(score_mod, "_ocr_engine", lambda: None)
    text = "Readable Words Here"
    big, words = _text_image(text, 110, (60, 80))
    big.save(tmp_path / "big.png")
    card = scorecard(tmp_path / "big.png", words, _spec(text))
    assert card["ocr_320"] == 0 and "ocr_unavailable" in card["fails"] and card["pass"] is False
    assert card["ocr_engine"] == "unavailable" and "ocr extra" in card["ocr_fix"]


def test_ocr_engine_falls_back_to_tesseract_without_rapidocr(monkeypatch):
    import builtins

    real = builtins.__import__

    def no_rapid(name, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        if name.startswith("rapidocr"):
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_rapid)
    monkeypatch.setattr(score_mod, "_tesseract_ok", lambda: True)
    score_mod._ocr_engine.cache_clear()  # noqa: SLF001
    try:
        eng = score_mod._ocr_engine()  # noqa: SLF001
        assert eng is not None and eng.name == "tesseract"
    finally:
        score_mod._ocr_engine.cache_clear()  # noqa: SLF001
