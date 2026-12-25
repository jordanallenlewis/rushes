import pytest

from rushes.scenes import make, plan
from tests.scene_words import TEXTS, timed


def _one(name="coffee"):
    words = timed(TEXTS[name])
    return words, plan.choose(words)[0]


def test_same_words_same_score():
    words, scene = _one()
    a, b = (make.make(scene, words, 30.0, 60.0, make.style_of({}), (1920, 1080), 0.8).score for _ in range(2))
    assert a["facts"] == b["facts"] and a["frames"] == b["frames"]


def test_a_rule_that_is_broken_is_named():
    words, scene = _one()
    with pytest.raises(make.Refused, match="[a-z]{4}"):
        make.make(scene, words, 30.0, 60.0, make.style_of({"paper": "#1b1813"}), (1920, 1080))  # ink on ink
    with pytest.raises(make.Refused, match="shorter than a second"):
        make.make(scene, words, 30.0, scene.t0 + 0.5, make.style_of({}), (1920, 1080))


def test_by_hand_and_hidden():
    words, scene = _one()
    took = [w.t0 + 100 for w in words]  # the take's clock
    t, n = took[scene.i0], scene.i1 - scene.i0 + 1
    mine = {"t": t, "words": n, "scene": scene.doc}
    got, left = make.plans(words, took, [mine], [], False, 3, 20)
    assert [s.why for s in got] == [make.BY_HAND] and not left
    got, _ = make.plans(words, took, [{"t": t, "hide": True}], [], True, 3, 20)
    assert got == []
    got, left = make.plans(words, took, [{**mine, "t": 5000}], [], False, 3, 20)
    assert not got and "not in the video" in left[0]["why"]
    bad = {"objects": {"a": {"icon": "nothing-like-it"}}, "steps": [{"word": 0, "do": "show", "of": "a"}]}
    got, left = make.plans(words, took, [{**mine, "scene": bad}], [], False, 3, 20)
    assert not got and left[0]["why"]
