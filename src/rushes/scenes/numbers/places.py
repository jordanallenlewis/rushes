"""Rows with a place as pictures (#1098): dots on a flat map or on a globe that come and go over the
years, and how far they reach."""

from __future__ import annotations

import math
import re
from typing import Any

import numpy as np

from .. import shapes as S
from ..build import OPEN, disc
from ..play import EARTH_KM
from .base import AXIS, LEAST_S, NAME, SETTLE_S, SOURCE, VALUE, Box, Page, paced
from .series import beside

GROW_S = 0.45
PLAIN = 20.0  # a dot that stands for no value
LARGEST = 34.0  # and the one of the largest value
SMALL = 0.42  # what is left of a dot in a trail
BACK = 0.7
CLOCK = 150.0
LIFT = 30.0  # degrees: upright, the place a globe ends on is seen above the middle of the ball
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
        if self.whole:  # the height to spare lies under the map, for what is told
            spare = h - (view[3] - view[1]) * self.one
            self.dy -= spare * (0.5 if frame[1] > frame[0] else 0.3)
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
    if not max(have):
        raise ValueError(f"every value of {p.s.y[0]!r} is zero: there is no dot to show")
    return [LARGEST * math.sqrt(v / max(have)) if v else 0.0 for v in have]


def timeline(p: Page) -> tuple[list[float], list[float]]:
    """The frame each row comes on, and the one it leaves on: time runs evenly from the first row to the last, for as long as
    the words before the first thing that is pointed out, or all of them. What came first is there from the start (below 0)."""
    w, at, stay = p.when, p.s.at, float(p.doc.get("stay", 0))
    f0, f1 = w.start, w.marks[0] - w.fr(0.25) if w.marks else w.last()
    if w.marks and f1 - f0 < w.fr(LEAST_S):
        raise ValueError("what is pointed out comes too soon after the numbers begin. Start them on an earlier word")
    f1 = max(f1, f0 + w.fr(LEAST_S)) - w.fr(GROW_S)  # the last one has grown by then
    p.spans = [(f0, f1 + w.fr(GROW_S))]
    one = (f1 - f0) / max(1e-9, at[-1] - at[0])
    come = [f0 + (a - at[0]) * one if a > at[0] else -100.0 for a in at]
    marked = {m["k"] for m in p.s.marks}
    stays = marked if p.doc["kind"] == "globe" else set()  # on a map it leaves like the others and comes back on its word
    gone = [math.inf if not stay or k in stays or at[-1] - a < stay else f0 + (a - at[0] + stay) * one for k, a in enumerate(at)]
    return come, gone


def _period(names: list[str]) -> str:
    """From when to when the rows are: "1905 to 2021", "22 October to 31 October 2012"."""
    a, b = names[0], names[-1]
    if a.count(" ") and a.rsplit(" ", 1)[1] == b.rsplit(" ", 1)[-1]:
        a = a.rsplit(" ", 1)[0]
    return f"{a} to {b}"


def clock(p: Page, words: Box, come: list[float], most: float = CLOCK) -> tuple[Box, bool]:
    """Large, on the left: the year or the day of the row that came last, and under it from when to when the rows are. When a
    row is pointed out that is not the last one, all of them stay in sight and the date of one would be wrong for the others:
    then the time they cover takes its place, and the row says its own. Where it stands, and whether every year ticks."""
    names = p.s.names
    size = min(most, (words[2] - words[0]) / max(p.wide(n, 1.0, True) for n in names))
    low = words[3] - 60
    period = _period(names)
    over = p.when.marks[0] + 2 if p.s.marks and not _is_last(p) else None
    if names[0] != names[-1] and p.wide(period, AXIS) <= words[2] - words[0]:
        small = p.text(period, AXIS, words[0] + 2, low + 1.45 * AXIS, "quiet")
        if over is not None:
            small["on"][1] = int(over)
    if low - 0.8 * size < words[1]:
        raise ValueError("the title and the note leave no room for the year. Make them shorter")
    rows = list(zip(names, come))
    first, last = p.s.at[0], p.s.at[-1]
    ticks = all(re.fullmatch(r"\d{4}", n) for n in names) and p.spans[0][1] - p.spans[0][0] > 2 * (last - first)
    if ticks:
        f0, f1 = p.spans[0][0], max(come)  # years without a dot pass as well
        rows = [
            (str(y), f0 + (y - first) / (last - first) * (f1 - f0) if y > first else -1.0)
            for y in range(int(first), int(last) + 1)
        ]
    frames: list[tuple[str, float]] = []
    for n, f in rows:
        if not frames or frames[-1][0] != n:
            frames.append((n, max(0.0, float(math.floor(f)))))
    before = len(p.nodes)
    p.ticker([n for n, _ in frames], [f for _, f in frames], size, words[0], low, 0.0)
    if over is not None:  # the last year is covered from the right, then the time they all cover is uncovered
        d, em = p.when.fr(0.25), (p.texts[-1][2] - p.texts[-1][0]) / size
        for n in p.nodes[before:]:
            if n["on"][1] > over:
                n["cover"] = [[[0, -OPEN, "lin"]], [[over, round(em + 0.08, 3), "lin"], [over + d, -0.06, "io"]], -1.3, 0.5]
                n["on"][1] = int(over + d) + 1
        big = min(size, (words[2] - words[0]) / p.wide(period, 1.0, True))
        p.text(period, big, words[0], low, bold=True, f=over + d + 1)
    return p.texts[-1], ticks


