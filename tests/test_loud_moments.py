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


def test_words_made_up_over_the_noise_do_not_hide_it(tmp_path, monkeypatch):
    """A recogniser writes words over an engine: they are neither the voice's level nor the end of the moment."""
    import soundfile as sf

    spec = [*COUNT[:3], *((w, 20.0 + 0.5 * k, 20.4 + 0.5 * k) for k, w in enumerate(["we", "use", "the", "data."] * 4))]
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda _path: [(a, b) for _, a, b in COUNT[:3]])
    ctx = _cut_ctx(tmp_path, spec, [], 34.0)
    sf.write(ctx.w("voice.wav"), _noise([(14.0, 33.0)], 34.0, [(a, b) for _, a, b in COUNT[:3]]), RATE)
    edl = build_edl(ctx)
    first = next(p for p in edl["pieces"] if p.get("loud"))
    assert first["src0"] == pytest.approx(13.7, abs=0.1)


def _said(text, t0=20.0, step=0.5, length=0.4):
    return [(w, t0 + step * k, t0 + step * k + length) for k, w in enumerate(text.split())]


# What the recogniser really wrote over nothing but noise: its own primer (rushes.primers), again and again.
MADE_UP = {
    "no length": _said("So, uh, we use the, uh, data, and, uh, it's basically, uh, the same.", step=0.3, length=0.02),
    "over and over": _said("we use the data. " * 4),
    "a long piece of it": _said("Today we're here, and I'll show you what we do."),
}
NO_VOICE = "no voice can be heard"


def _with_made_up(
    tmp_path, monkeypatch, extra, *, heard=COUNT[:3], loud=((14.0, 33.0),), edits=None, count=COUNT[:3], **settings
):
    """The countdown and ``extra`` words over a loud stretch, with a detector that hears a voice only under ``heard``
    (None: there is no detector)."""
    import soundfile as sf

    spec = [*count, *extra]
    spans = None if heard is None else [(a, b) for _, a, b in heard]
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda _path: spans)
    ctx = _cut_ctx(tmp_path, spec, [], 34.0, edits=edits)
    ctx.profile.values["cut.end_complete_within_s"] = 0.0  # the words are the last ones: how an edit ends is not asked here
    ctx.profile.values.update(settings)
    sf.write(ctx.w("voice.wav"), _noise(list(loud), 34.0, [(a, b) for _, a, b in count]), RATE)
    return ctx, build_edl(ctx)


SHORT_COUNT = [("Three.", 1.0, 1.35), ("Two.", 6.0, 6.35), ("One.", 11.0, 11.35)]  # 1.05 s of voice in all


@pytest.mark.parametrize("count", [COUNT[:3], SHORT_COUNT], ids=["countdown", "short countdown"])
@pytest.mark.parametrize("kind", list(MADE_UP))
def test_with_and_without_the_storyboard_the_same_loud_moment_plays(tmp_path, monkeypatch, kind, count):
    """#1019: words made up over the engines were played as sentences, so the edit without a storyboard had more of it."""
    from rushes.stages.captions import caption_stream

    ctx, edl = _with_made_up(tmp_path, monkeypatch, MADE_UP[kind], count=count, heard=count)
    doc = _storyboard(tmp_path, count, [(14.0, 33.0)])  # its own read leaves such words out (storyboard/read.py)
    (part,) = [b["at"] for b in doc["beats"] if not b["heard"]["text"]]
    after = [(p["src0"], p["src1"]) for p in edl["pieces"] if p["src1"] > 13.0]
    assert after == [pytest.approx((part["t0"], part["t1"]), abs=0.1)]
    words = json.loads(ctx.w("words.json").read_text(encoding="utf-8"))["words"]
    assert [w[2] for w in caption_stream(words, edl, [])[0]] == ["Three.", "Two.", "One."]
    rows = [r for r in _pack(ctx, edl)["removed"] if "sid" in r]
    assert rows and all(r["reasons"] == ["no_voice"] for r in rows)


def test_action_with_made_up_words_only_is_cut_by_its_sound(tmp_path, monkeypatch):
    """The detector ran and heard nobody at all: that is not the same as having no detector. It is a take without words."""
    from rushes.stages.captions import caption_stream

    for k, words in enumerate(MADE_UP.values()):
        (tmp_path / str(k)).mkdir()
        ctx, edl = _with_made_up(tmp_path / str(k), monkeypatch, words, count=[], heard=[])
        assert edl["engine"] == "silence" and edl["kept_sentences"] == []
        assert edl["pieces"][0]["src0"] == pytest.approx(14.0, abs=0.5) and all(not p["sids"] for p in edl["pieces"])
        said = json.loads(ctx.w("words.json").read_text(encoding="utf-8"))["words"]
        assert caption_stream(said, edl, [])[0] == []
        assert {r for x in _pack(ctx, edl)["removed"] for r in x["reasons"]} == {"no_voice"}


def test_a_countdown_the_detector_misses_too_is_still_the_voice(tmp_path, monkeypatch):
    _, edl = _with_made_up(tmp_path, monkeypatch, MADE_UP["over and over"], heard=[])
    assert edl["kept_sentences"] == [0, 1, 2] and edl["cut_sentences"] == [3, 4, 5, 6]


def test_without_a_detector_nothing_is_left_out(tmp_path, monkeypatch):
    """The hint written back is still listed: that needs no detector."""
    _, edl = _with_made_up(tmp_path, monkeypatch, MADE_UP["over and over"], heard=None)
    assert edl["cut_sentences"] == [] and [u["sid"] for u in edl["unsure"]] == [3, 4, 5, 6]
    (tmp_path / "real").mkdir()
    _, edl = _with_made_up(tmp_path / "real", monkeypatch, REAL["a chant"], heard=None)
    assert edl["cut_sentences"] == [] and "unsure" not in edl


def _refrain(*lines):
    out, t = [], 15.0
    for line in lines:
        out += _said(line, t, 0.35, 0.3)
        t = out[-1][2] + 0.4
    return out


REAL = {  # said by a person, and missed by the detector over the engine
    "once": _said("There it goes right over the tower now."),
    "a chant": _refrain(*["We want more music."] * 3),
    "a long chant": _refrain(*["We want more music."] * 8),
    "a German chant": _refrain(*["Wir wollen mehr Musik."] * 4),
    "short shouts": _refrain("Go, go, go!", "Let's go team!", "Let's go team!", "Let's go team!"),
    "a refrain with lines between": _refrain(
        "Hold the line.", "Watch the pressure.", "Hold the line.", "Check the valve.", "Hold the line."
    ),
    "rough times": _said("The door on the left side has just come off completely.", step=0.3, length=0.02),
    "a chant with rough times": _said("We want more music. " * 4, step=0.3, length=0.02),
    "a few words of the primer": _refrain("Hello, and welcome.", "Today we're here at the launch."),
    "a phrase of the primer said three times": _refrain(*["We use the data."] * 3),
    "the primer with other lines between": _refrain(
        "We use the data.", "Watch the valve.", "We use the data.", "Hold it.", "We use the data.", "Now.", "We use the data."
    ),
}


