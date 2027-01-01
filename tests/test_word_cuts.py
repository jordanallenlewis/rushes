"""One word taken out of the edit, or put back (#1061)."""

import json
import random

import numpy as np
import pytest

from rushes import word_cuts as wc
from rushes.artifacts import read_artifact
from rushes.stages.captions import caption_stream
from rushes.stages.cut import build_edl

from .test_storyboard_bind import SAID, cut_of, heard
from .test_trims import make_ctx

RATE = 16000
# word, start and end of its sound, pitch and colour
SOUND = [("so", 0.5, 0.8, 120, 500), ("we", 0.9, 1.1, 140, 2200), ("we", 1.1, 1.4, 150, 900), ("know", 1.5, 1.9, 110, 400)]


def voice(sounds, end=2.5):
    t = np.arange(int(end * RATE)) / RATE
    x = 0.0005 * np.random.default_rng(0).standard_normal(len(t))
    for _w, a, b, f0, colour in sounds:
        m = (t >= a) & (t < b)
        for h in range(1, 40):
            if h * f0 < RATE / 2:
                x[m] += 0.2 * np.exp(-((h * f0 - colour) ** 2) / (2 * 300**2)) * np.sin(2 * np.pi * h * f0 * (t[m] - a))
    return x


def words_of(sounds, move=lambda t: t, **more):
    return [{"i": i, "w": s[0], "t0": round(move(s[1]), 3), "t1": round(move(s[2]), 3), **more} for i, s in enumerate(sounds)]


def placed(y, words, w0, w1=None):
    from rushes.trims import envelope

    floor, loud = wc.levels(envelope(y, RATE, 0.01))
    return wc.place(y, RATE, words, w0, w0 if w1 is None else w1, floor, loud)


# ------------------------------------------------------------------------------------------------- where the cut lands
@pytest.mark.parametrize("off", [-0.04, 0.0, 0.04])
def test_the_cut_lands_beside_the_word_and_never_in_its_neighbour(off):
    y = voice(SOUND)
    got = placed(y, words_of(SOUND, lambda t: t + off), 1)
    assert 0.8 - 0.01 <= got["cut0"] <= 0.9 + 0.01, "after the word before it, before the word itself"
    assert abs(got["cut1"] - 1.1) <= 0.02, "where one sound turns into the next, though there is no gap"
    assert got["join"] == "close"
    alone = placed(y, words_of(SOUND, lambda t: t + off), 3)
    assert 1.4 - 0.01 <= alone["cut0"] <= 1.5 + 0.01 and alone["cut1"] >= 1.9 and alone["join"] == "quiet"


def test_the_word_after_a_touching_one_leaves_no_rest():
    y = voice(SOUND)
    got = placed(y, words_of(SOUND, lambda t: t + 0.04), 2)
    assert abs(got["cut0"] - 1.1) <= 0.02 and got["join"] == "close"


def test_a_word_without_a_sound_of_its_own_only_leaves_the_captions():
    y = voice([SOUND[0], SOUND[3]])
    words = words_of([SOUND[0], ("know,", 1.3, 1.34, 0, 0), SOUND[3]], aligned=False)
    assert placed(y, words, 1) is None
    piece = {"src0": 0.4, "src1": 2.0, "sids": [0]}
    pieces, done = wc.take_out([piece], words, {1}, {0, 1, 2}, lambda a, b: None, 30.0, 2.5)
    assert pieces == [piece] and done == [{"w0": 1, "w1": 1, "out": [1], "join": "silent"}]
    assert "leaves the captions" in wc.note(done[0], words)


