"""Vehicles as small solid models, painted from any side in the scene's own material.

A made map begins on a stage, where one sees a vehicle from its side, and ends high over the land, where one sees it from
above. Two flat drawings cannot become one another without looking like two vehicles for a moment; a solid one only turns.

A vehicle is a list of convex bodies (`Body`), one unit long: x to its front, y to the viewer when it points to the
right, z up from the ground. They are painted from the furthest to the nearest.

Invariants:
- From every side the nearer body covers the further one. Test: tests/test_scenes_solid.py::test_the_nearer_covers_the_further
- A small turn changes the picture a little: nothing jumps. Test: tests/test_scenes_solid.py::test_it_turns_without_a_jump
"""

from __future__ import annotations

import functools
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

import cv2
import numpy as np

from .. import sea
from .letters import fibres
from .look import Look, rgb

MAIN, RED, WARM, LIGHT, GLASS, DARK = range(6)  # `Look.sheets`
Flat = Sequence[tuple[float, float]]
SUN = np.array([-0.45, 0.55, 0.72]) / math.hypot(0.45, 0.55, 0.72)
FINE = 2  # it is painted so many times larger
AIRCRAFT = re.compile(r"^airplane")


@dataclass(frozen=True)
class Body:
    points: np.ndarray  # (n, 3)
    faces: tuple[tuple[tuple[int, ...], int], ...]  # corners in a ring, and the sheet it is cut from
    ribs: int = 0  # lines from top to bottom on its walls
    round: bool = False  # its walls are one bent sheet

    @functools.cached_property
    def box(self) -> np.ndarray:
        return np.array([self.points.min(0), self.points.max(0)])

    @functools.cached_property
    def out(self) -> np.ndarray:
        """The direction each face looks to."""
        rows, mid = [], self.points.mean(0)
        for ring, _ in self.faces:
            p = self.points[list(ring)]
            q = np.roll(p, -1, 0)
            n = np.cross(p - p[0], q - p[0]).sum(0)
            n /= max(1e-12, float(np.linalg.norm(n)))
            rows.append(n if n @ (p.mean(0) - mid) >= 0 else -n)
        return np.array(rows)


def _between(a: np.ndarray, b: np.ndarray, side: int | Callable[[np.ndarray], int], ends: tuple[int, int], ribs: int = 0) -> Body:
    """The body between two rings of as many corners each."""
    n = len(a)
    p = np.vstack([a, b])
    faces: list[tuple[tuple[int, ...], int]] = [(tuple(range(n)), ends[0]), (tuple(range(n, 2 * n)), ends[1])]
    mid = p.mean(0)
    for i in range(n):
        j = (i + 1) % n
        ring = (i, j, n + j, n + i)
        if callable(side):
            q = p[list(ring)]
            away = np.cross(q[2] - q[0], q[3] - q[1])
            away = away if away @ (q.mean(0) - mid) > 0 else -away
            sheet = side(away / max(1e-12, float(np.linalg.norm(away))))
        else:
            sheet = side
        faces.append((ring, sheet))
    return Body(p, tuple(faces), ribs)


def _up(low: Flat, high: Flat, z0: float, z1: float, side: int, top: int | None = None, ribs: int = 0) -> Body:
    """From one outline on the ground up to another."""
    a = np.array([(x, y, z0) for x, y in low], float)
    b = np.array([(x, y, z1) for x, y in high], float)
    return _between(a, b, side, (side, side if top is None else top), ribs)


def _box(
    x0: float, x1: float, y0: float, y1: float, z0: float, z1: float, side: int, top: int | None = None, ribs: int = 0
) -> Body:
    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return _up(ring, ring, z0, z1, side, top, ribs)


def _across(ring: Flat, y0: float, y1: float, side: int, wall: int | None = None) -> Body:
    """An outline seen from the side, as thick as from ``y0`` to ``y1``."""
    a = np.array([(x, y0, z) for x, z in ring], float)
    b = np.array([(x, y1, z) for x, z in ring], float)
    return _between(a, b, side if wall is None else wall, (side, side))


