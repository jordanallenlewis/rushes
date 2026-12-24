"""Beat times of a track (rushes.audio.beats): tempo, the octave, drift, where the music gets going, and the music in a
finished mix. Everything here is synthetic: click tracks whose beats are known exactly."""

from __future__ import annotations

import numpy as np
import pytest

from rushes.audio import beats as B

SR = 24000


def clicks(times, dur, accents=4, loud=None, between=0.0, seed=0) -> np.ndarray:
    """Percussive hits at ``times`` (the first of every ``accents`` lower and louder) over a quiet noise floor.
    ``loud``: gain by time. ``between``: hits half way between the beats at this level, as in fast music."""
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(int(dur * SR)) * 0.002
    n = int(0.05 * SR)
    t = np.arange(n) / SR
    hits = [(a, i % accents == 0, 1.0) for i, a in enumerate(times)]
    if between:
        hits += [((a + b) / 2, False, between) for a, b in zip(times, times[1:])]
    for at, down, level in hits:
        k = int(round(at * SR))
        tone = np.sin(2 * np.pi * (80 if down else 900) * t + 0.6) * np.exp(-t * (60 if down else 120))
        hit = (tone + 0.3 * rng.standard_normal(n) * np.exp(-t * 200)) * (0.9 if down else 0.5) * level
        if k + n <= len(x):
            x[k : k + n] += hit * (loud(at) if loud else 1.0)
    return x.astype(np.float32)


def steady(bpm, dur, first=0.31):
    return np.arange(first, dur - 0.1, 60 / bpm)


def worst_ms(found: B.Beats, true) -> float:
    inside = found.times[(found.times > true[1]) & (found.times < true[-2])]
    assert len(inside) >= len(true) - 6
    return float(np.abs(inside[:, None] - np.asarray(true)[None]).min(1).max() * 1000)


@pytest.mark.parametrize("bpm", [62, 85.3, 97, 120, 128, 150, 174])
def test_a_steady_track_is_followed_to_the_millisecond(bpm):
    true = steady(bpm, 40)
    got = B.track(clicks(true, 40), SR)
    assert got.reliable and got.source == "tracker"
    assert got.bpm == pytest.approx(bpm, rel=0.003)
    assert worst_ms(got, true) < 5
    assert B.nearest(true[::4], got.times[got.down][3]) == pytest.approx(got.times[got.down][3], abs=0.006)


@pytest.mark.parametrize("bpm", [126, 128, 170])
def test_fast_music_with_strong_eighths_is_not_halved(bpm):
    """An autocorrelation likes half the tempo: half the places a cut may land would be lost."""
    true = steady(bpm, 40)
    x = clicks(true, 40, accents=2)  # kick and snare: the pair repeats at half the tempo
    assert B.track(x, SR).bpm == pytest.approx(bpm, rel=0.01)


def test_the_licence_files_tempo_is_the_truth_about_the_octave_and_the_beats_are_refitted():
    true = steady(85.0, 40)
    x = clicks(true, 40, between=0.9)
    full = B.track(x, SR, bpm=170.4)  # a little off, as a written tempo is
    assert full.source == "licence file" and full.bpm == pytest.approx(170.0, rel=0.003)
    both = np.sort(np.concatenate([true, (true[1:] + true[:-1]) / 2]))
    assert worst_ms(full, both) < 6
    assert B.track(x, SR, bpm=85.2).bpm == pytest.approx(85.0, rel=0.003)


def test_a_written_first_downbeat_sets_the_bar_only_where_a_beat_is():
    true = steady(120, 30)
    x = clicks(true, 30, accents=1)
    got = B.track(x, SR, bpm=120, beat0=float(true[2]))
    assert np.any(np.isclose(got.times[got.down], true[2], atol=0.01))
    off = B.track(x, SR, bpm=120, beat0=float(true[2]) + 0.25)
    assert abs(off.facts["beat0_off_ms"]) == pytest.approx(250, abs=12)


@pytest.mark.parametrize("share", [0.03, 0.08])
def test_a_drifting_recording_is_followed_not_gridded(share):
    i = np.arange(120)
    steps = 0.5 * (1 + share * np.sin(i / 120 * 2 * np.pi))
    true = 0.4 + np.concatenate([[0.0], np.cumsum(steps[:-1])])
    got = B.track(clicks(true, true[-1] + 1), SR)
    assert got.reliable and worst_ms(got, true) < 6
    grid = np.polyval(np.polyfit(i, true, 1), i)
    assert np.abs(grid - true).max() > 0.1  # a constant grid would be a tenth of a second out
    assert got.drift()["worst_ms"] > 100


def test_what_has_no_beat_says_so():
    rng = np.random.default_rng(1)
    noise = (rng.standard_normal(40 * SR) * 0.1).astype(np.float32)
    loose = clicks(np.sort(rng.uniform(0, 39, 80)), 40)
    t = np.arange(40 * SR) / SR
    pad = (0.1 * np.sin(2 * np.pi * 220 * t) * (1 + 0.5 * np.sin(2 * np.pi * 0.1 * t))).astype(np.float32)
    for x in (noise, loose, pad):
        got = B.track(x, SR)
        assert got is None or not got.reliable
    assert B.track(np.zeros(20 * SR, np.float32), SR) is None and B.track(noise[: 2 * SR], SR) is None


def test_the_music_starts_at_a_bar_of_its_loud_part_not_in_its_quiet_intro():
    true = steady(120, 80)
    x = clicks(true, 80, loud=lambda t: 1.0 if t > 24 else 0.12)
    got = B.track(x, SR)
    at, why = B.energetic_start(x, SR, got, 30)
    assert 23.0 <= at <= 27.0 and "loud section" in why
    assert B.nearest(true[::4], at) == pytest.approx(at, abs=0.01)
    # when only the quiet part leaves enough music, the latest bar that does
    at, why = B.energetic_start(x, SR, got, 70)
    assert 6.0 <= at <= 10.0 and "enough music" in why
    assert B.energetic_start(x, SR, got, 30) == B.energetic_start(x, SR, got, 30)


def test_beats_go_on_over_a_loop():
    true = steady(120, 20, first=0.0)
    got = B.track(clicks(true, 20), SR)
    times, down = B.on_lane(got, 20.0, 16.0, 12.0)
    assert np.abs(np.diff(times) - 0.5).max() < 0.012
    assert down.sum() in (6, 7) and times[-1] <= 12.0


@pytest.mark.parametrize("late", [0.0, 0.0213, -0.05])
def test_the_music_is_found_in_a_mix_under_a_louder_voice(late):
    true = steady(118, 60)
    x = clicks(true, 60)
    rng = np.random.default_rng(3)
    start, n = 12.0, 25 * SR
    k = round((start - late) * SR)
    voice = np.convolve(rng.standard_normal(n), np.ones(6) / 6, mode="same") * 0.05 * (np.sin(np.arange(n) / SR * 5) > 0)
    lags = B.heard_lags(x, SR, 60.0, start, (0.3 * x[k : k + n] + voice).astype(np.float32), SR)
    assert len(lags) == 3 and all(v["lag_ms"] == pytest.approx(late * 1000, abs=1.0) for v in lags)
    other = clicks(steady(97, 60), 60, seed=9)[:n]
    assert sum(v["lag_ms"] is not None for v in B.heard_lags(x, SR, 60.0, start, other, SR)) <= 1
