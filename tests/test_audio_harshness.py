"""Finding 30: the finished voice is never brighter (harsher) than its source. The de-esser acts on every "s", tone match
takes back brightness the chain added, and qa's ``harshness`` gate compares the master with the source voice."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from scipy import signal

from rushes.artifacts import read_artifact, write_artifact
from rushes.profiles import load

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


@pytest.mark.parametrize("changed_voice", [False, True])
@pytest.mark.parametrize("points", [False, True])
def test_tone_checks_only_the_words(ctx_factory, tmp_path, changed_voice, points):
    voice, words = speechlike(6.0, seed=8, level=0.03)
    noise = _bright(np.random.default_rng(1).normal(0, 0.3, 8 * SR), -10)
    ctx = ctx_factory()
    write_artifact(ctx.w("words_out.json"), "words_out", [[a, a if points else b, "go"] for a, b in words])
    source = np.concatenate([voice, noise])
    finished = np.concatenate([_bright(voice, 6), noise] if changed_voice else [voice, _bright(noise, 6)])
    r = _qa_run(ctx_factory, tmp_path, finished, source)
    assert r.gates["harshness"] is not changed_voice
    assert "harshness" not in r.warn_only
    if not changed_voice:
        assert r.gates["lowmid"] and r.gates["boom"]
        assert r.info["tone"]["source"] == r.info["tone"]["voice"]


def test_voice_times_stop_at_a_loud_cut(ctx_factory):
    from rushes.audiolab import word_samples
    from rushes.stages import audio, qa

    ctx = ctx_factory()
    pieces = [
        {"src0": 0, "src1": 1, "out0": 0, "out1": 1},
        {"src0": 3, "src1": 5, "out0": 1, "out1": 3, "loud": True},
    ]
    words = [
        {"t0": 0.2, "t1": 0.4, "w": "one", "unheard": True},
        {"t0": 0.99, "t1": 0.99, "w": "two"},
        {"t0": 3.2, "t1": 3.4, "w": "three"},
    ]
    write_artifact(ctx.w("words.json"), "words", words)
    r = qa.QARun(ctx, {}, ctx.w("mix.wav"), {})
    r._arts["work/edl.json"] = {"pieces": pieces}
    samples = np.arange(300)
    for times in (r.word_times, audio._words_out(ctx, pieces)):
        assert word_samples(samples, 100, times).tolist() == [99]


@pytest.mark.parametrize("chain", ["voice", "simple"])
@pytest.mark.parametrize("keep_words", [True, False])
def test_audio_and_qa_follow_the_same_words(ctx_factory, chain, keep_words):
    from rushes.stages import audio, qa

    from .test_sound_stage import OFF, _ctx

    voice, words = _sample_voice(0.6, 8.4)
    tail = 0.225 * np.tanh(np.random.default_rng(1).standard_normal(7 * SR))
    ctx = _ctx(ctx_factory, np.concatenate([voice * 0.45, tail]), words, **OFF, **{"audio.chain": chain, "qa.min_crest": 9.0})
    edl = read_artifact(ctx.w("edl.json"), "edl")
    (piece,) = edl["pieces"]
    start = 8.4 if keep_words else 0.0
    edl["runtime"] = start + 7
    edl["pieces"] = [piece | {"src1": 8.4, "out1": 8.4, "f1": 252}] if keep_words else []
    edl["pieces"].append(
        piece
        | {
            "src0": 8.4,
            "out0": start,
            "out1": start + 7,
            "f0": round(start * 30),
            "f1": round((start + 7) * 30),
            "sids": [],
            "loud": True,
        }
    )
    write_artifact(ctx.w("edl.json"), "edl", edl)
    audio.audio(ctx)
    rep = read_artifact(ctx.w("audio.json"), "audio")
    r = qa.QARun(ctx, ctx.profile.section("qa"), ctx.w("mix.wav"), {})
    qa.sound_gates(r)
    assert all(r.gates.values()), r.info
    if keep_words:
        assert {"harshness", "lowmid", "boom", "audio_offset"} <= r.gates.keys()
        if chain == "voice":
            assert rep["stages"]["bright_match"]["source_hf_ratio"] == r.info["tone"]["source"]["hf_ratio"]
            assert rep["stages"]["tone_match"]["source_hf_ratio"] == rep["in"]["hf_ratio"]
            assert rep["stages"]["warmth"]["mud_db"] == 0
        else:
            assert rep["levelling"]["tone_match"]["source_hf_ratio"] < -10
        return
    assert rep["no_speech"] and not {"crest", "pause_floor"} & rep["gates"].keys()
    assert rep["voice"]["speech_frac"] == 0 and rep["out"]["hf_ratio"] is None
    assert "no speech in this edit" in r.info["voice_dynamics"]
    assert r.info["tone"] == "not checked (no speech in this edit)"
    assert "not measured" in r.info["loudness"]["crest"]
    assert "not measured" in r.info["loudness"]["floor_pause"]
    assert "not measured" in r.info["audio_offset_ms"]
    assert not {"harshness", "lowmid", "boom", "audio_offset", "crest", "pause_floor"} & r.gates.keys()
    assert {"loudness", "true_peak", "no_clipping"} <= r.gates.keys()
    assert ("limiter" in r.gates) == (chain == "voice")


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


# ------------------------------------------------------------------------------------------------ a clip of a few seconds
def _sample_voice(t0: float, seconds: float, only: tuple[float, float] | None = None):  # noqa: ANN202
    """A stretch of the sample take's voice and its words in it."""
    import json
    import subprocess

    root = Path(__file__).parents[1] / "examples" / "sample-take"
    cut = ["-ss", str(t0), "-t", str(seconds), "-i", str(root / "take.mp4"), "-ar", str(SR), "-ac", "1", "-f", "f32le", "-"]
    x = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", *cut], capture_output=True, check=True).stdout, np.float32)
    words = [(w["t0"] - t0, w["t1"] - t0) for w in json.loads((root / "transcript.json").read_text(encoding="utf-8"))["words"]]
    return x, [(a, b) for a, b in words if a >= 0 and b <= seconds]


