"""Finding 30: the finished voice is never brighter (harsher) than its source. The de-esser acts on every "s", tone match
takes back brightness the chain added, and qa's ``harshness`` gate compares the master with the source voice."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from scipy import signal

from .conftest import has_ffmpeg
from .test_audio_chain import SR, speechlike

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


def _bright(x: np.ndarray, db: float) -> np.ndarray:
    from rushes.audio.dsp import highshelf_sos

    return signal.sosfilt(highshelf_sos(4000, db, SR), x).astype(np.float32)


def test_hf_ratio_reads_a_treble_boost():
    from rushes.audiolab import speech_hf_ratio

    x, _ = speechlike(6.0, seed=4, level=0.1)
    assert speech_hf_ratio(_bright(x, 6.0), SR) - speech_hf_ratio(x, SR) > 3.0
    assert speech_hf_ratio(np.zeros(100, np.float32), SR) is None


def test_highshelf_cuts_only_the_top():
    from rushes.audio.dsp import highshelf_sos

    w, h = signal.sosfreqz(highshelf_sos(4000, -4.0, SR), worN=[500, 1000, 12000], fs=SR)
    g = 20 * np.log10(np.abs(h))
    assert abs(g[0]) < 0.2 and abs(g[1]) < 0.4 and g[2] == pytest.approx(-4.0, abs=0.3)


def test_tone_match_takes_back_added_brightness_and_never_boosts():
    from rushes.audio.chain import TONE_TOL, tone_match
    from rushes.audiolab import speech_hf_ratio

    x, _ = speechlike(6.0, seed=5, level=0.1)
    ref = speech_hf_ratio(x, SR)
    y, info = tone_match(_bright(x, 3.0), SR, ref)
    assert info["shelf_db"] < 0
    assert speech_hf_ratio(y, SR) - ref <= TONE_TOL
    dark = _bright(x, -3.0)
    z, info = tone_match(dark, SR, ref)
    assert info["shelf_db"] == 0.0 and z is dark


def test_deesser_catches_a_quiet_s_relative_to_the_voice():
    """An "s" well under loud speech (the old absolute threshold never saw it) still comes down when it dominates the
    voice at that moment."""
    from rushes.audio.chain import deesser

    rng = np.random.default_rng(7)
    n = 6 * SR
    t = np.arange(n) / SR
    vowel = 0.3 * np.sin(2 * np.pi * 300 * t) * ((t % 1.0) < 0.5)  # loud vowels, half of each second
    hf = signal.sosfilt(signal.butter(4, [5500, 8500], "bandpass", fs=SR, output="sos"), rng.standard_normal(n))
    s_on = ((t % 1.0) > 0.6) & ((t % 1.0) < 0.72)  # an "s" after each vowel, 12 dB or more under it
    x = (vowel + 0.04 * hf * s_on).astype(np.float32)
    y, info = deesser(x, SR, band_hz=(5000, 9000))
    from .test_audio_chain import _band_db

    assert _band_db(x[s_on], 5500, 8500) - _band_db(y[s_on], 5500, 8500) >= 1.5
    assert info["max_db"] <= 8.0


def test_finish_is_not_brighter_than_its_source(tmp_path):
    from rushes.audio.chain import finish
    from rushes.audiolab import speech_hf_ratio

    x, words = speechlike(10.0, seed=6, room_db=-75.0, level=0.1)
    x = _bright(x, 4.0)  # a bright, sibilant mic
    src = tmp_path / "voice.wav"
    sf.write(src, x, SR, subtype="FLOAT")
    rep = finish(src, words, {"target_lufs": -14.0, "true_peak": -1.5}, tmp_path / "w")
    y, _ = sf.read(tmp_path / "w" / "mix.wav", dtype="float32")
    assert speech_hf_ratio(y, SR) - speech_hf_ratio(x, SR) <= 1.0
    pc = rep["stages"]["peak_catcher"]
    assert pc["gr_p99_db"] <= pc["gr_max_db"]  # gain-reduction stats are reported (real takes: docs, task report)
    assert rep["out"]["I"] == pytest.approx(-14.0, abs=0.5) and rep["out"]["TP"] <= -1.0


def _qa_run(ctx_factory, tmp_path, master: np.ndarray, source: np.ndarray, **Q):  # noqa: ANN001, ANN202
    from rushes.stages import qa

    ctx = ctx_factory()
    ctx.w("x").parent.mkdir(parents=True, exist_ok=True)
    sf.write(ctx.w("voice_edit.wav"), source, SR, subtype="FLOAT")
    sf.write(ctx.w("voice_bus.wav"), master, SR, subtype="FLOAT")  # the gates read the voice bus
    wav = tmp_path / "delivered.wav"
    sf.write(wav, np.stack([master, master], 1), SR, subtype="FLOAT")
    r = qa.QARun(ctx=ctx, Q={"max_harshness": 1.0, **Q}, master=Path("unused.mp4"), probe={})
    qa.harshness_check(r, wav)
    return r


def test_qa_harshness_gate_fails_a_brighter_master_and_logs_both_numbers(ctx_factory, tmp_path):
    x, _ = speechlike(6.0, seed=8, level=0.1)
    r = _qa_run(ctx_factory, tmp_path, _bright(x, 6.0), x)
    assert r.gates["harshness"] is False
    h = r.info["harshness"]
    assert h["delta_db"] == pytest.approx(h["voice_hf_ratio"] - h["source_hf_ratio"], abs=0.02) and h["delta_db"] > 1.0
    ok = _qa_run(ctx_factory, tmp_path, x * np.float32(2.0), x)  # louder, same tone
    assert ok.gates["harshness"] is True


def test_qa_harshness_passes_highpass_only(ctx_factory, tmp_path):
    t = np.arange(3 * SR) / SR
    source = np.sin(2 * np.pi * 60 * t) + np.sin(2 * np.pi * 800 * t) + 0.1 * np.sin(2 * np.pi * 6000 * t)
    voice = signal.sosfilt(signal.butter(4, 120, "highpass", fs=SR, output="sos"), source)
    r = _qa_run(ctx_factory, tmp_path, voice, source)
    assert r.gates["harshness"] is True
    assert r.info["harshness"]["delta_db"] == pytest.approx(0, abs=0.05)


def test_qa_harshness_without_a_spliced_voice_is_not_checked(ctx_factory, tmp_path):
    from rushes.stages import qa

    ctx = ctx_factory()
    r = qa.QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={})
    qa.harshness_check(r, tmp_path / "none.wav")
    assert "harshness" not in r.gates and r.info["harshness"].startswith("not checked")


def test_qa_tone_gates_read_the_voice_bus_not_a_mix_with_a_music_bed(ctx_factory, tmp_path):
    """A bright music bed 18 dB under the voice moves the delivered mix's ratios by several dB; the gates judge the voice
    chain (voice_bus vs voice_edit), so a neutral chain passes and a brightened voice bus still fails. The mix's
    numbers are recorded as information."""
    from rushes.audio.chain import finish
    from rushes.stages import qa

    x, words = speechlike(10.0, seed=9, room_db=-75.0, level=0.1, sib=False)  # a dark voice, like a real one
    rng = np.random.default_rng(2)
    t = np.arange(len(x)) / SR
    bed = 0.05 * (np.sin(2 * np.pi * 220 * t) + 0.5 * np.sin(2 * np.pi * 330 * t)) + 0.3 * signal.sosfilt(
        signal.butter(2, 6000, "highpass", fs=SR, output="sos"), rng.standard_normal(len(t))
    )  # a chord with a bright shimmer: far brighter than the voice above 5 kHz
    music = tmp_path / "bed.wav"
    sf.write(music, np.stack([bed, bed], 1).astype(np.float32), SR, subtype="FLOAT")
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    sf.write(ctx.w("voice_edit.wav"), x, SR, subtype="FLOAT")
    finish(ctx.w("voice_edit.wav"), words, {"music": str(music), "music_duck_db": 18.0, "duck_db": 0.0}, ctx.work)
    r = qa.QARun(ctx=ctx, Q={"max_harshness": 1.0}, master=Path("unused.mp4"), probe={})
    qa.harshness_check(r, ctx.w("mix.wav"))
    t_ = r.info["tone"]
    assert t_["mix"]["hf_ratio"] - t_["voice"]["hf_ratio"] > 1.0  # the bed alone moves the mix past the gate's limit
    assert r.gates["harshness"] is True, t_
    b, _ = sf.read(ctx.w("voice_bus.wav"), dtype="float32")
    sf.write(ctx.w("voice_bus.wav"), _bright(b, 6.0), SR, subtype="FLOAT")
    r2 = qa.QARun(ctx=ctx, Q={"max_harshness": 1.0}, master=Path("unused.mp4"), probe={})
    qa.harshness_check(r2, ctx.w("mix.wav"))
    assert r2.gates["harshness"] is False


def test_a_much_darker_voice_is_a_dull_notice_not_a_failure(ctx_factory, tmp_path):
    x, _ = speechlike(6.0, seed=8, level=0.1)
    r = _qa_run(ctx_factory, tmp_path, _bright(x, -8.0), x)
    assert r.gates["harshness"] is True
    assert any("dull" in n and "audio.deesser" in n for n in r.notices)


def test_deesser_band_never_reaches_under_4500_hz():
    """Vowel-only input (no sibilants to find): the band's lower edge stays at or over 4.5 kHz, so the presence band
    (2-4.5 kHz) is never dulled."""
    from rushes.audio.chain import SIB_LOW, sibilance_band

    t = np.arange(4 * SR) / SR
    vowel = sum(np.sin(2 * np.pi * 150 * k * t) / k for k in range(1, 30)).astype(np.float32) * 0.3
    lo, hi = sibilance_band(vowel, SR)
    assert lo >= SIB_LOW == 4500.0 and hi <= 0.45 * SR


@pytest.mark.parametrize("transcript", ["empty", "missing", "broken", "edited_words", "source_words"])
def test_noise_only_skips_tone_gates_with_confirmed_empty_transcript(ctx_factory, tmp_path, transcript):
    from rushes.artifacts import write_artifact

    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    if transcript == "broken":
        ctx.w("words.json").write_text("{")
    elif transcript != "missing":
        words = [{"w": "go", "t0": 0.1, "t1": 0.4}] if transcript == "source_words" else []
        write_artifact(ctx.w("words.json"), "words", words)
    if transcript == "edited_words":
        write_artifact(ctx.w("words_out.json"), "words_out", [[0.1, 0.4, "go"]])
    noise = signal.sosfilt(signal.butter(2, 800, fs=SR, output="sos"), np.random.default_rng(5).normal(0, 0.2, SR * 3))
    r = _qa_run(ctx_factory, tmp_path, _bright(noise, 8), noise)
    if transcript == "empty":
        assert not {"lowmid", "boom", "harshness"} & r.gates.keys()
        assert r.info["tone"] == r.info["harshness"] == "not checked (no speech in this edit)"
    else:
        assert r.gates["harshness"] is False


# ------------------------------------------------------------------------------- one short sentence (#1007)
def _one_sentence(tmp_path) -> tuple[np.ndarray, list[tuple[float, float]], Path]:
    """The sample take's first sentence as the edit cuts it: 2.7 s, clean, nothing wrong with it."""
    from rushes.util import run

    from .conftest import SAMPLE

    raw, src = tmp_path / "raw.wav", tmp_path / "voice_edit.wav"
    run(["ffmpeg", "-v", "error", "-y", "-i", SAMPLE / "take.mp4", "-ac", 1, "-ar", SR, "-c:a", "pcm_f32le", raw])
    x = sf.read(raw, dtype="float32")[0][round(0.6 * SR) : round(3.2667 * SR)]
    sf.write(src, x, SR, subtype="FLOAT")
    said = [(0.9, 1.28), (1.34, 1.38), (1.44, 1.56), (1.64, 1.84), (1.94, 2.26), (2.34, 2.58)]
    return x, [(a - 0.6, b - 0.6) for a, b in said], src


