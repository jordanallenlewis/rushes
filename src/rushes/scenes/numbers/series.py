"""Rows in an order as pictures (#1098): bars, and what is made of them."""

from __future__ import annotations

import itertools
import math

import numpy as np

from ..build import disc
from .base import AXIS, NAME, NOTE, SETTLE_S, Box, Page, column_shape, paced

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
        self.role = lambda k: self.roles[self.values[k] < 0]
        self.faded: dict[int, float] = {}  # rows that begin stepped back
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
            flat, full = column_shape(self.x[k], self.wide, self.zero, self.tip(k))
            node = p.add({
                "id": p.id("bar"), "kind": "turn", "pairs": [[flat, full]], "u": [[f, 0.0, "lin"], [f + d, 1.0, "out"]], "width": 0,
                "x": [[0, 0.0, "lin"]], "y": [[0, 0.0, "lin"]], "s": [[0, 1.0, "lin"]], "fill": self.role(k), "line": "ink",
                "mix": [["paper", [[0, self.faded.get(k, 0.0), "lin"]]]], "on": [int(f), p.when.frames],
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


# ------------------------------------------------------------------------------------------------- the highest so far
class Plane:
    """Rows from left to right at their values, between ``box``'s sides; the scale need not begin at zero."""

    def __init__(self, p: Page, box: Box, columns: list[str]):
        self.p, self.box, s = p, box, p.s
        have = [v for c in columns for k in range(len(s.rows)) if (v := s.value(k, c)) is not None]
        lo, hi = min(have), max(have)
        if hi == lo:
            raise ValueError("every value is the same")
        self.one = (box[3] - box[1]) / (hi - lo)
        self.zero = box[3] + lo * self.one
        first, last = s.at[0], s.at[-1]
        self.x = [box[0] + (a - first) / (last - first) * (box[2] - box[0]) for a in s.at]
        p.scale = {"zero": self.zero, "one": self.one, "x0": box[0], "x1": box[2], "first": first, "last": last}

    def y(self, value: float) -> float:
        return self.zero - value * self.one

    def names(self) -> None:
        p, s = self.p, self.p.s
        y = self.box[3] + 1.9 * AXIS
        p.text(s.names[0], AXIS, self.box[0], y, "quiet")
        p.text(s.names[-1], AXIS, self.box[2], y, "quiet", align=1.0)

    def dots(self, rows: list[int], frames: np.ndarray, size: float, role: str, column: str = "") -> None:
        """A dot for each row, there from its frame on."""
        p = self.p
        p.shapes[name := f"dot-{role}"] = [[role, [disc(28)]]]
        at = [[self.x[k], self.y(p.s.value(k, column) or 0.0)] for k in rows]
        d = p.when.fr(0.3)
        node = p.add({
            "id": p.id("dots"), "kind": "many", "shape": name, "crisp": True, "_loose": True, "on": [int(frames.min()), p.when.frames],
            "forms": [
                {"at": 0, "dur": 1, "ease": "lin", "p": [round(v, 2) for x, y in at for v in (x, y, 0, 0)]},
                {"at": float(frames.min()), "dur": d, "ease": "out", "p": [round(v, 2) for x, y in at for v in (x, y, size, 0)],
                 "wait": [round(float(f - frames.min()), 1) for f in frames]},
            ],
        })  # fmt: skip
        for n, k in enumerate(rows):
            p.stands_for(node, "dot", k, column, copy=n)


def beside(p: Page, share: float = 0.355, high: float = 420) -> tuple[Box, Box]:
    """A column of words on the left and the picture on the right; on an upright frame the picture is below."""
    x0, y0, x1, y1 = p.area
    if p.tall:
        head = p.head(x1 - x0)
        return (x0, head[3] + 30, x1, head[3] + high), (x0, head[3] + high + 50, x1, p.foot - 2.2 * AXIS)
    col = share * (x1 - x0)
    head = p.head(col)
    return (x0, head[3] + 40, x0 + col, p.foot), (x0 + col + 0.055 * (x1 - x0), y0 + 12, x1, y1 - 2.2 * AXIS - 12)


def record(p: Page) -> None:
    s = p.s
    values = [float(s.value(k) or 0.0) for k in range(len(s.rows))]
    words, box = beside(p)
    plane = Plane(p, box, s.y)
    f0, f1 = p.when.sweep(most=8.0)
    at = paced(len(values), f0, f1)
    tops = [k for k, v in enumerate(values) if k == 0 or v > max(values[:k])]
    rest = [k for k in range(len(values)) if k not in tops]
    if rest:
        plane.dots(rest, at[rest], 9.0, "rest")
    # the stairs: level until a row goes higher, then up
    points, shares, high = [(plane.x[0], plane.y(values[0]))], [0.0], values[0]
    for k in range(1, len(values)):
        points.append((plane.x[k], plane.y(high)))
        if values[k] > high:
            high = values[k]
            points.append((plane.x[k], plane.y(high)))
        shares.append(float(np.hypot(*np.diff(np.array(points), axis=0).T).sum()))
    keys = [[round(float(f), 1), round(v / shares[-1], 5), "lin"] for f, v in zip(at, shares)]
    line = p.add({
        "id": p.id("line"), "kind": "line", "points": [round(v, 2) for q in points for v in q], "width": 8.0, "colour": "mark",
        "a": [[0, 0.0, "lin"]], "b": keys, "on": [int(f0), p.when.frames],
    })  # fmt: skip
    p.stands_for(line, "stairs", 0)
    plane.dots(tops, at[tops], 15.0, "mark")
    plane.names()
    # the counter: only ever on a value that was the highest
    steps = [float(math.floor(at[k])) for k in tops]
    fmt = p.format()
    em = max(p.wide(p.write(values[k]), 1.0, True) for k in tops)
    size = min(200.0, (words[2] - words[0]) / em)
    low = words[3] - 104.0
    said = p.text("Highest so far", NAME, words[0], low - 0.74 * size - 0.75 * NAME, "quiet", f=f0)
    number = p.number(
        [[f, values[k], "hold"] for f, k in zip(steps, tops)], fmt, size, words[0], low, [values[k] for k in tops], f0
    )
    p.stands_for(number, "counter", 0, rows=[s.rows[k] for k in tops], frames=steps)
    p.ticker([s.names[k] for k in tops], steps, 56.0, words[0] + 4, low + 84.0, f0)
    if said["y"][0][1] - NAME < words[1]:
        raise ValueError("the title and the note leave no room for the counter. Make them shorter")
    p.happens("start", f0)
    for m, f in zip(s.marks, p.when.marks):
        k = m["k"]
        near = [(x - 14, y - 14, x + 14, y + 14) for x, y in ((plane.x[i], plane.y(v)) for i, v in enumerate(values))]
        name = f"{s.names[k]}, {m['label']}" if m.get("label") else s.names[k]
        made = p.callout(p.write(values[k]), name, (plane.x[k], plane.y(values[k])), box, [*near, *_along(points)], f)
        p.stands_for(made[0], "text", k, format=fmt)
        p.happens("mark", f)


def _along(points: list[tuple[float, float]]) -> list[Box]:
    """Boxes over a line, for a text that must not cross it."""
    out = []
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        n = max(1, int(max(abs(bx - ax), abs(by - ay)) // 24))
        for i in range(n):
            (x0, y0), (x1, y1) = ((ax + (bx - ax) * u, ay + (by - ay) * u) for u in (i / n, (i + 1) / n))
            out.append((min(x0, x1) - 6, min(y0, y1) - 6, max(x0, x1) + 6, max(y0, y1) + 6))
    return out


# ------------------------------------------------------------------------------------------------ two averages compared
def averages(p: Page) -> None:
    s = p.s
    if len(s.groups) != 2:
        raise ValueError("averages compares two groups")
    x0, y0, x1, _ = p.area
    head = p.head(0.62 * (x1 - x0) if not p.tall else x1 - x0)
    b = Bars(p)
    f0, f1 = p.when.sweep(most=2.5)
    b.fit(head[3] + (40 if p.tall else 60))
    b.names()
    mine = {k: n for n, g in enumerate(s.groups) for k in g["rows"]}
    b.role = lambda k: ("cool", "mark")[mine[k]] if k in mine else "rest"
    b.faded = {k: BACK for k in mine}
    b.draw(f0, f1)
    p.happens("start", f0)
    d = p.when.fr(SETTLE_S)
    for g, f in zip(s.groups, p.when.marks):
        for k in g["rows"]:
            b.nodes[k]["mix"][0][1] += [[f, BACK, "lin"], [f + d, 0.25, "io"]]
        y, left, right = b.zero - g["mean"] * b.one, b.x[g["rows"][0]] - b.wide / 2, b.x[g["rows"][-1]] + b.wide / 2
        line = p.hair([left, y, right, y], f, SETTLE_S, "ink", 7.0)
        p.stands_for(line, "level", g["rows"][0], rows=[s.rows[k] for k in g["rows"]])
        name = f"average {g['names'][0]} to {g['names'][1]}"
        made = p.callout(
            p.write(g["mean"]), f"{g['label']}, {name}" if g.get("label") else name, ((left + right) / 2, y),
            (x0, y0, x1, p.foot - NOTE), [*b.boxes(), (left, y - 8, right, y + 8)], f + p.when.fr(0.1),
        )  # fmt: skip
        p.stands_for(made[0], "mean", g["rows"][0], rows=[s.rows[k] for k in g["rows"]], format=p.format())
        p.happens("group", f)


# --------------------------------------------------------------------------------------------------------------- lines
COLOURS = ("mark", "cool", "ink", "hair")


def lines(p: Page) -> None:
    s, one = p.s, len(p.s.y) == 1
    x0, y0, x1, _ = p.area
    head = p.head(0.62 * (x1 - x0) if not p.tall else x1 - x0)
    f0, f1 = p.when.sweep()
    at = paced(len(s.rows), f0, f1)
    ends = [max(k for k in range(len(s.rows)) if s.value(k, c) is not None) for c in s.y]
    side = (
        30.0
        if one
        else 46 + max(max(p.wide(c, NAME), p.wide(p.write(s.value(k, c) or 0.0, c), 46.0, True)) for c, k in zip(s.y, ends))
    )
    if side > 0.42 * (x1 - x0):
        raise ValueError("the names of the columns are too long to stand beside their lines")
    plane = Plane(p, (x0 + 14, head[3] + 70, x1 - side, p.foot - 2.6 * AXIS), s.y)
    plane.names()
    ways: list[Box] = []
    for n, c in reversed(list(enumerate(s.y))):  # the first column lies on top
        have = [k for k in range(len(s.rows)) if s.value(k, c) is not None]
        points = [(plane.x[k], plane.y(s.value(k, c) or 0.0)) for k in have]
        far = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(np.array(points), axis=0).T))])
        keys = [[round(float(at[k]), 1), round(float(v / far[-1]), 5), "lin"] for k, v in zip(have, far)]
        line = p.add({
            "id": p.id("line"), "kind": "line", "points": [round(v, 2) for q in points for v in q], "width": 10.0 if n == 0 else 7.0,
            "colour": COLOURS[n], "a": [[0, 0.0, "lin"]], "b": keys, "on": [int(at[have[0]]), p.when.frames],
        })  # fmt: skip
        p.stands_for(line, "line", have[0], c, rows=[s.rows[k] for k in have])
        p.shapes[f"head-{n}"] = [["paper", [[1.35 * v for v in disc(28)]]], [COLOURS[n], [disc(28)]]]
        p.add({  # the pen: where the line is now
            "id": p.id("pen"), "kind": "shape", "shape": f"head-{n}", "on": [int(at[have[0]]), p.when.frames],
            "x": [[round(float(at[k]), 1), round(q[0], 2), "lin"] for k, q in zip(have, points)],
            "y": [[round(float(at[k]), 1), round(q[1], 2), "lin"] for k, q in zip(have, points)],
            "s": [[at[have[0]], 0.0, "lin"], [at[have[0]] + p.when.fr(0.3), 26.0 if n == 0 else 20.0, "out"]],
        })  # fmt: skip
        ways += _along(points)
    p.happens("start", f0)
    fmt = p.format()
    if one and (v := s.value(0)) is not None:  # where the line begins, above or below it, when there is room
        first = p.write(v)
        right, y = x0 + p.wide(first, 44.0, True), plane.y(v)
        near = [q for q in ways if q[0] < right + 24]
        spots = [(top, top + 44.0) for top in (y - 82, y - 110, y + 32, y + 60)]
        for top, low in spots:
            if low < plane.box[3] + 6 and not any(b < low + 12 and top - 8 < d for _, b, _, d in [*near, head]):
                made = p.text(first, 44.0, x0, low - 6, bold=True, f=f0 + p.when.fr(0.2))
                p.stands_for(made, "text", 0, format=fmt)
                break
    if not one:
        _ends(p, plane, ends, f1)
    if one and not s.marks:  # one line alone ends on its last value
        s.marks.append({"k": len(s.rows) - 1})
        p.when.marks.append(f1)
    for m, f in zip(s.marks, p.when.marks):
        k = m["k"]
        if (v := s.value(k)) is None:
            raise ValueError(f"{s.names[k]} has no value to point at")
        name = f"{s.names[k]}, {m['label']}" if m.get("label") else s.names[k]
        tip = (plane.x[k], plane.y(v))
        made = p.callout(
            p.write(v),
            name,
            (tip[0] - 16, tip[1]),
            (x0, y0, x1, p.foot - 2.6 * AXIS),
            [*ways, (tip[0] - 22, tip[1] - 22, tip[0] + 22, tip[1] + 22)],
            f,
        )
        p.stands_for(made[0], "text", k, format=fmt)
        if k != len(s.rows) - 1:
            p.shapes.setdefault("head-0", [["mark", [disc(28)]]])
            p.add({"id": p.id("spot"), "kind": "shape", "shape": "head-0", "on": [int(f), p.when.frames], "x": [[0, tip[0], "lin"]],
                   "y": [[0, tip[1], "lin"]], "s": [[f, 0.0, "lin"], [f + p.when.fr(0.3), 30.0, "back"]]})  # fmt: skip
        p.happens("mark", f)


