"""Paints a `direct.Set`: the stage in perspective, every cut-out with its shadow, words that belong to the picture."""

from __future__ import annotations

import functools
import math
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .cut import Cutout
from .direct import FAR, FOOT, HORIZON, SKY, Pose, Set, Words, out, settle

LIGHT = (0.55, 0.16)  # which way a shadow falls on the ground, for each unit of height
MOST = 40  # moments in one frame


@dataclass(frozen=True)
class Look:
    """What the words and shadows of a style are made of."""

    number: str
    label: str
    back: str = ""  # the sheet behind a cut number
    hatch: bool = False  # drawn with a pen
    shadow: str = "#2a1608"
    depth: float = 0.42  # how dark a shadow is
    font: str = ""
    small: str = ""


def _rgb(c: str) -> np.ndarray:
    return np.array([int(c[i : i + 2], 16) for i in (1, 3, 5)], np.float32) / 255


class Film:
    def __init__(self, scene: Set, art: dict[str, Cutout], stage: np.ndarray, look: Look, size: tuple[int, int]):
        self.set, self.look, (self.w, self.h) = scene, look, size
        self.k = size[0] / 1920.0
        self.art = art
        self.levels: dict[str, list[np.ndarray]] = {}
        self.stage, self.horizon = self._stage(stage)
        yy, xx = np.mgrid[0 : self.h, 0 : self.w].astype(np.float32)
        r = np.hypot((xx / self.w - 0.5) * 1.05, yy / self.h - 0.47)
        self.vignette = (1 - 0.34 * np.clip(r - 0.36, 0, 1) ** 1.5)[..., None].astype(np.float32)
        self.xx = (np.arange(self.w, dtype=np.float32) - self.w / 2) / self.k
        self.yy = np.arange(self.h, dtype=np.float32) / self.k
        self.texts = {i: self._word(t) for i, t in enumerate(scene.words)}

    # -------------------------------------------------------------------------------------------- the stage
    def _stage(self, plate: np.ndarray) -> tuple[np.ndarray, float]:
        """The setting at working size, its horizon found, with a grain as fine as the output."""
        img = plate.astype(np.float32) / 255
        h, w = img.shape[:2]
        rows = cv2.GaussianBlur(img.mean((1, 2)).reshape(-1, 1), (1, 5), 0).ravel()
        lo, hi = int(0.40 * h), int(0.72 * h)
        horizon = (lo + int(np.abs(np.diff(rows[lo:hi])).argmax()) + 1) / h
        k = 1.12 * self.w / w
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        rng = np.random.default_rng(3)
        n = rng.normal(0, 1, img.shape[:2]).astype(np.float32)
        s = max(0.6, 0.5 * self.k)
        grain = cv2.GaussianBlur(n, (0, 0), 3.2 * s, sigmaY=0.8 * s) * 2.0 + cv2.GaussianBlur(n, (0, 0), 0.7 * s) * 0.8
        img *= 1 + 0.018 * grain[..., None]
        return (np.clip(img, 0, 1) * 65535 + 0.5).astype(np.uint16), horizon  # half the room of a float

    def _ground(self, cx: float, z: float) -> np.ndarray:
        """Sky and hills follow the camera a little, the ground more the nearer it is."""
        sh, sw = self.stage.shape[:2]
        zy = 1 + (z - 1) * 0.5
        y = HORIZON + (self.yy - HORIZON - 6 * (z - 1)) / zy
        par = np.where(y < HORIZON, FAR, FAR + (1 - FAR) * np.clip((y - HORIZON) / (FOOT - HORIZON), 0, 1.6) ** 0.7)
        zoom = 1 + (z - 1) * np.where(y < HORIZON, 0.5, 0.5 + 0.5 * np.clip((y - HORIZON) / (FOOT - HORIZON), 0, 1))
        u = (cx * par[:, None] + self.xx[None] / zoom[:, None] + 1920 * 0.5) * (sw / (1.12 * 1920))
        above = y / HORIZON * self.horizon * sh
        below = (self.horizon + (y - HORIZON) / (1080 - HORIZON) * (1 - self.horizon) * 0.97) * sh
        v = np.where(y < HORIZON, above, below)
        got = cv2.remap(self.stage, u.astype(np.float32), np.repeat(v[:, None], self.w, 1).astype(np.float32),
                        cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)  # fmt: skip
        return cv2.multiply(got, 1 / 65535, dtype=cv2.CV_32F)

    # -------------------------------------------------------------------------------------------- cut-outs
    def _level(self, art: str, px: float) -> np.ndarray:
        """The cut-out at a size a little over the wanted one."""
        if art not in self.levels:
            row = [self.art[art].rgba]
            while min(row[-1].shape[:2]) > 24:
                row.append(cv2.resize(row[-1], None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA))
            self.levels[art] = row
        row = self.levels[art]
        n = 0
        while n + 1 < len(row) and row[n + 1].shape[0] >= px * 0.98:
            n += 1
        return row[n]

    def _shade(self, art: str) -> np.ndarray:
        return _soft(self, art)

    def _put(self, img: np.ndarray, src: np.ndarray, m: np.ndarray, alpha: float = 1.0, under: float | None = None) -> None:
        """Lays a premultiplied picture over the frame through the 2 x 3 matrix ``m``."""
        h, w = src.shape[:2]
        c = m @ np.array([[0, w, w, 0], [0, 0, h, h], [1, 1, 1, 1]], np.float64)
        x0, y0 = max(0, math.floor(c[0].min()) - 1), max(0, math.floor(c[1].min()) - 1)
        x1, y1 = min(self.w, math.ceil(c[0].max()) + 1), min(self.h, math.ceil(c[1].max()) + 1)
        if under is not None:
            y1 = min(y1, int(under))
        if x1 - x0 < 1 or y1 - y0 < 1:
            return
        m = m.copy()
        m[:, 2] -= (x0, y0)
        got = cv2.warpAffine(src, m, (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        part = img[y0:y1, x0:x1]
        if got.ndim == 2:  # a shadow: it only darkens
            part *= 1 - got[..., None] * alpha * (1 - _rgb(self.look.shadow))
        else:
            part *= 1 - got[..., 3:] * alpha
            part += got[..., :3] * alpha

    def _view(self, x: float, y: float, cx: float, z: float, par: float = 1.0) -> tuple[float, float, float]:
        zoom = 1 + (z - 1) * par
        return (self.w / 2 + (x - cx * par) * zoom * self.k, (HORIZON + (y - HORIZON) * zoom) * self.k, zoom * self.k)

    def _shadow(self, img: np.ndarray, art: str, kind: str, p: Pose, cx: float, z: float) -> None:
        src, pad, unit = self._shade(art)
        h, w = src.shape[:2]
        x, y, k = self._view(p.x, p.ground, cx, z)
        s = p.h * k / unit
        if kind == "item":
            far = min(1.0, p.lift / 420.0)
            s *= 1.0 + 0.25 * far
            a = math.radians(p.turn)
            c, n = math.cos(a) * s, math.sin(a) * s
            # turned, then pressed flat on the ground
            m = np.array([[c, -n, 0], [n * 0.72, c * 0.72, 0]], np.float64)
            m[:, 2] = np.array([x + (0.10 * p.h + 0.45 * p.lift) * k, y - 0.40 * p.h * k + 0.13 * p.h * k]) - m[:, :2] @ (
                w / 2,
                h / 2,
            )
            self._put(img, src, m, self.look.depth * 1.25 * (1 - far) ** 1.5 * p.alpha)
            return
        # what stands throws a long shadow along the ground, and a dark one where it touches it
        lift = max(0.0, 1 - p.lift / 300.0)
        lean = LIGHT[0] * p.sy
        flat = -LIGHT[1] * p.sy
        foot = h - pad
        a = math.radians(p.turn)
        m = np.array([[s * p.sx, -lean * s * -1, 0], [0, flat * s * -1, 0]], np.float64)
        m[0, 1] = -lean * s
        m[1, 1] = -flat * s
        m[:, 2] = np.array([x + math.sin(a) * 0.1 * p.h * k, y - 6 * k]) - m[:, :2] @ (w / 2, foot)
        m = m if flat else m
        self._put(img, src, m, self.look.depth * 0.8 * lift * p.alpha)
        m = np.array([[s * p.sx * 0.94, 0, 0], [0, s * 0.055, 0]], np.float64)
        m[:, 2] = np.array([x + 4 * k, y + 3 * k]) - m[:, :2] @ (w / 2, foot - 0.40 * (h - 2 * pad))
        self._put(img, _foot(self, art), m, self.look.depth * 1.5 * lift * p.alpha)

    def _thing(self, img: np.ndarray, art: str, kind: str, p: Pose, cx: float, z: float, sway: float, t: float) -> None:
        x, y, k = self._view(p.x, p.y, cx, z)
        src = self._level(art, p.h * k)
        h, w = src.shape[:2]
        s = p.h * k / h
        a = math.radians(p.turn)
        c, n = math.cos(a), math.sin(a)
        anchor = (w / 2, h / 2) if kind == "item" else (w / 2, h)
        if kind == "item":
            y -= 0.40 * p.h * k
        m = np.array([[c * s * p.sx, -n * s * p.sy, 0], [n * s * p.sx, c * s * p.sy, 0]], np.float64)
        if sway:  # the whole picture leans in a light wind, its top the most
            m[0, 1] += -sway * s * 0.012 * (math.sin(2 * math.pi * t / 3.4) + 0.4 * math.sin(2 * math.pi * t / 1.9 + 1))
        m[:, 2] = np.array([x, y]) - m[:, :2] @ anchor
        under = None if p.under is None else self._view(p.x, p.under, cx, z)[1] + 0.05 * p.h * k
        self._put(img, src, m, p.alpha, under)

    # -------------------------------------------------------------------------------------------- words
    def _word(self, t: Words) -> list[tuple[np.ndarray, np.ndarray, float, float, float]]:
        """Each letter of a number, each word of a label: its picture, its shadow, where it stands and its size."""
        up = 1.25 * self.k
        big = t.role == "number"
        face = self.look.font if big else self.look.small
        probe = ImageFont.truetype(face, 1000)
        cap = -probe.getbbox("H", anchor="ls")[1]
        font = ImageFont.truetype(face, round(t.size * up * 1000 / cap))
        parts = list(t.text) if big else [w + " " for w in t.text.split()]
        made, x = [], 0.0
        pad = round(34 * up)
        for i, part in enumerate(parts):
            l, a, r, b = font.getbbox(part.rstrip() or part, anchor="ls")
            size = (max(1, r - l) + 2 * pad, max(1, b - a) + 2 * pad)
            mask = Image.new("L", size, 0)
            ImageDraw.Draw(mask).text((pad - l, pad - a), part.rstrip() or part, font=font, fill=255, anchor="ls")
            m = np.asarray(mask, np.float32) / 255
            made.append((*self._letter(m, big, i, up), x + (l - pad) / up, (a - pad) / up, up))
            x += (font.getlength(part)) / up + (0.012 * t.size if big else 0)
        return made

    def _letter(self, m: np.ndarray, big: bool, i: int, up: float) -> tuple[np.ndarray, np.ndarray]:
        look = self.look
        h, w = m.shape
        rng = np.random.default_rng(40 + i)
        noise = rng.normal(0, 1, (h, w)).astype(np.float32)
        s = max(0.6, 0.5 * up)
        fibre = cv2.GaussianBlur(noise, (0, 0), 3 * s, sigmaY=0.8 * s) * 2 + cv2.GaussianBlur(noise, (0, 0), 0.8 * s)
        ink = _rgb(look.number if big else look.label)
        if look.hatch:
            yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
            inner = cv2.erode(m, np.ones((3, 3), np.uint8), iterations=max(1, round(2.6 * up)))
            wave = np.sin((yy + 0.35 * xx) * 2 * math.pi / (7.5 * up) + 0.35 * fibre)
            heavy = -0.55 + 1.25 * np.clip((yy / h - 0.2) * 0.9 + (xx / w - 0.3) * 0.5, 0, 1)
            line = np.clip((wave + heavy) * 1.5 * up + 0.5, 0, 1)
            fill = ink[None, None] * (1 + 0.05 * fibre[..., None])
            fill = fill * (1 - 0.62 * (line * inner)[..., None]) if big else fill
            edge = (m - inner)[..., None] if big else 0.0
            rgb = fill * (1 - edge) + _rgb(look.label) * edge
            a = m
        else:
            soft = cv2.GaussianBlur(m, (0, 0), 1.6 * up)
            gx, gy = cv2.Sobel(soft, cv2.CV_32F, 1, 0) * up, cv2.Sobel(soft, cv2.CV_32F, 0, 1) * up
            lit = np.clip((gx + gy) * 0.55, -0.5, 0.6)  # its edge takes the light from the upper left
            rgb = ink[None, None] * (1 + 0.055 * fibre[..., None]) + (0.42 * lit)[..., None] * (1.0 if big else 0.4)
            a = m
            if big and look.back:
                n = max(1, round(7 * up))
                wide = cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * n + 1, 2 * n + 1)))
                drop = cv2.GaussianBlur(np.roll(m, (round(5 * up), round(5 * up)), (0, 1)), (0, 0), 3.5 * up)
                under = _rgb(look.back)[None, None] * (1 + 0.05 * fibre[..., None]) * (1 - 0.55 * drop[..., None])
                rgb = rgb * m[..., None] + under * (1 - m[..., None])
                a = np.maximum(m, wide)
        rgba = np.concatenate([np.clip(rgb, 0, 1) * a[..., None], a[..., None]], -1).astype(np.float32)
        near = cv2.GaussianBlur(a, (0, 0), 3.0 * up)
        far = cv2.GaussianBlur(a, (0, 0), 10.0 * up)
        return rgba, (0.55 * near + 0.45 * far).astype(np.float32)

    def _write(self, img: np.ndarray, i: int, t: float, cx: float, z: float) -> None:
        word = self.set.words[i]
        gone = 1 - (t - word.until) / (0.22 * self.set.fps)
        if t < word.f - 0.5 or gone <= 0:
            return
        big = word.role == "number"
        for n, (rgba, shade, dx, dy, up) in enumerate(self.texts[i]):
            u = (t - word.f + 0.5 - n * (0.8 if big else 1.6)) / (0.20 * self.set.fps)
            if u <= 0:
                continue
            g = settle(u, 1.5)
            x, y, k = self._view(word.x + dx, word.y + dy, cx, z, SKY)
            h, w = rgba.shape[:2]
            s = k / up * (0.55 + 0.45 * g)
            a = math.radians((1 - out(u)) * (-14 if n % 2 else 11)) if big else 0.0
            c, q = math.cos(a) * s, math.sin(a) * s
            m = np.array([[c, -q, 0], [q, c, 0]], np.float64)
            mid = np.array([x + w / up * k / 2, y + h / up * k / 2 + (1 - out(u)) * 46 * k])
            m[:, 2] = mid - m[:, :2] @ (w / 2, h / 2)
            fade = min(1.0, u * 2.5, gone)
            if not self.look.hatch:  # it hangs a little before the sky
                d = m.copy()
                off = (7 if big else 2.5) + 26 * (1 - out(u))
                d[:, 2] += (off * k, 1.25 * off * k)
                self._put(img, shade, d, 0.62 * self.look.depth / 0.42 * fade * (1.0 if big else 0.55))
            self._put(img, rgba, m, fade)

    # -------------------------------------------------------------------------------------------- a frame
    def moment(self, t: float, base: np.ndarray | None = None, going: frozenset[int] | None = None) -> np.ndarray:
        """What is seen at ``t``. With ``going`` alone: all but those things, only their shadows. With ``base`` as well:
        those things and the words, over it."""
        cx, z = self.set.camera(t)
        there = []
        for th in self.set.things:
            if base is not None and going is not None and th.key not in going:
                continue
            p = th.pose(t)
            if p is None or p.h < 1:
                continue
            wide, high = self.art[th.art].shape
            if abs((p.x - cx) * z) <= 960 + 1.6 * p.h * max(1.0, wide / high):
                there.append((th.row, th.key, th, p))
        there.sort(key=lambda r: r[:2])
        second = t / self.set.fps
        if base is None:
            img = self._ground(cx, z)
            for _, _, th, p in there:
                if th.kind == "stand" or p.lift > 0:
                    self._shadow(img, th.art, th.kind, p, cx, z)
            for _, key, th, p in there:
                if p.lift <= 0 and (going is None or key not in going):
                    if th.kind == "item":
                        self._shadow(img, th.art, th.kind, p, cx, z)
                    self._thing(img, th.art, th.kind, p, cx, z, th.sway, second)
            if going is not None:
                return img
        else:
            img = base.copy()
        for _, _, th, p in there:
            if p.lift > 0 or base is not None:
                self._thing(img, th.art, th.kind, p, cx, z, th.sway, second)
        for i in range(len(self.set.words)):  # last: nothing ever passes before a word
            self._write(img, i, t, cx, z)
        return img

    def going(self, f: float) -> frozenset[int] | None:
        """The things that move during a frame, when all else, the camera too, is at rest; none when it is not."""
        (x0, z0), (x1, z1) = self.set.camera(f), self.set.camera(f + 0.5)
        if (abs(x1 - x0) + 960 * abs(z1 - z0)) * self.k > 0.8:
            return None
        keys = set()
        for th in self.set.things:
            a, b = th.pose(f), th.pose(f + 0.5)
            if a != b or (a is not None and a.lift > 0):
                if th.kind == "stand":
                    return None
                keys.add(th.key)
        return frozenset(keys)

    def moments(self, f: float) -> int:
        """How often a frame is looked at: as fast as its fastest thing goes, over half a frame."""
        (x0, z0), (x1, z1) = self.set.camera(f), self.set.camera(f + 0.5)
        far = abs(x1 - x0) + 960 * abs(z1 - z0)
        for th in self.set.things:
            a, b = th.pose(f), th.pose(f + 0.5)
            if a is not None and b is not None and abs(a.x - x0) < 1200:
                far = max(far, math.hypot(b.x - a.x - (x1 - x0), b.y - a.y), abs(b.turn - a.turn) / 57.3 * 0.5 * a.h)
        return int(min(MOST, max(1, math.ceil(far * self.k / 5.0))))

    def frame(self, f: int) -> np.ndarray:
        n = self.moments(f)
        going = self.going(f) if n > 2 else None
        base = None if going is None else self.moment(f + 0.25, going=going)
        img = self.moment(f + 0.0, base, going) if base is not None else self.moment(f + 0.0)
        for i in range(1, n):
            img += self.moment(f + 0.5 * i / n, base, going if base is not None else None)
        img *= self.vignette * (255 / n)
        img += np.random.default_rng(f).random((self.h, self.w, 1), np.float32)
        return np.clip(img, 0, 255, out=img).astype(np.uint8)


@functools.lru_cache(maxsize=128)
def _soft(film: Film, art: str) -> tuple[np.ndarray, int, float]:
    """A blurred silhouette, its margin, and the height of the picture in it."""
    a = film.art[art].rgba[..., 3]
    s = 220.0 / a.shape[0]
    a = cv2.resize(a, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    pad = 26
    a = cv2.copyMakeBorder(a, pad, pad, pad, pad, cv2.BORDER_CONSTANT)
    return cv2.GaussianBlur(a, (0, 0), 7.0), pad, 220.0


@functools.lru_cache(maxsize=128)
def _foot(film: Film, art: str) -> np.ndarray:
    """The part of the silhouette near the ground, drawn up to a whole height: the dark line of contact."""
    src, pad, _ = _soft(film, art)
    a = film.art[art].rgba[..., 3]
    low = a[int(0.94 * a.shape[0]) :].max(0)
    row = cv2.resize(low.reshape(1, -1), (src.shape[1] - 2 * pad, 1), interpolation=cv2.INTER_AREA)
    m = np.zeros_like(src)
    m[pad + 40 : -pad - 40, pad:-pad] = row
    return cv2.GaussianBlur(m, (0, 0), 16.0, sigmaY=30.0) * 1.0
