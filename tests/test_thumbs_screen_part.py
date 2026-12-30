"""One large, readable part of a recorded screen (rushes.thumbs.screen_part)."""

import numpy as np
import pytest

from rushes.thumbs import pick
from rushes.thumbs.assemble import is_private
from rushes.thumbs.screen_part import MAX_ZOOM, READABLE_PX, screen_part

from . import thumb_scenes as scenes

WIDE, TALL = (1280, 720), (1080, 1920)


def _parts(image, lines, canvas=WIDE, places=("bottom", "top"), faces=()):  # noqa: ANN001, ANN202
    return screen_part(np.asarray(image), lines, canvas, places, pick.quality, private=is_private, faces=faces)


def _pixels(record: dict) -> tuple[float, float, float, float]:
    x, y, w, h = record["view"]
    return x * 1920, y * 1080, (x + w) * 1920, (y + h) * 1080


def _inside(box: tuple, part: tuple) -> bool:
    return box[0] >= part[0] and box[1] >= part[1] and box[2] <= part[2] and box[3] <= part[3]


@pytest.mark.parametrize("canvas", [WIDE, TALL])
@pytest.mark.parametrize("at", [150, 520, 900])
def test_the_part_shows_the_largest_words_whole(canvas, at):
    image, lines = scenes.desktop(at=at)
    heading = next(box for text, _sure, box in lines if text == "3 tests failed")
    best = _parts(image, lines, canvas)[0]
    part = _pixels(best)
    assert _inside(heading, part)
    letters = (heading[3] - heading[1]) * 0.7 * 168 / (part[2] - part[0])
    assert letters >= READABLE_PX * 0.8, "readable on a feed tile"
    assert (part[2] - part[0]) / (part[3] - part[1]) == pytest.approx(canvas[0] / canvas[1], rel=0.02)
    assert best["view"][3] >= 1 / MAX_ZOOM - 0.01


@pytest.mark.parametrize("canvas", [WIDE, TALL])
@pytest.mark.parametrize("secret", ["mail someone" + "@" + "example.com today", "password: hunter2", "call 555-010-4477 now"])
def test_private_text_is_never_enlarged(canvas, secret):
    image, lines = scenes.desktop(private=secret)
    box = next(box for text, _sure, box in lines if text == secret)
    parts = _parts(image, lines, canvas)
    for record in parts:
        a, b, c, d = _pixels(record)
        assert box[2] <= a + 1 or box[0] >= c - 1 or box[3] <= b + 1 or box[1] >= d - 1
    assert _parts(image, None, canvas) == [], "no text reader: the screen stays whole"


@pytest.mark.parametrize("box", [(0.0, 0.0, 1920.0, 1080.0), None])
def test_a_screen_full_of_private_text_has_no_part(box):
    image, _lines = scenes.desktop()
    assert _parts(image, [("password", 0.9, box)]) == []


def test_the_other_parts_show_something_else():
    image, lines = scenes.desktop()
    first, *others = _parts(image, lines)
    assert others
    x, y, w, h = first["view"]
    for record in others:
        a, b, c, d = record["view"]
        shared = max(0, min(x + w, a + c) - max(x, a)) * max(0, min(y + h, b + d) - max(y, b))
        assert shared < 0.5 * min(w * h, c * d)


def test_a_screen_without_text_still_gives_a_picture():
    image, _lines = scenes.desktop()
    image.paste((230, 160, 40), (300, 300, 900, 800))
    assert _parts(image, [])


@pytest.mark.parametrize("canvas", [WIDE, TALL])
@pytest.mark.parametrize("left", [100, 900, 1650])
def test_a_face_on_the_screen_is_not_cut_off(canvas, left):
    image, lines = scenes.desktop()
    face = (left, 820, 160, 200)
    record = _parts(image, lines, canvas, faces=[face])[0]
    a, b, c, d = _pixels(record)
    apart = face[0] + face[2] <= a + 1 or face[0] >= c - 1 or face[1] + face[3] <= b + 1 or face[1] >= d - 1
    assert apart or _inside((face[0], face[1], face[0] + face[2], face[1] + face[3]), (a - 1, b - 1, c + 1, d + 1))
