"""YouTube end screens (#273): the element areas stay clear, faces stay out of them, the sign-off line sits above them,
and the positions reach the upload metadata for YouTube Studio."""

from __future__ import annotations

import pytest

from rushes.artifacts import read_artifact, write_artifact
from rushes.endscreen import LAYOUTS, slots
from rushes.endscreen_place import band, checklist, choose, face_cover, studio_elements
from rushes.pipeline import load_stages, run_stage
from rushes.templates import BUILTIN_DIR, resolve, text_px
from rushes.templates.lint import lint_template

from .test_graphics import _ctx, _said, fake_graphics, ffmpeg_only  # noqa: F401 (fixture)

W, H = 1920, 1080
SCREEN = {"layout": "video+subscribe", "side": "auto", "hold": 12.0, "title": "", "subtitle": "", "background": "auto"}
END = {"template": "end-card/clean", "title": "Thanks for watching", "subtitle": ""}
RIGHT_FACE = [0.83, 0.2, 0.13, 0.3]  # a speaker framed at the right edge
CENTRE_FACE = [0.3, 0.15, 0.4, 0.7]  # a large face across the middle: under the elements on either side


def _norm(ss):
    from rushes.endscreen_place import norm

    return [norm(s, W, H) for s in ss]


# ------------------------------------------------------------------------------------------------- geometry
def test_auto_side_moves_the_video_element_off_the_face():
    side, ss, cover = choose("video+subscribe", "auto", [tuple(RIGHT_FACE)], W, H)
    assert side == "left" and cover == 0.0  # the template's video element (right) would cover the speaker
    video = next(s for s in ss if s.kind == "video")
    assert video.x + video.w < W / 2 + 0.05 * W
    native = slots("video+subscribe", W, H)
    assert face_cover(native, [tuple(RIGHT_FACE)], W, H) > 0.5


def test_auto_side_keeps_the_template_side_without_a_face_and_respects_a_fixed_side():
    assert choose("video+subscribe", "auto", [], W, H)[0] == "right"
    assert choose("video+subscribe", "right", [tuple(RIGHT_FACE)], W, H)[0] == "right"  # the creator's choice wins
    assert choose("2videos+subscribe", "auto", [tuple(RIGHT_FACE)], W, H)[0] == "both"  # symmetric: one side
    with pytest.raises(ValueError):
        choose("video+subscribe", "middle", [], W, H)


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("side", ["left", "right"])
def test_studio_elements_sit_inside_their_slots_and_the_frame(layout, side):
    _, ss, _ = choose(layout, side, [], W, H)
    els = studio_elements(_norm(ss), W, H)
    assert [e["type"] for e in els].count("subscribe") == 1 and len(els) == len(ss)
    for e in els:
        assert 0 < e["left_pct"] and e["left_pct"] + e["width_pct"] < 100
        assert 0 < e["top_pct"] and e["top_pct"] + e["height_pct"] < 100
    sub = next(e for e in els if e["type"] == "subscribe")
    assert sub["width_pct"] * W == pytest.approx(sub["height_pct"] * H, rel=0.01)  # the subscribe circle stays round
    b = band(layout, W, H)
    assert all(b[1] + b[3] <= s.y / H for s in ss)  # the sign-off band ends above every element


def test_checklist_names_each_element_and_the_window():
    block = {
        "layout": "video+subscribe",
        "start_s": 48.5,
        "end_s": 60.5,
        "duration_s": 12.0,
        "ends_before_video_end_s": 0.0,
        "elements": [{"type": "video", "left_pct": 55.1, "top_pct": 33.0, "width_pct": 40.0, "height_pct": 40.0}],
    }
    lines = checklist(block)
    assert "48.50s to 60.50s" in lines[0] and "YouTube Studio" in lines[0]
    assert "Video or playlist: left 55.1%" in lines[1]
    assert checklist(None) == []


