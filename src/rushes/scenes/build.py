"""From a checked document to a score (#1048): where everything stands, and how each thing comes out of the one before.

The stage holds one or more *pictures* in a row (a pictogram, a crowd of them, a map, a chart), each with a number and a
label. A step changes what is there; everything already on the stage moves over to its new place at the same time.
Positions are in units of a 1920 (upright: 1080) wide frame.

How a new thing comes in:

- the first one draws its own outline and fills up;
- more of the same are dealt out of the one that is there; fewer gather back;
- *beside*: another one draws itself next to it, with no arrow; *fresh*: the stage is cleared for it first;
- *flow*: a copy slides out of the last thing and turns into the new one on the way, a line behind it;
- *become*: the last thing's outline turns into the new one's; a crowd streams into the new outline instead;
- a number or a label is uncovered by the edge of its picture as that moves aside, or written from left to right;
- a map's land spreads out from the last thing, which then travels the route; a chart's bars lift it up.

Invariants:
- Nothing changes before its word. Test: tests/test_scenes_build.py::test_every_change_starts_on_its_word
- Text never overlaps text and never leaves the area. Test: tests/test_scenes_build.py::test_texts_keep_apart
- As many copies stand beside a number as it says, or a single one. Test: tests/test_scenes_build.py::test_a_crowd_is_as_many_as_its_number
- A ship is never over land. Test: tests/test_scenes_build.py::test_a_ship_keeps_to_the_water
- The same document gives the same score. Test: tests/test_scenes_build.py::test_the_same_document_gives_the_same_score
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from . import play, sea
from . import shapes as S
from .doc import MANY, ROW
from .style import Style

MOVE_S = 0.62  # how long things take to their new places
DEAL_S = 0.34  # the last copy starts this much after the first
TURN_S = 0.46
DRAW_S = 0.50
WRITE_S = 0.30
GONE_S = 0.20
MOST = 2500  # copies drawn of a crowd, as many as were said; a larger one is a single picture beside its number
PAIR = 0.58  # a number's size beside another picture
CROWD = 120  # the most beside another picture
MARK = 8.0  # the smallest a copy may get
LAND = 0.72  # how far a map's land steps back
OPEN = 99.0  # a cover this far away hides nothing
BIG = 0.82  # an only picture's size, a share of the area's height


@dataclass
class Say:
    """What a document's word numbers mean: output frames of the scene, and the words themselves."""

    on: list[int]  # the frame each word starts at
    off: list[int]
    text: list[str]


@dataclass
class Text:
    lines: list[list[str]]
    ids: list[str]
    size: float = 0.0
    wide: list[float] = field(default_factory=list)


@dataclass
class Number:
    id: str
    value: float
    format: dict
    wide: float  # of the final figure, em 1
    size: float = 0.0


@dataclass
class Pic:
    id: str
    kind: str  # icon | map | chart
    icon: str = ""
    count: int = 1
    shown: int = 1  # copies drawn
    part: int | None = None
    box: tuple[float, float, float, float] = (0, 0, 0, 0)
    node: dict = field(default_factory=dict)
    number: Number | None = None
    label: Text | None = None
    extra: dict = field(default_factory=dict)


Box = tuple[float, float, float, float]


