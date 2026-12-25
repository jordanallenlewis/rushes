"""Words of a dropped sentence in the lead or tail kept around the sentence next to it (issue #894)."""

import json
from pathlib import Path

import numpy as np
import pytest

from rushes import trims
from rushes.edges import fit_edges
from rushes.stages import qa
from rushes.stages.captions import caption_skip, caption_stream, output_words
from rushes.stages.cut import build_edl, protect_joins, snap

from .test_edges import _cut_ctx, words_of

# The measured take, 450 s earlier: the kept piece 458.6-460.3, "Uh," aligned 460.24-460.30 in the pause up to "Doug".
TAKE = [("We", 8.7, 8.9), ("made", 9.0, 9.3), ("it.", 9.4, 9.8), ("Uh,", 10.24, 10.30), ("Doug", 10.9, 11.2)]
TAKE += [("said.", 11.3, 11.7), ("And", 13.0, 13.2), ("we're", 13.3, 13.6), ("done.", 13.7, 14.2)]
VOICED = [(8.7, 9.8), (10.45, 10.7), (10.9, 11.7), (13.0, 14.2)]


def _take(tmp_path, spec=TAKE, voiced=VOICED, silent=((10.28, 10.33),), gaps=None, cut=(1,), sound=None, **values):
    ctx = _cut_ctx(tmp_path, spec, voiced, 15, edits={"cut": list(cut)}, silent=silent)
    ctx.profile.values.update({"cut.fillers": "remove", "cut.post_roll": 0.45, **values})
    words = json.loads(ctx.w("words.json").read_text())["words"]
    for i, (a, b) in ({3: (9.8, 10.9)} if gaps is None else gaps).items():
        words[i].update(gap_t0=a, gap_t1=b)
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    return ctx, words


def _captions_and_gate(ctx, words, edl):
    ow = output_words(words, edl["pieces"], caption_skip(edl))
    ctx.w("words_out.json").write_text(json.dumps({"schema": "rushes.words_out/1", "words": ow}))
    r = qa.QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={})
    qa.disfluency_family(r)
    return [w[2] for w in ow], r.gates["captions_no_fillers"]


def test_the_tail_ends_before_a_filler_that_opens_a_dropped_sentence(tmp_path):
    ctx, words = _take(tmp_path)
    edl = build_edl(ctx)
    tail = edl["pieces"][0]["src1"]
    assert 9.8 + trims.TAIL <= tail <= 10.24 + 1e-6
    text, ok = _captions_and_gate(ctx, words, edl)
    assert text == ["We", "made", "it.", "And", "we're", "done."] and ok


def test_the_measured_piece_ends_before_the_filler():
    words = [dict(i=0, w="it.", t0=459.4, t1=459.8), dict(i=1, w="Uh,", t0=460.24, t1=460.30, gap_t0=459.8, gap_t1=460.9)]
    words += [dict(i=2, w="Doug", t0=460.9, t1=461.2), dict(i=3, w="And", t0=463.0, t1=463.2)]
    env = np.full(46500, -60.0)
    for a, b in ((459.4, 459.8), (460.45, 460.7), (460.9, 461.2), (463.0, 463.2)):
        env[round(a * 100) : round(b * 100)] = -20
    env[46029:46032] = -80  # the quietest frame of the pause is past the filler's letters
    pieces = [dict(src0=458.6, src1=460.2333), dict(src0=462.8, src1=464.0)]
    protect_joins(pieces, words, {0, 2}, {0: 0, 1: 1, 2: 1, 3: 2}, set(), set(), env, 30, 0.15)
    assert 459.8 + trims.TAIL <= pieces[0]["src1"] <= 460.24


def test_a_filler_with_no_room_before_it_is_heard_but_not_written(tmp_path):
    """The kept word still sounds over the filler's letters: its release stays whole, the caption leaves the filler out."""
    spec = [*TAKE]
    spec[3] = ("Uh,", 9.82, 9.86)
    voiced = [(8.7, 9.9), *VOICED[1:]]
    ctx, words = _take(tmp_path, spec, voiced, silent=(), gaps={3: (9.8, 10.9)})
    edl = build_edl(ctx)
    assert edl["pieces"][0]["src1"] >= 9.8 + trims.TAIL
    assert edl["stray_words"] == [3]
    text, ok = _captions_and_gate(ctx, words, edl)
    assert "Uh," not in text and ok


