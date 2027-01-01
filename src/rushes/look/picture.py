"""What surrounds and divides the picture, what it is made of, and in which order: read from one small look a second.

Invariants:
- A frame is one colour that never changes at an edge, in every look; a dark scene is none.
  Test: tests/test_look_shots.py::test_bars_sides_borders_and_splits
"""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np

from .frames import Video

SMALL = 240  # the shorter side of these looks
DRAWN = 0.62  # this much of a picture in one flat colour: drawn, not filmed
SHORTEST = 2.0  # seconds: a part of the video shorter than this belongs to the one before
Rgb = tuple[float, float, float]


def small(pic: np.ndarray) -> np.ndarray:
    k = min(1.0, SMALL / min(pic.shape[:2]))
    return cv2.resize(pic, (round(pic.shape[1] * k), round(pic.shape[0] * k)), interpolation=cv2.INTER_AREA)


def soft(pic: np.ndarray) -> float | None:
    """How wide the sharpest edges are, px: up to 1 for a sharp picture, over 1.3 where small words would blur away. None for a
    picture without any edge."""
    g = cv2.cvtColor(pic, cv2.COLOR_RGB2GRAY).astype(np.float32)
    steep = []
    for a in (g, cv2.GaussianBlur(g, (0, 0), 2.0)):
        m = cv2.magnitude(cv2.Sobel(a, cv2.CV_32F, 1, 0, scale=0.125), cv2.Sobel(a, cv2.CV_32F, 0, 1, scale=0.125))
        steep.append(float(np.percentile(m, 99.7)))
    if steep[0] < 6:
        return None
    return float((4.0 / max(1e-3, (steep[0] / steep[1]) ** 2 - 1)) ** 0.5)  # a blur of 2 px flattens a sharp edge most


def _near(pic: np.ndarray, colour: np.ndarray, reach: int) -> int:
    """Count pixels within reach in all channels. Median colours can be half levels."""
    return cv2.countNonZero(cv2.inRange(pic, np.ceil(colour - reach), np.floor(colour + reach)))


def flat_colour(pic: np.ndarray) -> Rgb | None:
    """The one colour most of a drawn picture is in; None for a filmed one."""
    return _flat(cv2.resize(pic, (96, 54), interpolation=cv2.INTER_AREA))


