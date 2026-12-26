"""The finished video heard again by two witnesses (``rushes.listen``, #561): the sound finds the places, the recogniser
has to agree. The sounds here are levels per 10 ms: a word is loud, a pause is quiet."""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pytest

from rushes import listen as L
from rushes import moved_cuts
from rushes import speech_check as SC
from rushes.align import spell_number
from rushes.stages import qa

LOUD, QUIET = -20.0, -62.0
# one take: "we keep the whole sentence" - pause - "um" - pause - "and then we go home"
TAKE = [
    ("we", 1.0, 1.2), ("keep", 1.3, 1.6), ("the", 1.7, 1.8), ("whole", 1.9, 2.2), ("sentence", 2.3, 2.9),
    ("um", 3.6, 3.9),
    ("after", 5.0, 5.2), ("then", 5.3, 5.6), ("we", 5.7, 5.8), ("go", 5.9, 6.2), ("home", 6.3, 6.8),
]  # fmt: skip


def level(spans, length=8.0):
    env = np.full(round(length * 100), QUIET)
    for a, b in spans:
        env[round(a * 100) : round(b * 100)] = LOUD
    return env


def words(rows=TAKE):
    return [{"w": w, "t0": a, "t1": b, "i": i, "aligned": True} for i, (w, a, b) in enumerate(rows)]


def pieces(*spans):
    out, t = [], 0.0
    for a, b in spans:
        out.append({"src0": a, "src1": b, "out0": round(t, 4), "out1": round(t + b - a, 4), "sids": [0]})
        t += b - a
    return out


def cut_of(src, ps):
    return np.concatenate([src[round(p["src0"] * 100) : round(p["src1"] * 100)] for p in ps])


class Case:
    def __init__(self, ps, rows=TAKE, src=None, heard=None, left_out=()):
        self.src = level([(a, b) for _, a, b in TAKE]) if src is None else src
        self.ps, W = ps, words(rows)
        by = {w["i"]: w for w in W}
        kept = [p for p in SC.planned_words(W, ps, set(left_out))]
        self.planned = [p | {"src0": by[p["i"]]["t0"], "src1": by[p["i"]]["t1"], "aligned": True} for p in kept]
        self.removed = SC.removed_words(W, self.planned)
        self.sound = L.Sound(self.src, cut_of(self.src, ps) if heard is None else heard, ps)
        self.end = len(self.sound.heard) / 100

    def screen(self, cues=(), quiet=()):
        return L.screen(self.sound, self.planned, list(cues), self.removed, quiet)

    def said(self, drop=(), put=None):
        """The words as planned, without ``drop`` and with ``put`` (position -> words)."""
        out = []
        for k, p in enumerate(self.planned):
            out += [[p["t0"], p["t0"] + 0.1, w] for w in (put or {}).get(k, "").split()]
            if p["w"] not in drop:
                out.append([p["t0"], p["t1"], p["w"]])
        return out

    def take(self):
        return [((0.0, 8.0), [[w["t0"], w["t1"], w["w"]] for w in words()])]

    def judge(self, found, heard, take=None, alone=()):
        rows = L.judge(found, self.sound, self.planned, self.removed, [((0.0, self.end), heard)], take or self.take(), alone)
        return rows


CLEAN = pieces((0.8, 3.1), (4.8, 7.0))


def test_a_clean_edit_has_no_place_to_listen_to():
    c = Case(CLEAN)
    assert c.screen() == [] and L.slipped(c.sound, 0.1) == []


def clipped():
    # the transcript ends "sentence" at 2.5 although it sounds until 2.9, so the cut goes through it
    rows = [(w, a, 2.5 if w == "sentence" else b) for w, a, b in TAKE]
    return Case(pieces((0.8, 2.5), (4.8, 7.0)), rows)


def test_a_word_cut_off_is_found_and_the_cut_moved_to_its_end():
    c = clipped()
    found = c.screen()
    assert [(f["kind"], f["side"]) for f in found] == [("cut", "end")]
    (row,) = c.judge(found, c.said(drop=("sentence",)))
    assert row["kind"] == "cut_off" and L.line(row) == 'At 0:01 the end of "sentence" is cut off.'
    (fix,) = L.repairs([row], c.sound, c.planned, c.removed)
    assert fix["side"] == "end" and fix["move"] == [2.5, pytest.approx(2.94, abs=0.03)]
    moved, made = moved_cuts.apply(c.ps, [fix], 30.0, [], lambda ps: True)
    assert made == [fix] and moved[0]["src1"] >= 2.9 and moved[1:] == c.ps[1:]


def test_the_start_of_a_word_is_repaired_too():
    rows = [(w, 5.1 if (w, a) == ("after", 5.0) else a, b) for w, a, b in TAKE]
    c = Case(pieces((0.8, 3.1), (5.1, 7.0)), rows)
    (row,) = c.judge(c.screen(), c.said(drop=("after",)))
    (fix,) = L.repairs([row], c.sound, c.planned, c.removed)
    assert row["side"] == "start" and fix["move"][1] == pytest.approx(4.96, abs=0.03)


@pytest.mark.parametrize("sign", ["$", "€", "&", "%", "℃"])
def test_a_sign_beside_a_cut_never_hides_the_word_that_is_cut_off(sign):
    """A sign has a sound but no letters: the word next to it is the one to ask for."""
    rows = [r for w, a, b in TAKE for r in ([(sign, 5.1, 5.12), ("fifty", 5.12, 5.3)] if w == "after" else [(w, a, b)])]
    c = Case(pieces((0.8, 3.1), (5.1, 7.0)), rows)
    take = [((0.0, 8.0), [[a, b, w] for w, a, b in rows if w != sign])]
    (row,) = c.judge(c.screen(), c.said(drop=("fifty", sign)), take)
    assert row["kind"] == "cut_off" and row["words"] == "fifty"
    assert L.repairs([row], c.sound, c.planned, c.removed)[0]["move"][1] == pytest.approx(4.96, abs=0.03)
    rows = [r for w, a, b in TAKE for r in ([(w, a, 2.46), (sign, 2.46, 2.5)] if w == "sentence" else [(w, a, b)])]
    c = Case(pieces((0.8, 2.5), (4.8, 7.0)), rows)
    take = [((0.0, 8.0), [[a, b, w] for w, a, b in rows if w != sign])]
    (row,) = c.judge(c.screen(), c.said(drop=("sentence", sign)), take)
    assert row["kind"] == "cut_off" and row["words"] == "sentence"


def test_one_silence_over_a_sign_is_one_finding():
    rows = [("$" if w == "then" else w, a, b) for w, a, b in TAKE]
    heard = cut_of(level([(a, b) for _, a, b in TAKE]), CLEAN).copy()
    heard[250:372] = -120
    c = Case(CLEAN, rows, heard=heard)
    take = [((0.0, 8.0), [[a, b, w] for w, a, b in rows if w != "$"])]
    (row,) = c.judge(c.screen(), c.said(drop=("after", "$", "we", "go")), take)
    assert row["kind"] == "lost" and row["words"] == "after we go"


def test_a_cut_through_the_voice_that_is_still_understood_is_no_finding():
    c = clipped()
    assert c.screen() and c.judge(c.screen(), c.said()) == []


def test_a_word_the_recogniser_skips_is_no_finding():
    c = Case(CLEAN)
    assert c.judge(c.screen(), c.said(drop=("sentence", "after"))) == []


