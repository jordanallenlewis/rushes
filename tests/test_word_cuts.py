"""One word taken out of the edit, or put back (#1061)."""

import json

import numpy as np
import pytest

from rushes import moved_cuts
from rushes import word_cuts as wc
from rushes.artifacts import read_artifact, write_artifact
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


@pytest.mark.parametrize("share", [0.4, 1.0])
def test_a_repaired_cut_never_brings_back_a_word_taken_out_by_hand(tmp_path, share):
    """The last check moves a cut that clips a word (``rushes.moved_cuts``). What it asked for before the person took the
    next word out may not play that word, nor a part of it."""
    ctx, _, _ = cut_of(tmp_path, [{"line": 1}, {"line": 2}, {"line": 0}])
    words = read_artifact(ctx.w("words.json"), "words")
    um = next(w for w in words if w["w"] == "um")
    plain, said = again(ctx, [ref_of(ctx, um["i"])])
    cut = next(p["src1"] for p in plain["pieces"] if abs(p["src1"] - um["t0"]) < 0.5)
    move = {"kind": "cut_off", "t": 1.0, "words": "x", "side": "end", "move": [cut, um["t0"] + share * (um["t1"] - um["t0"])]}
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [move]}))
    after, said_then = again(ctx, [ref_of(ctx, um["i"])])
    assert not after["reject"] and said_then == said and "moved_cuts" not in after
    assert [(p["src0"], p["src1"]) for p in after["pieces"]] == [(p["src0"], p["src1"]) for p in plain["pieces"]]
    move["move"][1] = um["t0"]  # up to where that word begins: the word before it gets its end back
    if um["t0"] - cut >= 1 / 30:
        ctx.w("qa-heal.json").write_text(json.dumps({"speech": [move]}))
        assert len(again(ctx, [ref_of(ctx, um["i"])])[0]["moved_cuts"]) == 1


@pytest.mark.parametrize(("n", "side", "to"), [(0, "start", 0.95), (2, "end", 2.15)])
def test_a_repaired_cut_never_brings_back_the_first_or_last_word(tmp_path, n, side, to):
    ctx, _, _ = cut_of(tmp_path, [{"line": 0}])
    out = [ref_of(ctx, n)]
    plain, said = again(ctx, out)
    at = plain["pieces"][0]["src0"] if side == "start" else plain["pieces"][-1]["src1"]
    fix = {"kind": "cut_off", "t": 0.5, "words": "x", "side": side, "move": [at, to]}
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [fix]}))
    after, said_then = again(ctx, out)
    assert said_then == said and "moved_cuts" not in after
    assert [(p["src0"], p["src1"]) for p in after["pieces"]] == [(p["src0"], p["src1"]) for p in plain["pieces"]]


def test_a_repaired_cut_never_brings_back_a_very_short_word(tmp_path):
    ctx, _, _ = cut_of(tmp_path, [{"line": 1}, {"line": 2}, {"line": 0}])
    words = read_artifact(ctx.w("words.json"), "words")
    um = next(w for w in words if w["w"] == "um")
    um["t1"] = round(um["t0"] + 0.06, 3)  # two frames
    write_artifact(ctx.w("words.json"), "words", words)
    plain, _ = again(ctx, [ref_of(ctx, um["i"])])
    cut = next(p["src1"] for p in plain["pieces"] if abs(p["src1"] - um["t0"]) < 0.5)
    fix = {"kind": "cut_off", "t": 1.0, "words": "x", "side": "end", "move": [cut, um["t1"] + 0.02]}
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [fix]}))
    after, _ = again(ctx, [ref_of(ctx, um["i"])])
    assert "moved_cuts" not in after


def test_a_repaired_cut_stays_out_of_a_stretch_left_out_by_hand(tmp_path):
    ctx, before, _ = cut_of(tmp_path, [{"line": 0}, {"line": 1}, {"line": 2}])
    cut = before["pieces"][-1]["src1"]
    out = f"main:{round(cut * 1000)}-{round(cut * 1000) + 300}"  # a laugh right after the last word
    fix = {"kind": "cut_off", "t": 1.0, "words": "x", "side": "end", "move": [cut, cut + 0.3]}
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [fix]}))
    after, _ = again(ctx, [], cut_spans=[out])
    assert after["pieces"][-1]["src1"] == cut and "moved_cuts" not in after
    assert len(again(ctx, [])[0]["moved_cuts"]) == 1, "without that choice it moves"