# ------------------------------------------------------------------------------------------------ which word an entry is
def test_an_entry_finds_its_word_when_the_times_move():
    words = words_of(SOUND)
    ref = wc.name("main", 0.9, 1.1)
    assert ref == "word:main:900-1100"
    assert wc.resolve([ref], words) == ({ref: [1]}, [])
    before = [{"ref": ref, "words": ["we"]}]
    for move in (lambda t: t - 0.06, lambda t: t + 0.06):
        assert wc.resolve([ref], words_of(SOUND, move), before) == ({ref: [1]}, []), "not the second we"
    far = wc.name("main", 1.5, 1.9)
    split = words_of([*SOUND[:3], ("oh", 1.45, 1.58, 0, 0), ("know", 1.62, 2.02, 0, 0)])  # its place names another word now
    assert wc.resolve([far], split, [{"ref": far, "words": ["know"]}]) == ({far: [4]}, [])
    gone = words_of([SOUND[0], SOUND[3]])
    assert wc.resolve([ref, "word:other:900-1100", "nonsense"], gone)[1] == [ref, "word:other:900-1100", "nonsense"]


def test_the_later_choice_wins():
    word, trim = "word:main:900-1100", "trim:main:880-1120"
    ed = {"keep_trims": [trim, "trim:main:5000-5100"]}
    assert wc.edit(ed, out=[word]) == [
        {"path": "cut_words", "op": "add", "value": [word]},
        {"path": "keep_trims", "op": "remove", "value": [trim]},
    ]
    assert ed == {"cut_words": [word], "keep_trims": ["trim:main:5000-5100"]}
    wc.edit(ed, back=[word], hold=[trim])
    assert ed == {"keep_trims": ["trim:main:5000-5100", trim]}


# --------------------------------------------------------------------------------------------------------- in the cut
def ref_of(ctx, n):
    w = read_artifact(ctx.w("words.json"), "words")[n]
    return wc.name("main", w["t0"], w["t1"])


