"""Measured dialogue cuts and delivered audio regressions from issue #177."""

import json
import tempfile
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from hypothesis import example, given, settings
from hypothesis import strategies as st

from rushes import review_pack, trims
from rushes.artifacts import write_artifact
from rushes.audio.soundscape import accent_peak, mix_sfx
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.stages.audio import splice_pcm
from rushes.stages.cut import _word_conflicts, build_edl, protect_joins, tighten_joins, validate
from rushes.stages.qa import QARun, accent_offset, delivery_audio_gates, dialogue_change, word_end_drops
from rushes.stages.render import fill_tail
from rushes.stages.transcribe import sentences_from_words
from rushes.trims import envelope

from .test_edges import _cut_ctx, words_of

SR = 48000


def _join(tokens, end=1.0, separate=True):
    words = [dict(i=i, w=w, t0=a, t1=b) for i, (w, a, b) in enumerate(tokens)]
    pieces = [dict(src0=0, src1=end), dict(src0=3, src1=4)]
    env = np.full(400, -60.0)
    env[50:109] = -20
    env[115:118] = -80
    removed = set()
    sid = {w["i"]: int(separate and w["t0"] >= 3) for w in words}
    protect_joins(pieces, words, {0, 1}, sid, removed, set(), env, 50, 0.15)
    return pieces, removed


def test_release_snaps_to_a_quiet_frame_after_consonant():
    pieces, _ = _join([("emissions", 0.5, 1), ("then", 3.1, 3.5)])
    assert pieces[0]["src1"] == 1.16


def test_separate_thoughts_leave_a_breath():
    pieces, _ = _join([("first.", 0.5, 1), ("Second", 3, 3.5)])
    assert pieces[0]["src1"] - 1 + 3 - pieces[1]["src0"] >= 0.15


def test_hesitation_suffix_dropped_at_a_cut_but_connected_so_stays():
    words = [("first", 0.5, 1), ("uh,", 1.4, 1.5), ("and—", 1.5, 1.6), ("so", 1.7, 1.8)]
    words += [("discard", 2, 2.2), ("Next", 3, 3.5)]
    pieces, removed = _join(words, 1.9)
    assert removed == {1, 2, 3} and pieces[0]["src1"] < 1.4
    _, removed = _join([("first", 0.5, 1), ("so", 1.4, 1.5), ("then", 3, 3.5)], 1.8, separate=False)
    assert not removed


def test_tight_trim_keeps_the_whole_phrase():
    words = [dict(i=i, w=w, t0=a, t1=b) for i, (w, a, b) in enumerate([("try", 0.2, 1), ("the", 1, 1.2), ("the", 1.2, 2)])]
    found = trims.detect(words)
    trims.annotate(found, "main")
    trims.refine(found, words, np.full(300, -20.0), 0.01, fps=50, handle=0.005, protect_release=True)
    assert found[0]["action"] == "keep" and found[0]["why"] == "tight"


