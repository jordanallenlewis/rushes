"""The band and poster styles: words that would cover a face move, or go (rushes.stages.thumbnails._band_thumbnails)."""

import numpy as np
import pytest

from rushes.artifacts import read_artifact
from rushes.pipeline import load_stages, run_stage
from rushes.thumbs import cutout, pick

from .test_thumbs import _stage_ctx, ffmpeg_only


def _cards(ctx_factory, tmp_path, monkeypatch, box, **values):
    """The stage's cards for a take whose every picture shows a face at ``box`` (relative x, y, w, h)."""
    from rushes.stages import thumbnails

    monkeypatch.setattr(cutout, "detect_faces", lambda _image: [box])
    monkeypatch.setattr(thumbnails, "detect_faces", lambda _image: [box])
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **values)
    assert run_stage(ctx, load_stages()["thumbnails"])
    return read_artifact(ctx.o("thumbnails.json"), "thumbnails")


@ffmpeg_only
@pytest.mark.parametrize("room", [True, False])
@pytest.mark.parametrize("style", ["band", "poster"])
def test_words_over_the_face_move_or_go(ctx_factory, tmp_path, monkeypatch, style, room):
    text = {"band": "thumbnails.band.series_text", "poster": "thumbnails.poster.text"}[style]
    values = {"thumbnails.style": style, text: "TINY *GARDEN*", f"thumbnails.{style}.position": "bottom"}
    box = [0.6, 0.02, 0.3, 0.96] if room else [0.12, 0.02, 0.76, 0.96]
    cards = _cards(ctx_factory, tmp_path, monkeypatch, box, **values)
    assert cards and all(card["pass"] for card in cards)
    for card in cards:
        if room:
            assert card["compositor"]["position"] == "left" and card["text"] == "TINY GARDEN"
            assert card["gates"]["clear_of_faces"] and any("beside the face" in n for n in card["notices"])
        else:
            assert card["text"] == "" and card["compositor"]["position"] == "none"
            assert card["needs_a_look"] and any("no words" in r for r in card["needs_a_look_reasons"])


def test_a_squint_ranks_below_open_eyes_but_a_real_smile_pays_less():
    eyes = {"mar": 0.03, "jaw_open": 0.02, "smile": 0.0}
    assert pick.squint_penalty(None) == pick.squint_penalty({**eyes, "squint": 0.4}) == 0.0
    narrow, narrower = pick.squint_penalty({**eyes, "squint": 0.6}), pick.squint_penalty({**eyes, "squint": 0.85})
    assert 0 < narrow < narrower
    assert pick.squint_penalty({**eyes, "smile": 0.9, "squint": 0.85}) < narrower
    assert np.isfinite(narrower)


def test_a_detail_crop_does_not_zoom_into_a_frame_the_canvas_already_cuts():
    from rushes.thumbs.poster import detail_crop

    wide = np.zeros((1080, 1920, 3), np.uint8)
    assert detail_crop(wide, (1280, 720), [])[3] == 648, "same shape: 60 % of the height"
    assert detail_crop(wide, (1080, 1920), [])[3] == 1080, "an upright cover keeps the whole height"
