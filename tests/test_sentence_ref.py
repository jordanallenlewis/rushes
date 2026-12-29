"""A sentence named by its place or its words ("remove the last sentence") is looked up in the finished video, on every way
in: typed to the agent, `rushes thread say`, `rushes feedback parse` and a note. The playhead never stands in for it."""

from __future__ import annotations

import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rushes import conversation, directions, notes, sentence_ref, thread
from rushes import feedback as fb
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load

from .test_feedback import _cli
from .test_review_pack import _write_run

# Said in this order; the video leaves the fourth out and plays the last one (5) before the one said before it (4).
SAID = [
    "Hello and welcome.",
    "Today I show two things.",
    "The first thing is the dog.",
    "Wait, that was wrong.",
    "It is a repeat, you know.",
    "That is the whole idea.",
]
ORDER = [0, 1, 2, 5, 4]  # sentence ids in the order of the finished video
SENTENCES = [{"id": i, "t0": i * 2 + 0.2, "t1": i * 2 + 1.8, "text": t} for i, t in enumerate(SAID)]


def _piece(n, sids, out0, **more):
    src0 = sids[0] * 2.0
    long = 2.0 * len(sids)
    inside = [{"sid": s, "src0": s * 2 + 0.2, "src1": s * 2 + 1.8} for s in sids]
    where = {"src0": src0, "src1": src0 + long, "out0": out0, "out1": out0 + long}
    return {"id": f"cut:000000{n}", "rev": f"0000000{n}", "sids": sids, "sentences": inside, **where, **more}


PACK = {"cuts": [_piece(1, [0, 1, 2], 0.0), _piece(2, [5], 6.0), _piece(3, [4], 8.0)], "removed": [], "runtime": 10.0}
ANYWHERE = st.floats(0, 12)


def _sid(text, at=3.0, pack=PACK, sentences=SENTENCES):
    found = sentence_ref.find(text, pack, sentences, at=at)
    return found.row.sid if found and found.row else None


NAMED = [
    ("remove the last sentence", 4),
    ("Remove the last sentence.", 4),
    ("please delete the final line", 4),
    ("Could you remove the last sentence?", 4),
    ("take the last sentence out", 4),
    ("take out the last sentence please", 4),
    ("remove last sentence", 4),
    ("remove the last sentence\u2026", 4),
    ("ok, remove the last sentence", 4),
    ("remove the last sentence now please :)", 4),
    ("we don't need the last sentence", 4),
    ("remove the sentence before the last", 5),
    ("erase the last sentence", 4),
    ("scrap the last sentence", 4),
    ("get the last sentence out", 4),
    ("I want you to remove the last sentence", 4),
    ("get rid of the very last sentence of the video", 4),
    ("remove the first sentence", 0),
    ("cut the second sentence", 1),
    ("drop the 2nd sentence", 1),
    ("cut out the fourth sentence", 5),
    ("remove sentence 3", 2),
    ("remove sentence number three", 2),
    ("remove line 4 of this video", 5),
    ("remove the second to last sentence", 5),
    ("remove the second-last sentence", 5),
    ("remove the next to last sentence", 5),
    ("remove the penultimate sentence", 5),
    ("remove the third from last sentence", 2),
    ("remove “That is the whole idea.”", 5),
    ('remove the sentence "whole idea"', 5),
    ("remove the sentence that says 'you know'", 4),
]


@pytest.mark.parametrize(("text", "sid"), NAMED)
def test_a_sentence_is_found_by_its_place_or_its_words(text, sid):
    assert _sid(text) == sid


@given(st.sampled_from(NAMED), ANYWHERE)
def test_a_named_sentence_is_the_same_wherever_the_playhead_is(named, at):
    text, sid = named
    assert _sid(text, at) == sid
    note = notes.resolve({"t": at, "text": text}, PACK, SENTENCES, lambda k: None)
    assert note["status"] == "applied" and note["cut"] == [sid]
    (change,) = directions.parse(text, PACK, at=at, sentences=SENTENCES)["changes"]
    assert change["decision"]["sid"] == sid