@pytest.mark.parametrize("case", list(REAL))
def test_real_words_over_loud_sound_stay_and_are_listed(tmp_path, monkeypatch, case):
    ctx, edl = _with_made_up(tmp_path, monkeypatch, REAL[case])
    assert edl["cut_sentences"] == []
    sents = json.loads(ctx.w("sentences.json").read_text(encoding="utf-8"))["sentences"]
    assert [u["sid"] for u in edl["unsure"]] == [s["id"] for s in sents if s["t0"] > 13.0]
    (note,) = [w for w in edl["warnings"] if NO_VOICE in w]
    assert note.startswith("review sentence") and "(kept" in note


def test_a_real_sentence_beside_made_up_ones_stays(tmp_path, monkeypatch):
    """It is judged by its own words: made-up ones around it say nothing about it."""
    door = _said("The door is off.", 26.5, 0.4, 0.3)
    _, edl = _with_made_up(tmp_path, monkeypatch, [*MADE_UP["no length"], *door])
    assert 3 in edl["cut_sentences"] and 4 in edl["kept_sentences"] and [u["sid"] for u in edl["unsure"]] == [4]


def test_quiet_speech_and_words_a_person_keeps_are_never_made_up(tmp_path, monkeypatch):
    for name in ("quiet", "kept", "heard"):
        (tmp_path / name).mkdir()
    short = MADE_UP["no length"]
    _, quiet = _with_made_up(tmp_path / "quiet", monkeypatch, short, loud=())  # nothing loud there: a voice far away
    assert 3 in quiet["kept_sentences"]
    _, kept = _with_made_up(tmp_path / "kept", monkeypatch, short, edits={"schema": "rushes.edits/2", "keep": [3]})
    assert 3 in kept["kept_sentences"] and "unsure" not in kept  # they decided
    _, heard = _with_made_up(tmp_path / "heard", monkeypatch, short, heard=[*COUNT[:3], ("", 21.0, 21.5)])
    assert 3 in heard["kept_sentences"]


def test_a_transcript_the_person_brought_is_never_doubted(tmp_path, monkeypatch):
    import soundfile as sf

    ctx, _ = _with_made_up(tmp_path, monkeypatch, MADE_UP["over and over"])
    said = {"schema": "rushes.transcribe/1", "engine": "sidecar", "timing": "sidecar"}
    ctx.w("transcribe.json").write_text(json.dumps(said), encoding="utf-8")
    assert sf.info(ctx.w("voice.wav")).duration > 30
    edl = build_edl(ctx)
    assert edl["cut_sentences"] == [] and "unsure" not in edl


def test_a_doubtful_sentence_goes_with_one_no(tmp_path, monkeypatch):
    """Listed for the person to decide: a "no" in Review takes out that sentence and nothing else."""
    ctx, edl = _with_made_up(tmp_path, monkeypatch, REAL["a chant"])
    pack = _pack(ctx, edl)
    rows = pack["unsure"]
    assert [r["text"] for r in rows] == ["We want more music."] * 3 and pack["counts"]["unsure"] == 3
    assert all(r["out1"] > r["out0"] and r["reason"] for r in rows)
    no = {"schema": "rushes.feedback/1", "decisions": [{"id": rows[1]["id"], "action": "reject"}]}
    assert fb.apply(pack, no, {})["edits"]["cut"] == [rows[1]["sid"]]
    yes = {"schema": "rushes.feedback/1", "decisions": [{"id": rows[1]["id"], "action": "approve"}]}
    assert not fb.apply(pack, yes, {})["edits"].get("cut")
    edits = {"schema": "rushes.edits/2", "cut": [rows[1]["sid"]]}
    (tmp_path / "again").mkdir()
    _, after = _with_made_up(tmp_path / "again", monkeypatch, REAL["a chant"], edits=edits)
    assert after["cut_sentences"] == [rows[1]["sid"]] and [u["sid"] for u in after["unsure"]] == [rows[0]["sid"], rows[2]["sid"]]


def test_a_sentence_that_is_cut_is_not_listed_as_kept(tmp_path, monkeypatch):
    """Its words were not aligned either: it was called "dropped" and "kept" at once."""
    import soundfile as sf

    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda _path: [(a, b) for _, a, b in COUNT[:3]])
    ctx = _cut_ctx(tmp_path, [*COUNT[:3], *MADE_UP["over and over"]], [], 34.0, aligned=False)
    ctx.profile.values["cut.end_complete_within_s"] = 0.0
    sf.write(ctx.w("voice.wav"), _noise([(14.0, 33.0)], 34.0, [(a, b) for _, a, b in COUNT[:3]]), RATE)
    monkeypatch.setattr("rushes.edges.silent_sentences", lambda *a, **k: ([], [3, 4, 5, 6]))
    edl = build_edl(ctx)
    assert {3, 4, 5, 6} <= set(edl["cut_sentences"])
    assert not [w for w in edl["warnings"] if w.startswith("review sentence")]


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


def _storyboard(tmp_path, spec, loud, duration=34.0, kind="sound", **settings):
    """The storyboard by rules of a take of made-up words and sound, through the light read's own measuring."""
    import soundfile as sf

    from rushes.storyboard import read

    from .storyboard_look import profile, row, shot

    folder = tmp_path / "look"
    folder.mkdir()
    y = _noise(loud, duration, [(a, b) for _, a, b in spec])
    for name in ("voice24.wav", "voice16.wav"):
        sf.write(folder / name, y, RATE)
    words = [{"w": w, "t0": a, "t1": b, "i": i} for i, (w, a, b) in enumerate(spec)]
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


# ------------------------------------------------------------------------------------------------ what a removal may not do
def test_no_real_words_go_with_the_made_up_ones(tmp_path, monkeypatch):
    """Taking made-up words out neither makes the countdown an unfinished ending nor a word after them a leftover."""
    count = [*_said("Here we go now.", 1.0, 0.5, 0.4), *_said("Five, four, three, two, one,", 5.0, 0.6, 0.4)]
    _, edl = _with_made_up(
        tmp_path, monkeypatch, MADE_UP["over and over"], count=count, heard=count, **{"cut.end_complete_within_s": 15.0}
    )
    assert edl["kept_sentences"] == [0, 1] and edl["cut_sentences"] == [2, 3, 4, 5]
    assert any(p.get("loud") for p in edl["pieces"])
    for k, word in enumerate(("liftoff.", "So.")):
        (tmp_path / str(k)).mkdir()
        hint = _said("So, uh, we use the, uh, data, and, uh, it's basically, uh, the same", 15.0, 0.3, 0.02)
        after = [(word, 21.0, 21.6)]
        _, edl = _with_made_up(tmp_path / str(k), monkeypatch, [*hint, *after], heard=[*COUNT[:3], *after], loud=((14.0, 20.0),))
        assert edl["cut_sentences"] == [3] and 4 in edl["kept_sentences"], word


def test_lines_far_apart_do_not_count_together(tmp_path, monkeypatch):
    lines = [w for k in range(4) for w in _said("We use the data.", 14.5 + 5 * k, 0.4, 0.3)]
    loud = [(14.0 + 5 * k, 16.5 + 5 * k) for k in range(4)]
    _, edl = _with_made_up(tmp_path, monkeypatch, lines, loud=loud)
    assert edl["cut_sentences"] == [] and [u["sid"] for u in edl["unsure"]] == [3, 4, 5, 6]


def test_the_hint_over_a_quiet_room_stays_when_nobody_is_heard(tmp_path, monkeypatch):
    """A far voice may say it: it is no word over something loud."""
    for name, loud in (("noise elsewhere", ((14.0, 33.0),)), ("no noise", ())):
        (tmp_path / name).mkdir()
        words = _said("Today we're here, and I'll show you what we do.", 2.0)
        _, edl = _with_made_up(tmp_path / name, monkeypatch, words, count=[], heard=[], loud=loud)
        assert edl["engine"] == "words" and edl["kept_sentences"] == [0], name
        assert [u["sid"] for u in edl["unsure"]] == [0], name


