import numpy as np

from rushes.scenes import draw, play
from rushes.scenes.numbers.base import column_shape
from tests.scene_words import made


def test_the_same_score_gives_the_same_frame():
    a, b = (draw.Painter(made("tree").score, 640, 360) for _ in range(2))
    b.frame(3)  # what was painted before leaves nothing behind
    assert np.array_equal(a.frame(40), b.frame(40))
    assert a.frame(40).shape == (360, 640, 3)


def test_fast_frames_are_blurred():
    score = play.ready(made("tree").score)
    speeds = [play.speed(score, f) for f in range(score["frames"] - 1)]
    fast, slow = int(np.argmax(speeds)), int(np.argmin(speeds))
    scale = 3840 / score["w"]
    assert draw.moments(score, slow, scale) == draw.STILL
    n = draw.moments(score, fast, scale)
    assert n > draw.STILL
    assert speeds[fast] * scale * draw.SHUTTER / n <= draw.GAP * 2 or n == draw.MOST


def test_the_picture_has_the_styles_paper():
    img = draw.Painter(made("ship").score, 320, 180).frame(0)
    assert np.abs(img[2, 2].astype(int) - draw.rgb("#f4efe4")).max() <= 2


def test_column_light():
    """Positive and negative bars keep their exact ends while growing. Only the chart gets the pool of light."""
    score = {
        "w": 400, "h": 360, "shapes": {}, "camera": {"x": [[0, 0]], "y": [[0, 0]], "z": [[0, 1]]},
        "palette": {"paper": "#03070d", "column": "#a3ceff", "cap": "#ffffff", "ink": "#ffffff"},
        "nodes": [
            {
                "kind": "turn", "id": str(x), "pairs": [column_shape(x, 20, 180, tip)], "width": 0, "line": "ink",
                "x": [[0, 0]], "y": [[0, 0]], "s": [[0, 1]], "fill": "column", "on": [0, 100],
                "u": [[0, 0, "lin"], [10, 0.5, "hold"], [20, 1, "hold"]],
            }
            for x, tip in ((100, 40), (200, 320))
        ],
    }  # fmt: skip
    painter = draw.Painter(score, 400, 360)
    blank = painter.frame(0)
    assert blank[173, 312, 2] > blank[173, 0, 2] + 30
    for frame, height in [(10, 70), (20, 140)]:
        img = painter.frame(frame)
        for x, sign in [(100, -1), (200, 1)]:
            tip = 180 + height * sign
            assert img[tip - 2 * sign, x].min() > 240
            assert img[tip + 2 * sign, x].max() < 120
            assert img[tip - 10 * sign, x, 2] > img[180 + 8 * sign, x, 2] + 60
            assert img[tip - 2 * sign, x - 10].max() < 200  # rounded corner
            if frame == 20:
                assert img[tip, x + 13, 2] > blank[tip, x + 13, 2] + 10
    # No cap in the palette means ordinary flat fills even when a node happens to be named column.
    del score["palette"]["cap"]
    plain = draw.Painter(score, 400, 360).frame(20)
    assert np.array_equal(plain[42, 100], draw.rgb("#a3ceff"))
    assert np.array_equal(plain[173, 312], draw.rgb("#03070d"))
