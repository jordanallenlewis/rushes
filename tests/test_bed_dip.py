"""The music bed dips before the top-salience moment, and the dip is measured (rushes#665)."""

from __future__ import annotations

import numpy as np
import pytest
import soundfile as sf

from rushes.artifacts import write_artifact
from rushes.audio import chain
from rushes.audio import soundscape as ss

SR = 48000
GATE_DB = 6.0  # the issue's starting threshold


def _env_db(bed: np.ndarray, a: float, b: float) -> float:
    """The bed's median 50 ms RMS level over [a, b] (both channels)."""
    x = bed.mean(1) if bed.ndim > 1 else bed
    w = int(0.05 * SR)
    seg = x[int(a * SR) : int(b * SR)]
    k = len(seg) // w
    return float(np.median(10 * np.log10(np.mean(seg[: k * w].reshape(k, w) ** 2, 1) + 1e-20)))


def _constant_bed(seconds: float = 20.0) -> np.ndarray:
    rng = np.random.default_rng(1)
    y = rng.standard_normal((int(seconds * SR), 2)).astype(np.float32) * 0.05
    return y


@pytest.mark.parametrize("t", [5.0, 9.25, 14.0])
def test_the_bed_is_lower_in_the_15_s_before_the_peak_and_recovers_within_1_s(t):
    bed = _constant_bed()
    out, info = ss.peak_dip(bed, SR, t, 8.0)
    before, dip = _env_db(out, t - 4.5, t - 1.5), _env_db(out, t - 1.5, t)
    assert before - dip >= GATE_DB
    assert abs(_env_db(out, t + 1.0, t + 2.0) - before) <= 0.5  # back within 1 s
    assert info["measured_db"] >= GATE_DB and abs(info["recovered_db"]) <= 0.5
    np.testing.assert_array_equal(out[: int((t - 2.0) * SR)], bed[: int((t - 2.0) * SR)])  # nothing earlier moves


def test_with_the_dip_off_the_same_assertion_fails():
    bed = _constant_bed()
    out, info = ss.peak_dip(bed, SR, 9.0, 0.0)
    assert _env_db(out, 4.5, 7.5) - _env_db(out, 7.5, 9.0) < GATE_DB
    assert info["measured_db"] < GATE_DB


def _pieces():  # the take's 0-4 s and 10-30 s are kept: output 0-4 s and 4-24 s
    return [
        {"src0": 0.0, "src1": 4.0, "out0": 0.0, "out1": 4.0},
        {"src0": 10.0, "src1": 30.0, "out0": 4.0, "out1": 24.0},
    ]


def test_the_peak_is_the_top_kept_sentence_in_output_time():
    sents = [{"id": 0, "t0": 1.0, "t1": 3.0}, {"id": 1, "t0": 5.0, "t1": 7.0}, {"id": 2, "t0": 16.0, "t1": 19.0}]
    sal = [{"id": 0, "score": 0.6, "reason": "number"}, {"id": 1, "score": 0.95, "reason": "turn"},
           {"id": 2, "score": 0.8, "reason": "punchline"}]  # fmt: skip
    p = ss.peak_moment(sents, sal, _pieces())
    assert (p["sid"], p["t"], p["reason"]) == (2, 10.0, "punchline")  # sentence 1 was cut: the next best, mapped
    assert ss.peak_moment(sents, [{**s, "score": 0.3} for s in sal], _pieces()) is None  # nothing salient enough
    assert ss.peak_moment(sents, None, _pieces()) is None


def _voice(words: list[tuple[float, float]], seconds: float) -> np.ndarray:
    x = np.random.default_rng(2).standard_normal(int(seconds * SR)) * 1e-4
    for a, b in words:
        n = int((b - a) * SR)
        x[int(a * SR) : int(a * SR) + n] += 0.1 * np.sin(2 * np.pi * 150 * np.arange(n) / SR) * np.hanning(n)
    return x.astype(np.float32)


def test_the_chain_dips_its_bed_and_records_the_measurement(tmp_path):
    words = [(0.5 + 0.8 * k, 1.0 + 0.8 * k) for k in range(20)]  # steady speech: the duck holds through the gaps
    sf.write(tmp_path / "voice.wav", _voice(words, 18.0), SR, subtype="FLOAT")
    sf.write(tmp_path / "bed.wav", _constant_bed(18.0), SR, subtype="FLOAT")
    cfg = {"denoise": "off", "music": str(tmp_path / "bed.wav")}
    on = chain.finish(tmp_path / "voice.wav", words, cfg | {"peak_dip": {"t": 10.1, "db": 8.0, "sid": 3}}, tmp_path / "on")
    dip = on["stages"]["music"]["dip"]
    assert dip["sid"] == 3 and dip["measured_db"] >= GATE_DB
    off = chain.finish(tmp_path / "voice.wav", words, cfg, tmp_path / "off")
    assert "dip" not in off["stages"]["music"]


def test_qa_reports_the_dip_from_either_bed(ctx_factory):
    from pathlib import Path

    from rushes.stages import qa

    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    dip = {"t": 10.0, "db": 8.0, "measured_db": 7.9, "recovered_db": 0.0, "sid": 2}
    base = {"steps": [], "gates": {}, "pass": True}
    for aj in ({"stages": {"music": {"dip": dip}}}, {"sound": {"levels": {"music": {"dip": dip}}}}):
        write_artifact(ctx.w("audio.json"), "audio", base | aj)
        r = qa.QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={})
        qa.bed_dip_info(r)
        assert r.info["bed_dip_before_peak_db"] == 7.9
        assert "bed_dip_before_peak_db" not in r.gates  # info first, a gate later
    write_artifact(ctx.w("audio.json"), "audio", base | {"stages": {}})
    r = qa.QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={})
    qa.bed_dip_info(r)
    assert "bed_dip_before_peak_db" not in r.info


def test_on_in_the_music_profiles_and_off_in_base():
    from rushes.profiles import load, validate

    assert load("base").get("sound.peak_dip_db") == 0.0
    for name in ("talking-head", "screen-tutorial", "voiceover-essay"):
        assert load(name).get("sound.peak_dip_db") == 8.0, name
    profile = load("base", overrides=["sound.peak_dip_db=20"], validate_it=False)
    assert any("sound.peak_dip_db" in e for e in validate(profile))


def test_the_audio_stage_finds_the_moment_from_the_run_folder(ctx_factory):
    from rushes.stages import audio

    edl = {"pieces": _pieces()}
    sents = [{"id": 0, "t0": 12.0, "t1": 14.0, "text": "But it turns out the biggest one."}]
    sal = {"source": "rules", "sentences": [{"id": 0, "score": 0.9, "reason": "turn", "cues": [], "source": "rules"}]}
    off = ctx_factory(**{"sound.peak_dip_db": 0.0})
    on = ctx_factory(**{"sound.peak_dip_db": 8.0})
    assert audio.peak_dip(on, edl) is None  # no salience yet
    on.work.mkdir(parents=True, exist_ok=True)
    write_artifact(on.w("sentences.json"), "sentences", sents)
    write_artifact(on.w("salience.json"), "salience", sal)
    assert audio.peak_dip(on, edl) == {"sid": 0, "t": 6.0, "score": 0.9, "reason": "turn", "db": 8.0}
    assert audio.peak_dip(off, edl) is None
