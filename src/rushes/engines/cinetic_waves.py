"""Draw the title-card/waves composition inside the Cinetic process.

The strands use the 1920 by 1080 design grid. Shape the type at the actual output size so
its proportions stay intact even in a portrait edit. The whole cue is one period of motion.
"""

from __future__ import annotations

from collections.abc import Iterator
from math import cos, sin, tau
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..fonts import BOLD, MEDIUM, covering_font
from .graphics_cinetic import Brief, _argb, hex_rgba


def _braid(sk: Any, canvas: Any, t: float, bottom: bool, accent: int, text: int) -> None:
    """Two strands follow the same curve at different phases, one reflected below the title."""
    u = np.linspace(-0.1, 1.1, 341)
    x, a = 1920 * u, tau * u
    v = t + (0.57 if bottom else 3.71)
    phi = 1.3 * a + 0.75 * sin(v)
    weight = 0.54 + 0.46 * np.cos(a + 0.27 * sin(v))
    centre = 96 + 178 * weight + (46 + 140 * weight) * np.sin(phi + v) - 31 * np.sin(a * 1.84 - v * 2)
    width = (43 + 210 * weight) * np.cos(a * 1.45 - v - 0.7)
    paint = sk.Paint(AntiAlias=True, Style=sk.Paint.kStroke_Style)
    for q in np.linspace(-1, 1, 64):
        y = centre + q * width + (0.28 + weight) * 69 * (1 - q * q) * np.cos(phi * 1.4 + v + q * 1.4)
        path = sk.Path()
        path.addPoly(list(zip(x, 1080 - y if bottom else y)), False)
        paint.setColor(text if q > 0.96 else 0xFFCAE2FF if q > 0.76 else accent)
        paint.setStrokeWidth(2.15 if q > 0.98 else 1.43)
        paint.setAlphaf(0.32 + 0.45 * ((q + 1) / 2) ** 3 + 0.18 * sin(v + q * 3) ** 2)
        canvas.drawPath(path, paint)


def _roll(sk: Any, kinetic: Any, canvas: Any, titles: list, phase: float, paint: Any, height: int) -> None:
    # Hold each word, then delay the right edge of the roll to make a travelling wave.
    slot, progress = divmod(phase * len(titles) + 0.08, 1)
    first, last = titles[int(slot) % len(titles)], titles[(int(slot) + 1) % len(titles)]
    if len(titles) == 1 or progress < 0.59:
        canvas.drawPath(first.path, paint)
        return
    x0, x1 = min(first.ink[0], last.ink[0]) - 2, max(first.ink[2], last.ink[2]) + 2
    for x in range(int(x0), int(x1) + 1):
        canvas.save()
        canvas.clipRect(sk.Rect.MakeXYWH(x, 0, 1, height))
        u = min(1, max(0, (progress - 0.59 - 0.09 * (x - x0) / (x1 - x0)) / 0.3))
        kinetic.roll(canvas, first, last, u**3 * (10 + u * (-15 + 6 * u)), paint, pad=max(1, height / 60))
        canvas.restore()


def frames(b: Brief, w: int, h: int, count: int, kinetic: Any, sk: Any) -> Iterator[np.ndarray]:
    """Render the approved copy. A single title stays in place unless alternate words were supplied."""
    cv2.setNumThreads(1)
    scale = h / 1080
    type_scale = min(w, h) / 1080
    # The whole frame replaces the camera, even if the brand uses a translucent card colour.
    accent, text, bg = (_argb(hex_rgba(colour)) for colour in (b.palette[0], b.text_color, b.surface[:7]))

    def lettering(copy: str, size: float, cy: float, bold: bool = False) -> Any:
        font = BOLD if bold and b.font == str(MEDIUM) else Path(b.font)
        line = kinetic.lt.shape(str(covering_font(font, copy)), copy, tracking=-0.019 if bold else -0.04)
        px = min(size * type_scale, 0.84 * w / max(1e-6, line.width(1)))
        return line.place(px, w / 2, h / 2 + (cy - 540) * type_scale, align=0.5, center_ink=True)

    *prefix, word = b.title.split()
    top = lettering(" ".join(prefix), 154, 298 if b.subtitle else 355) if prefix else None
    sub = lettering(b.subtitle, 76, 797) if b.subtitle else None
    cy = (641 if top else 540) - (85 if sub else 0)
    titles = [lettering(word, 335, cy, True), *(lettering(s, 366, cy, True) for s in b.extra["waves"])]
    ink = sk.Paint(AntiAlias=True, Color=accent)
    white = sk.Paint(AntiAlias=True, Color=text)
    shade = sk.GradientShader.MakeRadial((0, 0), 595, [bg, bg, bg & 0xFFFFFF], [0, 0.47, 1])
    for i in range(count):
        t = i / count * tau
        frame = np.zeros((h, w, 4), np.uint8)
        surface = sk.Surface(frame, colorType=sk.kRGBA_8888_ColorType, alphaType=sk.kPremul_AlphaType)
        with surface as c:
            c.clear(bg)
            c.save()
            c.scale(w / 1920, scale)
            _braid(sk, c, t, False, accent, text)
            _braid(sk, c, t, True, accent, text)
            c.translate(960, 540)
            c.scale(1.87, 1)
            c.drawCircle(0, 0, 595, sk.Paint(Shader=shade))
            c.restore()
            # Scatter the light of the strands before drawing the sharp lettering.
            glow = cv2.resize(frame[:, :, :3], (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)
            glow = cv2.GaussianBlur(glow, (0, 0), 3.7 * scale)
            glow = cv2.resize(glow, (w, h), interpolation=cv2.INTER_LINEAR)
            glow = cv2.convertScaleAbs(glow, alpha=0.39, beta=-4.5)
            frame[:, :, :3] = cv2.add(frame[:, :, :3], glow)
            drift = cos(3 * t + 0.2) * type_scale
            c.save()
            c.translate(0, -7 * drift)
            for line in (top, sub):
                if line is not None:
                    c.drawPath(line.path, white)
            c.restore()
            c.translate(0, 5 * drift)
            _roll(sk, kinetic, c, titles, i / count, ink, h)
        yield frame