# ------------------------------------------------------------------------------------------------- template
def test_end_screen_template_is_clean_and_starts_without_text():
    d = BUILTIN_DIR / "end-screen" / "clean"
    assert lint_template(d) == []
    from rushes.templates import load_spec

    spec = load_spec(resolve("end-screen/clean"))
    assert spec["hold"] == {"min": 5.0, "max": 20.0}  # YouTube's end-screen window
    assert spec["params"]["title"]["default"] == "" and spec["params"]["subtitle"]["default"] == ""
    assert text_px(d, 1.0) >= 30.0


# ------------------------------------------------------------------------------------------------- cues
def test_end_screen_replaces_the_end_card_after_the_last_word(ctx_factory):
    from rushes.stages.graphics import cues

    words = _said("thanks for watching", 40.0)  # the last word ends at 40.85 s
    ctx = _ctx(ctx_factory, words=words, runtime=60.0, **{"graphics.end_card": END, "graphics.end_screen": SCREEN})
    (es,) = [c for c in cues(ctx) if c["kind"] == "end-card"]
    assert es["template"] == "end-screen/clean" and es["end_screen"]["layout"] == "video+subscribe"
    assert es["out1"] == pytest.approx(60.0) and es["out0"] == pytest.approx(48.0)  # hold 12 s before the end
    from rushes.stages.graphics import _cues

    _, skipped = _cues(ctx)
    assert any("replaced by the end screen" in s["reason"] for s in skipped)


def test_end_screen_never_covers_speech_and_never_runs_under_five_seconds(ctx_factory):
    from rushes.stages.graphics import _cues, graphics_gates

    words = _said("and that is the end", 56.0)  # ends at 57.45 s: 2.25 s of picture left after the release
    ctx = _ctx(ctx_factory, words=words, runtime=60.0, **{"graphics.end_screen": SCREEN})
    cues, skipped = _cues(ctx)
    assert not [c for c in cues if c["kind"] == "end-card"]
    (sk,) = [s for s in skipped if s["kind"] == "end-card"]
    assert "under 5 s of picture after the last word" in sk["reason"]
    assert graphics_gates({"cues": [], "skipped": skipped})[0] == {}  # the video ends cleanly: not a failure


def test_end_screen_skipped_on_a_video_under_25_seconds(ctx_factory):
    from rushes.stages.graphics import _cues

    ctx = _ctx(ctx_factory, words=_said("hi", 2.0), runtime=20.0, **{"graphics.end_screen": SCREEN})
    cues, skipped = _cues(ctx)
    assert not cues and "at least 25 s" in skipped[0]["reason"]


def test_layout_none_keeps_the_end_card(ctx_factory):
    from rushes.stages.graphics import cues

    off = {**SCREEN, "layout": "none"}
    ctx = _ctx(ctx_factory, words=_said("bye", 40.0), runtime=50.0, **{"graphics.end_card": END, "graphics.end_screen": off})
    (ec,) = [c for c in cues(ctx) if c["kind"] == "end-card"]
    assert ec["template"] == "end-card/clean" and "end_screen" not in ec


# ------------------------------------------------------------------------------------------------- the stage
@ffmpeg_only
def test_stage_keeps_the_speaker_clear_of_the_elements(ctx_factory, fake_graphics, monkeypatch):  # noqa: F811
    from rushes.generate import lumen
    from rushes.stages.graphics import graphics_gates

    monkeypatch.setattr(lumen, "status", lambda *_a, **_k: {"ok": False, "reason": "not installed", "fix": None})
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    screen = {**SCREEN, "title": "See you next week"}
    ctx = _ctx(ctx_factory, sentences=sents, runtime=30.0, face=RIGHT_FACE, **{"graphics.end_screen": screen})
    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    (cue,) = [c for c in doc["cues"] if c["kind"] == "end-card"]
    es = cue["end_screen"]
    assert es["side"] == "left" and es["background"] == "last_shot" and es["face_under_slots"] == 0.0
    assert cue["box"] == {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0} and cue["params"]["veil"] == "0.55"
    assert [float(v) for v in cue["params"]["band"].split(",")] == pytest.approx(
        [es["text_band"][k] for k in ("x", "y", "w", "h")], abs=1e-4
    )
    g, _ = graphics_gates(doc)
    assert g == {"end_card_full_frame": True, "end_screen_clear": True}


