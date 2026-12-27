"""Drawing the type and the falling light (#1047): glyph metrics, word masks, one RGBA frame at a time.

The same numbers feed the storyboard's player: `lay_words` gives each word its left edge, baseline and size as shares
of the frame, letters are spaced by ``TRACKING`` em, and `appear` is the one curve a word comes in on.

Invariants:
- A word stands still from its first frame on; only its strength and sharpness change. Test: tests/test_bigtype_draw.py::test_words_never_move
"""

from __future__ import annotations

import functools
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..fonts import covering_font
from . import words as W

FONTS = Path(__file__).parents[1] / "data" / "fonts"
TRACKING = -0.018  # em between letters: display sizes want them closer
SPACE = 0.23  # em between words, of the smaller neighbour's size
APPEAR_S = 0.24  # a word sharpens over this long
LEAVE_S = 0.17
BLUR = 0.12  # em, the blur a word starts from


@dataclass(frozen=True)
class Pair:
    """Two faces that belong together: one for the running words, one for the word that matters."""

    small: str
    big: str
    label: str


PAIRS = {
    "editorial": Pair("instrument-serif/InstrumentSerif-Regular.ttf", "instrument-serif/InstrumentSerif-Italic.ttf", "Instrument Serif, the big word in italics"),
    "contrast": Pair("inter/Inter-500.ttf", "instrument-serif/InstrumentSerif-Italic.ttf", "Inter with a big Instrument Serif italic"),
    "clean": Pair("inter/Inter-500.ttf", "inter/Inter-700.ttf", "Inter medium and bold"),
    "poster": Pair("inter/Inter-500.ttf", "Anton-Regular.ttf", "Inter with a big Anton"),
}  # fmt: skip


def face(pair: str, level: str, text: str = "") -> Path:
    """The font file a word is set in; a script the face does not hold takes a font that does (`covering_font`)."""
    p = PAIRS[pair]
    return Path(covering_font(FONTS / (p.big if level == "big" else p.small), text))


@functools.lru_cache(maxsize=512)
def _font(path: str, px: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, px, layout_engine=ImageFont.Layout.BASIC)


def _advances(path: str, text: str, px: float) -> list[float]:
    """The left edge of every letter and the end of the last, kerned and tracked, for size ``px``."""
    ref = _font(path, 400)
    xs, x = [0.0], 0.0
    for k, ch in enumerate(text):
        pair = ref.getlength(text[k : k + 2]) - ref.getlength(text[k + 1]) if k + 1 < len(text) else ref.getlength(ch)
        x += pair / 400 + (TRACKING if k + 1 < len(text) else 0.0)
        xs.append(x)
    return [v * px for v in xs]


def word_width(pair: str, w: W.Word) -> float:
    """At base size 1."""
    return _advances(str(face(pair, w.level, w.text)), w.text, W.SIZES[w.level])[-1]


def gap(a: W.Word, b: W.Word) -> float:
    return SPACE * min(W.SIZES[a.level], W.SIZES[b.level], 1.35)


def line_width(pair: str, ln: Sequence[W.Word]) -> float:
    return sum(word_width(pair, w) for w in ln) + sum(gap(a, b) for a, b in zip(ln, ln[1:]))


def lay_words(ws: Sequence[W.Word], pair: str, base: float, centre: tuple[float, float]) -> list[dict]:
    """Each word's ``x`` (left edge), ``y`` (baseline), ``w`` and ``size`` in pixels, the block centred on ``centre``."""
    n = max(w.line for w in ws) + 1
    lines = [[w for w in ws if w.line == q] for q in range(n)]
    sizes = W.heights(lines)
    top = centre[1] - W.block_height(sizes) * base / 2 + 0.76 * sizes[0] * base
    out = []
    for ln, down in zip(lines, W.baselines(sizes)):
        x = centre[0] - line_width(pair, ln) * base / 2
        for k, w in enumerate(ln):
            wide = word_width(pair, w) * base
            out.append({"x": x, "y": top + down * base, "w": wide, "size": W.SIZES[w.level] * base})
            x += wide + (gap(w, ln[k + 1]) * base if k + 1 < len(ln) else 0.0)
    return out


@dataclass
class Sprite:
    """A word's letters as a mask, and where its top left corner lies in the frame."""

    x: int
    y: int
    mask: np.ndarray  # uint8


def sprite(path: Path, text: str, x: float, y: float, size: float) -> Sprite:
    """Letters drawn at sub-pixel places (four times wider, then averaged), with room for the blur."""
    pad = int(np.ceil(size * BLUR * 3)) + 2
    xs = _advances(str(path), text, size)
    font = _font(str(path), max(1, round(size)))
    x0, y0 = int(np.floor(x)) - pad, int(np.floor(y - size)) - pad
    w, h = int(np.ceil(xs[-1] + 0.3 * size)) + 2 * pad, int(np.ceil(1.35 * size)) + 2 * pad
    canvas = Image.new("L", (w, h), 0)
    for ch, dx in zip(text, xs):  # Pillow places a letter at a fraction of a pixel
        one = Image.new("L", (w, h), 0)
        ImageDraw.Draw(one).text((x + dx - x0, y - y0), ch, font=font, fill=255, anchor="ls")
        canvas = Image.fromarray(np.maximum(np.asarray(canvas), np.asarray(one)))
    return Sprite(x0, y0, np.asarray(canvas).copy())


def appear(age: float) -> float:
    """How far a word has come in, ``age`` seconds after it is said: fast at first, then settling."""
    u = min(1.0, max(0.0, age / APPEAR_S))
    return 1.0 - (1.0 - u) ** 3


def strength(f: int, on: int, off: int, fps: float, leave: float = LEAVE_S) -> tuple[float, float]:
    """(opacity, blur in em) of a word on output frame ``f``: shown on ``[on, off)``, its last ``leave`` seconds a fade."""
    if not on <= f < off:
        return 0.0, 0.0
    p = appear((f - on + 1) / fps)
    out = min(1.0, (off - f) / max(1.0, leave * fps))
    return p * out, BLUR * (1.0 - p)


def smooth(u: np.ndarray) -> np.ndarray:
    u = np.clip(u, 0.0, 1.0)
    return u * u * u * (u * (6 * u - 15) + 10)


def paint(
    rgba: np.ndarray, s: Sprite, opacity: float, blur_px: float, ink: Sequence[int], hold: np.ndarray | None = None
) -> None:
    """Lay a word over a straight-alpha RGBA frame in place. ``hold``: how much of each pixel belongs to somebody
    standing in front (0..1, frame size); the word passes behind them."""
    m = s.mask.astype(np.float32) / 255
    if blur_px > 0.3:
        m = cv2.GaussianBlur(m, (0, 0), blur_px)
    H, Wd = rgba.shape[:2]
    y0, x0 = max(0, s.y), max(0, s.x)
    y1, x1 = min(H, s.y + m.shape[0]), min(Wd, s.x + m.shape[1])
    if y1 <= y0 or x1 <= x0:
        return
    a = m[y0 - s.y : y1 - s.y, x0 - s.x : x1 - s.x] * opacity
    if hold is not None:
        a = a * (1.0 - hold[y0:y1, x0:x1])
    part = rgba[y0:y1, x0:x1].astype(np.float32)
    under = part[..., 3] / 255 * (1 - a)
    total = a + under
    safe = np.maximum(total, 1e-6)
    for c in range(3):
        part[..., c] = (a * ink[c] + under * part[..., c]) / safe
    part[..., 3] = total * 255
    rgba[y0:y1, x0:x1] = np.clip(part + 0.5, 0, 255).astype(np.uint8)
