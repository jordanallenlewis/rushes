import copy

import pytest

from rushes.scenes import doc, plan
from rushes.scenes import doc as D
from rushes.scenes import say as Y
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


def test_an_arrow_needs_the_words():
    objects = {"cat": {"icon": "cat"}, "house": {"icon": "house"}}
    apart = timed("The cat sleeps all day, and the house is large.")
    for do in ("next", "become"):
        d = {
            "objects": objects,
            "steps": [{"word": 1, "do": "show", "of": "cat"}, {"word": 7, "do": do, "of": "house", "from": "cat"}],
        }
        assert any("do not say" in p for p in doc.problems(d, apart))
    for do in ("beside", "fresh"):
        d["steps"][1] = {"word": 7, "do": do, "of": "house"}
        assert doc.problems(d, apart) == []
    joined = timed("Every flower gives a bit of honey.")
    d = {"objects": {"flower": {"icon": "flower"}, "jar": {"icon": "jar"}},
         "steps": [{"word": 1, "do": "show", "of": "flower"}, {"word": 6, "do": "next", "of": "jar", "from": "flower"}]}  # fmt: skip
    assert doc.problems(d, joined) == []


@pytest.mark.parametrize("text", [
    "One in three adults sleeps less than seven hours a night. The brain makes up only two percent of your weight.",
    "The cow stands there and it takes ten litres of milk to make one kilo of cheese.",
    "The cat does not become a dog, and two dogs never make three cats.",
])  # fmt: skip
def test_things_that_only_follow_each_other_get_no_arrow(text):
    got = plan.scene_for(timed(text))
    assert got is None or not {"next", "become"} & {s["do"] for s in got[0]["steps"]}


def test_a_chart_says_what_it_is_of():
    def about(text):
        words = timed(text)
        amounts = [x for x in Y.found(words) if isinstance(x, Y.Amount)]
        years = [x for x in Y.found(words) if isinstance(x, Y.Year)]
        doc = {
            "objects": {"c": {"kind": "chart"}},
            "steps": [
                {"word": a.i0, "do": "bar", "of": "c", "number": [a.i0, a.i1], "label": [y.i0, y.i1]}
                for a, y in zip(amounts, years)
            ],
        }
        wrong = D.problems(doc, words)
        got = {} if wrong else D.resolve(doc, words)["objects"]["c"]
        return [" ".join(got[k]["words"]) for k in ("subject", "of") if k in got], wrong, D.opens(doc, words)

    made = "In 2010, solar made four percent of the town's power. In 2018 it was seventeen percent."
    assert about(made) == (["solar", "of the town's power"], [], 2)
    assert about("The average rent was $900 in 2010. In 2020 it was $1,400.")[0] == ["average rent"]
    assert about("In 1990 there were four hundred whales. In 2020 there were nine hundred whales.")[0] == ["whales"]
    got, wrong, _ = about("In 2010 it was four percent. In 2018 it was seventeen percent.")
    assert not got and "what the values of the chart are of" in wrong[0]
    assert not [
        s for s in plan.choose(timed("In 2010 it was 4 percent. In 2018 it was 17 percent."), enough=0.0) if "years" in s.why
    ]


def test_a_share_says_what_became_of_them_only_when_that_is_said():
    def told(text):
        words = timed(text)
        got = plan.scene_for(words)
        assert got is not None and not D.problems(got[0], words)
        return [" ".join(s["what"]["words"]) for s in D.resolve(got[0], words)["steps"] if "what" in s]

    first = "We picked twelve coffee beans, and "
    assert told(first + "four of the twelve beans were already broken.") == ["were already broken"]
    assert told(first + "four of the twelve beans, they said.") == []
    assert told(first + "four of the twelve beans were sold for nine dollars.") == []  # a number of its own
