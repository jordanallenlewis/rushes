"""Long float WAVs keep every frame, including the last sample on each channel."""

import sys

import numpy as np
import pytest
import soundfile as sf

from rushes.audio import chain, wav
from rushes.contract import RushesError
from rushes.render.compose import trim_audio
from rushes.stages import audio, ingest

from .conftest import has_ffmpeg

SR = 48000


def _seek_last(f, frames):
    """Only the header and the last frame occupy disk space."""
    if sys.platform == "win32":
        from .test_serve_media import _make_sparse

        with open(f.name, "r+b") as out:
            _make_sparse(out)
    f.seek(frames - 1)


def test_190_minute_stereo_mix(tmp_path, monkeypatch):
    src, dst = tmp_path / "voice.wav", tmp_path / "mix_fit.wav"
    sf.write(src, np.zeros(48, np.float32), SR, subtype="FLOAT")
    frames = 190 * 60 * SR
    marker = np.array([0.25, -0.5], dtype=np.float32)
    stereo = np.broadcast_to(marker, (frames, 2))
    monkeypatch.setattr(audio.voice_chain, "mix_bus", lambda *_: stereo)
    monkeypatch.setattr(audio.voice_chain, "integrated_loudness", lambda *_: -80)
    monkeypatch.setattr(audio.voice_chain, "peak_blocks", lambda *_: np.array([0.5]))
    write = sf.SoundFile.write

    def sparse(f, data):
        _seek_last(f, len(data))
        write(f, data[-1:])

    monkeypatch.setattr(sf.SoundFile, "write", sparse)
    audio.fit_peaks(src, dst, -14, -1, cap=True)
    with sf.SoundFile(dst) as f:
        assert f.frames == 547_200_000
        assert f.format == "RF64"
        f.seek(frames - 1)
        np.testing.assert_array_equal(f.read(1)[0], marker)
    tail, rate = wav.read(dst, start=frames - 1, stop=frames + 1)
    assert rate == SR
    np.testing.assert_array_equal(tail, [marker])
    if has_ffmpeg():
        last = tmp_path / "last.wav"
        trim_audio(dst, 190 * 60 - 1, 30, 30, last)
        samples, rate = wav.read(last)
        assert rate == SR and samples.shape == (SR, 2)
        np.testing.assert_array_equal(samples[-1], marker)


def test_short_write_stops_the_mix(tmp_path, monkeypatch):
    src, dst = tmp_path / "voice.wav", tmp_path / "mix_fit.wav"
    sf.write(src, np.zeros(SR, np.float32), SR, subtype="FLOAT")
    write = sf.SoundFile.write
    monkeypatch.setattr(sf.SoundFile, "write", lambda f, data: write(f, data[:-1]))
    with pytest.raises(RushesError, match="mix_fit.wav") as error:
        audio.fit_peaks(src, dst, -14, -1, cap=True)
    assert "47999" in str(error.value) and "48000" in str(error.value)
    assert error.value.fix and not dst.exists()


@pytest.mark.parametrize("fmt", ["WAV", "RF64"])
@pytest.mark.parametrize("joins", ["crossfade", "fade"])
def test_truncated_voice_is_not_filled_with_silence(tmp_path, fmt, joins):
    src, dst = tmp_path / "voice.wav", tmp_path / "voice_edit.wav"
    sf.write(src, np.ones(SR, np.float32), SR, subtype="FLOAT", format=fmt)
    with src.open("r+b") as f:
        f.truncate(src.stat().st_size - 4)
    # libsndfile can reduce both its frame count and the samples returned by a read.
    piece = {"src0": 0, "src1": 1, "out0": 0, "out1": 1}
    with pytest.raises(RushesError, match="voice.wav") as error:
        audio.splice(src, [piece], 30, dst, joins=joins)
    assert error.value.fix and not dst.exists()