def _over(bus: Path, x: np.ndarray) -> dict[str, float]:
    from rushes.audiolab import tone_ratios

    made, source = tone_ratios(sf.read(bus, dtype="float32")[0], SR), tone_ratios(x, SR)
    return {k: made[k] - source[k] for k in ("hf_ratio", "sub150_ratio")}


@pytest.mark.parametrize("air", [0.0, 2.0])
def test_one_short_clean_sentence_is_not_made_harsh(tmp_path, air):
    """The peaks of its vowels are caught and its bass is taken back after the brightness was matched: in a whole run that
    left it 1.07 dB over, with 1.0 allowed."""
    from rushes.audio.chain import finish

    x, words, src = _one_sentence(tmp_path)
    rep = finish(
        src, words, {"target_lufs": -14.0, "true_peak": -1.5, "level_lra": 4.0, "breaths_db": 9.0, "air_db": air}, tmp_path / "w"
    )
    over = _over(tmp_path / "w/voice_bus.wav", x)
    assert over["hf_ratio"] <= 0.6 and over["sub150_ratio"] <= 1.0, over
    assert rep["stages"]["end_match"]["shelf_db"] < 0
    assert rep["out"]["I"] == pytest.approx(-14.0, abs=0.5) and rep["out"]["crest"] > 9


def test_the_simple_chain_leaves_one_short_sentence_neither_harsh_nor_boomy(tmp_path):
    from rushes.stages.audio import level_voice

    x, _words, src = _one_sentence(tmp_path)
    voice = tmp_path / "voice.wav"
    voice.write_bytes(src.read_bytes())
    level_voice(voice, 14.91)
    over = _over(voice, x)
    assert over["hf_ratio"] <= 0.6 and over["sub150_ratio"] <= 1.0, over


def test_a_voice_that_is_right_at_the_end_is_not_touched(tmp_path):
    from rushes.audio.chain import match_at_the_end

    x, _words, _src = _one_sentence(tmp_path)
    y, info = match_at_the_end(x, SR, x, x, 14.91, -6.0)
    assert y is x and info["shelf_db"] == 0 and info["rounds"] == []
