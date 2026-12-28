"""A wait in which something much louder than the voice happens stays in an edit by words; a quiet wait goes unless a
person brings it back. Made-up sound and words only."""

from __future__ import annotations

import copy
import json

import numpy as np
import pytest

from rushes import edges, loud_moments
from rushes import feedback as fb
from rushes import review_pack as rp
from rushes.audiolab import measure
from rushes.stages.audio import splice_pcm
from rushes.stages.cut import BY_HAND, build_edl
from rushes.storyboard import board, propose

from .test_edges import _cut_ctx
from .test_planned_pauses import _check

RATE = 16000
COUNT = [
    ("Three.", 1.0, 1.6),
    ("Two.", 6.0, 6.6),
    ("One.", 11.0, 11.6),
    ("Away", 30.0, 30.4),
    ("it", 30.5, 30.7),
    ("goes.", 30.8, 31.4),
]


def _noise(parts, duration, voiced=(), voice=0.05):
    """A quiet room, a voice (a tone) at ``voiced`` and loud noise at ``parts`` [(t0, t1)]."""
    t = np.arange(int(duration * RATE)) / RATE
    rng = np.random.default_rng(1)
    x = 0.0005 * rng.standard_normal(len(t))
    for a, b in voiced:
        m = (t >= a) & (t < b)
        x[m] += voice * np.sin(2 * np.pi * 150 * t[m])
    for a, b in parts:
        m = (t >= a) & (t < b)
        x[m] += 0.3 * rng.standard_normal(m.sum())
    return x.astype(np.float32)


def _cut(tmp_path, loud, *, edits=None, duration=34.0, spec=COUNT, prohibit=None, scenes=None, **settings):
    import soundfile as sf

    ctx = _cut_ctx(tmp_path, spec, [], duration, edits=edits, scenes=scenes)
    ctx.profile.values.update(settings)
    sf.write(ctx.w("voice.wav"), _noise(loud, duration, [(a, b) for _, a, b in spec]), RATE)
    return ctx, build_edl(ctx, prohibit=prohibit)


def _silent(edl):
    return [p for p in edl["pieces"] if not p["sids"]]


def _pack(ctx, edl, cut_out=()):
    sents = json.loads(ctx.w("sentences.json").read_text(encoding="utf-8"))["sentences"]
    return rp.pack(edl, sentences=sents, cut_out=list(cut_out))


def _words(*spans):
    return [{"i": i, "w": "x", "t0": a, "t1": b} for i, (a, b) in enumerate(spans)]


# ------------------------------------------------------------------------------------------------ what is a moment
def test_short_or_ordinary_sound_is_no_moment():
    words = _words((1.0, 2.0), (12.0, 13.0))
    find = lambda parts, **k: loud_moments.find(_noise(parts, 14.0, [(1.0, 2.0), (12.0, 13.0)], **k), RATE, words)  # noqa: E731
    assert find([(5.0, 5.8)]) == []  # a cough
    assert find([(4.0, 4.6), (7.0, 7.6)]) == []  # two of them
    assert find([(5.0, 9.0)], voice=0.5) == []  # as loud as the voice
    assert find([]) == []
    ((a, b), gap) = find([(5.0, 9.0)])[0]
    assert (a, b) == pytest.approx((5.0 - loud_moments.LEAD_S, 9.0), abs=0.06) and gap == (2.0, 12.0)


def test_the_lead_stays_out_of_the_word_before():
    words = _words((1.0, 2.0), (12.0, 13.0))
    y = _noise([(2.2, 11.9)], 14.0, [(1.0, 2.0), (12.0, 13.0)])
    ((a, b), _) = loud_moments.find(y, RATE, words)[0]
    assert a >= 2.0 and b <= 12.0


# ------------------------------------------------------------------------------------------------ the cut
def test_a_loud_moment_stays_and_quiet_waits_are_closed(tmp_path):
    ctx, edl = _cut(tmp_path, [(18.0, 23.0)])
    (event,) = _silent(edl)
    assert (event["src0"], event["src1"]) == pytest.approx((17.7, 23.0), abs=0.1)
    assert [p["src0"] for p in edl["pieces"]] == sorted(p["src0"] for p in edl["pieces"])
    assert event["reason"] == loud_moments.WHY and "left_out" not in edl
    assert any(w.startswith("Kept 5 s without words at 0:17: something much louder") for w in edl["warnings"])
    spoken = [p for p in edl["pieces"] if p["sids"]]
    assert sum(p["src1"] - p["src0"] for p in spoken) < 7  # every quiet wait is closed, the one before the moment too
    assert {p["kind"] for p in edl["pauses"]} == {"pace", "loud"}
    r = _check(ctx, edl)
    assert r.gates["pauses"] is True and not r.info["pauses"]["over"]
    assert next(c["reason"] for c in _pack(ctx, edl)["cuts"] if not c["sids"]).startswith("Something much louder")