def _said_twice(tmp_path):
    """An edit with a second voice the transcript does not know, and the repair the last check asked for."""
    ctx, before, _ = cut_of(tmp_path, [{"line": 0}])
    p = before["pieces"][-1]
    a, b = round(p["src1"] - 0.2, 4), p["src1"]  # after the last word
    fix = {"kind": "twice", "t": 1.0, "words": "x", "out": [a, b]}
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [fix]}))
    return ctx, before, (a, b)


@pytest.mark.parametrize(("start", "stop"), [(0.0, 0.0), (-0.1, 0.1), (0.08, 0.0)])
def test_a_repair_never_takes_out_what_a_person_put_back(tmp_path, start, stop):
    ctx, before, (a, b) = _said_twice(tmp_path)
    fixed, _ = again(ctx, [])
    assert fixed["pieces"][-1]["src1"] < before["pieces"][-1]["src1"] and len(fixed["moved_cuts"]) == 1
    back = f"main:{round((a + start) * 1000)}-{round((b + stop) * 1000)}"  # all of it, more than it, or a part
    after, _ = again(ctx, [], keep_spans=[back])
    assert "moved_cuts" not in after and after["pieces"][-1]["src1"] >= before["pieces"][-1]["src1"]
    beside = f"main:{round(a * 1000) - 60}-{round(a * 1000)}"  # what it put back only touches the repair
    assert len(again(ctx, [], keep_spans=[beside])[0]["moved_cuts"]) == 1


# "today." is written until 1.5 and sounds until 2.0; "Then" is written from 2.3 and sounds from 2.1
LONG = [("We", 0.3, 0.5), ("begin", 0.55, 0.9), ("today.", 1.0, 1.5), ("Then", 2.3, 2.5), ("we", 2.55, 2.7), ("go", 2.75, 2.95),
        ("home.", 3.0, 3.5), ("And", 4.4, 4.6), ("that", 4.65, 4.85), ("is", 4.9, 5.0), ("all.", 5.05, 5.5)]  # fmt: skip
LONG_SOUND = [(0.3, 0.5), (0.55, 0.9), (2.1, 2.25), (2.32, 2.5), (2.55, 2.7), (2.75, 2.95), (3.0, 3.5), (4.4, 5.5)]


def _old_repair(tmp_path, gone, voice, told, today=((1.0, 2.0),)):
    """The edit without sentence ``gone``, and the repair the last check asked for: it took out ``voice``, the sound of that
    sentence past its written time. ``told``: made by ``listen.repairs``, else as an older file has it."""
    from rushes import listen as L
    from rushes import speech_check as SC
    from rushes.trims import envelope_file

    from .test_edges import _cut_ctx

    ctx = _cut_ctx(tmp_path, LONG, [*LONG_SOUND, *today], 6.2)
    without, _ = again(ctx, [], cut=[gone])
    pieces = [p | {"src0": min(p["src0"], voice[0])} if p["src0"] < voice[1] < p["src1"] else p for p in without["pieces"]]
    words = read_artifact(ctx.w("words.json"), "words")
    planned = [p | {"src0": words[p["i"]]["t0"], "src1": words[p["i"]]["t1"]} for p in SC.planned_words(words, pieces, set())]
    env = envelope_file(ctx.w("voice.wav"))
    row = {"kind": "removed", "t": 0.1, "words": "day", "src": voice}
    (fix,) = L.repairs([row], L.Sound(env, env, pieces), planned, SC.removed_words(words, planned))
    assert fix["out"][0] < voice[0] + 0.1 and voice[1] - 0.1 < fix["out"][1]
    if not told:
        fix = {k: fix[k] for k in ("kind", "t", "words", "out")}
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [fix]}))
    return ctx, fix


def _spans(edl):
    return [(p["src0"], p["src1"]) for p in edl["pieces"]]


BACK = {"undo": {}, "keep": {"keep": [0]}, "both": {"cut": [0], "keep": [0]}}


