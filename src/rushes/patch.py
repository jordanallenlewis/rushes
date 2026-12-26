"""Paint out a transient on-screen element from a clean frame (#483): a hover tooltip or a notification toast.

An edits.json ``redact`` box with ``"patch": true`` (a region and a source time span) is not blurred: the scan stage
looks for the nearest frame outside the span, ``STEP_S`` apart up to ``REACH_S`` away on either side (before first on
a tie), where that region is clean, and cuts the region out of it as a still (``work/patches/<key>.png``, the source
frame's pixels); the render lays that still over the region for the span (``rushes.redact.blur_filters``). A frame is
clean when, against every sampled frame of the span (its first, middle and last on the same grid), the region itself
changed (``INNER_DIFF`` of its pixels move by more than ``MOVE_STEP``: the element is not there) while the ring around
it did not (at most ``RING_MOVED`` of its pixels move). The patch is refused, and the box blurred as before, when the
area around the region moved between the span and every frame where the region is clean: a still patch would show a
seam. Deterministic; no model.

Invariants:
- A patch is never placed where the ring around its region moved. Test: tests/test_redact_patch.py::test_the_nearest_clean_frame_is_found_and_a_moved_surround_is_refused
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable
from pathlib import Path

import numpy as np

from . import hdr
from .util import put_in_place

STEP_S = 0.25  # candidate clean frames lie this far apart
REACH_S = 10.0  # and at most this far from the span
MOVE_STEP = 24  # a pixel whose luma changes by more than this has moved
INNER_DIFF = 0.05  # the region is clean (the element gone) when at least this share of it moved
RING_MOVED = 0.01  # the surround is still when at most this share of the ring around the region moved
RING = 0.5  # the ring is this share of the region's smaller side wide, at least RING_MIN_PX
RING_MIN_PX = 6


def _pixels(box: dict, w: int, h: int) -> tuple[int, int, int, int]:
    x0, y0 = int(math.floor(box["x"] * w)), int(math.floor(box["y"] * h))
    x1, y1 = int(math.ceil((box["x"] + box["w"]) * w)), int(math.ceil((box["y"] + box["h"]) * h))
    return max(0, x0), max(0, y0), min(w, x1), min(h, y1)


def _masks(box: dict, shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """The region and the ring around it, as boolean masks of a ``shape`` frame."""
    h, w = shape
    x0, y0, x1, y1 = _pixels(box, w, h)
    pad = max(RING_MIN_PX, round(RING * min(x1 - x0, y1 - y0)))
    inner = np.zeros(shape, bool)
    inner[y0:y1, x0:x1] = True
    ring = np.zeros(shape, bool)
    ring[max(0, y0 - pad) : min(h, y1 + pad), max(0, x0 - pad) : min(w, x1 + pad)] = True
    return inner, ring & ~inner


def _grid(t0: float, t1: float) -> list[float]:
    n = max(1, math.ceil((t1 - t0) / STEP_S - 1e-9))
    ts = [round(t0 + i * STEP_S, 3) for i in range(n)]
    return sorted({ts[0], ts[len(ts) // 2], ts[-1]})


def find_clean(gray_at: Callable[[float], np.ndarray | None], box: dict, t0: float, t1: float, lo: float, hi: float) -> dict:
    """The nearest clean frame for ``box`` (normalised ``x, y, w, h``) over the span ``[t0, t1)`` (seconds, the times
    ``gray_at`` takes; it gives a gray frame or None), looking within ``[lo, hi)``: ``{ok, src_t, reason}``, or
    ``{ok: False, reason}`` when no frame is clean or the surround moved against every one that is."""
    span = [g for g in (gray_at(t) for t in _grid(t0, t1)) if g is not None]
    if not span:
        return {"ok": False, "reason": "the span could not be read"}
    inner, ring = _masks(box, span[0].shape)
    if not ring.any():
        return {"ok": False, "reason": "the region fills the frame: no surround to match"}
    moved_seen = None
    n = int(REACH_S / STEP_S + 1e-9)
    for k in range(1, n + 1):
        for c in (round(t0 - k * STEP_S, 3), round(t1 + k * STEP_S, 3)):  # the frame at t1 may still show it fading
            if not lo - 1e-9 <= c < hi:
                continue
            g = gray_at(c)
            if g is None or g.shape != span[0].shape:
                continue
            diffs = [np.abs(g.astype(np.int16) - s.astype(np.int16)) > MOVE_STEP for s in span]
            gone = all(float(d[inner].mean()) >= INNER_DIFF for d in diffs)
            still = all(float(d[ring].mean()) <= RING_MOVED for d in diffs)
            if gone and still:
                return {"ok": True, "src_t": c, "reason": f"clean frame at {c:.2f} s: the region differs, its surround matches"}
            if gone and moved_seen is None:
                worst = max(float(d[ring].mean()) for d in diffs)
                moved_seen = f"the area around it moved ({worst:.0%} of the ring changed against the clean frame at {c:.2f} s)"
    if moved_seen:
        return {"ok": False, "reason": f"{moved_seen}: a still patch would show a seam"}
    return {"ok": False, "reason": f"no frame within {REACH_S:g} s shows the region without the element"}


def patch_file(work: Path, path: str, src_t: float, box: dict, size: tuple[int, int]) -> Path:
    """Where the still for a patch goes: named by its source, time, box and frame size, so a change re-cuts it."""
    key = hashlib.sha256(repr((str(path), round(src_t, 3), sorted(box.items()), tuple(size))).encode()).hexdigest()[:16]
    return work / "patches" / f"{key}.png"


def extract(path: str, file_t: float, box: dict, size: tuple[int, int], dst: Path) -> None:
    """Cut the region ``box`` of the frame at file time ``file_t`` out of ``path`` as a PNG at ``dst``, on the same
    pixel box the render places it on (``rushes.redact.pixel_box`` of the decoded ``size``)."""
    from .redact import pixel_box  # noqa: PLC0415
    from .util import run  # noqa: PLC0415

    x, y, w, h = pixel_box(box, *size)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".tmp.png")
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            f"{max(0.0, file_t):.6f}",
            "-i",
            path,
            "-map",
            "0:v:0",
            "-frames:v",
            "1",
            "-vf",
            f"crop={w}:{h}:{x}:{y}{hdr.then(path)}",
            str(tmp),
        ]
    )
    put_in_place(tmp, dst)
