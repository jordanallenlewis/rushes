"""The material of a made scene under and over a drawing in flat colours (#1098): the grain of its paper, a soft shadow under
what lies on it, and corners a little darker. A picture of numbers then stands in the same world as a made chart.

The storyboard's player leaves this away, as it does with motion blur: colours, letters and places are the same there.

Invariants:
- Text stays readable where a shadow is darkest. Test: tests/test_charts_alike.py::test_text_is_readable_on_the_shaded_paper
- A frame depends on nothing but itself. Test: tests/test_charts_alike.py::test_the_sheet_is_the_same_on_every_frame
"""

from __future__ import annotations

import cv2
import numpy as np

from ..numbers.base import SHADOW
from .letters import fibres
from .look import Look, rgb

LEAN = (3.0, 5.0)  # of a 1920 (upright: 1080) wide frame: which way a shadow falls
SOFT = 7.0
GRAIN = 0.020  # how strong it is, the same at every size
SMALL = 4  # a shadow is soft: it is worked out on a picture so many times smaller


class Sheet:
    def __init__(self, look: Look, w: int, h: int, paper: np.ndarray):
        self.k = w / (1080.0 if h > w else 1920.0)
        self.paper = np.round(paper).astype(np.uint8)
        grain = fibres(h, w, np.random.default_rng(11), max(0.6, 0.7 * self.k))
        grain = np.clip(grain / float(grain.std()), -2.5, 2.5)
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        dim = 1 - 0.34 * np.clip(np.hypot((xx / w - 0.5) * 1.05, yy / h - 0.47) - 0.36, 0, 1) ** 1.5  # as `film.Film` does
        # lighter and darker in turn, as a share of 200: one multiplication paints it
        self.over_ = cv2.merge([np.clip((dim * (1 + GRAIN * grain)) * 200 + 0.5, 0, 255).astype(np.uint8)] * 3)
        dark = SHADOW * look.depth * (1 - rgb(look.shadow) / np.maximum(self.paper / 255.0, 0.05))
        self.tint = (255 - np.arange(256)[:, None] * np.clip(dark, 0, 1)[None] + 0.5).astype(np.uint8).reshape(256, 1, 3)

    def over(self, img: np.ndarray) -> np.ndarray:
        """The frame ``img`` (RGB) on this sheet."""
        h, w = img.shape[:2]
        away = cv2.absdiff(img, np.broadcast_to(self.paper, img.shape))
        there = cv2.convertScaleAbs(cv2.max(cv2.max(away[..., 0], away[..., 1]), away[..., 2]), alpha=8.0)  # what lies on it
        small = cv2.resize(there, (max(1, w // SMALL), max(1, h // SMALL)), interpolation=cv2.INTER_AREA)
        k = self.k / SMALL
        soft = cv2.GaussianBlur(small, (0, 0), max(0.5, SOFT * k))
        move = np.array([[1, 0, LEAN[0] * k], [0, 1, LEAN[1] * k]], np.float32)
        soft = cv2.warpAffine(soft, move, (small.shape[1], small.shape[0]))
        shade = cv2.multiply(cv2.resize(soft, (w, h), interpolation=cv2.INTER_LINEAR), cv2.bitwise_not(there), scale=1 / 255)
        out = cv2.multiply(img, cv2.LUT(cv2.merge([shade] * 3), self.tint), scale=1 / 255)
        return cv2.multiply(out, self.over_, scale=1 / 200)
