"""skin.work_height and thumbnails.work_height (issue 361): per-frame work on a copy at most that many lines tall,
output at the source's full resolution, and 0 (the default) exactly today's path."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes.artifacts import read_artifact
from rushes.media import count_frames, probe, video_stream
from rushes.picture.skin import (
    face_width,
    mask_resize,
    retouch_layer_prepare,
    retouch_layer_render,
    retouch_layer_resolve,
    retouch_layer_upscale,
    rgb_out_filter,
    skin_mask,
)
from rushes.pipeline import load_stages, run_stage

from .conftest import has_ffmpeg
from .test_skin import SIZE, FakeLandmarker, _ctx, _face, _landmarks, _yuv

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


@pytest.fixture(autouse=True)
def user_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "usercache"))


# ------------------------------------------------------------------------------------------------- skin: the image path
def _retouch_at_work_height(big: np.ndarray, work_height: int, strength: float = 0.5):
    """What the skin stage does per frame with ``skin.work_height``: landmarks, mask and retouch on the downscaled
    copy, then the change and the mask resized back and rendered on the full-resolution frame."""
    from rushes.stages.skin import _downscale, work_shape

    H, W = big.shape[:2]
    shape = work_shape((W, H), work_height)
    assert shape is not None
    small = _downscale(big, shape)
    lm = _landmarks() * (shape[0] / SIZE)
    mask = skin_mask(small, lm, None, None)
    prepared = retouch_layer_prepare(small, mask, face_width(lm), strength, 0.7)
    resolved, _ = retouch_layer_resolve(prepared)
    full_mask = mask_resize(mask, (H, W))
    out, layer, box = retouch_layer_render(retouch_layer_upscale(resolved, big, full_mask))
    return small, retouch_layer_render(resolved)[0], full_mask, out, layer, box


def test_work_shape_is_none_unless_the_source_is_taller():
    from rushes.stages.skin import work_shape

    assert work_shape((3840, 2160), 0) is None
    assert work_shape((1920, 1080), 1080) is None  # no taller than the key: the frame itself, as without it
    assert work_shape((3840, 2160), 1080) == (1080, 1920)
    assert work_shape((2160, 3840), 1080) == (1080, 608)  # portrait: the height is what is capped


def test_a_2160_line_frame_retouched_at_1080_lines_is_written_at_2160_with_the_change_applied():
    big = np.repeat(np.repeat(_face(), 9, 0), 9, 1)  # 2160 x 2160, the synthetic face nine times larger
    small, small_out, full_mask, out, layer, box = _retouch_at_work_height(big, 1080)
    assert small.shape == (1080, 1080, 3)
    assert out.shape == big.shape and out.dtype == big.dtype
    assert layer is not None and layer.shape[:2] == (box[3] - box[1], box[2] - box[0])
    on = full_mask.max(-1) > 0
    assert np.array_equal(out[~on], big[~on])  # nothing outside the full-resolution mask changes
    skin = full_mask.max(-1) >= 0.5
    change = np.abs(out.astype(np.float32) - big)[skin].mean()
    assert change > 0.05  # the retouch reached the full-resolution frame
    # ... and it is the change made at the work resolution, not a different one
    small_skin = mask_resize(full_mask, small.shape[:2]).max(-1) >= 0.5
    small_change = np.abs(small_out.astype(np.float32) - small)[small_skin].mean()
    assert abs(change - small_change) < 0.25 * small_change
    # the red blotch on the cheek is evened at full resolution as well
    cx, cy = (SIZE / 2 + 0.25 * 120.0) * 9, (SIZE / 2 + 10 + 0.1 * 120.0) * 9
    yy, xx = np.mgrid[0 : big.shape[0], 0 : big.shape[1]]
    core = (xx - cx) ** 2 + (yy - cy) ** 2 <= (2 * 9) ** 2
    red = lambda im: float((im[..., 0].astype(np.float64) - im[..., 1])[core].mean())  # noqa: E731
    assert red(out) < red(big) - 1.0


def test_zero_strength_at_work_height_leaves_the_full_frame_untouched():
    big = np.repeat(np.repeat(_face(), 4, 0), 4, 1)
    *_, out, layer, _box = _retouch_at_work_height(big, 480, strength=0.0)
    assert layer is None and np.array_equal(out, big)


# ------------------------------------------------------------------------------------------------- skin: the stage
def _scaled_face_clip(path: Path, n: int, k: int) -> Path:
    """The synthetic face clip at ``k`` times SIZE (each pixel a k x k block), lossless."""
    frames = b"".join(np.repeat(np.repeat(_face(seed=i), k, 0), k, 1).tobytes() for i in range(n))
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{SIZE * k}x{SIZE * k}"]
    cmd += ["-r", "30", "-i", "-", "-vf", rgb_out_filter("bt709", "tv", "yuv420p"), "-c:v", "ffv1", "-colorspace", "bt709"]
    subprocess.run([*cmd, str(path)], input=frames, check=True, capture_output=True)
    return path


class WidthLandmarker(FakeLandmarker):
    widths: list[int] = []

    def detect(self, rgb: np.ndarray, ts_ms: int) -> np.ndarray | None:
        WidthLandmarker.widths.append(int(rgb.shape[1]))
        return super().detect(rgb, ts_ms)


@pytest.fixture
def width_models(monkeypatch):
    import rushes.stages.skin as mod

    WidthLandmarker.widths = []
    monkeypatch.setattr(mod, "open_models", lambda ctx: (WidthLandmarker, None, {"landmarker": "fake", "segmenter": None}))


@ffmpeg_only
def test_skin_stage_works_at_work_height_and_writes_the_source_size(ctx_factory, tmp_path, width_models):
    main = _scaled_face_clip(tmp_path / "take.mkv", 12, 2)  # 480 lines
    ctx, _ = _ctx(ctx_factory, main, 0.4, [(0.0, 0.4)], **{"skin.work_height": SIZE})
    assert run_stage(ctx, load_stages()["skin"])
    assert WidthLandmarker.widths and set(WidthLandmarker.widths) == {SIZE}  # landmarks on the 240-line copy
    doc = read_artifact(ctx.w("skin.json"), "skin")
    assert doc["params"]["work_height"] == SIZE
    rec = doc["pieces"]["0000"]
    out = ctx.w("skin") / "0000.mkv"
    vs = video_stream(probe(out))
    assert (int(vs["width"]), int(vs["height"])) == (2 * SIZE, 2 * SIZE) and count_frames(out) == 12
    assert rec["face_frames"] == 12
    assert 0 < rec["change_mean"] <= 1.0 / 255 and rec["texture"] >= 0.98
    assert rec["shimmer"] <= 0.25 / 255 and rec["outside_changed"] == 0


@ffmpeg_only
def test_skin_work_height_not_below_the_source_is_byte_identical_to_zero(ctx_factory, tmp_path, width_models):
    import shutil

    main = _scaled_face_clip(tmp_path / "take.mkv", 12, 1)
    ctx, _ = _ctx(ctx_factory, main, 0.4, [(0.0, 0.4)], **{"skin.work_height": 0})
    assert run_stage(ctx, load_stages()["skin"])
    today = _yuv(ctx.w("skin") / "0000.mkv", 0, 12)
    params = read_artifact(ctx.w("skin.json"), "skin")["params"]
    assert "work_height" not in params
    shutil.rmtree(ctx.outdir)
    ctx, _ = _ctx(ctx_factory, main, 0.4, [(0.0, 0.4)], **{"skin.work_height": SIZE})  # == the source's height
    assert run_stage(ctx, load_stages()["skin"])
    doc = read_artifact(ctx.w("skin.json"), "skin")
    assert doc["params"] == params  # same params, so the same range-cache key
    assert np.array_equal(_yuv(ctx.w("skin") / "0000.mkv", 0, 12), today)


# ------------------------------------------------------------------------------------------------- thumbnails
def _tall_clip(tmp_path: Path) -> Path:
    clip = tmp_path / "tall.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=160x480:rate=10:duration=4"]
        + ["-c:v", "libx264", "-pix_fmt", "yuv420p", clip],
        check=True,
    )
    return clip


def test_scale_filter_is_unchanged_without_work_height():
    from rushes.thumbs.pick import scale_filter

    assert scale_filter(960) == scale_filter(960, 0) == "scale='min(960,iw)':-2"


@ffmpeg_only
def test_candidate_decode_is_capped_at_work_height(tmp_path):
    from rushes.thumbs.pick import grab_many, grab_rgb

    clip = _tall_clip(tmp_path)
    assert grab_rgb(clip, 1.0).shape[:2] == (480, 160)
    capped = grab_rgb(clip, 1.0, work_height=240)
    assert capped.shape[0] <= 240 and capped.shape[1] == 80
    frames = [rgb for _t, rgb in grab_many(clip, [0.5, 1.5, 2.5], work_height=240)]
    assert len(frames) == 3 and all(f.shape == capped.shape for f in frames)
    assert all(f.shape[0] == 480 for _t, f in grab_many(clip, [0.5, 1.5, 2.5]))


@ffmpeg_only
def test_kept_candidates_are_extracted_again_at_full_resolution(tmp_path, monkeypatch):
    from rushes.stages import thumbnails as stage

    clip = _tall_clip(tmp_path)
    heights: list[int] = []
    real = stage._grab

    def grab(src, at, dst, exposure="", work_height=0):  # noqa: ANN001, ANN202
        path = real(src, at, dst, exposure, work_height)
        heights.append(Image.open(path).height)
        return path

    monkeypatch.setattr(stage, "_grab", grab)
    rows = [{"t": t, "expression_distinct": True} for t in (0.5, 2.0, 3.5)]
    picked = stage._distinct_frames(rows, clip, tmp_path, 3, 1, "", 240)
    assert [row["t"] for row in picked] == [0.5, 2.0, 3.5]
    assert all(Image.open(row["path"]).size == (160, 480) for row in picked)  # the composite gets every pixel
    assert sorted(set(heights)) == [180, 480]  # the distinctness check read a 180-line copy
    heights.clear()
    stage._distinct_frames(rows, clip, tmp_path, 3, 0, "", 240)
    assert set(heights) == {480}  # nothing to compare: no copy is made
