"""A resolved scene document as a film set: things with a place on one long stage, and a camera that travels past them.

Lengths are those of a 1920 x 1080 picture, times are frames. Each new group of the document has its own place along the
stage; what comes out of something else travels there with the camera, so the pictures stay one world.

- A crowd of up to ``EACH`` is that many separate pictures. A larger one is a heap, and nothing says how many it shows.
- A number's words start ``UNIT`` frames after it, never later.
- What *holds* something breaks open and lets it out; what is *made* from many things takes every one of them in.
- Nothing flies past a word: each flight is chosen once the camera and the words are known (`Director.settle`).

Invariants:
- Words stay clear of everything on every frame. Test: tests/test_scenes_tableau.py::test_words_stay_clear_on_every_frame
- A crowd that is counted is there to the last one, and all of it goes into what it makes.
  Test: tests/test_scenes_tableau.py::test_the_whole_crowd_goes_in
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

HORIZON, FOOT = 594.0, 852.0
EACH = 100
HEAP = 230  # pictures in a heap
UNIT = 4
FAR = 0.35  # how much of the camera's way the horizon follows
SKY = 0.86  # and the words that hang before it
RIGHT = 850.0  # no word goes further from the middle
ROOM = 10.0  # between a word and anything that flies
GONE_S = 0.20  # words fade this long
TAIL_S = 1.9  # what a scene that ends on something made would like after its last change
HOLDS = frozenset("holds hold contains contain has have".split())
DOES = frozenset("show fresh become count flow number map place label".split())  # what this stage can play


@dataclass
class Pose:
    x: float
    y: float  # its foot
    h: float  # height as it is seen
    turn: float = 0.0  # degrees
    sx: float = 1.0
    sy: float = 1.0
    ground: float = FOOT  # where its shadow falls
    lift: float = 0.0  # how far over the ground
    under: float | None = None  # nothing of it is seen below this line
    dark: float = 1.0  # of its shadow


@dataclass
class Way:
    """One of a crowd on its way: thrown up to ``top``, down to its place."""

    f: float
    d: float
    a: tuple[float, float]
    b: tuple[float, float]
    top: float
    size: tuple[float, float]
    turn: float  # how it lies in the end
    spin: float  # how far it turns on the way
    ground: float
    grow: float = 2.2
    into: bool = False  # it is gone where it lands
    bounce: float = 0.0  # frames of the small hop after it
    glide: bool = False  # sideways with the camera
    side: float = 1.0  # below 1 it goes sideways first and rises later
    dark: float = 1.0  # of its shadow: many over one spot would add up to a black one

    def at(self, t: Any) -> tuple[Any, Any, Any]:
        """Middle line, foot and height at ``t`` (one frame or many)."""
        u = np.clip((np.asarray(t, float) - self.f) / self.d, 0.0, 1.0)
        up, down = math.sqrt(max(1.0, self.a[1] - self.top)), math.sqrt(max(1.0, self.b[1] - self.top))
        rise = up / (up + down)
        y = np.where(
            u > rise,
            self.top + (self.b[1] - self.top) * ((u - rise) / (1 - rise)) ** 2,
            self.top + (self.a[1] - self.top) * ((rise - u) / rise) ** 2,
        )
        side = u * u * u * (u * (6 * u - 15) + 10) if self.glide else u**self.side  # as the camera goes
        size = self.size[0] + (self.size[1] - self.size[0]) * (1 - (1 - np.clip(u * self.grow, 0, 1)) ** 3)
        return self.a[0] + (self.b[0] - self.a[0]) * side, y, size


class Item:
    """One of a crowd. ``ways``: where it goes, one after the other; each has other ways to fly that end the same."""

    def __init__(self) -> None:
        self.ways: list[Way] = []
        self.other: list[Callable[[int], Way] | None] = []

    def __call__(self, t: float) -> Pose | None:
        w = next((w for w in reversed(self.ways) if t >= w.f), None)
        if w is None:
            return None
        u = (t - w.f) / w.d
        if u >= 1:
            if w.into:
                return None
            v = (t - w.f - w.d) / w.bounce if w.bounce else 1.0
            hop = 60.0 * v * (1 - v) if v < 1 else 0.0
            return Pose(
                w.b[0],
                w.b[1] - hop,
                w.size[1],
                w.turn,
                ground=w.b[1] if hop == 0 else w.ground,
                lift=hop,
                dark=w.dark if hop else 1.0,
            )
        x, y, h = w.at(t)
        falls = w.into and y > w.top and u > 0.5
        lift = max(0.01, w.ground - float(y))
        return Pose(
            float(x), float(y), float(h), w.turn + w.spin * (1 - u), ground=w.ground, lift=lift, under=w.b[1] if falls else None,
            dark=w.dark,
        )  # fmt: skip


@dataclass
class Thing:
    art: str
    row: float  # the painter's order: further down the ground is nearer
    pose: Callable[[float], Pose | None]
    kind: str = "stand"  # stand | item
    sway: float = 0.0
    key: int = 0
    f: float = -1e9  # when it comes in


@dataclass
class Words:
    text: str
    size: float  # height of a capital
    x: float
    y: float  # baseline
    f: float
    role: str = "number"  # number | label
    until: float = 1e9
    box: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)  # round it, from where it starts


@dataclass
class Move:
    f0: float
    f1: float
    x: float
    zoom: float = 1.0


@dataclass
class Steam:
    x: float
    y: float
    f: float
    high: float


@dataclass
class Set:
    frames: int
    fps: float
    things: list[Thing] = field(default_factory=list)
    words: list[Words] = field(default_factory=list)
    moves: list[Move] = field(default_factory=list)
    steam: list[Steam] = field(default_factory=list)
    start: float = 0.0
    facts: list[dict] = field(default_factory=list)

    def camera(self, f: float) -> tuple[float, float]:
        """The middle it looks at and how close it is: the moves, and a slow way in that never stops."""
        x, z = self.start, 1.0
        for m in self.moves:
            u = glide((f - m.f0) / max(1.0, m.f1 - m.f0))
            x, z = x + (m.x - x) * u, z + (m.zoom - z) * u
        return x + 64.0 * f / self.frames, z * (1.0 + 0.045 * f / self.frames)


def seen(x: Any, y: Any, cx: Any, z: Any, par: float = 1.0) -> tuple[Any, Any, Any]:
    """Where something of the stage is in the picture, and how much larger."""
    zoom = 1 + (z - 1) * par
    return 960.0 + (x - cx * par) * zoom, HORIZON + (y - HORIZON) * zoom, zoom


def glide(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * u * (u * (6 * u - 15) + 10)


def out(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return 1 - (1 - u) ** 3


def settle(u: float, over: float = 1.6) -> float:
    """From 0 to 1 with a small overshoot."""
    u = min(1.0, max(0.0, u))
    return 1 + (over + 1) * (u - 1) ** 3 + over * (u - 1) ** 2


@dataclass
class Art:
    """What the director has to know of the pictures: width by height, how many versions, and where one is full."""

    aspect: dict[str, float]
    versions: dict[str, int]
    crown: dict[str, list[tuple[float, float]]]  # points inside the picture, 0 to 1 from its left foot upwards
    mouth: dict[str, tuple[float, float]]  # the opening of a vessel, 0 to 1
    reach: dict[str, float]  # from its middle to its furthest point, for a height of 1
    warm: frozenset[str] = frozenset()  # what steams


Measure = Callable[[str, float, str], tuple[float, float, float, float]]


class Director:
    def __init__(self, doc: dict, on: Sequence[int], texts: Sequence[str], frames: int, fps: float, art: Art, measure: Measure,
                 early: float = 0.0, apart: float = 0.0):  # fmt: skip
        self.doc, self.on, self.texts, self.fps, self.art, self.measure = doc, on, texts, fps, art, measure
        self.set = Set(frames, fps)
        self.early, self.apart = early, apart  # seconds the camera leaves sooner, and how much further it goes
        self.rng = np.random.default_rng(11)
        self.at = 0.0  # where the camera stands
        self.next = 0.0  # the first free place along the stage
        self.there: dict[str, dict] = {}
        self.k = 0

    def s(self, seconds: float) -> float:
        return seconds * self.fps

    def key(self) -> int:
        self.k += 1
        return self.k

    def go(self, f: float, x: float, lead: float = 0.45, takes: float = 0.95) -> float:
        """The camera to ``x``, ``lead`` seconds before ``f``; the frame it starts."""
        f0 = max([0.0, f - self.s(lead + self.early), *(m.f1 - self.s(0.25) for m in self.set.moves[-1:])])
        self.set.moves.append(Move(f0, f0 + self.s(takes), x))
        self.at = x
        self.wipe(f0 - self.s(GONE_S))  # the words of the place it leaves are gone before their picture passes them
        return f0

    def wipe(self, f: float) -> None:
        for w in self.set.words:
            w.until = min(w.until, max(f, w.f + self.s(0.5)))

    def run(self) -> Set:
        steps = self.doc["steps"]
        for k, step in enumerate(steps):
            f = float(self.on[step["word"]])
            self.later = steps[k + 1 :]
            getattr(self, "do_" + step["do"])(step, f)
            self.set.facts.append({"f": f, "word": step["word"], "do": step["do"], "of": step["of"]})
        self.settle()
        return self.set

    # ------------------------------------------------------------------------------------------- words
    def write(self, step: dict, f: float, x: float, y: float, size: float, wide: float = 1e9) -> list[Words]:
        """A number and its words under each other from ``x`` in the picture (0 is its middle) where the camera comes to
        rest; ``y`` is the number's baseline. Words that alone are wider than ``wide`` get lines of their own."""
        x += self.at * SKY
        text = number(step) if step.get("value") is not None else ""
        words = " ".join((step.get("label") or {}).get("words", []))
        new = []
        while text and x - self.at * SKY + self.measure(text, size, "number")[2] > RIGHT and size > 60:
            size *= 0.95
        if text:
            new.append(Words(text, size, x, y, f))
        if words:
            small = 66.0 if text else 88.0
            below = max(0.0, self.measure(text, size, "number")[3]) + 1.12 * small + 14.0 if text else 0.0
            line, high = y + below, small * 1.72
            for k, part in enumerate(self.lines(words, small, wide)):
                new.append(Words(part, small, x, line + k * high, f + (UNIT if text else 0) + 2 * k, "label"))
        for w in new:
            w.box = self.measure(w.text, w.size, w.role)
        self.set.words += new
        return new

    def lines(self, text: str, size: float, wide: float) -> list[str]:
        rows = [""]
        for w in text.split():
            more = f"{rows[-1]} {w}".strip()
            if rows[-1] and self.measure(more, size, "label")[2] > wide:
                rows.append(w)
            else:
                rows[-1] = more
        return rows

    # ------------------------------------------------------------------------------------------- pictures
    def height(self, id_: str, tall: float, wide: float) -> float:
        return min(tall, wide / self.art.aspect[id_])

    def stand(self, id_: str, x: float, h: float, f: float, sway: float = 0.0, row: float = FOOT) -> None:
        """A picture unfolds from the ground where it stands."""
        d = self.s(0.55)

        def pose(t: float) -> Pose | None:
            if t < f:
                return None
            u = (t - f) / d
            up = settle(u, 1.3)
            return Pose(x, row, h, sx=0.82 + 0.18 * out(u * 1.4) if sway else 0.35 + 0.65 * up, sy=max(0.02, up), ground=row)

        self.set.things.append(Thing(id_, row, pose, sway=sway, key=self.key(), f=f))
        self.there[id_] = {"x": x, "h": h, "row": row, "n": 1, "top": row - h}

    def do_show(self, step: dict, f: float) -> None:
        id_, h = step["of"], self.height(step["of"], 790.0, 980.0)
        nxt = self.later[0] if self.later else {}
        if nxt.get("do") == "count" and nxt["of"] == id_ and nxt["n"] > 1:
            return self.first_of_many(step, f)
        travels = not self.later and self.doc.get("then") == "map" and not (step.get("label") or step.get("value") is not None)
        self.stand(id_, 0.0, 0.84 * h if travels else h, f - 3, sway=0.0 if travels else 1.0)
        self.set.start = self.at = 0.0 if travels else 330.0  # in the middle, when it goes off from here
        self.write(step, f, 0.5 * h * self.art.aspect[id_] - 250.0, 400.0, 200.0)
        self.next = 1430.0
        return None

    def first_of_many(self, step: dict, f: float) -> None:
        """One, large, in the middle: the others come to it, and it becomes one of them."""
        id_, h = step["of"], self.height(step["of"], 480.0, 760.0)
        spot = (0.0, FOOT - 0.1 * h, h)
        it, d = Item(), self.s(0.3)
        it.ways.append(Way(f - d, d, spot[:2], spot[:2], spot[1] - 2.0, (0.5 * h, h), 0.0, 0.0, FOOT))
        it.other.append(None)
        self.set.things.append(Thing(f"{id_}#0", FOOT, it, "item", key=self.key(), f=f))
        self.there[id_] = {"x": 0.0, "h": 0.0, "row": FOOT, "n": 1, "top": FOOT - h, "items": [it], "spots": [spot], "stay": True}
        self.write(step, f, 0.5 * h * self.art.aspect[id_] + 60.0, 400.0, 200.0)
        self.next = 700.0

    def do_fresh(self, step: dict, f: float) -> None:
        id_, h = step["of"], self.height(step["of"], 700.0, 900.0)
        x = self.next + self.apart + 1100.0
        self.go(f, x + 330.0)
        self.stand(id_, x, h, f - 3, sway=1.0)
        self.write(step, f, 0.5 * h * self.art.aspect[id_] - 250.0, 400.0, 200.0)
        self.next = x + 1430.0

    def crowd(
        self, id_: str, n: int, x: float, f: float, source: dict | None, keep: tuple[float, float] | None = None,
        old: Sequence[tuple[Item, tuple[float, float, float]]] = (), go: tuple[float, float] | None = None,
    ) -> None:  # fmt: skip
        """``n`` of them come down: a heap, or each one with its own place on the ground. ``old``: some are there already
        and go along with the camera, or in the time ``go``."""
        rng, heap = self.rng, n > EACH
        spots: list[tuple[float, float, float]] = []  # x, foot, size
        if heap:
            size = 104.0
            for i in range(HEAP):
                level = 1 - (1 - i / HEAP) ** 0.62  # it grows upwards
                half = 500.0 * (1 - level) ** 1.12 + 14.0
                foot = FOOT + 26 - 372.0 * level + float(rng.uniform(-34, 30)) * (1 - 0.6 * level)
                spots.append((x + half * (2 * ((i * 0.618034) % 1) - 1) + float(rng.uniform(-24, 24)), foot, size))
        else:
            size = min(230.0, 850.0 / math.sqrt(max(4, n)))
            spots = spread(
                n, (x - 780.0, x + 830.0), (max(646.0, 500.0 + 0.95 * size), 900.0), size, rng, keep
            )  # under the words
            if old:  # the ones that are there take the nearest places at the front
                spots.sort(key=lambda s: abs(s[0] - x) - 0.6 * s[1])
                spots[len(old) :] = [spots[len(old) + int(i)] for i in rng.permutation(n - len(old))]
        items: list[Item] = [it for it, _ in old]
        for i, (sx, sy, sz) in enumerate(spots):
            u = i / max(1, len(spots) - 1)
            f1 = f + self.s((u * 1.25 if u < 0.72 else 0.9 + (u - 0.72) / 0.28 * 1.7) if heap else u * 0.6)
            fall = self.s(float(rng.uniform(0.50, 0.66)))
            turn, spin = float(rng.uniform(-180, 180)), float(rng.uniform(-240, 240))
            sz *= float(rng.uniform(0.90, 1.10))
            spots[i] = (sx, sy, sz)
            floor = FOOT + float(rng.uniform(-90, 34)) if heap else sy
            if i < len(old):  # it goes along with the camera, and is as small as the others when it lands
                a = old[i][1]
                g0, g1 = go or (self.set.moves[-1].f0, self.set.moves[-1].f1)
                way = Way(g0 + 2 * i, g1 - g0 - 2 * i, a[:2], (sx, sy), min(a[1], sy) - 240.0 - 70 * i, (a[2], sz),
                          turn, spin, sy, 1.0, bounce=self.s(0.2), glide=True)  # fmt: skip
                items[i].ways.append(way)
                items[i].other.append(self.lower(way))
                continue
            start = (sx + float(rng.uniform(-160, 160)), -260.0)
            if source is not None:
                px, py = source["crown"][int(rng.integers(len(source["crown"])))]
                start = (source["x"] + px, source["row"] - py)
            way = Way(f1, fall, start, (sx, sy), min(start[1], sy) - (float(rng.uniform(90, 230)) if source else 0.0), (0.35 * sz, sz),
                      turn, spin, floor, bounce=self.s(0.22), dark=0.30 if heap else 1.0)  # fmt: skip
            it = Item()
            it.ways.append(way)
            it.other.append(self.falls(way, source))
            items.append(it)
            row = sy + (i * 0.02 if heap else 0.0)
            self.set.things.append(Thing(f"{id_}#{i % self.art.versions[id_]}", row, it, "item", key=self.key()))
        self.there[id_] = {
            "x": x, "h": 0.0, "row": FOOT, "n": n, "spots": spots, "top": min(s[1] for s in spots) - size, "items": items,
        }  # fmt: skip

    def lower(self, way: Way) -> Callable[[int], Way]:
        """The same way in a flatter arc, step by step."""
        flat = min(way.a[1], way.b[1])
        return lambda k: changed(way, top=flat - (flat - way.top) * max(0.02, 1 - k / 40))

    def falls(self, way: Way, source: dict | None) -> Callable[[int], Way]:
        """Other ways to the same place: from elsewhere in the picture it falls out of, else from further aside, and in the
        end low from beside the frame."""
        rng, (bx, by), x = np.random.default_rng(self.k), way.b, self.at

        def other(k: int) -> Way:
            if source is not None:
                px, py = source["crown"][int(rng.integers(len(source["crown"])))]
                a = (source["x"] + px, source["row"] - py)
                return changed(way, a=a, top=min(a[1], by) - float(rng.uniform(4, max(20.0, 200.0 - 3 * k))))
            if k < 40:
                a = (bx + float(rng.uniform(-1, 1)) * (200 + 30 * k), -260.0)
                return changed(way, a=a, top=-260.0)
            side = -1 if (bx < x) == (k % 4 > 0) else 1
            a = (x + side * 1130.0, float(rng.uniform(600, 780)))
            return changed(way, a=a, top=min(a[1], by) - float(rng.uniform(4, 130)))

        return other

    def do_become(self, step: dict, f: float) -> None:
        """Out of ``from``, which stays behind at the side: many fall out of it, one steps out of it."""
        id_, src = step["of"], self.there[step["from"]]
        count = next((s for s in self.later if s["do"] == "count" and s["of"] == id_), None)
        if count is None:
            return self.do_fresh(step, f)
        x = self.next
        self.go(f, x - 400.0, lead=0.10, takes=1.15)
        if src["h"]:
            crown = [
                ((px - 0.5) * src["h"] * self.art.aspect[step["from"]], py * src["h"]) for px, py in self.art.crown[step["from"]]
            ]
        else:
            crown = [(sx - src["x"], src["row"] - sy) for sx, sy, _ in src["spots"]]
        self.crowd(id_, int(count["n"]), x, f, {**src, "crown": crown})
        self.there[id_]["came"] = True
        self.next = x + 1550.0
        return None

    def do_count(self, step: dict, f: float) -> None:
        id_, got = step["of"], self.there[step["of"]]
        f = min(f, float(self.on[step.get("until", step["word"])]))  # with the number, not with the thing after it
        if got.pop("came", False):  # they are on their way already
            self.write(step, f, 235.0, 285.0, 185.0)
            return
        if got.get("out"):  # what came out of a thing that broke open
            self.write(step, got["f"], -800.0, 420.0, 300.0)
            got["out"] = False
            return
        n = int(step["n"])
        stay = got.get("stay", False)
        old = list(zip(got.get("items", []), got.get("spots", []))) if got.get("n", 0) < n and (stay or n <= EACH) else []
        into = next((s for s in self.later if s["do"] in ("flow", "become") and s.get("from") == id_), None)
        if stay:  # no way to go: they come to the one that is there
            x, go = self.at, (f - 3, f + self.s(0.55))
            self.wipe(f - self.s(GONE_S))
        else:
            x, go = self.next + self.apart + (500.0 if old else 700.0), None
            self.go(f, x)
        self.crowd(id_, n, x, f - self.s(0.12), None, keep=(x, 300.0) if into else None, old=old, go=go)
        self.write(step, f, -800.0, 330.0, 250.0)
        self.next = x + 900.0

    def do_flow(self, step: dict, f: float) -> None:
        src = self.there[step["from"]]
        said = {t.strip(".,;:!?").lower() for t in self.texts[max(0, step["word"] - 6) : step["word"]]}
        if said & HOLDS:
            self.open(step, f, src)
        elif src["n"] > 1:
            self.gather(step, f, src)
        else:
            self.do_fresh(step, f)

    def open(self, step: dict, f: float, src: dict) -> None:
        """One of ``from`` comes to the front, breaks open on the word, and what it holds comes out."""
        a, id_ = step["from"], step["of"]
        count = next((s for s in self.later if s["do"] == "count" and s["of"] == id_), None)
        n = min(6, int(count["n"])) if count else 1
        x = self.next + 420.0
        f0, d = self.go(f - self.s(0.35), x - 200.0, lead=0.85, takes=1.05) + self.s(0.05), self.s(0.95)
        words = " ".join((count or {}).get("label", {}).get("words", []))
        beside = max(self.measure(number(count), 300.0, "number")[2], self.measure(words, 66.0, "label")[2]) if count else 0.0
        most = 1.05 * self.art.aspect[a] + 0.24  # both parts lie apart and lean: so much of its height to either side
        h = min(self.height(a, 620.0, 700.0), (930.0 - beside) / most, 680.0 / most)
        wide = h * self.art.aspect[a]
        x0, y0 = src["x"], src["top"] + 40.0
        apart, tip = 0.55 * wide, 13.0

        def shell(sign: int) -> Callable[[float], Pose | None]:
            def pose(t: float) -> Pose | None:
                if t < f0 or (t < f) != (sign == 0):  # whole before the word, two parts from it on
                    return None
                u = (t - f0) / d
                if u < 1:
                    v = glide(u)
                    y = y0 + (FOOT - y0) * v - 520.0 * u * (1 - u)
                    size = 100.0 + (h - 100.0) * v
                    return Pose(x0 + (x - x0) * v, y, size, -200.0 * (1 - v), ground=FOOT, lift=max(0.0, FOOT - y))
                w = settle((t - f) / self.s(0.42), 1.1) if t > f else 0.0
                tense = 1.0 - 0.035 * glide((t - f + self.s(0.25)) / self.s(0.25)) * (1 - min(1.0, max(0.0, w)))
                return Pose(x + sign * apart * w, FOOT, h, sign * tip * w, sx=2 - tense, sy=tense)

            return pose

        for sign, part in ((0, ""), (-1, ":left"), (1, ":right")):
            self.set.things.append(Thing(f"{a}{part}", FOOT - 6, shell(sign), key=self.key()))
        size = min(0.62 * h, 640.0 / n, 640.0 / n / self.art.aspect[id_])
        spots, items = [], []
        for i in range(n):
            b = (x + (i - (n - 1) / 2) * size * 0.98, FOOT + 14 + 6 * i)
            it, turn = Item(), 12.0 * (1 if i % 2 else -1)
            it.ways.append(
                Way(f + i * 2, self.s(0.5), (x, FOOT - 0.42 * h), b, FOOT - 0.42 * h - 60.0, (0.3 * size, size), turn, 150.0, b[1], 1.6,
                    bounce=self.s(0.25))
            )  # fmt: skip
            it.other.append(None)
            self.set.things.append(Thing(f"{id_}#{i % self.art.versions[id_]}", b[1], it, "item", key=self.key()))
            spots.append((*b, size))
            items.append(it)
        self.there[id_] = {
            "x": x, "h": 0.0, "row": FOOT, "n": n, "out": True, "f": f, "top": FOOT - size, "spots": spots, "items": items,
        }  # fmt: skip
        self.next = x + 1150.0

    def gather(self, step: dict, f: float, src: dict) -> None:
        """The new picture stands up among the many of ``from``, and every one of them goes into it."""
        id_ = step["of"]
        x, row = src["x"], 838.0
        left = [w.x - self.at * SKY + w.box[2] for w in self.set.words if w.until > f]  # the words that stand beside it
        h = self.height(id_, 520.0, min(800.0, 1.86 * -(max(left, default=-460.0) + 30.0)))
        self.stand(id_, x, h, f - 3, row=row)
        wide = h * self.art.aspect[id_]
        mx, my = self.art.mouth[id_]
        tx, ty = x + (mx - 0.5) * wide, row - my * h
        spots, items = src["spots"], src["items"]
        order = sorted(range(len(items)), key=lambda i: abs(spots[i][0] - tx) + float(self.rng.uniform(0, 260)))
        d = self.s(0.46)
        last = min(f + self.s(0.95), max(f + self.s(0.6), self.set.frames - self.s(0.5)))  # the last one is in
        for k, i in enumerate(order):
            it, (bx, by, size) = items[i], spots[i]
            go = f - self.s(0.12) + (last - d - f + self.s(0.12)) * k / max(1, len(order) - 1)
            go = max(go, it.ways[-1].f + it.ways[-1].d)
            b = (tx + float(self.rng.uniform(-0.2, 0.2)) * wide * 0.6, ty)
            spin = float(self.rng.uniform(-260, 260))
            way = Way(go, d, (bx, by), b, ty - float(self.rng.uniform(50, 165)), (size, 0.62 * size), it.ways[-1].turn + spin, -spin, by, 1.0,
                      into=True)  # fmt: skip
            it.ways.append(way)
            it.other.append(self.arcs(way, 0.24 * wide))
        self.wipe(last)
        self.write(step, f, 0.5 * wide + 30.0, 210.0, 200.0, wide=900.0 - 0.5 * wide)
        self.set.moves.append(Move(last - self.s(0.1), last + self.s(1.6), self.at, 1.07))
        if id_ in self.art.warm:
            self.set.steam.append(Steam(tx, ty - 10.0, last - self.s(0.3), 330.0))
        src["n"] = 0

    def arcs(self, way: Way, half: float) -> Callable[[int], Way]:
        rng = np.random.default_rng(self.k + int(way.a[0]))

        def other(k: int) -> Way:
            b = (way.b[0] + float(rng.uniform(-0.3, 0.3)) * half, way.b[1])
            side = float(rng.uniform(max(0.42, 1 - 0.02 * k), 1))
            return changed(way, b=b, side=side, top=way.b[1] - float(rng.uniform(30, max(50.0, 170.0 - 2 * k))))

        return other

    def do_number(self, step: dict, f: float) -> None:
        self.write(step, f, -800.0, 330.0, 250.0)

    # ------------------------------------------------------------------------------------------- flights
    def settle(self) -> None:
        """Every flight takes the first of its ways that no word is in."""
        t = np.arange(0, 2 * self.set.frames + 1) / 2
        cam = np.array([self.set.camera(f) for f in t]).T
        walls = [(w, *box_of(w, cam)) for w in self.set.words]
        gone = self.s(GONE_S)
        for th in self.set.things:
            if not isinstance(it := th.pose, Item):
                continue
            wide = self.art.reach[th.art]
            for n, (way, other) in enumerate(list(zip(it.ways, it.other))):
                if other is None:
                    continue
                a, b = (int(2 * max(0, way.f)), int(2 * min(self.set.frames, way.f + way.d + way.bounce)) + 2)
                near = [
                    (l[a:b], u[a:b], r[a:b], d[a:b], (t[a:b] >= w.f - 1) & (t[a:b] <= w.until + gone)) for w, l, u, r, d in walls
                ]
                near = [q for q in near if q[4].any()]
                if not near:
                    continue
                for k in range(160):
                    if clear(way, t[a:b], cam[:, a:b], near, wide):
                        break
                    way = other(k)
                else:
                    if n == 0 and way.ground != way.b[1]:  # a heap does without it: it says no number
                        it.ways.clear()
                        break
                it.ways[n] = way


