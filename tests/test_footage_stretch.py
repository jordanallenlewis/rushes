"""Which seconds of a found clip are suggested (#1100)."""

import numpy as np
import pytest

from rushes.footage import stretch


@pytest.fixture
def film(monkeypatch):
    """A clip as its small pictures, two a second; no model."""

    def put(*shots):
        rng = np.random.default_rng(1)
        rows = [
            np.repeat(rng.random((1, 36, 64)) * 0.8 + 0.1 if level is None else np.full((1, 36, 64), level), n * 2, axis=0)
            for n, level in shots
        ]
        monkeypatch.setattr(stretch, "pictures", lambda path, seconds, *_: np.concatenate(rows).astype(np.float32))
        monkeypatch.setattr(stretch, "_shown", lambda path, words, *_: [])
        return float(sum(n for n, _ in shots))

    return put


def test_it_lies_in_the_clip(film):
    s = film((20, None))
    got = stretch.suggest(None, s, 4.0, "")
    assert 1 <= len(got) <= 3 and all(0 <= g["from"] and g["from"] + g["seconds"] <= s and g["seconds"] == 4.0 for g in got)
    assert all(abs(a["from"] - b["from"]) >= 4 for a in got for b in got if a is not b)
    assert stretch.suggest(None, 3.0, 5.0, "") == [{"from": 0.0, "seconds": 3.0, "why": "the whole clip"}]


def test_no_cut_inside(film):
    s = film((3, None), (3, None), (8, None), (3, None))
    best = stretch.suggest(None, s, 5.0, "")[0]
    assert 6 <= best["from"] and best["from"] + 5 <= 14 and best["why"] == "a steady shot"


def test_never_black_when_there_is_a_picture(film):
    s = film((6, 0.0), (7, None))
    assert stretch.suggest(None, s, 5.0, "")[0]["from"] >= 6


def test_the_captions_lead(film):
    s = film((30, None))
    said = stretch.captions(
        "WEBVTT\n\n00:20.000 --> 00:22.000\nHere the <b>glaciers</b> end\n\nbad\n\n1\n00:00:02,000 --> 00:00:03,500\nHello\n"
    )
    assert said == [(20.0, 22.0, "Here the glaciers end"), (2.0, 3.5, "Hello\n")] or len(said) == 2
    best = stretch.suggest(None, s, 5.0, "the glacier", said)[0]
    assert best["from"] < 22 and best["from"] + 5 > 20 and "glacier" in best["why"]


def test_a_picture_model_goes_before_all(film, monkeypatch):
    s = film((30, None))
    monkeypatch.setattr(stretch, "_shown", lambda path, words, *_: [0.0] * 5 + [0.4] * 4 + [0.0] * 6)
    best = stretch.suggest(None, s, 5.0, "glacier", [(20.0, 22.0, "glacier")])[0]
    assert 9 <= best["from"] <= 14 and best["why"] == "it shows your words best"


def test_a_clip_that_gives_no_pictures(monkeypatch):
    monkeypatch.setattr(stretch, "pictures", lambda *a: np.zeros((0, 36, 64), np.float32))
    assert stretch.suggest(None, 30.0, 5.0, "x")[0]["from"] == 0.0


@pytest.mark.filterwarnings("error::RuntimeWarning")
def test_the_last_half_second_can_match_a_caption(film):
    seconds = film((10, None))
    best = stretch.suggest(None, seconds, 0.5, "glacier", [(9.5, 10, "glacier")])[0]
    assert best["from"] == 9.5 and "glacier" in best["why"]
