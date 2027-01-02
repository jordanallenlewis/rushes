"""Exact thumbnail operations on decoded frames. No model, file or renderer dependencies."""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache

import numpy as np

from . import _F32, _F64, _I64, _U8, _done, _view, library, mode


@lru_cache(maxsize=4)
def _flat_sum(buffer: int) -> bool:
    """Some NumPy versions reduce contiguous data in buffer-sized chunks.
    Those versions give one here. Reducing the right half first loses the one and gives zero.
    """
    if buffer != 8192:
        return False
    sample = np.zeros(4 * buffer, np.float32)
    sample[0], sample[2 * buffer], sample[3 * buffer] = 2**25, -(2**25), 1.0
    return bool(sample.sum() == 0)


def can_measure(h: int, w: int, n: int) -> bool:
    return (
        3 <= h <= 4096
        and 3 <= w <= 4096
        and h * w * n <= 500_000_000
        and (h * w <= np.getbufsize() or _flat_sum(np.getbufsize()))
    )


def measure(frames: np.ndarray) -> np.ndarray | None:
    lib = library()
    if lib is None or frames.dtype != np.float32 or frames.ndim != 3 or frames.size > 500_000_000:
        return None
    n, h, w = frames.shape
    if not can_measure(h, w, n):
        return None
    out = np.empty((n, 4))
    status = lib.rushes_thumb_measure(*_view(np.ascontiguousarray(frames), _F32), w, h, *_view(out, _F64))
    return out if _done(lib, "thumb_measure", status) else None


def estimates(f: np.ndarray, inner: np.ndarray, y: np.ndarray, x: np.ndarray) -> np.ndarray | None:
    from scipy import ndimage as ndi

    lib = library()
    if (
        lib is None
        or inner.ndim != 2
        or inner.size > 900_000
        or f.shape != (*inner.shape, 3)
        or f.dtype != np.float32
        or inner.dtype != bool
    ):
        return None
    if x.ndim != 1 or y.shape != x.shape or len(x) > inner.size or x.dtype != np.int64 or y.dtype != np.int64:
        return None
    h, w = inner.shape
    if np.any((x < 0) | (x >= w) | (y < 0) | (y >= h)):
        return None
    src = np.empty((h, w, 4), np.float32)
    src[..., 3] = inner
    np.multiply(f, inner[..., None], out=src[..., :3])
    edge = y * w + x
    # The impulse gives exactly the weights used by the installed SciPy.
    taps = []
    for sigma in (24, 10, 3):
        impulse = np.zeros(8 * sigma + 1)
        impulse[4 * sigma] = 1
        taps.extend(ndi.gaussian_filter1d(impulse, sigma)[: 4 * sigma + 1])
    out = np.empty((3, len(y), 4), np.float32)
    status = lib.rushes_thumb_estimates(*_view(src, _F32), w, *_view(edge, _I64), *_view(np.array(taps), _F64), *_view(out, _F32))
    return out if _done(lib, "thumb_estimates", status) else None


def _canvas(name: str, rgb: np.ndarray, *planes: np.ndarray) -> np.ndarray | None:
    lib = library()
    if lib is None or rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.size > 3 * 67_108_864:
        return None
    if any(a.dtype != np.float32 for a in (rgb, *planes)):
        return None
    out = np.empty(rgb.shape, np.float32)
    views = [v for a in (rgb, *planes, out) for v in _view(np.ascontiguousarray(a), _F32)]
    status = getattr(lib, "rushes_" + name)(*views)
    return out if _done(lib, name, status) else None


def light(
    rgb: np.ndarray,
    head: np.ndarray,
    hot: np.ndarray,
    cool: np.ndarray,
    bounce: np.ndarray,
    wrap: np.ndarray,
    background: np.ndarray,
    band: np.ndarray,
    params: np.ndarray,
) -> np.ndarray | None:
    if any(a.shape != rgb.shape[:2] for a in (head, hot, cool)):
        return None
    if any(a.size and a.shape != head.shape for a in (bounce, wrap, band)) or (background.size and background.shape != rgb.shape):
        return None
    return _canvas("thumb_light", rgb, head, hot, cool, bounce, wrap, background, band, params)


