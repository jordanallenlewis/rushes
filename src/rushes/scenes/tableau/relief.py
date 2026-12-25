"""The land of a made map: real coasts and real heights, cut from sheets of paper in steps or drawn with a pen.

The coasts and borders are Natural Earth's (1:50 million, public domain), the heights NOAA's ETOPO1 (public domain) on
quarter degrees; `scripts/scene_data.py` builds both files. The steps in the water say only how near the coast is.

Invariants:
- Every place that is named stands on the land of its country. Test: tests/test_scenes_route.py::test_the_land_is_where_it_is
"""

from __future__ import annotations

import functools
import json
import math
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from .. import shapes as S
from .land import moved
from .letters import fibres
from .look import Look, rgb

ROWS = 480  # rows of a sheet that are made at once
STEPS = (350.0, 1000.0, 2100.0, 5000.0)  # metres: where the next sheet of land begins
Box = tuple[float, float, float, float]


@functools.lru_cache(maxsize=1)
def lands() -> list[tuple[tuple[str, ...], list[np.ndarray]]]:
    """Each country's names and its rings on the flat map (`shapes.flat_map` round longitude 0)."""
    out = []
    for row in json.loads((S.DATA / "coast.json").read_text(encoding="utf-8"))["lands"]:
        rings = [np.cumsum(np.asarray(r, float).reshape(-1, 2), 0) / 100 for r in row["rings"]]
        out.append((tuple(row["names"]), [np.stack([q[:, 0], -S._mercator(q[:, 1])], 1) for q in rings]))
    return out


