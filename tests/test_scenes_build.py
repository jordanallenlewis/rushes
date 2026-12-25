import json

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


@pytest.mark.parametrize("fonts", ["editorial", "contrast", "clean", "poster"])
def test_every_style_can_draw(fonts):
    from rushes.scenes import plan
    from tests.scene_words import timed

    words = timed(TEXTS["coffee"])
    dark = make.style_of({"paper": "#15171c", "ink": "#f3efe6", "accent": "#e3b341", "fonts": fonts})
    m = make.make(plan.choose(words)[0], words, 30.0, words[-1].t1 + 2, dark, (1920, 1080))
    assert m.score["palette"]["paper"] == "#15171c"