@pytest.mark.parametrize(
    ("at", "before", "after"),
    [
        (0.0, None, 0),  # before the first word
        (0.5, None, 1),
        (3.0, 0, 2),
        (3.9, 1, 2),  # in the pause after the second one
        (7.0, 2, 4),  # the video's order, not the recording's
        (9.0, 5, None),
        (99.0, 4, None),
    ],
)
def test_previous_and_next_are_seen_from_the_playhead(at, before, after):
    for way in ("remove the previous sentence", "cut the sentence before this one"):
        assert _sid(way, at) == before
    for way in ("remove the next sentence", "cut the sentence after this", "drop the following line"):
        assert _sid(way, at) == after
    assert "Move the playhead" in sentence_ref.find("remove the next sentence", PACK, SENTENCES).ask


UNCLEAR = [
    ("remove sentence 9", "The video has 5 sentences"),
    ("remove sentence 0", "The video has 5 sentences"),
    ("remove the sentence “is the”", "sentence 3"),  # two of them say it
    ("remove “you know”", "Do you mean sentence 5"),  # only a part of what is said
    ("remove the sentence “good night”", "No sentence in the video says “good night”"),
    ("cut the sentence about the dog", "Do you mean sentence 3"),
    ("remove the last two sentences", "One sentence at a time"),
    ("remove the first and last sentence", "sentence 1"),
    ("remove the last sentence and the first one", "sentence 1"),
    ("remove the last sentence of the intro", "Do you mean sentence 5"),
    ("cut the last sentence, it drags", "Do you mean sentence 5"),
    ("remove the last part", "Do you mean sentence 5"),
    ("remove part 2", "Do you mean sentence 2"),
    ("cut the boring sentence", "Which sentence do you mean?"),
    ("the last sentence is unnecessary", "Do you mean sentence 5"),
    ("remove all sentences", "Which sentence do you mean?"),
    ("remove the last sentence and make the captions bigger", "Do you mean sentence 5"),
    ("cut the last sentence, the music is too loud", "Do you mean sentence 5"),
    ("make the captions bigger and remove the last sentence", "Do you mean sentence 5"),
    ("trim the last sentence", "Do you mean sentence 5"),
    ("the last sentence should go", "Do you mean sentence 5"),
    ("remove the last one", "Do you mean sentence 5"),
    ("remove sentence 1 and remove sentence 2", "One"),
    ("remove the sentence at 12 seconds", "Which sentence do you mean?"),
    ("remove the sentence, hello and welcome", "Do you mean sentence 1"),
    ("remove the sentence at 9s", "Which sentence do you mean?"),
    ("remove the sentence hello and welcome", "Do you mean sentence 1"),
    ("remove the sentence: hello and welcome", "Do you mean sentence 1"),
    ("delete the line that is the whole idea", "sentence 4"),
    ("cut the line it is a repeat", "Do you mean sentence 5"),
    ("remove the sentence near the end", "Which sentence do you mean?"),
    ("cut the part I repeat myself", "Do you mean sentence 5"),
    ("drop the sentence we end on", "Which sentence do you mean?"),
    ("delete everything after the second sentence", "One sentence at a time"),
    ("remove the last 2 sentences", "One sentence at a time"),
    ("remove sentence 1.5", "Which sentence do you mean?"),
    ("the last sentence is bad, cut it", "Do you mean sentence 5"),
    ("I repeat myself in the last sentence, cut that", "Do you mean sentence 5"),
    ("cut it, the last sentence", "Do you mean sentence 5"),
    ("the last sentence is wrong, remove this", "Do you mean sentence 5"),
    ("the first sentence is boring. Remove it", "Do you mean sentence 1"),
    ("The last sentence drags. Remove it", "Do you mean sentence 5"),
    ("sentence 3 is wrong, delete it", "Do you mean sentence 3"),
    ("the sentence about the dog is dull, cut it", "Do you mean sentence 3"),
    ("remove the last", "Do you mean sentence 5"),
    ("the last sentence is too long, cut it", "Do you mean sentence 5"),
    ("the last sentence, cut it", "Do you mean sentence 5"),
    ("sentence 5 is bad. remove it.", "Do you mean sentence 5"),
    ("I hate the last sentence, remove it", "Do you mean sentence 5"),
    ("“that is the whole idea”, cut it", "Do you mean sentence 4"),
    ("cut it, I mean the last sentence", "Do you mean sentence 5"),
    ("cut this? no, the last one", "Do you mean sentence 5"),
    ("cut that, the hello bit", "Do you mean sentence 1"),
    ("cut this, then the last sentence", "Do you mean sentence 5"),
    ("cut that hello sentence", "Do you mean sentence 1"),
    ("I say hello twice, cut it", "Do you mean sentence 1"),
    ("number 3 is bad, cut it", "Do you mean sentence 3"),
    ("#3 is bad, cut it", "Do you mean sentence 3"),
    ("3 is wrong, cut it", "Do you mean sentence 3"),
    ("I don't need the first sentence, cut it", "Do you mean sentence 1"),
    ("the last sentence sounds off so cut it", "Do you mean sentence 5"),
    ("last sentence: cut it", "Do you mean sentence 5"),
    ("go to the last sentence and cut it", "sentence 5"),
    ("that is the whole idea, cut that sentence", "Do you mean sentence 4"),
    ("cut that dog thing", "Do you mean sentence 3"),
    ("cut it, the dog one", "Do you mean sentence 3"),
    ("cut it, the one at the end", "Which sentence do you mean?"),
    ("cut that, the thing about the dog", "Do you mean sentence 3"),
    ("cut these two sentences", "One sentence at a time"),
    ("cut this dog sentence", "Do you mean sentence 3"),
]


