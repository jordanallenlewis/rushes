"""Where the video could not start or end, said on the storyboard before anything is made (#993): the rule is the final
check's own (``rushes.edges.unclean_words``)."""

from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from rushes import edges
from rushes.artifacts import read_artifact, write_artifact
from rushes.stages.cut import build_edl
from rushes.storyboard import bind, board, edits, pins, read
from rushes.storyboard.board import Plan
from rushes.storyboard.propose import Story, rules_plan
from rushes.voice_activity import voice_envelope
from tests.storyboard_look import profile, spoken, words_of
from tests.test_edges import _cut_ctx, _qa_edges_hands_off
from tests.test_storyboard_bind import approved, part

from .conftest import has_ffmpeg

# (word, start, end): between the sentences a real pause, 0.12 s, and none at all
SPEC = [
    ("Hello", 1.0, 1.3), ("there", 1.4, 1.7), ("everyone.", 1.8, 2.4),
    ("So", 3.6, 3.8), ("today", 3.8, 4.2), ("we", 4.3, 4.5), ("begin.", 4.6, 5.1),
    ("This", 5.22, 5.5), ("is", 5.5, 5.7), ("new.", 5.7, 6.2),
    ("Nobody", 6.2, 6.6), ("knew", 6.7, 7.0), ("it.", 7.1, 7.6),
    ("Thanks", 8.8, 9.1), ("everyone.", 9.4, 9.8),
]  # fmt: skip
END = 11.0


@pytest.fixture(autouse=True)
def tones_are_a_voice(monkeypatch):
    """The voice is made of tones, which a speech detector takes for noise: the level alone decides."""
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda path: None)


def _take(tmp_path):
    """The words with a voice on each of them; words without a gap run into each other."""
    return _cut_ctx(tmp_path, SPEC, [(a, b) for _, a, b in SPEC], END)


def _found(ctx, **more):
    words = read_artifact(ctx.w("words.json"), "words")
    room = edges.room_of(ctx.profile.get) | more
    return edges.unclean_words(words, voice_envelope(ctx.w("voice.wav")), END, room, 30.0)


def test_a_word_in_running_speech_is_neither_a_start_nor_an_end(tmp_path):
    got = _found(_take(tmp_path))
    said = [w for w, _, _ in SPEC]
    assert {said[k] for k in got["starts"]} == {"today", "is", "new.", "Nobody"}
    assert not {2, 12, 14} & got["ends"].keys()  # a pause, and quiet to the end of the recording
    assert got["ends"][9] == edges.RUNS_ON and got["ends"][13] == edges.UNFINISHED


def test_without_a_held_picture_the_pause_itself_has_to_be_there(tmp_path):
    k = 7  # "This", 0.12 s after the word before it
    ctx = _take(tmp_path)
    assert k not in _found(ctx)["starts"]  # the render holds the first picture for the rest of the beat
    assert _found(ctx, hold=False)["starts"][k] == edges.RUNS_ON


def test_a_recording_that_stops_on_the_word_has_no_end_there(tmp_path):
    ctx = _cut_ctx(tmp_path, SPEC, [(a, b) for _, a, b in SPEC], 9.85)
    words = read_artifact(ctx.w("words.json"), "words")
    got = edges.unclean_words(words, voice_envelope(ctx.w("voice.wav")), 9.85, edges.room_of(ctx.profile.get), 30.0)
    assert got["ends"][14] == edges.SOURCE_ENDS