def _tube(
    x0: float, r0: float, z0: float, x1: float, r1: float, z1: float, side, ends: tuple[int, int], y: float = 0.0, n: int = 12
) -> Body:  # noqa: ANN001
    a = (np.arange(n) + 0.5) * 2 * math.pi / n
    ring = lambda x, r, z: np.stack([np.full(n, x), y + r * np.cos(a), z + r * np.sin(a)], 1)  # noqa: E731
    return replace(_between(ring(x0, r0, z0), ring(x1, r1, z1), side, ends), round=True)


def _wheel(x: float, r: float, y: float, wide: float) -> list[Body]:
    """A pair of wheels against the walls at ``y`` and -``y``."""
    a = np.linspace(0, 2 * math.pi, 18, endpoint=False)
    ring = [(x + r * math.cos(v), r + r * math.sin(v)) for v in a]
    hub = [(x + 0.55 * r * math.cos(v), r + 0.55 * r * math.sin(v)) for v in a]
    out = []
    for s in (-1, 1):
        out.append(_across(ring, s * y, s * (y + wide), DARK))
        out.append(_across(hub, s * (y + wide), s * (y + wide + 0.004), LIGHT))
    return out


def _hull(low: Flat, high: Flat, bands: Sequence[tuple[float, float, int]], deck: int) -> list[Body]:
    a, b = np.array(low), np.array(high)
    top = bands[-1][1]
    at = lambda z: a + (b - a) * (z / top)  # noqa: E731
    return [_up(at(z0), at(z1), z0, z1, c, deck if z1 == top else None) for z0, z1, c in bands]


def _even(*half: tuple[float, float]) -> list[tuple[float, float]]:
    """An outline from its one half, from the stern to the bow."""
    return [*half, *((x, -y) for x, y in reversed(half) if y)]


def _ship() -> list[Body]:
    low = _even((-0.455, 0.075), (-0.42, 0.090), (0.27, 0.090), (0.37, 0.050), (0.425, 0.0))
    high = _even((-0.495, 0.088), (-0.46, 0.102), (0.30, 0.102), (0.425, 0.062), (0.5, 0.0))
    out = _hull(low, high, [(0, 0.032, RED), (0.032, 0.082, MAIN), (0.082, 0.091, LIGHT), (0.091, 0.118, MAIN)], LIGHT)
    d = 0.118
    out += [
        _box(-0.46, -0.365, -0.080, 0.080, d, 0.232, LIGHT), _box(-0.462, -0.361, -0.082, 0.082, 0.232, 0.258, GLASS),
        _box(-0.468, -0.355, -0.100, 0.100, 0.258, 0.272, LIGHT), _box(-0.445, -0.405, -0.030, 0.030, 0.272, 0.336, RED),
        _box(-0.447, -0.403, -0.032, 0.032, 0.336, 0.350, DARK), _box(-0.378, -0.372, -0.004, 0.004, 0.272, 0.345, DARK),
        _box(0.428, 0.434, -0.004, 0.004, d, 0.205, DARK), _box(0.335, 0.365, -0.030, 0.030, d, 0.133, WARM),
    ]  # fmt: skip
    for z in (0.140, 0.172, 0.204):
        out += [
            _box(x, x + 0.013, *sorted((s * 0.080, s * 0.0812)), z, z + 0.014, GLASS)
            for x in (-0.445, -0.419, -0.393)
            for s in (-1, 1)
        ]
    sheets = (MAIN, RED, WARM, LIGHT, GLASS, RED, MAIN, WARM, RED, LIGHT, MAIN)
    for bay in range(7):
        for row in range(4):
            tall = 2 + ((bay * 5 + row * 3) % 4 != 0) - (bay == 6) - (bay == 6 and row in (0, 3))
            for n in range(tall):
                x, y, z = -0.343 + 0.0925 * bay, -0.0965 + 0.0485 * row, d + 0.0455 * n
                out.append(_box(x, x + 0.087, y, y + 0.0465, z, z + 0.0435, sheets[(3 * bay + 5 * row + 7 * n) % 11], ribs=9))
    return out