def test_a_no_can_be_saved(tmp_path, monkeypatch):
    from rushes.artifacts import write_artifact

    ctx, edl = _with_made_up(tmp_path, monkeypatch, REAL["a chant"])
    row = _pack(ctx, edl)["unsure"][0]
    doc = {"schema": "rushes.feedback/1", "decisions": [{"id": row["id"], "rev": row["rev"], "action": "reject"}], "notes": []}
    write_artifact(tmp_path / "feedback.json", "feedback", doc)
    assert fb.load(tmp_path)["decisions"][0]["id"] == row["id"]


@pytest.mark.parametrize("heard", [SHORT_COUNT, []], ids=["a little voice", "nobody"])
def test_real_words_after_a_short_countdown_are_listed_too(tmp_path, monkeypatch, heard):
    _, edl = _with_made_up(tmp_path, monkeypatch, REAL["a chant"], count=SHORT_COUNT, heard=heard)
    assert edl["cut_sentences"] == [] and [u["sid"] for u in edl["unsure"]] == [3, 4, 5]


def test_half_a_second_of_voice_in_the_whole_take_counts(tmp_path, monkeypatch):
    """The only voice there is lies under the sentence: it stays."""
    _, edl = _with_made_up(tmp_path, monkeypatch, MADE_UP["no length"], heard=[("", 21.0, 21.5)])
    assert edl["cut_sentences"] == [] and 3 in [u["sid"] for u in edl["unsure"]]


def test_a_countdown_stays_when_a_broken_off_line_follows_the_made_up_words(tmp_path, monkeypatch):
    count = [*_said("Here we go now.", 6.0, 0.5, 0.4), *_said("Five, four, three, two, one,", 9.0, 0.5, 0.4)]
    after = _said("And now we", 20.0, 0.5, 0.4)
    _, edl = _with_made_up(
        tmp_path, monkeypatch, [*_said("we use the data. " * 4, 14.6, 0.25, 0.2), *after],
        count=count, heard=[*count, *after], loud=((14.0, 19.4),), **{"cut.end_complete_within_s": 15.0},
    )  # fmt: skip
    assert edl["kept_sentences"] == [0, 1] and edl["cut_sentences"] == [2, 3, 4, 5, 6]
    assert any(p.get("loud") for p in edl["pieces"])


def test_words_of_a_take_with_no_voice_in_it_are_all_listed(tmp_path, monkeypatch):
    _, edl = _with_made_up(tmp_path, monkeypatch, REAL["a chant"], count=[], heard=[])
    assert edl["cut_sentences"] == [] and [u["sid"] for u in edl["unsure"]] == [0, 1, 2]


# ------------------------------------------------------------------------------------------------ what a person takes out
def _played(edl, a, b):
    """Seconds of ``a``..``b`` (take time) that the edit plays."""
    return sum(max(0.0, min(b, p["src1"]) - max(a, p["src0"])) for p in edl["pieces"])


def _sentences(ctx):
    return json.loads(ctx.w("sentences.json").read_text(encoding="utf-8"))["sentences"]


def _before_and_after(tmp_path, monkeypatch, extra, out, field="cut", **kw):
    """The edit, and the one after a person took ``out`` of it."""
    for name in ("before", "after"):
        (tmp_path / name).mkdir()
    edits = {"schema": "rushes.edits/2", field: out}
    _, before = _with_made_up(tmp_path / "before", monkeypatch, extra, **kw)
    ctx, after = _with_made_up(tmp_path / "after", monkeypatch, extra, edits=edits, **kw)
    return ctx, before, after


LINE = _said("Call the number on the door now.", 16.0, 0.33, 0.3)  # 16.0 to 18.28 s, over the engine
LONG_COUNT = [("Three", 1.0, 1.9), ("two", 6.0, 6.9), ("one.", 11.0, 11.9)]


@pytest.mark.parametrize("heard", ["all", "nobody", "no detector"])
@pytest.mark.parametrize("count", [SHORT_COUNT, LONG_COUNT], ids=["a little voice", "more voice"])
def test_a_sentence_a_person_takes_out_is_not_heard(tmp_path, monkeypatch, count, heard):
    spans = {"all": count, "nobody": [], "no detector": None}[heard]
    sid = len({w[0] for w in count if w[0].endswith(".")})
    ctx, before, after = _before_and_after(tmp_path, monkeypatch, LINE, [sid], count=count, heard=spans)
    assert _played(before, 16.0, 18.28) == pytest.approx(2.28, abs=0.05)
    assert _played(after, 16.0, 18.28) == 0 and after["cut_sentences"] == [sid]
    assert any(p.get("loud") for p in after["pieces"]) or heard == "no detector"
    assert _played(after, 0.0, 12.0) == pytest.approx(_played(before, 0.0, 12.0), abs=0.3)
    assert after["runtime"] < before["runtime"]


def test_a_long_wait_inside_a_sentence_that_is_out_goes_with_it(tmp_path, monkeypatch):
    line = [*_said("Call the number", 15.0, 0.33, 0.3), *_said("on the door.", 18.0, 0.33, 0.3)]
    ctx, _, after = _before_and_after(tmp_path, monkeypatch, line, [3])
    s = _sentences(ctx)[3]
    assert (s["t0"], s["t1"]) == (15.0, pytest.approx(18.96))
    assert _played(after, 15.0, 18.96) == 0


def test_a_soft_line_in_a_quiet_room_does_not_bring_a_loud_one_back(tmp_path, monkeypatch):
    """The detector hears nobody: against the soft line the louder ones look like loud moments without words."""
    count = _said("So this is the soft line here.", 1.0, 0.5, 0.4)
    loud = _said("My number is on the door outside.", 14.5, 0.5, 0.4)
    ctx, before, after = _before_and_after(
        tmp_path, monkeypatch, loud, [1], count=count, heard=[], loud=((14.0, 18.5), (25.0, 30.0))
    )
    assert _played(before, 14.5, 17.9) > 3.3
    assert _played(after, 14.5, 17.9) == 0 and after["kept_sentences"] == [0]
    assert _played(after, 26.0, 30.0) > 3.5


@pytest.mark.parametrize("n", [1, 3])
def test_words_a_person_takes_out_at_the_end_are_not_heard(tmp_path, monkeypatch, n):
    """The last words of the video: the sentence then ends before them, and the engine under them is still loud."""
    refs = [f"word:main:{round(a * 1000)}-{round(b * 1000)}" for _, a, b in LINE[-n:]]
    _, before, after = _before_and_after(
        tmp_path, monkeypatch, LINE, refs, field="cut_words", count=SHORT_COUNT, heard=SHORT_COUNT
    )
    a, b = LINE[-n][1], LINE[-1][2]
    assert _played(before, a, b) > 0.25
    assert _played(after, a, b) == 0
    assert _played(after, 16.0, LINE[-n - 1][2]) > 0.9


def test_a_whole_line_taken_out_by_its_words_is_not_heard(tmp_path, monkeypatch):
    refs = [f"word:main:{round(a * 1000)}-{round(b * 1000)}" for _, a, b in LINE]
    _, _, after = _before_and_after(tmp_path, monkeypatch, LINE, refs, field="cut_words")
    assert _played(after, 16.0, 18.28) == 0


