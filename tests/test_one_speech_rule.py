"""One rule says which words are speech, from the recogniser to the storyboard and the finished cut (#1019).

The recogniser, the aligner and the detector are stood in for; the sound, the loud moments and every rule are real."""

import json
import sys
import types
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pytest
import soundfile as sf
from hypothesis import example, given, settings
from hypothesis import strategies as st

from rushes import loud_moments
from rushes.artifacts import read_artifact, write_artifact
from rushes.engines import asr
from rushes.stages import transcribe as T
from rushes.stages.cut import build_edl
from rushes.storyboard import approve, bind, board, edits, pins, propose, read

from .storyboard_look import profile, row, shot
from .test_edges import _cut_ctx
from .test_loud_moments import COUNT, HINT, RATE, _apply, _noise, _played, _said, _silent

COUNTDOWN = COUNT[:3]
VOICE = [(a, b) for _, a, b in COUNTDOWN]
REAL = _said("There it goes right over the tower now.", 18.0, 0.4, 0.35)  # a person says it, and the engine hides the voice
ECHO = _said(HINT, 18.0, 0.3, 0.02)
ROAR = [(14.0, 33.0)]
SECONDS = 34.0


@pytest.fixture
def heard(tmp_path, monkeypatch):
    """``heard(extra)`` -> the context of a take in which the recogniser writes the countdown and ``extra``, with everything
    ``hear`` made of it on disk, as the full edit has it."""
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(__version__="1.2"))
    monkeypatch.setattr(T, "asr_engine", lambda ctx, sidecar=True: "faster-whisper")
    monkeypatch.setattr(T, "align_mode", lambda ctx, engine, exact=False: ("none", "not in this test"))
    monkeypatch.setattr(read, "_aligned", lambda words, wav, threads: (words, "aligned"))

    def make(extra, spans=VOICE, loud=ROAR, edits=None, count=COUNTDOWN, lang="en", folder=tmp_path):
        written = sorted([*count, *extra], key=lambda w: w[1])
        said = lambda *_: asr.AsrRes([{"w": w, "t0": a, "t1": b} for w, a, b in written], "en", version="1")  # noqa: E731
        monkeypatch.setattr(
            "rushes.engines.Engines.select", lambda self, *a, **k: type("Fake", (), {"run": said})(), raising=False
        )
        for where in (
            "rushes.voice_activity.speech_spans",
            "rushes.transcript_fit.speech_spans",
            "rushes.stages.cut.speech_spans",
        ):
            monkeypatch.setattr(where, lambda _wav: spans)
        ctx = _cut_ctx(folder, COUNTDOWN, [], SECONDS, edits=edits)
        ctx.profile.values.update({"cut.end_complete_within_s": 0.0, "transcribe.language": lang})
        for name in ("voice.wav", "voice16.wav"):
            sf.write(ctx.w(name), _noise(loud, SECONDS, [(a, b) for _, a, b in count]), RATE)
        got = T.hear(ctx, ctx.w("voice16.wav"), "faster-whisper", "none")
        words = [dict(w, i=i) for i, w in enumerate(got["words"])]
        write_artifact(ctx.w("words.json"), "words", words)
        write_artifact(ctx.w("sentences.json"), "sentences", T.sentences_from_words(words))
        return ctx, got

    return make


def _storyboard(tmp_path, ctx, kind="sound"):
    """The storyboard the light read makes of the same sound."""
    folder = tmp_path / "look"
    folder.mkdir()
    for name in ("voice24.wav", "heard16.wav"):
        sf.write(folder / name, sf.read(ctx.w("voice16.wav"))[0], RATE)
    r = row(
        "take.mp4", "talk", [], [shot(0.0, SECONDS, 0.0)], SECONDS, dir=str(folder), path=str(ctx.take / "take.mp4"), kind=kind
    )
    reader = read.Reader(ctx, threads=1)
    reader.rows = [r]
    reader.words()
    assert not r["problem"]
    if kind == "video":
        read.give_roles([r])
    look, prof = {"files": [r], "library": []}, profile()
    units = board.units_of(look, prof)
    return r, board.lay_out(look, units, propose.rules_plan(look, units, prof), prof)


