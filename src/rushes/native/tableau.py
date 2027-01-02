"""One search for all flights in a tableau. The director owns the streams and the original Ways."""

from __future__ import annotations

import ctypes
import math
from typing import TYPE_CHECKING

import numpy as np

from . import _F64, _I64, _done, _view, library

if TYPE_CHECKING:
    from ..scenes.tableau.direct import Flight, Wall


def search(flights: list[Flight], cam: np.ndarray, walls: list[Wall]) -> list[int] | None:
    from ..scenes.tableau.direct import HORIZON, ROOM

    lib = library()
    if lib is None or (HORIZON, ROOM) != (594.0, 10.0) or len(flights) > 4096 or cam.ndim != 2 or cam.shape[0] != 3:
        return None
    if len(walls) > 1024 or cam.shape[1] > 200_000 or len(walls) * cam.shape[1] > 4_000_000:
        return None
    rows = []
    points = []
    sources = {}
    draws = np.zeros((len(flights), 480), np.uint64)
    for i, (item, n, wide, other) in enumerate(flights):
        w = item.ways[n]
        if not math.isfinite(w.f) or not math.isfinite(w.d) or not math.isfinite(w.bounce):
            return None
        start = count = 0
        if (source := other.source) is not None:
            if id(source) not in sources:
                sources[id(source)] = len(points), len(source["crown"])
                points.extend((source["x"] + x, source["row"] - y) for x, y in source["crown"])
            start, count = sources[id(source)]
            if not count:
                return None
        if other.rng is not None:
            stream = other.rng.bit_generator
            if type(stream) is not np.random.PCG64:
                return None
            # Peek without consuming anything on refusal or in shadow. Three uniforms per arc at most.
            state = stream.state
            if state["has_uint32"]:
                return None
            try:
                draws[i] = stream.random_raw(480)
            finally:
                stream.state = state
        kind = 0 if other.rng is None else 1 if other.half is None else 2
        first = int(2 * max(0, w.f))
        last = int(2 * min((cam.shape[1] - 1) / 2, w.f + w.d + w.bounce)) + 2
        rows.append(
            (
                first,
                last,
                w.f,
                w.d,
                *w.a,
                *w.b,
                w.top,
                *w.size,
                w.grow,
                w.glide,
                wide,
                kind,
                other.centre,
                other.half or 0,
                start,
                count,
                w.side,
            )
        )
    arrays = (rows, cam, [(a, b) for a, b, _ in walls], [box for _, _, box in walls], points)
    views = [v for a in arrays for v in _view(np.ascontiguousarray(a, np.float64), _F64)]
    out = np.empty(len(flights), np.int64)
    status = lib.rushes_tableau(*views, *_view(draws, ctypes.POINTER(ctypes.c_uint64)), *_view(out, _I64))
    if not _done(lib, "tableau", status) or np.any((out < 0) | (out > 160)):
        return None
    return out.tolist()