def _sail() -> list[Body]:
    low = _even((-0.40, 0.050), (-0.10, 0.085), (0.20, 0.060), (0.38, 0.0))
    high = _even((-0.49, 0.095), (-0.12, 0.140), (0.24, 0.095), (0.5, 0.0))
    out = _hull(low, high, [(0, 0.075, MAIN), (0.075, 0.098, LIGHT), (0.098, 0.135, MAIN)], WARM)

    def cloth(p: Sequence[tuple[float, float, float]], sheet: int) -> Body:
        a = np.array(p, float)
        n = np.cross(a[1] - a[0], a[2] - a[0])
        n *= 0.003 / float(np.linalg.norm(n))
        return _between(a - n, a + n, sheet, (sheet, sheet))

    return [
        *out, _box(-0.27, 0.0, -0.065, 0.065, 0.135, 0.180, LIGHT, WARM), _box(0.045, 0.057, -0.006, 0.006, 0.135, 0.90, DARK),
        cloth([(0.040, 0.0, 0.235), (-0.43, 0.13, 0.235), (0.040, 0.0, 0.875)], LIGHT),
        cloth([(0.065, 0.0, 0.855), (0.478, 0.0, 0.160), (0.120, 0.095, 0.180)], RED),
    ]  # fmt: skip


def _plane() -> list[Body]:
    z = 0.075
    skin = lambda n: RED if n[2] < -0.45 else LIGHT  # noqa: E731
    pane = lambda n: GLASS if n[2] > 0.2 else RED if n[2] < -0.45 else LIGHT  # noqa: E731
    out = [
        _tube(-0.5, 0.010, z + 0.022, -0.29, 0.044, z, skin, (LIGHT, LIGHT)), _tube(-0.29, 0.044, z, 0.33, 0.044, z, skin, (LIGHT, LIGHT)),
        _tube(0.33, 0.044, z, 0.405, 0.038, z - 0.003, skin, (LIGHT, LIGHT)), _tube(0.405, 0.038, z - 0.003, 0.455, 0.024, z - 0.008, pane, (LIGHT, LIGHT)),
        _tube(0.455, 0.024, z - 0.008, 0.5, 0.005, z - 0.013, skin, (LIGHT, LIGHT)),
        _across([(-0.36, z + 0.036), (-0.485, z + 0.036), (-0.525, z + 0.165), (-0.465, z + 0.165)], -0.005, 0.005, RED),
    ]  # fmt: skip

    def plate(s: int, half: Flat, y0: float, y1: float, lift: tuple[float, float], sheet: int, thick: float = 0.008) -> Body:
        (a0, b0), (a1, b1) = half
        p = np.array([(a0, s * y0, lift[0]), (b0, s * y0, lift[0]), (b1, s * y1, lift[1]), (a1, s * y1, lift[1])], float)
        return _between(p, p + (0, 0, thick), sheet, (sheet, sheet))

    for s in (-1, 1):
        out += [
            plate(s, [(0.125, -0.055), (-0.055, -0.125)], 0.036, 0.36, (z - 0.030, z - 0.010), LIGHT),
            plate(s, [(-0.055, -0.125), (-0.110, -0.155)], 0.36, 0.47, (z - 0.010, z + 0.002), RED),
            plate(s, [(-0.385, -0.465), (-0.455, -0.495)], 0.014, 0.165, (z + 0.022, z + 0.032), MAIN, 0.006),
            _tube(-0.01, 0.017, z - 0.048, 0.095, 0.022, z - 0.048, WARM, (DARK, DARK), y=s * 0.175),
        ]  # fmt: skip
        out += [
            _box(x, x + 0.016, *sorted((s * 0.0425, s * 0.0435)), z, z + 0.015, GLASS)  # over the wing
            for x in np.arange(-0.27, 0.32, 0.042)
        ]
    return out


def _car() -> list[Body]:
    side = [(-0.5, 0.075), (0.49, 0.075), (0.5, 0.150), (0.44, 0.190), (0.20, 0.215), (-0.46, 0.215), (-0.5, 0.180)]
    ring = lambda a, b, y: [(a, -y), (b, -y), (b, y), (a, y)]  # noqa: E731
    out = [
        _across(side, -0.185, 0.185, RED), _up(ring(-0.40, 0.21, 0.175), ring(-0.30, 0.07, 0.145), 0.215, 0.325, GLASS),
        _up(ring(-0.30, 0.07, 0.146), ring(-0.29, 0.06, 0.140), 0.325, 0.338, RED),
    ]  # fmt: skip
    for s in (-1, 1):
        out += [
            _box(0.494, 0.504, *sorted((s * 0.10, s * 0.165)), 0.120, 0.150, WARM),
            _box(-0.506, -0.497, *sorted((s * 0.10, s * 0.165)), 0.130, 0.165, DARK),
        ]
    return [*out, *_wheel(-0.30, 0.080, 0.185, 0.014), *_wheel(0.30, 0.080, 0.185, 0.014)]