def test_short_join_keeps_the_previous_voice(ctx_factory, monkeypatch):
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    dst = ctx.w("voice.wav")
    sf.write(dst, np.array([0.25]), SR, subtype="FLOAT")
    info = {"clips": [{"t0": 0, "t1": 0.25}, {"t0": 0.25, "t1": 1}]}
    clips = [ctx.take / "a.mp4", ctx.take / "b.mp4"]
    monkeypatch.setattr(ingest, "open_recording", lambda _: {"streams": []})
    write = sf.SoundFile.write
    monkeypatch.setattr(sf.SoundFile, "write", lambda f, data: write(f, data[:-1]))
    with pytest.raises(RushesError, match="voice.wav.*47998.*48000"):
        ingest._voice_track(ctx, info, ctx.w("joined.mkv"), [{}], clips=clips)
    np.testing.assert_array_equal(sf.read(dst)[0], [0.25])


def test_a_short_read_fails_even_with_a_valid_header(tmp_path, monkeypatch):
    path = tmp_path / "voice.wav"
    sf.write(path, np.zeros(SR, np.float32), SR, subtype="FLOAT")
    read = sf.SoundFile.read
    monkeypatch.setattr(sf.SoundFile, "read", lambda f, *a, **k: read(f, *a, **k)[:-1])
    with pytest.raises(RushesError, match="47999.*48000"):
        wav.read(path)
    with pytest.raises(RushesError, match="47999.*48000"):
        wav.check(path, SR)


def test_unreadable_wav_names_the_file(tmp_path):
    path = tmp_path / "mix.wav"
    path.write_bytes(b"RIFF")
    with pytest.raises(RushesError, match="mix.wav") as error:
        wav.read(path)
    assert error.value.fix


@pytest.mark.parametrize(
    ("frames", "channels", "fmt"),
    [
        (3600 * SR, 2, "WAV"),
        (3 * 3600 * SR, 2, "WAV"),
        (536_870_901, 2, "WAV"),  # Last stereo frame count that fits including the float WAV header.
        (536_870_902, 2, "RF64"),
        (6 * 3600 * SR, 2, "RF64"),
        (6 * 3600 * SR, 1, "WAV"),
        (10 * 3600 * SR, 1, "RF64"),
        (10 * 3600 * SR, 2, "RF64"),
    ],
)
def test_float_tracks_keep_the_last_sample(tmp_path, frames, channels, fmt):
    path = tmp_path / "track.wav"
    marker = np.array([[0.25, -0.5]], dtype=np.float32)[:, :channels]
    with wav.writer(path, SR, channels, frames) as f:
        _seek_last(f, frames)
        f.write(marker)
    with sf.SoundFile(path) as f:
        assert (f.frames, f.samplerate, f.channels, f.format, f.subtype) == (frames, SR, channels, fmt, "FLOAT")
        f.seek(frames - 1)
        np.testing.assert_array_equal(f.read(1, always_2d=True), marker)


def test_old_oversized_wav_is_rejected_before_padding(tmp_path):
    path = tmp_path / "mix.wav"
    with sf.SoundFile(path, "w", SR, 2, "FLOAT", format="WAV") as f:
        _seek_last(f, 547_200_000)
        f.write([[0.25, -0.5]])
    with pytest.raises(RushesError, match="mix.wav"):
        wav.read(path, start=547_199_999, stop=547_200_000)


@pytest.mark.parametrize("size", [0, 0xFFFFFFFF, None])
def test_music_with_a_wrong_size_in_its_header_still_plays(tmp_path, size):
    """Recorders that stopped early and old programs write such files. Only Rushes' own work files must be exact."""
    path = tmp_path / "music.wav"
    sf.write(path, np.full((4800, 2), 0.25), SR, subtype="PCM_16")
    data = bytearray(path.read_bytes())
    data[4:8] = (len(data) if size is None else size).to_bytes(4, "little")
    path.write_bytes(data)
    assert chain._load_stereo(path, SR).shape == (4800, 2)