def test_a_private_line_a_person_takes_out_ends_the_scan(tmp_path, monkeypatch):
    """The scan stops the run and asks for the cut: after it nothing private may be left to find."""
    from rushes.stages.scan import transcript_hits

    private = {"scan.enabled": True, "scan.words": ["number"], "scan.on_hit": "fail"}
    ctx, before, after = _before_and_after(tmp_path, monkeypatch, LINE, [3], count=SHORT_COUNT, heard=SHORT_COUNT, **private)
    (hit,) = transcript_hits(ctx, _sentences(ctx))
    assert hit in before["kept_sentences"] and _played(after, 16.0, 18.28) == 0


def test_a_no_leaves_the_launch_and_everything_else_as_it_was(tmp_path, monkeypatch):
    thanks = _said("Thanks for watching.", 12.6, 0.35, 0.3)
    ctx, before, after = _before_and_after(tmp_path, monkeypatch, thanks, [3])
    row = lambda e: [(p["src0"], p["src1"]) for p in e["pieces"] if not 12.0 < p["src0"] < 13.5]  # noqa: E731
    assert [u["sid"] for u in before["unsure"]] == [3]
    assert _played(after, 14.0, 21.0) == pytest.approx(_played(before, 14.0, 21.0)) == pytest.approx(7.0, abs=0.1)
    assert _played(after, 12.6, 13.6) == 0 and "left_out" in after and after["left_out"] == before["left_out"]
    assert len(row(after)) == len(row(before))
    assert after["kept_sentences"] == [0, 1, 2]


def test_a_no_does_not_make_the_countdown_an_unfinished_ending(tmp_path, monkeypatch):
    count = [*_said("Here we go now.", 1.0, 0.5, 0.4), *_said("Five, four, three, two, one,", 5.0, 0.6, 0.4)]
    line = _said("Thanks for watching.", 20.0, 0.35, 0.3)
    _, before, after = _before_and_after(
        tmp_path, monkeypatch, line, [2], count=count, heard=count, **{"cut.end_complete_within_s": 15.0}
    )
    assert before["kept_sentences"] == [0, 1, 2] and after["kept_sentences"] == [0, 1]
    assert any(p.get("loud") for p in after["pieces"])


@pytest.mark.parametrize("word", ["So.", "Uh.", "up"], ids=["a filler", "a sound", "the last word again"])
def test_a_no_does_not_make_a_short_word_a_leftover(tmp_path, monkeypatch, word):
    """Beside a sentence that is cut such a word goes too; beside one that nobody said it stays."""
    line, after_it = _said("We are going up.", 20.0, 0.35, 0.3), [(word, 27.0, 27.4)]
    _, before, after = _before_and_after(
        tmp_path, monkeypatch, [*line, *after_it], [3], heard=[*COUNT[:3], *after_it], loud=((14.0, 26.0),)
    )
    assert before["kept_sentences"] == [0, 1, 2, 3, 4] and after["kept_sentences"] == [0, 1, 2, 4]


@pytest.mark.parametrize(
    "line",
    ["Thanks for watching. Please subscribe now.", "Thanks for watching. Thanks for watching.", "Thanks for watching."],
)
@pytest.mark.parametrize("heard", [[], None], ids=["nobody", "no detector"])
def test_no_to_every_question_does_not_stop_the_run(tmp_path, monkeypatch, line, heard):
    words = _said(line if heard is not None else "we use the data. " * 4, 16.0, 0.4, 0.3)
    ctx0, before = None, None
    (tmp_path / "ask").mkdir()
    ctx0, before = _with_made_up(tmp_path / "ask", monkeypatch, words, count=[], heard=heard)
    asked = [u["sid"] for u in before["unsure"]]
    assert asked == [s["id"] for s in _sentences(ctx0)]
    (tmp_path / "no").mkdir()
    ctx, edl = _with_made_up(
        tmp_path / "no", monkeypatch, words, count=[], heard=heard, edits={"schema": "rushes.edits/2", "cut": asked}
    )
    assert edl["engine"] == "silence" and edl["kept_sentences"] == [] and "unsure" not in edl
    assert _played(edl, 14.0, 33.0) > 12.0
    assert all(_played(edl, s["t0"], s["t1"]) == 0 for s in _sentences(ctx))
    rows = {r["sid"]: r["reasons"] for r in _pack(ctx, edl)["removed"] if "sid" in r}
    assert sorted(rows) == asked


def test_no_to_the_last_question_when_the_cut_took_the_other_line_itself(tmp_path, monkeypatch):
    """A line that comes twice: the cut takes the first one, and only the other is asked about."""
    from rushes.artifacts import write_artifact

    words = _said("Thanks for watching. Thanks for watching.", 16.0, 0.4, 0.3)
    edits = {"schema": "rushes.edits/2", "cut": [1]}
    ctx, _ = _with_made_up(tmp_path, monkeypatch, words, count=[], heard=[])
    write_artifact(ctx.w("flags.json"), "flags", {"flags": {"0": ["retake"]}})
    assert [u["sid"] for u in build_edl(ctx)["unsure"]] == [1]
    (tmp_path / "edits.json").write_text(json.dumps(edits), encoding="utf-8")
    edl = build_edl(ctx)
    assert edl["engine"] == "silence" and edl["kept_sentences"] == []
    assert _played(edl, 16.0, 17.1) == _played(edl, 17.2, 18.3) == 0 and _played(edl, 19.0, 33.0) > 13


def test_the_no_of_a_line_beside_one_the_cut_took_keeps_the_launch(tmp_path, monkeypatch):
    from rushes.artifacts import write_artifact

    words = _said("Thanks for watching. Thanks for watching.", 11.9, 0.3, 0.25)
    ctx, _ = _with_made_up(tmp_path, monkeypatch, words)
    write_artifact(ctx.w("flags.json"), "flags", {"flags": {"3": ["retake"]}})
    before = build_edl(ctx)
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [4]}), encoding="utf-8")
    after = build_edl(ctx)
    assert _played(before, 14.0, 21.0) == pytest.approx(_played(after, 14.0, 21.0)) == pytest.approx(7.0, abs=0.1)


def test_the_loud_lines_of_a_take_with_a_softer_one_are_played_once(tmp_path, monkeypatch):
    """Nobody is heard, and one line is softer: it is the voice, and what is over the noise is asked about."""
    soft = _said("So this is the soft line here.", 1.0, 0.5, 0.4)
    _, edl = _with_made_up(tmp_path, monkeypatch, REAL["once"], count=soft, heard=[])
    assert edl["kept_sentences"] == [0, 1] and [u["sid"] for u in edl["unsure"]] == [1]
    assert any(p.get("loud") for p in edl["pieces"])  # the engine is a loud moment against that line
    assert _played(edl, 14.0, 20.0) == pytest.approx(6.0, abs=0.2)


