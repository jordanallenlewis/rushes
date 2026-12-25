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


def test_a_caption_with_other_words_is_found_and_a_spelling_is_not():
    c = Case(CLEAN)
    cue = lambda text: [{"t0": 0.2, "t1": 2.1, "text": text}]  # noqa: E731
    wrong = c.screen(cue("we keep the\nyellow banana"))
    (row,) = c.judge(wrong, c.said())
    assert row["kind"] == "caption" and L.line(row).endswith('says "yellow banana", the voice says "whole sentence".')
    assert c.judge(wrong, c.said(put={3: "yellow banana"}, drop=("whole", "sentence"))) == []  # the voice does say it
    for fine in ("We keep the whole sentence.", "keep the sentence", "We keep the hole sentence"):
        assert c.screen(cue(fine)) == [], fine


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


def test_a_model_that_is_not_here_is_not_fetched_for_the_check(ctx_factory, monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path / "none"))
    monkeypatch.delenv("RUSHES_REMOTE_URL", raising=False)
    monkeypatch.setattr(SC, "speech_engine", lambda ctx: "faster-whisper")
    ctx = ctx_factory()
    assert SC.reader(ctx, fetch=False)[0] is None
    assert SC.reader(ctx, fetch=True)[0] == "faster-whisper"


# ------------------------------------------------------------------------------------------------ a real voice

SAMPLE_WORDS = [
    ("Welcome", 0.9, 1.28), ("to", 1.34, 1.38), ("this", 1.44, 1.56),
    ("short", 1.64, 1.84), ("sample", 1.94, 2.26), ("take.", 2.34, 2.58), ("Today,", 4.22, 4.54),
    ("I", 4.74, 4.76), ("want", 4.86, 5), ("to", 5.04, 5.08), ("show", 5.18, 5.32),
    ("you", 5.44, 5.54), ("how", 5.88, 5.98), ("a", 6.2, 6.22), ("raw", 6.32, 6.5),
    ("recording", 6.62, 7.2), ("becomes", 7.34, 7.68), ("a", 7.78, 7.8), ("finished", 7.94, 8.3),
    ("video.", 8.38, 8.74),
]  # fmt: skip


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