def test_click_covered_only_in_the_pause():
    x = np.full(3 * SR, 0.0002, np.float32)
    x[SR // 2] = x[SR - 4000] = 0.3
    y = splice_pcm(x, SR, [dict(src0=0, src1=1), dict(src0=2, src1=3)], words=[(0.2, 0.7), (2.1, 2.5)])
    assert y[SR // 2] == x[SR // 2]
    assert np.max(np.abs(y[SR - 5000 : SR - 3000])) < 0.001


@pytest.mark.parametrize("mode", ["fade", "crossfade", "roomtone"])
def test_no_fade_into_last_word(mode):
    x = np.full(SR, 0.1, np.float32)
    y = splice_pcm(x, SR, [dict(src0=0, src1=1)], words=[(0.2, 1)], mode=mode)
    np.testing.assert_array_equal(y[-1000:], x[-1000:])


def test_peak_alignment_including_zero_and_repeat_variation():
    y = np.hanning(SR // 2).astype(np.float32) * np.sin(2 * np.pi * 500 * np.arange(SR // 2) / SR)
    events = [{"asset": "sweep", "t": t} for t in (0, 1, 2)]
    mix = np.zeros((3 * SR, 2), np.float32)
    out, recs = mix_sfx(mix, SR, events, {"sweep": y}, -16, 16)
    for e in events:
        k = e["t"] * SR
        a = max(0, k - SR // 2)
        assert abs(a + accent_peak(out[a : k + SR // 2, 0], SR) - k) < 0.01 * SR
    assert len({r["gain_db"] for r in recs}) == 3


def test_duck_only_the_effect_overlapping_a_word():
    y = np.random.default_rng(0).standard_normal(SR // 4)
    args = (np.zeros((2 * SR, 2)), SR, [{"asset": "a", "t": 1}], {"a": y}, -16, 16)
    clear, _ = mix_sfx(*args)
    ducked, _ = mix_sfx(*args, words=[(0.95, 1.1)])
    np.testing.assert_allclose(ducked, clear * 10 ** (-6 / 20), atol=1e-7)


def test_room_air_fills_the_end_card_without_altering_the_mix(tmp_path):
    src = tmp_path / "mix.wav"
    x = np.zeros(SR, np.float32)
    x[: SR // 2] = 0.1
    sf.write(src, x, SR, subtype="FLOAT")
    out = fill_tail(src, tmp_path / "filled.wav")
    y = sf.read(out)[0]
    assert np.array_equal(y[: SR // 2], x[: SR // 2])
    assert np.min(envelope(y[-SR // 4 :], SR)) > -75
    assert np.array_equal(sf.read(src)[0], x)


def test_accent_moves_only_in_delivery():
    # The planned mix is on time. A delivery-only delay must still fail.
    sr = 8000
    voice = np.random.default_rng(0).normal(0, 0.1, 2 * sr)
    fx = np.zeros_like(voice)
    fx[sr - 40 : sr + 40] = 0.01 * np.hanning(80)
    delayed = voice + np.roll(fx, round(0.3 * sr))
    assert accent_offset(delayed, voice, voice + fx, sr, 1) == pytest.approx(300, abs=1)
    assert accent_offset(voice, voice, voice + fx, sr, 1) is None


def test_a_louder_sound_next_to_an_accent_is_not_taken_for_it():
    """Lively edits have sounds 0.6 s apart: each is looked for where it is, not the loudest around it."""
    sr = 48_000
    t = np.arange(4 * sr) / sr
    base = (0.1 * np.sin(2 * np.pi * 150 * t)).astype(np.float32)
    fx = np.zeros_like(base)
    for at, loud in ((1.0, 0.01), (1.6, 0.05), (2.2, 0.02)):  # the same sound three times, the middle one louder
        i = round(at * sr)
        n = round(0.05 * sr)
        fx[i : i + n] += (loud * np.sin(2 * np.pi * 900 * t[:n]) * np.exp(-t[:n] / 0.01)).astype(np.float32)
    for at in (1.0, 1.6, 2.2):
        span = (at, at + 0.05)
        assert accent_offset(base + fx, base, base + fx, sr, at, span) == pytest.approx(3, abs=6)
        late = np.concatenate([np.zeros(round(0.2 * sr), np.float32), fx])[: len(fx)]
        assert accent_offset(base + late, base, base + fx, sr, at, span) == pytest.approx(203, abs=6)
        gone = fx.copy()
        gone[round((at - 0.05) * sr) : round((at + 0.1) * sr)] = 0
        assert accent_offset(base + gone, base, base + fx, sr, at, span) is None


def test_fading_music_and_natural_inflection_do_not_fail_dialogue():
    t = np.arange(2 * SR) / SR
    voice = 0.2 * np.sin(2 * np.pi * 300 * t) * (1 - t / 2)
    music = 0.02 * np.cos(2 * np.pi * 550 * t) * (1 - t / 2)
    assert dialogue_change(voice + music, voice, SR, [[0, 2]]) == pytest.approx(0, abs=0.1)


def test_word_release_before_join_is_clean():
    env = np.full(120, -20.0)
    env[96:100] = [-20, -28, -37, -45]
    env[100:] = -45
    assert word_end_drops(env, [[0.5, 1.0]], [1.1]) == [{"join_s": 1.1, "word_end_s": 1.0, "drop_db": 0.0}]


def test_clipped_word_at_join_fails(ctx_factory):
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    wav = ctx.w("qa_audio.wav")
    audio = np.full(2 * SR, 0.1, np.float32)
    audio[SR:] *= 0.1
    sf.write(wav, audio, SR, subtype="FLOAT")
    r = QARun(ctx, {}, ctx.o("master.mp4"), {})
    r._arts = {
        "work/edl.json": {"pieces": [{"out1": 1.0}, {"out1": 2.0}]},
        "work/words_out.json": [[0.5, 1.0]],
    }
    delivery_audio_gates(r, wav, envelope(audio, SR))
    assert r.info["word_end_drops"][0]["drop_db"] == 20
    assert not r.gates["word_endings"]


def _source_join_run(ctx_factory, source, pieces):
    """QA's word_endings on a master spliced from ``source`` (work/voice.wav) along ``pieces`` (source seconds)."""
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    sf.write(ctx.w("voice.wav"), source, SR, subtype="FLOAT")
    master, out, edl = [], 0.0, []
    for a, b in pieces:
        master.append(source[round(a * SR) : round(b * SR)])
        edl.append({"src0": a, "src1": b, "out0": out, "out1": out + b - a})
        out += b - a
    audio = np.concatenate(master)
    sf.write(ctx.w("qa_audio.wav"), audio, SR, subtype="FLOAT")
    r = QARun(ctx, {}, ctx.o("master.mp4"), {})
    r._arts = {"work/edl.json": {"pieces": edl}, "work/words_out.json": [[0.5, 1.0], [1.06, 1.5]]}
    delivery_audio_gates(r, ctx.w("qa_audio.wav"), envelope(audio, SR))
    return r


def test_natural_release_into_a_quiet_join_passes(ctx_factory):
    # #359: the word's own release decays about 24 dB in the 40 ms before the quiet frame the cut stage chose. The
    # source does the same uncut, so nothing is lost at the join.
    source = np.full(3 * SR, 0.0005, np.float32)
    source[round(0.5 * SR) : SR] = 0.1
    n = round(0.06 * SR)
    source[SR : SR + n] = 0.1 * np.exp(-np.arange(n) / (0.006 * SR))
    source[round(1.9 * SR) : round(2.4 * SR)] = 0.1
    r = _source_join_run(ctx_factory, source, [(0.0, 1.06), (1.9, 2.5)])
    assert r.gates["word_endings"], r.info["word_end_drops"]
    d = r.info["word_end_drops"][0]
    assert d["source_db"] > 15 and d["drop_db"] < 15


def test_word_still_sounding_at_the_join_fails(ctx_factory):
    # the source keeps the word going past the piece end: the join cuts it off
    source = np.full(3 * SR, 0.0005, np.float32)
    source[round(0.5 * SR) : round(1.3 * SR)] = 0.1
    source[round(1.9 * SR) : round(2.4 * SR)] = 0.1
    r = _source_join_run(ctx_factory, source, [(0.0, 1.06), (1.8, 2.5)])
    assert r.info["word_end_drops"][0]["drop_db"] > 15
    assert not r.gates["word_endings"]


@pytest.mark.parametrize("word_until", [0.8, 1.06])
def test_music_that_rests_at_a_join_clips_no_word(ctx_factory, word_until):
    # the music falls silent at the join (a rest before its last hit): a clipped word only while the voice still sounds
    source = np.full(3 * SR, 0.0002, np.float32)
    source[round(0.5 * SR) : round(word_until * SR)] = 0.1
    source[round(1.9 * SR) : round(2.4 * SR)] = 0.1
    music = np.full(3 * SR, 0.03, np.float32)
    music[round(1.06 * SR) :] = 0.0002
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    sf.write(ctx.w("voice_bus.wav"), source, SR, subtype="FLOAT")
    sf.write(ctx.w("qa_audio.wav"), source + music, SR, subtype="FLOAT")
    r = QARun(ctx, {}, ctx.o("master.mp4"), {})
    r._arts = {
        "work/edl.json": {"pieces": [{"out1": 1.06}, {"out1": 3.0}]},
        "work/words_out.json": [[0.5, word_until], [1.9, 2.4]],
    }
    delivery_audio_gates(r, ctx.w("qa_audio.wav"), envelope(source + music, SR))
    assert r.gates["word_endings"] == (word_until < 1), r.info["word_end_drops"]


@pytest.mark.parametrize("bad", [True, False])
def test_nasa_master_gates(ctx_factory, bad):
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    sr = 8000
    words = [[8.6, 8.94], [33.2, 33.4], [52.8, 53.5], [53.5, 54.2]]
    voice = np.full(55 * sr, 0.1, np.float32)
    base = voice.copy()
    for (_, end), db in zip(words[:2], (21, 26)):
        k = round(end * sr)
        if bad:
            base[k - round(0.03 * sr) : k] *= 10 ** (-db / 20)
    if bad:
        base[53 * sr : 54 * sr] *= np.linspace(1, 0.1, sr)
        base[54 * sr :] *= 0.1
        base[-round(0.46 * sr) :] = 0
    mixed = base.copy()
    events = []
    for at, peak in [(0, 0.45), (4.65, 4.95), (14.51, 14.83), (25.16, 25.48), (29.20, 29.51)]:
        events.append({"t": at})
        k = round((peak if bad else at) * sr)
        mixed[k : k + 80] += 0.02 * np.hanning(80)
    for name, data in [("voice_bus", voice), ("mix", base), ("mix_sfx", mixed), ("qa_audio", mixed)]:
        sf.write(ctx.w(name + ".wav"), data, sr, subtype="FLOAT")
    r = QARun(ctx, {}, ctx.o("master.mp4"), {})
    r._arts = {
        "work/edl.json": {"pieces": [{"out1": t} for t in (8.94, 33.4, 55)]},
        "work/words_out.json": words,
        "work/sfx.json": {"events": events},
    }
    delivery_audio_gates(r, ctx.w("qa_audio.wav"), envelope(mixed, sr))
    assert r.gates == dict.fromkeys(["word_endings", "accent_sync", "final_dialogue", "audible_tail"], not bad)
    if bad:
        assert r.info["end_silence_s"] == 0.46
        assert [d["drop_db"] for d in r.info["word_end_drops"]] == [21, 26]
        assert min(r.info["accent_offsets_ms"]) >= 300


def _filler_join(env_end, trim_at):
    # "climate," 0.5-1.0, a removed "uh," whose sound span is the whole surrounding gap, then "with" at 3.0.
    words = [
        dict(i=0, w="climate,", t0=0.5, t1=1.0),
        dict(i=1, w="uh,", t0=1.6, t1=1.7, gap_t0=1.0, gap_t1=2.9),
        dict(i=2, w="with", t0=3.0, t1=3.5),
    ]
    pieces = [dict(src0=0, src1=trim_at), dict(src0=3, src1=4)]
    env = np.full(400, -60.0)
    env[50:env_end] = -20
    env[300:350] = -20
    protect_joins(pieces, words, {0}, {0: 0, 1: 0, 2: 0}, {1}, set(), env, 50, 0.15)
    return pieces


def test_removed_filler_bounds_the_release_at_its_measured_trim():
    # The filler's gap-wide span starts at the word's end; the measured trim point still leaves room.
    assert 1.08 <= _filler_join(105, 1.12)[0]["src1"] <= 1.12


def test_decay_past_the_measured_trim_is_preferred_not_required():
    assert _filler_join(116, 1.12)[0]["src1"] == 1.12


def test_removed_filler_filling_the_pause_shortens_the_breath():
    # #358 (screen-tutorial, NASA citizen-science stream): "days." ends a sentence, a removed "Uh," whose sound span is
    # the whole pause follows, then "you" opens the next sentence. The full breath does not fit; the cut keeps the
    # phrase with the breath that fits and notes it, instead of failing the run.
    words = [
        dict(i=0, w="days.", t0=13.38, t1=13.64),
        dict(i=1, w="Uh,", t0=14.0, t1=14.04, gap_t0=13.64, gap_t1=14.2),
        dict(i=2, w="you", t0=14.2, t1=14.26),
    ]
    pieces = [dict(src0=12.0, src1=13.7471), dict(src0=14.1808, src1=15.0)]
    env = np.full(1600, -60.0)
    env[1338:1366] = -20
    env[1420:1500] = -20
    args = ({0, 1}, {0: 0, 1: 1, 2: 1}, {1}, set(), env, 30000 / 1001, 0.15)
    protect_joins(pieces, words, *args)  # no StageFailed("No breath after ...")
    assert pieces[1]["src0"] <= 14.1808 and pieces[0]["src1"] >= 13.64 + trims.TAIL
    notes = []
    protect_joins([dict(src0=12.0, src1=13.7471), dict(src0=14.1808, src1=15.0)], words, *args, notes=notes)
    assert len(notes) == 1 and notes[0]["word"] == "days." and 0 < notes[0]["breath_s"] < 0.15


def test_trim_inside_the_post_roll_keeps_the_removed_word():
    # #420: the measured trim (1.06 s) sits inside the release floor (1.0 + TAIL). The ending stays whole: the removed
    # "uh," is kept, the join runs on through it, and a note says so, instead of failing the run.
    words = [
        dict(i=0, w="climate,", t0=0.5, t1=1.0),
        dict(i=1, w="uh,", t0=1.6, t1=1.7, gap_t0=1.0, gap_t1=2.9),
        dict(i=2, w="with", t0=3.0, t1=3.5),
    ]
    pieces = [dict(src0=0, src1=1.06), dict(src0=3, src1=4)]
    env = np.full(400, -60.0)
    env[50:105] = -20
    env[300:350] = -20
    removed, notes = {1}, []
    protect_joins(pieces, words, {0}, {0: 0, 1: 0, 2: 0}, removed, set(), env, 50, 0.15, notes=notes)
    assert removed == set() and pieces[0]["src1"] == pieces[1]["src0"] == 3
    assert notes == [{"kind": "untrim", "word": "climate,", "t": 1.0, "untrimmed": [1], "kept": "uh,"}]


def _release_join(p_end, q_start, scenes=None, fps=50, end=1.0, onset=3.0):
    words = [dict(i=0, w="impacts", t0=end - 0.42, t1=end), dict(i=1, w="in", t0=onset, t1=onset + 0.04)]
    pieces = [dict(src0=0.0, src1=p_end), dict(src0=q_start, src1=onset + 1.0)]
    env = np.full(round((onset + 2) * 100), -60.0)
    env[round((end - 0.42) * 100) : round((end + 0.16) * 100)] = -20  # the word with a 160 ms decay
    env[round(onset * 100) : round((onset + 0.5) * 100)] = -20
    notes = []
    protect_joins(pieces, words, {0}, {0: 0, 1: 0}, set(), set(), env, fps, 0.15, scenes, notes)
    return pieces, notes


def test_release_floor_on_a_rounded_piece_start_fits():
    # #420 (a tighter-pacing profile on a one-minute interview take): the next piece starts right where the previous
    # one ends, on the release floor's frame (46.52 + TAIL -> frame 1397 at 29.97 fps), stored to 0.1 ms just below
    # it. That rounding is not a missing frame: the cut keeps the ending and the take runs on, with no note.
    fps = 30000 / 1001
    pieces, notes = _release_join(46.6132, 46.6132, fps=fps, end=46.52, onset=46.9)
    assert pieces[0]["src1"] >= 46.52 + trims.TAIL - 0.0001 and pieces[0]["src1"] <= pieces[1]["src0"] + 0.0001
    assert pieces[1]["src0"] <= 46.9 - trims.HEAD and notes == []


def test_release_floor_moves_the_next_piece_start():
    # The next piece starts 40 ms after the word ends, inside the floor; its first word starts much later, so the
    # piece starts later instead and the release keeps the word's ending.
    pieces, notes = _release_join(1.02, 1.04)
    assert pieces[0]["src1"] >= 1.0 + trims.TAIL and pieces[1]["src0"] >= pieces[0]["src1"]
    assert pieces[1]["src0"] <= 3.0 - trims.HEAD
    assert [n["kind"] for n in notes] == ["start"] and notes[0]["release_s"] >= trims.TAIL


def test_release_floor_never_moves_into_the_next_word():
    pieces, notes = _release_join(1.02, 1.03, onset=1.06)
    assert 1.0 <= pieces[0]["src1"] <= pieces[1]["src0"] == 1.03
    assert notes[0]["kind"] == "release" and notes[0]["t"] == 1.0


def test_release_floor_stays_before_the_scene_cut():
    pieces, notes = _release_join(1.02, 1.04, scenes=[1.04])
    assert 1.0 <= pieces[0]["src1"] < 1.04
    assert notes[0]["kind"] == "release" and notes[0]["release_s"] < trims.TAIL


def test_tight_release_before_dropped_sentence():
    words = [
        dict(i=0, w="first.", t0=181.32, t1=181.78),
        dict(i=1, w="again.", t0=181.84, t1=182.5),
        dict(i=2, w="next.", t0=183.2, t1=183.6),
    ]
    env = np.full(18400, -20.0)
    env[18179:18182] = -80
    pieces = [dict(src0=181, src1=181.83), dict(src0=183, src1=184)]
    notes = []
    protect_joins(pieces, words, {0, 2}, {0: 0, 1: 1, 2: 2}, set(), set(), env, 50, 0.15, notes=notes)
    assert pieces[0]["src1"] == 181.80
    assert notes[0]["kind"] == "release" and notes[0]["t"] == 181.78


def test_word_past_recording_is_limited_and_reviewable(tmp_path):
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    words = words_of([("Last.", 631.1, 631.6)])
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "sidecar", "language": "en", "confirmed": "en"})
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": sentences_from_words(words)}))
    ctx.w("ingest.json").write_text('{"main":"take.mp4","duration":631.30,"fps":30}')
    edl = build_edl(ctx)
    assert not edl["reject"] and edl["pieces"][-1]["src1"] == 631.30
    assert edl["pieces"][-1]["word_ends"] == [[631.1, 631.6, 631.3]]
    assert any("631.30s" in w and "Last." in w for w in review_pack.pack(edl)["warnings"])


def test_overlapping_retake_drops_only_the_conflicting_phrase(tmp_path):
    spec = [("First.", 0.5, 1), ("Overlap.", 1.1, 1.6), ("Retake.", 1.5, 2), ("Last.", 3, 3.5)]
    ctx = _cut_ctx(tmp_path, spec, [(0.5, 2), (3, 3.5)], 4, edits={"cut": [2]})
    edl = build_edl(ctx)
    assert edl["kept_sentences"] == [0, 3]
    assert edl["pieces"][0]["src1"] <= 1.1
    assert any("Overlap." in w and "1.60s" in w and "dropped" in w for w in edl["warnings"])


def test_short_phrase_between_two_discards_is_dropped_with_a_note(tmp_path):
    spec = [("First.", 0.5, 1), ("Cut.", 1.2, 2), ("Tiny.", 2, 2.04), ("Again.", 2.04, 3), ("Last.", 3, 3.5)]
    ctx = _cut_ctx(tmp_path, spec, [(0.5, 1), (1.2, 3.5)], 4, edits={"cut": [1, 3]})
    edl = build_edl(ctx)
    assert edl["kept_sentences"] == [0, 4]
    assert any("Tiny." in w and "dropped" in w for w in edl["warnings"])


def test_frame_margin_on_a_scan_drop_never_silently_clips_a_kept_word(tmp_path):
    spec = [("Cut.", 0.5, 1.01), ("First.", 1.02, 1.6)]
    ctx = _cut_ctx(tmp_path, spec, [(0.5, 1.6)], 2.5)
    edl = build_edl(ctx, prohibit={0})
    assert edl["pieces"][0]["src0"] >= 1.01
    # A piece starts on a frame, so less than one frame may be missing; anything longer needs a note.
    late = edl["pieces"][0]["src0"] - 1.02
    assert late < 1 / edl["fps"] or any("First." in w and "1.02s" in w for w in edl["warnings"])


def test_touching_word_needs_no_extra_frame_of_discarded_speech():
    words = words_of([("First.", 0.5, 1.013), ("Cut.", 1.013, 2), ("Last.", 2.5, 3)])
    pieces = [dict(src0=0, src1=1.0333), dict(src0=2.2, src1=3.5)]
    notes = []
    protect_joins(pieces, words, {0, 2}, {0: 0, 1: 1, 2: 2}, set(), set(), np.full(350, -20.0), 30, 0.15, notes=notes)
    assert pieces[0]["src1"] == 1.013
    assert notes[0]["kind"] == "release" and notes[0]["release_s"] == 0


@settings(deadline=None, max_examples=100)
@example([(3, 0, True, True), (30, 50, False, False)])  # scene at the aligned end, voice already over
@given(st.lists(st.tuples(st.integers(3, 50), st.integers(0, 110), st.booleans(), st.booleans()), min_size=1, max_size=7))
def test_tight_cuts_keep_whole_words_or_explain_the_repair(layout):
    # The first complete sentence always provides a usable cut.
    spec, drops, scenes = [("First.", 0.5, 1.0)], [], []
    for i, (length, gap, drop, scene) in enumerate(layout, 1):
        end = spec[-1][2]
        start = round(end + gap / 100, 2)
        if scene:
            scenes.append(round(end + min(gap, 4) / 100, 2))
        spec.append((f"Word{i}.", start, round(start + length / 100, 2)))
        if drop:
            drops.append(i)
    with tempfile.TemporaryDirectory() as d:
        ctx = _cut_ctx(Path(d), spec, [(a, b) for _, a, b in spec], spec[-1][2] + 0.5, edits={"cut": drops}, scenes=scenes)
        ctx.profile.values["cut.end_complete_within_s"] = 0  # isolate join repairs from pitch-based ending selection
        edl = build_edl(ctx)
    assert edl["pieces"] and not edl["reject"] and not set(drops).intersection(edl["kept_sentences"])
    for i, (word, a, b) in enumerate(spec):
        if i in drops:
            continue
        if i not in edl["kept_sentences"] or not any(p["src0"] <= a and b <= p["src1"] for p in edl["pieces"]):
            assert any(word in note and (f"{b:.2f}s" in note or f"{a:.2f}s" in note) for note in edl["warnings"])


def _env(n, spans, base=-60.0):
    env = np.full(n, base)
    for a, b, db in spans:
        env[round(a * 100) : round(b * 100)] = db
    return env


def test_a_hesitation_the_aligner_glued_to_the_kept_word_is_cut_at_its_own_pause():
    # nasa-gavin-60 after #518: "direction." 36.40-36.80 then "Uh," aligned 36.80-37.46 with no gap, though the audio
    # pauses 36.96-37.28 inside that span; the repeat "and so," is trimmed. The cut was refused ("Stranded hesitation").
    words = [
        dict(i=0, w="direction.", t0=0.4, t1=0.8),
        dict(i=1, w="Uh,", t0=0.8, t1=1.46),
        dict(i=2, w="and", t0=1.56, t1=1.64),
        dict(i=3, w="so,", t0=1.68, t1=1.78),
        dict(i=4, w="so", t0=2.0, t1=2.06),
        dict(i=5, w="these", t0=2.16, t1=2.34),
    ]
    env = _env(300, [(0.4, 0.62, -22), (0.66, 0.94, -35), (1.3, 1.66, -24), (1.68, 1.78, -24), (2.0, 2.4, -24)])
    pieces = [dict(src0=0.0, src1=1.6667), dict(src0=1.9667, src1=3.0)]
    removed, pauses = {2, 3}, {}
    protect_joins(pieces, words, {0, 1}, {0: 0, 1: 1, 2: 1, 3: 1, 4: 1, 5: 1}, removed, set(), env, 30, 0.15, pauses=pauses)
    assert {1, 2, 3} <= removed
    assert 0.8 + trims.TAIL <= pieces[0]["src1"] <= 1.3  # the release kept, the "uh" sound (1.30 on) left out
    # The validator knows that only the pause in the word's written time plays (#1371), and still hears its sound.
    sents = [dict(id=0, w0=0, w1=0), dict(id=1, w0=1, w1=5)]
    E = dict(max_pause=1.2, max_cuts_per_min=60, frame=1 / 30, pauses=pauses)
    assert validate(pieces, words, {0, 1}, sents, E, removed)[0] == []
    pieces[0]["src1"] = 1.45
    assert "removed word 'Uh,'" in validate(pieces, words, {0, 1}, sents, E, removed)[0][0]


@pytest.mark.parametrize("um", ["um", "um..."])
@pytest.mark.parametrize(
    ("sound", "stays"),
    [
        ([(2.0, 2.3)], True),  # it runs on from "right,", and only quiet follows: the quiet is no place to cut (#1371)
        ([(2.0, 2.52)], True),
        ([(2.0, 2.3), (2.6, 2.63)], True),  # a short noise after it does not make that quiet its pause
        ([(2.45, 2.64)], False),  # quiet first: cut at that pause
        ([(2.3, 2.64)], False),
    ],
)
def test_a_hesitation_right_after_a_word_plays_whole_or_not_at_all(tmp_path, um, sound, stays):
    spec = [
        ("Yes,", 0.5, 0.7),
        ("that", 0.72, 0.9),
        ("is", 0.92, 1.1),
        ("all", 1.12, 1.4),
        ("right,", 1.42, 2.0),
        (um, 2.02, 2.64),
    ]
    spec += [(w, 5 + k / 4, 5.2 + k / 4) for k, w in enumerate("A lot of people ask.".split())]
    edl = build_edl(_cut_ctx(tmp_path, spec, [(0.5, 2.0), *sound, (5.0, 6.2)], 7.5, aligned=False))
    assert edl["reject"] == [] and edl["kept_sentences"] == [0, 1]
    assert edl.get("trimmed_words", []) == ([] if stays else [5])
    end = edl["pieces"][0]["src1"]
    assert end >= sound[0][1] if stays else 2.0 + trims.TAIL - 1e-3 <= end <= sound[0][0]


def test_a_hesitation_glued_to_the_kept_word_with_no_pause_is_kept():
    words = [dict(i=0, w="direction.", t0=0.4, t1=0.8), dict(i=1, w="Uh,", t0=0.8, t1=1.0), dict(i=2, w="so", t0=2.0, t1=2.1)]
    env = _env(300, [(0.4, 1.5, -22), (2.0, 2.4, -24)])  # the "uh" runs on from the word: no quiet to cut at
    notes, removed = [], set()
    protect_joins(
        [dict(src0=0, src1=1.0), dict(src0=1.9, src1=3)],
        words,
        {0, 1},
        {0: 0, 1: 0, 2: 1},
        removed,
        set(),
        env,
        30,
        0.15,
        notes=notes,
    )
    assert not removed and notes[0]["kind"] == "untrim" and notes[0]["kept"] == "Uh,"


def test_an_aligned_filler_opening_a_dropped_sentence_leaves_room_for_the_release():
    # the sample take after #518: "boundary." ends at 17.84, the dropped retake opens with "Um," whose letters the
    # aligner could not place (gap 17.84-21.16). Its sound is at 18.82, not at the gap's start: the release fits.
    words = [
        dict(i=0, w="boundary.", t0=0.5, t1=1.0),
        dict(i=1, w="Um,", t0=1.9, t1=1.98, gap_t0=1.0, gap_t1=3.0),
        dict(i=2, w="long", t0=3.0, t1=3.3),
        dict(i=3, w="Long", t0=5.0, t1=5.3),
    ]
    env = _env(700, [(0.5, 1.0, -20), (1.0, 1.08, -35), (1.9, 2.1, -25), (3.0, 3.5, -20), (5.0, 5.5, -20)])
    pieces = [dict(src0=0.0, src1=1.1), dict(src0=4.95, src1=6.0)]
    protect_joins(pieces, words, {0, 2}, {0: 0, 1: 1, 2: 1, 3: 2}, set(), set(), env, 30, 0.15)
    assert 1.0 + trims.TAIL <= pieces[0]["src1"] < 1.9


def _stranded_and(pause, pre=0.35, post=0.45, **extra):
    """ "data," ends at 1.0; ``pause`` s later a stranded "um" the cut drops; "Next" opens the next piece at 5.0."""
    on = 1.0 + pause
    words = [dict(i=0, w="data,", t0=0.5, t1=1.0), dict(i=1, w="um", t0=on, t1=on + 0.2)]
    words += [dict(i=2, w="discard", t0=3.5, t1=3.9), dict(i=3, w="Next", t0=5.0, t1=5.5)]
    env = np.full(700, -60.0)
    for a, b in ((0.5, 1.0), (on, on + 0.2), (3.5, 3.9), (5.0, 5.5)):
        env[round(a * 100) : round(b * 100)] = -20
    pieces = [dict(src0=0.2, src1=on + 0.2 + post), dict(src0=5.0 - pre, src1=5.9)]
    sent_of, removed, kept = {0: 0, 1: 0, 2: 1, 3: 2}, set(), {0, 2}
    E = dict(max_pause=0.9, pre_roll=pre, post_roll=post, **extra)
    protect_joins(pieces, words, kept, sent_of, removed, set(), env, 30, 0.15)
    before = pieces[0]["src1"] - 1.0 + 5.0 - pieces[1]["src0"]
    tighten_joins(pieces, words, kept, sent_of, removed, env, 30, E)
    return before, pieces[0]["src1"] - 1.0 + 5.0 - pieces[1]["src0"], removed, pieces


def test_the_pause_before_a_dropped_hesitation_is_tightened():
    # A fresh install's own transcript of the sample take: the pause before the dropped word stayed at the end of the
    # piece, and the finished edit stopped at QA's ``pauses`` (1.2 s).
    before, after, removed, _ = _stranded_and(0.88)
    assert removed == {1} and before > 1.2
    assert after == pytest.approx(0.8, abs=2 / 30)


def test_a_join_within_the_limit_is_left_alone():
    before, after, _, _ = _stranded_and(0.5)
    assert before == after <= 0.9


def test_a_key_point_keeps_its_longer_pause():
    _, after, _, _ = _stranded_and(0.7, key_sids={0}, key_pause=1.1, key_post=0.65)
    assert after > 0.9 + 1 / 30


@pytest.mark.parametrize("pause", [round(0.14 + 0.04 * k, 2) for k in range(20)])
@pytest.mark.parametrize("pre,post", [(0.35, 0.45), (0.1, 0.12), (0.0, 0.0)])
def test_no_join_is_longer_than_the_limit_or_cuts_the_last_word(pause, pre, post):
    _, after, _, pieces = _stranded_and(pause, pre, post)
    assert after <= 0.9 + 1 / 30 + 1e-3
    assert pieces[0]["src1"] >= 1.0 + trims.TAIL - 1e-3 and pieces[1]["src0"] <= 5.0


@pytest.mark.parametrize("pre,post", [(0.7, 0.7), (0.04, 1.5)])
def test_oversized_rolls_share_the_pause_budget(pre, post):
    before, after, _, pieces = _stranded_and(1.4, pre=pre, post=post)
    assert before > 1.2 and after <= 0.9 + 1e-6
    assert pieces[0]["src1"] >= 1 + trims.TAIL and pieces[1]["src0"] <= 5 - trims.HEAD


@pytest.mark.parametrize(("late_ms", "noted"), [(1, False), (29, False), (45, True)])
def test_only_a_loss_of_a_whole_frame_is_noted(late_ms, noted):
    words = [{"i": 0, "w": "one", "t0": 1.0, "t1": 1.4}, {"i": 1, "w": "two", "t0": 2.0, "t1": 2.4}]
    pieces = [{"src0": 0.9, "src1": 1.5}, {"src0": 2.0 + late_ms / 1000, "src1": 2.6}]
    conflicts = _word_conflicts(pieces, words, {0}, {0: 0, 1: 0}, set(), 1 / 30)
    assert bool(conflicts) == noted
