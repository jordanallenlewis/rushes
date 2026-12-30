"""Warmth (audio.warmth*, on by default since the A/B/C listening test): a chest bell from the voice's own f0, a mud cut only on measured excess, light
oversampled saturation and parallel compression; and the qa tone gates (lowmid, boom) that keep it tasteful."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from scipy import signal

from .conftest import has_ffmpeg
from .test_audio_chain import SR, speechlike

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


def _voiced(f0: float, dur: float = 3.0, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(int(dur * SR)) / SR
    ph = 2 * np.pi * np.cumsum(f0 * (1 + 0.03 * np.sin(2 * np.pi * 0.5 * t))) / SR
    x = sum(np.sin(k * ph) / k for k in range(1, 25)) * (np.sin(2 * np.pi * 1.5 * t) > -0.3)
    return (0.1 * x + 1e-4 * rng.standard_normal(len(t))).astype(np.float32)


def _band(x: np.ndarray, lo: float, hi: float) -> float:
    y = signal.sosfiltfilt(signal.butter(4, [lo, hi], "bandpass", fs=SR, output="sos"), x.astype(np.float64))
    return float(10 * np.log10((y**2).mean() + 1e-24))


@pytest.mark.parametrize("f0", [95.0, 130.0, 210.0])
def test_voice_f0_is_the_median_pitch(f0):
    from rushes.audio.chain import voice_f0

    assert voice_f0(_voiced(f0), SR) == pytest.approx(f0, rel=0.05)


def test_voice_f0_of_noise_or_silence_is_none():
    from rushes.audio.chain import voice_f0

    assert voice_f0(np.zeros(SR, np.float32), SR) is None
    assert voice_f0(np.random.default_rng(1).standard_normal(2 * SR).astype(np.float32) * 0.1, SR) is None


def test_warmth_bell_follows_the_voice_and_adds_body():
    from rushes.audio.chain import warmth

    lo, hi = _voiced(100.0), _voiced(200.0)
    y, info = warmth(lo, SR, shelf_db=2.5)
    _, info_hi = warmth(hi, SR, shelf_db=2.5)
    assert 120 <= info["bell_hz"] < info_hi["bell_hz"] <= 200
    body = _band(y, 120, 200) - _band(lo, 120, 200)
    rest = _band(y, 1000, 3000) - _band(lo, 1000, 3000)
    assert 1.0 <= body <= 3.0 and abs(rest) < 0.3


def test_warmth_guard_measures_a_145_hz_voice_that_is_already_over_the_boom_cap():
    from rushes.audio.chain import warmth
    from rushes.audiolab import tone_ratios

    x = _voiced(145.0)
    assert tone_ratios(x, SR)["lowmid_ratio"] < -3.0
    y, info = warmth(x, SR, shelf_db=2.0, mud_cut=False)
    assert info["f0_hz"] == pytest.approx(145.0, rel=0.05)
    source, out = tone_ratios(x, SR), tone_ratios(y, SR)
    assert out["sub150_ratio"] <= -6.0 or out["sub150_ratio"] - source["sub150_ratio"] <= 1.0
    assert "source share under 150 Hz" in info["bell_reason"]


def test_warmth_guard_eases_a_90_hz_voice():
    from rushes.audio.chain import warmth

    _, info = warmth(_voiced(90.0), SR, shelf_db=2.0, mud_cut=False)
    assert info["f0_hz"] < 110.0
    assert info["bell_db"] < 2.0
    assert "eased" in info["bell_reason"]


def test_warmth_guard_eases_a_voice_with_dominant_150_to_400_hz_energy():
    from rushes.audio.chain import warmth
    from rushes.audio.dsp import peaking_sos
    from rushes.audiolab import tone_ratios

    x = signal.sosfilt(peaking_sos(250.0, 0.8, 6.0, SR), _voiced(145.0)).astype(np.float32)
    assert tone_ratios(x, SR)["lowmid_ratio"] > -3.0
    _, info = warmth(x, SR, shelf_db=2.0, mud_cut=False, f0=145.0)
    assert info["bell_db"] < 2.0
    assert "eased" in info["bell_reason"]


def test_disabled_warmth_guard_never_eases_the_bell():
    from rushes.audio.chain import warmth
    from rushes.audio.dsp import peaking_sos

    low = _voiced(90.0)
    body_heavy = signal.sosfilt(peaking_sos(250.0, 0.8, 6.0, SR), _voiced(145.0)).astype(np.float32)
    _, low_info = warmth(low, SR, shelf_db=2.0, mud_cut=False, guard=False)
    _, body_info = warmth(body_heavy, SR, shelf_db=2.0, mud_cut=False, f0=145.0, guard=False)
    assert low_info["bell_db"] == body_info["bell_db"] == 2.0
    assert "eased" not in low_info.get("bell_reason", "")
    assert "eased" not in body_info.get("bell_reason", "")


def test_mud_cut_only_on_measured_excess():
    from rushes.audio.chain import warmth
    from rushes.audio.dsp import peaking_sos

    x = _voiced(120.0)
    muddy = signal.sosfilt(peaking_sos(300, 1.0, 8.0, SR), x).astype(np.float32)
    _, clean = warmth(x, SR, shelf_db=0.0, mud_cut=True, ref=x)
    y, info = warmth(muddy, SR, shelf_db=0.0, mud_cut=True, ref=x)
    assert clean["mud_db"] == 0.0
    assert info["mud_db"] < -1.0 and _band(y, 250, 400) < _band(muddy, 250, 400) - 1.0


def test_saturation_adds_harmonics_without_aliasing():
    from rushes.audio.chain import saturate

    t = np.arange(SR) / SR
    x = (0.3 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)
    y = saturate(x, SR, 0.5)
    spec = lambda v: 20 * np.log10(np.abs(np.fft.rfft(v * np.hanning(len(v)))) + 1e-12)  # noqa: E731
    sx, sy = spec(x), spec(y)
    assert sy[600] - sy[200] > -60 and sy[600] > sx[600] + 20  # a 3rd harmonic appears
    hf = (0.3 * np.sin(2 * np.pi * 7000 * t)).astype(np.float32)
    s = spec(saturate(hf, SR, 1.0))
    # 7 kHz -> 21 kHz (in band) and 35 kHz, which would fold to 13 kHz without oversampling
    assert s[13000] < s[7000] - 70
    assert np.isfinite(y).all() and np.abs(y).max() <= np.abs(x).max() * 1.05


def test_parallel_compression_lifts_the_quiet_parts():
    from rushes.audio.chain import parallel_compress

    x, _ = speechlike(6.0, seed=2, level=0.1)
    y, info = parallel_compress(x, SR, 0.5)
    assert np.isfinite(y).all() and info["mix"] == 0.5
    assert 20 * np.log10(np.abs(y).max() / np.sqrt((y.astype(np.float64) ** 2).mean())) < 20 * np.log10(
        np.abs(x).max() / np.sqrt((x.astype(np.float64) ** 2).mean())
    )


def test_finish_applies_the_warmth_bell_by_default_and_can_be_turned_off(tmp_path):
    """Warmth is on by default (the A/B/C listening pick: B): the bell from the voice's pitch, the mud cut armed, no saturation
    and no parallel compression. audio.warmth = false leaves it out."""
    from rushes.audio.chain import finish

    x, words = speechlike(6.0, seed=3, room_db=-75.0, level=0.1)
    src = tmp_path / "v.wav"
    sf.write(src, x, SR, subtype="FLOAT")
    on = finish(src, words, {}, tmp_path / "a")
    w = on["stages"]["warmth"]
    assert 0 <= w["bell_db"] <= 2.0 and 120 <= w["bell_hz"] <= 200
    assert w["saturation"] == 0.0 and w["parallel"]["mix"] == 0.0
    assert any(s.startswith(f"warmth: bell {w['bell_db']:+g} dB") for s in on["steps"])
    off = finish(src, words, {"warmth": False}, tmp_path / "b")
    assert "warmth" not in off["stages"] and not any("warmth" in s for s in off["steps"])
    opt = finish(src, words, {"warmth_saturation": 0.3, "warmth_parallel": 0.2}, tmp_path / "c")
    assert opt["stages"]["warmth"]["saturation"] == 0.3 and opt["stages"]["warmth"]["parallel"]["mix"] == 0.2
    for d in ("a", "b", "c"):
        for b in ("voice_bus", "mix"):
            assert np.isfinite(sf.read(tmp_path / d / f"{b}.wav")[0]).all()


def test_warmth_without_a_measurable_pitch_falls_back_to_the_default_centre():
    from rushes.audio.chain import warmth

    noise = (np.random.default_rng(4).standard_normal(3 * SR) * 0.05).astype(np.float32)
    y, info = warmth(noise, SR, shelf_db=2.0)
    assert info["f0_hz"] is None and info["bell_hz"] == 160.0 and "no measurable pitch" in info["bell_reason"]
    assert np.isfinite(y).all()
    _, voiced = warmth(_voiced(120.0), SR, shelf_db=2.0)
    assert "no measurable pitch" not in voiced.get("bell_reason", "")


def test_warmth_guard_uses_sub150_rise_when_pitch_is_unknown(monkeypatch):
    from rushes.audio import chain
    from rushes.audiolab import tone_ratios

    t = np.arange(3 * SR) / SR
    x = (0.05 * (0.7 * np.sin(2 * np.pi * 120 * t) + np.sin(2 * np.pi * 1000 * t))).astype(np.float32)
    tone = tone_ratios(x, SR)
    assert tone["sub150_ratio"] > -6.0 and tone["lowmid_ratio"] <= -3.0
    monkeypatch.setattr(chain, "voice_f0", lambda _x, _sr: None)

    y, info = chain.warmth(x, SR, shelf_db=2.0, mud_cut=False)
    out_tone = tone_ratios(y, SR)

    assert info["f0_hz"] is None
    assert out_tone["sub150_ratio"] <= -6.0 or out_tone["sub150_ratio"] - tone["sub150_ratio"] <= 1.0
    assert "source share under 150 Hz" in info["bell_reason"]


def test_base_profile_has_warmth_on_and_the_extras_off():
    from rushes.profiles import load

    p = load("talking-head", hardware="cpu")
    assert p.get("audio.warmth") is True and p.get("audio.warmth_guard") is True and p.get("audio.warmth_mud_cut") is True
    assert p.get("audio.warmth_saturation") == 0.0 and p.get("audio.warmth_parallel") == 0.0


def test_default_b_chain_matches_the_nasa_listening_window(tmp_path):
    """The public-domain 12-42 s listening window is external; opt in with RUSHES_NASA_AUD_WAV."""
    from rushes.audio.chain import finish
    from rushes.audiolab import tone_ratios

    value = os.environ.get("RUSHES_NASA_AUD_WAV")
    if not value or not Path(value).is_file():
        pytest.skip("set RUSHES_NASA_AUD_WAV to the NASA GISS 30 s listening-window WAV")
    rep = finish(
        Path(value),
        [],
        {"target_lufs": -14.0, "true_peak": -1.5, "warmth": True, "level_lra": 0.0, "air_db": 0.0},
        tmp_path / "nasa-b",
    )
    y, sr = sf.read(tmp_path / "nasa-b" / "mix.wav", dtype="float32", always_2d=True)
    tone = tone_ratios(y, sr)
    assert rep["stages"]["warmth"]["bell_db"] == 2.0
    assert rep["out"]["I"] == pytest.approx(-14.0, abs=0.05)
    assert tone["lowmid_ratio"] == pytest.approx(-3.44, abs=0.3)
    assert tone["sub150_ratio"] == pytest.approx(-11.69, abs=0.3)
    assert tone["hf_ratio"] == pytest.approx(-25.43, abs=0.3)


def _qa(ctx_factory, tmp_path, master: np.ndarray, source: np.ndarray, **Q):  # noqa: ANN001, ANN202
    from rushes.stages import qa

    ctx = ctx_factory()
    ctx.w("x").parent.mkdir(parents=True, exist_ok=True)
    sf.write(ctx.w("voice_edit.wav"), source, SR, subtype="FLOAT")
    sf.write(ctx.w("voice_bus.wav"), master, SR, subtype="FLOAT")  # the gates read the voice bus
    wav = tmp_path / "d.wav"
    sf.write(wav, np.stack([master, master], 1), SR, subtype="FLOAT")
    r = qa.QARun(ctx=ctx, Q={"max_harshness": 1.0, "max_lowmid": 3.0, "max_boom": -6.0, **Q}, master=Path("u.mp4"), probe={})
    qa.harshness_check(r, wav)
    return r


def test_qa_lowmid_and_boom_gates(ctx_factory, tmp_path):
    from rushes.audio.dsp import peaking_sos

    x = _voiced(120.0, dur=4.0)
    ok = _qa(ctx_factory, tmp_path, x, x)
    assert ok.gates["lowmid"] and ok.gates["boom"] and ok.gates["harshness"]
    t = ok.info["tone"]
    assert {"source", "voice", "delta"} <= set(t) and "lowmid_ratio" in t["voice"] and "sub150_ratio" in t["voice"] and "mix" in t
    muddy = signal.sosfilt(peaking_sos(250, 0.8, 9.0, SR), x).astype(np.float32)
    assert _qa(ctx_factory, tmp_path, muddy, x).gates["lowmid"] is False
    boomy = signal.sosfilt(peaking_sos(90, 0.8, 14.0, SR), x).astype(np.float32)
    assert _qa(ctx_factory, tmp_path, boomy, x).gates["boom"] is False
    assert _qa(ctx_factory, tmp_path, boomy, boomy).gates["boom"]  # a boomy source the chain did not make boomier passes


def test_warmth_guard_keeps_a_cap_crossing_voice_inside_the_original_qa_boom_condition(ctx_factory, tmp_path):
    from rushes.audio.chain import warmth
    from rushes.audiolab import tone_ratios

    t = np.arange(4 * SR) / SR
    source = (0.05 * (0.55 * np.sin(2 * np.pi * 120 * t) + np.sin(2 * np.pi * 1000 * t))).astype(np.float32)
    voice, info = warmth(source, SR, shelf_db=2.0, mud_cut=False, f0=120.0)
    src_tone, out_tone = tone_ratios(source, SR), tone_ratios(voice, SR)
    assert info["bell_db"] < 2.0
    assert out_tone["sub150_ratio"] <= -6.0 or out_tone["sub150_ratio"] - src_tone["sub150_ratio"] <= 1.0
    assert _qa(ctx_factory, tmp_path, voice, source).gates["boom"]


def test_warmth_guard_accounts_for_boom_headroom_used_by_eq(ctx_factory, tmp_path):
    from rushes.audio.chain import warmth
    from rushes.audio.dsp import peaking_sos
    from rushes.audiolab import BOOM_SOURCE_RISE, tone_ratios

    source = _voiced(145.0, dur=4.0)
    eq_voice = signal.sosfilt(peaking_sos(90.0, 0.8, 5.1, SR), source).astype(np.float32)
    source_boom = tone_ratios(source, SR)["sub150_ratio"]
    eq_rise = tone_ratios(eq_voice, SR)["sub150_ratio"] - source_boom
    assert eq_rise == pytest.approx(0.89, abs=0.01)

    voice, info = warmth(eq_voice, SR, shelf_db=2.0, mud_cut=False, ref=source, f0=145.0)
    finished_rise = tone_ratios(voice, SR)["sub150_ratio"] - source_boom

    assert 0 <= info["bell_db"] < 1.45
    assert finished_rise <= BOOM_SOURCE_RISE
    assert _qa(ctx_factory, tmp_path, voice, source).gates["boom"]


def test_low_shelf_response():
    from rushes.audio.dsp import lowshelf_sos

    _, h = signal.sosfreqz(lowshelf_sos(150, -3.0, SR), worN=[0, 150, 3000], fs=SR)
    assert 20 * np.log10(abs(h)) == pytest.approx([-3.0, -1.5, 0.0], abs=0.01)


def test_boom_match_corrects_leveler_rise_on_voice_bus(tmp_path):
    from rushes.audio.chain import BOOM_MATCH_MAX, finish
    from rushes.audiolab import BOOM_SOURCE_RISE, tone_ratios

    # The compressor pulls down loud mid-band syllables more than the quiet low notes.
    t = np.arange(6 * SR) / SR
    x = np.where(t % 3 < 2.25, 0.1 * np.sin(2 * np.pi * 100 * t), 0.325 * np.sin(2 * np.pi * 900 * t))
    src = tmp_path / "voice.wav"
    sf.write(src, x, SR, subtype="FLOAT")
    cfg = {"highpass": 0, "denoise": "off", "deplosive": False, "expander": False, "warmth": False, "deesser": False}
    rep = finish(src, [], cfg, tmp_path)
    info = rep["stages"]["boom_match"]
    source = tone_ratios(x, SR)["sub150_ratio"]
    assert info["before_sub150_ratio"] > max(-6.0, source + BOOM_SOURCE_RISE)
    assert -BOOM_MATCH_MAX <= info["shelf_db"] < 0
    voice, sr = sf.read(tmp_path / "voice_bus.wav", dtype="float32")
    after = tone_ratios(voice, sr)["sub150_ratio"]
    assert after == info["after_sub150_ratio"]
    assert round(after - source, 2) <= BOOM_SOURCE_RISE - 0.1


def test_boom_only_during_a_word_is_caught_and_corrected(ctx_factory, tmp_path):
    from rushes.artifacts import write_artifact
    from rushes.audio.chain import boom_match
    from rushes.audiolab import tone_ratios

    t = np.arange(3 * SR) / SR
    bass = np.sin(2 * np.pi * 100 * t) * ((t >= 1) & (t < 2))
    source = 0.1 * np.sin(2 * np.pi * 900 * t) + 0.05 * bass
    voice = source + 0.02 * bass
    write_artifact(ctx_factory().w("words_out.json"), "words_out", [[1.0, 2.0, "go"]])
    assert tone_ratios(voice, SR)["sub150_ratio"] < -6.0
    assert _qa(ctx_factory, tmp_path, voice, source).gates["boom"] is False
    fixed, info = boom_match(voice, SR, source, words=[(1.0, 2.0)])
    assert info["shelf_db"] < 0
    assert _qa(ctx_factory, tmp_path, fixed, source).gates["boom"]


def test_boom_match_leaves_a_bassy_source_unchanged():
    from rushes.audio.chain import boom_match

    x = _voiced(100.0)
    y, info = boom_match(x, SR, x)
    assert info["before_sub150_ratio"] > -6.0
    assert info["shelf_db"] == 0
    assert np.array_equal(x, y)


def test_bass_after_the_words_cannot_trigger_a_voice_correction():
    from rushes.audio.chain import boom_match

    t = np.arange(3 * SR) / SR
    bass = np.sin(2 * np.pi * 100 * t) * (t >= 1)
    source = 0.1 * np.sin(2 * np.pi * 900 * t) + 0.05 * bass
    voice = source + 0.03 * bass
    y, info = boom_match(voice, SR, source, words=[(0.0, 1.0)])
    assert info["shelf_db"] == 0 and y is voice


def test_boom_match_leaves_audio_just_under_limit_unchanged():
    from rushes.audio.chain import boom_match

    t = np.arange(3 * SR) / SR
    ref = 0.1 * np.sin(2 * np.pi * 1000 * t)
    x = (ref + 0.0575 * np.sin(2 * np.pi * 100 * t)).astype(np.float32)
    y, info = boom_match(x, SR, ref)
    assert info["before_sub150_ratio"] == -6.04
    assert info["limit_db"] == -6.0
    assert info["shelf_db"] == 0
    assert np.array_equal(x, y)


def _bass_with_transients(burst_gain: float) -> np.ndarray:
    t = np.arange(4 * SR) / SR
    bursts = np.sin(2 * np.pi * 3000 * t) * (t % 0.5 < 0.002)
    return (0.05 * (np.sin(2 * np.pi * 100 * t) + burst_gain * bursts)).astype(np.float32)


def test_boom_match_skips_unreachable_cut():
    from rushes.audio.chain import boom_match

    x = _bass_with_transients(3)
    ref = 0.1 * np.sin(2 * np.pi * 1000 * np.arange(len(x)) / SR)
    y, info = boom_match(x, SR, ref)
    assert info["unreachable"]
    assert info["after_sub150_ratio"] == info["before_sub150_ratio"] > info["limit_db"]
    assert info["shelf_db"] == 0
    assert np.array_equal(x, y)


def test_boom_match_preserves_centred_peak_headroom(tmp_path):
    from rushes.audio.chain import CENTRE_DB, finish
    from rushes.audio.dsp import integrated_loudness, true_peak_db
    from rushes.audiolab import tone_ratios

    src = tmp_path / "voice.wav"
    sf.write(src, _bass_with_transients(9.25), SR, subtype="FLOAT")
    cfg = {
        "target_lufs": -14.0,
        "true_peak": -1.5,
        "highpass": 0,
        "denoise": "off",
        "deplosive": False,
        "expander": False,
        "warmth": False,
        "compress": False,
        "deesser": False,
        "tone_match": False,
    }

    def centred_peak(work: Path) -> float:
        voice, sr = sf.read(work / "voice_bus.wav", dtype="float32")
        return true_peak_db(voice, sr) + cfg["target_lufs"] - integrated_loudness(voice, sr) - CENTRE_DB

    baseline = tmp_path / "baseline"
    # Disable matching for the comparison only.
    finish(src, [], cfg | {"max_boom": 0.0}, baseline)
    rep = finish(src, [], cfg, tmp_path)
    boom = rep["stages"]["boom_match"]
    assert 1 <= len(boom["rounds"]) <= 2
    assert boom["rounds"][0]["peak_catcher"]["gr_max_db"] > 0
    voice, sr = sf.read(tmp_path / "voice_bus.wav", dtype="float32")
    assert boom["after_sub150_ratio"] == tone_ratios(voice, sr)["sub150_ratio"]
    peak = centred_peak(tmp_path)
    assert peak <= centred_peak(baseline) + 0.1
    assert peak <= cfg["true_peak"] - 0.1
    assert rep["limiter_share"] <= 0.05

    # Stronger bursts make the target unreachable after the initial catch. The
    # warning must survive finish(), and no shelf or extra catch may touch the bus.
    sf.write(src, _bass_with_transients(16), SR, subtype="FLOAT")
    finish(src, [], cfg | {"max_boom": 0.0}, baseline)
    skipped = finish(src, [], cfg, tmp_path)
    info = skipped["stages"]["boom_match"]
    assert info["unreachable"] and not info["rounds"]
    assert any("unreachable" in step for step in skipped["steps"])
    assert np.array_equal(sf.read(tmp_path / "voice_bus.wav")[0], sf.read(baseline / "voice_bus.wav")[0])


def test_boom_match_warns_when_two_rounds_do_not_reach_the_limit(tmp_path, monkeypatch):
    from rushes.audio import chain

    # every round cuts, and peak catching always puts the share back over the limit
    monkeypatch.setattr(
        chain,
        "boom_match",
        lambda x, sr, ref, max_boom, words: (x, {"shelf_db": -0.1, "limit_db": -6.0, "before_sub150_ratio": -5.0}),
    )
    monkeypatch.setattr(chain, "tone_ratios", lambda x, sr, words=None: {"sub150_ratio": -5.0})
    t = np.arange(3 * SR) / SR
    src = tmp_path / "voice.wav"
    sf.write(src, 0.2 * np.sin(2 * np.pi * 900 * t), SR, subtype="FLOAT")
    cfg = {"highpass": 0, "denoise": "off", "deplosive": False, "expander": False, "warmth": False, "deesser": False}
    rep = chain.finish(src, [], cfg, tmp_path)
    boom = rep["stages"]["boom_match"]
    assert len(boom["rounds"]) == 2 and boom["round_limit_reached"]
    assert any("still over the limit after two rounds" in w for w in rep["warnings"])