def test_a_long_moment_is_held_to_its_limit_and_the_rest_is_listed(tmp_path):
    ctx, edl = _cut(tmp_path, [(13.0, 28.0)])
    (event,) = _silent(edl)
    assert 6.9 <= event["src1"] - 13.0 <= 8.1
    (rest,) = edl["left_out"]
    assert (rest["src0"], rest["src1"]) == pytest.approx((event["src1"], 28.0), abs=0.1)
    assert any(w.startswith("Left out") and "without words" in w for w in edl["warnings"])
    pack = _pack(ctx, edl)
    (row,) = [x for x in pack["removed"] if "sid" not in x]
    assert row["reasons"] == [rest["why"]]
    back = fb.apply(pack, {"schema": "rushes.feedback/1", "decisions": [{"id": row["id"], "action": "reject"}]}, {})["edits"]
    _, whole = _cut(tmp_path, [(13.0, 28.0)], edits={"schema": "rushes.edits/2", **back})
    (event,) = _silent(whole)
    assert event["src1"] == pytest.approx(28.0, abs=0.1) and "left_out" not in whole
    _, short = _cut(tmp_path, [(13.0, 28.0)], edits={"schema": "rushes.edits/2"}, **{"cut.loud_max_s": 3.0})
    assert _silent(short)[0]["src1"] - 13.0 <= 3.1


SHORT = [(w, 20.0 + 0.3 * k, 20.02 + 0.3 * k) for k, w in enumerate("So we use the data here and there again now.".split())]
CHANT = [(w, 20.0 + 0.5 * k, 20.4 + 0.5 * k) for k, w in enumerate(["We", "use", "the", "data."] * 4)]


def _no_letters(ctx, first):
    """The aligner found no letters under the words from number ``first`` on."""
    doc = json.loads(ctx.w("words.json").read_text(encoding="utf-8"))
    for w in doc["words"][first:]:
        w["aligned"] = False
    ctx.w("words.json").write_text(json.dumps(doc), encoding="utf-8")


def _with_made_up(tmp_path, monkeypatch, extra, *, heard=COUNT[:3], loud=((14.0, 33.0),), edits=None):
    """The countdown and ``extra`` words over a loud stretch, with a detector that hears a voice only under ``heard``."""
    import soundfile as sf

    spec = [*COUNT[:3], *extra]
    for module in ("rushes.stages.cut", "rushes.voice_activity"):
        monkeypatch.setattr(f"{module}.speech_spans", lambda _path: [(a, b) for _, a, b in heard])
    ctx = _cut_ctx(tmp_path, spec, [], 34.0, edits=edits)
    _no_letters(ctx, 3)
    ctx.profile.values["cut.end_complete_within_s"] = 0.0  # the words are the last ones: how an edit ends is not asked here
    sf.write(ctx.w("voice.wav"), _noise(list(loud), 34.0, [(a, b) for _, a, b in COUNT[:3]]), RATE)
    return ctx, build_edl(ctx)


def test_with_and_without_the_storyboard_the_same_loud_moment_plays(tmp_path, monkeypatch):
    """#1019: words made up over the engines were played as sentences, so the edit without a storyboard had more of it."""
    from rushes.stages.captions import caption_stream

    ctx, edl = _with_made_up(tmp_path, monkeypatch, SHORT)
    doc = _storyboard(tmp_path, [*COUNT[:3], *SHORT], [(14.0, 33.0)], supplied=ctx)
    assert [b["heard"]["text"] for b in doc["beats"] if b["heard"]["text"]] == ["Three. Two. One."]
    (part,) = [b["at"] for b in doc["beats"] if not b["heard"]["text"]]
    assert part["t0"] == pytest.approx(13.7, abs=0.1)
    after = [(p["src0"], p["src1"]) for p in edl["pieces"] if p["src1"] > 13.0]
    assert after == [pytest.approx((part["t0"], part["t1"]), abs=0.1)]
    words = json.loads(ctx.w("words.json").read_text(encoding="utf-8"))["words"]
    assert [w[2] for w in caption_stream(words, edl, [])[0]] == ["Three.", "Two.", "One."]
    rows = [r for r in _pack(ctx, edl)["removed"] if "sid" in r]
    assert rows and all(r["reasons"] == ["no_voice"] for r in rows)