@pytest.mark.parametrize(("text", "asked"), UNCLEAR)
def test_unclear_is_a_question_and_names_nothing(text, asked):
    for at in (0.0, 3.0, 9.0):
        got = directions.parse(text, PACK, at=at, sentences=SENTENCES)
        assert not got["understood"] and got["refused"] and got["changes"] == [] and asked in got["ask"], got
        note = notes.resolve({"t": at, "text": text}, PACK, SENTENCES, lambda k: None)
        assert note["status"] == "needs_pick" and "cut" not in note and asked in note["why"], note


def test_asked_not_to_cut_nothing_is_cut():
    got = directions.parse("don't remove the last sentence", PACK, at=3.0, sentences=SENTENCES)
    assert got["refused"] and got["changes"] == [] and "Nothing is cut" in got["ask"]
    assert "cut" not in notes.resolve({"t": 3.0, "text": "don't remove the last sentence"}, PACK, SENTENCES, lambda k: None)
    negated = notes.resolve({"t": 3.0, "text": "this is not unnecessary"}, PACK, SENTENCES, lambda k: None)
    assert negated["status"] == "needs_pick" and "cut" not in negated


def test_a_question_can_be_answered_as_it_says():
    ask = directions.parse("cut the sentence about the dog", PACK, at=0.0, sentences=SENTENCES)["ask"]
    said = ask.split("say “")[1].split("”")[0]
    assert _sid(said) == 2


