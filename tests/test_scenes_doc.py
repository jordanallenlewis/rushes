import copy

import pytest

from rushes.scenes import doc, plan
from tests.scene_words import TEXTS, timed


@pytest.fixture
def scene():
    words = timed(TEXTS["tree"])
    s = plan.choose(words)[0]
    return s.doc, words[s.i0 : s.i1 + 1]


def test_a_planned_document_is_sound(scene):
    assert doc.problems(*scene) == []


def test_nothing_that_was_not_said(scene):
    d, words = scene
    k = next(i for i, s in enumerate(d["steps"]) if s.get("number"))
    for field, typed in (("number", {"value": 12345}), ("label", {"text": "never said"}), ("number", [0, 1]), ("label", [0, 99])):
        other = copy.deepcopy(d)
        other["steps"][k][field] = typed  # without a source; words that are no number; words nobody said
        assert doc.problems(other, words), typed
    early = copy.deepcopy(d)
    early["steps"][k]["word"] = d["steps"][k]["number"][0] - 1
    assert any("before it is said" in p for p in doc.problems(early, words))


def test_nothing_comes_from_nowhere(scene):
    d, words = scene
    d = copy.deepcopy(d)
    d["objects"]["other"] = {"icon": "house"}
    d["steps"].append({"word": len(words) - 1, "do": "next", "of": "other", "from": "nobody"})
    assert doc.problems(d, words)


@pytest.mark.parametrize(
    "bad", [None, [], {}, {"objects": {}, "steps": []}, {"objects": {"a": {"icon": "no-such"}}, "steps": []}]
)
def test_nonsense_is_refused_not_raised(scene, bad):
    assert doc.problems(bad, scene[1])