def test_words_over_loud_sound_stay_when_they_may_be_real(tmp_path, monkeypatch):
    """No voice was heard under them, but they last as long as spoken words do and say one thing once."""
    real = [(w, 20.0 + 0.5 * k, 20.35 + 0.5 * k) for k, w in enumerate("There it goes right over the tower now.".split())]
    rough = [
        (w, 20.0 + 0.5 * k, 20.0 + 0.5 * k + n) for k, (w, n) in enumerate([("That", 0), ("is", 0), ("the", 0), ("one.", 0.4)])
    ]
    nine = SHORT[:8] + [("now.", 22.7, 22.72)]
    seven_of_ten = [(w, a, a + (0.3 if k < 3 else 0.02)) for k, (w, a, _) in enumerate(SHORT)]
    for name, words in (
        ("real", real),
        ("rough times", rough),
        ("nine", nine),
        ("seven of ten", seven_of_ten),
    ):  # some recognisers give a few real words no length
        (tmp_path / name).mkdir()
        _, edl = _with_made_up(tmp_path / name, monkeypatch, words)
        assert 3 in edl["kept_sentences"], name


def test_words_the_aligner_found_or_transcribe_looked_through_stay(tmp_path, monkeypatch):
    from rushes.artifacts import write_artifact
    from rushes.voice_activity import made_up

    words = [{"i": k, "w": w, "t0": a, "t1": b} for k, (w, a, b) in enumerate(SHORT)]
    sents = [{"id": 0, "w0": 0, "w1": 9}]
    assert made_up(words, sents, [], [(14.0, 33.0)]) == {0}
    words[0]["aligned"] = True
    assert made_up(words, sents, [], [(14.0, 33.0)]) == set()
    ctx, edl = _with_made_up(tmp_path, monkeypatch, SHORT)
    assert 3 not in edl["kept_sentences"]
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "faster-whisper", "voice_checked": True})
    assert 3 in build_edl(ctx)["kept_sentences"]


@pytest.mark.parametrize("settings", [{}, {"cut.loud_moments": False}], ids=["kept", "not kept"])
def test_a_very_short_countdown_and_the_setting_off_let_none_of_them_in(tmp_path, monkeypatch, settings):
    """Less than 1.5 s of voice in the whole take is still the only voice in it."""
    import soundfile as sf

    count = [("Three.", 1.0, 1.4), ("Two.", 2.0, 2.4), ("One.", 3.0, 3.4)]
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda _path: [(a, b) for _, a, b in count])
    ctx = _cut_ctx(tmp_path, [*count, *SHORT], [], 34.0)
    _no_letters(ctx, 3)
    ctx.profile.values.update({"cut.end_complete_within_s": 0.0, **settings})
    sf.write(ctx.w("voice.wav"), _noise([(14.0, 33.0)], 34.0, [(a, b) for _, a, b in count]), RATE)
    edl = build_edl(ctx)
    assert 3 not in edl["kept_sentences"]
    assert [round(p["src0"]) for p in _silent(edl)] == ([] if settings else [14])


@pytest.mark.parametrize("one_line", [False, True])
def test_repetition_alone_never_cuts_a_chant(tmp_path, monkeypatch, one_line):
    from rushes.stages.captions import caption_stream

    chant = [(w.rstrip(".") if one_line and b < CHANT[-1][2] else w, a, b) for w, a, b in CHANT]
    ctx, edl = _with_made_up(tmp_path, monkeypatch, chant)
    words = json.loads(ctx.w("words.json").read_text(encoding="utf-8"))["words"]
    assert [w[2] for w in caption_stream(words, edl, [])[0]] == [w["w"] for w in words]
    assert not any("no_voice" in w for w in edl["warnings"])


