"""Clips whose frame rate does not fit the video's (#1082): a generated one plays at a rate that fits, footage a person
gives gets a plain hint."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from rushes import media
from rushes.generate import wangp
from rushes.generate.providers import Capability, Request
from rushes.stages.broll import window_frames
from rushes.stages.ingest import fit_rate
from rushes.stages.qa import clip_rate_info
from rushes.util import run

from .conftest import has_ffmpeg

NTSC = 30000 / 1001


@pytest.mark.parametrize(
    ("made", "video", "plays"),
    [(24, 30, 30), (24, NTSC, NTSC), (24, 24, 24), (24, 24000 / 1001, 24), (24, 60, 30), (24, 50, 25), (25, 24, 24), (30, 24, 24)]
    + [(16, 30, 15), (30, 60, 30), (60, 30, 60), (24, 0, 24)],
)
def test_the_rate_a_generated_clip_plays_at(made, video, plays):
    assert media.play_rate(made, video) == pytest.approx(plays)
    assert media.even_rates(plays, video)


def test_what_stutters():
    assert not media.even_rates(24, 30) and not media.even_rates(24, NTSC) and not media.even_rates(30, 24)
    assert media.even_rates(NTSC, 30) and media.even_rates(60, 30) and media.even_rates(25, 50) and media.even_rates(0, 30)


def test_a_clip_is_asked_for_with_enough_pictures(tmp_path):
    def frames(**options):
        request = Request(Capability.VIDEO_CLIP, "waves", (1280, 720), tmp_path / "a.mp4", duration_s=5, options=options)
        return wangp.build_settings(request)["video_length"]

    assert frames() == frames(video_fps=24.0) == 121
    assert frames(video_fps=30.0) == 153 and frames(video_fps=60.0) == 153  # 5 s at 30


def _moving(path, fps: float, seconds: float):
    """A light bar that moves on by the same few pixels in every picture."""
    box = "color=c=white:s=60x176:r={0}:d={1}[b];[0][b]overlay=x='n*2'".format(fps, seconds)
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s=320x176:r={fps}:d={seconds}",
            "-filter_complex",
            box,
        ]
        + ["-pix_fmt", "yuv420p", path]
    )
    return path


def _repeats(path, video: float, n: int) -> int:
    frames, _ = window_frames({"file": str(path), "f0": 0, "f1": n}, n, video)
    assert len(frames) == n
    return int(sum(np.abs(a.astype(int) - b.astype(int)).max() < 8 for a, b in zip(frames, frames[1:], strict=False)))


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("video", [30.0, NTSC])
def test_no_two_pictures_in_a_row_are_the_same(tmp_path, video):
    clip = _moving(tmp_path / "clip.mp4", 24, 4)
    n = 90
    assert _repeats(clip, video, n) >= 15  # as it was: every fourth picture twice
    fitted, rate = fit_rate(clip, video)
    assert _repeats(fitted, video, n) == 0
    assert rate["made_fps"] == 24 and rate["speed"] == pytest.approx(video / 24, abs=0.001)
    assert media.count_frames(fitted) == media.count_frames(clip) == 96  # its pictures, none made up, none left out
    assert media.fps_of(media.video_stream(media.probe(fitted))) == pytest.approx(video, abs=0.01)
    assert fit_rate(clip, 24.0) == (clip, None)


def test_footage_that_does_not_fit_gets_a_plain_hint():
    spans = [{"insert": "a", "file": "/x/sea.mp4", "uneven_fps": 24.0}, {"insert": "b", "file": "/x/ok.mp4"}]
    r = SimpleNamespace(art=lambda *_a: {"spans": spans}, info={}, notices=[], fps=30.0)
    clip_rate_info(r)
    assert r.info["uneven_clips"] == {"sea.mp4": 24.0} and "sea.mp4 (24)" in r.notices[0] and "ok.mp4" not in r.notices[0]
    assert "/x/" not in r.notices[0]
    r = SimpleNamespace(art=lambda *_a: {"spans": spans[1:]}, info={}, notices=[], fps=30.0)
    clip_rate_info(r)
    assert not r.notices and not r.info
