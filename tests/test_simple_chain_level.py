"""The simple sound chain's level (#1017): one gain for the whole edit, the loudness target met, the voice as bright as it
was, and levelling on its own when a peaky voice needs it."""

from __future__ import annotations

import numpy as np
import pytest
import soundfile as sf

from rushes.artifacts import read_artifact, write_artifact
from rushes.audiolab import tone_ratios
from rushes.pipeline import load_stages, run_stage
from rushes.util import which

from .conftest import has_ffmpeg
from .test_audio_chain import SR, _stage_ctx, speechlike
from .test_audio_harshness import _sample_voice

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
SIMPLE = {"audio.chain": "simple", "audio.denoise": "off", "audio.target_lufs": -14.0}


def peaky(seconds: float = 14.0, peak: float = 0.5, every: float = 0.9) -> tuple[np.ndarray, list[tuple[float, float]]]:
    """Speech with hard, short peaks in it, as on a radio or a close microphone, getting quieter and louder again."""
    x, words = speechlike(seconds, seed=4, room_db=-60.0, level=0.05)
    t = np.arange(len(x)) / SR
    x = x * 10 ** (4 * np.sin(2 * np.pi * t / 7) / 20)
    hit = np.hanning(144) * np.sin(2 * np.pi * 900 * np.arange(144) / SR)
    for a, _b in words[:: max(1, round(every * len(words) / seconds))]:
        k = round((a + 0.05) * SR)
        x[k : k + 144] += peak * hit
    return x.astype(np.float32), words


