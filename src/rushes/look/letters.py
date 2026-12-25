"""Letters in a picture, found by their shape alone: rows of them with their capital height, baseline, ink and strokes.

`rushes.thumbs.burned` answers "where is text"; this answers "what does it look like", so it keeps every letter's shape and
takes mixed case, large type and two colours in one row. What the text says is never read.

Invariants:
- Strokes, contrast and feet are measured on letters brought to one height, so a small and a large copy of one text read the
  same. Test: tests/test_look_letters.py::test_the_size_of_the_text_does_not_change_its_face
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

SHORT, TALL = 0.012, 0.24  # height of a letter, share of the picture's shorter side
STROKES = (0.012, 0.03, 0.075)  # the widest stroke looked for, share of the shorter side
APART = 38  # grey levels between a letter and what is right beside it
LEAST = 3  # letters in a row
UNIT = 64  # a capital's height, px, when strokes are measured


@dataclass
class Letter:
    x: int
    y: int
    w: int
    h: int
    mask: np.ndarray  # bool, h x w
    rgb: tuple[float, float, float]


@dataclass
class Row:
    letters: list[Letter]
    light: bool  # lighter than what is around it
    base: float = 0.0
    cap: float = 0.0  # from the baseline to the top of the tall letters
    rises: list[float] = field(default_factory=list)  # each letter's height over the baseline

    def __post_init__(self) -> None:
        self.base = float(np.median([c.y + c.h for c in self.letters]))
        self.rises = [self.base - c.y for c in self.letters]
        self.cap = float(np.percentile(self.rises, 88))

    @property
    def x0(self) -> int:
        return min(c.x for c in self.letters)

    @property
    def x1(self) -> int:
        return max(c.x + c.w for c in self.letters)

    @property
    def words(self) -> int:
        return 1 + sum(1 for a, b in zip(self.letters, self.letters[1:]) if b.x - a.x - a.w > 0.27 * self.cap)


def _letters(rgb: np.ndarray, gray: np.ndarray, light: bool) -> list[Letter]:
    height, width = gray.shape
    side = min(height, width)
    found: list[Letter] = []
    taken = np.zeros(gray.shape, bool)
    for stroke in sorted(STROKES, reverse=True):  # a brush narrower than the pen sees only the letter's thin parts
        k = 2 * int(side * stroke / 2) + 1
        hat = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT if light else cv2.MORPH_BLACKHAT, np.ones((k, k), np.uint8))
        count, labels, stats, _ = cv2.connectedComponentsWithStats((hat > APART).astype(np.uint8), connectivity=8)
        for i, (x, y, w, h, area) in enumerate(stats.tolist()):
            if not i or x == 0 or y == 0 or x + w == width or y + h == height:
                continue
            if not (SHORT * side <= h <= TALL * side and 0.08 * h <= w <= 3.2 * h and area >= 0.16 * w * h):
                continue
            if taken[y : y + h, x : x + w].mean() > 0.2:
                continue
            m = labels[y : y + h, x : x + w] == i
            deep = cv2.distanceTransform(np.pad(m, 1).astype(np.uint8), cv2.DIST_L2, 3)[1:-1, 1:-1]
            core = rgb[y : y + h, x : x + w][deep >= 0.6 * deep.max()]
            if deep.max() < 2.5:  # a stroke of a few pixels is mixed with what lies beside it: only its strongest pixels are ink
                level = gray[y : y + h, x : x + w][m]
                strong = level >= np.percentile(level, 88) if light else level <= np.percentile(level, 12)
                core = rgb[y : y + h, x : x + w][m][strong]
            found.append(Letter(x, y, w, h, m, tuple(float(v) for v in np.median(core, axis=0))))
        for c in found:
            taken[c.y : c.y + c.h, c.x : c.x + c.w] = True
    return found


def rows(rgb: np.ndarray, least: int = LEAST) -> list[Row]:
    """Every row of letters in a picture, top to bottom."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    out = []
    for light in (True, False):
        lines: list[list[Letter]] = []
        for c in sorted(_letters(rgb, gray, light), key=lambda c: c.x):
            best = None
            for ln in lines:
                near = ln[-4:]
                tall = max(o.h for o in near)
                top, low = min(o.y for o in near), float(np.median([o.y + o.h for o in near]))
                over = min(low, c.y + c.h) - max(top, c.y)
                gap = c.x - max(o.x + o.w for o in near)
                level = abs(c.y + c.h - low) <= 0.36 * max(tall, c.h)
                if (
                    over >= 0.55 * min(c.h, low - top)
                    and level
                    and 0.38 <= c.h / tall <= 2.6
                    and -0.35 * tall <= gap <= 0.95 * tall
                ):
                    if best is None or gap < best[0]:
                        best = (gap, ln)
            if best:
                best[1].append(c)
            else:
                lines.append([c])
        for ln in lines:
            if len(ln) >= least and (r := Row(ln, light)) and _is_text(r):
                out.append(r)
    # letters stand out from the picture around the row; the gaps in them, and a dark edge drawn round them, do not as much
    clear = {id(r): _stands_out(gray, r) for r in out}
    out = [r for r in out if not any(_same_place(r, o) and clear[id(o)] > clear[id(r)] for o in out)]
    return sorted(out, key=lambda r: r.base)