def test_a_word_not_understood_in_the_recording_either_is_no_finding():
    c = clipped()
    other = [((0.0, 8.0), [[w["t0"], w["t1"], "sentient" if w["w"] == "sentence" else w["w"]] for w in words()])]
    assert c.judge(c.screen(), c.said(drop=("sentence",)), take=other) == []


def test_the_rest_of_a_trimmed_filler_is_not_the_next_word():
    # the aligner gives "um" 60 ms, its sound runs up to "then": only its measured gap says whose voice that is
    rows = [*TAKE[:5], ("um", 4.6, 4.66), ("then", 5.1, 5.6), *TAKE[8:]]
    src = level([(a, b) for w, a, b in TAKE if w not in ("um", "after")] + [(4.5, 5.6)])
    c = Case(pieces((0.8, 3.1), (5.1, 7.0)), rows, src=src)
    assert [f["open"] for f in c.screen()] == [True]
    c.removed[0] |= {"gap_t0": 4.4, "gap_t1": 5.1}
    assert c.screen() == []


@pytest.mark.parametrize("word", "a I be go it we us no on is you raw the and pay can now ten six red".split())
@pytest.mark.parametrize("side", ["start", "end"])
def test_a_cut_inside_a_short_word_needs_both_witnesses(word, side):
    rows = [(word, 1.0, 1.2)]
    ps = pieces((0.2, 1.12), (2, 3)) if side == "end" else pieces((0.1, 0.5), (1.08, 2))
    c = Case(ps, rows, src=level([(1, 1.2)]))
    found = c.screen()
    assert c.judge(found, c.said()) == []
    assert c.judge(found, [], take=[((0, 3), [])]) == []
    (row,) = c.judge(found, [], take=[((0, 3), [[1, 1.2, word]])])
    assert (row["kind"], row["side"], row["words"]) == ("cut_off", side, word)


def test_a_short_word_proves_nothing_at_a_cut():
    rows = [(w if w != "sentence" else "end", a, 2.5 if w == "sentence" else b) for w, a, b in TAKE]
    assert Case(pieces((0.8, 2.5), (4.8, 7.0)), rows).screen() == []  # "and", "the": a recogniser drops them at random


def test_a_word_guessed_from_its_sentence_is_read_alone():
    c = clipped()
    found = c.screen()
    take, alone, whole = L.doubts(found, c.sound, c.planned, [((0.0, c.end), c.said())])
    assert take == [] and len(alone) == len(whole) == 1
    assert alone[0][1] == pytest.approx(1.7) and whole[0] == (pytest.approx(2.27), pytest.approx(2.94, abs=0.02))

    def rows(left, full):
        video = [((0.0, c.end), c.said())]
        read = [[(span, [[*span, text]])] for span, text in ((alone[0], left), (whole[0], full))]
        return L.judge(found, c.sound, c.planned, c.removed, video, (), *read)

    assert [r["kind"] for r in rows("sent", "sentence")] == ["cut_off"]
    assert rows("sentence", "sentence") == [] and rows("sent", "sent") == []


def test_a_repair_stops_at_the_word_that_was_taken_out():
    # "um" runs straight into "after": the repair may not bring it back
    rows = [*TAKE[:5], ("um", 4.6, 5.0), ("after", 5.08, 5.2), *TAKE[7:]]
    src = level([(a, b) for _, a, b in TAKE if _ != "um"] + [(4.6, 5.0)])
    src[500:503] = -32.0
    c = Case(pieces((0.8, 3.1), (5.1, 7.0)), rows, src=src)
    row = {"kind": "cut_off", "t": 2.3, "words": "after", "side": "start", "src": 5.1}
    (fix,) = L.repairs([row], c.sound, c.planned, c.removed)
    assert 5.0 <= fix["move"][1] < 5.1


def test_a_cut_a_moment_inside_a_word_moves_by_one_frame():
    # "um" runs into "after" at 5.0 and the cut lies 27 ms into the word
    rows = [*TAKE[:5], ("um", 4.6, 4.98), *TAKE[6:]]
    c = Case(pieces((0.8, 3.1), (5.0333, 7.0)), rows, src=level([(a, b) for w, a, b in TAKE if w != "um"] + [(4.6, 5.0)]))
    (found,) = c.screen()
    row = {"kind": "cut_off", "t": 2.3, "words": "after", "side": "start", "src": found["src"]}
    (fix,) = L.repairs([row], c.sound, c.planned, c.removed)
    after, made = moved_cuts.apply(c.ps, [fix], 30.0, [], lambda _: True)
    assert made and 4.95 <= after[1]["src0"] <= 5.0


def test_a_removed_word_that_still_sounds_is_found_and_taken_out():
    c = Case(pieces((0.8, 4.2), (4.8, 7.0)), left_out={5})
    found = c.screen()
    assert {f["kind"] for f in found} == {"extra"}
    (row,) = c.judge(found, c.said(put={5: "um"}))
    assert row["kind"] == "removed" and "still be heard" in L.line(row)
    (fix,) = L.repairs([row], c.sound, c.planned, c.removed)
    assert fix["out"][0] <= 3.6 and fix["out"][1] >= 3.9
    after, made = moved_cuts.apply(c.ps, [fix], 30.0, [], lambda ps: True)
    assert made and not any(p["src0"] < 3.75 < p["src1"] for p in after)


def twice():
    # the speaker says "we go home" twice, the transcript has it once
    src = level([(a, b) for _, a, b in TAKE] + [(7.0, 7.1), (7.2, 7.5), (7.6, 8.1)], 9.0)
    return Case(pieces((0.8, 3.1), (4.8, 8.3)), src=src)


def test_a_sentence_said_twice_is_found():
    c = twice()
    found = c.screen()
    assert found and all(f["kind"] == "extra" for f in found)
    said = c.said() + [[4.5, 4.6, "we"], [4.7, 5.0, "go"], [5.1, 5.6, "home"]]
    (row,) = c.judge(found, said)
    assert row["kind"] == "twice" and L.line(row) == 'At 0:04 "we go home" is said twice.'
    (fix,) = L.repairs([row], c.sound, c.planned, c.removed)
    assert fix["out"][0] >= 6.8 and fix["out"][1] >= 8.1


def test_a_recogniser_that_swallows_the_repeat_is_asked_about_that_voice_alone():
    c = twice()
    found = c.screen()
    take, alone, _ = L.doubts(found, c.sound, c.planned, [((0.0, c.end), c.said())])
    assert take == [] and len(alone) == 1
    heard = [(alone[0], [[alone[0][0] + 0.1, alone[0][1], "we go home"]])]
    (row,) = c.judge(found, c.said(), alone=heard)
    assert row["kind"] == "twice"
    # a word made up for a noise is not what was said: too few letters for so long a voice
    assert c.judge(found, c.said(), alone=[(alone[0], [[alone[0][0], alone[0][1], "you"]])]) == []


def test_words_made_up_in_a_pause_are_no_finding():
    c = Case(CLEAN)
    assert c.judge(c.screen(), c.said(put={5: "thank you for watching"})) == []


def test_a_breath_heard_as_one_word_is_no_finding():
    src = level([(a, b) for _, a, b in TAKE] + [(7.3, 7.6)])
    c = Case(pieces((0.8, 3.1), (4.8, 7.8)), src=src)
    found = c.screen()
    assert [f["kind"] for f in found] == ["extra"]
    assert c.judge(found, c.said() + [[4.8, 5.1, "in"]]) == []
    (row,) = c.judge(found, c.said() + [[4.8, 4.9, "not"], [4.9, 5.1, "yet"]])  # two words are said, not breathed
    assert row["kind"] == "unwritten"


