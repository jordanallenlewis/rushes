"""Decoded sample passes, including the bits of the decisions between SciPy calls."""

from __future__ import annotations

import os
from fractions import Fraction
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from rushes import native
from rushes.audio import bedfit, chain, dsp
from rushes.native import audio as pcm
from rushes.stages import audio

from .conftest import has_ffmpeg

built = pytest.mark.skipif(not os.environ.get("RUSHES_NATIVE_LIB"), reason="build the Blood kernels first")


@pytest.fixture(autouse=True)
def _pcm_mode(monkeypatch):
    monkeypatch.delenv("RUSHES_NATIVE", raising=False)
    native.differences.clear()


def _same(got, want):
    assert type(got) is type(want)
    if isinstance(want, np.ndarray):
        assert got.dtype == want.dtype and got.shape == want.shape
        np.testing.assert_array_equal(got.ravel().view(np.uint8), want.ravel().view(np.uint8))
    elif isinstance(want, (tuple, list)):
        for a, b in zip(got, want, strict=True):
            _same(a, b)
    elif isinstance(want, dict):
        assert list(got) == list(want)
        for key in want:
            _same(got[key], want[key])
    else:
        assert repr(got) == repr(want)


@pytest.fixture
def compare(monkeypatch):
    """Require a real answer and check every intermediate buffer, including dB before the float32 cast."""
    calls = set()
    select = pcm.pick

    def checked(name, compiled, python):
        result = select(name, compiled, python)
        if native.mode() == "only":
            calls.add(name)
            _same(result, python())
        return result

    monkeypatch.setattr(pcm, "pick", checked)

    def both(call, *args, **kwargs):
        monkeypatch.setenv("RUSHES_NATIVE", "off")
        want = call(*args, **kwargs)
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        _same(call(*args, **kwargs), want)
        return calls

    return both