def _ends(p: Page, plane: Plane, ends: list[int], f: float) -> None:
    """Each line's last value and its name beside its end; ends that lie close are spread, each tied to its own."""
    s, high = p.s, 46.0 + 1.35 * NAME
    want = sorted((plane.y(s.value(k, c) or 0.0), n) for n, (c, k) in enumerate(zip(s.y, ends)))
    y = [v for v, _ in want]
    for _ in range(60):
        for i in range(len(y) - 1):
            if (over := high + 14 - (y[i + 1] - y[i])) > 0:
                y[i], y[i + 1] = y[i] - over / 2, y[i + 1] + over / 2
        y = [min(max(v, plane.box[1] - 20), plane.box[3] - 10) for v in y]
    if any(b - a < high for a, b in zip(y, y[1:])):
        raise ValueError("the lines end too close together for their names. Draw fewer columns")
    x = plane.box[2] + 44
    for v, (own, n) in zip(y, want):
        c, k = s.y[n], ends[n]
        if abs(v - own) > 12:
            p.hair([plane.box[2] + 16, own, x - 8, v], f, 0.3)
        made = p.text(p.write(s.value(k, c) or 0.0, c), 46.0, x, v + 8, bold=True, f=f)
        p.stands_for(made, "text", k, c, format=p.format(c))
        p.text(c, NAME, x, v + 8 + 1.2 * NAME, "quiet", f=f + p.when.fr(0.1))
