import json

import numpy as np
import pytest

from rushes.scenes import check, make, play
from tests.scene_words import TEXTS, made


@pytest.mark.parametrize("size", [(3840, 2160), (1080, 1920)])
@pytest.mark.parametrize("name", TEXTS)
def test_every_change_starts_on_its_word(name, size):
    m = made(name, size)
    assert m.score["facts"]
    for row in m.score["facts"]:
        before = [n["id"] for n in m.score["nodes"] if n["on"][0] < row["f"]]
        assert row["f"] < m.score["frames"] and len(before) < len(m.score["nodes"])


@pytest.mark.parametrize("name", TEXTS)
def test_texts_keep_apart(name):
    m = made(name)
    score = play.ready(m.score)
    x0, y0, x1, y1 = 0.0, 0.0, score["w"], score["h"]
    f = score["frames"] - 1
    texts = [box for node, _, box in check.boxes(score, f) if check._is_text(node)]
    for i, a in enumerate(texts):
        assert x0 <= a[0] and y0 <= a[1] and a[2] <= x1 and a[3] <= y1
        assert all(check._hits(a, b) <= 0 for b in texts[i + 1 :])


def test_the_same_document_gives_the_same_score():
    a, b = made("coffee").score, made("coffee").score
    clean = lambda s: json.dumps(s, sort_keys=True, default=lambda o: getattr(o, "tolist", lambda: str(o))())  # noqa: E731
    assert clean(a) == clean(b)


@pytest.mark.parametrize("fonts", ["clean", "poster"])
def test_every_style_can_draw(fonts):
    from rushes.scenes import plan
    from tests.scene_words import timed

    words = timed(TEXTS["coffee"])
    dark = make.style_of({"paper": "#15171c", "ink": "#f3efe6", "accent": "#e3b341", "fonts": fonts})
    m = make.make(plan.choose(words)[0], words, 30.0, words[-1].t1 + 2, dark, (1920, 1080))
    assert m.score["palette"]["paper"] == "#15171c"


def said(text, size=(1920, 1080)):
    from rushes.scenes import plan
    from tests.scene_words import timed

    words = timed(text)
    return make.make(plan.choose(words, enough=0)[0], words, 30.0, words[-1].t1 + 2, make.style_of({}), size)


@pytest.mark.parametrize("text, count", [
    (TEXTS["coffee"], 2000),
    ("A full bus carries forty people. The driver stops for them at nine houses on the way to the school.", 40),
    ("There are eight billion people on this planet, and every one of them needs a house and a cup of water.", 1),
])  # fmt: skip
def test_a_crowd_is_as_many_as_its_number(text, count):
    m = said(text)
    seen = set()
    for f in range(0, m.score["frames"], 5):
        for node, op, _ in check.boxes(m.score, f):
            if node.get("_says"):
                seen.add(int((op["at"][:, 2] > 0.5).sum()))
    assert count in seen


def test_a_ship_keeps_to_the_water():
    m = made("ship")
    assert m.score["map"] and check.aground(m.score) == []


@pytest.mark.parametrize("text, rides", [
    ("The ship leaves Moscow, passes Warsaw and reaches Vienna after thirty days.", False),  # no sea there
    ("The train goes from Paris to Berlin and then on to Warsaw in fourteen hours.", True),
    ("The train goes from London to Boston and then on to Chicago in fourteen hours.", False),
])  # fmt: skip
def test_a_vehicle_goes_only_where_it_can(text, rides):
    m = said(text)
    assert any(n.get("crisp") for n in m.score["nodes"]) == rides


def test_a_country_lights_up_only_when_it_is_named():
    def lit(text):
        land = next(n for n in said(text).score["nodes"] if n.get("shape") == "dot")
        return bool((np.asarray(land["forms"][-1]["p"]).reshape(-1, 4)[:, 3] == 0).any())

    assert not lit(TEXTS["ship"])
    assert lit("Coffee travels from Brazil to Hamburg and then on to Vienna in forty days.")
