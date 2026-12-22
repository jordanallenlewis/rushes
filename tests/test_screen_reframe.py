"""Chrome removal, salient screen framing, motion limits, render application and screen QA gates."""

from __future__ import annotations

import subprocess

import numpy as np
import pytest
from PIL import Image, ImageDraw

from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.render.camera import move_filter, move_segments
from rushes.screen import frame_gates, median_chrome_bounds, select_readable_region, select_salient_region, smooth_reframes
from rushes.stages import moves as moves_stage

from .conftest import has_ffmpeg

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


def fake_desktop(size=(3840, 2160), cursor=(2640, 1160)) -> Image.Image:  # noqa: ANN001
    """A 4K-ish desktop with browser bars, right taskbar, body text and a movable pointer."""
    w, h = size
    im = Image.new("RGB", size, (244, 246, 249))
    d = ImageDraw.Draw(im)
    top, bottom, side = round(h * 0.14), round(h * 0.075), round(w * 0.045)
    d.rectangle((0, 0, w - 1, top), fill=(214, 218, 224))
    d.line((0, top, w - 1, top), fill=(18, 22, 28), width=max(3, h // 400))
    for x in range(50, w - side - 300, 310):
        d.rounded_rectangle((x, round(top * 0.15), x + 250, round(top * 0.70)), 18, fill=(92, 101, 114))
    d.rectangle((0, h - bottom, w - 1, h - 1), fill=(20, 24, 31))
    d.line((0, h - bottom, w - 1, h - bottom), fill=(245, 245, 245), width=max(3, h // 400))
    d.rectangle((w - side, top, w - 1, h - bottom), fill=(28, 33, 42))
    d.line((w - side, top, w - side, h - bottom), fill=(245, 245, 245), width=max(3, w // 700))
    for y in range(top + 70, h - bottom - 60, 150):
        d.rectangle((w - round(side * 0.75), y, w - round(side * 0.25), y + min(65, side)), fill=(175, 184, 197))
    d.rectangle((round(w * 0.10), round(h * 0.25), round(w * 0.82), round(h * 0.82)), fill=(255, 255, 255))
    for y in range(round(h * 0.34), round(h * 0.74), 62):
        d.rectangle((round(w * 0.17), y, round(w * 0.72), y + 18), fill=(37, 45, 58))
    x, y = cursor
    d.polygon(
        ((x, y), (x, y + 54), (x + 15, y + 39), (x + 34, y + 70), (x + 49, y + 61), (x + 30, y + 31)),
        fill="white",
        outline="black",
    )
    return im


def card_canvas(text_height: int = 0) -> Image.Image:
    """Sparse one-pixel text rows on cards above a deliberately empty canvas."""
    im = Image.new("RGB", (960, 540), (246, 246, 244))
    draw = ImageDraw.Draw(im)
    for y in range(8, 532, 16):
        for x in range(8, 952, 16):
            draw.point((x, y), fill=(238, 238, 236))
    for card in range(4):
        left = 70 + card * 205
        draw.rounded_rectangle((left, 65, left + 175, 220), 8, fill="white", outline=(80, 80, 80), width=2)
        for y in range(95, 160, 18):
            for x in range(left + 18, left + 140, 38):
                draw.rectangle((x, y, x + 25, y + text_height), fill=(25, 25, 25))
    return im


def test_median_chrome_rect_on_4k_desktop_with_moving_cursor():
    frames = [fake_desktop(cursor=(2200 + i * 180, 1050 + i * 35)) for i in range(3)]
    got = median_chrome_bounds(frames)
    x, y, w, h = got["content"]
    assert got["detected"] and 250 <= y <= 340 and y + h <= 2020
    assert x == 0 and w <= 3740  # the right-side OS dock is outside the stable content rect
    assert got["bands"]["top"]["support"] == 3 and got["bands"]["bottom"]["support"] == 3


def test_salient_region_prefers_changed_transcript_text_and_avoids_overlay():
    im = fake_desktop((1920, 1080), cursor=(1390, 620))
    content = median_chrome_bounds([im])["content"]
    boxes = [
        {"text": "Settings", "box": [310, 390, 180, 30], "confidence": 99},
        {"text": "Deploy", "box": [1320, 560, 150, 34], "confidence": 99},
    ]
    changed = np.zeros((1080, 1920), np.float32)
    changed[520:700, 1240:1510] = 1
    got = select_salient_region(
        im, content, 2.0, boxes=boxes, terms=["deploy"], changed=changed, overlay_box=[0.72, 0.70, 0.25, 0.25]
    )
    x, y, w, h = got["region"]
    assert x <= 1395 <= x + w and y <= 575 <= y + h
    mapped = ((1395 - x) / w, (575 - y) / h)
    assert not (0.72 <= mapped[0] <= 0.97 and 0.70 <= mapped[1] <= 0.95)


def test_sparse_small_cards_zoom_until_readable_and_exclude_empty_canvas():
    got = select_readable_region(card_canvas(), [0, 0, 960, 540], 1.6, 2.5, output_size=(1920, 1080))
    x, y, w, h = got["region"]
    assert 1.6 < got["zoom"] <= 2.5
    assert got["text_height_share"] >= got["readability_target"]
    assert y <= 70 and y + h < 320 and x < 800


def test_already_readable_cards_keep_starting_zoom_exactly():
    frame = card_canvas(text_height=3)
    baseline = select_salient_region(frame, [0, 0, 960, 540], 1.6)
    got = select_readable_region(frame, [0, 0, 960, 540], 1.6, 2.5, output_size=(1920, 1080))
    assert got["zoom"] == 1.6 and got["zoom_evaluations"] == 1 and got["warning"] is None
    assert {key: got[key] for key in ("region", "centre", "zoom", "score")} == {
        key: baseline[key] for key in ("region", "centre", "zoom", "score")
    }


def test_max_zoom_cap_records_readability_warning():
    got = select_readable_region(card_canvas(), [0, 0, 960, 540], 1.6, 1.8, output_size=(1920, 1080))
    assert got["zoom"] <= 1.8 and got["readability_limited"]
    assert "max zoom 1.80x" in got["warning"]


def test_screen_plan_copies_max_zoom_readability_warning_to_artifact(tmp_path, monkeypatch):
    source = tmp_path / "screen.mkv"
    source.touch()
    frame = card_canvas()
    monkeypatch.setattr(moves_stage, "_screen_frames", lambda _p, ts, *_a, **_k: [frame.copy() for _ in ts])
    monkeypatch.setattr(moves_stage, "ocr_boxes", lambda _frame: ([], "heuristic"))
    monkeypatch.setattr(
        moves_stage,
        "median_chrome_bounds",
        lambda _frames, _boxes: {"content": [0, 0, 960, 540], "detected": True},
    )
    profile = load("screen-tutorial", overrides=["screen.max_zoom=1.8"])
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=profile)
    edl = {"pieces": [{"src0": 0.0, "src1": 2.0, "out0": 0.0, "out1": 2.0, "f0": 0, "f1": 60, "rush": "main"}]}
    doc, _moves, _screen = moves_stage.screen_plan(
        ctx,
        {"main": str(source), "cam": "present", "offsets": {"main": 0.0}},
        edl,
        {"rushes": {"main": {"faces": [], "face_engine": None}}},
        [],
        1.0,
        (3840, 2160),
        30.0,
    )
    assert len(doc["warnings"]) == 1 and "max zoom 1.80x" in doc["warnings"][0]
    assert doc["samples"][0]["text_height_share"] < 0.0138


def test_screen_plan_rescores_held_crop_on_sparser_current_page(tmp_path, monkeypatch):
    source = tmp_path / "screen.mkv"
    source.touch()
    frame = Image.new("RGB", (960, 540), "white")
    draw = ImageDraw.Draw(frame)
    draw.rectangle((80, 80, 400, 300), outline="black", width=3)
    draw.rectangle((560, 330, 880, 500), outline="black", width=3)  # the second pick holds content too (#468)
    monkeypatch.setattr(moves_stage, "_screen_frames", lambda _p, ts, *_a, **_k: [frame.copy() for _ in ts])
    monkeypatch.setattr(moves_stage, "ocr_boxes", lambda _frame: ([], "heuristic"))
    monkeypatch.setattr(
        moves_stage,
        "median_chrome_bounds",
        lambda _frames, _boxes: {"content": [0, 0, 960, 540], "detected": True},
    )
    picks = iter(
        [
            {"region": [0, 0, 480, 270], "centre": [0.25, 0.25], "zoom": 2.0, "score": 40.0},
            {"region": [480, 270, 480, 270], "centre": [0.75, 0.75], "zoom": 2.0, "score": 12.0},
        ]
    )

    def picked(*_args, **_kwargs):  # noqa: ANN202
        return next(picks) | {
            "line_px": None,
            "ocr_words": 0,
            "text_height_share": 0.014,
            "text_height_method": "edge",
            "readability_limited": False,
            "warning": None,
        }

    monkeypatch.setattr(moves_stage, "select_readable_region", picked)
    monkeypatch.setattr(moves_stage, "score_salient_region", lambda *_args, **_kwargs: 1.0)
    ctx = Ctx(
        take=tmp_path,
        outdir=tmp_path / "run",
        profile=load("screen-tutorial", overrides=["camoverlay.enabled=false"]),
    )
    edl = {"pieces": [{"src0": 0.0, "src1": 6.0, "out0": 0.0, "out1": 6.0, "f0": 0, "f1": 180, "rush": "main"}]}
    doc, moves, _screen = moves_stage.screen_plan(
        ctx,
        {"main": str(source), "cam": "present", "offsets": {"main": 0.0}},
        edl,
        {"rushes": {"main": {"faces": [], "face_engine": None}}},
        [],
        1.0,
        (3840, 2160),
        30.0,
    )
    assert len(doc["samples"]) == 2
    assert any(segment["centre"][1] == [0.75, 0.75] for segment in doc["segments"])
    assert moves[-1]["centre"][-1] == [0.75, 0.75]


def test_nested_crop_edge_shifts_to_avoid_cutting_word():
    im = Image.new("RGB", (800, 450), "white")
    draw = ImageDraw.Draw(im)
    for y in range(80, 330, 30):
        for x in range(180, 620, 50):
            draw.rectangle((x, y, x + 25, y + 8), fill="black")
    baseline = select_salient_region(im, [0, 0, 800, 450], 2.0)
    left, top, _w, _h = baseline["region"]
    word = {"text": "boundary", "box": [left - 10, top + 80, 40, 2], "confidence": 99}
    got = select_readable_region(im, [0, 0, 800, 450], 2.0, 2.5, output_size=(1600, 900), boxes=[word])
    x, y, w, h = got["region"]
    bx, by, bw, bh = word["box"]
    assert not (bx < x < bx + bw or bx < x + w < bx + bw or by < y < by + bh or by < y + h < by + bh)


def test_nested_crop_stays_within_first_pick_plus_eight_percent():
    frame = card_canvas()
    got = select_readable_region(frame, [0, 0, 960, 540], 1.6, 2.5, output_size=(1920, 1080))
    x, y, w, h = got["region"]
    fx, fy, fw, fh = got["first_region"]
    assert fx - round(fw * 0.08) <= x and x + w <= fx + fw + round(fw * 0.08)
    assert fy - round(fh * 0.08) <= y and y + h <= fy + fh + round(fh * 0.08)


def test_static_screen_samples_collapse_to_one_framing():
    picked = select_readable_region(card_canvas(), [0, 0, 960, 540], 1.6, 2.5, output_size=(1920, 1080))
    targets = [{"t": t, "zoom": picked["zoom"], "centre": picked["centre"], "score": picked["score"]} for t in (0.0, 4.0, 8.0)]
    assert len(smooth_reframes(targets)) == 1


def test_reframe_smoothing_holds_four_seconds_and_clamps_zoom():
    got = smooth_reframes(
        [
            {"t": 0, "zoom": 1.7, "centre": [0.3, 0.5], "score": 2},
            {"t": 2, "zoom": 3.2, "centre": [0.7, 0.5], "score": 1},
            {"t": 4.1, "zoom": 2.8, "centre": [0.7, 0.4], "score": 3},
        ],
        max_zoom=2.5,
    )
    assert [x["t"] for x in got] == [0, 4.1]
    assert max(x["zoom"] for x in got) == 2.5 and all(x["ease"] == "ease-in-out" for x in got)


def test_sparser_page_elsewhere_beats_held_crop_scored_on_current_frame():
    got = smooth_reframes(
        [
            {"t": 0, "zoom": 2.0, "centre": [0.25, 0.4], "score": 40},
            {"t": 4.1, "zoom": 2.0, "centre": [0.75, 0.4], "score": 12, "held_score": 1},
        ]
    )
    assert [row["centre"] for row in got] == [[0.25, 0.4], [0.75, 0.4]]


def test_large_page_change_takes_new_pick_even_when_scores_fall():
    got = smooth_reframes(
        [
            {"t": 0, "zoom": 2.0, "centre": [0.25, 0.4], "score": 40},
            {
                "t": 4.1,
                "zoom": 2.0,
                "centre": [0.75, 0.4],
                "score": 4,
                "held_score": 3.9,
                "content_changed": True,
            },
        ]
    )
    assert got[-1]["centre"] == [0.75, 0.4]


@ffmpeg_only
def test_screen_plan_transform_is_applied_by_the_render_filter(tmp_path, monkeypatch):
    frame = fake_desktop((640, 360), cursor=(430, 205))
    png, clip = tmp_path / "desktop.png", tmp_path / "desktop.mkv"
    frame.save(png)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-loop",
            "1",
            "-framerate",
            "10",
            "-i",
            png,
            "-t",
            "2",
            "-c:v",
            "ffv1",
            clip,
        ],
        check=True,
    )
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("screen-tutorial"))
    monkeypatch.setattr(moves_stage, "ocr_boxes", lambda _im: ([], "heuristic"))
    edl = {"pieces": [{"src0": 0.0, "src1": 2.0, "out0": 0.0, "out1": 2.0, "f0": 0, "f1": 20, "rush": "main"}]}
    doc, moves, _screen = moves_stage.screen_plan(
        ctx,
        {"main": str(clip), "cam": "present", "offsets": {"main": 0.0}},
        edl,
        {"rushes": {"main": {"faces": [], "face_engine": None}}},
        [],
        1.0,
        (640, 360),
        10.0,
    )
    assert doc["chrome"]["detected"] and moves and all(m["kind"] == "screen-reframe" for m in moves)
    filt = move_filter(move_segments(moves), 0, 20)
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", clip, "-vf", f"{filt},format=rgb24", "-frames:v", "1", "-f", "rawvideo", "-"],
        check=True,
        capture_output=True,
    ).stdout
    rendered = np.frombuffer(raw, np.uint8).reshape(360, 640, 3)
    assert rendered[:12].mean() > 225  # browser grey is cropped; white application content reaches the top
    assert rendered[-12:].mean() > 150  # the dark OS taskbar is cropped


@ffmpeg_only
def test_screen_plan_with_ocr_words_writes_plain_json(tmp_path, monkeypatch):
    """A 1080p+ screen rush with OCR words goes through region picking, chrome bounds and smoothing, which answer in
    numpy scalars: screen.json and the moves hold plain Python values (a run once failed writing screen.json)."""
    import json

    from rushes.artifacts import write_artifact

    frame = fake_desktop((1920, 1080), cursor=(1300, 600))
    png, clip = tmp_path / "desktop.png", tmp_path / "desktop.mkv"
    frame.save(png)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-loop", "1", "-framerate", "10", "-i", png, "-t", "2", "-c:v", "ffv1", clip],
        check=True,
    )
    words = [
        {"text": t, "box": [300 + 160 * i, 380 + 62 * (i % 4), 140, 22], "conf": 90.0}
        for i, t in enumerate(["open", "the", "settings", "panel", "then", "save"])
    ]
    monkeypatch.setattr(moves_stage, "ocr_boxes", lambda _im: (words, "tesseract"))
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("screen-tutorial"))
    edl = {"pieces": [{"src0": 0.0, "src1": 2.0, "out0": 0.0, "out1": 2.0, "f0": 0, "f1": 20, "rush": "main"}]}
    spoken = [{"w": "settings", "s": 0.4, "e": 0.8}, {"w": "save", "s": 1.2, "e": 1.5}]
    doc, moves, screen = moves_stage.screen_plan(
        ctx,
        {"main": str(clip), "cam": "present", "offsets": {"main": 0.0}},
        edl,
        {"rushes": {"main": {"faces": [], "face_engine": None}}},
        spoken,
        1.0,
        (1920, 1080),
        10.0,
    )
    assert moves and doc["samples"]
    json.dumps(doc)  # no default hook: every value is a Python type
    json.dumps(moves)
    assert all(type(k) is int for k in screen)
    ctx.work.mkdir(parents=True, exist_ok=True)
    write_artifact(ctx.w("screen.json"), "screen", doc)


