"""Exact picture work on decoded planes.

Invariants:
- Corrections and ranges have Python's float32 bits. Test: tests/test_native_v2.py::test_v2_luma_edges_match_the_python_ranges
- Import functions directly so cache keys omit this adapter. Test: tests/test_native_v2.py::test_v2_picture_checks_are_independent
"""

from __future__ import annotations

import numpy as np

from . import _CODES, _F32, _U32, _done, _view, library


def edge_ranges(
    src: np.ndarray, alpha: np.ndarray, old: np.ndarray, black: float, white: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Corrected alpha and the two foreground bounds in band order, before the chroma resize."""
    from ..picture.bokeh import A_MAX, CLAMP_TOL, EDGE_LO, SUBJECT_ALPHA, SUBJECT_REACH, _band_crop

    lib = library()
    code = _CODES.get(src.dtype)
    if lib is None or code is None or old.dtype != src.dtype or alpha.dtype != np.float32 or alpha.ndim != 2:
        return None
    if not src.shape == old.shape == alpha.shape or not 0 < alpha.size <= 1 << 26 or max(alpha.shape) > 65536:
        return None
    if not 0 <= black < white <= np.iinfo(src.dtype).max:
        return None
    w = alpha.shape[1]
    k = max(1, w // 960)
    near, far = max(6, round(12 * w / 1920)), max(12, round(SUBJECT_REACH * w / 1920))

    def box(mask: np.ndarray, reach: int) -> list[int]:
        rows, cols = _band_crop(mask, reach, k)
        return [cols.start, rows.start, cols.stop, rows.stop, max(1, -(-reach // k))]

    band = (alpha >= EDGE_LO) & (alpha < 1.0)
    count = np.count_nonzero(band)
    if not count:
        return alpha, np.empty(0, np.float32), np.empty(0, np.float32)
    half = band & (alpha >= 0.5)
    first = box(half, near) + box(half, far) if half.any() else [0] * 10
    boxes = np.array(first + box(band, far), np.uint32)
    limits = np.array([black, white, CLAMP_TOL * (white - black), EDGE_LO, SUBJECT_ALPHA, A_MAX], np.float32)
    used = np.array(alpha, order="C")
    low, high = np.empty((2, count), np.float32)
    views = [v for p in (src, old) for v in _view(np.ascontiguousarray(p), code[1])]
    views += [v for p in (used, low, high) for v in _view(p, _F32)]
    call = getattr(lib, f"rushes_edge_{code[0]}")
    status = call(*views, *_view(boxes, _U32), *_view(limits, _F32), w, k)
    return (used, low, high) if _done(lib, "edge_ranges", status) else None
