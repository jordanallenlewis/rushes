"""Rows with a place as pictures (#1098): dots on a flat map that come and go over the years."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .. import shapes as S
from ..build import disc
from .base import NAME, Box, Page
from .series import beside

GROW_S = 0.45
PLAIN = 20.0  # a dot that stands for no value
LARGEST = 34.0  # and the one of the largest value
SMALL = 0.42  # what is left of a dot in a trail
BACK = 0.7
CLOCK = 150.0
_A = (1.340264, -0.081106, 0.000893, 0.003796)


# ------------------------------------------------------------------------------------------------------------ the map
def equal_earth(lon: Any, lat: Any) -> tuple[np.ndarray, np.ndarray]:
    """The Equal Earth projection (Savric, Patterson and Jenny 2018), y down: every land is as large as it is."""
    a = np.arcsin(math.sqrt(3) / 2 * np.sin(np.radians(np.asarray(lat, float))))
    x = 2 * math.sqrt(3) * np.radians(np.asarray(lon, float)) * np.cos(a)
    x = x / (3 * (9 * _A[3] * a**8 + 7 * _A[2] * a**6 + 3 * _A[1] * a**2 + _A[0]))
    return x, -(_A[3] * a**9 + _A[2] * a**7 + _A[1] * a**3 + _A[0] * a)


def east_of(lon: Any, middle: float) -> np.ndarray:
    return (np.asarray(lon, float) - middle + 540) % 360 - 180


def _cut(q: np.ndarray, side: int) -> np.ndarray:
    """The part of a ring this side of the map's edge (``side`` * longitude at most 180)."""
    out = []
    for a, b in zip(q, np.roll(q, -1, 0)):
        ina, inb = side * a[0] <= 180, side * b[0] <= 180
        if ina:
            out.append(a)
        if ina != inb:
            u = (side * 180 - a[0]) / (b[0] - a[0])
            out.append(a + (b - a) * u)
    return np.array(out) if len(out) > 2 else np.zeros((0, 2))


class World:
    """Which part of the world is shown in ``box``: all of it, or the part round the places when they lie together."""

    def __init__(self, lon: list[float], lat: list[float], box: Box, frame: tuple[float, float]):
        # the edge of the map runs through an ocean: the Pacific, or the Atlantic when the places lie round the Pacific
        self.middle = float(min((10, 150), key=lambda m: (int((np.abs(east_of(lon, m)) > 140).sum()), m)))
        x, y = equal_earth(east_of(lon, self.middle), lat)
        edge_x = float(equal_earth(180, 0)[0])
        top, foot = float(equal_earth(0, 84)[1]), float(equal_earth(0, -57)[1])
        view = np.array([x.min(), y.min(), x.max(), y.max()])
        pad = 0.22 * max(view[2] - view[0], view[3] - view[1], 0.8)
        view += (-pad, -pad, pad, pad)
        self.whole = bool(view[2] - view[0] > edge_x)
        if self.whole:
            view = np.array([-edge_x, top, edge_x, foot])
            self.clip: Box | None = None
        w, h = box[2] - box[0], box[3] - box[1]
        self.one = min(w / (view[2] - view[0]), h / (view[3] - view[1]))
        self.dx = (box[0] + box[2]) / 2 - (view[0] + view[2]) / 2 * self.one
        self.dy = (box[1] + box[3]) / 2 - (view[1] + view[3]) / 2 * self.one
        if not self.whole:  # a part of the world runs out of the frame, and stops before the words
            tall = frame[1] > frame[0]
            self.clip = (
                -50.0 if tall else box[0] - 20,
                box[1] - 20 if tall else -50.0,
                frame[0] + 50,
                box[3] if tall else frame[1] + 50,
            )

    def at(self, lon: Any, lat: Any) -> np.ndarray:
        x, y = equal_earth(east_of(lon, self.middle), lat)
        return np.stack([x * self.one + self.dx, y * self.one + self.dy], -1)

    def land(self) -> list[list]:
        out: list[list] = []
        for land in S.world()["lands"]:
            polys = []
            for ring in land["rings"]:
                q = np.asarray(ring, float).reshape(-1, 2) / 10
                q = np.stack([q[:, 0] - self.middle, q[:, 1]], 1)
                q[:, 0] += -360 * round(float(q[:, 0].mean()) / 360)
                for off in (-360, 0, 360):
                    part = _cut(_cut(q + (off, 0), 1), -1) if abs(q[:, 0] + off).min() < 180 else q[:0]
                    if len(part) > 2:
                        x, y = equal_earth(part[:, 0], part[:, 1])
                        polys.append(np.stack([x * self.one + self.dx, y * self.one + self.dy], 1).round(1).reshape(-1).tolist())
            out += [["land", [p]] for p in polys]
        return out


# ----------------------------------------------------------------------------------------------------------- the rows
def sizes(p: Page) -> list[float]:
    """How wide each dot is: its area stands for its value."""
    if not p.s.y:
        return [PLAIN] * len(p.s.rows)
    have = [p.s.value(k) or 0.0 for k in range(len(p.s.rows))]
    if min(have) < 0:
        raise ValueError(f"{p.s.y[0]!r} has values below zero, which a dot cannot show")
    return [LARGEST * math.sqrt(v / max(have)) if v else 0.0 for v in have]


