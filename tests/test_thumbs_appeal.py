"""Appeal score and distinct concepts (#304, first slice): the expression term, the distinct-concept gate, and each
candidate's scores in work/decisions.json."""

from __future__ import annotations

import json

import numpy as np
import pytest

from rushes.thumbs.score import Layout, expression_value, score

from .test_thumbs import _stage_ctx, ffmpeg_only


def _frame(smile, eyes=1.0, mouth_open=False):
    return {"eye_open": eyes, "expression": {"smile": smile, "mouth_open": mouth_open}}


def test_expression_value_rewards_a_smile_with_open_eyes():
    assert expression_value(None) is None
    assert expression_value({"expression": {}}) is None  # not measured
    grin, neutral, mid_word = (expression_value(f) for f in (_frame(0.8), _frame(0.0), _frame(0.8, mouth_open=True)))
    assert grin > neutral and grin > mid_word
    assert expression_value(_frame(0.8, eyes=0.5)) < grin


def test_the_expression_term_moves_the_total_only_when_measured():
    image = np.full((720, 1280, 3), 128, np.uint8)
    layout = Layout(headline="12 SAMPLES", text_px_at_320=14.0)
    base = score(image, layout, {"ocr": "off"})
    assert base["metrics"]["expression"] is None
    smiling = score(image, layout, {"ocr": "off"}, expression=expression_value(_frame(0.9)))
    neutral = score(image, layout, {"ocr": "off"}, expression=expression_value(_frame(0.0)))
    assert smiling["metrics"]["expression"] == pytest.approx(0.94)
    assert smiling["total"] > neutral["total"]
    assert set(smiling["gates"]) == set(base["gates"])  # a term in the score, not a new gate


def test_concepts_must_differ_in_two_fields():
    from rushes.stages.thumbnails import concept_differences

    a = {"frame": 1.0, "plate": "procedural", "headline": "12 SAMPLES", "side": "right"}
    assert concept_differences(a, dict(a)) == 0
    assert concept_differences(a, {**a, "frame": 2.0}) == 1
    assert concept_differences(a, {**a, "frame": 2.0, "headline": "SAMPLES 12"}) == 1  # same words, reordered
    assert concept_differences(a, {**a, "frame": 2.0, "side": "left"}) == 2


def _cards_for(ctx):
    from rushes.pipeline import load_stages, run_stage

    assert run_stage(ctx, load_stages()["thumbnails"])
    return json.loads(ctx.o("thumbnails.json").read_text())["items"]


@ffmpeg_only
def test_stage_gates_distinct_concepts_and_records_scores(ctx_factory, tmp_path, monkeypatch):
    from rushes.stages import thumbnails

    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": "face"})
    cards = _cards_for(ctx)
    keys = [card["concept_key"] for card in cards]
    assert all(set(key) == {"frame", "plate", "headline", "side"} for key in keys)
    for index, card in enumerate(cards):
        expected = all(thumbnails.concept_differences(keys[index], other) >= 2 for other in keys[:index])
        assert card["gates"]["distinct_concept"] is expected
        if not expected:
            assert card["needs_a_look"] and any("too close to candidate" in r for r in card["needs_a_look_reasons"])
    assert not ctx.w("decisions.json").exists()  # the run's shared log is not this stage's footprint (ADR 0020)
    decisions = json.loads(ctx.w("thumbs/decisions.json").read_text())["decisions"]
    record = next(item for item in decisions if item["id"] == "thumbnails:scores")
    assert [item["file"] for item in record["candidates"]] == [f"thumbnail_{i}.jpg" for i in range(1, len(cards) + 1)]
    assert all("expression" in item["metrics"] for item in record["candidates"])
    winners = [item for item in record["candidates"] if item["judged_best"]]
    assert len(winners) == int(any(card["pass"] for card in cards))
    assert all(item["pass"] for item in winners)


@ffmpeg_only
def test_a_repeated_concept_fails_the_distinct_gate(ctx_factory, tmp_path, monkeypatch):
    from rushes.stages import thumbnails

    # every candidate gets the same headline, plate and side: only the frame can differ, which is one field
    monkeypatch.setattr(thumbnails, "fallback_headlines", lambda cues, title: [(["SAME", "WORDS"], set())])
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": "face"})
    cards = _cards_for(ctx)
    assert cards[0]["gates"]["distinct_concept"] is True
    assert all(card["gates"]["distinct_concept"] is False and card["pass"] is False for card in cards[1:])