@pytest.mark.parametrize("first", [True, False], ids=["first listen", "second listen"])
def test_a_shout_heard_on_either_listen_keeps_every_repeat(tmp_path, monkeypatch, first):
    from rushes.voice_activity import Ear

    chant = [(w, a, a + 0.02) for w, a, _ in CHANT]
    heard = [*COUNT[:3], ("", 20.1, 20.3)] if first else COUNT[:3]
    monkeypatch.setattr(Ear, "heard", lambda self, a, b, pad=0.4: 0.6 if not first and a == 22.0 else 0.0)
    _, edl = _with_made_up(tmp_path, monkeypatch, chant, heard=heard)
    assert {3, 4, 5, 6} <= set(edl["kept_sentences"])


def test_a_line_with_rough_times_beside_short_words_stays(tmp_path, monkeypatch):
    line = [("Here", 24.0, 24.0), ("it", 24.2, 24.2), ("comes!", 24.4, 24.9)]
    _, edl = _with_made_up(tmp_path, monkeypatch, [*SHORT, *line])
    assert 3 not in edl["kept_sentences"] and 4 in edl["kept_sentences"]


def test_a_countdown_can_end_on_and_before_the_loud_moment(tmp_path):
    count = [*COUNT[:2], ("One", 11.0, 11.6), ("and", 11.7, 12.0)]
    _, edl = _cut(tmp_path, [(13.0, 25.0)], spec=count, **{"cut.end_complete_within_s": 10.0})
    assert 2 in edl["kept_sentences"] and edl["pieces"][-1].get("loud")


def test_a_real_line_beside_words_without_length_stays(tmp_path, monkeypatch):
    real = [("Look", 24.0, 24.3), ("out!", 24.4, 24.8)]
    _, edl = _with_made_up(tmp_path, monkeypatch, [*SHORT, *real])
    assert 3 not in edl["kept_sentences"] and 4 in edl["kept_sentences"]


def test_quiet_speech_and_words_a_person_keeps_are_never_made_up(tmp_path, monkeypatch):
    for name in ("quiet", "kept", "heard"):
        (tmp_path / name).mkdir()
    _, quiet = _with_made_up(tmp_path / "quiet", monkeypatch, SHORT, loud=())  # nothing loud there: a voice far away
    assert 3 in quiet["kept_sentences"]
    _, kept = _with_made_up(tmp_path / "kept", monkeypatch, SHORT, edits={"schema": "rushes.edits/2", "keep": [3]})
    assert 3 in kept["kept_sentences"]
    _, heard = _with_made_up(tmp_path / "heard", monkeypatch, SHORT, heard=[*COUNT[:3], ("", 21.0, 21.5)])
    assert 3 in heard["kept_sentences"]


def test_the_setting_switches_it_off(tmp_path):
    _, edl = _cut(tmp_path, [(18.0, 23.0)], **{"cut.loud_moments": False})
    assert not _silent(edl) and not any("without words" in w for w in edl["warnings"])


def test_nothing_next_to_a_private_sentence_comes_in(tmp_path):
    loud = [(12.0, 20.0)]
    _, edl = _cut(tmp_path, loud, prohibit={2})
    assert not _silent(edl) and "left_out" not in edl
    assert any("something private" in w for w in edl["warnings"])
    _, edl = _cut(tmp_path, loud)
    assert _silent(edl)


def test_a_damaged_part_is_left_out_of_it(tmp_path, monkeypatch):
    from rushes.stages import cut

    monkeypatch.setattr(cut, "damage_to_avoid", lambda *_: [(19.0, 20.0)])
    _, edl = _cut(tmp_path, [(18.0, 23.0)])
    assert not any(p["src0"] < 20.0 and p["src1"] > 19.0 for p in edl["pieces"])
    assert any(p["src0"] == pytest.approx(20.0, abs=0.05) for p in _silent(edl))


def test_a_moment_between_sentences_that_were_cut_goes_with_them_and_is_listed(tmp_path):
    ctx, edl = _cut(tmp_path, [(18.0, 23.0)], edits={"schema": "rushes.edits/2", "cut": [2, 3]})
    assert not _silent(edl)
    assert "the words around it are left out" in edl["left_out"][0]["why"]