def test_a_word_whose_sound_is_gone_is_found_although_the_recogniser_guesses_it():
    heard = cut_of(level([(a, b) for _, a, b in TAKE]), CLEAN)
    heard[110:140] = -120.0  # "whole"
    c = Case(CLEAN, heard=heard)
    found = c.screen()
    assert [f["kind"] for f in found] == ["lost"]
    take, alone, _ = L.doubts(found, c.sound, c.planned, [((0.0, c.end), c.said())])
    assert take and len(alone) == 1
    (row,) = c.judge(found, c.said(), alone=[(alone[0], [])])
    assert L.line(row) == 'At 0:01 "whole" cannot be heard.'
    assert c.judge(found, c.said(), alone=[(alone[0], [[1.1, 1.4, "whole"]])]) == []


@pytest.mark.parametrize("off", [100.0, 45.0])
@pytest.mark.parametrize(("a", "b"), [(230, 450), (0, 230), (0, 375)])
def test_a_whole_part_without_its_voice_is_one_finding(a, b, off):
    """An evenly silent part looks normal beside itself: it is held against the rest of the video."""
    heard = cut_of(level([(a, b) for _, a, b in TAKE]), CLEAN) + 6.0  # the master is louder than the recording
    heard[a:b] -= off
    c = Case(CLEAN, heard=heard)
    found = c.screen()
    assert found and {f["kind"] for f in found} == {"lost"} and L.slipped(c.sound, 0.1) == []
    mute = [w["w"] for w in c.planned if a <= w["t0"] * 100 and w["t1"] * 100 <= b]
    _, alone, _ = L.doubts(found, c.sound, c.planned, [((0.0, c.end), c.said())])
    rows = c.judge(found, c.said(drop=mute), alone=[(span, []) for span in alone])
    assert " ".join(r["words"] for r in rows) == " ".join(mute)
    assert len(rows) == 1  # one line, not one for each word


def test_a_removed_word_that_the_video_does_not_play_is_no_finding():
    ps = pieces((0.8, 4.2), (4.8, 7.0))
    heard = cut_of(level([(a, b) for _, a, b in TAKE]), ps)
    assert {f["kind"] for f in Case(ps, left_out={5}, heard=heard).screen()} == {"extra"}
    heard[275:315] = -120.0  # "um" is in the recording, and silent in the video
    assert Case(ps, left_out={5}, heard=heard).screen() == []


def test_a_silent_part_under_music_is_one_finding():
    rng = np.random.default_rng(2)
    heard = cut_of(level([(a, b) for _, a, b in TAKE]), CLEAN)
    heard[230:] = -120.0
    music = np.repeat(rng.uniform(-60.0, -36.0, 90), 5)  # now and then nearly as loud as a quiet voice
    c = Case(CLEAN, heard=np.maximum(heard, music))
    found = c.screen()
    _, alone, _ = L.doubts(found, c.sound, c.planned, [((0.0, c.end), c.said())])
    (row,) = c.judge(found, c.said(drop=("after", "then", "we", "go", "home")), alone=[(s, []) for s in alone])
    assert row["words"] == "after then we go home"
    assert L.line(row | {"words": "a b c d e f g h i"}).endswith('"a b c d e f g h ..." cannot be heard.')


def test_sound_that_stops_before_the_video_ends_is_found():
    c = Case(CLEAN, heard=cut_of(level([(a, b) for _, a, b in TAKE]), CLEAN)[:300])
    (f,) = c.screen()
    assert f["kind"] == "lost" and [c.planned[k]["w"] for k in f["ks"]] == ["then", "we", "go", "home"]
    assert L.windows([f], c.sound)[-1][1] == pytest.approx(4.5)


def test_a_part_at_another_level_is_no_finding():
    heard = cut_of(level([(a, b) for _, a, b in TAKE]), CLEAN)
    heard[230:] -= 12.0  # a second speaker, or the levelling
    assert Case(CLEAN, heard=heard).screen() == []


def test_a_silent_part_beside_speech_is_not_called_late():
    # half a second of speech right beside a short silent part would fit it, shifted
    rng = np.random.default_rng(5)
    src = np.repeat(rng.choice([LOUD, -26.0, -35.0, QUIET], 160), 5)
    src[400:500] = src[300:400]  # the same words again
    ps = pieces((0.0, 4.0), (4.0, 5.0), (6.0, 8.0))
    heard = cut_of(src, ps)
    heard[400:500] = -120.0
    sound = L.Sound(src, heard, ps)
    assert L.slipped(sound, 0.1) == []


@pytest.mark.parametrize("short", [0, 1, 3])
@pytest.mark.parametrize("frames", range(60, 90))
def test_the_last_word_cut_off_is_reported_for_every_length(frames, short):
    """The end of the video lies between two steps of 10 ms, and its sound may be a moment shorter than its picture."""
    end = 0.8 + frames / 30  # 2.8 .. 3.77: always inside the last word
    rows = [*TAKE[:4], ("sentence", 2.3, end - 0.02)]
    src = level([(a, b) for _, a, b in TAKE[:4]] + [(2.3, 4.5)])
    ps = pieces((0.8, end))
    c = Case(ps, rows, src=src, heard=cut_of(src, ps)[: round((end - 0.8) * 100) - short])
    found = [f for f in c.screen() if f["kind"] == "cut"]
    assert [f["side"] for f in found] == ["end"]
    (span,) = L.windows(found, c.sound)
    said = [w for w in c.said() if w[2] != "sentence"]
    take = [((0.0, 8.0), [[1.9, 2.2, "whole"], [2.3, 4.4, "sentence"]])]
    rows = L.judge(found, c.sound, c.planned, [], [(span, said)], take)
    assert [r["words"] for r in rows if r["kind"] == "cut_off"] == ["sentence"]


def test_a_caption_with_other_words_is_found_and_a_spelling_is_not():
    c = Case(CLEAN)
    cue = lambda text: [{"t0": 0.2, "t1": 2.1, "text": text}]  # noqa: E731
    wrong = c.screen(cue("we keep the\nyellow banana"))
    (row,) = c.judge(wrong, c.said())
    assert row["kind"] == "caption" and L.line(row).endswith('says "yellow banana", the voice says "whole sentence".')
    assert c.judge(wrong, c.said(put={3: "yellow banana"}, drop=("whole", "sentence"))) == []  # the voice does say it
    for fine in ("We keep the whole sentence.", "keep the sentence", "We keep the hole sentence"):
        assert c.screen(cue(fine)) == [], fine


@pytest.mark.parametrize(("amount", "shown"), [(n, n + 7) for n in range(20, 40)] + [(50, 15), (60, 16), (90, 19)])
def test_changed_amount_needs_the_voice_to_confirm_it(amount, shown):
    price, other = spell_number(str(amount)), spell_number(str(shown))
    c = Case(pieces((0.8, 1.88)), [("pay", 1, 1.2), (price, 1.3, 1.6), ("dollars", 1.7, 1.8)])
    cue = {"t0": 0.2, "t1": 1.0, "text": f"pay {other} dollars"}
    found = c.screen([cue])
    (row,) = c.judge(found, c.said())
    assert row["kind"] == "caption"
    assert not c.judge(found, c.said(drop=[price], put={1: other}))
    assert not c.screen([cue | {"text": f"pay {amount} dollars"}])