def _is_last(p: Page) -> bool:
    return all(p.s.names[m["k"]] == p.s.names[-1] for m in p.s.marks)


def told(p: Page, k: int, m: dict) -> tuple[str, str, dict]:
    """What is written beside a row that is pointed out: its value, its reach or its time, and what it is; and what the
    check has to hold it against."""
    from ..play import digits  # noqa: PLC0415

    s, more = p.s, [m["label"]] if m.get("label") else []
    if (column := p.doc.get("name")) and not more:
        more = [s.table.text(s.rows[k], column)]
    when = [] if _is_last(p) else [s.names[k]]  # the last one has its date in large beside it
    if s.y:
        fmt = p.format()
        what = [] if fmt["before"] or fmt["after"] else [s.y[0]]  # a figure without a unit says nothing by itself
        return p.write(s.value(k) or 0.0), ", ".join([*what, *more, *when] or [s.names[k]]), {"column": s.y[0], "format": fmt}
    if s.reach:
        fmt = {"before": "", "after": " km", "decimals": s.decimals(s.reach), "group": False}
        far = s.table.number(s.rows[k], s.reach) or 0.0
        return (
            digits({"format": fmt}, far),
            ", ".join(["from the centre", *more, *when]),
            {"column": s.reach, "format": fmt},
        )
    return s.names[k], more[0] if more else s.x, {}