@functools.lru_cache(maxsize=1)
def heights() -> np.ndarray:
    """Metres over the sea on quarter degrees, from 90 north and 180 west."""
    img = cv2.imdecode(np.frombuffer((S.DATA / "relief.png").read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
    return cv2.GaussianBlur((img.astype(np.float32) / 255) ** 2 * 8000, (0, 0), 0.8, borderType=cv2.BORDER_REPLICATE)


def rings_in(box: Box, middle: float, only: str | None = None) -> list[np.ndarray]:
    """The rings that touch ``box`` on the flat map round ``middle``, as many times as the world comes round in it."""
    out = []
    for names, rings in lands():
        if only is not None and only not in names:
            continue
        for q in rings:
            x0, y0 = q.min(0)
            x1, y1 = q.max(0)
            if y1 < box[1] or y0 > box[3]:
                continue
            for off in range(-720, 721, 360):
                if x1 - middle + off >= box[0] and x0 - middle + off <= box[2]:
                    out.append(q + (off - middle, 0.0))
    return out


def _height(box: Box, middle: float, w: int, h: int) -> np.ndarray:
    x = (box[0] + (np.arange(w) + 0.5) / w * (box[2] - box[0]) + middle + 180) % 360 * 4 - 0.5
    y = box[1] + (np.arange(h) + 0.5) / h * (box[3] - box[1])
    lat = np.degrees(2 * np.arctan(np.exp(np.radians(-y))) - math.pi / 2)
    gx, gy = np.meshgrid(x.astype(np.float32) + 4, ((90 - lat) * 4 - 0.5).astype(np.float32))
    return cv2.remap(_round(), gx, gy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


@functools.lru_cache(maxsize=1)
def _round() -> np.ndarray:
    z = heights()
    return np.concatenate([z[:, -4:], z, z[:, :5]], 1)  # it goes on over the date line


def sheet(look: Look, box: Box, middle: float, per: float, thick: float) -> np.ndarray:
    """``box`` of the flat map as a picture, ``per`` pixels for a degree. ``thick``: a sheet of paper, in degrees."""
    w, h = round((box[2] - box[0]) * per), round((box[3] - box[1]) * per)
    t = float(thick * per)
    over = round(14 * t) + 8
    out = np.empty((h, w, 3), np.uint8)
    rings = [((q - box[:2]) * per, q[:, 1].min(), q[:, 1].max()) for q in rings_in(box, middle) if np.ptp(q, axis=0).max() * per > 1.3 * t]

    def make(y0: int) -> None:
        a, b = y0 - over, min(h, y0 + ROWS) + over
        part = (box[0], box[1] + a / per, box[2], box[1] + b / per)
        near = [q - (0, a) for q, lo, hi in rings if hi >= part[1] and lo <= part[3]]
        got = (_pen if look.pen else _paper)(look, near, _height(part, middle, w, b - a), t, 71 + y0)
        out[y0 : y0 + ROWS] = got[over : over + min(ROWS, h - y0)]

    _round()  # once, not in every thread
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(make, range(0, h, ROWS)))
    return out


def _filled(rings: list[np.ndarray], w: int, h: int) -> np.ndarray:
    m = np.zeros((h, w), np.uint8)
    for q in rings:
        cv2.fillPoly(m, [np.round(q * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    return m.astype(np.float32) / 255


def _borders(rings: list[np.ndarray], w: int, h: int, wide: float) -> np.ndarray:
    m = np.zeros((h, w), np.uint8)
    for q in rings:
        cv2.polylines(m, [np.round(q * 16).astype(np.int32)], True, 255, max(1, round(wide)), cv2.LINE_AA, 4)
    return m.astype(np.float32) / 255


def _shore(land: np.ndarray) -> np.ndarray:
    """How far each point of the water is from the land, in pixels."""
    return cv2.distanceTransform((land < 0.5).astype(np.uint8), cv2.DIST_L2, 5)


def _paper(look: Look, rings: list[np.ndarray], high: np.ndarray, t: float, seed: int) -> np.ndarray:
    h, w = high.shape
    rng = np.random.default_rng(seed)
    grain = fibres(h, w, rng, max(0.6, 0.32 * t))
    grain += 0.6 * cv2.resize(fibres(h // 4 + 1, w // 4 + 1, rng, max(0.6, 0.3 * t)), (w, h))
    land = _filled(rings, w, h)
    far = _shore(land)
    far = cv2.GaussianBlur(far, (0, 0), 1.6 * t)
    img = (rgb(look.sea[0])[None, None] * (1 + 0.030 * grain[..., None])).astype(np.float32)
    lift = 0.7
    for n, colour in ((22.0, look.sea[1]), (9.0, look.sea[2])):
        img = _lay(img, np.clip((n * t - far) + 0.5, 0, 1), colour, grain, t, lift, look)
    img = _lay(img, land, look.land[0], grain, t, 1.25, look)
    line = _borders(rings, w, h, 0.42 * t) * cv2.erode(land, np.ones((3, 3), np.uint8), iterations=max(1, round(0.5 * t)))
    img *= 1 - 0.20 * line[..., None]
    for step, colour in zip(STEPS, look.land[1:]):
        steep = cv2.GaussianBlur(high, (0, 0), 1.1 * t)
        gx, gy = cv2.Sobel(steep, cv2.CV_32F, 1, 0) / 8, cv2.Sobel(steep, cv2.CV_32F, 0, 1) / 8
        m = np.clip((steep - step) / np.maximum(np.hypot(gx, gy), 0.5) + 0.5, 0, 1)
        img = _lay(img, np.minimum(m, land), colour, grain, t, 0.9, look)
    return (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)


def _lay(img: np.ndarray, m: np.ndarray, colour: str, grain: np.ndarray, t: float, lift: float, look: Look) -> np.ndarray:
    """One more sheet on ``img``, with the shadow it throws and the light on its cut edge."""
    if m.max() <= 0:
        return img
    s = max(1, round(0.9 * lift * t))
    drop = 0.55 * cv2.GaussianBlur(moved(m, s), (0, 0), 0.8 * lift * t) + 0.45 * cv2.GaussianBlur(moved(m, 2 * s), (0, 0), 2.2 * lift * t)
    drop = cv2.multiply(drop, 1 - m, scale=0.42)
    dark = np.empty_like(img)
    dark[:] = rgb(look.shadow)
    img = cv2.blendLinear(img, dark, 1 - drop, drop)
    soft = cv2.GaussianBlur(m, (0, 0), 0.32 * t)
    lit = np.clip((cv2.Sobel(soft, cv2.CV_32F, 1, 0) + 1.5 * cv2.Sobel(soft, cv2.CV_32F, 0, 1)) * (t * 0.22), -0.28, 0.5) * 0.34
    paper = cv2.merge([float(c) + float(0.045 * c) * grain + lit for c in rgb(colour)])
    return cv2.blendLinear(img, paper, 1 - m, m)


def _pen(look: Look, rings: list[np.ndarray], high: np.ndarray, t: float, seed: int) -> np.ndarray:
    h, w = high.shape
    grain = fibres(h, w, np.random.default_rng(seed), max(0.6, 0.32 * t))
    land = _filled(rings, w, h)
    far = _shore(land) / t
    wash = np.clip(1 - far / 26, 0, 1)[..., None]  # the water is darkest along the coast
    img = (rgb(look.sea[0]) * (1 - wash) + rgb(look.sea[2]) * wash) * (1 + 0.025 * grain[..., None])
    lines = np.zeros((h, w), np.float32)
    at = 1.6
    for n in range(7):  # lines along the coast, further and further apart, as on an engraved map
        lines = np.maximum(lines, np.clip(1 - np.abs(far - at) * t / max(0.7, 0.16 * t), 0, 1) * (0.62 - 0.075 * n))
        at += 1.6 + 0.62 * n
    ink = lines * (1 - land)
    steep = cv2.GaussianBlur(high, (0, 0), 0.9 * t)
    level = np.clip(np.sqrt(np.maximum(steep, 0) / 5200), 0, 1)[..., None]
    ground = rgb(look.land[0]) * (1 - level) + rgb(look.land[3]) * level
    img = (img * (1 - land[..., None]) + ground * (1 + 0.03 * grain[..., None]) * land[..., None]).astype(np.float32)
    gx, gy = cv2.Sobel(steep, cv2.CV_32F, 1, 0) / 8 * t, cv2.Sobel(steep, cv2.CV_32F, 0, 1) / 8 * t
    shade = np.clip((0.35 * gx + 0.9 * gy) / -260, -0.4, 1)  # falling away from the light: hatched along the slope
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    hatch = np.sin(2 * math.pi * (xx + 0.55 * yy) / (1.45 * t) + 0.5 * grain)
    ink = np.maximum(ink, np.clip((hatch - 1.0 + 1.7 * np.clip(shade, 0, 1)) * 0.8 * max(1.0, 0.6 * t), 0, 1) * land * 0.62)
    dots = (np.random.default_rng(seed + 1).random((h // 3 + 1, w // 3 + 1)) > 0.985).astype(np.float32)
    dots = cv2.resize(dots, (w, h), interpolation=cv2.INTER_LINEAR) * (steep > 140) * (shade < 0.25)
    ink = np.maximum(ink, dots * land * 0.45)
    soft = cv2.GaussianBlur(land, (0, 0), max(0.6, 0.14 * t))
    coast = np.clip(1 - np.abs(soft - 0.5) * 2.4, 0, 1)
    seam = _borders(rings, w, h, 0.2 * t) * land * 0.30
    ink = np.clip(np.maximum(np.maximum(ink, seam), coast * 0.95), 0, 1)[..., None]
    img = img * (1 + 0.10 * np.clip(-shade, 0, 1) * land)[..., None]
    img = img * (1 - ink) + rgb(look.line) * ink
    return (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)