def box_of(w: Words, cam: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Left, top, right and bottom of the words in the picture at each moment of ``cam``."""
    l, u, _ = seen(w.x + w.box[0], w.y + w.box[1], cam[0], cam[1], SKY)
    r, d, _ = seen(w.x + w.box[2], w.y + w.box[3], cam[0], cam[1], SKY)
    return l, u, r, d


def clear(way: Way, t: np.ndarray, cam: np.ndarray, walls: list, wide: float) -> bool:
    x, y, h = way.at(t)
    y = np.where(t > way.f + way.d, y - 16.0, y)  # the small hop
    x, y, z = seen(x, y - 0.40 * h, cam[0], cam[1])
    r = h * z * wide + ROOM
    for l, u, rt, d, there in walls:
        if (there & (np.hypot(x - np.clip(x, l, rt), y - np.clip(y, u, d)) < r)).any():
            return False
    return True


def changed(way: Way, **new: Any) -> Way:
    return Way(**{**way.__dict__, **new})


def spread(
    n: int,
    xs: tuple[float, float],
    ys: tuple[float, float],
    size: float,
    rng: np.random.Generator,
    keep: tuple[float, float] | None,
) -> list[tuple[float, float, float]]:
    """``n`` places as far from each other as they get; none within ``keep`` (x, half width)."""
    cand = np.stack([rng.uniform(*xs, 9000), rng.uniform(*ys, 9000)], 1)
    if keep is not None:
        cand = cand[((cand[:, 0] - keep[0]) / keep[1]) ** 2 + ((cand[:, 1] - 815.0) / 78.0) ** 2 > 1]
    flat = cand * np.array([1.0, 1.6])  # the ground is seen at a slant
    chosen = [0]
    far = np.hypot(*(flat - flat[0]).T)
    for _ in range(n - 1):
        i = int(far.argmax())
        chosen.append(i)
        far = np.minimum(far, np.hypot(*(flat - flat[i]).T))
    got = cand[chosen]
    got = got[rng.permutation(len(got))]
    return [(float(x), float(y), size * (0.80 + 0.28 * (y - ys[0]) / (ys[1] - ys[0]))) for x, y in got]


def number(step: dict) -> str:
    """The number as it is written: at once, never on the way to it."""
    fmt, v = step["format"], step["value"]
    body = f"{v:,.{fmt['decimals']}f}" if fmt.get("group") else f"{v:.{fmt['decimals']}f}"
    return f"{fmt['before']}{body}{fmt['after']}"