@pytest.mark.parametrize("fps", [30.0, 25.0, 24.0, 0.0])
@pytest.mark.parametrize("tail", [0.3, 0.7], ids=["short-vertical", "talking-head"])
def test_a_sentence_with_a_pause_after_it_is_an_end_wherever_its_word_time_falls(tmp_path, tail, fps):
    """The word ends anywhere between two frames; the next voice comes after 0.35 to 0.8 s, or not at all."""
    refused = []
    for n, pause in enumerate((0.35, 0.41, 0.47, 0.53, 0.62, 0.71, 0.8, 1.5)):
        for k in range(6):
            t = round(2.4 + 0.0067 * (k + n), 4)
            spec = [("It", 1.0, 1.4), ("floats.", 1.5, t), ("Now", t + pause, t + pause + 0.5), ("we", t + pause + 0.6, 4.6)]
            (folder := tmp_path / f"{n}-{k}").mkdir()
            ctx = _cut_ctx(folder, spec, [(a, b) for _, a, b in spec], 6.0)
            words = read_artifact(ctx.w("words.json"), "words")
            room = edges.room_of(ctx.profile.get) | {"tail": tail}
            got = edges.unclean_words(words, voice_envelope(ctx.w("voice.wav")), 6.0, room, fps)
            refused += [(pause, t, got["ends"][1])] if 1 in got["ends"] else []
    assert refused == []


def test_a_beat_short_by_less_than_a_millisecond_is_held(tmp_path):
    """0.2996 s is not the 0.3 s the final check asks for: rounded up, the cut held no picture and the check failed."""
    info = {"onset": 1.0, "last_word_t1": 31.9921875}
    got = edges.edge_report([{"src0": 0.8, "src1": 32.2917}], info, 40.0)
    assert (got["lead_s"], got["tail_s"]) == (0.2, 0.299)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("side", ["start", "end"])
def test_the_final_check_says_the_same(tmp_path, side):
    """Every word as the first (or last) one of an approved storyboard: cut, joined and measured by the final check."""
    odd = {}
    for k in range(len(SPEC)):
        folder = tmp_path / str(k)
        folder.mkdir()
        ctx = _take(folder)
        span = (SPEC[k][1], SPEC[-1][2]) if side == "start" else (SPEC[0][1], SPEC[k][2])
        if span[1] - span[0] < 0.5:
            continue
        doc = approved([part(1, *span)], SPEC)
        words = read_artifact(ctx.w("words.json"), "words")
        pins.write(ctx.work, bind.pins_of(doc, bind.fit(doc, words, read_artifact(ctx.w("ingest.json"), "ingest"))))
        edl = build_edl(ctx)
        edl["edges"]["override"] = False  # an approved ending passes as it is; here the sound is asked
        write_artifact(ctx.w("edl.json"), "edl", edl)
        _, facts = _qa_edges_hands_off(ctx, edl)
        if facts[side]["ok"] is (k in _found(ctx)[f"{side}s"]):
            odd[k, SPEC[k][0]] = facts[side]
    assert not odd


# ------------------------------------------------------------------------------------------------------ the proposal
def _sketch(starts=(), ends=(), texts=None, plan=None, why=edges.RUNS_ON):
    look = spoken(texts) if texts else spoken()
    row = look["files"][0]
    row["edges"] = {"starts": {str(k): edges.RUNS_ON for k in starts}, "ends": {str(k): why for k in ends}}
    prof = profile()
    board.number_shots(look)
    units = board.units_of(look, prof)
    return units, board.lay_out(look, units, plan or rules_plan(look, units, prof), prof), row


def test_the_sketch_opens_and_ends_where_the_sound_allows_it():
    units, doc, row = _sketch()
    assert doc["beats"][0]["at"]["t0"] == 0.0 and doc["beats"][-1]["at"]["t1"] == row["words"][-1]["t1"]
    last = len(row["words"]) - 1
    _, doc, row = _sketch(starts=[0], ends=[last])
    first, end = doc["beats"][0], doc["beats"][-1]
    assert first["heard"]["text"].startswith("This boat was under water")
    assert end["heard"]["text"].endswith("in the harbour.")
    assert {b["why"].lower() for b in doc["left_out"]} == {board.NO_START, board.NO_END}
    said = edits.words_of(doc, {"talk.mp4": row["words"]}, {"talk.mp4": row["edges"]})
    assert "edges" not in edits.resolve(doc, said, {}), "nothing to say about the proposal itself"


