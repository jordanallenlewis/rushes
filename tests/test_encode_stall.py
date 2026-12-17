"""A stuck delivery encode is stopped, retried with a lower AAC bitrate, or fails clearly; it never hangs a run (#11).

The ffmpeg here is a fake (a small Python script first on PATH) that imitates FFmpeg 9.1's AAC hang: it writes one
progress block, then sleeps forever and ignores SIGTERM when asked for AAC at 384k.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time

import pytest

from rushes import ffprogress
from rushes.hardware import EncoderChoice
from rushes.pipeline import StageFailed
from rushes.render import ff
from rushes.render.compose import encode_delivery

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the fake ffmpeg is a POSIX script")

FAKE = textwrap.dedent(
    """\
    #!{python}
    import json, os, signal, sys, time
    args = sys.argv[1:]
    with open(os.environ["FAKE_FFMPEG_LOG"], "a") as f:
        f.write(json.dumps(args) + "\\n")
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # like the hung ffmpeg: one SIGTERM does not stop it
    prog = args[args.index("-progress") + 1] if "-progress" in args else None
    def block(frame, end=False):
        if prog:
            with open(prog, "a") as f:
                f.write(f"frame={{frame}}\\nout_time_us={{frame * 40000}}\\ntotal_size={{frame * 1000}}\\n")
                f.write("progress=" + ("end" if end else "continue") + "\\n")
    slow = float(os.environ.get("FAKE_FFMPEG_SLOW_S", "0"))
    block(1)
    rate = args[args.index("-b:a") + 1] if "-b:a" in args else None
    if rate == "384k" or os.environ.get("FAKE_FFMPEG_HANG_ALL"):
        while True:  # the stuck encoder: stats keep coming, nothing moves
            time.sleep(0.1)
            block(1)
    t0, n = time.monotonic(), 1
    while time.monotonic() - t0 < slow:  # a slow but honest encode: progress every 0.2 s
        time.sleep(0.2)
        n += 1
        block(n)
    open(args[-1], "wb").write(b"mp4")
    block(n, end=True)
    """
)


@pytest.fixture
def fake_ffmpeg(tmp_path, monkeypatch):
    """A fake ``ffmpeg`` first on PATH; returns the list of argument lists it was called with."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "ffmpeg"
    exe.write_text(FAKE.format(python=sys.executable))
    exe.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_FFMPEG_LOG", str(log))
    monkeypatch.setattr(ff, "STALL_S", 1.0)
    monkeypatch.setattr(ffprogress, "POLL_S", 0.05)

    def calls() -> list[list[str]]:
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    return calls


def _encode(tmp_path, bitrate: str):
    dst = tmp_path / "master.mp4"
    encode_delivery(
        tmp_path / "joined.ffconcat",
        tmp_path / "mix.wav",
        EncoderChoice.delivery("cpu", "libx264", 20),
        dst,
        fps=25.0,
        frames=50,
        audio_bitrate=bitrate,
    )
    return dst


def test_stalled_ffmpeg_is_killed_not_waited_on(fake_ffmpeg, tmp_path):
    t0 = time.monotonic()
    res = ffprogress.run(["ffmpeg", "-b:a", "384k", str(tmp_path / "a.m4a")], stall_s=1.0)
    assert isinstance(res, ffprogress.Stalled) and res.returncode != 0
    assert "made no progress for 1 s" in res.stderr
    assert time.monotonic() - t0 < 15


def test_slow_but_moving_encode_is_left_alone(fake_ffmpeg, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FFMPEG_SLOW_S", "2.5")  # longer than stall_s, but frames keep moving
    res = ffprogress.run(["ffmpeg", "-b:a", "320k", str(tmp_path / "a.m4a")], stall_s=1.0)
    assert not isinstance(res, ffprogress.Stalled) and res.returncode == 0, res.stderr
    assert (tmp_path / "a.m4a").read_bytes() == b"mp4"


def test_delivery_encode_retries_a_stalled_aac_at_320k(fake_ffmpeg, tmp_path):
    dst = _encode(tmp_path, "384k")
    assert dst.read_bytes() == b"mp4"
    rates = [c[c.index("-b:a") + 1] for c in fake_ffmpeg()]
    assert rates == ["384k", ff.AAC_RETRY_BITRATE]


def test_a_stall_that_persists_fails_with_a_clear_message(fake_ffmpeg, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FFMPEG_HANG_ALL", "1")  # the retry at 320k hangs too
    with pytest.raises(StageFailed, match="made no progress"):
        _encode(tmp_path, "512k")
    assert len(fake_ffmpeg()) == 2
    assert not (tmp_path / "master.part.mp4").exists() and not (tmp_path / "master.mp4").exists()


def test_no_retry_at_or_below_the_retry_bitrate(fake_ffmpeg, tmp_path):
    _encode(tmp_path, "192k")
    assert [c[c.index("-b:a") + 1] for c in fake_ffmpeg()] == ["192k"]


@pytest.mark.parametrize(("rate", "bps"), [("384k", 384_000), ("0.32M", 320_000), ("128000", 128_000), ("x", 0)])
def test_bits_per_second(rate, bps):
    assert ff.bits_per_second(rate) == bps


@pytest.mark.parametrize("stall_s", [None, 5.0])
def test_ffmpeg_never_gets_the_callers_stdin(monkeypatch, tmp_path, stall_s):
    """ffmpeg reads keys from an inherited stdin and, on a terminal, changes its mode (a background job then stops)."""
    seen = []
    real_popen, real_run = subprocess.Popen, subprocess.run

    def popen(args, **k):
        seen.append(k.get("stdin"))
        return real_popen(args, **k)

    def run(args, **k):
        seen.append(k.get("stdin"))
        return real_run(args, **k)

    monkeypatch.setattr(ffprogress.subprocess, "Popen", popen)
    monkeypatch.setattr(ffprogress.subprocess, "run", run)
    ffprogress.run([sys.executable, "-c", "import sys; sys.stdin.read()"], stall_s=stall_s, scratch=tmp_path)
    ff.ffmpeg([sys.executable, "-c", "import sys; sys.stdin.read()"], timeout=30)
    assert seen and all(stdin == subprocess.DEVNULL for stdin in seen)