def test_an_approved_loud_part_does_not_play_a_line_that_is_out(tmp_path, monkeypatch):
    """The storyboard leaves words over an engine out of its text, and shows the stretch: a line a person cut stays out."""
    import soundfile as sf

    from rushes.artifacts import read_artifact
    from rushes.storyboard import bind, pins

    from .test_storyboard_bind import approved, part

    spec = [*COUNT[:3], *LINE]
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda _path: [(a, b) for _, a, b in COUNT[:3]])
    refs = [f"word:main:{round(a * 1000)}-{round(b * 1000)}" for _, a, b in LINE]
    for name, edits in {"asked": {}, "line": {"cut": [3]}, "words": {"cut_words": refs}}.items():
        (tmp_path / name).mkdir()
        ctx = _cut_ctx(tmp_path / name, spec, [], 34.0, edits={"schema": "rushes.edits/2", **edits})
        sf.write(ctx.w("voice.wav"), _noise([(14.0, 33.0)], 34.0, [(a, b) for _, a, b in COUNT[:3]]), RATE)
        doc = approved([part(1, 1.0, 1.6), part(2, 11.0, 11.6), part(3, 13.7, 21.7)], COUNT[:3])
        words, ing = read_artifact(ctx.w("words.json"), "words"), read_artifact(ctx.w("ingest.json"), "ingest")
        pins.write(ctx.work, bind.pins_of(doc, bind.fit(doc, words, ing)))
        edl = build_edl(ctx)
        row = read_artifact(ctx.work / "followed" / "cut.json", "followed")["rows"][-1]
        if name == "asked":
            assert _played(edl, 16.0, 18.28) == pytest.approx(2.28, abs=0.05), name
        else:
            assert _played(edl, 16.0, 18.28) == 0 and _played(edl, 14.0, 21.7) > 5, name
            assert row["state"] == "adjusted" and "changed by you" in row["why"], name


def _line(text, t0, step=0.5, length=0.45):
    return _said(text, t0, step, length)


def _heard_everywhere(monkeypatch, spans):
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda _path: spans)


@pytest.mark.parametrize("gap", [0.05, 0.16, 0.25, 0.4])
@pytest.mark.parametrize("heard", [[], None], ids=["nobody", "no detector"])
def test_the_last_word_does_not_ring_on_into_a_line_that_is_out(tmp_path, monkeypatch, gap, heard):
    """Over loud sound nobody can tell where the last word ends: it ends where the line begins that a person took out."""
    _heard_everywhere(monkeypatch, heard)
    first = _line("We are ready now.", 1.0)
    out = _line("Call five five five.", first[-1][2] + gap)
    _, before, after = _before_and_after(tmp_path, monkeypatch, [*first, *out], [1], count=[], heard=heard, loud=((1.5, 14.0),))
    assert before["kept_sentences"] == [0, 1] and after["kept_sentences"] == [0]
    assert _played(after, out[0][1], out[-1][2]) == 0
    assert _played(after, 1.0, first[-1][2]) == pytest.approx(1.95, abs=0.01)


def test_word_times_that_overlap_do_not_let_a_line_back_in(tmp_path, monkeypatch):
    first, last = _line("We are ready now.", 1.0), _line("And here we go.", 5.93)
    out = _line("Call five five five.", 3.99)
    out[-1] = ("five.", 5.49, 5.95)  # ends 0.02 s after the next sentence starts
    spec = [*first, *out, *last]
    for take_out, a, b in ((1, 3.99, 5.93), (2, 5.95, 7.8), (0, 1.0, 2.95)):
        (tmp_path / str(take_out)).mkdir()
        edits = {"schema": "rushes.edits/2", "cut": [take_out]}
        _, edl = _cut(tmp_path / str(take_out), [], spec=spec, duration=10.0, edits=edits, **{"cut.end_complete_within_s": 0.0})
        assert _played(edl, a, b) <= 1 / 30 + 1e-6, take_out  # a piece starts on the frame its first word begins in
        assert take_out in edl["cut_sentences"]


def test_a_part_put_back_does_not_bring_a_line_that_is_out(tmp_path, monkeypatch):
    """Its words have no length, so their own times cover nothing of it."""
    line = _said("Call five five five now.", 16.0, 0.5, 0.02)
    (tmp_path / "one").mkdir()
    edits = {"schema": "rushes.edits/2", "cut": [3], "keep_spans": ["main:15000-19500"]}
    _, edl = _with_made_up(tmp_path / "one", monkeypatch, line, edits=edits)
    assert _played(edl, 16.0, 18.02) == 0 and _played(edl, 18.2, 19.4) == pytest.approx(1.2, abs=0.05)


HINT = "So, uh, we use the, uh, data, and, uh, it's basically, uh, the same."


@pytest.mark.parametrize("line", [HINT, "Thanks for watching."], ids=["the hint", "nobody is heard"])
def test_a_no_to_the_last_line_leaves_the_line_before_it(tmp_path, monkeypatch, line):
    """No loud moment near: the hint in a quiet room, or a take in which nobody is heard."""
    first = [*_line("We are here.", 1.0), *_line("We want more music.", 4.2, 0.4, 0.35)]
    asked = _line(line, 5.9, 0.3, 0.25)
    heard = [("", 0.0, 34.0)] if "data" in line else []
    _heard_everywhere(monkeypatch, [(a, b) for _, a, b in heard])
    _, before, after = _before_and_after(
        tmp_path, monkeypatch, [], [2], count=[*first, *asked], heard=heard, loud=(), **{"cut.end_complete_within_s": 15.0}
    )
    assert 2 in [u["sid"] for u in before["unsure"]]
    assert before["kept_sentences"] == [0, 1, 2] and after["kept_sentences"] == [0, 1]
    assert after["edges"]["override"]  # the last check does not call the ending they asked for a mistake


def test_a_no_to_the_hint_in_a_quiet_room_keeps_the_short_word_beside_it(tmp_path, monkeypatch):
    spec = [*_line("We are here.", 1.0), *_line(HINT, 9.0, 0.3, 0.25), ("So.", 13.0, 13.4), *_line("Now we go up.", 16.0)]
    _, before, after = _before_and_after(tmp_path, monkeypatch, [], [1], count=spec, heard=[("", 0.0, 34.0)], loud=())
    assert before["kept_sentences"] == [0, 1, 2, 3] and [u["sid"] for u in before["unsure"]] == [1]
    assert after["kept_sentences"] == [0, 2, 3]


def test_no_to_every_question_beside_a_line_the_scan_dropped(tmp_path, monkeypatch):
    words = [*_line("My number is five.", 1.0, 0.45, 0.4), *_said("Thanks for watching.", 16.0, 0.35, 0.3)]
    edits = {"schema": "rushes.edits/2", "cut": [1]}
    for name, loud in (("far", ((14.0, 33.0),)), ("near", ((3.0, 5.0), (14.0, 33.0)))):
        (tmp_path / name).mkdir()
        ctx, _ = _with_made_up(tmp_path / name, monkeypatch, words, count=[], heard=[], loud=loud)
        (tmp_path / name / "edits.json").write_text(json.dumps(edits), encoding="utf-8")
        edl = build_edl(ctx, prohibit={0})
        assert edl["engine"] == "silence" and edl["scan_dropped"] == [0]
        assert _played(edl, 0.0, 6.0) == 0 and _played(edl, 16.0, 17.0) == 0 and _played(edl, 18.0, 33.0) > 14


def test_nothing_loud_beside_a_line_the_scan_dropped_comes_back_with_the_last_no(tmp_path, monkeypatch):
    """The only loud part holds both lines: none of it plays, and the quiet around it is all there is."""
    words = [*_said("Thanks for watching.", 16.0, 0.4, 0.35), *_said("Call Bob again.", 17.2, 0.4, 0.35)]
    ctx, _ = _with_made_up(tmp_path, monkeypatch, words, count=[], heard=[])
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [0]}), encoding="utf-8")
    edl = build_edl(ctx, prohibit={1})
    assert _played(edl, 14.0, 33.0) == 0 and edl["runtime"] > 5
    assert not any("silence_db" in w for w in edl["warnings"])