def test_jsave_writes_numpy_scalars_and_arrays(tmp_path, monkeypatch):
    """The class fix: a numpy value anywhere in an artifact is written as its Python value, never a TypeError."""
    import json

    from rushes.artifacts import write_artifact
    from rushes.util import jsave, jsonable

    d = {"i": np.int64(3), "f": np.float32(0.5), "b": np.bool_(True), "a": np.arange(3), "n": [np.int32(1), (2, np.uint8(4))]}
    jsave(tmp_path / "x.json", d)
    assert json.loads((tmp_path / "x.json").read_text()) == {"i": 3, "f": 0.5, "b": True, "a": [0, 1, 2], "n": [1, [2, 4]]}
    assert jsonable(d) == {"i": 3, "f": 0.5, "b": True, "a": [0, 1, 2], "n": [1, [2, 4]]}
    assert type(jsonable(d)["i"]) is int
    with pytest.raises(TypeError):
        jsave(tmp_path / "y.json", {"o": object()})
    monkeypatch.delenv("RUSHES_VALIDATE_ARTIFACTS", raising=False)  # a partial doc: the write path, not the schema
    write_artifact(tmp_path / "screen.json", "screen", {"max_zoom": np.float64(2.5), "source_size": np.array([1920, 1080])})
    assert json.loads((tmp_path / "screen.json").read_text())["source_size"] == [1920, 1080]