AMBIGUOUS = [
    *(f"remove this {thing}" for thing in "logo text blur background image scene map breath cut".split()),
    "delete this project",
    "cut this dead air",
    "cut this faster",
    "cut this better",
    "cut this if it's too long",
    "drop this lower",
    "0:08: cut it",
    "8 seconds in, cut it",
    "last is bad, cut it",
    "my intro is boring, cut it",
    "this caption is wrong, delete it",
    "there is a long pause, cut it",
    "cut this, i mean the music",
    "cut this, but keep the first half",
    "cut this. Just kidding",
    "cut this and make the captions bigger",
    "cut this and no music",
    "cut this, it drags",
    "no music and cut this",
    "cut it",
    "cut this?",
    "cut this nonsense",
    "cut this intro",
    "cut this, we say it later",
    "cut these",
    "cut all this",
    "we don't need that",
    "cut that out",
    "cut this, I said it before",
    "cut this, it is all wrong",
    "cut this first",
    "remove this sentence, I repeat it later",
    "cut this bit, it is a repeat of the first one",
    "I think we should cut this",
    "cut this for me please",
    "could you cut this out of the video",
    "cut this right now",
    "cut this it's bad",
    "cut this (repeat)",
    "I said this already, cut it",
    "cut that whole bit",
    "remove this because both takes are bad",
    "cut that boring sentence",
    "it's boring, cut it",
    "cut 5",
    "cut it at the end",
    "the intro is boring, cut it",
    "where I say hello, cut it",
    "at the end, cut the line",
    "go to the end and cut it",
    "should we cut this",
    "why cut this",
    "did you cut this",
    "unnecessary to cut this",
    "cut this pause",
    "cut this short",
    "near the end of the video cut this",
    "at 12 seconds, cut this",
    "cut that one about the dog",
    "cut this, no, don't",
    "cut this? never",
    "we don't need this cut",
    "we do not need this gone",
    "cut this, no wait, leave it",
    "this sentence isn't unnecessary",
    "remove this 2 seconds",
]


@pytest.mark.parametrize("text", AMBIGUOUS)
def test_ambiguous_cut_asks_before_any_part_is_applied(text):
    got = directions.parse(text, PACK, at=3.0, sentences=SENTENCES)
    assert got.get("ask") and got["refused"] and not got["changes"], got
    note = notes.resolve({"t": 3.0, "text": text}, PACK, SENTENCES, lambda k: 1)
    assert note["status"] == "needs_pick" and "cut" not in note and "key" not in note, note


@pytest.mark.parametrize(
    "text",
    [
        "remove this",
        "cut this line",
        "cut this part",
        "cut this bit please",
        "remove the sentence",
        "cut here",
        "cut the current sentence",
        "cut the sentence on screen",
        "cut the sentence I'm on",
        "we don't need this sentence",
        "this is unnecessary",
        "ok, cut this",
    ],
)
def test_this_still_means_what_is_on_screen(text):
    note = notes.resolve({"t": 3.0, "text": text}, PACK, SENTENCES, lambda k: None)
    assert note["status"] == "applied" and note["cut"] == [1]


@pytest.mark.parametrize(
    "text",
    [
        "remove the intro",
        "cut to the chase",
        "remove the map",
        "the map is unnecessary",
        "remove the pause before the last sentence",
        "remove the last word of the last sentence",
        "I need this",
    ],
)
def test_unrelated_requests_do_not_cut_speech(text):
    note = notes.resolve({"t": 3.0, "text": text}, PACK, SENTENCES, lambda k: None)
    assert note["status"] == "not_understood" and "cut" not in note


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("leave this longer", "hold_longer"),
        ("cut the music in the second part", "no_music"),
        ("remove the zoom on the last sentence", "no_zoom"),
        ("no captions in the first part, they are too big", "captions_smaller"),
        ("the pauses are too long in the last part", "tighter"),
    ],
)
def test_a_request_about_something_else_there_is_not_about_the_sentence(text, intent):
    note = notes.resolve({"t": 3.0, "text": text}, PACK, SENTENCES, {"cut.max_pause": 0.6, "captions.size": 0.05}.get)
    assert note.get("intent") == intent and "cut" not in note and "Do you mean" not in note.get("why", "")


