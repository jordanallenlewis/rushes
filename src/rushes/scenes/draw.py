"""Painting a score (#1048) with OpenCV: every frame is the mean of several moments while its shutter is open, so what
moves is blurred the way a camera blurs it, and what stands still is drawn a fraction of a pixel apart and comes out
smooth.

Invariants:
- A frame depends on the score and its number alone. Test: tests/test_scenes_draw.py::test_the_same_score_gives_the_same_frame
- A fast frame is made of enough moments to leave no gaps. Test: tests/test_scenes_draw.py::test_fast_frames_are_blurred
- The bright edge of a column ends at the value. Test: tests/test_scenes_draw.py::test_column_light
"""

from __future__ import annotations

import math
from typing import Any

import cv2
import numpy as np

from . import play

SHUTTER = 0.5  # of a frame: a 180 degree shutter
STILL = 4  # moments of a frame in which nothing moves
MOST = 56
GAP = 3.5  # output pixels between two moments of the fastest thing
FULL = 2560  # from this long side on a frame is drawn at its own size
_BITS = 5  # sub-pixel bits of the coordinates handed to OpenCV
_ONE = 1 << _BITS


def rgb(colour: str) -> np.ndarray:
    return np.array([int(colour[i : i + 2], 16) for i in (1, 3, 5)], float)


def moments(score: dict, f: int, scale: float) -> int:
    """How many moments frame ``f`` is made of."""
    far = play.speed(score, f) * scale * SHUTTER
    return int(min(MOST, max(STILL, math.ceil(far / GAP))))


def _sky(paper: np.ndarray, column: np.ndarray) -> np.ndarray:
    """Only the soft backdrop needs the whole frame. Keep a small ramp and expand it straight into the frame."""
    y, x = np.mgrid[:128, :128] + 0.5
    light = np.maximum(0, 1 - np.hypot(x / 128 - 0.78, y / 128 - 0.48) / 0.72)
    return np.round(paper + (column**3 / 255**2 - paper) * 0.19 * light[:, :, None]).astype(np.uint8)


def _glow(img: np.ndarray, x: float, y: float, r: float, face: np.ndarray, strength: float) -> None:
    """A small, local pool of light, with no frame-sized blur."""
    h, w = img.shape[:2]
    left, right = max(0, int(x - r)), min(w, math.ceil(x + r))
    top, bottom = max(0, int(y - r * 0.66)), min(h, math.ceil(y + r * 0.66))
    if right <= left or bottom <= top:
        return
    a, b = np.ogrid[top:bottom, left:right]
    weight = strength * np.maximum(0, 1 - np.hypot(b + 0.5 - x, (a + 0.5 - y) / 0.66) / r)
    patch = img[top:bottom, left:right]
    patch[:] = np.round(patch + (face - patch) * weight[:, :, None])


