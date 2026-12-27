"""Paints a `direct.Set`: the stage, every cut-out with its shadow, and words that belong to the picture.

The shutter is open for half a frame. Instead of painting the whole picture again for each moment of it, every layer is
painted once and blurred by its own way: the stage and what rests on it along the camera's move, what flies by the mean
of its moments on a small patch. `Film.truth` is the slow way, for the comparison.

Invariants:
- The fast picture is the slow one. Test: tests/test_scenes_tableau.py::test_the_fast_picture_is_the_slow_one
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from . import land, letters
from .cut import Cutout
from .direct import FAR, FOOT, GONE_S, HORIZON, SKY, Cam, Item, Pose, Set, Steam, Thing, out, seen, settle
from .look import Look, rgb

LEAN = (0.55, 0.16)  # which way a shadow falls on the ground, for each unit of height
OPEN = 0.5  # of a frame
STEP = 1.3, 1.1  # output pixels between two moments of something that flies: these, and so many for each 1920 of the width
MOST = 32
MOST_IN = 10  # the same for a camera that goes in or out
Matrix = np.ndarray


class Film:
    def __init__(self, scene: Set, art: dict[str, Cutout], look: Look, size: tuple[int, int]):
        self.set, self.look, (self.w, self.h) = scene, look, size
        self.win = scene.window
        self.k = size[0] / self.win.w
        self.art = art
        self.levels = {n: _levels(c.rgba) for n, c in art.items()}
        self.soft = {n: _soft(c.rgba[..., 3]) for n, c in art.items()}
        self.feet = {n: _foot(c.rgba[..., 3], self.soft[n].shape) for n, c in art.items() if "#" not in n}
        self.sky = land.sky(look, *size, self.win)
        self.strips = land.strips(look, scene, self.k)
        self.wet = scene.ground == "water"
        far = 0.0 if scene.pivot == HORIZON else 300.0  # that camera also goes back, and sees more of it
        self.ground = land.ground(look, self.k, self.wet, self.win.y + self.win.h + far)
        self.waves = land.waves(look, scene, self.k) if self.wet else []
        self.words = [letters.parts(w.text, w.size, w.role, look, self.k) for w in scene.words]
        self._finish()

    def _finish(self) -> None:
        """The corners a little darker, and the colour of a shadow."""
        yy, xx = np.mgrid[0 : self.h, 0 : self.w].astype(np.float32)
        r = np.hypot((xx / self.w - 0.5) * 1.05, yy / self.h - 0.47)
        dim = 1 - 0.34 * np.clip(r - 0.36, 0, 1) ** 1.5
        self.dim = cv2.merge([(dim * 255 + 0.5).astype(np.uint8)] * 3)
        tint = 1 - rgb(self.look.shadow)
        self.tint = (255 - np.arange(256)[:, None] * tint[None] + 0.5).astype(np.uint8).reshape(256, 1, 3)

    # -------------------------------------------------------------------------------------------- laying one over another
    def _bounds(self, m: Matrix, w: int, h: int) -> tuple[int, int, int, int]:
        c = m @ np.array([[0, w, w, 0], [0, 0, h, h], [1, 1, 1, 1]], np.float64)
        return math.floor(c[0].min()) - 1, math.floor(c[1].min()) - 1, math.ceil(c[0].max()) + 1, math.ceil(c[1].max()) + 1

    def _inside(self, box: tuple[int, int, int, int], under: float | None = None) -> tuple[int, int, int, int] | None:
        x0, y0, x1, y1 = max(0, box[0]), max(0, box[1]), min(self.w, box[2]), min(self.h, box[3])
        if under is not None:
            y1 = min(y1, int(under))
        return (x0, y0, x1, y1) if x1 - x0 >= 1 and y1 - y0 >= 1 else None

    def _put(self, img: np.ndarray, src: np.ndarray, m: Matrix, alpha: float = 1.0, under: float | None = None) -> None:
        """A premultiplied picture over ``img`` (three channels, or four for a layer) through the 2 x 3 matrix ``m``."""
        box = self._inside(self._bounds(m, src.shape[1], src.shape[0]), under)
        if box is not None:
            got = _warp(src, m, box)
            if alpha < 1:
                got = cv2.convertScaleAbs(got, alpha=alpha)
            _over(img[box[1] : box[3], box[0] : box[2]], got)

    def _darken(self, imgs: list[np.ndarray], src: np.ndarray, m: Matrix, alpha: float) -> None:
        """A shadow: it only darkens, each picture of ``imgs`` alike."""
        box = self._inside(self._bounds(m, src.shape[1], src.shape[0]))
        if box is None or alpha <= 0.004:
            return
        got = cv2.convertScaleAbs(_warp(src, m, box), alpha=alpha)
        keep = cv2.LUT(cv2.merge([got, got, got]), self.tint)
        for img in imgs:
            part = img[box[1] : box[3], box[0] : box[2]]
            if part.shape[2] == 4:
                keep = cv2.merge([*cv2.split(keep), np.full(got.shape, 255, np.uint8)])
            cv2.multiply(part, keep, part, 1 / 255)

    # -------------------------------------------------------------------------------------------- the stage
    def _stage(self, f: float, a: Cam, b: Cam) -> np.ndarray:
        """Sky, hills and ground, each at its own speed and blurred along it."""
        cam, far = Cam(*((p + q) / 2 for p, q in zip(a, b))), abs(b[0] - a[0]) * self.k
        img = self.sky.copy()
        for s in self.strips:
            x, y, zoom = seen(s.x + s.drift * f, s.y, cam, s.par)
            r = zoom / land.WIDE
            m = np.array([[r, 0, (x - self.win.x) * self.k], [0, r, (y - self.win.y) * self.k]], np.float64)
            box = self._inside(self._bounds(m, s.rgba.shape[1], s.rgba.shape[0]))
            if box is not None:
                got = _along(_warp(s.rgba, m, box), far * s.par)
                _over(img[box[1] : box[3], box[0] : box[2]], got)
        self._ground(img, cam, far)
        for s in self.waves[:-1]:
            self._wave(img, s, f, cam)
        return img

    def _wave(self, img: np.ndarray, s: land.Strip, f: float, cam: Cam) -> None:
        x, y, zoom = seen(s.x + s.drift * f, s.y + 2.5 * math.sin(2 * math.pi * f / self.set.fps / 2.6 + s.y), cam, s.par)
        r = zoom / land.WIDE
        self._put(img, s.rgba, np.array([[r, 0, (x - self.win.x) * self.k], [0, r, (y - self.win.y) * self.k]], np.float64))

    def _ground(self, img: np.ndarray, cam: Cam, far: float) -> None:
        """The ground lies flat: the nearer a row, the faster it goes by."""
        cx, z, up = cam
        top = math.floor((HORIZON - up * FAR - self.win.y) * self.k)
        h, k = self.h - top, self.k
        slope = (1 - FAR) / (FOOT - HORIZON)

        w, n = self.w, self.ground.shape[1]
        if self.set.pivot == HORIZON:  # the camera only goes along and closer: four corners say it all

            def spot(x: float, row: float) -> tuple[float, float]:
                """Where a point of the picture is on the ground's sheet."""
                y = (row + top) / k + self.win.y
                near = FAR + slope * (y - HORIZON)
                zoom = 1 + (z - 1) * near
                return ((cx * near + (x / k + self.win.x - 960) / zoom) * k, max(0.0, (y - HORIZON) / zoom) * k)

            at = [(0, 0), (w, 0), (0, h), (w, h)]
            to = np.float32([spot(*p) for p in at])
            to[:, 0] -= math.floor(to[0, 0] / n) * n
            m = cv2.getPerspectiveTransform(np.float32(at), to)
            got = cv2.warpPerspective(
                self.ground, m, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_WRAP
            )
        else:  # it also looks up, the more the closer it is: each row of the picture is one row of the sheet (see `seen`)
            y = (np.arange(h) + top) / k + self.win.y - HORIZON
            a, b, c = (z - 1) * slope, 1 + (z - 1) * FAR - up * slope, -up * FAR - y
            deep = 2 * -c / (b + np.sqrt(np.maximum(b * b - 4 * a * c, 1e-9)))
            near = FAR + slope * deep
            x = cx * near[:, None] + (np.arange(w)[None] / k + self.win.x - 960) / (1 + (z - 1) * near)[:, None]
            row = np.broadcast_to(np.maximum(0.0, deep * k)[:, None], x.shape)
            got = cv2.remap(
                self.ground, (x * k % n).astype(np.float32), row.astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP
            )
        if far * FAR >= 1:
            wide = [_odd(far * (FAR + slope * (y / k))) for y in range(h)]
            y = 0
            while y < h:
                e = y
                while e < h and wide[e] == wide[y]:
                    e += 1
                got[y:e] = cv2.blur(got[y:e], (wide[y], 1), borderType=cv2.BORDER_REFLECT_101)
                y = e
        img[top:] = got

    # -------------------------------------------------------------------------------------------- shadows and cut-outs
    def _shadow(self, imgs: list[np.ndarray], art: str, kind: str, p: Pose, cam: Cam, much: float = 1.0) -> None:
        src = self.soft[art]
        h, w = src.shape
        x, y, zoom = seen(p.x, p.ground, cam)
        x, y, k = (x - self.win.x) * self.k, (y - self.win.y) * self.k, zoom * self.k
        s = p.h * k / SOFT
        if kind == "item":
            far = min(1.0, p.lift / 420.0)
            s *= 1.0 + 0.25 * far
            a = math.radians(p.turn)
            c, n = math.cos(a) * s, math.sin(a) * s
            m = np.array([[c, -n, 0], [n * 0.72, c * 0.72, 0]], np.float64)  # turned, then pressed flat on the ground
            m[:, 2] = np.array([x + (0.10 * p.h + 0.45 * p.lift) * k, y - 0.27 * p.h * k]) - m[:, :2] @ (w / 2, h / 2)
            self._darken(imgs, src, m, self.look.depth * 1.25 * (1 - far) ** 1.5 * p.dark)
            return
        # what stands throws a long shadow along the ground, and a dark one where it touches it
        near = much * p.dark * max(0.0, 1 - p.lift / 300.0)
        foot = h - EDGE
        m = np.array([[s * p.sx, -LEAN[0] * p.sy * s, 0], [0, LEAN[1] * p.sy * s, 0]], np.float64)
        m[:, 2] = np.array([x + math.sin(math.radians(p.turn)) * 0.1 * p.h * k, y - 6 * k]) - m[:, :2] @ (w / 2, foot)
        self._darken(imgs, src, m, self.look.depth * 0.8 * near)
        m = np.array([[s * p.sx * 0.94, 0, 0], [0, s * 0.055, 0]], np.float64)
        m[:, 2] = np.array([x + 4 * k, y + 3 * k]) - m[:, :2] @ (w / 2, foot - 0.40 * (h - 2 * EDGE))
        self._darken(imgs, self.feet[art], m, self.look.depth * 1.5 * near)

    def _place(self, th: Thing, p: Pose, cam: Cam, t: float) -> tuple[int, Matrix, float | None]:
        """Which size of the cut-out is used, the way it is laid down, and the line under which it is hidden."""
        x, y, zoom = seen(p.x, p.y, cam)
        x, y, k = (x - self.win.x) * self.k, (y - self.win.y) * self.k, zoom * self.k
        row = self.levels[th.art]
        n = 0
        while n + 1 < len(row) and row[n + 1].shape[0] >= p.h * k * 0.98:
            n += 1
        h, w = row[n].shape[:2]
        s = p.h * k / h
        a = math.radians(p.turn)
        c, q = math.cos(a), math.sin(a)
        m = np.array([[c * s * p.sx, -q * s * p.sy, 0], [q * s * p.sx, c * s * p.sy, 0]], np.float64)
        if th.sway:  # it leans in a light wind, its top the most
            m[0, 1] -= th.sway * s * 0.012 * (math.sin(2 * math.pi * t / 3.4) + 0.4 * math.sin(2 * math.pi * t / 1.9 + 1))
        mid = {"item": 0.40, "wheel": 0.5}.get(th.kind, 0.0)  # it turns round its middle
        m[:, 2] = np.array([x, y - mid * p.h * k]) - m[:, :2] @ (w / 2, h / 2 if mid else h)
        return (
            n,
            m,
            None
            if p.under is None
            else ((seen(p.x, p.under, cam)[1] - self.win.y) * self.k + (0.0 if p.flat else 0.05 * p.h * k)),
        )

    def _moving(self, img: np.ndarray, th: Thing, f: float, open_: float, n: int) -> None:
        """The mean of ``n`` moments of one thing, over ``img``."""
        rows, pale = [], 1.0
        for i in range(n):
            t = f + open_ * (i + 0.5) / n
            if (p := th.pose(t)) is not None and p.h >= 1:
                pale = p.alpha
                rows.append(self._place(th, p, self.set.camera(t), t / self.set.fps))
        if not rows:
            return
        if len(rows) == n == 1:
            self._put(img, self.levels[th.art][rows[0][0]], rows[0][1], pale, under=rows[0][2])
            return
        level = min(r[0] for r in rows)
        src = self.levels[th.art][level]
        ms = []
        for got, m, _ in rows:  # all from one size of it
            m = m.copy()
            m[:, :2] *= np.array(
                [self.levels[th.art][got].shape[1] / src.shape[1], self.levels[th.art][got].shape[0] / src.shape[0]]
            )
            ms.append(m)
        boxes = np.array([self._bounds(m, src.shape[1], src.shape[0]) for m in ms])
        box = self._inside((*boxes[:, :2].min(0).tolist(), *boxes[:, 2:].max(0).tolist()))  # type: ignore[arg-type]
        if box is None:
            return
        total = np.zeros((box[3] - box[1], box[2] - box[0], 4), np.uint16)
        for m, (_, _, under) in zip(ms, rows):
            got = _warp(src, m, box)
            if under is not None:
                got[max(0, int(under) - box[1]) :] = 0
            cv2.add(total, got, total, dtype=cv2.CV_16U)
        _over(img[box[1] : box[3], box[0] : box[2]], cv2.convertScaleAbs(total, alpha=pale / n))

    # -------------------------------------------------------------------------------------------- words and steam
    def _write(self, img: np.ndarray, i: int, t: float, cam: Cam) -> bool:
        """The words as they are at ``t``; whether they are in the picture."""
        word, look, fps = self.set.words[i], self.look, self.set.fps
        gone = 1 - (t - word.until) / (GONE_S * fps)
        if t < word.f - 0.5 or gone <= 0:
            return False
        big = word.role == "number"
        for n, part in enumerate(self.words[i]):
            u = (t - word.f + 0.5 - n * (0.8 if big else 1.6)) / (0.20 * fps)
            if u <= 0:
                continue
            x, y, zoom = seen(word.x + part.x, word.y + part.y, cam, word.par)
            x, y, k = (x - self.win.x) * self.k, (y - self.win.y) * self.k, zoom * self.k
            h, w = part.rgba.shape[:2]
            s = k / part.up * (0.55 + 0.45 * settle(u, 1.5))
            a = math.radians((1 - out(u)) * (-14 if n % 2 else 11)) if big else 0.0
            c, q = math.cos(a) * s, math.sin(a) * s
            m = np.array([[c, -q, 0], [q, c, 0]], np.float64)
            m[:, 2] = np.array([x + w / part.up * k / 2, y + h / part.up * k / 2 + (1 - out(u)) * 46 * k]) - m[:, :2] @ (
                w / 2,
                h / 2,
            )
            fade = min(1.0, u * 2.5, gone)
            if not look.pen:  # it hangs a little before the sky
                d = m.copy()
                off = (3.0 + 4.0 * min(1.0, word.size / 200)) + 26 * (1 - out(u))
                d[:, 2] += (off * k, 1.25 * off * k)
                if img.shape[2] == 3:
                    self._darken([img], part.shade, d, 0.62 * fade)
                else:  # on a layer of its own the shadow is a dark film
                    film = [cv2.convertScaleAbs(part.shade, alpha=float(v)) for v in rgb(look.shadow)]
                    self._put(img, cv2.merge([*film, part.shade]), d, 0.62 * fade)
            self._put(img, part.rgba, m, fade)
        return True

    def _steam(self, img: np.ndarray, s: Steam, t: float, cam: Cam) -> None:
        """Three slow curls over something hot."""
        age = (t - s.f) / self.set.fps
        if age <= 0:
            return
        k = self.k
        x, y, zoom = seen(s.x, s.y, cam)
        half, high = round(170 * zoom * k), round((s.high + 30) * zoom * k)
        a = np.zeros((high, 2 * half), np.uint8)
        k *= zoom
        for i, (dx, tall, wide) in enumerate(((-62, 0.74, 10), (4, 1.0, 13), (66, 0.66, 9))):
            grown = out((age - 0.16 * i) / 0.9)
            if grown <= 0:
                continue
            v = np.linspace(0, grown, 40)
            side = dx + (8 + 24 * v) * np.sin(2 * math.pi * (1.15 * v - 0.42 * age) + 1.7 * i) * np.minimum(1, v * 3)
            thick = wide * np.sin(math.pi * np.clip(v / max(grown, 1e-3), 0, 1)) ** 0.7
            yy = high - 6 * k - v * tall * s.high * k
            mid = half + side * k
            if self.look.pen:
                p = np.stack([mid, yy], 1)
                cv2.polylines(a, [np.int32(p * 16)], False, 190, max(1, round(2.0 * k)), cv2.LINE_AA, 4)
            else:
                p = np.concatenate([np.stack([mid - thick * k, yy], 1), np.stack([mid + thick * k, yy], 1)[::-1]])
                cv2.fillPoly(a, [np.int32(p * 16)], 235, cv2.LINE_AA, 4)
        m = np.array([[1, 0, (x - self.win.x) * self.k - half], [0, 1, (y - self.win.y) * self.k - high + 6 * k]], np.float64)
        if not self.look.pen:
            d = m.copy()
            d[:, 2] += (4 * k, 5 * k)
            self._darken([img], cv2.GaussianBlur(a, (0, 0), 4 * k), d, 0.30)
        colour = rgb(self.look.line if self.look.pen else self.look.cloud)
        self._put(img, cv2.merge([*(cv2.convertScaleAbs(a, alpha=float(c)) for c in colour), a]), m)

    # -------------------------------------------------------------------------------------------- a frame
    def paint(self, f: float, open_: float = OPEN) -> np.ndarray:
        """The picture while the shutter is open from ``f`` on for ``open_`` of a frame."""
        a, b, cam = self.set.camera(f), self.set.camera(f + open_), self.set.camera(f + open_ / 2)
        near = abs(b.zoom - a.zoom) / cam.zoom * 0.5 * max(self.w, self.h)  # how far the edges of the picture go outwards
        if (n := min(MOST_IN, math.ceil(near / (STEP[0] + STEP[1] * self.k)))) > 1:  # no layer is blurred that way: moments
            total = np.zeros((self.h, self.w, 3), np.uint16)
            for i in range(n):
                cv2.add(total, self.paint(f + open_ * i / n, open_ / n), total, dtype=cv2.CV_16U)
            return cv2.convertScaleAbs(total, alpha=1 / n)
        mid, second = f + open_ / 2, (f + open_ / 2) / self.set.fps
        far = abs(b[0] - a[0]) * self.k * cam.zoom
        img = self._stage(mid, a, b)
        there: list[tuple[Thing, Pose, int]] = []
        for th in self.set.things:
            p = th.pose(mid) or th.pose(f + open_)
            if p is None or p.h < 1:
                continue
            aspect = self.art[th.art].shape[0] / self.art[th.art].shape[1]
            if abs((p.x - cam.x) * cam.zoom) <= 960 + 1.6 * p.h * max(1.0, aspect):
                there.append((th, p, self._speed(th, f, open_, a, b)))
        there.sort(key=lambda r: (r[0].row, r[0].key))
        fast = far >= 1.0
        floor = np.full((self.h, self.w, 3), 255, np.uint8) if fast else img  # what the shadows leave of the light
        for th, p, _ in there:
            if th.kind != "float" and (th.kind == "stand" or p.lift > 0):
                self._shadow([floor], th.art, th.kind, p, cam)
        layer: np.ndarray | None = None
        flat = [th for th in there if th[1].lift <= 0]
        if fast:  # all shadows of what rests, on the ground at once
            for th, p, _ in flat:
                if th.kind == "item":
                    self._shadow([floor], th.art, th.kind, p, cam)
            top = round((HORIZON - self.win.y - 260) * self.k)
            cv2.multiply(img[top:], _along(floor[top:], far), img[top:], 1 / 255)
        for th, p, n in flat:
            if n > 1 and not (fast and isinstance(th.pose, Item)):
                if layer is not None:
                    _over(img, _along(layer, far))
                    layer = None
                self._moving(img, th, f, open_, n)
                continue
            if fast and layer is None:
                layer = np.zeros((self.h, self.w, 4), np.uint8)
            to = img if layer is None else layer
            if th.kind == "item":
                self._shadow([to], th.art, th.kind, p, cam)
            level, m, under = self._place(th, p, cam, second)
            self._put(to, self.levels[th.art][level], m, p.alpha, under=under)
        if layer is not None:
            _over(img, _along(layer, far))
        if self.waves:  # the nearest one is before what floats
            self._wave(img, self.waves[-1], mid, cam)
        for s in self.set.steam:
            self._steam(img, s, mid, cam)
        for th, p, n in there:
            if p.lift > 0:
                self._moving(img, th, f, open_, n)
        self._text(img, mid, cam, far if fast else 0.0)
        cv2.multiply(img, self.dim, img, 1 / 255)
        return img

    def _text(self, img: np.ndarray, t: float, cam: Cam, far: float) -> None:
        if far < 1:
            for i in range(len(self.words)):
                self._write(img, i, t, cam)
            return
        for par in sorted({w.par for w in self.set.words}):
            layer = np.zeros((self.h, self.w, 4), np.uint8)
            if any([self._write(layer, i, t, cam) for i, w in enumerate(self.set.words) if w.par == par]):
                end = round((HORIZON - self.win.y) * self.k) if par == SKY else self.h  # only in the sky
                _over(img[:end], _along(layer[:end], far * par))

    def _speed(self, th: Thing, f: float, open_: float, a: Cam, b: Cam) -> int:
        """How many moments of it make its blur."""
        if open_ <= 0:
            return 1
        p, q = th.pose(f), th.pose(f + open_)
        if p is None or q is None:
            return 6
        if p == q and abs(b[0] - a[0]) * self.k < 1:
            return 1
        (x0, y0, z0), (x1, y1, z1) = seen(p.x, p.y, a), seen(q.x, q.y, b)
        far = math.hypot(x1 - x0, y1 - y0) + 0.5 * abs(q.h * z1 - p.h * z0) + abs(math.radians(q.turn - p.turn)) * 0.5 * q.h
        return int(min(MOST, max(1, math.ceil(far * self.k / (STEP[0] + STEP[1] * self.k)))))

    def frame(self, f: int) -> np.ndarray:
        return self.paint(float(f))

    def truth(self, f: int, n: int = 48) -> np.ndarray:
        """The same frame the slow way: the mean of ``n`` whole pictures."""
        total = np.zeros((self.h, self.w, 3), np.float32)
        for i in range(n):
            total += self.paint(f + OPEN * (i + 0.5) / n, 0.0)
        return (total / n + 0.5).astype(np.uint8)


