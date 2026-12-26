"""Large type (#1047): glyph places, the entrance and the straight-alpha frame."""

from __future__ import annotations

import numpy as np
import pytest

from rushes.bigtype import draw as D
from rushes.bigtype import words as W


def test_words_never_move():
    s = D.sprite(D.face("editorial", "plain"), "record", 200.4, 180.0, 60.0)
    seen = []
    for f in range(10, 40):
        rgba = np.zeros((300, 600, 4), np.uint8)
        o, blur = D.strength(f, 10, 40, 30.0)
        D.paint(rgba, s, o, blur * 60, (255, 255, 255))
        a = rgba[..., 3].astype(float)
        assert a.max() > 0
        ys, xs = np.mgrid[:300, :600]
        seen.append(((a * xs).sum() / a.sum(), (a * ys).sum() / a.sum()))
    assert np.ptp(np.array(seen), axis=0).max() < 0.35  # pixels: the centre of the ink, through blur and fade


def test_a_word_is_there_on_its_first_frame_and_gone_after_its_last():
    assert D.strength(9, 10, 40, 30.0)[0] == 0 and D.strength(40, 10, 40, 30.0)[0] == 0
    assert D.strength(10, 10, 40, 30.0)[0] > 0.3 and D.strength(12, 10, 40, 30.0)[0] > 0.7
    assert D.strength(25, 10, 40, 30.0) == (1.0, 0.0)
    assert 0.02 < D.strength(10, 10, 40, 30.0)[1] < 0.2  # out of a small blur


@pytest.mark.parametrize("pair", sorted(D.PAIRS))
def test_every_pair_has_its_fonts(pair):
    assert (D.FONTS / D.PAIRS[pair].small).is_file() and (D.FONTS / D.PAIRS[pair].big).is_file()
    ws = [W.Word(0, 0, 1, "all", "quiet", 0), W.Word(1, 1, 2, "records", "big", 1)]
    a, b = D.lay_words(ws, pair, 50.0, (400.0, 300.0))
    assert (
        a["y"] < b["y"] and a["x"] + a["w"] / 2 == pytest.approx(400, abs=0.5) and b["size"] == pytest.approx(50 * W.SIZES["big"])
    )


def test_paint_keeps_clear_of_somebody_in_front():
    rgba, hold = np.zeros((200, 300, 4), np.uint8), np.zeros((200, 300), np.float32)
    hold[:, 150:] = 1
    D.paint(rgba, D.sprite(D.face("clean", "big"), "MMMM", 60.0, 120.0, 70.0), 1.0, 0.0, (250, 250, 250), hold)
    assert rgba[:, :150, 3].max() == 255 and rgba[:, 150:, 3].max() == 0
