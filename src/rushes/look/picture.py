"""What surrounds and divides the picture, what it is made of, and in which order: read from one small look a second.

Invariants:
- A frame is one colour that never changes at an edge, in every look; a dark scene is none.
  Test: tests/test_look_shots.py::test_bars_sides_borders_and_splits
- A small sharp shape on a flat ground is not evidence of blur. Test: tests/test_look_scripts.py::test_a_small_sharp_shape_on_flat_grey_is_not_soft
- Weak edges that survive further blurring still tell how soft the picture is.
  Test: tests/test_look_scripts.py::test_very_blurred_words_on_flat_grey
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
    if min(steep) < 2:  # no measurable edge in one of the two pictures
        return None
    return float((4.0 / max(1e-3, (steep[0] / steep[1]) ** 2 - 1)) ** 0.5)  # a blur of 2 px flattens a sharp edge most


def flat_colour(pic: np.ndarray) -> Rgb | None:
    """The one colour most of a drawn picture is in; None for a filmed one."""
    few = cv2.resize(pic, (96, 54), interpolation=cv2.INTER_AREA).reshape(-1, 3)
    keys = (few // 12).astype(np.int32)
    code = keys[:, 0] * 10000 + keys[:, 1] * 100 + keys[:, 2]
    colour = np.median(few[code == np.bincount(code).argmax()], axis=0)
    near = np.abs(few.astype(np.int16) - colour).max(axis=1) <= 9
    if near.mean() < DRAWN or colour.max() < 6:
        return None
    return float(colour[0]), float(colour[1]), float(colour[2])


def frame_of(pics: list[np.ndarray]) -> dict[str, Any]:
    """``{across, down, colour, told}``: the share of the height (at top and bottom) and of the width (at the sides) that a frame
    of one colour takes on each edge, and whether anybody could tell it from the picture itself."""
    h, w = pics[0].shape[:2]
    corner = np.median(np.concatenate([p[:2].reshape(-1, 3) for p in pics] + [p[:, :2].reshape(-1, 3) for p in pics]), axis=0)
    got: dict[str, float] = {}
    for name, turned in (("across", False), ("down", True)):
        best, hue = 0.0, corner
        edge = np.concatenate([p[:, :2].reshape(-1, 3) if turned else p[:2].reshape(-1, 3) for p in pics])
        hue = np.median(edge, axis=0)
        off = np.max([np.abs(p.astype(np.int16) - hue).max(axis=2) for p in pics], axis=0)
        off = off.T if turned else off
        plain = np.percentile(off, 97, axis=1) <= 16
        if plain[0] and plain[-1] and not plain.all() and _straight(off, plain):
            best = min(int(np.argmin(plain)), int(np.argmin(plain[::-1]))) / len(plain)
        got[name] = round(best, 3) if best >= 0.02 else 0.0
        if got[name]:
            corner = hue
    y, x = round(got["across"] * h), round(got["down"] * w)
    inside = [p[y : h - y, x : w - x] for p in pics]
    # where most of the picture has the frame's colour too, nobody can tell where one ends
    same = float(np.mean([(np.abs(p.astype(np.int16) - corner).max(axis=2) <= 16).mean() for p in inside]))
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
    for how, turned in (("side by side", False), ("one over the other", True)):
        lines, tips = [], []
        for p in pics:
            g = cv2.cvtColor(p[y : h - y, x : w - x], cv2.COLOR_RGB2GRAY).astype(np.int16)
            g = g.T if turned else g
            step = np.abs(g[:, 2:] - g[:, :-2]) > 12
            lines.append(step.mean(axis=0))
            k = max(1, len(step) // 8)
            tips.append((step[:k].mean(axis=0), step[-k:].mean(axis=0)))
        a = np.array(lines)
        n = a.shape[1]
        mid = a[:, n // 4 : n - n // 4]
        reach = [np.array([t[q] for t in tips])[:, n // 4 : n - n // 4] for q in (0, 1)]
        here = np.maximum(mid[:, :-1], mid[:, 1:])
        at = int(np.median(here, axis=0).argmax())
        around = np.concatenate([mid[:, max(0, at - 8) : max(0, at - 3)], mid[:, at + 5 : at + 10]], axis=1)
        ends = [np.maximum(e[:, :-1], e[:, 1:])[:, at] for e in reach]  # it goes from edge to edge, as no box of words does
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