class Stage:
    def __init__(
        self, doc: dict, say: Say, frames: int, fps: float, style: Style, size: tuple[int, int], area: Box | None = None
    ):
        self.doc, self.say, self.frames, self.fps, self.style = doc, say, frames, fps, style
        self.palette = dict(style.palette)
        self.tall = size[1] > size[0]
        self.w = 1080.0 if self.tall else 1920.0
        self.h = round(self.w * size[1] / size[0], 3)
        mx, my = (0.075 * self.w, 0.07 * self.h) if self.tall else (0.06 * self.w, 0.08 * self.h)
        self.area: Box = area or (mx, my, self.w - mx, self.h - my)
        self.source_line = 0.030 * self.w if self.tall else 0.018 * self.w, self.area[3]
        if doc.get("sources"):  # it has a line of its own at the foot, above the captions
            self.area = (*self.area[:3], self.area[3] - 2.2 * self.source_line[0])
        self.beside_head = (self.area[1], 0.0)
        self.nodes: list[dict] = []
        self.shapes: dict[str, Any] = {}
        self.pics: list[Pic] = []
        self.joins: list[dict] = []
        self.facts: list[dict] = []  # what changed on which word: read by the checks
        self.k = 0
        self.hold = 0.0
        self.map: dict | None = None  # which part of the world is shown, for the checks

    # ------------------------------------------------------------------------------------------------ small helpers
    def fr(self, seconds: float) -> float:
        return max(1.0, round(seconds * self.fps))

    def new(self, name: str) -> str:
        self.k += 1
        return f"{name}-{self.k}"

    def add(self, node: dict, below: str | None = None) -> dict:
        node.setdefault("on", [0, self.frames])
        if below is not None:
            at = next(i for i, n in enumerate(self.nodes) if n["id"] == below)
            self.nodes.insert(at, node)
        else:
            self.nodes.append(node)
        return node

    def key(self, track: list, f: float, v: float, ease: str, dur: float) -> None:
        """Go over to ``v`` from frame ``f`` on, wherever the track is by then."""
        from .play import value  # noqa: PLC0415

        now = value(track, f)
        while track and track[-1][0] > f:
            track.pop()
        if not track or track[-1][0] < f:
            track.append([f, round(now, 3), "lin"])
        track.append([f + dur, round(v, 3), ease])

    def icon(self, name: str) -> str:
        self.shapes.setdefault(name, S.pictogram(name))
        return name

    # ------------------------------------------------------------------------------------------------ places
    def boxes(self) -> list[tuple[Box, tuple[float, float, float, str]]]:
        """For each picture its box, and its text's place (left or middle, top, width, how it is aligned)."""
        x0, y0, x1, y1 = self.area
        w, h = x1 - x0, y1 - y0
        n = len(self.pics)
        if n == 1:
            p = self.pics[0]
            if p.kind != "icon":
                return [(self.area, (x0, y1 - 0.30 * h, 0.40 * w, "left"))]
            if p.number is None and p.label is None:
                return [(self.area, (x0, y1, w, "left"))]
            if p.number is None:
                return [((x0, y0, x1, y1 - 0.17 * h), ((x0 + x1) / 2, y1 - 0.115 * h, w, "middle"))]
            if self.tall:
                return [((x0, y0 + 0.33 * h, x1, y1), (x0, y0 + 0.02 * h, w, "left"))]
            col = 0.40 * w
            return [((x0 + col + 0.045 * w, y0, x1, y1), (x0, (y0 + y1) / 2, col, "left"))]
        out = []
        if self.tall:
            each = (h - 0.05 * h * (n - 1)) / n
            for k in range(n):
                top = y0 + k * (each + 0.05 * h)
                out.append(((x0, top, x0 + 0.42 * w, top + each), (x0 + 0.48 * w, top + each / 2, 0.52 * w, "left")))
            return out
        gap = 0.10 * w if n == 2 else 0.07 * w
        each = (w - gap * (n - 1)) / n
        texts = 0.0  # the height the words below the pictures take
        if any(p.number for p in self.pics):
            texts += 0.72 * PAIR * self.style.number
        if any(p.label for p in self.pics):
            texts += 1.80 * 0.86 * self.style.label
        for k in range(n):
            left = x0 + k * (each + gap)
            deep = h - texts - 0.07 * h if texts else h
            top = y0
            out.append(((left, top, left + each, top + deep), (left + each / 2, top + deep + 0.07 * h, each, "middle")))
        return out

    def grid(self, n: int, box: Box, icon: str) -> np.ndarray:
        """Places and sizes of ``n`` copies in ``box``, row by row."""
        x0, y0, x1, y1 = box
        ew, eh = S.extent(icon)
        if n == 1:
            s = min(
                BIG * (self.area[3] - self.area[1]),
                (0.92 if len(self.pics) == 1 else 0.88) * (x1 - x0) / ew,
                0.94 * (y1 - y0) / eh,
            )
            if self.tall:
                s = min(s, 0.72 * self.w)
            return np.array([[(x0 + x1) / 2, (y0 + y1) / 2, s, 0.0]])
        w, h = x1 - x0, y1 - y0
        best = None
        for cols in range(1, n + 1):
            rows = math.ceil(n / cols)
            cell = min(w / (cols * max(0.86, ew)), h / (rows * max(0.86, eh)))
            empty = (cols * rows - n) / cols
            cost = (
                -math.log(cell)
                + (0.0 if empty == 0 else 0.22 + 0.10 * empty)
                + (0.35 if n > 4 and (rows == 1 or cols == 1) and cell < 0.12 * w else 0.0)
            )
            if best is None or cost < best[0]:
                best = (cost, cols, rows, cell)
        _, cols, rows, cell = best  # type: ignore[misc]
        cell = min(cell, (0.40 if n > 3 else 0.66) * (self.area[3] - self.area[1]))
        cw, ch = cell * max(0.86, ew), cell * max(0.86, eh)
        cw, ch = min(w / cols, cw * 1.12), min(h / rows, ch * 1.12)  # the rows breathe where there is room
        s = 0.80 * min(cw / max(ew, 1e-6), ch / max(eh, 1e-6))
        s = min(s, 0.82 * cell)
        out = []
        for k in range(n):
            r, c = divmod(k, cols)
            last = n - r * cols
            shift = (cols - last) * cw / 2 if last < cols and rows > 1 else 0.0
            left = (x0 + x1) / 2 - cols * cw / 2 + shift
            top = (y0 + y1) / 2 - rows * ch / 2
            out.append([left + (c + 0.5) * cw, top + (r + 0.5) * ch, s, 0.0])
        return np.asarray(out)

    def fits(self, n: int, box: Box, icon: str) -> int:
        """How many copies are drawn for ``n``: all of them, or one when they would be too many or too small to see."""
        most = MOST if len(self.pics) == 1 else CROWD
        return n if n <= most and float(self.grid(n, box, icon)[0, 2]) >= MARK else 1

    # ------------------------------------------------------------------------------------------------ settling
    def settle(self, f: float, first: Sequence[str] = ()) -> None:
        """Everything on the stage goes to its place, starting at frame ``f``. Pictures in ``first`` are new and were
        placed by whoever made them."""
        d = self.fr(MOVE_S)
        for p, (box, _) in zip(self.pics, self.boxes()):
            if p.shown > 1 and p.id not in first:
                p.shown = self.fits(p.count, box, p.icon)
        late, self.hold = self.hold, 0.0
        base = max((self.figure(p, w[2]) for p, (_, w) in zip(self.pics, self.boxes()) if p.number), default=0.0)
        for p, (box, words) in zip(self.pics, self.boxes()):
            moved = box != p.box
            p.box = box
            if p.id not in first and moved and p.kind == "icon":
                self.hurry(p, f)
                at = self.places(p)
                over = self.left_of(p) - float((at[:, 0] - at[:, 2] / 2).min())
                if p.number and over > 0:
                    # its number goes below it: the crowd makes way upwards first, and comes over once that is there
                    up = at.copy()
                    up[:, 0] += 0.75 * over
                    self.form(p, f, up, 0.45 * d, "out")
                    self.form(p, f + 0.1 * d, at, 0.75 * d, "out")
                    self.words_at(p, words, f, 0.4 * d, base)
                    continue
                self.form(p, f, at, d, "out")
            self.words_at(p, words, f if p.id in first else f + late, d, base)
            if late and p.id not in first:
                p.extra["moved"] = f
        for j in self.joins:
            a, b = (next((p for p in self.pics if p.id == q), None) for q in j["_ends"])
            if a and b and j["on"][0] < f:
                if pts := self.between(a, b):
                    j.setdefault("moves", []).append({"at": f, "dur": d, "p": pts})
                else:  # no room left for it
                    self.unjoin(j, f)
        self.joins = [j for j in self.joins if j["on"][1] == self.frames]

    @staticmethod
    def there(p: Pic, f: float) -> np.ndarray:
        """Where the copies are at frame ``f``, on their way or not."""
        node = {k: v for k, v in p.node.items() if k not in ("live", "beat")} | {"forms": [dict(g) for g in p.node["forms"]]}
        return play.formation(play.ready({"nodes": [node]})["nodes"][0], f)

    @staticmethod
    def left_of(p: Pic) -> float:
        last = np.asarray(p.node["forms"][-1]["p"], float).reshape(-1, 4)
        last = last[last[:, 2] > 0]
        return float((last[:, 0] - last[:, 2] / 2).min()) if len(last) else 0.0

    def unjoin(self, j: dict, f: float) -> None:
        """An arrow goes the way it came."""
        j["a"].append([f, 0.0, "lin"])
        j["a"].append([f + self.fr(0.2), 1.0, "io"])
        j["on"][1] = int(f + self.fr(0.2))

    def figure(self, p: Pic, wide: float) -> float:
        """How large a picture's number is set."""
        return min(self.style.number * (1.0 if len(self.pics) == 1 else PAIR), wide / max(0.2, p.number.wide))  # type: ignore[union-attr]

    def places(self, p: Pic) -> np.ndarray:
        at = self.grid(p.shown, p.box, p.icon)
        if p.part is not None and p.shown > 1:
            rest = np.arange(len(at)) >= p.part
            at[rest, 3] = 1.0
            at[rest, 2] *= 0.86
        return at

    def form(
        self, p: Pic, f: float, at: np.ndarray, dur: float, ease: str, wait: np.ndarray | None = None, swing: float = 0.0
    ) -> None:
        forms = p.node["forms"]
        have = len(forms[0]["p"]) // 4
        if len(at) < have:  # copies too many shrink into the nearest that stays
            last = np.asarray(forms[-1]["p"], float).reshape(-1, 4)
            if p.kind == "icon" and (last[len(at) :, 2] > 0).any():
                self.thin(p, share_of(last, last), share_of(at, at))
                last = np.asarray(forms[-1]["p"], float).reshape(-1, 4)
            more = last[len(at) :].copy()
            alive = last[:, 2] > 0
            old = share_of(more, last[alive] if alive.any() else last)
            near = np.argmin(((old[:, None] - share_of(at, at)[None]) ** 2).sum(2), 1)
            more[:, :2], more[:, 2] = at[near, :2], 0
            at = np.vstack([at, more])
            if wait is not None:
                wait = np.concatenate([wait, np.zeros(len(more))])
        g: dict[str, Any] = {"at": f, "dur": dur, "ease": ease, "p": [round(float(v), 2) for v in at.reshape(-1)]}
        if wait is not None and float(wait.max()) > 0:
            g["wait"] = [round(float(v), 1) for v in wait]
        if swing:
            g["swing"] = swing
        forms.append(g)

    def thin(self, p: Pic, old: np.ndarray, new: np.ndarray) -> None:
        """A crowd grows smaller evenly: the copies that stay (the first ones) are taken from all over it."""
        far = ((new[:, None] - old[None]) ** 2).sum(2)
        far[:, np.asarray(p.node["forms"][-1]["p"], float).reshape(-1, 4)[:, 2] <= 0] = 9e9  # one that is gone cannot stay
        keep: list[int] = []
        for row in far:
            row[keep] = 1e12
            keep.append(int(np.argmin(row)))
        order = np.concatenate([keep, np.setdiff1d(np.arange(far.shape[1]), keep)]).astype(int)
        for g in p.node["forms"]:
            g["p"] = np.asarray(g["p"], float).reshape(-1, 4)[order].reshape(-1).tolist()
            if g.get("wait"):
                g["wait"] = [g["wait"][k] for k in order]

    # ------------------------------------------------------------------------------------------------ words and numbers
    def room(self, p: Pic, f: float) -> None:
        """The land makes room for a number: as large as it fits where it covers no name, place or route."""
        x0, y0, x1, y1 = self.area
        at = p.extra["full"]
        ways = np.asarray(p.extra["ways"], float).reshape(-1, 2)
        taken = list(p.extra.get("names", []))
        if (rider := p.extra.get("rider")) is not None:
            x, y, s, _ = np.asarray(rider.node["forms"][-1]["p"], float).reshape(-1, 4)[0]
            taken.append((x - s / 2, y - s / 2, x + s / 2, y + s / 2))
        best = None
        for share in (0.62, 0.52, 0.42, 0.34):
            size = min(self.style.number * share, 0.8 * (x1 - x0) / max(0.2, p.number.wide))  # type: ignore[union-attr]
            small = self.style.label * (1.0 if share > 0.5 else 0.8)
            wide = max(p.number.wide * size, *(w * small for w in (p.label.wide if p.label else [0])))  # type: ignore[union-attr]
            tall = 0.72 * size + ((1.80 + 1.22 * (len(p.label.lines) - 1)) * small if p.label else 0.0)
            for left in np.linspace(x0, max(x0, x1 - wide), 13):
                for top in np.linspace(y0, max(y0, y1 - tall), 9):
                    a, b, c, d = left - 36, top - 36, left + wide + 36, top + tall + 36
                    if any(q[0] < c and a < q[2] and q[1] < d and b < q[3] for q in taken):
                        continue
                    hits = int(((ways[:, 0] > a) & (ways[:, 0] < c) & (ways[:, 1] > b) & (ways[:, 1] < d)).sum())
                    mine = (at[:, 0] > a) & (at[:, 0] < c) & (at[:, 1] > b) & (at[:, 1] < d)
                    cost = 1000 * hits + int(mine.sum()) + 60 * int((mine & (at[:, 3] < 0.1)).sum())
                    edge = min(left - x0, max(x0, x1 - wide) - left) / self.w + min(top - y0, max(y0, y1 - tall) - top) / self.h
                    if best is None or cost + 40 * edge < best[0]:
                        best = (cost + 40 * edge, left, top, (a + 36, b + 36, c - 36, d - 36), size, small)
            if best is not None and best[0] < 900:
                break
        if best is None:
            raise ValueError("the map has no room for the number")
        _, left, top, spot, size, small = best
        p.extra["cleared"] = self.soft(p, spot, 1.4 * small)
        self.lay(p, f)
        p.extra["room"] = (float(left), float(top), size, small)

    def words_at(self, p: Pic, place: tuple[float, float, float, str], f: float, d: float, base: float = 0.0) -> None:
        """Move a picture's number and label to ``place``, sized to its width."""
        x, y, wide, how = place
        num, lab = p.number, p.label
        if num is None and lab is None:
            return
        only = len(self.pics) == 1
        small = self.style.label * (1.0 if only else 0.86)
        size = 0.0
        if num:
            size = self.figure(p, wide)
        if lab:
            small = min(small, *(wide / max(0.2, w) for w in lab.wide))
        lead = 1.22 * small
        tall = (0.72 * size if num else 0.0) + (0.80 * small + 0.74 * small + lead * (len(lab.lines) - 1) if lab else 0.0)
        if p.extra.get("room"):
            x, top, size, small = p.extra["room"]
        elif how == "left" and not (self.tall and only):
            top = y - tall / 2
        else:
            top = y
        if num:
            num.size = size
            n = next(n for n in self.nodes if n["id"] == num.id)
            left = x - self.bearing(n) * size if how == "left" else x - num.wide * size / 2
            self.go(n, f, d, left, top + 0.72 * max(size, 0.0 if only else base), size)
        if num or (base and not only):
            top += 0.72 * max(size, 0.0 if only else base) + 0.80 * small
        if lab:
            for id_, w in zip(lab.ids, lab.wide):
                n = next(n for n in self.nodes if n["id"] == id_)
                left = x if how == "left" else x - w * small / 2
                self.go(n, f, d, left, top + 0.74 * small, small)
                top += lead
            lab.size = small

    def bearing(self, n: dict) -> float:
        """The white in front of a number's first letter: figures and label start on one edge."""
        from .play import set_line  # noqa: PLC0415

        first, at = set_line(self.reading(n["_goal"], n["format"]), n["letters"], n["tracking"])[0]
        return at + min(v for p in self.shapes[first][0][1] for v in p[::2])

    def go(self, n: dict, f: float, d: float, x: float, y: float, s: float) -> None:
        if n.pop("_new", False):
            n["x"], n["y"], n["s"] = [[f, round(x, 2), "lin"]], [[f, round(y, 2), "lin"]], [[f, round(s, 2), "lin"]]
            return
        for t, v in ((n["x"], x), (n["y"], y), (n["s"], s)):
            if abs(t[-1][1] - v) > 0.05:
                self.key(t, f, v, "out", d)

    def write(self, n: dict, f: float, d: float, wide: float) -> None:
        """Uncover a text from left to right."""
        n["cover"] = [
            [[0, -OPEN, "lin"]],
            [[f, -0.06, "lin"], [f + d, round(wide + 0.08, 3), "io"], [f + d + 1, OPEN, "hold"]],
            -1.3,
            0.5,
        ]
        n["on"][0] = int(f)

    def wipe(self, id_: str, f: float, back: bool = False) -> None:
        """Take a text away the way it came, from left to right; ``back``: towards the left, for what comes from the right."""
        n = next(n for n in self.nodes if n["id"] == id_)
        if f <= n["on"][0]:  # it never came
            n["on"][1] = n["on"][0]
            return
        from .play import value  # noqa: PLC0415

        d, wide = self.fr(0.1 if back else GONE_S), n.get("_wide", 1.0)
        left, right, up, down = n.get("cover") or [[[0, -OPEN, "lin"]], [[0, OPEN, "lin"]], -1.3, 0.5]
        now = min(value(right, f), wide + 0.2)
        if back:
            n["cover"] = [left, [*(k for k in right if k[0] < f), [f, round(now, 3), "hold"], [f + d, -0.1, "out"]], up, down]
            n["on"][1] = int(f + d)
            return
        n["cover"] = [
            [*left, [f, -0.1, "hold"], [f + d, round(wide + 0.1, 3), "out"]],
            [*(k for k in right if k[0] < f), [f, round(now, 3), "hold"]],
            up,
            down,
        ]
        n["on"][1] = int(f + d)

    def make_label(self, p: Pic, label: dict, f: float) -> None:
        if p.label:
            p.extra["again"] = True
            for id_ in p.label.ids:
                self.wipe(id_, f)
        lines = wrap(label["words"], self.style)
        p.label = Text(lines, [], 0.0, [])
        for line in lines:
            id_, wide = self.line(line, f)
            p.label.ids.append(id_)
            p.label.wide.append(wide)

    def line(self, words: list[str], f: float, paper: bool = False) -> tuple[str, float]:
        """One line of text as a node still without a place, and its width."""
        text = " ".join(words)
        polys, wide = S.text(self.style.small, text)
        id_ = self.new("text")
        self.shapes[id_] = [*([["paper", [box(-0.34, -1.02, wide + 0.34, 0.40, 0.3)]]] if paper else []), ["ink", polys]]
        xs = S.advances(self.style.small, text, -0.018)
        ends, at = [], 0
        for w in words:
            at += len(w)
            ends.append(round(xs[min(at, len(xs) - 1)] + 0.03, 4))
            at += 1
        self.add(
            {
                "id": id_,
                "kind": "shape",
                "shape": id_,
                "on": [int(f), self.frames],
                "_new": True,
                "_wide": wide,
                "_ends": ends,
                "_text": text,
            }
        )
        return id_, wide

    def make_number(self, p: Pic, value: float, fmt: dict, f: float, other: bool = False) -> dict:
        """The number of a picture; the one that is there runs on, unless it counts something else (``other``)."""
        from .play import set_line  # noqa: PLC0415

        text = self.reading(value, fmt)
        letters = {}
        figure = max(S.advance(self.style.big, c) for c in "0123456789")
        for ch in {*"0123456789", *text, *(",." if value >= 1000 or fmt["decimals"] else "")}:
            name = f"glyph-{ord(ch)}"
            wide = S.advance(self.style.big, ch)
            fixed = figure if ch.isdigit() else wide
            self.shapes.setdefault(name, [["ink", S.glyph(self.style.big, ch) if ch != " " else []]])
            letters[ch] = [name if ch != " " else "", round(fixed, 4), round((fixed - wide) / 2, 4)]
        wide = set_line(text, letters, self.style.tracking)[-1][1]
        if p.number:
            n = next(n for n in self.nodes if n["id"] == p.number.id)
            same = p.number.format == fmt and not other
            if same:
                n["letters"] |= letters
                p.number.value, p.number.wide = value, wide
                n |= {"_wide": wide, "_goal": value}
                return n
            self.wipe(p.number.id, f)
        id_ = self.new("number")
        n = {
            "id": id_, "kind": "number", "format": fmt, "letters": letters, "tracking": self.style.tracking, "align": 0.0,
            "value": [[f, 0.0, "lin"]], "on": [int(f), self.frames], "_new": True, "_wide": wide, "_goal": value,
        }  # fmt: skip
        p.number = Number(id_, value, fmt, wide)
        return self.add(n)

    @staticmethod
    def reading(value: float, fmt: dict) -> str:
        from .play import digits  # noqa: PLC0415

        return digits({"format": fmt}, value)

    def run(self, n: dict, f: float, value: float, until: float) -> None:
        """The figures run to ``value`` while it is being said."""
        d = max(self.fr(0.35), until - f)
        self.key(n["value"], f, value, "out", d)

    # ------------------------------------------------------------------------------------------------ steps
    def score(self) -> dict:
        self.plan = [{"f": float(self.say.on[step["word"]]), "do": step["do"]} for step in self.doc["steps"]]
        if any("subject" in o for o in self.doc["objects"].values()):
            self.head()
        for step in self.doc["steps"]:
            f = float(self.say.on[step["word"]])
            before = len(self.nodes)
            getattr(self, "do_" + step["do"])(step, f)
            self.facts.append(
                {"word": step["word"], "f": int(f), "do": step["do"], "of": step["of"], "made": len(self.nodes) - before}
            )
        if self.doc.get("sources"):
            size, low = self.source_line
            f = float(min(0, *(x["f"] for x in self.facts)) - self.fr(WRITE_S))  # from the first frame on, as beside a table
            id_, _ = self.line(["Source:", *", ".join(self.doc["sources"]).split()], f)
            self.go(next(n for n in self.nodes if n["id"] == id_), f, 0, self.area[0], low - 0.24 * size, size)
            self.write(next(n for n in self.nodes if n["id"] == id_), f, self.fr(WRITE_S), 9)
        return self.finish()

    def finish(self) -> dict:
        # a slow push all the way: nothing stands quite still. A map fills the frame from the start
        z0, z1 = (1.0, 1.0 + 0.6 * self.style.push) if any(o["kind"] == "map" for o in self.doc["objects"].values()) else (
            1.0 - self.style.push / 2, 1.0 + self.style.push / 2)  # fmt: skip
        for n in self.nodes:
            n.pop("_new", None)
        return {
            "w": self.w, "h": self.h, "fps": self.fps, "frames": self.frames, "palette": self.palette,
            "camera": {"x": [[0, 0.0, "lin"]], "y": [[0, 0.0, "lin"]], "z": [[0, round(z0, 4), "lin"], [self.frames, round(z1, 4), "lin"]]},
            "shapes": self.shapes, "nodes": self.nodes, "facts": self.facts, "area": list(self.area), "map": self.map,
        }  # fmt: skip

    def pic(self, id_: str) -> Pic:
        return next(p for p in self.pics if p.id == id_)

    def _crowd(self, id_: str, icon: str, at: np.ndarray, f: float) -> Pic:
        p = Pic(id_, "icon", icon)
        p.node = {
            "id": id_,
            "kind": "many",
            "shape": self.icon(icon),
            "on": [int(f), self.frames],
        }
        p.node["forms"] = [{"at": f, "dur": 1, "ease": "lin", "p": [round(float(v), 2) for v in at.reshape(-1)]}]
        return p

    def do_show(self, step: dict, f: float) -> None:
        """The first thing: its outline draws itself, then the colour rises in it."""
        o = self.doc["objects"][step["of"]]
        p = Pic(step["of"], "icon", o["icon"])
        self.pics.append(p)
        if step.get("label"):
            self.make_label(p, step["label"], f)
            p.extra["again"] = step["do"] != "show"  # after the words that make way for it
        p.box = self.boxes()[-1][0]
        at = self.grid(1, p.box, p.icon)
        node = self._crowd(p.id, p.icon, at, f)
        p.node = self.add(node.node)
        self.rise(p, at[0], f)
        self.settle(f, [p.id])
        if step.get("label"):
            self._write_label(p, step["label"], f)

    def do_fresh(self, step: dict, f: float) -> None:
        """The stage is cleared, and the new picture draws itself there."""
        for q in list(self.pics):
            self.clear(q, f)
        self.do_show(step, f)

    def do_beside(self, step: dict, f: float) -> None:
        """Another picture draws itself next to the last one; nothing says that one leads to the other."""
        if len(self.pics) >= ROW:
            self.clear(self.pics[0], f, back=True)
        self.do_show(step, f)

    def clear(self, p: Pic, f: float, back: bool = False) -> None:
        """A picture shrinks where it stands, its words are wiped (``back``: away from what comes over from the right)."""
        self.hurry(p, f)
        self.pics.remove(p)
        self.hold = 3.0 if back else 0.0  # what comes over waits until these words are gone
        for id_ in [*(p.label.ids if p.label else []), *([p.number.id] if p.number else [])]:
            self.wipe(id_, f, back)
        for j in [j for j in self.joins if p.id in j["_ends"]]:
            self.unjoin(j, f)
            self.joins.remove(j)
        at = np.asarray(p.node["forms"][-1]["p"], float).reshape(-1, 4).copy()
        at[:, 2] = 0
        self.form(p, f, at, self.fr(0.24), "io")
        p.node["on"][1] = int(f + self.fr(0.24))

    def rise(self, p: Pic, at: np.ndarray, f: float, late: float = 0.35) -> None:
        """Draw the outline of ``p`` at ``at`` and let the colour rise in it."""
        x, y, s, _ = at
        d = self.fr(DRAW_S)
        p.extra["birth"] = (f, [p.node])
        for ring in S.outline(p.icon):
            q = np.asarray(ring).reshape(-1, 2) * s + (x, y)
            q = np.vstack([q, q[:1]])
            line = self.add(
                {
                    "id": self.new("draw"), "kind": "line", "points": [round(float(v), 2) for v in q.reshape(-1)], "width": S.line_width(p.icon) * s,
                    "colour": "ink", "a": [[f, 0.0, "lin"]], "b": [[f, 0.0, "lin"], [f + d, 1.0, "out"]], "on": [int(f), int(f + d + 3)],
                }
            )  # fmt: skip
            p.extra["birth"][1].append(line)
        g = f + round(late * d)
        far = 9999.0
        low, high = y + 0.56 * s, y - 0.56 * s
        p.node["on"][0] = int(g)
        p.node["clip"] = [
            [[0, -far, "lin"]],
            [[g, low, "lin"], [g + d, high, "io"], [g + d + 1, -far, "hold"]],
            [[0, far, "lin"]],
            [[0, far, "lin"]],
        ]

    def hurry(self, p: Pic, f: float) -> None:
        """What is still on its way to being ``p`` is there by frame ``f``: the next change starts from it."""
        start, nodes = p.extra.pop("birth", (f, []))
        keys = {}  # by identity: two nodes may share a track
        for n in nodes:
            tracks = (
                [n.get(t, []) for t in ("x", "y", "s", "u", "a", "b")]
                + list(n.get("clip", []))
                + [t for _, t in n.get("mix", [])]
            )
            keys |= {id(k): k for t in tracks for k in t if k[0] > start}
        last = max((k[0] for k in keys.values()), default=0)
        if last <= f or f - start < 3:
            return
        share = (f - start) / (last - start)
        for k in keys.values():
            k[0] = round(start + (k[0] - start) * share, 2)
        for n in nodes:
            late = 1 if n["kind"] == "line" else 0  # its drawing lies under it by then
            n["on"] = [round(start + (v - start) * share) + late if start < v < self.frames else v for v in n["on"]]

    def do_count(self, step: dict, f: float) -> None:
        """More of the same are dealt out of what is there."""
        p = self.pic(step["of"])
        self.hurry(p, f)
        n = int(step["n"])
        if n >= MANY:
            for q in [q for q in self.pics if q is not p]:
                self.clear(q, f)
                p.extra["again"] = True
        old = np.asarray(p.node["forms"][-1]["p"], float).reshape(-1, 4)[: p.shown]
        p.count, p.part = n, None
        if step.get("value") is not None:
            self._figures(p, step, f)
        else:  # another count than the number that stands there
            for id_ in [*(p.label.ids if p.label else []), *([p.number.id] if p.number else [])]:
                self.wipe(id_, f)
                p.extra["again"] = True
            p.number = p.label = None
            if step.get("label"):
                self.make_label(p, step["label"], f)
        p.box = self.boxes()[self.pics.index(p)][0]
        p.shown = self.fits(n, p.box, p.icon)
        p.node.setdefault("_says", []).append([f, n])
        at = self.places(p)
        if len(at) < len(old):  # a single one stands for more than can be drawn
            self.form(p, f, at, self.fr(MOVE_S), "out")
            self.settle(f, [p.id])
            self._uncover(p, step, f)
            return
        # every new copy starts from the nearest one that is there; who is there takes the nearest new place
        at = nearest_first(at, old)
        if len(at) > len(old):
            near = np.argmin(((at[:, None, :2] - old[None, :, :2]) ** 2).sum(2), 1)
            forms = p.node["forms"]
            for g in forms:  # the new ones ride along with the one they come from, without a size: they grow as they leave
                q = np.asarray(g["p"], float).reshape(-1, 4)
                more = q[near[len(old) :]].copy()
                more[:, 2] = 0.0
                g["p"] = [round(float(v), 2) for v in np.vstack([more, q[: len(old)]]).reshape(-1)]
                if "wait" in g:
                    w = np.asarray(g["wait"])
                    g["wait"] = [float(v) for v in np.concatenate([w[near[len(old) :]], w[: len(old)]])]
            at = np.vstack([at[len(old) :], at[: len(old)]])  # the ones that were there are painted last
        mid = old[:, :2].mean(0)
        far = np.hypot(*(at[:, :2] - mid).T)
        wait = np.zeros(len(at))
        if len(at) > 3:
            wait = far / far.max() * self.fr(DEAL_S)
        self.form(p, f, at, self.fr(MOVE_S), "out", wait)
        self.settle(f, [p.id])
        self._uncover(p, step, f)

    def do_share(self, step: dict, f: float) -> None:
        """Some of them stay, the others step back."""
        p = self.pic(step["of"])
        p.part = int(step["n"])
        if step.get("value") is not None:
            self._figures(p, step, f)
        elif step.get("label"):
            self.make_label(p, step["label"], f)
        p.box = self.boxes()[self.pics.index(p)][0]
        at = self.places(p)
        last = np.asarray(p.node["forms"][-1]["p"], float).reshape(-1, 4)[: p.shown]
        order = np.lexsort((last[:, 0].round(0), last[:, 1].round(0)))  # reading order, so that the part is one block
        put = np.empty_like(at)
        put[order] = at
        wait = np.zeros(len(at))
        wait[order] = np.linspace(0, self.fr(0.25), len(at))
        self.form(p, f, put, self.fr(0.45), "out", wait)
        self.settle(f, [p.id])
        self._uncover(p, step, f)

    def do_number(self, step: dict, f: float) -> None:
        p = self.pic(step["of"])
        self._figures(p, step, f)
        if p.kind == "map":
            self.room(p, f)
        self.settle(f)
        self._uncover(p, step, f)

    def _figures(self, p: Pic, step: dict, f: float) -> None:
        there = [w for line in p.label.lines for w in line] if p.label else None
        other = bool(step.get("label")) and there is not None and step["label"]["words"] != there
        other = other or bool(p.extra.get("again"))  # it would have to cross what is leaving the stage
        self.make_number(p, step["value"], step["format"], f, other)
        if step.get("label"):
            self.make_label(p, step["label"], f)

    def _uncover(self, p: Pic, step: dict, f: float) -> None:
        """Write the number and label just placed, and let the figures run."""
        until = float(self.say.off[step.get("until", step["word"])])
        n = next(n for n in self.nodes if n["id"] == p.number.id) if p.number else None
        if n is not None and step.get("value") is not None:
            if "cover" not in n:
                self.write(n, f, self.fr(WRITE_S), n["_wide"])
                n["value"] = [[f, 0.0, "lin"]]
            self.run(n, f, step["value"], until)
        if step.get("label"):
            self._write_label(p, step["label"], f)

    def _write_label(self, p: Pic, label: dict, f: float) -> None:
        # a label that replaces another, or that others move aside for, comes a moment after them
        late = 3.0 if p.extra.pop("again", False) or (len(self.pics) > 1 and self.pics[-1] is p) else 0.0
        late += 4.0 if any(q.extra.get("moved") == f for q in self.pics) else 0.0
        on = [max(f + late, float(self.say.on[k])) for k in label["on"]]
        for id_, line in zip(p.label.ids, p.label.lines):  # type: ignore[union-attr]
            self.spell(next(n for n in self.nodes if n["id"] == id_), on[: len(line)])
            on = on[len(line) :]

    def spell(self, n: dict, on: list[float]) -> None:
        """Uncover a line word by word, each from the frame it is said on."""
        ends = n["_ends"]
        edge: list[list] = [[on[0], -0.4, "lin"]]
        for k, f in enumerate(on):
            if f > edge[-1][0]:
                edge.append([f, edge[-1][1], "hold"])
            nxt = on[k + 1] if k + 1 < len(on) else math.inf
            quick = min(self.fr(WRITE_S / math.sqrt(len(on))), max(1.0, nxt - f))
            edge.append(
                [edge[-1][0] + quick, round(ends[k] + (0.4 if k + 1 == len(on) else 0.0), 3), "io" if len(on) == 1 else "lin"]
            )
        edge.append([edge[-1][0] + 1, OPEN, "hold"])
        n["cover"] = [[[0, -OPEN, "lin"]], edge, -1.3, 0.6]
        n["on"][0] = int(on[0])

    def do_label(self, step: dict, f: float) -> None:
        p = self.pic(step["of"])
        self.make_label(p, step["label"], f)
        self.settle(f)
        self._write_label(p, step["label"], f)

    def do_flow(self, step: dict, f: float) -> None:
        """A copy slides out of the last picture and turns into the next on the way."""
        a = self.pic(step["from"])
        src = self.there(a, f)[: a.shown]
        src = src[src[:, 3] < 0.5]  # out of one that counts, not one that stepped back
        icon = self.doc["objects"][step["of"]]["icon"]
        p = Pic(step["of"], "icon", icon)
        self.pics.insert(self.pics.index(a) + 1, p)
        if step.get("each") and a.count > 1:  # it is said of a single one: the crowd's number goes
            for id_ in [*(a.label.ids if a.label else []), *([a.number.id] if a.number else [])]:
                self.wipe(id_, f)
            a.count, a.part, a.number, a.label = 1, None, None, None
            a.shown = 1
            a.node.setdefault("_says", []).append([f, 1])
        if len(self.pics) > ROW:
            self.clear(self.pics[0], f, back=True)
        if step.get("label"):
            self.make_label(p, step["label"], f)
        p.box = self.boxes()[self.pics.index(p)][0]
        goal = self.grid(1, p.box, icon)[0]
        start = src[np.argmax(src[:, 0])]
        self.settle(f, [p.id])
        if step.get("label"):
            self._write_label(p, step["label"], f)
        d = self.fr(TURN_S)
        node = self._crowd(p.id, icon, goal[None], f)
        p.node = self.add(node.node, below=a.id)
        self.turn(p, a.icon, start, goal, f, d, below=p.id)
        # the way it came: a line from edge to edge, drawn behind it
        self.join(a, p, f, d)

    def between(self, a: Pic, b: Pic) -> list[float] | None:
        """The points of an arrow from the edge of ``a`` to the edge of ``b``, a slight arc; None without room for it."""
        one, two = (np.asarray(p.node["forms"][-1]["p"], float).reshape(-1, 4)[: p.shown] for p in (a, b))
        (aw, ah), (bw, bh) = S.extent(a.icon), S.extent(b.icon)
        u = np.linspace(0, 1, 24)
        if self.tall:
            y0, y1 = float((one[:, 1] + one[:, 2] * ah / 2).max()) + 24, float((two[:, 1] - two[:, 2] * bh / 2).min()) - 24
            x, room = float(two[:, 0].mean()), y1 - y0
            pts = np.stack([x + 0.10 * room * 4 * u * (1 - u), y0 + room * u], 1)
        else:
            x0, x1 = float((one[:, 0] + one[:, 2] * aw / 2).max()) + 28, float((two[:, 0] - two[:, 2] * bw / 2).min()) - 28
            y, room = (
                (float(np.ptp(one[:, 1])) / 2 + float(one[:, 1].min()) + float(np.ptp(two[:, 1])) / 2 + float(two[:, 1].min()))
                / 2,
                x1 - x0,
            )
            pts = np.stack([x0 + room * u, y - 0.12 * room * 4 * u * (1 - u)], 1)
        return pts.round(2).reshape(-1).tolist() if room >= 60 else None

    def join(self, a: Pic, p: Pic, f: float, d: float) -> None:
        """The way the new picture came: an arrow drawn behind it."""
        pts = self.between(a, p)
        if pts is None:
            return
        arrow = {
            "id": self.new("arrow"), "kind": "line", "points": pts, "width": self.style.line, "colour": "ink",
            "a": [[f, 0.0, "lin"]], "b": [[f + 0.35 * d, 0.0, "lin"], [f + 1.15 * d, 1.0, "out"]],
            "head": [[f + 0.75 * d, 0.0, "lin"], [f + 1.25 * d, 1.0, "out"]], "on": [int(f), self.frames], "_ends": [a.id, p.id],
        }  # fmt: skip
        self.nodes.insert(0, arrow)  # under the pictures, which are still on their way
        self.joins.append(arrow)

    def turn(self, p: Pic, old: str, start: np.ndarray, goal: np.ndarray, f: float, d: float, below: str) -> None:
        """The outline of ``old`` at ``start`` becomes ``p`` at ``goal``; then ``p``'s own drawing comes up inside it."""
        pairs = [[a, b] for a, b in S.pairs(S.outline(old), S.outline(p.icon))]
        w0, w1 = S.line_width(old), S.line_width(p.icon)
        tracks = {
            k: [[f, round(float(start[i]), 2), "lin"], [f + d, round(float(goal[i]), 2), "out"]] for i, k in enumerate("xys")
        }
        blend = self.fr(0.2)
        body = {
            "id": self.new("turn"),
            "kind": "turn",
            "pairs": pairs,
            "u": [[f, 0.0, "lin"], [f + d, 1.0, "io"]],
            "width": (w0 + w1) / 2,
        }
        moving = self.add(body | tracks | {"fill": "accent", "line": "ink", "on": [int(f), int(f + d)]}, below=below)
        p.node["on"][0] = int(f + d)
        p.node["mix"] = [["accent", [[f + d, 1.0, "lin"], [f + d + blend, 0.0, "io"]]]]
        ring = {
            "id": self.new("ring"),
            "kind": "turn",
            "pairs": pairs,
            "u": [[0, 1.0, "lin"]],
            "width": w1,
            "fill": "",
            "line": "ink",
        }
        p.extra["birth"] = (f, [p.node, moving, self.add(ring | tracks | {"on": [int(f + d), int(f + d + blend)]})])

    def do_become(self, step: dict, f: float) -> None:
        """The last picture turns into the next; a crowd streams into its outline."""
        a = self.pic(step["from"])
        icon = self.doc["objects"][step["of"]]["icon"]
        p = Pic(step["of"], "icon", icon)
        at = self.pics.index(a)
        self.pics[at] = p
        if a.number and step.get("keep"):
            p.number = a.number
        elif a.number:
            self.wipe(a.number.id, f)
        if a.label:
            for id_ in a.label.ids:
                self.wipe(id_, f)
        if step.get("value") is not None:
            self._figures(p, step, f)
        elif step.get("label"):
            self.make_label(p, step["label"], f)
        p.box = self.boxes()[at][0]
        goal = self.grid(1, p.box, icon)[0]
        node = self._crowd(p.id, icon, goal[None], f)
        p.node = self.add(node.node)
        a.node["on"][1] = self.frames
        for j in self.joins:
            j["_ends"] = [p.id if q == a.id else q for q in j["_ends"]]
        if a.shown <= 8:
            all_ = np.asarray(a.node["forms"][-1]["p"], float).reshape(-1, 4)
            start = all_[0]
            if a.shown > 1:  # the others go into the first, which turns
                rest = all_.copy()
                rest[:, :2], rest[:, 2] = goal[:2], 0
                others = Pic(a.id, "icon", a.icon)
                others.node = {
                    **a.node,
                    "id": self.new("rest"),
                    "forms": [{"at": f, "dur": 1, "ease": "lin", "p": []}],
                    "on": [int(f), int(f + self.fr(0.3))],
                }
                others.node["forms"][0]["p"] = np.vstack([all_[:1] * (1, 1, 0, 1), all_[1:]]).reshape(-1).tolist()
                self.form(others, f, rest, self.fr(0.3), "io")
                self.add(others.node)
                a.node["on"][1] = int(f)
                a.node = self.add(
                    {
                        **a.node,
                        "id": self.new("first"),
                        "forms": [{"at": f, "dur": 1, "ease": "lin", "p": all_[0].tolist()}],
                        "on": [int(f), self.frames],
                    }
                )
            blend = self.fr(0.1)
            a.node.setdefault("mix", []).append(["accent", [[f, 0.0, "lin"], [f + blend, 1.0, "io"]]])
            a.node["on"][1] = int(f + blend)
            ring = [[r, r] for r in (S.even(q, 180).round(4).reshape(-1).tolist() for q in S.outline(a.icon))]
            hold = {k: [[0, round(float(start[i]), 2), "lin"]] for i, k in enumerate("xys")}
            self.add(
                {
                    "id": self.new("ring"),
                    "kind": "turn",
                    "pairs": ring,
                    "u": [[0, 0.0, "lin"]],
                    "width": S.line_width(a.icon),
                    "fill": "",
                    "line": "ink",
                }
                | hold
                | {"on": [int(f), int(f + blend)]}
            )
            self.turn(p, a.icon, start, goal, f + blend, self.fr(TURN_S), below=p.id)
        else:
            self.pour(a, p, goal, f)
        self.settle(f, [p.id])
        if step.get("value") is not None or step.get("label"):
            if step.get("value") is not None:
                self._uncover(p, step, f)
            else:
                self._write_label(p, step["label"], f)

    def pour(self, a: Pic, p: Pic, goal: np.ndarray, f: float) -> None:
        """The copies of ``a`` stream into the outline of ``p``."""
        have = len(a.node["forms"][-1]["p"]) // 4
        spots = inside(S.outline(p.icon), have) * goal[2] + goal[:2]
        last = np.asarray(a.node["forms"][-1]["p"], float).reshape(-1, 4)
        lands = np.argsort(-spots[:, 1])
        at = np.zeros((have, 4))
        size = min(float(np.median(last[last[:, 2] > 0, 2])) * 0.7, 0.9 * goal[2] / math.sqrt(max(4, have)))
        near = np.argsort(np.hypot(*(last[:, :2] - goal[:2]).T))
        at[near, :2] = spots[lands]
        at[:, 2] = np.where(last[:, 2] > 0, size, 0)
        wait = np.empty(have)
        wait[near] = np.linspace(0, self.fr(DEAL_S), have)
        d = self.fr(TURN_S)
        self.form(a, f, at, d, "io", wait, swing=0.22)
        end = int(f + self.fr(DEAL_S) + d)
        a.node["on"][1] = end + int(self.fr(0.12))
        self.rise(p, goal, f + 0.4 * d, late=1.0)

    # ------------------------------------------------------------------------------------------------ the map
    def do_map(self, step: dict, f: float) -> None:
        """The land spreads out from the last picture (or from the first place), which stays as the traveller if it can
        go the whole way: a ship by sea, a train or a car over land. Otherwise only a line joins the places."""
        p = Pic(step["of"], "map")
        a = self.pics[-1] if self.pics else None
        places = [
            (float(s["place"]["lon"]), float(s["place"]["lat"]))
            for s in self.doc["steps"]
            if s["of"] == step["of"] and s.get("place")
        ]
        ways, goes = travel(a.icon if a else "", places)
        view, middle = self.view(places, [q for way in ways or () for q in way])
        cell = self.w / (46 if self.tall else 78)
        cols, rows = math.ceil(self.w / cell), math.ceil(self.h / cell)
        r, c = np.nonzero(S.land_mask(view, middle, cols, rows))
        at = np.stack(
            [(c + 0.5) * self.w / cols, (r + 0.5) * self.h / rows, np.full(len(r), 0.62 * cell), np.full(len(r), LAND)], 1
        )
        p.extra = {
            "view": view,
            "middle": middle,
            "land": (r, c),
            "grid": (cols, rows),
            "full": at,  # the land where nothing is written on it
            "veil": np.ones(len(at)),  # how much of each dot the names leave
            "k": -1,
        }
        self.shapes.setdefault("dot", [["accent", [disc(28)]]])
        self.shapes.setdefault("spot", [["ink", [disc(48)]], ["paper", [[v * 0.42 for v in disc(48)]]]])
        spots = [self.spot(p, q) for q in places]
        legs = []
        for k, (one, two) in enumerate(zip(spots, spots[1:])):
            if ways:
                q = np.array([self.spot(p, v) for v in ways[k]])
                legs.append(evenly(np.vstack([one, q, two]), 240))
            else:
                legs.append(evenly(self.arc(one, two), 60))
        p.extra |= {"all": spots, "legs": legs}
        p.extra["words"] = [s["label"]["words"] for s in self.doc["steps"] if s["of"] == step["of"] and s.get("place")]
        p.extra["ways"] = [tuple(q) for leg in legs for q in leg[2 : -2 : 1 + len(leg) // 200]]
        from_ = np.asarray(spots[0])
        if a is not None:
            from_ = np.asarray(a.node["forms"][-1]["p"], float).reshape(-1, 4)[0, :2]
        start = np.tile([from_[0], from_[1], 0.0, LAND], (len(at), 1))
        far = np.hypot(*(at[:, :2] - from_).T)
        p.node = {"id": p.id, "kind": "many", "shape": "dot", "on": [int(f), self.frames]}
        p.node["forms"] = [{"at": f, "dur": 1, "ease": "lin", "p": start.round(1).reshape(-1).tolist()}]
        self.nodes.insert(0, p.node)
        self.form(p, f, at, self.fr(0.7), "out", far / max(1.0, far.max()) * self.fr(0.45))
        for q in self.pics[:] if not goes else self.pics[:-1]:
            self.clear(q, f)
        self.pics = [p]
        p.box = self.area
        if a is not None and goes:
            for id_ in [*(a.label.ids if a.label else []), *([a.number.id] if a.number else [])]:
                self.wipe(id_, f)
            for j in self.joins:
                j["on"][1] = int(f)
            afloat = a.icon in sea.SHIPS
            size = (0.055 if self.tall else 0.03) * self.w if afloat else (0.12 if self.tall else 0.07) * self.w
            ew, eh = S.extent(a.icon)
            lift = 0.0 if afloat else 0.5 * eh * size + 34
            p.extra |= {"rider": a, "ride": size, "lift": lift}
            p.extra["rests"] = self.rests(p, ways if afloat else None, size)
            stop = p.extra["rests"][0]
            last = np.asarray(a.node["forms"][-1]["p"], float).reshape(-1, 4).copy()
            last[:, 0], last[:, 1], last[:, 2] = stop[2][0], stop[2][1], 0
            last[0, 2] = size
            self.form(a, f, last, self.fr(MOVE_S), "out")
            a.node["crisp"] = True
            if afloat:
                a.node["_afloat"] = int(f + self.fr(MOVE_S))
                self.map = {"view": list(view), "middle": middle, "ports": [list(q) for q in places]}
            self.nodes.remove(a.node)
            self.nodes.append(a.node)
        self.arrive(p, step, f)

    def rests(self, p: Pic, ways: Any, size: float) -> list[tuple[int, int, tuple[float, float]]]:
        """Where the traveller stands at each place: (leg, point of it, x and y). It hovers over the place; a ship lies
        off it, on its way, where there is most water round it."""
        legs, lift = p.extra["legs"], p.extra["lift"]
        out = []
        for k, spot in enumerate(p.extra["all"]):
            leg, end = (0, 0) if k == 0 else (k - 1, len(legs[k - 1]) - 1)
            if ways is None:
                out.append((leg, end, (float(spot[0]), float(spot[1]) - lift)))
                continue
            far = np.hypot(*(legs[leg] - spot).T)
            half = len(far) // 2  # the first one waits in the first half of its way, the others in the second
            part = range(1, half) if k == 0 else range(half, len(far) - 1)
            near = [i for i in part if 0.8 * size < far[i] < 3.0 * size] or [half - 1 if k == 0 else half]
            deep = {i: min(2.2, sea.room(*S.from_map(p.extra, self.w, self.h, *legs[leg][i]))) for i in near}
            i = max(near, key=lambda i, deep=deep, far=far: deep[i] - 0.9 * far[i] / size)
            out.append((leg, i, (float(legs[leg][i][0]), float(legs[leg][i][1]))))
        return out

    def view(self, places: list[tuple[float, float]], ways: Sequence[tuple[float, float]] = ()) -> tuple[Box, float]:
        """The part of the flat map that shows the places and the ways between them large, with room round them."""
        places = [*places, *ways]
        lons = np.array([q[0] for q in places])
        # the middle that needs the least width
        middle = min(
            range(-180, 180, 5),
            key=lambda m: (float(np.ptp((lons - m + 540) % 360)), abs(float(((lons - m + 540) % 360 - 180).mean()))),
        )
        xy = np.array([S.flat_map(lon, lat, middle) for lon, lat in places])
        (x0, y0), (x1, y1) = xy.min(0), xy.max(0)
        left, top, right, foot_ = self.area
        # a number that is still to come gets a column (upright: a strip) of its own
        free = any(s["do"] == "number" for s in self.doc["steps"])
        side, foot = (0.24 if free and not self.tall else 0.0), (0.24 if free and self.tall else 0.0)
        inner = ((right - left) * ((0.44 if self.tall else 0.78) - 1.1 * side) / self.w, (foot_ - top) * (0.62 - foot) / self.h)
        wide = max((x1 - x0) / inner[0], (y1 - y0) / inner[1] * self.w / self.h, 46.0)
        wide = min(wide, 360.0)
        tall = wide * self.h / self.w
        cx = (x0 + x1) / 2 - (side / 2 - (0.10 if side else 0.07 if self.tall else 0.0)) * wide
        cy = (y0 + y1) / 2 + (foot / 2 + (0.5 - (top + foot_) / 2 / self.h)) * tall  # in the middle of the free part
        return (cx - wide / 2, cy - tall / 2, cx + wide / 2, cy + tall / 2), float(middle)

    def spot(self, p: Pic, place: tuple[float, float]) -> tuple[float, float]:
        x0, y0, x1, y1 = p.extra["view"]
        x, y = S.flat_map(*place, p.extra["middle"])
        return (x - x0) / (x1 - x0) * self.w, (y - y0) / (y1 - y0) * self.h

    def do_place(self, step: dict, f: float) -> None:
        self.arrive(self.pic(step["of"]), step, f)

    def arrive(self, p: Pic, step: dict, f: float) -> None:
        """A place is named: the line runs there, the traveller with it, a country lights up, its name is written."""
        place, ex = step["place"], p.extra
        ex["k"] = k = ex["k"] + 1
        x, y = ex["all"][k]
        rider = ex.get("rider")
        if k:
            pts = ex["legs"][k - 1]
            nxt = min((v["f"] for v in self.plan if v["f"] > f), default=self.frames)
            d = min(self.fr(1.1 if len(pts) > 100 else 0.7), max(self.fr(0.4), nxt - f - 1))
            self.add(
                {
                    "id": self.new("route"), "kind": "line", "points": pts.round(2).reshape(-1).tolist(), "width": self.style.line, "colour": "ink",
                    "a": [[0, 0.0, "lin"]], "b": [[f, 0.0, "lin"], [f + d, 1.0, "io"]], "on": [int(f), self.frames],
                },
                below=ex["spots"][0],
            )  # fmt: skip
            if rider is not None:
                (leg0, i0, _), (leg1, i1, _) = ex["rests"][k - 1], ex["rests"][k]
                lift = np.array([0.0, ex["lift"]])
                run = ex["legs"][leg1][: i1 + 1] if leg0 != leg1 else ex["legs"][leg1][i0 : i1 + 1]
                if leg0 != leg1:
                    run = np.vstack([ex["legs"][leg0][i0:], run])
                run = evenly(run - lift, 500)
                last = np.asarray(rider.node["forms"][-1]["p"], float).reshape(-1, 4)
                n = max(4, int(d))  # a form for every frame: straight lines between them would cut the corners
                for i in range(1, n + 1):
                    at = last.copy()
                    at[:, :2] = run[round(float(play.ease("io", i / n)) * (len(run) - 1))]
                    self.form(rider, f + (i - 1) * d / n, at, d / n, "lin")
        spot = {
            "id": self.new("spot"),
            "kind": "shape",
            "shape": "spot",
            "x": [[0, round(x, 2), "lin"]],
            "y": [[0, round(y, 2), "lin"]],
        }
        spot["s"] = [[f, 0.0, "lin"], [f + self.fr(0.3), 40.0, "back"]]
        self.add(spot | {"on": [int(f), self.frames]}, below=rider.id if rider is not None else None)
        ex.setdefault("spots", []).append(spot["id"])
        self.name(p, step["label"], x, y, f)
        wait = None
        if place.get("land"):
            cols, rows = ex["grid"]
            mine = S.land_mask(ex["view"], ex["middle"], cols, rows, {place["land"]})[ex["land"]]
            ex["full"][mine, 3] = 0.0
            ex["full"][mine, 2] *= 1.18
            far = np.hypot(*(ex["full"][:, :2] - (x, y)).T)
            wait = np.zeros(len(far))
            if mine.any():
                wait[mine] = far[mine] / max(1.0, far[mine].max()) * self.fr(0.25)
        self.lay(p, f, wait)

    def lay(self, p: Pic, f: float, wait: np.ndarray | None = None) -> None:
        """The land as it is now: it fades away softly round what is written on it."""
        at = p.extra["full"].copy()
        at[:, 2] *= p.extra["veil"] * p.extra.get("cleared", 1.0)
        self.form(p, f, at, self.fr(0.35), "io", wait)

    @staticmethod
    def soft(p: Pic, box_: Box, wide: float) -> np.ndarray:
        """How much of each dot of the land is left beside a text: nothing at the letters, all of it ``wide`` away."""
        at = p.extra["full"]
        half = (box_[3] - box_[1]) / 2  # round ends: the distance to the line through the middle of the text
        mid = np.clip(at[:, 0], box_[0] + half, max(box_[0] + half, box_[2] - half))
        far = np.hypot(at[:, 0] - mid, at[:, 1] - (box_[1] + box_[3]) / 2) - 0.75 * half
        u = np.clip(far / wide, 0, 1)
        u = np.where(u < 0.2, 0, u)  # no crumbs
        return u

    def names(self, p: Pic, size: float) -> list[tuple[float, float, Box]]:
        """Where the names of a map stand, chosen together: left, baseline and box for each place in the order it is said.

        A name covers no route, no stop of the traveller and no other name, and is nearer to its own place than to any
        other (it would be read as that one's)."""
        ex = p.extra
        half, lift = 0.5 * ex.get("ride", 0.0), ex.get("lift", 0.0)
        edge = 0.06 * self.w
        rows: list[tuple[float, list[tuple[float, float, Box]]]] = [(0.0, [])]
        for k, ((x, y), words) in enumerate(zip(ex["all"], ex["words"])):
            w = S.text(self.style.small, " ".join(words))[1] * size
            sides = (x - w - 0.6 * size, x - 0.8 * w, x - w / 2, x - 0.2 * w, x + 0.6 * size)
            tries = [(x - w / 2, y + 1.65 * size), (x + 0.85 * size, y + 0.36 * size), (x - w - 0.85 * size, y + 0.36 * size)]
            tries += [
                (x + 0.6 * size, y + 1.35 * size),
                (x - w - 0.6 * size, y + 1.35 * size),
                (x + 0.75 * size, y - 0.35 * size),
            ]
            tries += [(q, y + v * size) for v in (1.65, 0.36, 2.4, -0.7, -1.0, 3.2, -1.6, -2.6, -3.4) for q in sides]
            spots = []
            for n, (left, base) in enumerate(tries):
                left = min(max(left, edge), self.w - edge - w)
                box_ = (left - 0.3 * size, base - 0.95 * size, left + w + 0.3 * size, base + 0.35 * size)
                out = max(0.0, box_[3] - self.area[3]) + max(0.0, self.area[1] - box_[1])
                hits = 1.0 * sum(1 for q in ex["ways"] if box_[0] < q[0] < box_[2] and box_[1] < q[1] < box_[3])
                for a, b in ex["ways"] if half else []:  # where the traveller passes, or stops
                    if box_[0] < a + half and a - half < box_[2] and box_[1] < b - lift + half and b - lift - half < box_[3]:
                        hits += 0.04
                for _, _, (a, b) in ex["rests"][k:] if half else []:
                    if box_[0] < a + half and a - half < box_[2] and box_[1] < b + half and b - half < box_[3]:
                        hits += 8.0
                hits += 3.0 * sum(1 for q in ex["all"] if box_[0] < q[0] < box_[2] and box_[1] < q[1] < box_[3])
                own = S.gap(box_, (x, y))
                wrong = sum(1 for q in ex["all"] if math.dist(q, (x, y)) > 1 and S.gap(box_, q) < 1.25 * own)
                cost = 6.0 * out + 30 * hits + 700 * wrong + 120 * own / size + 4 * min(n, 6)
                spots.append((cost, (left, base, box_)))
            more = [
                (cost + c + 900 * sum(1 for _, _, q in row if S.meet(q, new[2])), [*row, new])
                for cost, row in rows
                for c, new in spots
            ]
            rows = sorted(more, key=lambda r: r[0])[:80]
        return rows[0][1]

    def name(self, p: Pic, label: dict, x: float, y: float, f: float) -> None:
        """Write a place's name beside its spot."""
        size = 0.052 * self.w if self.tall else 0.036 * self.w
        if "stand" not in p.extra:
            p.extra["stand"] = self.names(p, size)
        id_, _ = self.line(label["words"], f)
        n = next(n for n in self.nodes if n["id"] == id_)
        left, base, spot = p.extra["stand"][len(p.extra.setdefault("names", []))]
        p.extra["names"].append(spot)
        n["_place"] = [round(x, 2), round(y, 2)]
        self.go(n, f, 0, left, base, size)
        self.spell(n, [max(f, float(self.say.on[k])) for k in label["on"]])
        p.extra["veil"] = p.extra["veil"] * self.soft(p, spot, 1.7 * size)

    def arc(self, a: tuple[float, float], b: tuple[float, float]) -> np.ndarray:
        """The way from one place to the next."""
        far = math.hypot(b[0] - a[0], b[1] - a[1])
        u = np.linspace(0, 1, 40)
        up = min(0.24 * far, 0.8 * max(0.0, min(a[1], b[1]) - self.area[1]) + 30)
        side = 0.16 * far * (1 - abs(b[0] - a[0]) / max(1.0, far)) * (1 if b[1] < a[1] else -1)  # a steep way bows to a side
        return np.stack(
            [a[0] + (b[0] - a[0]) * u - side * 4 * u * (1 - u), a[1] + (b[1] - a[1]) * u - up * 4 * u * (1 - u)], 1
        ).round(2)

    # ------------------------------------------------------------------------------------------------ the chart
    def head(self) -> None:
        """What the values of the chart are of, over it from the first, and the line its bars will stand on."""
        about = next(o for o in self.doc["objects"].values() if "subject" in o)
        x0, y0, x1, y1 = self.area
        subject = about["subject"]["words"]
        lines = [
            (
                [subject[0][:1].upper() + subject[0][1:], *subject[1:]],
                about["subject"]["word"],
                (1.8 if self.tall else 1.3) * self.style.label,
            )
        ]
        if "of" in about:
            lines.append((["%", *about["of"]["words"]], about["of"]["word"], 0.8 * self.style.label))
        f0, y, right = float(self.say.on[lines[0][1]]), y0, x1 if self.tall else x0
        for words, word, size in lines:
            f = float(self.say.on[word])
            id_, wide = self.line(words, f)
            n = next(n for n in self.nodes if n["id"] == id_)
            size = min(size, (x1 - x0) / wide)
            y += size
            self.go(n, f, 0, (x0 + x1 - wide * size) / 2 if self.tall else x0, y, size)
            self.write(n, f, self.fr(WRITE_S), wide)
            right = max(right, x0 + wide * size + 40)
            y += 0.45 * size
        self.area, self.beside_head = (x0, y, x1, y1), (y0, right)
        low = y1 - 1.7 * 0.86 * self.style.label
        if self.doc["steps"][0]["do"] == "bar":
            self.add(
                {
                    "id": self.new("base"), "kind": "line", "points": [x0, low, x1, low], "width": self.style.line * 1.2, "colour": "ink",
                    "a": [[0, 0.0, "lin"]], "b": [[f0, 0.0, "lin"], [f0 + self.fr(0.5), 1.0, "out"]], "on": [int(f0), self.frames],
                }
            )  # fmt: skip

    def do_bar(self, step: dict, f: float) -> None:
        """One more value: its bar rises, the last picture on top of the newest one. The bar has the shape and the colour it has
        in a picture of numbers."""
        from .numbers.base import colours, column_shape  # noqa: PLC0415 - that module draws with this one

        self.palette["mark"] = colours(replace(self.style, made=""))["mark"]
        found = [q for q in self.pics if q.id == step["of"]]
        rows = [s for s in self.doc["steps"] if s["of"] == step["of"] and s["do"] == "bar"]
        if not found:
            a = self.pics[-1] if self.pics else None
            p = Pic(step["of"], "chart")
            p.extra = {"n": 0, "rider": a}
            self.pics = [p]
            p.box = self.area
            if a is not None:
                for id_ in [*(a.label.ids if a.label else []), *([a.number.id] if a.number else [])]:
                    self.wipe(id_, f)
        else:
            p = found[0]
        ex, k = p.extra, p.extra["n"]
        ex["n"] += 1
        x0, y0, x1, y1 = self.area
        each = (x1 - x0) / len(rows)
        wide = min(0.62 * each, 0.20 * self.w if not self.tall else 0.24 * self.w)
        x = x0 + (k + 0.5) * each
        small = self.style.label * 0.86
        figures = min(self.style.number * 0.46, 0.9 * each / max(self._wide(s) for s in rows))
        low, rider = y1 - 1.7 * small, ex["rider"]
        ride = 0.17 * self.h if rider is not None else 0.0
        free, until = self.beside_head  # beside the words over the chart there is room up to here
        tops = [free if x0 + q * each > until else y0 for q in range(len(rows))]
        scale = min((low - t - 1.15 * figures - ride - 24) / max(s["size"], 1e-9) for t, s in zip(tops, rows))
        top = low - max(10.0, scale * step["size"])
        d = self.fr(0.6)
        flat, full = column_shape(x, wide, low, top)  # the bar of a picture of numbers, in its colour
        self.add(
            {
                "id": self.new("bar"), "kind": "turn", "pairs": [[flat, full]], "u": [[f, 0.0, "lin"], [f + d, 1.0, "out"]], "width": 0,
                "x": [[0, 0.0, "lin"]], "y": [[0, 0.0, "lin"]], "s": [[0, 1.0, "lin"]], "fill": "mark", "line": "ink", "on": [int(f), self.frames],
            }
        )  # fmt: skip
        holder = Pic(p.id + str(k), "chart")
        n = self.make_number(holder, step["value"], step["format"], f)
        n |= {"s": [[f, figures, "lin"]], "x": [[f, round(x - n["_wide"] * figures / 2, 2), "lin"]]}
        n["y"] = [[f, low - 0.24 * figures, "lin"], [f + d, round(top - 0.24 * figures, 2), "out"]]
        n.pop("_new", None)
        self.write(n, f, self.fr(WRITE_S), n["_wide"])
        self.run(n, f, step["value"], float(self.say.off[step.get("until", step["word"])]))
        if step.get("label"):
            id_, w = self.line(step["label"]["words"], f)
            t = next(n for n in self.nodes if n["id"] == id_)
            size = min(small, 0.92 * each / w)
            self.go(t, f, 0, x - w * size / 2, low + 1.32 * small, size)
            self.spell(t, [max(f, float(self.say.on[k])) for k in step["label"]["on"]])
        if rider is not None:
            last = np.asarray(rider.node["forms"][-1]["p"], float).reshape(-1, 4).copy()
            size = 0.8 * ride / max(S.extent(rider.icon)[1], 0.4)
            last[:, 0], last[:, 1], last[:, 2] = x, top - 1.05 * figures - 0.5 * ride, 0
            last[0, 2] = min(size, 0.9 * each)
            self.form(rider, f, last, d, "out", swing=0.0 if k == 0 else -0.18)

    def _wide(self, step: dict) -> float:
        return S.text(self.style.big, self.reading(step["value"], step["format"]), self.style.tracking)[1]


def disc(n: int) -> list[float]:
    a = np.arange(n) * 2 * np.pi / n
    return np.stack([np.cos(a) / 2, np.sin(a) / 2], 1).round(4).reshape(-1).tolist()


def box(x0: float, y0: float, x1: float, y1: float, r: float) -> list[float]:
    """A rectangle with round corners."""
    out = []
    for cx, cy, turn in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
        for a in np.radians(turn + np.linspace(0, 90, 8)):
            out += [round(float(cx + r * np.cos(a)), 4), round(float(cy + r * np.sin(a)), 4)]
    return out


def travel(icon: str, places: list[tuple[float, float]]) -> tuple[list[Any] | None, bool]:
    """The ways between the places when they are known (by sea), and whether ``icon`` can go them at all."""
    legs = list(zip(places, places[1:]))
    if icon in sea.SHIPS:
        ways = [sea.way(a, b) for a, b in legs]
        return (ways, True) if all(ways) else (None, False)
    if icon in sea.ROAD:
        return None, all(sea.dry(a, b) for a, b in legs)
    return None, bool(icon)


def evenly(p: np.ndarray, n: int) -> np.ndarray:
    """``n`` points at even steps along a line."""
    p = np.asarray(p, float)
    d = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
    at = np.linspace(0, d[-1], n)
    return np.stack([np.interp(at, d, p[:, 0]), np.interp(at, d, p[:, 1])], 1)


def wrap(ws: list[str], style: Style) -> list[list[str]]:
    """One line, or two of about the same length when it is long."""
    if len(" ".join(ws)) <= style.wrap or len(ws) < 2:
        return [ws]
    k = min(range(1, len(ws)), key=lambda k: abs(len(" ".join(ws[:k])) - len(" ".join(ws[k:]))))
    return [ws[:k], ws[k:]]


def share_of(at: np.ndarray, within: np.ndarray) -> np.ndarray:
    """Places as shares of the width and height of all of ``within``."""
    lo = within[:, :2].min(0)
    return (at[:, :2] - lo) / np.maximum(np.ptp(within[:, :2], axis=0), 1e-6)


def nearest_first(at: np.ndarray, old: np.ndarray) -> np.ndarray:
    """The new places in an order where place ``k`` is close to old copy ``k`` for every old copy that stays."""
    if len(at) <= len(old):
        return at
    left = list(range(len(at)))
    first = []
    for q in old:
        d = ((at[left, :2] - q[:2]) ** 2).sum(1)
        first.append(left.pop(int(np.argmin(d))))
    return at[[*first, *left]]


def inside(outline: S.Polys, n: int) -> np.ndarray:
    """``n`` points spread evenly inside an outline (the sunflower's spiral, kept where it is inside)."""
    import cv2  # noqa: PLC0415

    m = np.zeros((600, 600), np.uint8)
    for p in outline:
        cv2.fillPoly(m, [np.round((np.asarray(p).reshape(-1, 2) + 0.5) * 599).astype(np.int32)], 255)
    share = max(0.05, float((m > 0).mean()))
    k = np.arange(int(n / share * 1.6) + 40)
    r = 0.72 * np.sqrt((k + 0.5) / len(k))
    a = k * 2.39996323
    p = np.stack([r * np.cos(a), r * np.sin(a)], 1)
    q = np.clip(np.round((p + 0.5) * 599), 0, 599).astype(int)
    ok = (np.abs(p) < 0.5).all(1) & (m[q[:, 1], q[:, 0]] > 0)
    p = p[ok]
    return p[np.linspace(0, len(p) - 1, n).round().astype(int)]


def build(doc: dict, say: Say, frames: int, fps: float, style: Style, size: tuple[int, int], area: Box | None = None) -> dict:
    return Stage(doc, say, frames, fps, style, size, area).score()
