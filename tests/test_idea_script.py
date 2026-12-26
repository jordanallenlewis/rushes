"""The script of a video made from an idea (#904): its numbers, its changes and what it may not say."""

import json

import pytest

from rushes.contract import RushesError
from rushes.idea import script


def a_script(*lines, **more):
    rows = [ln if isinstance(ln, dict) else {"say": ln} for ln in lines]
    return script.numbered(script.new("How rain fills a barrel in 3 hours", title="Rain", lines=rows, **more))


def says(doc, **kw):
    return [(p["line"], p["say"], p["must"]) for p in script.problems(doc, **kw)]


def test_a_fact_needs_a_source():
    doc = a_script("Rain fills the barrel in 3 hours.", "A roof in Lisbon gives 40 litres.", by="agent")
    ((line, why, must),) = says(doc)
    assert (line, must) == (2, True) and "source" in why and "40" in why
    doc["lines"][1]["source"] = "the city's rain gauge, 2024"
    assert says(doc) == []
    doc["title"] = "Why Berlin saves 90 percent"
    assert [ln for ln, _, _ in says(doc)] == [0]
    with pytest.raises(RushesError, match="not ready"):
        script.refuse(doc, None, "en")


def test_in_another_language_a_capital_is_no_name():
    doc = script.numbered(
        script.new("Warum Regen gut ist", lines=[{"say": "Der Regen fällt auf das Dach."}, {"say": "Das sind 40 Liter."}])
    )
    assert [ln for ln, _, _ in says(doc, language="de")] == [2]


def test_a_line_keeps_its_number():
    """And a number of a line that is gone (100) is not given to another."""
    doc = a_script("One.", "Two.", "Three.")
    assert [ln["n"] for ln in doc["lines"]] == [100, 200, 300]
    said = script.change(doc, [
        {"do": "remove", "line": 1},
        {"do": "add", "after": 2, "text": "Between two and three."},
        {"do": "say", "line": 3, "text": "Three, again."},
        {"do": "add", "text": "The end."},
        {"do": "add", "after": 0, "text": "The start."},
    ])  # fmt: skip
    assert [(ln["n"], ln["say"]) for ln in doc["lines"]] == [
        (99, "The start."), (200, "Two."), (250, "Between two and three."), (300, "Three, again."), (400, "The end."),
    ]  # fmt: skip
    assert len(said) == 5


def test_no_room_between_two_lines_counts_them_anew():
    doc = a_script({"say": "One.", "n": 5}, {"say": "Two.", "n": 6})
    said = script.change(doc, [{"do": "add", "after": 1, "text": "Between."}])
    assert [ln["say"] for ln in doc["lines"]] == ["One.", "Between.", "Two."] and "counted anew" in said[-1]
    assert not {ln["n"] for ln in doc["lines"]} & {5, 6} and doc["gone"] == [5, 6]


@pytest.mark.parametrize(
    "bad",
    [
        {"do": "say", "line": 9, "text": "x"},
        {"do": "say", "line": 1},
        {"do": "picture", "line": 1, "picture": {"kind": "film"}},
        {"do": "picture", "line": 1, "picture": {"kind": "words", "colour": "red"}},
        {"do": "sing", "line": 1},
        {"do": "remove"},
        {"do": "add", "text": ""},
        {"do": "record", "line": 1, "file": "a.wav"},
    ],
)
def test_one_wrong_change_changes_nothing(bad):
    doc = a_script("One.", "Two.")
    before = json.dumps(doc)
    with pytest.raises(RushesError, match=r"."):
        script.change(doc, [{"do": "title", "text": "Another"}, bad])
    assert json.dumps(doc) == before


def test_other_words_drop_the_source_and_the_drawing_of_the_old_ones():
    doc = a_script(
        {
            "say": "A jar holds 7 spoons.",
            "source": "measured",
            "picture": {"kind": "drawn", "show": [{"icon": "jar", "at": "jar"}]},
        }
    )
    script.change(doc, [{"do": "say", "line": 1, "text": "It is sweet."}])
    assert "source" not in doc["lines"][0] and doc["lines"][0]["picture"] == {"kind": "auto"}


def test_what_a_picture_needs(tmp_path):
    (tmp_path / "roof.jpg").write_bytes(b"x")
    doc = a_script(
        {"say": "The roof is wet.", "picture": {"kind": "file", "file": "roof.jpg"}},
        {"say": "The garden waits.", "picture": {"kind": "file", "file": "garden.jpg"}},
        {"say": "It smells of earth.", "picture": {"kind": "file", "file": "../secret.jpg"}},
        {"say": "And the barrel is full.", "picture": {"kind": "make"}},
    )
    found = says(doc, take=tmp_path)
    assert [ln for ln, _, must in found if must] == [2, 3, 4]


def test_lengths():
    long = " ".join(["rain"] * 31)
    assert "31 words" in says(a_script(long))[0][1]
    doc = a_script("Rain falls.", seconds=60)
    ((_, why, must),) = says(doc)
    assert "were asked for" in why and not must
    with pytest.raises(RushesError):
        script.numbered(script.new("x", lines=[{"say": "a", "n": 3}, {"say": "b", "n": 2}]))


def test_the_same_words_twice_are_noted():
    ((line, why, must),) = says(a_script("Rain falls.", "Rain  falls!"))
    assert (line, must) == (2, False) and "line 1" in why


def test_a_script_is_read_as_it_was_saved(tmp_path):
    doc = a_script("Rain falls.")
    script.save(tmp_path, doc)
    assert script.load(tmp_path) == doc
    (tmp_path / "script.json").write_text('{"schema": "rushes.script/1", "idea": "x"}')
    with pytest.raises(RushesError) as e:
        script.load(tmp_path)
    assert e.value.kind == "usage"


def test_a_new_source_keeps_the_drawing_and_the_writer():
    picture = {"kind": "drawn", "show": [{"icon": "dog", "at": "dog"}]}
    doc = a_script({"say": "The dog sleeps.", "picture": picture, "source": "Park log"}, by="agent")
    script.change(doc, [{"do": "say", "line": 1, "text": " The  dog sleeps. ", "source": "Shelter log"}])
    line = doc["lines"][0]
    assert line["source"] == "Shelter log" and line["picture"] == picture
    assert script.writer(doc, line) == "agent"


def test_other_words_keep_a_file_picture():
    picture = {"kind": "file", "file": "dog.jpg"}
    doc = a_script({"say": "The dog sleeps.", "picture": picture})
    script.change(doc, [{"do": "say", "line": 1, "text": "The dog wakes up."}])
    assert doc["lines"][0]["picture"] == picture


def test_a_recording_is_not_requested_for_a_rejected_edit():
    doc, imports = a_script("The dog sleeps."), []
    with pytest.raises(RushesError, match="no line"):
        script.change(
            doc,
            [{"do": "record", "line": 1, "file": "me.wav"}, {"do": "remove", "line": 2}],
            lambda line, file: imports.append(file),
        )
    assert not imports