def test_a_sentence_to_put_back_is_not_guessed_from_the_playhead():
    pack = {**PACK, "removed": [{"id": "removed:0000001", "sid": 3, "src0": 6.2, "src1": 7.8, "text": SAID[3]}]}
    here = notes.resolve({"t": 6.0, "text": "put it back"}, pack, SENTENCES, lambda k: None)
    assert here["status"] == "applied" and here["keep"] == [3]
    named = notes.resolve({"t": 6.0, "text": "restore the last sentence"}, pack, SENTENCES, lambda k: None)
    assert named["status"] == "needs_pick" and "keep" not in named and "cut" not in named


def test_a_line_of_a_caption_is_the_captions():
    pack = {**PACK, "captions": [{"id": "caption:0000001", "t0": 2.0, "t1": 4.0, "text": "x"}]}
    for text in ("remove the first line of the caption", "remove the caption line"):
        note = notes.resolve({"t": 3.0, "text": text}, pack, SENTENCES, lambda k: None)
        assert note["intent"] == "hide_caption" and note["reject"] == "caption:0000001"


def test_the_opening_copy_of_a_later_line_is_asked_about():
    copy = _piece(9, [5], 0.0, cold_open=True)
    later = [{**c, "out0": c["out0"] + 2, "out1": c["out1"] + 2} for c in PACK["cuts"]]
    pack = {**PACK, "cuts": [copy, *later]}
    got = sentence_ref.find("remove the first sentence", pack, SENTENCES, at=0.0)
    assert got.row is None and {r.sid for r in got.options} == {0, 5} and "preview" in got.ask
    assert _sid("remove the last sentence", pack=pack) == 4 and _sid("remove sentence 4", pack=pack) == 5


def test_a_sentence_in_two_pieces_counts_once():
    a, b = _piece(1, [0], 0.0), _piece(2, [0, 1], 2.0)
    rows = sentence_ref.played({"cuts": [a, b]}, SENTENCES)
    assert [(r.n, r.sid) for r in rows] == [(1, 0), (2, 1)]


def test_quoted_words_may_hold_an_and_and_two_requests_go_together():
    said = [*SENTENCES[:5], {**SENTENCES[5], "text": "Salt and pepper, then stir."}]
    (one,) = directions.parse('remove the sentence "salt and pepper, then stir"', PACK, at=0.0, sentences=said)["changes"]
    assert one["decision"]["sid"] == 5
    both = directions.parse("remove the first sentence and put the captions at the top", PACK, at=9.0, sentences=SENTENCES)
    assert [c.get("profile") or c["decision"]["sid"] for c in both["changes"]] == [0, {"captions.position": 0.2}]
    half = directions.parse("remove the first sentence and sing a song", PACK, at=9.0, sentences=SENTENCES)
    assert half["changes"] == []


def test_no_video_and_no_words():
    assert _sid("remove the last sentence", pack={"cuts": []}) is None
    assert "no sentence" in sentence_ref.find("remove the last sentence", {"cuts": []}).ask
    assert _sid("remove the last sentence", sentences=None) == 4  # an old run without sentences.json


# ---------------------------------------------------------------------------------------------- a real run on disk


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    take, run = tmp_path / "take", tmp_path / "run"
    take.mkdir()
    said = [s.split() for s in SAID]
    words, sentences, n = [], [], 0
    for i, line in enumerate(said):
        step = 1.6 / len(line)
        rows = [{"w": w, "t0": i * 2 + 0.2 + k * step, "t1": i * 2 + 0.2 + (k + 0.9) * step} for k, w in enumerate(line)]
        words += rows
        sentences.append({"id": i, "t0": i * 2 + 0.2, "t1": i * 2 + 1.8, "text": SAID[i], "w0": n, "w1": n + len(line) - 1})
        n += len(line)
    _write_run(run, (words, sentences, 12.0, 30.0, 30.0, [0, 1, 2, 4, 5], [], []), [], [])
    return Ctx(take, run, load("talking-head"))


def _cut(ctx):
    path = ctx.take / "edits.json"
    return read_artifact(path, "edits").get("cut", []) if path.exists() else []


