"""Exact recording decisions. FFmpeg, model observations and NumPy FFTs stay outside the library."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator

import numpy as np

from . import _F32, _F64, _I64, _U8, _U32, _done, _view, library, mode, pick, text
from .exact import _listed


def sync_lags(signals: list[tuple[np.ndarray, np.ndarray] | None], radius: int) -> list[tuple] | None:
    if library() is None or not _listed(signals) or type(radius) is not int:
        return None
    lengths, samples = [], []
    for pair in signals:
        if pair is None:
            lengths.append(0)
            continue
        a, b = pair
        if a.ndim != 1 or a.shape != b.shape or a.dtype != np.float64 or b.dtype != np.float64 or not len(a):
            return None
        lengths.append(len(a))
        samples.extend(pair)
    raw = np.concatenate(samples) if samples else np.empty(0)
    got = text("sync_lags", json.dumps([radius, *lengths]).encode(), 80 * len(signals) + 8, samples=raw)
    return [tuple(row) for row in json.loads(got)] if got is not None else None


def analysis_role(rows: list[dict], diffs: np.ndarray, fps: float, known: dict[int, float]) -> tuple | None:
    from ..stages.analyze import PITCH_FRONTAL, YAW_FRONTAL, _window

    if library() is None or not _listed(rows) or diffs.ndim != 1 or diffs.dtype != np.float64 or type(fps) not in (int, float):
        return None
    if len(rows) > 1000000 or len(diffs) > 1000000:
        return None
    try:
        records = []
        for r in rows:
            if not r.get("boxes"):
                records.append((0.0, 0.0, -1.0, 0.0, 0.0, 2.0, 2.0))
                continue
            box = r["boxes"][0]
            if len(box) != 5 or box[2] < 0 or box[3] < 0:
                return None
            pose = [r.get(k) for k in ("yaw", "pitch")]
            if any(v is not None and abs(v) > 1 for v in pose):
                return None
            records.append((*box, *(2.0 if v is None else v for v in pose)))
        samples = np.concatenate((diffs, np.asarray(records, float).ravel()))
        doc = json.dumps([fps, _window(fps) // 2, len(diffs), list(known)], allow_nan=False).encode()
    except (ValueError, TypeError, KeyError, OverflowError, IndexError, AttributeError):
        return None
    if (got := text("analysis_role", doc, 256 + len(rows) * 180 + len(diffs) * 32, samples=samples)) is None:
        return None
    cuts, activity, faces = json.loads(got)
    track = []
    for r, face in zip(rows, faces, strict=True):
        box = score = yaw = pitch = None
        if face is not None:
            box = [round(float(x), 5) for x in face[:4]]
            score, yaw, pitch = [None if x is None else round(float(x), 4) for x in face[4:]]
        frontal = yaw is not None and pitch is not None and abs(yaw) <= YAW_FRONTAL and abs(pitch) <= PITCH_FRONTAL
        track.append(
            dict(
                t=r["t"],
                box=box,
                score=score,
                yaw=yaw,
                pitch=pitch,
                frontal=frontal,
                n=int(r.get("n", len(r.get("boxes") or []))),
            )
        )
    return cuts, [round(float(v), 5) for v in activity], track


def damage_scan(frames: np.ndarray, camera: bool) -> bool | None:
    from ..damage import MIN_EDGES

    lib = library()
    if (
        lib is None
        or frames.ndim != 3
        or frames.shape[1:] != (180, 32)
        or frames.dtype != np.uint8
        or not frames.flags.c_contiguous
    ):
        return None
    n = len(frames)
    black, edges = np.empty(n, bool), np.empty(n, np.uint32)
    status = lib.rushes_damage_scan(*_view(frames, _U8), *_view(black, _U8), *_view(edges, _U32), camera)
    if not _done(lib, "damage_scan", status):
        return None
    return bool((black[1:] & ~black[:-1]).any() or (camera and (edges[1:] >= 1.5 * edges[:-1] + MIN_EDGES).any()))


def proxy_light(frames: list[np.ndarray], boxes: list, table: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    lib = library()
    if (
        lib is None
        or not frames
        or len(boxes) != len(frames)
        or len(frames) > 1024
        or table.shape != (256, 256)
        or table.dtype != np.uint8
    ):
        return None
    if any(f.dtype != np.uint8 or f.ndim != 3 or f.shape[-1] != 3 or f.shape != frames[0].shape for f in frames):
        return None
    h, w = frames[0].shape[:2]
    if min(h, w) < 1 or max(h, w) > 4096 or h * w * len(frames) > 16777216:
        return None
    rects = []
    for box in boxes:
        if box is None:
            rects.append((0, 0, 0, 0))
        else:
            x, y, bw, bh = map(float, box)
            if not (0 <= x <= 1 and 0 <= y <= 1 and 0 <= bw <= 1 and 0 <= bh <= 1):
                return None
            rects.append((round(x * w), round(y * h), round((x + bw) * w), round((y + bh) * h)))
    luma = np.empty((len(frames), h, w), np.float32)
    stats = np.empty((len(frames), 10), np.float64)
    status = lib.rushes_proxy_light(
        *_view(np.stack(frames), _U8),
        *_view(np.array(rects, np.int64), _I64),
        *_view(np.ascontiguousarray(table), _U8),
        *_view(luma, _F32),
        *_view(stats, _F64),
        w,
        h,
    )
    return (luma, stats) if _done(lib, "proxy_light", status) else None


def light_batches(frames: Iterable[np.ndarray], boxes: dict) -> Iterator[tuple]:
    """Keep the scratch space bounded even when there are no faces for several minutes."""
    from itertools import islice

    from ..exposure import _luma
    from ..exposure_match import _light_python, _table

    if mode() == "off":
        for frame in frames:
            yield frame, _luma(frame), None
        return

    stream = iter(frames)
    start = 0
    while batch := list(islice(stream, 128)):
        rectangles = [boxes.get(start + i) for i in range(len(batch))]
        measured = pick(
            "proxy_light",
            lambda b=batch, r=rectangles: proxy_light(b, r, _table()),
            lambda b=batch, r=rectangles: _light_python(b, r),
            strict=True,
        )
        yield from zip(batch, *measured, strict=True)
        start += len(batch)