def test_the_video_may_end_on_a_loud_moment(tmp_path):
    ctx, edl = _cut(tmp_path, [(31.5, 44.0)], duration=44.0)
    assert edl["pieces"][-1]["loud"] and edl["edges"]["end_free"] and not edl["edges"]["start_free"]
    assert edl["tail_pad_s"] == 0 and edl["fade_out_s"] == 0  # it is still loud there: the picture does not go black in it
    q = dict(min_tail_s=0.3, master_s=edl["runtime"], last_word_out_s=edl["runtime"] - edl["tail_s"])
    ok, info = edges.edges_gate(edl, edges_env(ctx), **q)
    assert ok, info


@pytest.mark.parametrize("heard", [None, [(a - 0.05, b + 0.05) for _, a, b in COUNT]], ids=["by level", "with a detector"])
def test_the_same_end_without_the_moment_is_judged_by_what_can_be_heard(tmp_path, monkeypatch, heard):
    """Sound runs on that no word accounts for. By its level alone it may be a voice: the cut stops at the word and the
    check says so. A detector that hears no voice in it leaves the ending its usual room. Never what is installed here."""
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda _path: heard)
    ctx, edl = _cut(tmp_path, [(31.5, 44.0)], duration=44.0, **{"cut.loud_moments": False})
    assert not edl["edges"]["end_free"]
    q = dict(min_tail_s=0.3, master_s=edl["runtime"], last_word_out_s=edl["runtime"] - edl["tail_s"])
    ok, info = edges.edges_gate(edl, edges_env(ctx), **q)
    assert info["end"]["complete_ok"] is (heard is not None)
    assert ok is (heard is not None), info


def edges_env(ctx):
    from rushes.voice_activity import voice_envelope

    return voice_envelope(ctx.w("voice.wav"))


# ------------------------------------------------------------------------------------------------ a person in Review
def _apply(ctx, edl, decision, edits=None):
    pack = _pack(ctx, edl, (edits or {}).get("cut_spans") or ())
    doc = {"schema": "rushes.feedback/1", "decisions": [decision(pack)]}
    r = fb.apply(pack, doc, copy.deepcopy(edits or {}), scoped=True)
    assert not r["for_agent"]["unmapped"]
    return r


def test_a_person_takes_it_out_brings_it_back_and_undoes_it(tmp_path):
    loud = [(18.0, 23.0)]
    ctx, edl = _cut(tmp_path, loud)
    (event,) = _silent(edl)
    reject = lambda sec: lambda pack: next({"id": x["id"], "action": "reject"} for x in pack[sec] if not x.get("text"))  # noqa: E731
    r = _apply(ctx, edl, reject("cuts"))
    assert list(r["edits"]) == ["cut_spans"]
    ctx, without = _cut(tmp_path, loud, edits={"schema": "rushes.edits/2", **r["edits"]})
    assert not _silent(without) and not any("without words" in w for w in without["warnings"])
    assert _apply(ctx, without, reject("removed"), r["edits"])["edits"] == {}
    ed = copy.deepcopy(r["edits"])
    log = {"applied": copy.deepcopy(r["applied"]), "undone": []}
    fb._undo_scoped(ed, log, reject("cuts")(_pack(*(_cut(tmp_path, loud, edits={"schema": "rushes.edits/2"})))), set())
    assert not any(ed.values())
    _, again = _cut(tmp_path, loud, edits={"schema": "rushes.edits/2"})
    assert (_silent(again)[0]["src0"], _silent(again)[0]["src1"]) == (event["src0"], event["src1"])


def test_an_edge_pulled_into_a_wait_brings_it_back_as_a_planned_pause(tmp_path):
    ctx, edl = _cut(tmp_path, [])
    start = edl["pieces"][2]["src0"]
    drag = lambda pack: {"id": pack["cuts"][2]["id"], "action": "change", "edges": {"src0": start - 3.0}}  # noqa: E731
    r = _apply(ctx, edl, drag)
    ctx, longer = _cut(tmp_path, [], edits={"schema": "rushes.edits/2", **r["edits"]})
    (wait,) = _silent(longer)
    assert (wait["src0"], wait["src1"]) == pytest.approx((start - 3.0, start), abs=0.04) and wait["reason"] == BY_HAND
    assert longer["runtime"] == pytest.approx(edl["runtime"] + 3.0, abs=0.05)
    gate = _check(ctx, longer)
    assert gate.gates["pauses"] is True and any(p["kind"] == "asked" and p["s"] > 3 for p in longer["pauses"])
    assert _check(ctx, longer | {"pauses": []}).gates["pauses"] is False  # only because it is planned
    ed, log = copy.deepcopy(r["edits"]), {"applied": copy.deepcopy(r["applied"]), "undone": []}
    fb._undo_scoped(ed, log, drag(_pack(ctx, edl)), set())
    assert not any(ed.values())


