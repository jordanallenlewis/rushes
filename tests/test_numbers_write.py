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
