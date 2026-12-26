"""The layouts of a thumbnail as descriptions, and which of them a recording supports (rushes.thumbs.formats, #652)."""

import numpy as np

from rushes.schema import THUMB_FORMATS
from rushes.thumbs import formats, ideas
from rushes.thumbs.design_set import layouts_for, wanted_formats
from rushes.thumbs.draw import DRAWS
from rushes.thumbs.formats import BY_ID, FORMATS, Material, chart_values, looks_changed, same_place, series_number, supported

from .test_thumbs_ideas import TALK, said
from .thumb_scenes import _grain, boat, faint, machine, mountains

NINE = {"number", "contrast", "before_after", "detail", "callout", "statement", "chart", "cinematic", "episode"}


def test_every_format_says_what_it_needs_and_why():
    assert NINE | {"object", "staged"} == set(BY_ID)
    assert set(THUMB_FORMATS) == set(BY_ID) - {"staged"} == set(DRAWS), "settings, descriptions and drawings are in step"
    for spec in FORMATS:
        assert spec.name and spec.shows and spec.needs and spec.place and 0 <= spec.words[0] <= spec.words[1]
    assert BY_ID["callout"].words == (1, 2) and BY_ID["statement"].words == (2, 4) and BY_ID["cinematic"].words == (0, 0)
    for material in (Material(), Material(title="Episode 4", words=said(TALK), people=[{"t": 1.0, "kind": "person"}])):
        rows = supported(material, ideas.written_by_rules(material))
        assert set(rows) == set(BY_ID) and all(row["why"] for row in rows.values())


def test_nothing_is_claimed_that_the_video_does_not_have():
    talk = Material(title="Inside the hall", words=said(TALK), people=[{"t": 1.0, "kind": "person"}])
    rows = supported(talk, ideas.written_by_rules(talk))
    for name in ("chart", "episode", "detail", "before_after"):
        assert not rows[name]["fits"], name
    data = Material(title="Boats, episode 12", people=talk.people, values=[3, 2, 1], number="12")
    rows = supported(data, ideas.written_by_rules(data))
    assert rows["chart"]["fits"] and rows["episode"]["fits"] and "12" in rows["episode"]["why"]
    assert not supported(Material(values=[3, 2, 1]), [])["chart"]["fits"], "a chart needs a face beside it"


def test_a_series_number_is_only_read_where_one_is_written():
    assert (
        series_number("Boats, episode 12") == "12" and series_number("Life at sea #7") == "7" and series_number("x", "3") == "3"
    )
    for title in ("12 boats", "Boats in 2024", "The part 1980 played", ""):
        assert series_number(title) in ("", "1980")
    assert series_number("12 boats") == ""


def test_chart_data_comes_from_the_edits_own_cards():
    assert chart_values([{"params": {"values": [1, 2, 3.5]}}]) == [1.0, 2.0, 3.5]
    assert chart_values([{"params": {"data": [{"value": 4}, {"value": 2}, {"value": 1}]}}]) == [4.0, 2.0, 1.0]
    for cues in (
        [],
        [{"params": {"values": [1, 2]}}],
        [{"params": {"values": ["a", "b", "c"]}}],
        [{"params": {"values": [True, False, True]}}],
        [{}],
    ):
        assert chart_values(cues) == []


def test_one_place_twice_is_found_whatever_the_light():
    one, other = np.asarray(boat()), np.asarray(_grain(faint(boat(), "dim"), 5, 9))
    assert same_place(one, other) >= formats.SAME and looks_changed(one, other)
    assert not looks_changed(one, np.asarray(_grain(boat(), 6, 11)))
    for another in (machine(), mountains()):
        assert same_place(one, np.asarray(another)) < formats.SAME


def test_the_setting_names_layouts():
    assert wanted_formats("auto") is None and wanted_formats([]) is None
    assert wanted_formats("number") == ("number",)
    assert wanted_formats(["statement", "number", "statement"]) == ("statement", "number")


def test_a_person_is_offered_the_layouts_that_fit():
    talk = Material(
        title="Inside the hall",
        words=said(TALK),
        people=[{"t": 1.0, "kind": "person"}],
        shots=[{"t": 3.0, "kind": "thing", "strength": 0.4}],
    )
    offered = {row["id"] for row in layouts_for(talk, ideas.written_by_rules(talk))}
    assert {"number", "statement", "callout", "contrast", "cinematic"} <= offered and not {"chart", "episode", "staged"} & offered


def test_two_opposing_words_each_stand_on_their_own_picture():
    """ "Ice" on a fire is worse than no idea: a pair is drawn only when each word provably belongs to its picture."""
    from rushes.thumbs.design_set import options

    fire = {"t": 2.0, "kind": "thing", "strength": 0.6, "span": (0.0, 5.0), "warm": 40.0, "light": 40.0}
    frost = {"t": 7.0, "kind": "thing", "strength": 0.5, "span": (5.0, 10.0), "warm": -4.0, "light": 55.0}
    material = Material(shots=[frost, fire])
    for words in (["flame", "ice"], ["ice", "flame"]):
        idea = {"format": "contrast", "words": words, "at": 6.0, "second": 6.2}  # both said in one breath
        rows = options(material, idea)
        assert rows and all(row[words.index("flame")] is fire and row[words.index("ice")] is frost for row in rows)
    dim = {**frost, "light": 20.0}
    assert options(Material(shots=[fire, dim]), {"format": "contrast", "words": ["dark", "light"], "at": 6.0, "second": 1.0}) == [
        [dim, fire]
    ]
    assert options(material, {"format": "contrast", "words": ["cheap", "expensive"], "at": 6.0, "second": 6.2}) == [], (
        "nobody can tell"
    )
    assert options(material, {"format": "contrast", "words": ["cheap", "expensive"], "at": 1.0, "second": 6.2}) == [[fire, frost]]
    alike = [{**fire, "warm": 20.0}, {**frost, "warm": 18.0}]
    assert options(Material(shots=alike), {"format": "contrast", "words": ["hot", "cold"], "at": 1.0, "second": 6.0}) == []