def test_a_whole_wait_and_a_stretch_with_words_in_it(tmp_path):
    ed = {"schema": "rushes.edits/2", "keep_spans": ["main:0-34000"], "cut": [1]}
    ctx, edl = _cut(tmp_path, [], edits=ed)
    assert any("has speech in it" in w for w in edl["warnings"])
    assert not any(p["src0"] < 6.6 and p["src1"] > 6.0 for p in edl["pieces"])  # a cut word never comes back this way
    assert edl["edges"]["start_free"] and edl["edges"]["end_free"]
    assert _check(ctx, edl).gates["pauses"] is True


# ------------------------------------------------------------------------------------------------ its sound
def test_its_sound_fades_where_the_edit_jumps():
    x = np.full(RATE * 10, 0.5, np.float32)
    pieces = [{"src0": 1.0, "src1": 4.0, "loud": True}, {"src0": 6.0, "src1": 8.0}, {"src0": 8.0, "src1": 9.0, "loud": True}]
    y = splice_pcm(x, RATE, pieces)
    assert len(y) == RATE * 6
    assert abs(y[3 * RATE - 1]) < 0.01 and abs(y[-1]) < 0.01
    assert y[int(2.5 * RATE)] == 0.5 and 0.1 < y[int(2.8 * RATE)] < 0.45
    assert y[5 * RATE] == y[5 * RATE - 1] == 0.5  # it runs on in the recording: no fade


def test_room_tone_is_not_read_in_it(tmp_path):
    import soundfile as sf

    sf.write(tmp_path / "a.wav", _noise([(2.3, 9.0)], 10.0, [(1.0, 2.0), (9.3, 10.0)]), RATE)
    words = [(1.0, 2.0), (9.3, 10.0)]
    assert measure(tmp_path / "a.wav", words, [(2.3, 9.0)])["floor_pause"] < -60
    late = _noise([(0.0, 9.2)], 10.0, [(9.3, 10.0)])
    sf.write(tmp_path / "b.wav", late, RATE)
    assert measure(tmp_path / "b.wav", [(9.3, 10.0)])["floor_pause"] > -20


# ------------------------------------------------------------------------------------------------ what is kept of one
def _swell(parts, duration):
    """Noise that changes its level: [(t0, t1, level)]."""
    x = 0.0005 * np.random.default_rng(3).standard_normal(int(duration * RATE))
    for a, b, level in parts:
        x[int(a * RATE) : int(b * RATE)] *= level / 0.0005
    return x.astype(np.float32)


def test_a_second_rise_too_late_in_it_is_seen_through():
    y = _swell([(10.0, 16.5, 0.1), (16.5, 40.0, 0.4)], 41.0)  # engines run, then it lifts off
    a, b = loud_moments.chosen(y, RATE, (9.7, 40.0), 8.0)
    assert (a, b) == pytest.approx((12.2, 20.5), abs=1.1)
    even = _swell([(10.0, 40.0, 0.2)], 41.0)
    assert loud_moments.chosen(even, RATE, (9.7, 40.0), 8.0)[0] == 9.7  # nothing new in it: from where it starts


def test_what_is_kept_has_a_picture():
    y = _swell([(10.0, 40.0, 0.2)], 41.0)
    span = (9.7, 40.0)
    assert loud_moments.chosen(y, RATE, span, 8.0, [(15.0, 25.0)]) == pytest.approx((9.7, 15.0), abs=0.1)
    assert loud_moments.chosen(y, RATE, span, 8.0, [(9.0, 25.0)])[0] == pytest.approx(25.0, abs=0.1)
    assert loud_moments.chosen(y, RATE, span, 8.0, [(9.0, 41.0)])[0] == 9.7  # all of it is black: the sound alone counts
    words = _words((1.0, 9.0))
    y[RATE : 9 * RATE] = 0.02
    (m,) = loud_moments.moments(y, RATE, words, 8.0, lambda a, b: [(15.0, 15.8), (15.9, 25.0)])
    assert [why for *_, why in m.rest] == [loud_moments.BLACK, loud_moments.MORE]
    (fades,) = loud_moments.moments(y, RATE, words, 8.0, lambda a, b: [(13.0, 13.8), (14.6, 15.2)])
    assert fades.kept[0] < 13.0 and fades.kept[1] > 16.0  # two short fades in the footage stay in it
    assert m.rest[0][:2] == (15.0, 25.0) and m.rest[1][:2] == pytest.approx((25.0, 40.0), abs=0.1)


