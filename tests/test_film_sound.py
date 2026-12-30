"""Films with no speech or a line here and there: the audio stage reaches the loudness target with every audio gate on,
the music carries the level between the lines, and the voice steps still see speech where there is little of it."""

from __future__ import annotations

import numpy as np
import pytest
import soundfile as sf

from rushes.artifacts import read_artifact
from rushes.audio import chain
from rushes.audio.dsp import integrated_loudness
from rushes.audiolab import SILENT_FLOOR, measure, near_words, sparse_speech
from rushes.pipeline import StageFailed, load_stages
from rushes.profiles import load

from .conftest import has_ffmpeg
from .test_audio_chain import speechlike
from .test_sound_stage import _ctx

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
SR = 48000
GATES = {"integrated", "true_peak", "limiter", "no_clipping"}
MUSIC = {"sound.music": "upbeat-pulse", "sound.ambience": "none", "sound.sfx": "off", "audio.chain": "voice", "qa.warn_only": []}


def film(dur: float, share: float, lines: int = 2, room: float = 0.0):
    """``share`` of ``dur`` seconds is speech, in ``lines`` lines spread evenly over digital silence (or room noise)."""
    y = (np.random.default_rng(1).standard_normal(round(dur * SR)) * room).astype(np.float32)
    words: list[tuple[float, float]] = []
    if share:
        each = max(1.4, dur * share / lines / 0.8)  # a short line: speechlike keeps 0.3 s clear at its start, 0.7 at its end
        gap = max(0.0, (dur - lines * each) / (lines + 1))
        for i in range(lines):
            x, ws = speechlike(each, seed=3 + i, room_db=-120.0)
            t = gap + i * (each + gap)
            a = round(t * SR)
            x = x[: len(y) - a]
            y[a : a + len(x)] += x
            words += [(t + u, t + v) for u, v in ws]
    return y, words


def _run(ctx_factory, x, words, **over):
    ctx = _ctx(ctx_factory, x, words, **{**MUSIC, **over})
    load_stages()["audio"].fn(ctx)
    rep = read_artifact(ctx.w("audio.json"), "audio")
    y, _ = sf.read(str(ctx.w("mix.wav")), dtype="float32", always_2d=True)
    return rep, y


@pytest.mark.parametrize("name", ["simple", "voice"])
@pytest.mark.parametrize("dur", [6.0, 20.0])
def test_digital_silence_with_music_reaches_the_target(ctx_factory, name, dur):
    rep, y = _run(ctx_factory, *film(dur, 0), **{"audio.chain": name})
    assert rep["pass"] and abs(rep["out"]["I"] + 14) <= 0.2, rep["gates"]
    assert set(rep["gates"]) == (GATES if name == "voice" else GATES - {"limiter"})  # no voice: crest and pauses say nothing
    assert "no speech" in rep["pause_floor"]


def test_an_explicit_bed_reaches_the_target_without_speech(ctx_factory, tmp_path):
    t = np.arange(SR * 4) / SR
    sf.write(tmp_path / "bed.wav", (0.2 * np.sin(2 * np.pi * 220 * t) * (1 + np.sin(2 * np.pi * t)) / 2).astype(np.float32), SR)
    rep, _ = _run(ctx_factory, *film(10, 0), **{"sound.music": "none", "audio.music": str(tmp_path / "bed.wav")})
    assert rep["pass"] and abs(rep["out"]["I"] + 14) <= 0.2


def test_faint_noise_without_speech_stays_far_under_the_music(ctx_factory):
    x, _ = film(10, 0, room=10 ** (-65 / 20))
    rep, y = _run(ctx_factory, x, [])
    assert rep["pass"], rep["gates"]
    gain = rep["stages"]["master"]["gain_db"] - 3.01  # the voice bus as it sits in each channel
    noise = integrated_loudness(sf.read(rep["voice"]["file"], dtype="float32")[0], SR) + gain + 3.01
    assert noise < rep["out"]["I"] - 15


@pytest.mark.parametrize("dur,share,lines", [(20.0, 0.1, 2), (20.0, 0.02, 1), (6.0, 0.1, 1), (60.0, 0.1, 5), (20.0, 0.4, 3)])
def test_sparse_speech_with_music_passes_every_gate(ctx_factory, dur, share, lines):
    x, words = film(dur, share, lines)
    rep, y = _run(ctx_factory, x, words)
    assert rep["pass"], (rep["gates"], rep["out"])
    assert set(rep["gates"]) == GATES | {"crest", "pause_floor"}  # nothing is skipped and nothing only warns
    assert abs(rep["out"]["I"] + 14) <= 0.6 and rep["limiter_share"] < 0.03
    if carry := rep["stages"].get("music_carry"):
        assert carry["gap_lufs"] <= -14 + 0.1  # between the lines the music is never louder than the voice