def _approved(ctx, row, doc, entries=None):
    files = {row["name"]: row["words"]}
    said = edits.words_of(doc, files)
    frozen = approve._frozen((doc, "proposal", entries or {}, said, files), None, "talking-head", "person")
    words = read_artifact(ctx.w("words.json"), "words")
    rows = bind.fit(frozen, words, read_artifact(ctx.w("ingest.json"), "ingest"))
    assert not bind.problems(frozen, rows)
    pins.write(ctx.work, bind.pins_of(frozen, rows))
    return build_edl(ctx)


def _text(words):
    return " ".join(w["w"] for w in words)


def test_a_line_the_noise_hides_is_not_lost_on_the_way_to_the_cut(heard):
    """The detector misses a voice under an engine, and the aligner finds no letters: that is no proof that nobody spoke."""
    ctx, got = heard(REAL)
    assert _text(got["words"]) == "Three. Two. One. There it goes right over the tower now." and got["left"] == []
    edl = build_edl(ctx)
    assert edl["kept_sentences"] == [0, 1, 2, 3] and [u["sid"] for u in edl["unsure"]] == [3]
    assert _played(edl, 18.0, 21.1) == pytest.approx(3.1, abs=0.1)


def test_a_line_heard_only_when_listened_to_again_is_judged_alike(heard, monkeypatch):
    """The second listening goes by the same rule as the first."""
    ctx, _ = heard(REAL)
    first = [{"w": w, "t0": a, "t1": b} for w, a, b in COUNTDOWN]
    again = [{"w": w, "t0": a - 17.9, "t1": b - 17.9} for w, a, b in REAL]
    monkeypatch.setattr("rushes.transcript_fit.speech_spans", lambda _wav: [*VOICE, (17.9, 21.3)])
    monkeypatch.setattr(
        T, "faster_whisper", lambda _ctx, clip, **_k: [dict(w) for w in again] if sf.info(clip).duration < 5 else []
    )

    def listen(loud):
        wav = ctx.w("voice16.wav")
        return _text(T._check_transcript(ctx, wav, first, "faster-whisper", False, [], voice=VOICE, loud=loud)[0])

    assert "tower" in listen([(14.0, 33.0)]) and "tower" not in listen([])


def test_shouts_in_an_action_clip_in_which_nobody_is_heard_all_stay(heard):
    """There is no voice to measure the roar against; most of the clip is loud, and the start is quiet."""
    ctx, got = heard(REAL, spans=[], count=[])
    assert _text(got["words"]) == "There it goes right over the tower now."
    edl = build_edl(ctx)
    assert edl["kept_sentences"] == [0] and [u["sid"] for u in edl["unsure"]] == [0]
    _, got = heard(REAL, spans=[], count=[], loud=[(0.0, SECONDS)])
    assert got["words"] == [] and "tower" in _text(got["left"])  # an even noise all through: nothing says that it hides anybody


def test_a_line_written_where_it_is_quiet_is_left_out_as_before(heard):
    """Nothing hides a voice there: the detector is to be believed."""
    _, got = heard([*_said("Thank you for watching this.", 8.0, 0.3, 0.25), *REAL])
    assert _text(got["left"]) == "Thank you for watching this." and "tower" in _text(got["words"])


def test_the_hint_is_listed_and_can_be_brought_back_in_the_cut_and_in_the_storyboard(tmp_path, heard):
    ctx, _ = heard(ECHO)
    edl = build_edl(ctx)
    assert edl["kept_sentences"] == [0, 1, 2] and edl["cut_sentences"] == [3]
    _, doc = _storyboard(tmp_path, ctx)
    parts = [b["at"] for b in doc["beats"] if not b["heard"]["text"]]
    assert [(p["t0"], p["t1"]) for p in parts] == [pytest.approx((p["src0"], p["src1"]), abs=0.1) for p in _silent(edl)] != []
    assert not any("data" in b["heard"]["text"] for b in doc["beats"])
    (hint,) = [b for b in doc["left_out"] if b["heard"]["text"]]
    assert "the hint Rushes gives" in hint["why"] and not doc["problems"]
    back = edits.resolve(doc, edits.words_of(doc, {}), {f"beats/{hint['id']}/keep": {"keep": True}})["parts"]
    assert hint["id"] in [p["id"] for p in back if p["keep"]]


