"""Which thumbnails are worth offering: fewer rather than a weak one.

A thumbnail is left out only when it is not good in itself and also far behind the best one, so no number decides alone.
Each scale brings its own two marks, the end of "good" and the distance that counts as far:

- A real picture has a ``strength`` (`rushes.thumbs.pictures`). Good pictures start at ``GOOD_PICTURE``, and far behind is
  that much again: the best one is good by itself and better by a whole good picture.
- A composed design has a ``total`` (`rushes.thumbs.score`), a mean of marks. Good starts at the total of one that just
  meets every measured limit (``JUST_MEETS``), and far behind is that one's distance from full marks.

The limit moves smoothly with the best one. Strong pictures are never dropped for standing beside a stronger one. When even
the best is weak nothing is left out: the strengths of weak pictures change by half with a little grain or light, too much
to choose between them, while those of good ones change by about a tenth. A picture that close to the limit can fall on
either side, and one exactly on it stays.

Invariants:
- The best thumbnail and the person's own choice are never left out. Test: tests/test_thumbs_offer.py::test_the_best_and_the_persons_own_choice_are_never_weak
- A strong picture stays beside a stronger one, and equally weak ones all stay. Test: tests/test_thumbs_offer.py::test_all_strong_or_all_weak_pictures_all_stay
- Another view of the best picture must change more than half of what a viewer sees. Test: tests/test_thumbs_offer.py::test_another_view_must_look_really_different
"""

from __future__ import annotations

from collections.abc import Callable

import cv2
import numpy as np
from PIL import Image

from .pictures import PLACES, picture, subject_map
from .score import LIMITS as SCORE_LIMITS

GOOD_PICTURE = 0.2  # good shots score 0.2 to 0.7 (`pictures.MIN_TOTAL`)
JUST_MEETS = 1 / 1.5  # each part of a feed-size total is its measurement over 1.5 times its limit, at most 1
FEED_WIDTH = 168
SEEN = float(SCORE_LIMITS["min_subject_contrast"])  # delta E at which a subject clearly stands out from its background
MOSTLY = 0.5  # more than half of the tile
CLOSER = (0.75, 0.6)  # heights of a closer view, of the picture's: the second is the poster's own close-up (DETAIL_ZOOM)


def picture_limit(best: float) -> float:
    return min(GOOD_PICTURE, best - GOOD_PICTURE)


def design_limit(best: float) -> float:
    return min(JUST_MEETS, best - (1 - JUST_MEETS))


def weak(
    strengths: list[float | None],
    own: list[bool],
    bars: list[float | None] | None = None,
    limit: Callable[[float], float] = picture_limit,
) -> list[bool]:
    """For each thumbnail whether it is left out. ``own``: the person's own choice, which stays. ``bars``: what each one
    asks of the others, when that is less than its strength: a face makes a portrait stronger, not a landscape worse.
    An unmeasured one (None) stays."""
    known = [value for value in (strengths if bars is None else bars) if value is not None]
    least = limit(max(known, default=0.0))
    best = max((value for value in strengths if value is not None), default=0.0)
    return [value is not None and not mine and value < least and value < best for value, mine in zip(strengths, own, strict=True)]


def weak_rows(rows: list[dict], against: list[dict] | None = None) -> list[bool]:
    """`weak` for picture records (``strength``, ``scene`` and ``manual``), measured beside ``against`` too."""
    every = [*rows, *(against or [])]
    marks = weak(
        [row.get("strength") for row in every],
        [bool(row.get("manual")) for row in every],
        bars=[row.get("scene", row.get("strength")) for row in every],
    )
    return marks[: len(rows)]


def fault(row: dict) -> str:
    """What makes a picture weak, in plain words: the part of its score that lost most."""
    if row.get("screen"):
        return "no part of the screen is both easy to read and eye-catching"
    clear = min(row.get("motion_clarity", 1.0), row.get("crisp", 1.0), 0.4 + 0.6 * row.get("focus", 1.0))
    parts = {
        "blurred": clear,
        "badly lit": row.get("exposure", 1.0),
        "full of other words": row.get("words_factor", 1.0),
        "nothing in it stands out": 2 * (0.25 * row.get("colour", 1.0) + 0.55 * row.get("subject", 1.0) ** 1.5),
    }
    return min(parts, key=lambda name: parts[name])