def _voice(seconds, seed=3):
    return np.repeat(np.random.default_rng(seed).choice([LOUD, -26.0, -35.0, QUIET], round(seconds * 20)), 5)


@pytest.mark.parametrize("step", [2, 3])
def test_sound_that_drifts_from_cut_to_cut_is_found(step):
    src = _voice(60)
    ps = pieces(*[(4.0 * k, 4.0 * k + 3.0) for k in range(15)])
    right = cut_of(src, ps)
    late = np.concatenate([np.concatenate([np.full(step if k else 0, QUIET), right[300 * k : 300 * k + 300]]) for k in range(15)])
    rows = L.slipped(L.Sound(src, late[: len(right)], ps), 0.1)
    assert rows and rows[0]["t"] == pytest.approx({2: 18.0, 3: 12.0}[step]) and len(rows) < 8


@pytest.mark.parametrize("end", [0.6, 1.0])
def test_sound_that_drifts_in_one_long_piece_is_found(end):
    src = _voice(50)
    late = src[np.minimum((np.arange(5000) * (50 - end) / 50).astype(int), 4999)]  # ``end`` seconds late at the end
    rows = L.slipped(L.Sound(src, late, pieces((0.0, 50.0))), 0.1)
    assert rows and 3.0 <= rows[0]["t"] <= 25.0
    assert L.slipped(L.Sound(src, src, pieces((0.0, 50.0))), 0.1) == []


@pytest.mark.parametrize("off", [80, 100, 200, 300])
def test_sound_far_out_of_place_is_late_and_not_gone(off):
    src = _voice(40)
    ps = pieces((0.0, 4.0), (5.0, 12.0), (13.0, 13.8), (15.0, 22.0), (24.0, 30.0))
    right = cut_of(src, ps)
    late = np.concatenate([right[:400], np.full(off, QUIET), right[400:]])[: len(right)]
    sound = L.Sound(src, late, ps)
    (row,) = L.slipped(sound, 0.1)
    assert row["t"] == 4.0 and row["ms"] == off * 10
    planned = [{"w": "word", "t0": t, "t1": t + 0.5, "src0": t, "src1": t + 0.5, "i": t, "aligned": True} for t in range(24)]
    # only what was pushed out at the end of the video is gone
    assert all(f["t0"] >= len(right) / 100 - off / 100 - 0.1 for f in L.screen(sound, planned, [], []) if f["kind"] == "lost")


def test_a_slip_inside_a_piece_is_named_where_it_starts():
    src = _voice(24)
    late = np.concatenate([src[:1000], np.full(100, QUIET), src[1000:]])[:2400]
    sound = L.Sound(src, late, pieces((0.0, 24.0)))
    (row,) = L.slipped(sound, 0.1)
    assert 8.0 <= row["t"] <= 10.0 and row["ms"] == 1000
    planned = [{"w": "word", "t0": t, "t1": t + 0.5, "src0": t, "src1": t + 0.5, "i": t, "aligned": True} for t in range(22)]
    assert not [f for f in L.screen(sound, planned, [], []) if f["kind"] == "lost"]


def test_a_part_with_almost_no_voice_does_not_say_where_it_belongs():
    src = _voice(20)
    src[590:830] = np.repeat(np.random.default_rng(4).choice([-42.0, -50.0, -58.0], 48), 5)  # breath and noise
    src[690:697] = LOUD
    ps = pieces((0.0, 6.0), (6.0, 8.0), (8.3, 20.0))
    heard = cut_of(src, ps)
    heard[600:800] = src[585:785]  # the sound chain changes the noise, and it happens to fit 150 ms later
    heard[690:697] = LOUD - 6  # the little voice there is stands where it belongs
    assert L.slipped(L.Sound(src, heard, ps), 0.1) == []


def test_an_effect_on_a_short_part_is_not_taken_for_a_slip(tmp_path):
    import shutil
    import subprocess

    from rushes.trims import envelope_file

    from .conftest import SAMPLE

    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    wav = tmp_path / "voice.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-i", SAMPLE / "take.mp4", "-ac", "1", "-ar", "48000", wav], check=True)
    src, rng, unsaid, told = envelope_file(wav), np.random.default_rng(1), 0, 0
    for _ in range(300):
        at = rng.uniform(0.3, 45.0)
        ps = pieces((5.0, 8.0), (at, at + rng.uniform(1.0, 2.2)), (10.0, 13.0))
        heard = cut_of(src, ps)
        a = int((ps[1]["out0"] + rng.uniform(-0.2, 0.8)) * 100)
        b = a + int(rng.uniform(20, 80))
        bell = np.hanning(b - a + 2)[1:-1]
        heard[a:b] = 10 * np.log10(10 ** (heard[a:b] / 10) + 10 ** (-3.4) * bell**2)  # a whoosh under the voice
        unsaid += bool(L.slipped(L.Sound(src, heard, ps), 0.1))
        told += bool(L.slipped(L.Sound(src, heard, ps, [(a / 100, b / 100)]), 0.1))
    assert unsaid > 0 and told == 0


def test_a_repair_stops_at_the_next_word_that_plays():
    # "so" of the next sentence follows without a pause: once a person cuts that sentence, the repair may not play it
    rows = [*TAKE[:4], ("sentence", 2.3, 2.5), ("so", 2.92, 3.05), *TAKE[6:]]
    src = level([(a, b) for w, a, b in TAKE if w != "um"] + [(2.3, 3.05)])
    c = Case(pieces((0.8, 2.5), (2.9, 7.0)), rows, src=src)
    row = {"kind": "cut_off", "t": 1.7, "words": "sentence", "side": "end", "src": 2.5}
    (fix,) = L.repairs([row], c.sound, c.planned, c.removed)
    assert fix["move"][1] <= 2.92


def test_captions_without_spaces_are_compared_too():
    # a caption line has no spaces, the transcript has them between its words
    rows = [("今天", 1.0, 1.4), ("我们", 1.5, 1.9), ("学习", 2.0, 2.4), ("做饭。", 2.5, 2.9)]
    c = Case(pieces((0.8, 3.1)), rows, src=level([(a, b) for _, a, b in rows]))
    cue = lambda text: [{"t0": 0.1, "t1": 2.2, "text": text}]  # noqa: E731
    assert c.screen(cue("今天我们学习做饭")) == []
    (row,) = c.judge(c.screen(cue("今天我们学习游泳")), c.said())
    assert L.line(row).endswith('the caption says "游泳", the voice says "做饭".')


def test_sound_that_slips_is_named_once_from_where_it_starts():
    rng = np.random.default_rng(3)
    src = np.repeat(rng.choice([LOUD, -26.0, -35.0, QUIET], 240), 5)
    ps = pieces((0.0, 3.0), (4.0, 7.0), (8.0, 11.0))
    right = cut_of(src, ps)
    late = np.concatenate([right[:300], np.full(15, QUIET), right[300:]])[: len(right)]
    assert L.slipped(L.Sound(src, right, ps), 0.1) == []
    (row,) = L.slipped(L.Sound(src, late, ps), 0.1)
    assert row["t"] == 3.0 and row["ms"] == 150 and L.line(row, 60.0) == "At 1:03 the sound is 150 ms late."
    assert L.slipped(L.Sound(src, late, ps), 0.2) == []


