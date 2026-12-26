"""Six raw recordings made by script: free, no download, no model, the same every time.

Each one is what a person would hand to an editor, not a finished video: a slow start, false starts, a tangent, the best
moment late, a weak ending. The voice is a synthetic sound that lies exactly under the words of the transcript.

``make(name, folder)`` writes ``take.mp4``, ``transcript.json``, an identical ``take.json`` and the silent extra clips.

  uv run python scripts/taste/made.py OUT_DIR [NAME ...]
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import tempfile
import zlib
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import lru_cache
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
from scipy.ndimage import gaussian_filter, map_coordinates, maximum_filter, minimum_filter
from scipy.signal import lfilter

from rushes import fonts

VERSION = 1  # raised when any output changes

W, H = 1280, 720
BIG = (1344, 756)  # camera views are drawn a little larger than the frame: room for the hand that holds the camera
QUICK = (896, 504)  # pictures of something that moves
DRAWN_FPS, FPS = 15, 30
RATE = 48000
THREADS = 4

Colour = tuple[float, float, float]
Point = tuple[np.ndarray, np.ndarray, np.ndarray] | np.ndarray
Draw = Callable[[float], Image.Image]  # the picture at a second of the recording
Stills = dict[str, Callable[[], Image.Image]]  # pictures that take long, by name: several processes make them


# ---------------------------------------------------------------- the words and when they are said


@dataclass
class Cues:
    """When things happen: the marked moments, and which view is on when."""

    words: list[dict]
    at: dict[str, float]
    spans: list[tuple[float, str]]
    seconds: float

    def start(self, view: str) -> float:
        return next(t for t, v in self.spans if v == view)

    def view(self, t: float) -> str:
        return [v for start, v in self.spans if start <= t + 1e-6][-1]


def syllables(word: str) -> int:
    """About how many syllables a word has: groups of vowels, without a silent e."""
    w = re.sub(r"[^a-z]", "", word.lower())
    return max(1, len(re.findall(r"[aeiouy]+", w)) - (w.endswith("e") and not w.endswith("le") and len(w) > 3))


def speak(script: str, seed: int) -> Cues:
    """Lay the words on the clock. ``{name}`` before a word marks a moment."""
    rng = np.random.default_rng(seed)
    t, words, at = 0.9, [], {}
    spans: list[tuple[float, str]] = []
    for n, line in enumerate(script.strip().splitlines()):
        view, pause, text = line.split(maxsplit=2)
        if not spans or spans[-1][1] != view:
            spans.append((0.0 if n == 0 else t - 0.2, view))
        for token in text.split():
            mark = re.match(r"\{(\w+)\}", token)
            if mark:
                at[mark[1]] = t
                token = token[mark.end() :]
            long = 0.09 + 0.125 * syllables(token) + 0.006 * len(token)
            long *= float(rng.uniform(0.9, 1.12)) * (1.5 if token.endswith("...") or token.lower() in ("um,", "uh,") else 1)
            words.append({"w": token, "t0": round(t, 3), "t1": round(t + long, 3)})
            gap = 0.22 if token[-1] in ",:;" else 0.42 if token[-1] in ".?!" else 0.025
            t += long + gap * float(rng.uniform(0.85, 1.2))
        t = words[-1]["t1"] + 0.9 * float(pause)
    return Cues(words, at, spans, round((words[-1]["t1"] + 1.4) * DRAWN_FPS) / DRAWN_FPS)


VOWELS = ((730, 1090, 2440), (530, 1840, 2480), (390, 1990, 2550), (570, 840, 2410), (440, 1020, 2240), (640, 1190, 2390))


def voice(cues: Cues, seed: int) -> np.ndarray:
    """A sound like a voice under the words, true quiet between them: a pulse train through moving resonances."""
    rng = np.random.default_rng(seed)
    n = round(cues.seconds * RATE)
    said = np.zeros(n)
    phase = 0.0
    for i, word in enumerate(cues.words):
        a, b = round(word["t0"] * RATE), round(word["t1"] * RATE)
        size = b - a
        s = np.arange(size) / RATE
        ends = word["w"][-1] in ".?!"
        first = 124 + 9 * math.sin(i * 0.9) + rng.uniform(-5, 5)
        pitch = np.linspace(first, first * (0.86 if ends and word["w"][-1] == "." else 1.06), size) + 1.5 * np.sin(33 * s)
        turns = phase + np.cumsum(pitch) / RATE
        phase = float(turns[-1] % 1)
        pulses = np.exp(-7 * (turns % 1)) - 0.14 + rng.normal(0, 0.02, size)
        out = np.zeros(size)
        parts = syllables(word["w"])
        edges = np.linspace(0, size, parts + 1)
        for k in range(parts):
            vowel = VOWELS[(zlib.crc32(word["w"].lower().encode()) + k * 5) % len(VOWELS)]
            sound = np.zeros(size)
            for hz, width, loud in zip(vowel, (80, 110, 160), (1.0, 0.55, 0.28)):
                r = math.exp(-math.pi * width / RATE)
                sound += loud * lfilter([1 - r], [1, -2 * r * math.cos(2 * math.pi * hz / RATE), r * r], pulses)
            middle, half = (edges[k] + edges[k + 1]) / 2, (edges[1] - edges[0]) * 0.72
            shape = np.clip(1 - np.abs(np.arange(size) - middle) / half, 0, 1)
            shaped = sound * np.sin(shape * math.pi / 2) ** 1.4
            out += shaped / (np.abs(shaped).max() + 1e-9)
        fade = min(size // 3, round(0.03 * RATE))
        soft = 0.5 - 0.5 * np.cos(np.linspace(0, math.pi, fade))
        out[:fade] *= soft
        out[-fade:] *= soft[::-1]
        said[a:b] += out / np.abs(out).max() * rng.uniform(0.7, 1.0)
    room = lfilter([0.35], [1, -0.65], rng.normal(0, 1, n))
    return (said / np.abs(said).max() * 0.352 + room / room.std() * 0.001).astype(np.float32)


# ---------------------------------------------------------------- small tools for pictures


@lru_cache(maxsize=64)
def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(fonts.BOLD if bold else fonts.REGULAR), size)


def ramp(x, a: float, b: float):
    """0 before a, 1 after b, a soft step between."""
    k = np.clip((x - a) / (b - a), 0, 1)
    return k * k * (3 - 2 * k)


def ease(x: float, a: float, b: float) -> float:
    return float(ramp(x, a, b))


def mix(a, b, k):
    return a + (b - a) * k


def rgb(code: str) -> tuple[int, int, int]:
    return int(code[0:2], 16), int(code[2:4], 16), int(code[4:6], 16)


def linear(code: str) -> np.ndarray:
    """A colour code as light, shaped to spread over many points."""
    return ((np.array(rgb(code), np.float32) / 255) ** 2.2).reshape(3, 1)


GRID = np.random.default_rng(5).random((256, 256), np.float32)


def noise(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Smooth random hills between 0 and 1, one per unit."""
    xi, yi = np.floor(x), np.floor(y)
    u, v = x - xi, y - yi
    u, v = u * u * (3 - 2 * u), v * v * (3 - 2 * v)
    i, j = xi.astype(np.int32) & 255, yi.astype(np.int32) & 255
    i1, j1 = (i + 1) & 255, (j + 1) & 255
    top = GRID[j, i] * (1 - u) + GRID[j, i1] * u
    return top * (1 - v) + (GRID[j1, i] * (1 - u) + GRID[j1, i1] * u) * v


def hills(x: np.ndarray, y: np.ndarray, octaves: int = 5) -> np.ndarray:
    """Noise on noise, between 0 and 1: ground, clouds, stains."""
    total, loud, whole = np.zeros(np.broadcast(x, y).shape, np.float32), 1.0, 0.0
    for k in range(octaves):
        total += loud * noise(x * 2**k + 17.3 * k, y * 2**k + 9.1 * k)
        whole += loud
        loud *= 0.5
    return total / whole


def picture(light: np.ndarray) -> Image.Image:
    """Values between 0 and 1, rows by columns by three, as an image."""
    return Image.fromarray((np.clip(light, 0, 1) * 255 + 0.5).astype(np.uint8))


def upright(stops: Sequence[tuple[float, str]], size: tuple[int, int]) -> Image.Image:
    """A gradient from top to bottom."""
    y = np.linspace(0, 1, size[1])
    at = [s[0] for s in stops]
    rows = np.stack([np.interp(y, at, [rgb(s[1])[c] for s in stops]) for c in range(3)], -1) / 255
    return picture(np.repeat(rows[:, None], size[0], 1))


class Pad:
    """Drawing in frame pixels on a sheet that is really larger, so that every edge is smooth."""

    def __init__(self, size: tuple[int, int] = (W, H), ground="ffffff", fine: int = 2, zoom: float = 1.0, at=(0.0, 0.0)):
        self.size, self.fine, self.k, self.at = size, fine, fine * zoom, at
        full = (size[0] * fine, size[1] * fine)
        drawn = isinstance(ground, Image.Image)
        self.im: Image.Image = ground.resize(full, Image.Resampling.BICUBIC) if drawn else Image.new("RGB", full, rgb(ground))
        self.d = ImageDraw.Draw(self.im, "RGBA")

    def xy(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.at[0]) * self.k, (y - self.at[1]) * self.k

    def ink(self, code: str, alpha: float = 1.0) -> tuple[int, int, int, int]:
        return (*rgb(code), round(255 * min(1.0, max(0.0, alpha))))

    def box(self, x, y, w, h, code: str, r: float = 0, alpha: float = 1.0, line: str = "", wide: float = 1.0) -> None:
        a, b = self.xy(x, y), self.xy(x + w, y + h)
        edge: dict[str, Any] = {"outline": self.ink(line), "width": max(1, round(wide * self.k))} if line else {}
        fill = self.ink(code, alpha) if code else None
        self.d.rounded_rectangle((a[0], a[1], b[0] - 1, b[1] - 1), r * self.k, fill=fill, **edge)

    def shadow(self, x, y, w, h, r: float = 8, soft: float = 10, dark: float = 0.25, down: float = 5) -> None:
        a = self.xy(x, y + down)
        m = round(soft * self.k * 2)
        size = (round(w * self.k) + 2 * m, round(h * self.k) + 2 * m)
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((m, m, size[0] - m, size[1] - m), r * self.k, fill=round(255 * dark))
        mask = mask.reduce(4).filter(ImageFilter.GaussianBlur(soft * self.k / 4)).resize(size, Image.Resampling.BILINEAR)
        self.im.paste((12, 16, 28), (round(a[0]) - m, round(a[1]) - m), mask)

    def text(self, x, y, words: str, size: float, code: str = "1f2733", bold=False, anchor="lm", alpha: float = 1.0) -> None:
        self.d.text(self.xy(x, y), words, self.ink(code, alpha), font(round(size * self.k), bold), anchor=anchor)

    def line(self, points, code: str, wide: float = 1.0, alpha: float = 1.0) -> None:
        self.d.line([self.xy(*p) for p in points], self.ink(code, alpha), max(1, round(wide * self.k)), joint="curve")

    def area(self, points, code: str, alpha: float = 1.0) -> None:
        self.d.polygon([self.xy(*p) for p in points], self.ink(code, alpha))

    def disc(self, x, y, r, code: str, alpha: float = 1.0, ry: float | None = None) -> None:
        a, b = self.xy(x - r, y - (r if ry is None else ry)), self.xy(x + r, y + (r if ry is None else ry))
        self.d.ellipse((*a, *b), self.ink(code, alpha))

    def paste(self, im: Image.Image, x, y, w, h, r: float = 0) -> None:
        size = (round(w * self.k), round(h * self.k))
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), r * self.k, fill=255)
        a = self.xy(x, y)
        self.im.paste(im.convert("RGB").resize(size, Image.Resampling.LANCZOS), (round(a[0]), round(a[1])), mask)

    def done(self) -> Image.Image:
        return self.im.reduce(self.fine)


@lru_cache(maxsize=1)
def pointer() -> Image.Image:
    """The mouse pointer with a soft shadow."""
    k = 4
    shape = [(4, 3), (4, 25), (9.4, 20), (13, 28.4), (16.8, 26.8), (13.2, 18.6), (20.4, 18.2)]
    mask = Image.new("L", (32 * k, 40 * k), 0)
    ImageDraw.Draw(mask).polygon([(x * k + 5, y * k + 9) for x, y in shape], fill=110)
    im = Image.new("RGBA", mask.size, (0, 0, 0, 0))
    im.putalpha(mask.filter(ImageFilter.GaussianBlur(7)))
    d = ImageDraw.Draw(im)
    d.polygon([(x * k, y * k) for x, y in shape], fill=(20, 22, 28, 255))
    d.line([(x * k, y * k) for x, y in [*shape, shape[0], shape[1]]], (255, 255, 255, 255), 6, joint="curve")
    return im.reduce(k)


def with_pointer(im: Image.Image, t: float, path: Sequence[tuple[float, float, float]]) -> Image.Image:
    """The pointer on its way through (second, x, y): it rests, then moves to be there on time."""
    x, y = path[0][1:]
    for when, x1, y1 in path[1:]:
        k = ease(t, when - 0.7, when)
        x, y = mix(x, x1, k), mix(y, y1, k)
    out = im.copy()
    out.paste(pointer(), (round(x) - 4, round(y) - 3), pointer())
    return out


@lru_cache(maxsize=1)
def grain() -> list[Image.Image]:
    rng = np.random.default_rng(11)
    out = []
    for _ in range(5):
        g = gaussian_filter(rng.normal(0, 1, (H, W)), 0.7, mode="wrap")
        out.append(Image.fromarray((g / g.std() * 1.2 + 128.5).astype(np.uint8)).convert("RGB"))
    return out


def held(im: Image.Image, t: float, sway: float = 5.0, zoom: float = 1.0, aim=(0.5, 0.5)) -> Image.Image:
    """A frame out of a larger picture as a hand-held camera sees it: a little sway and grain."""
    k = im.width / W * 0.9524 / zoom
    room_x, room_y = im.width - W * k, im.height - H * k
    x = room_x * aim[0] + sway * (math.sin(t * 0.83) + 0.55 * math.sin(t * 2.1 + 1) + 0.2 * math.sin(t * 5.3))
    y = room_y * aim[1] + sway * 0.7 * (math.sin(t * 0.71 + 2) + 0.5 * math.sin(t * 2.6) + 0.25 * math.sin(t * 6.1 + 1))
    roll = 0.0006 * sway * math.sin(t * 0.57 + 0.6)
    x, y = min(max(x, 3), room_x - 3), min(max(y, 3), room_y - 3)
    move = (k, -k * roll, x + k * roll * H / 2, k * roll, k, y - k * roll * W / 2)
    out = im.transform((W, H), Image.Transform.AFFINE, move, Image.Resampling.BILINEAR)
    return ImageChops.add(out, grain()[round(t * DRAWN_FPS) % 5], 1, -128)


def between(images: Sequence[Image.Image], k: float) -> Image.Image:
    """The picture at place k (a fraction counts) in a row of pictures, two neighbours blended."""
    k = min(max(k, 0.0), len(images) - 1.0)
    i = min(int(k), len(images) - 2) if len(images) > 1 else 0
    return images[i] if k - i < 0.02 or len(images) == 1 else Image.blend(images[i], images[i + 1], k - i)


# ---------------------------------------------------------------- things in light: a small renderer for the products
# Points are arrays of three rows (x, y up, z towards the camera). A solid is a function that gives the distance to it.


def length(*parts: np.ndarray) -> np.ndarray:
    total = parts[0] * parts[0]
    for p in parts[1:]:
        total = total + p * p
    return np.sqrt(total)


def slab(p, half: Colour, r: float) -> np.ndarray:
    """A box with round edges around the middle."""
    x, y, z = np.abs(p[0]) - half[0] + r, np.abs(p[1]) - half[1] + r, np.abs(p[2]) - half[2] + r
    inside = np.minimum(np.maximum(np.maximum(x, y), z), 0)
    return length(np.maximum(x, 0), np.maximum(y, 0), np.maximum(z, 0)) + inside - r


def tube(p, r, half: float, edge: float) -> np.ndarray:
    """An upright cylinder with a round edge."""
    a, y = length(p[0], p[2]) - r + edge, np.abs(p[1]) - half + edge
    return length(np.maximum(a, 0), np.maximum(y, 0)) + np.minimum(np.maximum(a, y), 0) - edge


def ring(p, r: float, thick: float) -> np.ndarray:
    return length(length(p[0], p[2]) - r, p[1]) - thick


def melt(a: np.ndarray, b: np.ndarray, k: float) -> np.ndarray:
    """Two solids joined with a soft fillet."""
    h = np.maximum(k - np.abs(a - b), 0) / k
    return np.minimum(a, b) - h * h * k / 4


def moved(p, to: Colour, turn: float = 0.0, tip: float = 0.0) -> Point:
    """The points as a solid sees them that stands at ``to``, turned in the picture plane, then about its own height."""
    x, y, z = p[0] - to[0], p[1] - to[1], p[2] - to[2]
    if turn:
        c, s = math.cos(turn), math.sin(turn)
        x, y = c * x + s * y, c * y - s * x
    if tip:
        c, s = math.cos(tip), math.sin(tip)
        x, z = c * x + s * z, c * z - s * x
    return x, y, z