def _truck() -> list[Body]:
    y = 0.150
    out = [
        _box(-0.5, 0.48, -0.10, 0.10, 0.050, 0.085, DARK), _box(-0.5, 0.215, -y, y, 0.085, 0.205, LIGHT, ribs=0),
        _box(-0.5, 0.215, -y, y, 0.205, 0.262, RED), _box(-0.5, 0.215, -y, y, 0.262, 0.415, LIGHT),
        _box(0.245, 0.5, -0.140, 0.140, 0.085, 0.205, MAIN),
        _up([(0.245, -0.14), (0.5, -0.14), (0.5, 0.14), (0.245, 0.14)], [(0.245, -0.128), (0.445, -0.128), (0.445, 0.128), (0.245, 0.128)], 0.205, 0.300, GLASS, MAIN),
        _box(0.245, 0.440, -0.128, 0.128, 0.300, 0.330, MAIN),
    ]  # fmt: skip
    for s in (-1, 1):
        out.append(_box(0.498, 0.508, *sorted((s * 0.075, s * 0.125)), 0.110, 0.140, LIGHT))
    return [*out, *(w for x in (-0.36, -0.21, 0.36) for w in _wheel(x, 0.064, 0.140, 0.016))]


def _bus() -> list[Body]:
    y = 0.135
    out = [
        _box(-0.5, 0.5, -y, y, 0.050, 0.140, WARM), _box(-0.5, 0.5, -y, y, 0.140, 0.154, LIGHT), _box(-0.5, 0.5, -y, y, 0.154, 0.186, WARM),
        _box(-0.496, 0.496, -y + 0.004, y - 0.004, 0.186, 0.285, GLASS), _box(-0.5, 0.5, -y, y, 0.285, 0.315, WARM, LIGHT),
        _box(-0.20, -0.05, -0.07, 0.07, 0.315, 0.335, LIGHT), _box(0.10, 0.25, -0.07, 0.07, 0.315, 0.335, LIGHT),
    ]  # fmt: skip
    out += [
        _box(x, x + 0.014, *sorted((s * (y - 0.004), s * y)), 0.186, 0.285, WARM)
        for x in np.linspace(-0.40, 0.40, 6)
        for s in (-1, 1)
    ]
    return [*out, *_wheel(-0.29, 0.058, y, 0.010), *_wheel(0.29, 0.058, y, 0.010)]


def _train() -> list[Body]:
    out, y = [], 0.062
    ring = lambda a, b, c: [(a, -c), (b, -c), (b, c), (a, c)]  # noqa: E731
    for a, b in ((-0.5, -0.175), (-0.160, 0.165)):
        out += [
            _box(a + 0.02, b - 0.02, -0.045, 0.045, 0.0, 0.022, DARK), _box(a, b, -y, y, 0.022, 0.066, MAIN), _box(a, b, -y, y, 0.066, 0.074, LIGHT),
            _box(a + 0.004, b - 0.004, -y + 0.002, y - 0.002, 0.074, 0.112, GLASS), _up(ring(a, b, y), ring(a, b, 0.045), 0.112, 0.136, MAIN, LIGHT),
        ]  # fmt: skip
        out += [
            _box(x, x + 0.012, *sorted((s * (y - 0.002), s * y)), 0.074, 0.112, MAIN)
            for x in np.linspace(a, b - 0.012, 6)
            for s in (-1, 1)
        ]
    a = 0.180
    out += [
        _box(a + 0.02, 0.44, -0.045, 0.045, 0.0, 0.022, DARK), _up(ring(a, 0.5, y), ring(a, 0.485, y), 0.022, 0.066, MAIN),
        _up(ring(a, 0.485, y), ring(a, 0.478, y), 0.066, 0.074, LIGHT), _up(ring(a, 0.478, y), ring(a, 0.415, 0.058), 0.074, 0.112, GLASS),
        _up(ring(a, 0.415, 0.058), ring(a, 0.350, 0.042), 0.112, 0.136, MAIN, LIGHT),
    ]  # fmt: skip
    return out