def test_approval_keeps_the_loud_part_without_the_hint(tmp_path, heard):
    from rushes.stages.captions import caption_stream

    ctx, _ = heard(ECHO)
    ordinary = build_edl(ctx)
    r, doc = _storyboard(tmp_path, ctx)
    approved = _approved(ctx, r, doc)
    assert _silent(approved) and approved["kept_sentences"] == ordinary["kept_sentences"]
    for key in ("src0", "src1"):
        assert _silent(approved)[0][key] == pytest.approx(_silent(ordinary)[0][key], abs=0.04)
    assert not approved.get("fade_out_s")
    assert caption_stream(r["words"], approved, [])[1] == [0, 1, 2]
    (hint,) = [b for b in doc["left_out"] if b["heard"]["text"]]
    restored = _approved(ctx, r, doc, {f"beats/{hint['id']}/keep": {"keep": True}})
    assert 3 in restored["kept_sentences"]


def test_approval_of_only_the_sound_keeps_the_hint_out(tmp_path, heard):
    from rushes.stages.captions import caption_stream

    ctx, _ = heard(ECHO)
    r, doc = _storyboard(tmp_path, ctx)
    only = {f"beats/{b['id']}/keep": {"keep": False} for b in doc["beats"] if b["heard"]["text"]}
    edl = _approved(ctx, r, doc, only)
    assert edl["kept_sentences"] == [] and caption_stream(r["words"], edl, [])[0] == []
    assert edl["pieces"][0]["loud"] and _played(edl, 14.0, 21.0) == pytest.approx(7.0)


def test_a_doubtful_line_alone_does_not_shorten_the_action(tmp_path, heard):
    line = _said("Look out, there's another bike.", 12.0, 0.45, 0.4)
    ctx, _ = heard(line, spans=[], count=[], loud=[(10.0, 25.0)])
    edl = build_edl(ctx)
    assert _played(edl, 10.0, 25.0) == pytest.approx(15.0, abs=0.05)
    assert [u["sid"] for u in edl["unsure"]] == [0]
    r, doc = _storyboard(tmp_path, ctx, "video")
    assert doc["problems"] and "bike" in _text(r["words"])
    approved = _approved(ctx, r, doc)
    assert _played(approved, 10.0, 25.0) == pytest.approx(15.0, abs=0.05)
    assert approved["kept_sentences"] == [0]


def test_rejecting_the_last_approved_line_keeps_both_action_parts(tmp_path, heard):
    line = _said("Look out, there's another bike.", 12.0, 0.45, 0.4)
    ctx, _ = heard(line, spans=[], count=[], loud=[(10.0, 25.0)])
    approved = _approved(ctx, *_storyboard(tmp_path, ctx, "video"))
    vote = _apply(ctx, approved, lambda pack: {"id": next(c["id"] for c in pack["cuts"] if c.get("text")), "action": "reject"})
    assert vote["edits"] == {"cut": [0]}
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", **vote["edits"]}))
    after = build_edl(ctx)
    assert after["kept_sentences"] == [] and _played(after, 12.0, 14.2) == 0
    assert len(_silent(after)) == 2
    for p in _silent(approved):
        assert _played(after, p["src0"], p["src1"]) == pytest.approx(p["src1"] - p["src0"], abs=0.04)


def test_a_vote_that_would_remove_the_only_approved_part_changes_nothing(tmp_path, heard):
    ctx, _ = heard(REAL, spans=[], count=[])
    r, doc = _storyboard(tmp_path, ctx, "video")
    only = {f"beats/{b['id']}/keep": {"keep": False} for b in doc["beats"] if not b["heard"]["text"]}
    before = _approved(ctx, r, doc, only)
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [0]}))
    after = build_edl(ctx)
    assert after["pieces"] == before["pieces"]
    assert any("nothing to play" in w for w in after["warnings"])


def test_a_doubtful_line_never_shortens_the_action(tmp_path, heard):
    @settings(max_examples=20, deadline=None, derandomize=True)
    @example(before=50, after=85, step=50)
    @given(before=st.integers(0, 150), after=st.integers(0, 150), step=st.integers(25, 60))
    def check(before, after, step):
        line = _said("We have to go now.", 14 + before / 100, step / 100, (step - 5) / 100)
        end = line[-1][2] + after / 100
        with TemporaryDirectory(dir=tmp_path) as folder:
            ctx, _ = heard(line, spans=[], count=[], loud=[(14.0, end)], folder=Path(folder))
            ordinary = build_edl(ctx)
            approved = _approved(ctx, *_storyboard(ctx.take, ctx, "video"))
        for cut in (ordinary, approved):
            assert _played(cut, 14.0, end) == pytest.approx(end - 14.0, abs=0.04)
            assert cut["kept_sentences"] == [0]

    check()