@pytest.mark.parametrize("at", [None, 0.0, 3.0, 9.5])
def test_the_last_sentence_goes_wherever_the_playhead_is(ctx, at):
    said = conversation.turn(ctx, "change", "remove the last sentence", at, None, None)
    assert _cut(ctx) == [5], said["reply"]
    assert said["reply"]["status"] == "applied" and "That is the whole idea." in said["reply"]["text"]
    assert said["reply"]["undoable"] and said["rerun_from"] == "cut"
    conversation.turn(ctx, "undo", "Undo", None, None, said["reply"]["id"])
    assert _cut(ctx) == []


def test_the_command_line_reads_it_the_same(ctx, capsys):
    where = [str(ctx.take), "--out", str(ctx.outdir)]
    rc, env = _cli(capsys, "feedback", "parse", *where, "--text", "remove the last sentence", "--at", "3")
    assert rc == 0 and env["data"]["understood"] and env["data"]["changes"][0]["decision"]["sid"] == 5
    assert _cut(ctx) == []  # parse writes nothing
    rc, env = _cli(capsys, "thread", "say", *where, "--text", "remove the last sentence", "--at", "3")
    assert rc == 0 and env["data"]["reply"]["status"] == "applied" and _cut(ctx) == [5]


def test_a_note_in_the_feedback_file_reads_it_the_same(ctx):
    write_artifact(ctx.take / "feedback.json", "feedback", {"notes": [{"t": 3.0, "text": "remove the last sentence"}]})
    got = fb.apply_to_run(ctx, ctx.profile)
    assert got["notes"][0]["status"] == "applied" and _cut(ctx) == [5]


@pytest.mark.parametrize("say", ["chat", "thread"])
def test_an_unclear_one_is_asked_about_and_nothing_is_written(ctx, say):
    text = "cut the sentence about the dog"
    turn = (
        conversation.turn(ctx, "change", text, 9.0, None, None) if say == "chat" else thread.say(ctx, ctx.profile, text, at=9.0)
    )
    assert turn["reply"]["status"] == "unchanged" and turn["next"] is None
    assert "Do you mean sentence 3" in turn["reply"]["text"] and "NOT applied" not in turn["reply"]["text"]
    assert _cut(ctx) == [] and not fb.read_doc(ctx.take).get("notes")
    conversation.turn(ctx, "change", "remove sentence 3", 9.0, None, None)
    assert _cut(ctx) == [2]


def test_a_model_is_never_asked_which_sentence(ctx, monkeypatch):
    monkeypatch.setattr(fb, "propose", lambda *a, **k: pytest.fail("a model was asked"))
    conversation.turn(ctx, "change", "remove the last two sentences", 1.0, None, None)
    thread.say(ctx, ctx.profile, "remove the last two sentences", at=1.0, llm=True)
    assert _cut(ctx) == []


def test_this_without_a_playhead_is_a_question(ctx):
    turn = conversation.turn(ctx, "change", "cut this", None, None, None)
    assert _cut(ctx) == [] and "Move the playhead" in turn["reply"]["text"]


def test_this_sentence_without_a_playhead_is_the_one_of_the_selected_piece():
    one, three = PACK["cuts"][1]["id"], PACK["cuts"][0]["id"]
    (change,) = directions.parse("cut this sentence", PACK, selected=one, sentences=SENTENCES)["changes"]
    assert change["decision"]["sid"] == 5
    assert "sentence 1" in directions.parse("cut this sentence", PACK, selected=three, sentences=SENTENCES)["ask"]


def test_two_sentences_go_one_after_the_other_and_come_back(ctx):
    """The first video is still the one that is watched: the numbers stay until the next one is made."""
    first = conversation.turn(ctx, "change", "remove sentence 1", 0.0, None, None)
    conversation.turn(ctx, "change", "remove sentence 2", 0.0, None, None)
    assert _cut(ctx) == [0, 1]
    conversation.turn(ctx, "undo", "Undo", None, None, first["reply"]["id"])
    assert _cut(ctx) == [1]


