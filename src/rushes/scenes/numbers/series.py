"""Rows in an order as pictures (#1098): bars, and what is made of them."""

from __future__ import annotations

import datetime as dt
import itertools
import math
import re

import numpy as np

from .. import shapes as S
from ..build import disc
from ..play import digits
from ..style import _mix
from .base import AXIS, NAME, NOTE, SETTLE_S, SMALLEST, TEXT_CONTRAST, Box, Page, column_shape, contrast
from .doc import Series
from .table import MOST_DECIMALS

GROW_S = 0.55  # how long one bar takes at least
BACK = 0.62  # how far what is not talked about goes towards the paper
WIDEST = 120.0
THIN = 2.2  # a bar and the air beside it take at least this much
_IN_TIME = re.compile(
    r"(?<!\d)(?:1[5-9]|20)\d\d(?!\d)|\bFY ?\d\d|^\W*(?:day|week|month|year|hour|round|q|h|w)?\W*\d+[\d./: -]*$|"
    r"^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[ .'-]*\d+$",
    re.IGNORECASE,
)
FEW = 12  # so many rows are named one by one, and have their values on them when nothing is pointed out
LABEL = 40.0
WAVE_S, WAVE = 3.2, 0.07  # a faint shade runs through what stands, this long and this strong


# ------------------------------------------------------------------------------------------- what the rows are called
class Names:
    """What stands under the rows. Rows with names of their own (countries, products) are all named, on up to three lines or
    turned upwards; years and dates follow one another, so with many of them the first and the last are enough."""

    def __init__(self, p: Page, each: float, room: float):
        self.p, self.texts = p, p.s.names
        self.turned, self.rows, self.size = False, None, AXIS
        self.deep = 2.0 * AXIS  # how far they reach below the picture
        # "Model 1" is a name; 2001, Q1 2020 and FY2024 follow one another
        must = p.s.table.kind(p.s.x) == "text" and not all(_IN_TIME.search(t) for t in self.texts)
        if not must and len(self.texts) > FEW:
            return
        for size in (AXIS, SMALLEST):
            try:
                rows = [p.wrap(t, size, 0.94 * each) for t in self.texts]
            except ValueError:
                continue
            if max(map(len, rows)) <= (3 if must else 1):
                self.rows, self.size, self.deep = rows, size, 2.0 * AXIS + 1.2 * size * (max(map(len, rows)) - 1)
                return
        if not must:
            return
        long = max(p.wide(t, SMALLEST) for t in self.texts)
        if each < 1.25 * SMALLEST or long > room:
            raise ValueError(f"there is no room to name all {len(self.texts)} rows. Show fewer of them, or shorten the names")
        self.turned, self.size, self.deep = True, SMALLEST, long + 1.1 * AXIS

    def draw(self, xs: list[float], y: float, left: float, right: float, edge: float | None = None) -> None:
        """Under the points ``xs``, from the line ``y`` on; the first and the last name reach from ``left`` to ``right``."""
        p = self.p
        edge = p.area[0] if edge is None else edge
        if self.turned:
            for t, x in zip(self.texts, xs):
                p.text(t, self.size, x, y + 0.5 * AXIS, "quiet", turned=True)
        elif self.rows:
            for lines, x in zip(self.rows, xs):
                for k, t in enumerate(lines):
                    em = p.wide(t, self.size)
                    p.text(
                        t,
                        self.size,
                        min(max(x, edge + em / 2), p.area[2] - em / 2),
                        y + 1.3 * AXIS + 1.2 * self.size * k,
                        "quiet",
                        align=0.5,
                    )
        else:
            p.text(self.texts[0], AXIS, left, y + 1.3 * AXIS, "quiet")
            p.text(self.texts[-1], AXIS, right, y + 1.3 * AXIS, "quiet", align=1.0)


def _apart(at: list[float]) -> float:
    """The least distance of two rows, as a share of the way from the first to the last."""
    return min(b - a for a, b in zip(at, at[1:])) / (at[-1] - at[0])


