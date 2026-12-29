"""A recording with nothing on its sound track (digital silence, faint hiss, or no track) goes through a run (#983)."""

from __future__ import annotations

import json
import shutil

import numpy as np
import pytest
import soundfile as sf

from rushes.artifacts import read_artifact, write_artifact
from rushes.audio import chain, soundscape
from rushes.audio.dsp import integrated_loudness
from rushes.pipeline import Ctx
from rushes.profiles import load

SR = 48000
ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def _sound(kind: str, seconds: float = 8.0) -> np.ndarray:
    """Digital silence, or a camera without a microphone: hiss around -80 dBFS."""
    n = int(seconds * SR)
    if kind == "silent":
        return np.zeros(n, np.float32)
    return (np.random.default_rng(1).standard_normal(n) * 1e-4).astype(np.float32)


def _ctx(tmp_path, stage: str, **values) -> Ctx:  # noqa: ANN003
    (tmp_path / "take").mkdir(exist_ok=True)
    prof = load("talking-head", hardware="cpu")
    prof.values.update(values)
    ctx = Ctx(take=tmp_path / "take", outdir=tmp_path / "run", profile=prof)
    ctx.stage = stage
    return ctx


@ffmpeg_only
@pytest.mark.parametrize("kind", ["silent", "hiss"])
def test_the_recogniser_never_hears_an_empty_track(tmp_path, monkeypatch, kind):
    from rushes.stages import transcribe as T

    ctx = _ctx(tmp_path, "transcribe", **{"transcribe.engine": "whisper.cpp"})
    sf.write(ctx.w("voice.wav"), _sound(kind), SR, subtype="FLOAT")

    def invents(*_a, **_k):  # noqa: ANN002, ANN003
        return [{"w": "you", "t0": 7.5, "t1": 8.0}]

    monkeypatch.setattr(T, "whisper_cpp", invents)
    T.transcribe(ctx)
    assert read_artifact(ctx.w("words.json"), "words") == []


def test_what_whisper_cpp_writes_for_no_speech_is_no_word(tmp_path, monkeypatch):
    from rushes.stages import transcribe as T

    model = tmp_path / "ggml-small.en.bin"
    model.write_bytes(b"x")
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", str(model))
    monkeypatch.setenv("RUSHES_WHISPER_BIN", "whisper-cli")
    ctx = _ctx(tmp_path, "transcribe", **{"transcribe.language": "en"})
    heard = [" [", "BL", "ANK", "_AUDIO", "]", " Hello", " [", " Silence", " ]", " \u266a", " there."]
    tokens = [{"text": t, "offsets": {"from": 100 * i, "to": 100 * i + 90}} for i, t in enumerate(heard)]

    def fake(*_a, **_k):  # noqa: ANN002, ANN003
        ctx.w("whisper.json").write_text(json.dumps({"transcription": [{"tokens": tokens}]}), encoding="utf-8")

    monkeypatch.setattr(T, "run", fake)
    assert [w["w"] for w in T.whisper_cpp(ctx, ctx.w("voice16.wav"))] == ["Hello", "there."]


@ffmpeg_only
def test_a_video_with_no_sound_track_is_edited_as_a_silent_one(tmp_path):
    from rushes.stages.ingest import ingest

    from .conftest import atomic_ffmpeg

    ctx = _ctx(tmp_path, "ingest")
    video = ctx.take / "main.mp4"
    atomic_ffmpeg(video, "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p")
    ingest(ctx)
    voice, sr = sf.read(ctx.w("voice.wav"))
    assert sr == SR and abs(len(voice) / sr - 3.0) < 0.05 and not np.abs(voice).any()


@ffmpeg_only
@pytest.mark.parametrize("kind", ["silent", "hiss"])
@pytest.mark.parametrize("with_music", [True, False])
def test_the_voice_chain_raises_music_but_never_an_empty_track(tmp_path, kind, with_music):
    sf.write(tmp_path / "voice.wav", _sound(kind), SR, subtype="FLOAT")
    cfg = {}
    if with_music:
        t = np.arange(20 * SR) / SR
        sf.write(tmp_path / "bed.wav", (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), SR)
        cfg["music"] = str(tmp_path / "bed.wav")
    rep = chain.finish(tmp_path / "voice.wav", [], cfg, tmp_path / "work", no_speech=True)
    mix, sr = sf.read(tmp_path / "work" / "mix.wav")
    if with_music:
        assert integrated_loudness(mix, sr) == pytest.approx(chain.DEFAULTS["target_lufs"], abs=1.0)
        assert "nothing_to_level" not in rep
    else:
        assert rep["nothing_to_level"] and np.abs(mix).max() < 1e-3


@ffmpeg_only
@pytest.mark.parametrize("music", [True, False])
def test_the_audio_stage_passes_on_a_silent_take(tmp_path, music):
    from rushes.stages.audio import audio

    ctx = _ctx(tmp_path, "audio", **({} if music else {"sound.music": "none", "sound.ambience": "none"}))
    sf.write(ctx.w("voice.wav"), _sound("silent"), SR, subtype="FLOAT")
    pieces = [{"src0": 0.0, "src1": 8.0, "out0": 0.0, "out1": 8.0, "sids": [], "rush": "main", "f0": 0, "f1": 240}]
    edl = {"engine": "silence", "fps": 30.0, "out_fps": 30.0, "source": "take.mp4", "pieces": pieces, "runtime": 8.0}
    rest = {"source_duration": 8.0, "cut_sentences": [], "kept_sentences": [], "chapters": [], "topic": ""}
    write_artifact(ctx.w("edl.json"), "edl", edl | rest | {"reject": [], "warnings": []})
    write_artifact(ctx.w("words.json"), "words", [])
    audio(ctx)
    assert read_artifact(ctx.w("audio.json"), "audio")["pass"]


def test_an_edit_shorter_than_the_fades_still_gets_its_bed(tmp_path):
    """The reported crash: half a second of edit, one word near the end of the take, a head fade longer than the bed."""
    n = SR // 2
    y = np.ones((SR, 2), np.float32) * 0.1
    pick = {"chosen": "a", "t0": 0.0, "t1": 0.5}
    asset = type("A", (), {"origin": "pack"})()
    bed, _ = soundscape.music_bed(
        [pick], {"a": y}, {"a": asset}, np.zeros(n, np.float32), SR, np.zeros(500, bool), [(19.8, 20.0)],
        under_db=18.0, gap_db=6.0, attack=0.05, release=0.3, hold=0.5,
    )  # fmt: skip
    assert bed.shape == (n, 2)


def test_the_loudness_of_nothing_is_the_floor():
    assert integrated_loudness(np.zeros((0, 2), np.float32), SR) == -70.0


def test_hiss_never_ranks_the_highlights():
    from rushes.highlights import signals

    env = np.random.default_rng(1).uniform(-95, -75, 3000)
    assert "loudness" not in signals(30.0, envelope=env)
    assert "loudness" in signals(30.0, envelope=env + 60)
