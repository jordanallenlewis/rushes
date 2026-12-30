"""A closer look at the outline, before the usual temporal filter.

Only the recovered whole picture decides where the subject is. The same model can then spend its input
pixels on hair and clothing. Crops are views into one frame, and their predictions are consumed one at a time.

Invariants:
- Only squares crossing the outline reach the model. Test: tests/test_best_edge.py::test_only_the_outline_is_inferred
- A crop edge fades into its neighbours or the whole picture. Test: tests/test_best_edge.py::test_no_square_seams
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator

import cv2
import numpy as np

from .alpha import _luma_rgb
from .bokeh import guided_filter

Crops = Callable[[list[np.ndarray]], Iterable[np.ndarray]]
Box = tuple[int, int]
MAX_CROPS = 3
RADIUS = 4
STRIP = 128


def _starts(length: int, side: int) -> list[int]:
    # Fixed camera coordinates. A one-pixel change of the matte must not move every model input.
    last = length - side
    return np.linspace(0, last, 1 + (3 * last + side - 1) // side, dtype=int).tolist()


class BestEdge:
    """One per range. At sparse strides we can keep one set of small predictions between key pictures."""

    def __init__(self, height: int, width: int):
        self.height, self.width = height, width
        self.side = side = max(1, round(min(width, height) * 2 / 3))
        self.grid = [(y, x) for y in _starts(height, side) for x in _starts(width, side)]
        self.previous: list[Box] = []
        self.guide: np.ndarray | None = None
        self.saved: dict[Box, np.ndarray] = {}
        window = np.hanning(side + 2)[1:-1].astype(np.float32)
        self.weight = np.outer(window, window)

    def squares(self, contour: np.ndarray) -> list[Box]:
        """Greedily cover the most remaining outline at model resolution. Prefer last frame's squares in a close race."""
        h, w = contour.shape
        sy, sx = h / self.height, w / self.width
        side = self.side

        def centre(start: int, length: int, scale: float) -> slice:
            # Include the camera border where no neighbouring crop can do better.
            pad = side / 8
            a = start + pad if start else 0
            b = start + side - pad if start + side < length else length
            return slice(round(a * scale), round(b * scale))

        remaining = contour.copy()
        chosen: list[Box] = []
        for _ in range(MAX_CROPS):
            best, score = None, 0.0
            for y, x in self.grid:
                if (y, x) in chosen:
                    continue
                # Count the centre, where the taper gives a crop real influence.
                roi = centre(y, self.height, sy), centre(x, self.width, sx)
                count = cv2.countNonZero(remaining[roi])
                value = count * (1.5 if (y, x) in self.previous else 1.0)
                if value > score:
                    best, score = ((y, x), roi), value
            if best is None:
                break
            box, roi = best
            chosen.append(box)
            remaining[roi] = 0
        self.previous = chosen
        return chosen

    def _predictions(
        self, rgb: np.ndarray, boxes: list[Box], infer: Crops, guide: np.ndarray | None, refresh: bool
    ) -> Iterator[np.ndarray]:
        # Between whole-frame calls, allow camera noise but refresh at once for local movement.
        # Compare with the last inference, so that a slow drift cannot pass as a still picture.
        if not refresh and self.guide is not None and guide is not None and self.saved.keys() == set(boxes):
            if cv2.blur(cv2.absdiff(guide, self.guide), (5, 5)).max() < 0.02:
                yield from (self.saved[box] for box in boxes)
                return
        self.guide = guide
        self.saved.clear()
        crops = [rgb[y : y + self.side, x : x + self.side] for y, x in boxes]
        for box, prediction in zip(boxes, infer(crops), strict=True):
            if guide is not None:
                self.saved[box] = prediction
            yield prediction

    def refine(
        self,
        rgb: np.ndarray,
        low: np.ndarray,
        infer: Crops,
        check: Callable[[], None],
        *,
        guide: np.ndarray | None = None,
        refresh: bool = True,
    ) -> np.ndarray:
        """Whole and close predictions are uint16, as they travel to and from a worker. Return full-size float alpha."""
        check()
        size = self.width, self.height
        a = low.astype(np.float32) / 65535
        global_alpha = cv2.resize(a, size, interpolation=cv2.INTER_CUBIC).clip(0, 1)
        contour = cv2.morphologyEx((a >= 0.5).astype(np.uint8), cv2.MORPH_GRADIENT, None)
        boxes = self.squares(contour)
        if not boxes:
            self.saved.clear()
            self.guide = None
            return global_alpha

        side = self.side
        predictions = self._predictions(rgb, boxes, infer, guide, refresh)
        delta, weights = np.zeros_like(global_alpha), np.zeros_like(global_alpha)
        for (y, x), prediction in zip(boxes, predictions, strict=True):
            check()
            region = np.s_[y : y + side, x : x + side]
            close = cv2.resize(prediction.astype(np.float32) / 65535, (side, side), interpolation=cv2.INTER_CUBIC)
            change = np.clip(close, 0, 1, out=close)
            change -= global_alpha[region]
            # A square seeing only a shirt can call it background. Fade out disagreements before 0.6.
            trust = np.clip((0.6 - np.abs(change)) / 0.2, 0, 1)
            change *= trust
            change *= self.weight
            delta[region] += change
            weights[region] += self.weight
            del close, change, trust, prediction
        # A lone square tapers to the original. Dividing by tiny weights would undo the window.
        np.maximum(weights, 0.1, out=weights)
        delta /= weights
        del weights

        # Build the soft band on the small grid. Include hard contours, even with no fractional samples.
        r = max(1, round(20 * a.shape[1] / 3840))
        contour[(a > 0.02) & (a < 0.98)] = 1
        band = cv2.dilate(contour, None, iterations=r).astype(np.float32)
        band = cv2.resize(cv2.GaussianBlur(band, (0, 0), 0.6 * r), size, interpolation=cv2.INTER_LINEAR)
        delta *= band
        delta += global_alpha
        # Both box means in the guided filter need a radius of context. Keep only one strip's work arrays.
        for start in range(0, self.height, STRIP):
            check()
            end = min(start + STRIP, self.height)
            top, bottom = max(0, start - 2 * RADIUS), min(self.height, end + 2 * RADIUS)
            mix = band[start:end]
            if not mix.any():
                continue
            guide = _luma_rgb(rgb[top:bottom])
            q = guided_filter(guide, delta[top:bottom], RADIUS, eps=4e-5)[start - top : end - top]
            base = global_alpha[start:end]
            base += mix * (np.clip((q - 0.06) / 0.88, 0, 1) - base)
        return global_alpha
