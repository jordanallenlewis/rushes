import copy
from types import SimpleNamespace

import pytest

from rushes import llm
from rushes.scenes import doc, plan, write
from tests.scene_words import TEXTS, timed


@pytest.fixture
def start():
    words = timed(TEXTS["coffee"])
    s = plan.choose(words)[0]
    return s.doc, words[s.i0 : s.i1 + 1]


def _answers(monkeypatch, data):
    def ask(cfg, system, user, schema, check=None, **kw):  # noqa: ANN001, ANN003
        assert "0:" in user
        wrong = check(data) if data is not None else ["no answer"]
        return SimpleNamespace(data=None if wrong else data, why="; ".join(wrong), choice=lambda: {"model": "m"})

    monkeypatch.setattr(llm, "ask_tiers", ask)


def test_a_wrong_answer_leaves_the_rules_scene(monkeypatch, start):
    d, words = start
    for data in (None, {}, {"objects": {"a": {"icon": "coffee"}}, "steps": [{"word": 999, "do": "show", "of": "a"}]}):
        _answers(monkeypatch, data)
        got, who = write.scene({}, words, d)
        assert got == d and who["by"] == "rules"


def test_a_right_answer_is_used(monkeypatch, start):
    d, words = start
    other = copy.deepcopy(d)
    other["steps"] = other["steps"][:-1]
    assert doc.problems(other, words) == []
    _answers(monkeypatch, other)
    got, who = write.scene({}, words, d)
    assert got == other and who["by"] == "model"


def test_a_model_cannot_name_a_source():
    from jsonschema import Draft202012Validator

    ok = {"objects": {"a": {"icon": "coffee"}}, "steps": [{"word": 0, "do": "number", "of": "a", "number": [0, 1]}]}
    check = Draft202012Validator(write.SCHEMA)
    assert check.is_valid(ok)
    typed = copy.deepcopy(ok)
    typed["steps"][0]["number"] = {"value": 7, "source": "somebody"}
    assert Draft202012Validator(doc.SCHEMA).is_valid(typed) and not check.is_valid(typed)