def flat(p: Page) -> None:
    s = p.s
    words, box = beside(p, 0.30, 250)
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
    _, ticks = clock(p, words, come)
    order = sorted(range(len(s.rows)), key=lambda k: k in {m["k"] for m in s.marks})  # what is pointed out lies on top
    at, size = world.at(lon, lat)[order], np.array(sizes(p))[order]
    come, gone = [come[k] for k in order], [gone[k] for k in order]
    d, f0 = p.when.fr(GROW_S), p.spans[0][0]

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
    there = np.array(come) < 0  # from the first frame on
    forms = [
        form(np.where(there, size, 0.0), none, 0, "lin", dur=1),
        form(size, none, f0, "out", np.maximum(0.0, np.array(come) - f0)),
    ]
    leaves = np.isfinite(gone)
    now, back = size.copy(), none.copy()
    if leaves.any():
        first = min(g for g in gone if math.isfinite(g))
        # a dot whose size says something keeps it and only steps back: a small one would read as a small value
        now[leaves] = size[leaves] * (1.0 if s.y else SMALL) if p.doc.get("trail") else 0.0
        back[leaves] = (0.6 if s.y else 0.35) if p.doc.get("trail") else 0.0
        # the ones that stay have nothing to do here, and those among them that are still to come wait for their time
        wait = np.where(leaves, np.array(gone) - first, np.maximum(0.0, np.array(come) + d + 1 - first))
        forms.append(form(now, back, first, "io", wait, p.when.fr(0.6)))
    shown: set[int] = set()
    for m, f in zip(s.marks, p.when.marks):
        shown.add(m["k"])
        others = np.array([k not in shown for k in order])
        now = np.where(others, now, size)
        forms.append(form(now, np.where(others, np.maximum(back, BACK), 0.0), f, "io"))
    p.shapes["place"] = [["paper", [[1.18 * v for v in disc(28)]]], ["mark", [disc(28)]]]
    node = p.add(
        {
            "id": p.id("dots"),
            "kind": "many",
            "shape": "place",
            "crisp": True,
            "_loose": True,
            "forms": forms,
        }
    )
    for n, k in enumerate(order):
        p.stands_for(
            node, "spot", k, s.lat, copy=n, come=come[n], fades=bool(p.doc.get("trail") and s.y), frame=min(max(0.0, come[n]) + d + 1, p.when.frames - 1.0), gone=gone[n], back=k in shown)  # fmt: skip
    p.scale = {"middle": world.middle, "one": world.one, "dx": world.dx, "dy": world.dy}
    p.happens("start", f0)
    dots = [(x - z / 2 - 6, y - z / 2 - 6, x + z / 2 + 6, y + z / 2 + 6) for (x, y), z in zip(at.tolist(), now.tolist()) if z > 0]
    room = (box[0], p.area[1], p.area[2], p.foot + NAME)
    landed = sorted((max(f, p.spans[0][0]), i) for i, f in enumerate(come))
    for (a, i), (b, _) in zip(landed, landed[1:]):  # a long time in which nothing happened
        if not ticks and b - a > p.when.fr(1.2):
            p.ring(*at[i].tolist(), round(a + d), round(b), 1.3 * max(PLAIN, float(size[i])))
    for a, b in p.quiet():  # while time stands still: round what is pointed out, or what came last
        n = max((n for n, f in enumerate(p.when.marks) if f <= a + p.when.fr(0.5)), default=None)
        k = order.index(s.marks[n]["k"]) if n is not None else max(range(len(order)), key=lambda i: (come[i] <= a, come[i]))
        x, y = at[k].tolist()
        p.ring(x, y, a, b, 1.3 * max(PLAIN, float(size[k])))
        dots.append((x - 40, y - 40, x + 40, y + 40))
    for m, f in zip(s.marks, p.when.marks):
        k = m["k"]
        value, name, cell = told(p, k, m)
        tip = at[order.index(k)].tolist()
        made = p.callout(value, name, (tip[0], tip[1]), room, dots, f, VALUE if cell else 64.0)
        if cell:
            p.stands_for(made[0], "text", k, **cell)
        p.happens("mark", f)


# ---------------------------------------------------------------------------------------------------------- the globe
def _mean(lon: np.ndarray, lat: np.ndarray) -> tuple[float, float, float]:
    """The middle of places on the ball, and how much they lie together (1: in one spot, 0: all round)."""
    a, b = np.radians(lon), np.radians(lat)
    x, y, z = (float(v.mean()) for v in (np.cos(b) * np.cos(a), np.cos(b) * np.sin(a), np.sin(b)))
    return math.degrees(math.atan2(y, x)), math.degrees(math.atan2(z, math.hypot(x, y))), math.sqrt(x * x + y * y + z * z)


