"""Screen-recording inserts (#300): a focus push that makes the box that matters fill the frame above the caption band,
eased, speed-limited and inside the clip; the broll_focus_legible gate; and the small tilt / fan entries. Synthetic
boxes and clips only."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from rushes import broll_focus as F
from rushes.render.camera import rect, sample
from rushes.util import filter_script_flag

ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
SRC = (1920, 1080)
OUT = (1280, 720)
FULL = (0.0, 0.0, 1.0, 1.0)
BAND = (0.1, 0.79, 0.8, 0.15)  # the shipped caption band, about 0.79-0.94 of the height
CFG = {"focus_fill": 0.7, "focus_max_scale": 3.0, "focus_speed": 0.8}


def _span(n: int = 150, **kw) -> dict:
    return {"f0": 0, "f1": n, "clip_f0": 0, "id": "broll:x", "insert": "ui"} | kw


def _plan(entries, n=150, band=BAND, cfg=CFG, src=SRC, crop=None, fit="pad", clip_frames=900):
    content = F.content_box(src, crop, fit, OUT)
    return F.plan(entries, _span(n), clip_frames, 30.0, content, band, cfg, src, crop, fit, OUT)


# ------------------------------------------------------------------------------------------------ the track


def test_profile_box_wins_over_a_sidecar_and_a_sidecar_is_read_sorted(tmp_path: Path):
    clip = tmp_path / "demo.mp4"
    clip.write_bytes(b"")
    (tmp_path / "demo.focus.json").write_text(
        json.dumps([{"t": 2, "x": 0, "y": 0, "w": 10, "h": 10}, {"t": 0, "x": 1, "y": 2, "w": 3, "h": 4}])
    )
    rows, src = F.track(None, clip)
    assert src == "demo.focus.json" and [r["t"] for r in rows] == [0.0, 2.0] and rows[0]["box"] == [1, 2, 3, 4]
    rows, src = F.track([5, 6, 7, 8], clip)
    assert src == "profile" and rows == [{"t": 0.0, "box": [5.0, 6.0, 7.0, 8.0]}]
    assert F.track(None, tmp_path / "other.mp4") == ([], None)


@ffmpeg_only
@pytest.mark.parametrize("name", ["demo.focus.json", "demo.avi.focus.json"])
def test_a_repaired_clip_uses_the_original_focus_file_for_moves_and_cache(ctx_factory, name):
    from rushes.stages import broll, ingest

    from .test_broll_stage import _screen

    ctx = ctx_factory()
    clip = _screen(ctx.take / "demo.avi", 1)
    copy = ingest.in_time(ctx, clip)
    assert copy != clip
    ctx.w("ingest.json").write_text(json.dumps({"broll": {"demo": {"file": str(copy)}}}))
    focus = ctx.take / name
    focus.write_text(json.dumps([{"t": 0, "x": 150, "y": 10, "w": 80, "h": 50}]))
    assert F.track(None, copy) == F.track(None, clip)
    assert focus in broll._inputs(ctx)


def test_a_malformed_sidecar_names_the_file(tmp_path: Path):
    clip = tmp_path / "demo.mp4"
    (tmp_path / "demo.mp4.focus.json").write_text(json.dumps([{"t": 0, "x": 1, "y": 2, "w": -3, "h": 4}]))
    with pytest.raises(ValueError, match="demo.mp4.focus.json entry 0"):
        F.track(None, clip)


def test_clip_pixels_map_through_the_fit():
    assert F.to_frame([960, 540, 192, 108], SRC, None, "pad", OUT) == pytest.approx([0.5, 0.5, 0.1, 0.1])
    # a 4:3 clip padded into 16:9 sits in the middle three quarters
    ex, ey, ew, eh = F.content_box((1440, 1080), None, "pad", OUT)
    assert (ex, ew, ey, eh) == pytest.approx((0.125, 0.75, 0.0, 1.0))
    assert F.to_frame([0, 0, 1440, 1080], (1440, 1080), None, "pad", OUT) == pytest.approx([0.125, 0.0, 0.75, 1.0])


# ------------------------------------------------------------------------------------------------ the push


def _box_out(box_px, state, src=SRC, fit="pad"):
    return F.shown_box(F.to_frame(box_px, src, None, fit, OUT), state)


def test_a_static_box_is_pushed_in_to_fill_the_frame_above_the_band():
    box_px = [1200, 100, 480, 200]  # a settings panel, top right: 0.25 of the width
    p = _plan([{"t": 0.0, "box": box_px}])
    assert p["moves"] and p["moves"][0]["f0"] == 0 and p["moves"][0]["scale0"] == 1.0
    last = p["settled"][-1]
    assert last["box"][2] == pytest.approx(0.7, abs=0.01)  # width binds: fills 70%
    assert last["clear_of_band"] and last["box"][1] + last["box"][3] <= BAND[1]
    assert last["phone_px"] == pytest.approx(0.7 * F.PHONE_W, abs=4)
    # held to the end of the span
    assert p["moves"][-1]["f1"] == 150 and p["moves"][-1]["scale0"] == p["moves"][-1]["scale1"]


def test_moves_start_and_end_at_rest_stay_under_the_speed_limit_and_inside_the_clip():
    p = _plan([{"t": 0.0, "box": [100, 700, 400, 250]}, {"t": 2.5, "box": [1400, 80, 400, 200]}], n=240)
    segs = F.segments(p["moves"])
    sc, cx, cy = sample(segs, 240)
    steps = []
    for f in range(1, 240):
        pan = math.hypot(cx[f] - cx[f - 1], cy[f] - cy[f - 1]) * max(sc[f], sc[f - 1])
        steps.append(max(pan, abs(math.log(sc[f] / sc[f - 1]))) * 30.0)
        x, y, w, _ = rect(sc[f], cx[f], cy[f])
        assert -1e-9 <= x <= 1 - w + 1e-9 and -1e-9 <= y <= 1 - w + 1e-9
    assert max(steps) <= CFG["focus_speed"] * 1.001
    moving = [m for m in p["moves"] if m["ease"] == "ease-in-out"]
    assert len(moving) == 2 and moving[1]["f0"] >= 75  # the second box takes over when the clip reaches 2.5 s
    for m in moving:  # at rest: the first and last steps of each move are tiny next to its middle
        a, b = m["f0"], m["f1"] - 1
        mid = steps[(a + b) // 2 - 1]
        assert steps[a] < 0.1 * mid and steps[b - 1] < 0.1 * mid
    assert len(p["settled"]) == 2 and all(r["clear_of_band"] for r in p["settled"])


def test_a_box_at_the_clips_bottom_edge_is_pushed_on_until_it_clears_the_band():
    # 100 px from the bottom: at the fill's scale (2.1) the crop meets the clip's edge with the box still in the band
    p = _plan([{"t": 0.0, "box": [640, 900, 640, 80]}])
    last = p["settled"][-1]
    assert last["scale"] > 2.2 and last["clear_of_band"] and last["box"][1] + last["box"][3] <= BAND[1] - F.BAND_GAP + 1e-6
    # 10 px from the bottom cannot clear without passing focus_max_scale: recorded, and the gate fails it
    stuck = _plan([{"t": 0.0, "box": [640, 990, 640, 80]}])
    assert not stuck["settled"][-1]["clear_of_band"]
    assert F.illegible([_span() | {"picture": {"focus": stuck}}], 0)
    sc, cx, cy = sample(F.segments(p["moves"]), 150)
    assert all(rect(s, x, y)[1] + 1 / s <= 1 + 1e-9 for s, x, y in zip(sc, cx, cy))


def test_the_crop_never_shows_the_pad_of_a_narrow_clip():
    src = (1440, 1080)
    p = _plan([{"t": 0.0, "box": [0, 0, 300, 200]}], src=src)
    ex, _, ew, _ = F.content_box(src, None, "pad", OUT)
    sc, cx, cy = sample(F.segments(p["moves"]), 150)
    s, x, y = sc[-1], cx[-1], cy[-1]
    rx, _, w, _ = rect(s, x, y)
    assert rx >= ex - 1e-6 and rx + w <= ex + ew + 1e-6


def test_a_short_span_pushes_part_way_and_a_tiny_box_fails_the_gate():
    p = _plan([{"t": 0.0, "box": [900, 500, 60, 30]}], n=20)
    assert p["settled"] and p["settled"][0].get("partial", 1) < 1
    sp = _span(20) | {"picture": {"focus": p}}
    assert F.illegible([sp], F.FOCUS_MIN_PHONE_PX)
    from rushes.stages.broll import broll_gates

    gates, info = broll_gates({"fps": 30, "spans": [sp], "focus_min_phone_px": 180})
    assert gates["broll_focus_legible"] is False and info["broll_focus_small"][0]["id"] == "broll:x"
    big = _span() | {"picture": {"focus": _plan([{"t": 0.0, "box": [1200, 100, 480, 200]}])}}
    assert broll_gates({"fps": 30, "spans": [big], "focus_min_phone_px": 180})[0]["broll_focus_legible"] is True
    assert "broll_focus_legible" not in broll_gates({"fps": 30, "spans": [_span()]})[0]


def test_a_box_before_the_window_starts_full_frame_and_a_whole_frame_entry_pulls_back():
    p = _plan([{"t": 1.0, "box": [1200, 100, 480, 200]}, {"t": 3.0, "box": [0, 0, 0, 0]}], n=200)
    first, last = p["moves"][0], [m for m in p["moves"] if m["ease"] == "ease-in-out"][-1]
    assert first["f0"] == 30 and last["scale1"] == 1.0 and len(p["settled"]) == 1


def test_focus_counts_as_movement_for_the_still_gate():
    from rushes import broll as B

    row = {"id": "a", "seconds": 6.0, "still": True, "push": None, "focus": True}
    assert B.still_spans([row], 3.0) == [] and B.still_spans([row | {"focus": False}], 3.0) == [row | {"focus": False}]


# ------------------------------------------------------------------------------------------------ tilt and fan


def test_tilt_is_identity_at_rest_and_eases():
    canvas = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)]
    assert np.allclose(F.tilt_corners(1.0, 8.0), canvas)
    assert F.tilt_corners(0.3, 0.0)[0][0] > 0  # still growing from ENTRY_SCALE
    start = F.tilt_corners(0.0, 8.0)
    # the near (left) edge is taller than the far one, and the plane sits inside the frame over its backdrop
    assert start[2][1] - start[0][1] > start[3][1] - start[1][1]
    assert all(0 < x < 1 and 0 < y < 1 for x, y in start)
    d0 = abs(F.tilt_corners(0.01, 8.0)[1][0] - start[1][0])
    dm = abs(F.tilt_corners(0.51, 8.0)[1][0] - F.tilt_corners(0.5, 8.0)[1][0])
    d1 = abs(F.tilt_corners(1.0, 8.0)[1][0] - F.tilt_corners(0.99, 8.0)[1][0])
    assert d0 < 0.05 * dm and d1 < 0.05 * dm


def test_flat_and_a_zero_degree_tilt_add_nothing():
    assert F.screen_entry("flat", 90, 30.0, 320, 180, 8.0, "a", "b") == ""
    assert F.screen_entry("tilt", 90, 30.0, 320, 180, 0.0, "a", "b") == ""
    assert F.screen_entry("tilt", 3, 30.0, 320, 180, 8.0, "a", "b") == ""


def _frames(graph: str, n: int, w: int, h: int, tmp: Path) -> np.ndarray:
    gf = tmp / "g.filter"
    gf.write_text(graph)
    src = f"testsrc2=s={w}x{h}:r=30:d={n / 30 + 0.2},format=yuv420p"
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", src, filter_script_flag(), str(gf), "-map", "[v]"]
        + ["-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)


@ffmpeg_only
@pytest.mark.parametrize("mode", ["tilt", "fan"])
def test_an_entry_renders_over_a_backdrop_then_the_flat_picture_untouched(tmp_path: Path, mode: str):
    n, w, h = 45, 320, 180
    flat = _frames("[0:v]null[v]", n, w, h, tmp_path)
    entry = F.screen_entry(mode, n, 30.0, w, h, 8.0, "m", "se")
    got = _frames(f"[0:v]null[m];{entry};[se]null[v]", n, w, h, tmp_path)
    E = F.entry_frames(mode, 30.0, n)
    assert len(got) == n and E >= 12
    assert np.array_equal(got[E:], flat[E:])
    assert not np.array_equal(got[0], flat[0])
    corners = got[0][[0, 0, -1, -1], [0, -1, 0, -1]]
    assert corners.max() > 8  # the blurred backdrop, not black


@ffmpeg_only
def test_the_rendered_focus_push_fills_the_frame_with_the_box(tmp_path: Path):
    from rushes.stages.broll import clip_filter

    W, H = 320, 180
    clip = tmp_path / "ui.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=c=0x202020:s=640x360:r=30:d=4"]
        + ["-vf", "drawbox=x=400:y=40:w=160:h=60:color=white:t=fill", "-c:v", "ffv1", str(clip)],
        check=True,
    )
    box = [400, 40, 160, 60]
    content = F.content_box((640, 360), None, "pad", (W, H))
    sp = _span(90) | {"file": str(clip)}
    foc = F.plan([{"t": 0.0, "box": box}], sp, 120, 30.0, content, BAND, CFG, (640, 360), None, "pad", (W, H))
    sp["picture"] = {"focus": foc}
    inputs, g = clip_filter(sp, 120, 30.0, "pad", W, H, "null", 0.2)
    gf = tmp_path / "f.filter"
    gf.write_text(g)
    cmd = ["ffmpeg", "-v", "error", "-nostdin"] + [a for i in inputs for a in i]
    raw = subprocess.run(
        cmd + [filter_script_flag(), str(gf), "-map", "[v]", "-frames:v", "90", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
        check=True,
    ).stdout
    fr = np.frombuffer(raw, np.uint8).reshape(-1, H, W)
    assert (fr[0] > 128).mean() == pytest.approx(160 * 60 / (640 * 360), abs=0.01)  # starts on the whole picture
    lit = fr[-1] > 128
    cols, rows = np.flatnonzero(lit.any(0)), np.flatnonzero(lit.any(1))
    assert (cols[-1] - cols[0] + 1) / W == pytest.approx(0.7, abs=0.03)
    assert (rows[-1] + 1) / H <= BAND[1]


@ffmpeg_only
def test_the_stage_plans_a_profile_focus_box_and_qa_reads_it(tmp_path: Path):
    from rushes.artifacts import read_artifact
    from rushes.cli import main
    from rushes.stages.broll import broll_gates

    from .test_broll_stage import _take

    take = _take(tmp_path, extra='focus = [400, 40, 160, 60]\nscreen = "tilt"')
    out = tmp_path / "out"
    args = ["run", str(take), "--profile", str(tmp_path / "br.toml"), "--hardware", "cpu", "--out", str(out)]
    assert main([*args, "--set", "cut.lead_in=0", "--set", "cut.tail=0", "--to", "broll"]) == 0
    doc = read_artifact(out / "work" / "broll.json", "broll")
    pic = doc["spans"][0]["picture"]
    assert pic["focus"]["source"] == "profile" and pic["focus"]["moves"] and pic["push"] is None
    assert pic["screen"]["mode"] == "tilt" and pic["screen"]["frames"] > 0
    assert doc["inserts"]["map"]["focus"] == [400, 40, 160, 60]
    gates, info = broll_gates(doc)
    assert gates["broll_focus_legible"] is True and info["broll_focus"][0]["settled"][0]["phone_px"] >= 180
