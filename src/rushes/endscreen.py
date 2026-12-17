"""YouTube end-screen geometry: where the creator's end-screen elements go, so a design can leave them clear (#273).

The YouTube Data API cannot place end-screen elements, so the creator adds them in YouTube Studio. A designed end
screen must keep those areas free of text and faces. ``slots(layout, width, height)`` returns the element rectangles in
pixels for a frame of ``width x height``; ``free_band(...)`` is the area above them for a sign-off line.

The rectangles follow YouTube Studio's end-screen templates on a 16:9 frame: a video (or playlist) element is a 16:9
box about 40 % of the frame wide, the subscribe element is a circle about 20 % of the frame high, both centred on the
frame's middle band. They are a safe envelope (slightly larger than the elements), not an exact copy of Studio's pixels.
"""

from __future__ import annotations

from dataclasses import dataclass

LAYOUTS = ("video+subscribe", "2videos+subscribe")
MIN_VIDEO_S = 25.0  # YouTube allows end screens only on videos at least this long
MIN_S, MAX_S = 5.0, 20.0  # an end screen lasts 5-20 s
MARGIN = 0.02  # each slot's safety margin around the element, a share of the frame height


@dataclass(frozen=True)
class Slot:
    kind: str  # "video" | "subscribe"
    x: float
    y: float
    w: float
    h: float

    def box(self) -> tuple[float, float, float, float]:
        return (self.x, self.y, self.x + self.w, self.y + self.h)


def slots(layout: str, width: int, height: int) -> list[Slot]:
    """End-screen element rectangles (with a 2 % margin) for ``layout`` on a ``width x height`` frame."""
    if layout not in LAYOUTS:
        raise ValueError(f"end-screen layout must be one of {LAYOUTS}, got {layout!r}")
    W, H = float(width), float(height)
    m = MARGIN * H
    vw = 0.40 * W
    vh = vw * 9 / 16
    sub = 0.20 * H
    out: list[Slot] = []
    if layout == "video+subscribe":
        cy = 0.52 * H
        out.append(Slot("video", 0.54 * W - m, cy - vh / 2 - m, vw + 2 * m, vh + 2 * m))
        out.append(Slot("subscribe", 0.26 * W - sub / 2 - m, cy - sub / 2 - m, sub + 2 * m, sub + 2 * m))
    else:
        vw2 = 0.34 * W
        vh2 = vw2 * 9 / 16
        cy = 0.50 * H
        out.append(Slot("video", 0.06 * W - m, cy - vh2 / 2 - m, vw2 + 2 * m, vh2 + 2 * m))
        out.append(Slot("video", 0.60 * W - m, cy - vh2 / 2 - m, vw2 + 2 * m, vh2 + 2 * m))
        out.append(Slot("subscribe", 0.50 * W - sub / 2 - m, 0.78 * H - sub / 2 - m, sub + 2 * m, sub + 2 * m))
    return out


def free_band(layout: str, width: int, height: int) -> tuple[float, float, float, float]:
    """``(x0, y0, x1, y1)``: the full-width band above every slot, with a title-safe margin of 5 %."""
    top = min(s.y for s in slots(layout, width, height))
    return (0.05 * width, 0.05 * height, 0.95 * width, max(0.05 * height, top - 0.02 * height))


def overlaps(box: tuple[float, float, float, float], layout: str, width: int, height: int) -> bool:
    """Whether ``box`` (x0, y0, x1, y1) touches any end-screen slot."""
    x0, y0, x1, y1 = box
    for s in slots(layout, width, height):
        a0, b0, a1, b1 = s.box()
        if x0 < a1 and a0 < x1 and y0 < b1 and b0 < y1:
            return True
    return False
