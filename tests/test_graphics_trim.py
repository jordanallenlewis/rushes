"""The trim that takes blank frames off a rendered card: every length keeps its exact frame count."""

import subprocess

import pytest

from rushes.media import count_frames
from rushes.stages.graphics import _blank_head, _trim_clip

ENC = ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le"]


def _clip(path, frames, rate, vf="null"):
    src = f"testsrc=s=64x64:r={rate}"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-vf", vf, "-frames:v", str(frames), *ENC, path], check=True
    )
    return path


@pytest.mark.parametrize("rate,fps", [("30000/1001", 30000 / 1001), ("30", 30.0), ("25", 25.0), ("24000/1001", 24000 / 1001)])
@pytest.mark.parametrize("frames", [29, 35, 60, 95])
def test_a_trimmed_card_keeps_every_other_frame(tmp_path, rate, fps, frames):
    # 95 frames at 29.97 less 4 read as 90: the container ended where its last frame starts
    clip = _clip(tmp_path / "c.mov", frames, rate)
    assert _trim_clip(clip, 4, 0, frames, fps) == count_frames(clip) == frames - 4
    assert _trim_clip(clip, 0, 3, frames - 4, fps) == count_frames(clip) == frames - 7


def _decoded(path) -> list[bytes]:
    """Every frame as ffmpeg decodes it, at ProRes 4444's own depth (12-bit 4:4:4 with alpha)."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "yuva444p12le", "-"],
        capture_output=True,
        check=True,
    ).stdout
    size = 64 * 64 * 4 * 2
    return [raw[i : i + size] for i in range(0, len(raw), size)]


def test_a_trim_adds_no_generation_the_kept_frames_are_bit_exact(tmp_path):
    """#386: the stage's own passes on a rendered card are lossless; the engine's render is its only lossy encode."""
    clip = _clip(tmp_path / "c.mov", 40, "30")
    before = _decoded(clip)
    assert _trim_clip(clip, 4, 3, 40, 30.0) == 33
    assert _decoded(clip) == before[4:37]
    assert _trim_clip(clip, 2, 0, 33, 30.0) == 31  # a second pass on the lossless clip: still exact
    assert _decoded(clip) == before[6:37]


def test_the_backdrop_pass_is_lossless_and_a_trim_after_it_keeps_its_frames(tmp_path):
    from rushes.media import probe, video_stream
    from rushes.stages.graphics import _over_backdrop

    clip = _clip(tmp_path / "c.mov", 30, "30", "format=yuva444p10le,colorchannelmixer=aa=0.5")
    loop = _clip(tmp_path / "loop.mov", 10, "30", "hue=h=90")
    _over_backdrop(clip, loop, 30, 30.0, 64, 64)
    assert video_stream(probe(clip))["codec_name"] == "ffv1" and count_frames(clip) == 30
    composited = _decoded(clip)
    assert _trim_clip(clip, 5, 0, 30, 30.0) == 25
    assert _decoded(clip) == composited[5:]


def test_conform_pads_without_touching_the_rendered_frames(tmp_path):
    from rushes.engines.graphics import conform

    clip = _clip(tmp_path / "c.mov", 29, "30", "format=yuva444p10le")
    before = _decoded(clip)
    assert conform(clip, 30, 30.0) == 29 and count_frames(clip) == 30
    after = _decoded(clip)
    assert after[:29] == before  # no lossy generation, and no 8-bit round trip
    alpha = after[29][3 * 64 * 64 * 2 :]
    assert alpha == bytes(len(alpha))  # the added frame is fully transparent


def test_a_panel_before_its_content_is_found_before_the_render(tmp_path):
    flat = "drawbox=c=0x202020:t=fill:enable='lt(n,5)'"
    assert _blank_head(_clip(tmp_path / "late.mov", 60, "30", flat), 60, 30.0, 20.0, 0.004) == 5
    assert _blank_head(_clip(tmp_path / "ok.mov", 60, "30"), 60, 30.0, 20.0, 0.004) == 0
    always = _clip(tmp_path / "never.mov", 60, "30", "drawbox=c=0x202020:t=fill")
    assert _blank_head(always, 60, 30.0, 20.0, 0.004) == 0  # left for QA to judge