def test_a_take_that_is_loud_all_over_beside_a_private_line_does_not_come_back(tmp_path, monkeypatch):
    from rushes.pipeline import StageFailed

    words = [*_said("Thanks for watching.", 16.0, 0.4, 0.35), *_said("Call Bob again.", 17.2, 0.4, 0.35)]
    ctx, _ = _with_made_up(tmp_path, monkeypatch, words, count=[], heard=[], loud=((0.0, 34.0),))
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [0]}), encoding="utf-8")
    with pytest.raises(StageFailed, match="the edit is empty"):
        build_edl(ctx, prohibit={1})


def test_a_line_that_is_out_goes_with_the_soft_ends_of_its_words(tmp_path, monkeypatch):
    _, _, after = _before_and_after(tmp_path, monkeypatch, LINE, [3])
    assert _played(after, 16.0 - loud_moments.CLEAR_S, 18.28 + loud_moments.CLEAR_S) == 0
    assert _played(after, 14.0, 21.0) == pytest.approx(7.0 - 2.28 - 2 * loud_moments.CLEAR_S, abs=0.1)


def test_no_to_a_line_that_is_all_the_sound_there_is(tmp_path, monkeypatch):
    """What is left is quiet: it plays rather than nothing."""
    line = _line("Thanks for watching this one.", 12.0, 0.9, 0.85)
    ctx, edl = _with_made_up(
        tmp_path, monkeypatch, line, count=[], heard=[], loud=((12.0, 16.4),), edits={"schema": "rushes.edits/2", "cut": [0]}
    )
    assert _played(edl, 12.0, 16.45) == 0 and edl["runtime"] > 25


@pytest.mark.parametrize("gap", [0.16, 0.25, 0.4])
def test_the_opening_copy_of_a_line_does_not_play_what_is_out_either(tmp_path, monkeypatch, gap):
    _heard_everywhere(monkeypatch, [])
    ready = _line("We are ready now.", 4.0)
    out = _line("Call five five five.", ready[-1][2] + gap)
    spec = [*_line("Hello there everyone.", 1.0), *ready, *out, *_line("That is all.", out[-1][2] + 1.5)]
    edits = {"schema": "rushes.edits/2", "cut": [2], "cold_open": 1}
    _, edl = _with_made_up(tmp_path, monkeypatch, spec, count=[], heard=[], loud=((3.8, 16.0),), edits=edits)
    assert edl["cold_open"]["sids"] == [1] and edl["pieces"][0].get("cold_open")
    assert _played(edl, out[0][1], out[-1][2]) == 0
    assert _played(edl, 4.0, ready[-1][2]) == pytest.approx(2 * 1.95, abs=0.03)  # the line itself plays whole, twice


def test_a_word_the_cut_took_between_them_does_not_let_a_line_back_in(tmp_path, monkeypatch):
    _heard_everywhere(monkeypatch, [(1.0, 5.24)])
    spec = [*_line("We are ready now.", 1.0), ("Right.", 3.12, 3.24), *_line("Call five five five.", 3.29)]
    ctx, _ = _with_made_up(tmp_path, monkeypatch, spec, count=[], heard=[("", 1.0, 5.24)], loud=((1.5, 14.0),))
    ctx.w("flags.json").write_text(json.dumps({"schema": "rushes.flags/1", "flags": {"1": ["retake"]}}), encoding="utf-8")
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [2]}), encoding="utf-8")
    edl = build_edl(ctx)
    assert edl["kept_sentences"] == [0] and _played(edl, 3.29, 5.24) <= 1 / 30 + 1e-6  # a piece ends on a frame


def test_a_filler_that_goes_with_a_no_is_named(tmp_path, monkeypatch):
    """Nobody is heard and nothing is loud: the short word beside the line goes as beside any cut, and that is said."""
    _heard_everywhere(monkeypatch, [])
    spec = [
        *_line("We are ready now.", 1.0),
        *_line("Thanks for watching.", 6.0),
        ("So.", 8.0, 8.3),
        *_line("That is all.", 10.0),
    ]
    _, before, after = _before_and_after(tmp_path, monkeypatch, [], [1], count=spec, heard=[], loud=())
    assert before["kept_sentences"] == [0, 1, 2, 3] and after["kept_sentences"] == [0, 3]
    assert any(w.startswith("dropped sentence 2 ('So.')") and "keep: [2]" in w for w in after["warnings"])


# ------------------------------------------------------------------------------------------------ nothing goes along
KNOW = "The first thing you need to know is that."


@pytest.mark.parametrize("loud", [((17.5, 34.0),), ()], ids=["over an engine", "in a quiet room"])
def test_a_private_last_line_takes_no_finished_sentence_with_it(tmp_path, monkeypatch, loud):
    """The voice runs on into the private line, so the full stop before it is no real pause. The scan dropped that line and
    nothing else; the edit must not go back to an earlier ending because of it."""
    last = _line(KNOW, 18.0)
    count = [
        *_line("We are ready now.", 1.0),
        *_line("Here is the valve.", 8.0),
        *last,
        *_line("Call Bob again.", last[-1][2] + 0.1),
    ]
    _heard_everywhere(monkeypatch, [(a, b) for _, a, b in count])
    ctx, _ = _with_made_up(tmp_path, monkeypatch, [], count=count, heard=count, loud=loud, **{"cut.end_complete_within_s": 15.0})
    edl = build_edl(ctx, prohibit={3})
    assert edl["kept_sentences"] == [0, 1, 2] and _played(edl, 18.0, last[-1][2]) == pytest.approx(last[-1][2] - 18.0, abs=0.05)
    told = [w for w in edl["warnings"] if "restricted" not in w]  # why there is no editable timeline: it names the drop
    assert not any("ending trimmed" in w or "sentence 3" in w or "Bob" in w for w in told)


def test_a_no_to_the_intro_leaves_the_unfinished_sentence_after_it(tmp_path, monkeypatch):
    """It was the only full stop in reach: without it the next sentence is no ending, but it is all the speech there is."""
    intro = _line("Today we're here, and I'll show you what we do.", 1.0, 0.4, 0.35)
    open_end = _line("And then we go up to the top of the", 8.0, 0.4, 0.35)
    _heard_everywhere(monkeypatch, [(1.0, 13.0)])
    _, before, after = _before_and_after(
        tmp_path, monkeypatch, open_end, [0], count=intro, heard=[("", 1.0, 13.0)], loud=(), **{"cut.end_complete_within_s": 15.0}
    )
    assert [u["sid"] for u in before["unsure"]] == [0]
    assert after["engine"] == "words" and after["kept_sentences"] == [1]
    assert _played(after, 8.0, open_end[-1][2]) == pytest.approx(open_end[-1][2] - 8.0, abs=0.05)