def test_a_repair_in_the_body_is_not_timed_in_the_cold_open():
    ps = pieces((4.8, 7.0), (0.8, 3.1), (4.8, 6.0))
    made = [{"side": "end", "move": [5.9, 6.0]}, {"side": "start", "move": [4.9, 4.8]}, {"side": "end", "move": [3.0, 3.1]}]
    assert [m["t"] for m in moved_cuts.timed(made, ps)] == [pytest.approx(5.7), 0.0, pytest.approx(4.5)]


def test_a_repair_that_reaches_back_over_a_cut_trims_the_piece_it_was_heard_in():
    # "um" sounds from 4.5 on and the cut begins its piece in it, at 4.6; the piece before it ends at 4.55
    rows = [*TAKE[:5], ("um", 4.6, 4.8), *TAKE[6:]]
    src = level([(a, b) for w, a, b in TAKE if w != "um"] + [(4.45, 4.8)])
    c = Case(pieces((0.8, 4.55), (4.6, 7.0)), rows, src=src, left_out=(5,))
    row = {"kind": "removed", "t": c.ps[1]["out0"], "words": "um", "src": (4.6, 4.8)}
    (fix,) = L.repairs([row], c.sound, c.planned, c.removed)
    after, made = moved_cuts.apply(c.ps, [fix], 30.0, [], lambda _: True)
    assert made == [fix] and after[0] == c.ps[0]
    assert after[1]["src0"] >= 4.8 and after[1]["src1"] == 7.0
    # and forward, over the cut after it
    c = Case(pieces((0.8, 4.6), (4.65, 7.0)), [*TAKE[:5], ("um", 4.4, 4.6), *TAKE[6:]], src=src, left_out=(5,))
    row = {"kind": "removed", "t": 3.6, "words": "um", "src": (4.45, 4.6)}
    (fix,) = L.repairs([row], c.sound, c.planned, c.removed)
    after, made = moved_cuts.apply(c.ps, [fix], 30.0, [], lambda _: True)
    assert made == [fix] and after[0]["src1"] <= 4.45 and after[1] == c.ps[1]


@pytest.mark.parametrize("length", [0.15, 0.5])
@pytest.mark.parametrize("pause", [0.0, 0.1])
def test_a_repair_leaves_the_words_beside_it_their_whole_voice(pause, length):
    # "sentence" is written until 2.5 and sounds until 2.9, "after" is written from 5.15 and sounds from 5.0; "we" and "home"
    # are taken out too, elsewhere
    rows = [(w, 5.15 if w == "after" else a, 2.5 if w == "sentence" else b) for w, a, b in TAKE]
    for um, ps, src, side in (
        ((2.9 + pause, 2.9 + pause + length), ((0.8, 3.55), (4.8, 7.0)), (2.62, 2.9 + pause + length), 0),
        ((5.0 - pause - length, 5.0 - pause), ((0.8, 3.1), (4.3, 7.0)), (5.0 - pause - length, 5.03), 1),
    ):
        sound = level([(a, b) for w, a, b in TAKE if w != "um"] + [um])
        c = Case(pieces(*ps), [(w, *(um if w == "um" else (a, b))) for w, a, b in rows], src=sound, left_out=(0, 5, 10))
        (fix,) = L.repairs([{"kind": "removed", "t": 2.0, "words": "um", "src": src}], c.sound, c.planned, c.removed)
        a, b = fix["out"]
        assert a <= um[0] + 0.011 and um[1] - 0.011 <= b, "all of the word that was taken out goes"
        assert (a >= 2.89, b <= 5.01)[side], "the voice beside it stays"
        assert fix["between"] == [2.5, 5.15]


def test_a_sign_that_was_taken_out_leaves_the_words_beside_it_their_voice():
    """ "%" is a word that was taken out, a dash is none: only the word says whose voice runs on past its written time."""
    c = Case(CLEAN)
    room = lambda w: L._beside(c.sound, 2.5, 5.0, [{"w": w, "t0": 3.6, "t1": 3.9, "i": 5}])  # noqa: E731
    assert room("%")[0] == room("um")[0] == pytest.approx(2.9, abs=0.02) and room("–")[0] == 2.5


def test_a_repair_of_a_word_on_both_sides_of_a_cut_trims_both_pieces():
    ps = pieces((0.8, 3.7), (3.8, 7.0))
    fix = {"kind": "removed", "t": 2.8, "words": "um", "out": [3.6, 3.9]}
    after, made = moved_cuts.apply(ps, [fix], 30.0, [], lambda _: True)
    assert made == [fix] and [(p["src0"], p["src1"]) for p in after] == [(0.8, 3.6), (3.9, 7.0)]
    ps = pieces((0.8, 3.7), (3.8, 3.98), (4.5, 4.6), (4.8, 7.0))  # 80 ms are left of the second: too short to play
    after, made = moved_cuts.apply(ps, [fix], 30.0, [], lambda _: True)
    assert [(p["src0"], p["src1"]) for p in after] == [(0.8, 3.6), (4.5, 4.6), (4.8, 7.0)], "and the others stay as they are"


def test_a_repair_stays_out_of_forbidden_sound():
    ps = pieces((0.8, 2.5), (4.8, 7.0))
    fix = {"kind": "cut_off", "t": 1.7, "words": "sentence", "side": "end", "move": [2.5, 2.94]}
    assert moved_cuts.apply(ps, [fix], 30.0, [(2.8, 3.3)], lambda _: True) == (ps, [])
    assert moved_cuts.apply(ps, [fix], 30.0, [], lambda _: False) == (ps, [])  # the cut's own rules refuse it
    assert moved_cuts.apply(pieces((0.8, 3.1)), [fix], 30.0, [], lambda _: True)[1] == []  # that cut is no longer there
    near = pieces((0.8, 2.5), (2.7, 7.0))
    assert moved_cuts.apply(near, [fix], 30.0, [], lambda _: True)[0][0]["src1"] == 2.7  # up to the next part, not into it


def test_only_the_marked_places_are_read():
    src = np.tile(level([(a, b) for _, a, b in TAKE]), 10)
    sound = L.Sound(src, src, pieces((0.0, 80.0)))
    (span,) = L.windows([{"t0": 40.0, "t1": 40.0}], sound)
    assert 3.0 < span[1] - span[0] < 6.0
    assert L.windows([{"t0": t, "t1": t} for t in range(0, 80, 4)], sound) == [(0.0, 80.0)]


def test_the_check_asks_for_one_guess_on_every_thread_and_the_transcript_never_does(ctx_factory, monkeypatch, tmp_path):
    """The check has to be over in seconds; the storyboard and the edit keep the full search, the same for both."""
    import sys
    import types

    import soundfile as sf

    from rushes.stages import transcribe as T

    seen = []

    class Model:
        def __init__(self, *a, **k):
            seen.append(k)

        def transcribe(self, audio, **k):
            seen.append(k)
            return iter([]), types.SimpleNamespace(language="en")

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    monkeypatch.setitem(sys.modules, "ctranslate2", types.SimpleNamespace(set_random_seed=lambda n: None))
    ctx = ctx_factory()
    ctx.profile.values |= {"hardware.accel": "cpu", "hardware.remote": "off"}
    ctx.work.mkdir(parents=True, exist_ok=True)
    wav = tmp_path / "a.wav"
    sf.write(wav, np.zeros(48000, "float32"), 16000)
    assert SC._read(ctx, "faster-whisper", wav, [(0.0, 2.0)]) == [((0.0, 2.0), [])]
    load, ask = seen
    assert (ask["beam_size"], ask["best_of"]) == (1, 1) and load["cpu_threads"] >= 1
    seen.clear()
    for storyboard in (True, False):
        T.faster_whisper(ctx, wav, local=storyboard)
    assert seen[1] == seen[3] and not {"beam_size", "best_of"} & set(seen[1])