READY = _said("Get ready for the big jump. Three. Two. One.", 1.0, 0.65, 0.5)
READY_VOICE = [(a, b) for _, a, b in READY]


BURSTS = [(float(a), a + 0.95) for a in range(14, 20)]


@pytest.mark.parametrize("gap", [0.05, 0.3])
def test_action_that_dips_now_and_then_stays(tmp_path, heard, gap):
    """No second of it is loud all through, and it is still the moment the clip was filmed for."""
    line = _said("Here they come!", 5.0, 0.45, 0.4)
    bursts = [(a, a + 1 - gap) for a, _ in BURSTS]
    ctx, _ = heard(line, spans=[], count=[], loud=[(4.0, 7.0), *bursts])
    ordinary = build_edl(ctx)
    approved = _approved(ctx, *_storyboard(ctx.take, ctx, "video"))
    for cut in (ordinary, approved):
        assert _played(cut, 14.0, 19.7) > 5.0


def test_automatic_language_detection_gives_no_hint(tmp_path, heard):
    line = _said("Today we're here, and I'll show you what we do.", 23.0, 0.4, 0.35)
    ctx, _ = heard(line, count=READY, spans=READY_VOICE, loud=[(10.0, 32.0)], lang="auto")
    edl = build_edl(ctx)
    r, doc = _storyboard(tmp_path, ctx)
    assert r["language"] == "en" and not r["made_up"]
    assert doc["problems"] and edl["unsure"]
    assert _played(_approved(ctx, r, doc), 23.0, 26.9) == pytest.approx(_played(edl, 23.0, 26.9))


def test_the_picture_does_not_fade_during_action_under_the_last_line(tmp_path, heard):
    line = _said("Today we're here, and I'll show you what we do.", 23.0, 0.35, 0.30)
    ctx, _ = heard(line, count=READY, spans=READY_VOICE, loud=[(10.0, 32.0)], lang="auto")
    ordinary = build_edl(ctx)
    for cut in (ordinary, _approved(ctx, *_storyboard(tmp_path, ctx, "video"))):
        assert _played(cut, 23.0, 26.45) == pytest.approx(3.45, abs=0.04)
        assert not cut.get("fade_out_s")


@pytest.mark.parametrize(("start", "post"), [(11.1, 0.45), (11.1, 1.5), (10.2, 0.45), (10.2, 1.5), (10.39, 0.45)])
def test_the_room_around_a_doubtful_line_stays_out_of_black_video(tmp_path, heard, monkeypatch, start, post):
    line = _said("It's coming!", start, 0.45, 0.35)
    ctx, _ = heard(line, count=READY, spans=READY_VOICE, loud=[(10.0, 32.0)])
    ctx.profile.values["cut.post_roll"] = post
    for module in ("rushes.media", "rushes.stages.cut"):
        monkeypatch.setattr(module + ".black_runs", lambda *_: [(12.0, 15.0)])
    ordinary = build_edl(ctx)
    r, doc = _storyboard(tmp_path, ctx, "video")
    if start + 0.8 + max(post, 0.7) > 12.0:
        assert any("black" in w for w in ordinary["warnings"])
        assert any("coming" in b["heard"]["text"] and "black" in b["why"] for b in doc["left_out"])
    for cut in (ordinary, _approved(ctx, r, doc)):
        assert _played(cut, 12.0, 15.0) == 0
        assert _played(cut, 10.0, 11.95) == pytest.approx(1.95, abs=0.04)


def test_sound_that_dips_does_not_bring_back_black_video(tmp_path, heard, monkeypatch):
    line = _said("It's coming!", 12.5, 0.4, 0.4)
    ctx, _ = heard(line, spans=[], count=[], loud=[(float(a), a + 0.95) for a in range(10, 25)])
    for module in ("rushes.media", "rushes.stages.cut"):
        monkeypatch.setattr(module + ".black_runs", lambda *_: [(12.0, 15.0)])
    ordinary = build_edl(ctx)
    for cut in (ordinary, _approved(ctx, *_storyboard(tmp_path, ctx, "video"))):
        assert _played(cut, 12.0, 15.0) == 0
        assert _played(cut, 10.0, 12.0) > 1.5


