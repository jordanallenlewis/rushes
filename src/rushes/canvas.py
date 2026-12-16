"""The master's frame size: the profile's ``render.width`` x ``render.height``, capped at the source's size.

A source smaller than the profile's frame in both directions (a 640x360 take under a 1920x1080 profile) is rendered at
the largest size that does not enlarge it: same aspect as the profile's frame, no side smaller than the source's
matching side. Upscaling adds encode time and file size, not detail. ``render.upscale = true`` keeps the profile's size.

The cap is applied to the profile when the run context is made (``Ctx``), so every stage, the QA resolution gate and
the cache keys see one size, and ``rushes explain`` names where it came from.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING

from .util import log

if TYPE_CHECKING:
    from .pipeline import Ctx
    from .profiles import Profile

SOURCE = "source size (render.upscale = false)"
_SIZES: dict[tuple[str, int, int], tuple[int, int]] = {}  # (path, size, mtime_ns) -> display size; probed once


def _even_up(v: float) -> int:
    """The even number at or above ``v`` (a hair of float error does not round a whole size up)."""
    return max(2, math.ceil(v / 2 - 1e-6) * 2)


def capped_size(width: int, height: int, src_w: int, src_h: int) -> tuple[int, int]:
    """``width x height``, scaled down when the source ``src_w x src_h`` is smaller in both directions: the scale is
    the larger of the two side ratios, so no side of the frame drops below the source's. Both sides even. An unknown
    or larger source keeps the frame."""
    if src_w <= 0 or src_h <= 0 or width <= 0 or height <= 0:
        return width, height
    s = max(src_w / width, src_h / height)
    if s >= 1:
        return width, height
    h = _even_up(height * s)
    w = _even_up(h * width / height)
    return min(w, width), min(h, height)


def _display_size(path: Path) -> tuple[int, int]:
    st = path.stat()
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns)
    if key not in _SIZES:
        from .engines.face import display_size  # noqa: PLC0415 - ffprobe; rotation-aware

        _SIZES[key] = display_size(path)
    return _SIZES[key]


def source_size(ctx: Ctx) -> tuple[int, int] | None:
    """The main rush's display size (after rotation), chosen exactly as ingest chooses it; None when the take has no
    usable main rush or it cannot be probed (ingest then fails with the reason)."""
    from .contract import RushesError  # noqa: PLC0415
    from .stages.ingest import choose_rushes, media_files  # noqa: PLC0415

    try:
        if not Path(ctx.take).is_dir():
            return None
        main, _cam, _brolls = choose_rushes(ctx, media_files(Path(ctx.take)))
        w, h = _display_size(main)
    except (OSError, ValueError, KeyError, RushesError):
        return None
    return (int(w), int(h)) if w and h else None


def with_source_cap(ctx: Ctx) -> Profile:
    """``ctx.profile`` with ``render.width``/``render.height`` capped at the main rush's size (``capped_size``), unless
    ``render.upscale`` is true. Returns the profile unchanged when nothing is capped."""
    prof = ctx.profile
    if bool(prof.get("render.upscale", False)):
        return prof
    try:
        width, height = int(prof.get("render.width")), int(prof.get("render.height"))
    except (TypeError, ValueError):
        return prof
    src = source_size(ctx)
    if src is None:
        return prof
    w, h = capped_size(width, height, *src)
    if (w, h) == (width, height):
        return prof
    from .profiles import Profile  # noqa: PLC0415

    log(f"render: {w}x{h} for the {src[0]}x{src[1]} source (not upscaled to {width}x{height}; render.upscale = true keeps it)")
    values = {**prof.values, "render.width": w, "render.height": h}
    source = {**prof.source, "render.width": SOURCE, "render.height": SOURCE}
    return Profile(prof.name, prof.path, values, source, list(prof.chain), dict(prof.platforms))