def test_a_black_picture_is_found_in_a_file(tmp_path):
    import subprocess

    from rushes.media import black_runs

    clip = tmp_path / "clip.mp4"
    dark = "drawbox=color=black:t=fill:enable='between(t,2,3.95)+between(t,5,5.35)'"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x90:r=20:d=8", "-vf", dark, "-y", clip], check=True
    )
    want = [2.0, 4.0, 5.0, 5.4]
    assert [t for run in black_runs(clip, 1.0, 7.0) for t in run] == pytest.approx(want, abs=0.12)
    assert black_runs(clip, 6.0, 8.0) == [] and black_runs(tmp_path / "none.mp4", 0.0, 1.0) == []


# ------------------------------------------------------------------------------------------------ the storyboard
LOUD_CASES = {
    "a countdown, then the action": (COUNT[:3], [(14.0, 33.0)]),
    "the action first": (COUNT[3:], [(3.0, 9.0)]),
    "between the words": (COUNT, [(18.0, 23.0)]),
    "music under the speech": ([(w, a, b) for w, a, b in COUNT], [(0.0, 34.0)]),
    "music as loud as the voice": (COUNT, []),
}


def _storyboard(tmp_path, spec, loud, duration=34.0, kind="sound", supplied=None, **settings):
    """The storyboard by rules of a take of made-up words and sound, through the light read's own measuring."""
    import soundfile as sf

    from rushes.storyboard import read

    from .storyboard_look import profile, row, shot

    folder = tmp_path / "look"
    folder.mkdir()
    words = [{"w": w, "t0": a, "t1": b, "i": i} for i, (w, a, b) in enumerate(spec)]
    if supplied:
        side = tmp_path / "transcript.json"
        side.write_text(json.dumps(words), encoding="utf-8")
        file = {"path": str(tmp_path / "take.wav"), "sidecar": side, "dir": str(folder), "duration": duration}
        for name in ("voice24.wav", "heard16.wav"):
            (folder / name).write_bytes(supplied.w("voice.wav").read_bytes())
        got = read.hear_words(file, supplied, 1)
        words = [dict(w, i=i) for i, w in enumerate(got["words"])]
    else:
        y = _noise(loud, duration, [(a, b) for _, a, b in spec])
        for name in ("voice24.wav", "heard16.wav"):
            sf.write(folder / name, y, RATE)
    talk = row("take.mp4", "talk" if spec else "footage", words, [shot(0.0, duration, 0.0)], duration, dir=str(folder), kind=kind)
    talk["loud"] = read.loud_parts(talk, settings.get("cut.loud_max_s", 8.0))
    look, prof = {"files": [talk], "library": []}, profile(**settings)
    units = board.units_of(look, prof)
    return board.lay_out(look, units, propose.rules_plan(look, units, prof), prof)


@pytest.mark.parametrize("case", list(LOUD_CASES))
def test_the_storyboard_plays_the_loud_moments_the_cut_keeps(tmp_path, case):
    spec, loud = LOUD_CASES[case]
    (tmp_path / "cut").mkdir()
    _, edl = _cut(tmp_path / "cut", loud, spec=spec)
    doc = _storyboard(tmp_path, spec, loud)
    silent = [b for b in doc["beats"] if not b["heard"]["text"]]
    kept = [(p["src0"], p["src1"]) for p in _silent(edl)]
    assert len(kept) == len(silent) == (0 if case.startswith("music") else 1)
    for b, (a, z) in zip(silent, kept):
        assert (b["at"]["t0"], b["at"]["t1"]) == pytest.approx((a, z), abs=0.1)
        assert b["seen"]["kind"] == "scene" and "speaker" not in board.seen_text(b["seen"])
        assert b["title"] == "The loud moment" and b["why"].startswith("Something much louder than the voice")
        assert b["plays"]["s"] == pytest.approx(z - a, abs=0.1)
    rest = [(b["at"]["t0"], b["at"]["t1"], b["why"]) for b in doc["left_out"] if not b["heard"]["text"]]
    listed = [(r["src0"], r["src1"], r["why"]) for r in edl.get("left_out", [])]
    assert [r[2] for r in rest] == [r[2] for r in listed]
    assert [t for r in rest for t in r[:2]] == pytest.approx([t for r in listed for t in r[:2]], abs=0.1)
    order = [b["at"]["t0"] for b in doc["beats"]]
    assert order == sorted(order)