@pytest.mark.parametrize("count", [READY, []], ids=["countdown", "action-only"])
def test_a_doubtful_line_does_not_bring_back_black_video(tmp_path, heard, monkeypatch, count):
    line = _said("Thank you for watching.", 11.85, 0.9, 0.75)
    ctx, _ = heard(line, count=count, spans=READY_VOICE if count else [], loud=[(10.0, 32.0)])
    for module in ("rushes.media", "rushes.stages.cut"):
        monkeypatch.setattr(module + ".black_runs", lambda *_: [(12.0, 15.0)])
    edl = build_edl(ctx)
    r, doc = _storyboard(tmp_path, ctx, "video")
    for cut in (edl, _approved(ctx, r, doc)):
        assert _played(cut, 12.0, 15.0) == 0
        assert _played(cut, 10.0, 11.9) == pytest.approx(1.9, abs=0.05)
    assert any("black" in w for w in edl["warnings"])
    (line,) = [b for b in doc["left_out"] if "watching" in b["heard"]["text"]]
    assert "black" in line["why"]
    restored = _approved(ctx, r, doc, {f"beats/{line['id']}/keep": {"keep": True}})
    assert _played(restored, 12.0, 15.0) == 3.0


def test_the_storyboard_shows_a_doubtful_line_and_the_moment_around_it(tmp_path, heard):
    """The same words and the same loud moment as in an edit without a storyboard, and it says what to listen to."""
    ctx, full = heard(REAL)
    edl = build_edl(ctx)
    got, doc = _storyboard(tmp_path, ctx)
    assert _text(got["words"]) == _text(full["words"])
    assert "There it goes right over the tower now." in " ".join(b["heard"]["text"] for b in doc["beats"])
    mine = [(b["at"]["t0"], b["at"]["t1"]) for b in doc["beats"] if not b["heard"]["text"]]
    theirs = [(p["src0"], p["src1"]) for p in _silent(edl)]
    assert len(mine) == len(theirs) and all(m == pytest.approx(t, abs=0.55) for m, t in zip(mine, theirs))
    (problem,) = doc["problems"]
    assert "0:18" in problem and "No voice can be heard" in problem


def test_lines_all_through_a_moment_leave_its_rest_under_left_out(tmp_path, heard):
    """Somebody may be shouting all the time: the lines play, and what the cut would leave out is still listed."""
    ctx, _ = heard(_said("The door is off now. Somebody has to close that valve. Water runs over both bridges.", 13.2, 0.6, 0.58))
    _, doc = _storyboard(tmp_path, ctx)
    assert " ".join(b["heard"]["text"] for b in doc["beats"]).count(".") == 6
    (rest,) = [b for b in doc["left_out"] if not b["heard"]["text"]]
    assert rest["why"] == loud_moments.MORE and rest["at"]["t1"] == pytest.approx(33.0, abs=0.1)
    edl = build_edl(ctx)
    assert [(r["src0"], r["src1"]) for r in edl["left_out"]] == [pytest.approx((rest["at"]["t0"], rest["at"]["t1"]), abs=0.6)]


def test_a_no_to_that_line_leaves_the_countdown_and_the_launch(heard):
    ctx, _ = heard(REAL, edits={"schema": "rushes.edits/2", "cut": [3]})
    edl = build_edl(ctx)
    assert edl["kept_sentences"] == [0, 1, 2] and _played(edl, 18.0, 21.1) == 0 and _silent(edl)