@pytest.mark.parametrize("told", [True, False])
@pytest.mark.parametrize("back", BACK)
@pytest.mark.parametrize(("gone", "voice"), [(0, (1.55, 2.0)), (1, (2.1, 2.25))])
def test_an_old_repair_never_cuts_into_a_sentence_that_is_put_back(tmp_path, gone, voice, back, told):
    ctx, fix = _old_repair(tmp_path, gone, voice, told)
    edits = {k: [gone] for k in BACK[back]}
    after, said = again(ctx, [], **edits)
    ctx.w("qa-heal.json").unlink()
    plain, said_plain = again(ctx, [], **edits)
    assert _spans(after) == _spans(plain) and said == said_plain and "moved_cuts" not in after
    assert any(a <= fix["out"][0] and fix["out"][1] <= b for a, b in _spans(after)), "all of the voice plays"


def test_an_old_repair_never_cuts_into_a_word_that_is_put_back(tmp_path):
    """The cut took "uh," out and the check took out what was left of it: that stands until the word is kept."""
    ctx = make_ctx(tmp_path, **{"cut.fillers": "remove"})
    at = again(ctx, [])[0]["pieces"][1]["src0"]
    fix = {"kind": "removed", "t": 1.0, "words": "uh", "out": [at, round(at + 0.1, 3)], "between": [1.2, 2.3]}
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [fix]}))
    fixed, _ = again(ctx, [])
    assert len(fixed["moved_cuts"]) == 1 and fixed["pieces"][1]["src0"] > at + 0.05
    after, said = again(ctx, [], keep_trims=["trim:main:1850-1900"])
    assert "moved_cuts" not in after and "uh," in said and len(after["pieces"]) == 1


def test_an_old_repair_never_cuts_into_a_word_put_back_whose_voice_pauses(tmp_path):
    """A silence inside the voice does not end the word: the repair knows between which words it was made."""
    ctx, fix = _old_repair(tmp_path, 0, (1.67, 2.0), True, [(1.0, 1.55), (1.67, 2.0)])
    assert fix["between"] == [None, 2.3]
    after, _ = again(ctx, [])
    assert "moved_cuts" not in after and any(a <= 1.0 and 2.0 <= b for a, b in _spans(after))


@pytest.mark.parametrize("sign", ["%", "€", "&", "+"])
def test_an_old_repair_never_cuts_into_a_spoken_sign_that_is_put_back(sign):
    words = [{"w": w, "t0": a, "t1": b, "i": i} for i, (w, a, b) in enumerate([("fifty", 1.0, 1.4), (sign, 1.5, 1.7)])]
    fix = {"kind": "removed", "t": 1.0, "words": "percent", "out": [1.72, 2.19], "between": [1.4, None]}
    assert moved_cuts.standing([fix], words, {0}, None, -60.0) == [fix]
    assert moved_cuts.standing([fix], words, {0, 1}, None, -60.0) == []


def test_a_repair_beside_a_sentence_that_played_all_along_stays(tmp_path):
    ctx, fix = _old_repair(tmp_path, 0, (1.55, 2.0), True)
    fix |= {"kind": "twice", "between": [1.5, 2.3]}  # heard while both sentences played: words the transcript has once
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [fix]}))
    after, _ = again(ctx, [])
    assert len(after["moved_cuts"]) == 1 and not any(a <= 1.6 and 1.95 <= b for a, b in _spans(after))
    after, _ = again(ctx, [], cut=[2])  # a change elsewhere
    assert len(after["moved_cuts"]) == 1


@pytest.mark.parametrize("silent", [{"w": "–"}, {"w": "..."}, {"w": "so", "unheard": True}])
def test_an_entry_without_a_sound_never_stops_a_repair(tmp_path, silent):
    """A dash, or a word nobody hears, plays no sound: it neither came back nor has a voice of its own."""
    from rushes import listen as L
    from rushes import speech_check as SC
    from rushes.trims import envelope_file

    from .test_edges import _cut_ctx

    spec = [("We", 0.3, 0.5), ("begin", 0.6, 0.9), ("today", 1.0, 1.45), ("so", 1.46, 1.53), ("here.", 2.35, 2.8)]
    ctx = _cut_ctx(tmp_path, spec, [(0.3, 0.5), (0.6, 0.9), (1.0, 1.45), (1.6, 2.28), (2.35, 2.8)], 3.6)  # said twice
    words = read_artifact(ctx.w("words.json"), "words")
    words[3] |= silent
    write_artifact(ctx.w("words.json"), "words", words)
    before, _ = again(ctx, [])
    planned = SC.planned_words(words, before["pieces"], set())
    planned = [p | {"src0": words[p["i"]]["t0"], "src1": words[p["i"]]["t1"]} for p in planned]
    env = envelope_file(ctx.w("voice.wav"))
    row = {"kind": "twice", "t": 1.6, "words": "begin today", "src": (1.6, 2.28)}
    (fix,) = L.repairs([row], L.Sound(env, env, before["pieces"]), planned, SC.removed_words(words, planned))
    assert fix["between"] == [1.45, 2.35] and fix["out"][0] <= 1.6 and fix["out"][1] >= 2.28
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [fix]}))
    after, _ = again(ctx, [])
    assert len(after["moved_cuts"]) == 1 and not any(a < 2.2 and 1.7 < b for a, b in _spans(after))