@pytest.mark.parametrize("change", ["tail", "harshness", "lowmid", "audio_offset"])
def test_voice_checks_follow_the_words_through_a_cut_and_intro(ctx_factory, change):
    from rushes.audiolab import tone_ratios
    from rushes.stages import qa

    ctx = ctx_factory(**load("talking-head").values)
    voice, words = _sample_voice(0.6, 8.4)
    voice = voice * 0.45
    tail = 0.225 * np.tanh(np.random.default_rng(1).standard_normal(7 * SR))

    def late(x):
        return np.pad(x, (round(0.020 * SR), 0))[: len(x)]

    finished = voice
    if change == "harshness":
        finished = _bright(voice, 9.0)
    elif change == "lowmid":
        finished = voice + 9 * signal.sosfiltfilt(signal.butter(3, [180, 340], "bandpass", fs=SR, output="sos"), voice)
    elif change == "audio_offset":
        finished = late(voice)
    source_tail = _bright(tail, -10) if change == "tail" else tail
    bus = np.concatenate([finished, late(tail) if change == "tail" else tail])
    sf.write(ctx.w("voice_edit.wav"), np.concatenate([voice, source_tail]), SR, subtype="FLOAT")
    sf.write(ctx.w("voice_bus.wav"), bus, SR, subtype="FLOAT")
    master = ctx.w("master.wav")
    sf.write(master, np.concatenate([np.zeros(SR), bus]), SR, subtype="FLOAT")
    r = qa.QARun(ctx, ctx.profile.section("qa"), master, {})
    pieces = [
        {"src0": 0.6, "src1": 9.0, "out0": 0.0, "out1": 8.4},
        {"src0": 11.0, "src1": 18.0, "out0": 8.4, "out1": 15.4, "loud": True},
    ]
    r._arts = {
        "work/words.json": [{"w": "go", "t0": a + 0.6, "t1": b + 0.6} for a, b in words],
        "work/edl.json": {"pieces": pieces, "fps": 60, "runtime": 15.4, "master_offset_s": 1.0},
        "out/master.json": {} if change == "audio_offset" else {"intro_frames": 60, "bumper_frames": 60},
        "work/audio.json": {"limiter_share": 0.0},
    }
    qa.sound_gates(r)
    tone = r.info["tone"]
    assert tone["source"] == tone_ratios(voice, SR, words)
    assert r.info["audio_offset_ms"]["value"] == pytest.approx(20 if change == "audio_offset" else 0, abs=0.1)
    assert tone["mix"]["hf_ratio"] == pytest.approx(tone["voice"]["hf_ratio"], abs=0.02)
    if change == "tail":
        assert tone["source"] == tone["voice"]
        assert {"harshness", "lowmid", "boom", "audio_offset", "crest", "pause_floor"} <= r.gates.keys()
        assert all(r.gates.values()), r.info
    else:
        assert not r.gates[change] and change not in r.warn_only


