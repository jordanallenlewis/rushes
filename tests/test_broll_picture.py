"""B-roll pictures: black bars are filled, a still insert gets a slow push-in, and qa measures both on the master;
qa's tail_continuity catches a look that drops out on the master's last frames. Synthetic frames and media only."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from rushes import broll as B

ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
NO_BARS = {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0}


def _pillarbox(n: int = 10, h: int = 90, w: int = 160, side: int = 40) -> np.ndarray:
    rng = np.random.default_rng(1)
    f = np.zeros((n, h, w), np.uint8)
    f[:, :, side : w - side] = rng.integers(60, 220, (n, h, w - 2 * side), dtype=np.uint8)
    return f


def test_a_centred_pillarbox_is_found_on_both_sides():
    b = B.bar_shares(_pillarbox())
    assert b["left"] == pytest.approx(0.25) and b["right"] == pytest.approx(0.25)
    assert b["top"] == 0.0 and b["bottom"] == 0.0
    assert B.content_box(b) == pytest.approx((0.25, 0.0, 0.5, 1.0))


def test_a_chart_on_its_own_black_background_has_no_bars():
    f = np.zeros((6, 90, 160), np.uint8)
    f[:, 8:80, 20:150] = 200  # margins all round and off-centre: the chart's own background, not a fit's padding
    assert B.bar_shares(f) == NO_BARS


def _disc(h: int = 180, w: int = 172, r: int = 84) -> np.ndarray:
    y, x = np.mgrid[:h, :w]
    f = np.where((y - h / 2 + 0.5) ** 2 + (x - w / 2 + 0.5) ** 2 <= r * r, 150, 16).astype(np.uint8)
    return np.repeat(f[None], 6, axis=0)


def test_a_globe_with_its_black_sides_cut_away_is_not_a_letterbox():
    f = _disc()
    bars = B.bar_shares(f)
    assert bars["top"] > 0 and bars["bottom"] > 0  # what qa measured on the NASA sea-level globe
    assert B.straight_bars(f, bars) == NO_BARS


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("dark_side", [False, True])
def test_a_real_letterbox_keeps_its_bars_even_with_one_dark_side(turned, dark_side):
    f = np.full((6, 180, 172), 16, np.uint8)
    f[:, 12:-12] = 150
    if dark_side:
        f[:, 12:30, 40:] = 16  # a dark sky under the top bar
    if turned:
        f = f.swapaxes(1, 2)
    bars = B.bar_shares(f)
    assert sum(v > 0 for v in bars.values()) == 2
    assert B.straight_bars(f, bars) == bars


def test_a_crossfade_frame_does_not_hide_the_bars():
    f = _pillarbox(n=20)
    f[:3] = 120  # the first frames still mix the A-roll in
    assert B.bar_shares(f)["left"] == pytest.approx(0.25)


def test_motion_tells_a_still_from_a_moving_picture():
    still = np.full((40, 36, 64), 90, np.uint8)
    rng = np.random.default_rng(2)
    moving = rng.integers(0, 255, (40, 36, 64), dtype=np.uint8)
    assert B.motion(still, 30.0) == 0.0
    assert B.motion(moving, 30.0) > B.STATIC_MOTION


def test_picture_plan_fills_a_pillarbox_over_its_blur_and_pushes_a_still_in():
    bars = B.bar_shares(_pillarbox())
    p = B.picture_plan(bars, 2.0, 3.5, (1920, 1080), (1920, 1080), {"fit": "auto", "push_in": 1.06, "static_motion": 10.0})
    assert p["fit"] == "blur" and p["box"] == pytest.approx([0.25, 0.0, 0.5, 1.0])  # filling it would lose half
    assert p["still"] and p["push"] == [1.0, 1.06]
    short = B.picture_plan(NO_BARS, 2.0, 1.0, (1920, 1080), (1920, 1080), {"push_in": 1.06})
    assert short["fit"] is None and short["push"] == [1.0, pytest.approx(1.0 + B.PUSH_RATE)]  # never faster


def test_picture_plan_crops_a_thin_letterbox_to_fill_and_keeps_contain():
    bars = {"left": 0.0, "right": 0.0, "top": 0.05, "bottom": 0.05}
    p = B.picture_plan(bars, 30.0, 4.0, (1920, 1080), (1920, 1080), {"fit": "auto"})
    assert p["fit"] == "cover" and not p["still"] and p["push"] is None
    kept = B.picture_plan(bars, 30.0, 4.0, (1920, 1080), (1920, 1080), {"fit": "contain"})
    assert kept["fit"] is None and kept["box"] is None
    off = B.picture_plan(NO_BARS, 0.0, 4.0, (1920, 1080), (1920, 1080), {"push_in": 1.0})
    assert off["still"] and off["push"] is None


def test_still_spans_are_the_long_still_ones_without_a_push():
    shown = [
        {"id": "a", "seconds": 3.5, "still": True, "push": None},  # the review's globe: 3.5 s, no move
        {"id": "b", "seconds": 3.5, "still": True, "push": [1.0, 1.06]},
        {"id": "c", "seconds": 1.1, "still": True, "push": None},
        {"id": "d", "seconds": 9.0, "still": False, "push": None},
    ]
    assert [s["id"] for s in B.still_spans(shown, 3.0)] == ["a"]


def test_clip_filter_crops_to_the_picture_fills_and_pushes():
    from rushes.stages.broll import clip_filter

    sp = {
        "f0": 0,
        "f1": 90,
        "clip_f0": 0,
        "file": "x.mp4",
        "picture": {"fit": "blur", "box": [0.25, 0.0, 0.5, 1.0], "push": [1.0, 1.06]},
    }
    _, g = clip_filter(sp, 300, 30.0, "crop", 320, 180, "null", 0.2)
    assert "crop=w=floor(iw*0.5000/2)*2" in g and "boxblur" in g and "perspective=" in g
    _, plain = clip_filter({**sp, "picture": {}}, 300, 30.0, "crop", 320, 180, "null", 0.2)
    assert "boxblur" not in plain and "perspective=" not in plain


# ------------------------------------------------------------------------------------------------ qa on the master


def test_tail_jumps_flags_an_unplanned_step_and_skips_a_planned_one():
    from rushes.stages.qa import tail_jumps

    m = np.tile(np.array([108.0, 130.0, 124.0]), (31, 1))
    m[17:] = [116.6, 130.8, 124.3]  # the review's master: brighter and cooler for its last 14 frames
    got = tail_jumps(m, 1753, set(), 3.0, 1.5)
    assert [j["frame"] for j in got] == [1770] and got[0]["dY"] == pytest.approx(8.6)
    assert tail_jumps(m, 1753, {1769, 1770, 1771}, 3.0, 1.5) == []  # a cut or overlay edge there explains it
    m2 = np.tile(np.array([108.0, 130.0, 124.0]), (31, 1))
    m2[20:, 2] += 2.0  # a colour cast alone
    assert [j["frame"] for j in tail_jumps(m2, 0, set(), 3.0, 1.5)] == [20]


@ffmpeg_only
def test_yuv_means_reads_the_last_frames_and_gray_frames_reads_a_window(tmp_path: Path):
    from rushes.stages.qa import gray_frames, tail_jumps, yuv_means

    a, b, clip = tmp_path / "a.mp4", tmp_path / "b.mp4", tmp_path / "ab.mp4"
    for p, c, d in ((a, "0x606060", 2.0), (b, "0x909090", 0.5)):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={c}:s=160x90:r=30:d={d}",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", p], check=True)  # fmt: skip
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a, "-i", b, "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]",
                    "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", clip], check=True)  # fmt: skip
    m = yuv_means(clip, 1.2)
    assert len(m) >= 31
    first = 75 - len(m)
    assert [j["frame"] for j in tail_jumps(m, first, set(), 3.0, 1.5)] == [60]
    g = gray_frames(clip, 55, 10, 30.0, width=64)
    assert g.shape[0] == 10 and g[0].mean() < g[-1].mean()


@ffmpeg_only
def test_a_change_the_recording_makes_itself_is_no_tail_fault(tmp_path: Path):
    """A click in a screen recording opens another view in the last second: the edit shows it as recorded."""
    from types import SimpleNamespace

    from rushes.stages.qa import source_makes_jump, tail_continuity_gate

    def clip(name: str, first: float) -> Path:
        out = tmp_path / name
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x606060:s=160x90:r=30:d={first}",
                        "-f", "lavfi", "-i", "color=c=0x404040:s=160x90:r=30:d=0.5", "-filter_complex",
                        "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast",
                        "-pix_fmt", "yuv420p", out], check=True)  # fmt: skip
        return out

    master, source = clip("master.mp4", 2.0), clip("source.mp4", 5.0)  # the piece starts 3 s into the recording
    piece = {"rush": "main", "src0": 3.0, "src1": 5.5, "out0": 0.0, "out1": 2.5, "f0": 0, "f1": 75}
    arts = {"work/ingest.json": {"main": str(source), "fps": 30.0}}

    def qa_run():
        ctx = SimpleNamespace(w=lambda n: tmp_path / "work" / n, p=lambda k, d=None: d, outdir=tmp_path)
        return SimpleNamespace(ctx=ctx, Q={}, master=master, fps=30.0, edl={"pieces": [piece], "runtime": 2.5, "master_offset_s": 0.0},
                               master_json={}, gates={}, info={}, art=lambda path, *a: arts.get(path, {}))  # fmt: skip

    jump = {"frame": 60, "dY": -27.0, "dU": 0.0, "dV": 0.0}
    assert source_makes_jump(qa_run(), jump)
    assert not source_makes_jump(qa_run(), {**jump, "dY": 27.0})  # the other way: the edit's own
    assert not source_makes_jump(qa_run(), {**jump, "frame": 50})  # nothing happens there in the recording
    r = qa_run()
    tail_continuity_gate(r)
    assert r.gates["tail_continuity"] and r.info["tail_continuity"]["recorded"][0]["frame"] == 60
    arts["work/ingest.json"]["main"] = str(clip("steady.mp4", 20.0))
    r = qa_run()
    tail_continuity_gate(r)
    assert not r.gates["tail_continuity"]


@ffmpeg_only
@pytest.mark.parametrize("start", [0, 40, 130])
def test_a_clip_with_sound_is_measured_on_its_own_window(tmp_path, start):
    """FFmpeg fills the time before the window with copies of its first frame when the clip has a sound track."""
    from rushes.stages.broll import window_frames

    quiet, loud = tmp_path / "quiet.mp4", tmp_path / "loud.mp4"
    picture = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=128x72:rate=30:duration=6"]
    subprocess.run([*picture, "-c:v", "libx264", "-g", "30", str(quiet)], check=True)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(quiet), "-f", "lavfi", "-i", "sine=d=6", "-c:v", "copy", str(loud)], check=True
    )
    window = {"f0": 0, "f1": 19, "clip_f0": start}
    seen = [window_frames(window | {"file": str(f)}, 180, 30.0)[0] for f in (quiet, loud)]
    assert len(seen[1]) == 19 and np.array_equal(*seen)