SOFT, EDGE = 220.0, 26  # the height of a silhouette for shadows, and its margin


def _odd(v: float) -> int:
    return 2 * int(v / 2 + 0.25) + 1


def _along(img: np.ndarray, far: float) -> np.ndarray:
    """Blurred over ``far`` pixels from side to side."""
    n = _odd(far)
    return img if n < 3 else cv2.blur(img, (n, 1), borderType=cv2.BORDER_REPLICATE)


def _warp(src: np.ndarray, m: Matrix, box: tuple[int, int, int, int]) -> np.ndarray:
    m = m.copy()
    m[:, 2] -= box[:2]
    size = (box[2] - box[0], box[3] - box[1])
    return cv2.warpAffine(src, m, size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)


def _over(part: np.ndarray, got: np.ndarray) -> None:
    """The premultiplied ``got`` over ``part``, in place."""
    rest = cv2.bitwise_not(got[..., 3])
    if part.shape[2] == 4:
        cv2.multiply(part, cv2.merge([rest, rest, rest, rest]), part, 1 / 255)
        cv2.add(part, got, part)
    else:
        cv2.multiply(part, cv2.merge([rest, rest, rest]), part, 1 / 255)
        cv2.add(part, cv2.cvtColor(got, cv2.COLOR_RGBA2RGB), part)


