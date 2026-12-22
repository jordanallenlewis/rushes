"""#387: the moves stage decodes the frames it samples from a rush in one ffmpeg pass per purpose (the screen/camera
classification, the screen targets, the joins), not one ffmpeg per frame, and reads the very frames a seek gave."""

from __future__ import annotations

import subprocess

import numpy as np
import pytest
from PIL import Image

from rushes.stages import moves
from tests.test_redact import ff, has_ffmpeg
from tests.test_scan_one_pass import _ffmpeg_calls

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


def _rush(tmp_path, suffix=".mp4", size="640x360"):
    src = tmp_path / f"main{suffix}"
    codec = ["-c:v", "libx264", "-g", "15", "-pix_fmt", "yuv420p"] if suffix == ".mp4" else ["-c:v", "ffv1"]
    ff("-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d=6", *codec, src)
    return src


def _seek_frame(path, t, size, proxy):
    """What the per-sample decode the pass replaced read: a seek to ``t``, one frame, as RGB (None past the end)."""
    w, h = size
    vf = []
    if proxy:
        w, h = min(moves.SCREEN_SAMPLE_W, w), max(2, round(h * min(moves.SCREEN_SAMPLE_W, w) / w / 2) * 2)
        vf = ["-vf", f"scale={w}:{h}:flags=area"]
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t):.6f}", "-i", str(path), "-map", "0:v:0", "-an", *vf]
    raw = subprocess.run([*cmd, "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True).stdout
    return Image.frombytes("RGB", (w, h), raw) if len(raw) == w * h * 3 else None


def _pieces(cuts):
    return [
        {"src0": a, "src1": b, "out0": a, "out1": b, "f0": round(a * 30), "f1": round(b * 30), "rush": "main"} for a, b in cuts
    ]


@pytest.mark.parametrize("proxy", [False, True])
@pytest.mark.parametrize("suffix", [".mp4", ".mkv"])
def test_one_pass_reads_the_frames_one_seek_per_frame_read(tmp_path, proxy, suffix):
    src = _rush(tmp_path, suffix, "1280x720")
    times = [0.0, 0.2, 0.2, 1.033, 2.5, 4.0, 5.9, 7.5]  # a repeat, a time between frames, one past the end
    want = [_seek_frame(src, t, (1280, 720), proxy) for t in times]
    with pytest.MonkeyPatch.context() as mp:
        calls = _ffmpeg_calls(mp)
        got = list(moves._screen_frames(src, times, (1280, 720), tmp_path / "frames", proxy))
    assert len(calls) == 1  # every frame from one decode
    assert want[-1] is None and got[-1] is None
    for t, a, b in zip(times[:-1], want[:-1], got[:-1], strict=True):
        assert a.size == b.size and np.array_equal(np.asarray(a), np.asarray(b)), t
    assert not list((tmp_path / "frames").glob("*.png"))  # the decoded files are gone once read


def test_screen_plan_decodes_once_to_classify_and_once_for_the_targets(ctx_factory, monkeypatch, tmp_path):
    ctx = ctx_factory()
    src = _rush(tmp_path)
    monkeypatch.setattr(moves, "ocr_boxes", lambda _f: ([], "heuristic"))
    calls = _ffmpeg_calls(monkeypatch)
    edl = {"pieces": _pieces([(0.0, 1.2), (1.5, 2.6), (3.0, 4.1), (4.4, 5.8)]), "out_fps": 30}
    analysis = {"rushes": {"main": {"faces": []}}}
    doc, _moves, screens = moves.screen_plan(ctx, {"main": str(src)}, edl, analysis, [], 1.0, (640, 360), 30)
    assert len(doc["decisions"]) == 4 and all(d["reason"] == "measured" for d in doc["decisions"])
    assert screens and len(calls) <= 2, [c[:8] for c in calls]  # was two per piece, then one per target


def test_join_motion_decodes_every_join_in_one_pass(monkeypatch, tmp_path):
    src = _rush(tmp_path)
    calls = _ffmpeg_calls(monkeypatch)
    got = moves.join_motion({"main": str(src)}, _pieces([(0.0, 1.2), (1.5, 2.6), (3.0, 4.1)]), 30.0, (640, 360), set())
    assert set(got) == {1, 2} and len(calls) == 1
