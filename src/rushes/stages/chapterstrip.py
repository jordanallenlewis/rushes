"""A brief chapter-start label, registered as an output-time picture overlay.

Consecutive duplicate chapter titles merge. Designed cards and base-layer overlays suppress the label; screen layouts
prefer the lower third above the caption band instead of browser/application chrome, and no label enters the band
(``rushes.caption_band``). Vertical masters never draw it. The label's text is ``TEXT_PX`` at 1080 lines (scaled with the
height), on the cards' type scale: above the lower third's second line, the floor of qa's ``overlay_text_size`` gate
(``qa.min_text_px``); each overlay records its size (``text_px``).

Invariants:
- Hide the chapter label while a graphic overlaps it. Test: tests/test_chapterstrip.py::test_strip_hides_for_hook_cards_and_full_screen_broll
- Changing the font contents invalidates the stage cache. Test: tests/test_chapterstrip.py::test_chapter_strip_font_content_is_part_of_stage_key
"""

from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .. import overlays
from ..artifacts import read_artifact, write_artifact
from ..caption_band import KEYS as BAND_KEYS
from ..caption_band import Band, clear_of, moved, reserved
from ..fonts import REGULAR, covering_font
from ..pipeline import Ctx, StageFailed, stage
from ..util import log

DIR = "chapterstrip"
FADE_S = 0.2
MARGIN = 0.035  # from the frame edges, a share of the frame
TEXT_PX = 34  # the label's font size at 1080 lines (the lower third's second line is 30): readable at a glance
Z = 25
FONT = REGULAR
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
STYLES = ("pill", "plain")
_PRIOR_OVERLAY_OWNERS = frozenset({"broll", "cards", "camoverlay", "graphics"})


def _empty(ctx: Ctx, reason: str) -> None:
    shutil.rmtree(ctx.w(DIR), ignore_errors=True)
    write_artifact(ctx.w("overlays") / "chapterstrip.json", "overlays", {"owner": "chapterstrip", "overlays": []})
    log(f"chapterstrip: {reason}")


def _vertical_master(ctx: Ctx) -> bool:
    return int(ctx.p("render.height")) > int(ctx.p("render.width"))


def _covered(o: dict) -> bool:
    """Whether an existing overlay should replace the quiet always-on label. A credit line does not: the label only
    keeps clear of its box."""
    if o.get("layer") == "base":
        return True
    if o.get("kind") == "credit":
        return False
    if o.get("owner") in ("cards", "graphics"):
        return True
    if str(o.get("kind", "")).endswith("-card"):
        return True
    b = o.get("box") or {}
    return float(b.get("w", 0)) >= 0.8 and float(b.get("h", 0)) >= 0.8


def _subtract(a: float, b: float, hidden: list[tuple[float, float]]) -> list[tuple[float, float]]:
    spans = [(a, b)]
    for h0, h1 in hidden:
        out = []
        for x0, x1 in spans:
            if h1 <= x0 or x1 <= h0:
                out.append((x0, x1))
            else:
                out += [(x0, min(x1, h0)), (max(x0, h1), x1)]
        spans = [(x0, x1) for x0, x1 in out if x1 - x0 > 1e-6]
    return spans


def spans(chapters: list[dict], runtime: float, blockers: list[dict], duration: float = 3.5) -> list[dict]:
    """Short visible chapter-label spans in output time; duplicate consecutive titles are one chapter."""
    ordered = sorted(
        ({"t": max(0.0, float(c["t"])), "title": " ".join(str(c["title"]).split())} for c in chapters if float(c["t"]) < runtime),
        key=lambda c: c["t"],
    )
    chs = []
    for ch in ordered:
        if chs and ch["title"].casefold() == chs[-1]["title"].casefold():
            continue
        chs.append(ch)
    hidden = sorted((max(0.0, float(o["out0"])), min(runtime, float(o["out1"]))) for o in blockers if _covered(o))
    out = []
    for i, ch in enumerate(chs):
        a = ch["t"]
        b = min(a + duration, chs[i + 1]["t"] if i + 1 < len(chs) else runtime)
        for x0, x1 in _subtract(a, b, hidden):
            if x1 - x0 >= 0.05:
                out.append({"out0": x0, "out1": x1, "title": ch["title"]})
    return out


