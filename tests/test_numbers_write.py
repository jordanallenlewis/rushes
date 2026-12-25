import json
from types import SimpleNamespace

import pytest

from rushes import llm
from rushes.scenes.numbers import D, T, write
from tests.number_scenes import CASES, TABLES
from tests.scene_words import timed


def table(name):
    return T.parse(name, (TABLES / name).read_bytes())


def rule(text, name="temperature.csv", words="bars"):
    said = timed(CASES[words]["text"])
    doc = write.by_rule(text, table(name), said)
    assert D.problems(doc, table(name), said) == [], doc
    return doc


def test_the_request_of_the_issue():
    doc = rule("show the yearly change from this file while I say this, and mark 2024. Source: NASA GISTEMP v4")
    assert doc["kind"] == "bars" and doc["y"] == ["change"] and doc["source"] == "NASA GISTEMP v4"
    assert [(m["x"], m["word"]) for m in doc["marks"]] == [("2024", "2024,")] and doc["marks"][0]["t"] > 5


@pytest.mark.parametrize(
    "text, name, words, want",
    [
        ("the record so far, source NASA", "temperature.csv", "record", {"kind": "record"}),
        ("compare the average of 1885 to 1914 with 1996 to 2025, source NASA", "temperature.csv", "averages", {"kind": "averages"}),
        ("as a line from 1970 to 2025, mark the last, source NOAA", "carbon-dioxide.csv", "lines", {"kind": "lines", "from": "1970", "to": "2025"}),
        ("where they were, source USGS", "earthquakes.csv", "map", {"kind": "map", "name": "place", "lat": "latitude"}),
        ("on a globe, source NOAA", "hurricane.csv", "globe", {"kind": "globe", "reach": "reach (km)", "x": "time"}),
        ("parts per million, source NOAA", "carbon-dioxide.csv", "lines", {"kind": "lines"}),  # nothing said: what fits the table
        ('bars called "A hundred years", mark the lowest, source NASA', "temperature.csv", "bars", {"kind": "bars"}),
    ],
)  # fmt: skip
def test_kinds_columns_and_stretches(text, name, words, want):
    doc = rule(text, name, words) if "hundred" not in text else write.by_rule(text, table(name), [])
    assert want.items() <= doc.items()
    if "last" in text:
        assert doc["marks"][0]["x"] == "2025"
    if "lowest" in text:
        assert doc["marks"][0]["x"] == "1909" and doc["title"] == "A hundred years"


@pytest.mark.parametrize(
    "text, source, marks, stretch",
    [
        ("bars, source NASA GISTEMP v4, mark 2024", "NASA GISTEMP v4", ["2024"], (None, None)),
        ("bars, source NASA GISTEMP v4 and mark 2024", "NASA GISTEMP v4", ["2024"], (None, None)),
        ("source: NASA, GISTEMP v4; mark 1998 and 2024", "NASA, GISTEMP v4", ["1998", "2024"], (None, None)),
        ("mark 1998 and 2024, source NASA", "NASA", ["1998", "2024"], (None, None)),
        ("mark 1998, 2016 and 2024, from 1950 to 2025, source NASA", "NASA", ["1998", "2016", "2024"], ("1950", "2025")),
        ("bars between 1950 and 2020, highlight 2016. Source: NASA", "NASA", ["2016"], ("1950", "2020")),
        ("source NASA, from 1950 to 2020, point out 1998", "NASA", ["1998"], ("1950", "2020")),
        ("bars since 1950, mark 2024, source NASA", "NASA", ["2024"], ("1950", None)),
        ("source is the Institute of Land and Sea, as bars, mark 2024", "the Institute of Land and Sea", ["2024"], (None, None)),
        ("bars from 1950 to 1990, mark the highest, source NASA", "NASA", ["1990"], ("1950", "1990")),
        ("show 2024 as bars, source NASA", "NASA", ["2024"], (None, None)),
    ],
)  # fmt: skip
def test_where_the_source_ends_and_what_is_marked(text, source, marks, stretch):
    doc = rule(text)
    assert doc["source"] == source and [m["x"] for m in doc["marks"]] == marks
    assert (doc.get("from"), doc.get("to")) == stretch