def test_a_word_of_a_dropped_sentence_under_a_kept_one_is_not_written(tmp_path):
    """Not only fillers: "Doug" overlaps the start of the kept sentence, so its lead holds most of the word."""
    spec = [("We", 8.7, 8.9), ("left.", 9.0, 9.6), ("Doug.", 12.6, 13.05), ("And", 13.0, 13.2), ("done.", 13.3, 13.9)]
    ctx, words = _take(tmp_path, spec, [(8.7, 9.6), (12.6, 13.9)], silent=(), gaps={}, cut=(), **{"cut.pre_roll": 0.35})
    ctx.w("flags.json").write_text(json.dumps({"schema": "rushes.flags/1", "flags": {"1": ["tangent"]}}))
    edl = build_edl(ctx)  # the cut dropped it; a word a person takes out is not even heard
    assert edl["stray_words"] == [2]
    ow, src, starts = caption_stream(words, edl, [])
    assert [w[2] for w in ow] == ["We", "left.", "And", "done."] and src == [0, 1, 3, 4]
    assert not starts  # the caption of "And" does not reach back over the dropped word
    assert "Doug." in [w[2] for w in output_words(words, edl["pieces"], set(edl.get("trimmed_words") or []))]  # qa hears it


def test_a_cut_without_such_words_lists_none(tmp_path):
    ctx, _ = _take(tmp_path, cut=())
    assert "stray_words" not in build_edl(ctx)


def _lead(q_start, sound, onset=3.0):
    words = [dict(i=0, w="Done.", t0=0.5, t1=1.0), dict(i=1, w="so,", t0=1.5, t1=1.8)]
    words += [dict(i=2, w="uh,", t0=1.9, t1=1.96, gap_t0=1.8, gap_t1=3.0), dict(i=3, w="Next", t0=3.0, t1=3.4)]
    env = np.full(450, -60.0)
    for a, b in ((0.5, 1.0), (1.5, 1.8), sound, (onset, 3.4)):
        env[round(a * 100) : round(b * 100)] = -20
    pieces = [dict(src0=0.0, src1=1.3), dict(src0=q_start, src1=4.0)]
    protect_joins(pieces, words, {0, 2}, {0: 0, 1: 1, 2: 1, 3: 2}, set(), set(), env, 30, 0.15)
    return pieces[1]["src0"]


def test_the_lead_starts_after_a_filler_that_ends_a_dropped_sentence():
    assert 2.8 <= _lead(2.6333, (2.5, 2.8)) <= 3.0 - trims.HEAD


@pytest.mark.parametrize(("sound", "onset"), [((2.5, 2.98), 3.0), ((2.5, 3.0), 3.0), ((2.0, 2.4), 3.0), ((2.5, 2.88), 2.9)])
def test_the_lead_stays_when_there_is_no_room_or_nothing_to_clear(sound, onset):
    assert _lead(2.6333, sound, onset) == 2.6333


@pytest.mark.parametrize(("end", "clear"), [(2.6, True), (2.9, False)])
def test_the_first_lead_starts_after_such_a_filler(end, clear):
    start = _first_lead(end)
    assert (start >= end) is clear and start <= 2.8


def test_the_frame_snap_does_not_step_back_into_the_filler():
    piece = dict(src0=_first_lead(2.62), src1=4.4)
    snap([piece], 30.0, 6.0)
    assert piece["src0"] == 2.6333


def test_a_first_lead_with_nothing_to_clear_keeps_its_time():
    assert _first_lead(2.35) == pytest.approx(2.39)  # off the frame grid: snapping is the cut stage's, not done here


def _first_lead(end):
    words = words_of([("so,", 1.0, 1.2), ("uh,", 1.3, 1.36), ("Next", 3.0, 3.4), ("one.", 3.5, 4.0)])
    words[1].update(gap_t0=1.2, gap_t1=3.0)
    sents = [dict(id=0, w0=0, w1=1, text="so, uh,"), dict(id=1, w0=2, w1=3, text="Next one.")]
    env = np.full(600, -60.0)
    for a, b in ((1.0, 1.2), (2.3, end), (3.0, 4.0)):
        env[round(a * 100) : round(b * 100)] = -20
    pieces = [dict(src0=2.5, src1=4.4)]
    cut = [(w["t0"], w["t1"]) for w in words[:2]]
    fit_edges(
        pieces, words, {1}, sents, env, -60.0, duration=6.0, scene_starts=[], lead_in=0.61, tail=0.4, post_roll=0.4,
        forbidden=cut, min_lead_s=0.2, fps=30.0,
    )  # fmt: skip
    return pieces[0]["src0"]
