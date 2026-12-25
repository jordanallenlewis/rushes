"""What rules read in a request about the storyboard (#1034)."""

import re

import pytest

from rushes.storyboard.wish_words import part_numbers, read, seconds_in

from .storyboard_interview import REQUEST
from .storyboard_sentences import PAIRS, brief


@pytest.mark.parametrize("text, want", [x for a, b, c, d in PAIRS for x in ((a, b), (c, d))])
def test_the_grammar(text, want):
    assert " | ".join(brief(w) for w in read(text)) == want


def test_the_grammar_is_tried_with_many_sentences():
    said = {x for a, _, b, _ in PAIRS for x in (a, b)}
    assert len(said) == 2 * len(PAIRS) >= 150


@pytest.mark.parametrize(
    "text, seconds",
    [
        ("three minutes", 180), ("3 min", 180), ("2:30", 150), ("two and a half minutes", 150), ("a minute and a half", 90),
        ("90 seconds", 90), ("one minute 30 seconds", 90), ("2.5 minutes", 150), ("half a minute", 30), ("an hour", 3600),
        ("twenty-five seconds", 25), ("1 minute and 5 seconds", 65),
    ],
)  # fmt: skip
def test_lengths(text, seconds):
    assert seconds_in(text)[0] == seconds
    (w,) = read(f"Make it about {text}, please.")
    assert w["do"] == "length" and w["seconds"] == seconds


@pytest.mark.parametrize(
    "text, want",
    [
        ("Make this about three minutes, not seven and a half", {"do": "length", "seconds": 180}),
        ("no longer than 2 minutes", {"do": "length", "seconds": 120, "side": "most"}),
        ("at least 5 minutes", {"do": "length", "seconds": 300, "side": "least"}),
        ("make it 30 seconds shorter", {"do": "length", "by": -30}),
        ("a bit longer", {"do": "length", "share": 1.1}),
        ("half as long", {"do": "length", "share": 0.5}),
        ("Leave out part 5.", {"do": "leave_out", "what": "part 5"}),
        ("take the history out", {"do": "leave_out", "what": "the history"}),
        ("Don't cut the joke", {"do": "keep", "what": "the joke"}),
        ("bring part 2 back", {"do": "bring_back", "what": "part 2"}),
        ("End on “we do not go back”.", {"do": "end", "what": "we do not go back", "quoted": True}),
        ("the last line should be 'we don't go back'", {"do": "end", "what": "we don't go back", "quoted": True}),
        ("Part 4 should come first", {"do": "open", "what": "Part 4"}),
        ("The first part should be part 4", {"do": "open", "what": "part 4"}),
        ("move part 7 before part 2", {"do": "move", "what": "part 7", "where": "before", "near": "part 2"}),
        ("swap parts 2 and 3", {"do": "swap", "what": "parts 2", "near": "3"}),
        ("tell it in the order it was filmed", {"do": "order"}),
        ("Call it One dry night", {"do": "title", "title": "One dry night"}),
        ("without music", {"do": "music", "to": "none"}),
        ("end part 3 at “the wall”", {"do": "edge", "side": "end", "what": "part 3", "line": "the wall"}),
    ],
)
def test_one_wish(text, want):
    (w,) = read(text)
    assert {k: w.get(k) for k in want} == want


def test_the_request_of_the_issue():
    length, opening, out, ending = read(REQUEST)
    assert (length["do"], opening["do"], out["do"], ending["do"]) == ("length", "open", "leave_out", "end")
    assert opening["what"] == "how would anyone know a year is the hottest"
    assert [x["what"] for x in out["each"]] == ["the history of the institute", "the satellites", "the models"]


@pytest.mark.parametrize(
    "text",
    [
        "leave out everything except the boat", "leave out part 5 only if it is long", "keep only the boat", "cut most of the history",
        "tell it more calmly", "make part 3 shorter", "make the music louder", "leave out the parts of the crew that are dull, unless",
    ],
)  # fmt: skip
def test_half_of_a_wish_is_not_read(text):
    assert all(w["do"] is None for w in read(text) if re.search("except|only|unless|most|calmly|shorter|louder", w["text"]))


@pytest.mark.parametrize(
    "text",
    [
        REQUEST,
        "Make it 3 minutes and leave out the satellites, then end on the boat but keep the joke. Tell it more calmly!",
        "Bitte kürzer, und ohne die Geschichte. 三分にしてください",
        "part 3 is dull; also what about the ending? Make it warmer, sadder and add a drone shot",
        "“One line” and nothing else",
        "leave out 3:00 to 4:00",
    ],
)
def test_nothing_is_dropped(text):
    said = " ".join(w["text"] for w in read(text)).lower()
    filler = {"and", "then", "but", "also"}
    words = [w for w in re.findall(r"[^\W_]+", text.lower()) if w not in filler]
    assert not [w for w in words if w not in re.findall(r"[^\W_]+", said)]


def test_empty_and_polite_requests_hold_no_wish():
    assert read("") == read("Thanks!") == read("Hello, please.") == []


def test_part_numbers():
    assert (
        part_numbers("part 5") == [5] and part_numbers("parts 3 to 5") == [3, 4, 5] and part_numbers("parts two and 4") == [2, 4]
    )
    assert (
        part_numbers("the boat") is None and part_numbers("parts 5 to 3") is None and part_numbers("parts about the boat") is None
    )


def test_private_letters_do_no_harm():
    assert brief(read("leave out \ue0007\ue001 part 5")[0]) in ("?", "out 7 part 5")
    assert [brief(w) for w in read("leave out \ue000part 5\ue001 and end on “part 2”")] == ["out part 5", "end part 2"]
