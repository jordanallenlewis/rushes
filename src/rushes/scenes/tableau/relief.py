"""The land of a made map: real coasts and real heights, cut from sheets of paper in steps or drawn with a pen.

The coasts and borders are Natural Earth's (1:50 million, public domain), the heights NOAA's ETOPO1 (public domain) on
quarter degrees; `scripts/scene_data.py` builds both files. The steps in the water say only how near the coast is.

Invariants:
- Every place that is named stands on the land of its country. Test: tests/test_scenes_route.py::test_the_land_is_where_it_is
"""

from __future__ import annotations

import functools
import json
import math
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from .. import sea
from .. import shapes as S
from .land import moved
from .letters import fibres
from .look import Look, rgb

ROWS = 480  # rows of a sheet that are made at once
STEPS = (350.0, 1000.0, 2100.0, 5000.0)  # metres: where the next sheet of land begins
ICE = ("Greenland", "Antarctica")  # its height is that of the ice
NORTH, SOUTH = -128.0, 92.0  # on the flat map: from here on the land fades out, before it is drawn far too large
Box = tuple[float, float, float, float]


@functools.lru_cache(maxsize=1)
def lands() -> list[tuple[tuple[str, ...], list[np.ndarray]]]:
    """Each country's names and its rings on the flat map (`shapes.flat_map` round longitude 0)."""
    out = []
    for row in json.loads((S.DATA / "coast.json").read_text(encoding="utf-8"))["lands"]:
        rings = [np.cumsum(np.asarray(r, float).reshape(-1, 2), 0) / 100 for r in row["rings"]]
        out.append((tuple(row["names"]), [np.stack([q[:, 0], -S._mercator(q[:, 1])], 1) for q in rings]))
    return out


