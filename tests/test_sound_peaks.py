"""The sound of a finished video keeps the mix's peaks (`rushes.render.sound_peaks`, the encoder settings in `render.ff`)."""

import shutil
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
TRIES = 20  # sounds to look through for a raised peak: about every fifth has one
RAISED_DB = sound_peaks.ALLOWED_DB + 0.2  # clearly more than the film may keep


def drums(seed):
    """Four hits of noise a second over a low chord, through the master limiter at -1.5 dBTP like every mix."""
    n, rng = RATE * SECONDS, np.random.default_rng(seed)
    t = np.arange(n) / RATE
    y = sum(np.sin(2 * np.pi * f * t + k) * 0.04 for k, f in enumerate((110, 220, 330, 660)))
    m = RATE // 5
    for i in range(0, n, RATE // 4):
        y[i : i + m] += rng.standard_normal(m) * np.exp(-np.arange(m) / (RATE * 0.03)) * 0.35
    return master_limit(np.stack([y, y], 1).astype(np.float32), RATE, -1.5)[0].astype(np.float32)


def wide_drums(seed):
    """`drums` with other noise left and right, which costs the encoder more: at 384k it raises these on every build."""
    left, right = drums(2 * seed)[:, 0], drums(2 * seed + 1)[:, 0]
    return np.stack([left, right], 1)


def raised_sound(tmp_path, bitrate):
    """Drums with a peak that this FFmpeg's encoder raises. Which ones do depends on the build, so look for one, with
    the sound alone."""
    import soundfile as sf

    mix, enc, back = tmp_path / "try.wav", tmp_path / "try.mp4", tmp_path / "back.wav"
    rose = []
    for seed in range(TRIES):
        sound = wide_drums(seed)
        sf.write(mix, sound, RATE, subtype="FLOAT")
        atomic_ffmpeg(enc, "-i", mix, *ff.AAC, "-b:a", bitrate, "-ar", RATE, "-ac", "2")
        atomic_ffmpeg(back, "-i", enc, "-c:a", "pcm_f32le")
        rose.append(round(measure(back)["TP"] - measure(mix)["TP"], 2))
        if rose[-1] > RAISED_DB:
            return sound
    pytest.fail(f"no peak of {TRIES} sounds rose over {RAISED_DB:.1f} dB at {bitrate}, so nothing was tested: {rose}")


def film(tmp_path, name, bitrate, sound):
    """A finished video made from the ``sound``, its sound measured, and the picture's packets."""
    import soundfile as sf

    pic, mix, out = tmp_path / "pic.mkv", tmp_path / f"{name}.wav", tmp_path / f"{name}.mp4"
    if not pic.exists():
        atomic_ffmpeg(pic, "-f", "lavfi", "-i", f"testsrc2=s=160x90:r=30:d={SECONDS}", "-c:v", "ffv1")
    sf.write(mix, sound, RATE, subtype="FLOAT")
    enc = EncoderChoice.delivery("cpu", "libx264", 23)
    encode_delivery(pic, mix, enc, out, fps=30.0, frames=30 * SECONDS, audio_bitrate=bitrate)
    heard, picture = judge(out)
    return heard, measure(mix), picture


def judge(video):
    """Its sound measured, and the picture's packets."""
    wav = video.with_name("heard.wav")
    atomic_ffmpeg(wav, "-i", video, "-vn", "-c:a", "pcm_f32le")
    cmd = ["ffmpeg", "-v", "error", "-i", str(video), "-map", "0:v", "-c", "copy", "-f", "framemd5", "-"]
    return measure(wav), subprocess.run(cmd, capture_output=True, text=True, check=True).stdout


def test_the_encoder_does_not_turn_drums_into_spikes(tmp_path, monkeypatch):
    """With noise substitution on, ffmpeg brings these mixes (peak 0.83) back at 1.10, 1.05 and 1.09: over full scale."""
    monkeypatch.setattr(sound_peaks, "hold", lambda *a: False)
    heard = {seed: film(tmp_path, seed, "384k", drums(seed))[0] for seed in (2, 5, 27)}
    assert all(m["clipped"] == 0 and m["peak"] < -1.0 for m in heard.values()), heard


@pytest.mark.parametrize("bitrate", ["384k", "320k"])
def test_a_raised_peak_is_turned_down_and_the_picture_stays(tmp_path, monkeypatch, bitrate):
    sound = raised_sound(tmp_path, bitrate)
    hold, left_alone = sound_peaks.hold, tmp_path / "left-alone.mp4"

    def watched(video, *a):  # the same encode before the peak is turned down: two encodes of a picture may differ
        shutil.copyfile(video, left_alone)
        return hold(video, *a)

    monkeypatch.setattr(sound_peaks, "hold", watched)
    heard, mix, same = film(tmp_path, "film", bitrate, sound)
    raised, picture = judge(left_alone)
    assert raised["TP"] > mix["TP"] + RAISED_DB, "the film's encode did not raise the peak that the sound's own did"
    assert heard["TP"] < raised["TP"]
    assert heard["TP"] <= mix["TP"] + sound_peaks.ALLOWED_DB + 0.1 and heard["clipped"] == 0
    # against the same encode left alone: FFmpeg 9.1 by itself makes 320k half a dB quieter than the mix
    assert abs(heard["I"] - raised["I"]) <= 0.2 and heard["dur"] == raised["dur"]
    assert same == picture
    assert not list(tmp_path.glob("*.sound"))


@pytest.mark.parametrize("volume", [0.8, 0.2])
def test_a_sound_that_kept_its_peaks_is_left_alone(tmp_path, monkeypatch, volume):
    import soundfile as sf

    mix, out = tmp_path / "mix.wav", tmp_path / "out.mp4"
    t = np.arange(RATE * 2) / RATE
    sf.write(mix, volume * np.sin(2 * np.pi * 220 * t).astype(np.float32), RATE, subtype="FLOAT")
    atomic_ffmpeg(out, "-f", "lavfi", "-i", "color=s=64x64:r=30:d=2", "-i", mix, "-c:v", "libx264", *ff.AAC, "-b:a", "384k")
    before = out.read_bytes()
    peaks, measured = sound_peaks._peaks, []

    def measure(path, n):
        measured.append(path)
        return peaks(path, n)

    monkeypatch.setattr(sound_peaks, "_peaks", measure)
    monkeypatch.setattr(ff, "delivery_encode", lambda *a: pytest.fail("encoded again"))
    assert sound_peaks.hold(out, mix, 2.0, "384k") is False
    assert any(path != mix for path in measured)
    assert (mix in measured) == (volume > sound_peaks.QUIET)
    assert out.read_bytes() == before
    assert sound_peaks.hold(out, tmp_path / "none.wav", 2.0, "384k") is False  # nothing to compare with: qa judges it


def test_a_long_sound_is_turned_down_in_pieces(tmp_path, monkeypatch):
    """Two hours of sound are 3 GB: the dips are laid over it block by block, with the numbers of the whole."""
    import soundfile as sf

    sound = np.random.default_rng(1).uniform(-0.9, 0.9, (RATE * 5 - 1234, 2)).astype(np.float32)
    n, mix, out = RATE * 5, tmp_path / "mix.wav", tmp_path / "out.wav"
    sf.write(mix, sound, RATE, subtype="FLOAT")
    over, gains = np.array([0, 98, 99, 100, 101, 250, 499]), np.array([0.5, 0.9, 0.6, 0.7, 0.8, 0.4, 0.3], np.float32)
    whole = np.pad(sound, ((0, n - len(sound)), (0, 0))) * sound_peaks._dips(over, gains, n, RATE)[:, None]
    monkeypatch.setattr(sound_peaks, "_CHUNK_S", 1)
    sound_peaks._turned_down(mix, out, over, gains, n)
    assert np.array_equal(sf.read(out, dtype="float32")[0], whole)


def test_room_air_after_a_long_film_reads_it_in_pieces(tmp_path):
    import tracemalloc

    import soundfile as sf

    from rushes.stages.render import fill_tail

    src = tmp_path / "mix.wav"
    with sf.SoundFile(src, "w", RATE, 2, "FLOAT") as f:
        tone = np.repeat(0.2 * np.sin(np.arange(RATE) / 20), 2).reshape(-1, 2).astype(np.float32)
        for _ in range(600):
            f.write(tone)
        f.write(np.zeros((RATE, 2), np.float32))
    tracemalloc.start()
    out = fill_tail(src, tmp_path / "filled.wav")
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert out != src and peak < 0.35 * src.stat().st_size
    a, b = sf.read(src, dtype="float32")[0], sf.read(out, dtype="float32")[0]
    live = 600 * RATE
    assert a.shape == b.shape and np.array_equal(a[:live], b[:live]) and 0 < np.abs(b[live + RATE // 10 :]).max() < 0.02