def timeline(p: Page) -> tuple[list[float], list[float]]:
    """The frame each row comes on, and the one it leaves on: time runs evenly from the first row to the last."""
    f0, f1 = p.when.sweep(least=1.4, most=10.0)
    at, stay = p.s.at, float(p.doc.get("stay", 0))
    one = (f1 - f0) / max(1e-9, at[-1] - at[0])
    come = [f0 + (a - at[0]) * one for a in at]
    marked = {m["k"] for m in p.s.marks}
    gone = [
        math.inf if not stay or k in marked or at[-1] - a < stay else f + stay * one for k, (a, f) in enumerate(zip(at, come))
    ]
    return come, gone


def clock(p: Page, words: Box, come: list[float]) -> None:
    """Large, on the left: the year or the day of the row that came last."""
    names = p.s.names
    size = min(CLOCK, (words[2] - words[0]) / max(p.wide(n, 1.0, True) for n in names))
    low = words[3] - (60 if p.tall else 24)
    if low - 0.8 * size < words[1]:
        raise ValueError("the title and the note leave no room for the year. Make them shorter")
    frames: list[tuple[str, float]] = []
    for n, f in zip(names, come):
        if not frames or frames[-1][0] != n:
            frames.append((n, float(math.floor(f))))
    f0 = frames[0][1]
    p.ticker([n for n, _ in frames], [f for _, f in frames], size, words[0], low, f0)


def told(p: Page, k: int, m: dict) -> tuple[str, str]:
    """What is written beside a row that is pointed out: its value or its time, and what it is."""
    s, more = p.s, [m["label"]] if m.get("label") else []
    if (column := p.doc.get("name")) and not more:
        more = [s.table.text(s.rows[k], column)]
    if s.y:
        return p.write(s.value(k) or 0.0), ", ".join([*more, s.names[k]])
    return s.names[k], more[0] if more else s.x


def flat(p: Page) -> None:
    s = p.s
    words, box = beside(p, 0.30, 300)
    if not p.tall:
        box = (box[0], box[1], p.w - 0.03 * p.w, p.area[3])
    lon, lat = ([s.table.number(r, c) or 0.0 for r in s.rows] for c in (s.lon, s.lat))
    world = World(lon, lat, box, (p.w, p.h))
    p.shapes["land"] = world.land()
    land = p.add(
        {
            "id": p.id("land"),
            "kind": "shape",
            "shape": "land",
            "x": [[0, 0.0, "lin"]],
            "y": [[0, 0.0, "lin"]],
            "s": [[0, 1.0, "lin"]],
        }
    )
    if world.clip:
        land["clip"] = [[[0, v, "lin"]] for v in world.clip]
    come, gone = timeline(p)
    clock(p, words, come)
    order = sorted(range(len(s.rows)), key=lambda k: k in {m["k"] for m in s.marks})  # what is pointed out lies on top
    at, size = world.at(lon, lat)[order], np.array(sizes(p))[order]
    come, gone = [come[k] for k in order], [gone[k] for k in order]
    d, f0 = p.when.fr(GROW_S), min(come)

    def form(size: np.ndarray, back: np.ndarray, f: float, ease: str, wait: Any = None, dur: float = d) -> dict:
        rows = np.concatenate([at, size[:, None], back[:, None]], 1).round(2).reshape(-1).tolist()
        return {
            "at": f,
            "dur": dur,
            "ease": ease,
            "p": rows,
            **({"wait": [round(float(v), 1) for v in wait]} if wait is not None else {}),
        }

    none = np.zeros(len(size))
    forms = [form(none, none, 0, "lin", dur=1), form(size, none, f0, "out", np.array(come) - f0)]
    leaves = np.isfinite(gone)
    now, back = size.copy(), none.copy()
    if leaves.any():
        first = min(g for g in gone if math.isfinite(g))
        now[leaves] = size[leaves] * SMALL if p.doc.get("trail") else 0.0
        back[leaves] = 0.35 if p.doc.get("trail") else 0.0
        forms.append(form(now, back, first, "io", np.where(leaves, np.array(gone) - first, 0.0), p.when.fr(0.6)))
    shown: set[int] = set()
    for m, f in zip(s.marks, p.when.marks):
        shown.add(m["k"])
        others = np.array([k not in shown for k in order])
        forms.append(form(now, np.where(others, np.maximum(back, BACK), 0.0), f, "io"))
    p.shapes["place"] = [["paper", [[1.18 * v for v in disc(28)]]], ["mark", [disc(28)]]]
    node = p.add(
        {
            "id": p.id("dots"),
            "kind": "many",
            "shape": "place",
            "crisp": True,
            "_loose": True,
            "on": [int(f0), p.when.frames],
            "forms": forms,
        }
    )
    for n, k in enumerate(order):
        p.stands_for(node, "spot", k, s.lat, copy=n, frame=min(come[n] + d + 1, p.when.frames - 1.0), gone=gone[n])
    p.scale = {"middle": world.middle, "one": world.one, "dx": world.dx, "dy": world.dy}
    p.happens("start", f0)
    dots = [(x - z / 2 - 6, y - z / 2 - 6, x + z / 2 + 6, y + z / 2 + 6) for (x, y), z in zip(at.tolist(), now.tolist()) if z > 0]
    room = (box[0], p.area[1], p.area[2], p.foot + NAME)
    for m, f in zip(s.marks, p.when.marks):
        k = m["k"]
        value, name = told(p, k, m)
        tip = at[order.index(k)].tolist()
        made = p.callout(value, name, (tip[0], tip[1]), room, dots, f)
        if s.y:
            p.stands_for(made[0], "text", k, format=p.format())
        p.happens("mark", f)
