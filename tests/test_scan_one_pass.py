"""#387: the scan decodes all OCR samples of a rush in one ffmpeg pass, each the very frame a seek to the sample
would give, and OCRs each sampled frame once."""

from __future__ import annotations

import subprocess

import numpy as np
import pytest
from PIL import Image

from rushes.artifacts import read_artifact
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