def made(count: int, wanted: int, why: str) -> str:
    """The result in plain words: ``2 thumbnails: the other picture was too weak``. Empty when nothing is missing."""
    return "" if count >= wanted else f"{count} thumbnail{'' if count == 1 else 's'}: {why}"


def too_weak(missing: int) -> str:
    return "the other picture was too weak" if missing == 1 else "the other pictures were too weak"


def _seen(image: Image.Image) -> np.ndarray:
    height = max(1, round(FEED_WIDTH * image.height / image.width))
    tile = np.asarray(image.convert("RGB").resize((FEED_WIDTH, height), Image.Resampling.LANCZOS), np.float32) / 255
    return cv2.GaussianBlur(cv2.cvtColor(tile, cv2.COLOR_RGB2LAB), (0, 0), 1.5)


def difference(one: Image.Image, other: Image.Image) -> float:
    """0 to 1: the share of a thumbnail, at the size a feed shows it, whose colour or light clearly differs from the other's
    at the same place. New grain or compression gives 0, a slightly closer crop under 0.3, another scene 0.4 to 0.85."""
    return float((np.linalg.norm(_seen(one) - _seen(other), axis=2) > SEEN).mean())


def other_views(
    rgb: np.ndarray,
    shown: tuple[int, int, int, int],
    whole: tuple[int, int, int, int],
    faces: list[list[float]],
    places: tuple[str, ...] = PLACES,
    *,
    closer: bool = True,
) -> list[tuple[tuple[int, int, int, int], str]]:
    """The (part of the frame, place for the words) pairs worth trying on a picture that already has a thumbnail showing
    ``shown``: closer on its subject, the ``whole`` view when that was already a close-up, and the same part with the words
    elsewhere. A closer view keeps every face whole."""
    x0, y0, width, height = shown
    boxes = [shown]
    if whole[3] > height * 1.2:
        boxes.append(whole)
    if closer:
        where = subject_map(rgb[y0 : y0 + height, x0 : x0 + width])
        ys, xs = np.mgrid[0 : where.shape[0], 0 : where.shape[1]]
        cx, cy = x0 + float((where * xs).sum()) / where.shape[1] * width, y0 + float((where * ys).sum()) / where.shape[0] * height
        heads = [[b[0] - 0.1 * b[2], b[1] - 0.25 * b[3], b[0] + 1.1 * b[2], b[1] + 1.1 * b[3]] for b in faces]
        for scale in CLOSER:
            w, h = round(width * scale), round(height * scale)
            x, y = cx - w / 2, cy - h / 2
            if heads:  # moved so that every head is inside, or left out when they do not fit
                left, top = min(b[0] for b in heads), min(b[1] for b in heads)
                right, low = max(b[2] for b in heads), max(b[3] for b in heads)
                if right - left > w or low - top > h:
                    continue
                x, y = min(max(x, right - w), left), min(max(y, low - h), top)
            boxes.append((round(np.clip(x, x0, x0 + width - w)), round(np.clip(y, y0, y0 + height - h)), w, h))
    return [(box, place) for box in boxes for place in places]


def measure(
    rgb: np.ndarray,
    box: tuple[int, int, int, int],
    place: str,
    faces: list[list[float]],
    quality: Callable[[np.ndarray], dict],
    *,
    height_share: float = 0.47,
    screen: bool = False,
    width: int = 640,
) -> dict:
    """The record `pictures.picture` gives for the part ``box`` of a frame, at the size every picture is judged at."""
    x, y, w, h = box
    part = rgb[y : y + h, x : x + w]
    scale = min(1.0, width / max(rgb.shape[1], 1))  # the scale of the whole frame, so parts compare with the picker's records
    if scale < 1:
        part = cv2.resize(part, (max(16, round(w * scale)), max(16, round(h * scale))), interpolation=cv2.INTER_AREA)
    people = [{"box": [(b[0] - x) * scale, (b[1] - y) * scale, b[2] * scale, b[3] * scale], "yaw": 0.0} for b in faces]
    part = np.ascontiguousarray(part)
    record, _preview = picture(part, quality(part), place, people, None, height_share, screen=screen)
    return {
        **record,
        "strength": record["total"],
        "view": [x / rgb.shape[1], y / rgb.shape[0], w / rgb.shape[1], h / rgb.shape[0]],
    }
