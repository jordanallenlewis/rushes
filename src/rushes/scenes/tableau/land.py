"""The stage of a made scene, drawn by rule in the scene's material: sky, a low sun, clouds, rows of hills and the ground.

Every layer is one strip as long as the camera's way, so nothing repeats or is mirrored, and each follows the camera at
its own speed. No picture has to be made for it.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

from .direct import FAR, FOOT, HORIZON, Set, Window, box_of, seen
from .letters import fibres
from .look import Look, rgb

SPEEDS = (0.12, 0.19, 0.27, FAR)  # the hills, far to near
WIDE = 1.06  # the strips are this much larger than the picture, for the camera's way in
TILE = 2600  # units after which the ground's grain comes again


@dataclass
class Strip:
    rgba: np.ndarray  # uint8, premultiplied
    x: float  # its left edge, in units at its own speed
    y: float
    par: float
    drift: float = 0.0  # units a frame, by itself


def reach(scene: Set) -> tuple[float, float]:
    """How far left and right the camera goes."""
    xs = [scene.camera(f)[0] for f in range(scene.frames + 1)]
    return min(xs), max(xs)


def sky(look: Look, w: int, h: int, win: Window) -> np.ndarray:
    """The sheet at the very back, as large as the picture."""
    k = w / win.w
    t = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    t = np.clip(t * win.h / (HORIZON - win.y), 0, 1)
    colour = rgb(look.sky[0]) * (1 - t) + rgb(look.sky[1]) * t
    grain = fibres(h, w, np.random.default_rng(3), max(0.6, 0.5 * k))
    img = colour * (1 + 0.018 * grain[..., None])
    _hairs(img, np.random.default_rng(4), k, 260)
    return (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)


def ground(look: Look, k: float, wet: bool = False, bottom: float = 1080.0) -> np.ndarray:
    """The ground's sheet, or the water's, from the horizon down; its left and right edge meet."""
    first, last = (look.sea[2], look.sea[1]) if wet else look.ground
    w, h = round(TILE * k), round((bottom - HORIZON) * k) + 2
    t = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    colour = rgb(first) * (1 - t) + rgb(last) * t
    rng = np.random.default_rng(6)
    img = np.repeat(colour, w, 1) * (1 + 0.022 * fibres(h, w, rng, max(0.6, 0.5 * k), wrap=True)[..., None])
    if look.pen:  # short strokes, wider apart to the front
        m = np.zeros((h, w), np.uint8)
        for _ in range(420):
            v = float(rng.uniform(0.02, 1)) ** 1.3
            x, y, n = rng.uniform(60, w - 60 - 90 * k), v * h, (14 + 70 * v) * k * float(rng.uniform(0.4, 1))
            p = np.array([[x, y], [x + n / 2, y + rng.uniform(-2, 2) * k], [x + n, y + rng.uniform(-1, 1) * k]])
            cv2.polylines(m, [np.int32(p * 16)], False, int(rng.uniform(60, 150)), max(1, round(0.9 * k)), cv2.LINE_AA, 4)
        a = m[..., None].astype(np.float32) / 255 * 0.5
        img = img * (1 - a) + rgb(look.line) * a
    else:
        _hairs(img, rng, k, 380)
    edge = np.clip(1 - np.arange(h, dtype=np.float32) / (2.4 * k), 0, 1)[:, None, None]
    if look.pen:
        img = img * (1 - edge * 0.7) + rgb(look.line) * edge * 0.7
    else:  # the cut edge catches the light
        img = img + (1 - img) * edge * 0.55
    return (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)


def strips(look: Look, scene: Set, k: float) -> list[Strip]:
    """The sun, the clouds and the hills, back to front."""
    x0, x1 = reach(scene)
    out = _sun(look, k, scene)
    out += _clouds(look, scene, k)
    rng = np.random.default_rng(21)
    base, tall = (470.0, 505.0, 530.0, 556.0), (56.0, 48.0, 44.0, 34.0)
    for n, (par, colour) in enumerate(zip(SPEEDS, look.hills)):
        left, right = x0 * par - 1010, x1 * par + 1010
        if scene.quiet:
            colour = "#" + "".join(f"{round(255 * float(c)):02x}" for c in 0.42 * rgb(colour) + 0.58 * rgb(look.sky[1]))
        out.append(
            _hill(
                look,
                k * WIDE,
                left,
                right,
                base[n],
                tall[n],
                colour,
                par,
                rng,
                (1 - 0.18 * (3 - n)) * (0.4 if scene.quiet else 1.0),
            )
        )
    return out


def waves(look: Look, scene: Set, k: float) -> list[Strip]:
    """Sheets of water one before the other, each with a crest cut in it; the last is before what floats."""
    x0, x1 = reach(scene)
    k = k * WIDE
    out = []
    rows = (624.0, 668.0, 728.0, 800.0, FOOT - 8.0)
    for n, top in enumerate(rows):
        par = FAR + (1 - FAR) * (top - HORIZON) / (FOOT - HORIZON)
        rng = np.random.default_rng(90 + n)
        left, right = x0 * par - 1120, x1 * par + 1120
        w, h = round((right - left) * k), round((scene.window.y + scene.window.h - top + 60) * k)
        long, high = 74 + 26 * n, 5.5 + 1.7 * n
        x = np.arange(w, dtype=np.float32) / k + float(rng.uniform(0, 900))
        crest = high * np.abs(np.sin(math.pi * x / long)) + 0.5 * high * np.sin(2 * math.pi * x / (long * 5.3))  # cut in bows
        line = (high * 1.6 + 6 + crest)[None] * k
        yy = np.arange(h, dtype=np.float32)[:, None]
        m = np.clip(yy - line + 0.5, 0, 1).astype(np.float32)
        u = (n + 1) / len(rows)
        colour = rgb(look.sea[2]) * (1 - u) + rgb(look.sea[0]) * u
        hexa = "#" + "".join(f"{round(float(c) * 255):02x}" for c in colour)
        rgba = _sheet(look, m, hexa, k, rng, 0.9)
        if look.pen:
            deep = (yy - line) / k
            lines = [
                np.clip(1.4 - np.abs(deep - d) / 0.75, 0, 1) * a
                for d, a in ((1.0, 0.75), (9.0 + 2 * n, 0.32), (18.0 + 4 * n, 0.18))
            ]
            ink = (np.maximum.reduce(lines) * m)[..., None]
            rgba = (rgba * (1 - ink) + np.concatenate([rgb(look.line), [1.0]]).astype(np.float32) * 255 * ink + 0.5).astype(
                np.uint8
            )
        out.append(Strip(rgba, left, top - high * 1.6 - 6, par, (0.35 + 0.12 * n) * (1 if n % 2 else -1)))
    return out


def _hairs(img: np.ndarray, rng: np.random.Generator, k: float, many: int) -> None:
    """A few single fibres in the sheet, lighter or darker."""
    h, w = img.shape[:2]
    for tone in (0.93, 1.05):
        m = np.zeros((h, w), np.uint8)
        for _ in range(many // 2):
            x, y, a, n = rng.uniform(30 * k, w - 60 * k), rng.uniform(0, h), rng.uniform(0, math.pi), rng.uniform(6, 20) * k
            bend = rng.uniform(-0.5, 0.5)
            p = [(x + math.cos(a + bend * t) * n * t, y + math.sin(a + bend * t) * n * t) for t in (0, 0.33, 0.66, 1)]
            cv2.polylines(m, [np.int32(np.array(p) * 16)], False, 255, max(1, round(0.7 * k)), cv2.LINE_AA, 4)
        img *= 1 + (tone - 1) * (cv2.GaussianBlur(m, (0, 0), 0.4 * max(k, 0.8)).astype(np.float32) / 255)[..., None]


def _finish(colour: np.ndarray, a: np.ndarray) -> np.ndarray:
    return (np.concatenate([np.clip(colour, 0, 1) * a[..., None], a[..., None]], -1) * 255 + 0.5).astype(np.uint8)


def moved(m: np.ndarray, s: int) -> np.ndarray:
    """``m`` pushed down and to the right."""
    return cv2.copyMakeBorder(m, s, 0, s, 0, cv2.BORDER_CONSTANT)[: m.shape[0], : m.shape[1]]


def _sheet(look: Look, m: np.ndarray, colour: str, k: float, rng: np.random.Generator, lift: float) -> np.ndarray:
    """A shape cut from one sheet, with the soft shadow it throws on the sheet behind it."""
    h, w = m.shape
    grain = fibres(h, w, rng, max(0.6, 0.5 * k))
    img = rgb(colour)[None, None] * (1 + 0.05 * grain[..., None])
    soft = cv2.GaussianBlur(m, (0, 0), 1.3 * k)
    lit = np.clip((cv2.Sobel(soft, cv2.CV_32F, 1, 0) + 1.6 * cv2.Sobel(soft, cv2.CV_32F, 0, 1)) * k * 0.5, -0.35, 0.6)
    img = img + 0.30 * lit[..., None]
    s = round(5 * lift * k)
    drop = cv2.GaussianBlur(moved(m, s), (0, 0), 6.0 * lift * k) * 0.34 * (1 - m)
    a = m + drop
    colour_ = (img * m[..., None] + rgb(look.shadow) * drop[..., None]) / np.maximum(a, 1e-4)[..., None]
    return _finish(colour_, a)


def _hill(
    look: Look, k: float, left: float, right: float, base: float, tall: float, colour: str, par: float, rng: np.random.Generator, near: float
) -> Strip:  # fmt: skip
    w = round((right - left) * k)
    top = base - tall * 1.25 - 26
    h = round((HORIZON + 3 - top) * k)
    x = np.arange(w, dtype=np.float32) / k
    line = np.zeros(w, np.float32)
    for wave, much in ((980, 0.5), (613, 0.36), (347, 0.24), (211, 0.10)):
        line += much * np.sin(2 * math.pi * x / (wave * float(rng.uniform(0.85, 1.15))) + float(rng.uniform(0, 6.3)))
    line = (base - tall * line - top) * k
    yy = np.arange(h, dtype=np.float32)[:, None]
    m = np.clip(yy - line[None] + 0.5, 0, 1)
    if not look.pen:
        return Strip(_sheet(look, m, colour, k, rng, 0.8 + 0.4 * near), left, top, par)
    grain = fibres(h, w, rng, max(0.6, 0.5 * k))
    deep = (yy - line[None]) / k
    img = rgb(colour)[None, None] * (1 + 0.05 * grain[..., None]) * (1.05 - 0.10 * np.clip(deep / 60, 0, 1))[..., None]
    slope = np.gradient(cv2.GaussianBlur(line.reshape(1, -1), (0, 0), 6 * k).ravel())
    shade = np.clip(0.30 - 1.5 * slope, 0.10, 1.0)[None]  # the side away from the light is hatched
    skew = x[None] * k + 0.9 * (yy - line[None])
    hatch = np.clip(np.sin(2 * math.pi * skew / (6.2 * k) + 0.5 * grain) * 1.4 * k + (shade - 0.95) * 2.2 * k, 0, 1)
    hatch *= np.clip(1.15 - deep / (26 + 44 * shade), 0, 1) * (deep > 2)
    edge = np.clip(1.5 - np.abs(deep - 0.9) / (0.55 + 0.25 * np.clip(shade, 0, 1)), 0, 1)
    pen = np.clip(0.60 * near * hatch + 0.85 * near * edge, 0, 1)[..., None]
    return Strip(_finish(img * (1 - pen) + rgb(look.line) * pen, m), left, top, par)


def _sun(look: Look, k: float, scene: Set) -> list[Strip]:
    """A low sun behind the hills, where it is never behind a word; none when there is no such place."""
    r, k, par, y = 125.0, k * WIDE, 0.05, 480.0
    behind, mid = _words(scene), sum(reach(scene)) / 2 * par
    spots = [mid + side * dx for dx in range(60, 800, 40) for side in (1, -1)]
    x = next((x for x in spots if not behind(x - r, y - r, 2 * r, 2 * r, par, rest=True)), None)
    if x is None:
        return []
    n = round((2 * r + 60) * k)
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)
    d = np.hypot(xx - n / 2, yy - n / 2) / k
    rng = np.random.default_rng(31)
    if look.pen:
        grain = fibres(n, n, rng, max(0.6, 0.5 * k))
        img = rgb(look.sun)[None, None] * (1 + 0.03 * grain[..., None])
        ring = np.clip(1.4 - np.abs(d - r) / 0.8, 0, 1) * 0.45
        img = img * (1 - ring[..., None]) + rgb(look.line) * ring[..., None]
        rgba = _finish(img, np.clip((r + 0.6 - d) * k, 0, 1) * 0.75)
    else:
        rgba = _sheet(look, np.clip((r - d) * k, 0, 1), look.sun, k, rng, 1.0)
        rgba = (rgba.astype(np.float32) * 0.80 + 0.5).astype(np.uint8)
    return [Strip(rgba, x - r - 30, y - r - 30, par)]


def _words(scene: Set) -> Callable[..., int]:
    """How long a thing of the sky would be behind words, in thirds of a frame's count."""
    t = np.arange(0, scene.frames + 1, 3)
    cam = np.array([scene.camera(f) for f in t]).T
    walls = [(w, *box_of(w, cam)) for w in scene.words]

    still = np.abs(np.gradient(cam[0])) < 6  # while the camera goes by, words may slide over the sun

    def behind(x: float, y: float, wide: float, high: float, par: float, drift: float = 0.0, rest: bool = False) -> int:
        l, u, _ = seen(x + drift * t, y, cam[0], cam[1], par)
        near = [
            (t >= w.f - 8) & (t <= w.until + 8) & (l < r + 30) & (l + wide > a - 30) & (u < d + 24) & (u + high > b - 24)
            for w, a, b, r, d in walls
        ]
        return int(sum((q & (still | (not rest))).sum() for q in near))

    return behind


