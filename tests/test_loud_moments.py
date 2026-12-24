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
from rushes.storyboard.board import _loud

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
    assert edl["tail_pad_s"] == 0 and edl["fade_out_s"] > 0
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


def test_a_storyboard_says_what_it_does_not_play():
    files = [{"name": "take.mp4", "loud": [[30.0, 42.0]]}, {"name": "b.mp4"}]
    talk = {"at": {"file": "take.mp4", "t0": 25.0, "t1": 45.0}, "heard": {"text": "Ten."}}
    (line,) = _loud(files, [talk])
    assert line.startswith("take.mp4 at 0:30: something much louder than the voice happens for 12 s")
    assert _loud(files, [talk | {"heard": {"text": ""}}]) == []
