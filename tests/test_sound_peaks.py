"""The sound of a finished video keeps the mix's peaks (`rushes.render.sound_peaks`, the encoder settings in `render.ff`)."""

import subprocess

import numpy as np
import pytest

from rushes.audio.chain import master_limit
from rushes.audiolab import measure
from rushes.hardware import EncoderChoice
from rushes.render import ff, sound_peaks
from rushes.render.compose import encode_delivery

from .conftest import atomic_ffmpeg, has_ffmpeg

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
RATE, SECONDS = 48000, 6


def drums(seed):
    """Four hits of noise a second over a low chord, through the master limiter at -1.5 dBTP like every mix."""
    n, rng = RATE * SECONDS, np.random.default_rng(seed)
    t = np.arange(n) / RATE
    y = sum(np.sin(2 * np.pi * f * t + k) * 0.04 for k, f in enumerate((110, 220, 330, 660)))
    m = RATE // 5
    for i in range(0, n, RATE // 4):
        y[i : i + m] += rng.standard_normal(m) * np.exp(-np.arange(m) / (RATE * 0.03)) * 0.35
    return master_limit(np.stack([y, y], 1).astype(np.float32), RATE, -1.5)[0].astype(np.float32)


def film(tmp_path, seed, bitrate):
    """A finished video made from the drums, its sound measured, and the picture's packets."""
    import soundfile as sf

    pic, mix, out = tmp_path / "pic.mkv", tmp_path / f"{seed}.wav", tmp_path / f"{seed}.mp4"
    if not pic.exists():
        atomic_ffmpeg(pic, "-f", "lavfi", "-i", f"testsrc2=s=160x90:r=30:d={SECONDS}", "-c:v", "ffv1")
    sf.write(mix, drums(seed), RATE, subtype="FLOAT")
    enc = EncoderChoice.delivery("cpu", "libx264", 23)
    encode_delivery(pic, mix, enc, out, fps=30.0, frames=30 * SECONDS, audio_bitrate=bitrate)
    wav = tmp_path / "heard.wav"
    atomic_ffmpeg(wav, "-i", out, "-vn", "-c:a", "pcm_f32le")
    cmd = ["ffmpeg", "-v", "error", "-i", str(out), "-map", "0:v", "-c", "copy", "-f", "framemd5", "-"]
    return measure(wav), measure(mix), subprocess.run(cmd, capture_output=True, text=True, check=True).stdout


def test_the_encoder_does_not_turn_drums_into_spikes(tmp_path, monkeypatch):
    """With noise substitution on, ffmpeg brings these mixes (peak 0.83) back at 1.10, 1.05 and 1.09: over full scale."""
    monkeypatch.setattr(sound_peaks, "hold", lambda *a: False)
    heard = {seed: film(tmp_path, seed, "384k")[0] for seed in (2, 5, 27)}
    assert all(m["clipped"] == 0 and m["peak"] < -1.0 for m in heard.values()), heard


@pytest.mark.parametrize("seed, bitrate", [(19, "384k"), (25, "320k")])
def test_a_raised_peak_is_turned_down_and_the_picture_stays(tmp_path, monkeypatch, seed, bitrate):
    with monkeypatch.context() as m:
        m.setattr(sound_peaks, "hold", lambda *a: False)
        raised, _mix, picture = film(tmp_path, seed, bitrate)
    heard, mix, same = film(tmp_path, seed, bitrate)
    assert raised["TP"] > mix["TP"] + 1, "the encode no longer raises this peak: take another seed"
    assert heard["TP"] <= mix["TP"] + sound_peaks.ALLOWED_DB + 0.1 and heard["clipped"] == 0
    assert abs(heard["I"] - mix["I"]) <= 0.3 and heard["dur"] == raised["dur"]
    assert same == picture
    assert not list(tmp_path.glob("*.sound"))


def test_a_sound_that_kept_its_peaks_is_left_alone(tmp_path, monkeypatch):
    import soundfile as sf

    mix, out = tmp_path / "mix.wav", tmp_path / "out.mp4"
    t = np.arange(RATE * 2) / RATE
    sf.write(mix, 0.8 * np.sin(2 * np.pi * 220 * t).astype(np.float32), RATE, subtype="FLOAT")
    atomic_ffmpeg(out, "-f", "lavfi", "-i", "color=s=64x64:r=30:d=2", "-i", mix, "-c:v", "libx264", *ff.AAC, "-b:a", "384k")
    before = out.read_bytes()
    monkeypatch.setattr(ff, "delivery_encode", lambda *a: pytest.fail("encoded again"))
    assert sound_peaks.hold(out, mix, 2.0, "384k") is False
    assert out.read_bytes() == before
    assert sound_peaks.hold(out, tmp_path / "none.wav", 2.0, "384k") is False  # nothing to compare with: qa judges it
