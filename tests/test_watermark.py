"""render.watermark: an opt-in brand mark in a corner of the delivered video (synthetic pictures only)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes.pipeline import StageFailed
from rushes.render.watermark import Mark, chain, from_ctx, skip_ranges

from .conftest import has_ffmpeg

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
W, H, FPS = 320, 180, 10


def _logo(tmp_path: Path, rgba=(255, 255, 255, 255)) -> Path:
    p = tmp_path / "logo.png"
    Image.new("RGBA", (40, 20), rgba).save(p)
    return p


def _frames(path: Path) -> np.ndarray:
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-pix_fmt", "gray", "-f", "rawvideo", "-"])
    return np.frombuffer(raw, np.uint8).reshape(-1, H, W)


def test_the_watermark_is_opt_in_and_falls_back_to_the_brand_logo(ctx_factory, tmp_path):
    logo = _logo(tmp_path)
    assert from_ctx(ctx_factory(**{"render.watermark": False, "brand_values.logo": str(logo)})) is None
    mark = from_ctx(ctx_factory(**{"render.watermark": True, "render.watermark_image": "", "brand_values.logo": str(logo)}))
    assert mark is not None and mark.image == logo and mark.corner == "top-right"
    with pytest.raises(StageFailed, match="no watermark image"):
        from_ctx(ctx_factory(**{"render.watermark": True, "render.watermark_image": "", "brand_values.logo": ""}))
    with pytest.raises(StageFailed, match="not found"):
        from_ctx(ctx_factory(**{"render.watermark": True, "render.watermark_image": str(tmp_path / "gone.png")}))


def test_a_new_watermark_image_re_renders(ctx_factory, tmp_path):
    from rushes.stages.render import _inputs

    logo = _logo(tmp_path)
    assert logo in _inputs(ctx_factory(**{"render.watermark": True, "render.watermark_image": str(logo)}))
    assert logo not in _inputs(ctx_factory(**{"render.watermark": False, "render.watermark_image": str(logo)}))


def test_the_mark_keeps_off_the_intro_and_outro_stings():
    parts = [(Path("intro.mkv"), 30), (Path("w0.mkv"), 100), (Path("outro.mkv"), 20)]
    assert skip_ranges(parts, [Path("intro.mkv"), Path("outro.mkv")], 10.0) == [(0.0, 3.0), (13.0, 15.0)]


@ffmpeg_only
def test_the_delivery_encode_draws_the_mark_in_its_corner_only_while_it_is_on(tmp_path):
    from rushes.hardware import EncoderChoice
    from rushes.render.compose import encode_delivery

    pic, wav, out = tmp_path / "p.mkv", tmp_path / "a.wav", tmp_path / "o.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={FPS}:d=2", "-c:v", "ffv1", pic],
        check=True,
    )
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "2", wav], check=True)
    mark = Mark(_logo(tmp_path), "top-right", size=0.25, opacity=1.0, start=0.5, end=1.6)
    enc = EncoderChoice.delivery("cpu", "libx264", 18)
    encode_delivery(pic, wav, enc, out, fps=FPS, frames=20, mark=chain(mark, W, H, skip=[(1.0, 1.2)]))
    y = _frames(out)
    corner = y[:, 10:20, W - 40 : W - 15].mean(axis=(1, 2))  # inside the mark's box (45 px wide, 6 px from the edges)
    other = y[:, H - 20 : H - 10, 10:30].mean(axis=(1, 2))  # the opposite corner never shows it
    assert corner[7] > 200 and corner[14] > 200  # on from 0.5 s to 1.6 s
    assert corner[2] < 30 and corner[11] < 30 and corner[18] < 30  # off before, over the skipped span and after
    assert other.max() < 30


@ffmpeg_only
def test_the_fast_path_draws_the_mark_at_its_opacity(tmp_path):
    from rushes.render.fastpath import video_graph
    from rushes.timeline import frame_pieces

    src = tmp_path / "s.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={FPS}:d=1", "-c:v", "ffv1", src],
        check=True,
    )
    plan = {"pre": [], "width": W, "height": H, "fit": "pad"}
    mark = Mark(_logo(tmp_path), "bottom-left", size=0.25, opacity=0.5)
    graph = video_graph(frame_pieces([(0, 1)], FPS), FPS, plan, None, None, False, mark=chain(mark, W, H))
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(src),
            "-filter_complex",
            graph,
            "-map",
            "[v]",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    y = np.frombuffer(raw, np.uint8).reshape(-1, H, W)
    box = y[:, H - 15 : H - 10, 10:40].mean(axis=(1, 2))
    assert ((box > 100) & (box < 160)).all(), box  # white at half opacity over black, on every frame
    assert y[:, 10:20, W - 40 : W - 15].max() < 30


@ffmpeg_only
def test_a_mark_is_kept_off_more_parts_than_ffmpeg_multiplies_at_once(tmp_path):
    """ffmpeg refuses an expression of more than 100 terms: 150 parts of a tenth of a second without the mark."""
    mark = Mark(_logo(tmp_path), "top-right", size=0.25, opacity=1.0)
    graph = f"[0:v]null[wm_in];{chain(mark, W, H, [(k / 5, k / 5 + 0.1) for k in range(150)])};[wm_out]format=gray"
    src = ["-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r=10:d=30"]
    raw = subprocess.check_output(["ffmpeg", "-v", "error", *src, "-filter_complex", graph, "-f", "rawvideo", "-"])
    corner = np.frombuffer(raw, np.uint8).reshape(-1, H, W)[:, 10:20, W - 40 : W - 15].mean(axis=(1, 2))
    assert (corner > 200).tolist() == [k % 2 == 1 for k in range(300)]
