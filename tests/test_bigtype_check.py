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


def test_every_frame_on_which_something_moves_under_a_word_is_looked_at():
    """A hand that crosses a word for one frame, between two of the regular looks."""
    d = doc()
    looks = C.Looks(d["groups"], 5)
    seen = []
    for f in range(70):
        rgb = np.full((H, W, 3), 20, np.uint8)
        if f == 43:
            rgb[270:330, 100:160] = 60  # dim: it is in the shade
        if f == 38:
            rgb[:100, 600:] = 200  # something far from the words
        if looks.wanted(f, rgb):
            seen.append(f)
    assert {43, 44} <= set(seen) and not {36, 37, 38, 39} & set(seen)  # it comes, it goes
    assert set(range(10, 60, 5)) <= set(seen) and min(seen) == 10 and max(seen) < 60  # and the regular looks
    assert 20 in seen  # a word that joins


def test_the_least_of_every_block_is_kept():
    d = doc()
    d["groups"][0]["id"] = "type:0"
    each: dict[str, float] = {}
    worst, _ = C.lowest(frames(lambda f: np.full((H, W), 20.0)), C.glyphs(d, (W, H)), each)
    assert set(each) == {"type:0"} and round(each["type:0"], 2) == worst["contrast"]


def test_a_face_seen_on_one_frame_only_is_no_face():
    """Smoke that looks like one for a frame (tests/fixtures/real/engine.mp4)."""
    smoke, person = (0.33, 0.07, 0.26, 0.47), (0.6, 0.1, 0.2, 0.3)
    rows = [(29, smoke), *((f, (person[0] + f / 1000, *person[1:])) for f in (10, 14, 18))]
    assert C.confirmed(rows, 25.0) == rows[1:]
    assert C.confirmed(None, 25.0) is None


def test_a_word_that_goes_with_the_picture_is_judged_before():
    """The video ends on its words and fades to black: they are as dark as everything else then."""

    def fading():  # noqa: ANN202
        for f, grey in frames(lambda _: np.full((H, W), 70.0)):
            yield f, (grey * min(1.0, max(0.0, (54 - f) / 10))).astype(np.uint8)

    whole, _ = C.lowest(fading(), C.glyphs(doc(), (W, H)))
    lit, _ = C.lowest(fading(), C.glyphs(doc(), (W, H), (0, 45)))
    assert whole["contrast"] < C.MIN_CONTRAST < lit["contrast"]


def test_a_brief_word_is_measured():
    """The next block takes it away after a few frames: it counts on the frame it stands out most."""
    d = doc()
    d["groups"][0]["words"][1]["f"] = 54
    words = C.glyphs(d, (W, H))
    assert [g.text for g in words] == ["never", "again."]
    assert words[1].f1 == words[1].f0 + 1 and 56 <= words[1].f0 < 60


def test_a_small_face_wholly_under_a_large_word_is_found():
    """It is a small part of the word and still a face."""
    g = doc()["groups"]
    face = np.zeros((360, 640), bool)
    face[165:178, 130:143] = True
    hits = C.on_hands([(30, face), (34, face)], g)
    assert [h["word"] for h in hits] == ["again."] * 2
    assert len(C.lasting(hits, 25.0)) == 2 and C.lasting(hits[:1], 25.0) == []  # once only: a speck
    big = np.zeros((360, 640), bool)
    big[160:215, 80:200] = True
    assert len(C.lasting(C.on_hands([(30, big)], g), 25.0)) == 1  # a hand counts on one frame


def test_a_word_that_starts_with_the_end_fade_is_not_judged_half_there():
    d = doc()
    d["groups"][0]["words"][1]["f"] = 43
    assert [g.text for g in C.glyphs(d, (W, H), (0, 45))] == ["never"]


def test_fast_speech_shortens_the_fade_for_every_word_in_the_block():
    d = doc()
    d["groups"][0]["words"][1]["f"] = 54
    first = C.glyphs(d, (W, H))[0]
    assert first.f0 <= 58 < first.f1  # two frames left, the fade takes only one and a half


def test_an_uncertain_face_gets_another_look():
    groups = doc()["groups"]
    for f in range(25, 45):
        box = (0.2299, 0.35, 0.03, 0.05)
        rows = [(f, box)]
        assert not C.face_hits(rows, groups, 30, {f}, lambda _: [])
        assert C.face_hits(rows, groups, 30, {f}, lambda _: None)
        for delta in (-1, 1):

            def again(k, at=f + delta, b=box):
                return [(k, b)] if k == at else []

            assert C.face_hits(rows, groups, 30, {f}, again)[0]["frame"] == f
            assert C.face_hits(rows + [(f + delta, box)], groups, 30, {f, f + delta}, lambda _: [])[0]["frame"] == f


def test_the_contrast_limit_is_four_and_a_half():
    assert C.MIN_CONTRAST == 4.5