def test_a_whole_last_sentence_stays_when_the_recording_stops_after_it():
    """Nothing is cut off there and an approved ending passes the final check: only the page mentions it, with the true reason."""
    texts = ["This boat was under water for eleven years .", "It lay in the harbour .", "Thanks for watching ."]
    _, plain, row = _sketch(texts=texts)
    last = len(row["words"]) - 1
    _, doc, row = _sketch(ends=[last], texts=texts, why=edges.SOURCE_ENDS)
    assert [b["heard"]["text"] for b in doc["beats"]] == [b["heard"]["text"] for b in plain["beats"]] and doc["left_out"] == []
    said = edits.words_of(doc, {"talk.mp4": row["words"]}, {"talk.mp4": row["edges"]})
    (note,) = edits.resolve(doc, said, {})["edges"]
    assert edits.edge_text(note, said).startswith("The end may sound cut off: the recording stops right after the last word.")


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_an_approved_ending_is_never_refused(tmp_path):
    """So no note may say that the video cannot end there: it says how it will sound."""
    for k in (2, 3, 9, 14):
        folder = tmp_path / str(k)
        folder.mkdir()
        ctx = _cut_ctx(folder, SPEC, [(a, b) for _, a, b in SPEC], 9.85)  # and the recording stops on the last word
        words = read_artifact(ctx.w("words.json"), "words")
        doc = approved([part(1, SPEC[0][1], SPEC[k][2])], SPEC)
        pins.write(ctx.work, bind.pins_of(doc, bind.fit(doc, words, read_artifact(ctx.w("ingest.json"), "ingest"))))
        edl = build_edl(ctx)
        assert _qa_edges_hands_off(ctx, edl)[1]["end"]["ok"], SPEC[k][0]


def test_the_small_first_word_stays_where_the_next_one_has_no_pause():
    texts = ["So the boat lay there for eleven years .", "And it floats again today ."]
    assert _sketch(texts=texts)[1]["beats"][0]["heard"]["text"].startswith("The boat lay")
    doc = _sketch(starts=[1], texts=texts)[1]
    assert doc["beats"][0]["heard"]["text"].startswith("So the boat lay") and doc["beats"][0]["at"]["t0"] == 0.0


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("run_in", [True, False], ids=["no-pause", "pause"])
@pytest.mark.parametrize("front", ["So.", "Now then.", "Well.", "And now.", "And. So.", "Right."])
def test_a_small_first_word_with_a_full_stop_is_judged_by_the_sound_too(tmp_path, front, run_in):
    """ "So. Today we look ..." without a pause: the final check fails a video that opens on "Today"."""
    spec, t = [], 1.0
    for line in (front, "Today we look at the old boat.", "It was under water for eleven years.", "Now it floats again."):
        for w in line.split():
            spec.append((w, round(t, 2), round(t + 0.3, 2)))
            t += 0.3 if line == front and run_in else 0.4
        t += 0.0 if line == front and run_in else 0.9
    end = spec[-1][2] + 1.5
    ctx = _cut_ctx(tmp_path, spec, [(a, b) for _, a, b in spec], end)
    words = read_artifact(ctx.w("words.json"), "words")
    found = edges.unclean_words(words, voice_envelope(ctx.w("voice.wav")), end, edges.room_of(ctx.profile.get), 30.0)
    look, prof = spoken(["x ."]), profile()
    look["files"][0] |= {"words": words, "duration": end, "edges": found}
    board.number_shots(look)
    units = board.units_of(look, prof)
    doc = board.lay_out(look, units, rules_plan(look, units, prof), prof)
    first = doc["beats"][0]
    assert first["heard"]["text"].startswith(front if run_in else "Today we look")
    doc = approved([part(1, first["at"]["t0"], doc["beats"][-1]["at"]["t1"])], spec)
    pins.write(ctx.work, bind.pins_of(doc, bind.fit(doc, words, read_artifact(ctx.w("ingest.json"), "ingest"))))
    ok, facts = _qa_edges_hands_off(ctx, build_edl(ctx))
    assert ok, facts


