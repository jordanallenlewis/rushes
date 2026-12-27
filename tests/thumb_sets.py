"""Sets of example thumbnails, drawn here: three manners that nobody would mix up, each on many made pictures."""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from rushes.thumbs.poster import BUNDLED

SIZE = (1280, 720)
LINES = ("FROZEN PIPES", "GARDEN SHED", "NIGHT TRAIN", "PAPER BOATS", "SILENT ENGINE", "WINTER BREAD")


def scene(seed: int, base: tuple, other: tuple, busy: int = 40) -> np.ndarray:
    """A made picture: a slope between two colours with soft blobs, and nothing that looks like a letter."""
    rng = np.random.default_rng(seed)
    w, h = SIZE
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    t = np.clip((xx / w * rng.uniform(0.3, 0.7) + yy / h * 0.5), 0, 1)[..., None]
    pic = np.asarray(base, np.float32) * (1 - t) + np.asarray(other, np.float32) * t
    for _ in range(busy):
        x, y, r = rng.uniform(0, w), rng.uniform(0, h), rng.uniform(40, 190)
        blob = np.exp(-(((xx - x) ** 2 + (yy - y) ** 2) / (2 * r * r)))[..., None]
        pic += blob * rng.uniform(-26, 26)
    pic += cv2.GaussianBlur(rng.normal(0, 14, (h, w)).astype(np.float32), (0, 0), 2.0)[..., None]
    return np.clip(pic, 0, 255).astype(np.uint8)


def write(pic, lines, font, size, at, fill, *, stroke=0, box=None, right=False, edge=(0, 0, 0)):  # noqa: ANN001, PLR0913
    im = Image.fromarray(pic)
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(str(BUNDLED[font]), size)
    y = at[1]
    for line in lines:
        a, top, b, low = f.getbbox(line)
        x = at[0] - (b - a) if right else at[0]
        if box:
            d.rectangle([x - 24, y - 20, x + b - a + 24, y + low - top + 20], fill=box)
        d.text((x - a, y - top), line, font=f, fill=fill, stroke_width=stroke, stroke_fill=edge)
        y += low - top + (62 if box else 30)
    return np.asarray(im)


def loud(i: int) -> np.ndarray:
    """Yellow heavy capitals with a black edge at the bottom left, on strong warm colours."""
    pic = scene(i, (236, 120, 30), (190, 40, 40))
    return write(pic, LINES[i % 6].split(), "anton", 170, (50, 330), (255, 224, 0), stroke=12)


def quiet(i: int) -> np.ndarray:
    """Rather small white letters with serifs at the top right, on dark, quiet, cool pictures."""
    pic = scene(100 + i, (30, 40, 58), (52, 60, 74))
    return write(pic, [LINES[i % 6].capitalize()], "instrument-serif", 112, (1230, 56), (255, 255, 255), right=True)


def boxed(i: int) -> np.ndarray:
    """Black bold words on a white box at the top left, on bright pictures."""
    pic = scene(200 + i, (150, 205, 170), (190, 225, 215))
    words = [w.capitalize() for w in LINES[i % 6].split()]
    return write(pic, words, "inter", 110, (70, 70), (10, 10, 10), box=(255, 255, 255))


SETS = {"loud": loud, "quiet": quiet, "boxed": boxed}


def of(name: str, n: int = 4) -> list[np.ndarray]:
    return [SETS[name](i) for i in range(n)]
