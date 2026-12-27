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
from rushes.artifacts import read_artifact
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


def _noise(parts, duration, voiced=(), voice=0.05, rate=RATE):
    """A quiet room, a voice (a tone) at ``voiced`` and loud noise at ``parts`` [(t0, t1)]."""
    t = np.arange(int(duration * rate)) / rate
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


def _storyboard(tmp_path, spec, loud, duration=34.0, kind="sound", voice=0.05, **settings):
    """The cut and the storyboard read the same recording at the rate ingest uses."""
    import soundfile as sf

    from rushes.storyboard import read

    from .storyboard_look import row, shot

    ctx = _cut_ctx(tmp_path, spec, [], duration)
    ctx.profile.values.update(settings)
    y = _noise(loud, duration, [(a, b) for _, a, b in spec], voice, rate=48000)
    sf.write(ctx.w("voice.wav"), y, 48000, subtype="FLOAT")
    words = read_artifact(ctx.w("words.json"), "words")
    talk = row("take.mp4", "talk" if spec else "footage", words, [shot(0.0, duration, 0.0)], duration, kind=kind)
    talk |= {"path": str(ctx.w("voice.wav")), "dir": str(tmp_path / "look")}
    talk["loud"] = read.loud_parts(talk, ctx.p("cut.loud_max_s", 8.0))
    look, prof = {"files": [talk], "library": []}, ctx.profile
    units = board.units_of(look, prof)
    return ctx, board.lay_out(look, units, propose.rules_plan(look, units, prof), prof)


@pytest.mark.parametrize("case", list(LOUD_CASES))
def test_the_storyboard_plays_the_loud_moments_the_cut_keeps(tmp_path, case):
    spec, loud = LOUD_CASES[case]
    ctx, doc = _storyboard(tmp_path, spec, loud)
    edl = build_edl(ctx)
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


@pytest.mark.parametrize(
    "spec",
    [
        [*COUNT[:2], ("One", 11.0, 11.6)],
        [("Three", 10.0, 10.3), ("two", 10.4, 10.7), ("one", 11.0, 11.6)],
        [("Three", 10.0, 10.3), ("two", 10.4, 10.7), ("one", 11.0, 11.6), ("Liftoff!", 51.0, 51.6)],
        [("Three", 10.0, 10.3), ("two", 10.4, 10.7), ("one", 11.0, 11.6), ("Wow", 51.0, 51.6)],
        [("Ready.", 1.0, 1.6), ("Three", 10.0, 10.3), ("two", 10.4, 10.7), ("one", 11.0, 11.6), ("Wow", 51.0, 51.6)],
    ],
    ids=["last line", "only line", "inside a sentence", "unpunctuated reaction", "after an introduction"],
)
def test_a_launch_plays_in_place_even_without_a_full_stop(tmp_path, spec):
    from rushes.storyboard import approve, bind, edits, pins

    ctx, doc = _storyboard(tmp_path, spec, [(13.0, 49.0)], duration=53.0)
    plain = build_edl(ctx)
    (moment,) = [b for b in doc["beats"] if not b["heard"]["text"]]
    assert any("one" in b["heard"]["text"].lower() for b in doc["beats"])
    (rest,) = doc["left_out"]
    assert rest["why"] == loud_moments.MORE and rest["at"]["t0"] == moment["at"]["t1"]
    assert all(a["at"]["t1"] <= b["at"]["t0"] for a, b in zip(doc["beats"], doc["beats"][1:]))

    words = read_artifact(ctx.w("words.json"), "words")
    heard = {"take.mp4": words}
    got = doc, "0" * 16, {}, edits.words_of(doc, heard), heard
    frozen = approve._frozen(got, None, "talking-head", "person")
    pins.write(ctx.work, bind.pins_of(frozen, bind.fit(frozen, words, read_artifact(ctx.w("ingest.json"), "ingest"))))
    built = build_edl(ctx)
    (expected,), (actual,) = _silent(plain), _silent(built)
    assert actual["loud"] and built["pieces"].index(actual) == plain["pieces"].index(expected)
    assert [actual[k] for k in ("src0", "src1")] == pytest.approx([expected[k] for k in ("src0", "src1")], abs=1 / 30 + 1e-4)