COUNTRY = b"country,GDP 2019,GDP 2020\nPeru,1.5,2.5\nGermany,3.5,4.5\nChad,0.5,0.2\n"
SMALL = b"year,change,rain\n" + b"".join(b"%d,%d,%d\n" % (y, y % 7 + 1, (y * 5) % 11 + 1) for y in range(1960, 2025))
TEMPS = b"year,min temp,max temp\n2001,1,11\n2002,2,12\n2003,3,13\n"
PEOPLE = b"year,births,deaths\n2001,10,7\n2002,12,8\n2003,11,9\n"
QUAKES = b"year,lat,lon,mag,place\n1950,1,1,8.0,Assam\n1960,-39,-73,8.1,Valdivia\n1960,-38,-74,9.5,Concepcion\n1964,61,-147,9.2,Alaska\n"


@pytest.mark.parametrize(
    "raw, text, want",
    [
        (COUNTRY, 'show the GDP 2020 as bars, title "Rich and poor", source World Bank', {"y": ["GDP 2020"], "title": "Rich and poor"}),
        (COUNTRY, "GDP 2020 as bars, mark Germany, source World Bank", {"marks": ["Germany"]}),
        (SMALL, "show rainfall, source the town", {"y": ["rain"]}),
        (SMALL, "rain from 1950 to 1980, source the town", {"from": "1960", "to": "1980", "marks": []}),
        (SMALL, "rain until 1990, source the town", {"to": "1990", "marks": []}),
        (SMALL, "rain of the last 10 years, source the town", {"from": "2015", "marks": []}),
        (SMALL, "the average change per year as bars, source the town", {"kind": "bars", "y": ["change"]}),
        (SMALL, "rain as bars, mark the most recent year, source the town", {"marks": ["2024"]}),
        (SMALL, "rain as bars, mark the two highest, source the town", {"marks": ["1960", "1971"]}),
        (TEMPS, "show the maximum temperature as bars, source the town", {"y": ["max temp"]}),
        (PEOPLE, "show the deaths, not births, source the town", {"y": ["deaths"]}),
        (PEOPLE, "show the deaths. Source: U.S. Census Bureau", {"y": ["deaths"], "source": "U.S. Census Bureau"}),
        (QUAKES, "show a map of the mag and mark the strongest, source the town", {"marks": ["1960"], "names": ["Concepcion"]}),
        (QUAKES, "a map of the mag, mark the second strongest, source the town", {"marks": ["1964"], "names": ["Alaska"]}),
        (QUAKES, "a map of the mag, mark Valdivia, source the town", {"marks": ["1960"], "names": ["Valdivia"]}),
    ],
)  # fmt: skip
def test_what_is_asked_for_is_what_is_shown(raw, text, want):
    t, said = T.parse("a.csv", raw), timed(CASES["bars"]["text"])
    doc = write.by_rule(text, t, said)
    assert D.problems(doc, t, said) == [], doc
    got = {**doc, "marks": [m["x"] for m in doc.get("marks", [])], "names": [m.get("name") for m in doc.get("marks", [])]}
    assert {k: got.get(k) for k in want} == want


@pytest.mark.parametrize(
    "raw, text, says",
    [
        (SMALL, "bars, source the town", "several columns of numbers.*change, rain"),
        (SMALL, "rain as bars, mark 2026, source the town", '"2026" is no row'),
        (COUNTRY, "GDP 2020 as bars, mark Atlantis, source the town", '"Atlantis" is no row'),
        (SMALL, "rain as bars, mark June, source the town", '"June" is no row'),
        (SMALL, "rain from 1900 to 1950, source the town", "no rows from 1900 to 1950"),
        (SMALL, "rain as bars, mark the highest since 2000, source the town", "the stretch by itself"),
        (SMALL, "rain as bars without 2020, source the town", "cannot be left out"),
        (SMALL, "rain as bars, do not mark 2020, source the town", "cannot be left out"),
        (SMALL, "rain from January 2021 to March 2022, source the town", "name the first and the last row"),
        (SMALL, "rain as bars, mark the second to last, source the town", "a row before the last"),
        (TEMPS, "show the temp as bars, source the town", "several columns"),
        (SMALL, "rain as bars, mark the fifth highest, source the town", "cannot be marked in words"),
    ],
)
def test_what_cannot_be_found_is_said(raw, text, says):
    with pytest.raises(ValueError, match=says):
        write.by_rule(text, T.parse("a.csv", raw), timed(CASES["bars"]["text"]))