def turning(lon: np.ndarray, lat: np.ndarray, end: tuple[float, float]) -> tuple[tuple[float, float], tuple[float, float]]:
    """Where the globe is seen from at first and at last: it follows places that lie together, and goes most of the way
    round for ones that do not, to end on ``end``."""

    def tilt(v: float) -> float:
        return max(-40.0, min(40.0, 0.75 * v))

    first = _mean(lon[: max(1, len(lon) // 4)], lat[: max(1, len(lat) // 4)])
    if _mean(lon, lat)[2] > 0.6:
        away = (first[0] - end[0] + 540) % 360 - 180
        return (end[0] + away - 12, tilt(first[1])), (end[0], tilt(end[1]))
    # it sets off where the first place can be seen, and turns eastwards to the last one
    way = (end[0] - float(lon[0])) % 360
    return (end[0] - (way if way > 60 else way + 360), tilt(float(lat[0]))), (end[0], tilt(end[1]))


def closer(
    p: Page, words: Box, box: Box, r: float, lon: np.ndarray, lat: np.ndarray, k: int
) -> tuple[float, float, float] | None:
    """Places that lie together are seen from nearer in the end: the ball runs out of the picture, with every place still in
    sight. Its middle and radius then; None when they lie too far apart for that. ``k``: the place it ends on."""
    from ..play import seen_from  # noqa: PLC0415

    lift = LIFT if p.tall else 0.0
    at = seen_from(lon, lat, float(lon[k]), float(lat[k]) - lift)
    if (at[:, 2] < 0.5).any():
        return None
    if p.tall:  # its upper edge under the words; it runs down behind the captions, and what is told about stays above them
        top = words[3] + 50
        for big in np.linspace(0.71 * p.w, 1.1 * r, 24):
            spots = at[:, :2] * big + (p.w / 2, top + big)
            if (
                (np.abs(spots[:, 0] - p.w / 2) < 0.45 * p.w).all()
                and spots[k, 1] < p.area[3] - 110
                and spots[:, 1].max() < 0.8 * p.h
            ):
                return p.w / 2, top + float(big), float(big)
        return None
    low = p.area[3]
    y = 0.46 * low
    for big in np.linspace(2.0, 1.15, 32) * r:
        x = max(box[0] + big, (box[0] + p.w) / 2)  # its left edge stays beside the words
        spots = at[:, :2] * big + (x, y)
        if x <= 0.81 * p.w and (spots > (box[0] + 40, 40)).all() and (spots < (p.w - 60, low - 24)).all():
            return x, y, float(big)
    return None


def _source_up(p: Page, words: Box) -> Box:
    """Upright, the source stands under the title when a large ball fills the rest; the room for the words then."""
    node = next(n for n in p.nodes if n["id"] == p.source)
    size, old = node["s"][0][1], node["y"][0][1]
    k = next(i for i, t in enumerate(p.texts) if abs(t[3] - (old + 0.24 * size)) < 0.5)
    y = words[1] + 0.9 * size
    node["y"][0][1] = round(y, 2)
    p.texts[k] = (p.texts[k][0], y - 0.8 * size, p.texts[k][2], y + 0.24 * size)
    return words[0], words[1] + 1.5 * size, words[2], words[3] + 1.5 * size


def _beside_the_date(p: Page, value: str, name: str, words: Box, date: Box, f: float, size: float) -> list[dict]:
    """What is told about a place, with its date and clear of the globe; nothing when there is no room."""
    big = size * (0.86 if p.tall else 1.0)
    left, right = (date[2] + 58, p.area[2]) if p.tall else (words[0], words[2])
    if p.wide(value, big, True) > right - left:
        return []
    try:
        rows = p.wrap(name, NAME, right - left)
    except ValueError:
        return []
    high = 0.74 * big + 1.45 * NAME + 1.25 * NAME * (len(rows) - 1) + 0.24 * NAME
    top = date[3] + 1.2 * AXIS - high if p.tall else date[1] - 34 - high  # upright it ends on the line under the date
    if top < words[1] - (24 if p.tall else 1):
        return []
    made = [p.text(value, big, left, top + 0.74 * big, "figure", bold=True, f=f)]
    for n, r in enumerate(rows):
        made.append(p.text(r, NAME, left, top + 0.74 * big + 1.45 * NAME + 1.25 * NAME * n, "ink", f=f + p.when.fr(0.12)))
    return made


def globe(p: Page) -> None:
    s = p.s
    words, box = beside(p, 0.34, 235)
    top = box[1] if p.tall else 0.04 * p.h
    r = min((box[2] - box[0]) / 2, ((p.foot if p.tall else p.area[3]) - top) / 2)
    x, y = (box[0] + box[2]) / 2, top + r
    k = s.marks[0]["k"] if s.marks else len(s.rows) - 1
    lon, lat = (np.array([s.table.number(row, c) or 0.0 for row in s.rows]) for c in (s.lon, s.lat))
    reach = [s.table.number(row, p.doc["reach"]) or 0.0 for row in s.rows] if "reach" in p.doc else [0.0] * len(s.rows)
    size = [0.8 * v for v in sizes(p)]
    come, gone = timeline(p)
    lower = (*words[:3], words[3] + 1.5 * SOURCE) if p.tall else words
    near = closer(p, lower, box, r, lon, lat, k)
    if near and p.tall:
        words = _source_up(p, words)
    date, _ = clock(p, words, come, 62.0 if p.tall else CLOCK)
    told_ = {m["k"] for m in s.marks}
    (lon0, lat0), (lon1, lat1) = turning(lon, lat, (float(lon[k]), float(lat[k])))
    if near:
        lift = LIFT if p.tall else 0.0
        lon0, lat0, lon1, lat1 = float(lon[0]), float(lat[0]) - lift, float(lon[k]), float(lat[k]) - lift
    order = sorted(range(len(s.rows)), key=lambda n: n in told_)  # what is pointed out lies on top
    lon, lat, reach, size, come, gone = ([v[n] for n in order] for v in (lon.tolist(), lat.tolist(), reach, size, come, gone))
    f0, f1 = p.spans[0]
    u, frames = paced(24, 0.0, 1.0), np.linspace(f0, f1, 24).round(1)
    if f0 > p.when.fr(0.5):  # it turns a little already while the numbers wait for their word
        u, frames = np.concatenate([[0.0], 0.12 + 0.88 * u]), np.concatenate([[0.0], frames])
    if near and p.tall:  # the whole ball at first
        r = min(near[2], 0.41 * p.w)
        x, y = near[0], near[1] - near[2] + r
    way = [(x, y, r) if near is None else tuple(a + (b - a) * float(v) for a, b in zip((x, y, r), near)) for v in u]
    x, y, r = near or (x, y, r)
    p.shapes["place"] = [["paper", [[1.25 * v for v in disc(28)]]], ["mark", [disc(28)]]]
    dim = [[0, 0.0, "lin"]]
    if s.marks:
        dim += [[p.when.marks[0], 0.0, "lin"], [p.when.marks[0] + p.when.fr(SETTLE_S), 1.0, "io"]]
    world = S.world()
    node = p.add({
        "id": p.id("globe"), "kind": "globe", "shape": "place", "dim": dim,
        **{name: [[float(f), round(v[i], 2), "lin"] for f, v in zip(frames, way)] for i, name in enumerate("xys")},
        "lon": [[float(f), round(lon0 + (lon1 - lon0) * v, 3), "lin"] for f, v in zip(frames, u)],
        "lat": [[float(f), round(lat0 + (lat1 - lat0) * v, 3), "lin"] for f, v in zip(frames, u)],
        "land": [ring for land in world["lands"] for ring in land["rings"]] + world["south"],
        "spots": {
            "lon": lon, "lat": lat, "size": [round(v, 2) for v in size], "reach": reach,
            "come": [round(f, 1) for f in come], "gone": [round(f, 1) if math.isfinite(f) else -1 for f in gone],
            "told": [int(n in told_) for n in order], "dur": p.when.fr(GROW_S), "small": (1 if s.y else SMALL) if p.doc.get("trail") else 0,
        },
    })  # fmt: skip
    p.nodes.insert(0, p.nodes.pop())  # everything that is written lies on it
    for n, row in enumerate(order):
        p.stands_for(node, "ball", row, s.lat, copy=n)
    p.happens("start", f0)
    from ..play import globe_spots  # noqa: PLC0415

    last = p.when.frames - 1
    spots = globe_spots(node, {"x": x, "y": y, "s": r, "lon": lon1, "lat": lat1}, last)
    p.ring(float(spots[-1, 0]), float(spots[-1, 1]), f1, None, 1.1 * max(PLAIN, size[-1]))
    if not s.marks:
        return
    f = p.when.marks[0]
    dots = [(a - z / 2 - 6, b - z / 2 - 6, a + z / 2 + 6, b + z / 2 + 6) for a, b, z, *_ in spots.tolist() if z > 0]
    value, name, cell = told(p, k, s.marks[0])
    big = VALUE if cell else 64.0
    far = r * math.sin(min(math.pi / 2, reach[-1] / EARTH_KM))
    a, b = float(spots[-1, 0]), float(spots[-1, 1])
    if far > 40:  # the way the number stands for
        p.hair([a + 18, b, a + far, b], f, SETTLE_S, "ink", 4.0)
    made = _beside_the_date(p, value, name, words, date, f, big) or _beside_the_date(p, value, name, words, date, f, 0.75 * big)
    if not made:  # on the globe then, and clear of the area that is reached
        dots.append((a - far - 8, b - far - 8, a + far + 8, b + far + 8))
        room = (box[0], p.area[1], p.area[2], p.foot + NAME)
        made = p.callout(value, name, (float(spots[-1, 0]), float(spots[-1, 1])), room, dots, f, VALUE if cell else 64.0)
    if cell:
        p.stands_for(made[0], "text", k, **cell)
    p.happens("mark", f)
