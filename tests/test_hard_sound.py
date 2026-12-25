"""Sound as microphones and cables really leave it: one channel upside down, only one side, more channels than two."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import media
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.util import jload

from .conftest import SAMPLE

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


@pytest.mark.parametrize(("ends", "lead"), [(0.71, 60), (0.73, 60), (0.755, 0), (0.76, 0)])
def test_one_word_is_brought_to_its_level_without_leaning_on_the_limiter(tmp_path, ends, lead):
    """The first word of the sample take with quiet around it. Its loudness is the mean of a few blocks and jumps when one
    of them falls out of the measure; the limiter then worked for 26 to 35 % of the time, where the check allows 5 %."""
    from rushes.audio import chain

    src = tmp_path / "word.wav"
    cmd = ["ffmpeg", "-v", "error", "-ss", "0.4", "-t", "4", "-i", SAMPLE / "take.mp4", "-vn", "-ac", "1", "-ar", "48000"]
    word = f"afade=t=out:st={ends}:d=0.05,volume=0:enable='gt(t,0.8)',adelay={lead},atrim=0:1.4"
    subprocess.run([*cmd, "-af", word, "-c:a", "pcm_f32le", src], check=True)
    spoken = [(0.16 + lead / 1000, 0.72 + lead / 1000)]
    rep = chain.finish(src, spoken, {"target_lufs": -14.0}, tmp_path / "work")
    assert rep["limiter_share"] < 0.05 and abs(rep["out"]["I"] + 14.0) <= 1.0


@pytest.mark.parametrize("detector", ["installed", "missing"])
def test_a_talk_nobody_transcribed_still_gets_a_voice_finish(tmp_path, monkeypatch, detector):
    """No recogniser is installed: no words, but that is no proof that nobody speaks. The sample take itself could not be
    finished; its voice was treated as sound without speech, and the limiter worked 18 % of the time."""
    from rushes import listened
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages import audio as A

    ctx = _take(tmp_path, voice(), voice())
    ctx.stage = "audio"
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", "3.5", "-t", "8", "-i", SAMPLE / "take.mp4", "-vn", "-ac", "1", "-ar", "48000"]
    subprocess.run([*cmd, "-c:a", "pcm_f32le", ctx.w("voice.wav")], check=True)
    write_artifact(ctx.w("words.json"), "words", [])
    record = {"engine": "none", "words": 0, "sentences": 0, "timing": "none", "verbatim": False, "vocabulary": [], "unheard": []}
    write_artifact(ctx.w("transcribe.json"), "transcribe", record)
    spans = [(0.4, 5.0)] if detector == "installed" else None
    monkeypatch.setattr(listened, "speech_spans", lambda _p: spans)
    assert listened.transcript(ctx.w("words.json")) is None
    piece = {"rush": "main", "src0": 0.0, "src1": 8.0, "out0": 0.0, "out1": 8.0, "f0": 0, "f1": 200, "sids": []}
    edl = {"engine": "silence", "fps": 25.0, "out_fps": 25.0, "source": "main.mp4", "runtime": 8.0, "source_duration": 8.0}
    edl |= {k: [] for k in ("cut_sentences", "kept_sentences", "chapters", "reject", "warnings")}
    write_artifact(ctx.w("edl.json"), "edl", edl | {"pieces": [piece]})
    A.audio(ctx)  # raises when a gate fails
    rep = read_artifact(ctx.w("audio.json"), "audio")
    assert "no_speech" not in rep and rep["limiter_share"] < 0.05


@pytest.mark.parametrize(
    ("engine", "sound", "spans", "silent"),
    [
        ("none", "voice", [(0.4, 3.0)], False),
        ("none", "voice", None, False),
        ("none", "voice", [], True),  # the detector hears music or noise, no voice
        ("none", "nothing", None, True),
        ("none", "noise", None, True),
        ("faster-whisper", "voice", [(0.4, 3.0)], True),  # a recogniser listened and found no word
    ],
)
def test_no_words_mean_no_speech_only_when_somebody_listened(tmp_path, monkeypatch, engine, sound, spans, silent):
    import json

    from rushes import listened
    from rushes.audio import soundrun

    noise = 0.1 * np.random.default_rng(1).standard_normal(4 * RATE)
    x = {"voice": voice(), "noise": noise, "nothing": np.zeros(4 * RATE)}[sound]
    sf.write(tmp_path / "voice.wav", x.astype(np.float32), RATE, subtype="FLOAT")
    (tmp_path / "words.json").write_text('{"schema": "rushes.words/1", "words": []}')
    record = {"schema": "rushes.transcribe/1", "engine": engine, "timing": "none"}
    (tmp_path / "transcribe.json").write_text(json.dumps(record))
    monkeypatch.setattr(listened, "speech_spans", lambda _p: spans)
    assert soundrun.no_speech(listened.transcript(tmp_path / "words.json"), []) is silent


def test_joined_clips_keep_the_voice_of_the_one_that_is_upside_down(tmp_path):
    from rushes.artifacts import read_artifact

    v = voice()
    ctx = _take(tmp_path, v, v)
    (ctx.take / "main.mp4").rename(ctx.take / "clip1.mp4")
    _take(tmp_path, v, -v)
    (ctx.take / "main.mp4").rename(ctx.take / "clip2.mp4")
    ctx.profile.values["ingest.clips"] = "clip*"
    x = _heard(ctx)
    first, second = np.split(x[: len(x) // 2 * 2], 2)
    assert _loud(second) > 0.5 * _loud(first) > 0
    assert len(read_artifact(ctx.w("ingest.json"), "ingest")["clips"]) == 2


def test_the_waveform_shows_a_voice_whose_channels_cancel(tmp_path):
    pytest.importorskip("starlette")
    from rushes.serve.media import _base_peaks

    v = voice()
    ctx = _take(tmp_path, v, -v)
    peaks = _base_peaks(ctx.take / "main.mp4", "main.mp4", {}, 0)["peaks"]
    assert max(b for _a, b in peaks) > 0.1


def _with_a_burst(folder: Path, name: str, codec: str, loudest: float) -> Path:
    """Four seconds of a quiet tone with 20 ms of noise at ``loudest`` times full scale from 2 s on."""
    x = 0.2 * np.sin(2 * np.pi * 300 * np.arange(4 * 48000) / 48000)
    x[96000:96960] = loudest * np.sign(np.sin(2 * np.pi * 900 * np.arange(960) / 48000))
    sf.write(folder / "raw.wav", x.astype(np.float32), 48000, subtype="FLOAT")
    argv = ["ffmpeg", "-v", "error", "-y", "-i", folder / "raw.wav", "-c:a", codec, "-b:a", "256k", folder / name]
    subprocess.run(argv, check=True)
    return folder / name


def _voice_of(tmp_path, src: Path) -> tuple[np.ndarray, list[str]]:
    from rushes.media import audio_streams, probe
    from rushes.stages.ingest import _voice_track

    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    info: dict = {"warnings": []}
    _voice_track(ctx, info, src, audio_streams(probe(src)))
    return sf.read(ctx.w("voice.wav"), dtype="float32")[0], info["warnings"]


def test_a_burst_that_no_recording_can_hold_is_silenced(tmp_path):
    """Damaged sound can decode to a bang 20 times louder than a recording can be."""
    voice, warnings = _voice_of(tmp_path, _with_a_burst(tmp_path, "card.mp3", "libmp3lame", 20.0))
    assert np.abs(voice).max() < 1.0
    assert any("card.mp3" in w and "damaged at 2.0 s" in w for w in warnings)
    assert np.abs(voice[: int(1.9 * 48000)]).max() > 0.15 and np.abs(voice[int(2.1 * 48000) :]).max() > 0.15


@pytest.mark.parametrize(("name", "codec", "loudest"), [("loud.mp3", "libmp3lame", 1.0), ("field.wav", "pcm_f32le", 20.0)])
def test_a_loud_sound_that_a_recording_can_hold_stays(tmp_path, name, codec, loudest):
    voice, warnings = _voice_of(tmp_path, _with_a_burst(tmp_path, name, codec, loudest))
    assert np.abs(voice).max() > 0.8 * loudest and warnings == []


@settings(max_examples=40, deadline=None)
@given(at=st.lists(st.integers(0, 95_999), max_size=6), size=st.sampled_from([4.5, 300.0, float("nan"), float("inf")]))
def test_only_the_burst_and_a_moment_around_it_is_silenced(tmp_path_factory, at, size):
    from rushes.stages.ingest import BURST_PAD_S, silence_bursts

    wav = tmp_path_factory.mktemp("burst") / "v.wav"
    x = np.full(96_000, 0.5, np.float32)
    x[at] = size
    sf.write(wav, x, 48000, subtype="FLOAT")
    spans = silence_bursts(wav)
    y = sf.read(wav, dtype="float32")[0]
    assert len(y) == len(x) and bool(spans) == bool(at)
    assert np.isfinite(y).all() and (not at or not y[at].any())
    far = np.ones(len(x), bool)
    for k in at:
        far[max(0, k - round(BURST_PAD_S * 48000)) : k + round(BURST_PAD_S * 48000) + 1] = False
    assert (y[far] == 0.5).all()