def test_a_no_does_not_let_the_last_word_go_as_a_leftover(tmp_path, monkeypatch):
    """A lone word beside a line the cut took is left over, but not when it is the only one that plays."""
    from rushes.artifacts import write_artifact

    words = [*_line("Thanks for watching.", 16.0, 0.4, 0.35), ("Up.", 24.0, 24.4), *_line("Up we go again.", 28.0, 0.4, 0.35)]
    ctx, _ = _with_made_up(tmp_path, monkeypatch, words, count=[], heard=[("", 24.0, 24.4)], loud=((14.0, 20.0),))
    write_artifact(ctx.w("flags.json"), "flags", {"flags": {"2": ["retake"]}})
    before = build_edl(ctx)
    assert [u["sid"] for u in before["unsure"]] == [0] and before["kept_sentences"] == [0]  # beside other speech it goes
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [0]}), encoding="utf-8")
    after = build_edl(ctx)
    assert after["kept_sentences"] == [1] and _played(after, 24.0, 24.4) == pytest.approx(0.4, abs=0.05)


def _all_the_way(duration, free=0.0):
    """Made-up lines from start to end of a clip."""
    out, t = [], free
    while t + 1.6 < duration - free:
        out += _said("Thanks for watching this.", round(t, 2), 0.36, 0.33)
        t = out[-1][2] + 0.2
    return out


@pytest.mark.parametrize("by_words", [False, True], ids=["the line", "its words"])
@pytest.mark.parametrize(("duration", "free"), [(16.0, 0.0), (40.0, 0.0), (18.0, 1.0)])
def test_no_to_every_line_of_a_clip_that_is_loud_all_over_keeps_its_sound(tmp_path, monkeypatch, duration, free, by_words):
    import soundfile as sf

    from rushes.stages.captions import caption_stream

    spec = _all_the_way(duration, free)
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda _path: [])
    ctx = _cut_ctx(tmp_path, spec, [], duration)
    sf.write(ctx.w("voice.wav"), _noise([(0.0, duration)], duration), RATE)
    before = build_edl(ctx)
    asked = [u["sid"] for u in before["unsure"]]
    assert asked == [s["id"] for s in _sentences(ctx)]
    refs = [f"word:main:{round(a * 1000)}-{round(b * 1000)}" for _, a, b in spec]
    edits = {"schema": "rushes.edits/2", **({"cut_words": refs} if by_words else {"cut": asked})}
    (tmp_path / "edits.json").write_text(json.dumps(edits), encoding="utf-8")
    edl = build_edl(ctx)
    assert edl["engine"] == "silence" and edl["runtime"] > 0.95 * duration
    assert any("the sound under them stays" in w for w in edl["warnings"])
    assert edl["kept_sentences"] == [] and all(not p["sids"] for p in edl["pieces"]) and "unsure" not in edl
    words = json.loads(ctx.w("words.json").read_text(encoding="utf-8"))["words"]
    assert caption_stream(words, edl, [])[0] == []  # the made-up words are gone all the same
    assert sorted(r["sid"] for r in _pack(ctx, edl)["removed"] if "sid" in r) == asked


def test_the_sound_that_is_kept_leaves_out_what_a_person_cut_for_itself(tmp_path, monkeypatch):
    """A private line, and one the cut took, are not brought back by it."""
    import soundfile as sf

    from rushes.artifacts import write_artifact

    spec = [*_all_the_way(16.0), *_said("Call Bob again now.", 16.5, 0.36, 0.33)]
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda _path: [])
    ctx = _cut_ctx(tmp_path, spec, [], 18.5)
    sf.write(ctx.w("voice.wav"), _noise([(0.0, 18.5)], 18.5), RATE)
    ctx.profile.values.update({"scan.enabled": True, "scan.secrets": False, "scan.pii": False, "scan.words": ["bob"]})
    write_artifact(ctx.w("flags.json"), "flags", {"flags": {"0": ["retake"]}})
    sents = _sentences(ctx)
    edits = {"schema": "rushes.edits/2", "cut": [s["id"] for s in sents[1:]]}
    (tmp_path / "edits.json").write_text(json.dumps(edits), encoding="utf-8")
    edl = build_edl(ctx)
    assert edl["runtime"] > 10
    for s in (sents[0], sents[-1]):
        assert _played(edl, s["t0"], s["t1"]) == 0


def test_a_no_that_leaves_only_a_hesitation_does_not_stop_the_run(tmp_path, monkeypatch):
    """The cut takes "Uh." out as a filler, so nothing said is left."""
    words = [*_said("Thanks for watching.", 16.0, 0.35, 0.3), ("Uh.", 20.0, 20.4)]
    edits = {"schema": "rushes.edits/2", "cut": [0]}
    _, edl = _with_made_up(tmp_path, monkeypatch, words, count=[], heard=[], edits=edits)
    assert _played(edl, 16.0, 17.0) == 0 and _played(edl, 21.0, 33.0) > 11


def test_a_doubted_hesitation_that_does_not_play_is_not_asked_about(tmp_path, monkeypatch):
    """ "Did somebody say this?" about a sound the cut took out already."""
    first = _said("Thanks for watching.", 15.0, 0.4, 0.3)
    words = [*first, ("Uh.", 16.4, 16.7), *_said("Thanks for watching.", 20.0, 0.4, 0.3)]
    ctx, edl = _with_made_up(tmp_path, monkeypatch, words)
    assert _sentences(ctx)[4]["text"] == "Uh." and edl["trimmed_words"] == [6]  # its one word
    assert [u["sid"] for u in edl["unsure"]] == [3, 5] and not any("3, 4" in w for w in edl["warnings"])


@pytest.mark.parametrize("start", [5.0, 5.0125, 5.025])  # in and between frames
@pytest.mark.parametrize("over", [0.0, 0.01, 0.06], ids=["right after it", "a little early", "earlier"])
@pytest.mark.parametrize("who", ["the hint", "a person"])
def test_a_line_that_is_out_and_starts_in_the_last_word_leaves_the_line_before_it(tmp_path, monkeypatch, who, over, start):
    """The recogniser's times overlap by some hundredths: the sentence before was dropped whole, or the run stopped."""
    line = _said("Now we go up the stairs.", start, 0.4, 0.35)
    end = round(line[-1][2] - over, 4)
    out = _said(HINT if who == "the hint" else "Thanks for watching this one.", end, 0.4, 0.35)
    words = [*line, *out, *_said("That is all we have.", out[-1][2] + 1.5, 0.4, 0.35)]
    ends = [("", 1.0, 2.0), ("", words[-5][1], words[-1][2])]
    edits = {"schema": "rushes.edits/2", "cut": [2] if who == "a person" else []}
    count = _said("We are ready.", 1.0, 0.4, 0.35)
    loud = ((start - 1.0, out[-1][2] + 0.5),)
    _, edl = _with_made_up(tmp_path, monkeypatch, words, count=count, heard=ends, loud=loud, edits=edits)
    assert edl["kept_sentences"] == [0, 1, 3] and edl["cut_sentences"] == [2]
    assert _played(edl, start, line[-1][2]) == pytest.approx(line[-1][2] - start, abs=0.001)
    if who == "a person":  # the hint leaves the loud moment it lies on
        assert _played(edl, line[-1][2] + 1 / 30, out[-1][2]) < 0.001  # a piece ends on a frame


