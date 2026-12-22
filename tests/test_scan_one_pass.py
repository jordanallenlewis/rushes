"""#387: the scan decodes all OCR samples of a rush in one ffmpeg pass, each the very frame a seek to the sample
would give, and OCRs each sampled frame once."""

from __future__ import annotations

import subprocess

import numpy as np
import pytest
from PIL import Image

from rushes.artifacts import read_artifact, write_artifact
from rushes.stages import scan as scan_mod
from tests.test_redact import ff, has_ffmpeg, make_scan_inputs

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


def _ffmpeg_calls(monkeypatch) -> list[list[str]]:
    calls: list[list[str]] = []
    base = subprocess.Popen

    class Counting(base):  # type: ignore[misc, valid-type]
        def __init__(self, args, *a, **k):
            if args and str(args[0]).endswith("ffmpeg") and "-version" not in args:  # a cached version probe
                calls.append([str(x) for x in args])
            super().__init__(args, *a, **k)

    monkeypatch.setattr(subprocess, "Popen", Counting)
    return calls


def _seek_frame(src, t: float, frame: float, dst) -> np.ndarray:
    """What the per-sample decode the pass replaced read: a seek to half a frame before ``t``, one frame."""
    seek = max(0.0, t - frame / 2)
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{seek:.6f}", "-i", str(src), "-frames:v", "1"]
    subprocess.run([*cmd, "-vf", f"scale={scan_mod.OCR_WIDTH}:-2", str(dst)], check=True)
    with Image.open(dst) as im:
        return np.asarray(im.convert("RGB"))


@pytest.mark.parametrize("suffix", [".mkv", ".mp4"])
def test_one_ffmpeg_pass_per_rush_reads_the_same_frames(ctx_factory, monkeypatch, tmp_path, suffix):
    ctx = ctx_factory(**{"scan.ocr": True, "scan.ocr_step": 0.25, "scan.ocr_scene": 0})
    src = tmp_path / f"main{suffix}"
    codec = ["-c:v", "libx264", "-g", "15"] if suffix == ".mp4" else ["-c:v", "ffv1"]
    ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=4", *codec, src)
    make_scan_inputs(ctx, src=str(src), pieces=((0.0, 1.0), (1.5, 2.9), (3.2, 3.9)))
    edl = read_artifact(ctx.w("edl.json"), "edl")
    seen: list[str] = []
    monkeypatch.setattr(scan_mod, "_ocr_engine", lambda: lambda path: seen.append(path))
    calls = _ffmpeg_calls(monkeypatch)
    hits, coverage = scan_mod.ocr_frames(ctx, edl)
    assert coverage == {"main": "sampled"} and not hits
    frame = 1 / 30
    samples = [t for p in edl["pieces"] for t in scan_mod.sample_times(p["src0"], p["src1"], 0.25, frame)]
    assert len(samples) > 12 and len(calls) == 1, [c[:8] for c in calls]  # one decode for every sample
    assert len(seen) == len(samples) == len(set(seen))  # OCR once per sampled frame
    monkeypatch.undo()
    for k, (path, t) in enumerate(zip(sorted(seen), sorted(samples), strict=True)):
        with Image.open(path) as im:
            got = np.asarray(im.convert("RGB"))
        assert np.array_equal(got, _seek_frame(src, t, frame, tmp_path / f"ref{k}.png")), t