def _levels(rgba: np.ndarray) -> list[np.ndarray]:
    row = [rgba]
    while min(row[-1].shape[:2]) > 24:
        row.append(cv2.resize(row[-1], None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA))
    return [r if r.dtype == np.uint8 else (r * 255 + 0.5).astype(np.uint8) for r in row]


def _soft(a: np.ndarray) -> np.ndarray:
    """A blurred silhouette with a margin."""
    s = SOFT / a.shape[0]
    a = cv2.resize(a, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    a = cv2.copyMakeBorder(a, EDGE, EDGE, EDGE, EDGE, cv2.BORDER_CONSTANT)
    return (cv2.GaussianBlur(a, (0, 0), 7.0) * 255 + 0.5).astype(np.uint8)


def _foot(a: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """The part of the silhouette near the ground, drawn up to a whole height: the dark line of contact."""
    low = a[int(0.94 * a.shape[0]) :].max(0)
    m = np.zeros(shape, np.float32)
    row = cv2.resize(low.reshape(1, -1), (shape[1] - 2 * EDGE, 1), interpolation=cv2.INTER_AREA)
    m[EDGE + 40 : -EDGE - 40, EDGE:-EDGE] = row
    return (cv2.GaussianBlur(m, (0, 0), 16.0, sigmaY=30.0) * 255 + 0.5).astype(np.uint8)
