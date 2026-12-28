"""The smoke test's screen page carries real text that screen_readable measures, not stray marks (#730)."""

from __future__ import annotations

import pytest
from PIL import Image

from rushes.screen import _edge_text_heights, chrome_bounds, chrome_present, frame_gates

from .smoke_screen import EDGE_SPREAD_PX, FONT_PX, screen_page

SIZE = (320, 180)


@pytest.mark.parametrize("index", [0, 1, 5])
def test_the_page_measures_its_own_glyph_height_and_passes_both_screen_gates(index):
    page, glyph, _cursor = screen_page(SIZE, index)
    gates, info = frame_gates([page], [[]])
    assert gates == {"screen_readable": True, "no_os_chrome": True}
    assert info["methods"] == ["edge"]
    assert info["text_height_share"] * SIZE[1] == pytest.approx(glyph + EDGE_SPREAD_PX, abs=1.0)
    assert len(_edge_text_heights(page)) >= 30  # dozens of names, not a handful of marks
    assert not chrome_present(page, [], reject_system_readouts=False)[0]
    assert chrome_bounds(page, [])["content"] == [0, 0, *SIZE]  # nothing on the page reads as a border to crop off


def test_smaller_text_on_the_page_measures_smaller():
    big, glyph_big, _ = screen_page(SIZE, 0, FONT_PX)
    small, glyph_small, _ = screen_page(SIZE, 0, FONT_PX - 2)
    assert glyph_small < glyph_big
    measured = [frame_gates([p], [[]])[1]["text_height_share"] * SIZE[1] for p in (big, small)]
    assert measured[1] == pytest.approx(glyph_small + EDGE_SPREAD_PX, abs=1.0) and measured[1] < measured[0]


def test_a_screen_without_any_text_is_unmeasured():
    """A wide video has no captions in the picture, so nothing but the screen's own text can be measured (#1210)."""
    gates, info = frame_gates([Image.new("RGB", (1280, 720), (30, 30, 60))], [[]])
    assert "screen_readable" not in gates and info["text_height_share"] is None and info["methods"] == ["unmeasured"]
    assert not frame_gates([], [])[0]["screen_readable"]  # no frame could be read: that is not the same


def test_strict_qa_rejects_unmeasurable_marks(ctx_factory, monkeypatch):
    from rushes.stages import qa

    ctx = ctx_factory(**{"qa.warn_only": []})
    run = qa.QARun(ctx, ctx.profile.section("qa"), ctx.o("master.mp4"), {})
    run._arts["work/screen.json"] = {"enabled": True, "segments": [{"f0": 0, "f1": 30}]}
    run._arts["work/edl.json"] = {"out_fps": 30}
    run._arts["out/master.json"] = {}
    frame = Image.new("RGB", (960, 540))
    frame.paste("white", (100, 100, 103, 104))
    monkeypatch.setattr(qa, "_screen_sample", lambda *_: frame)
    monkeypatch.setattr(qa, "ocr_boxes", lambda _: ([], "test"))
    page, *_ = screen_page(SIZE, 0, FONT_PX)
    assert frame_gates([page, frame], [[], []])[0]["screen_readable"] is False
    qa.screen_master_gates(run)
    assert run.gates["screen_readable"] is False