def test_stretches_read_together_keep_their_own_times():
    x = np.zeros(16000 * 10, np.float32)
    pcm, (rows,) = SC.pack([(x, [(1.0, 3.0), (6.0, 7.0)])])
    assert len(pcm) == 16000 * 5
    got = SC.unpack(rows, [[0.5, 0.9, "one"], [3.2, 3.6, "two"]])
    assert got == [((1.0, 3.0), [[1.5, 1.9, "one"]]), ((6.0, 7.0), [[pytest.approx(6.2), pytest.approx(6.6), "two"]])]


# ------------------------------------------------------------------------------------------------ the check and its repair

ROW = {"kind": "cut_off", "t": 1.7, "t1": 1.7, "words": "sentence", "side": "end", "src": 2.5, "piece": 0}
FIX = {"kind": "cut_off", "t": 1.7, "words": "sentence", "side": "end", "move": [2.5, 2.94]}


def _qa(ctx_factory, monkeypatch, *, state="read", findings=(), repairs=(), slipped=(), edl=None):
    ctx = ctx_factory()
    edl = {"fps": 30.0, "out_fps": 30.0, "pieces": CLEAN} | (edl or {})
    got = {"state": state, "engine": "faster-whisper", "places": 1, "read_s": 4.0, "seconds": 3.0, "planned": []}
    got |= {"findings": [dict(f) for f in findings], "repairs": list(repairs), "slipped": list(slipped)}
    monkeypatch.setattr(SC, "listen_again", lambda *a, **k: got | ({"why": "no model"} if state == "skipped" else {}))
    monkeypatch.setattr(qa, "join_sheet", lambda master, t, dst: None)
    r = qa.QARun(ctx=ctx, Q={"listen": True}, master=Path("unused.mp4"), probe={})
    r._arts.update({"work/edl.json": edl, "work/words.json": words(), "out/master.json": {}})
    qa.master_speech_family(r)
    return r


def test_a_fault_fails_the_check_in_plain_words_and_asks_for_the_repair(ctx_factory, monkeypatch):
    from rushes.failed_checks import failed_checks
    from rushes.gatehelp import explain

    r = _qa(ctx_factory, monkeypatch, findings=[ROW], repairs=[FIX])
    assert r.gates == {"sound_in_place": True, "master_speech": False, "master_speech_timing": True}
    assert r.info["speech_heal"] == [FIX]
    (check,) = failed_checks(["master_speech"], r.info)
    assert check["sentence"] == 'At 0:01 the end of "sentence" is cut off.' and check["time"] == 1.7
    assert "seconds" not in r.info["master_speech"]  # two runs of one edit write the same qa.json
    assert check["sentence"] in explain("master_speech", qa.speech_facts(r.info))[0]


@pytest.mark.parametrize("start", [0.61 + i / 100 for i in range(20)])
def test_both_edges_of_a_join_share_one_line(ctx_factory, monkeypatch, start):
    c = Case(pieces((start, 2.65), (5.08, 7)))
    rows = c.judge(c.screen(), c.said(drop=("sentence", "after")))
    fixes = L.repairs(rows, c.sound, c.planned, c.removed)
    r = _qa(ctx_factory, monkeypatch, findings=rows, repairs=fixes, edl={"pieces": c.ps})
    report = r.info["master_speech"]
    assert len(report["found"]) == len(report["repairs"]) == 2
    assert len(report["sheets"]) == 1
    (line,) = report["lines"]
    assert "sentence" in line and "after" in line and line.count("At ") == 1
    assert qa.speech_facts(r.info)["speech_problem"] == line


def test_a_repaired_word_does_not_leave_a_pause_that_is_none(ctx_factory):
    """The transcript ended the word too early. After the repair its voice runs on to the cut."""
    spoken = [[0.2, 0.4, "it"], [0.5, 0.6, "stays"], [2.0, 2.3, "here"]]
    for moved, passes in (([], False), ([{"side": "end", "t": 1.6}], True), ([{"side": "start", "t": 0.9}], True)):
        r = qa.QARun(ctx=ctx_factory(), Q={"max_pause": 1.2}, master=Path("unused.mp4"), probe={"format": {"duration": 3.0}})
        r._arts |= {"work/edl.json": {"fps": 30.0, "pieces": CLEAN, "moved_cuts": moved}, "speech": spoken}
        qa.pauses_gate(r)
        assert r.gates["pauses"] is passes
    assert spoken[1][1] == 0.6


@pytest.mark.parametrize("kind", ["twice", "removed"])
def test_words_a_person_put_back_are_no_fault(ctx_factory, monkeypatch, kind):
    """The check found "home" said twice and took it out; the person wants it in. The run does not fail over that."""
    from rushes.pipeline import load_stages

    row = {"kind": kind, "t": 4.0, "t1": 4.4, "words": "home", "src": (6.5, 6.9)}
    fix = {"kind": kind, "t": 4.0, "words": "home", "out": [6.46, 6.94]}
    ctx = ctx_factory()
    for spans, passes in (["main:6400-7000"], True), (["main:6400-6600"], False), ([], False):
        (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "keep_spans": spans}))
        r = _qa(lambda: ctx, monkeypatch, findings=[row], repairs=[fix])
        assert r.gates["master_speech"] is passes and ("speech_heal" in r.info) is not passes
        assert len(r.info["master_speech"]["put_back"]) == (1 if passes else 0)
    assert "keep_spans" in load_stages()["qa"].edits  # else the last verdict stays when the person decides


def test_a_wrong_caption_is_a_warning(ctx_factory, monkeypatch):
    row = {"kind": "caption", "t": 0.2, "t1": 2.0, "words": "yellow banana", "voice": "whole sentence"}
    r = _qa(ctx_factory, monkeypatch, findings=[row])
    assert r.gates["master_speech"] and not r.gates["master_speech_timing"] and "master_speech_timing" in r.warn_only


def test_a_caption_a_person_wrote_is_not_questioned(ctx_factory, monkeypatch):
    """The recogniser mishears a name in the finished video as it did in the recording: the correction stands."""
    asked = []
    ctx_cues = [{"t0": 0.2, "t1": 2.0, "text": "a", "corrected": True}, {"t0": 2.0, "t1": 3.0, "text": "b"}]
    real = qa.QARun.art
    monkeypatch.setattr(qa.QARun, "art", lambda r, p, *a: {"cues": ctx_cues} if p == "work/captions.json" else real(r, p, *a))
    listen_to = lambda *a, **k: asked.extend(a[4])  # noqa: E731
    _qa(ctx_factory, monkeypatch)
    monkeypatch.setattr(SC, "listen_again", listen_to)
    r = qa.QARun(ctx=ctx_factory(), Q={"listen": True}, master=Path("unused.mp4"), probe={})
    r._arts.update({"work/edl.json": {"fps": 30.0, "pieces": CLEAN}, "work/words.json": words(), "out/master.json": {}})
    qa.master_speech_family(r)
    assert [c["text"] for c in asked] == ["b"]