def test_after_the_new_video_the_new_last_sentence_goes(ctx):
    conversation.turn(ctx, "change", "remove the last sentence", 3.0, None, None)
    edl = json.loads((ctx.outdir / "work/edl.json").read_text())
    for p in edl["pieces"]:
        p["sids"] = [s for s in p["sids"] if s != 5]
    edl["pieces"] = [p for p in edl["pieces"] if p["sids"]]
    edl["kept_sentences"] = [0, 1, 2, 4]
    (ctx.outdir / "work/edl.json").write_text(json.dumps(edl))
    conversation.turn(ctx, "change", "remove the last sentence", 3.0, None, None)
    assert _cut(ctx) == [4, 5]


def test_one_said_while_a_run_works_is_the_one_it_was_then(ctx):
    """It waits for the run; by then sentence 3 may be another one, or be gone."""
    later = directions.named_in(directions.parse_to_run(ctx, ctx.profile, "remove sentence 3", at=0.0))
    assert later == [2]
    edl = json.loads((ctx.outdir / "work/edl.json").read_text())
    for p in edl["pieces"]:
        p["sids"] = [s for s in p["sids"] if s != 1]
    edl["kept_sentences"] = [0, 2, 4, 5]
    (ctx.outdir / "work/edl.json").write_text(json.dumps(edl))
    conversation.turn(ctx, "change", "remove sentence 3", 0.0, None, None, meant=later)
    assert _cut(ctx) == [2]
    gone = conversation.turn(ctx, "change", "remove sentence 2", 0.0, None, None, meant=[1])
    assert _cut(ctx) == [2] and "not in the video any more" in gone["reply"]["text"]
    asked = conversation.turn(ctx, "change", "remove sentence 1", 0.0, None, None, meant=[])  # it was a question then
    assert _cut(ctx) == [2] and "made again" in asked["reply"]["text"]
    conversation.turn(ctx, "change", "remove sentence 5", 0.0, None, None, meant=[5])  # the video has four by now
    assert _cut(ctx) == [2, 5]


def test_a_decision_names_only_a_sentence_of_its_piece():
    index = fb._index(PACK)  # noqa: SLF001
    entry = {"id": PACK["cuts"][0]["id"], "action": "change", "sid": 5}
    assert "sentence of that piece" in fb.check_entry(entry, index)[0]
    assert fb.check_entry({**entry, "sid": 1}, index) == []
    assert directions.describe({**entry, "sid": 1}, PACK, SENTENCES) == "Remove “Today I show two things.”"


@pytest.mark.parametrize(
    "text", ["remove this logo", "my intro is boring, cut it", "cut this and no music", "cut this, it drags"]
)
def test_chat_asks_without_saving_an_edit_or_a_note(ctx, text):
    reply = conversation.turn(ctx, "change", text, 3.0, None, None)["reply"]
    assert reply["status"] == "unchanged" and "?" in reply["text"]
    assert not (ctx.take / "edits.json").exists() and not fb.read_doc(ctx.take).get("notes")


@pytest.mark.parametrize("text", ["we don't need the last sentence?", "we do not need this sentence?!", "don’t need this?"])
def test_need_question_keeps_speech_in_notes_and_cli(ctx, capsys, text):
    note = notes.resolve({"t": 3.0, "text": text}, PACK, SENTENCES, lambda k: None)
    assert note["status"] == "needs_pick" and "cut" not in note
    rc, env = _cli(capsys, "feedback", "parse", str(ctx.take), "--out", str(ctx.outdir), "--text", text, "--at", "3")
    assert rc == 0 and env["data"]["refused"] and not env["data"]["changes"]


def test_long_notes_are_not_shortened_into_commands():
    note = notes.resolve({"t": 3.0, "text": "cut this" + "!" * 10_000}, PACK, SENTENCES, lambda k: None)
    assert note["status"] == "not_understood"


