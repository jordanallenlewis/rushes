"""Synthetic recordings of five kinds of screen (editor, browser, design program, slides, terminal), drawn with the
bundled Inter face at any size and UI scale, with or without a presenter picture burned into a corner. All names and
texts are made up for these fixtures. ``boxes`` are the words as an OCR engine reports them, in source pixels."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from rushes import fonts

KINDS = ("editor", "browser", "design", "slides", "terminal")
WORDS = "open the panel then pick a colour and save your file before you share it with the team today".split()
CODE = ["def total(rows):", "    count = 0", "    for row in rows:", "        count += row.size", "    return count", ""]


@dataclass
class Screen:
    image: Image.Image
    boxes: list[dict] = field(default_factory=list)


class _Page:
    def __init__(self, size: tuple[int, int], px: float, back: tuple[int, int, int]) -> None:
        self.im = Image.new("RGB", size, back)
        self.d = ImageDraw.Draw(self.im)
        self.w, self.h, self.px, self.boxes = *size, px, []

    def rect(self, x0: float, y0: float, x1: float, y1: float, fill, **kw) -> None:  # noqa: ANN001, ANN003
        self.d.rectangle([round(v) for v in (x0, y0, x1, y1)], fill=fill, **kw)

    def text(self, x: float, y: float, line: str, fill=(30, 32, 38), scale: float = 1.0) -> None:  # noqa: ANN001
        font = ImageFont.truetype(str(fonts.REGULAR), max(1, round(self.px * scale)))
        self.d.text((x, y), line, font=font, fill=fill)
        at = 0
        for word in line.split():
            at = line.index(word, at)
            a, b = font.getbbox(word), x + self.d.textlength(line[:at], font=font)
            self.boxes.append({"text": word, "box": [round(b + a[0]), round(y + a[1]), a[2] - a[0], a[3] - a[1]], "confidence": 95.0})  # fmt: skip
            at += len(word)


def draw(kind: str, size: tuple[int, int] = (1920, 1080), px: float = 14, *, step: int = 0, camera: bool = False) -> Screen:
    """One frame. ``px``: the UI's font size in source pixels. ``step`` types ``step`` more lines of work."""
    w, h = size
    dark = kind in ("editor", "design", "terminal")
    p = _Page(size, px, (31, 33, 38) if dark else (250, 250, 251))
    ink, row = ((212, 214, 220) if dark else (30, 32, 38)), px * 1.6
    if kind == "editor":
        for i, name in enumerate(("File", "Edit", "View", "Window", "Help")):
            p.text(px + i * px * 4, px * 0.4, name, ink)
        p.rect(0, px * 2, w * 0.15, h, (38, 41, 47))
        for i in range(12):
            p.text(px, px * 3 + i * row, f"module_{i}.py", ink)
        for i in range(8 + step):
            p.text(w * 0.18, px * 3 + i * row, CODE[i % len(CODE)], ink)
    elif kind == "browser":
        p.rect(0, 0, w, px * 2.4, (205, 208, 214))
        p.text(px * 2, px * 0.6, "Orders")
        p.text(px * 16, px * 0.6, "New Tab")
        p.rect(0, px * 2.4, w, px * 5, (232, 234, 238))
        p.text(px * 6, px * 3.1, "https://shop.example.com/orders")
        p.rect(0, px * 5, w, px * 5 + max(1, px // 8), (90, 94, 102))
        p.rect(0, px * 5.2, w * 0.14, h, (240, 241, 244))
        for i, name in enumerate(("Home", "Orders", "Customers", "Reports", "Settings")):
            p.text(px * 1.5, px * 7 + i * row * 1.4, name)
        for i in range(10 + step):
            p.text(w * 0.18, px * 7 + i * row, " ".join(WORDS[(i + k) % len(WORDS)] for k in range(9)))
        for i in range(10):
            p.text(w - px * 9, px * 7 + i * row, f"{120 + i * 7}.50 paid")
    elif kind == "design":
        for i, name in enumerate(("File", "Edit", "Render", "Window", "Help", "Layout")):
            p.text(px + i * px * 4.4, px * 0.4, name, ink)
        p.rect(w * 0.82, px * 2, w, h, (44, 46, 52))
        for i, name in enumerate(("Collection", "Camera", "Shape", "Light", "Rotation", "Scale", "Material")):
            p.text(w * 0.83, px * 3 + i * row, name, ink)
        p.d.polygon([(w * 0.35, h * 0.3), (w * 0.55, h * 0.26), (w * 0.6, h * 0.6), (w * 0.4, h * 0.66)], fill=(150, 140, 132))
        for i in range(step):
            p.rect(w * (0.2 + 0.1 * i), h * 0.75, w * (0.27 + 0.1 * i), h * 0.83, (70, 74, 84), outline=(20, 20, 20))
            p.text(w * (0.2 + 0.1 * i) + px * 0.4, h * 0.76, "Group", ink)
    elif kind == "slides":
        p.text(w * 0.08, h * 0.12, "Three things to remember", scale=4.5)
        for i in range(2 + min(step, 2)):
            p.text(w * 0.1, h * (0.34 + 0.13 * i), " ".join(WORDS[i * 4 : i * 4 + 4]), scale=2.6)
    else:
        p.text(px, px, "~/project $ make test", (150, 205, 150))
        for i in range(10 + 2 * step):
            p.text(px, px + (i + 1) * row, f"check {i:02d} passed in 0.{i + 10} seconds", ink)
    if camera:
        rng = np.random.default_rng(step)  # noise stands in for a live picture: it changes on every frame
        cw, ch = round(w * 0.24), round(h * 0.26)
        small = rng.integers(60, 200, (ch // 24 + 1, cw // 24 + 1, 3), np.uint8)
        p.im.paste(Image.fromarray(small).resize((cw, ch), Image.Resampling.BICUBIC), (w - cw, h - ch))
        p.boxes = [b for b in p.boxes if not (b["box"][0] + b["box"][2] > w - cw and b["box"][1] + b["box"][3] > h - ch)]
    return Screen(p.im, p.boxes)