def _is_text(r: Row) -> bool:
    """Letters of a row sit on one line and are drawn with one pen; specks and leaves are not."""
    low = np.array([c.y + c.h for c in r.letters]) - r.base
    if float((np.abs(low) <= 0.13 * r.cap).mean()) < 0.55:
        return False
    pens = [2 * float(cv2.distanceTransform(np.pad(c.mask, 1).astype(np.uint8), cv2.DIST_L2, 3).max()) for c in r.letters]
    pen = float(np.median(pens))
    return pen <= 0.5 * r.cap and float((np.abs(np.array(pens) - pen) <= 0.4 * pen + 1).mean()) >= 0.6


def _stands_out(gray: np.ndarray, r: Row) -> float:
    """Grey levels between the letters and the picture just above and below their row."""
    x0, x1, y = r.x0, r.x1, lambda k: round(min(gray.shape[0], max(0.0, r.base - k * r.cap)))
    out = np.concatenate([gray[y(1.9) : y(1.35), x0:x1].ravel(), gray[y(-0.4) : y(-0.9), x0:x1].ravel()])
    ink = np.median([0.299 * c.rgb[0] + 0.587 * c.rgb[1] + 0.114 * c.rgb[2] for c in r.letters])
    return abs(float(ink) - float(np.median(out))) if out.size else 0.0


def _same_place(a: Row, b: Row) -> bool:
    return (
        a is not b and abs(a.base - b.base) < 0.4 * max(a.cap, b.cap) and min(a.x1, b.x1) - max(a.x0, b.x0) > 0.5 * (a.x1 - a.x0)
    )


# ------------------------------------------------------------------------------------------------ what the letters look like
@dataclass(frozen=True)
class Shape:
    """Strokes in shares of the capital's height, for one row or averaged over many."""

    pen: float  # an upright stroke
    thin: float  # a level stroke, times the upright one
    feet: float  # ink on the baseline, times the ink a little higher up
    wide: float  # a letter's width
    slant: float  # degrees
    small: float  # height of the small letters


def _sharp(gray: np.ndarray, r: Row) -> tuple[np.ndarray, float]:
    """The row's letters at one height as a mask, and where its baseline lies in it."""
    pad = round(0.25 * r.cap)
    y0, y1 = max(0, min(c.y for c in r.letters) - pad), min(gray.shape[0], max(c.y + c.h for c in r.letters) + pad)
    x0, x1 = max(0, r.x0 - pad), min(gray.shape[1], r.x1 + pad)
    k = UNIT / r.cap
    size = (max(1, round((x1 - x0) * k)), max(1, round((y1 - y0) * k)))
    big = cv2.resize(gray[y0:y1, x0:x1], size, interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)
    out = np.zeros(big.shape, bool)
    for c in r.letters:
        a, b = max(0, round((c.x - x0 - 1.5) * k)), round((c.x + c.w - x0 + 1.5) * k)
        t, d = max(0, round((c.y - y0 - 1.5) * k)), round((c.y + c.h - y0 + 1.5) * k)
        near = cv2.resize(c.mask.astype(np.uint8), (max(1, round(c.w * k)), max(1, round(c.h * k)))) > 0
        spot = big[t:d, a:b].astype(np.float32)
        if spot.size == 0:
            continue
        ink = np.percentile(spot, 92 if r.light else 8)
        around = np.percentile(spot, 8 if r.light else 92)
        on = spot > (ink + around) / 2 if r.light else spot < (ink + around) / 2
        grown = np.zeros(spot.shape, np.uint8)
        gy, gx = round((c.y - y0) * k) - t, round((c.x - x0) * k) - a
        part = near[: spot.shape[0] - gy, : spot.shape[1] - gx]
        grown[gy : gy + part.shape[0], gx : gx + part.shape[1]] = part
        grown = cv2.dilate(grown, np.ones((9, 9), np.uint8)) > 0
        out[t:d, a:b] |= on & grown
    return out, (r.base - y0) * k


