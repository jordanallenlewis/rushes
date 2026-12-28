"""The master's frame size: the profile's ``render.width`` x ``render.height``, capped at the source's size.

A source smaller than the profile's frame in both directions (a 640x360 take under a 1920x1080 profile) reduces the
frame size while keeping its aspect. Cropping to that aspect can still enlarge the part kept. ``render.upscale = true``
keeps the profile's size.

The cap is applied to the profile when the run context is made (``Ctx``), so every stage, the QA resolution gate and
the cache keys see one size, and ``rushes explain`` names where it came from.
"""

from __future__ import annotations

import math
import subprocess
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
    the larger of the two side ratios, so no side of the frame drops below the source's. A capped size has both sides
    even and never exceeds the frame (an odd frame side caps at the even size below it, still at or above the
    source's side, which is smaller). An unknown or larger source keeps the frame as the profile gives it."""
    if src_w <= 0 or src_h <= 0 or width <= 0 or height <= 0:
        return width, height
    s = max(src_w / width, src_h / height)
    if s >= 1:
        return width, height
    h = _even_up(height * s)
    w = _even_up(h * width / height)
    return min(w, width - width % 2), min(h, height - height % 2)


def _display_size(path: Path) -> tuple[int, int]:
    st = path.stat()
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns)
    if key not in _SIZES:
        from .media import probe_media, video_stream  # noqa: PLC0415
        from .stages.ingest import _shown_size  # noqa: PLC0415 - turned the right way up, with square pixels

        _SIZES[key] = _shown_size(video_stream(probe_media(path)) or {})
    return _SIZES[key]


def source_size(ctx: Ctx) -> tuple[int, int] | None:
    """The main rush's display size (after rotation), chosen exactly as ingest chooses it; None when the take has no
    usable main rush, it cannot be probed, or (agent sessions, RUSHES_AGENT_GUARD=1) any of its media resolves outside
    the take: ingest then fails with the reason, and no file it would refuse is ever opened or probed here first."""
    from .contract import RushesError  # noqa: PLC0415
    from .stages.ingest import _outside, choose_rushes, media_files  # noqa: PLC0415

    try:
        take = Path(ctx.take)
        if not take.is_dir():
            return None
        files = media_files(take)
        if _outside(files, take):  # the same guard ingest applies first, applied before anything is chosen or probed
            return None
        main, _cam, _brolls = choose_rushes(ctx, files)
        w, h = _display_size(main)
    except (OSError, ValueError, KeyError, RushesError, subprocess.SubprocessError):
        return None
    return (int(w), int(h)) if w and h else None


def crop_notice(src: tuple[int, int], frame: tuple[int, int]) -> str | None:
    """Warn when filling the frame cuts away at least a quarter of the picture, before any camera moves."""
    sw, sh = src
    w, h = frame
    if min(sw, sh, w, h) <= 0:
        return None
    # Compare the widths at a common height. One axis fits exactly, so the other accounts for all the loss.
    source, target = sw * h, w * sh
    lost = abs(source - target) / max(source, target)
    if lost < 0.25:
        return None
    edges = "top and bottom" if source < target else "left and right"
    upright = " For an upright video, try --profile short-vertical." if sw < sh and w > h else ""
    return (
        f"This style crops about {lost:.0%} of the picture from the {edges} ({sw}x{sh} to {w}x{h}). "
        f"Use --set picture.fit=blur to keep the whole picture.{upright}"
    )


def crop_warning(ctx: Ctx) -> str | None:
    """Check the effective fit and frame, including this take's overrides and the source cap."""
    if ctx.p("picture.fit") != "crop" or not (src := source_size(ctx)):
        return None
    return crop_notice(src, (ctx.p("render.width"), ctx.p("render.height")))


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

    log(f"render: {w}x{h} for the {src[0]}x{src[1]} source (render.upscale = true keeps {width}x{height})")
    values = {**prof.values, "render.width": w, "render.height": h}
    source = {**prof.source, "render.width": SOURCE, "render.height": SOURCE}
    return Profile(prof.name, prof.path, values, source, list(prof.chain), dict(prof.platforms))