def bar_positions(s: Series, x0: float, x1: float) -> tuple[float, list[float]]:
    """The space for one bar and the centre of each row, keeping gaps between dates."""
    at = list(s.at)
    if s.table.column(s.x).months:  # months are as wide as one another
        at = [float(d.year * 12 + d.month) for d in (dt.date.fromordinal(int(a)) for a in at)]
    near = _apart(at)
    each = (x1 - x0) * near / (1 + near)
    return each, [x0 + each / 2 + (a - at[0]) / (at[-1] - at[0]) * (x1 - x0 - each) for a in at]


class Bars:
    """One bar a row, on a zero line. A year without a value keeps its empty place."""

    def __init__(self, p: Page, roles: tuple[str, str] = ("mark", "cool"), values: bool = False):
        self.p, s = p, p.s
        self.values = [float(s.value(k) or 0.0) for k in range(len(s.rows))]
        x0, y0, x1, y1 = p.area
        self.each, self.x = bar_positions(s, x0, x1)
        if self.each < THIN:
            raise ValueError(
                f"{len(self.x)} rows are too many for bars, or some lie too close together. Show a part of them (from, to), or draw lines"
            )
        self.wide = min(WIDEST, max(1.5, self.each - 3.0) if self.each < 12 else 0.76 * self.each)
        self.roles = roles
        self.role = lambda k: self.roles[self.values[k] < 0]
        self.faded: dict[int, float] = {}  # rows that begin stepped back
        self.nodes: list[dict] = []
        self.under = Names(p, self.each, 0.36 * (y1 - y0))
        self.labels = [p.write(v) for v in self.values] if values and len(self.x) <= FEW else []
        if self.labels and max(p.wide(t, LABEL, True) for t in self.labels) > 0.98 * self.each:
            self.labels = []

    def fit(self, top: float) -> None:
        """Between ``top`` and the names under the bars."""
        p, air = self.p, 1.25 * LABEL if self.labels else 0.0
        self.low = p.foot - self.under.deep - (air if min(self.values) < 0 else 0.0)
        hi, lo = max(0.0, *self.values), min(0.0, *self.values)
        if hi == lo:
            raise ValueError("every value is zero")
        self.one = (self.low - top - air) / (hi - lo)
        self.zero = top + air + hi * self.one

    def tip(self, k: int) -> float:
        return self.zero - self.values[k] * self.one

    def boxes(self) -> list[Box]:
        w, air = self.wide / 2, 1.25 * LABEL if self.labels else 0.0
        if self.labels:
            w = max(w, max(self.p.wide(t, LABEL, True) for t in self.labels) / 2)
        rows = [
            (x - w, min(self.zero, t) - (air if v >= 0 else 0), x + w, max(self.zero, t) + (air if v < 0 else 0))
            for x, t, v in zip(self.x, map(self.tip, range(len(self.x))), self.values)
        ]
        return [*rows, (self.p.area[0], self.zero - 2, self.p.area[2], self.zero + 2)]

    def clear(self, head: Box) -> bool:
        """No bar comes near the title."""
        return not any(a < head[2] + 40 and b < head[3] + 24 for a, b, _, _ in self.boxes())

    def draw(self, marks: list[int], arrivals: np.ndarray | None = None) -> None:
        """The bars come from left to right, each growing from the zero line; the first ones stand on the first frame."""
        p, n = self.p, len(self.values)
        if arrivals is None:
            arrivals, p.spans = p.when.arrive(n, marks)
        done = arrivals
        for k in range(n):
            flat, full = column_shape(self.x[k], self.wide, self.zero, self.tip(k))
            f, d = float(done[k]), 0.0
            if f >= 0:
                begin = next(a for a, b in p.spans if a <= f <= b + 1e-6)
                near = f - max(begin, float(done[k - 1]) if k else begin)  # with few bars one grows all the while
                d = max(p.when.fr(GROW_S), 1.15 * near)
                f = max(begin, f - d)
                d = max(1.0, float(done[k]) - f)
            grow = (
                [[round(f, 1), 0.0, "lin"], [round(f + d, 1), 1.0, "out" if d < p.when.fr(1.2) else "io"]]
                if f >= 0
                else [[0, 1.0, "lin"]]
            )
            node = p.add({
                "id": p.id("bar"), "kind": "turn", "pairs": [[flat, full]], "u": grow, "width": 0,
                "x": [[0, 0.0, "lin"]], "y": [[0, 0.0, "lin"]], "s": [[0, 1.0, "lin"]], "fill": self.role(k), "line": "ink",
                "mix": [["paper", [[0, self.faded.get(k, 0.0), "lin"]]]], "on": [int(max(0, f)), p.when.frames],
            })  # fmt: skip
            p.stands_for(node, "bar", k)
            self.nodes.append(node)
            if self.labels:
                v = self.values[k]
                y = self.tip(k) - 0.32 * LABEL if v >= 0 else self.tip(k) + 1.05 * LABEL
                made = p.text(self.labels[k], LABEL, self.x[k], y, "figure", bold=True, f=max(0.0, f + 0.55 * d), align=0.5)
                p.stands_for(made, "text", k, format=p.format())
        p.scale = {"zero": self.zero, "one": self.one}
        if self.roles[0] == "column":
            p.hair([p.area[0], self.zero, p.area[2], self.zero], colour="quiet", width=2)
        else:
            p.hair([p.area[0], self.zero, p.area[2], self.zero])

    def names(self) -> None:
        self.under.draw(self.x, self.p.foot - self.under.deep, self.x[0] - self.wide / 2, self.x[-1] + self.wide / 2)

    def back(self, but: set[int], f: float) -> None:
        """Everything steps back, except the rows ``but``."""
        d = self.p.when.fr(SETTLE_S)
        for k, n in enumerate(self.nodes):
            track = n["mix"][0][1]
            to, now = (0.0 if k in but else BACK), track[-1][1]
            if to != now:
                track += [[f, now, "lin"], [f + d, to, "io"]]

    def wave(self) -> None:
        """While no bar comes, a shade runs through the ones that stand."""
        p, n = self.p, max(1, len(self.nodes) - 1)
        for a, b in p.quiet():
            b -= p.when.fr(0.3)  # and is gone on the last frames
            times = min(12, max(1, round((b - a) / p.when.fr(WAVE_S))))
            one = (b - a) / times
            for k, node in enumerate(self.nodes):
                if node["on"][0] > a:
                    continue
                if len(node["mix"]) == 1:
                    node["mix"].append(["ink", [[0, 0.0, "lin"]]])
                for i in range(times):
                    f = a + (i + 0.62 * k / n) * one
                    node["mix"][1][1] += [
                        [round(f, 1), 0.0, "lin"],
                        [round(f + 0.19 * one, 1), WAVE, "io"],
                        [round(f + 0.38 * one, 1), 0.0, "io"],
                    ]


