"""A resolved scene document as a film set: things with a place on one long stage, and a camera that travels past them.

Lengths are those of a 1920 x 1080 picture, times are frames. Each new group of the document has its own place along the
stage; what comes out of something else travels there with the camera, so the pictures stay one world.

- A crowd of up to ``EACH`` is that many separate pictures. A larger one is a heap, and nothing says how many it shows.
- A number's words start ``UNIT`` frames after it, never later.
- What *holds* something breaks open and lets it out; what is *made* from many things is filled by them.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np

HORIZON, FOOT = 594.0, 852.0
EACH = 100
HEAP = 230  # pictures in a heap
UNIT = 4
FAR = 0.35  # how much of the camera's way the horizon follows
SKY = 0.86  # and the words that hang before it
HOLDS = frozenset("holds hold contains contain has have".split())


@dataclass
class Pose:
    x: float
    y: float  # its foot, or its middle for a thing in the air
    h: float  # height as it is seen
    turn: float = 0.0  # degrees
    sx: float = 1.0
    sy: float = 1.0
    alpha: float = 1.0
    ground: float = FOOT  # where its shadow falls
    lift: float = 0.0  # how far over the ground
    under: float | None = None  # nothing of it is seen below this line


@dataclass
class Thing:
    art: str
    row: float  # the painter's order: further down the ground is nearer
    pose: Callable[[float], Pose | None]
    kind: str = "stand"  # stand | item
    sway: float = 0.0
    key: int = 0


@dataclass
class Words:
    text: str
    size: float  # height of a capital
    x: float
    y: float  # baseline
    f: float
    role: str = "number"  # number | label
    until: float = 1e9


@dataclass
class Move:
    f0: float
    f1: float
    x: float
    zoom: float = 1.0


@dataclass
class Set:
    frames: int
    fps: float
    things: list[Thing] = field(default_factory=list)
    words: list[Words] = field(default_factory=list)
    moves: list[Move] = field(default_factory=list)
    start: float = 0.0
    facts: list[dict] = field(default_factory=list)

    def camera(self, f: float) -> tuple[float, float]:
        """The middle it looks at and how close it is: the moves, and a slow way in that never stops."""
        x, z = self.start, 1.0
        for m in self.moves:
            u = glide((f - m.f0) / max(1.0, m.f1 - m.f0))
            x, z = x + (m.x - x) * u, z + (m.zoom - z) * u
        return x + 26.0 * f / self.frames * 3, z * (1.0 + 0.055 * f / self.frames)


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


class Director:
    def __init__(self, doc: dict, on: Sequence[int], off: Sequence[int], texts: Sequence[str], frames: int, fps: float, art: Art):
        self.doc, self.on, self.off, self.texts, self.fps, self.art = doc, on, off, texts, fps, art
        self.set = Set(frames, fps)
        self.rng = np.random.default_rng(11)
        self.at = 0.0  # where the camera stands
        self.next = 0.0  # the first free place along the stage
        self.there: dict[str, dict] = {}
        self.k = 0
        self.leave: dict[int, tuple[float, Callable[[float], Pose | None]]] = {}  # where one of a crowd goes later

    def s(self, seconds: float) -> float:
        return seconds * self.fps

    def key(self) -> int:
        self.k += 1
        return self.k

    def go(self, f: float, x: float, zoom: float = 1.0, lead: float = 0.45, takes: float = 0.95) -> None:
        f0 = max([0.0, f - self.s(lead), *(m.f1 - self.s(0.25) for m in self.set.moves[-1:])])
        self.set.moves.append(Move(f0, f0 + self.s(takes), x, zoom))
        for w in self.set.words:  # words of the place it leaves go with it
            w.until = min(w.until, f0 + self.s(0.10))
        self.at = x

    def run(self) -> Set:
        steps = self.doc["steps"]
        for k, step in enumerate(steps):
            f = float(self.on[step["word"]])
            self.later = steps[k + 1 :]
            getattr(self, "do_" + step["do"])(step, f)
            self.set.facts.append({"f": f, "word": step["word"], "do": step["do"], "of": step["of"]})
        return self.set

    # ------------------------------------------------------------------------------------------- words
    def write(self, step: dict, f: float, x: float, y: float, size: float) -> None:
        """A number and its words under each other from ``x`` in the picture (0 is its middle) where the camera comes to
        rest; ``y`` is the number's baseline."""
        x += self.at * SKY
        text = number(step) if step.get("value") is not None else ""
        words = " ".join((step.get("label") or {}).get("words", []))
        if text:
            self.set.words.append(Words(text, size, x, y, f))
        if words:
            small = 62.0 if text else 84.0
            self.set.words.append(Words(words, small, x, y + (small + 44.0 if text else 0.0), f + (UNIT if text else 0), "label"))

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

        self.set.things.append(Thing(id_, row, pose, sway=sway, key=self.key()))
        self.there[id_] = {"x": x, "h": h, "row": row, "n": 1, "top": row - h}

    def do_show(self, step: dict, f: float) -> None:
        id_, h = step["of"], self.height(step["of"], 790.0, 980.0)
        self.stand(id_, 0.0, h, f - 3, sway=1.0)
        self.set.start = self.at = 330.0
        self.write(step, f, 0.5 * h * self.art.aspect[id_] - 270.0, 400.0, 200.0)
        self.next = 1430.0

    def do_fresh(self, step: dict, f: float) -> None:
        id_, h = step["of"], self.height(step["of"], 700.0, 900.0)
        x = self.next + 1100.0
        self.go(f, x + 330.0)
        self.stand(id_, x, h, f - 3, sway=1.0)
        self.write(step, f, 0.5 * h * self.art.aspect[id_] - 270.0, 400.0, 200.0)
        self.next = x + 1430.0

    def crowd(self, id_: str, n: int, x: float, f: float, source: dict | None, keep: tuple[float, float] | None = None) -> None:
        """``n`` of them come down: a heap, or each one with its own place on the ground."""
        rng, heap = self.rng, n > EACH
        spots: list[tuple[float, float, float]] = []  # x, foot, size
        if heap:
            size = 104.0
            for i in range(HEAP):
                u = i / HEAP
                level = 1 - (1 - u) ** 0.62  # it grows upwards
                half = 500.0 * (1 - level) ** 1.12 + 14.0
                spots.append(
                    (
                        x + half * float(rng.uniform(-1, 1)),
                        FOOT + 26 - 372.0 * level + float(rng.uniform(-34, 30)) * (1 - 0.6 * level),
                        size,
                    )
                )
        else:
            size = min(230.0, 930.0 / math.sqrt(max(4, n)))
            spots = spread(n, (x - 735.0, x + 870.0), (652.0, 890.0), size, rng, keep)
        last = 2.6 if heap else 0.85
        items: list[tuple] = []
        for i, (sx, sy, sz) in enumerate(spots):
            u = i / max(1, len(spots) - 1)
            f1 = f + self.s((u * 1.25 if u < 0.72 else 0.9 + (u - 0.72) / 0.28 * (last - 0.9)) if heap else u * last * 0.7)
            fall = self.s(float(rng.uniform(0.50, 0.66)))
            turn, spin = float(rng.uniform(-180, 180)), float(rng.uniform(-240, 240))
            sz *= float(rng.uniform(0.90, 1.10))
            if source is not None:
                px, py = source["crown"][int(rng.integers(len(source["crown"])))]
                x0, y0 = source["x"] + px, source["row"] - py
            else:
                x0, y0 = sx + float(rng.uniform(-160, 160)), -260.0
            top = min(y0, sy) - (float(rng.uniform(90, 230)) if source is not None else 0.0)
            items.append(
                self.item(
                    id_,
                    i,
                    (x0, y0),
                    (sx, sy),
                    top,
                    f1,
                    fall,
                    sz,
                    turn,
                    spin,
                    row=sy + (0.0 if not heap else i * 0.02),
                    floor=FOOT - 30 if heap else sy,
                )
            )
        self.there[id_] = {
            "x": x,
            "h": 0.0,
            "row": FOOT,
            "n": n,
            "spots": spots,
            "top": min(s[1] for s in spots) - size,
            "size": size,
            "items": items,
        }

    def item(self, id_: str, i: int, a: tuple[float, float], b: tuple[float, float], top: float, f: float, d: float, size: float,
             turn: float, spin: float, row: float, floor: float) -> int:  # fmt: skip
        """One of a crowd: thrown up to ``top``, down to its place, one small bounce."""
        art = f"{id_}#{i % self.art.versions[id_]}"
        up = math.sqrt(max(1.0, a[1] - top))
        down = math.sqrt(max(1.0, b[1] - top))
        rise = up / (up + down)
        leave, me = self.leave, self.key()

        def pose(t: float) -> Pose | None:
            if t < f:
                return None
            if (go := leave.get(me)) is not None and t >= go[0]:
                return go[1](t)
            u = (t - f) / d
            if u >= 1:
                v = (t - f - d) / self.s(0.22)
                hop = 15.0 * 4 * v * (1 - v) if v < 1 else 0.0
                return Pose(b[0], b[1] - hop, size, turn, ground=b[1], lift=hop)
            y = top + (b[1] - top) * ((u - rise) / (1 - rise)) ** 2 if u > rise else top + (a[1] - top) * ((rise - u) / rise) ** 2
            grown = 0.35 + 0.65 * out(u * 2.2)
            return Pose(a[0] + (b[0] - a[0]) * u, y, size * grown, turn + spin * (1 - u), ground=floor, lift=max(0.0, b[1] - y))

        self.set.things.append(Thing(art, row, pose, "item", key=me))
        return me

    def do_become(self, step: dict, f: float) -> None:
        """Out of ``from``, which stays behind at the side: many fall out of it, one steps out of it."""
        id_, src = step["of"], self.there[step["from"]]
        count = next((s for s in self.later if s["do"] == "count" and s["of"] == id_), None)
        if count is None:
            return self.do_fresh(step, f)
        x = self.next
        self.go(f, x - 400.0, lead=0.10, takes=1.15)
        src["crown"] = [
            ((px - 0.5) * src["h"] * self.art.aspect[step["from"]], py * src["h"]) for px, py in self.art.crown[step["from"]]
        ]
        self.crowd(id_, int(count["n"]), x, f, src)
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
        x = self.next + 700.0
        into = next((s for s in self.later if s["do"] in ("flow", "become") and s.get("from") == id_), None)
        self.go(f, x)
        self.crowd(id_, int(step["n"]), x, f - 2, None, keep=(x + 400.0, 300.0) if into else None)
        self.write(step, f, -800.0, 330.0, 250.0)
        self.next = x + 900.0

    def do_flow(self, step: dict, f: float) -> None:
        src = self.there[step["from"]]
        said = {t.strip(".,;:!?").lower() for t in self.texts[max(0, step["word"] - 6) : step["word"]]}
        if said & HOLDS:
            self.open(step, f, src)
        else:
            self.gather(step, f, src)

    def open(self, step: dict, f: float, src: dict) -> None:
        """One of ``from`` comes to the front, breaks open on the word, and what it holds comes out."""
        a, id_ = step["from"], step["of"]
        count = next((s for s in self.later if s["do"] == "count" and s["of"] == id_), None)
        n = min(6, int(count["n"])) if count else 1
        x = self.next + 420.0
        self.go(f - self.s(0.35), x - 200.0, lead=0.85, takes=1.05)
        f0, d = self.set.moves[-1].f0 + self.s(0.05), self.s(0.95)
        h = self.height(a, 620.0, 700.0)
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
                    y = y0 + (FOOT - y0) * v - 260.0 * 4 * u * (1 - u) * 0.5
                    return Pose(
                        x0 + (x - x0) * v, y, 100.0 + (h - 100.0) * v, -200.0 * (1 - v), ground=FOOT, lift=max(0.0, FOOT - y)
                    )
                w = settle((t - f) / self.s(0.42), 1.1) if t > f else 0.0
                tense = 1.0 - 0.035 * glide((t - f + self.s(0.25)) / self.s(0.25)) * (1 - min(1.0, max(0.0, w)))
                return Pose(x + sign * apart * w, FOOT, h, sign * tip * w, sx=2 - tense, sy=tense)

            return pose

        for sign, part in ((0, ""), (-1, ":left"), (1, ":right")):
            self.set.things.append(Thing(f"{a}{part}", FOOT - 6, shell(sign), key=self.key()))
        size = min(0.62 * h, 640.0 / n)
        spots = []
        for i in range(n):
            bx = x + (i - (n - 1) / 2) * size * 0.98
            spots.append((bx, FOOT + 14, size))
            self.pop(
                f"{id_}#{i % self.art.versions[id_]}",
                (x, FOOT - 0.42 * h),
                (bx, FOOT + 14 + 6 * i),
                f + i * 2,
                size,
                12.0 * (1 if i % 2 else -1),
            )
        self.there[id_] = {"x": x, "h": size, "row": FOOT, "n": n, "out": True, "f": f, "top": FOOT - size, "spots": spots}
        self.next = x + 1150.0

    def pop(self, art: str, a: tuple[float, float], b: tuple[float, float], f: float, size: float, turn: float) -> None:
        d = self.s(0.5)

        def pose(t: float) -> Pose | None:
            if t < f:
                return None
            u = min(1.0, (t - f) / d)
            y = a[1] + (b[1] - a[1]) * u - 330.0 * 4 * u * (1 - u) * 0.55
            v = (t - f - d) / self.s(0.25)
            hop = 22.0 * 4 * v * (1 - v) if 0 < v < 1 else 0.0
            return Pose(
                a[0] + (b[0] - a[0]) * out(u),
                y - hop,
                size * (0.3 + 0.7 * settle(u * 1.6, 1.2)),
                turn + 150.0 * (1 - out(u)),
                ground=b[1],
                lift=max(0.0, b[1] - y + hop),
            )

        self.set.things.append(Thing(art, b[1], pose, "item", key=self.key()))

    def gather(self, step: dict, f: float, src: dict) -> None:
        """Many of ``from`` fly into the new picture, which stands up among them."""
        id_ = step["of"]
        x, row = src["x"] + 400.0, 838.0
        h = self.height(id_, 520.0, 800.0)
        self.stand(id_, x, h, f - 3, row=row)
        wide = h * self.art.aspect[id_]
        mx, my = self.art.mouth[id_]
        tx, ty = x + (mx - 0.5) * wide, row - my * h
        items = src.get("items", [])
        order = sorted(range(len(items)), key=lambda i: abs(src["spots"][i][0] - tx) + float(self.rng.uniform(0, 260)))
        many = order[: max(1, round(0.62 * len(order)))]
        for k, i in enumerate(many):
            bx, by, size = src["spots"][i]
            go, d = f + self.s(0.10 + 0.44 * k / len(many)), self.s(0.46)
            peak = ty - float(self.rng.uniform(50, 165))
            spin = float(self.rng.uniform(-260, 260))
            self.leave[items[i]] = (
                go,
                arc((bx, by), (tx + float(self.rng.uniform(-0.2, 0.2)) * wide * 0.6, ty), peak, go, d, size, spin),
            )
        self.write(step, f, 400.0 - 0.36 * wide, 175.0, 200.0)

    def do_number(self, step: dict, f: float) -> None:
        self.write(step, f, -800.0, 330.0, 250.0)