def test_the_rest_of_a_long_moment_can_be_brought_back(tmp_path):
    from rushes.storyboard import edits

    _, doc = _storyboard(tmp_path, COUNT[:3], [(14.0, 33.0)])
    (rest,) = [b for b in doc["left_out"] if not b["heard"]["text"]]
    assert rest["why"] == loud_moments.MORE and rest["title"] == "The loud moment" and rest["s"] > 10
    said = edits.words_of(doc, {})
    parts = edits.resolve(doc, said, {f"beats/{rest['id']}/keep": {"keep": True}})["parts"]
    assert [p["keep"] for p in parts] == [True] * len(parts) and parts[-1]["id"] == rest["id"]


def test_the_storyboard_measures_the_full_sound_of_the_recording(tmp_path, monkeypatch):
    """A broadband roar is 10 dB over the countdown, but only 5 dB over it in the recogniser's 16 kHz copy."""
    from rushes.storyboard import read

    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda wav: None)
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda wav: None)
    ctx, doc = _storyboard(tmp_path, COUNT[:3], [(13.0, 49.0)], duration=50.0, voice=0.135)
    (plain,) = _silent(build_edl(ctx))
    (moment,) = [b["at"] for b in doc["beats"] if not b["heard"]["text"]]
    kept = [moment["t0"], moment["t1"]]
    assert kept == pytest.approx([plain["src0"], plain["src1"]], abs=0.04)
    monkeypatch.setattr(read, "Pipe", lambda *a, **k: pytest.fail("decoded the recording twice"))
    row = {"dir": tmp_path / "look", "kind": "sound", "words": read_artifact(ctx.w("words.json"), "words")}
    assert read.loud_parts(row, 8.0) == [{"kept": kept, "rest": [[moment["t1"], 49.0, loud_moments.MORE]]}]


def test_a_recording_of_nothing_but_loud_action_shows_it(tmp_path):
    _, doc = _storyboard(tmp_path, [], [(22.0, 27.0)], kind="video", **{"cut.target_s": 6.0})
    assert any(b["at"]["t0"] <= 22.5 and b["at"]["t1"] >= 25.0 for b in doc["beats"])


def test_a_loud_moment_between_lines_left_out_is_left_out_with_them():
    from rushes.storyboard import edits

    from .storyboard_look import profile, row, shot

    words = [{"w": w, "t0": a, "t1": b, "i": i} for i, (w, a, b) in enumerate(COUNT)]
    talk = row("take.mp4", "talk", words, [shot(0.0, 34.0, 0.0)], 34.0, loud=[{"kept": [17.7, 23.0], "rest": []}])
    look, prof = {"files": [talk], "library": []}, profile()
    units = board.units_of(look, prof)
    (moment,) = [u for u in units if u.get("loud")]
    assert moment["flag"] is None
    said = [u | {"flag": "retake"} for u in units if u["text"]]
    (gone,) = board._loud(talk, said)
    assert board.FLAG_WHY[gone["flag"]] == loud_moments.AROUND_OUT

    # When only the moment is left out, the two lines must stay apart so it can come back between them.
    plan = propose.rules_plan(look, units, prof)
    plan.drop[moment["n"]] = "left out for length"
    doc = board.lay_out(look, units, plan, prof)
    (out,) = doc["left_out"]
    back = {f"beats/{out['id']}/keep": {"keep": True}}
    parts = edits.resolve(doc, edits.words_of(doc, {"take.mp4": words}), back)["parts"]
    assert [(p["t0"], p["t1"]) for p in parts if p["keep"]] == [(1.0, 11.6), (17.7, 23.0), (30.0, 31.4)]


@pytest.mark.parametrize("prohibit", [None, {2}], ids=["", "next to something private"])
def test_an_approved_loud_part_is_built_like_one_of_the_cut(tmp_path, prohibit):
    """Its sound counts as loud everywhere after the cut, and a privacy hit beside it takes it out here too."""
    import soundfile as sf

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


@pytest.mark.parametrize("reaction,finished", [("Wow", True), ("and", False)])
def test_a_reaction_and_the_countdown_end_separately(tmp_path, reaction, finished):
    spec = [("Three", 10, 10.4), ("two", 10.5, 10.95), ("one", 11, 11.47), (reaction, 50, 50.6)]
    ctx, doc = _storyboard(tmp_path, spec, [(12, 48)], duration=52)
    assert doc["beats"][0]["heard"]["text"] == "Three two one"
    assert (doc["beats"][-1]["heard"]["text"] == reaction) == finished
    (moment,) = [b for b in doc["beats"] if not b["heard"]["text"]]
    (plain,) = _silent(build_edl(ctx))
    assert moment["at"]["t0"] <= plain["src0"] < 12
    assert moment["at"]["t1"] == pytest.approx(plain["src1"], abs=1 / 30)