def _font(size: int, title: str = "") -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(str(covering_font(FONT, title)), size)
    except OSError:  # a font of pictures opens only at the sizes it holds
        return ImageFont.truetype(str(FONT), size)


def text_size(height: int) -> int:
    """The label's font size in output pixels for a master ``height`` lines tall."""
    return max(16, round(height * TEXT_PX / 1080))


def _draw(title: str, style: str, width: int, height: int, dst: Path) -> tuple[int, int]:
    size = text_size(height)
    font = _font(size, title)
    probe = Image.new("L", (1, 1))
    measure = ImageDraw.Draw(probe)
    limit = width * 0.42
    if measure.textlength(title, font=font) > limit:
        lo, hi = 0, len(title)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if measure.textlength(title[:mid].rstrip() + "…", font=font) <= limit:
                lo = mid
            else:
                hi = mid - 1
        title = title[:lo].rstrip() + "…"
    box = measure.textbbox((0, 0), title, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    px, py = round(size * 0.7), round(size * 0.4)
    shadow = max(2, round(size * 0.12))
    w, h = tw + 2 * px + 2 * shadow, th + 2 * py + 2 * shadow
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if style == "pill":
        surface = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(surface).rounded_rectangle(
            (shadow, shadow, w - shadow - 1, h - shadow - 1), radius=(h - 2 * shadow) // 2, fill=(12, 15, 20, 172)
        )
        im.alpha_composite(surface)
    else:
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).text((px + shadow, py + shadow - box[1]), title, font=font, fill=190)
        blurred = mask.filter(ImageFilter.GaussianBlur(shadow))
        shade = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        shade.putalpha(blurred)
        im.alpha_composite(shade, (-shadow // 2, shadow // 2))
    ImageDraw.Draw(im).text((px + shadow, py + shadow - box[1]), title, font=font, fill=(245, 245, 245, 238))
    im.save(dst)
    return w, h


def _position(corner: str, w: int, h: int, W: int, H: int) -> tuple[float, float, float, float]:
    mx, my = MARGIN, MARGIN
    x = mx if corner.endswith("left") else 1.0 - mx - w / W
    y = my if corner.startswith("top") else 1.0 - my - h / H
    return x, y, w / W, h / H


def _overlaps(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def label_position(
    preferred: str,
    screen: bool,
    w: int,
    h: int,
    W: int,
    H: int,
    item: dict,
    blockers: list[dict],
    band: Band | None,
    notes: list[dict] | None = None,
) -> tuple[tuple[float, float, float, float], str]:
    """Pick a lower safe area on screen layouts and keep it clear of active picture overlays and of the caption
    ``band`` (a bottom corner whose label would enter it is slid beside it or lifted just above it,
    `caption_band.clear_of`; the move that wins is appended to ``notes``)."""
    if screen:
        order = [preferred, "bottom-right" if preferred == "bottom-left" else "bottom-left"]
    else:
        order = [preferred, *[c for c in CORNERS if c != preferred]]
    order += [c for c in CORNERS if c not in order]
    active = [
        tuple(float(o["box"][k]) for k in ("x", "y", "w", "h"))
        for o in blockers
        if o.get("box") and float(item["out0"]) < float(o["out1"]) and float(o["out0"]) < float(item["out1"])
    ]
    fallback = None
    for corner in order:
        box0 = _position(corner, w, h, W, H)
        box, how = clear_of(box0, band, top=MARGIN, left=MARGIN, right=1 - MARGIN)
        if box is None:
            continue
        fallback = fallback or (box, corner, how, box0)
        if not any(_overlaps(box, other) for other in active):
            if how and notes is not None:
                notes.append({"corner": corner, "how": how, "from": box0, "to": box})
            return box, corner
    if fallback is None:  # every corner is in the band: cannot happen with a band inside the frame's lower part
        return _position(preferred, w, h, W, H), preferred
    box, corner, how, box0 = fallback
    if how and notes is not None:
        notes.append({"corner": corner, "how": how, "from": box0, "to": box})
    return box, corner


def _inputs(ctx: Ctx) -> list[Path]:
    prior = [f for f in overlays.files(ctx) if f.stem in _PRIOR_OVERLAY_OWNERS]
    return [ctx.w("edl.json"), FONT, *prior]


@stage(
    "chapterstrip",
    reads=[
        "chapters",
        "picture.layout",
        "layout.enabled",
        *BAND_KEYS,
        "render.width",
        "render.height",
    ],
    inputs=_inputs,
    outputs=["work/overlays/chapterstrip.json"],
    needs=["work/edl.json", *(f"work/overlays/{o}.json" for o in sorted(_PRIOR_OVERLAY_OWNERS))],
    writes=[f"work/{DIR}/**", "work/overlays/chapterstrip.json"],
)
def chapterstrip(ctx: Ctx) -> None:
    """Draw the current chapter as a quiet corner label and register it for captions and the render."""
    stage_state = ctx.state.setdefault("stages", {}).setdefault("chapterstrip", {})
    stage_state["made"] = []
    if not ctx.p("chapters.strip", False):
        _empty(ctx, "chapters.strip = false")
        return
    if _vertical_master(ctx):
        _empty(ctx, "hidden in a vertical master")
        return
    screen = str(ctx.p("picture.layout", "single")) in {"pip", "screen"} or bool(ctx.p("layout.enabled", False))
    corner = str(ctx.p("chapters.strip_screen_corner", "bottom-left") if screen else ctx.p("chapters.strip_corner"))
    style = str(ctx.p("chapters.strip_style"))
    if corner not in CORNERS:
        raise StageFailed(
            f"chapters.strip_corner {corner!r} is unknown",
            fix=f"use one of {', '.join(CORNERS)}",
            detail="Choose an available style and corner for the chapter bar.",
        )
    if style not in STYLES:
        raise StageFailed(
            f"chapters.strip_style {style!r} is unknown",
            fix=f"use one of {', '.join(STYLES)}",
            detail="Choose an available style and corner for the chapter bar.",
        )
    edl = read_artifact(ctx.w("edl.json"), "edl")
    W, H = int(ctx.p("render.width")), int(ctx.p("render.height"))
    blockers = overlays.load(ctx, owners=_PRIOR_OVERLAY_OWNERS)
    planned = spans(
        edl.get("chapters") or [],
        float(edl["runtime"]),
        blockers,
        float(ctx.p("chapters.strip_duration", 3.5)),
    )
    out = ctx.w(DIR)
    if not planned:
        _empty(ctx, "no chapters")
        return
    shutil.rmtree(out, ignore_errors=True)
    write_artifact(ctx.w("overlays") / "chapterstrip.json", "overlays", {"owner": "chapterstrip", "overlays": []})
    out.mkdir(parents=True, exist_ok=True)
    made = []
    band = reserved(ctx)  # the captions' fixed strip: the label keeps out of it
    for i, item in enumerate(planned):
        clip = out / f"strip-{i:04d}.png"
        w, h = _draw(item["title"], style, W, H, clip)
        made.append(clip.relative_to(ctx.outdir).as_posix())
        fade = min(FADE_S, (item["out1"] - item["out0"]) / 3)
        notes: list[dict] = []
        box, used_corner = label_position(corner, screen, w, h, W, H, item, blockers, band, notes)
        for n in notes:
            moved(ctx, f"chapter strip {i} ({n['corner']})", n["how"], n["from"], n["to"], band)
        overlays.register(
            ctx,
            f"chapter-strip-{i:04d}",
            "chapter-strip",
            item["out0"],
            item["out1"],
            box,
            clip,
            Z,
            style=style,
            fade=(fade, fade),
            corner=used_corner,
            ease="smooth",
            text_px=text_size(H),
        )
    stage_state["made"] = made
    log(f"chapterstrip: {len(planned)} visible span(s)")
