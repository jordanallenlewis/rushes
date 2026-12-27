"""How the ``poster`` thumbnails carry their words and their light: the settings a set of example thumbnails can teach
(`rushes.look.thumbnails`), and what each one does to a picture.

The reader and the painter share the limits here, so "dark" means the same number when it is read and when it is made.

Invariants:
- With nothing set, a thumbnail is the one Rushes made before. Test: tests/test_thumbs_manner.py::test_nothing_set_changes_no_pixel
- Every setting shows in the picture. Test: tests/test_thumbs_manner.py::test_every_setting_shows
- A colour that cannot be read where it stands is moved until it can. Test: tests/test_thumbs_manner.py::test_words_can_be_read_in_any_colour
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from typing import Any

import cv2
import numpy as np

from .band import contrast_ratio, parse_hex

Rgb = tuple[int, int, int]
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
WHITE, BLACK = (255, 255, 255), (0, 0, 0)
# what the levels mean, in CIELAB over the whole picture: from where one is read, and where a picture is taken to
LIGHT = {"dark": (38.0, 30.0), "bright": (60.0, 66.0)}
COLOURS = {"muted": (11.0, 7.0), "vivid": (26.0, 34.0)}
WARMTH = {"cool": (-5.0, -12.0), "warm": (9.0, 16.0)}
FACE = 0.42  # crop = "face": height of the face, share of the picture's
CLOSEST = 0.4  # and the closest view, share of the frame's height: closer, the pixels show
EDGE = 0.075  # behind = "stroke": width of the edge, share of the font size
PAD = 0.2  # behind = "box": room round the words, share of the font size


@dataclass(frozen=True)
class Manner:
    text_color: str = "#ffffff"
    case: str = "upper"
    behind: str = "shade"
    letters: float = 0.0
    light: str = "as_shot"
    colours: str = "as_shot"
    warmth: str = "as_shot"

    @classmethod
    def of(cls, poster: Mapping[str, Any]) -> Manner:
        """From the ``[thumbnails.poster]`` table."""
        return cls(**{f.name: type(f.default)(poster[f.name]) for f in fields(cls) if poster.get(f.name) not in (None, "")})  # type: ignore[call-arg]

    @property
    def ink(self) -> Rgb:
        return parse_hex(self.text_color) or WHITE

    @property
    def dark_words(self) -> bool:
        return contrast_ratio(self.ink, WHITE) > contrast_ratio(self.ink, BLACK)

    @property
    def edge(self) -> Rgb:
        """The colour of the edge that ``behind = "stroke"`` draws."""
        return WHITE if self.dark_words else (12, 12, 12)


def across(position: str) -> str:
    """The same place on the other side: top-right for top-left. '' for a place that has no other side."""
    level, _, side = position.rpartition("-")
    other = {"left": "right", "right": "left"}.get(side, "")
    return f"{level}-{other}" if level and other else other


def side_of(position: str) -> str:
    """The half a corner lies in, for what only knows left and right; any other place as it is."""
    return position.split("-")[1] if position in CORNERS else position


def ground_for(colour: Rgb) -> Rgb:
    """White or black, whichever ``colour`` stands out from most."""
    return WHITE if contrast_ratio(WHITE, colour) >= contrast_ratio(BLACK, colour) else BLACK


def readable(colour: Rgb, ground: Rgb, least: float) -> Rgb:
    """``colour`` mixed towards white or black, whichever stands out from ``ground``, just enough to be read on it."""
    end = np.asarray(ground_for(ground), np.float64)
    base = np.asarray(colour, np.float64)
    for step in range(101):
        r, g, b = (round(v) for v in (base + (end - base) * step / 100).tolist())
        if contrast_ratio((r, g, b), ground) >= least:
            break
    return r, g, b


def measured(rgb: np.ndarray, keep: np.ndarray | None = None) -> tuple[float, float, float]:
    """(light, strength of the colours, warmth) of a picture: the means of L, of the chroma and of b in CIELAB. ``keep``: the
    pixels that count."""
    small = cv2.resize(
        np.asarray(rgb, np.uint8), (320, max(1, round(320 * rgb.shape[0] / rgb.shape[1]))), interpolation=cv2.INTER_AREA
    )
    lab = cv2.cvtColor(small.astype(np.float32) / 255, cv2.COLOR_RGB2LAB).reshape(-1, 3)
    if keep is not None:
        on = cv2.resize(keep.astype(np.uint8), small.shape[1::-1], interpolation=cv2.INTER_NEAREST).ravel() > 0
        lab = lab[on] if on.sum() > 200 else lab
    return float(lab[:, 0].mean()), float(np.hypot(lab[:, 1], lab[:, 2]).mean()), float(lab[:, 2].mean())


def level(value: float, levels: Mapping[str, tuple[float, float]]) -> str:
    """The level a measured value is on, or ``as_shot`` between the two."""
    (low, (low_from, _)), (high, (high_from, _)) = levels.items()
    return low if value <= low_from else high if value >= high_from else "as_shot"


def toned(rgb: np.ndarray, manner: Manner) -> np.ndarray:
    """The picture taken to the light, colours and warmth asked for, only as far as it is not there yet and never so far
    that it breaks."""
    if (manner.light, manner.colours, manner.warmth) == ("as_shot",) * 3:
        return rgb
    light, full, warm = measured(rgb)
    lab = cv2.cvtColor(np.asarray(rgb, np.float32) / 255, cv2.COLOR_RGB2LAB)
    if manner.light in LIGHT:
        goal = LIGHT[manner.light][1]
        goal = min(goal, light) if manner.light == "dark" else max(goal, light)
        bend = float(np.clip(np.log(goal / 100) / np.log(np.clip(light, 2, 98) / 100), 0.5, 2.2))
        lab[..., 0] = 100 * np.power(np.clip(lab[..., 0] / 100, 0, 1), bend)
    if manner.colours in COLOURS:
        goal = COLOURS[manner.colours][1]
        goal = min(goal, full) if manner.colours == "muted" else max(goal, full)
        lab[..., 1:] *= float(np.clip(goal / max(full, 1.0), 0.25, 1.9))
        warm *= float(np.clip(goal / max(full, 1.0), 0.25, 1.9))
    if manner.warmth in WARMTH:
        goal = WARMTH[manner.warmth][1]
        shift = float(np.clip((min if manner.warmth == "cool" else max)(goal, warm) - warm, -16, 16))
        # black stays black and white stays white
        lab[..., 2] += shift * np.clip(np.minimum(lab[..., 0], 100 - lab[..., 0]) / 25, 0, 1)
    return np.rint(np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0, 1) * 255).astype(np.uint8)


def face_crop(size: tuple[int, int], canvas: tuple[int, int], face: list[float], position: str) -> tuple[int, int, int, int]:
    """A close view of a person in a frame of ``size``: the face large, and away from where the words go."""
    width, height = size
    aspect = canvas[0] / canvas[1]
    full = min(height, width / aspect)
    h = min(full, max(full * CLOSEST, face[3] / FACE))
    w = h * aspect
    side = side_of(position)
    x_at = {"left": 0.7, "right": 0.3}.get(side, 0.5)
    y_at = {"top": 0.58, "bottom": 0.4}.get(side, 0.46)
    x = float(np.clip(face[0] + face[2] / 2 - x_at * w, 0, width - w))
    # hair and all: the top of the head stays in the picture
    y = float(np.clip(min(face[1] + face[3] / 2 - y_at * h, face[1] - 0.35 * face[3]), 0, height - h))
    return int(x), int(y), min(round(w), width - int(x)), min(round(h), height - int(y))


def as_written(words: list[str], sources: Iterable[str]) -> list[str]:
    """``words``, which come in capitals, as the title or the talk writes them; small letters where nobody wrote them, and a
    capital to begin with."""

    def bare(w: str) -> str:
        """Without the signs round it. Those inside belong to the word, as in don't."""
        return re.sub(r"^[^\w%°+\-/&]+|[^\w%°+\-/&]+$", "", w)

    def key(w: str) -> str:
        return bare(w).replace("’", "'").upper()

    known: dict[str, str] = {}
    for source in sources:
        if source.upper() == source:
            continue  # all in capitals: it does not say how the words are written
        for raw in source.split():
            known.setdefault(key(raw), bare(raw))
    out = []
    for word in words:
        found = known.get(key(word))
        out.append(word.replace(bare(word), found) if found and bare(word) else word.lower())
    if out and out[0] == out[0].lower():
        out[0] = re.sub(r"^\W*\w", lambda m: m[0].upper(), out[0])
    return out
