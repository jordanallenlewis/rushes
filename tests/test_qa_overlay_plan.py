"""qa's plan-level overlay gates: text size at the output resolution, and overlays tied to a B-roll fade with it."""

from __future__ import annotations

import pytest

FULL = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}


def _ov(id_: str, out0: float, out1: float, **kw) -> dict:  # noqa: ANN003
    return {"id": id_, "kind": kw.pop("kind", "graphic"), "owner": kw.pop("owner", "graphics"), "out0": out0, "out1": out1,
            "box": kw.pop("box", {"x": 0.04, "y": 0.06, "w": 0.3, "h": 0.1}), **kw}  # fmt: skip


# ------------------------------------------------------------------------------------------------- text size
def test_text_size_gate_fails_the_reviewed_chapter_label_and_scales_with_height():
    from rushes.stages.qa import MIN_TEXT_PX, overlay_text_gate

    strip = _ov("chapter-strip-0000", 24.0, 27.5, kind="chapter-strip", owner="chapterstrip", text_px=28.0)
    card = _ov("gfx-001-lower-third", 4.0, 9.0, text_px=30.0)
    g, info = overlay_text_gate([strip, card], 1080, MIN_TEXT_PX)
    assert g == {"overlay_text_size": False}
    assert [s["id"] for s in info["overlay_text"]["small"]] == ["chapter-strip-0000"]
    assert info["overlay_text"]["min_px"] == pytest.approx(30.0)
    assert overlay_text_gate([strip | {"text_px": 34.0}, card], 1080, MIN_TEXT_PX)[0] == {"overlay_text_size": True}
    # at 2160 lines the floor doubles: a 1080p-sized label is too small there
    assert overlay_text_gate([strip | {"text_px": 34.0}], 2160, MIN_TEXT_PX)[0] == {"overlay_text_size": False}
    assert overlay_text_gate([strip | {"text_px": 68.0}], 2160, MIN_TEXT_PX)[0] == {"overlay_text_size": True}


def test_text_size_gate_cannot_pass_an_unmeasured_text_overlay():
    from rushes.stages.qa import overlay_text_gate

    strip = _ov("chapter-strip-0000", 24.0, 27.5, kind="chapter-strip", owner="chapterstrip")
    g, info = overlay_text_gate([strip], 1080, 30.0)
    assert g == {"overlay_text_size": False} and info["overlay_text"]["unmeasured"] == ["chapter-strip-0000"]
    cam = _ov("cam-0000", 0.0, 9.0, kind="camera", owner="camoverlay")  # a picture, not text
    assert overlay_text_gate([cam], 1080, 30.0) == ({}, {})


def test_text_size_of_a_graphics_card_falls_back_to_its_template():
    from rushes.stages.qa import overlay_text_gate

    card = _ov("gfx-001-stat-card", 4.0, 9.0)
    g, info = overlay_text_gate([card], 1080, 30.0, {"gfx-001-stat-card": "stat-card/clean"})
    assert g == {"overlay_text_size": True}, info
    assert overlay_text_gate([card], 1080, 30.0, {"gfx-001-stat-card": "source-card/clean"})[0] == {"overlay_text_size": False}


# ------------------------------------------------------------------------------------------------- B-roll fades
def _broll(fin: float = 1.0, fout: float = 1.0, ease: str = "smooth") -> dict:
    return _ov("broll-0000", 6.0, 23.6, kind="broll", owner="broll", box=FULL, layer="base",
               fade={"in": fin, "out": fout, "ease": ease})  # fmt: skip


def test_reviewed_inset_that_stays_opaque_through_the_dissolve_fails():
    """The reviewed render: the speaker card over the map kept full opacity (its own 0.35 s pop) while the map
    dissolved to the speaker over 1 s."""
    from rushes.stages.qa import broll_overlay_fade_gate

    card = _ov("cam-b0000", 6.0, 23.6, kind="camera", owner="camoverlay", pop={"in": 0.35, "out": 0.35})
    g, info = broll_overlay_fade_gate([_broll(), card], 29.97)
    assert g == {"broll_overlays_fade": False}
    (bad,) = info["broll_overlay_fades"]
    assert bad["overlay"] == "cam-b0000" and bad["broll"] == "broll-0000" and bad["worst"] > 0.3


def test_an_overlay_that_fades_with_its_broll_passes():
    from rushes.stages.qa import broll_overlay_fade_gate

    card = _ov("cam-b0000", 6.0, 23.6, kind="camera", owner="camoverlay", broll="broll-0000",
               fade={"in": 1.0, "out": 1.0, "ease": "smooth"})  # fmt: skip
    assert broll_overlay_fade_gate([_broll(), card], 29.97) == ({"broll_overlays_fade": True}, {})
    linear = card | {"fade": {"in": 1.0, "out": 1.0}}  # the right length on another curve still differs mid-fade
    assert broll_overlay_fade_gate([_broll(), linear], 29.97)[0] == {"broll_overlays_fade": False}
    gone = _ov("cam-b0000", 6.0, 22.6, kind="camera", owner="camoverlay", broll="broll-0000",
               fade={"in": 1.0, "out": 0.0, "ease": "smooth"})  # fmt: skip  # cut before the fade-out starts
    assert broll_overlay_fade_gate([_broll(), gone], 29.97)[0] == {"broll_overlays_fade": True}


def test_a_pop_on_a_side_where_the_broll_cuts_is_fine_and_untied_overlays_are_ignored():
    from rushes.stages.qa import broll_overlay_fade_gate

    card = _ov("cam-b0000", 6.0, 23.6, kind="camera", owner="camoverlay", broll="broll-0000", pop={"in": 0.35, "out": 0.0},
               fade={"in": 0.0, "out": 1.0, "ease": "smooth"})  # fmt: skip
    assert broll_overlay_fade_gate([_broll(fin=0.0), card], 29.97)[0] == {"broll_overlays_fade": True}
    stat = _ov("gfx-002-stat-card", 20.0, 24.5)  # a card of its own over the dissolve, not tied to the B-roll
    assert broll_overlay_fade_gate([_broll(), stat], 29.97) == ({}, {})
    assert broll_overlay_fade_gate([_broll(fin=0.0, fout=0.0)], 29.97) == ({}, {})