def test_slipped_sound_fails_without_a_recogniser(ctx_factory, monkeypatch):
    late = {"kind": "late", "t": 2.3, "t1": 4.5, "words": "", "ms": 200}
    r = _qa(ctx_factory, monkeypatch, state="skipped", slipped=[late])
    assert r.gates == {"sound_in_place": False}  # nothing is claimed about words nobody listened to
    assert r.info["master_speech"]["slipped"][0]["line"] == "At 0:02 the sound is 200 ms late."
    assert r.notices == ["master_speech: skipped, no model"]  # and it says so


def test_the_second_check_says_what_was_done(ctx_factory, monkeypatch):
    r = _qa(ctx_factory, monkeypatch, state="clear", edl={"moved_cuts": [FIX]})
    assert r.gates["master_speech"] is True
    assert r.notices == ['At 0:01 the end of "sentence" was cut off. Rushes heard it and moved the cut.']


def test_the_same_repair_is_never_asked_for_twice(ctx_factory, monkeypatch):
    r = _qa(ctx_factory, monkeypatch, findings=[ROW], repairs=[FIX], edl={"moved_cuts": [FIX]})
    assert r.gates["master_speech"] is False and "speech_heal" not in r.info and r.notices == []


def test_a_later_repair_keeps_the_cuts_moved_before(ctx_factory):
    from rushes import pipeline

    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    ctx.w("qa-heal.json").write_text(json.dumps({"edges": {"min_lead_s": 0.2}, "speech": [FIX]}))
    other = FIX | {"words": "home"}
    assert pipeline._with_moved_cuts(ctx, {"speech": [other]}) == {"edges": {"min_lead_s": 0.2}, "speech": [FIX, other]}
    assert pipeline._with_moved_cuts(ctx, {"edges": {"min_tail_s": 0.4}}) == {"edges": {"min_tail_s": 0.4}, "speech": [FIX]}
    card = {"overlays": {"card-1": {"tail_frames": 3}}}
    assert pipeline._with_moved_cuts(ctx, card) == {"edges": {"min_lead_s": 0.2}, "speech": [FIX], **card}
    ctx.w("qa-heal.json").write_text(json.dumps(card))
    assert pipeline._with_moved_cuts(ctx, {"speech": [FIX]}) == {"speech": [FIX], **card}
    two = {"overlays": {"card-2": {"tail_frames": 1}}}
    assert pipeline._with_moved_cuts(ctx, two) == {"overlays": {**card["overlays"], **two["overlays"]}}


@pytest.mark.parametrize("signoff", [False, True])
def test_the_check_hands_its_repair_to_the_run(ctx_factory, monkeypatch, signoff):
    from rushes.pipeline import StageFailed

    ctx = ctx_factory(**{"review.signoff": signoff, "qa.contact_sheet": False, "render.width": 640, "render.height": 360})

    def heard(r):
        r.gates["master_speech"] = False
        r._arts |= {"work/edl.json": {"fps": 30.0, "pieces": CLEAN}, "out/master.json": {}}
        r.info |= {"speech_heal": [FIX], "master_speech": {"lines": ["x"], "found": []}}

    monkeypatch.setattr(qa, "GATE_FAMILIES", [heard])
    monkeypatch.setattr(qa, "probe", lambda f: {"format": {"duration": 4.5}})
    monkeypatch.setattr(qa, "_engines", lambda r: {})
    monkeypatch.setattr(qa, "write_artifact", lambda *a: None)
    ctx.o("x").parent.mkdir(parents=True, exist_ok=True)
    with pytest.raises(StageFailed):
        qa.qa(ctx)
    assert ctx._shared.get("qa_heal") == (None if signoff else {"speech": [FIX]})  # with a sign-off nothing is changed


def test_a_model_that_is_not_here_is_not_fetched_for_the_check(ctx_factory, monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path / "none"))
    monkeypatch.delenv("RUSHES_REMOTE_URL", raising=False)
    monkeypatch.setattr(SC, "speech_engine", lambda ctx: "faster-whisper")
    ctx = ctx_factory()
    assert SC.reader(ctx, fetch=False)[0] is None
    assert SC.reader(ctx, fetch=True)[0] == "faster-whisper"


def _stub_engine(ctx, monkeypatch, tmp_path, code):
    """whisper.cpp picked by the profile, as a program that ends with ``code``."""
    stub, model = tmp_path / "whisper-cli", tmp_path / "ggml-small.en.bin"
    stub.write_text(f"#!/bin/sh\n{code}\n")
    stub.chmod(0o755)
    model.write_bytes(b"x")
    monkeypatch.setenv("RUSHES_WHISPER_BIN", str(stub))
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", str(model))


def _broken_edit(ctx):
    """A recording and a finished video on disk, with a cut through "sentence"."""
    import soundfile as sf

    c = clipped()
    ctx.work.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(1)
    tone = lambda env: np.repeat(10 ** (env / 20), 480) * rng.standard_normal(480 * len(env))  # noqa: E731
    sf.write(str(ctx.w("voice.wav")), tone(c.src), 48000)
    master = ctx.w("heard.wav")
    sf.write(str(master), tone(c.sound.heard), 48000)
    rows = words()
    rows[4]["t1"] = 2.5
    return master, {"fps": 30.0, "out_fps": 30.0, "pieces": c.ps}, rows


@pytest.mark.skipif(os.name == "nt", reason="the stub is a shell script")
@pytest.mark.parametrize("Q", [{"listen": True}, {"listen": True, "retranscribe": True}])
@pytest.mark.parametrize("own_sound", [True, False])
@pytest.mark.parametrize("code", ["exit 3", "exit 0"])  # it fails, or ends well and writes nothing
def test_a_failing_speech_engine_is_a_note_and_not_the_end_of_the_run(ctx_factory, monkeypatch, tmp_path, Q, own_sound, code):
    ctx = ctx_factory(**{"transcribe.engine": "whisper.cpp"})
    _stub_engine(ctx, monkeypatch, tmp_path, code)
    master, edl, rows = _broken_edit(ctx)
    if not own_sound:
        ctx.w("voice.wav").unlink()
    r = qa.QARun(ctx=ctx, Q=Q, master=master, probe={})
    r._arts.update({"work/edl.json": edl, "work/words.json": rows, "out/master.json": {}, "work/captions.json": {}})
    qa.master_speech_family(r)
    assert r.gates == ({"sound_in_place": True} if own_sound else {})  # what the sound says stays; no word is judged
    assert r.info["master_speech"]["state"] == "skipped"
    (note,) = r.notices
    if own_sound or "retranscribe" in Q:
        assert note == "master_speech: skipped, the speech engine whisper.cpp failed" + (" (exit code 3)" if "3" in code else "")
    else:
        assert note == "master_speech: skipped, the recording's own sound (work/voice.wav) is not there to compare with"


@pytest.mark.skipif(os.name == "nt", reason="signals")
def test_a_run_that_is_stopped_is_not_taken_for_a_failing_engine(ctx_factory):
    import subprocess

    ctx = ctx_factory()

    def ends(code):
        with SC.engine_guard(ctx, "whisper.cpp"):
            raise subprocess.CalledProcessError(code, ["whisper-cli"])

    for code in (-2, -15):
        with pytest.raises(subprocess.CalledProcessError):
            ends(code)
    with pytest.raises(SC.EngineFailed, match="exit code -9"):  # out of memory
        ends(-9)
    ctx._shared["cancelled"] = True  # Rushes ends the programs of a stopped run the same way
    with pytest.raises(subprocess.CalledProcessError):
        ends(-9)