def _runs(lines: np.ndarray) -> np.ndarray:
    """Lengths of the runs of ink along every line of a mask."""
    e = np.diff(np.pad(lines.astype(np.int8), ((0, 0), (1, 1))), axis=1)
    return np.nonzero(e == -1)[1] - np.nonzero(e == 1)[1]


def shape(gray: np.ndarray, r: Row) -> Shape | None:
    """What the letters of a row look like; None when they are too small to tell."""
    if r.cap < 9:
        return None
    m, base = _sharp(gray, r)
    b = min(m.shape[0], round(base))
    slant = max(range(-4, 25, 2), key=lambda d: _uprightness(m, d))
    up = _shear(m, slant) if slant else m
    mid = up[max(0, b - round(0.45 * UNIT)) : max(1, b - round(0.2 * UNIT))]
    across = _runs(mid)
    across = across[(across >= 2) & (across < 0.62 * UNIT)]
    band = m[max(0, b - UNIT) : b + 2]
    down = _runs(band.T)
    down = down[(down >= 1) & (down < 0.36 * UNIT)]
    if len(across) < 12 or len(down) < 12:
        return None
    pen = float(np.median(across))
    low = up[max(0, b - round(0.05 * UNIT)) : b].sum(axis=1)
    above = up[max(0, b - round(0.24 * UNIT)) : max(1, b - round(0.13 * UNIT))].sum(axis=1)
    rises = np.array(r.rises) / r.cap
    lower = rises[(rises > 0.5) & (rises < 0.86)]
    return Shape(
        pen=pen / UNIT,
        thin=float(np.percentile(down, 35)) / pen,
        feet=float(low.max(initial=0)) / max(1.0, float(np.median(above)) if len(above) else 1.0),
        wide=float(np.median([c.w for c in r.letters])) / r.cap,
        slant=float(slant),
        small=float(np.median(lower)) if len(lower) >= 2 else 1.0,
    )


def _shear(m: np.ndarray, degrees: float) -> np.ndarray:
    h, w = m.shape
    k = float(np.tan(np.radians(degrees)))
    return (
        cv2.warpAffine(
            m.astype(np.uint8), np.float32([[1, k, 0], [0, 1, 0]]), (w + int(abs(k) * h) + 1, h), flags=cv2.INTER_NEAREST
        )
        > 0
    )


def _uprightness(m: np.ndarray, degrees: float) -> float:
    s = _shear(m, degrees).sum(axis=0).astype(np.float64)
    return float(np.square(np.diff(s)).sum()) * (1.0 if degrees else 1.08)  # upright unless leaning says clearly more


SAMPLE = (
    "before the storm came down",
    "people walked along the bank",
    "looking for what was left",
    "Some Houses Kept Their Lights",
)


@functools.lru_cache(maxsize=64)
def shape_of(font: str, upper: bool = False) -> Shape | None:
    """The same measure on a font file, over a sample text."""
    from PIL import Image, ImageDraw, ImageFont  # noqa: PLC0415

    f = ImageFont.truetype(font, 64)
    got = []
    for text in SAMPLE:
        text = text.upper() if upper else text
        im = Image.new("RGB", (int(f.getlength(text)) + 80, 1080 if len(text) > 200 else 400), (20, 20, 20))
        ImageDraw.Draw(im).text((40, 240), text, font=f, fill=(240, 240, 240), anchor="ls")
        a = np.asarray(im)
        gray = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY)
        found = rows(a)
        got += [s for r in found if len(r.letters) >= 6 and (s := shape(gray, r))]
    return mean(got)


def mean(shapes: list[Shape]) -> Shape | None:
    if not shapes:
        return None
    return Shape(*(float(np.median([getattr(s, k) for s in shapes])) for k in Shape.__dataclass_fields__))


FONTS = Path(__file__).parents[1] / "data" / "fonts"
