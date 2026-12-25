"""Sound as microphones and cables really leave it: one channel upside down, only one side, more channels than two."""

from __future__ import annotations

import shutil
import subprocess

import numpy as np
import pytest
import soundfile as sf
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import media
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.util import jload

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
RATE = 16000


def voice(seconds: float = 4.0, level: float = 0.2) -> np.ndarray:
    """Something that starts and stops as speech does, over the faint noise of a room."""
    t = np.arange(int(seconds * RATE)) / RATE
    said = np.sin(2 * np.pi * 180 * t) + 0.5 * np.sin(2 * np.pi * 540 * t)
    return (level * said * (np.sin(2 * np.pi * 1.5 * t) > 0) + 1e-3 * np.random.default_rng(3).standard_normal(len(t))) / 1.5


def _loud(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x))))


def _take(tmp_path, *channels: np.ndarray):
    take = tmp_path / "take"
    take.mkdir(exist_ok=True)
    wav = tmp_path / "sound.wav"
    sf.write(wav, np.stack(channels, axis=1).astype(np.float32), RATE, subtype="FLOAT")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=4", "-i", wav, "-c:v", "libx264"]
        + ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "256k", take / "main.mp4"],
        check=True,
    )
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    ctx.stage = "ingest"
    return ctx


def _heard(ctx: Ctx) -> np.ndarray:
    from rushes.stages.ingest import ingest

    ingest(ctx)
    return sf.read(ctx.w("voice.wav"), dtype="float32")[0]


@pytest.mark.parametrize("other", [-1.0, -0.8])
def test_a_microphone_with_one_channel_upside_down_is_heard(tmp_path, other):
    v = voice()
    ctx = _take(tmp_path, v, other * v)
    assert _loud(_heard(ctx)) == pytest.approx(_loud(v), rel=0.1)
    assert any("channel" in w for w in jload(ctx.w("ingest.json"))["warnings"])


@pytest.mark.parametrize("case", ["same", "left only", "stereo room"])
def test_other_stereo_sound_is_mixed_as_before(tmp_path, case):
    v = voice()
    noise = 0.05 * np.random.default_rng(5).standard_normal((2, len(v)))
    pair = {"same": (v, v), "left only": (v, 0 * v), "stereo room": (v + noise[0], 0.7 * v + noise[1])}[case]
    ctx = _take(tmp_path, *pair)
    plain = tmp_path / "plain.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", ctx.take / "main.mp4", "-ac", "1", "-ar", "48000"] + ["-c:a", "pcm_f32le", plain],
        check=True,
    )
    np.testing.assert_allclose(_heard(ctx), sf.read(plain, dtype="float32")[0], atol=1e-4)
    assert jload(ctx.w("ingest.json"))["warnings"] == []


@settings(deadline=None, max_examples=40)
@given(left=st.floats(-1, 1), right=st.floats(-1, 1))
def test_mono_never_loses_a_voice_both_channels_hold(left, right):
    """Whatever the two channels are of one voice, the mono sound keeps it within 10 dB of the louder one."""
    v = voice(1.0)
    pair = np.stack([left * v, right * v], axis=1)
    k = media.lone_channel([pair])
    mono = pair[:, k] if k is not None else pair.mean(axis=1)
    assert _loud(mono) >= 0.3 * max(_loud(pair[:, 0]), _loud(pair[:, 1]))


def test_the_storyboard_and_the_studio_hear_it_too(tmp_path):
    from rushes.storyboard.read import look_at_file, voice_files

    v = voice()
    ctx = _take(tmp_path, v, -v)
    row = look_at_file(ctx.take / "main.mp4", ctx.take, tmp_path / "hashes.json", tmp_path / "read")
    assert _loud(sf.read(voice_files(row)[1], dtype="float32")[0]) == pytest.approx(_loud(v), rel=0.1)