def _flat(small: np.ndarray) -> Rgb | None:
    few = small.reshape(-1, 3)
    # 22 bins per channel in the same lexicographic order as the original decimal codes.
    keys = (few // 12).astype(np.int32)
    code = (keys[:, 0] * 22 + keys[:, 1]) * 22 + keys[:, 2]
    counts = np.bincount(code)
    best = counts.argmax()
    # A range of 19 levels intersects at most three bins on each axis.
    if counts[best] * 27 / len(few) < DRAWN:
        return None
    colour = np.median(few[code == best], axis=0)
    if colour.max() < 6 or _near(small, colour, 9) / len(few) < DRAWN:
        return None
    return float(colour[0]), float(colour[1]), float(colour[2])


def _histogram(edge: np.ndarray) -> np.ndarray:
    return np.array([np.bincount(c, minlength=256) for c in edge.T])


def _median(hist: np.ndarray) -> np.ndarray:
    counts = hist.cumsum(axis=1)
    size = counts[0, -1]
    return ((counts > size // 2).argmax(axis=1) + (counts > (size - 1) // 2).argmax(axis=1)) / 2


def frame_of(pics: list[np.ndarray]) -> dict[str, Any]:
    """``{across, down, colour, told}``: the share of the height (at top and bottom) and of the width (at the sides) that a frame
    of one colour takes on each edge, and whether anybody could tell it from the picture itself."""
    h, w = pics[0].shape[:2]
    top = np.concatenate([p[:2].reshape(-1, 3) for p in pics])
    side = np.concatenate([p[:, :2].reshape(-1, 3) for p in pics])
    # The farthest colour from either median lies at a channel minimum or maximum.
    low, high = pics[0].copy(), pics[0].copy()
    for p in pics[1:]:
        np.minimum(low, p, out=low)
        np.maximum(high, p, out=high)
    corner = None
    got: dict[str, float] = {}
    edges = [_histogram(edge) for edge in (top, side)]
    for name, hist in zip(("across", "down"), edges):
        best = 0.0
        hue = _median(hist)
        off = np.maximum.reduce(
            [np.maximum(c - a, b - c) for c, a, b in zip(hue, low.transpose(2, 0, 1), high.transpose(2, 0, 1))]
        )
        if name == "down":
            off = off.T
        if not (np.percentile(off[[0, -1]], 97, axis=1) <= 16).all():
            got[name] = 0.0
            continue
        plain = np.percentile(off, 97, axis=1) <= 16
        if not plain.all() and _straight(off, plain):
            best = min(int(np.argmin(plain)), int(np.argmin(plain[::-1]))) / len(plain)
        got[name] = round(best, 3) if best >= 0.02 else 0.0
        if got[name]:
            corner = hue
    if corner is None:
        corner = _median(edges[0] + edges[1])
    y, x = round(got["across"] * h), round(got["down"] * w)
    inside = [p[y : h - y, x : w - x] for p in pics]
    lo, hi = np.ceil(corner - 16), np.floor(corner + 16)
    # where most of the picture has the frame's colour too, nobody can tell where one ends
    same = float(np.mean([cv2.countNonZero(cv2.inRange(p, lo, hi)) / (p.shape[0] * p.shape[1]) for p in inside]))
    told = same < 0.4
    return {**(got if told else {"across": 0.0, "down": 0.0}), "colour": tuple(float(c) for c in corner), "told": told}


def _straight(off: np.ndarray, plain: np.ndarray) -> bool:
    """Whether the picture begins along a whole line, as behind a frame. A lamp in a dark room begins at one point."""
    a, b = int(np.argmin(plain)), len(plain) - 1 - int(np.argmin(plain[::-1]))
    return min(float((off[min(a + 2, b)] > 16).mean()), float((off[max(b - 2, a)] > 16).mean())) >= 0.4


def split_of(pics: list[np.ndarray], frame: dict[str, Any]) -> tuple[str, float]:
    """(``side by side``, ``one over the other`` or nothing; the share of looks that show the line between two pictures)."""
    h, w = pics[0].shape[:2]
    y, x = round(frame["across"] * h), round(frame["down"] * w)
    best = ("", 0.0)
    grey = np.empty((len(pics), h - 2 * y, w - 2 * x), np.uint8)
    for p, dst in zip(pics, grey):
        cv2.cvtColor(p[y : h - y, x : w - x], cv2.COLOR_RGB2GRAY, dst=dst)
    for how, g in (("side by side", grey), ("one over the other", grey.swapaxes(1, 2))):
        n = g.shape[2] - 2
        a, b = n // 4, n - n // 4
        step = np.abs(np.subtract(g[:, :, a + 2 : b + 2], g[:, :, a:b], dtype=np.int16)) > 12
        k = max(1, g.shape[1] // 8)
        mid = step.mean(axis=1)
        here = np.maximum(mid[:, :-1], mid[:, 1:])
        at = int(np.median(here, axis=0).argmax())
        around = np.concatenate([mid[:, max(0, at - 8) : max(0, at - 3)], mid[:, at + 5 : at + 10]], axis=1)
        # Test only the winning pair of columns at the two ends of the line.
        pair = step[:, :, at : at + 2]
        ends = [tip.mean(axis=1).max(axis=1) for tip in (pair[:, :k], pair[:, -k:])]
        clear = (
            (np.minimum(*ends) >= 0.35)
            & (here[:, at] >= 0.62)
            & (here[:, at] >= 2.2 * np.maximum(0.05, np.median(around, axis=1) if around.size else 1.0))
        )
        if clear.mean() >= 0.7 and clear.mean() > best[1]:
            best = (how, float(clear.mean()))
    return best


def parts_of(kinds: list[tuple[float, str]], end: float) -> list[dict[str, Any]]:
    """``[{kind, from, to}]``: the filmed and the drawn parts one after the other, short ones taken into the one before."""
    runs: list[list[Any]] = []
    for t, kind in kinds:
        if runs and runs[-1][0] == kind:
            continue
        runs.append([kind, t])
    out: list[list[Any]] = []
    for k, (kind, t) in enumerate(runs):
        long = (runs[k + 1][1] if k + 1 < len(runs) else end) - t
        if out and (out[-1][0] == kind or long < SHORTEST):
            continue
        out.append([kind, t if out else 0.0])
    return [
        {"kind": k, "from": round(t, 1), "to": round(out[i + 1][1] if i + 1 < len(out) else end, 1)}
        for i, (k, t) in enumerate(out)
    ]


def looked(v: Video) -> bool:
    """Whether all of the video is looked at, so that the order of its parts is known."""
    return len(v.windows()) == 1