def ruled_table(glyph_px: int, size=(1280, 720)) -> Image.Image:  # noqa: ANN001
    """A spreadsheet-like screen: full-height column rules, a row rule under every line, and each cell's text set
    against its rules (glyphs ``glyph_px`` tall)."""
    w, h = size
    im = Image.new("RGB", size, (242, 243, 245))
    d = ImageDraw.Draw(im)
    row, col = glyph_px * 3, 160
    gw, gap = max(1, glyph_px // 2), max(1, glyph_px // 4)
    for x in range(0, w, col):
        d.rectangle((x, 0, x + 1, h - 1), fill=(40, 44, 52))
    for y in range(0, h, row):
        d.rectangle((0, y, w - 1, y + 1), fill=(40, 44, 52))
        for x0 in range(0, w, col):
            for i in range(6):  # a word set just under the row rule, as a label in a cell or a timecode in its box
                x = x0 + 4 + i * (gw + gap)
                d.rectangle((x, y + 3, x + gw - 1, y + 2 + glyph_px), fill=(30, 30, 36))
    return im


def test_screen_text_set_against_rules_is_measured_and_stable_under_reencode_noise():
    """Text beside a long straight edge (a table rule, a column boundary, a timecode's box) joined that edge into one
    component too big to be text, so only faint fragments were measured and their median, from a single frame of
    about ten, crossed the readability gate whenever a re-encode moved the noise (the screen/camera smoke flipped on
    a change to the camera cut-out alone). The rules are left out; the text inside is measured, readable text passes
    on every noisy copy, and text below the gate still fails."""
    rng = np.random.default_rng(7)

    def noisy(im: Image.Image) -> Image.Image:
        a = np.asarray(im, np.float32) + rng.normal(0.0, 1.5, (im.height, im.width, 1))
        return Image.fromarray(np.clip(np.round(a), 0, 255).astype(np.uint8))

    readable, tiny = ruled_table(12), ruled_table(4)  # 1.7% and 0.6% of 720 lines
    for frame, ok in ((readable, True), (tiny, False)):
        gates, info = frame_gates([frame], [[]])
        assert info["methods"] == ["edge"] and gates["screen_readable"] is ok, info
        for _ in range(5):
            assert frame_gates([noisy(frame)], [[]])[0]["screen_readable"] is ok


def test_screen_qa_gates_readability_and_os_chrome():
    clean = Image.new("RGB", (1280, 720), (245, 245, 245))
    small = [{"text": "body", "box": [300, 300, 100, 7], "confidence": 99}]
    gates, info = frame_gates([clean], [small])
    assert not gates["screen_readable"] and gates["no_os_chrome"] and info["text_height_share"] < 0.012
    readable = [{"text": "body", "box": [300, 300, 100, 12], "confidence": 99}]
    gates, _ = frame_gates([clean], [readable])
    assert gates == {"screen_readable": True, "no_os_chrome": True}
    chrome = readable + [{"text": "New Tab", "box": [30, 20, 100, 20], "confidence": 99}]
    gates, info = frame_gates([clean, clean], [readable, chrome])
    assert info["chrome_indices"] == [1]
    assert not gates["no_os_chrome"] and info["chrome_hits"]