@pytest.mark.parametrize("step", [1, 3])
def test_moves_reuses_scan_samples_after_a_recut(ctx_factory, monkeypatch, tmp_path, step):
    from types import SimpleNamespace

    from rushes.stages import moves

    from .test_moves_one_pass import _seek_frame as seek_screen_frame  # that module imports this one

    ctx = ctx_factory(**{"scan.ocr": True, "scan.ocr_step": step, "scan.ocr_scene": 0, "screen.source": "screen"})
    src = tmp_path / "screen.mkv"
    ff("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=5:d=8", "-c:v", "ffv1", src)
    make_scan_inputs(ctx, src=str(src), pieces=((0, 8),))
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["fps"] = 5
    seen, extra, votes, images = [], [], [], []
    expected = [seek_screen_frame(src, t, (1280, 720), True) for t in (1, 3, 5, 7)]

    def read(path):
        seen.append(path)
        if "3.000.png" in path:
            return SimpleNamespace(txts=["Settings"], boxes=[[[40, 40], [120, 40], [120, 60], [40, 60]]])
        return None

    monkeypatch.setattr(scan_mod, "_ocr_engine", lambda: read)
    monkeypatch.setattr(moves, "ocr_boxes", lambda im: (extra.append(im.size) or [], "tesseract"))
    detect = moves.median_chrome_bounds

    def record(ims, boxes):
        images.extend(ims)
        votes.extend(boxes)
        return detect(ims, boxes)

    monkeypatch.setattr(moves, "median_chrome_bounds", record)
    calls = _ffmpeg_calls(monkeypatch)
    assert scan_mod.ocr_frames(ctx, edl) == ([], {"main": "sampled"})
    assert len(calls) == 1 and len(seen) == len(scan_mod.sample_times(0, 8, step, 0.2))
    calls.clear()
    make_scan_inputs(ctx, src=str(src), pieces=((0, 2), (2, 4), (4, 6), (6, 8)))
    edl = read_artifact(ctx.w("edl.json"), "edl")
    doc, *_ = moves.screen_plan(ctx, {"main": str(src)}, edl, {}, [], 1.0, (1280, 720), 30)
    assert len(calls) == (0 if step == 1 else 1)
    assert extra == [(960, 540)] * (0 if step == 1 else 3)
    for got, reference in zip(images, expected, strict=True):
        np.testing.assert_array_equal(np.asarray(got), np.asarray(reference))
    assert votes == [[], [{"text": "Settings", "box": [30, 30, 60, 15]}], [], []]
    assert doc["ocr_engine"] == ("rapidocr" if step == 1 else "mixed")
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    write_artifact(ctx.w("screen.json"), "screen", doc)


def test_auto_classification_and_framing_share_a_pass(ctx_factory, monkeypatch, tmp_path):
    from rushes.stages import moves

    from .test_moves_one_pass import _seek_frame as seek_screen_frame  # that module imports this one

    ctx = ctx_factory()
    src = tmp_path / "auto.mkv"
    ff("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=5:d=10", "-c:v", "ffv1", src)
    make_scan_inputs(ctx, src=str(src), pieces=((0, 2), (2, 10)))
    edl = read_artifact(ctx.w("edl.json"), "edl")
    expected = [seek_screen_frame(src, t, (1280, 720), True) for t in (1, 3, 7)]
    native, proxies = [], []
    monkeypatch.setattr(moves, "screen_evidence", lambda a, b: native.append((a.size, b.size)) or {"screen": True})
    monkeypatch.setattr(moves, "ocr_boxes", lambda im: (proxies.append(im) or [], "tesseract"))
    calls = _ffmpeg_calls(monkeypatch)
    moves.screen_plan(ctx, {"main": str(src)}, edl, {}, [], 1.0, (1280, 720), 30)
    assert native == [((1280, 720), (1280, 720))] * 2
    for got, reference in zip(proxies, expected, strict=True):
        np.testing.assert_array_equal(np.asarray(got), np.asarray(reference))
    assert len(calls) == 1


def test_repeated_frames_keep_each_privacy_window(ctx_factory, monkeypatch, tmp_path):
    from tests.test_redact import FAKE_KEY, FakeOCR

    ctx = ctx_factory(**{"scan.ocr": True, "scan.ocr_scene": 0, "scan.secrets": True})
    src = tmp_path / "repeat.mkv"
    ff("-f", "lavfi", "-i", "color=s=320x180:r=30:d=3", "-c:v", "ffv1", src)
    make_scan_inputs(ctx, src=str(src), pieces=((0, 1), (0, 2)))
    edl = read_artifact(ctx.w("edl.json"), "edl")
    seen = []
    monkeypatch.setattr(scan_mod, "_ocr_engine", lambda: lambda path: seen.append(path) or FakeOCR()(path))
    hits, coverage = scan_mod.ocr_frames(ctx, edl)
    assert coverage == {"main": "sampled"}
    assert len(seen) == 3
    assert {tuple(h["span"]) for h in hits if h["src_t"] == 0} == {(-3, 0.967), (-3, 1.967)}
    assert FAKE_KEY not in ctx.w("scan_frames/main.json").read_text()