def _heading(p: Page, room: float) -> float:
    """Keep the comparison and its source beside the live reading, above both bars and captions."""
    x, top = p.area[:2]
    y = top
    for text, limit, role, bold in (
        (p.doc["title"], 86, "ink", True),
        (p.doc.get("note") or f"Baseline at {p.write(0)}", 41, "quiet", False),
        (f"Source: {p.doc['source']}", 32, "mark", False),
    ):
        size = float(limit)
        while size > (56 if bold else 34) and p.wide(text, size, bold) > room:
            size -= 2
        for line in p.wrap(text, size, room, bold):
            y += size * 0.78
            node = p.text(line, size, x, y, role, bold)
            if role == "mark":
                p.source = node["id"]
            y += size * 0.37
        y += 8
    return y


def _reading(p: Page, b: Bars, arrivals: np.ndarray, x: float, top: float) -> float:
    """Show a whole table row as its bar lands. Never tween between samples or round a year."""
    runs = {max(0, math.ceil(round(float(at), 1))): k for k, at in enumerate(arrivals)}
    for m, f in zip(p.s.marks, p.when.marks):
        runs[int(f)] = m["k"]
    frames = sorted(runs)
    order = [runs[f] for f in frames]
    values = [b.values[k] for k in order]
    names = [p.s.names[k] for k in order]
    room = p.area[2] - x
    fmt = p.format()
    width = max(p.wide(digits({"format": fmt}, v), 1, True) for v in values)
    size = min(146.0, room * 0.96 / width)
    y = top + 0.8 * size
    number = p.number([[f, v, "hold"] for f, v in zip(frames, values)], fmt, size, x, y, values)
    p.stands_for(number, "reading", order[0], format=dict(fmt), rows=[p.s.rows[k] for k in order])
    label = min(48.0, room / max(p.wide(t, 1, True) for t in names))
    y += 0.24 * size + label
    p.ticker(names, frames, label, x, y, 0)
    bottom = y + 0.3 * label
    marks = list(zip(p.s.marks, p.when.marks))
    for i, (m, f) in enumerate(marks):
        if m.get("label"):
            for j, line in enumerate(p.wrap(m["label"], AXIS, room)):
                base = y + (j + 1) * AXIS * 1.32
                caption = p.text(line, AXIS, x, base, "quiet", f=f)
                if i + 1 < len(marks):
                    caption["on"][1] = int(marks[i + 1][1])
                bottom = max(bottom, base + AXIS * 0.32)
    return bottom


