"""The type of a designed thumbnail (rushes.thumbs.lettering): breaks by sense, even margins, colour from the picture."""

import itertools

import numpy as np
import pytest

from rushes.thumbs import lettering
from rushes.thumbs.band import contrast_ratio
from rushes.thumbs.draw import draw
from rushes.thumbs.lettering import HEAVY, TEXT, bad_break, set_words

LINES = [
    "Turn on the cache",
    "Nobody told me about this",
    "Only 9 months of work",
    "Check your bank account",
    "The river is rising fast",
    "It costs $4,000 a year",
]


@pytest.mark.parametrize("line", LINES)
@pytest.mark.parametrize("face", [HEAVY, TEXT])
def test_lines_break_by_sense(line, face):
    for width in (260, 420, 640):
        block = set_words(line.split(), face, width, 400, most_lines=4)
        assert " ".join(block.lines) == line
        assert not any(bad_break(a, b) for a, b in itertools.pairwise(block.lines)), block.lines


def test_a_number_keeps_its_unit_and_a_verb_its_particle():
    assert bad_break("only 9", "months of work") and bad_break("the end of", "it") and bad_break("Turn", "on the cache")
    assert not bad_break("Turn on", "the cache") and not bad_break("Nobody told", "me")


@pytest.mark.parametrize("align", ["left", "right"])
def test_lines_align_by_their_ink(align):
    block = set_words(["Just", "wait", "a", "minute", "Tom"], TEXT, 420, 500, align=align, most_lines=3)
    at = (40.0, 30.0)
    masks = lettering.paint(block, at, (600, 700))
    edges = []
    for mask in masks:
        columns = np.nonzero((mask > 0.4).any(axis=0))[0]
        edges.append(int(columns.min()) if align == "left" else int(columns.max()))
    assert len(masks) > 1 and max(edges) - min(edges) <= 3, edges


@pytest.mark.parametrize(
    "words", [["Donaudampfschifffahrtsgesellschaft"], ["A"], ["one"] * 14, ["Почему", "тает", "лёд?"], ["50%", "weniger"]]
)
def test_every_word_is_drawn_inside_the_space(words):
    block = set_words(words, TEXT, 300, 260, most_lines=5)
    assert " ".join(block.lines).split() == words
    assert block.width <= 301 and block.height <= 262
    assert all(mask.max() > 0.5 for mask in lettering.paint(block, (0, 0), (300, 340)))


def test_large_type_is_set_tight():
    wide = sum(lettering._font(str(lettering.SANS), 100).getlength(c) for c in "moving")
    block = set_words(["moving"], TEXT, 9999, 9999, line_height=73)
    assert block.width < wide * block.size / 100


def _picture(tmp_path, colour, name="p.png"):  # noqa: ANN001, ANN202
    from PIL import Image

    rng = np.random.default_rng(1)
    rgb = np.clip(np.full((540, 960, 3), colour, np.float32) + rng.normal(0, 5, (540, 960, 1)), 0, 255).astype(np.uint8)
    rgb[180:380, 620:820] = (200, 60, 40)
    path = tmp_path / name
    Image.fromarray(rgb).save(path)
    return {"path": str(path), "kind": "thing", "focus": [0.64, 0.33, 0.21, 0.37]}


def test_colours_come_from_the_picture_and_read_on_it(tmp_path):
    dark = draw(
        {"format": "statement", "words": ["Ships", "never", "sleep"], "mark": 1, "pictures": [_picture(tmp_path, 40)]}, (640, 360)
    )
    light = draw(
        {"format": "statement", "words": ["Ships", "never", "sleep"], "mark": 1, "pictures": [_picture(tmp_path, 238, "l.png")]},
        (640, 360),
    )
    assert dark.metrics["ground"] == "dark" and light.metrics["ground"] == "light"
    for drawn in (dark, light):
        rgb = np.asarray(drawn.image, np.float32)
        letters = drawn.text > 0.95
        near = np.zeros(letters.shape, bool)
        x0, y0, x1, y1 = (round(v) for v in drawn.metrics["ink"][0])
        near[y0:y1, x0:x1] = True
        ink, ground = rgb[letters].mean(axis=0), rgb[near & (drawn.text < 0.02)].mean(axis=0)
        assert contrast_ratio(ink, ground) >= 4.5


def test_no_glow_outline_or_box_by_default(tmp_path):
    """Close to the letters the picture is what it is a little further away: nothing is drawn around them."""
    import cv2

    drawn = draw(
        {"format": "number", "figure": "9", "unit": "months", "words": ["9", "months"], "pictures": [_picture(tmp_path, 60)]},
        (640, 360),
    )
    gray = np.asarray(drawn.image.convert("L"), np.float32)
    text = (drawn.text > 0.02).astype(np.uint8)
    rings = [cv2.dilate(text, np.ones((n, n), np.uint8)).astype(bool) for n in (3, 9, 15)]
    x0, y0, x1, y1 = (round(v) for v in drawn.metrics["ink"][0])
    inside = np.zeros(gray.shape, bool)
    inside[max(0, y0 - 8) : y1 + 8, max(0, x0 - 8) : x1 + 8] = True
    close, away = gray[rings[1] & ~rings[0] & inside].mean(), gray[rings[2] & ~rings[1] & inside].mean()
    assert abs(close - away) < 4


def test_lines_of_a_script_without_capitals_do_not_touch():
    block = set_words(["لا", "تشرب", "البحر", "ليلا"], TEXT, 300, 400, most_lines=2)
    assert len(block.lines) == 2
    assert block.boxes[1][1] - block.boxes[0][3] > 0.08 * block.size