def test_a_model_cannot_say_how_a_number_is_written(monkeypatch):
    words = timed(CASES["bars"]["text"])
    _answers(
        monkeypatch,
        {**write.by_rule(ASK, table("temperature.csv"), words), "decimal": ",", "letters": "mac_roman", "unit": " million"},
    )
    doc, who = write.write({}, ASK, table("temperature.csv"), words)
    assert who["by"] == "model" and not {"decimal", "letters", "unit"} & set(doc)


def test_the_highest_of_seasons():
    raw = "season,goals\n2008-09,68\n2009-10,103\n2010-11,69\n2011-12,89\n2012-13,75\n2013-14,71\n"
    t = T.parse("a.csv", raw.encode())
    doc = write.by_rule("mark the highest, source the league", t, timed(CASES["bars"]["text"]))
    assert doc["marks"][0]["x"] == "2009-10" and D.problems(doc, t, timed(CASES["bars"]["text"])) == []
    assert D.resolve(doc, t).names == [r[0] for r in t.rows]


def test_an_unclear_table_is_asked_about_in_words():
    t, said = T.parse("a.csv", b"Jahr;Leute\n2001;1.234\n2002;2.345\n"), timed("Look at this for a while now.")
    with pytest.raises(ValueError, match="Line 2 of a.csv .*1.234 or 1234.*decimal comma"):
        write.by_rule("bars, source the town", t, said)
    doc = write.by_rule("bars, source the town, with a decimal comma", t, said)
    assert doc["decimal"] == "," and D.resolve(doc, t).value(0) == 1234


def test_a_mark_on_a_short_part_leaves_time_to_read_it():
    words = timed("This is how it went over all of the years until now.")  # about five seconds
    doc = write.by_rule("bars, mark the highest, source NASA", table("temperature.csv"), words)
    t = doc["marks"][0]["t"]
    assert t - words[0].t0 >= 1.2 and words[-1].t1 - t >= 1.8


def test_what_is_missing_is_said():
    with pytest.raises(ValueError, match="where the numbers come from"):
        write.by_rule("show the change", table("temperature.csv"), [])
    with pytest.raises(ValueError, match="two stretches"):
        write.by_rule("compare the averages, source NASA", table("temperature.csv"), [])
    assert write.source_of("", "# Source: The harbour office\nyear,v\n") == "The harbour office"


def _answers(monkeypatch, data):
    seen = {}

    def ask(cfg, system, user, schema, check=None, **kw):  # noqa: ANN001, ANN003
        seen["user"] = user
        wrong = check(data) if data is not None else ["no answer"]
        return SimpleNamespace(data=None if wrong else data, why="; ".join(wrong), choice=lambda: {"model": "m"})

    monkeypatch.setattr(llm, "ask_tiers", ask)
    return seen


ASK = "bars, mark 2024, source NASA GISTEMP v4"


@pytest.mark.parametrize(
    "answer", [None, "text", {}, {"kind": "bars", "file": "x", "title": "Up by 9 degrees", "source": "x y z"}, {"kind": "pie"}]
)
def test_a_wrong_answer_leaves_the_rules_document(monkeypatch, answer):
    words = timed(CASES["bars"]["text"])
    _answers(monkeypatch, answer)
    doc, who = write.write({}, ASK, table("temperature.csv"), words)
    assert doc == write.by_rule(ASK, table("temperature.csv"), words) and who["by"] == "rules"


def test_a_right_answer_is_used(monkeypatch):
    words = timed(CASES["bars"]["text"])
    better = {**write.by_rule(ASK, table("temperature.csv"), words), "title": "The world is getting warmer"}
    better["marks"] = [{"x": 2024, "label": "the warmest year", "word": "warmest", "t": 9999.0}]
    seen = _answers(monkeypatch, better)
    doc, who = write.write({}, ASK, table("temperature.csv"), words)
    assert who["by"] == "model" and doc["title"] == better["title"]
    said = next(w.t0 for w in words if w.text == "warmest")
    assert doc["marks"][0]["t"] == said  # when a word is said is looked up, not believed
    assert "decades" in seen["user"] and "1880" in seen["user"]


def test_a_model_cannot_name_a_source(monkeypatch):
    words = timed(CASES["bars"]["text"])
    _answers(monkeypatch, {**write.by_rule(ASK, table("temperature.csv"), words), "source": "A very serious institute"})
    doc, _ = write.write({}, ASK, table("temperature.csv"), words)
    assert doc["source"] == "NASA GISTEMP v4" and "serious" not in json.dumps(doc)
