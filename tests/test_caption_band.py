"""The caption safe band: captions keep one fixed position for the whole video, everything else keeps out of it."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes.caption_band import GAP, Band, band_for, clear_of, emphasis_cfg, lift_px, resolve
from rushes.captions_place import cue_box, place_cues

W, H = 1920, 1080
BASE = {  # the shipped [captions] keys that shape the band
    "place": "band",
    "mode": "running",
    "position": 0.915,
    "candidates": [0.82, 0.7, 0.16],
    "size": 0.05,
    "lines": 2,
    "max_chars": 32,
    "bold": True,
    "outline": 0.05,
    "shadow": 0.06,
    "box": 0.0,
    "busy": 0.06,
    "halo_above": 150,
}


def overlay(box, out0=0.0, out1=10.0, id="gfx-1", owner="graphics", **kw):
    x, y, w, h = box
    return {"id": id, "owner": owner, "out0": out0, "out1": out1, "box": {"x": x, "y": y, "w": w, "h": h}, "z": 1, **kw}


def inter(a, b):
    return max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])) * max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))


# ------------------------------------------------------------------------------------------------ the band
def test_the_default_band_is_the_bottom_strip_inside_title_safe():
    b = band_for(BASE, W, H)
    assert b.baseline == 0.915
    assert 0.14 <= b.h <= 0.18  # about the bottom 15-18 % of the frame
    assert 0.76 <= b.y and b.y + b.h <= 0.95  # inside title-safe (5 %)
    assert abs((b.x + b.w / 2) - 0.5) < 1e-6  # centred


@pytest.mark.parametrize("text", ["x", "A readable caption line", "M" * 32, "M" * 32 + "\n" + "M" * 32])
def test_every_cue_within_the_limits_fits_inside_the_band(text):
    b = band_for(BASE, W, H)
    box = cue_box({"text": text}, BASE["position"], BASE, W, H)
    assert inter(box, b.box) == pytest.approx(box[2] * box[3])


def test_a_vertical_master_clamps_the_band_above_the_platform_ui_and_emphasis_uses_its_card():
    plats = [{"aspect": "9:16", "safe_bottom_px": 300}]
    C = resolve(BASE, plats, 1080, 1920)
    b = band_for(C, 1080, 1920)
    assert b.baseline <= 1 - 300 / 1920 + 1e-9
    e = resolve(BASE | {"mode": "emphasis"}, [], W, H)
    assert e == emphasis_cfg(BASE | {"mode": "emphasis"}, H) | {"lines": 1, "max_chars": 28}  # one 2-3 word card
    eb = band_for(e, W, H)
    assert eb.baseline == 0.86 and eb.h < band_for(BASE, W, H).h


def test_reserved_follows_the_caption_keys(tmp_path):
    from rushes.caption_band import reserved
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    def band(*ov):
        prof = load("talking-head", hardware="cpu", overrides=list(ov))
        return reserved(Ctx(take=tmp_path, outdir=tmp_path / "o", profile=prof))

    assert band() is None  # a wide video has no captions in the picture
    assert band("captions.burn=true").baseline == pytest.approx(0.879)
    assert band("captions.burn=false") is None
    assert band("captions.mode=off") is None
    assert band("captions.burn=true", "captions.place=auto") is None
    assert band("captions.burn=true", "captions.place=off") is None


def test_emphasis_cards_timed_around_graphics_free_only_those_owners(tmp_path):
    from rushes.caption_band import reserved
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    def ctx(*ov):
        prof = load("talking-head", hardware="cpu", overrides=['captions.mode="emphasis"', *ov])
        return Ctx(take=tmp_path, outdir=tmp_path / "o", profile=prof)

    c = ctx()
    assert reserved(c, "graphics") is None and reserved(c, "cards") is None  # never on screen with an emphasis card
    assert reserved(c, "camoverlay") is not None and reserved(c, "chapterstrip") is not None
    assert reserved(ctx("captions.emphasis_overlays=true"), "graphics") is not None


# ------------------------------------------------------------------------------------------------ clear_of
BAND = Band(0.18, 0.79, 0.64, 0.15, 0.915)


def test_clear_box_is_kept():
    assert clear_of((0.04, 0.1, 0.3, 0.1), BAND) == ((0.04, 0.1, 0.3, 0.1), None)
    assert clear_of((0.04, 0.8, 0.3, 0.1), None) == ((0.04, 0.8, 0.3, 0.1), None)


def test_a_narrow_box_slides_beside_the_band():
    box, how = clear_of((0.15, 0.85, 0.1, 0.08), BAND, left=0.02, right=0.98)
    assert how == "side" and not BAND.hits(box) and box[1] == 0.85
    assert box[0] + box[2] <= BAND.x - GAP + 1e-9


def test_a_lower_third_lifts_above_the_band():
    box, how = clear_of((0.04, 0.74, 0.4, 0.2), BAND, top=0.06, left=0.04, right=0.96)
    assert how == "lift" and box[0] == 0.04 and box[2:] == (0.4, 0.2)
    assert box[1] + box[3] == pytest.approx(BAND.y - GAP)


def test_a_tall_box_shrinks_or_has_no_room():
    tall = (0.06, 0.22, 0.88, 0.75)
    assert clear_of(tall, BAND, top=0.06) == (None, "no room")
    box, how = clear_of(tall, BAND, top=0.06, shrink=True)
    assert how == "shrink" and not BAND.hits(box) and box[1] == 0.06
    assert box[2] / box[3] == pytest.approx(0.88 / 0.75)


@settings(max_examples=150, deadline=None)
@given(
    x=st.floats(0, 0.9),
    y=st.floats(0, 0.95),
    w=st.floats(0.02, 0.9),
    h=st.floats(0.02, 0.9),
)
def test_clear_of_never_returns_a_box_in_the_band(x, y, w, h):
    w, h = min(w, 1 - x), min(h, 1 - y)
    box, how = clear_of((x, y, w, h), BAND, top=0.0, shrink=True)
    assert box is None or not BAND.hits(box)
    assert (box is None) == (how == "no room")


def test_lift_px_moves_a_camera_card_up_and_keeps_it_even():
    b = band_for(BASE, W, H)
    y, how = lift_px(1450, 1080 - 27 - 238, 422, 238, W, H, b, pad=24)
    assert how == "lift" and y % 2 == 0
    assert (y + 238 + 24) / H <= b.y
    assert lift_px(1450, 27, 422, 238, W, H, b, pad=24) == (27, None)  # a top corner is clear


# ------------------------------------------------------------------------------------------------ captions never move
def test_band_mode_keeps_every_cue_on_the_baseline_whatever_is_there():
    cues = [{"t0": float(i), "t1": i + 0.9, "text": "A readable caption line"} for i in range(6)]
    face = {"samples": [{"t": t / 2, "box": [0.4, 0.8, 0.2, 0.2]} for t in range(12)]}
    ovs = [overlay((0.25, 0.78, 0.5, 0.22), 1.0, 3.0)]
    busy = lambda t0, t1, box: {"busy": 0.9, "luma": 40.0}  # noqa: E731
    placed = place_cues(cues, face, ovs, busy, BASE, W, H, pinned=[(4.0, 5.0)])
    assert {p["baseline"] for p in placed} == {0.915}
    assert all(p["cx"] == 0.5 for p in placed)
    assert all(p["style"] == "plain" for p in placed)
    hit = [p for p in placed if p.get("warning")]  # an intruder is reported (qa fails it), the caption stays
    assert [(p["t0"], p["t1"]) for p in hit] == [(1.0, 1.9), (2.0, 2.9)]


def test_band_mode_still_picks_the_halo_on_a_bright_background():
    bright = lambda t0, t1, box: {"busy": 0.0, "luma": 220.0}  # noqa: E731
    [p] = place_cues([{"t0": 0.0, "t1": 1.0, "text": "hi"}], None, [], bright, BASE, W, H)
    assert p["style"] == "halo" and p["baseline"] == 0.915


# ------------------------------------------------------------------------------------------------ qa gate
def _placement(baselines, band=None, H_=H):
    b = band or band_for(BASE, W, H_)
    return {
        "mode": "band",
        "band": b.as_dict(),
        "cues": [{"t0": float(i), "t1": i + 0.9, "baseline": v, "box": [0.3, 0.8, 0.4, 0.1]} for i, v in enumerate(baselines)],
    }


def test_gate_passes_a_fixed_band_with_overlays_above_it():
    from rushes.stages.qa import caption_band_gate

    ok, info = caption_band_gate(_placement([0.915] * 4), [overlay((0.04, 0.55, 0.4, 0.2))], H)
    assert ok is True and info["drift"] == [] and info["intrusions"] == []
    assert info["tolerance_px"] == pytest.approx(2.0)


def test_gate_fails_a_baseline_that_moves():
    from rushes.stages.qa import caption_band_gate

    ok, info = caption_band_gate(_placement([0.915, 0.915, 0.82, 0.915]), [], H)
    assert ok is False and [d["t0"] for d in info["drift"]] == [2.0]
    ok, _ = caption_band_gate(_placement([0.915, 0.915 + 1.5 / H]), [], H)  # within 2 px at 1080p
    assert ok is True


def test_gate_tolerance_scales_with_the_height():
    from rushes.stages.qa import caption_band_gate

    H4 = 2160
    ok, info = caption_band_gate(_placement([0.915, 0.915 + 3.5 / H4], H_=H4), [], H4)
    assert ok is True and info["tolerance_px"] == pytest.approx(4.0)
    ok, _ = caption_band_gate(_placement([0.915, 0.915 + 3.5 / H], H_=H), [], H)
    assert ok is False


def test_gate_fails_an_overlay_in_the_band_while_a_caption_shows():
    from rushes.stages.qa import caption_band_gate

    lt = overlay((0.04, 0.72, 0.4, 0.2), out0=1.2, out1=1.8, id="lower-third")
    ok, info = caption_band_gate(_placement([0.915] * 4), [lt], H)
    assert ok is False and info["intrusions"][0]["overlay"] == "lower-third"
    assert info["intrusions"][0]["t0"] == pytest.approx(1.2)
    gap = overlay((0.04, 0.72, 0.4, 0.2), out0=0.92, out1=0.98, id="between-cues")  # no caption on screen then
    full = overlay((0.0, 0.0, 1.0, 1.0), id="broll", layer="base")  # a full-frame picture is the base, not a box
    assert caption_band_gate(_placement([0.915] * 4), [gap, full], H)[0] is True


def test_gate_allows_a_cutout_in_the_band_only_when_actual_caption_boxes_miss_it():
    from rushes.stages.qa import caption_band_gate

    cam = overlay((0.0, 0.55, 0.25, 0.45), id="cam-cutout") | {"kind": "camera", "style": "cutout"}
    clear = _placement([0.915])
    clear["cues"][0]["box"] = [0.35, 0.8, 0.3, 0.1]
    assert caption_band_gate(clear, [cam], H)[0] is True
    clear["cues"][0]["box"] = [0.15, 0.8, 0.3, 0.1]
    ok, info = caption_band_gate(clear, [cam], H)
    assert ok is False and info["intrusions"][0]["overlay"] == "cam-cutout"


def _text_lifted(baselines, lifted):
    """A placement whose cues at ``lifted`` were raised by the captions stage over text inside the B-roll
    (``rushes.broll_text.lift_for_text``), each with its actual box at the raised baseline."""
    pl = _placement(baselines)
    for i in lifted:
        c = pl["cues"][i]
        two_lines = "A readable caption that wraps\nonto a second line"
        c["lifted"], c["box"] = "broll_text", list(cue_box({"text": two_lines}, c["baseline"], BASE, W, H))
    return pl


def test_gate_accepts_the_captions_own_lift_over_text_inside_the_broll():
    """NASA benchmark 0.3.0 (run c68968b0130d): five cues over a B-roll chart were raised from 0.915 to 0.8623 to keep
    its axis text readable (#249) and the gate failed them as drift. The lift is the captions stage's own recorded
    decision; any other move, a lift past MAX_LIFT or a cue pushed down still fails."""
    from rushes.broll_text import MAX_LIFT
    from rushes.stages.qa import caption_band_gate

    ok, info = caption_band_gate(_text_lifted([0.915, 0.8623, 0.8623, 0.915], [1, 2]), [], H)
    assert ok is True and info["drift"] == []
    assert [d["t0"] for d in info["lifted"]] == [1.0, 2.0] and info["lifted"][0]["baseline_px"] == pytest.approx(931.3)
    ok, info = caption_band_gate(_placement([0.915, 0.8623]), [], H)  # the same move without the stage's record
    assert ok is False and [d["t0"] for d in info["drift"]] == [1.0]
    too_far = 0.915 - MAX_LIFT - 0.01
    ok, info = caption_band_gate(_text_lifted([0.915, too_far], [1]), [], H)
    assert ok is False and [d["t0"] for d in info["drift"]] == [1.0]
    pl = _text_lifted([0.915, 0.95], [1])  # a "lift" downward is no lift
    assert caption_band_gate(pl, [], H)[0] is False


def test_gate_checks_a_lifted_cue_box_for_overlays_above_the_band():
    """The room above the band is not reserved: an overlay there misses the band but covers a lifted cue."""
    from rushes.stages.qa import caption_band_gate

    pl = _text_lifted([0.915, 0.8623], [1])
    box = pl["cues"][1]["box"]
    band_top = pl["band"]["y"]
    assert box[1] < band_top - 0.02  # the raised two-line cue reaches above the band
    above = overlay((box[0], box[1] - 0.01, box[2], band_top - 0.005 - (box[1] - 0.01)), out0=0.0, out1=3.0, id="callout")
    assert not Band.from_dict(pl["band"]).hits(_tuple(above["box"]))  # clear of the band itself
    ok, info = caption_band_gate(pl, [above], H)
    assert ok is False and [i["overlay"] for i in info["intrusions"]] == ["callout"]
    assert info["intrusions"][0]["t0"] == pytest.approx(1.0)  # only while the lifted cue shows
    assert caption_band_gate(_placement([0.915, 0.915]), [above], H)[0] is True  # unlifted cues: clear


def _tuple(b):
    return (b["x"], b["y"], b["w"], b["h"])


def test_gate_is_absent_without_a_band():
    from rushes.stages.qa import caption_band_gate

    assert caption_band_gate({"mode": "auto", "cues": []}, [], H) == (None, {})


# ------------------------------------------------------------------------------------------------ end to end
@pytest.mark.e2e
def test_the_sample_run_reserves_the_band_and_passes_the_gate(sample_run):
    import json

    from .conftest import has_ffmpeg

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    out = sample_run.out
    pl = json.loads((out / "work" / "captions.json").read_text())["placement"]
    assert pl["mode"] == "band" and {c["baseline"] for c in pl["cues"]} == {pl["band"]["baseline"]}
    qa = json.loads((out / "out" / "qa.json").read_text())
    assert qa["gates"]["caption_band"] is True
    assert qa["gates"]["caption_alignment"] and qa["gates"]["requested_cards"]
    info = qa["info"]["caption_band"]
    assert info["tolerance_px"] == pytest.approx(2 * 360 / 1080, abs=1e-3) and info["drift"] == [] and info["intrusions"] == []
