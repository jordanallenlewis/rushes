"""Ways over water (#1048): a ship on a map sails where there is sea, or it is not drawn.

The map's own land is laid on a half-degree grid. The shortest way between two ports is looked for on the cells that are
water, a little away from the coast. Straits and canals narrower than a cell are opened by hand (`NARROWS`).

Invariants:
- No point of a sea way lies on land. Test: tests/test_scenes_sea.py::test_a_sea_way_stays_on_the_water
- A place far from the sea has no sea way. Test: tests/test_scenes_sea.py::test_no_way_to_an_inland_place
"""

from __future__ import annotations

import functools
import math
from collections.abc import Callable

import cv2
import numpy as np

from . import shapes as S

SHIPS = frozenset({"boat", "sailboat"})
ROAD = frozenset(
    "car car-profile truck truck-trailer van bus train train-regional tram taxi jeep motorcycle bicycle scooter police-car "
    "fire-truck tractor".split()
)
CELL = 0.5  # degrees
NORTH, SOUTH = 72.0, -60.0
HARBOUR = 1.8  # a port is at most this far from the sea, degrees
# (lon, lat) along straits and canals that ships use
NARROWS = (
    ((103.8, 1.2), (102.2, 2.0), (100.6, 3.4), (98.6, 5.2), (96.5, 6.0)),  # Malacca
    ((34.0, 27.4), (32.9, 29.0), (32.5, 30.0), (32.3, 31.4)),  # Suez
    ((42.2, 14.6), (43.3, 12.6), (44.4, 12.0)),  # Bab el-Mandeb
    ((55.4, 26.0), (56.5, 26.5), (57.0, 25.4)),  # Hormuz
    ((-7.0, 35.9), (-5.6, 35.95), (-4.0, 36.0)),  # Gibraltar
    ((-1.5, 50.2), (1.4, 50.95), (2.6, 51.7), (3.6, 52.2)),  # Dover
    ((25.4, 39.6), (26.4, 40.2), (27.6, 40.7), (29.0, 41.0), (29.3, 41.6)),  # Dardanelles and Bosporus
    ((10.8, 58.0), (11.2, 56.8), (12.7, 56.0), (12.7, 55.4), (13.4, 54.9)),  # Oresund
    ((-79.9, 9.6), (-79.6, 9.0), (-79.4, 8.2)),  # Panama
    ((10.0, 53.54), (9.3, 53.85), (8.6, 53.95), (7.8, 54.1)),  # the Elbe to Hamburg
    ((10.7, 59.88), (10.6, 59.5), (10.6, 59.1), (10.6, 58.6)),  # Oslofjord
    ((-122.4, 47.6), (-122.5, 47.9), (-122.75, 48.2), (-123.6, 48.25), (-125.2, 48.5)),  # Puget Sound
    ((-123.2, 49.25), (-123.3, 48.95), (-123.1, 48.6), (-123.2, 48.3), (-123.6, 48.25)),  # Vancouver
)


@functools.lru_cache(maxsize=1)
def _sea() -> tuple[np.ndarray, np.ndarray]:
    """The cells that belong to the open sea, and each one's distance from land in degrees."""
    from scipy import ndimage  # noqa: PLC0415

    k = 5
    cols, rows = round(360 / CELL), round((NORTH - SOUTH) / CELL)
    land = np.zeros((rows * k, cols * k), np.uint8)
    for row in S.world()["lands"]:
        for ring in row["rings"]:
            q = np.asarray(ring, float).reshape(-1, 2) / 10
            p = np.stack([(q[:, 0] + 180) / CELL * k, (NORTH - q[:, 1]) / CELL * k], 1)
            cv2.fillPoly(land, [np.round(p).astype(np.int32)], 255)
    wet = (cv2.resize(land, (cols, rows), interpolation=cv2.INTER_AREA) < 100).astype(np.uint8)
    for way in NARROWS:
        for a, b in zip(way, way[1:]):
            cv2.line(wet, _cell(*a), _cell(*b), 1, 1, cv2.LINE_4)
    part, _ = ndimage.label(np.hstack([wet, wet]))  # twice: the date line is no edge
    main = part[_cell(-30, 0)[1], _cell(-30, 0)[0]]
    ocean = (part[:, :cols] == main) | (part[:, cols:] == main)
    far = cv2.distanceTransform(np.hstack([ocean] * 3).astype(np.uint8), cv2.DIST_L2, 5)[:, cols : 2 * cols] * CELL
    return ocean, far


def _cell(lon: float, lat: float) -> tuple[int, int]:
    cols, rows = round(360 / CELL), round((NORTH - SOUTH) / CELL)
    return int((lon + 180) / CELL) % cols, min(rows - 1, max(0, int((NORTH - lat) / CELL)))


def wet(lon: float, lat: float) -> bool:
    if not SOUTH < lat < NORTH:
        return False
    x, y = _cell((lon + 180) % 360 - 180, lat)
    return bool(_sea()[0][y, x])


def room(lon: float, lat: float) -> float:
    """How far a point at sea is from land, in degrees."""
    x, y = _cell((lon + 180) % 360 - 180, lat)
    return float(_sea()[1][y, x])


