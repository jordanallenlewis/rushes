"""Paint out a transient on-screen element from a clean frame (#483): an edits.json ``redact`` box with ``patch``
takes its pixels from the nearest frame where that region is clean, and is refused where the area around it moved."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from rushes import patch as P
from rushes import redact as R
from rushes.artifacts import read_artifact
from rushes.stages import scan as scan_mod

from .conftest import atomic_ffmpeg, has_ffmpeg
from .test_redact import H, W, make_scan_inputs

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
TIP = (100, 60, 120, 40)  # x, y, w, h of the tooltip, px
BOX = {"x": TIP[0] / W, "y": TIP[1] / H, "w": TIP[2] / W, "h": TIP[3] / H}


def _page(shift: int = 0) -> np.ndarray:
    """A detailed screen page (noise stands in for text), ``shift`` px scrolled up."""
    rng = np.random.default_rng(3)
    page = rng.integers(40, 216, (H + 200, W, 3), dtype=np.uint8)
    return page[shift : shift + H]


def _clip(dst: Path, scroll: bool = False, seconds: int = 3, fps: int = 30) -> None:
    """The page, with a white tooltip over it from 1.0 to 2.0 s; with ``scroll`` the page scrolls 1 px a frame."""
    frames = []
    for n in range(seconds * fps):
        f = _page(n if scroll else 0).copy()
        if fps <= n < 2 * fps:
            x, y, w, h = TIP
            f[y : y + h, x : x + w] = 255
        frames.append(f.tobytes())
    cmd = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-"]
    atomic_ffmpeg(dst, *cmd, "-c:v", "ffv1", "-pix_fmt", "rgb24", input=b"".join(frames))


def _gray(path: Path, t: float) -> np.ndarray:
    raw = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{t:.3f}",
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(H, W)


def test_the_nearest_clean_frame_is_found_and_a_moved_surround_is_refused():
    still = {t: _page() for t in np.arange(0, 3.01, 0.25).round(2)}
    mask = np.pad(np.ones((TIP[3], TIP[2]), bool), ((TIP[1], H - TIP[1] - TIP[3]), (TIP[0], W - TIP[0] - TIP[2])))
    tip = lambda f: np.where(mask[..., None], 255, f)  # noqa: E731
    frames = {t: (tip(f) if 1.0 <= t < 2.0 else f).mean(axis=2).astype(np.uint8) for t, f in still.items()}
    got = P.find_clean(lambda t: frames.get(round(t, 2)), BOX, 1.0, 2.0, 0.0, 3.0)
    assert got["ok"] and got["src_t"] == 0.75 and "clean" in got["reason"]  # the nearest frame before the span
    scrolled = {
        t: (tip(_page(int(t * 30))) if 1.0 <= t < 2.0 else _page(int(t * 30))).mean(axis=2).astype(np.uint8) for t in still
    }
    got = P.find_clean(lambda t: scrolled.get(round(t, 2)), BOX, 1.0, 2.0, 0.0, 3.0)
    assert not got["ok"] and "moved" in got["reason"]
    same = {t: f.mean(axis=2).astype(np.uint8) for t, f in still.items()}  # nothing to paint out: no frame differs
    got = P.find_clean(lambda t: same.get(round(t, 2)), BOX, 1.0, 2.0, 0.0, 3.0)
    assert not got["ok"] and "no frame" in got["reason"]


@ffmpeg_only
def test_a_patch_box_paints_the_tooltip_out_from_the_clean_frame(ctx_factory, tmp_path):
    ctx = ctx_factory(**{"scan.redact": True})
    src = tmp_path / "main.mkv"
    _clip(src)
    make_scan_inputs(ctx, src=str(src), pieces=((0.0, 3.0),))
    (ctx.take / "edits.json").write_text(json.dumps({"redact": [{"rush": "main", "t0": 1.0, "t1": 2.0, **BOX, "patch": True}]}))
    scan_mod.scan(ctx)
    (b,) = read_artifact(ctx.w("redact.json"), "redact")["boxes"]
    assert b["patch"]["src_t"] == 0.75 and Path(b["patch"]["file"]).is_file()

    from rushes.hardware import mezzanine_encoder
    from rushes.render.compose import Source, WindowSources, compose_window
    from rushes.render.windows import split_windows

    pseudo = R.as_windows([b], W, H)
    (w,) = [w for w in split_windows(3.0, 30, pseudo) if w.overlays]
    S = WindowSources(
        30.0, "30", W, H, "yuv420p", [(0, Source(str(src), 0, 90))], {}, redact={o["id"]: o for o in pseudo}, src_size=(W, H)
    )
    dst = tmp_path / "w.mkv"
    compose_window(w, S, None, mezzanine_encoder("ffv1", "yuv420p"), dst)
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(dst), "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True
    ).stdout
    got = np.frombuffer(raw, np.uint8).reshape(-1, H, W).astype(int)
    clean = _gray(src, 0.5).astype(int)
    x, y, bw, bh = TIP
    assert np.abs(got[:, y : y + bh, x : x + bw] - clean[y : y + bh, x : x + bw]).mean() < 4  # the page shows again
    assert (got[:, y : y + bh, x : x + bw] > 250).mean() < 0.01  # no tooltip left
    assert np.abs(got[:, :, :90] - clean[:, :90]).mean() < 4  # elsewhere: untouched


@ffmpeg_only
def test_a_patch_over_a_scrolling_page_is_refused_and_the_box_is_blurred(ctx_factory, tmp_path):
    ctx = ctx_factory(**{"scan.redact": True})
    src = tmp_path / "main.mkv"
    _clip(src, scroll=True)
    make_scan_inputs(ctx, src=str(src), pieces=((0.0, 3.0),))
    (ctx.take / "edits.json").write_text(json.dumps({"redact": [{"rush": "main", "t0": 1.0, "t1": 2.0, **BOX, "patch": True}]}))
    scan_mod.scan(ctx)
    (b,) = read_artifact(ctx.w("redact.json"), "redact")["boxes"]
    assert "patch" not in b and "moved" in b["patch_refused"]  # never a seam: the box is blurred as before
