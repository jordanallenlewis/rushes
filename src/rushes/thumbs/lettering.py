"""The type of a designed thumbnail: few words, large, set by hand rules (`rushes.thumbs.draw` places them).

- **Breaks by sense.** A line never ends on a small word that waits for the next one ("a", "of", "the"), a number stays
  with what it counts, and among the breaks that are left the largest and most even one wins.
- **Spacing.** Large type is set tight (`TRACKING`), and lines stand as close as their letters allow: capitals by their
  own height, a sentence by its ascenders.
- **Even margins.** Lines align by their ink, not by the empty space a letter carries on its side.
- **Colour from the picture.** `inks` gives white or a near-black in the picture's own hue, whichever needs less change
  to what lies behind, and one accent that is in the picture. No glow, outline or box.

Invariants:
- A line never ends on a word that waits for the next, and a number keeps its unit. Test: tests/test_thumbs_type.py::test_lines_break_by_sense
- The ink of every line starts on the same edge. Test: tests/test_thumbs_type.py::test_lines_align_by_their_ink
- Every word is drawn, also one too long for the space. Test: tests/test_thumbs_type.py::test_every_word_is_drawn_inside_the_space
"""

from __future__ import annotations

import colorsys
import itertools
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .band import contrast_ratio, dominant_accent, lift_for_contrast
from .own import ANTON, font_for, whole
from .promise import _VERBS

SANS = ANTON.parent / "inter" / "Inter-700.ttf"
TRACKING = {"heavy": 0.004, "sans": -0.038}  # of the font size
CAP_GAP = 0.2  # between lines of capitals, of their height
SENTENCE_STEP = 1.05  # between the baselines of a sentence, of the font size
MOST_TRIED = 7  # words whose every break is tried
WAITS = frozenset(
    "a an the of to in on at by for with from into my your his her its our their this that these those and or but nor "
    "is are was were be been am has have had will would can could may might must do does did not no only over under "
    "per than as if i we you they he she it every each".split()
)
PARTICLES = frozenset("on off up down out in away back over".split())
READS = 4.5  # contrast of words against what lies behind them


@dataclass(frozen=True)
class Face:
    """A type face and how it is set."""

    path: Path
    kind: str  # heavy or sans

    def of(self, text: str) -> Path:
        return font_for(text, self.path)


HEAVY = Face(ANTON, "heavy")
TEXT = Face(SANS, "sans")


@lru_cache(maxsize=512)
def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


@dataclass
class Block:
    """Words set in lines: where each line's ink goes inside the block, whose corner is (0, 0)."""

    lines: list[str]
    size: int
    font: Path
    kind: str
    width: float
    height: float
    places: list[tuple[float, float]]  # where each line is drawn from
    boxes: list[tuple[float, float, float, float]]  # the ink of each line, x0 y0 x1 y1


def _advances(font: ImageFont.FreeTypeFont, text: str, track: float) -> list[float]:
    """Where each letter starts, kerning and tracking included."""
    return [font.getlength(text[: i + 1]) - font.getlength(char) + track * i for i, char in enumerate(text)]


def _sides(font: ImageFont.FreeTypeFont, char: str) -> tuple[float, float]:
    """The left and the right end of a letter's ink, from where it is drawn."""
    mask, (x, _y) = font.getmask2(char, "L")
    box = mask.getbbox()
    return (x, x + mask.size[0]) if box is None else (x + box[0], x + box[2])


def _ink(font: ImageFont.FreeTypeFont, text: str, track: float) -> tuple[float, float, float, float]:
    left, top, right, bottom = font.getbbox(text)
    if (
        not whole(text) and track and text.strip()
    ):  # where the first letter begins and the last one ends, without the room around them
        left = _sides(font, text[0])[0]
        right = _advances(font, text, track)[-1] + _sides(font, text[-1])[1]
    return left, top, right, bottom


def bad_break(line: str, then: str) -> bool:
    """Whether a line that ends like ``line`` leaves the reader waiting for ``then``."""
    words, first = [re.sub(r"[^\w'’]", "", word).lower() for word in line.split()], then.split()[0].lower()
    last = words[-1]
    if first in PARTICLES and last in _VERBS and (len(then.split()) == 1 or then.split()[1].lower() in WAITS):
        return True  # "turn | on the cache"
    if last in PARTICLES and len(words) > 1 and words[-2] in _VERBS:
        return False  # "turn on | the cache"
    return last in WAITS or bool(re.fullmatch(r"[-−+$€£]?\d[\d.,]*", line.split()[-1]))


def ways(words: list[str], most: int) -> list[list[str]]:
    """The line breaks worth trying, those by sense first and alone when there are any."""
    if len(words) > MOST_TRIED:
        found = []
        for rows in range(1, min(len(words), most) + 1):
            length, lines = len(" ".join(words)) / rows, [""]
            for word in words:
                if lines[-1] and len(lines) < rows and len(lines[-1]) + len(word) / 2 > length:
                    lines.append("")
                lines[-1] = f"{lines[-1]} {word}".strip()
            found.append(lines)
        return found
    found = []
    for cuts in itertools.chain.from_iterable(itertools.combinations(range(1, len(words)), n) for n in range(most)):
        found.append([" ".join(words[a:b]) for a, b in itertools.pairwise((0, *cuts, len(words)))])
    good = [lines for lines in found if not any(bad_break(a, b) for a, b in itertools.pairwise(lines))]
    return good or found