@functools.lru_cache(maxsize=1)
def _net():  # noqa: ANN202 - a scipy sparse matrix
    from scipy.sparse import coo_matrix  # noqa: PLC0415

    ocean, far = _sea()
    rows, cols = ocean.shape
    lat = NORTH - (np.arange(rows) + 0.5) * CELL
    ids = np.arange(rows * cols).reshape(rows, cols)
    near = 1 + 1.6 * np.exp(-far / 1.2)  # keep off the coast where there is room
    a, b, w = [], [], []
    for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
        there = np.roll(ids, -dx, 1)[dy:]
        here = ids[: rows - dy]
        ok = ocean[: rows - dy] & np.roll(ocean, -dx, 1)[dy:]
        if dy and dx:  # not between two cells of land that touch at a corner
            ok &= ocean[dy:] & np.roll(ocean, -dx, 1)[: rows - dy]
        long = np.hypot(dy, dx * np.cos(np.radians(lat[: rows - dy]))[:, None] * np.ones((1, cols)))
        cost = long * (near[: rows - dy] + np.roll(near, -dx, 1)[dy:]) / 2
        a.append(here[ok]), b.append(there[ok]), w.append(cost[ok])
    return coo_matrix((np.concatenate(w), (np.concatenate(a), np.concatenate(b))), shape=(ids.size, ids.size)).tocsr()


def _port(lon: float, lat: float) -> int | None:
    """The nearest cell of the open sea."""
    ocean = _sea()[0]
    rows, cols = ocean.shape
    y, x = np.nonzero(ocean)
    dx = np.abs((x + 0.5) * CELL - 180 - lon)
    d = np.hypot(np.minimum(dx, 360 - dx) * math.cos(math.radians(lat)), NORTH - (y + 0.5) * CELL - lat)
    k = int(np.argmin(d))
    return int(y[k] * cols + x[k]) if d[k] <= HARBOUR else None


def straight(at: np.ndarray, clear: Callable[[np.ndarray], np.ndarray], step: float) -> np.ndarray:
    """A way from cell to cell without the corners that only the cells have: from each point straight to the last one that
    can be reached so. ``clear``: which points may be crossed; ``step``: how close they are looked at."""
    out, i, n = [at[0]], 0, len(at)
    while i < n - 1:
        good, wide = i + 1, 2
        tries = [i + 1]
        while tries[-1] < n - 1:  # further and further, then closer round the last that could be reached
            tries.append(min(n - 1, i + wide))
            wide = max(wide + 1, int(wide * 1.3))
        for j in reversed(tries):
            m = max(2, math.ceil(float(np.hypot(*(at[j] - at[i]))) / step))
            if j == i + 1 or clear(at[i] + (at[j] - at[i]) * np.linspace(0, 1, m)[:, None]).all():
                good = j
                break
        m = max(2, math.ceil(float(np.hypot(*(at[good] - at[i]))) / (2 * step)))
        out += list(at[i] + (at[good] - at[i]) * np.linspace(0, 1, m)[1:, None])
        i = good
    return np.array(out)


@functools.lru_cache(maxsize=64)
def way(a: tuple[float, float], b: tuple[float, float]) -> tuple[tuple[float, float], ...] | None:
    """The way by sea from port to port as (lon, lat), the longitude running on over the date line; None if there is none."""
    from scipy.sparse.csgraph import dijkstra  # noqa: PLC0415

    one, two = _port(*a), _port(*b)
    if one is None or two is None:
        return None
    cost, last = dijkstra(_net(), directed=False, indices=one, return_predecessors=True)
    if not np.isfinite(cost[two]):
        return None
    cells = [two]
    while cells[-1] != one:
        cells.append(int(last[cells[-1]]))
    cols = _sea()[0].shape[1]
    at = np.array([[(c % cols + 0.5) * CELL - 180, NORTH - (c // cols + 0.5) * CELL] for c in reversed(cells)])
    at[:, 0] = np.degrees(np.unwrap(np.radians(at[:, 0])))
    # straight over the open sea, but no closer to a coast than it is there anyway
    off = np.array([room(*p) for p in at])
    keep = min(1.5, float(np.median(off)))
    ends = np.array([at[0], at[-1]])

    def clear(q: np.ndarray) -> np.ndarray:
        port = np.min([np.hypot(*(q - e).T) for e in ends], 0)
        return np.array([wet(*p) and room(*p) >= min(keep, 0.4 * d) for p, d in zip(q, port)])

    at = straight(at, clear, CELL / 2)
    for _ in range(40):  # smooth, but never onto land
        mid = at.copy()
        mid[1:-1] = (at[:-2] + 2 * at[1:-1] + at[2:]) / 4
        ok = np.array([wet(*p) for p in mid])
        at[ok] = mid[ok]
    return tuple((float(x), float(y)) for x, y in at)


def dry(a: tuple[float, float], b: tuple[float, float]) -> bool:
    """Whether the straight way between two places is over land (a lake or a short crossing apart)."""
    dx = (b[0] - a[0] + 540) % 360 - 180
    u = np.linspace(0, 1, 60)
    return float(np.mean([wet(a[0] + dx * v, a[1] + (b[1] - a[1]) * v) for v in u])) < 0.04