@pytest.mark.parametrize("hidden", ["first", "middle", "last"])
def test_a_sentence_the_noise_hides_in_part_is_shown_once(tmp_path, heard, hidden):
    """Some of its words are heard: the loud moment ends where the others are, in the storyboard as in the cut."""
    line = _said("Watch out here it comes over the hill right now.", 12.6, 0.45, 0.4)
    roar, spans = {"first": ((6.0, 15.0), (15.3, 17.2)), "middle": ((13.4, 15.8), None), "last": ((15.0, 24.0), (12.6, 14.6))}[
        hidden
    ]
    spans = [spans] if spans else [(12.6, 13.0), (16.5, 17.2)]
    count = [("Three.", 1.0, 1.9), ("Two.", 3.2, 4.1)]
    ctx, _ = heard(line, spans=[(a, b) for _, a, b in count] + spans, count=count, loud=[roar])
    _, doc = _storyboard(tmp_path, ctx)
    at = sorted((b["at"]["t0"], b["at"]["t1"]) for b in doc["beats"])
    assert all(b <= c + 1e-6 for (_, b), (c, _) in zip(at, at[1:])), at
    edl = build_edl(ctx)
    loud = [(b["at"]["t0"], b["at"]["t1"]) for b in doc["beats"] if not b["heard"]["text"]]
    assert len(loud) == len(_silent(edl)) == (0 if hidden == "middle" else 1)
    assert _played(edl, line[0][1], line[-1][2]) == pytest.approx(line[-1][2] - line[0][1], abs=0.05)


@pytest.mark.parametrize("count", [[], [("Go.", 1.0, 1.9)]], ids=["nobody", "a little voice"])
def test_the_storyboard_hears_a_clip_in_which_nobody_is_heard_like_the_edit(tmp_path, heard, count):
    ctx, full = heard(REAL, spans=[(a, b) for _, a, b in count], count=count)
    got, doc = _storyboard(tmp_path, ctx)
    assert _text(got["words"]) == _text(full["words"]) != ""
    assert any("tower" in b["heard"]["text"] for b in doc["beats"])


def test_a_line_the_noise_hides_at_the_end_is_not_cut_off(tmp_path, heard):
    """A recogniser often leaves the full stop out there: the recording goes on for 20 s, and the launch stays."""
    ctx, _ = heard(_said("Here we go", 13.5, 0.4, 0.35))
    _, doc = _storyboard(tmp_path, ctx)
    assert "Here we go" in " ".join(b["heard"]["text"] for b in doc["beats"])
    assert any(not b["heard"]["text"] for b in doc["beats"]) and len(_silent(build_edl(ctx))) >= 1


@pytest.mark.parametrize("voice", [[], [(8.0, 8.3)]], ids=["nobody", "one word"])
@pytest.mark.parametrize("roar", [(6.0, 26.0), (11.0, 23.0)], ids=["all of the clip", "a part of it"])
def test_a_loud_clip_joined_to_talk_keeps_its_lines_with_a_storyboard_too(tmp_path, heard, monkeypatch, roar, voice):
    """By itself a clip that is loud all through has nothing to be loud against; the take has the voice of the other clip."""
    from rushes import hearing

    talk = [("We", 1.0, 1.9), ("start", 2.0, 2.9), ("now.", 3.0, 3.9)]
    at = 8.0 if voice else 12.0
    line = _said("Watch out it is coming down now.", at, 0.4, 0.35)
    y = _noise([roar], 26.0, [(a, b) for _, a, b in talk])
    y[6 * RATE :] += 0.02 * _noise([(0.0, 20.0)], 20.0, [])  # a loud room under it
    y = np.convolve(y, np.ones(8) / 4, "same").astype("float32")  # nothing near the end of the band, as in a real recording
    ctx, _ = heard(line, spans=[(1.0, 3.9), *voice], count=talk)
    clips = {"a.wav": (0.0, 6.0), "b.wav": (6.0, 26.0)}

    def where(wav):
        frames = sf.info(str(wav)).frames
        a, b = next((s for s in clips.values() if frames == int((s[1] - s[0]) * RATE)), (0.0, 26.0))
        return a, [(max(x, a) - a, min(z, b) - a) for x, z in [(1.0, 3.9), *voice] if x < b and z > a]

    def recognise(_ctx, wav, *_, **__):
        a, b = where(wav)[0], where(wav)[0] + sf.info(str(wav)).duration
        return [{"w": w, "t0": t0 - a, "t1": t1 - a} for w, t0, t1 in [*talk, *line] if a <= t0 < b]

    for module in ("rushes.voice_activity.speech_spans", "rushes.transcript_fit.speech_spans"):
        monkeypatch.setattr(module, lambda wav: where(wav)[1])
    monkeypatch.setattr(T, "faster_whisper", recognise)
    for name, (a, b) in clips.items():
        sf.write(ctx.take / name, y[int(a * RATE) : int(b * RATE)], RATE)
        r = read.look_at_file(
            ctx.take / name, ctx.take, ctx.take / "_rushes" / "hashes.json", ctx.take / "_rushes" / read.LOOK_DIR
        )
        read.hear_words(r, ctx.for_stage("storyboard"), 1)
    sf.write(ctx.w("voice.wav"), y, RATE)
    ctx.w("voice16.wav").unlink()
    write_artifact(ctx.w("ingest.json"), "ingest", {
        "main": str(ctx.take / "a.wav"), "duration": 26.0, "width": 1280, "height": 720, "fps": 25.0,
        "clips": [{"file": n, "t0": a, "t1": b} for n, (a, b) in clips.items()],
    })  # fmt: skip
    assert hearing._looked(ctx)
    T.transcribe(ctx.for_stage("transcribe"))
    record = json.loads(ctx.w("transcribe.json").read_text(encoding="utf-8"))
    words = json.loads(ctx.w("words.json").read_text(encoding="utf-8"))["words"]
    assert record["from"] == "storyboard"
    assert _text(words) == "We start now. Watch out it is coming down now."
    assert words[3]["t0"] == pytest.approx(at, abs=0.01)


