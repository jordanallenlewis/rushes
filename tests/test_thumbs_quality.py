"""thumbnails: copy from the edit's beats, flattering sharp frames, clean cut-out edges, filled backgrounds.

Each check here would have rejected a reviewed set of thumbnails: raw transcript fragments as copy, a squint, pursed
lips and a soft face, a light halo around the cut-out, and dark, empty backgrounds while the edit had B-roll."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageFilter

from rushes.artifacts import read_artifact, write_artifact

from .test_thumbs import _analysis, _row, _stage_ctx, ffmpeg_only


def _cue(i: int, kind: str, title: str, subtitle: str) -> dict:
    """A graphics.json cue (the fields the artifact schema requires) for a card of ``kind``."""
    return {
        "id": f"g{i}",
        "kind": kind,
        "template": f"{kind}/clean",
        "params": {"title": title, "subtitle": subtitle},
        "f0": i * 30,
        "f1": i * 30 + 20,
        "out0": i * 1.0,
        "out1": i * 1.0 + 0.7,
        "frames": 20,
        "box": {"x": 0.04, "y": 0.06, "w": 0.3, "h": 0.24},
        "clip": f"g{i}.mov",
    }


GRAPHICS = {
    "engine": "graphics/fake",
    "reason": None,
    "skipped": [],
    "cues": [
        _cue(0, "title-card", "The year of finding out", "How far it went"),
        _cue(1, "lower-third", "Dana Quill", "Glacier lab"),
        _cue(2, "stat-card", "~10°F", "colder: the last ice age"),
        _cue(3, "stat-card", "1/5", "of an ice age, in reverse"),
        _cue(4, "end-card", "Dana says hello", "Footage: some agency"),
    ],
}
WORDS = [
    {"w": w, "t0": i * 0.4, "t1": i * 0.4 + 0.3}
    for i, w in enumerate("the planet has seen climate change and 2023 was the year of finding out.".split())
]


# ------------------------------------------------------------------------------------------------- copy
def test_edit_beats_come_first_and_never_name_the_speaker_or_credit():
    from rushes.thumbs.beats import edit_beats

    beats = edit_beats(GRAPHICS, None, max_words=4, title="Why warming matters")
    texts = [b["text"] for b in beats]
    assert texts[0] == "Ice age: ~10°F colder" and beats[0]["number"] and beats[0]["source"] == "beat:stat-card"
    assert texts.index("~10°F colder") > texts.index("Year of finding out")  # colder than what? only after full lines
    assert "Year of finding out" in texts  # the title card, article dropped to fit four words
    assert "1/5" in texts and texts.index("1/5") > texts.index("Year of finding out")  # a lone number reads later
    assert not any("dana" in t.lower() or "glacier" in t.lower() or "footage" in t.lower() for t in texts)
    # a line repeating a title word is left out (the thumbnail complements the title)
    assert not [b for b in edit_beats(GRAPHICS, None, title="Colder than ever") if "colder" in b["text"].lower()]


def test_raw_transcript_fragments_fail_and_numbers_or_hooks_pass():
    from rushes.thumbs.beats import raw_transcript

    for text in ("Planet has seen", "Climate change"):  # the reviewed copy: verbatim, no number, no hook
        assert raw_transcript(text, WORDS)
    assert not raw_transcript("2023 was the year", WORDS)  # a number
    assert not raw_transcript("Already warmer", WORDS)  # not spoken verbatim
    assert not raw_transcript("Why it changed", WORDS + [{"w": "why"}, {"w": "it"}, {"w": "changed"}])  # a hook word


def test_ocr_counts_a_stat_whose_unit_glyphs_are_too_small_to_read():
    from rushes.thumbs.score import _found

    assert _found("10f", {"10", "colder"})  # "~10°F": OCR reads the number, drops the degree sign and unit
    assert not _found("10f", {"1o", "colder"}) and not _found("colder", {"10"})
    assert not _found("planet", {"plan"})


# ------------------------------------------------------------------------------------------------- frames
def test_expression_rejects_pursed_lips_and_narrowed_eyes():
    from rushes.thumbs.pick import expression_score

    ear, mar = (0.25, 0.02), (0.08, 0.02)
    ok = expression_score({"ear": 0.27, "mar": 0.06, "pucker": 0.03}, ear, mar, open_level=0.27)
    pursed = expression_score({"ear": 0.27, "mar": 0.06, "pucker": 0.83}, ear, mar, open_level=0.27)
    squint = expression_score({"ear": 0.229, "mar": 0.11, "smile": 0.5, "pucker": 0.02}, ear, mar, open_level=0.272)
    assert ok["pass"] and ok["eye_open"] == pytest.approx(1.0)
    assert not pursed["pass"] and pursed["reason"] == "pursed_lips"
    assert not squint["pass"] and squint["reason"] == "squint"


def _record(**kw) -> dict:
    base = {"eye_open": 1.0, "pucker": 0.02, "face_sharpness_rel": 0.95, "expression": {"mouth_open": False}}
    return base | kw


def test_frame_flattering_gate_rejects_the_reviewed_frames():
    from rushes.thumbs.pick import frame_flattering

    assert frame_flattering(_record()) == (True, None)
    assert not frame_flattering(_record(eye_open=0.84))[0]  # #1: squinting
    assert not frame_flattering(_record(pucker=0.83))[0]  # #2: mid-word pursed lips
    assert not frame_flattering(_record(face_sharpness_rel=0.6))[0]  # #3: soft
    assert not frame_flattering(_record(eye_open=None))[0]  # eyes never measured
    assert not frame_flattering(_record(expression={"mouth_open": True}))[0]
    assert frame_flattering({"manual": True}) == (True, None)
    assert frame_flattering(_record(face_sharpness_rel=0.6), {"min_face_sharpness": 0.5})[0]


def test_face_sharpness_drops_for_a_blurred_face():
    from rushes.thumbs.pick import face_sharpness

    rng = np.random.default_rng(1)
    sharp = rng.integers(0, 255, (200, 200, 3), dtype=np.uint8)
    soft = np.asarray(Image.fromarray(sharp).filter(ImageFilter.GaussianBlur(2.5)))
    box = [40, 40, 160, 160]
    assert face_sharpness(soft, box)["sharpness"] < 0.2 * face_sharpness(sharp, box)["sharpness"]
    assert face_sharpness(sharp, [0, 0, 5, 5]) is None


@ffmpeg_only
def test_picker_prefers_a_sharp_measured_face_over_soft_or_unmeasured_ones(tmp_path):
    from rushes.thumbs.pick import pick_frame_scores

    rush = tmp_path / "take.mp4"
    vf = "boxblur=8:1:enable='lt(t,14)'"  # the first 14 s are out of focus
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=10:duration=30", "-vf", vf]
        + ["-pix_fmt", "yuv420p", rush],
        check=True,
    )
    rows = [_row(i / 2, 0.1, 0.02, box=(0.2, 0.1, 0.6, 0.8)) for i in range(60)]

    def measure(t, rgb):  # noqa: ANN001, ANN202 - eyes not measured 14-22 s (sharp), measured elsewhere
        return None if 14 <= t < 22 else {"ear": 0.3, "mar": 0.05, "smile": 0.3, "pucker": 0.0}

    picks = pick_frame_scores(_analysis(rows), rush, 2, measure=measure)
    assert len(picks) == 2 and all(p["t"] >= 22 for p in picks), [p["t"] for p in picks]
    for p in picks:
        assert p["eyes_measured"] and p["face_sharpness_rel"] >= 0.75 and p["eye_open"] is not None


# ------------------------------------------------------------------------------------------------- cut-out edge
def _haloed_subject(size: int = 720) -> tuple[np.ndarray, np.ndarray]:
    """A skin-toned disc whose outer band is the light wall behind (what a generous matte leaves), with a soft ramp."""
    yy, xx = np.mgrid[:size, :size].astype(np.float32)
    r = np.hypot(xx - size / 2, yy - size * 0.55)
    R = size * 0.32
    a = np.clip((R - r) / 6.0 + 0.5, 0, 1)
    rgb = np.empty((size, size, 3), np.float32)
    rgb[:] = (170, 175, 190)  # the bright wall
    rgb[r < R - 14] = (110, 76, 58)  # the subject inside a 14 px light band
    return rgb.astype(np.uint8), a


def test_suppress_rim_removes_the_light_halo_the_gate_measures():
    from rushes.thumbs.cutout import suppress_rim
    from rushes.thumbs.score import edge_halo

    rgb, a = _haloed_subject()
    dark = np.array([20, 24, 32], np.float32)

    def comp(c: np.ndarray, al: np.ndarray) -> np.ndarray:
        return (c.astype(np.float32) * al[..., None] + dark * (1 - al[..., None])).astype(np.uint8)

    before = edge_halo(comp(rgb, a), a)
    fixed, a2 = suppress_rim(rgb, a, 40.0 * 720 / 2160 * 3)
    after = edge_halo(comp(fixed, a2), a2)
    assert before["p90"] > 15.0 and after["p90"] <= 15.0, (before, after)
    clean = rgb.copy()
    clean[:] = (110, 76, 58)
    assert edge_halo(comp(clean, a), a)["p90"] <= 15.0  # a clean edge passes untouched
    inner = np.hypot(*np.mgrid[:720, :720] - np.array([360, 396])[:, None, None]) < 100
    assert np.array_equal(fixed[inner], rgb[inner])  # the interior stays the filmed pixels


def test_face_detail_flags_an_upscaled_or_softened_face():
    from rushes.thumbs.score import face_detail

    rng = np.random.default_rng(3)
    source = rng.integers(0, 255, (400, 400, 3), dtype=np.uint8)
    face = [100, 100, 200, 200]
    thumb = np.zeros((300, 300, 3), np.uint8)
    thumb[50:150, 50:150] = np.asarray(Image.fromarray(source[100:300, 100:300]).resize((100, 100), Image.LANCZOS))
    good = face_detail(thumb, [50, 50, 100, 100], source, face)
    assert good["ratio"] > 0.9 and good["scale"] == pytest.approx(0.5)
    blurred = thumb.copy()
    blurred[50:150, 50:150] = np.asarray(Image.fromarray(thumb[50:150, 50:150]).filter(ImageFilter.GaussianBlur(1.5)))
    assert face_detail(blurred, [50, 50, 100, 100], source, face)["ratio"] < 0.8
    small = [150, 150, 50, 50]  # a 50 px source face shown 100 px tall: enlarged
    assert face_detail(thumb, [50, 50, 100, 100], source, small)["scale"] > 1.0


# ------------------------------------------------------------------------------------------------- backgrounds
def test_background_stats_tell_empty_from_filled():
    from rushes.thumbs.score import background_stats

    empty = np.zeros((360, 640, 3), np.uint8) + np.array([12, 14, 22], np.uint8)
    blurred_room = np.asarray(
        Image.fromarray(np.random.default_rng(0).integers(0, 60, (360, 640, 3), dtype=np.uint8)).filter(
            ImageFilter.GaussianBlur(30)
        )
    )
    yy, xx = np.mgrid[0:360, 0:640].astype(np.float32)
    red = 200 + 55 * np.sin(xx / 16)
    green = 120 + 80 * np.cos(yy / 12)
    colourful = np.clip(np.dstack([red, green, np.full_like(xx, 40)]), 0, 255).astype(np.uint8)  # a red/orange map
    for bg in (empty, blurred_room):
        st = background_stats(bg)
        assert st["luma"] < 30 or st["detail"] < 0.3, st
    st = background_stats(colourful)
    assert st["luma"] >= 30 and st["detail"] >= 0.3 and st["colourfulness"] > 30


@ffmpeg_only
def test_broll_frames_pick_the_most_colourful_frame_the_edit_shows(tmp_path):
    from rushes.thumbs.context import broll_frames

    clip = tmp_path / "map.mp4"
    filt = "[0][1]concat=n=2:v=1[v]"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x101010:size=320x180:rate=10:duration=3"]
        + ["-f", "lavfi", "-i", "testsrc2=size=320x180:rate=10:duration=3", "-filter_complex", filt, "-map", "[v]"]
        + ["-pix_fmt", "yuv420p", clip],
        check=True,
    )
    broll = {"fps": 10.0, "inserts": {"map": {"file": str(clip)}}, "spans": [{"insert": "map", "clip_f0": 0, "clip_f1": 60}]}
    rows = broll_frames(broll, {"broll": {"map": {"fps": 10.0}}})
    assert len(rows) == 1 and rows[0]["t"] >= 3.0 and rows[0]["colourfulness"] > 10
    gone = {**broll, "inserts": {"map": {"file": str(tmp_path / "missing.mp4")}}}
    assert broll_frames(gone, {}) == []


# ------------------------------------------------------------------------------------------------- the stage
@ffmpeg_only
def test_camera_only_stage_uses_beats_broll_and_records_the_quality_gates(ctx_factory, tmp_path):
    from rushes.engines.matte import MATTE
    from rushes.engines.matte import fake_engine as fake_matte
    from rushes.pipeline import load_stages, run_stage

    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.text": "auto", "matte.engine": "matte/fake-q"})
    write_artifact(ctx.w("thumb_text.json"), "thumb_text", ["Planet has seen", "Climate change"])
    write_artifact(ctx.w("copy.json"), "copy", {"thumb_scores": [], "thumb_source": {"tier": "rules", "why": "test"}})
    write_artifact(ctx.w("graphics.json"), "graphics", GRAPHICS)
    clip = tmp_path / "broll.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "mandelbrot=size=640x360:rate=10", "-t", "4"]
        + ["-pix_fmt", "yuv420p", clip],
        check=True,
    )
    broll = {"reason": None, "fps": 10.0, "transition_s": 0.4, "inserts": {"map": {"file": str(clip)}}, "dropped": []}
    span = {"id": "broll:a1400c8f7c", "key": ["map", 2000], "insert": "map", "phrase": "the map", "src": 2.0, "f0": 20, "f1": 60}
    span |= {"out0": 2.0, "out1": 6.0, "layout": "screen", "playback": "restart", "overrun": "hold", "reason": "test"}
    broll["spans"] = [span | {"clip_f0": 0, "clip_f1": 40}]
    write_artifact(ctx.w("broll.json"), "broll", broll)
    eng = fake_matte("disc", id="matte/fake-q")
    MATTE.register(eng)
    try:
        assert run_stage(ctx, load_stages()["thumbnails"])
    finally:
        MATTE._engines.pop(eng.manifest.id, None)  # noqa: SLF001
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    new = {"frame_flattering", "edge_halo", "face_detail", "background_filled", "broll_background"}
    new |= {"text_not_raw_transcript", "text_from_beats", "text_no_names"}
    for c in cards:
        assert new <= set(c["gates"]), c["gates"]
        assert "dana" not in c["text"].lower() and c["gates"]["text_no_names"]
        assert c["text_source"].startswith("beat:"), (c["text"], c["text_source"])
        assert c["gates"]["text_not_raw_transcript"] and c["gates"]["text_from_beats"]
        assert {"frame", "edge_halo", "face_detail", "background"} <= set(c["quality"])
    texts = {c["text"] for c in cards}
    assert "Ice age: ~10°F colder" in texts and not texts & {"Planet has seen", "Climate change"}
    number = next(c for c in cards if c["concept"] == "face-number")
    assert number["text"] == "Ice age: ~10°F colder" and number["gates"]["stat_grounded"]
    assert number["gates"]["text_stands_alone"] and number["gates"]["background_no_text"]
    with_broll = [c for c in cards if (c["backdrop"] or {}).get("kind") == "broll"]
    assert 1 <= len(with_broll) <= 2 and any(c["concept"] == "face-number" for c in with_broll)
    assert with_broll[0]["gates"]["broll_background"] and with_broll[0]["quality"]["background"]["colourfulness"] > 10
    assert Path(cards[0]["file"]).is_file()


@ffmpeg_only
@pytest.mark.parametrize("angle_lines", [True, False])
def test_transcript_fragments_are_skipped_or_fail_the_copy_gate(ctx_factory, tmp_path, monkeypatch, angle_lines):
    """No graphics and no model copy, only the reviewed fragments: other lines win when there are any; when the
    fragments are all that is left they are used as the last resort and fail ``text_not_raw_transcript``."""
    from rushes.engines.matte import MATTE
    from rushes.engines.matte import fake_engine as fake_matte
    from rushes.pipeline import load_stages, run_stage
    from rushes.stages import thumbnails as stage
    from rushes.thumbs.beats import raw_transcript

    if not angle_lines:
        monkeypatch.setattr(stage, "rules_thumb_text", lambda *a, **k: [])
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.text": "auto", "matte.engine": "matte/fake-r"})
    said = "the planet has seen climate change and planet change.".split()
    write_artifact(ctx.w("words.json"), "words", [{"w": w, "t0": 1.0 + i * 0.3, "t1": 1.2 + i * 0.3} for i, w in enumerate(said)])
    write_artifact(ctx.w("thumb_text.json"), "thumb_text", ["Planet has seen", "Climate change", "Planet change"])
    write_artifact(ctx.w("copy.json"), "copy", {"thumb_scores": [], "thumb_source": {"tier": "rules", "why": "test"}})
    eng = fake_matte("disc", id="matte/fake-r")
    MATTE.register(eng)
    try:
        assert run_stage(ctx, load_stages()["thumbnails"])
    finally:
        MATTE._engines.pop(eng.manifest.id, None)  # noqa: SLF001
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    words = read_artifact(ctx.w("words.json"), "words")
    for c in cards:  # the gate is exactly the fragment test; a fragment never passes
        assert c["gates"]["text_not_raw_transcript"] is not raw_transcript(c["text"], words), c["text"]
        assert c["pass"] is False or not raw_transcript(c["text"], words)
    used = {c["text"] for c in cards}
    if angle_lines:  # the angle lines (not spoken verbatim) are used before any fragment
        assert {"Look closer", "The key detail"} <= used, used
    else:
        assert used & {"Planet has seen", "Climate change", "Planet change"}, used


# ------------------------------------------------------------------------------------------------- round 2: limits
def test_lips_apart_mid_word_fail_but_a_real_smile_passes():
    from rushes.thumbs.pick import expression_score, frame_flattering

    ear, mar = (0.25, 0.02), (0.08, 0.02)
    speech = expression_score({"ear": 0.27, "mar": 0.104, "smile": 0.37, "pucker": 0.04}, ear, mar, open_level=0.27)
    smile = expression_score({"ear": 0.27, "mar": 0.15, "smile": 0.7, "pucker": 0.01}, ear, mar, open_level=0.27)
    closed = expression_score({"ear": 0.27, "mar": 0.035, "smile": 0.0, "pucker": 0.22}, ear, mar, open_level=0.27)
    heavy = expression_score({"ear": 0.245, "mar": 0.035, "smile": 0.0, "pucker": 0.0}, ear, mar, open_level=0.27)
    assert not speech["pass"] and speech["reason"] == "open_mouth"  # teeth showing mid-word (MAR 0.104 > 0.08)
    assert smile["pass"]  # lips apart in a wide smile
    talk_smile = expression_score({"ear": 0.27, "mar": 0.249, "smile": 0.6, "jaw_open": 0.19}, ear, mar, open_level=0.27)
    assert not talk_smile["pass"] and talk_smile["reason"] == "open_mouth"  # corners up, but the jaw dropped mid-word
    assert not closed["pass"] and closed["reason"] == "pursed_lips"  # pucker 0.22 > 0.15
    assert not heavy["pass"] and heavy["reason"] == "squint"  # heavy lids: 0.92 of the open level
    rec = {"eye_open": 1.0, "pucker": 0.0, "face_sharpness_rel": 0.9, "expression": {"mouth_open": False, "mar": 0.104}}
    assert not frame_flattering(rec)[0] and frame_flattering(rec | {"limits": {"max_mouth_open": 0.12}})[0]
    assert not frame_flattering(rec | {"face_sharpness_rel": 0.8, "expression": {"mouth_open": False, "mar": 0.03}})[0]


def test_relax_steps_go_from_the_limits_toward_the_loosest():
    from rushes.thumbs.pick import LIMITS, LOOSEST, relax_steps

    steps = relax_steps()
    assert steps[0] == LIMITS and steps[-1] == LOOSEST and len(steps) >= 3
    for a, b in zip(steps, steps[1:]):
        assert b["max_pucker"] >= a["max_pucker"] and b["min_eye_open"] <= a["min_eye_open"]
        assert b["max_mouth_open"] >= a["max_mouth_open"] and b["min_face_sharpness"] <= a["min_face_sharpness"]
    loose = relax_steps({"max_pucker": 0.5})  # a limit already looser than the loosest step stays
    assert all(s["max_pucker"] == 0.5 for s in loose)


@ffmpeg_only
@pytest.mark.parametrize(("pucker", "relaxed"), [(0.05, False), (0.25, True)])
def test_picker_relaxes_the_limits_step_by_step_only_when_the_take_needs_it(tmp_path, pucker, relaxed):
    from rushes.thumbs.pick import pick_frame_scores

    rush = tmp_path / "take.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=10:duration=1"]
        + ["-vf", "loop=loop=-1:size=10,setpts=N/10/TB", "-t", "20", "-pix_fmt", "yuv420p", rush],
        check=True,
    )
    rows = [_row(i / 2, 0.1, 0.02, box=(0.2, 0.1, 0.6, 0.8)) for i in range(40)]

    def measure(t, rgb):  # noqa: ANN001, ANN202 - lips a little pursed all through the take
        return {"ear": 0.3, "mar": 0.04, "smile": 0.0, "pucker": pucker}

    picks = pick_frame_scores(_analysis(rows), rush, 3, measure=measure, need=3)
    assert len(picks) == 3
    for p in picks:
        assert (p["relax_step"] > 0) is relaxed
        assert p["limits"]["max_pucker"] >= pucker
        assert p["expression"]["pucker"] == pytest.approx(pucker)


# ------------------------------------------------------------------------------------------------- round 2: B-roll
WARM_MAP = {"inserts": {"warmmap": {"phrases": ["warming", "rise of temperature"]}, "rain": {"phrases": ["rainfall"]}}}


def test_a_line_never_sits_on_a_picture_that_says_the_opposite():
    from rushes.stages.thumbnails import _broll_for_line
    from rushes.thumbs.beats import contradicts, polarity
    from rushes.thumbs.context import broll_words

    warm = broll_words(WARM_MAP, "warmmap")
    assert polarity(warm) == 1 and polarity("~10°F colder") == -1 and polarity("2023 was the year") == 0
    assert contradicts("~10°F colder", warm) and not contradicts("2023 was the year", warm)
    assert not contradicts("~10°F colder", broll_words(WARM_MAP, "rain"))
    rows = [{"insert": "warmmap", "score": 240.0}, {"insert": "rain", "score": 112.0}]
    colder = {"text": "~10°F colder", "source": "beat:stat-card", "t": None}
    assert _broll_for_line(colder, WARM_MAP, {}, rows, 0)["insert"] == "rain"  # the only frame that fits
    assert _broll_for_line(colder, WARM_MAP, {}, rows, 0, strong_only=True) is None  # a later slot gets the map
    year = {"text": "2023 was the year", "source": "beat:accent", "t": None}
    assert _broll_for_line(year, WARM_MAP, {}, rows, 0, strong_only=True)["insert"] == "warmmap"
    only_warm = [rows[0]]
    assert _broll_for_line(colder, WARM_MAP, {}, only_warm, 0) is None


@ffmpeg_only
def test_broll_at_takes_the_frame_the_edit_shows_at_the_beat(tmp_path):
    from rushes.thumbs.context import broll_at

    clip = tmp_path / "map.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=10:duration=10"]
        + ["-pix_fmt", "yuv420p", clip],
        check=True,
    )
    broll = {"fps": 10.0, "inserts": {"map": {"file": str(clip)}}}
    broll["spans"] = [{"insert": "map", "out0": 10.0, "out1": 14.0, "clip_f0": 20, "clip_f1": 60}]
    mid = broll_at(broll, {"broll": {"map": {"fps": 10.0}}}, 12.0)
    assert mid["insert"] == "map" and mid["t"] == pytest.approx((20 + 0.5 * 39) / 10, abs=0.01)
    near = broll_at(broll, {}, 16.5)  # within 3 s after the span: its last frame
    assert near is not None and near["t"] == pytest.approx(5.9, abs=0.01)
    assert broll_at(broll, {}, 30.0) is None and broll_at(broll, {}, None) is None


@ffmpeg_only
def test_colder_stat_never_lands_on_the_warming_map(ctx_factory, tmp_path):
    from rushes.engines.matte import MATTE
    from rushes.engines.matte import fake_engine as fake_matte
    from rushes.pipeline import load_stages, run_stage

    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.text": "auto", "matte.engine": "matte/fake-w"})
    write_artifact(ctx.w("thumb_text.json"), "thumb_text", [])
    write_artifact(ctx.w("copy.json"), "copy", {"thumb_scores": [], "thumb_source": {"tier": "rules", "why": "test"}})
    write_artifact(ctx.w("graphics.json"), "graphics", GRAPHICS)
    clip = tmp_path / "warming.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "mandelbrot=size=640x360:rate=10", "-t", "4"]
        + ["-pix_fmt", "yuv420p", clip],
        check=True,
    )
    broll = {"reason": None, "fps": 10.0, "transition_s": 0.4, "dropped": []}
    broll["inserts"] = {"warmmap": {"file": str(clip), "phrases": ["warming", "rise of temperature"]}}
    span = {"id": "broll:a1400c8f7c", "key": ["warmmap", 2000], "insert": "warmmap", "phrase": "warming", "src": 2.0}
    span |= {"f0": 20, "f1": 60, "out0": 2.0, "out1": 6.0, "layout": "screen", "playback": "restart", "overrun": "hold"}
    broll["spans"] = [span | {"reason": "test", "clip_f0": 0, "clip_f1": 40}]
    write_artifact(ctx.w("broll.json"), "broll", broll)
    eng = fake_matte("disc", id="matte/fake-w")
    MATTE.register(eng)
    try:
        assert run_stage(ctx, load_stages()["thumbnails"])
    finally:
        MATTE._engines.pop(eng.manifest.id, None)  # noqa: SLF001
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    from rushes.thumbs.beats import polarity

    colder = [c for c in cards if polarity(c["text"]) < 0]
    assert colder and all((c["backdrop"] or {}).get("kind") != "broll" for c in colder)
    on_map = [c for c in cards if (c["backdrop"] or {}).get("kind") == "broll"]
    assert len(on_map) >= 1 and all(polarity(c["text"]) >= 0 for c in on_map)  # the map moved to a line it suits
    assert all(c["warn_gates"]["broll_background_matches_text"] for c in cards)
    assert all(c["gates"]["broll_background"] for c in cards)


# ------------------------------------------------------------------------------------------------- round 3
@pytest.mark.parametrize(
    ("line", "alone"),
    [
        ("~10°F colder", False),  # colder than what?
        ("19th century", False),  # a bare era
        ("2023 was the year", False),  # a bare date, no claim
        ("1/5", False),
        ("More rain", False),
        ("+2°F since the 1800s", True),
        ("Ice age: ~10°F colder", True),
        ("Year of finding out", True),
        ("Already warmer", True),
        ("Warmer than ever", True),
    ],
)
def test_a_line_must_stand_alone(line, alone):
    from rushes.thumbs.beats import stands_alone

    ok, why = stands_alone(line)
    assert ok is alone and (why is None) is alone


def test_callouts_combine_into_a_complete_line_and_numbers_may_repeat_the_title():
    from rushes.thumbs.beats import edit_beats, polarity

    g = {"cues": [_cue(0, "stat-card", "+2°F", "since the 1800s"), _cue(1, "stat-card", "~10°F", "colder: the last ice age")]}
    texts = [b["text"] for b in edit_beats(g, None, max_words=4, title="Why 2 degrees matters")]
    assert texts[:2] == ["+2°F since the 1800s", "Ice age: ~10°F colder"]  # "2" in the title does not drop the stat
    assert texts[-1] == "~10°F colder"  # the bare comparison is kept, last
    assert polarity("+2°F since the 1800s") == 1 and polarity("-3% a year") == -1  # a signed number has a direction


def test_broll_is_paired_by_meaning_first():
    from rushes.stages.thumbnails import _broll_for_line

    broll = {"inserts": {"warmmap": {"phrases": ["warming"]}, "rain": {"phrases": ["rainfall"]}, "sea": {}}}
    rows = [{"insert": "rain", "score": 240.0}, {"insert": "warmmap", "score": 200.0}, {"insert": "sea", "score": 20.0}]
    warm = {"text": "+2°F since the 1800s", "source": "beat:stat-card", "t": None}
    assert _broll_for_line(warm, broll, {}, rows, 0)["insert"] == "warmmap"  # agrees, though not the strongest
    neutral = {"text": "Year of finding out", "source": "beat:title-card", "t": None}
    assert _broll_for_line(neutral, broll, {}, rows, 0)["insert"] == "rain"  # no meaning to match: the strongest
    assert _broll_for_line(warm, broll, {}, rows, 0, exclude={"warmmap"})["insert"] == "rain"  # already used
    assert _broll_for_line(warm, broll, {}, rows, 0, exclude={"warmmap", "rain"}, strong_only=True) is None


def test_text_free_crop_leaves_burned_in_text_out():
    from rushes.thumbs.context import BROLL_MAX_ZOOM, text_free_crop

    stamp = [45, 916, 367, 959]  # a timestamp in the bottom-left corner of a 1920x1080 frame
    x0, y0, x1, y1 = text_free_crop((1920, 1080), [stamp], 16 / 9)
    assert y1 <= stamp[1] - 8 or x0 >= stamp[2] + 8  # clear of the stamp (and its padding)
    assert (x1 - x0) / (y1 - y0) == pytest.approx(16 / 9, abs=0.01) and 1080 / (y1 - y0) <= BROLL_MAX_ZOOM + 1e-6
    assert text_free_crop((1920, 1080), [], 16 / 9) == (0, 0, 1920, 1080)
    assert text_free_crop((1920, 1080), [[700, 300, 1220, 780]], 16 / 9) is None  # text in the middle: no crop


@ffmpeg_only
def test_broll_backdrop_crops_past_a_burned_in_timestamp(tmp_path):
    from PIL import ImageDraw, ImageFont

    from rushes.thumbs.context import broll_backdrop
    from rushes.thumbs.score import text_boxes

    rng = np.random.default_rng(3)
    yy, xx = np.mgrid[0:1080, 0:1920]
    rgb = np.stack([xx * 255 // 1920, yy * 255 // 1080, 255 - xx * 255 // 1920], -1).astype(np.uint8)
    rgb = np.clip(rgb.astype(int) + rng.integers(-20, 20, rgb.shape), 0, 255).astype(np.uint8)
    im = Image.fromarray(rgb)
    ImageDraw.Draw(im).rectangle((30, 900, 760, 990), fill=(0, 0, 0))
    ImageDraw.Draw(im).text((45, 905), "2026/12/03 17:30", fill=(255, 255, 255), font=ImageFont.load_default(size=72))
    if not text_boxes(im):
        pytest.skip("no OCR engine reads text here")
    png, clip = tmp_path / "f.png", tmp_path / "stamp.mp4"
    im.save(png)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", png, "-t", "1", "-r", "10", "-pix_fmt", "yuv420p", clip],
        check=True,
    )
    _img, info = broll_backdrop({"insert": "stamp", "file": str(clip), "t": 0.5}, (960, 540), "left")
    assert info["text_found"] and info["crop"] is not None and info["text_left"] == []
    assert info["crop"][3] <= 900  # cropped above the stamp


def test_a_dim_flat_room_ranks_below_a_fitting_broll_frame():
    from rushes.stages.thumbnails import _beats_room, _dim_room

    dim = Image.new("RGB", (640, 360), (40, 40, 44))
    lit = Image.fromarray(np.random.default_rng(1).integers(40, 220, (360, 640, 3), dtype=np.uint8))
    T = {"dim_room_luma": 50.0, "dim_room_detail": 1.0}
    assert _dim_room(dim, T) and not _dim_room(lit, T)
    assert _beats_room({"luma": 57.0, "detail": 16.0}, dim) and not _beats_room({"luma": 10.0, "detail": 16.0}, dim)