def then_loud(x: np.ndarray, seconds: float = 8.0, rms: float = 0.05) -> np.ndarray:
    noise = np.random.default_rng(1).standard_normal(round(seconds * SR)) * rms
    noise[: SR // 2] *= np.linspace(0, 1, SR // 2)
    return np.concatenate([x, np.clip(noise, -0.9, 0.9)]).astype(np.float32)


def gains(ctx, words: list[tuple[float, float]]) -> np.ndarray:
    """Delivered sound against the finished voice, per 0.1 s inside the words (dB)."""
    bus, _ = sf.read(ctx.w("voice_bus.wav"), dtype="float32")
    mix = sf.read(ctx.w("mix.wav"), dtype="float32", always_2d=True)[0].mean(1)
    n, out = SR // 10, []
    for a, b in words:
        for i in range(round(a * SR), min(round(b * SR), len(bus)) - n, n):
            v, m = bus[i : i + n], mix[i : i + n]
            out.append(20 * np.log10(max(1e-6, float(v @ m) / float(v @ v))))
    return np.array(out)


@pytest.fixture(params=["ffmpeg-normalize", "ffmpeg"])
def normaliser(request, monkeypatch) -> str:
    if request.param == "ffmpeg-normalize":
        if not which("ffmpeg-normalize"):
            pytest.skip("needs ffmpeg-normalize")
    else:
        monkeypatch.setattr("rushes.stages.audio.which", lambda name: None)
    return request.param


@pytest.mark.parametrize("compress", [True, False])
@pytest.mark.parametrize("loud", [True, False])
def test_the_voice_keeps_one_gain(ctx_factory, normaliser, compress, loud):
    x, words = peaky()
    ctx = _stage_ctx(ctx_factory, then_loud(x) if loud else x, words, **SIMPLE, **{"audio.compress": compress})
    assert run_stage(ctx, load_stages()["audio"])
    rep, g = read_artifact(ctx.w("audio.json"), "audio"), gains(ctx, words)
    assert g.max() - g.min() <= 3.0, "the volume of the voice wanders"
    spread = np.percentile(g, 95) - np.percentile(g, 5)
    assert spread <= 1.0, "only single peaks may be limited"
    assert abs(rep["out"]["I"] + 14.0) <= 1.0 and rep["out"]["TP"] <= -1.0
    assert rep["limiter_max_db"] <= 3.0


def test_a_loud_passage_cannot_supply_missing_room_tone(ctx_factory):
    x, words = _sample_voice(0.8, 2.0)
    ctx = _stage_ctx(ctx_factory, then_loud(x, rms=0.2), words, **SIMPLE)
    edl = read_artifact(ctx.w("edl.json"), "edl")
    (piece,) = edl["pieces"]
    edl["pieces"] = [
        piece | {"src1": 2.0, "out1": 2.0, "f1": 60},
        piece | {"src0": 2.0, "out0": 2.0, "f0": 60, "sids": [], "loud": True},
    ]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    assert run_stage(ctx, load_stages()["audio"])
    rep = read_artifact(ctx.w("audio.json"), "audio")
    assert rep["in"]["floor_pause"] is None
    assert rep["out"]["floor_pause"] is None


def test_a_peaky_voice_is_levelled_without_a_setting_and_says_why(ctx_factory):
    x, words = peaky(peak=0.7)
    ctx = _stage_ctx(ctx_factory, then_loud(x), words, **SIMPLE, **{"audio.compress": False})
    assert run_stage(ctx, load_stages()["audio"])
    rep = read_artifact(ctx.w("audio.json"), "audio")
    assert "into the limiter" in rep["levelling"]["why"]
    assert any("levelling" in s and rep["levelling"]["why"] in s for s in rep["steps"])
    assert rep["pass"] and rep["limiter_max_db"] <= 3.0


def test_a_voice_that_fits_is_not_levelled(ctx_factory):
    x, words = speechlike(10.0, seed=2, room_db=-70.0)
    ctx = _stage_ctx(ctx_factory, x, words, **{**SIMPLE, "audio.target_lufs": -23.0, "audio.compress": False})
    assert run_stage(ctx, load_stages()["audio"])
    rep = read_artifact(ctx.w("audio.json"), "audio")
    assert "levelling" not in rep and rep["limiter_max_db"] == 0.0
    g = gains(ctx, words)
    assert g.max() - g.min() <= 0.05


def test_a_level_that_cannot_be_reached_fails_with_the_same_gate(ctx_factory):
    """The limiter stops at 3 dB: the target is missed and says so, instead of a crushed sound."""
    from rushes.stages.audio import fit_peaks

    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    x = np.zeros(6 * SR, np.float32)
    x[:: SR // 4] = 0.9
    x += 0.004 * np.sin(2 * np.pi * 440 * np.arange(len(x)) / SR).astype(np.float32)
    sf.write(ctx.w("a.wav"), x, SR, subtype="FLOAT")
    fit = fit_peaks(ctx.w("a.wav"), ctx.w("b.wav"), -14.0, -1.5, cap=False)
    assert not fit["fits"] and fit["limited_db"] > 3.0 and not ctx.w("b.wav").exists()
    fit = fit_peaks(ctx.w("a.wav"), ctx.w("b.wav"), -14.0, -1.5, cap=True)
    assert fit["fits"] and fit["limited_db"] <= 3.1 and ctx.w("b.wav").exists()


@pytest.mark.parametrize("gain", [0.3, 1.0, 5.0])
def test_levelling_leaves_the_voice_as_bright_as_it_was(ctx_factory, gain):
    """A fixed threshold lifted the treble of a hot take by up to 6 dB; the check for a harsh voice allows 1 dB."""
    x, words = speechlike(12.0, seed=6, room_db=-60.0, level=0.08)
    ctx = _stage_ctx(ctx_factory, x * gain, words, **SIMPLE, **{"audio.compress": True})
    assert run_stage(ctx, load_stages()["audio"])
    src, _ = sf.read(ctx.w("voice_edit.wav"), dtype="float32")
    bus, _ = sf.read(ctx.w("voice_bus.wav"), dtype="float32")
    assert tone_ratios(bus, SR)["hf_ratio"] - tone_ratios(src, SR)["hf_ratio"] <= 1.0


@pytest.mark.parametrize("music", [True, False])
def test_the_closing_words_message_names_music_only_when_there_is_some(music):
    from rushes.audio.soundrun import has_music
    from rushes.failed_checks import failed_checks

    assert has_music({"steps": ["highpass", "music bed a.mp3, ducked"] if music else ["highpass"]}) is music
    (check,) = failed_checks(["final_dialogue"], {"final_dialogue_change_db": 3.5, "final_dialogue_music": music})
    assert ("music" in check["fix"]) is music
    assert check["profile_key"] == ("sound.music_under_db" if music else None)