def test_the_rest_of_a_long_moment_can_be_brought_back(tmp_path):
    from rushes.storyboard import edits

    doc = _storyboard(tmp_path, COUNT[:3], [(14.0, 33.0)])
    (rest,) = [b for b in doc["left_out"] if not b["heard"]["text"]]
    assert rest["why"] == loud_moments.MORE and rest["title"] == "The loud moment" and rest["s"] > 10
    said = edits.words_of(doc, {})
    parts = edits.resolve(doc, said, {f"beats/{rest['id']}/keep": {"keep": True}})["parts"]
    assert [p["keep"] for p in parts] == [True] * len(parts) and parts[-1]["id"] == rest["id"]


def test_a_recording_of_nothing_but_loud_action_shows_it(tmp_path):
    doc = _storyboard(tmp_path, [], [(22.0, 27.0)], kind="video", **{"cut.target_s": 6.0})
    assert any(b["at"]["t0"] <= 22.5 and b["at"]["t1"] >= 25.0 for b in doc["beats"])


def test_a_loud_moment_between_lines_left_out_is_left_out_with_them():
    from .storyboard_look import profile, row, shot

    words = [{"w": w, "t0": a, "t1": b, "i": i} for i, (w, a, b) in enumerate(COUNT)]
    talk = row("take.mp4", "talk", words, [shot(0.0, 34.0, 0.0)], 34.0, loud=[{"kept": [17.7, 23.0], "rest": []}])
    look, prof = {"files": [talk], "library": []}, profile()
    units = board.units_of(look, prof)
    assert [u["flag"] for u in units if u.get("loud")] == [None]
    said = [u | {"flag": "retake"} for u in units if u["text"]]
    (gone,) = board._loud(talk, said)
    assert board.FLAG_WHY[gone["flag"]] == loud_moments.AROUND_OUT


@pytest.mark.parametrize("prohibit", [None, {2}], ids=["", "next to something private"])
def test_an_approved_loud_part_is_built_like_one_of_the_cut(tmp_path, prohibit):
    """Its sound counts as loud everywhere after the cut, and a privacy hit beside it takes it out here too."""
    import soundfile as sf

    from rushes.artifacts import read_artifact
    from rushes.storyboard import bind, pins

    from .test_storyboard_bind import approved, part

    spec, loud = COUNT[:3], [(12.4, 33.0)]
    ctx = _cut_ctx(tmp_path, spec, [], 34.0)
    sf.write(ctx.w("voice.wav"), _noise(loud, 34.0, [(a, b) for _, a, b in spec]), RATE)
    (moment,) = loud_moments.moments(_noise(loud, 34.0, [(a, b) for _, a, b in spec]), RATE, _words(*[w[1:] for w in spec]), 8.0,
                                     lambda a, b: [])  # fmt: skip
    doc = approved([part(1, 1.0, 1.6), part(2, 11.0, 11.6), part(3, *moment.kept)], spec)
    words, ing = read_artifact(ctx.w("words.json"), "words"), read_artifact(ctx.w("ingest.json"), "ingest")
    pins.write(ctx.work, bind.pins_of(doc, bind.fit(doc, words, ing)))
    edl = build_edl(ctx, prohibit=prohibit)
    row = read_artifact(ctx.work / "followed" / "cut.json", "followed")["rows"][-1]
    if prohibit:
        assert not _silent(edl) and row["state"] == "not_possible" and "private" in row["why"]
        return
    assert [bool(p.get("loud")) for p in edl["pieces"]] == [False, False, True] and row["state"] == "followed"
    assert (edl["pieces"][-1]["src0"], edl["pieces"][-1]["src1"]) == pytest.approx(moment.kept, abs=0.25)
    assert not edl.get("fade_out_s")