def test_sentence_numbers_are_never_truncated():
    assert _sid("remove sentence 0000000013") is None
    assert _sid("remove sentence 0000000003") == 2


def test_this_sentence_waiting_for_a_run_keeps_its_id(ctx):
    parsed = directions.parse_to_run(ctx, ctx.profile, "cut this sentence", at=3.0)
    assert directions.named_in(parsed) == [1]
    conversation.turn(ctx, "change", "cut this sentence", 7.0, None, None, meant=[1])
    assert _cut(ctx) == [1]


def test_bare_this_cuts_only_the_sentence_playing_in_a_long_piece():
    parsed = directions.parse("cut this", PACK, at=3.0, sentences=SENTENCES)
    assert directions.named_in(parsed) == [1]
    assert directions.parse("cut this", PACK, at=3.9, sentences=SENTENCES).get("ask")


def test_it_needs_an_explicit_target_even_with_a_caption_on_screen():
    pack = {**PACK, "captions": [{"id": "caption:0000001", "rev": "a", "t0": 2.0, "t1": 4.0, "text": "x"}]}
    assert directions.parse("cut it", pack, at=3.0, sentences=SENTENCES).get("ask")


def test_do_not_cut_keeps_the_removed_sentence():
    pack = {**PACK, "removed": [{"id": "removed:0000001", "sid": 3, "src0": 6.2, "src1": 7.8, "text": SAID[3]}]}
    note = notes.resolve({"t": 6.0, "text": "don't cut this"}, pack, SENTENCES, lambda k: None)
    assert note.get("keep") == [3]


def test_refused_thread_request_cannot_apply_a_pending_note(ctx):
    write_artifact(ctx.take / "feedback.json", "feedback", {"notes": [{"t": 3.0, "text": "remove sentence 1"}]})
    turn = thread.say(ctx, ctx.profile, "we don't need the last sentence?", at=3.0)
    assert turn["reply"]["status"] == "unchanged" and _cut(ctx) == [] and turn["next"] is None


@pytest.mark.parametrize("text", ["cut this piece", "cut it at 0:03", "remove this at 3 seconds"])
def test_a_pronoun_does_not_remove_a_whole_piece_or_a_word(text):
    words = [{"text": w, "src0": 3.0, "ref": w} for w in ("it", "this")]
    pack = {"cuts": [{**PACK["cuts"][0], "words": words}]}
    got = directions.parse(text, pack, at=3.0, sentences=SENTENCES)
    assert got.get("ask") and not got["changes"]


def test_this_cannot_cut_a_sentence_outside_the_selected_piece():
    selected = PACK["cuts"][1]["id"]
    got = directions.parse("cut this", PACK, at=3.0, selected=selected, sentences=SENTENCES)
    assert got.get("ask") and not got["changes"]


@pytest.mark.parametrize("text", ["Drop its volume by 3 dB", "Remove the background", "Cut its volume"])
def test_a_request_about_something_else_cuts_no_sentence(text):
    """#1258: a verb with its own object is no "cut this"."""
    row = {"id": "cut:1", "rev": "a", "out0": 0.0, "out1": 4.0, "t0": 0.0, "t1": 4.0, "src0": 0.0, "src1": 4.0, "sids": [0]}
    said = [{"id": 0, "t0": 0.0, "t1": 4.0, "text": "Hello and welcome."}]
    got = notes.resolve({"text": text, "t": 1.0}, {"cuts": [row | {"text": "Hello and welcome."}]}, said, lambda key: None)
    assert got["status"] == "not_understood" and not got.get("cut")


@pytest.mark.parametrize("text", ["Remove this 🎵", "Drop this + please!", "Cut this ♥."])
def test_a_symbol_can_be_the_object_of_a_request(text):
    assert notes.intent(text) is None
    got = notes.resolve({"text": text, "t": 3.0}, PACK, SENTENCES, lambda key: None)
    assert got["status"] == "needs_pick" and "cut" not in got
