"""Command lines of a full-length video stay below the shortest limit: 32,767 characters on Windows (`CreateProcess`)
for the whole line, 128 KiB for one argument on Linux. The commands are measured, never run."""

import subprocess
import sys
from fractions import Fraction

import numpy as np
import pytest

from rushes.stages import audio
from rushes.thumbs import pick

from .test_thumbs_speed import _ntsc_clip, ffmpeg_only

WINDOWS_LINE = 32767


def _check(cmd):
    line = subprocess.list2cmdline([str(arg) for arg in cmd])
    assert len(line) < WINDOWS_LINE, f"{len(line)} characters: {line[:200]}"


def test_face_samples_of_a_half_hour_talk_fit_the_command_line(monkeypatch):
    fps = Fraction(30000, 1001)
    commands = []
    popen = subprocess.Popen

    def record(cmd, *args, **kwargs):
        commands.append(cmd)
        return popen([sys.executable, "-c", ""], *args, **kwargs)

    monkeypatch.setattr(pick.subprocess, "Popen", record)
    monkeypatch.setattr(pick, "_cfr", lambda _src: fps)
    monkeypatch.setattr(pick, "grab_rgb", lambda *_args, **_kwargs: None)
    times = [i / 5 for i in range(30 * 60 * 5)]  # the face track's rate
    seen = [t for ts, _rgb in pick.grab_many("talk.mp4", times) for t in ts]
    assert seen == times
    assert 1 < len(commands) <= 10  # still a few long decodes, not one seek per frame
    for cmd in commands:
        _check(cmd)


@ffmpeg_only
def test_frames_are_the_same_when_a_long_list_is_split(tmp_path, monkeypatch):
    rush = _ntsc_clip(tmp_path, seconds=4)
    times = [i / 11 for i in range(40)]
    whole = {tuple(ts): rgb for ts, rgb in pick.grab_many(rush, times, w=160)}
    monkeypatch.setattr(pick, "RUN_FRAMES", 7)
    split = {tuple(ts): rgb for ts, rgb in pick.grab_many(rush, times, w=160)}
    assert list(split) == list(whole)
    assert all(np.array_equal(split[k], whole[k]) for k in whole)


def test_the_audio_of_many_pieces_fits_the_command_line(tmp_path, monkeypatch):
    class Measured(Exception):
        pass

    def measure(cmd, **_kwargs):
        _check(cmd)
        raise Measured

    monkeypatch.setattr(audio, "run", measure)
    pieces = [{"src0": i * 4.5, "src1": i * 4.5 + 4.0} for i in range(400)]
    with pytest.raises(Measured):
        audio.splice(tmp_path / "voice.wav", pieces, 30, tmp_path / "out.wav", joins="fade")