def _bodies(icon: str) -> Callable[[], list[Body]] | None:
    if icon == "sailboat":
        return _sail
    if icon in sea.SHIPS:
        return _ship
    if AIRCRAFT.match(icon):
        return _plane
    if re.match(r"^(train|tram)", icon):
        return _train
    if icon == "bus":
        return _bus
    if re.match(r"^(truck|van$)", icon):
        return _truck
    return _car if icon in ("car", "car-profile", "taxi", "jeep") else None


def known(icon: str) -> bool:
    return _bodies(icon) is not None


class Model:
    """A vehicle in the scene's material."""

    def __init__(self, icon: str, look: Look):
        make = _bodies(icon)
        assert make is not None
        self.bodies, self.look = make(), look
        self.points = np.vstack([b.points for b in self.bodies])
        self._grain: dict[float, np.ndarray] = {}
        self.sheets = [rgb(c) for c in look.sheets]
        self._order: dict[tuple[bool, bool], list[int]] = {}
        self._last: tuple[tuple[float, ...], tuple[np.ndarray, tuple[float, float]]] | None = None

    def order(self, head: float) -> list[int]:
        """The bodies from the furthest to the nearest, seen from above the horizon."""
        key = (math.sin(head) >= 0, math.cos(head) >= 0)
        if key not in self._order:
            box = np.array([b.box for b in self.bodies])  # body, low or high, axis
            n = len(box)
            sign = np.array([1.0 if key[0] else -1.0, 1.0 if key[1] else -1.0, 1.0])  # which end of each axis is near
            low = np.where(sign > 0, box[:, 0], -box[:, 1])
            high = np.where(sign > 0, box[:, 1], -box[:, 0])
            room = low[None] - high[:, None]  # [a, b]: how far b is before a, on each axis
            far, near = room.max(-1), room.max(-1).T
            free = -1e-9  # a plane between two bodies tells which can cover the other; two planes may say that neither can
            before = np.where(np.maximum(far, near) > free, (far > free) & (near <= free), far > near)  # b covers a
            left, out = before.sum(0), []
            done = np.zeros(n, bool)
            for _ in range(n):
                i = int(np.argmin(np.where(done, 1 << 30, left)))
                done[i] = True
                out.append(i)
                left = left - before[i]
            self._order[key] = out
        return self._order[key]

    def spread(self, head: float, pitch: float) -> np.ndarray:
        """Its box when it is one unit long: left, top, right, bottom of where it stands."""
        q = _seen(self.points, head, pitch)
        return np.array([*q.min(0), *q.max(0)])

    def ground(self, head: float, pitch: float) -> np.ndarray:
        """The outline of its shadow, one unit long."""
        p = self.points * (1, 1, 0) + self.points[:, 2:] * 0.22 * np.array(
            [math.cos(head) + math.sin(head), math.cos(head) - math.sin(head), 0]
        )
        return cv2.convexHull(_seen(p, head, pitch).astype(np.float32))[:, 0]

    def paint(
        self, long: float, head: float, pitch: float, k: float, paper: float = 0.0
    ) -> tuple[np.ndarray, tuple[float, float]]:
        """The vehicle ``long`` pixels long, its front ``head`` radians clockwise from the right, seen ``pitch`` radians
        from above, in a picture of ``k`` pixels a unit: premultiplied RGBA (uint8), and where in it the middle of its
        foot is. ``paper``: how many units of light paper are left round it."""
        key = (round(long, 2), round(head, 5), round(pitch, 5), k, round(paper, 2))
        if self._last is not None and self._last[0] == key:
            return self._last[1]
        s = long * FINE
        x0, y0, x1, y1 = self.spread(head, pitch) * s
        pad = 4 * FINE + math.ceil(paper * k * FINE)
        w, h = (FINE * math.ceil((v + 2 * pad) / FINE) for v in (x1 - x0, y1 - y0))
        mid = np.array([pad - x0, pad - y0])
        img, dark, cover = np.zeros((h, w, 3), np.float32), np.zeros((h, w), np.float32), np.zeros((h, w), np.uint8)
        c, q = math.cos(head), math.sin(head)
        turn = np.array([[c, q, 0], [-q, c, 0], [0, 0, 1.0]])
        eye = np.array([0, math.cos(pitch), math.sin(pitch)])
        unit = k * FINE
        line = max(1, round((1.5 if self.look.pen else 1.0) * unit * min(1.0, long / k / 300 + 0.12)))
        edge = rgb(self.look.line)
        near = min(1.0, max(0.0, (long / k - 90) / 260))  # small, the lines inside it would only make it dark
        for i in self.order(head):
            b = self.bodies[i]
            at = _seen(b.points, head, pitch) * s + mid
            looks = b.out @ turn
            for (ring, sheet), n in zip(b.faces, looks):
                if n @ eye <= 1e-3:
                    continue
                p = np.round(at[list(ring)] * 16).astype(np.int32)
                light = float(n @ SUN)
                colour = self.sheets[sheet] * (0.70 + 0.36 * max(0.0, light) + 0.04 * n[2])
                cv2.fillConvexPoly(img, p, colour.tolist(), lineType=cv2.LINE_AA, shift=4)
                cv2.fillConvexPoly(dark, p, 1.0 - 0.9 * max(0.0, light), lineType=cv2.LINE_AA, shift=4)
                cv2.fillConvexPoly(cover, p, 255, lineType=cv2.LINE_AA, shift=4)
                rim = colour * 0.72 * (1 - near) + edge * near if self.look.pen else colour * 0.72
                if b.ribs and abs(n[2]) < 0.5 and s > 260 * FINE and len(ring) == 4:
                    for u in np.linspace(0, 1, b.ribs + 2)[1:-1]:
                        a = at[list(ring)]
                        r = np.round(np.array([a[0] + (a[1] - a[0]) * u, a[3] + (a[2] - a[3]) * u]) * 16).astype(np.int32)
                        cv2.polylines(img, [r], False, (colour * 0.80).tolist(), max(1, line // 2), cv2.LINE_AA, 4)
                if b.round and abs(n[0]) < 0.9:
                    continue
                cv2.polylines(img, [p], True, rim.tolist(), line, cv2.LINE_AA, 4)
                cv2.polylines(cover, [p], True, 255, line, cv2.LINE_AA, 4)
        if self.look.pen:  # its outline
            rings, _ = cv2.findContours(cover, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            cv2.drawContours(img, rings, -1, edge.tolist(), line, lineType=cv2.LINE_AA)
            cv2.drawContours(cover, rings, -1, 255, line, lineType=cv2.LINE_AA)
        ox, oy = int(512 - mid[0]) % 1024, int(512 - mid[1]) % 1024
        if k not in self._grain:
            self._grain[k] = fibres(1024, 1024, np.random.default_rng(61), max(0.6, 0.55 * unit))
        grain = np.take(np.take(self._grain[k], np.arange(oy, oy + h) % 1024, 0), np.arange(ox, ox + w) % 1024, 1)
        img *= (1 + 0.045 * grain)[..., None]
        if self.look.pen:
            yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
            stroke = np.sin(2 * math.pi * (xx + 0.6 * yy - mid[0] - 0.6 * mid[1]) / (5.6 * unit) + 0.5 * grain)
            m = np.clip((stroke - 1 + 1.7 * np.clip(dark - 0.25, 0, 1)) * 1.8, 0, 1) * (0.12 + 0.30 * near)
            img = img * (1 - m[..., None]) + edge * m[..., None]
        if (r := round(paper * unit)) > 0:
            round_ = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
            inside = (cover.astype(np.float32) / 255)[..., None]
            img = img * inside + rgb(self.look.cloud) * (1 - inside)
            cover = cv2.dilate(cover, round_)
        a = cover.astype(np.float32) / 255
        rgba = np.concatenate([np.clip(img, 0, 1) * a[..., None], a[..., None]], -1)
        rgba = cv2.resize(rgba, (w // FINE, h // FINE), interpolation=cv2.INTER_AREA)
        got = (rgba * 255 + 0.5).astype(np.uint8), (float(mid[0]) / FINE, float(mid[1]) / FINE)
        self._last = key, got
        return got


def _seen(p: np.ndarray, head: float, pitch: float) -> np.ndarray:
    c, s = math.cos(head), math.sin(head)
    x, y = p[:, 0] * c - p[:, 1] * s, p[:, 0] * s + p[:, 1] * c
    return np.stack([x, y * math.sin(pitch) - p[:, 2] * math.cos(pitch)], 1)