def _clouds(look: Look, scene: Set, k: float) -> list[Strip]:
    """A few quiet clouds, none of which ever passes behind a word."""
    rng = np.random.default_rng(17)
    behind = _words(scene)
    x0, x1 = reach(scene)
    out: list[Strip] = []
    drift, par = -0.22, 0.10
    for i in range(400):
        if len(out) >= 7:
            break
        wide = float(rng.uniform(210, 380))
        high = 0.36 * wide
        x, y = float(rng.uniform(x0 * par - 900, x1 * par + 960)), float(rng.uniform(scene.window.y + 30, 390))
        if behind(x, y, wide, high, par, drift) or any(abs(x - s.x) < 470 for s in out):
            continue
        out.append(Strip(_cloud(look, wide, high, k * WIDE, np.random.default_rng(50 + i)), x - 30, y - 30, par, drift))
    return out


def _cloud(look: Look, wide: float, high: float, k: float, rng: np.random.Generator) -> np.ndarray:
    w, h = round((wide + 60) * k), round((high + 60) * k)
    m = np.zeros((h, w), np.uint8)
    base = (30 + high) * k
    n = int(rng.integers(4, 6))
    for i in range(n):  # round heaps on a straight base
        u = (i + 0.5) / n
        r = high * (0.34 + 0.34 * math.sin(math.pi * u)) * float(rng.uniform(0.85, 1.15))
        r = min(r, high * 0.62)
        cx = 30 + r + (wide - 2 * r) * u
        c = (round(cx * k * 16), round((base - r * k * 0.92) * 16))
        cv2.circle(m, c, round(r * k * 16), 255, -1, lineType=cv2.LINE_AA, shift=4)
    cv2.rectangle(
        m, (round((30 + 0.12 * wide) * k), round(base - 0.30 * high * k)), (round((30 + 0.88 * wide) * k), round(base)), 255, -1
    )
    m[round(base) :] = 0
    a = cv2.GaussianBlur(m.astype(np.float32) / 255, (0, 0), 3.5 * k)
    a = np.clip((a - 0.5) * 5 * k + 0.5, 0, 1)  # its corners are cut round
    if not look.pen:
        return _sheet(look, a, look.cloud, k, rng, 1.1)
    grain = fibres(h, w, rng, max(0.6, 0.5 * k))
    img = rgb(look.cloud)[None, None] * (1 + 0.02 * grain[..., None])
    inner = cv2.erode(a, np.ones((3, 3), np.uint8), iterations=max(1, round(1.1 * k)))
    yy = np.arange(h, dtype=np.float32)[:, None]
    low = np.clip((yy - base + 0.42 * high * k) / (0.42 * high * k), 0, 1)
    lines = np.clip(np.sin(2 * math.pi * yy / (6.5 * k) + 0.6 * grain) * 1.3 * k + (low - 1.0) * 2.0 * k, 0, 1) * inner * 0.35
    pen = np.clip(lines + (a - inner) * 0.55, 0, 1)[..., None]
    return _finish(img * (1 - pen) + rgb(look.line) * pen, a)
