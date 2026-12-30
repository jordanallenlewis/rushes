"""One large, readable part of a recorded screen for a thumbnail, instead of the whole desktop.

A desktop shrunk to a feed tile is grey mush: a line of normal text is one or two pixels tall there. `screen_part` tries
parts of the screen in the thumbnail's shape, from the whole height down to ``MAX_ZOOM`` closer, and takes the one that
shows most at that size: something that stands out (`rushes.thumbs.pictures`), its largest words readable beside the
headline, few lines too small to read, and none that matters cut off at the edge. Nothing in it knows a program or a page.

Invariants:
- A closer part never shows a line that looks private, and without a text reader the screen stays whole. Test: tests/test_thumbs_screen_part.py::test_private_text_is_never_enlarged
- A private line that cannot be located rules out every crop. Test: tests/test_thumbs_screen_part.py::test_a_screen_full_of_private_text_has_no_part
- A face on the screen (a camera picture in a corner) is shown whole and clear of the headline, or not at all. Test: tests/test_thumbs_screen_part.py::test_a_face_on_the_screen_is_not_cut_off
- Larger words win over more words. Test: tests/test_thumbs_screen_part.py::test_the_part_shows_the_largest_words_whole
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence

import cv2
import numpy as np

from .offer import FEED_WIDTH, measure
from .score import LIMITS as SCORE_LIMITS

MAX_ZOOM = 2.5  # as `screen.max_zoom`: closer than this, recorded text looks soft
ZOOMS = (1.0, 1.25, 1.6, 2.0, MAX_ZOOM)
READABLE_PX = float(SCORE_LIMITS["min_text_px_168"])  # the height of letters that a viewer reads on a feed tile
LETTER = 0.7  # of a text line's box: the height of its capitals
SURE, UNSURE, UNSURE_AREA = 0.6, 0.55, 0.01  # reading confidence: a word; doubt about large words is treated as private
KEEP = 24  # about how many parts are judged as pictures, after the quick look at their text
OTHERS = 2
CUT = 0.4  # what is left of a part's value when its edge cuts large words or a face
SAME_PART = 0.5  # two parts that share more than half of the smaller one are one part
Line = tuple[str, float, tuple[float, float, float, float] | None]


def _free(box: tuple[int, int, int, int], place: str, reach: float) -> tuple[float, float, float, float]:
    """What the headline at ``place`` leaves of ``box``, as left, top, right, bottom."""
    x, y, w, h = box
    return {
        "bottom": (x, y, x + w, y + h * (1 - reach)),
        "top": (x, y + h * reach, x + w, y + h),
        "left": (x + w / 2, y, x + w, y + h),
        "right": (x, y, x + w / 2, y + h),
    }[place]


def _text_value(boxes: np.ndarray, part: tuple[int, int, int, int], place: str, reach: float) -> float:
    """0 to 1: how well the text of a part works at feed size, whatever it says."""
    if not len(boxes):
        return 0.5
    x, y, w, h = part
    letters = np.clip((boxes[:, 3] - boxes[:, 1]) * LETTER * FEED_WIDTH / w / READABLE_PX, 0, 1)
    wide = np.clip(np.minimum(boxes[:, 2], x + w) - np.maximum(boxes[:, 0], x), 0, None)
    tall = np.clip(np.minimum(boxes[:, 3], y + h) - np.maximum(boxes[:, 1], y), 0, None)
    area = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    seen = wide * tall
    whole = seen > 0.97 * area
    a, b, c, d = _free(part, place, reach)
    free = whole & (boxes[:, 0] >= a) & (boxes[:, 1] >= b) & (boxes[:, 2] <= c) & (boxes[:, 3] <= d)
    largest = float((letters[free]).max(initial=0.0))
    cut = float((letters[~whole & (seen > 0)] ** 2).max(initial=0.0))
    small = float((seen * (1 - letters)).sum()) / (w * h)
    return (0.3 + 0.7 * largest) * (1 - (1 - CUT) * cut) * (1 - min(0.3, small))


def _cuts(faces: Sequence[Sequence[float]], part: tuple[int, int, int, int], place: str, reach: float) -> bool:
    """Whether the edge or the headline takes a piece of a face (left, top, width, height) that the part shows."""
    x, y, w, h = part
    a, b, c, d = _free(part, place, reach)
    return any(
        fx < x + w and fx + fw > x and fy < y + h and fy + fh > y and not (fx >= a and fy >= b and fx + fw <= c and fy + fh <= d)
        for fx, fy, fw, fh in (face[:4] for face in faces)
    )


def screen_part(
    rgb: np.ndarray,
    lines: list[Line] | None,
    canvas: tuple[int, int],
    places: tuple[str, ...],
    quality: Callable[[np.ndarray], dict],
    *,
    height_share: float = 0.47,
    private: Callable[[str], bool],
    faces: Sequence[Sequence[float]] = (),
) -> list[dict]:
    """The picture records (``view``, ``headline_position``) of the best part, which can be the whole height, and of up to
    ``OTHERS`` more that hardly overlap it, best first. Empty without a text reader (``lines`` is None) or when private
    text is everywhere. ``faces``: boxes in the picture's pixels."""
    height, width = rgb.shape[:2]
    if lines is None:
        return []
    aspect = canvas[0] / canvas[1]
    full_w, full_h = (width, width / aspect) if width / height <= aspect else (height * aspect, height)
    hidden, words = [], []
    for text, confidence, box in lines:
        if box is None:
            if private(text):
                return []
            continue
        doubtful = confidence < UNSURE and (box[2] - box[0]) * (box[3] - box[1]) >= UNSURE_AREA * width * height
        if private(text) or doubtful:
            hidden.append(box)
        elif confidence >= SURE and len(re.sub(r"\W", "", text)) >= 2:
            words.append(box)
    boxes = np.array(words, np.float32).reshape(-1, 4)
    tried = []
    for zoom in ZOOMS:
        w, h = round(full_w / zoom), round(full_h / zoom)
        columns, rows = (
            1 if room < 1 else min(9, int(np.ceil(room / (size / 5))) + 1) for room, size in ((width - w, w), (height - h, h))
        )
        for x in {round(v) for v in np.linspace(0, width - w, columns)}:
            for y in {round(v) for v in np.linspace(0, height - h, rows)}:
                if any(b[0] < x + w and b[2] > x and b[1] < y + h and b[3] > y for b in hidden):
                    continue
                part = (x, y, w, h)
                for place in places:
                    value = _text_value(boxes, part, place, height_share)
                    if _cuts(faces, part, place, height_share):
                        value *= CUT
                    tried.append((value, zoom, part, place))
    small = cv2.resize(rgb, (640, max(16, round(640 * height / width))), interpolation=cv2.INTER_AREA)
    scale = small.shape[1] / width
    found: list[tuple[float, dict]] = []
    for zoom in ZOOMS:  # each on its own, so that a page full of large words does not hide the parts without any
        ranked = sorted((t for t in tried if t[1] == zoom), key=lambda t: (-t[0], t[2], t[3]))
        near = ranked[: KEEP // 6]
        elsewhere = [t for t in ranked if _overlap(t[2], ranked[0][2]) < SAME_PART][: KEEP // 6]
        for value, _zoom, part, place in dict.fromkeys([*near, *elsewhere]):
            box = tuple(round(v * scale) for v in part)
            record = measure(small, box, place, [], quality, height_share=height_share, screen=True)
            view = [part[0] / width, part[1] / height, part[2] / width, part[3] / height]
            strength = record["total"] * value  # a part nobody can read is a weak picture
            found.append((strength, {**record, "strength": strength, "scene": strength, "view": view, "screen": True}))
    best: list[dict] = []
    for _value, record in sorted(found, key=lambda row: -row[0]):
        if all(_overlap(record["view"], old["view"]) < SAME_PART for old in best):
            best.append(record)
        if len(best) > OTHERS:
            break
    return best


def _overlap(one: Sequence[float], other: Sequence[float]) -> float:
    """The shared area of two views over the smaller one's."""
    wide = min(one[0] + one[2], other[0] + other[2]) - max(one[0], other[0])
    tall = min(one[1] + one[3], other[1] + other[3]) - max(one[1], other[1])
    return max(0.0, wide) * max(0.0, tall) / min(one[2] * one[3], other[2] * other[3])