def _column(img: np.ndarray, p: np.ndarray, k: float, paper: np.ndarray, face: np.ndarray, cap: np.ndarray) -> None:
    """Match scenePlayer.ts. The first and last points of column_shape are at zero, the middle two at the value,
    even when growing downwards. Clip the light to the actual rounded outline."""
    left, right = p[-1, 0] / _ONE, p[0, 0] / _ONE
    zero, tip = p[0, 1] / _ONE, p[len(p) // 2, 1] / _ONE
    height, wide = abs(tip - zero), right - left
    if height < 0.01 or wide <= 0:
        return
    r = min(32 * k, wide * 3, height * 0.15)
    if r > 12 * k:
        _glow(img, (left + right) / 2, tip, r, face, 0.32 * min(1, (r / k - 12) / 7))

    h, w = img.shape[:2]
    x0, x1 = max(0, round(left)), min(w, round(right))
    y0, y1 = max(0, round(min(tip, zero))), min(h, round(max(tip, zero)))
    if x1 <= x0 or y1 <= y0:
        return
    light = min(1.0, height / (320 * k))
    deep = face * face / 255
    base = paper + (deep - paper) * (0.16 + 0.09 * light)
    middle = paper + (deep - paper) * (0.48 + 0.25 * light)
    end = paper + (face - paper) * (0.6 + 0.4 * light)
    end += (cap - end) * (0.35 * light)
    rows = np.arange(y0, y1) + 0.5
    along = (rows - zero) / (tip - zero)
    colours = np.array([np.interp(along, [0, 0.62, 1], stops) for stops in zip(base, middle, end)]).T
    colours[abs(rows - tip) < 4 * k] = cap
    # Compute one colour per row, then copy it across, leaving a fine highlight on the leading edge.
    mask = np.zeros((y1 - y0, x1 - x0), np.uint8)
    cv2.fillConvexPoly(mask, p - np.array([x0, y0], np.int32) * _ONE, 1, shift=_BITS)
    patch = np.repeat(np.round(colours).astype(np.uint8)[:, None, :], x1 - x0, axis=1)
    edge = max(0, round(left + min(wide / 4, 1.2 * k)) - x0)
    if edge:
        patch[:, :edge] = np.round(colours + (cap - colours) * 0.26)[:, None, :]
    cv2.copyTo(patch, mask, img[y0:y1, x0:x1])


class Painter:
    def __init__(self, score: dict, width: int, height: int):
        self.score = play.ready(score)
        # OpenCV's smooth edges make every shape about a pixel wider: small frames are drawn at twice their size
        self.fine = 2 if max(width, height) < FULL else 1
        self.w, self.h = width * self.fine, height * self.fine
        self.scale = self.w / score["w"]
        self.palette = {k: rgb(v) for k, v in score["palette"].items()}
        self.sky = None
        if "cap" in self.palette and any(n["kind"] == "turn" and n["fill"] == "column" for n in score["nodes"]):
            self.sky = _sky(self.palette["paper"], self.palette["column"])
        self.shapes = {
            k: [(c, [np.asarray(p, float).reshape(-1, 2) for p in polys]) for c, polys in v] for k, v in score["shapes"].items()
        }
        # a small copy is one flat colour: its silhouette alone is drawn, with the points that can be seen
        self.flat = {
            n["shape"]: [
                cv2.approxPolyDP(p.astype(np.float32).reshape(-1, 1, 2), 0.006, True).reshape(-1, 2).astype(float)
                for p in self.shapes[n["shape"]][0][1]
            ]
            for n in score["nodes"]
            if n["kind"] == "many"
        }
        self.sheet: Any = None
        if made := score.get("look"):  # of what the made scenes of the style are
            from .tableau.look import LOOKS  # noqa: PLC0415
            from .tableau.sheet import Sheet  # noqa: PLC0415

            self.sheet = Sheet(LOOKS[made], width, height, self.palette["paper"])

    def frame(self, f: int) -> np.ndarray:
        """Frame ``f`` as RGB."""
        n = moments(self.score, f, self.scale)
        total = np.zeros((self.h, self.w, 3), np.uint16)
        one = np.empty((self.h, self.w, 3), np.uint8)
        for k in range(n):
            # the golden ratio spreads the sub-pixel places evenly whatever the count
            jx, jy = ((k + 0.5) / n) - 0.5, ((k * 0.61803398875) % 1.0) - 0.5
            self._moment(one, f + SHUTTER * k / n, f, jx, jy)
            np.add(total, one, out=total)
        img = ((total + n // 2) // n).astype(np.uint8)
        img = img if self.fine == 1 else cv2.resize(img, (self.w // 2, self.h // 2), interpolation=cv2.INTER_AREA)
        return img if self.sheet is None else self.sheet.over(img)

    # ------------------------------------------------------------------------------------------------ one moment
    def _colour(self, role: str, mix: list) -> tuple[float, ...]:
        c = self.palette[role]
        for to, k in mix:
            if k > 0:
                c = c + (self.palette[to] - c) * min(1.0, k)
        return tuple(float(v) for v in np.round(c))

    def _moment(self, img: np.ndarray, t: float, f: int, jx: float, jy: float) -> None:
        if self.sky is not None:
            cv2.resize(self.sky, (self.w, self.h), dst=img, interpolation=cv2.INTER_LINEAR)
        else:
            img[:] = np.round(self.palette["paper"]).astype(np.uint8)
        cx, cy, z = play.camera(self.score, t)
        k = self.scale * z
        dx = self.w / 2 - (self.score["w"] / 2 + cx) * k + jx
        dy = self.h / 2 - (self.score["h"] / 2 + cy) * k + jy
        for op in play.moment(self.score, t, f):
            view, ox, oy = img, dx, dy
            if "clip" in op:
                x0, y0, x1, y1 = op["clip"]
                a, b = max(0, round(x0 * k + dx)), min(self.w, round(x1 * k + dx))
                c, d = max(0, round(y0 * k + dy)), min(self.h, round(y1 * k + dy))
                if b <= a or d <= c:
                    continue
                view, ox, oy = img[c:d, a:b], dx - a, dy - c
            getattr(self, "_" + op["kind"])(view, op, k, ox, oy)

    def _shape(self, img: np.ndarray, op: dict, k: float, ox: float, oy: float) -> None:
        self._put(img, op["shape"], op["x"] * k + ox, op["y"] * k + oy, op["s"] * k, op["mix"])

    def _put(self, img: np.ndarray, shape: str, x: float, y: float, s: float, mix: list) -> None:
        if s * 2 < 0.5:
            return
        for role, polys in self.shapes[shape]:
            pts = [fixed(p * s + (x, y)) for p in polys]
            if pts:
                cv2.fillPoly(img, pts, self._colour(role, mix), cv2.LINE_AA, _BITS)

    def _many(self, img: np.ndarray, op: dict, k: float, ox: float, oy: float) -> None:
        h, w = img.shape[:2]
        for x, y, s, back in op["at"]:
            px, py, ps = x * k + ox, y * k + oy, s * k
            if s <= 0 or not (-ps < px < w + ps and -ps < py < h + ps):
                continue
            mix = op["mix"] if op["crisp"] else [*op["mix"], ("deep", float(play.plain(s)))]
            if s <= play.FINE[1] and not op["crisp"]:
                colour = self._colour("accent", [*mix, ("paper", back * play.PALE)] if back > 0 else mix)
                cv2.fillPoly(img, [fixed(p * ps + (px, py)) for p in self.flat[op["shape"]]], colour, cv2.LINE_AA, _BITS)
                continue
            self._put(img, op["shape"], px, py, ps, [*mix, ("paper", back * play.PALE)] if back > 0 else mix)

    def _turn(self, img: np.ndarray, op: dict, k: float, ox: float, oy: float) -> None:
        s, at = op["s"] * k, (op["x"] * k + ox, op["y"] * k + oy)
        parts = [(fixed(p * s + at), round(op["width"] * s * part)) for p, part in play.rings(op["pairs"], op["u"])]
        for p, _ in parts if op["fill"] else ():
            if self.sky is not None and op["fill"] == "column":
                face, cap = (np.array(self._colour(role, op["mix"])) for role in ("column", "cap"))
                _column(img, p, k, self.palette["paper"], face, cap)
            else:
                cv2.fillPoly(img, [p], self._colour(op["fill"], op["mix"]), cv2.LINE_AA, _BITS)
        for p, width in parts:
            if width > 0:
                cv2.polylines(img, [p], True, self._colour(op["line"], op["mix"]), width, cv2.LINE_AA, _BITS)

    def _line(self, img: np.ndarray, op: dict, k: float, ox: float, oy: float) -> None:
        p = op["points"]
        if len(p) < 2:
            return
        q = p * k + (ox, oy)
        width, colour = max(1, round(op["width"] * k)), self._colour(op["colour"], op["mix"])
        cv2.polylines(img, [fixed(q)], False, colour, width, cv2.LINE_AA, _BITS)
        if op["head"] > 0:
            for side in arrow_head(p, op["width"], op["head"]):
                cv2.polylines(img, [fixed(side * k + (ox, oy))], False, colour, width, cv2.LINE_AA, _BITS)

    def _globe(self, img: np.ndarray, op: dict, k: float, ox: float, oy: float) -> None:
        node = next(n for n in self.score["nodes"] if n["id"] == op["id"])
        if "_rings" not in node:
            node["_rings"] = [np.asarray(r, float).reshape(-1, 2) / 10 for r in node["land"]]
        at, s = np.array([op["x"] * k + ox, op["y"] * k + oy]), op["s"] * k
        a = np.arange(360) * np.pi / 180
        cv2.fillPoly(
            img, [fixed(np.stack([np.cos(a), np.sin(a)], 1) * s + at)], self._colour("sea", op["mix"]), cv2.LINE_AA, _BITS
        )
        land = self._colour("land", op["mix"])
        for r in node["_rings"]:
            p = play.seen_from(r[:, 0], r[:, 1], op["lon"], op["lat"])
            if (p[:, 2] > 0).any():
                cv2.fillPoly(img, [fixed(play.to_edge(p) * s + at)], land, cv2.LINE_AA, _BITS)
        spots, places = op["spots"], node["spots"]
        rings = [
            play.reach_ring(lon, lat, km, op["lon"], op["lat"])
            for lon, lat, km in zip(places["lon"], places["lat"], spots[:, 4]) if km > 1
        ]  # fmt: skip
        if rings := [r for r in rings if r is not None]:  # one area, however many reaches lie over one another
            over = img.copy()
            for r in rings:
                cv2.fillPoly(over, [fixed(r * s + at)], self._colour("mark", op["mix"]), cv2.LINE_AA, _BITS)
            cv2.addWeighted(over, play.REACH, img, 1 - play.REACH, 0, dst=img)
        for x, y, size, back, _, _ in spots:
            if size > 0:
                mix = [*op["mix"], ("paper", float(back))]
                self._put(img, node["shape"], x * k + ox, y * k + oy, size * k, mix)

    def _number(self, img: np.ndarray, op: dict, k: float, ox: float, oy: float) -> None:
        *letters, (_, wide) = op["line"]
        s = op["s"] * k
        x = op["x"] * k + ox - wide * s * op["align"]
        for shape, at in letters:
            if shape:
                self._put(img, shape, x + at * s, op["y"] * k + oy, s, op["mix"])


def arrow_head(p: np.ndarray, width: float, grown: float) -> list[np.ndarray]:
    """The two strokes of an arrow head at the end of a line."""
    tip = p[-1]
    back = p[max(0, len(p) - 6)] - tip
    size = float(np.hypot(*back)) or 1.0
    d = back / size * width * 4.2 * grown
    out = []
    for turn in (0.62, -0.62):
        c, s = math.cos(turn), math.sin(turn)
        out.append(np.array([tip, tip + (d[0] * c - d[1] * s, d[0] * s + d[1] * c)]))
    return out


def fixed(p: np.ndarray) -> Any:
    return np.round(p * _ONE).astype(np.int32)
