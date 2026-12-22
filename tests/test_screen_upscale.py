"""A small, capped upscale on high-DPI screen sources (#485): small panels read better than a sparse view."""

from __future__ import annotations

import pytest

from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.stages import moves as moves_stage

from .test_screen_reframe import card_canvas


def _plan(tmp_path, monkeypatch, src: tuple[int, int], head: float, overrides=()):  # noqa: ANN001, ANN202
    source = tmp_path / "screen.mkv"
    source.touch()
    frame = card_canvas()  # small text on cards: wants more zoom than screen.max_zoom gives
    monkeypatch.setattr(moves_stage, "_screen_frames", lambda _p, ts, *_a, **_k: [frame.copy() for _ in ts])
    monkeypatch.setattr(moves_stage, "ocr_boxes", lambda _frame: ([], "heuristic"))
    monkeypatch.setattr(moves_stage, "median_chrome_bounds", lambda _f, _b: {"content": [0, 0, 960, 540], "detected": True})

    def greedy(_frame, _content, _zoom, max_zoom, **_kw):  # noqa: ANN001, ANN202 - text too small at any zoom
        w = round(960 / max_zoom)
        return {"region": [80, 40, w, round(w * 9 / 16)], "centre": [(80 + w / 2) / 960, (40 + w * 9 / 32) / 540],
                "zoom": max_zoom, "score": 5.0, "line_px": None, "ocr_words": 0, "text_height_share": 0.005,
                "text_height_method": "edge", "readability_limited": True, "warning": None}  # fmt: skip

    monkeypatch.setattr(moves_stage, "select_readable_region", greedy)
    profile = load("screen-tutorial", overrides=["camoverlay.enabled=false", *overrides])
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=profile)
    edl = {"pieces": [{"src0": 0.0, "src1": 2.0, "out0": 0.0, "out1": 2.0, "f0": 0, "f1": 60, "rush": "main"}]}
    doc, moves, _screen = moves_stage.screen_plan(
        ctx,
        {"main": str(source), "cam": "present", "offsets": {"main": 0.0}},
        edl,
        {"rushes": {"main": {"faces": [], "face_engine": None}}},
        [],
        head,
        src,
        30.0,
    )
    return doc, max(max(m["scale0"], m["scale1"]) for m in moves)


def test_a_4k_source_may_upscale_a_little_past_max_zoom(tmp_path, monkeypatch):
    doc, peak = _plan(tmp_path, monkeypatch, (3840, 2160), 2.0)
    assert doc["zoom_cap"] == pytest.approx(2.6)  # headroom 2 x screen.max_upscale 1.3, over screen.max_zoom 2.5
    assert 2.5 < peak <= 2.6 + 1e-6 and peak / 2.0 <= 1.3 + 1e-6


def test_the_upscale_cap_is_a_profile_key(tmp_path, monkeypatch):
    doc, peak = _plan(tmp_path, monkeypatch, (3840, 2160), 2.0, ["screen.max_upscale=1.0"])
    assert doc["zoom_cap"] == pytest.approx(2.5) and peak <= 2.5 + 1e-6  # 1.0: no upscale past max_zoom's cap


def test_a_1080p_source_gets_no_extra_upscale(tmp_path, monkeypatch):
    doc, peak = _plan(tmp_path, monkeypatch, (1920, 1080), 1.0, ["screen.max_upscale=2.0"])
    assert doc["zoom_cap"] == pytest.approx(1.25) and peak <= 1.25 + 1e-6  # not high-DPI: the resolution clamp alone
