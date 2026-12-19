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


def test_a_panel_before_its_content_is_found_before_the_render(tmp_path):
    flat = "drawbox=c=0x202020:t=fill:enable='lt(n,5)'"
    assert _blank_head(_clip(tmp_path / "late.mov", 60, "30", flat), 60, 30.0, 20.0, 0.004) == 5
    assert _blank_head(_clip(tmp_path / "ok.mov", 60, "30"), 60, 30.0, 20.0, 0.004) == 0
    always = _clip(tmp_path / "never.mov", 60, "30", "drawbox=c=0x202020:t=fill")
    assert _blank_head(always, 60, 30.0, 20.0, 0.004) == 0  # left for QA to judge