def _block(lines: list[str], face: Face, size: int, align: str) -> Block:
    text = " ".join(lines)
    path = face.of(text)
    font, track = _font(str(path), size), TRACKING[face.kind] * size
    inks = [_ink(font, line, track) for line in lines]
    capitals = text == text.upper() and not any(char in "ÇQJ,;" for char in text)
    _l, cap_top, _r, cap_low = font.getbbox("H")
    if capitals:
        step = (cap_low - cap_top) * (1 + CAP_GAP)
    else:
        step = SENTENCE_STEP * size * (1.08 if face.kind == "heavy" else 1.0)
    if text.upper() == text.lower():  # letters without capitals hang and rise in their own ways: by what is really drawn
        apart = max((above[3] - below[1] for above, below in itertools.pairwise(inks)), default=0.0)
        step = max(step, apart + 0.14 * size)
    first = min(inks[0][1], cap_top) if not capitals else inks[0][1]
    width = max(right - left for left, _t, right, _b in inks)
    places, boxes = [], []
    for row, (left, top, right, bottom) in enumerate(inks):
        shift = {"left": 0.0, "right": width - (right - left), "center": (width - (right - left)) / 2}[align]
        y = row * step - first
        places.append((shift - left, y))
        boxes.append((shift, y + top, shift + right - left, y + bottom))
    return Block(lines, size, path, face.kind, width, max(box[3] for box in boxes), places, boxes)


def set_words(
    words: list[str],
    face: Face,
    width: float,
    height: float,
    *,
    align: str = "left",
    most_lines: int = 3,
    line_height: float = 1e9,
) -> Block:
    """``words`` in the largest size that fits ``width`` x ``height``, broken by sense. ``line_height``: the tallest a line's
    capitals may be."""
    best: tuple[float, Block] | None = None
    for lines in ways(words, most_lines):
        low, high = 4, max(5, round(min(height * 1.6, line_height * 1.45) + 2))
        while low < high:
            size = (low + high + 1) // 2
            block = _block(lines, face, size, align)
            tall = _font(str(block.font), size).getbbox("H")
            fits = block.width <= width and block.height <= height and tall[3] - tall[1] <= line_height
            low, high = (size, high) if fits else (low, size - 1)
        block = _block(lines, face, low, align)
        widths = [box[2] - box[0] for box in block.boxes]
        even = min(widths) / max(widths)  # one short word alone on a line is fine, three uneven lines are not
        value = block.size * (0.86 + 0.14 * even) * (1 - 0.03 * (len(lines) - 1))
        if best is None or value > best[0]:
            best = value, block
    assert best is not None
    return best[1]


def paint(block: Block, at: tuple[float, float], shape: tuple[int, int]) -> list[np.ndarray]:
    """The cover (0 to 1) of each line on a picture of ``shape`` (height, width), with the block's corner ``at``."""
    masks = []
    font, track = _font(str(block.font), block.size), TRACKING[block.kind] * block.size
    for line, (x, y) in zip(block.lines, block.places, strict=True):
        image = Image.new("L", (shape[1], shape[0]), 0)
        draw = ImageDraw.Draw(image)
        if whole(line) or not track:  # letters that join or carry marks: in one go
            draw.text((at[0] + x, at[1] + y), line, font=font, fill=255)
        else:
            for char, along in zip(line, _advances(font, line, track), strict=True):
                draw.text((at[0] + x + along, at[1] + y), char, font=font, fill=255)
        masks.append(np.asarray(image, np.float32) / 255)
    return masks


def word_box(block: Block, word: int) -> tuple[float, float, float, float] | None:
    """The ink of the ``word``-th word of the block, in the block."""
    font, track = _font(str(block.font), block.size), TRACKING[block.kind] * block.size
    for line, (x, _y), box in zip(block.lines, block.places, block.boxes, strict=True):
        parts = line.split()
        if word < len(parts):
            before = " ".join(parts[:word]) + (" " if word else "")
            start = font.getlength(before) + track * len(before)
            end = start + font.getlength(parts[word]) + track * (len(parts[word]) - 1)
            return x + start + font.getbbox(parts[word])[0], box[1], x + end, box[3]
        word -= len(parts)
    return None


def dark_of(picture: np.ndarray) -> tuple[int, int, int]:
    """A near-black in the picture's own hue: what words stand on, and the ink on a light picture."""
    small = cv2.resize(np.asarray(picture, np.uint8), (64, 36), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(small, cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)
    low = lab[lab[:, 0] <= np.quantile(lab[:, 0], 0.4)]
    a, b = np.clip((low[:, 1:].mean(axis=0) - 128) * 0.8, -14, 14) + 128
    rgb = cv2.cvtColor(np.uint8([[[26, a, b]]]), cv2.COLOR_LAB2RGB)[0, 0]
    return int(rgb[0]), int(rgb[1]), int(rgb[2])


ON_LIGHT = (208, 38, 32)  # yellow and green turn to mud when they are darkened for a light ground: a red stays a colour


def accent_of(
    picture: np.ndarray, behind: tuple[int, int, int], wanted: str | None = None, *, on_light: bool = False, least: float = READS
) -> tuple[int, int, int]:
    """One strong colour that belongs to the picture and reads on ``behind``. ``wanted``: a colour the person fixed."""
    from .band import parse_hex  # noqa: PLC0415

    fixed = parse_hex(wanted) if wanted and wanted != "auto" else None
    found = fixed or dominant_accent(picture) or (255, 204, 0)
    if not on_light:
        return lift_for_contrast(found, behind, least)
    hue = colorsys.rgb_to_hsv(*(v / 255 for v in found))[0] * 360
    base = np.asarray(ON_LIGHT if fixed is None and 20 < hue < 175 else found, np.float64)
    for step in range(101):  # on a light ground: darker until it reads
        mixed = tuple(int(v) for v in np.round(base * (1 - step / 100)))
        if contrast_ratio(mixed, behind) >= least:
            return mixed  # type: ignore[return-value]
    return dark_of(picture)