def again(ctx, words, **edits):
    (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut_words": words, **edits}))
    edl = build_edl(ctx)
    return edl, heard(edl, read_artifact(ctx.w("words.json"), "words"))


def test_a_word_of_an_approved_storyboard_part_comes_out(tmp_path):
    ctx, before, _ = cut_of(tmp_path, [{"line": 1}, {"line": 2}, {"line": 0}])
    um = [w["w"] for w in read_artifact(ctx.w("words.json"), "words")].index("um")
    edl, said = again(ctx, [ref_of(ctx, um)])
    assert not edl["reject"] and said == f"{SAID[1]} We measured it twice. {SAID[0]}"
    assert um in edl["trimmed_words"]
    words = read_artifact(ctx.w("words.json"), "words")
    assert " ".join(w[2] for w in caption_stream(words, edl, [])[0]) == said, "the captions follow"
    same = {(p["src0"], p["src1"]) for p in before["pieces"]} & {(p["src0"], p["src1"]) for p in edl["pieces"]}
    assert len(same) == 2, "the other parts did not move"
    (hand,) = read_artifact(ctx.w("trims.json"), "trims")["hand"]
    assert hand["words"] == ["um"] and hand["join"] in ("quiet", "close")
    back, said = again(ctx, [])
    assert [p["src0"] for p in back["pieces"]] == [p["src0"] for p in before["pieces"]] and "um" in said


@pytest.mark.parametrize("n", [0, 2])
def test_the_word_that_opens_or_closes_the_video_comes_out(tmp_path, n):
    ctx, _, _ = cut_of(tmp_path, [{"line": 0}])
    edl, said = again(ctx, [ref_of(ctx, n)])
    assert not edl["reject"] and said == " ".join(w for k, w in enumerate(SAID[0].split()) if k != n)


def test_all_words_of_a_sentence_taken_out_leave_the_sentence_out(tmp_path):
    ctx, _, _ = cut_of(tmp_path, [{"line": 0}, {"line": 1}, {"line": 2}])
    edl, said = again(ctx, [ref_of(ctx, n) for n in range(3, 8)])
    assert not edl["reject"] and said == f"{SAID[0]} {SAID[2]}"


def test_a_filler_the_cut_kept_comes_out_and_a_cut_filler_stays_out(tmp_path):
    # the automatic fillers are off and the word is not placed by the aligner: a person still decides
    ctx = make_ctx(tmp_path, timing="asr", aligned=[True, True, True, False, True, True, True, True, True])
    (tmp_path / "edits.json").write_text(
        json.dumps({"schema": "rushes.edits/2", "cut_words": ["word:main:1850-1900"], "keep_trims": ["trim:main:1850-1900"]})
    )
    edl = build_edl(ctx)
    assert not edl["reject"] and 3 in edl["trimmed_words"]
    a, b = edl["pieces"]
    assert 1.2 < a["src1"] <= 1.47 and 1.9 <= b["src0"] < 2.3, "the vowel goes, both neighbours stay"


def test_a_hand_entry_that_finds_no_word_is_said(tmp_path):
    ctx, _, _ = cut_of(tmp_path, [{"line": 0}])
    edl, said = again(ctx, ["word:main:39000-39100"])
    assert said == SAID[0] and any("39000" in w for w in edl["warnings"])
    tr = read_artifact(ctx.w("trims.json"), "trims")
    assert tr["unmatched_words"] == ["word:main:39000-39100"]


def test_a_word_that_runs_into_its_neighbour_is_known_before_it_is_taken_out():
    from rushes.trims import envelope

    env = envelope(voice(SOUND), RATE, 0.01)
    assert wc.run_together(env, 0.01, words_of(SOUND), range(4)) == [1, 2], "the two that touch, not the ones with a gap"
    pieces = [{"src0": 0.4, "src1": 2.0, "sids": [0]}]
    (row,) = wc.listed(pieces, lambda i: 0, words_of(SOUND), set(), [], [], {1, 2})
    assert [w.get("tight") for w in row] == [None, True, True, None]


def test_listed_uses_the_first_matching_piece_in_edit_order():
    rng = random.Random(23)
    for _ in range(1000):
        pieces = []
        for _ in range(rng.randrange(9)):
            start = rng.randrange(4)
            pieces.append(
                {
                    "src0": start,
                    "src1": start + rng.randrange(1, 4),
                    "sids": rng.choices(range(3), k=rng.randrange(4)),
                    "cold_open": rng.random() < 0.1,
                    "rush": rng.choice(["main", "main", "other"]),
                }
            )
        words, sids = [], {}
        expected = [[] for _ in pieces]
        for i in range(rng.randrange(10)):
            t = rng.randrange(6) + i / 100
            text = rng.choice(["yes", "猫", "نعم", "हाँ"])
            words.append({"w": text, "t0": t, "t1": t + 0.2})
            sid = sids[i] = rng.randrange(4)
            own = [k for k, p in enumerate(pieces) if not p["cold_open"] and p["rush"] == "main" and sid in p["sids"]]
            if not own:
                continue
            plays = [k for k in own if pieces[k]["src0"] <= t + 0.1 < pieces[k]["src1"]]
            before = [k for k in own if pieces[k]["src0"] <= t + 0.1]
            pick = plays[0] if plays else (max if before else min)(before or own, key=lambda k: pieces[k]["src0"])
            expected[pick].append((text, t, not plays))
        rows = wc.listed(pieces, sids.get, words, set(), [], [])
        assert [[(r["text"], r["src0"], "out" in r) for r in piece] for piece in rows] == expected


def test_words_the_recogniser_gave_one_time_are_listed_and_cut_as_one():
    words = [{"w": "Today", "t0": 1.0, "t1": 1.0}, {"w": "I", "t0": 1.0, "t1": 1.0}, {"w": "want", "t0": 1.0, "t1": 1.3}]
    pieces = [{"src0": 0.5, "src1": 2.0, "sids": [1]}]
    rows = wc.listed(pieces, lambda i: 1, words, set(), [], [], tight={1})[0]
    assert [(r["ref"], r["text"], r.get("tight")) for r in rows] == [
        ("word:main:1000-1000", "Today I", True),
        ("word:main:1000-1300", "want", None),
    ]
    assert wc.resolve(["word:main:1000-1000"], words)[0] == {"word:main:1000-1000": [0, 1]}
    rows = wc.listed(pieces, lambda i: 1, words, {0}, [], [])[0]
    assert "out" not in rows[0]  # a part of it plays, so it can be taken out
