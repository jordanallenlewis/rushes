import numpy as np
import pytest

from rushes.scenes import check, doc, draw, make, plan, play
from rushes.stages.qa import flat_frame_indices
from tests.scene_words import TEXTS, made, timed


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


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
@pytest.mark.parametrize(
    "text", [*TEXTS.values(), "Paris is far from Berlin, and Berlin is far from Warsaw, which took us nine days."]
)
def test_a_scene_never_opens_or_ends_on_an_empty_stage(text, size):
    words = timed(text)
    scene = plan.choose(words, enough=0.0)[0]
    m = make.make(scene, words, 30.0, words[-1].t1 + 2, make.style_of({}), size)
    first = doc.opens(scene.doc, words[scene.i0 : scene.i1 + 1])
    assert m.f0 == round(words[scene.i0 + first].t0 * 30)  # it opens on the word of its first picture
    painter = draw.Painter(m.score, size[0] // 6, size[1] // 6)
    n = m.score["frames"]
    frames = np.stack([painter.frame(f) for f in (*range(5), *range(n - 5, n))])
    assert flat_frame_indices(frames) == []
    paper = frames[:, 1:2, 1:2].astype(int)
    assert ((np.abs(frames - paper).max(3) > 24).mean((1, 2)) > 0.01).all()


def test_an_empty_stage_is_refused():
    score = made("coffee").score
    for n in score["nodes"]:
        n["on"] = [max(5, n["on"][0]), n["on"][1]]
    assert check.empty(play.ready(score)) == [0]
