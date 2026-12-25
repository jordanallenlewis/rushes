"""The brand mark on the delivered video (``render.watermark``, opt-in): an image in one corner of the picture.

`from_ctx` reads the profile: ``render.watermark_image`` (empty = ``brand_values.logo``), ``watermark_corner``,
``watermark_size`` (the mark's width as a share of the frame's short side, so a portrait frame gets the same mark as a
landscape one), ``watermark_opacity``, ``watermark_start`` / ``watermark_end`` (seconds of the delivered video; end 0 = to
the end). `chain` is the filter that draws it; the render puts it after the captions and before the edge fades, in
the one delivery encode (window path) or the single-pass graph (fast path), so it fades with the picture and costs no
extra pass. The mark never sits on an intro or outro sting (`skip_ranges`): a sting carries its own branding.

Invariants:
- Draw the mark only in its corner and only while it is on, never over a sting. Test: tests/test_watermark.py::test_the_delivery_encode_draws_the_mark_in_its_corner_only_while_it_is_on
- A watermark asked for without an image fails the render with a fix, never silently. Test: tests/test_watermark.py::test_the_watermark_is_opt_in_and_falls_back_to_the_brand_logo
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..pipeline import StageFailed
from ..util import any_of
from ..util import out as said_by
from .compose import _esc

if TYPE_CHECKING:
    from ..pipeline import Ctx

CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
MARGIN = 0.035  # distance from the frame edges, as a share of the short side (inside the action-safe area)


@dataclass(frozen=True)
class Mark:
    image: Path
    corner: str = "top-right"
    size: float = 0.1
    opacity: float = 0.8
    start: float = 0.0
    end: float = 0.0  # 0: to the end


def from_ctx(ctx: Ctx) -> Mark | None:
    """The configured mark, or None when ``render.watermark`` is off. Asked for with no image, or a missing one: the
    render fails with the fix."""
    if not ctx.p("render.watermark", False):
        return None
    img = str(ctx.p("render.watermark_image", "") or "") or str(ctx.p("brand_values.logo", "") or "")
    if not img:
        raise StageFailed(
            "render.watermark is on but there is no watermark image",
            fix="set render.watermark_image, or logo in the brand file, or render.watermark = false",
            detail="Choose the image to show in the corner of the video.",
        )
    path = Path(img).expanduser()
    if not path.is_file():
        raise StageFailed(
            f"watermark image not found: {path}",
            fix="fix render.watermark_image (or the brand logo), or set render.watermark = false",
            detail="Check that the watermark image is still available.",
        )
    return Mark(
        path,
        str(ctx.p("render.watermark_corner", "top-right")),
        float(ctx.p("render.watermark_size", 0.1)),
        float(ctx.p("render.watermark_opacity", 0.8)),
        float(ctx.p("render.watermark_start", 0.0)),
        float(ctx.p("render.watermark_end", 0.0)),
    )


def moves(mark: Mark) -> bool:
    """Whether the image holds more than one picture (an animated GIF)."""
    look = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#2", "-show_entries", "packet=size"]
    return len(said_by([*look, "-of", "csv=p=0", mark.image]).split()) != 1


def skip_ranges(parts: list[tuple[Path, int]], stings: list[Path], fps: float) -> list[tuple[float, float]]:
    """Seconds of the delivered video the sting parts (``stings``, among the joined ``parts``) take up."""
    out, at = [], 0
    for path, n in parts:
        if path in stings:
            out.append((at / fps, (at + n) / fps))
        at += n
    return out


def chain(mark: Mark, W: int, H: int, skip: list[tuple[float, float]] | None = None, clock: float = 0.0) -> str:
    """A filter graph fragment from the pad ``[wm_in]`` to ``[wm_out]`` that lays ``mark`` over a ``W`` x ``H``
    picture, on between ``mark.start`` and ``mark.end`` (seconds of the picture's timestamps) outside ``skip``.
    ``clock``: the time of the first picture, when it is not 0. The mark starts there too: beside an older one ffmpeg
    decides for the first picture whether the mark is on as if it were at 0."""
    short = min(W, H)
    w = max(2, round(mark.size * short))
    m = round(MARGIN * short)
    x = f"W-w-{m}" if mark.corner.endswith("right") else str(m)
    y = f"H-h-{m}" if mark.corner.startswith("bottom") else str(m)
    on = [f"gte(t,{mark.start:.6f})"] + ([f"lt(t,{mark.end:.6f})"] if mark.end > 0 else [])
    if skip:
        on.append(f"not({any_of([f'between(t,{a:.6f},{b - 1e-6:.6f})' for a, b in skip])})")
    late = f",setpts={clock:.6f}/TB" if clock else ""
    alpha = f",colorchannelmixer=aa={mark.opacity:.4f}" if mark.opacity < 1 else ""
    return (
        f"movie='{_esc(mark.image)}',format=rgba{late},scale={w}:-1:flags=lanczos{alpha}[wm_img];"
        f"[wm_in][wm_img]overlay=x={x}:y={y}:format=auto:enable='{'*'.join(on)}'[wm_out]"
    )