def test_two_lines_in_twenty_seconds_need_the_lift_and_the_music_under_them_stays(ctx_factory, monkeypatch):
    x, words = film(20, 0.1)
    real, seen = chain.music_carry, {}

    def spy(vbus, beds, *a):
        out, info = real(vbus, beds, *a)
        seen.update(before=beds[0], after=out[0])
        return out, info

    monkeypatch.setattr(chain, "music_carry", spy)
    rep, _ = _run(ctx_factory, x, words)
    assert rep["stages"]["music_carry"]["lift_db"] > 6
    assert any("music lifted" in s for s in rep["steps"])
    for a, b in words:
        i, j = round(a * SR), round(b * SR)
        lift = 20 * np.log10(np.sqrt((seen["after"][i:j] ** 2).mean() / (seen["before"][i:j] ** 2).mean()))
        assert abs(lift) < 0.5
    monkeypatch.setattr(chain, "music_carry", lambda vbus, beds, *_a: (beds, {"lift_db": 0.0}))
    with pytest.raises(StageFailed, match="missed the target"):
        _run(ctx_factory, x, words)


def test_an_ordinary_recording_is_not_touched(ctx_factory):
    x, words = speechlike(20.0, seed=4, room_db=-62.0)
    assert not sparse_speech(words, 20.0)
    rep, _ = _run(ctx_factory, x, words)
    assert not {"music_carry", "sparse_speech"} & rep["stages"].keys()
    assert chain.speech_region(len(x), SR, words) is None


@pytest.mark.parametrize("step", ["deplosive", "deesser"])
def test_a_line_in_a_long_silence_is_treated_like_the_same_line_alone(step):
    line, ws = speechlike(3.0, seed=3, room_db=-120.0)
    x = np.zeros(SR * 60, np.float32)
    x[SR * 30 : SR * 33] = line
    words = [(a + 30, b + 30) for a, b in ws]
    f = getattr(chain, step)
    _, alone = f(line, SR)
    _, got = f(x, SR, where=chain.speech_region(len(x), SR, words))
    _, blind = f(x, SR)
    key = "events_ms" if step == "deplosive" else "ms_active"
    assert abs(got[key] - alone[key]) <= 150
    assert blind[key] > got[key] + 500  # percentiles of the whole track call the line itself a burst


def test_one_very_short_word_never_drives_the_limiter(ctx_factory):
    x = np.zeros(SR * 6, np.float32)
    t = np.arange(round(0.08 * SR)) / SR
    x[SR * 3 : SR * 3 + len(t)] = (0.1 * np.sin(2 * np.pi * 200 * t) * np.hanning(len(t))).astype(np.float32)
    rep, _ = _run(ctx_factory, x, [(3.0, 3.08)], **{"qa.min_crest": 0.0})
    assert rep["pass"], rep["gates"]
    assert rep["stages"]["master"]["gain_db"] <= chain.BED_HEADROOM + 0.01


def test_too_little_speech_is_reported_before_the_final_check(ctx_factory, monkeypatch):
    messages = []
    monkeypatch.setattr("rushes.stages.audio.log", messages.append)
    x = np.random.default_rng(7).normal(0, 0.05, SR * 3)
    rep, _ = _run(ctx_factory, x, [(1.0, 1.02)], **{"sound.music": "none", "qa.warn_only": ["pause_floor"]})
    assert "crest" not in rep["gates"]
    assert "not measured" in rep["notes"]["crest"]
    assert "not measured" in messages[-1] and "None" not in messages[-1]


def test_intro_and_loud_sound_are_not_room_tone(ctx_factory):
    from rushes.stages import qa

    ctx = ctx_factory(**load("talking-head").values)
    master = ctx.w("master.wav")
    sf.write(master, np.random.default_rng(4).normal(0, 0.08, SR * 7), SR, subtype="FLOAT")
    r = qa.QARun(ctx, ctx.profile.section("qa"), master, {})
    pieces = [{"out0": 0, "out1": 1}, {"out0": 2, "out1": 3}, {"out0": 3, "out1": 5, "loud": True}]
    intro = {"place": "after_hook", "at_frame": 30, "frames": 30}
    r._arts = {
        "work/edl.json": {"pieces": pieces, "runtime": 5, "intro": intro},
        "work/words_out.json": [[0.0, 1.0, "one"], [2.0, 3.0, "two"]],
        "out/master.json": {"intro_frames": 30, "timeline_intro_frames": 30, "bumper_frames": 90},
        "work/audio.json": {"limiter_share": 0.0},
    }
    qa.sound_gates(r)
    assert "not measured" in r.info["loudness"]["floor_pause"]
    assert not r.gates["pause_floor"]


