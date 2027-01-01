"""All the reference video's resized previews, in time order."""

from __future__ import annotations

import numpy as np

from . import _I64, _U8, _done, _view, library


def colours(pics: np.ndarray) -> list[tuple[float, float, float] | None] | None:
    from ..look.picture import DRAWN

    lib = library()
    if (
        lib is None
        or DRAWN != 0.62
        or pics.dtype != np.uint8
        or pics.ndim != 4
        or pics.shape[1:] != (54, 96, 3)
        or len(pics) > 4096
    ):
        return None
    out = np.empty((len(pics), 3), np.int64)
    status = lib.rushes_reference_colours(*_view(np.ascontiguousarray(pics), _U8), *_view(out, _I64))
    if not _done(lib, "reference_colours", status):
        return None
    return [None if r < 0 else (r / 2, g / 2, b / 2) for r, g, b in out.tolist()]