def test_a_part_that_opens_on_the_word_after_a_small_sentence_is_in_reach():
    """ "So." itself runs on from what was said before, the sentence after it does not."""
    texts = [
        "The boat was very old .",
        "So .",
        "Today we look at the harbour and at all of the boats in it .",
        "It floats again .",
    ]
    units, doc, row = _sketch(starts=[0, 5], texts=texts)
    assert doc["beats"][0]["heard"]["text"].startswith("Today we look")


def test_half_of_the_video_never_goes_for_a_pause():
    texts = ["This boat was under water for eleven years and nobody came .", "It floats ."]
    _, doc, row = _sketch(starts=[0], texts=texts)
    assert doc["beats"][0]["at"]["t0"] == 0.0
    said = edits.words_of(doc, {"talk.mp4": row["words"]}, {"talk.mp4": row["edges"]})
    (note,) = edits.resolve(doc, said, {})["edges"]
    assert note["side"] == "start" and note["why"] == edges.RUNS_ON  # so the page says it


def test_half_of_the_video_never_goes_however_often_the_plan_is_settled():
    """The proposal looks at its start and end more than once: what an earlier look left out counts as gone."""
    texts = [
        "This boat was under water .",
        "Two divers found her keel .",
        "Oak planks hold very long .",
        "Nobody believed our first plan .",
        "A crane lifted everything up .",
        "Fresh paint dries within days .",
        "Children named every single rope .",
        "Tomorrow she sails again north .",
    ]
    size = len(words_of(texts[:1]))
    bad = [k * size for k in range(2)], [k * size + size - 1 for k in range(5, 8)]  # no start in two lines, no end in three
    units, _, _ = _sketch(*bad, texts=texts)
    look, prof = spoken(texts), profile()
    story, plan = (
        Story(SimpleNamespace(profile=prof, take=None), look, units, lambda *a, **k: None),
        rules_plan(look, units, prof),
    )
    assert list(plan.drop.values()) == [board.NO_START] * 2  # three more would be over half
    seconds = {u["n"]: u["s"] for u in units}
    for _ in range(3):
        story.settle(plan)
        assert sum(s for n, s in seconds.items() if n not in plan.drop) >= 0.5 * sum(seconds.values())
    assert list(plan.drop.values()) == [board.NO_START] * 2


def test_a_chosen_order_is_checked_too():
    units, _, _ = _sketch()
    ids = [u["n"] for u in units]
    word = next(u["idx"][0] for u in units if u["n"] == ids[-1])
    look_units, _, _ = _sketch(starts=[word])
    plan = Plan(order=[ids[-1], *ids[:-1]])
    board.clean_edges(plan, {u["n"]: u for u in look_units})
    assert plan.drop == {ids[-1]: board.NO_START}
    plan.order = ids
    board.clean_edges(plan, {u["n"]: u for u in look_units})
    assert plan.drop == {}  # the line no longer opens the video


# --------------------------------------------------------------------------------------------------------- the read
def test_the_read_says_where_the_video_cannot_start(tmp_path):
    ctx = _take(tmp_path)
    folder = tmp_path / "look"
    folder.mkdir()
    y, rate = sf.read(ctx.w("voice.wav"), dtype="float32")
    for name in (read.VOICE, "voice24.wav"):
        sf.write(folder / name, y.astype(np.float32), rate)
    row = {"dir": str(folder), "duration": END, "fps": 30.0, "path": "take.mp4", "name": "take.mp4"}
    words = read_artifact(ctx.w("words.json"), "words")
    got = read.edge_words(row, words, ctx.profile)
    assert got["starts"].keys() == {"4", "8", "9", "10"}
    tag = read.edges_tag(ctx.profile)
    assert read.edges_kept(folder, words, tag) == got  # the page reads what the read left
    (folder / read.VOICE).unlink()
    assert read.edge_words(row, words, ctx.profile) == got  # and a second read measures nothing
    assert read.edges_kept(folder, words[1:], tag) == read.edges_kept(folder, words, None) == {}, (
        "other words: nothing is known about them"
    )
