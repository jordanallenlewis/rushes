"""Check the streams of the joined recording itself. The voice WAV comes from the originals."""

from __future__ import annotations

import subprocess

import pytest

from rushes import media
from rushes.pipeline import StageFailed
from rushes.stages import ingest

from .conftest import has_ffmpeg
from .test_hard_recordings import ff

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


def recordings(folder, scales, *, rate="30", last_sound=2, tracks=1):
    clips = [folder / "black.mp4", folder / "white.mp4"]
    maps = ("-map", "0:v") + ("-map", "1:a") * tracks
    for clip, scale, seconds in zip(clips, scales, (2, last_sound)):
        video = ("-f", "lavfi", "-i", f"color={clip.stem}:s=160x90:r={rate}:d=2")
        audio = ("-f", "lavfi", "-i", f"sine=440:r=48000:d={seconds}")
        ff(*video, *audio, *maps, "-c:v", "libx264", "-c:a", "aac", "-video_track_timescale", scale, clip)
    return clips


def pcm(path):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-i", path, "-map", "0:a:0", "-f", "f32le", "-"])


def test_copy_requires_the_same_clock_in_each_stream_position():
    picture = {"codec_type": "video", "time_base": "1/15360", "start_time": "0"}
    sound = {"codec_type": "audio", "time_base": "1/48000", "start_time": "0"}

    def signature(*streams):
        return ingest._format_of({"streams": [s | {"index": i} for i, s in enumerate(streams)]})

    first = signature(picture, sound)
    assert first != signature(picture | {"time_base": "1/90000"}, sound)
    assert first != signature(picture, sound | {"time_base": "1/1000"})
    assert first != signature(picture, sound | {"start_time": "0.25"})
    assert first != signature(sound, picture)


@pytest.mark.parametrize("scales", [(15360, 90000), (90000, 15360), (15360, 15360)])
def test_join_keeps_picture_and_sound_on_time(ctx_factory, scales):
    ctx = ctx_factory()
    joined, spans = ingest.join_clips(ctx, recordings(ctx.take, scales))
    assert [(s["t0"], s["t1"]) for s in spans] == [(0, 2), (2, 4)]
    pr = media.probe(joined)
    video = media.video_stream(pr)
    [audio] = media.audio_streams(pr)
    assert media.count_frames(joined) == 120  # true even when the picture stretches to 23 seconds
    picture = float(video.get("duration") or media.picture_end(pr, joined))
    assert picture == pytest.approx(4, abs=1 / 30)
    if scales[0] == scales[1]:
        assert (video["codec_name"], audio["codec_name"]) == ("h264", "aac")
        assert float(audio["duration"]) == pytest.approx(4, abs=1024 / 48000)
    else:
        assert (video["codec_name"], audio["codec_name"]) == ("ffv1", "pcm_f32le")
        assert (audio["sample_rate"], audio["channels"]) == ("48000", 1)
        assert len(pcm(joined)) == 4 * 48000 * 4
        assert media.black_runs(joined, 0, 4)[0][1] == pytest.approx(2, abs=1 / 30)


def test_fractional_rate_join_checks_the_rounded_clip_lengths(ctx_factory):
    ctx = ctx_factory()
    joined, spans = ingest.join_clips(ctx, recordings(ctx.take, (30000, 90000), rate="30000/1001"))
    assert [s["t1"] for s in spans] == [2.002, 4.004]
    assert media.count_frames(joined) == 120
    assert len(pcm(joined)) == 192192 * 4


def test_short_sound_in_a_copy_is_padded_by_conforming(ctx_factory):
    ctx = ctx_factory()
    joined, spans = ingest.join_clips(ctx, recordings(ctx.take, (15360, 15360), last_sound=1.5))
    assert spans[-1]["t1"] == 4
    assert media.audio_streams(media.probe(joined))[0]["codec_name"] == "pcm_f32le"
    sound = pcm(joined)
    assert len(sound) == 4 * 48000 * 4 and not any(sound[-48000:])


@pytest.mark.parametrize(("picture", "sound", "problem"), [(3, 4, "picture"), (4, 3, "sound track 2"), (4, 4.2, "sound track 2")])
def test_join_checks_each_stream_against_the_plan(ctx_factory, monkeypatch, picture, sound, problem):
    ctx = ctx_factory()
    clips = recordings(ctx.take, (15360, 90000), tracks=2)

    def wrong_length(cmd, **kwargs):
        video = ("-f", "lavfi", "-i", f"color=s=160x90:r=30:d={picture}")
        first = ("-f", "lavfi", "-i", "sine=r=48000:d=4")
        second = ("-f", "lavfi", "-i", f"sine=r=48000:d={sound}")
        ff(*video, *first, *second, "-map", "0", "-map", "1", "-map", "2", "-c:v", "ffv1", "-c:a", "pcm_f32le", cmd[-1])

    monkeypatch.setattr(ingest, "run", wrong_length)
    with pytest.raises(StageFailed, match=problem) as error:
        ingest.join_clips(ctx, clips)
    assert error.value.fix