def test_silent_pauses_and_sparse_words_are_measured(tmp_path):
    x, words = film(30, 0.05, 1)
    sf.write(tmp_path / "x.wav", x, SR, subtype="FLOAT")
    m = measure(tmp_path / "x.wav", words)
    assert m["floor_pause"] == SILENT_FLOOR
    line = x[near_words(np.arange(len(x)) / SR, words)]
    sf.write(tmp_path / "line.wav", line, SR, subtype="FLOAT")
    assert m["crest"] == pytest.approx(measure(tmp_path / "line.wav")["crest"], abs=0.5)
    assert m["crest_med"] is None or m["crest_med"] > 0


def test_an_intro_cannot_hide_a_flattened_word(ctx_factory):
    from rushes.stages import qa

    ctx = ctx_factory(**load("talking-head").values)
    master = ctx.w("master.wav")
    voice = 0.1 * np.sin(2 * np.pi * 200 * np.arange(SR) / SR)
    voice[round(0.9 * SR)] = 0.8  # A single high peak in the next word.
    sf.write(master, np.concatenate([np.ones(SR // 10), voice]), SR, subtype="FLOAT")
    r = qa.QARun(ctx, ctx.profile.section("qa"), master, {})
    r._arts = {
        "work/edl.json": {"pieces": [{"out0": 0, "out1": 1}], "runtime": 1, "fps": 30},
        "work/words_out.json": [[0, 0.41, "one"], [0.87, 0.99, "two"]],
        "out/master.json": {"intro_frames": 3, "bumper_frames": 3},
        "work/audio.json": {"limiter_share": 0.0},
    }
    qa.sound_gates(r)
    m = r.info["loudness"]
    assert m["crest"] > 9 and m["crest_med"] == pytest.approx(3.01, abs=0.01)
    assert not r.gates["crest"] and not r.gates["no_clipping"]


def test_clipping_counts_even_without_a_full_speech_frame(tmp_path):
    path = tmp_path / "short.wav"
    sf.write(path, np.ones(SR // 30), SR, subtype="FLOAT")
    m = measure(path, [])
    assert m["clipped"] == SR // 30 and "crest" not in m


@pytest.mark.parametrize("seconds", [2, 8])
def test_only_whole_mix_levels_and_clipping_include_the_loud_passage(tmp_path, seconds):
    rng = np.random.default_rng(4)
    line = rng.normal(0, 0.01, SR)
    words = [(0, 0.55), (0.5, 1.0)]
    path = tmp_path / "voice.wav"
    sf.write(path, line, SR, subtype="FLOAT")
    alone = measure(path, words)
    noise = np.full(SR * seconds, 0.4) * np.sign(rng.standard_normal(SR * seconds))
    noise[-1] = 1.0
    sf.write(path, np.concatenate([line, noise]), SR, subtype="FLOAT")
    both = measure(path, words, [(1.0, 1.0 + seconds)])
    for key in ("rms_speech", "crest", "crest_med", "crest999", "hf_ratio", "lowmid_ratio", "floor"):
        assert both[key] == alone[key]
    assert both["floor_pause"] is None
    assert both["clipped"] == 1 and both["I"] > alone["I"] and both["TP"] > alone["TP"]


def test_the_closing_fade_still_ends_in_silence(ctx_factory):
    rep, y = _run(ctx_factory, *film(6, 0.1, 1))
    assert np.abs(y[-round(0.01 * SR) :]).max() < 1e-3
    lv = [
        20 * np.log10(np.sqrt((y[i : i + 4800] ** 2).mean()) + 1e-9) for i in range(len(y) - round(0.6 * SR), len(y) - 4800, 4800)
    ]
    assert all(b < a + 1.0 for a, b in zip(lv, lv[1:]))


@pytest.mark.parametrize("late_ms", [0, 60])
def test_qa_lines_up_a_silent_film_by_its_music(ctx_factory, tmp_path, late_ms):
    from rushes.stages import qa

    ctx = _ctx(ctx_factory, *film(6, 0), **MUSIC)
    load_stages()["audio"].fn(ctx)
    y, _ = sf.read(str(ctx.w("mix.wav")), dtype="float32", always_2d=True)
    sf.write(tmp_path / "out.wav", np.pad(y, ((round(late_ms * SR / 1000), 0), (0, 0))), SR, subtype="FLOAT")
    r = qa.QARun(ctx=ctx, Q={"av_sync_ms": 100.0}, master=tmp_path / "x.mp4", probe={})
    qa.audio_offset_check(r, tmp_path / "out.wav")
    assert r.info["audio_offset_ms"]["value"] == pytest.approx(late_ms, abs=0.5)
    assert r.gates["audio_offset"] is (late_ms == 0)
