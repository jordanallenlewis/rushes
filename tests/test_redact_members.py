"""Redaction on every member of the take, not only the main rush: OCR samples the camera rush too, a redact box on
the camera is blurred in the picture-in-picture, and a missing OCR engine records failed coverage, never "clean"."""

from __future__ import annotations

import json
import subprocess

import numpy as np
import pytest

from rushes import redact as R
from rushes.artifacts import read_artifact
from rushes.stages import scan as scan_mod

from .conftest import has_ffmpeg
from .test_redact import FAKE_KEY, FakeOCR, H, W, ff, lap_var, make_scan_inputs, textured_clip


def _with_cam(ctx, main, cam) -> None:
    ctx.w("ingest.json").write_text(json.dumps({"main": str(main), "cam": str(cam), "duration": 8.0, "fps": 30.0}))


def test_scan_without_an_ocr_engine_records_failed_coverage(ctx_factory, monkeypatch):
    ctx = ctx_factory(**{"scan.ocr": True, "scan.secrets": True, "scan.pii": True, "scan.redact": True})
    make_scan_inputs(ctx)
    monkeypatch.setattr(scan_mod, "_ocr_engine", lambda: None)
    scan_mod.scan(ctx)
    cov = read_artifact(ctx.w("scan.json"), "scan")["coverage"]
    assert cov["ocr"] == {"main": "failed"} and cov["transcript"] == "complete"


def test_ocr_off_records_no_ocr_coverage(ctx_factory):
    ctx = ctx_factory(**{"scan.ocr": False, "scan.secrets": True, "scan.pii": True})
    make_scan_inputs(ctx)
    scan_mod.scan(ctx)
    assert read_artifact(ctx.w("scan.json"), "scan")["coverage"]["ocr"] == {"main": "off"}


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_manual_box_on_the_camera_rush_is_kept_for_the_camera(ctx_factory, tmp_path):
    ctx = ctx_factory(**{"scan.redact": True})
    make_scan_inputs(ctx, pieces=((0.0, 3.0),))
    _with_cam(ctx, tmp_path / "main.mkv", tmp_path / "cam.mkv")
    box = {"rush": "cam", "t0": 1.0, "t1": 2.0, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}
    (ctx.take / "edits.json").write_text(json.dumps({"redact": [box]}))
    scan_mod.scan(ctx)
    (b,) = read_artifact(ctx.w("redact.json"), "redact")["boxes"]
    assert b["rush"] == "cam" and (b["t0"], b["t1"]) == pytest.approx((1.0 - 1 / 30, 2.0 + 1 / 30))  # one frame more each side


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_ocr_samples_the_camera_rush_too(ctx_factory, monkeypatch, tmp_path):
    ctx = ctx_factory(**{"scan.ocr": True, "scan.secrets": True, "scan.pii": True, "scan.redact": True})
    main, cam = tmp_path / "main.mkv", tmp_path / "cam.mkv"
    for f in (main, cam):
        ff("-f", "lavfi", "-i", "color=c=gray:s=1280x720:r=30:d=4", "-c:v", "ffv1", f)
    make_scan_inputs(ctx, src=str(main), pieces=((0.0, 3.0),))
    _with_cam(ctx, main, cam)
    seen = []

    class OnlyOnCam(FakeOCR):
        def __call__(self, path):
            seen.append(path)
            return super().__call__(path) if "cam-" in path else type("R", (), {"txts": ["Settings"], "boxes": []})()

    monkeypatch.setattr(scan_mod, "_ocr_engine", lambda: OnlyOnCam())
    scan_mod.scan(ctx)
    boxes = read_artifact(ctx.w("redact.json"), "redact")["boxes"]
    assert boxes and {b["rush"] for b in boxes} == {"cam"}
    res = read_artifact(ctx.w("scan.json"), "scan")
    assert res["coverage"]["ocr"] == {"main": "sampled", "cam": "sampled"}
    assert FAKE_KEY not in json.dumps(res)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_camera_box_is_blurred_in_the_picture_in_picture(tmp_path):
    from rushes.hardware import mezzanine_encoder
    from rushes.render.compose import Source, WindowSources, compose_window
    from rushes.render.windows import split_windows

    main, cam = tmp_path / "main.mkv", tmp_path / "cam.mkv"
    ff("-f", "lavfi", "-i", f"color=c=gray:s={W}x{H}:r=30:d=1", "-c:v", "ffv1", main)
    textured_clip(cam, seconds=1)
    full = {"rush": "cam", "t0": 0.0, "t1": 1.0, "x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    pip = {"size": 0.5, "margin": 0.0, "corner": "top-left"}
    out = {}
    for name, boxes in (("plain", []), ("blur", [full])):
        pseudo = R.as_windows(boxes, W, H)
        (w,) = split_windows(1.0, 30, pseudo)
        S = WindowSources(
            30.0, "30", W, H, "yuv420p", [(0, Source(str(main), 0, 30))], {},
            cam=[(0, Source(str(cam), 0, 30))], pip=pip,
            redact={o["id"]: o for o in pseudo}, src_size=(W, H), cam_size=(W, H),
        )  # fmt: skip
        compose_window(w, S, None, mezzanine_encoder("ffv1", "yuv420p"), tmp_path / f"{name}.mkv")
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(tmp_path / f"{name}.mkv"), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
            capture_output=True, check=True,
        ).stdout  # fmt: skip
        out[name] = np.frombuffer(raw, np.uint8).reshape(H, W)
    pip_area = (slice(0, H // 2), slice(0, W // 2))
    assert lap_var(out["blur"][pip_area]) < 0.2 * lap_var(out["plain"][pip_area])
    assert np.array_equal(out["blur"][H // 2 + 4 :], out["plain"][H // 2 + 4 :])  # the main picture is untouched