@pytest.mark.parametrize(
    "settings", [{"cut.loud_moments": False}, {"cut.engine": "highlights"}, {"cut.engine": "silence"}], ids=str
)
def test_the_hint_is_no_speech_for_any_engine(heard, settings):
    from rushes.stages.captions import caption_stream

    ctx, _ = heard(ECHO)
    ctx.profile.values.update(settings)
    edl = build_edl(ctx)
    words = json.loads(ctx.w("words.json").read_text(encoding="utf-8"))["words"]
    assert 3 not in edl["kept_sentences"] and not any("data" in w[2] for w in caption_stream(words, edl, [])[0])


@pytest.mark.parametrize("engine", ["highlights", "silence"])
def test_a_doubtful_line_is_asked_about_with_every_engine(heard, engine):
    ctx, _ = heard(REAL)
    ctx.profile.values["cut.engine"] = engine
    edl = build_edl(ctx)
    assert 3 not in edl["kept_sentences"] or [u["sid"] for u in edl["unsure"]] == [3]
    assert engine == "highlights" or 3 in edl["kept_sentences"]


@pytest.mark.parametrize("keeps", [True, False])
def test_the_light_read_judges_the_words_also_without_loud_moments(tmp_path, heard, monkeypatch, keeps):
    ctx, _ = heard(ECHO)
    ctx.profile.values["cut.loud_moments"] = keeps
    sf.write(ctx.take / "take.wav", sf.read(ctx.w("voice16.wav"))[0], RATE)
    monkeypatch.setattr("rushes.stages.analyze._select_face", lambda ctx: (None, "not in this test"))
    (r,) = read.Reader(ctx, threads=2).read()["files"]
    assert _text([r["words"][i] for i in r["made_up"]]) == HINT and bool(r["loud"]) is keeps


def test_a_take_of_nothing_but_the_hint_asks_nothing(tmp_path, heard):
    ctx, _ = heard(ECHO, spans=[], count=[])
    _, doc = _storyboard(tmp_path, ctx)
    assert doc["problems"] == [] and not any("data" in b["heard"]["text"] for b in doc["beats"])


def test_an_ordinary_level_is_no_excuse(heard):
    """Music as loud as the voice is no loud moment: words written over it with no voice in them go, as before."""
    _, got = heard(REAL, loud=[])
    assert "tower" in _text(got["left"]) and "tower" not in _text(got["words"])
    assert loud_moments.find(_noise([], SECONDS, VOICE), RATE, got["words"]) == []


def test_a_damaged_list_of_unheard_words_counts_as_none(tmp_path):
    from rushes import hearing

    word = {"w": "Now", "t0": 1.0, "t1": 1.2}
    for k, (silent, good) in enumerate([([0], True), ([1], False), (["0"], False), (3, False), ([], True)]):
        path = tmp_path / f"{k}.json"
        path.write_text(json.dumps({"words": [word], "unvoiced": silent}), encoding="utf-8")
        assert (hearing.transcript(path) is not None) is good
