"""Large type (#1047), measured on the finished picture."""

from __future__ import annotations

import numpy as np
import pytest

from rushes.bigtype import check as C
from rushes.bigtype import draw as D

W, H = 960, 540


def doc() -> dict:
    words = [
        {"w": 0, "text": "never", "f": 10, "level": "plain", "line": 0, "x": 0.1, "y": 0.4, "width": 0.13, "size": 0.09},
        {"w": 1, "text": "again.", "f": 20, "level": "big", "line": 1, "x": 0.1, "y": 0.6, "width": 0.3, "size": 0.19},
    ]
    return {"fps": 30.0, "width": 1920, "height": 1080, "appear_s": 0.24, "leave_s": 0.17, "fonts": {"pair": "editorial"},
            "groups": [{"f0": 10, "f1": 60, "words": words}]}  # fmt: skip


def frames(ground):  # noqa: ANN001, ANN202
    d = doc()
    for f in range(0, 70):
        rgba = np.zeros((H, W, 4), np.uint8)
        for w in d["groups"][0]["words"]:
            o, blur = D.strength(f, w["f"], 60, 30.0)
            if o:
                s = D.sprite(D.face("editorial", w["level"]), w["text"], w["x"] * W, w["y"] * H, w["size"] * H)
                D.paint(rgba, s, o, blur * w["size"] * H, (245, 245, 245))
        a = rgba[..., 3:].astype(float) / 255
        yield f, (ground(f)[..., None] * (1 - a) + rgba[..., :1] * a)[..., 0].astype(np.uint8)


def test_white_words_on_the_shade_pass():
    worst, n = C.lowest(frames(lambda f: np.full((H, W), 20.0)), C.glyphs(doc(), (W, H)))
    assert n == 70 and worst["contrast"] > 12


def test_a_bright_patch_behind_a_word_is_found():
    def ground(f):  # noqa: ANN001, ANN202
        g = np.full((H, W), 20.0)
        if f == 41:
            g[270:330, 100:220] = 200
        return g

    worst, _ = C.lowest(frames(ground), C.glyphs(doc(), (W, H)))
    assert worst["contrast"] < C.MIN_CONTRAST and worst["frame"] == 41 and worst["word"] == "again."


def test_a_face_under_a_word_is_found():
    g = doc()["groups"]
    assert C.covered([(30, (0.6, 0.1, 0.2, 0.3)), (5, (0.1, 0.3, 0.2, 0.3))], g) == []
    assert C.covered([(30, (0.35, 0.5, 0.2, 0.3))], g)[0]["word"] == "again."


def test_a_hand_under_a_word_is_found():
    """The hand's outline counts, not the box round it, and only while the word is there."""
    g = doc()["groups"]
    beside, under = np.zeros((360, 640), bool), np.zeros((360, 640), bool)
    beside[180:300, 270:420] = True  # right of "again."
    under[170:200, 230:262] = True  # a fingertip on its end
    speck = np.zeros((360, 640), bool)
    speck[180:183, 100:104] = True
    assert C.on_hands([(30, beside), (5, under), (60, under), (30, speck)], g) == []
    hit = C.on_hands([(30, under)], g)
    assert [h["word"] for h in hit] == ["again."] and hit[0]["frame"] == 30


def test_the_words_are_taken_out_of_the_picture():
    d, ground = doc(), np.linspace(60, 160, W).astype(np.uint8)
    words = C.glyphs(d, (W, H))
    f, grey = next(x for x in frames(lambda _: np.tile(ground.astype(float), (H, 1))) if x[0] == 40)
    rgb = np.dstack([grey] * 3)
    assert np.abs(rgb[..., 0].astype(int) - ground).max() > 80
    clean = C.without_words(rgb, f, d, words)
    assert np.abs(clean[..., 0].astype(int) - ground).max() < 12
    assert C.without_words(rgb, 0, d, words) is rgb  # nothing to take out


def test_the_phone_size_is_the_smallest_word():
    assert C.smallest_on_a_phone(doc()) == pytest.approx(0.09 * 202.5)


def test_the_next_line_is_not_the_ground_of_a_word():
    """Lines stand close: a tall letter under a small word is no bright ground behind it. A real bright patch still is."""
    d = doc()
    first = dict(d["groups"][0]["words"][0], text="to", level="plain", x=0.4, y=0.4, size=0.06)
    below = dict(first, text="bold", level="big", y=0.4 + 0.115, size=0.15)
    d["groups"] = [dict(d["groups"][0], words=[first, below])]
    words = C.glyphs(d, (W, H))
    pic = np.full((H, W), 20.0)
    for g in words:
        pic[g.y, g.x][g.near] = 245.0
    assert np.any(words[0].ground) and C.contrast_of(pic, words[0]) > 10
    pic[words[0].y, words[0].x][words[0].ground] = 240.0
    assert C.contrast_of(pic, words[0]) < 1.5