@pytest.mark.parametrize("over", [0.03, 0.1, 0.3])
def test_a_no_to_a_word_that_runs_into_the_line_before_it_leaves_that_line(tmp_path, over):
    line = _line("Now we go up the stairs.", 1.0, 0.4, 0.35)
    yes = round(line[-1][2] - over, 3)
    spec = [*line, ("Yes.", yes, yes + 0.35), *_line("That is all we have today.", yes + 0.44, 0.4, 0.35)]
    _, edl = _cut(tmp_path, [], spec=spec, duration=12.0, edits={"schema": "rushes.edits/2", "cut": [1]})
    assert edl["kept_sentences"] == [0, 2]
    (tmp_path / "private").mkdir()  # but nothing of a line the scan dropped is heard for that
    edits = {"schema": "rushes.edits/2", "cut": [1]}
    _, edl = _cut(tmp_path / "private", [], spec=spec, duration=12.0, edits=edits, prohibit={1})
    assert _played(edl, yes, yes + 0.35) == 0


@pytest.mark.parametrize("fps", [30.0, 60.0, 30000 / 1001])
def test_no_frame_is_missing_between_a_line_and_the_loud_moment_beside_it(tmp_path, monkeypatch, fps):
    """The times of a piece are stored rounded: read back, one lies a hair beside its frame."""
    for k in range(6):
        folder = tmp_path / str(k)
        folder.mkdir()
        line = _said("Now we go up the stairs.", 20.0 + k * 0.0125, 0.4, 0.35)
        ctx, _ = _with_made_up(folder, monkeypatch, line)
        ing = json.loads(ctx.w("ingest.json").read_text(encoding="utf-8")) | {"fps": fps}
        ctx.w("ingest.json").write_text(json.dumps(ing), encoding="utf-8")
        pieces = [p for p in build_edl(ctx)["pieces"] if p["src1"] > 18.0]
        jumps = [q["src0"] - p["src1"] for p, q in zip(pieces, pieces[1:])]
        assert len(pieces) > 1 and all(j < 0.001 or j > 0.1 for j in jumps), jumps


def test_a_short_word_the_scan_dropped_is_not_offered_back(tmp_path, monkeypatch):
    _heard_everywhere(monkeypatch, [])
    words = [
        *_line("We are ready now.", 1.0),
        *_line("Thanks for watching.", 6.0),
        ("So.", 8.0, 8.3),
        *_line("That is all.", 10.0),
    ]
    ctx, _ = _with_made_up(tmp_path, monkeypatch, [], count=words, heard=[], loud=())
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [1]}), encoding="utf-8")
    assert any("sentence 2" in w for w in build_edl(ctx)["warnings"])
    assert not any("keep: [2]" in w for w in build_edl(ctx, prohibit={2})["warnings"])


@pytest.mark.parametrize("what", ["left out by hand", "damaged"])
def test_the_sound_stays_too_when_the_rest_was_out_already(tmp_path, monkeypatch, what):
    """Only what else could play counts as left: not a stretch they took out, nor a picture that is broken."""
    import soundfile as sf

    from rushes.stages import cut

    line = _said("Thanks for watching this one with us today.", 2.0, 1.0, 0.95)
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda _path: [])
    edits = {"schema": "rushes.edits/2", "cut": [0]}
    if what == "damaged":
        monkeypatch.setattr(cut, "damage_to_avoid", lambda *_: [(0.0, 1.8), (10.1, 29.9)])
    else:
        edits["cut_spans"] = ["main:0-1800", "main:10100-29900"]
    ctx = _cut_ctx(tmp_path, line, [], 30.0, edits=edits)
    sf.write(ctx.w("voice.wav"), _noise([(0.0, 30.0)], 30.0), RATE)
    edl = build_edl(ctx)
    assert _played(edl, 2.0, 9.95) == pytest.approx(7.95, abs=0.1)
    assert _played(edl, 0.0, 1.8) + _played(edl, 10.1, 29.9) < 0.1
    assert any("the sound under them stays" in w for w in edl["warnings"])


@pytest.mark.parametrize(
    ("uh", "line", "loud", "duration"),
    [((1.0, 1.25), 4.25, (3.95, 5.4), 13.0), ((25.0, 25.4), 16.0, (14.0, 18.0), 25.6)],
    ids=["no piece is left", "its trim has no clean cut"],
)
def test_a_lone_hesitation_is_not_all_that_is_left_after_a_no(tmp_path, monkeypatch, uh, line, loud, duration):
    import soundfile as sf

    spec = sorted([("Uh.", *uh), *_said("Thanks for watching.", line, 0.3, 0.25)], key=lambda w: w[1])
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda _path: [uh])
    ctx = _cut_ctx(tmp_path, spec, [], duration)
    said = {"schema": "rushes.transcribe/1", "engine": "whisper.cpp", "timing": "aligned"}
    ctx.w("transcribe.json").write_text(json.dumps(said), encoding="utf-8")
    sf.write(ctx.w("voice.wav"), _noise([loud], duration, [uh]), RATE)
    (asked,) = [u["sid"] for u in build_edl(ctx)["unsure"]]
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [asked]}), encoding="utf-8")
    edl = build_edl(ctx)
    assert edl["engine"] == "silence" and edl["runtime"] > 0.5 and _played(edl, line, line + 0.85) == 0


@pytest.mark.parametrize("who", ["the scan", "a person"])
def test_an_unfinished_last_line_that_is_out_is_not_called_the_trimmed_ending(tmp_path, monkeypatch, who):
    count = [*_line("We are ready now.", 1.0), *_line("That is all.", 6.0)]
    last = _said("And then we go up to the", 16.0, 0.4, 0.35)
    refs = [f"word:main:{round(a * 1000)}-{round(b * 1000)}" for _, a, b in last] if who == "a person" else []
    ctx, _ = _with_made_up(tmp_path, monkeypatch, last, count=count, heard=count, **{"cut.end_complete_within_s": 15.0})
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut_words": refs}), encoding="utf-8")
    edl = build_edl(ctx, prohibit={2} if who == "the scan" else None)
    assert edl["kept_sentences"] == [0, 1] and not any("ending trimmed" in w for w in edl["warnings"])


def test_with_a_third_of_the_sound_left_the_lines_are_not_heard(tmp_path, monkeypatch):
    line = _said("Thanks for watching this one with us today and always.", 14.0, 1.3, 1.25)  # 13 of 19 s
    edits = {"schema": "rushes.edits/2", "cut": [0]}
    _, edl = _with_made_up(tmp_path, monkeypatch, line, count=[], heard=[], edits=edits)
    assert _played(edl, 14.0, line[-1][2]) == 0 and 5.0 < edl["runtime"] < 7.0


def test_the_quiet_rest_is_not_called_quiet_because_of_a_setting(tmp_path, monkeypatch):
    line = _line("Thanks for watching this one.", 12.0, 0.9, 0.85)
    edits = {"schema": "rushes.edits/2", "cut": [0]}
    _, edl = _with_made_up(tmp_path, monkeypatch, line, count=[], heard=[], loud=((12.0, 16.4),), edits=edits)
    assert any("hold all the sound there is" in w for w in edl["warnings"])
    assert not any("silence_db" in w for w in edl["warnings"])


def test_the_hint_beside_lines_the_cut_took_does_not_stop_the_run(tmp_path, monkeypatch):
    """Nothing else is left: the hint goes, its sound plays."""
    from rushes.artifacts import write_artifact

    words = _said(HINT, 16.0, 0.3, 0.25)
    ctx, _ = _with_made_up(tmp_path, monkeypatch, words, count=COUNT[:1], heard=COUNT[:1])
    write_artifact(ctx.w("flags.json"), "flags", {"flags": {"0": ["retake"]}})
    edl = build_edl(ctx)
    assert edl["engine"] == "silence" and _played(edl, 14.0, 33.0) > 15
