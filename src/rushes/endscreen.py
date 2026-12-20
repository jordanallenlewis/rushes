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


# ------------------------------------------------------------------------------------------------- the sign-off text
SIGNOFF_TITLE_PX, SIGNOFF_SUB_PX = 64.0, 34.0  # the template's font sizes at 1080 lines (end-screen/clean index.html)
SIGNOFF_TITLE_LH, SIGNOFF_SUB_LH = 1.12, 1.3
SIGNOFF_RULE_PX, SIGNOFF_GAP_PX = 5.0 + 22.0, 14.0  # the accent rule with its margin; the gap above the subtitle
SIGNOFF_MAX_LINES = 2  # the title and the subtitle each wrap to at most this many lines
SIGNOFF_STEPS = (1.0, 0.95, 0.9)  # the font steps tried, largest first; smaller text is not legible on a phone
SIGNOFF_WIDTH_SAFETY = 0.98  # the share of the band's width a line may use (the browser wraps a little differently)


def _wrap_lines(text: str, font, width: float) -> tuple[int, bool]:
    """``(lines, fits)``: greedy line count of ``text`` in ``width`` px; ``fits`` False when one word is wider than a line."""
    lines, cur, fits = 1, "", True
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and font.getlength(trial) > width:
            lines, cur = lines + 1, word
        else:
            cur = trial
        if font.getlength(word) > width:
            fits = False
    return lines, fits


def fit_signoff(title: str, subtitle: str, band_px: tuple[float, float], scale: float) -> dict:
    """How the end screen's sign-off text sits in its band (``band_px`` = width, height in output pixels; ``scale`` =
    frame height / 1080): wrapped, never cut. The title (bold) and the subtitle wrap to at most two lines each; the type
    steps down (``SIGNOFF_STEPS``) until the block is no taller than the band. ``fits`` is False when even the smallest
    step leaves more than two lines, a word wider than the band, or a block taller than the band (qa's
    ``end_screen_clear`` says so). Returns ``{"size", "title_lines", "subtitle_lines", "height_px", "band_px",
    "fits"}``; ``size`` is the font step the template applies (its ``size`` param)."""
    from PIL import ImageFont  # noqa: PLC0415

    from .fonts import BOLD, REGULAR, covering_font  # noqa: PLC0415

    title, subtitle = str(title or "").strip(), str(subtitle or "").strip()
    width = float(band_px[0]) * SIGNOFF_WIDTH_SAFETY
    out: dict = {}
    for k in SIGNOFF_STEPS:
        tpx, spx = SIGNOFF_TITLE_PX * scale * k, SIGNOFF_SUB_PX * scale * k
        tl, tok = (0, True)
        sl, sok = (0, True)
        if title:
            tl, tok = _wrap_lines(title, ImageFont.truetype(str(covering_font(BOLD, title)), max(6, round(tpx))), width)
        if subtitle:
            sl, sok = _wrap_lines(subtitle, ImageFont.truetype(str(covering_font(REGULAR, subtitle)), max(6, round(spx))), width)
        height = 0.0
        if title or subtitle:
            height = SIGNOFF_RULE_PX * scale + tl * tpx * SIGNOFF_TITLE_LH + sl * spx * SIGNOFF_SUB_LH
            height += SIGNOFF_GAP_PX * scale if sl else 0.0
        out = {
            "size": k,
            "title_lines": tl,
            "subtitle_lines": sl,
            "height_px": round(height, 1),
            "band_px": [round(float(band_px[0]), 1), round(float(band_px[1]), 1)],
            "fits": bool(tok and sok and tl <= SIGNOFF_MAX_LINES and sl <= SIGNOFF_MAX_LINES and height <= band_px[1] + 1e-6),
        }
        if out["fits"]:
            break
    return out