def test_repairs_made_before_listening_was_switched_off_no_longer_count(tmp_path):
    ctx, before, _ = _said_twice(tmp_path)
    for listen, retranscribe, made in ((True, False, 1), (False, True, 1), (False, False, 0)):
        ctx.profile.values |= {"qa.listen": listen, "qa.retranscribe": retranscribe}
        edl, _ = again(ctx, [])
        assert len(edl.get("moved_cuts") or []) == made
    assert edl["pieces"] == before["pieces"]


def test_a_repaired_cut_stays_out_of_a_sentence_cut_by_hand(tmp_path):
    """The repair was made while the next sentence played; then the person cut that sentence."""
    ctx = make_ctx(tmp_path)
    words = read_artifact(ctx.w("words.json"), "words")
    rows = [(0, 0, 4), (1, 5, 6), (2, 7, 8)]
    sents = [
        {
            "id": n,
            "t0": words[a]["t0"],
            "t1": words[b]["t1"],
            "w0": a,
            "w1": b,
            "text": " ".join(w["w"] for w in words[a : b + 1]),
        }
        for n, a, b in rows
    ]
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    plain, said = again(ctx, [], cut=[1])
    p = next(p for p in plain["pieces"] if p["src1"] < words[5]["t0"] + 0.1)
    fix = {"kind": "cut_off", "t": 1.0, "words": "we", "side": "end", "move": [p["src1"], words[5]["t1"]]}
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [fix]}))
    after, said_then = again(ctx, [], cut=[1])
    assert "moved_cuts" not in after and said_then == said and "keep" not in said.split()


def test_a_repair_tells_the_time_it_has_in_the_edit_now(tmp_path):
    ctx, before, _ = cut_of(tmp_path, [{"line": 1}, {"line": 0}])
    p = before["pieces"][-1]
    fix = {"kind": "cut_off", "t": 99.0, "words": "x", "side": "end", "move": [p["src1"], p["src1"] + 0.1]}
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [fix]}))
    after, _ = again(ctx, [])
    assert after["moved_cuts"][0]["t"] == pytest.approx(after["pieces"][-1]["out1"], abs=0.05)
    assert after["moved_cuts"][0]["move"] == fix["move"]


def test_the_cut_is_made_again_when_listening_is_switched():
    from rushes.pipeline import load_stages

    assert {"qa.listen", "qa.retranscribe"} <= set(load_stages()["cut"].reads)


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


@pytest.mark.parametrize("entry", ["%", "％", "٪", "€", "&", "+", "50", "word", "°", "℃", "№", "–", "...", "♪", ">>", "|", "'"])
def test_the_listening_check_and_the_repair_agree_on_what_has_a_sound(entry):
    """One rule: a sign that played all along bounds the repair beside it, and never counts as a word that came back."""
    from rushes import speech_check as SC

    words = [{"w": w, "t0": a, "t1": b, "i": i} for i, (w, a, b) in enumerate([("fifty", 1.0, 1.4), (entry, 1.5, 1.7)])]
    pieces = [{"rush": "main", "src0": 0.5, "src1": 2.5, "out0": 0.0, "out1": 2.0}]
    planned = SC.planned_words(words, pieces, set())
    assert (len(planned) == 2) == moved_cuts.spoken(entry) == (entry not in ("–", "...", "♪", ">>", "|", "'"))
    end = max(words[p["i"]]["t1"] for p in planned)
    fix = {"kind": "twice", "t": 1.2, "words": "x", "out": [1.72, 2.19], "between": [end, None]}  # as listen.repairs has it
    assert moved_cuts.standing([fix], words, {0, 1}, None, -60.0) == [fix]