def _grid(p: Page, b: Bars) -> None:
    """Two or three round intervals. Name a line only where the first bars leave room for its label."""
    lo, hi = min(0.0, *b.values), max(0.0, *b.values)
    unit = 10 ** math.floor(math.log10((hi - lo) / 3))
    step = next(n * unit for n in (1, 2, 5, 10) if n * unit >= (hi - lo) / 4)
    x0, _, x1, _ = p.area
    fmt = p.format()
    fmt["decimals"] = max(0, -math.floor(math.log10(step)))
    boxes = b.boxes()
    for i in range(math.ceil(lo / step), math.floor(hi / step) + 1):
        if not i:
            continue
        y = b.zero - i * step * b.one
        name = digits({"format": fmt}, i * step)
        width = p.wide(name, AXIS) + 20
        if width < (x1 - x0) * 0.24 and all(
            left > x0 + width or y + AXIS < top or y - AXIS > bottom for left, top, _, bottom in boxes
        ):
            p.text(name, AXIS, x0, y + 0.35 * AXIS, "quiet")
        else:
            width = 0
        p.hair([x0 + width, y, x1, y], colour="rest", width=1.25)


def _lit_bars(p: Page) -> None:
    x0, y0, x1, _ = p.area
    width = x1 - x0
    p.palette["column"] = p.palette["mark"]
    tint = _mix(p.palette["ink"], p.palette["column"], 0.44)
    if contrast(tint, p.palette["paper"]) >= TEXT_CONTRAST:
        p.palette["quiet"] = tint
    p.palette["rest"] = _mix(p.palette["paper"], p.palette["column"], 0.20)
    head = _heading(p, width if p.tall else width * 0.55)
    b = Bars(p, ("column", "column"))
    b.wide = min(64, b.each * 0.79)
    marks = [m["k"] for m in p.s.marks]
    arrivals, p.spans = p.when.arrive(len(b.x), marks)
    bottom = _reading(p, b, arrivals, x0 if p.tall else x1 - 0.40 * width, head + 18 if p.tall else y0)
    top = max(head, bottom) + 36
    b.fit(top)
    if b.low - top < 100:
        raise ValueError("there is no room for the bars above the captions. Shorten the title or the note")
    _grid(p, b)
    b.draw(marks, arrivals)
    b.names()
    if not b.under.rows and not b.under.turned and len(b.x) > FEW:
        last = x0
        names = p.s.names
        if all(re.fullmatch(r"[12]\d{3}", t) for t in names):
            step = next(n for n in (5, 10, 20, 25, 40, 50, 100, 200, 500, 1000) if n * 4 >= abs(int(names[-1]) - int(names[0])))
            ticks = [k for k, t in enumerate(names) if not int(t) % step]
        else:
            ticks = [round(j * (len(b.x) - 1) / 4) for j in range(1, 4)]
        for k in ticks:
            half = p.wide(p.s.names[k], AXIS) / 2
            if last + 120 < b.x[k] - half and b.x[k] + half < x1 - 160:
                p.text(p.s.names[k], AXIS, b.x[k], p.foot - b.under.deep + 1.3 * AXIS, "quiet", align=0.5)
                last = b.x[k] + half
    p.happens("start", p.spans[0][0] if p.spans else 0.0)
    b.wave()
    for k, f in zip(marks, p.when.marks):
        # Even a row that was visible at the start must respond to its spoken cue.
        flash = [[f, 0.0, "lin"], [f + p.when.fr(0.2), 0.55, "out"], [f + p.when.fr(0.65), 0.0, "io"]]
        b.nodes[k]["mix"].append(["cap", flash])
        p.happens("mark", f)


