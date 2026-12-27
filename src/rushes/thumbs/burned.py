"""Text burned into footage (a camera's counter, a clock, coordinates, a caption), found by its shape alone.

A character is a small even patch, clearly lighter or darker than what is around it. Text is a row of at least
``LEAST`` of them: about equally tall, on one line, evenly close. No text reader is needed, so what it says stays unknown;
the thumbnails only need to know where it is, to keep their own words and, where they can, the picture clear of it.

Invariants:
- A row of numbers is found on a plain and on a busy background; lattices, sparks and blocks are not text. Test:
  tests/test_thumbs_burned.py::test_a_row_of_characters_is_text_and_a_pattern_is_not
"""

from __future__ import annotations

import cv2
import numpy as np

WIDTH = 1280  # a frame is searched at this width
SHORT, TALL = 0.014, 0.13  # height of a character, of the picture's
LEAST = 3
LOOKS = 3  # frames of a camera shot that are compared
STROKES = (0.012, 0.025, 0.05)  # the widest stroke looked for, of the picture's height
APART = 45  # grey levels between a character and its surroundings

CLOSEST = 0.6  # of the view's height
KEEPS = 0.6  # of the subject that a part without text must still show
SAME_INK = 40  # grey levels between two characters of one row

Box = tuple[float, float, float, float]
Character = tuple[int, int, int, int, float]


def _characters(gray: np.ndarray, light: bool) -> list[Character]:
    """Small patches drawn in strokes lighter (or darker) than what is right beside them, with their grey level."""
    height, width = gray.shape
    found = {}
    for stroke in STROKES:
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2 * int(height * stroke / 2) + 1,) * 2)
        hat = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT if light else cv2.MORPH_BLACKHAT, kernel)
        count, labels, stats, _middles = cv2.connectedComponentsWithStats((hat > APART).astype(np.uint8), connectivity=8)
        for index, (x, y, w, h, area) in enumerate(stats.tolist()):
            if not index or x == 0 or y == 0 or x + w == width or y + h == height:
                continue  # the background, or a thing that goes on outside the picture
            if SHORT * height <= h <= TALL * height and 0.12 * h <= w <= 1.2 * h and 0.22 * w * h <= area:
                there = labels[y : y + h, x : x + w] == index
                found.setdefault((x, y, w, h), float(np.median(gray[y : y + h, x : x + w][there])))
    return [(*box, level) for box, level in found.items()]


def _rows(chars: list[Character]) -> list[list[Character]]:
    """Characters of one height and one grey that follow each other on one line."""
    rows: list[list[Character]] = []
    for box in sorted(chars):
        x, y, _w, h, level = box
        for row in rows:
            px, py, pw, ph, before = row[-1]
            tall = max(h, ph)
            if (
                min(h, ph) >= 0.75 * tall
                and abs(y + h - py - ph) <= 0.15 * tall
                and -0.1 * tall <= x - px - pw <= 1.1 * tall
                and abs(level - before) <= SAME_INK
            ):
                row.append(box)
                break
        else:
            rows.append([box])
    return [row for row in rows if len(row) >= LEAST]


def text_boxes(rgb: np.ndarray) -> list[Box]:
    """``(x, y, w, h)`` in pixels of every row of characters in a picture, with a little room around it."""
    scale = WIDTH / rgb.shape[1]
    how = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
    gray = cv2.resize(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), None, fx=scale, fy=scale, interpolation=how)
    out = []
    for light in (True, False):
        for row in _rows(_characters(gray, light)):
            tall = max(h for _x, _y, _w, h, _ink in row)
            x0, y0 = min(b[0] for b in row) - 0.3 * tall, min(b[1] for b in row) - 0.3 * tall
            x1, y1 = max(b[0] + b[2] for b in row) + 0.3 * tall, max(b[1] + b[3] for b in row) + 0.3 * tall
            out.append((x0 / scale, y0 / scale, (x1 - x0) / scale, (y1 - y0) / scale))
    return out


def steady(looks: list[list[Box]]) -> list[Box]:
    """What is text in several frames of one camera shot: it stays in its place, and what only looks like text does not. A
    flash can hide it in one frame."""
    if len(looks) < 2:
        return [box for look in looks for box in look]
    return [
        box
        for k, look in enumerate(looks)
        for box in look
        if any(inside([box], other) for j, more in enumerate(looks) if j != k for other in more)
    ]


def inside(boxes: list[Box], view: tuple[float, float, float, float]) -> list[Box]:
    """The boxes that show in ``view`` (x, y, w, h), measured from its corner."""
    x, y, w, h = view
    return [
        (b[0] - x, b[1] - y, b[2], b[3]) for b in boxes if b[0] < x + w and b[0] + b[2] > x and b[1] < y + h and b[1] + b[3] > y
    ]


def within(box: list[float], view: tuple[int, int, int, int]) -> bool:
    """Whether all of ``box`` shows in ``view``."""
    return (
        view[0] <= box[0] and view[1] <= box[1] and box[0] + box[2] <= view[0] + view[2] and box[1] + box[3] <= view[1] + view[3]
    )


def clear_view(
    view: tuple[int, int, int, int], text: list[Box], where: np.ndarray, closest: float = CLOSEST
) -> tuple[int, int, int, int] | None:
    """The part of ``view`` of the same shape without the ``text`` in it that keeps most of the subject (``where``: how much
    of it lies where in the view, summing to 1). None when text is everywhere or too much of the subject would go. ``closest``: the least height, of the view's."""
    x0, y0, width, height = view
    rows, cols = where.shape
    total = np.zeros((rows + 1, cols + 1))
    total[1:, 1:] = where.cumsum(0).cumsum(1)
    best: tuple[float, tuple[int, int, int, int]] | None = None
    for size in np.arange(1.0, closest - 0.01, -0.05):
        w, h = round(width * size), round(height * size)
        for y in np.unique(np.linspace(y0, y0 + height - h, 13).round().astype(int)):
            for x in np.unique(np.linspace(x0, x0 + width - w, 13).round().astype(int)):
                part = (int(x), int(y), w, h)
                if inside(text, part):
                    continue
                top, low = round((y - y0) / height * rows), round((y - y0 + h) / height * rows)
                left, right = round((x - x0) / width * cols), round((x - x0 + w) / width * cols)
                kept = float(total[low, right] - total[top, right] - total[low, left] + total[top, left])
                if kept >= KEEPS and (best is None or kept * size > best[0]):
                    best = kept * size, part
    return best[1] if best else None
