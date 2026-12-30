"""Cuts on a take recorded outdoors: the voice over steady or changing street noise (all sound here is synthetic).

A kept word's ending is over when it has sunk into the background, however loud that is; a word that runs straight into
the filler, or that ends on a burst, stays whole. QA knows what the cut refused and why, and never renders again for it.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from rushes import edges, trims
from rushes.stages.audio import splice_pcm

SR, HOP, FPS = 16000, 0.01, 30.0


def noise(n: int, db: float, seed: int = 0, pink: bool = True) -> np.ndarray:
    """``n`` samples of steady noise at ``db`` dBFS: pink (a road, wind) or white."""
    x = np.random.default_rng(seed).standard_normal(n)
    if pink:
        f = np.fft.rfft(x)
        x = np.fft.irfft(f / np.sqrt(np.maximum(np.arange(len(f)), 60 * n / SR)), n)
    return x / np.sqrt(np.mean(x**2)) * 10 ** (db / 20)


def voice(duration: float, sounds: list[tuple[float, float, float]], fade: float = 0.03) -> np.ndarray:
    """A voice-like harmonic tone in each ``(t0, t1, dBFS)``, with a short onset and a release of ``fade`` s."""
    t = np.arange(round(duration * SR)) / SR
    x = np.zeros(len(t))
    tone = sum(np.sin(2 * np.pi * 130 * k * t) / k for k in range(1, 12))
    tone /= np.sqrt(np.mean(tone**2))
    for a, b, db in sounds:
        x += tone * 10 ** (db / 20) * np.clip(np.minimum((t - a) / 0.01, (b - t) / fade), 0, 1)
    return x


def words_of(spec) -> list[dict]:
    return [{"i": i, "w": w, "t0": a, "t1": b, "aligned": True} for i, (w, a, b) in enumerate(spec)]


def refine(words: list[dict], x: np.ndarray, w: int = 1) -> dict:
    found = [trims._cand(words, "filler", w, w)]
    trims.annotate(found, "main")
    env = trims.envelope(x, SR, HOP)
    trims.refine(found, words, env, HOP, fps=FPS, handle=0.005, protect_release=True, max_pause=0.9, min_gap=0.16)
    return found[0]


# A quiet lane for 3 s, then a street. "at" ends at 4.50, 60 ms of street, "uh" 4.56-4.80, the next word from 5.00.
SPEC = [("quiet", 0.5, 1.0), ("lane", 1.4, 1.8), ("stop", 4.2, 4.5), ("uh,", 4.62, 4.68), ("here", 5.02, 5.3), ("now.", 5.4, 5.8)]
SOUND = [(0.5, 1.0, -18), (1.4, 1.8, -18), (4.2, 4.5, -18), (4.57, 4.8, -14), (5.0, 5.8, -18)]


def street(db: float, sounds=SOUND, duration: float = 7.0, seed: int = 0) -> np.ndarray:
    n = round(duration * SR)
    bed = noise(n, -62, seed)
    bed[3 * SR :] = noise(n, db, seed + 1)[3 * SR :]
    return voice(duration, sounds) + bed


@pytest.mark.parametrize("seed", [0, 3, 9])
@pytest.mark.parametrize("db", [-60, -45, -38, -33])
def test_a_filler_after_a_word_that_sank_into_the_street_is_cut(db, seed):
    t = refine(words_of(SPEC), street(db, seed=seed), w=3)
    assert t["action"] == "cut", t["why"]  # was "tight": the street counted as the word's own ending
    assert 4.5 - 1e-6 <= t["cut0"] <= 4.58  # after "stop", before "uh"
    assert 4.78 <= t["cut1"] <= 5.01  # after "uh", before "here"


@pytest.mark.parametrize("db", [-60, -45, -38])
def test_a_word_that_runs_into_the_filler_is_never_clipped(db):
    sounds = [*SOUND[:2], (4.2, 4.8, -16), SOUND[-1]]  # one sound from "stop" through "uh"
    t = refine(words_of(SPEC), street(db, sounds), w=3)
    assert (t["action"], t["why"]) == ("keep", "tight")


@pytest.mark.parametrize("db", [-60, -45, -38])
def test_a_final_burst_over_the_street_stays_with_its_word(db):
    # the closure 4.50-4.54, the burst 4.54-4.60, a pause, then "uh" from 4.72
    sounds = [*SOUND[:3], (4.54, 4.6, -24), (4.72, 4.85, -14), SOUND[-1]]
    spec = [*SPEC[:3], ("uh,", 4.76, 4.82), *SPEC[4:]]
    t = refine(words_of(spec), street(db, sounds), w=3)
    assert t["action"] == "cut" and t["cut0"] >= 4.59, t


@pytest.mark.parametrize("db", [-45, -38, -33])
def test_the_street_runs_on_through_the_join(db):
    x = street(db, seed=5)
    t = refine(words_of(SPEC), x, w=3)
    pieces = [{"src0": 3.0, "src1": t["cut0"]}, {"src0": t["cut1"], "src1": 7.0}]
    y = splice_pcm(x, SR, pieces, crossfade_ms=10.0)
    env = trims.envelope(y, SR, HOP)
    k = round((t["cut0"] - 3.0) / HOP)
    assert float(env[k - 4 : k + 5].min()) >= db - 6  # no hole: the background's own level on both sides and in between
    assert float(np.abs(env[k - 1] - env[k + 1])) < 40


def test_a_stop_closed_before_the_filler_ends_its_word():
    # "at": the vowel to 1.88, silence, and its burst at 1.96 is already the "uh"
    words = words_of([("We're", 1.4, 1.6), ("at,", 1.72, 1.96), ("uh,", 2.1, 2.2), ("home.", 2.5, 2.9)])
    x = voice(4, [(1.4, 1.88, -18), (1.955, 2.3, -14), (2.48, 2.9, -18)]) + noise(4 * SR, -50)
    t = refine(words, x, w=2)
    assert t["action"] == "cut" and 1.92 <= t["cut0"] <= 1.97
    words[1]["w"] = "so,"  # a vowel is not over at a closure: what follows it may be the vowel itself
    assert refine(words, x, w=2)["why"] == "tight"


def test_a_clean_cut_is_chosen_before_one_in_a_dip():
    # "in, in": the first copy follows "changes" with only a dip, the second stands in the quiet
    words = words_of([("changes", 0.5, 1.0), ("in,", 1.1, 1.16), ("in", 1.5, 1.56), ("data.", 1.75, 2.2)])
    env = np.full(300, -60.0)
    for a, b, db in [(0.5, 1.03, -20), (1.03, 1.07, -36), (1.07, 1.25, -20), (1.45, 1.62, -20), (1.72, 2.2, -20)]:
        env[round(a / HOP) : round(b / HOP)] = db
    found = trims.detect(words, "en")
    trims.annotate(found, "main")
    trims.refine(found, words, env, HOP, fps=FPS, handle=0.005, protect_release=True)
    assert found[0]["action"] == "cut" and found[0]["moved"] == "second"


# --- the cut stage ---------------------------------------------------------------------------------------------------


def cut_ctx(tmp_path, spec, x, unaligned=(), **values):
    import soundfile as sf

    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.transcribe import sentences_from_words

    prof = load("talking-head", hardware="cpu")
    prof.values.update({"cut.pre_roll": 0.1, **values})
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=prof)
    words = words_of(spec)
    for i in unaligned:
        words[i]["aligned"] = False
    dur = len(x) / SR
    docs = {
        "words": {"schema": "rushes.words/1", "words": words},
        "sentences": {"schema": "rushes.sentences/1", "sentences": sentences_from_words(words, end_t=dur)},
        "ingest": {"main": str(tmp_path / "take.mp4"), "duration": dur, "fps": FPS},
        "transcribe": {"schema": "rushes.transcribe/1", "engine": "whisper.cpp", "timing": "aligned"},
    }
    for name, doc in docs.items():
        ctx.w(f"{name}.json").write_text(json.dumps(doc))
    sf.write(ctx.w("voice.wav"), x.astype(np.float32), SR, subtype="FLOAT")
    return ctx


def build(ctx):
    from rushes.stages.cut import build_edl

    edl = build_edl(ctx)
    return edl, json.loads(ctx.w("trims.json").read_text())["items"]


def test_the_cut_stage_keeps_the_trim_the_join_has_room_for(tmp_path):
    """The join check knew only the fixed 80 ms after a word and put the filler back."""
    edl, items = build(cut_ctx(tmp_path, SPEC, street(-38), **{"cut.min_piece": 0.3}))
    assert [t["action"] for t in items] == ["cut"], items
    assert edl["trimmed_words"] == [3] and not any("kept trim" in w for w in edl["warnings"])


def test_an_unaligned_filler_that_stands_alone_is_cut_by_its_sound(tmp_path):
    spec = [("We", 0.5, 0.7), ("have,", 0.8, 1.2), ("um,", 1.22, 1.9), ("Norwegian", 2.32, 2.8), ("coast.", 2.9, 3.4)]
    alone = [(0.5, 1.2, -18), (1.7, 1.95, -14), (2.3, 3.4, -18)]
    edl, items = build(cut_ctx(tmp_path / "a", spec, voice(5, alone) + noise(5 * SR, -46), unaligned=[2]))
    assert items[0]["action"] == "cut", items
    assert 1.2 <= items[0]["cut0"] <= 1.7 and 1.95 <= items[0]["cut1"] <= 2.31
    glued = [(0.5, 1.95, -18), (2.3, 3.4, -18)]  # nothing says where "have" ends
    _, items = build(cut_ctx(tmp_path / "b", spec, voice(5, glued) + noise(5 * SR, -46), unaligned=[2]))
    assert (items[0]["action"], items[0]["why"]) == ("keep", "unaligned")


@pytest.mark.parametrize("opener", ["So,", "And,", "But,"])
def test_a_filler_cannot_take_the_short_opener_before_it(tmp_path, opener):
    spec = [("It", 0.5, 0.6), ("works.", 0.7, 1.2), (opener, 3.0, 3.2), ("uh,", 3.6, 3.7), ("we", 4.2, 4.3), ("won.", 4.4, 5.8)]
    x = voice(8, [(0.5, 1.2, -18), (3.0, 3.2, -18), (3.5, 3.8, -14), (4.2, 5.8, -18)]) + noise(8 * SR, -48)
    edl, items = build(cut_ctx(tmp_path, spec, x))
    assert [(t["words"], t["why"]) for t in items] == [(["uh,"], "min_piece")]
    assert not edl.get("trimmed_words") and edl["caption_dropped_words"] == [3]
    assert any(p["src0"] <= 3.0 and p["src1"] >= 4.3 for p in edl["pieces"])


def test_so_still_leads_into_we_across_a_removed_filler(tmp_path):
    spec = [("It", 0.5, 0.7), ("works", 0.8, 1.5), ("so", 2, 2.12), ("um", 2.4, 2.6), ("we", 3.1, 3.3), ("win.", 3.4, 4)]
    x = voice(5, [(0.5, 1.5, -18), (2, 2.12, -18), (2.4, 2.6, -18), (3.1, 4, -18)]) + noise(5 * SR, -48)
    ctx = cut_ctx(tmp_path, spec, x)
    edl, items = build(ctx)
    assert [(t["words"], t["action"]) for t in items] == [(["um"], "cut")]
    assert edl["trimmed_words"] == [3]
    assert edl["pieces"][0]["src1"] >= 2.12

    ctx.profile.values["cut.filler_words"] = ["so"]
    edl, items = build(ctx)
    assert [t["words"] for t in items] == [["so", "um"]] and edl["trimmed_words"] == [2, 3]


@pytest.mark.parametrize("before", [None, "uh,", "like,"])
def test_a_word_written_as_um_keeps_its_sound(tmp_path, before):
    # The first sound is a steady vowel. The second starts with an S just before the forced letters.
    spec = [("We", 0.5, 0.8), ("go", 0.9, 1.2), ("Um,", 1.8, 1.9), ("now.", 2.3, 2.9)]
    if before:
        spec.append((before, 3.2, 3.3))
    spec += [("um,", 3.5, 3.62), ("and", 3.9, 4.1), ("we", 4.12, 4.2), ("win.", 4.3, 4.9)]
    x = voice(6, [(0.5, 1.2, -18), (1.6, 2, -26), (2.3, 2.9, -18), (3.5, 3.85, -26), (3.9, 4.9, -18)])
    s = slice(round(3.4 * SR), round(3.5 * SR))
    x[s] = noise(s.stop - s.start, -28, pink=False)
    edl, items = build(cut_ctx(tmp_path, spec, x + noise(6 * SR, -60), **{"cut.filler_words": ["like"]}))
    assert [(t["w0"], t["action"]) for t in items] == [(2, "cut")]
    assert edl["trimmed_words"] == [2]
    assert edl["caption_dropped_words"] == {None: [4], "uh,": [4, 5], "like,": [5]}[before]
    assert any(p["src0"] <= 3.4 and p["src1"] >= 3.9 for p in edl["pieces"])


def test_a_repeat_cannot_take_a_misheard_word_as_its_connector(tmp_path):
    spec = [("Go.", 0.2, 0.8), ("Um,", 1.3, 1.4), ("so", 1.42, 1.52), ("so", 1.8, 1.88), ("these", 2, 2.3), ("work.", 2.4, 3.4)]
    x = voice(4, [(0.2, 0.8, -20), (1.25, 1.6, -20), (1.78, 3.4, -20)]) + noise(4 * SR, -60)
    ctx = cut_ctx(tmp_path, spec, x)
    doc = json.loads(ctx.w("words.json").read_text())
    doc["words"][1]["word_under_filler"] = True
    ctx.w("words.json").write_text(json.dumps(doc))
    edl, items = build(ctx)
    assert [t["reason"] for t in items] == ["repeat"]
    assert 1 not in edl.get("trimmed_words", []) and 1 in edl["caption_dropped_words"]


@pytest.mark.parametrize("phrase", ["I um think I think", "I um can, I will"])
def test_a_misheard_word_stays_inside_a_repeat_or_restart(tmp_path, phrase):
    from rushes.artifacts import write_artifact
    from rushes.stages import captions, qa

    spec = [("Great.", 0.1, 0.7)] + [(w, 1.6 + i * 0.6, 1.85 + i * 0.6) for i, w in enumerate((phrase + " go.").split())]
    x = voice(7, [(a, b, -20) for _, a, b in spec]) + noise(7 * SR, -60)
    ctx = cut_ctx(tmp_path, spec, x)
    doc = json.loads(ctx.w("words.json").read_text())
    doc["words"][2]["word_under_filler"] = True
    ctx.w("words.json").write_text(json.dumps(doc))
    edl, items = build(ctx)
    assert not edl.get("trimmed_words") and edl["caption_dropped_words"] == [2]
    shown, _, _ = captions.caption_stream(doc["words"], edl, items)
    write_artifact(ctx.w("words_out.json"), "words_out", shown)
    run = qa.QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={})
    qa.disfluency_family(run)
    assert run.gates["edit_no_repeats"]


@pytest.mark.parametrize("letters", [True, False])
def test_a_word_written_as_a_filler_sentence_stays(tmp_path, letters):
    from rushes.stages.retakes import retakes

    spec = [("Done.", 0.5, 1.2), ("Um.", 1.8, 2), ("We", 2.6, 3), ("won.", 3.1, 4.1)]
    x = voice(5, [(a, b, -20) for _, a, b in spec]) + noise(5 * SR, -60)
    if not letters:
        x[round(1.7 * SR) : round(1.8 * SR)] = noise(SR // 10, -24, pink=False)
    ctx = cut_ctx(tmp_path, spec, x)
    if letters:
        doc = json.loads(ctx.w("words.json").read_text())
        doc["words"][1]["word_under_filler"] = True
        ctx.w("words.json").write_text(json.dumps(doc))
    retakes(ctx)
    for cut in ([], [0], [1]):
        (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": cut}))
        edl, items = build(ctx)
        assert edl["cut_sentences"] == cut and not items
        assert any(p["src0"] <= 1.7 and p["src1"] >= 2 for p in edl["pieces"]) == (1 not in cut)


def test_a_quiet_gap_after_have_is_not_a_filler(tmp_path):
    # All three times were shifted to fit. A real hesitation earlier in the take ends before its letters.
    spec = [("We", 0.5, 0.7), ("need", 0.8, 1.2), ("um", 1.8, 1.9), ("time.", 2.3, 2.7)]
    spec += [("We", 3, 3.2), ("have", 3.2, 3.657), ("um,", 3.657, 3.742), ("it.", 3.742, 4.4)]
    sounds = [(0.5, 1.2, -18), (1.4, 1.7, -25), (2.3, 2.7, -18), (3, 3.657, -18), (3.742, 4.4, -18)]
    edl, items = build(cut_ctx(tmp_path, spec, voice(5, sounds) + noise(5 * SR, -61), unaligned=[5, 6, 7]))
    assert [(t["words"], t["action"]) for t in items] == [(["um"], "cut")]
    assert edl["trimmed_words"] == [2] and edl["caption_dropped_words"] == [6]


def test_a_silent_uh_does_not_split_a_pause_or_lose_a_veto(tmp_path):
    from rushes.stages.captions import caption_stream, output_words

    spec = [("We", 0.5, 0.7), ("have", 0.8, 1.4), ("uh", 1.55, 1.75), ("more", 1.9, 2.15), ("time.", 2.2, 3)]
    x = voice(4, [(0.5, 1.4, -18), (1.9, 3, -18)]) + noise(4 * SR, -55)
    ctx = cut_ctx(tmp_path, spec, x)
    edl, items = build(ctx)
    assert not items and not edl.get("trimmed_words")
    assert [pause["s"] for pause in edl["pauses"]] == [0.5]
    words = words_of(spec)
    shown, _, starts = caption_stream(words, edl, items)
    assert shown == output_words(words, edl["pieces"], {2}) and not starts

    keep = {"schema": "rushes.edits/2", "keep_trims": [trims.anchor("main", 1.55, 1.75)]}
    (ctx.take / "edits.json").write_text(json.dumps(keep))
    edl, items = build(ctx)
    assert [t["why"] for t in items] == ["veto"] and not edl.get("caption_dropped_words")


def test_a_silent_mark_cannot_hide_a_long_pause(tmp_path):
    spec = [("We", 0.5, 0.7), ("have", 0.8, 1.4), ("uh", 2, 2.2), ("more", 2.9, 3.15), ("time.", 3.2, 4)]
    x = voice(6, [(0.5, 1.4, -18), (2.9, 4, -18)]) + noise(6 * SR, -61)
    plain, _ = build(cut_ctx(tmp_path / "plain", spec[:2] + spec[3:], x))
    edl, items = build(cut_ctx(tmp_path / "marked", spec, x))
    assert len(plain["pieces"]) == 2 and not items
    assert edl["pieces"] == plain["pieces"] and edl["pauses"] == plain["pauses"]
    assert edl["caption_dropped_words"] == [2]


def test_a_full_stop_on_a_silent_mark_does_not_cut_a_short_pause(tmp_path):
    from rushes.stages.retakes import retakes

    spec = [("It", 0.5, 0.7), ("works.", 0.8, 1.4), ("Um.", 1.55, 1.75), ("More", 1.9, 2.15), ("time.", 2.2, 3)]
    ctx = cut_ctx(tmp_path, spec, voice(4, [(0.5, 1.4, -18), (1.9, 3, -18)]) + noise(4 * SR, -55))
    retakes(ctx)
    edl, items = build(ctx)
    assert not items and len(edl["pieces"]) == 1
    assert [pause["s"] for pause in edl["pauses"]] == [0.5]


def test_a_silent_mark_cannot_empty_the_only_sentence_kept(tmp_path):
    ctx = cut_ctx(tmp_path, [("Um.", 0.5, 1.2)], noise(3 * SR, -61))
    (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "keep": [0]}))
    edl, items = build(ctx)
    assert not items and edl["caption_dropped_words"] == [0]
    assert any(p["src0"] <= 0.5 and p["src1"] >= 1.2 for p in edl["pieces"])


# --- the ending ------------------------------------------------------------------------------------------------------

END = [("We", 0.5, 0.7), ("left.", 0.8, 1.2), ("This", 3.6, 3.8), ("is", 3.9, 4.0), ("fine.", 4.1, 4.5)]
END += [("But", 5.2, 5.4), ("the", 5.5, 5.6), ("road", 5.7, 5.98)]


def test_a_complete_sentence_before_the_fragment_is_the_ending_on_a_louder_street(tmp_path, monkeypatch):
    # the level rule alone: a speech detector does not take these test tones for a voice
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda path: None)
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda path: None)
    x = street(-38, [(0.5, 1.2, -18), (3.6, 4.5, -18), (5.2, 6.0, -18)], duration=6.0)
    edl, _ = build(cut_ctx(tmp_path / "a", END, x))
    assert edl["kept_sentences"] == [0, 1] and edl["cut_sentences"] == [2]  # was [0]: the street "ran on" after "fine."
    ran_on = street(-38, [(0.5, 1.2, -18), (3.6, 6.0, -18)], duration=6.0)  # the voice does run on: no ending there
    edl, _ = build(cut_ctx(tmp_path / "b", END, ran_on))
    assert edl["kept_sentences"] == [0]


def test_the_local_background_never_reaches_the_speech():
    env = np.full(600, -20.0)  # voiced throughout: no background to measure
    assert edges.local_floor(env, 3.0, -50.0) == -36.0
    assert edges.pause_follows(env, 3.0, -50.0) is False
    assert edges.local_floor(np.full(600, -60.0), 3.0, -50.0) == -50.0  # never under the take's own floor


# --- QA --------------------------------------------------------------------------------------------------------------


def gate(src0: float, start_open: bool, **kw):
    edl = {"pieces": [{"src0": src0, "src1": 10.6}], "source_duration": 30.0}
    edl["edges"] = {"last_word_t1": 10.0, "sentence_end": True, "start_open": start_open}
    env = np.full(3000, -60.0)
    env[:1010] = -20.0
    bus = np.full(1160, -80.0)
    bus[:1010] = -20.0
    args = {"min_tail_s": 0.3, "master_s": 11.0, "last_word_out_s": 10.3, "bus_env": bus, "lead_pad_s": 0.1}
    return edges.edges_gate(edl, env, **{**args, **kw})


def test_a_recording_that_starts_on_a_word_is_a_note_and_a_cut_into_one_fails():
    ok, info = gate(0.0, True)
    assert ok and info["start"]["bus_open"] and info["start"]["unconfirmed_open"]
    ok, info = gate(2.0, True)  # the edit itself starts inside the speech
    assert not ok and info["start"]["bus_ok"] is False
    ok, info = gate(0.0, False)  # the recording is not open: something else put sound there
    assert not ok and info["start"]["bus_ok"] is False
    ok, info = gate(0.0, True, black_ok=False)
    assert not ok


def disfluency(tmp_path, items, timing="aligned", **values):
    from rushes.stages import qa

    text = "here's the plan, here's the whole plan right here."
    spec = [(w, 0.5 + 0.4 * k, 0.8 + 0.4 * k) for k, w in enumerate(text.split())]
    ctx = cut_ctx(tmp_path, spec, np.zeros(6 * SR), **values)
    piece = {"rush": "main", "src0": 0.0, "src1": 6.0, "out0": 0.0, "out1": 6.0, "f0": 0, "f1": 180}
    edl = {"schema": "rushes.edl/2", "engine": "words", "fps": FPS, "out_fps": FPS, "source": "x", "source_duration": 6.0}
    edl |= {"runtime": 6.0, "pieces": [piece], "chapters": [], "reject": [], "warnings": []}
    ctx.w("edl.json").write_text(json.dumps({**edl, "cut_sentences": [], "kept_sentences": [0]}))
    base = {"rush": "main", "reason": "false_start", "w0": 0, "w1": 2, "t0": 0.5, "t1": 1.6}
    base |= {"words": ["here's", "the", "plan,"], "anchor": "trim:main:500-1600", "id": "trim:0123456789"}
    doc = {"schema": "rushes.trims/1", "timing": timing, "kinds": [], "removed_s": 0, "joins": 0}
    ctx.w("trims.json").write_text(json.dumps({**doc, "items": [{**base, **i} for i in items]}))
    ow = [[a, b, w] for w, a, b in spec]
    ctx.w("words_out.json").write_text(json.dumps({"schema": "rushes.words_out/1", "words": ow}))
    r = qa.QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={})
    qa.disfluency_family(r)
    return r


def test_qa_reports_what_the_cut_refused_and_fails_what_it_missed(tmp_path):
    from rushes.failed_checks import failed_checks

    r = disfluency(tmp_path / "refused", [{"action": "keep", "why": "tight"}])
    assert r.gates["edit_no_repeats"] is True
    assert r.info["disfluency"]["kept"] == [{"t": 0.5, "words": "here's the plan,", "reason": "false_start", "why": "tight"}]
    assert len(r.notices) == 1 and "no room for a clean cut" in r.notices[0] and "remove" not in r.notices[0]

    for k, items in enumerate(([], [{"action": "cut", "why": None}])):  # never seen; or cut on paper and still heard
        r = disfluency(tmp_path / f"missed{k}", items)
        assert r.gates["edit_no_repeats"] is False
        (check,) = failed_checks(["edit_no_repeats"], r.info)
        assert '= "remove"' not in check["fix"] and "edits.json" in check["fix"]  # both settings are on already
        assert check["profile_key"] is None and check["fixable"] is False


def test_qa_still_fails_an_unaligned_repeat_when_the_aligner_never_ran(tmp_path):
    r = disfluency(tmp_path, [{"action": "keep", "why": "unaligned"}], timing="asr")
    assert r.gates["edit_no_repeats"] is False and "aligned" in r.info["disfluency"]["fix"]


def test_qa_names_the_setting_that_is_off(tmp_path):
    r = disfluency(tmp_path, [], **{"cut.repeats": "keep"})
    fix = r.info["disfluency"]["fix"]
    assert 'set cut.repeats = "remove"' in fix and "cut.false_starts" not in fix


@pytest.mark.parametrize(
    ("ran", "had", "heal", "again"),
    [
        (["audio"], None, {"audio": True}, None),  # the same sound a second time
        ([], None, {"audio": True}, "audio"),  # the sound was a reused file: made afresh once
        (["cut"], None, {"edges": {"min_lead_s": 0.14}}, "cut"),
        (["cut"], {"edges": {"min_lead_s": 0.14}}, {"edges": {"min_lead_s": 0.14}}, None),  # already cut that way
        (["audio"], None, {"audio": True, "edges": {"min_tail_s": 0.4}}, "cut"),
    ],
    ids=["audio-ran", "audio-reused", "bounds", "bounds-used", "both"],
)
def test_no_second_render_for_a_repair_that_changes_nothing(ctx_factory, monkeypatch, ran, had, heal, again):
    from rushes import pipeline

    ctx = ctx_factory(**{"review.signoff": False})
    ctx.w("x").parent.mkdir(parents=True, exist_ok=True)
    if had:
        ctx.w("qa-heal.json").write_text(json.dumps(had))
    starts = []

    def fake_run(c, start, stop, force, only, *, force_audio=False):  # noqa: ANN001
        starts.append(start)
        if len(starts) == 1:
            c._shared["ran"].update(ran)
            c._shared["qa_heal"] = heal
            return False
        return True

    monkeypatch.setattr(pipeline, "_run", fake_run)
    assert pipeline.run(ctx) is (again is not None)
    assert starts == ([None] if again is None else [None, again])


# --- captions --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ("We're at, uh, Rosie's, but it closed.", "We're at Rosie's, but it closed."),
        ("And, uh, it was easy.", "And it was easy."),
        ("We drove by, and it, uh, looked shut.", "We drove by, and it looked shut."),
        ("They could have, um, Norway's longest pier.", "They could have Norway's longest pier."),
        # commas that are the sentence's own stay
        ("And, uh, of course, we left.", "And, of course, we left."),
        ("That is what we have, uh, and it works.", "That is what we have, and it works."),
        ("To log in, uh, press the key.", "To log in, press the key."),
        ("When it rains, uh, Rosie's closes.", "When it rains, Rosie's closes."),
        ("I like it, uh, we both do.", "I like it, we both do."),
    ],
)
def test_the_comma_of_a_filler_that_is_not_shown_goes_too(said, shown):
    from rushes.stages.captions import output_words, remove_filler_commas, source_indices

    words = [{"i": i, "w": w, "t0": i * 0.3, "t1": i * 0.3 + 0.2} for i, w in enumerate(said.split())]
    pieces = [{"rush": "main", "src0": 0.0, "src1": 9.0, "out0": 0.0, "out1": 9.0, "f0": 0, "f1": 270}]
    skipped = {i for i, w in enumerate(words) if trims.is_filler(w["w"])}
    ow = output_words(words, pieces, skipped)
    remove_filler_commas(ow, source_indices(words, pieces, skipped), words, skipped, [])
    assert " ".join(w[2] for w in ow) == shown
