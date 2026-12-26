"""FFmpeg progress polling and completion."""

from __future__ import annotations

import os
import subprocess

import pytest

from rushes import ffprogress
from rushes.events import relay

from .conftest import has_ffmpeg
from .programs import ClockUntilWritten, fake_program, gone

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


def test_fast_ffmpeg_emits_final_frame_count(monkeypatch, tmp_path):
    """A command that exits before the first poll still reports its final frame count."""
    monkeypatch.setattr(ffprogress, "POLL_S", 10.0)
    messages = []
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=64x64:rate=5:d=1",
        "-frames:v",
        "5",
        "-f",
        "null",
        "-",
    ]
    with relay(messages.append):
        result = ffprogress.run(cmd, scratch=tmp_path)
    assert result.returncode == 0
    assert messages[-1] == {"frames": 5}


def test_ffprogress_still_returns_nonzero_process(monkeypatch, tmp_path):
    monkeypatch.setattr(ffprogress, "POLL_S", 10.0)
    with relay(lambda message: None):
        result = ffprogress.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / "missing.mp4")], scratch=tmp_path)
    assert isinstance(result, subprocess.CompletedProcess) and result.returncode != 0


@pytest.mark.skipif(os.name != "nt", reason="programs behind a starter are how Windows installs them")
def test_a_stuck_program_behind_a_starter_is_ended_too(monkeypatch, tmp_path):
    """Chocolatey's ffmpeg.exe starts the real one: stopping only the first left the stuck encoder running."""
    monkeypatch.setattr(ffprogress, "POLL_S", 0.05)
    pid = tmp_path / "pid"
    stuck = f"import os, time\nopen({str(pid)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)\n"
    starter = fake_program(tmp_path / "bin", "ffmpeg", stuck)
    # it is stuck only once it has begun
    monkeypatch.setattr(ffprogress, "time", ClockUntilWritten(5.0, pid, goes_on=True))
    result = ffprogress.run([str(starter)], scratch=tmp_path / "scratch", stall_s=5.0)
    assert isinstance(result, ffprogress.Stalled)
    assert gone(int(pid.read_text()))
    assert list((tmp_path / "scratch").iterdir()) == []