@functools.lru_cache(maxsize=1)
def heights() -> np.ndarray:
    """Metres over the sea on quarter degrees, from 90 north and 180 west."""
    img = cv2.imdecode(np.frombuffer((S.DATA / "relief.png").read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
    return cv2.GaussianBlur((img.astype(np.float32) / 255) ** 2 * 8000, (0, 0), 0.8, borderType=cv2.BORDER_REPLICATE)


def rings_in(box: Box, middle: float, only: str | None = None) -> list[np.ndarray]:
    """The rings that touch ``box`` on the flat map round ``middle``, as many times as the world comes round in it."""
    out = []
    for names, rings in lands():
        if only is not None and only not in names:
            continue
        for q in rings:
            x0, y0 = q.min(0)
            x1, y1 = q.max(0)
            if y1 < box[1] or y0 > box[3]:
                continue
            for off in range(-720, 721, 360):
                if x1 - middle + off >= box[0] and x0 - middle + off <= box[2]:
                    out.append(q + (off - middle, 0.0))
    return out


@functools.lru_cache(maxsize=1)
def _dry() -> np.ndarray:
    """Which quarter degrees of the flat map are land, from ``NORTH`` to ``SOUTH`` and from 180 west."""
    m = np.zeros((round((SOUTH - NORTH) * 4), 1440), np.uint8)
    for _, rings in lands():
        for q in rings:
            cv2.fillPoly(m, [np.int32(np.round((q + (180.0, -NORTH)) * 4))], 1)
    return m > 0


def dry(p: np.ndarray, middle: float) -> np.ndarray:
    """Whether points (..., 2) of the flat map round ``middle`` are on land."""
    m = _dry()
    x = np.floor((p[..., 0] + middle + 180) * 4).astype(int) % 1440
    return m[np.clip(np.floor((p[..., 1] - NORTH) * 4).astype(int), 0, len(m) - 1), x]


def _height(box: Box, middle: float, w: int, h: int) -> np.ndarray:
    x = (box[0] + (np.arange(w) + 0.5) / w * (box[2] - box[0]) + middle + 180) % 360 * 4 - 0.5
    y = box[1] + (np.arange(h) + 0.5) / h * (box[3] - box[1])
    lat = np.degrees(2 * np.arctan(np.exp(np.radians(-y))) - math.pi / 2)
    gx, gy = np.meshgrid(x.astype(np.float32) + 4, ((90 - lat) * 4 - 0.5).astype(np.float32))
    return cv2.remap(_round(), gx, gy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


@functools.lru_cache(maxsize=1)
def _round() -> np.ndarray:
    z = heights()
    return np.concatenate([z[:, -4:], z, z[:, :5]], 1)  # it goes on over the date line


def sheet(look: Look, box: Box, middle: float, per: float, thick: float, borders: bool = False) -> np.ndarray:
    """``box`` of the flat map as a picture, ``per`` pixels for a degree. ``thick``: a sheet of paper, in degrees.
    ``borders``: faint lines between countries, where the data has them."""
    w, h = round((box[2] - box[0]) * per), round((box[3] - box[1]) * per)
    t = float(thick * per)
    over = round(30 * t) + 8  # as far as the shelves of a coast reach
    out = np.empty((h, w, 3), np.uint8)
    rings = [
        ((q - box[:2]) * per, q[:, 1].min(), q[:, 1].max())
        for q in rings_in(box, middle)
        if np.ptp(q, axis=0).max() * per > 1.3 * t
    ]

    ice = [((q - box[:2]) * per, q[:, 1].min(), q[:, 1].max()) for name in ICE for q in rings_in(box, middle, name)]

    def make(y0: int) -> None:
        a, b = y0 - over, min(h, y0 + ROWS) + over
        part = (box[0], box[1] + a / per, box[2], box[1] + b / per)
        near, cold = ([q - (0, a) for q, lo, hi in row if hi >= part[1] and lo <= part[3]] for row in (rings, ice))
        net = _net(part, middle, per, w, b - a, t)
        got = (_pen if look.pen else _paper)(look, near, cold, _height(part, middle, w, b - a), t, 71 + y0, borders, net)
        out[y0 : y0 + ROWS] = got[over : over + min(ROWS, h - y0)]

    _round()  # once, not in every thread
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(make, range(0, h, ROWS)))
    return out


def _net(box: Box, middle: float, per: float, w: int, h: int, t: float) -> np.ndarray:
    """The lines of a chart, every 15 degrees: the open sea is not an empty sheet."""
    m = np.zeros((h, w), np.uint8)
    wide = max(1, round(0.13 * t))
    for lon in range(15 * math.ceil((box[0] + middle) / 15), math.ceil(box[2] + middle), 15):
        x = round((lon - middle - box[0]) * per * 16)
        cv2.line(m, (x, 0), (x, h * 16), 255, wide, cv2.LINE_AA, shift=4)
    for lat in range(-75, 76, 15):
        y = (S.flat_map(0.0, lat)[1] - box[1]) * per
        if -wide < y < h + wide:
            cv2.line(m, (0, round(y * 16)), (w * 16, round(y * 16)), 255, wide, cv2.LINE_AA, shift=4)
    return m.astype(np.float32) / 255


def _large(rings: list[np.ndarray], than: float) -> list[np.ndarray]:
    return [q for q in rings if np.ptp(q, axis=0).max() > than]


def _filled(rings: list[np.ndarray], w: int, h: int) -> np.ndarray:
    m = np.zeros((h, w), np.uint8)
    for q in rings:
        cv2.fillPoly(m, [np.round(q * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    return m.astype(np.float32) / 255


def _borders(rings: list[np.ndarray], w: int, h: int, wide: float) -> np.ndarray:
    m = np.zeros((h, w), np.uint8)
    for q in rings:
        cv2.polylines(m, [np.round(q * 16).astype(np.int32)], True, 255, max(1, round(wide)), cv2.LINE_AA, 4)
    return m.astype(np.float32) / 255


def _shore(land: np.ndarray) -> np.ndarray:
    """How far each point of the water is from the land, in pixels."""
    return cv2.distanceTransform((land < 0.5).astype(np.uint8), cv2.DIST_L2, 5)


def _paper(
    look: Look,
    rings: list[np.ndarray],
    ice: list[np.ndarray],
    high: np.ndarray,
    t: float,
    seed: int,
    borders: bool,
    net: np.ndarray,
) -> np.ndarray:
    h, w = high.shape
    rng = np.random.default_rng(seed)
    grain = fibres(h, w, rng, max(0.6, 0.32 * t))
    grain += 0.6 * cv2.resize(fibres(h // 4 + 1, w // 4 + 1, rng, max(0.6, 0.3 * t)), (w, h), interpolation=cv2.INTER_LINEAR)
    land = _filled(rings, w, h)
    img = (rgb(look.sea[0])[None, None] * (1 + 0.030 * grain[..., None])).astype(np.float32)
    lift = 0.7
    for n, colour, least in ((22.0, look.sea[1], 26.0), (9.0, look.sea[2], 7.0)):  # a small island lies in deep water
        far = _shore(_filled(_large(rings, least * t), w, h))
        far = cv2.GaussianBlur(np.minimum(far, 1e4), (0, 0), 1.6 * t)
        img = _lay(img, np.clip((n * t - far) + 0.5, 0, 1), colour, grain, t, lift, look)
    line = (0.20 * net)[..., None]
    img = (img * (1 - line) + rgb(look.sea[2]) * line).astype(np.float32)
    img = _lay(img, land, look.land[0], grain, t, 1.25, look)
    if ice:
        cold = np.minimum(_filled(ice, w, h), land)
        img, high = _lay(img, cold, look.land[-1], grain, t, 0.9, look), high * (cold < 0.5)
    if borders:
        line = _borders(rings, w, h, 0.3 * t) * cv2.erode(land, np.ones((3, 3), np.uint8), iterations=max(1, round(0.5 * t)))
        img *= 1 - 0.14 * line[..., None]
    for step, colour in zip(STEPS, look.land[1:]):
        steep = cv2.GaussianBlur(high, (0, 0), 1.1 * t)
        gx, gy = cv2.Sobel(steep, cv2.CV_32F, 1, 0) / 8, cv2.Sobel(steep, cv2.CV_32F, 0, 1) / 8
        m = np.clip((steep - step) / np.maximum(np.hypot(gx, gy), 0.5) + 0.5, 0, 1)
        img = _lay(img, np.minimum(m, land), colour, grain, t, 0.9, look)
    return (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)


def _lay(img: np.ndarray, m: np.ndarray, colour: str, grain: np.ndarray, t: float, lift: float, look: Look) -> np.ndarray:
    """One more sheet on ``img``, with the shadow it throws and the light on its cut edge."""
    if m.max() <= 0:
        return img
    s = max(1, round(0.9 * lift * t))
    drop = 0.55 * cv2.GaussianBlur(moved(m, s), (0, 0), 0.8 * lift * t) + 0.45 * cv2.GaussianBlur(
        moved(m, 2 * s), (0, 0), 2.2 * lift * t
    )
    drop = cv2.multiply(drop, 1 - m, scale=0.42)
    dark = np.empty_like(img)
    dark[:] = rgb(look.shadow)
    img = cv2.blendLinear(img, dark, 1 - drop, drop)
    soft = cv2.GaussianBlur(m, (0, 0), 0.32 * t)
    lit = np.clip((cv2.Sobel(soft, cv2.CV_32F, 1, 0) + 1.5 * cv2.Sobel(soft, cv2.CV_32F, 0, 1)) * (t * 0.22), -0.28, 0.5) * 0.34
    paper = cv2.merge([float(c) + float(0.045 * c) * grain + lit for c in rgb(colour)])
    return cv2.blendLinear(img, paper, 1 - m, m)


def _pen(
    look: Look,
    rings: list[np.ndarray],
    ice: list[np.ndarray],
    high: np.ndarray,
    t: float,
    seed: int,
    borders: bool,
    net: np.ndarray,
) -> np.ndarray:
    h, w = high.shape
    grain = fibres(h, w, np.random.default_rng(seed), max(0.6, 0.32 * t))
    land = _filled(rings, w, h)
    far = np.minimum(_shore(_filled(_large(rings, 12.0 * t), w, h)), _shore(land) + 9.0 * t) / t  # and draws few lines
    wash = np.clip(1 - far / 26, 0, 1)[..., None]  # the water is darkest along the coast
    img = (rgb(look.sea[0]) * (1 - wash) + rgb(look.sea[2]) * wash) * (1 + 0.025 * grain[..., None])
    lines = np.zeros((h, w), np.float32)
    at = 1.6
    for n in range(7):  # lines along the coast, further and further apart, as on an engraved map
        lines = np.maximum(lines, np.clip(1 - np.abs(far - at) * t / max(0.7, 0.16 * t), 0, 1) * (0.62 - 0.075 * n))
        at += 1.6 + 0.62 * n
    ink = np.maximum(lines, 0.16 * net) * (1 - land)
    steep = cv2.GaussianBlur(high, (0, 0), 0.9 * t)
    level = np.clip(np.sqrt(np.maximum(steep, 0) / 5200), 0, 1)[..., None]
    ground = rgb(look.land[0]) * (1 - level) + rgb(look.land[3]) * level
    if ice:
        cold = _filled(ice, w, h)[..., None]
        ground = ground * (1 - cold) + rgb(look.land[-1]) * cold
    img = (img * (1 - land[..., None]) + ground * (1 + 0.03 * grain[..., None]) * land[..., None]).astype(np.float32)
    gx, gy = cv2.Sobel(steep, cv2.CV_32F, 1, 0) / 8 * t, cv2.Sobel(steep, cv2.CV_32F, 0, 1) / 8 * t
    shade = np.clip((0.35 * gx + 0.9 * gy) / -260, -0.4, 1)  # falling away from the light: hatched along the slope
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    hatch = np.sin(2 * math.pi * (xx + 0.55 * yy) / (1.45 * t) + 0.5 * grain)
    ink = np.maximum(ink, np.clip((hatch - 1.0 + 1.7 * np.clip(shade, 0, 1)) * 0.8 * max(1.0, 0.6 * t), 0, 1) * land * 0.62)
    dots = (np.random.default_rng(seed + 1).random((h // 3 + 1, w // 3 + 1)) > 0.985).astype(np.float32)
    dots = cv2.resize(dots, (w, h), interpolation=cv2.INTER_LINEAR) * (steep > 140) * (shade < 0.25)
    ink = np.maximum(ink, dots * land * 0.45)
    soft = cv2.GaussianBlur(land, (0, 0), max(0.6, 0.14 * t))
    coast = np.clip(1 - np.abs(soft - 0.5) * 2.4, 0, 1)
    seam = _borders(rings, w, h, 0.2 * t) * land * (0.22 if borders else 0.0)
    ink = np.clip(np.maximum(np.maximum(ink, seam), coast * 0.95), 0, 1)[..., None]
    img = img * (1 + 0.10 * np.clip(-shade, 0, 1) * land)[..., None]
    img = img * (1 - ink) + rgb(look.line) * ink
    return (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)


FINE = 12.0  # cells a degree on which a ship's way is looked for
ASIDE = 2.5  # degrees it may leave the rough way
QUAY = 0.6  # degrees from a port that may be land: a town is not in the water


def _dug(middle: float) -> list[np.ndarray]:
    """Straits and canals the map's own data is too rough for (`sea.NARROWS`), as lines on the flat map."""
    out = []
    for way in sea.NARROWS:
        p = np.array([S.flat_map(*q, middle) for q in way])
        out.append(np.stack([np.unwrap(p[:, 0], period=360), p[:, 1]], 1))
    return out


def by_water(way: np.ndarray, middle: float) -> np.ndarray | None:
    """The way of a ship from port to port, near the rough one of `sea`, on the coasts that are drawn: the shortest over
    water that keeps off the land where there is room. None when there is none."""
    from scipy.sparse import coo_matrix  # noqa: PLC0415
    from scipy.sparse.csgraph import dijkstra  # noqa: PLC0415

    lo, hi = way.min(0) - ASIDE, way.max(0) + ASIDE
    w, h = np.ceil((hi - lo) * FINE).astype(int)
    wet = _filled([(q - lo) * FINE for q in rings_in((*lo, *hi), middle)], int(w), int(h)) < 0.04
    dug = np.zeros((h, w), np.uint8)
    for line in _dug(middle):
        cv2.polylines(dug, [np.int32((line - lo) * FINE * 16)], False, 1, 1, cv2.LINE_8, 4)
    near = np.zeros((h, w), np.uint8)
    cv2.polylines(near, [np.int32((way - lo) * FINE * 16)], False, 1, round(2 * ASIDE * FINE), cv2.LINE_8, 4)
    room = cv2.distanceTransform(wet.astype(np.uint8), cv2.DIST_L2, 5) / FINE
    free = (wet | (dug > 0)) & (near > 0)
    dear = 1 + 2.2 * np.exp(-room / 0.30) + 0.5 * np.exp(-room / 1.2) + 3.0 * ~wet
    ids = np.full((h, w), -1)
    ys, xs = np.nonzero(free)
    if not len(ys):
        return None
    ids[ys, xs] = np.arange(len(ys))
    rows, cols, cost = [], [], []
    for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1), (1, 2), (2, 1), (1, -2), (2, -1)):
        y, x = ys + dy, xs + dx
        ok = (y < h) & (x < w) & (x >= 0)
        a, y, x = np.flatnonzero(ok), y[ok], x[ok]
        ok = free[y, x]
        if dy and dx:  # nothing dry between them
            ok &= (
                free[ys[a] + dy // 2, xs[a] + int(dx / 2)]
                & free[ys[a] + (dy + 1) // 2, xs[a] + int(math.copysign((abs(dx) + 1) // 2, dx))]
            )
        a, y, x = a[ok], y[ok], x[ok]
        rows.append(a), cols.append(ids[y, x]), cost.append(math.hypot(dx, dy) * 0.5 * (dear[ys[a], xs[a]] + dear[y, x]))
    net = coo_matrix((np.concatenate(cost), (np.concatenate(rows), np.concatenate(cols))), shape=(len(ys),) * 2).tocsr()
    p = (way - lo) * FINE
    _, part = cv2.connectedComponents(free.astype(np.uint8), connectivity=8)
    part = part[ys, xs]
    ends, both = [], np.zeros(part.max() + 1)
    for q, r in ((p[0], p[1]), (p[-1], p[-2])):  # the water nearest to the port, on the side the way comes from
        far = np.hypot(xs + 0.5 - q[0], ys + 0.5 - q[1]) + 0.05 * np.hypot(xs + 0.5 - r[0], ys + 0.5 - r[1])
        far = np.where(wet[ys, xs] & (far < sea.HARBOUR * FINE), far, np.inf)
        least = np.full(len(both), np.inf)
        np.minimum.at(least, part, far)
        both += least
        ends.append(far)
    one = int(np.argmin(both))  # a lagoon beside a port leads nowhere: both ends are in the same water
    if not np.isfinite(both[one]):
        return None
    ends = [int(np.argmin(np.where(part == one, far, np.inf))) for far in ends]
    far, last = dijkstra(net, directed=False, indices=ends[0], return_predecessors=True)
    if not np.isfinite(far[ends[1]]):
        return None
    row = [ends[1]]
    while row[-1] != ends[0]:
        row.append(int(last[row[-1]]))
    row = row[::-1]
    at = np.stack([xs[row] + 0.5, ys[row] + 0.5], 1).astype(float)

    def clear(q: np.ndarray) -> np.ndarray:
        i = np.clip(np.floor(q).astype(int), 0, (w - 1, h - 1))
        return free[i[:, 1], i[:, 0]]

    def open_sea(q: np.ndarray) -> np.ndarray:
        i = np.clip(np.floor(q).astype(int), 0, (w - 1, h - 1))
        port = np.minimum(np.hypot(*(q - at[0]).T), np.hypot(*(q - at[-1]).T)) / FINE
        return free[i[:, 1], i[:, 0]] & (room[i[:, 1], i[:, 0]] >= np.minimum(0.4, 0.3 * port))

    at = sea.straight(at, open_sea, 0.5)
    for far in [s for s in (64, 24, 8, 3) if 4 * s < len(at) for _ in range(40)] + [1] * 120:
        # smooth, but never onto land, nor from one side of a cape to the other; its long bends only on the open sea
        mid = at.copy()
        mid[far:-far] = (at[: -2 * far] + 2 * at[far:-far] + at[2 * far :]) / 4
        ok = clear(mid) if far == 1 else open_sea(mid) & open_sea(at) & open_sea((mid + at) / 2)
        if far > 1:
            ok = cv2.erode(ok.astype(np.uint8)[:, None], np.ones((2 * far + 1, 1), np.uint8)).ravel() > 0
        ok[1:-1] &= clear((mid[1:-1] + at[:-2]) / 2) & clear((mid[1:-1] + at[2:]) / 2)
        at[ok] = mid[ok]
    return np.vstack([p[:1], at, p[-1:]]) / FINE + lo


def ashore(way: np.ndarray, middle: float) -> bool:
    """Whether a ship's way crosses land: looked at closely on the coast that is drawn, all of it but the ports and what
    was dug."""
    step = np.hypot(*np.diff(way, axis=0).T)
    n = max(2, math.ceil(float(step.sum()) * 25))
    u = np.concatenate([[0.0], np.cumsum(step)])
    p = np.stack([np.interp(np.linspace(0, u[-1], n), u, way[:, k]) for k in (0, 1)], 1)
    off = np.minimum(np.hypot(*(p - way[0]).T), np.hypot(*(p - way[-1]).T)) > QUAY
    for line in _dug(middle):
        for a, b in zip(line, line[1:]):
            t = np.clip(((p - a) @ (b - a)) / max(1e-9, float((b - a) @ (b - a))), 0, 1)
            off &= np.hypot(*(p - a - t[:, None] * (b - a)).T) > 0.25
    p = p[off]
    if not len(p):
        return False
    rings = rings_in((*(p.min(0) - 1), *(p.max(0) + 1)), middle)
    inside = np.zeros(len(p), int)
    for r in rings:
        (x0, y0), (x1, y1) = r.min(0), r.max(0)
        for i in np.flatnonzero((p[:, 0] > x0) & (p[:, 0] < x1) & (p[:, 1] > y0) & (p[:, 1] < y1)):
            inside[i] += cv2.pointPolygonTest(r.astype(np.float32).reshape(-1, 1, 2), (float(p[i, 0]), float(p[i, 1])), False) > 0
    return bool((inside % 2).any())
