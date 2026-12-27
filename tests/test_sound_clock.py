"""The voice stands where the recording's own time stamps have it, and uneven stamps cut nothing out of it (#1145)."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes import sound_clock as clock
from rushes.stages.ingest import _sound_of

from .conftest import has_ffmpeg

STEP = 1024 / 48000


def stamped(late: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return np.arange(len(late)) * STEP, late


def test_only_steps_that_last_are_corrected():
    n = np.arange(2000)
    one = clock.steps(*stamped(np.where(n >= 700, 0.085, 0.0)))
    assert [(round(t / STEP), round(by, 3)) for t, by in one] == [(0, 0.0), (700, 0.085)]
    many = clock.steps(*stamped(0.03 * np.searchsorted([300, 600, 900, 1200, 1500], n, "right")))  # 30 ms, five times
    ends = np.interp(n * STEP, [t for t, _ in many], [by for _, by in many])
    assert len(many) == 3 and abs(many[-1][1] - 0.15) < clock.LASTS_S and ends.max() <= 0.15
    back = clock.steps(*stamped(np.where(n == 500, 0.3, 0.0)))  # one packet with a wrong stamp
    assert back == [(0.0, 0.0)]
    for many in (3, 6, 20):  # some packets stamped late now and then, and right again
        assert len(clock.steps(*stamped(np.where((n > 300) & (n % 200 < many), 0.09, 0.0)))) == 1, many
    away = clock.steps(*stamped(n * STEP * 0.0035))  # a clock that runs away: never more than one step behind
    where = np.searchsorted([t for t, _ in away], n * STEP, "right") - 1
    assert np.abs(np.array([by for _, by in away])[where] - n * STEP * 0.0035).max() < 2 * clock.LASTS_S


@pytest.mark.parametrize("packet", [0.02, 1024 / 48000, 0.06, 1024 / 16000, 4096 / 48000])
@pytest.mark.parametrize("wild", [0.0, 0.015])
def test_close_holes_and_holes_at_an_end_stay_where_they_are(packet, wild):
    """Sound is lost again and again, at the very start and right before the end: every packet stays at its own time."""
    rng = np.random.default_rng(5)
    at = np.arange(round(24 / packet)) * packet
    for holes, size in (
        (np.arange(2, 20, 1.0), 0.1), (np.arange(2, 20, 0.6), 0.2), ([0.25], 3.0), ([23.7], 3.0), ([5.0, 6.0], 0.3),
        ([5.0, 5.2, 5.4], 0.5), (np.arange(2, 20, 2.0), 0.05), (np.arange(2, 20, 0.36), 0.06), (np.arange(2, 20, 0.24), 0.045),
    ):  # fmt: skip
        true = np.searchsorted(holes, at, "right") * size
        plan = clock.steps(at, true + rng.uniform(-wild, wild, len(at)))
        got = np.array([by for _, by in plan])[np.searchsorted([t for t, _ in plan], at + 1e-9, "right") - 1]
        off = np.abs(got - true)
        assert off.max() <= (0.041 if not wild else 0.1 if size < 0.1 else 0.05), (len(holes), size)


@pytest.mark.parametrize("wild", [0.01, 0.03, 0.05])
def test_uneven_stamps_leave_good_sound_alone(wild):
    rng = np.random.default_rng(3)
    plan = clock.steps(*stamped(rng.uniform(-wild, wild, 5000)))
    assert len(plan) == 1 and abs(plan[0][1]) <= wild
    blocks = clock.steps(*stamped(-(np.arange(5000) % 4) * STEP))  # four packets with one stamp
    assert len(blocks) == 1


def test_what_ffmpeg_prints_is_read_in_every_version():
    lines = [
        b"[Parsed_ashowinfo_0 @ 0x5] n:0 pts:0 pts_time:0.5 fmt:fltp channel_layout:mono rate:48000 nb_samples:480 checksum:X"
    ]
    lines += [
        b"[Parsed_ashowinfo_0 @ 0x5] n:1 pts:1 pts_time:NOPTS fmt:fltp channels:2 chlayout:stereo rate:48000 nb_samples:480 c"
    ]
    at, late = clock.frames(b"\n".join(lines))
    assert at.tolist() == [0.0, 0.01] and late.tolist() == [0.5, 0.5]
    assert clock.steps(*clock.frames(b"")) == [(0.0, 0.0)]
    assert "AV_LOG_FORCE_COLOR" not in clock.quiet_env()


def test_sound_is_moved_and_overlaps_are_left_out(tmp_path):
    wav, x = tmp_path / "v.wav", np.arange(1, 48001, dtype=np.float32) / 48000
    sf.write(wav, x, 48000, subtype="FLOAT")
    said = b"".join(
        b"n:%d pts_time:%.6f fmt:x rate:48000 nb_samples:480 \n" % (k, k * 0.01 + (0.2 if k < 50 else 0.1)) for k in range(100)
    )
    plan = clock.put_in_step(wav, io.BytesIO(said))
    y = sf.read(wav, dtype="float32")[0]
    assert [round(by, 3) for _t, by in plan] == [0.2, 0.1]
    assert not y[:9600].any() and np.array_equal(y[9600 : 9600 + 24000], x[:24000])
    assert len(y) == 48000 + 4800 and y[-1] == x[-1] and y[9600 + 24000] == x[24000 + 4800]
    assert np.array_equal(clock.laid(x, 48000, plan, 0.0, len(y))[-4800:], x[-4800:])


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_recorder_with_uneven_stamps_keeps_every_sample(tmp_path):
    whole, uneven = tmp_path / "a.mkv", tmp_path / "b.mkv"
    cmd = ["ffmpeg", "-v", "error", "-y"]
    subprocess.run([*cmd, "-f", "lavfi", "-i", "sine=440:r=48000:d=8", "-c:a", "aac", str(whole)], check=True)
    jitter = "setts=ts='TS+(0.03*(2*random(0)-1))/TB'"
    subprocess.run([*cmd, "-i", str(whole), "-c", "copy", "-bsf:a", jitter, str(uneven)], check=True)

    def dead(path: Path) -> int:
        _sound_of(path, 0, tmp_path / "v.wav")
        x = np.abs(sf.read(tmp_path / "v.wav")[0][9600:-9600])
        return int((x[: len(x) // 240 * 240].reshape(-1, 240).max(1) < 0.01).sum())

    assert dead(whole) == 0 and dead(uneven) == 0