def arc(
    a: tuple[float, float], b: tuple[float, float], peak: float, f: float, d: float, size: float, spin: float
) -> Callable[[float], Pose | None]:
    up, down = math.sqrt(max(1.0, a[1] - peak)), math.sqrt(max(1.0, b[1] - peak))
    rise = up / (up + down)

    def pose(t: float) -> Pose | None:
        u = (t - f) / d
        if u >= 1.12:
            return None
        y = peak + (b[1] - peak) * ((u - rise) / (1 - rise)) ** 2 if u > rise else peak + (a[1] - peak) * ((rise - u) / rise) ** 2
        return Pose(
            a[0] + (b[0] - a[0]) * u,
            y,
            size * (1 - 0.35 * min(1.0, u)),
            spin * u,
            ground=a[1],
            lift=max(0.0, a[1] - y),
            under=b[1] if u > rise else None,
        )

    return pose


def spread(
    n: int,
    xs: tuple[float, float],
    ys: tuple[float, float],
    size: float,
    rng: np.random.Generator,
    keep: tuple[float, float] | None,
) -> list:
    """``n`` places as far from each other as they get, the furthest back first; none within ``keep`` (x, half width)."""
    cand = np.stack([rng.uniform(*xs, 9000), rng.uniform(*ys, 9000)], 1)
    if keep is not None:
        cand = cand[((cand[:, 0] - keep[0]) / keep[1]) ** 2 + ((cand[:, 1] - 815.0) / 78.0) ** 2 > 1]
    flat = cand * np.array([1.0, 2.1])  # the ground is seen at a slant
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
