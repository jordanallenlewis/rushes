"""The large words measured on the finished picture (#1047): contrast behind every word on every frame, and faces.

`contrast_of` compares a word's own ink with what lies round its letters, on the delivered frame: the letters' place is
known from ``work/type.json``, so the background is read between and around them. A word is judged from the frame it is
settled (`settled`) to the frame before it leaves; coming in and going out it is faint on purpose.

Invariants:
- A word on a bright patch fails and names its frame. Test: tests/test_bigtype_check.py::test_a_bright_patch_behind_a_word_is_found
- A face under a word fails. Test: tests/test_bigtype_check.py::test_a_face_under_a_word_is_found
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


def settled(doc: dict, fps: float) -> tuple[int, int]:
    """Frames after a word's first and before its last on which it is fully there."""
    return math.ceil(0.8 * float(doc["appear_s"]) * fps), math.ceil(float(doc["leave_s"]) * fps)


def glyphs(doc: dict, size: tuple[int, int]) -> list[Glyphs]:
    """Every word's letters on a frame of ``size``."""
    fps, (w, h) = float(doc["fps"]), size
    into, out = settled(doc, fps)
    rows = []
    for g in doc["groups"]:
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
            f0, f1 = word["f"] + into, g["f1"] - out
            if f1 > f0 and ink.any():
                rows.append(Glyphs(word["text"], f0, f1, slice(y0, y1), slice(x0, x1), ink, around & ~near))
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


def covered(faces: Iterable[tuple[int, Sequence[float]]], groups: Sequence[dict]) -> list[dict]:
    """The faces (output frame, box) that a word's own box touches."""
    out = []
    for f, b in faces:
        for g in groups:
            for w in g["words"]:
                if not (w["f"] <= f < g["f1"]):
                    continue
                x0, x1, y0, y1 = w["x"], w["x"] + w["width"], w["y"] - 0.74 * w["size"], w["y"] + 0.05 * w["size"]
                if min(x1, b[0] + b[2]) > max(x0, b[0]) and min(y1, b[1] + b[3]) > max(y0, b[1]):
                    out.append({"frame": f, "word": w["text"], "face": [round(float(v), 3) for v in b[:4]]})
    return out


def smallest_on_a_phone(doc: dict) -> float:
    """The smallest word's font size in pixels when the video is ``PHONE_W`` wide."""
    return min(w["size"] for g in doc["groups"] for w in g["words"]) * PHONE_W * doc["height"] / doc["width"]
