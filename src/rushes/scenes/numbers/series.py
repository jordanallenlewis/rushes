"""Rows in an order as pictures (#1098): bars, and what is made of them."""

from __future__ import annotations

import itertools

import numpy as np

from .base import AXIS, NOTE, SETTLE_S, Box, Page, column_shape, paced

GROW_S = 0.55  # how long one bar takes
BACK = 0.62  # how far what is not talked about goes towards the paper
WIDEST = 120.0


class Bars:
    """One bar a row, on a zero line, with the first and the last row named under them."""

    def __init__(self, p: Page, roles: tuple[str, str] = ("mark", "cool")):
        self.p, s = p, p.s
        self.values = [float(s.value(k) or 0.0) for k in range(len(s.rows))]
        x0, _, x1, _ = p.area
        self.each = (x1 - x0) / len(self.values)
        self.wide = min(WIDEST, max(2.0, self.each - 3.0) if self.each < 12 else 0.76 * self.each)
        self.x = [x0 + (k + 0.5) * self.each for k in range(len(self.values))]
        self.roles = roles
        self.nodes: list[dict] = []

    def fit(self, top: float) -> None:
        """Between ``top`` and the names under the bars."""
        p = self.p
        self.low = p.foot - 2.0 * AXIS
        hi, lo = max(0.0, *self.values), min(0.0, *self.values)
        if hi == lo:
            raise ValueError("every value is zero")
        self.one = (self.low - top) / (hi - lo)
        self.zero = top + hi * self.one

    def tip(self, k: int) -> float:
        return self.zero - self.values[k] * self.one

    def boxes(self) -> list[Box]:
        w = self.wide / 2
        rows = [(x - w, min(self.zero, t), x + w, max(self.zero, t)) for x, t in zip(self.x, map(self.tip, range(len(self.x))))]
        return [*rows, (self.p.area[0], self.zero - 2, self.p.area[2], self.zero + 2)]

    def clear(self, head: Box) -> bool:
        return not any(a < head[2] + 40 and b < head[3] + 26 and d > head[1] for a, b, _, d in self.boxes()[:-1])

    def draw(self, f0: float, f1: float) -> None:
        p = self.p
        d = p.when.fr(GROW_S)
        for k, f in enumerate(paced(len(self.values), f0, max(f0, f1 - d)).round(1)):
            v = self.values[k]
            flat, full = column_shape(self.x[k], self.wide, self.zero, self.tip(k))
            node = p.add({
                "id": p.id("bar"), "kind": "turn", "pairs": [[flat, full]], "u": [[f, 0.0, "lin"], [f + d, 1.0, "out"]], "width": 0,
                "x": [[0, 0.0, "lin"]], "y": [[0, 0.0, "lin"]], "s": [[0, 1.0, "lin"]], "fill": self.roles[v < 0], "line": "ink",
                "mix": [["paper", [[0, 0.0, "lin"]]]], "on": [int(f), p.when.frames],
            })  # fmt: skip
            p.stands_for(node, "bar", k)
            self.nodes.append(node)
        p.scale = {"zero": self.zero, "one": self.one}
        p.hair([p.area[0], self.zero, p.area[2], self.zero])

    def names(self) -> None:
        """What the rows are called: all of them when they are few, else the first and the last."""
        p, s, n = self.p, self.p.s, len(self.values)
        y = self.low + 1.3 * AXIS
        if n <= 12 and all(p.wide(t, AXIS) < 0.94 * self.each for t in s.names):
            for t, x in zip(s.names, self.x):
                p.text(t, AXIS, x, y, "quiet", align=0.5)
            return
        p.text(s.names[0], AXIS, self.x[0] - self.wide / 2, y, "quiet")
        p.text(s.names[-1], AXIS, self.x[-1] + self.wide / 2, y, "quiet", align=1.0)

    def back(self, but: set[int], f: float) -> None:
        """Everything steps back, except the rows ``but``."""
        d = self.p.when.fr(SETTLE_S)
        for k, n in enumerate(self.nodes):
            track = n["mix"][0][1]
            to, now = (0.0 if k in but else BACK), track[-1][1]
            if to != now:
                track += [[f, now, "lin"], [f + d, to, "io"]]


def bars(p: Page) -> None:
    x0, y0, x1, _ = p.area
    head = p.head(0.62 * (x1 - x0) if not p.tall else x1 - x0)
    b = Bars(p)
    f0, f1 = p.when.sweep()
    # as high as the title lets them: low bars leave the title its place, and high ones stand beside it
    texts, nodes = list(p.texts), len(p.nodes)
    for top in [*np.linspace(y0 + 10, head[3] + 40, 6), None]:
        if top is None:
            raise ValueError("there is no room for what is pointed out. Point out less, or show fewer rows")
        b.fit(float(top))
        if not b.clear(head):
            continue
        try:
            b.names()
            marked = [_mark(p, b, m, f) for m, f in zip(p.s.marks, p.when.marks)]
            break
        except ValueError:
            if top == head[3] + 40:
                raise
            for n in p.nodes[nodes:]:
                p.shapes.pop(n.get("shape", ""), None)
            p.texts, p.nodes[nodes:], p.drawn[:] = list(texts), [], []
    told = p.nodes[nodes:]
    p.nodes[nodes:] = []  # the bars lie under what is written
    b.draw(f0, f1)
    p.nodes += told
    p.happens("start", f0)
    for so_far, f in zip(itertools.accumulate([{k} for k in marked], set.union), p.when.marks):
        b.back(so_far, f)
        p.happens("mark", f)


def _mark(p: Page, b: Bars, m: dict, f: float) -> int:
    k = m["k"]
    name = f"{p.s.names[k]}, {m['label']}" if m.get("label") else p.s.names[k]
    y0 = p.area[1]
    made = p.callout(
        p.write(b.values[k]), name, (b.x[k] - b.wide / 2, b.tip(k)), (p.area[0], y0, p.area[2], p.foot - NOTE), b.boxes(), f
    )
    p.stands_for(made[0], "text", k, format=p.format())
    return k