@dataclass(frozen=True)
class Solid:
    """Something with a surface: distance, colour (or a function of the point), how much it mirrors, own light."""

    far: Callable[[np.ndarray], np.ndarray]
    colour: np.ndarray | Callable[[np.ndarray], np.ndarray]
    mirror: float = 0.05
    gloss: float = 40.0
    glow: float = 0.0


@dataclass(frozen=True)
class Lamp:
    """A small light: place, the way it shines, light, how narrow."""

    at: Colour
    to: Colour
    light: np.ndarray
    narrow: float = 1.0


@dataclass(frozen=True)
class Scene:
    solids: tuple[Solid, ...]
    ground: Callable[[np.ndarray, np.ndarray], np.ndarray]
    behind: Callable[[np.ndarray], np.ndarray]
    middle: Colour
    reach: float  # every solid lies inside this ball
    sun: Colour = (-0.55, 0.75, 0.45)
    sunlight: Colour = (2.6, 2.35, 2.0)
    sky: Colour = (0.42, 0.48, 0.58)
    bounce: Colour = (0.22, 0.17, 0.13)
    shiny: float = 0.12  # how much the ground mirrors
    window: float = 3.0  # brightness of the window that shiny things mirror
    lamps: tuple[Lamp, ...] = ()
    fade: tuple[float, float] = (7.0, 16.0)  # the ground runs out of focus into what is behind


