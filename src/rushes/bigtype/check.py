"""The large words measured on the finished picture (#1047): contrast behind every word on every frame, faces
and hands.

`contrast_of` compares a word's own ink with what lies round its letters, on the delivered frame: the letters' place is
known from ``work/type.json``, so the background is read between and around them. A word is judged from the frame it is
settled (`settled`) to the frame before it leaves; coming in and going out it is faint on purpose.

Invariants:
- A word on a bright patch fails and names its frame. Test: tests/test_bigtype_check.py::test_a_bright_patch_behind_a_word_is_found
- The letters of the next line are not the ground of a word. Test: tests/test_bigtype_check.py::test_the_next_line_is_not_the_ground_of_a_word
- A face under a word fails. Test: tests/test_bigtype_check.py::test_a_face_under_a_word_is_found
- A hand under a word fails, one beside it does not. Test: tests/test_bigtype_check.py::test_a_hand_under_a_word_is_found
- What the letters hide is looked for without them. Test: tests/test_bigtype_check.py::test_the_words_are_taken_out_of_the_picture
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from ..caption_scrim import contrast
from . import draw as D

MIN_CONTRAST = 4.5
WIDTH = 960  # the finished picture is measured at this width
TOUCHED = 0.02  # a hand is under a word from this share of the word's box: a fingertip, not a stray speck
PHONE_W = 360
PHONE_PX = 7.0  # the smallest word's size on a phone-wide picture


@dataclass
class Glyphs:
    """One word's place on the measured frame: its letters and the ground round them."""

    text: str
    f0: int
    f1: int
    y: slice
    x: slice
    ink: np.ndarray
    ground: np.ndarray
    near: np.ndarray


def settled(doc: dict, fps: float) -> tuple[int, int]:
    """Frames after a word's first and before its last on which it is fully there."""
    return math.ceil(0.8 * float(doc["appear_s"]) * fps), math.ceil(float(doc["leave_s"]) * fps)


def glyphs(doc: dict, size: tuple[int, int]) -> list[Glyphs]:
    """Every word's letters on a frame of ``size``."""
    fps, (w, h) = float(doc["fps"]), size
    into, out = settled(doc, fps)
    rows = []
    for g in doc["groups"]:
        block, letters = len(rows), np.zeros((h, w), bool)
        for word in g["words"]:
            px = word["size"] * h
            sp = D.sprite(
                D.face(doc["fonts"]["pair"], word["level"], word["text"]), word["text"], word["x"] * w, word["y"] * h, px
            )
            x0, y0 = max(0, sp.x), max(0, sp.y)
            x1, y1 = min(w, sp.x + sp.mask.shape[1]), min(h, sp.y + sp.mask.shape[0])
            m = sp.mask[y0 - sp.y : y1 - sp.y, x0 - sp.x : x1 - sp.x]
            near = cv2.dilate(m, np.ones((3, 3), np.uint8)) > 0  # the letters and their soft rim
            around = cv2.dilate(m, np.ones((2 * max(3, round(0.16 * px)) + 1,) * 2, np.uint8)) > 0
            ink = m >= 250 if (m >= 250).sum() >= 6 else m >= max(1, int(m.max()) - 30)
            letters[y0:y1, x0:x1] |= near
            f0, f1 = word["f"] + into, g["f1"] - out
            if f1 > f0 and ink.any():
                rows.append(Glyphs(word["text"], f0, f1, slice(y0, y1), slice(x0, x1), ink, around & ~near, near))
        for r in rows[block:]:  # lines stand close: a tall letter of the next one is not the ground of this word
            r.ground = r.ground & ~letters[r.y, r.x]
    return rows


def contrast_of(grey: np.ndarray, g: Glyphs) -> float:
    """The word's ink against the brightest ground round it (the 98th percentile)."""
    part = grey[g.y, g.x]
    return contrast(float(np.median(part[g.ink])), float(np.percentile(part[g.ground], 98)))


def lowest(frames: Iterable[tuple[int, np.ndarray]], words: Sequence[Glyphs]) -> tuple[dict | None, int]:
    """The word and frame with the least contrast over ``frames`` (output frame, grey picture), and how many were read."""
    worst, n = None, 0
    for f, grey in frames:
        n += 1
        for g in words:
            if g.f0 <= f < g.f1:
                c = contrast_of(grey, g)
                if worst is None or c < worst["contrast"]:
                    worst = {"contrast": round(c, 2), "frame": f, "word": g.text}
    return worst, n


def _box(w: dict) -> tuple[float, float, float, float]:
    """The ink of a word's line on the frame: left, top, right, bottom."""
    return w["x"], w["y"] - 0.74 * w["size"], w["x"] + w["width"], w["y"] + 0.05 * w["size"]


def without_words(rgb: np.ndarray, f: int, doc: dict, words: Sequence[Glyphs]) -> np.ndarray:
    """The picture with its large words painted over from round their letters: a hand or a face under them is found as
    if they were not there."""
    into, out = settled(doc, float(doc["fps"]))
    mask = np.zeros(rgb.shape[:2], np.uint8)
    for g in words:
        if g.f0 - into <= f < g.f1 + out:
            mask[g.y, g.x] |= g.near.astype(np.uint8)
    if not mask.any():
        return rgb
    y, x = np.nonzero(mask)
    part = slice(max(0, y.min() - 8), y.max() + 9), slice(max(0, x.min() - 8), x.max() + 9)
    clean = rgb.copy()
    clean[part] = cv2.inpaint(rgb[part], cv2.dilate(mask[part], np.ones((3, 3), np.uint8)), 3, cv2.INPAINT_TELEA)
    return clean


def on_hands(skin: Iterable[tuple[int, np.ndarray]], groups: Sequence[dict]) -> list[dict]:
    """The words that lie on a hand, an arm or a neck: ``skin`` holds an output frame and its mask each."""
    out = []
    for f, mask in skin:
        h, w = mask.shape
        for g in groups:
            for word in (x for x in g["words"] if x["f"] <= f < g["f1"]):
                x0, y0, x1, y1 = _box(word)
                part = mask[max(0, round(y0 * h)) : max(0, round(y1 * h)), max(0, round(x0 * w)) : max(0, round(x1 * w))]
                if part.size and (share := float(part.mean())) >= TOUCHED:
                    out.append({"frame": f, "word": word["text"], "share": round(share, 3)})
    return out


def covered(faces: Iterable[tuple[int, Sequence[float]]], groups: Sequence[dict]) -> list[dict]:
    """The faces (output frame, box) that a word's own box touches."""
    out = []
    for f, b in faces:
        for g in groups:
            for w in g["words"]:
                if not (w["f"] <= f < g["f1"]):
                    continue
                x0, y0, x1, y1 = _box(w)
                if min(x1, b[0] + b[2]) > max(x0, b[0]) and min(y1, b[1] + b[3]) > max(y0, b[1]):
                    out.append({"frame": f, "word": w["text"], "face": [round(float(v), 3) for v in b[:4]]})
    return out


def smallest_on_a_phone(doc: dict) -> float:
    """The smallest word's font size in pixels when the video is ``PHONE_W`` wide."""
    return min(w["size"] for g in doc["groups"] for w in g["words"]) * PHONE_W * doc["height"] / doc["width"]