def grade(lab: np.ndarray, face: np.ndarray, weight: np.ndarray, params: np.ndarray) -> np.ndarray | None:
    if face.shape != lab.shape[:2] or weight.shape != face.shape:
        return None
    return _canvas("thumb_grade", lab, face, weight, params)


def over(plate: np.ndarray, rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray | None:
    if plate.shape != rgb.shape or alpha.shape != rgb.shape[:2]:
        return None
    return _canvas("thumb_over", plate, rgb, alpha)


def active() -> bool:
    return mode() != "off"


def pool(
    times: list[float],
    metrics: np.ndarray,
    shots: list[float],
    sentences: list[float] | None,
    present: list[int],
    paused: Callable[[float], bool],
    limit: int,
) -> tuple[list[int], list[int]] | None:
    from ..thumbs.pick import MIN_GAP_S, PAUSE_BONUS

    lib = library()
    n = len(times)
    if lib is None or not 0 < n <= 200000 or metrics.shape != (n, 4) or metrics.dtype != np.float64 or len(present) != n:
        return None
    if type(limit) is not int or not 0 < limit <= 4096 or n * limit > 50_000_000:
        return None
    rows = np.empty((n, 5))
    rows[:, 0] = times
    rows[:, 1] = np.searchsorted(shots, rows[:, 0], side="right")
    if sentences is None:
        rows[:, 2] = present
    elif any(b < a for a, b in zip(sentences, sentences[1:])):
        # Overlapping transcript segments can put sentence ends out of order. Match scalar searchsorted.
        from bisect import bisect_right

        rows[:, 2] = [bisect_right(sentences, t) for t in times]
    else:
        rows[:, 2] = np.searchsorted(sentences, rows[:, 0], side="right")
    # Scalar log1p is part of the score and is supplied by the same NumPy as the reference.
    rows[:, 3] = [np.log1p(float(sharp)) for sharp in metrics[:, 3]]
    rows[:, 4] = [PAUSE_BONUS if paused(t) else 1.0 for t in times]
    out = np.empty(n + 1, np.int64)
    status = lib.rushes_thumb_pool(
        *_view(np.ascontiguousarray(metrics), _F64), *_view(rows, _F64), limit, MIN_GAP_S, *_view(out, _I64)
    )
    if not _done(lib, "thumb_pool", status):
        return None
    split = 1 + int(out[0])
    return out[1:split].tolist(), out[split:].tolist()


def plate(rgb: np.ndarray, masks: list[np.ndarray], params: np.ndarray) -> np.ndarray | None:
    if not 1 <= len(masks) <= 3 or any(m.shape != rgb.shape[:2] for m in masks):
        return None
    empty = np.empty(0, np.float32)
    return _canvas("thumb_plate", rgb, *masks, *([empty] * (3 - len(masks))), params)


def glyphs(canvas: np.ndarray, layers: list[tuple[tuple[int, int, int, int], np.ndarray]]) -> np.ndarray | None:
    lib = library()
    if (
        lib is None
        or canvas.ndim != 3
        or canvas.shape[2] != 3
        or canvas.dtype != np.float32
        or canvas.size > 3 * 67_108_864
        or not 1 <= len(layers) <= 64
    ):
        return None
    boxes = []
    planes = []
    h, w = canvas.shape[:2]
    for (x, y, right, bottom), rgb in layers:
        if not (0 <= x < right <= w and 0 <= y < bottom <= h) or rgb.shape != (bottom - y, right - x, 4) or rgb.dtype != np.uint8:
            return None
        boxes.append((x, y, right, bottom))
        planes.append(rgb.ravel())
    rgba = planes[0] if len(planes) == 1 else np.concatenate(planes)
    out = canvas.copy()
    status = lib.rushes_thumb_glyphs(*_view(out, _F32), w, *_view(np.array(boxes, np.int64), _I64), *_view(rgba, _U8))
    return out if _done(lib, "thumb_glyphs", status) else None