@pytest.mark.parametrize("duration", [0.02, 0.5])
def test_too_little_voice_cannot_be_measured_from_the_loud_tail(ctx_factory, duration):
    from rushes.stages import qa

    ctx = ctx_factory(**load("talking-head").values)
    x = np.random.default_rng(2).normal(0, 0.08, 3 * SR)
    if duration == 0.5:
        x[: SR // 2] = 0
    for name in ("voice_edit.wav", "voice_bus.wav"):
        sf.write(ctx.w(name), x, SR, subtype="FLOAT")
    r = qa.QARun(ctx, ctx.profile.section("qa"), ctx.w("voice_bus.wav"), {})
    r._arts = {
        "work/words_out.json": [[0.0, duration, "a"]],
        "work/edl.json": {"pieces": [{"out0": 0.0, "out1": duration}, {"out0": duration, "out1": 3.0, "loud": True}]},
        "work/audio.json": {"limiter_share": 0.0},
    }
    qa.sound_gates(r)
    for key in ("tone", "harshness", "audio_offset_ms", "voice_dynamics", "final_dialogue_change_db"):
        assert "not measured" in r.info[key]
    for key in ("crest", "floor_pause"):
        assert "not measured" in r.info["loudness"][key]
    assert not any(r.gates.get(k) for k in ("harshness", "lowmid", "boom", "audio_offset", "crest", "pause_floor"))
    assert "crest" not in r.gates
    assert any("not measured" in note for note in r.notices)


def _finished(tmp_path, x, words, **cfg):  # noqa: ANN001, ANN003, ANN202
    from rushes.audio.chain import finish
    from rushes.audiolab import tone_ratios

    src = tmp_path / "voice.wav"
    sf.write(src, x, SR, subtype="FLOAT")
    rep = finish(src, words, {"target_lufs": -14.0, "true_peak": -1.5, **cfg}, tmp_path / "w")
    bus, _ = sf.read(tmp_path / "w" / "voice_bus.wav", dtype="float32")
    return rep, bus, round(tone_ratios(bus, SR, words)["hf_ratio"] - tone_ratios(x, SR, words)["hf_ratio"], 2)


@pytest.mark.parametrize(("t0", "seconds"), [(0.6, 2.0), (37.5, 2.0), (0.6, 3.0)])
def test_a_clip_of_a_few_words_is_no_brighter_than_the_final_check_allows(tmp_path, t0, seconds):
    """#1007: tone match measured before the peaks were caught, and catching them made a short clip more than 1 dB brighter."""
    x, words = _sample_voice(t0, seconds)
    rep, _, delta = _finished(tmp_path, x, words)
    assert delta <= 1.0
    bright = rep["stages"]["bright_match"]
    excess = bright["before_hf_ratio"] - bright["source_hf_ratio"] - 1.0
    assert excess > 0 and excess < -bright["shelf_db"] < excess + 0.35  # and no more is taken than it needs
    assert rep["out"]["I"] == pytest.approx(-14.0, abs=0.5) and rep["out"]["TP"] <= -1.0
    _, _, airy = _finished(tmp_path, x, words, air_db=2.0)  # the final check compares with the recording, not with the shelf
    assert airy <= 1.0
    _, _, off = _finished(tmp_path, x, words, tone_match=False)
    assert off > 1.0  # a person who turned it off gets no shelf


def test_catching_peaks_again_must_improve_brightness():
    from rushes.audio.chain import bright_match, peak_catcher
    from rushes.audiolab import tone_ratios

    voice, _ = speechlike(1.1, seed=0)
    x, _ = peak_catcher(voice, SR, 8.0)
    before = tone_ratios(x, SR)["hf_ratio"]
    y, info = bright_match(x, SR, before - 1.12, 8.0)
    assert tone_ratios(y, SR)["hf_ratio"] <= before
    assert y is x and info["shelf_db"] == 0 and "peak_catcher" not in info
    assert info["after_hf_ratio"] == before


def test_a_final_bass_correction_cannot_undo_the_brightness_check(tmp_path, monkeypatch):
    from rushes.audio import chain

    original = chain.boom_match
    calls = []

    def boom(x, sr, ref, limit, words):
        calls.append(1)
        y, info = original(x, sr, ref, limit, words)
        return (y, info) if len(calls) == 1 else (_bright(x, 6.0), info | {"shelf_db": -1.0})

    monkeypatch.setattr(chain, "boom_match", boom)
    rep, _, delta = _finished(tmp_path, *_sample_voice(0.6, 3.0))
    bright = rep["stages"]["bright_match"]
    assert delta <= round(bright["before_hf_ratio"] - bright["source_hf_ratio"], 2)
    assert len(calls) == 2 and bright["shelf_db"] == 0
    assert len(rep["stages"]["boom_match"]["rounds"]) == 1  # only the first bass correction was kept


def test_a_voice_within_the_limit_keeps_every_sample():
    from rushes.audio.chain import bright_match
    from rushes.audiolab import tone_ratios

    x, _ = speechlike(6.0, seed=5, level=0.1)
    ref = tone_ratios(x, SR)["hf_ratio"]
    near = _bright(x, 1.0)
    y, info = bright_match(near, SR, ref, 16.0)
    assert y is near and info["shelf_db"] == 0.0
    y, info = bright_match(near, SR, ref, 16.0, limit=0.2)  # a stricter profile is asked, not a fixed number
    assert info["shelf_db"] < 0 and tone_ratios(y, SR)["hf_ratio"] - ref <= 0.2
    _, info = bright_match(_bright(x, 9.0), SR, ref, 16.0)
    assert info["shelf_db"] == -4.0  # never more than this


def test_a_voice_that_stays_too_bright_is_said(tmp_path, monkeypatch):
    from rushes.audio import chain

    monkeypatch.setattr(chain, "TONE_MAX", 0.1)
    rep, _, delta = _finished(tmp_path, *_sample_voice(37.5, 2.0))
    assert delta > 1.0 and rep["stages"]["bright_match"]["limit_reached"]
    assert any(w.startswith("brightness match: still") for w in rep["warnings"])


def test_both_shelves_share_one_budget(tmp_path, monkeypatch):
    from rushes.audio import chain

    rooms = []
    real = chain.bright_match
    monkeypatch.setattr(
        chain,
        "bright_match",
        lambda x, sr, ref, over, limit, cap, **kw: rooms.append(cap) or real(x, sr, ref, over, limit, cap, **kw),
    )
    rep, _, _ = _finished(tmp_path, *_sample_voice(37.5, 3.0))
    first, last = (rep["stages"][k]["shelf_db"] for k in ("tone_match", "bright_match"))
    assert first < 0 and rooms == [pytest.approx(chain.TONE_MAX + first)] and -first - last <= chain.TONE_MAX


def test_the_bass_stays_in_its_limit_when_the_treble_is_taken_back(tmp_path, monkeypatch):
    """A cut in the treble is a larger share of bass: the bass check is asked again behind it."""
    from rushes.audio import chain

    asked = []
    real = chain.boom_match
    monkeypatch.setattr(chain, "boom_match", lambda *a, **k: asked.append(1) or real(*a, **k))
    x, words = _sample_voice(0.6, 3.0)
    rep, _, _ = _finished(tmp_path, x, words)
    assert rep["stages"]["bright_match"]["shelf_db"] < 0 and len(asked) >= 2
    boom = rep["stages"]["boom_match"]
    assert boom["after_sub150_ratio"] <= boom["limit_db"]


@pytest.mark.parametrize(
    ("words", "treble", "stops"),
    [
        ([[1.0, 1.5, "Yes."]], 3.0, False),
        ([[1.0, 1.5, "Yes."]], 9.0, True),  # nothing the chain does by itself: it really is harsh
        ([[1.0, 1.3, "We"], [1.4, 1.8, "did."], [2.0, 2.4, "Yes."]], 3.0, True),
        ([], 3.0, True),  # no word times: nothing says that the speech is short
        ([[0.5 * k, 0.5 * k, "x"] for k in range(9)], 3.0, True),  # words without a length are no short speech either
        ([[0.3 * k, 0.3 * k + 0.03, "x"] for k in range(20)], 3.0, True),
    ],
    ids=["half a second", "really harsh", "a second and more", "no times", "no lengths", "rough times"],
)
def test_qa_only_remarks_on_a_bright_voice_when_there_is_less_than_a_second_of_speech(
    ctx_factory, tmp_path, words, treble, stops
):
    from rushes.stages import qa

    x, _ = speechlike(6.0, seed=8, level=0.1)
    ctx = ctx_factory()
    ctx.w("x").parent.mkdir(parents=True, exist_ok=True)
    sf.write(ctx.w("voice_edit.wav"), x, SR, subtype="FLOAT")
    sf.write(ctx.w("voice_bus.wav"), _bright(x, treble), SR, subtype="FLOAT")
    r = qa.QARun(ctx=ctx, Q={"max_harshness": 1.0}, master=Path("unused.mp4"), probe={})
    r._arts |= {"speech": words, "work/words.json": None}
    qa.harshness_check(r, ctx.w("voice_bus.wav"))
    assert r.gates["harshness"] is False  # the limit is the same, and what was measured is recorded
    assert ("harshness" in r.warn_only) is not stops
    assert any("this is a remark" in n for n in r.notices) is not stops