def bars(p: Page) -> None:
    if "cap" in p.palette:
        return _lit_bars(p)
    x0, y0, x1, _ = p.area
    head = p.head(0.62 * (x1 - x0) if not p.tall else x1 - x0)
    alone = not p.s.marks
    b = Bars(p, values=alone)
    own = []
    if alone and not b.labels:  # with nothing pointed out, the picture ends on its last value
        own = [{"k": len(b.values) - 1}]
    # as high as the title lets them: low bars leave the title its place, and high ones stand beside it
    texts, nodes, shapes = list(p.texts), len(p.nodes), dict(p.shapes)
    last = p.when.last()
    marked: list[int] = []
    tries = [(float(t), own) for t in np.linspace(y0 + 10, head[3] + 40, 6)]
    if own:
        tries += [(head[3] + 40, [])]  # without that value rather than without a picture
    for top, more in tries:
        b.fit(top)
        if not b.clear(head):
            continue
        try:
            b.names()
            marked = [_mark(p, b, m, f) for m, f in zip([*p.s.marks, *more], [*p.when.marks, *([last] if more else [])])]
            break
        except ValueError:
            if (top, more) == tries[-1]:
                raise
            p.texts, p.nodes[nodes:], p.drawn[:] = list(texts), [], []
            p.shapes = dict(shapes)
    else:
        raise ValueError("there is no room for what is pointed out. Point out less, or show fewer rows")
    told = p.nodes[nodes:]
    p.nodes[nodes:] = []  # the bars lie under what is written
    b.draw([m["k"] for m in p.s.marks])
    p.nodes += told
    p.happens("start", p.spans[0][0] if p.spans else 0.0)
    for so_far, f in zip(itertools.accumulate([{k} for k in marked], set.union), p.when.marks):
        b.back(so_far, f)
        p.happens("mark", f)
    b.wave()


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
    """Rows from left to right at their values, between ``box``'s sides; the scale need not begin at zero. What the rows are
    called stands under the box, which ends higher for it."""

    def __init__(self, p: Page, box: Box, columns: list[str]):
        s, wide = p.s, box[2] - box[0]
        near = _apart(s.at)
        self.under = Names(p, wide * near / (1 + near), 0.36 * (box[3] - box[1]))
        inset = wide * near / (1 + near) / 2 if self.under.rows or self.under.turned else 0.0
        box = (box[0] + inset, box[1], box[2] - inset, box[3] - (self.under.deep - 2.0 * AXIS))
        self.p, self.box, self.edge = p, box, box[0] - inset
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
        self.under.draw(self.x, self.box[3] + 0.6 * AXIS, self.box[0], self.box[2], self.edge)

    def dots(self, rows: list[int], at: np.ndarray, size: float, role: str, column: str = "") -> None:
        """A dot for each row, there from its frame on (``at``; below 0: from the start)."""
        p = self.p
        p.shapes[name := f"dot-{role}"] = [[role, [disc(28)]]]
        where = [(self.x[k], self.y(p.s.value(k, column) or 0.0)) for k in rows]
        d, come = p.when.fr(0.3), at[at >= 0]
        begin = float(come.min()) if len(come) else 0.0
        forms: list[dict] = [
            {
                "at": 0,
                "dur": 1,
                "ease": "lin",
                "p": [round(v, 2) for (x, y), f in zip(where, at) for v in (x, y, size if f < 0 else 0, 0)],
            }
        ]
        if len(come):
            forms.append({
                "at": begin, "dur": d, "ease": "out", "p": [round(v, 2) for x, y in where for v in (x, y, size, 0)],
                "wait": [round(max(0.0, float(f) - begin), 1) for f in at],
            })  # fmt: skip
        node = p.add({
            "id": p.id("dots"), "kind": "many", "shape": name, "crisp": True, "_loose": True,
            "on": [int(begin) if at.min() >= 0 else 0, p.when.frames], "forms": forms,
        })  # fmt: skip
        for n, k in enumerate(rows):
            p.stands_for(node, "dot", k, column, copy=n)


