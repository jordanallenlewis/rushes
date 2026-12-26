"""The caption safe band: one fixed strip of the frame that belongs to the burned captions for the whole video.

Captions never move. With ``captions.place = "band"`` (the default) every cue sits on the same baseline
(``captions.position``, clamped above a vertical platform's bottom UI), and the band is the box the longest possible
cue can draw there: ``captions.lines`` rows of ``captions.max_chars`` characters at ``captions.size``, with the
largest outline, shadow, halo or box padding the caption styles draw (``captions_place.cue_box``), centred. In
emphasis mode the band is the emphasis card's one boxed line (up to ``EMPHASIS_CHARS`` characters) at
``captions.emphasis_position``. With the shipped keys the band
covers about 0.80-0.90 of the frame height, inside title-safe.

No other element may enter the band: lower thirds, link, chapter and end cards, stat callouts, the chapter strip, the
box-style camera card, source cards. Each owner asks `clear_of` for a box clear of it: kept when it misses the band, else slid
beside it, else lifted to sit just above it, else (where the owner allows) shrunk into the room above it; with no
room it is left out with the reason. Every move is a ``decided`` event of the owning stage (`moved`). qa gate
``caption_band`` checks the result: one caption baseline for every cue and no overlay box in the band while a
caption shows. A camera cut-out is the exception: it stays on the bottom edge and the actual cue boxes keep clear of
its visible crop.

``place = "auto"`` keeps the older per-cue avoidance (captions lift over faces and overlays; no band is reserved) and
``place = "off"`` a fixed baseline without a band. Captions that are not burned in (``captions.burn = false``,
``captions.mode = "off"``, the captions stage skipped) reserve nothing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .captions_place import cue_box

if TYPE_CHECKING:
    from .pipeline import Ctx

GAP = 0.012  # clearance kept between the band and an element placed beside or above it, a share of the frame
EPS = 1e-9
TIMED_APART = frozenset({"graphics", "cards"})  # owners an emphasis card is timed around (``emphasis_overlays``)
EMPHASIS_CHARS = 28  # the widest emphasis card the band holds (two or three words)
# Profile keys the band depends on: a stage that keeps clear of it lists these in ``@stage(reads=...)``.
_CAPTION_KEYS = "mode burn place position size lines max_chars bold outline shadow halo_above box emphasis_position emphasis_size emphasis_overlays"
KEYS = (*(f"captions.{k}" for k in _CAPTION_KEYS.split()), "platforms", "stages.skip")

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Band:
    """The reserved strip, normalised ``(x, y, w, h)`` of the frame, and the one caption baseline inside it."""

    x: float
    y: float
    w: float
    h: float
    baseline: float

    @property
    def box(self) -> Box:
        return (self.x, self.y, self.w, self.h)

    def hits(self, box: Box) -> bool:
        """True when ``box`` overlaps the band by more than a hair (touching edges do not count)."""
        x, y, w, h = (float(v) for v in box)
        return min(x + w, self.x + self.w) - max(x, self.x) > EPS and min(y + h, self.y + self.h) - max(y, self.y) > EPS

    def as_dict(self) -> dict:
        return {k: round(getattr(self, k), 6) for k in ("x", "y", "w", "h", "baseline")}

    @classmethod
    def from_dict(cls, d: dict) -> Band:
        return cls(*(float(d[k]) for k in ("x", "y", "w", "h", "baseline")))


def vertical_limit(platforms: list[dict], W: int, H: int) -> float | None:
    """The lowest caption baseline a vertical master allows: above every platform's bottom UI band
    (``safe_bottom_px``, stated at 1080x1920). None on a landscape master or without such a platform."""
    if H <= W:
        return None
    limits = [1 - float(p["safe_bottom_px"]) / 1920 for p in platforms if p.get("safe_bottom_px")]
    return min(limits) if limits else None


def emphasis_cfg(C: dict, H: int) -> dict:
    """The emphasis card's caption config: a bold boxed line at ``emphasis_position`` (a lower third, never lower
    than 0.86 by default), ``emphasis_size`` (by default 1.35 x ``size``, at least 0.065 and 22 px)."""
    baseline = float(C.get("emphasis_position", min(float(C.get("position", 0.915)), 0.86)))
    size = max(22 / H, 0.065, float(C.get("emphasis_size", max(0.065, float(C.get("size", 0.05)) * 1.35))))
    return C | {
        "size": size,
        "bold": True,
        "box": 1.0,
        "outline": 0.20,
        "shadow": 0.0,
        "position": baseline,
        "candidates": [x for x in (baseline, 0.78, 0.70) if 0.66 <= x <= 0.88],
    }


def band_for(C: dict, W: int, H: int) -> Band:
    """The band of a resolved caption config ``C`` (``position`` already clamped, emphasis already applied): the box of
    the widest cue (``lines`` rows of ``max_chars`` characters) on the baseline."""
    lines = max(1, int(C.get("lines", 1)))
    widest = {"lines": ["M" * max(1, int(C.get("max_chars", 32)))] * lines}
    x, y, w, h = cue_box(widest, float(C["position"]), C, W, H)
    return Band(x, y, w, h, float(C["position"]))


def resolve(C: dict, platforms: list[dict], W: int, H: int) -> dict:
    """``C`` with the baseline clamped above a vertical platform's UI, and the emphasis card's config in emphasis mode."""
    C = dict(C)
    if (limit := vertical_limit(platforms, W, H)) is not None:
        C["position"] = min(float(C["position"]), limit)
    if str(C.get("mode", "running")) != "emphasis":
        return C
    # an emphasis card is one boxed line of two or three words: its band is that line, not running-caption rows
    return emphasis_cfg(C, H) | {"lines": 1, "max_chars": min(int(C.get("max_chars", 32)), EMPHASIS_CHARS)}


def reserved(ctx: Ctx, owner: str | None = None) -> Band | None:
    """The band this run reserves for ``owner`` (`band_of`)."""
    return band_of(ctx.profile, int(ctx.p("render.width")), int(ctx.p("render.height")), owner)


def band_of(profile: Any, W: int, H: int, owner: str | None = None) -> Band | None:
    """The band a profile reserves on a frame of ``W`` x ``H`` for ``owner`` (a stage name), or None: captions not burned, off, skipped, ``place``
    other than ``band``, or no caption layout in the profile at all (``captions.position`` / ``captions.size`` unset).
    In emphasis mode with ``captions.emphasis_overlays = false`` an emphasis card never shows while a graphics or
    source card does (the captions stage picks its moments around them), so those two owners reserve nothing: the band
    only has to be clear while a caption is on screen."""
    C = profile.section("captions")
    if C.get("position") is None or C.get("size") is None:
        return None
    emphasis = str(C.get("mode", "running")) == "emphasis"
    if emphasis and owner in TIMED_APART and not C.get("emphasis_overlays", False):
        return None
    if str(C.get("place", "band")) != "band" or str(C.get("mode", "running")) == "off" or C.get("burn", True) is False:
        return None
    if "captions" in (profile.get("stages.skip") or []):
        return None
    return band_for(resolve(C, list(getattr(profile, "platforms", {}).values()), W, H), W, H)


def clear_of(
    box: Box,
    band: Band | None,
    *,
    top: float = 0.0,
    left: float = 0.0,
    right: float = 1.0,
    shrink: bool = False,
    min_scale: float = 0.5,
    gap: float = GAP,
) -> tuple[Box | None, str | None]:
    """``(box, how)``: ``box`` moved clear of ``band``. ``how`` is None (it missed the band; unchanged), ``"side"`` (slid
    sideways, same height, to the nearer side of the band inside ``left``..``right``), ``"lift"`` (same x, its bottom
    ``gap`` above the band, its top not above ``top``), ``"shrink"`` (when allowed: scaled about its centre into the
    room between ``top`` and the band, at least ``min_scale``) or ``"no room"`` (then the box is None)."""
    if band is None or not band.hits(box):
        return box, None
    x, y, w, h = (float(v) for v in box)
    sides = []
    if band.x - gap - w >= left - EPS:
        sides.append(band.x - gap - w)
    if band.x + band.w + gap + w <= right + EPS:
        sides.append(band.x + band.w + gap)
    if sides:
        return (min(sides, key=lambda v: abs(v - x)), y, w, h), "side"
    floor = band.y - gap
    if floor - h >= top - EPS:
        return (x, floor - h, w, h), "lift"
    room = floor - top
    if shrink and room > 0 and room / h >= min_scale:
        s = room / h
        nw = w * s
        nx = min(max(x + (w - nw) / 2, left), right - nw)
        return (nx, top, nw, room), "shrink"
    return None, "no room"


def lift_px(
    x: int, y: int, w: int, h: int, W: int, H: int, band: Band | None, pad: int = 0, top: int = 0
) -> tuple[int, str | None]:
    """Pixel form for an element whose registered box is its picture grown by ``pad`` px on every side (a camera
    card's shadow room): ``(y, how)`` with ``y`` the picture's new top (even, moved up) when the grown box enters the
    band, ``how`` ``"lift"``; ``(y, None)`` when it is clear; ``(y, "no room")`` when lifting would cross ``top``. It
    only lifts: a camera card keeps its corner's side and its size."""
    if band is None:
        return y, None
    grown = ((x - pad) / W, (y - pad) / H, (w + 2 * pad) / W, (h + 2 * pad) / H)
    if not band.hits(grown):
        return y, None
    ny = (math.floor((band.y - GAP) * H) - pad - h) // 2 * 2
    if ny - pad < top:
        return y, "no room"
    return ny, "lift"


def moved(ctx: Ctx, what: str, how: str, before: Any, after: Any, band: Band | None) -> None:
    """The ``decided`` event of a placement the band changed: ``what`` moved (``how``) from ``before`` to ``after``."""
    if band is None:
        return
    verb = {
        "side": "slid beside",
        "lift": "lifted above",
        "shrink": "shrunk above",
        "scale": "scaled beside",
        "no room": "left out: no room above",
    }
    ctx.events.decided(
        f"{what}: {verb.get(how, how)} the caption band",
        f"the captions keep one fixed position for the whole video (band y {band.y:.3f}-{band.y + band.h:.3f}); "
        f"nothing else may enter it, so the {what} moved instead of the captions",
        chosen=_plain(after),
        rejected=[_plain(before)],
        criteria=["caption band reserved", "captions never move"],
    )


def _plain(v: Any) -> Any:
    if isinstance(v, tuple | list):
        return [round(float(x), 6) if isinstance(x, float) else x for x in v]
    return v
