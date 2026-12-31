"""Blunt words about the look are kept word for word, looked into once, and never answered with the same repair again."""

import json

import pytest

from rushes import complaints, conversation, roles, thread
from rushes.pipeline import Ctx
from rushes.profiles import load

from .test_better import desk  # noqa: F401 - the fixtures
from .test_copilot import take  # noqa: F401


@pytest.mark.parametrize(
    "text",
    ["this looks cheap", "It still looks cheap!", "The opening is boring.", "Honestly, the video feels a bit flat", "I don't like it",
     "I really hate this edit", "looks like AI", "This doesn't look professional", "it’s too busy"],
)  # fmt: skip
def test_a_judgement_is_recognised(text):
    assert complaints.blunt(text)


@pytest.mark.parametrize(
    "text",
    ["make it shorter", "Remove the slow part", "the music is too loud, turn it down", "is this boring?", "this looks good", "it",
     "The card looks cheap, remove it", "Turn the subtitles off", "I like it", "this is the last sentence"],
)  # fmt: skip
def test_a_request_or_a_question_is_not(text):
    assert not complaints.blunt(text)


def say(d, text):
    return conversation.turn(d.ctx, "change", text, 1.0, None, None)["reply"]


@pytest.mark.parametrize("may_look", [True, False])
def test_the_words_are_kept_and_the_answer_is_honest(desk, monkeypatch, may_look):  # noqa: F811
    desk.ctx.profile = desk.prof = load("talking-head", overrides=[f"llm.frames={str(may_look).lower()}"])
    monkeypatch.setattr(roles, "order", lambda cfg: ["cli:x"])
    real = conversation.directions.parse_to_run

    def rules_only(*a, **kw):
        assert not kw.get("llm"), "no model guesses a setting from it"
        return real(*a, **kw)

    monkeypatch.setattr(conversation.directions, "parse_to_run", rules_only)
    reply = say(desk, "This looks cheap!")
    assert reply["status"] == "noted" and "I kept your words" in reply["text"] and "undoable" not in reply
    assert ("Run again" in reply["text"]) == may_look
    assert complaints.waiting(desk.folder, desk.run, "talking-head")["text"] == "This looks cheap!"
    assert not desk.edits().get("profile"), "nothing is changed on a guess"


def test_the_causes_are_mended_and_shown(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(complaints.base64, "b64decode", lambda s: s.encode())
    monkeypatch.setattr(
        "rushes.better.causes", lambda cfg, side, words, deadline: [{"time": 1.0, "kind": "picture", "reason": f"why {words}"}]
    )
    desk.says, desk.votes = [{"repair": desk.card}], ["B", "A"]
    got = desk.improve(words="this looks cheap")
    row = got["rounds"][0]
    assert row["kept"] and [(desk.run / p).is_file() for p in row["pictures"]] == [True, True]
    assert "this looks cheap" in desk.asked[0]["data"]["asked_for"]
    complaints.record(desk.run, got, {"id": "m1", "text": "this looks cheap"})
    # the same words again: they were looked into, so only a new message counts, and that repair is not offered again
    assert complaints.waiting(desk.folder, desk.run, "talking-head") is None
    assert desk.card in complaints.tried(desk.run)
    desk.improve(words="this looks cheap", tried=complaints.tried(desk.run))
    assert desk.card not in desk.asked[-1]["schema"]["properties"]["repair"]["enum"]


def test_a_setting_that_was_tried_is_not_pushed_further(desk):  # noqa: F811
    from rushes import better

    menu = better.repairs(desk.draw(), desk.prof, desk.ctx.p, [{"time": 1.0}], {"cut.max_pause=0.2"})
    assert not any(k.startswith("cut.max_pause") for k in menu) and any("=" in k for k in menu)


def test_nothing_found_changes_nothing(desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr("rushes.better.causes", lambda *a: [])
    before = desk.edits()
    got = desk.improve(words="this looks cheap")
    assert got["rounds"] == [] and "nothing was found" in got["stopped"] and desk.edits() == before


def test_a_broken_record_is_no_record(tmp_path):
    (tmp_path / complaints.FILE).write_text("{")
    assert complaints.looks(tmp_path) == [] and complaints.tried(tmp_path) == set()
    complaints.record(tmp_path, {"rounds": [{"id": "x"}]})
    assert json.loads((tmp_path / complaints.FILE).read_text())["looks"][0]["for"] is None


def test_only_words_about_this_taste_wait(desk):  # noqa: F811
    from rushes.artifacts import write_artifact

    msg = {"id": "m1", "from": "you", "text": "this looks cheap", "profile": "vlog", "at": "2026-12-31T00:00:00Z"}
    write_artifact(thread.path(desk.folder), "thread", {"messages": [msg]})
    assert complaints.waiting(desk.folder, desk.run, "talking-head") is None
    assert complaints.waiting(desk.folder, desk.run, "vlog")["id"] == "m1"
    assert Ctx(desk.folder, desk.run, desk.prof) is not None
