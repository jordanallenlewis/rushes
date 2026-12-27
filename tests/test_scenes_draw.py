import numpy as np

from rushes.scenes import draw, play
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