def _keys(p: Page, at: np.ndarray, values: list[float], digits: int = 5) -> list[list]:
    """A track that is at ``values[k]`` on frame ``at[k]``; it waits where no row comes in."""
    first = max((k for k, f in enumerate(at) if f < 0), default=0)
    out = [[0.0 if at[0] < 0 else round(float(at[0]), 1), round(values[first], digits), "lin"]]
    for k in range(first + 1, len(at)):
        begin = max((a for a, _ in p.spans if a <= at[k]), default=0.0)
        if out[-1][0] < begin:
            out.append([round(begin, 1), out[-1][1], "lin"])
        out.append([round(float(at[k]), 1), round(values[k], digits), "lin"])
    return out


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
    at, p.spans = p.when.arrive(len(values), [m["k"] for m in s.marks])
    f0 = p.spans[0][0] if p.spans else 0.0
    highest = list(itertools.accumulate(values, max))
    tops = [k for k, v in enumerate(values) if k == 0 or v > highest[k - 1]]
    rest = sorted(set(range(len(values))) - set(tops))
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
    line = p.add({
        "id": p.id("line"), "kind": "line", "points": [round(v, 2) for q in points for v in q], "width": 8.0, "colour": "mark",
        "a": [[0, 0.0, "lin"]], "b": _keys(p, at, [v / shares[-1] for v in shares]),
    })  # fmt: skip
    p.stands_for(line, "stairs", 0)
    plane.dots(tops, at[tops], 15.0, "mark")
    rings = []
    for a, b in p.quiet():  # while nothing comes in: round the highest so far
        k = max(k for k in tops if at[k] <= a)
        rings.append((plane.x[k], plane.y(values[k])))
        p.ring(*rings[-1], a, b)
    plane.names()
    # the counter: only ever on a value that was the highest
    seen = max(n for n, k in enumerate(tops) if at[k] < 0)
    steps = [max(0.0, float(math.floor(at[k]))) for k in tops][seen:]
    shown = tops[seen:]
    fmt = p.format()
    em = max(p.wide(p.write(values[k]), 1.0, True) for k in shown)
    size = min(200.0, (words[2] - words[0]) / em)
    deep = max(
        (v for k in shown for c in p.write(values[k]) if c.strip() for q in S.glyph(p.face(True), c) for v in q[1::2]),
        default=0.0,
    )
    under = max(84.0, deep * size + 0.80 * 56.0 + 14.0)  # a g or a p of its unit stands clear of the year under it
    low = words[3] - 20.0 - under
    said = p.text("Highest so far", NAME, words[0], low - 0.74 * size - 0.75 * NAME, "quiet")
    number = p.number(
        [[f, values[k], "hold"] for f, k in zip(steps, shown)], fmt, size, words[0], low, [values[k] for k in shown]
    )
    p.stands_for(number, "counter", 0, rows=[s.rows[k] for k in shown], frames=steps)
    p.ticker([s.names[k] for k in shown], steps, 56.0, words[0] + 4, low + under, 0.0)
    if said["y"][0][1] - NAME < words[1]:
        raise ValueError("the title and the note leave no room for the counter. Make them shorter")
    p.happens("start", f0)
    for m, f in zip(s.marks, p.when.marks):
        k = m["k"]
        near = [(x - 14, y - 14, x + 14, y + 14) for x, y in ((plane.x[i], plane.y(v)) for i, v in enumerate(values))]
        near += [(x - 38, y - 38, x + 38, y + 38) for x, y in rings]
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
    b.fit(head[3] + (40 if p.tall else 60))
    b.names()
    mine = {k: n for n, g in enumerate(s.groups) for k in g["rows"]}
    b.role = lambda k: ("cool", "mark")[mine[k]] if k in mine else "rest"
    b.faded = {k: BACK for k in mine}
    b.draw([g["rows"][-1] for g in s.groups])
    p.happens("start", p.spans[0][0] if p.spans else 0.0)
    d, fmt = p.when.fr(SETTLE_S), p.format()
    if s.most is None:  # the average of 1 and 2 is no whole number
        fmt["decimals"] = min(MOST_DECIMALS, fmt["decimals"] + 1)
    for g, f in zip(s.groups, p.when.marks):
        for k in g["rows"]:
            b.nodes[k]["mix"][0][1] += [[f, BACK, "lin"], [f + d, 0.25, "io"]]
        y, left, right = b.zero - g["mean"] * b.one, b.x[g["rows"][0]] - b.wide / 2, b.x[g["rows"][-1]] + b.wide / 2
        line = p.hair([left, y, right, y], f, SETTLE_S, "ink", 7.0)
        p.stands_for(line, "level", g["rows"][0], rows=[s.rows[k] for k in g["rows"]])
        name = f"average {g['names'][0]} to {g['names'][1]}"
        p.shown(g["mean"], fmt)
        made = p.callout(
            digits({"format": fmt}, g["mean"]), f"{g['label']}, {name}" if g.get("label") else name, ((left + right) / 2, y),
            (x0, y0, x1, p.foot - NOTE), [*b.boxes(), (left, y - 8, right, y + 8)], f + p.when.fr(0.1),
        )  # fmt: skip
        p.stands_for(made[0], "mean", g["rows"][0], rows=[s.rows[k] for k in g["rows"]], format=fmt)
        p.happens("group", f)
    b.wave()