@built
@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_pcm_blocks_and_knot_bits(monkeypatch, dtype):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(23017)
    for case in range(220):
        step = int(rng.choice([1, 2, 3, 11, 16, 44, 48, 96, 101, 192]))
        n = int(rng.integers(1, 2000))
        x = rng.standard_normal(n * 2).astype(dtype)[::-2]
        x[::17] = -0.0
        g = rng.standard_normal(-(-n // step)).astype(dtype)
        g[::4] = -0.0
        if case % 5 == 0:
            x[...] = 0.0
            x[-1] = -1.01
        samples = pcm.interpolate(g, n, step)
        _same(samples, dsp.to_samples(g, n, step))
        _same((x * dsp.undb(samples)).astype(np.float32), chain._gain_curve(x, g, step))
        _same(pcm.peaks(x, step), dsp._peaks_python(x, step))
        _same(pcm.power(x), bedfit._power_python(x))
        _same(pcm.power(np.stack([x, -x], axis=1)), bedfit._power_python(np.stack([x, -x], axis=1)))
        expected = dsp.ballistics(g, 0.001, 0.004, 0.3)
        _same(pcm.smooth(g, 0.001, 0.004, 0.3, n, step), dsp.to_samples(expected, n, step))
        _same(pcm.smooth(g, 0.001, 0.004, 0.3), np.minimum(expected, g))


@built
@built
def test_interpolation_rounds_as_this_numpy_does(monkeypatch):
    """NumPy's builds for ARM round once per multiply and add. Both ways are compared here, whichever this computer has."""
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(91)
    g, n, step = -rng.random(60) * 9, 60 * 7, 7
    _same(pcm.interpolate(g, n, step), dsp.to_samples(g, n, step))
    centres, want = [(k + 0.5) * step for k in range(len(g))], []
    for i in range(n):
        k = int(np.searchsorted(centres, i, side="right")) - 1
        if k < 0 or k == len(g) - 1 or i == centres[k]:
            want.append(g[max(k, 0)])
        else:
            slope = (g[k + 1] - g[k]) / (centres[k + 1] - centres[k])
            want.append(float(Fraction(float(slope)) * Fraction(i - centres[k]) + Fraction(float(g[k]))))
    monkeypatch.setattr(native, "FUSED", True)
    fused = pcm.interpolate(g, n, step)
    _same(fused, np.array(want))
    monkeypatch.setattr(native, "FUSED", False)
    assert np.any(pcm.interpolate(g, n, step) != fused)


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_pcm_voice_passes(compare, dtype):
    rng = np.random.default_rng(68402)
    for case in range(48):
        sr = int(rng.choice([24000, 32000, 44100, 48000, 96000]))
        n = int(rng.integers(sr // 80, sr // 3))
        x = rng.normal(0, [0, 1e-10, 0.005, 0.2, 1.2, 10][case % 6], n).astype(dtype)
        x[::113] = -0.0
        if case % 4 == 0:
            x[-1] = -2.0
        if case % 3 == 1:
            x[n // 2 :] = 0.0
        if case % 3 == 2:
            np.clip(x, -1.0, 1.0, out=x)
        where = rng.random(n) > 0.3 if case % 2 else None
        floor = float(rng.uniform(-90, -35))
        words = [(0.002, 0.013), (n / sr - 0.01, n / sr)]

        def run(x=x, sr=sr, where=where, floor=floor, words=words):
            return (
                chain.deplosive(x, sr, where=where),
                chain.expander(x, sr, words, floor, ratio=1.5, look=0.002),
                chain.breaths(x, sr, words, floor, 6.0),
                chain.deesser(x, sr, (4800, 8000), where=where),
                chain.leveler(x, sr, -23.0),
                chain.parallel_compress(x, sr, 0.2, where=where),
            )

        calls = compare(run)
    assert {"deplosive", "expander", "breaths", "deesser", "leveler", "blocks", "envelope", "split"} <= calls


@built
def test_pcm_expansion_holds_at_equality(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    level = np.repeat([-20.0, -20.0, -10.0, -20.0, -20.0], 3)[:-1]
    g = np.array([-8.0, 0.0, 0.0, 0.0, -8.0])
    got = pcm.curve("expander", level, 3, 0.001, 1e-6, 1e-6, (-10.0, 1.0, 8.0, 1, 1))
    _same(got, (g, dsp.to_samples(g, len(level), 3)))


@built
@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_pcm_oversampling_and_gain_trials(compare, monkeypatch, dtype):
    rng = np.random.default_rng(180)
    sr = 24000
    monkeypatch.setattr(dsp, "_CHUNK_S", 0.1)
    for n in [1, 23, 24, 25, 2399, 2400, 2401, 3 * sr + 1]:
        x = rng.normal(0, 0.2, (n, 2)).astype(dtype)
        x[::2400, 0] = 1.3
        x[-1, 1] = -2.0
        peaks = dsp.peak_blocks(x, sr)
        compare(dsp.peak_blocks, x, sr, processing=True)
        for ceiling in (-8.0, 10.0):
            calls = compare(chain.master_limit, x, sr, ceiling, peaks)
        if n > sr:
            compare(chain.peak_catcher, x[:, 0], sr, 4.0)
            compare(chain.solve_gain, x, sr, -10.0, -3.0)
            compare(chain.solve_gain, x, sr, -16.0, -1.0, hi=-15.0)
    assert {"limiter", "interpolate", "peaks"} <= calls
    if dtype == np.float32:
        assert {"limit_gain", "trial"} <= calls


@built
def test_pcm_phrase_anchors_and_breath_kinds(compare):
    from tests.test_audio_breaths import take
    from tests.test_audio_leveling import varied_speech

    x, words, _ = take(breaths=2, clicks=2, bumps=2)
    compare(chain.breaths, x, 48000, words, -65.0, 9.0)
    x, words = varied_speech()
    for dtype in (np.float32, np.float64):
        voice = x[:-277].astype(dtype)
        calls = compare(chain.speech_leveller, voice, 48000, words, 1.0)
    assert {"ride", "breaths"} <= calls


@built
def test_pcm_joins_ntsc_and_protected_handles(compare):
    rng = np.random.default_rng(94604)
    for case in range(96):
        sr = int(rng.choice([16000, 44100, 48000]))
        fps = (24000, 30000, 60000)[case % 3] / 1001
        x = rng.normal(0, 1e-5, 2 * sr + 7).astype(np.float32 if case % 2 else np.float64)
        x[round(sr * 0.03) : round(sr * 0.04)] = 1.0
        if case % 4 == 1:
            x = np.stack([x, -0.125 * x], axis=1)
        cuts = sorted(rng.integers(1, int(fps * 2), 6).tolist())
        pieces = [{"src0": 0.0, "src1": 0.35, "rush": "音声"}]
        pieces.extend({"src0": a / fps, "src1": b / fps, "loud": bool(case % 5 == 0)} for a, b in zip(cuts[::2], cuts[1::2]))
        pieces.append({"src0": 1.7, "src1": 2.1})
        words = [(0.12, 0.2), (0.81, 1.1), (1.71, 1.99)]
        banned = [(0.35, 0.4)] if case % 2 else []
        for mode in audio.JOINS:
            options = dict(mode=mode, words=words, prohibited=banned, first_onset=0.1, crossfade_ms=10.5, fade_ms=20.25)
            assert "splice" in compare(audio.splice_pcm, x, sr, pieces, **options)
            assert len(audio.splice_pcm(x, sr, pieces, **options)) == sum(b - a for a, b in audio._bounds(pieces, sr))


@built
def test_pcm_bed_and_stereo_buses(compare, tmp_path):
    rng = np.random.default_rng(503)
    sr = 24000
    y = rng.normal(0, 0.1, (16 * sr + 17, 2)).astype(np.float32)
    y[5 * sr : 10 * sr] = 0
    compare(lambda: bedfit.fit(y, sr, 6.0, generated=True))
    path = tmp_path / "音声.wav"
    sf.write(path, y, sr, subtype="FLOAT")
    words = [(0.1, 0.4), (1.76, 2.1)]
    voice = rng.normal(0, 0.2, 3 * sr + 7).astype(np.float32)
    act = chain.speech_activity(voice, sr, words)
    compare(lambda: chain.music_bed(path, voice, sr, act, chain.DEFAULTS, words=words))
    for fx in (None, voice[::-1], voice.astype(np.float64)):
        for beds in ([], [y], [y, y[::-1]]):
            calls = compare(chain.mix_bus, voice, beds, fx)
    assert {"power", "mix", "bed"} <= calls


@built
@pytest.mark.skipif(not has_ffmpeg(), reason="the independent loudness meter needs FFmpeg")
def test_pcm_finish_reports_and_bus_bytes(compare, tmp_path):
    from tests.test_audio_nonfinite import clipped_voice

    sr = 48000
    x = clipped_voice(1.5, silence=0.35)
    voice = tmp_path / "話.wav"
    bed = tmp_path / "bed.wav"
    sf.write(voice, x, sr, subtype="FLOAT")
    sf.write(bed, np.stack([x, x[::-1]], 1), sr, subtype="FLOAT")
    cfg = dict(denoise="off", breaths_db=8, warmth_parallel=0.2, level_lra=1.0, music=str(bed))
    work = tmp_path / "work"

    def finish():
        report = chain.finish(voice, [(0.36, 0.8), (1.4, 1.83)], cfg, work)
        # The WAV container includes the write time. Compare every decoded byte of all three buses.
        return report, [sf.read(work / name, dtype="float32")[0] for name in ("voice_bus.wav", "fx_bus.wav", "mix.wav")]

    compare(finish)


def test_pcm_cache():
    from rushes.cache import _CODE_FINGERPRINT_EXCLUDE, fingerprint_modules

    assert "rushes.native.audio" in _CODE_FINGERPRINT_EXCLUDE
    for module in ("rushes.audio.chain", "rushes.audio.bedfit", "rushes.audio.dsp", "rushes.stages.audio"):
        assert not [n for n in fingerprint_modules(module) if n.startswith("rushes.native")]


def test_pcm_checks_are_independent(monkeypatch, tmp_path):
    from rushes import audiolab
    from rushes.render import sound_peaks
    from rushes.stages import qa

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda path: pytest.fail("check requested the library"))
    x = np.zeros(24000, np.float32)
    path = tmp_path / "check.wav"
    sf.write(path, x, 24000, subtype="FLOAT")
    assert dsp.integrated_loudness(x, 24000) == -70.0
    assert dsp.true_peak_db(x, 24000) < -100
    assert not sound_peaks._peaks(path, len(x)).any()
    assert audiolab.limiter_share(x, x, 24000) == 0
    piece = dict(src0=0.1, src1=0.5, out0=0.0, out1=0.4, f0=0, f1=12, rush="音")
    assert qa._heard_starts([piece], 24000, 24000) == [(0, 9600)]
    assert qa.music_gaps({"stages": {"music_silent": [[1.0, 5.0]]}}) == [[1.0, 5.0]]


def test_pcm_switch(monkeypatch):
    x = np.ones(1001)
    want = bedfit._power_python(x)
    monkeypatch.setattr(native, "_load", lambda path: pytest.fail("off loaded the library"))
    _same(bedfit._power(x), want)
    bad = want.copy()
    bad[0] = -0.0
    monkeypatch.setattr(pcm, "power", lambda _: bad)
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    _same(bedfit._power(x), want)
    assert native.differences["audio_power"] == 1.0
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    assert bedfit._power(x) is bad
    monkeypatch.setattr(pcm, "power", lambda _: None)
    _same(bedfit._power(x), want)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(native.RushesError, match="cannot handle"):
        bedfit._power(x)


def test_pcm_library_failures(monkeypatch):
    x = np.ones(48, np.float32)
    want = chain.mix_bus(x, [])
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    monkeypatch.setenv("RUSHES_NATIVE_LIB", "")
    _same(chain.mix_bus(x, []), want)
    monkeypatch.setenv("RUSHES_NATIVE_LIB", "wrong-audio-interface")
    monkeypatch.setattr(native.ctypes, "CDLL", lambda path: SimpleNamespace(rushes_abi=lambda: native.ABI - 1))
    _same(chain.mix_bus(x, []), want)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(native.RushesError, match="interface"):
        chain.mix_bus(x, [])
    for status in [0, native.SMALL, native.PYTHON]:
        lib = SimpleNamespace(rushes_audio_mix=lambda *args, status=status: status, blood_last_trap_code=lambda: 8)
        monkeypatch.setattr(native, "_load", lambda path, lib=lib: lib)
        monkeypatch.setenv("RUSHES_NATIVE", "auto")
        _same(chain.mix_bus(x, []), want)
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        with pytest.raises(native.RushesError, match={0: "code 8", 2: "returned 2", 3: "cannot handle"}[status]):
            chain.mix_bus(x, [])


@built
def test_pcm_bounds_and_real_shadow(monkeypatch):
    x = np.arange(3000, dtype=np.float32) / 3000
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    chain.leveler(x, 48000, -23.0)
    assert native.differences == {"audio_leveler": 0.0}
    assert pcm.power(np.empty((3, 3))) is None
    assert pcm.blocks(x.astype(float), 1 << 65) is None
    assert pcm.blocks(np.array([0.0, -0.0]), 2) is None
    assert pcm.scale(x, np.ones(30), 1.0) is None
    assert pcm.interpolate(x, 10, 0) is None
    assert pcm.peaks(np.array([np.nan]), 10) is None
    assert pcm.breath_curve([(0, 2, 4, 8)], [2.0], 1, 7, 1) is None
    assert pcm.split(x, x[:-1], x.astype(float)) is None
    assert pcm.curve("expander", x.astype(float), 1, 0.001, 0.005, 0.3, (-10.0, 1.0, 8.0, 5000, 1)) is None


@built
def test_pcm_detector_thresholds_and_partial_blocks(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(4501)
    for _ in range(120):
        step = int(rng.choice([1, 2, 3, 11, 16, 44, 48, 96]))
        n = int(rng.integers(8 * step, 120 * step))
        v = rng.normal(-28, 20, n)
        broad = rng.normal(-22, 15, n)
        v[:4] = [-40.0, -21.6, -24.4, -23.0]
        _same(pcm.blocks(v, step), dsp.ctrl(v, step))
        _same(
            pcm.curve("expander", v, step, dsp.STEP_S, 0.06, 0.003, (-40.0, 0.7, 8.0, 3, 5)),
            chain._expander_python(v, step, -40.0, 1.7, 8.0, 3, 0.005, 0.06, 0.003),
        )
        _same(
            pcm.curve("leveler", v, step, dsp.STEP_S, 0.02, 0.3, (-23.0, -0.5, 2.8)),
            chain._leveler_python(v, step, -23.0, 2.0, 2.8, 0.02, 0.3),
        )
        _same(
            pcm.curve("split", v, step, dsp.STEP_S, 0.001, 0.06, (1 - 1 / 3, 8.0, -6.0, -3.0, -40.0), broad),
            chain._deesser_python(v, broad, 0.0, 6.0, -3.0, 3.0, 8.0, step),
        )
        active = rng.random(n) > 0.2
        sr = int(rng.choice([11025, 24000, 44100, 48000]))
        count = -(-n // round(sr * 0.01))
        target = rng.normal(size=count)
        times = (np.arange(count) + 0.5) * 0.01
        _same(
            pcm.ride(target, times, active, sr, 0.01, 0.6, 1.5, 3.0, 6.0),
            chain._speech_gain_python(target, times, active, sr, 0.01, 6.0),
        )


@built
def test_pcm_trial_rounds_before_linked_gain(monkeypatch):
    sr = 48000
    rng = np.random.default_rng(5001)
    for channels in (1, 2):
        x = rng.uniform(-1, 1, (20011, channels)).astype(np.float32)
        if channels == 1:
            x = x[:, 0]
        factor = np.float32(1.978543)
        pk = dsp.peak_blocks(x, sr) * factor
        for tp in (-2.5, 20.0):
            monkeypatch.setenv("RUSHES_NATIVE", "off")
            want = chain.master_limit(x * factor, sr, tp, peaks=pk)
            monkeypatch.setenv("RUSHES_NATIVE", "only")
            _same(chain.master_limit(x, sr, tp, peaks=pk, trial=factor), want)
    with pytest.raises(ValueError, match="scaled peaks"):
        dsp.limit(x, sr, -1.0, trial=factor)
