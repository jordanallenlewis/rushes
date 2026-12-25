"""The score of an edit against the look it follows (#1049)."""

from __future__ import annotations

import copy

from rushes.look.match import compare, text_report

from .test_look_propose import CAPTIONS, _v

OTHER = copy.deepcopy(CAPTIONS)
OTHER["values"] |= {
    "text.serif": _v(False), "text.pen": _v(0.2), "text.upper": _v(False), "text.size": _v(0.09), "text.y": _v(0.92), "text.outline": _v(0.0),
    "text.entrance": _v("none"), "colour.ink": _v("#40a0ff"), "colour.accent": _v(""), "colour.job": _v("none"), "sound.music": _v(False),
}  # fmt: skip


def test_the_score_is_honest():
    assert compare(CAPTIONS, CAPTIONS)["score"] == 100 and compare(OTHER, OTHER)["score"] == 100
    assert compare(CAPTIONS, OTHER)["score"] < 40 and compare(OTHER, CAPTIONS)["score"] < 40


def test_each_part_moves_the_score_down():
    for k, v in (
        ("text.serif", False),
        ("colour.ink", "#3060ff"),
        ("text.y", 0.95),
        ("text.entrance", "pop"),
        ("text.kind", "large"),
    ):
        d = copy.deepcopy(CAPTIONS)
        d["values"][k]["value"] = v
        assert compare(CAPTIONS, d)["score"] < 95, k


def test_a_difference_kept_on_purpose_is_named_and_not_counted():
    d = copy.deepcopy(CAPTIONS)
    d["values"]["colour.ink"] = _v("#3060ff")
    less = compare(CAPTIONS, d)["score"]
    got = compare(CAPTIONS, d, [{"part": "ink", "what": "Colour of the words", "why": "You chose: #3060ff."}])
    row = next(p for p in got["parts"] if p["part"] == "ink")
    assert less < got["score"] == 100 and row["on_purpose"] and "You chose" in text_report(got)


def test_no_part_is_listed_twice():
    said = text_report(compare(CAPTIONS, CAPTIONS, [{"part": "hits", "what": "Sounds on changes", "why": "Not read."}]))
    assert said.count("Sounds on changes") == 1


def test_what_could_not_be_told_is_not_counted():
    d = copy.deepcopy(CAPTIONS)
    d["values"]["text.outline"] = _v(0.0, sure=0.3)
    got = compare(CAPTIONS, d)
    assert got["score"] == 100 and next(p for p in got["parts"] if p["part"] == "edge")["score"] is None