@ffmpeg_only
def test_stage_hides_a_face_it_cannot_keep_clear(ctx_factory, fake_graphics, monkeypatch):  # noqa: F811
    from rushes.generate import lumen

    monkeypatch.setattr(lumen, "status", lambda *_a, **_k: {"ok": False, "reason": "not installed", "fix": None})
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=30.0, face=CENTRE_FACE, **{"graphics.end_screen": SCREEN})
    assert run_stage(ctx, load_stages()["graphics"])
    (cue,) = [c for c in read_artifact(ctx.w("graphics.json"), "graphics")["cues"] if c["kind"] == "end-card"]
    assert cue["end_screen"]["background"] == "surface" and cue["params"]["veil"] == "1"


# ------------------------------------------------------------------------------------------------- the gate
def _screen_cue(**es):
    _, ss, _ = choose("video+subscribe", "right", [], W, H)
    b = band("video+subscribe", W, H)
    rec = {"layout": "video+subscribe", "side": "right", "background": "last_shot", "face_under_slots": 0.0}
    rec |= {"slots": _norm(ss), "text_band": dict(zip("xywh", b, strict=True)), "frame": [W, H]}
    want = {"title": "Bye", "subtitle": ""}
    full = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    return {"id": "gfx-009-end-card", "kind": "end-card", "params": dict(want), "want": want, "box": full} | {
        "out0": 48.0,
        "out1": 60.0,
        "end_screen": rec | es,
    }


def test_gate_fails_a_face_under_the_elements_a_wrong_length_or_text_in_a_slot():
    from rushes.stages.graphics import graphics_gates

    assert graphics_gates({"cues": [_screen_cue()], "skipped": []})[0]["end_screen_clear"] is True
    g, info = graphics_gates({"cues": [_screen_cue(face_under_slots=0.4)], "skipped": []})
    assert g["end_screen_clear"] is False and "face" in info["end_screen"]["bad"][0]["why"]
    covered = _screen_cue(face_under_slots=0.4, background="surface")  # a plain surface hides the picture
    assert graphics_gates({"cues": [covered], "skipped": []})[0]["end_screen_clear"] is True
    short = _screen_cue() | {"out0": 57.0}
    assert graphics_gates({"cues": [short], "skipped": []})[0]["end_screen_clear"] is False
    low = _screen_cue(text_band={"x": 0.05, "y": 0.05, "w": 0.9, "h": 0.5})
    g, info = graphics_gates({"cues": [low], "skipped": []})
    assert g["end_screen_clear"] is False and "sign-off band" in info["end_screen"]["bad"][0]["why"]


# ------------------------------------------------------------------------------------------------- metadata
def test_package_writes_the_element_positions_in_master_time(ctx_factory):
    from rushes.stages.package import end_screen_meta

    ctx = _ctx(ctx_factory, runtime=60.0)
    edl = read_artifact(ctx.w("edl.json"), "edl") | {"master_offset_s": 2.0}
    assert end_screen_meta(ctx, edl) is None  # no graphics record: no end screen
    write_artifact(ctx.w("graphics.json"), "graphics", {"engine": "graphics/fake", "reason": None, "cues": [], "skipped": []})
    assert end_screen_meta(ctx, edl) is None
    cue = _screen_cue() | {"f0": 1440, "f1": 1800, "frames": 360, "clip": "x.mov", "reason": "end screen", "template": "t"}
    doc = {"engine": "graphics/fake", "reason": None, "cues": [cue], "skipped": []}
    write_artifact(ctx.w("graphics.json"), "graphics", doc)
    meta = end_screen_meta(ctx, edl)
    assert (meta["start_s"], meta["end_s"], meta["duration_s"]) == (50.0, 62.0, 12.0)  # after the 2 s lead-in
    assert meta["ends_before_video_end_s"] == 0.0 and meta["min_video_s"] == 25.0
    assert [e["type"] for e in meta["elements"]] == ["video", "subscribe"]
    assert meta["elements"] == studio_elements(cue["end_screen"]["slots"], W, H)