# ------------------------------------------------------------------------------------------------ a real voice

SAMPLE_WORDS = [
    ("Welcome", 0.9, 1.28), ("to", 1.34, 1.38), ("this", 1.44, 1.56),
    ("short", 1.64, 1.84), ("sample", 1.94, 2.26), ("take.", 2.34, 2.58), ("Today,", 4.22, 4.54),
    ("I", 4.74, 4.76), ("want", 4.86, 5), ("to", 5.04, 5.08), ("show", 5.18, 5.32),
    ("you", 5.44, 5.54), ("how", 5.88, 5.98), ("a", 6.2, 6.22), ("raw", 6.32, 6.5),
    ("recording", 6.62, 7.2), ("becomes", 7.34, 7.68), ("a", 7.78, 7.8), ("finished", 7.94, 8.3),
    ("video.", 8.38, 8.74),
]  # fmt: skip


@pytest.mark.parametrize("frames", [*range(3, 16), *range(-15, -2)])
def test_one_word_out_of_time_is_not_missing(ctx_factory, monkeypatch, frames):
    import soundfile as sf

    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    src = np.repeat(10 ** (_voice(8) / 20), 480)
    src[48000 : 3 * 48000] = 0
    src[96000:110400] = 0.2 if abs(frames) == 15 else np.repeat(np.linspace(0.02, 0.3, 30), 480)
    sf.write(ctx.w("voice.wav"), src, 48000)
    heard = src.copy()
    heard[96000:110400] = 0
    shift = frames * 1600
    heard[96000 + shift : 110400 + shift] = src[96000:110400]
    master = ctx.w("heard.wav")
    sf.write(master, heard, 48000)
    rows = [("take", 2, 2.3)]
    monkeypatch.setattr(SC, "reader", lambda *a, **kw: ("test", ""))

    def read(ctx, eng, wav, spans):
        t = 2 if wav == ctx.w("voice.wav") else 2 + frames / 30
        return [(span, [[t, t + 0.3, "take"]] if span[0] <= t + 0.15 <= span[1] else []) for span in spans]

    monkeypatch.setattr(SC, "_read", read)
    got = SC.listen_again(ctx, master, {"pieces": pieces((0, 8))}, words(rows), [], offset=0, limit_s=3 / 30)
    assert not got["findings"] and not got["repairs"]
    if abs(frames) == 3:
        assert not got["slipped"]
    else:
        (row,) = got["slipped"]
        assert row["ms"] == pytest.approx(frames * 1000 / 30, abs=10)
        assert row["words"] == "take"


@pytest.mark.e2e
@pytest.mark.skipif(
    not os.getenv("RUSHES_WHISPER_MODEL") and os.getenv("RUSHES_ASR_SMOKE") != "1",
    reason="needs whisper-cli with RUSHES_WHISPER_MODEL or faster-whisper with RUSHES_ASR_SMOKE=1",
)
@pytest.mark.parametrize("fault", ["none", "cut", "twice", "gone"])
def test_the_sample_heard_again(ctx_factory, monkeypatch, fault):
    """The public sample, whole and deliberately broken, through the real recogniser."""
    import subprocess

    import soundfile as sf

    from .conftest import SAMPLE

    monkeypatch.setattr(SC, "_model_here", lambda ctx: True)  # this test may fetch it
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    voice = ctx.w("voice.wav")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", SAMPLE / "take.mp4", "-t", "10", "-ac", "1", "-ar", "48000", voice], check=True
    )
    x, sr = sf.read(str(voice), dtype="float32")
    W, spans = words(SAMPLE_WORDS), [(0.6, 3.2), (3.9, 9.4)]
    if fault == "cut":  # the transcript ends "take." too early and the cut follows it
        W[5]["t1"] = round(W[5]["t0"] + 0.08, 3)
        spans[0] = (0.6, W[5]["t1"])
    if fault == "twice":  # the first sentence is in the recording twice, in the transcript once
        x = np.concatenate([x[: int(3.2 * sr)], x[int(0.6 * sr) :]])
        for w in W[6:]:
            w["t0"], w["t1"] = w["t0"] + 2.6, w["t1"] + 2.6
        spans = [(0.6, 5.8), (6.5, 12.0)]
    sf.write(str(voice), x, sr)
    ps = pieces(*spans)
    y = np.concatenate([x[int(a * sr) : int(b * sr)] for a, b in spans])
    if fault == "gone":
        at = ps[1]["out0"] - ps[1]["src0"]
        gone = next(w for w in W if w["w"] == "finished")
        y[int((gone["t0"] + at) * sr) : int((gone["t1"] + at) * sr)] = 0
    master = ctx.w("heard.wav")
    sf.write(str(master), y, sr)
    got = SC.listen_again(ctx, master, {"pieces": ps, "out_fps": 30.0}, W, [], offset=0.0, limit_s=0.1)
    kinds = [f["kind"] for f in got["findings"]]
    assert kinds == {"none": [], "cut": ["cut_off"], "twice": ["twice"], "gone": ["lost"]}[fault], got["findings"]
    assert got["slipped"] == [] and bool(got["repairs"]) == (fault in ("cut", "twice"))


@pytest.mark.parametrize(("kind", "s"), [("J", -0.2), ("L", 0.2)])
def test_a_join_that_runs_on_is_heard_where_its_sound_changes(ctx_factory, monkeypatch, kind, s):
    """With a J-cut or an L-cut the picture changes in the middle of a word on purpose: that is no word cut off, no voice
    too many and no slip. A fault is looked for where the sound changes."""
    import soundfile as sf

    from rushes.timeline import heard_pieces

    monkeypatch.setattr(SC, "reader", lambda ctx, fetch: (None, "no speech engine"))
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    sr, rng = 48000, np.random.default_rng(5)
    voice = rng.normal(0, 0.0004, 8 * sr).astype("float32")
    for _, a, b in TAKE:
        voice[round(a * sr) : round(b * sr)] += rng.normal(0, 0.08, round(b * sr) - round(a * sr)).astype("float32")
    sf.write(ctx.w("voice.wav"), voice, sr)
    straight = pieces((0.8, 3.1), (4.95, 7.0))  # what is heard
    # J: the picture stays on the first piece, and that of the second starts later, in the middle of "after"; L: earlier
    split = [straight[0] | {"src1": 3.1 - s, "out1": 2.3 - s}, straight[1] | {"src0": 4.95 - s, "out0": 2.3 - s}]
    split[1]["split"] = {"kind": kind, "frames": 6, "s": s, "reason": "x"}
    for a, b in zip(heard_pieces(split), straight):
        assert all(a[k] == pytest.approx(b[k]) for k in ("src0", "src1", "out0", "out1"))
    sf.write(ctx.w("m.wav"), np.concatenate([voice[round(p["src0"] * sr) : round(p["src1"] * sr)] for p in straight]), sr)
    W = [w | {"aligned": True} for w in words()]
    got = SC.listen_again(ctx, ctx.w("m.wav"), {"pieces": split, "out_fps": 30.0}, W, [], offset=0.0, limit_s=0.1)
    assert got["places"] == 0 and got["slipped"] == [] and got["state"] == "clear", got