# --------------------------------------------------------------------------------------------------------------- lines
COLOURS = ("mark", "cool", "ink", "hair")


def _runs(s: Series, column: str) -> list[list[int]]:
    """The rows of a column that follow one another; a gap in the file parts them."""
    out: list[list[int]] = [[]]
    for k in range(len(s.rows)):
        if s.value(k, column) is None:
            out.append([])
        else:
            out[-1].append(k)
    return [r for r in out if r]


def lines(p: Page) -> None:
    s, one = p.s, len(p.s.y) == 1
    x0, y0, x1, _ = p.area
    head = p.head(0.62 * (x1 - x0) if not p.tall else x1 - x0)
    at, p.spans = p.when.arrive(len(s.rows), [m["k"] for m in s.marks])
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
    pens = []
    for n, c in reversed(list(enumerate(s.y))):  # the first column lies on top
        wide = 10.0 if n == 0 else 7.0
        p.shapes[f"head-{n}"] = [["paper", [[1.35 * v for v in disc(28)]]], [COLOURS[n], [disc(28)]]]
        p.shapes[f"point-{n}"] = [[COLOURS[n], [disc(28)]]]
        runs = _runs(s, c)
        for run in runs:
            points = [(plane.x[k], plane.y(s.value(k, c) or 0.0)) for k in run]
            f = max(0.0, float(at[run[0]]))
            if len(run) == 1:  # a value between two gaps
                (px, py), grow = (
                    points[0],
                    [[f, 0.0, "lin"], [f + p.when.fr(0.3), 2.0 * wide, "out"]] if f else [[0, 2.0 * wide, "lin"]],
                )
                node = p.add({
                    "id": p.id("point"), "kind": "shape", "shape": f"point-{n}", "on": [int(f), p.when.frames], "x": [[0, round(px, 2), "lin"]],
                    "y": [[0, round(py, 2), "lin"]], "s": grow,
                })  # fmt: skip
                p.stands_for(node, "point", run[0], c)
                ways.append((px - wide, py - wide, px + wide, py + wide))
                continue
            far = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(np.array(points), axis=0).T))])
            line = p.add({
                "id": p.id("line"), "kind": "line", "points": [round(v, 2) for q in points for v in q], "width": wide,
                "colour": COLOURS[n], "a": [[0, 0.0, "lin"]], "b": _keys(p, at[run], [float(v / far[-1]) for v in far]),
                "on": [int(f), p.when.frames],
            })  # fmt: skip
            p.stands_for(line, "line", run[0], c, rows=[s.rows[k] for k in run])
            ways += _along(points)
        have = [k for run in runs for k in run]
        where = [(plane.x[k], plane.y(s.value(k, c) or 0.0)) for k in have]
        f = float(at[have[0]])
        size = 26.0 if n == 0 else 20.0
        pens.append({  # the pen: where the line is now
            "id": p.id("pen"), "_pen": True, "kind": "shape", "shape": f"head-{n}", "on": [int(max(0.0, f)), p.when.frames],
            "x": _keys(p, at[have], [q[0] for q in where], 2), "y": _keys(p, at[have], [q[1] for q in where], 2),
            "s": [[f, 0.0, "lin"], [f + p.when.fr(0.3), size, "out"]] if f >= 0 else [[0, size, "lin"]],
        })  # fmt: skip
        if n == 0:
            first = (at[have], where)
    p.happens("start", p.spans[0][0] if p.spans else 0.0)
    if one and not s.marks:  # one line alone ends on its last value
        s.marks.append({"k": len(s.rows) - 1})
        p.when.marks.append(float(at[-1]))
    tips = [(plane.x[m["k"]], plane.y(s.value(m["k"]) or 0.0)) for m in s.marks]
    rings = []
    for a, b in p.quiet():  # while no row comes in: round what was pointed out last, or where the line is
        n = max((n for n, f in enumerate(p.when.marks) if f <= a + 1), default=None)
        rings.append(tips[n] if n is not None and tips else first[1][max(0, int((first[0] <= a).sum()) - 1)])
        p.ring(*rings[-1], a, b, 34.0)
    for pen in pens:
        p.add(pen)
    if one and (v := s.value(0)) is not None:  # where the line begins, above or below it, when there is room
        begin = p.write(v)
        right, y = max(x0, plane.x[0] - 14) + p.wide(begin, 44.0, True), plane.y(v)
        near = [q for q in ways if q[0] < right + 24]
        spots = [(top, top + 44.0) for top in (y - 90, y - 118, y - 150, y - 190, y - 230, y + 38, y + 66)]
        for top, low in spots:
            if (
                top > head[3] + 8
                and low < plane.box[3] + 6
                and not any(b < low + 12 and top - 8 < d for _, b, _, d in [*near, head])
            ):
                made = p.text(begin, 44.0, right - p.wide(begin, 44.0, True), low - 6, "figure", bold=True)
                p.stands_for(made, "text", 0, format=p.format())
                # its own point: the pen has gone on already
                p.add({"id": p.id("begin"), "kind": "shape", "shape": "point-0", "x": [[0, round(plane.x[0], 2), "lin"]],
                       "y": [[0, round(y, 2), "lin"]], "s": [[0, 20.0, "lin"]]})  # fmt: skip
                if y - low > 80:
                    p.hair([plane.x[0], low + 8, plane.x[0], y - 18])
                break
    if not one:
        _ends(p, plane, ends, float(at[-1]))
    round_it = [(x - 38, y - 38, x + 38, y + 38) for x, y in rings]
    for m, f, tip in zip(s.marks, p.when.marks, tips):
        k = m["k"]
        if (v := s.value(k)) is None:
            raise ValueError(f"{s.names[k]} has no value to point at")
        name = f"{s.names[k]}, {m['label']}" if m.get("label") else s.names[k]
        made = p.callout(
            p.write(v),
            name,
            (tip[0] - 16, tip[1]),
            (x0, y0, x1, plane.box[3]),
            [*ways, *round_it, (tip[0] - 22, tip[1] - 22, tip[0] + 22, tip[1] + 22)],
            f,
        )
        p.stands_for(made[0], "text", k, format=p.format())
        if k != len(s.rows) - 1:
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
        made = p.text(p.write(s.value(k, c) or 0.0, c), 46.0, x, v + 8, "figure", bold=True, f=f)
        p.stands_for(made, "text", k, c, format=p.format(c))
        p.text(c, NAME, x, v + 8 + 1.2 * NAME, "quiet", f=f + p.when.fr(0.1))
