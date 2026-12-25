"""One still with the words of a profile drawn on it: what the studio shows while a person looks through a look.

A sketch, drawn at once from the same fonts, sizes, colours and places; the finished video is drawn by the steps
themselves (captions, spokentype). It reads settings and one picture and writes nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .. import fonts
from ..bigtype.draw import FONTS as FACES
from ..bigtype.draw import PAIRS

WORDS = ("Welcome", "to", "this", "short", "sample", "take.")
SAID = 4  # the word being said in the still


def _hex(v: Any, other: str) -> str:
    v = str(v or "")
    return v if len(v) == 7 and v.startswith("#") else other


def words(image: Image.Image, get: Callable[[str], Any]) -> Image.Image:
    """``image`` with the words as the settings (``get(key)``) show them."""
    typ = get("graphics.type") or {}
    if typ.get("where", "off") != "off":
        return _large(image, typ)
    if get("captions.burn") is False or get("captions.mode") == "off":
        return image
    return _caption(image, get)


def _caption(image: Image.Image, get: Callable[[str], Any]) -> Image.Image:
    w, h = image.size
    family, bold = str(get("brand_values.font") or "Inter").casefold(), bool(get("captions.bold"))
    face = fonts.BUNDLED.get(family) or (fonts.BOLD if bold else fonts.REGULAR)
    cell = sum(ImageFont.truetype(str(face), 1000).getmetrics()) / 1000
    said = [WORDS[SAID]] if get("captions.show") == "word" else list(WORDS)
    case = get("captions.case")
    said = [t.upper() if case == "upper" else t.lower() if case == "lower" else t for t in said]
    size = float(get("captions.size") or 0.078) * h
    font = ImageFont.truetype(str(face), max(8, round(size / cell)))
    wide = font.getlength(" ".join(said))
    if wide > 0.94 * w:
        size *= 0.94 * w / wide
        font = ImageFont.truetype(str(face), max(8, round(size / cell)))
        wide = font.getlength(" ".join(said))
    x, y = (w - wide) / 2, float(get("captions.position") or 0.88) * h
    out = image.convert("RGBA")
    edge = _hex(get("brand_values.outline_color"), "#101010")
    if box := float(get("captions.box") or 0):
        layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
        pad = 0.18 * size
        ImageDraw.Draw(layer).rectangle(
            (x - pad, y - 0.78 * size - pad / 2, x + wide + pad, y + 0.24 * size + pad / 2), fill=edge + f"{round(255 * box):02x}"
        )
        out.alpha_composite(layer)
    d = ImageDraw.Draw(out)
    ink, accent = _hex(get("brand_values.text_color"), "#ffffff"), _hex(get("brand_values.accent_color"), "#ffd34d")
    lit = get("captions.highlight") in ("spoken", "both") or get("captions.style") == "highlight"
    stroke = 0 if box else round(float(get("captions.outline") or 0) * size)
    for t in said:
        on = lit and t.casefold() == WORDS[SAID]
        d.text((x, y), t, font=font, fill=accent if on else ink, anchor="ls", stroke_width=stroke, stroke_fill=edge)
        x += font.getlength(t + " ")
    return out.convert("RGB")


def _large(image: Image.Image, typ: dict) -> Image.Image:
    w, h = image.size
    left = typ.get("side") != "right"
    ramp = np.clip(1.25 - np.linspace(0, 1, w) * 1.7, 0, 1) * float(typ.get("dark", 0.85))
    shade = np.repeat((ramp if left else ramp[::-1])[None, :, None], h, axis=0)
    out = Image.fromarray((np.asarray(image.convert("RGB")) * (1 - shade) + np.array([17, 16, 15]) * shade).astype(np.uint8))
    pair = PAIRS.get(str(typ.get("fonts", "editorial")), PAIRS["editorial"])
    ink = _hex(typ.get("colour"), "#f7f5f0")
    base = 0.082 * h * float(typ.get("size", 1.0))
    small, big = (
        ImageFont.truetype(str(Path(FACES) / f), max(8, round(base * k))) for f, k in ((pair.small, 0.95), (pair.big, 2.15))
    )
    d, cx, y = ImageDraw.Draw(out), w * (0.3 if left else 0.7), 0.4 * h
    for text, font, down in (("Welcome to this short", small, 1.95), ("sample", big, 1.35), ("take.", small, 0.0)):
        d.text((cx, y), text, font=font, fill=ink, anchor="ms")
        y += down * base
    return out
