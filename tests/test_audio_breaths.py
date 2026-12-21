"""Breaths, mouth clicks and mic bumps lowered in the word gaps (rushes#565): capped, faded, words untouched."""

from __future__ import annotations

import numpy as np
import pytest
import soundfile as sf

from rushes.audio import chain
from rushes.audio.dsp import band, integrated_loudness

SR = 48000
WORD_S, GAP_S = 0.4, 0.8


def take(breaths: int = 10, clicks: int = 5, bumps: int = 0, seed: int = 0):
    """Harmonic words over -65 dBFS room tone, one breath, click or bump in the middle of each word gap; with the
    words and the event centres by kind."""
    rng = np.random.default_rng(seed)
    gaps = breaths + clicks + bumps
    n = int((0.5 + (gaps + 1) * (WORD_S + GAP_S)) * SR)
    x = rng.standard_normal(n) * 10 ** (-65 / 20)
    words, t = [], 0.5
    m = int(WORD_S * SR)
    tt = np.arange(m) / SR
    for _ in range(gaps + 1):
        f0 = rng.uniform(100, 180)
        voiced = sum(np.sin(2 * np.pi * f0 * k * tt) / k for k in range(1, 12))
        x[int(t * SR) : int(t * SR) + m] += 0.08 * voiced * np.sin(np.pi * np.arange(m) / m) ** 0.5
        words.append((t, t + WORD_S))
        t += WORD_S + GAP_S
    kinds = ["breath"] * breaths + ["click"] * clicks + ["bump"] * bumps
    centres = {}
    for (_, end), kind in zip(words, kinds):
        c = end + GAP_S / 2
        i = int(c * SR)
        if kind == "breath":  # 300 ms of breathy band noise, about 25 dB over the room
            k = int(0.3 * SR)
            ev = band(rng.standard_normal(k), SR, 400.0, 4000.0) * np.hanning(k) * 10 ** (-36 / 20)
        elif kind == "click":  # a 2 ms mouth click
            k = int(0.002 * SR)
            ev = rng.standard_normal(k) * np.exp(-np.arange(k) / (0.0005 * SR)) * 0.05
        else:  # a 60 ms low thump on the mic stand
            k = int(0.06 * SR)
            ev = np.sin(2 * np.pi * 70 * np.arange(k) / SR) * np.hanning(k) * 0.05
        x[i - k // 2 : i - k // 2 + k] += ev
        centres.setdefault(kind, []).append(c)
    return x.astype(np.float32), words, centres


def _db(x: np.ndarray) -> float:
    return float(10 * np.log10(np.mean(x.astype(np.float64) ** 2) + 1e-24))


def _speech(x: np.ndarray, words) -> np.ndarray:
    return np.concatenate([x[int(a * SR) : int(b * SR)] for a, b in words])


@pytest.mark.parametrize("cap", [6.0, 9.0, 12.0])
def test_ten_breaths_and_five_clicks_are_lowered_within_the_cap_and_the_words_are_untouched(cap):
    x, words, centres = take()
    floor = chain.pause_floor(x, SR, words)
    y, rep = chain.breaths(x, SR, words, floor, cap)
    assert (rep["events"], rep["breaths"], rep["clicks"], rep["bumps"]) == (15, 10, 5, 0)
    for kind, half in (("breath", 0.15), ("click", 0.002)):
        for c in centres[kind]:
            a, b = int((c - half) * SR), int((c + half) * SR)
            drop = _db(x[a:b]) - _db(y[a:b])
            assert 3.0 <= drop <= cap + 0.05, (kind, c, drop)
    assert rep["max_db"] <= cap and 0 < rep["removed_db"] <= 15 * cap
    for a, b in words:  # onsets and words: not a sample changed from 40 ms before each word to 40 ms after it
        i, j = int((a - 0.04) * SR), int((b + 0.04) * SR)
        np.testing.assert_array_equal(y[i:j], x[i:j])
    sx, sy = _speech(x, words), _speech(y, words)
    assert abs(integrated_loudness(sx, SR) - integrated_loudness(sy, SR)) <= 0.5


def test_a_mic_bump_is_counted_as_one_and_the_gain_has_no_step():
    x, words, _ = take(breaths=1, clicks=1, bumps=1)
    y, rep = chain.breaths(x, SR, words, chain.pause_floor(x, SR, words), 12.0)
    assert (rep["breaths"], rep["clicks"], rep["bumps"]) == (1, 1, 1)
    g = 20 * np.log10(np.abs(y.astype(np.float64)) + 1e-12) - 20 * np.log10(np.abs(x.astype(np.float64)) + 1e-12)
    g = g[np.abs(x) > 1e-4]
    assert g.min() >= -12.05 and g.max() <= 0.01


@pytest.mark.parametrize("hz", [180.0, 2500.0])
def test_a_tonal_sound_in_a_gap_is_not_a_breath(hz):
    """A hum, a voiced sound the words missed or a sustained tone stays as it is (qa's edges check still sees it)."""
    x, words, _ = take(breaths=0, clicks=0)
    c = words[-1][1] + GAP_S / 2
    k = int(0.2 * SR)
    x[int(c * SR) - k // 2 : int(c * SR) - k // 2 + k] += 0.02 * np.sin(2 * np.pi * hz * np.arange(k) / SR) * np.hanning(k)
    y, rep = chain.breaths(x, SR, words, chain.pause_floor(x, SR, words), 12.0)
    assert rep["events"] == 0 and rep["tonal_left"] == 1
    np.testing.assert_array_equal(y, x)


def test_a_clean_take_is_left_alone():
    x, words, _ = take(breaths=0, clicks=0)
    y, rep = chain.breaths(x, SR, words, chain.pause_floor(x, SR, words), 12.0)
    assert rep["events"] == 0 and rep["removed_db"] == 0
    np.testing.assert_array_equal(y, x)


def test_without_word_timings_nothing_is_touched():
    x, _, _ = take(breaths=2, clicks=0)
    y, rep = chain.breaths(x, SR, [], -65.0, 12.0)
    assert "skipped" in rep
    np.testing.assert_array_equal(y, x)


def test_the_chain_runs_it_only_when_asked(tmp_path):
    x, words, _ = take(breaths=3, clicks=2)
    sf.write(tmp_path / "voice.wav", x, SR, subtype="FLOAT")
    cfg = {"denoise": "off", "target_lufs": -16.0}
    assert chain.DEFAULTS["breaths_db"] == 0.0
    off = chain.finish(tmp_path / "voice.wav", words, cfg, tmp_path / "off")
    assert "breaths" not in off["stages"]
    on = chain.finish(tmp_path / "voice.wav", words, cfg | {"breaths_db": 9.0}, tmp_path / "on")
    assert on["stages"]["breaths"]["events"] == 5
    assert any(s.startswith("breaths, clicks and bumps") for s in on["steps"])


def test_off_in_base_and_on_in_spoken_profiles():
    from rushes.profiles import load, validate

    assert load("base").get("audio.breaths_db") == 0.0
    for name in ("talking-head", "podcast-2cam", "screen-tutorial"):
        assert load(name).get("audio.breaths_db") == 9.0, name
    for bad in (3.0, 13.0):
        profile = load("base", overrides=[f"audio.breaths_db={bad}"], validate_it=False)
        assert any("audio.breaths_db" in e for e in validate(profile)), bad