@dataclass(frozen=True)
class Camera:
    eye: Colour
    to: Colour
    wide: float = 0.62  # half the picture's width at distance 1
    size: tuple[int, int] = BIG

    def axes(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        ahead = np.array(self.to, np.float32) - np.array(self.eye, np.float32)
        ahead /= np.linalg.norm(ahead)
        right = np.cross(ahead, np.array([0, 1, 0], np.float32))
        right /= np.linalg.norm(right)
        return right, np.cross(right, ahead), ahead

    def rays(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        right, up, ahead = self.axes()
        u = (x / self.size[0] * 2 - 1) * self.wide
        v = (self.size[1] - y * 2) / self.size[0] * self.wide
        d = right[:, None] * u + up[:, None] * v + ahead[:, None]
        return (d / length(d[0], d[1], d[2])).astype(np.float32)

    def spot(self, p: Colour) -> tuple[float, float]:
        """Where a point lies in the picture."""
        right, up, ahead = self.axes()
        d = np.array(p, np.float32) - np.array(self.eye, np.float32)
        z = float(d @ ahead)
        return (
            (float(d @ right) / z / self.wide + 1) * self.size[0] / 2,
            self.size[1] / 2 - float(d @ up) / z / self.wide * self.size[0] / 2,
        )


def unit(v: Colour) -> np.ndarray:
    a = np.array(v, np.float32)
    return (a / np.linalg.norm(a)).reshape(3, 1)


def ball(scene: Scene, start: np.ndarray, way: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Where rays enter and leave the ball around all solids (leave < enter: they miss it)."""
    o = start - np.array(scene.middle, np.float32).reshape(3, 1)
    b = (o * way).sum(0)
    root = b * b - (o * o).sum(0) + scene.reach**2
    r = np.sqrt(np.maximum(root, 0))
    return np.where(root > 0, np.maximum(-b - r, 0), 1.0), np.where(root > 0, -b + r, 0.0)


def nearest(scene: Scene, p: np.ndarray) -> np.ndarray:
    d = scene.solids[0].far(p)
    for s in scene.solids[1:]:
        d = np.minimum(d, s.far(p))
    return d


def march(scene: Scene, start: np.ndarray, way: np.ndarray) -> np.ndarray:
    """How far each ray goes until it meets a solid; infinity when it never does."""
    t, end = ball(scene, start, way)
    out = np.full(t.shape, np.inf, np.float32)
    live = np.flatnonzero(end > t)
    t, end, o, w = t[live], end[live], start[:, live] if start.shape[1] > 1 else start, way[:, live]
    for _ in range(70):
        if not live.size:
            break
        d = nearest(scene, o + w * t)
        hit = d < 0.0012 * t + 0.0002
        out[live[hit]] = t[hit]
        t = t + d * 0.92
        go = ~hit & (t < end)
        live, t, end, w = live[go], t[go], end[go], w[:, go]
        o = o[:, go] if o.shape[1] > 1 else o
    return out


def lit(scene: Scene, p: np.ndarray, way: np.ndarray, soft: float, far: np.ndarray | None = None) -> np.ndarray:
    """How much of a light reaches the points: 1 open, 0 in full shadow, soft at the edges."""
    t, end = ball(scene, p, way)
    end = end if far is None else np.minimum(end, far)
    out = np.ones(t.shape, np.float32)
    live = np.flatnonzero(end > t)
    o, w = p[:, live], np.broadcast_to(way, p.shape)[:, live]
    t, end = np.maximum(t[live], 0.012), end[live]
    for _ in range(26):
        if not live.size:
            break
        d = nearest(scene, o + w * t)
        out[live] = np.minimum(out[live], np.clip(0.5 + soft * d / t / 2, 0, 1))
        t = t + np.clip(d, 0.03, 0.4)
        go = (t < end) & (d > -0.05) & (out[live] > 0.01)
        live, t, end, o, w = live[go], t[go], end[go], o[:, go], w[:, go]
    return out * out * (3 - 2 * out)


def mirrored(scene: Scene, way: np.ndarray) -> np.ndarray:
    """What a shiny surface mirrors: a soft room with one tall window and a strip of light."""
    x, y, z = way
    base = np.array(scene.sky, np.float32).reshape(3, 1) * (0.35 + 0.5 * ramp(y, -0.1, 0.9))
    base = np.where(y < 0, np.array(scene.bounce, np.float32).reshape(3, 1) * 0.8, base)
    pane = ramp(x, -0.92, -0.86) * (1 - ramp(x, -0.52, -0.44)) * ramp(y, -0.02, 0.06) * (1 - ramp(y, 0.72, 0.82))
    strip = ramp(x, 0.74, 0.8) * (1 - ramp(x, 0.88, 0.94)) * ramp(y, -0.1, 0.1) * (1 - ramp(y, 0.6, 0.8))
    return base + scene.window * (pane + 0.4 * strip) * (0.55 + 0.45 * ramp(z, -0.4, 0.4))


def light_on(scene: Scene, p, n, way, colour, mirror: float, gloss: float) -> np.ndarray:
    """The light that surface points send to the eye."""
    sun = unit(scene.sun)
    reach = [np.clip(nearest(scene, p + n * h) / h, 0, 1) for h in (0.05, 0.16, 0.42)]
    open_ = np.clip(0.18 + 0.82 * (reach[0] * reach[1] * reach[2]) ** 0.6, 0, 1)
    up = 0.5 + 0.5 * n[1]
    soft = mix(np.array(scene.bounce, np.float32).reshape(3, 1), np.array(scene.sky, np.float32).reshape(3, 1), up) * open_
    facing = np.clip((n * sun).sum(0), 0, 1)
    shade = np.zeros(facing.shape, np.float32)
    front = facing > 0
    if max(scene.sunlight) > 0.02 and front.any():
        shade[front] = lit(scene, (p + n * 0.006)[:, front], sun, 5.0)
    half = sun - way
    half = half / length(half[0], half[1], half[2])
    spark = np.clip((n * half).sum(0), 0, 1) ** gloss * (0.02 + mirror) * 5
    out = colour * soft + np.array(scene.sunlight, np.float32).reshape(3, 1) * facing * shade * (colour + spark)
    for lamp in scene.lamps:
        to = np.array(lamp.at, np.float32).reshape(3, 1) - p
        far = length(to[0], to[1], to[2])
        to = to / far
        cone = np.clip(-(to * unit(lamp.to)).sum(0), 0, 1) ** lamp.narrow
        amount = np.clip((n * to).sum(0), 0, 1) * cone / (0.25 + far * far)
        some = amount > 0.002
        if some.any():
            amount[some] *= lit(scene, (p + n * 0.006)[:, some], to[:, some], 4.0, far[some] - 0.14)
        out = out + lamp.light * amount * colour
    back = way - 2 * (way * n).sum(0) * n
    edge = (1 - np.clip(-(way * n).sum(0), 0, 1)) ** 5
    return out + mirrored(scene, back) * (mirror + (1 - mirror) * 0.35 * edge) * open_ * (
        0.5 + 0.5 * colour if mirror > 0.4 else 1
    )


def solid_light(scene: Scene, p: np.ndarray, way: np.ndarray) -> np.ndarray:
    """The light from points that lie on solids."""
    e = 0.0012
    n = np.zeros_like(p)
    for sx, sy, sz in ((1, -1, -1), (-1, -1, 1), (-1, 1, -1), (1, 1, 1)):
        k = np.array([sx, sy, sz], np.float32).reshape(3, 1)
        n += k * nearest(scene, p + k * e)
    n /= length(n[0], n[1], n[2]) + 1e-9
    which = np.argmin(np.stack([s.far(p) for s in scene.solids]), 0)
    out = np.zeros_like(p)
    for i, s in enumerate(scene.solids):
        m = which == i
        if m.any():
            colour: Any = s.colour(p[:, m]) if callable(s.colour) else np.broadcast_to(s.colour, (3, int(m.sum())))
            out[:, m] = light_on(scene, p[:, m], n[:, m], way[:, m], colour, s.mirror, s.gloss) + s.glow * colour
    return out


def ground_light(scene: Scene, cam: Camera, step: int = 3) -> np.ndarray:
    """The light on the ground (three rows to multiply its colour with, three to add), one point for every few pixels:
    shadows and mirror pictures on the ground are soft, so this is enough."""
    w, h = cam.size
    y, x = np.mgrid[0 : h + step : step, 0 : w + step : step].astype(np.float32)
    way = cam.rays(x.ravel(), y.ravel())
    out = np.zeros((6, way.shape[1]), np.float32)
    down = np.flatnonzero(way[1] < -1e-3)
    far = -cam.eye[1] / way[1, down]
    down, far = down[far < scene.fade[1] * 1.3], far[far < scene.fade[1] * 1.3]
    d = way[:, down]
    p = np.array(cam.eye, np.float32).reshape(3, 1) + d * far
    p[1] = 0
    up = np.zeros_like(p)
    up[1] = 1
    add = light_on(scene, p, up, d, np.zeros((3, 1), np.float32), 0.0, 60)
    times = light_on(scene, p, up, d, np.ones((3, 1), np.float32), 0.0, 60) - add
    back = d * np.array([1, -1, 1], np.float32).reshape(3, 1)
    seen = march(scene, p, back)
    hit = np.isfinite(seen)
    if hit.any():
        k = scene.shiny * np.exp(-seen[hit] * 0.9)
        times[:, hit] *= 1 - k
        add[:, hit] = add[:, hit] * (1 - k) + solid_light(scene, p[:, hit] + back[:, hit] * seen[hit], back[:, hit]) * k
    out[:3, down], out[3:, down] = times, add
    return out.reshape(6, *x.shape)


def trace(scene: Scene, cam: Camera, floor_light: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """The colour at places in the picture, ready for the screen."""
    eye, way = np.array(cam.eye, np.float32).reshape(3, 1), cam.rays(x, y)
    t = march(scene, eye, way)
    floor = np.where(way[1] < -1e-4, -eye[1] / np.minimum(way[1], -1e-4), np.inf)
    out = scene.behind(way)
    on = np.isfinite(t) & (t < floor)
    down = np.flatnonzero(~on & (floor < scene.fade[1]))
    if down.size:
        p = eye + way[:, down] * floor[down]
        step = cam.size[0] / (floor_light.shape[2] - 1)
        at = np.stack([y[down], x[down]]) / step
        light = np.stack([map_coordinates(row, at, order=1, mode="nearest") for row in floor_light])
        colour = scene.ground(p[0], p[2]) * light[:3] + light[3:]
        out[:, down] = mix(colour, out[:, down], ramp(floor[down], *scene.fade))
    if on.any():
        out[:, on] = solid_light(scene, eye + way[:, on] * t[on], way[:, on])
    v = np.maximum(out, 0)
    return np.clip(v * (2.51 * v + 0.03) / (v * (2.43 * v + 0.59) + 0.14), 0, 1) ** (1 / 2.2)


def render(scene: Scene, cam: Camera) -> Image.Image:
    """The scene as a picture: one ray for each pixel, four more where there is an edge."""
    w, h = cam.size
    floor = ground_light(scene, cam)
    strips = []
    for top in range(0, h, 200):
        y, x = np.mgrid[top : min(top + 200, h), 0:w].reshape(2, -1).astype(np.float32)
        strips.append(trace(scene, cam, floor, x + 0.5, y + 0.5).T.reshape(-1, w, 3))
    im = np.concatenate(strips)
    grey = im.mean(-1)
    ys, xs = np.nonzero(maximum_filter(grey, 3) - minimum_filter(grey, 3) > 0.07)
    if len(ys):
        total = im[ys, xs].T.copy()
        for ox, oy in ((0.13, 0.38), (0.63, 0.13), (0.38, 0.87), (0.87, 0.63)):
            total += trace(scene, cam, floor, xs + np.float32(ox), ys + np.float32(oy))
        im[ys, xs] = total.T / 5
    bright = np.clip(im - 0.82, 0, 1)[::4, ::4]
    glow = np.stack([gaussian_filter(bright[..., c], 9 * w / BIG[0]) for c in range(3)], -1)
    im += glow.repeat(4, 0).repeat(4, 1)[:h, :w] * 0.9
    y, x = np.ogrid[-1 : 1 : h * 1j, -1 : 1 : w * 1j]
    out = picture(im * (1 - 0.2 * np.clip(x * x + y * y - 0.35, 0, 2))[..., None])
    return out if out.size == BIG else out.resize(BIG, Image.Resampling.BICUBIC)


def wall(top: str, low: str, spots: Sequence[tuple[float, float, float, str, float]] = ()) -> Callable[[np.ndarray], np.ndarray]:
    """An unsharp room behind the subject: a gradient with round spots of light (x, y, size, colour, strength)."""

    def behind(way: np.ndarray) -> np.ndarray:
        z = np.maximum(-way[2], 0.2)
        u, v = way[0] / z, way[1] / z
        out = mix(linear(low), linear(top), ramp(v, -0.45, 0.55)) * (1.05 - 0.35 * ramp(np.abs(u + 0.25), 0.0, 1.1))
        for x, y, r, code, k in spots:
            d = length(u - x, v - y)
            out = out + linear(code) * k * (1 - ramp(d, r * 0.72, r)) * (0.75 + 0.25 * ramp(d, 0, r))
        return out.astype(np.float32)

    return behind


def wood(dark: str, light: str, plank: float = 1.15) -> Callable[[np.ndarray, np.ndarray], np.ndarray]:
    def ground(x: np.ndarray, z: np.ndarray) -> np.ndarray:
        board = np.floor(z / plank)
        shift = board * 7.7
        vein = hills(x * 0.55 + shift, z * 7 + shift, 4)
        lines = 0.5 + 0.5 * np.sin((vein * 5 + z * 2.2 + shift) * 6.3)
        k = np.clip(0.55 * vein + 0.3 * lines + 0.22 * noise(shift + 0.5, board * 3.1 + 0.5) - 0.02, 0, 1)
        seam = np.abs(z / plank - np.round(z / plank)) * plank
        return mix(linear(dark), linear(light), k) * (0.35 + 0.65 * ramp(seam, 0.004, 0.022))

    return ground


def stone(x: np.ndarray, z: np.ndarray) -> np.ndarray:
    """A floor of large grey stone tiles."""
    u, v = x * 0.8 + z * 0.35, z * 0.8 - x * 0.35
    i, j = np.floor(u / 1.6), np.floor(v / 1.6)
    joint = np.minimum(np.abs(u / 1.6 - np.round(u / 1.6)), np.abs(v / 1.6 - np.round(v / 1.6))) * 1.6
    k = 0.55 * hills(u * 1.6 + i * 9, v * 1.6 + j * 5) + 0.25 * noise(u * 38, v * 38) + 0.35 * noise(i * 3.3 + 0.5, j * 5.7 + 0.5)
    return mix(linear("5d6670"), linear("d3cfc6"), np.clip(k, 0, 1)) * (0.3 + 0.7 * ramp(joint, 0.012, 0.04))


# ---------------------------------------------------------------- the lamp

LAMP_RED, BRASS = linear("e8502a"), linear("b98235")


def lamp_parts(open_: float, glow: float = 0.0) -> tuple[Solid, ...]:
    """The lamp, folded flat at 0 and standing at 1."""
    a1 = math.radians(104) * open_
    a2 = math.pi - math.radians(190) * open_
    foot = (-1.35, 0.135, 0.0)
    top = (foot[0] + 2.75 * math.cos(a1), foot[1] + 2.75 * math.sin(a1), 0.0)

    def arm(p):
        x, y, z = moved(p, foot, a1)
        return slab((x - 1.375, y, z + 0.27), (1.42, 0.05, 0.19), 0.04)

    def head(p):
        x, y, z = moved(p, top, a2)
        return slab((x - 1.27, y, z - 0.17), (1.33, 0.05, 0.23), 0.04)

    def strip(p):
        x, y, z = moved(p, top, a2)
        return slab((x - 1.32, y + 0.042, z - 0.17), (1.2, 0.014, 0.17), 0.01)

    def pins(p):
        a, b = moved(p, foot), moved(p, top)
        return np.minimum(
            tube((a[0], a[2] + 0.03, a[1]), 0.07 + 0.006 * np.cos(a[2] * 90), 0.46, 0.015),
            tube((b[0], b[2] + 0.03, b[1]), 0.07, 0.45, 0.015),
        )

    def cheeks(p):
        q = moved(p, (foot[0], 0.1, 0))
        return slab((q[0], q[1], np.abs(q[2] + 0.03) - 0.46), (0.13, 0.11, 0.04), 0.03)

    return (
        Solid(lambda p: slab(moved(p, (0, 0.045, 0)), (1.55, 0.045, 0.6), 0.04), linear("d8d2c6"), 0.05, 50),
        Solid(arm, LAMP_RED, 0.07, 60),
        Solid(head, LAMP_RED, 0.07, 60),
        Solid(strip, linear("fff1cf"), 0.03, 20, glow),
        Solid(pins, BRASS, 0.7, 120),
        Solid(cheeks, linear("e9e4da"), 0.05, 50),
    )


def desk_things() -> tuple[Solid, ...]:
    """An open book, a cup and a pencil: something for the light to fall on."""

    def page(p: np.ndarray) -> np.ndarray:
        q = moved(p, (1.0, 0.1, 1.15), 0, -0.22)
        x = np.abs(q[0])
        y = q[1] - 0.07 * np.sin(np.clip(x / 0.95, 0, 1) * math.pi) + 0.05 * x
        return slab((q[0], y, q[2]), (0.95, 0.05, 0.62), 0.015) * 0.85

    def print_(p: np.ndarray) -> np.ndarray:
        q = moved(p, (1.0, 0.1, 1.15), 0, -0.22)
        x, z = np.abs(q[0]), q[2]
        row = np.abs(z * 11 - np.round(z * 11))
        words = noise(q[0] * 24, np.round(z * 11) * 3.7 + 0.5)
        ink = (row < 0.2) & (words > 0.3) & (x > 0.12) & (x < 0.82) & (np.abs(z) < 0.5) & (p[1] > 0.1)
        return np.where(ink, linear("4a4440"), linear("f7efdd")) * (0.55 + 0.45 * ramp(x, 0.0, 0.1))

    def cup(p: np.ndarray) -> np.ndarray:
        q = moved(p, (2.35, 0.42, -0.35))
        body = np.maximum(tube(q, 0.36, 0.42, 0.05), -tube(moved(q, (0, 0.12, 0)), 0.31, 0.42, 0.05))
        r = moved(q, (0.4, 0.0, 0))
        return np.minimum(body, np.maximum(length(length(r[0], r[1]) - 0.21, r[2]) - 0.05, 0.34 - length(q[0], q[2])))

    def pencil(p: np.ndarray) -> np.ndarray:
        q = moved(p, (-0.75, 0.05, 1.35), 0, 0.5)
        return slab(q, (0.75, 0.042, 0.042), 0.02)

    return (
        Solid(page, print_, 0.02, 20),
        Solid(cup, linear("2f7f86"), 0.08, 90),
        Solid(pencil, lambda p: np.where(moved(p, (-0.75, 0.05, 1.35), 0, 0.5)[0] > 0.6, linear("30302e"), linear("f0b429"))),
    )


CUP = desk_things()[1]
LIFTS, HINGES = 16, 10


def lamp_stills() -> Stills:
    day = wall("5f8f94", "20464d", [(-0.5, 0.25, 0.09, "ffe2a8", 0.5), (0.42, 0.33, 0.12, "9fd8d4", 0.35)])
    desk = wood("4a2c1b", "b9804e")
    soft = (1.7, 1.52, 1.25)
    plain = Scene((*lamp_parts(0), CUP), desk, day, (0.4, 1.3, 0), 2.8, sunlight=soft, window=2.2)
    low = Camera((1.1, 1.9, 4.4), (0.5, 0.18, 0.1), 0.56)
    wide = Camera((1.7, 1.9, 6.6), (0.35, 1.5, 0), 0.54)
    night = wall(
        "182448",
        "0b1022",
        [(0.3, 0.1, 0.05, "ffb45e", 0.5), (0.42, 0.16, 0.035, "ff8a5e", 0.45), (0.2, 0.05, 0.03, "8fb7ff", 0.4)],
    )
    warm = linear("ffc98a")
    room = Camera((1.9, 1.55, 6.4), (0.45, 1.38, 0.2), 0.53)
    near = Camera((-0.35, 1.0, 1.7), (-1.2, 0.3, 0), 0.52)

    def dark(power: float) -> Scene:
        lamps = tuple(Lamp((x, 2.62 - 0.17 * (x + 2), 0.17), (0, -1, 0.15), warm * power * 3.6, 0.9) for x in (-1.5, -0.7, 0.1))
        return replace(
            plain, solids=lamp_parts(1, 0.25 + 4 * power**0.5 if power else 0) + desk_things(), behind=night, reach=3.2,
            middle=(0.3, 1.2, 0.3), sunlight=(0.02, 0.03, 0.06), sky=(0.035, 0.05, 0.1), bounce=(0.02, 0.018, 0.02), window=0.25,
            lamps=lamps if power else (),
        )  # fmt: skip

    def pose(k: float, cam: Camera) -> Image.Image:
        return render(replace(plain, solids=(*lamp_parts(k), CUP)), cam)

    out: Stills = {f"dark{i}": lambda p=p: render(dark(p), room) for i, p in enumerate((0.0, 2.4))}
    out["flat"] = lambda: render(replace(plain, middle=(0.4, 0.3, 0), reach=2.4), low)
    out["open"] = lambda: pose(1, wide)
    for i in range(LIFTS):
        out[f"lift{i}"] = lambda i=i: pose(i / (LIFTS - 1), replace(wide, size=QUICK))
    for i in range(HINGES):
        out[f"hinge{i}"] = lambda i=i: pose(0.12 + 0.5 * i / (HINGES - 1), replace(near, size=QUICK))
    return out


def lamp_views(cues: Cues, still: dict[str, Image.Image]) -> dict[str, Draw]:
    poses = [still[f"lift{i}"] for i in range(LIFTS)]
    hinge = [still[f"hinge{i}"] for i in range(HINGES)]
    lights = [still["dark0"], Image.blend(still["dark0"], still["dark1"], 0.55), still["dark1"]]
    lift, dark_at, low_at, high_at = (cues.at[k] for k in ("lift", "dark", "low", "high"))
    turn = cues.start("folded")

    def there_and_back(t: float, slow: float) -> Image.Image:
        return hinge[round((0.5 - 0.5 * math.cos(t / slow * 2 * math.pi)) * (HINGES - 1))]

    def unfold(t: float) -> Image.Image:
        k = ease(t, lift, lift + 2.1) - 0.16 * ease(t, lift + 5.2, lift + 6.0) + 0.16 * ease(t, lift + 6.4, lift + 7.4)
        return held(still["open"] if k > 0.995 else poses[round(k * (LIFTS - 1))], t, 2.5, 1.0 + 0.01 * ease(t, lift, lift + 6))

    def dark_room(t: float) -> Image.Image:
        if t < dark_at:
            return held(still["open"], t, 2.5)
        k = 1 * (t >= low_at) + ease(t, high_at, high_at + 0.5)
        return held(between(lights, k), t, 2.5)

    return {
        "folded": lambda t: held(still["flat"], t, 3.5, 1.0 + 0.05 * ease(t, turn, turn + 14), (0.5, 0.6)),
        "unfold": unfold,
        "dark": dark_room,
        "hinge": lambda t: held(there_and_back(t, 4.0), t, 3),
        "after": lambda t: held(still["open"], t, 3.5, 1.05, (0.3, 0.3)),
        "clip": lambda t: held(there_and_back(t + 0.8, 5.0), t + 40, 2, 1.12, (0.35, 0.6)),
    }


# ---------------------------------------------------------------- the bottles

TEAL, STEEL, AMBER = linear("1396a6"), linear("d9dde0"), linear("f28a2e")


def new_bottle(to: Colour, turn: float = 0.0, dent: bool = False, lid: bool = True) -> tuple[Solid, ...]:
    """The new steel bottle; ``to`` is the middle of its body."""

    def local(p):
        return moved(p, to, turn, 0.4)

    def body(p):
        q = local(p)
        wide = 0.19 + 0.18 * (1 - ramp(q[1], 0.6, 1.04))
        d = tube(moved(q, (0, 0.2, 0)), wide, 1.15, 0.06)
        if dent:
            d = -melt(-d, length(q[0] - 0.5, q[1] + 0.6, q[2] - 0.22) - 0.31, 0.06)
        return d * 0.85

    def paint(p):
        q = local(p)
        speck = 0.9 + 0.2 * noise(q[0] * 60 + q[2] * 40, q[1] * 60)
        return np.where((q[1] < -0.84) | (q[1] > 1.2), STEEL, TEAL * speck)

    def top(p):
        q = moved(local(p), (0, 1.42, 0))
        ribs = 0.27 + 0.007 * np.cos(np.arctan2(q[2], q[0]) * 26)
        r = moved(q, (0, 0.2, 0))
        return np.minimum(tube(q, ribs, 0.17, 0.035), length(length(r[0], r[1]) - 0.17, r[2]) - 0.035)

    parts = (Solid(body, paint, 0.12, 70),)
    return parts + ((Solid(top, linear("23272b"), 0.05, 30),) if lid else ())


def old_bottle(to: Colour, turn: float = 0.0) -> tuple[Solid, ...]:
    """The old plastic one: wide, with rings around it."""

    def body(p):
        q = moved(p, to, turn)
        wide = 0.23 + 0.17 * (1 - ramp(q[1], 0.42, 0.86)) - 0.012 * ramp(np.cos(q[1] * 17), 0.5, 1) * (q[1] < 0.5)
        return tube(moved(q, (0, 0.17, 0)), wide, 0.99, 0.08) * 0.8

    def paint(p):
        q = moved(p, to, turn)
        return AMBER * (0.72 + 0.45 * hills(q[0] * 3, q[1] * 3, 3)) * (0.8 + 0.3 * ramp(q[1], -0.2, 0.0))

    return (
        Solid(body, paint, 0.09, 50),
        Solid(lambda p: tube(moved(moved(p, to, turn), (0, 1.27, 0)), 0.31, 0.15, 0.04), linear("f4f1ea"), 0.04, 30),
    )


BOTTLES_FRONT = Camera((0.5, 2.3, 6.4), (0, 1.33, 0), 0.5)
FALLS, WET = 20, 0.64


def stain(x: np.ndarray, z: np.ndarray) -> np.ndarray:
    """How far a place on the paper is from the drip, with a ragged edge."""
    return length(x - 0.95, (z - 0.05) * 1.05) + 0.34 * (hills(x * 2.6 + 3, z * 2.6 + 8, 4) - 0.5)


def bottle_stills() -> Stills:
    kitchen = wall(
        "b9c4b4",
        "6f6a5c",
        [(-0.5, 0.17, 0.12, "fff2d0", 0.5), (0.44, 0.2, 0.07, "ffc777", 0.6), (0.56, 0.08, 0.05, "8fc4b0", 0.5)],
    )
    calm: dict[str, Any] = {"sky": (0.4, 0.42, 0.44), "sunlight": (1.75, 1.6, 1.35), "window": 2.4}
    table = wood("8a6240", "e0bd8d")

    def paper(wet: float, drop: bool = False) -> Callable[[np.ndarray, np.ndarray], np.ndarray]:
        def ground(x: np.ndarray, z: np.ndarray) -> np.ndarray:
            out = table(x, z)
            for cx in (-0.95, 0.95):
                sheet = (np.abs(x - cx) < 0.84) & (np.abs(z) < 1.05)
                white = linear("efece4") * (0.95 + 0.05 * noise(x * 30, z * 30))
                far = stain(x, z) if cx > 0 else length(x + 0.68, z - 0.42) + 0.63 * (not drop) + 0.57
                if wet:
                    ink = mix(linear("1b56c4"), linear("0c2f86"), ramp(far, wet * 0.72, wet))
                    white = mix(white, ink, 1 - ramp(far, wet - 0.012, wet + 0.012))
                out = np.where(sheet, white, out)
            return out

        return ground

    def rack(p):
        q = moved(p, (0, 1.75, -0.1))
        holes = np.minimum(length(q[0] + 0.95, q[2] - 0.1) - 0.4, length(q[0] - 0.95, q[2] - 0.1) - 0.43)
        board = np.maximum(slab(q, (1.95, 0.07, 0.6), 0.03), -holes)
        return np.minimum(board, slab((np.abs(q[0]) - 1.86, q[1] + 0.87, q[2]), (0.07, 0.88, 0.55), 0.03))

    both = Scene(
        new_bottle((-0.62, 0.95, 0)) + old_bottle((0.72, 0.82, 0.1)), table, kitchen, (0, 1.2, 0), 2.0, **calm
    )  # fmt: skip
    shelf = Solid(rack, lambda p: wood("a87847", "e9c79a", 9)(p[0], p[2] + p[1]), 0.03, 20)
    hung = (shelf, *new_bottle((-0.95, 1.95, 0), math.pi), *old_bottle((0.95, 1.82, 0), math.pi))
    test = Scene(hung, paper(0), kitchen, (0, 1.6, 0), 2.7, **calm)
    hall = wall(
        "a08a78",
        "4a3a34",
        [(-0.42, 0.24, 0.12, "ffe9c8", 0.5), (0.44, 0.22, 0.07, "ffb56a", 0.5), (0.58, 0.3, 0.05, "e98a5a", 0.4)],
    )
    fall = Camera((0.4, 1.0, 5.4), (0.1, 1.3, 0), 0.6)

    def lying(place: Colour, turn: float) -> Scene:
        return Scene(
            new_bottle(place, turn, dent=place[1] < 0.5),
            stone,
            hall,
            place,
            1.75,
            sky=(0.4, 0.44, 0.5),
            sunlight=(1.9, 1.75, 1.5),
            window=2.4,
            shiny=0.2,
        )

    def flight(k: float) -> tuple[Colour, float]:
        """Place and turn of the falling bottle, k seconds after it was let go: down, a bounce, over and still."""
        ground = 0.42
        if k < 0.42:
            return (-0.35, 2.75 - 10.1 * k * k, 0.0), 0.16 + 0.6 * k
        s = k - 0.42
        turn = 0.41 + 1.16 * ease(s, 0, 0.5)
        lean = abs(math.cos(turn)) * 0.95 + abs(math.sin(turn)) * 0.37
        hop = max(0.0, 2.6 * s - 5.2 * s * s) if s < 0.5 else max(0.0, 0.7 * (s - 0.5) - 3.0 * (s - 0.5) ** 2)
        return (-0.35 + 0.7 * ease(s, 0, 0.9), max(lean, ground * 0.88) + hop, 0.0), turn

    lying_down = Scene(
        new_bottle((0.3, 0.37, 0), 1.35, True),
        stone,
        hall,
        (0.3, 0.37, 0),
        1.75,
        sky=(0.4, 0.44, 0.5),
        sunlight=(1.9, 1.75, 1.5),
        window=2.4,
        shiny=0.2,
    )

    def lid(cx: float, r: float, thick: float, shell: str, seal: str) -> tuple[Solid, ...]:
        """A lid upside down, open to the camera, its seal inside."""

        def cap(p):
            q = moved(p, (cx, 0.36, 0), 0.0)
            ribs = r + 0.012 * np.cos(np.arctan2(q[2], q[0]) * 34)
            return np.maximum(tube(q, ribs, 0.36, 0.05), -tube(moved(q, (0, 0.24, 0)), r - 0.13, 0.36, 0.03))

        def rim(p):
            return ring(moved(p, (cx, 0.7, 0)), r - 0.075, thick)

        return Solid(cap, linear(shell), 0.06, 40), Solid(rim, linear(seal), 0.1, 60)

    lids = lid(-0.85, 0.78, 0.13, "2b3036", "ee3d2f") + lid(1.05, 0.72, 0.05, "f4f1ea", "a9a294")
    soaked = replace(test, ground=paper(WET))
    once = replace(test, ground=paper(WET, True))
    out: Stills = {
        "first": lambda: render(both, Camera((0.3, 1.8, 5.2), (0.05, 1.22, 0), 0.56)),
        "result": lambda: render(soaked, Camera((0.55, 1.7, 3.3), (0.35, 0.3, 0.1), 0.5)),
        "dry": lambda: render(soaked, Camera((-1.75, 1.35, 3.2), (-0.8, 0.4, 0.05), 0.46)),
        "once": lambda: render(once, Camera((-1.75, 1.35, 2.5), (-0.95, 0.28, 0.05), 0.42)),
        "dent": lambda: render(lying_down, Camera((1.35, 1.5, 2.6), (0.6, 0.36, 0.1), 0.52)),
        "lids": lambda: render(
            Scene(lids, table, kitchen, (0, 0.4, 0), 2.1, **calm), Camera((0.35, 2.35, 3.3), (0.05, 0.38, 0), 0.52)
        ),
    }
    out["test0"] = lambda: render(test, BOTTLES_FRONT)
    out["test1"] = lambda: render(soaked, BOTTLES_FRONT)
    for i in range(FALLS):
        cam = fall if i in (0, FALLS - 1) else replace(fall, size=QUICK)
        out[f"fall{i}"] = lambda i=i, cam=cam: render(lying(*flight(i / DRAWN_FPS)), cam)
    return out


def bottle_views(cues: Cues, still: dict[str, Image.Image]) -> dict[str, Draw]:
    y, x = np.mgrid[0 : BIG[1], 0 : BIG[0]].reshape(2, -1).astype(np.float32) + 0.5
    way = BOTTLES_FRONT.rays(x, y)
    far = BOTTLES_FRONT.eye[1] / np.maximum(-way[1], 1e-3)
    field_ = stain(BOTTLES_FRONT.eye[0] + way[0] * far, BOTTLES_FRONT.eye[2] + way[2] * far).reshape(BIG[1], BIG[0])
    tests = []  # the stain grows: more and more of the wet picture shows
    for size in np.linspace(0, WET, 14):
        mask = Image.fromarray((255 * (1 - ramp(field_, size - 0.02, size + 0.005))).astype(np.uint8))
        tests.append(Image.composite(still["test1"], still["test0"], mask))
    drops = [still[f"fall{i}"] for i in range(FALLS)]
    leak, drop = cues.at["wait"], cues.at["drop"]
    tip = BOTTLES_FRONT.spot((0.95, 0.4, 0.0))
    foot = BOTTLES_FRONT.spot((0.95, 0.0, 0.05))

    def testing(t: float) -> Image.Image:
        im = between(tests, 1.0 * max(0.0, t - leak) ** 0.8).copy()
        since = (t - leak) % 0.9
        if t > leak and since < 0.34:
            y = tip[1] + (foot[1] - tip[1]) * (since / 0.34) ** 2
            patch = im.crop((round(tip[0]) - 12, round(y) - 16, round(tip[0]) + 12, round(y) + 16)).resize((96, 128))
            d = ImageDraw.Draw(patch)
            d.ellipse((36, 38, 60, 86), fill=(24, 74, 176))
            d.ellipse((41, 46, 47, 58), fill=(190, 215, 255))
            im.paste(patch.reduce(4), (round(tip[0]) - 12, round(y) - 16))
        return held(im, t, 1.5)

    def dropping(t: float) -> Image.Image:
        shake = 14 * math.exp(-5 * (t - drop - 0.42)) if t > drop + 0.42 else 0
        now = drops[min(len(drops) - 1, max(0, int((t - drop) * DRAWN_FPS + 0.01)))]
        return held(now, t, 2 + shake)

    begin = cues.start("bottles")
    return {
        "bottles": lambda t: held(still["first"], t, 4, 1.02 + 0.05 * ease(t, begin, begin + 12)),
        "test": testing,
        "result": lambda t: held(still["result"], t, 4, 1.03),
        "dry": lambda t: held(still["dry"], t, 4, 1.02),
        "drop": dropping,
        "dent": lambda t: held(still["dent"], t, 4, 1.02),
        "one": lambda t: held(still["once"], t, 4, 1.04),
        "lids": lambda t: held(still["lids"], t, 4, 1.02),
        "clip": lambda t: held(still["lids"], t, 1.5, 1.35 + 0.14 * ease(t, 0, 6), (0.04 + 0.92 * ease(t, 1.0, 5.0), 0.45)),
    }


# ---------------------------------------------------------------- the day out: land, fog and sea


@dataclass(frozen=True)
class View:
    """What a look over the land gives, one value for each pixel: light, distance, and where there is water."""

    light: np.ndarray
    far: np.ndarray
    water: np.ndarray


def land(height, colour, sky: np.ndarray, eye: Colour, wide: float, horizon: float, sun: Colour, reach: float) -> View:
    """Look over hills towards -z: walk along each column of the picture until the ground hides the ray."""
    w, h = BIG[0], BIG[1] * 2  # twice the rows: ridges stay smooth
    z = np.geomspace(0.9, reach, 750).astype(np.float32)[:, None]
    u = ((np.arange(w, dtype=np.float32) + 0.5) / w * 2 - 1) * wide
    level = horizon * h
    ground = np.maximum(height(eye[0] + u * z, eye[2] - z), 0)
    row = level - (ground - eye[1]) / z / wide * w
    first = np.full((h + 1, w), len(z), np.int32)
    top = np.clip(np.ceil(row), 0, h).astype(np.int32)
    np.minimum.at(first, (top, np.broadcast_to(np.arange(w), top.shape)), np.broadcast_to(np.arange(len(z))[:, None], top.shape))
    first = np.minimum.accumulate(first, 0)[:h]
    ys, xs = np.nonzero(first < len(z))
    i = np.maximum(first[ys, xs], 1)
    before, after = row[i - 1, xs], row[i, xs]
    k = np.clip((before - ys) / np.maximum(before - after, 1e-3), 0, 1)
    far = mix(z[i - 1, 0], z[i, 0], k)
    px, pz = eye[0] + u[xs] * far, eye[2] - far
    e = 0.05 + far * 0.004
    here = height(px, pz)
    n = np.stack([here - height(px + e, pz), e, here - height(px, pz + e)])
    wet = here <= 0
    s = unit(sun)
    if wet.any():
        wave = [hills(px[wet] * f + 3, pz[wet] * f * 1.7, 4) - 0.5 for f in (0.35, 0.4)]
        n[:, wet] = np.stack([wave[0] * 0.5, np.ones_like(wave[0]), wave[1] * 0.5])
    n /= length(n[0], n[1], n[2])
    light = colour(px, pz, here, n[1]) * (
        np.array([[0.5], [0.56], [0.68]]) + np.array([[1.75], [1.5], [1.1]]) * np.clip((n * s).sum(0), 0, 1)
    )
    if wet.any():
        way = np.stack([u[xs], (level - ys) / w * wide, -np.ones_like(px)])[:, wet]
        way = way / length(way[0], way[1], way[2])
        back = way - 2 * (way * n[:, wet]).sum(0) * n[:, wet]
        edge = 0.04 + 0.96 * (1 - np.clip(-(way * n[:, wet]).sum(0), 0, 1)) ** 4
        above = sky[np.clip((level / 2 - np.abs(back[1]) * w / wide / 2).astype(int), 0, BIG[1] - 1), xs[wet]].T
        shallow = ramp(-here[wet], 0, 5)
        deep = mix(linear("5fc0b4"), linear("0f4a66"), shallow)
        foam = (hills(px[wet] * 0.6, pz[wet] * 0.6, 4) > 0.47 + 0.35 * ramp(-here[wet], 0, 1.6)) * 0.75
        light[:, wet] = mix(deep * 0.8, above**2.2, edge)
        light[:, wet] = mix(light[:, wet], np.float32(0.95), foam)
        light[:, wet] += np.array([[1.0], [0.85], [0.55]]) * np.clip((back * s).sum(0), 0, 1) ** 90 * 1.4
    out = np.repeat(sky, 2, 0).astype(np.float32)
    out[ys, xs] = (np.clip(light / (light + 0.55) * 1.38, 0, 1) ** (1 / 2.2)).T
    dist, water = np.full((h, w), 1e6, np.float32), np.zeros((h, w), np.float32)
    dist[ys, xs], water[ys, xs] = far, wet
    return View((out[::2] + out[1::2]) / 2, np.minimum(dist[::2], dist[1::2]), water[::2])


def clouds(stops: Sequence[tuple[float, str]], bright: str, amount: float, sun: tuple[float, float] | None = None) -> np.ndarray:
    """A sky: a gradient, streaks of cloud, the glow around the sun (its place in the picture)."""
    out = np.asarray(upright(stops, BIG), np.float32) / 255
    y, x = np.mgrid[0 : BIG[1], 0 : BIG[0]].astype(np.float32)
    flat = 120 / (y * 0.8 + 60)
    body = hills((x / BIG[0] - 0.5) * 9 * flat + 40, flat * 9, 6)
    veil = ramp(body, 0.5, 0.78) * amount
    shade = ramp(hills((x / BIG[0] - 0.49) * 9 * flat + 40, flat * 9.25, 6) - body, -0.05, 0.07)
    tint = np.array(rgb(bright), np.float32) / 255
    out = mix(out, tint * (0.8 + 0.2 * shade)[..., None], veil[..., None])
    if sun:
        d = length(x / BIG[0] - sun[0], (y - sun[1] * BIG[1]) / BIG[0])
        out = 1 - (1 - out) * (1 - (np.exp(-d * 7) * 0.65 + np.exp(-d * 45) * 0.9)[..., None] * np.array([1, 0.86, 0.6]))
    return np.clip(out, 0, 1).astype(np.float32)


def heath(x: np.ndarray, z: np.ndarray, h: np.ndarray, flat: np.ndarray) -> np.ndarray:
    """Grass, heather, bare rock where it is steep."""
    patch, fine = hills(x * 0.16, z * 0.16, 4), hills(x * 2.1, z * 2.1, 4)
    grass = mix(linear("5f7a2c"), linear("c0a94e"), np.clip(fine * 1.5 - 0.3, 0, 1))
    out = mix(grass, linear("8a4f7c"), ramp(patch * 0.7 + fine * 0.4, 0.56, 0.68) * 0.85)
    rock = mix(linear("4d463f"), linear("b09a80"), np.clip(hills(x * 0.8, z * 0.8 + h * 1.3, 4), 0, 1))
    return mix(rock, out, ramp(flat, 0.55, 0.82))


def path_x(z: Any) -> Any:
    return 1.3 * np.sin(z * 0.11) + 0.5 * np.sin(z * 0.31 + 1)


def lighthouse(tall: int, sun: float = 1.0) -> Image.Image:
    """A white and red tower with its lamp room, lit from the right; ``tall`` pixels high, clear around it."""
    k = 3
    h, w = tall * k, round(tall * 0.36) * k
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    v, u = 1 - y / h, (x - w / 2) / h  # both in heights of the tower
    out, mask = np.zeros((h, w, 3), np.float32), np.zeros((h, w), np.float32)

    def round_part(low: float, high: float, r0: float, r1: float, colour, shiny: float = 0.0) -> None:
        r = r0 + (r1 - r0) * np.clip((v - low) / (high - low), 0, 1)
        inside = (v >= low) & (v <= high) & (np.abs(u) < r)
        side = np.clip(u / r, -1, 1)
        light = 0.34 + 0.72 * sun * np.clip(side * 0.78 + np.sqrt(1 - side * side) * 0.55, 0, 1)
        tone = np.asarray(colour(side) if callable(colour) else np.array(rgb(colour), np.float32) / 255)
        cool = np.stack([light * 1.04, light, 0.06 + light * 0.94], -1)
        out[inside] = (tone * cool + shiny * np.exp(-(((side - 0.45) * 6) ** 2))[..., None])[inside]
        mask[inside] = 1

    stripes = np.where(((v * 5.05).astype(int) % 2 == 1)[..., None], np.array([0.83, 0.2, 0.15]), np.array([0.97, 0.95, 0.9]))
    worn = 0.86 + 0.2 * hills(u * 60 + 5, v * 24, 4)[..., None]
    round_part(0, 0.03, 0.115, 0.112, "9a948a")
    round_part(0.03, 0.78, 0.1, 0.062, lambda _: stripes * worn)
    round_part(0.77, 0.8, 0.07, 0.092, "e8e4da")
    round_part(0.8, 0.812, 0.096, 0.096, "3a3f45")
    round_part(0.812, 0.905, 0.05, 0.05, "f7e3a4", 0.5)
    round_part(0.905, 0.965, 0.064, 0.012, "c8372b", 0.25)
    round_part(0.965, 1.0, 0.003, 0.002, "3a3f45")
    im = picture(out)
    d, shape = ImageDraw.Draw(im), Image.fromarray((mask * 255).astype(np.uint8))
    m = ImageDraw.Draw(shape)

    def at(a: float, b: float) -> tuple[float, float]:
        return w / 2 + a * h, h - b * h

    for a in np.linspace(-0.05, 0.05, 6):
        d.line([at(a, 0.812), at(a, 0.905)], (60, 62, 66), max(2, h // 260))
    for a in np.linspace(-0.094, 0.094, 12):
        for pen, ink in ((d, (52, 56, 62)), (m, 255)):
            pen.line([at(a, 0.812), at(a, 0.85)], ink, max(2, h // 330))
    for pen, ink in ((d, (52, 56, 62)), (m, 255)):
        pen.line([at(-0.094, 0.85), at(0.094, 0.85)], ink, max(2, h // 260))
    for a, b in ((0.018, 0.27), (-0.012, 0.47), (0.012, 0.65)):
        d.rounded_rectangle(
            (*at(a - 0.012, b + 0.045), *at(a + 0.012, b)), h // 90, fill=(40, 52, 66), outline=(225, 218, 205), width=h // 240
        )
    im.putalpha(shape)
    return im.reduce(k)


def put(im: Image.Image, sprite: Image.Image, x: float, foot: float) -> Image.Image:
    im.paste(sprite, (round(x - sprite.width / 2), round(foot - sprite.height)), sprite)
    return im


def path_stills() -> Stills:
    """The path over the heath, in thick fog."""

    def height(x: np.ndarray, z: np.ndarray) -> np.ndarray:
        side = np.abs(x - path_x(z))
        off = ramp(side, 0.45, 1.0)
        tufts = hills(x * 2.6, z * 2.6, 4) * 0.42 + hills(x * 0.5, z * 0.5, 3) * 0.7
        return 1.0 + off * tufts + 0.05 * hills(x * 5, z * 5, 2) + np.maximum(side - 3, 0) * 0.12 * hills(x * 0.1, z * 0.1 + 5, 2)

    def colour(x: np.ndarray, z: np.ndarray, h: np.ndarray, flat: np.ndarray) -> np.ndarray:
        dirt = mix(linear("7b6148"), linear("cdb28a"), hills(x * 4, z * 4, 4))
        return mix(dirt, heath(x, z, h, np.ones_like(flat)), ramp(np.abs(x - path_x(z)), 0.42, 0.85))

    def path() -> Image.Image:
        sky = np.asarray(upright([(0, "b9c4cb"), (0.45, "dde2e2"), (1, "dfe2df")], BIG), np.float32) / 255
        seen = land(height, colour, sky, (0.2, 2.9, 0), 0.62, 0.42, (0.4, 0.8, -0.35), 60)
        fog = 1 - np.exp(-((seen.far / 14) ** 1.4))
        im = picture(mix(seen.light * 0.92, sky, fog[..., None]))
        big = im.resize((BIG[0] * 2, BIG[1] * 2), Image.Resampling.BICUBIC)
        for side in (1.75, -1.9):
            for z in (26, 21, 16.5, 12.5, 9, 6, 3.6):
                x = float(path_x(np.float32(-z))) + side - 0.2
                k = BIG[0] / 0.62 / z
                hazy = 1 - math.exp(-((z / 14) ** 1.4))
                a, foot, r = BIG[0] + x * k, 0.42 * BIG[1] * 2 + 1.75 * k, 0.055 * k
                post = Image.new("RGB", (max(2, round(2 * r)), max(4, round(1.15 * k))))
                side_ = np.linspace(-1, 1, post.width)
                y = np.linspace(0, 1, post.height)[:, None]
                bark = 0.6 + 0.5 * hills(side_ * 2.5 + z, y * 14 + z, 3)
                tone = np.array([0.36, 0.29, 0.23]) * (bark * (0.75 + 0.35 * side_))[..., None]
                pale = np.array([0.85, 0.87, 0.87])
                mask = Image.fromarray(
                    (255 * (1 - ramp(y + 0.05 * hills(side_ * 4, y * 0 + z, 2), 0.93, 1.0)) * np.ones(post.width)).astype(
                        np.uint8
                    )
                )
                big.paste(picture(mix(tone, pale, hazy)), (round(a - r), round(foot - 1.15 * k)), mask)
        return big.reduce(2)

    return {"path": path}


SUN = (0.62, 0.3, -0.72)


def coast_height(x: np.ndarray, z: np.ndarray) -> np.ndarray:
    """A headland on the left that runs out into the sea, with coves in its cliff."""
    edge = 14 + 0.16 * z + 26 * (hills(z * 0.018 + 3, z * 0 + 1.5, 4) - 0.5) + 60 * ramp(-z, 95, 190)
    inland = edge - x - 34 * ramp(-z, 60, 150)
    cape = 24 * ramp(inland + 7 * (hills(x * 0.12, z * 0.12, 4) - 0.5), 0, 7) + 5 * hills(x * 0.03, z * 0.03, 3) * ramp(
        inland, 0, 40
    )
    rough = 1.1 * (hills(x * 0.5, z * 0.5, 4) - 0.5) + 4.0 * (hills(x * 0.16, z * 0.16, 4) - 0.5) * (1 - ramp(inland, 5, 14))
    rocks = 11 * ramp(hills(x * 0.06 + 9, z * 0.06, 4), 0.62, 0.8) * (1 - ramp(np.abs(inland + 9), 4, 16))
    beyond = 40 * ramp(hills(x * 0.004 + 2, z * 0.004, 4), 0.42, 0.7) * ramp(-z, 700, 1000)
    return cape + rough * (cape + rocks > 0.8) + rocks + beyond - 2.6 * (1 - ramp(inland, -14, 2)) - 1.2


COAST_EYE = (13.0, 37.0, 22.0)


def coast() -> Image.Image:
    """The clear view of the coast; the fourth channel tells how far everything is, for the fog."""
    sky = clouds([(0, "2f6fa8"), (0.2, "7fb3cf"), (0.37, "f6d9a6"), (1, "f3c98a")], "fff1dc", 0.8, (0.8, 0.27))
    seen = land(coast_height, heath, sky, COAST_EYE, 0.66, 0.36, SUN, 1600)
    haze = (1 - np.exp(-seen.far / 900)) * (seen.far < 1e5)
    im = picture(mix(seen.light, np.array([0.97, 0.86, 0.7]), haze[..., None] * 0.75))
    im.putalpha(Image.fromarray((255 * (1 - np.exp(-seen.far / 160))).astype(np.uint8)))
    return im


def coast_place(x: float, z: float) -> tuple[float, float, float]:
    """Where a spot on the land lies in the picture, and how large a metre is there."""
    far = COAST_EYE[2] - z
    k = BIG[0] / 2 / 0.66 / far
    up = float(coast_height(np.array([x], np.float32), np.array([z], np.float32))[0])
    return BIG[0] / 2 + (x - COAST_EYE[0]) * k, 0.36 * BIG[1] - (up - COAST_EYE[1]) * k, k


def note() -> np.ndarray:
    """The paper on the door."""
    pad = Pad((210, 270), "f3ecd9", 1)
    pad.text(105, 78, "CLOSED", 44, "b3261e", True, "mm")
    pad.text(105, 142, "until May", 32, "2c3440", False, "mm")
    pad.text(105, 200, "sorry!", 26, "2c3440", False, "mm")
    return (np.asarray(pad.im, np.float32) / 255) ** 2.2


def door_scene() -> Scene:
    """The foot of the tower: a white round wall, a red door with a chain, a step."""
    paper = note()

    def wall_far(p):
        q = moved(p, (0, 3, -4.0))
        rows = np.abs(p[1] * 2.6 - np.round(p[1] * 2.6))
        return tube(q, 4.0 - 0.012 * (1 - ramp(rows, 0.0, 0.06)), 4.0, 0.02)

    def lime(p):
        row = np.round(p[1] * 2.6 - 0.5)
        along = np.arctan2(p[0], p[2] + 4.0) * 4 + 0.5 * (row % 2)
        joint = np.minimum(np.abs(p[1] * 2.6 - np.round(p[1] * 2.6)) / 2.6, np.abs(along - np.round(along)) * 1.0)
        stain_ = hills(along * 1.3, p[1] * 0.6, 5)
        out = mix(linear("f1ede2"), linear("b9ad95"), ramp(stain_, 0.45, 0.75) * 0.8)
        return out * (0.72 + 0.28 * ramp(joint, 0.004, 0.02)) * (0.6 + 0.4 * ramp(p[1], -0.1, 1.2))

    def leaf(p):
        x = p[0] / 0.29
        gap = np.abs(x - np.round(x)) * 0.29
        old = hills(p[0] * 9, p[1] * 1.7, 5)
        red = mix(linear("c2281f"), linear("7d1712"), ramp(hills(p[0] * 2, p[1] * 5, 3), 0.3, 0.8))
        red = mix(red, linear("8d7458"), ramp(old + 0.16 * (1 - ramp(p[1], 0.2, 1.0)), 0.63, 0.67))
        return red * (0.3 + 0.7 * ramp(gap, 0.004, 0.018))

    def sheet(p):
        i = np.clip((p[0] + 0.24) / 0.62 * 210, 0, 209).astype(int)
        j = np.clip((2.62 - p[1]) / 0.8 * 270, 0, 269).astype(int)
        return paper[j, i].T

    def links(p):
        x = np.clip(np.round(p[0] / 0.105), -7, 7)
        q0, q1 = p[0] - x * 0.105, p[1] - 1.36 + 0.24 * (1 - (x * 0.105 / 0.8) ** 2)
        flat = (x % 2) == 0
        a, b = np.where(flat, q1, p[2] - 0.2), np.where(flat, p[2] - 0.2, q1)
        return length(length(np.maximum(np.abs(q0) - 0.03, 0), a) - 0.036, b) - 0.013

    def lock(p):
        q = moved(p, (0, 0.98, 0.24))
        return np.minimum(slab(q, (0.11, 0.1, 0.045), 0.03), length(length(q[0], q[1] - 0.1) - 0.07, q[2]) - 0.018)

    def frame(p):
        return np.maximum(
            slab(moved(p, (0, 1.62, 0.0)), (1.02, 1.75, 0.16), 0.03), -slab(moved(p, (0, 1.5, 0)), (0.86, 1.72, 0.6), 0.02)
        )

    steel = linear("8c9094")
    return Scene(
        (
            Solid(wall_far, lime, 0.0, 10),
            Solid(lambda p: slab(moved(p, (0, 1.5, 0.02)), (0.88, 1.72, 0.09), 0.01), leaf, 0.03, 25),
            Solid(frame, lambda p: linear("cfc6b2") * (0.8 + 0.3 * hills(p[0] * 6, p[1] * 6, 3)), 0.0, 10),
            Solid(lambda p: slab(moved(p, (0.07, 2.22, 0.125)), (0.31, 0.4, 0.008), 0.004), sheet, 0.0, 10),
            Solid(links, steel, 0.5, 60),
            Solid(lock, linear("b98f3f"), 0.45, 60),
            Solid(lambda p: slab(moved(p, (0, 0.06, 0.45)), (1.3, 0.14, 0.5), 0.05), lambda p: stone(p[0], p[2]) * 0.8, 0.02, 20),
        ),
        lambda x, z: mix(heath(x * 2, z * 2, x * 0, np.ones_like(x)), stone(x, z), ramp(0.9 - np.abs(x), 0, 0.12) * 0.9),
        wall("dfe4e4", "ccd3d3"), (0, 1.9, -1.0), 5.2, sun=(-0.6, 0.8, 0.75), sunlight=(1.05, 1.05, 1.02), sky=(0.62, 0.67, 0.72),
        bounce=(0.25, 0.25, 0.2), shiny=0.0, window=0.9, fade=(9, 18),
    )  # fmt: skip


def seal_scene() -> Scene:
    """Two rocks in green water, nine seals on them."""
    rng = np.random.default_rng(3)
    spots = [
        (-1.75, 0.3),
        (-1.15, -0.35),
        (-0.75, 0.55),
        (-0.2, -0.2),
        (0.3, 0.45),
        (0.75, -0.35),
        (1.95, 0.75),
        (2.45, 0.2),
        (2.9, 0.85),
    ]
    turns = rng.uniform(-0.5, 0.5, len(spots)) + np.array([0, math.pi] * 5)[:9]

    def rock(p):
        a = length((p[0] + 0.45) / 2.3, (p[1] + 0.25) / 0.72, p[2] / 1.25) - 1
        b = length((p[0] - 2.45) / 1.05, (p[1] + 0.3) / 0.68, (p[2] - 0.55) / 0.85) - 1
        rough = hills(p[0] * 1.9, p[2] * 1.9 + p[1], 3) - 0.5
        return (np.minimum(a, b) * 0.62 + rough * 0.2) * 0.75

    def seals(p):
        best = np.full(p[0].shape, 9, np.float32)
        for (x, z), turn in zip(spots, turns):
            flat = ((x + 0.45) / 2.3) ** 2 + (z / 1.25) ** 2 if x < 1.4 else ((x - 2.45) / 1.05) ** 2 + ((z - 0.55) / 0.85) ** 2
            top = (0.72 if x < 1.4 else 0.68) * math.sqrt(max(0.1, 1 - flat)) - (0.25 if x < 1.4 else 0.3)
            around = length(p[0] - x, p[1] - top - 0.15, p[2] - z) - 0.72
            near = np.flatnonzero(around < 0.25)  # far from this one the ball around it is close enough
            best = np.where(around < 0.25, best, np.minimum(best, around))
            q = moved(p[:, near], (x, top + 0.06, z), 0, float(turn))
            along = np.clip(q[0], -0.5, 0.3)
            thick = np.interp(along, (-0.5, -0.42, -0.2, 0.05, 0.3), (0.03, 0.055, 0.145, 0.185, 0.115)).astype(np.float32)
            bend = 0.6 * np.maximum(np.abs(along + 0.05) - 0.15, 0) ** 1.6
            body = length(q[0] - along, q[1] - bend, q[2]) - thick
            head = melt(length(q[0] - 0.4, q[1] - 0.19, q[2]) - 0.105, length(q[0] - 0.49, q[1] - 0.18, q[2]) - 0.055, 0.05)
            fins = length(q[0] + 0.58, (q[1] - 0.16) * 2.4, np.abs(q[2]) - 0.05) - 0.075
            body = melt(body, np.maximum(fins, -0.03), 0.05)
            best[near] = np.minimum(best[near], melt(body, head, 0.1))
        return best * 0.75

    def fur(p):
        return mix(linear("5b6470"), linear("a9adae"), ramp(hills(p[0] * 9, p[2] * 9 + p[1] * 5, 3), 0.45, 0.75))

    def boulder(p):
        k = hills(p[0] * 3, p[2] * 3 + p[1] * 4, 5)
        return mix(linear("3a2f28"), linear("a07d5a"), k) * (0.35 + 0.65 * ramp(p[1], 0.02, 0.16))

    def water(x, z):
        flow = hills(x * 1.3 + 0.8 * hills(x * 0.7, z * 0.7, 3), z * 2.4, 5)
        d = np.minimum(length((x + 0.45) / 2.3, z / 1.25), length((x - 2.45) / 1.05, (z - 0.55) / 0.85) + 0.02)
        out = mix(linear("0b5a68"), linear("3fb0a6"), np.clip(flow * 1.6 - 0.45 + 0.4 * (1 - ramp(d, 1.0, 1.9)), 0, 1))
        foam = ramp(hills(x * 2.6, z * 3.4, 5) + 0.42 * (1 - ramp(d, 0.92, 1.35)), 0.72, 0.8)
        return mix(out, linear("f4f7f2"), foam)

    return Scene(
        (Solid(rock, boulder, 0.03, 20), Solid(seals, fur, 0.04, 30)), water, wall("9fd0cf", "2a8f97"), (0.6, 0.1, 0.1), 3.4,
        sun=(0.65, 0.6, -0.1), sunlight=(2.5, 2.1, 1.45), sky=(0.4, 0.5, 0.6), bounce=(0.12, 0.2, 0.2), shiny=0.3, fade=(16, 30),
    )  # fmt: skip


def vlog_stills() -> Stills:
    return path_stills() | {
        "coast": coast,
        "door": lambda: render(door_scene(), Camera((-0.55, 1.75, 5.2), (0.12, 1.72, 0), 0.52)),
        "note": lambda: render(door_scene(), Camera((-0.35, 1.8, 2.5), (0.1, 2.0, 0), 0.52)),
        "seals": lambda: render(seal_scene(), Camera((-0.4, 3.9, 6.2), (0.52, 0.15, 0.1), 0.45)),
    }


class Train:
    """The view out of a train: fields that slide by, near things faster than far ones."""

    def __init__(self, evening: bool):
        light = ("33406b", "e58a62", "ffd08a") if evening else ("7fa9c9", "dfe6dc", "ffe9bd")
        self.sky = picture(
            clouds(
                [(0, light[0]), (0.42, light[1]), (0.6, light[2]), (1, light[2])],
                "ffd9c0" if evening else "ffffff",
                0.75,
                (0.3, 0.46),
            )
        )
        w, self.level = BIG[0], 400
        tone = np.array([1.0, 0.72, 0.62], np.float32) if evening else np.ones(3, np.float32)
        mist = np.array(rgb(light[1]), np.float32) / 255
        self.wide = 4096
        x = np.arange(self.wide, dtype=np.float32) / self.wide * 256  # the noise repeats every 256: so does the strip
        self.strips = []
        for rough, high, base, codes, hazy, speed, foot in (
            (0.125, 95, 0, ("6d8a86", "8aa39a"), 0.62, 9, 0),
            (0.25, 62, 6, ("466b48", "7d9a5e"), 0.38, 30, 0),
            (1.0, 46, 14, ("2f5233", "6f8f45"), 0.18, 85, 1),
        ):
            rows = high + base + 10
            up = rows - np.arange(rows, dtype=np.float32)[:, None] - 5
            a, b = noise(x * rough, x * 0 + rough * 9 + 0.5), noise(x * rough * 4, x * 0 + rough * 5 + 3.5)
            top = base + high * (0.68 * a + 0.2 * b)
            if foot:
                top = base + high * (0.3 + 0.6 * ramp(a, 0.35, 0.75)) * (0.55 + 0.45 * np.sqrt(noise(x * 2, x * 0 + 7.5)))
            leaf = hills(x[None] * 4, up * 0.16 + 3, 3)
            tones = [np.array(rgb(c), np.float32) / 255 for c in codes]
            body = mix(tones[0], tones[1], np.clip(leaf * 0.9 + 0.5 * up / high - 0.25, 0, 1)[..., None]) * tone
            body = mix(body, mist, hazy)
            edge = np.clip((top + (6 * (leaf - 0.5) if foot else 0) - up) / 1.6 + 0.5, 0, 1)
            top_row = self.level + 8 - rows + base // 2
            strip = picture(np.concatenate([body, body[:, : BIG[0]]], 1))
            shape = Image.fromarray((np.concatenate([edge, edge[:, : BIG[0]]], 1) * 255).astype(np.uint8))
            self.strips.append((strip, shape, speed, top_row))
        rows = BIG[1] - self.level
        self.far = 1 / (np.arange(rows, dtype=np.float32) + 5) * 60  # distance of each row of the field
        z = self.far[:, None]
        gx = np.arange(self.wide, dtype=np.float32) / self.wide * 256
        crop = np.floor(np.log(z) * 2.2)
        k = hills(gx * 1.0, z * 5, 4) * 0.7 + 0.3 * hills(gx * 4, z * 40, 2)
        greens = [np.array(rgb(c), np.float32) / 255 for c in ("5c7d33", "a9b053", "d9bd62", "7f9a45")]
        field_ = np.zeros((rows, self.wide, 3), np.float32)
        for i in range(rows):
            low = greens[int(crop[i, 0]) % 4]
            field_[i] = low * (0.55 + 0.75 * k[i])[:, None]
        ditch = np.abs(np.log(z) * 2.2 - np.round(np.log(z) * 2.2)) < 0.035
        field_ = np.where(ditch[..., None], field_ * 0.72, field_) * tone
        field_ = mix(field_, mist, np.clip(z / 26, 0, 0.6)[..., None])
        self.field = np.frombuffer(picture(field_).convert("RGBX").tobytes(), np.uint32)  # one number for each pixel
        self.speed = 30.0  # metres in a second
        self.columns = np.arange(w, dtype=np.float32) - w / 2
        self.frame, self.mask = self.window(evening)

    def window(self, evening: bool) -> tuple[Image.Image, Image.Image]:
        """The inside of the carriage around the window, and a faint mirror picture in the glass."""
        ground = upright(
            [(0, "4a4f57"), (0.12, "3a3f47"), (0.85, "2b2f36"), (1, "565047")] if not evening else [(0, "3b3440"), (1, "241f29")],
            BIG,
        )
        pad = Pad(BIG, ground)
        pad.box(70, 44, 1204, 604, "15181d", 58)
        pad.box(78, 50, 1188, 590, "6b7078", 54)
        pad.box(0, 690, BIG[0], 66, "a98d6b" if not evening else "5e4a42")
        pad.box(0, 688, BIG[0], 5, "d8bd95" if not evening else "8a6a58")
        im = pad.done()
        mask = Image.new("L", (BIG[0] * 2, BIG[1] * 2), 255)
        d = ImageDraw.Draw(mask)
        d.rounded_rectangle((180, 116, 2508, 1264), 88, fill=0)
        for a, b, dark in ((520, 300, 16), (900, 90, 12), (1900, 420, 10)):
            shine = Image.new("L", mask.size, 0)
            ImageDraw.Draw(shine).polygon([(a, 116), (a + b, 116), (a + b - 420, 1264), (a - 420, 1264)], fill=dark)
            mask = ImageChops.lighter(mask, shine)
        return im, mask.reduce(2)

    def __call__(self, t: float) -> Image.Image:
        im = self.sky.copy()
        for strip, shape, speed, top in self.strips:
            at = (int(speed * t) + 900) % self.wide
            place = (at, 0, at + BIG[0], strip.height)
            im.paste(strip.crop(place), (0, top), shape.crop(place))
        x = self.columns[None] * self.far[:, None] * 0.5 + self.speed * t * 16
        x = x.astype(np.int32) % self.wide + np.arange(len(self.far), dtype=np.int32)[:, None] * self.wide
        field_ = self.field.take(x)
        im.paste(Image.frombuffer("RGBX", (BIG[0], len(self.far)), field_, "raw", "RGBX", 0, 1).convert("RGB"), (0, self.level))
        d = ImageDraw.Draw(im, "RGBA")
        for k in range(3):  # poles beside the track, smeared by their speed
            x = BIG[0] + 300 - (t * 1900 + k * 2350) % 7050
            for i in range(7):
                d.rectangle((x + i * 12, 0, x + i * 12 + 46, 700), (44, 40, 38, 34))
        im.paste(self.frame, (0, 0), self.mask)
        return im


def vlog_views(cues: Cues, still: dict[str, Image.Image]) -> dict[str, Draw]:
    morning, evening = Train(False), Train(True)
    y, x = np.mgrid[0:4:378j, 0:9:900j].astype(np.float32)
    shreds = (
        picture(np.clip(hills(x, y, 4) * 1.7 - 0.45, 0, 1)[..., None].repeat(3, -1) * 0.59).convert("L").resize((1800, BIG[1]))
    )
    veil = [shreds, shreds.transpose(Image.Transpose.FLIP_LEFT_RIGHT)]
    pale = Image.new("RGB", BIG, (222, 227, 227))

    def drift(im: Image.Image, t: float, much: float) -> Image.Image:
        """Shreds of fog that move through the picture."""
        out = im
        for i, layer in enumerate(veil):
            x = round(220 + (1 - 2 * i) * 210 * math.sin(t * 0.06 + i))
            part = layer.crop((x, 0, x + BIG[0], BIG[1]))
            out = Image.composite(pale, out, part.point(lambda v: int(v * much)))
        return out

    clear, far = still["coast"].convert("RGB"), still["coast"].getchannel("A")
    blue = np.asarray(clear, np.float32)
    is_sea = ramp(blue[..., 2] - blue[..., 0], -8, 12)
    x, y, k = coast_place(-16.0, -62.0)
    tower = lighthouse(round(27 * k))
    put(clear, tower, x, y + 4)
    near = Image.new("L", BIG, 0)
    dist = COAST_EYE[2] + 62.0
    near.paste(
        round(255 * (1 - math.exp(-dist / 160))), (round(x - tower.width / 2), round(y + 4 - tower.height)), tower.getchannel("A")
    )
    far = Image.composite(near, far, near.point(lambda v: 255 * (v > 0)))
    lift = cues.at["lift"]
    fog = Image.composite(pale, Image.new("RGB", BIG, (255, 236, 205)), upright([(0, "ffffff"), (1, "555555")], BIG).convert("L"))
    is_sea[: round(BIG[1] * 0.365)] = 0
    rng = np.random.default_rng(8)
    glitter = []
    for _ in range(2):
        g = gaussian_filter(rng.normal(0, 1, (BIG[1], BIG[0])), (0.7, 1.8), mode="wrap")
        glitter.append(Image.fromarray((np.clip(g / g.std() * 0.45 + 0.35, 0, 1) * 255).astype(np.uint8)))
    sea_mask = Image.fromarray((is_sea * 170).astype(np.uint8))

    def glitters(t: float) -> Image.Image:
        spark = ImageChops.multiply(
            ImageChops.offset(glitter[0], int(t * 9), 0), ImageChops.offset(glitter[1], -int(t * 7), int(t * 3))
        )
        spark = ImageChops.multiply(spark.point(lambda v: max(0, v - 60) * 2), sea_mask)
        warm = [spark.point(lambda v, k=k: int(v * k)) for k in (1.0, 0.92, 0.7)]
        return ImageChops.add(clear, Image.merge("RGB", warm))

    def reveal(t: float) -> Image.Image:
        gone = ease(t, lift, lift + 5.0)
        im = glitters(t)
        if gone < 1:
            thick = 0.35 + 15 * (1 - gone) ** 3
            table = [round(255 * (1 - (1 - min(v, 254) / 255) ** thick) * min(1, 1.25 * (1 - gone))) for v in range(256)]
            im = drift(Image.composite(fog, im, far.point(table)), t, 1.0 - gone)
        return held(im, t, 5, 1.0 + 0.03 * ease(t, lift + 5, lift + 16), (0.5, 0.4))

    shape = lighthouse(300, 0.35)
    fades = upright([(0, "8c8c8c"), (0.55, "707070"), (1, "101010")], shape.size).convert("L")
    shape.putalpha(ImageChops.multiply(shape.getchannel("A"), fades))
    looming = put(still["path"].copy(), shape, 800, 345)
    begin = {v: cues.start(v) for v in ("path", "door", "note", "seals", "tower")}

    def walking(t: float) -> Image.Image:
        """Steps: the picture goes up and down and comes nearer, again and again."""
        s = (t - begin["path"]) * 0.9
        im = drift(still["path"], t, 0.75)
        bob = im.transform(BIG, Image.Transform.AFFINE, (1, 0, 3 * math.sin(s * 5.6), 0, 1, 4 * abs(math.sin(s * 5.6))))
        return held(bob, t, 5, 1.04 + 0.12 * (0.5 - 0.5 * math.cos(s * 0.28)), (0.5, 0.62))

    return {
        "train": lambda t: held(morning(t), t, 2.5),
        "path": walking,
        "tower": lambda t: held(drift(looming, t, 1.0), t, 6, 1.03),
        "door": lambda t: held(still["door"], t, 6, 1.0 + 0.05 * ease(t, begin["door"], begin["door"] + 8)),
        "note": lambda t: held(still["note"], t, 6, 1.02),
        "reveal": reveal,
        "seals": lambda t: held(still["seals"], t, 6, 1.05),
        "back": lambda t: held(evening(t), t, 2.5),
        "clip-window": lambda t: held(morning(t + 200), t, 2.5, 1.1, (0.5, 0.35)),
        "clip-waves": lambda t: held(glitters(t), t, 4, 1.75, (0.62 + 0.03 * t, 0.86)),
    }


# ---------------------------------------------------------------- the talk: drawn slides


def bridge_at_dusk() -> Image.Image:
    """A slim hanging bridge over a river in the evening, mirrored in the water."""
    pad = Pad((W, 430), upright([(0, "27306b"), (0.45, "a6507f"), (0.8, "f58a5b"), (1, "ffcf87")], (W, 430)))
    pad.disc(905, 372, 46, "fff0c0")
    for tone, high, step, seed in (("7a4a78", 105, 46, 1), ("4b3364", 66, 62, 2)):
        rng = np.random.default_rng(seed)
        for x in range(-10, W, step):
            tall = high * float(rng.uniform(0.35, 1))
            pad.box(x, 432 - tall, step + 1, tall, tone)
            for wx in range(x + 8, x + step - 8, 13):
                if rng.random() < 0.35:
                    pad.box(wx, 440 - tall + 13 * int(rng.integers(0, 3)), 5, 7, "ffd98a", alpha=0.8)
    for x0 in (330, 950):
        pad.area([(x0 - 9, 430), (x0 - 4, 105), (x0 + 4, 105), (x0 + 9, 430)], "17122c")
    for x in range(0, W + 1, 20):
        reach = 310 if 330 <= x <= 950 else 330
        middle = 640 if 330 <= x <= 950 else (0 if x < 330 else W)
        pad.line([(x, 110 + 215 * (1 - ((x - middle) / reach) ** 2)), (x, 345)], "17122c", 1.2)
    for low, high_, middle, reach in ((330, 950, 640, 310), (0, 330, 0, 330), (950, W, W, 330)):
        pad.line([(x, 110 + 215 * (1 - ((x - middle) / reach) ** 2)) for x in range(low, high_ + 1, 5)], "17122c", 4)
    pad.box(0, 343, W, 9, "17122c")
    for x in range(12, W, 40):
        pad.disc(x, 338, 9, "ffd98a", 0.25)
        pad.disc(x, 338, 3, "fff2c4")
    above = pad.done()
    out = Image.new("RGB", (W, H))
    out.paste(above)
    row = np.arange(290)[:, None]
    wave = (hills(np.arange(W)[None] / 70.0, row / 4.0, 3) - 0.5) * (6 + row * 0.12)
    y = np.clip(429 - row * 1.35 + wave * 1.6, 0, 429).astype(int)
    x = np.clip(np.arange(W)[None] + wave * 1.5, 0, W - 1).astype(int)
    out.paste(picture(np.asarray(above, np.float32)[y, x] / 255 * np.array([0.62, 0.62, 0.75])), (0, 430))
    return out


COATS = ("e4572e", "2e86ab", "f3a712", "6a4c93", "3a9d6e", "d1495b", "edeae0", "30475e")


def walker(pad: Pad, x: float, foot: float, tall: float, coat: str, step: float, lean: float = 0.0) -> None:
    """A person seen from behind who walks; ``step`` goes from -1 to 1 with the feet, ``lean`` with the bridge."""
    k = tall
    hip, neck = (x + lean * k * 0.5, foot - k * 0.47), (x + lean * k, foot - k * 0.82)
    pad.disc(x, foot, k * 0.2, "101426", 0.3, k * 0.035)
    for side in (-1, 1):
        lift = max(0.0, side * step) * k * 0.07
        pad.line([(hip[0] + side * k * 0.055, hip[1]), (x + side * k * 0.075, foot - lift)], "232a45", k * 0.085)
        hand = (hip[0] + side * k * 0.17, hip[1] + k * 0.02 - side * step * k * 0.04)
        pad.line([(neck[0] + side * k * 0.11, neck[1] + k * 0.05), hand], coat, k * 0.065)
    pad.area(
        [(neck[0] - k * 0.12, neck[1] + k * 0.02), (neck[0] + k * 0.12, neck[1] + k * 0.02), (hip[0] + k * 0.13, hip[1] + k * 0.05), (hip[0] - k * 0.13, hip[1] + k * 0.05)],
        coat,
    )  # fmt: skip
    pad.disc(neck[0], neck[1] + k * 0.025, k * 0.12, coat, 1, k * 0.045)
    pad.disc(neck[0] + lean * k * 0.12, neck[1] - k * 0.075, k * 0.075, "3b2a24" if coat[0] in "e6" else "8a5a34")


def swing(beat: float, much: float, sky: Image.Image) -> Image.Image:
    """Along the deck of the bridge with people in step; ``beat`` is the place in one sway to the left and back."""
    pad = Pad(ground=sky, fine=2)
    push = math.sin(beat * 2 * math.pi) * much

    def at(side: float, high: float, z: float) -> tuple[float, float]:
        off = push * math.sin(min(z, 60) / 60 * math.pi) * 1.5 + push * 0.25
        k = 780 / z
        return 640 + (side + off) * k, 268 + (2.55 - high - 0.12 * side * push) * k

    zs = [3.0 * 1.09**i for i in range(38)]
    for a, b in reversed(list(zip(zs, zs[1:]))):
        tone = ("c8a27a", "b88f68")[zs.index(a) % 2]
        pad.area([at(-2, 0, a), at(2, 0, a), at(2, 0, b), at(-2, 0, b)], tone)
        pad.area([at(-2, 0, a), at(-2, -0.35, a), at(-2, -0.35, b), at(-2, 0, b)], "6d4a43")
    for side in (-2, 2):
        for high, wide in ((1.15, 5), (0.75, 2.5), (0.4, 2.5)):
            pad.line([at(side, high, z) for z in zs], "f4efe6", wide)
        for z in zs[::2]:
            pad.line([at(side, 0, z), at(side, 1.15, z)], "f4efe6", max(1.0, 26 / z))
            pad.line([at(side, 1.15, z), at(side * 1.05, 2.2 + ((z - 30) / 14) ** 2, z)], "f4efe6", max(0.8, 9 / z), 0.8)
        pad.line([at(side * 1.05, 2.2 + ((z - 30) / 14) ** 2, z) for z in zs], "f4efe6", 5)
    rng = np.random.default_rng(12)
    people = sorted(((float(z), float(rng.uniform(-1.6, 1.6)), i) for i, z in enumerate(np.geomspace(6.2, 46, 34))), reverse=True)
    for z, side, i in people:
        x, y = at(side, 0, z)
        walker(pad, x, y, 1.72 * 780 / z, COATS[i % 8], math.sin(beat * 2 * math.pi + 0.4), -0.16 * push)
    return pad.done()


def talk_views(cues: Cues, still: dict[str, Image.Image]) -> dict[str, Draw]:
    ink, paper, red, blue = "1d2440", "f6f1e7", "e4572e", "2e86ab"
    dusk = bridge_at_dusk()

    def title() -> Image.Image:
        pad = Pad(ground=dusk)
        pad.text(70, 92, "The bridge that swayed", 60, "fff4dd", True)
        return pad.done()

    first = title()

    def hall() -> Image.Image:
        """The room: the bright slide, the speaker beside it, heads in front."""
        pad = Pad(ground=upright([(0, "1a1c2b"), (0.7, "2b2436"), (1, "0d0e16")], (W, H)))
        glow = Image.new("RGB", (W, H))
        glow.paste(first.resize((800, 450)), (110, 70))
        pad.im = ImageChops.add(pad.im, glow.filter(ImageFilter.GaussianBlur(70)).resize(pad.im.size))
        pad.d = ImageDraw.Draw(pad.im, "RGBA")
        pad.paste(first, 110, 70, 800, 450)
        pad.box(1010, 415, 130, 200, "4a3026", 6)
        pad.box(1000, 405, 150, 16, "8a5a40", 4)
        pad.area([(1085, 300), (1165, 300), (1185, 440), (1065, 440)], "33507a")
        pad.disc(1125, 304, 40, "33507a", 1, 18)
        pad.disc(1125, 252, 30, "d9a27c")
        pad.disc(1129, 240, 31, "2b1d1a", 1, 22)
        pad.line([(1090, 318), (1020, 350), (975, 300)], "33507a", 21)
        pad.disc(972, 296, 11, "d9a27c")
        pad.box(1000, 405, 150, 16, "8a5a40", 4)
        for i, x in enumerate(range(20, 1300, 118)):
            y = 640 + 16 * math.sin(i * 2.3)
            pad.disc(x, y, 38, "0b0c14", 1, 44)
            pad.disc(x, y + 100, 74, "0b0c14", 1, 62)
        return pad.done()

    room = hall()
    evening = upright([(0, "3b5b9a"), (0.37, "f2a57c"), (0.42, "ffd9a0"), (0.43, "4f8fa3"), (1, "1f4a66")], (W, H))
    shaking = [swing(i / 15, 1.0, evening) for i in range(15)]
    start = {v: cues.start(v) for v in ("push", "crowd", "graph", "damper")}

    @lru_cache(maxsize=16)
    def push(k: int) -> Image.Image:
        """One person from behind; each step pushes the deck to one side."""
        beat = math.sin(k / 15 * 2 * math.pi)
        pad = Pad(ground=upright([(0, "cfe6ea"), (1, "f8efdc")], (W, H)))
        pad.text(70, 80, "Every step also pushes sideways", 46, ink, True)
        x = 420 + 10 * beat
        pad.shadow(150, 560, 540, 34, 6, 14, 0.3)
        pad.box(150 + 14 * beat, 560, 540, 34, "b88f68", 6)
        walker(pad, x, 566, 380, red, beat, 0.03 * beat)
        side = 1 if beat > 0 else -1
        long = 60 + 110 * abs(beat)
        a = 420 + side * 60
        pad.line([(a, 628), (a + side * long, 628)], red, 16)
        pad.area([(a + side * (long + 34), 628), (a + side * long, 604), (a + side * long, 652)], red)
        for row, (name, code, turns) in enumerate((("up and down", blue, 2), ("left and right", red, 1))):
            y = 270 + row * 210
            pad.text(790, y - 82, f"{name}: {turns} per second", 28, code, True)
            pad.line([(790, y), (1200, y)], "9aa3ad", 1.5)
            curve = [(790 + i * 4.1, y - 48 * math.sin(i / 50 * 2 * math.pi * turns)) for i in range(101)]
            pad.line(curve, code, 6)
            pad.disc(*curve[round(k / 15 * 50)], 12, code)
        return pad.done()

    @lru_cache(maxsize=40)
    def crowd(count: int) -> Image.Image:
        """The deck from above with more and more people."""
        pad = Pad(ground=upright([(0, "2f8f9d"), (1, "1c5a78")], (W, H)))
        rng = np.random.default_rng(4)
        for _ in range(70):
            x, y = rng.uniform(0, W), rng.uniform(150, H)
            pad.line([(x, y), (x + 34, y - 5), (x + 70, y)], "bfe8e6", 2.5, 0.3)
        pad.text(70, 84, f"{count} people", 64, "ffffff", True)
        pad.shadow(-20, 290, W + 40, 260, 0, 22, 0.45, 20)
        pad.box(-20, 290, W + 40, 260, "d8b48c")
        for x in range(0, W, 26):
            pad.line([(x, 290), (x, 550)], "b88f68", 1.5)
        for y in (286, 546):
            pad.box(-20, y, W + 40, 9, "f4efe6")
        for i in range(count):
            x, y = 20 + (i * 397) % 1240, 322 + (i * 61 + (i // 7) * 17) % 200
            pad.disc(x + 4, y + 7, 13, "3a2a20", 0.35, 9)
            pad.disc(x, y, 9, COATS[i % 8], 1, 15)
            pad.disc(x, y, 7, "4a3228" if i % 3 else "c59a6a")
        return pad.done()

    @lru_cache(maxsize=40)
    def graph(k: int) -> Image.Image:
        """Sway against people: flat, then steep."""
        pad = Pad(ground=paper)
        pad.text(70, 80, "Nothing, nothing, then everything", 46, ink, True)
        for i in range(5):
            pad.line([(150, 610 - i * 108), (1190, 610 - i * 108)], "d6cfc0", 1.5)
            pad.text(132, 610 - i * 108, f"{i * 2}", 22, "6b6f7c", anchor="rm")
        pad.text(150, 146, "sway in cm", 22, "6b6f7c")
        for n in range(0, 201, 50):
            pad.text(150 + n * 5, 642, f"{n}", 22, "6b6f7c", anchor="mm")
        pad.text(1190, 676, "people on the bridge", 22, "6b6f7c", anchor="rm")
        points = [(150 + n * 5, 606 - 54 * (0.1 * n / 160 + 7 * float(ramp(n, 150, 178)))) for n in range(0, 181, 2)]
        shown = points[: max(2, round(len(points) * k / 30))]
        pad.area([*shown, (shown[-1][0], 610), (150, 610)], red, 0.16)
        pad.line(shown, red, 8)
        pad.disc(*shown[-1], 15, red)
        pad.disc(*shown[-1], 7, "ffffff")
        if k == 30:
            pad.text(shown[-1][0] - 34, shown[-1][1] + 6, "7 cm", 54, red, True, "rm")
        return pad.done()

    @lru_cache(maxsize=16)
    def damper(k: int) -> Image.Image:
        """A damper under the deck, and the sway before and after."""
        beat = math.sin(k / 15 * 2 * math.pi)
        pad = Pad(ground=upright([(0, "e9f0ec"), (1, "f8efdc")], (W, H)))
        pad.text(70, 80, "30 dampers under the deck", 46, ink, True)
        pad.shadow(70, 190, 660, 54, 6, 16, 0.3)
        pad.box(70, 190, 660, 54, "b88f68", 6)
        pad.box(70, 236, 660, 14, "7d5a43")
        pad.area([(120, 250), (230, 250), (200, 420), (150, 420)], "5d6b7c")
        x = 430 + 26 * beat
        pad.line([(175, 372), (x, 372)], "aeb8c2", 20)
        pad.shadow(380, 326, 250, 92, 14, 12, 0.3)
        pad.box(380, 326, 250, 92, blue, 14)
        pad.box(388, 334, 234, 16, "9fd0e2", 8, 0.7)
        pad.box(392 + 30 + 26 * beat, 356, 16, 54, "f4efe6", 3)
        pad.line([(630, 372), (700, 372)], "5d6b7c", 20)
        pad.box(690, 250, 24, 190, "5d6b7c", 4)
        for name, y, code, wide in (("before", 520, red, 70), ("after", 610, "3a9d6e", 4)):
            pad.text(70, y, name, 30, ink, True)
            pad.box(220, y - 22, wide * 6.4, 44, code, 6)
            pad.text(240 + wide * 6.4, y, f"{wide} mm", 34, code, True)
        return pad.done()

    def end() -> Image.Image:
        pad = Pad(ground=ImageChops.multiply(dusk, Image.new("RGB", (W, H), (120, 120, 140))))
        pad.text(640, 330, "Questions?", 84, "fff4dd", True, "mm")
        return pad.done()

    last, k15 = end(), lambda t: round(t * DRAWN_FPS) % 15
    return {
        "room": lambda t: room,
        "title": lambda t: first,
        "push": lambda t: push(k15(t)),
        "crowd": lambda t: crowd(10 + 5 * round(32 * ease(t, cues.at["more"], cues.at["more"] + 3.5))),
        "swing": lambda t: shaking[k15(t)],
        "graph": lambda t: graph(round(30 * ease(t, start["graph"] + 0.5, start["graph"] + 5))),
        "damper": lambda t: damper(k15(t)),
        "end": lambda t: last,
    }


# ---------------------------------------------------------------- the screens


def window(pad: Pad, tabs: Sequence[str], on: int) -> None:
    """The top of a program window with its tabs."""
    pad.box(0, 0, W, 46, "232b3a")
    for i, code in enumerate(("ff5f57", "febc2e", "28c840")):
        pad.disc(24 + i * 22, 23, 6.5, code)
    for i, name in enumerate(tabs):
        pad.box(100 + i * 212, 9, 204, 44, "f7f8fa" if i == on else "3a4457", 9)
        pad.text(118 + i * 212, 29, name, 15, "1f2733" if i == on else "c3cad6", i == on)


WARES = (
    "Paper, offcuts",
    "Ink, cyan",
    "Courier",
    "Workshop rent",
    "Machine service",
    "Binding wire",
    "Varnish",
    "Power",
    "Ink, black",
    "Card, 300 g",
)
TWICE = {3: 1240, 8: 860, 12: 690, 21: 450}  # the invoices that were paid twice, by row


@lru_cache(maxsize=1)
def invoices() -> list[tuple[str, str, str, int, bool]]:
    """Forty payments of March: day, invoice, what, amount, and whether it is the second payment. Together 18,460."""
    rng = np.random.default_rng(21)
    small = [int(v) * 5 for v in rng.integers(24, 125, 31)]
    small.append(18460 - 2 * sum(TWICE.values()) - sum(small))
    singles, copies, rows = iter(small), {5: 3, 11: 8, 15: 12, 24: 21}, []
    for i in range(40):
        row = copies.get(i, i)
        amount = TWICE[row] if row in TWICE else next(singles)
        rows.append((f"{1 + i * 30 // 40:02d} March", f"INV-{2041 + row * 7}", WARES[row * 7 % 10], amount, i in copies))
    return rows


def sheet_views(cues: Cues, still: dict[str, Image.Image]) -> dict[str, Draw]:
    rows, double = invoices(), {r[1] for r in invoices() if r[4]}
    typed = "=COUNTIF(B:B, B2)"
    columns = ((44, 110), (154, 130), (284, 210), (494, 120), (614, 150))
    names = ("Date", "Invoice", "What", "Amount", "Paid before?")

    @lru_cache(maxsize=80)
    def sheet(letters: int, filled: int, only: bool, gone: float, total: int, zoom: float) -> Image.Image:
        """The table; ``filled`` rows have their count, ``only`` shows the doubles, ``gone`` how far the copies left."""
        base = Pad(ground="ffffff", zoom=1)
        tall = 36 if not only else 58
        pad = Pad(ground="ffffff", zoom=zoom, at=(0.0, 0.0))
        top = 92 / zoom + 6
        for name, (x, w) in zip(names, columns):
            pad.box(x, top, w, 34, "e8edf3")
            pad.text(x + 10, top + 17, name, 15, "45536a", True)
        shown = [r for r in rows if r[1] in double] if only else rows
        y = top + 34
        for i, r in enumerate(shown):
            high = tall * (1 - gone if r[4] else 1.0)
            if high < 2 or y > H:
                continue
            bad = r[1] in double and i < filled and gone < 1
            pad.box(0, y, 764, high, "ffd9d1" if bad else "ffffff" if i % 2 else "f6f8fb")
            pad.line([(0, y + high), (764, y + high)], "dfe4ea", 1)
            if high > tall * 0.7:
                middle, size = y + high / 2, 16 if not only else 20
                pad.text(22, middle, f"{i + 2}", 13, "8a94a3", anchor="mm")
                for (x, _), value in zip(columns, (r[0], r[1], r[2])):
                    pad.text(x + 10, middle, value, size, "1f2733", bad and value == r[1])
                pad.text(604, middle, f"{r[3]:,}", size, "1f2733", bad, "rm")
                if i < filled:
                    pad.box(664, middle - 13, 46, 26, "e0432b" if bad else "dcefe3", 13)
                    pad.text(687, middle, "2" if bad else "1", size, "ffffff" if bad else "3c7a57", True, "mm")
                elif i == 0 and letters:
                    pad.box(614, y, 214, high, "ffffff", 2, line="1f7ae0", wide=2)
                    pad.text(622, middle, typed[:letters], 16, "1f4fa8", True)
            y += high
        base.im.paste(pad.im)
        window(base, ("Payments, March", "Months"), 0)
        base.box(0, 46, W, 46, "f7f8fa")
        base.text(20, 69, "fx", 17, "8a94a3", True)
        base.box(52, 54, 760, 30, "ffffff", 5, line="cfd6df")
        base.text(64, 69, typed[:letters] or ("" if not filled else typed), 16, "1f4fa8", True)
        if zoom < 1.3:
            base.box(830, 92, 450, 628, "eef2f7")
            base.shadow(866, 140, 378, 210, 16, 14, 0.18)
            base.box(866, 140, 378, 210, "ffffff", 16)
            base.text(894, 178, "Total, March", 20, "5a6678", True)
            base.text(894, 246, f"{total:,}", 72, "1f2733" if total == 18460 else "12805c", True)
            paid = 40 - (4 if total != 18460 else 0)
            base.text(894, 312, f"{paid} payments", 20, "5a6678")
            if only:
                base.shadow(866, 384, 378, 150, 16, 14, 0.18)
                base.box(866, 384, 378, 150, "e0432b" if total == 18460 else "12805c", 16)
                base.text(
                    894, 420, "Paid twice" if total == 18460 else "Taken out", 20, "ffe3dc" if total == 18460 else "d5f5e6", True
                )
                base.text(894, 482, f"{18460 - 15220:,}", 58, "ffffff", True)
        return base.done()

    @lru_cache(maxsize=4)
    def months(march: int) -> Image.Image:
        pad = Pad(ground="f7f8fa")
        pad.shadow(70, 92, 1140, 590, 18, 18, 0.16)
        pad.box(70, 92, 1140, 590, "ffffff", 18)
        pad.text(110, 134, "Paid each month", 26, "1f2733", True)
        for i, (name, v) in enumerate(
            (
                ("October", 14870),
                ("November", 15340),
                ("December", 14620),
                ("January", 15110),
                ("February", 14980),
                ("March", march),
            )
        ):
            x, tall = 130 + i * 178, v / 18460 * 420
            tone = "e0432b" if v > 16000 else "12805c" if i == 5 else "8fb4dc"
            pad.box(x, 630 - tall, 124, tall, tone, 8)
            pad.box(x, 620, 124, 10, tone)
            pad.text(x + 62, 612 - tall, f"{v:,}", 22, "1f2733", i == 5, "mm")
            pad.text(x + 62, 654, name, 18, "5a6678", anchor="mm")
        window(pad, ("Payments, March", "Months"), 1)
        return pad.done()

    at = cues.at
    mouse = (
        (0, 700, 420),
        (at["type"], 690, 200),
        (at["fill"], 770, 224),
        (at["fill"] + 2.4, 770, 700),
        (at["take"], 560, 380),
        (at["take"] + 5, 1000, 600),
    )

    def draw(t: float) -> Image.Image:
        view = cues.view(t)
        if view == "months":
            im = months(18460)
        elif view == "formula":
            letters = max(0, min(len(typed), int((t - at["type"]) * 2.6)))
            im = sheet(letters, 0, False, 0, 18460, 1.5)
        elif view == "found":
            im = sheet(0, round(40 * ease(t, at["fill"], at["fill"] + 2.4)), False, 0, 18460, 1.0)
        elif view in ("double", "after"):
            gone = round(12 * ease(t, at["take"], at["take"] + 0.9)) / 12
            total = 18460 - round(3240 * ease(t, at["fall"], at["fall"] + 1.2) / 90) * 90
            im = sheet(0, 40, True, gone, total, 1.0)
        else:
            im = sheet(0, 0, False, 0, 18460, 1.0)
        return with_pointer(im, t, mouse)

    return dict.fromkeys(("sheet", "months", "formula", "found", "double", "after"), draw)


def pottery() -> Image.Image:
    """The photo on the slow page: three pots on a shelf in warm light."""

    def pot(x: float, tall: float, belly: float, neck: float):
        def far(p):
            q = moved(p, (x, tall / 2, 0))
            v = np.clip(q[1] / tall + 0.5, 0, 1)
            wide = neck + (belly - neck) * np.sin(np.clip(v * 1.15 + 0.12, 0, 1) * math.pi) + 0.012 * np.sin(q[1] * 40)
            return (
                np.maximum(tube(q, wide, tall / 2, 0.05), -tube(moved(q, (0, tall * 0.4, 0)), neck * 0.8, tall * 0.3, 0.02)) * 0.7
            )

        return far

    def glaze(low: str, high: str, line: float):
        return lambda p: mix(linear(low), linear(high), ramp(p[1] + 0.25 * hills(p[0] * 3, p[2] * 3, 3), line, line + 0.06))

    scene = Scene(
        (
            Solid(pot(-1.25, 1.9, 0.72, 0.26), glaze("d9b48c", "1f6f8b", 0.75), 0.1, 70),
            Solid(pot(0.35, 1.15, 0.85, 0.5), glaze("c96f3b", "f3ead8", 0.62), 0.08, 60),
            Solid(pot(1.75, 1.5, 0.5, 0.2), glaze("8c4a2f", "e3a13a", 0.6), 0.1, 70),
        ),
        wood("5a3825", "c08a58"), wall("d9a07a", "7a4636", [(-0.5, 0.2, 0.12, "ffe2b0", 0.5), (0.5, 0.24, 0.09, "ffc98a", 0.5)]),
        (0.2, 0.9, 0), 2.6, sunlight=(2.2, 1.85, 1.4), window=2.2,
    )  # fmt: skip
    return render(scene, Camera((0.5, 1.6, 5.4), (0.2, 0.85, 0), 0.5))


FILES = (
    ("page text", 0.0, 0.2),
    ("fonts", 0.2, 0.3),
    ("colours", 0.2, 0.25),
    ("menu", 0.3, 0.3),
    ("small pictures", 0.5, 0.6),
    ("big picture", 1.3, 8.1),
)


def page_views(cues: Cues, still: dict[str, Image.Image]) -> dict[str, Draw]:
    photo = still["pottery"]
    at = cues.at

    @lru_cache(maxsize=140)
    def page(shown: int, clock: float, whole: float) -> Image.Image:
        """The page in the browser; ``shown`` of 60 strips of the picture are there, the clock counts below."""
        pad = Pad(ground="fbf7f0", fine=2)
        window(pad, ("Pottery class", "Loading chart"), 0)
        pad.box(0, 46, W, 40, "f7f8fa")
        pad.box(100, 52, 900, 28, "e6eaf0", 14)
        pad.text(120, 66, "Pottery class for beginners", 15, "5a6678")
        blank = clock <= 0.15 and shown == 0
        if not blank:
            pad.box(60, 104, 1160, 430, "c9ccd1", 14)
            if shown:
                part = photo.crop((0, 100, BIG[0], 100 + round(BIG[0] * 430 / 1160)))
                part = part.crop((0, 0, part.width, round(part.height * shown / 60)))
                pad.paste(part, 60, 104, 1160, 430 * shown / 60, 14 if shown == 60 else 0)
            if shown < 60:
                pad.d.arc(
                    (*pad.xy(616, 295), *pad.xy(664, 343)), clock * 400, clock * 400 + 270, fill=(255, 255, 255, 255), width=12
                )
            pad.text(60, 572, "Your first bowl in one evening", 34, "3b2a20", True)
            pad.text(60, 614, "Eight people, six evenings, clay and kiln included.", 20, "6b584a")
            pad.box(1040, 562, 180, 54, "c4572e", 27)
            pad.text(1130, 589, "Join a class", 20, "ffffff", True, "mm")
        pad.box(0, 648, W, 72, "232b3a")
        done = clock >= whole
        pad.text(24, 684, "Loaded in" if done else "Loading", 20, "aeb9c9")
        pad.text(134, 684, f"{clock:.1f} s", 36, ("ff6b52" if whole > 5 else "4fd39a") if done else "ffffff", True)
        pad.box(270, 678, 980, 12, "3a4457", 6)
        pad.box(270, 678, max(12, 980 * clock / 9.4), 12, "ff6b52" if whole > 5 else "4fd39a", 6)
        return pad.done()

    @lru_cache(maxsize=40)
    def chart(grown: int, chosen: bool, small: bool) -> Image.Image:
        """The loading chart: one bar for each file."""
        pad = Pad(ground="f7f8fa")
        window(pad, ("Pottery class", "Loading chart"), 1)
        for s in range(10):
            x = 270 + s * 98
            pad.line([(x, 100), (x, 560)], "dde2e9", 1)
            pad.text(x, 84, f"{s} s", 15, "8a94a3", anchor="mm")
        for i, (name, a, long) in enumerate(FILES):
            y = 136 + i * 72
            big = i == 5
            long = 0.5 if big and small else long
            a = 0.7 if big and small else a
            if big and chosen:
                pad.box(16, y - 32, W - 32, 64, "ffe6df" if not small else "dff5ea", 10)
            pad.text(36, y, name, 19, "1f2733", big)
            wide = min(long, max(0.0, grown / 30 * 9.4 - a)) * 98
            pad.box(270 + a * 98, y - 17, max(3, wide), 34, "4fae86" if not big or small else "e0432b", 6)
        if chosen:
            pad.shadow(270, 556, 940, 140, 14, 14, 0.2, 4)
            pad.box(270, 556, 940, 140, "ffffff", 14)
            pad.paste(photo, 286, 570, 199, 112, 8)
            for x, name, value in ((520, "wide", "6,000 px"), (740, "size", "14.8 MB"), (980, "time", "8.1 s")):
                pad.text(x, 598, name, 18, "5a6678")
                pad.text(x, 642, value, 40, "e0432b" if name != "wide" else "1f2733", True)
        return pad.done()

    @lru_cache(maxsize=20)
    def export(k: int) -> Image.Image:
        """The picture is saved again, smaller."""
        pad = Pad(ground="2a303c")
        window(pad, ("Save picture",), 0)
        pad.paste(photo, 40, 84, 800, 450, 8)
        pad.box(870, 84, 370, 596, "363e4d", 12)
        pad.text(896, 122, "Width", 20, "aeb9c9")
        pad.text(896, 164, f"{round(6000 - 4800 * k / 15):,} px", 40, "ffffff", True)
        pad.box(896, 200, 318, 8, "56607a", 4)
        pad.disc(896 + 318 * (1 - 0.8 * k / 15), 204, 13, "4fd39a")
        pad.text(896, 268, "File size", 20, "aeb9c9")
        size = 14.8 * (1 - k / 15) ** 2 + 0.19
        pad.text(896, 326, "190 KB" if k == 15 else f"{min(size, 14.8):.1f} MB", 62, "4fd39a" if k == 15 else "ff6b52", True)
        pad.box(896, 600, 318, 54, "4fd39a" if k == 15 else "56607a", 10)
        pad.text(1055, 627, "Save", 22, "14251d", True, "mm")
        pad.box(40, 566, 800 * (0.02 + 0.98 * (1 - k / 15) ** 2), 40, "ff6b52" if k < 15 else "4fd39a", 6)
        pad.text(40, 636, "size of the file", 18, "aeb9c9")
        return pad.done()

    mouse = (
        (0, 640, 420),
        (at["load"], 72, 66),
        (at["load"] + 3, 900, 560),
        (at["one"], 700, 500),
        (at["save"] + 0.2, 1214, 204),
        (at["save"] + 1.8, 960, 204),
        (at["again"], 72, 66),
        (at["again"] + 3, 1000, 400),
    )

    def draw(t: float) -> Image.Image:
        view = cues.view(t)
        if view == "chart":
            im = chart(round(30 * ease(t, cues.start("chart") + 0.3, cues.start("chart") + 2.5)), t >= at["one"], False)
        elif view == "export":
            im = export(round(15 * ease(t, at["save"] + 0.8, at["save"] + 2.0)))
        elif view == "fast" and t >= at["again"]:
            s = min(1.2, math.floor((t - at["again"]) * 10) / 10)
            im = page(60 if s >= 1.2 else 30 if s >= 1 else 0, max(0.0, s), 1.2)
        elif t < at["load"]:
            im = page(60, 9.4, 9.4)
        else:
            s = min(9.4, math.floor((t - at["load"]) * 10) / 10)
            im = page(round(60 * min(1, max(0.0, (s - 1.3) / 8.1))), max(0.0, s), 9.4)
        return with_pointer(im, t, mouse)

    return dict.fromkeys(("page", "chart", "export", "fast"), draw)


# ---------------------------------------------------------------- the six recordings


@dataclass(frozen=True)
class Made:
    """One recording: what a judge reads about it, what is said over which view, and how the views are drawn."""

    kind: str
    about: str
    profile: str
    script: str  # one line each: view, seconds of silence after it, words
    views: Callable[[Cues, dict[str, Image.Image]], dict[str, Draw]]
    stills: Callable[[], Stills] = dict
    clips: tuple[tuple[str, str, float], ...] = ()  # file, view, seconds


MADE: dict[str, Made] = {
    "screen-sheet": Made(
        "screen recording",
        "The owner of a small print workshop finds with one spreadsheet formula that four invoices were paid twice.",
        "screen-tutorial",
        """
sheet 1.3 Okay, um, so this is, uh, this is my invoice sheet.
sheet 0.9 It's just a normal sheet, nothing special really.
sheet 0.8 I run a small print workshop, and in a month I make about forty payments.
months 1.2 In March the total was, the...
months 0.8 In March the total was too high, eighteen thousand four hundred and sixty, and I couldn't see why.
months 1.2 I used to do this on paper, by the way, in a green folder, and my sister still says the folder was better. Anyway.
formula 0.9 So in the empty column {type}I type count if, then the whole column of invoice numbers, comma, this one invoice number.
formula 1.1 It just tells me how often, wait, let me say that again.
formula 0.7 It just tells me how often this number is in the list.
found 0.6 Now I {fill}pull it down over all the rows. Most of them say one. But look, here is a two!
found 0.8 And another two. Four invoices were paid twice, and nobody noticed.
double 0.7 Together that is three thousand two hundred and forty, just gone.
double 0.5 So I {take}take the four copies out, and now watch the total.
double 1.0 {fall}Eighteen thousand four hundred and sixty becomes fifteen thousand two hundred and twenty.
after 1.1 I wrote to the four suppliers, and three of them paid it back within a week.
after 0.5 So, yeah. That's, um, that's basically it. I think that was everything. Okay.
""",
        sheet_views,
    ),
    "screen-slow-page": Made(
        "screen recording",
        "Someone finds out why their page needs 9.4 seconds to load, one huge picture, and gets it down to 1.2 seconds.",
        "screen-tutorial",
        """
page 1.2 Okay, is it recording? Yes. Um, hi.
page 0.9 So this is, uh, a page I made for a pottery class, and it's kind of about loading.
page 1.0 People told me the page is, the...
page 0.8 People told me the page is broken, because they only see a big grey hole.
page 1.7 So I press {load}reload, and now we wait.
page 1.9 Still grey. You see, it comes in from the top, strip by strip.
page 1.0 There. Nine point four seconds.
page 1.1 I also changed the colours last week, there was a brown I never liked, and I spent a whole evening on it. That has nothing to do with this.
chart 0.7 So I open the loading chart. Every line is one file, and a long bar means a long wait.
chart 1.0 The text is there after, wait, let me say that again.
chart 0.6 The text is there after two tenths of a second, so that's fine.
chart 0.7 But {one}look at this bar. One single picture takes eight point one seconds!
chart 0.8 It's six thousand pixels wide and almost fifteen megabytes, straight from the camera.
export 0.8 So I {save}save it again, twelve hundred pixels wide, and now it's a hundred and ninety kilobytes.
fast 1.3 Same page, same picture. I press {again}reload.
fast 1.1 One point two seconds! From nine point four to one point two, with one file.
fast 0.5 So, um, maybe check your own pictures. And, yeah, I guess that's it. I'll stop here.
""",
        page_views,
        lambda: {"pottery": pottery},
    ),
    "product-lamp": Made(
        "product",
        "Someone shows a desk lamp that folds flat, how bright it is in a dark room, and its weak point, the hinge.",
        "talking-head",
        """
folded 1.4 So, hi, um, this is about a lamp.
folded 1.0 It came in a, uh, in a flat box, grey, with some paper in it.
folded 1.2 I've had this lamp for about, for...
folded 0.7 I've had this lamp for about six weeks now, on my desk and in a tent.
folded 0.8 Folded it is eighteen millimetres thick, so it goes into a bag next to a laptop.
folded 1.2 My bag is falling apart, by the way, one of the zips went in the summer and I keep meaning to fix it.
unfold 1.1 Now I lift the arm, and it, hm, wait, let me say that again.
unfold 0.7 Now I {lift}lift the arm, and it opens in one move, two seconds, no screws.
unfold 0.9 And the arm stays exactly where I leave it.
dark 1.2 But here is what I did not expect. I {dark}switched off every light in the room.
dark 0.7 {low}This is the lowest step, and I can already read a book by it.
dark 1.0 And {high}this is the highest. It lights the whole desk, and it ran for eleven hours on one charge!
hinge 0.5 The weak point is the hinge.
hinge 1.0 I opened and closed it five hundred times, I counted. It still holds, but now it has a small click in it.
after 1.0 It costs, I don't remember exactly, something like forty-five.
after 0.5 So, yeah, would I buy it again? Probably. I think so. That was, um, that was the lamp.
""",
        lamp_views,
        lamp_stills,
        clips=(("hinge.mp4", "clip", 6.0),),
    ),
    "product-bottle": Made(
        "product",
        "Someone tests whether a new drinking bottle leaks: upside down over paper next to their old one, and after a fall.",
        "talking-head",
        """
bottles 1.3 Right, um, so I bought a bottle.
bottles 1.0 It's blue, it's a bottle, you drink from it, so, yeah.
bottles 1.1 The thing is, my last...
bottles 0.8 The thing is, my last bottle leaked in my bag and killed a notebook, so this time I test it first.
test 0.7 Both are full, half a litre of water with blue ink in it, so that we see every drop.
test 0.9 I hang them upside down over white paper, the new one on the left, my old one on the right, and I {wait}wait ten minutes.
test 1.2 The paper is from my neighbour, she used to teach drawing and has a whole cupboard of it. She's lovely. Not important.
result 0.7 Okay, look at the old one. That puddle is as big as a plate, and the bottle lost ninety grams of water!
dry 0.9 And under the new one, nothing. Zero grams. The paper is dry.
drop 1.0 Now I drop it from, wait, let me say that again.
drop 0.6 Now I drop it from one metre, full, on a stone floor.
drop 0.8 {drop}Oh, that was loud!
dent 0.8 It has a dent down here, as big as a coin, and it is still closed.
one 0.9 So it goes over the paper again, another ten minutes, and there is one drop. One.
lids 1.1 The reason is this red ring in the lid. It's four millimetres thick, the old one has only one and a half.
lids 0.5 Um, it's a bit heavy. And, yeah, that's, I think that's all I have on the bottle.
""",
        bottle_views,
        bottle_stills,
        clips=(("lids.mp4", "clip", 6.0),),
    ),
    "talk-bridge": Made(
        "talk",
        "A talk with slides about why a new footbridge began to sway when people walked in step, and how it was repaired.",
        "talking-head",
        """
room 1.4 Good, um, can you hear me at the back? Yes? Okay.
room 1.0 So, I was asked to say something about, well, about bridges.
title 0.8 This footbridge was new, a hundred and forty metres long, and it was open for two days.
title 1.2 I had a much longer talk about the steel, with forty slides, and my daughter fell asleep at slide six, so you get the short one.
push 1.1 When you walk, you push, you...
push 0.8 When you walk, you push down twice a second, but you also push sideways, once to the left, once to the right.
push 1.0 It's a small push, about as much as a bag of, wait, let me say that again.
push 0.8 It's a small push, about as much as two bags of sugar weigh.
crowd 0.8 With ten people nothing happens. {more}With a hundred and fifty, still nothing.
swing 0.6 But then the bridge moves a little, and everybody does the same thing. They step with it, so that they don't fall.
swing 0.8 And now a hundred and seventy people push left together, and right together, once every second!
graph 1.0 It doesn't grow slowly. It's nothing, nothing, and then seven centimetres.
damper 1.0 The repair was thirty dampers under the deck, like the ones in a car, and after that it moved four millimetres.
end 0.5 So, um, that's more or less it. There was one more slide, but, no. Okay. Questions, maybe.
""",
        talk_views,
    ),
    "vlog-lighthouse": Made(
        "vlog",
        "A day out to a lighthouse that turns out to be closed, until the fog lifts and shows the whole coast.",
        "vlog",
        """
train 1.3 Okay, so, um, it's early. It's quarter past six.
train 0.9 I'm on the train, uh, and there's not much to see yet, some fields, some trees.
train 1.1 Today I want to walk, I...
train 0.8 Today I want to walk to a lighthouse, eleven kilometres along the coast, and climb all the way up.
train 1.2 I forgot my sandwiches, by the way. They're on the kitchen table, next to my keys, which is a different problem.
path 0.9 So this is the path. I can see, what, twenty metres? I can hear the sea, but I can't see it.
path 1.0 I've been walking for two, wait, let me say that again.
path 0.9 I've been walking for three hours, and my shoes are completely wet.
tower 0.8 Oh, there it is. There it is!
door 0.6 And it's closed. There's a chain on the door.
note 1.2 Closed until May. Eleven kilometres, for a door.
door 0.9 I sat on the step for twenty minutes, and I was ready to go home.
reveal 0.9 And then I turn around, and {lift}look at this! The fog just lifts, in one minute, and the whole coast is there.
reveal 0.7 I was standing forty metres above the sea the whole time, and I had no idea.
seals 0.9 There are seals down there, nine of them, I counted twice.
back 1.1 If it had been open, I would have been inside, on the stairs, and I would have missed it.
back 0.5 So, um, yeah. My feet hurt. I don't really know how to end this. Bye.
""",
        vlog_views,
        vlog_stills,
        clips=(("window.mp4", "clip-window", 6.0), ("waves.mp4", "clip-waves", 6.0)),
    ),
}


# ---------------------------------------------------------------- making the files


def film(draw: Draw, seconds: float, out: Path, sound: Path | None = None) -> None:
    """Draw the frames, several at a time but in order, and hand them to ffmpeg."""
    order = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{W}x{H}",
        "-r",
        str(DRAWN_FPS),
        "-i",
        "-",
    ]
    order += ["-i", str(sound), "-c:a", "aac", "-b:a", "96k"] if sound else []
    order += [
        "-vf",
        f"scale=out_color_matrix=bt709:out_range=tv,fps={FPS},format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
    ]
    order += ["-crf", "25", "-maxrate", "560k", "-bufsize", "1680k", "-g", "60"]
    order += ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
    order += ["-map_metadata", "-1", "-fflags", "+bitexact", "-movflags", "+faststart", str(out)]
    with subprocess.Popen(order, stdin=subprocess.PIPE) as ffmpeg, ThreadPoolExecutor(THREADS) as pool:
        assert ffmpeg.stdin
        waiting: deque[Future[Image.Image]] = deque()
        for i in range(round(seconds * DRAWN_FPS)):
            waiting.append(pool.submit(draw, i / DRAWN_FPS))
            if len(waiting) > THREADS * 2:
                ffmpeg.stdin.write(waiting.popleft().result().tobytes())
        for frame in waiting:
            ffmpeg.stdin.write(frame.result().tobytes())
        ffmpeg.stdin.close()
        if ffmpeg.wait():
            raise RuntimeError(f"ffmpeg could not write {out.name}")


def one_still(name: str, key: str) -> Image.Image:
    return MADE[name].stills()[key]()


def all_stills(name: str) -> dict[str, Image.Image]:
    """The pictures that take long. Several processes: threads wait for each other here and need three times as long."""
    keys = list(MADE[name].stills())
    if len(keys) < 2:
        return {key: one_still(name, key) for key in keys}
    with ProcessPoolExecutor(THREADS, get_context("spawn")) as pool:
        return dict(zip(keys, pool.map(one_still, [name] * len(keys), keys)))


def make(name: str, folder: Path) -> None:
    """Write the recording ``name`` into the folder: the take, its words, the extra clips."""
    made, seed = MADE[name], zlib.crc32(name.encode())
    cues = speak(made.script, seed)
    views = made.views(cues, all_stills(name))
    with tempfile.TemporaryDirectory() as tmp:
        sound = Path(tmp) / "voice.wav"
        sf.write(sound, voice(cues, seed), RATE, subtype="PCM_16")
        film(lambda t: views[cues.view(t)](t), cues.seconds, folder / "take.mp4", sound)
    for file, view, seconds in made.clips:
        film(views[view], seconds, folder / file)
    words = json.dumps({"source": "made by scripts/taste/made.py", "words": cues.words}, indent=1) + "\n"
    for file in ("transcript.json", "take.json"):
        (folder / file).write_text(words, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    for one in sys.argv[2:] or MADE:
        (Path(sys.argv[1]) / one).mkdir(parents=True, exist_ok=True)
        make(one, Path(sys.argv[1]) / one)
