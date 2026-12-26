"""Letters in a picture, found by their shape alone: rows of them with their capital height, baseline, ink and strokes.

`rushes.thumbs.burned` answers "where is text"; this answers "what does it look like", so it keeps every letter's shape and
takes mixed case, large type and two colours in one row. What the text says is never read.

Invariants:
- Strokes, contrast and feet are measured on letters brought to one height, so a small and a large copy of one text read the
  same. Test: tests/test_look_letters.py::test_the_size_of_the_text_does_not_change_its_face
- What an outline shuts in, between and inside the letters, is the picture and no letter.
  Test: tests/test_look_letters.py::test_the_ground_shut_in_by_an_outline_is_no_letter
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, field, replace
from pathlib import Path

import cv2
import numpy as np

SHORT, TALL = 0.012, 0.24  # height of a letter, share of the picture's shorter side
STROKES = (0.075, 0.02)  # the widest strokes looked for, share of the shorter side
APART = 38  # levels between a letter and what is right beside it
CUTS = (0.75, 0.5, 0.2)  # a letter ends where this much of its strength is left
ALIKE = 14  # levels per colour: a patch this close to what is over or under the row is the same picture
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
    cut: tuple | None = None  # where the mask and colour come from, until they are filled in
    pen: float = 0.0  # its thickest stroke, px


_NONE = np.zeros((0, 0), bool)


def _cap(rises: list[float]) -> float:
    """The height of the tall letters of a row, also where only two of twenty are tall: at least two agree on it."""
    top = float(np.percentile(rises, 88))
    if len(rises) >= 6:
        most = 1.8 * float(np.median(rises))
        high = sorted((v for v in rises if v <= most), reverse=True)
        top = max(top, next((a for a, b in zip(high, high[1:]) if a - b <= 0.06 * a + 0.5), top))
    return top


@dataclass
class Row:
    letters: list[Letter]
    light: bool  # lighter than what is around it
    same: bool = False  # in the colour of the picture behind it: words with an edge on a wall of their colour, or mere gaps
    base: float = 0.0
    cap: float = 0.0  # from the baseline to the top of the tall letters
    rises: list[float] = field(default_factory=list)  # each letter's height over the baseline

    def __post_init__(self) -> None:
        self.base = float(np.median([c.y + c.h for c in self.letters]))
        self.rises = [self.base - c.y for c in self.letters]
        self.cap = _cap(self.rises)

    @property
    def x0(self) -> int:
        return min(c.x for c in self.letters)

    @property
    def x1(self) -> int:
        return max(c.x + c.w for c in self.letters)

    @property
    def words(self) -> int:
        return 1 + sum(1 for a, b in zip(self.letters, self.letters[1:]) if b.x - a.x - a.w > self.space)

    @property
    def space(self) -> float:
        """A gap wider than this parts two words: well over the gap this face has between letters."""
        gaps = [b.x - a.x - a.w for a, b in zip(self.letters, self.letters[1:])]
        return max(0.16 * self.cap, float(np.median(gaps)) + 0.17 * self.cap) if len(gaps) >= 6 else 0.27 * self.cap


@dataclass
class _Source:
    rgb: np.ndarray
    level: np.ndarray
    light: bool
    hats: dict = field(default_factory=dict)


def _letters(rgb: np.ndarray, light: bool, side: int = 0) -> list[list[Letter]]:
    """Shapes of a letter's size and stroke that are lighter (darker) than what is right beside them, once per way of cutting
    them out: no one cut suits a thin edge, a soft copy and two colours at a time."""
    height, width = rgb.shape[:2]
    side = side or min(height, width)
    # red, yellow and white words are alike in their strongest channel, and black and red ones in their weakest, whatever their grey
    r, g, b = cv2.split(rgb)
    strong = cv2.max(cv2.max(r, g), b) if light else cv2.min(cv2.min(r, g), b)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    coloured = cv2.countNonZero(cv2.compare(cv2.absdiff(strong, gray), 24, cv2.CMP_GT)) > 0.02 * gray.size
    out = []
    for level, cuts in [(strong, CUTS)] + ([(gray, CUTS[1:2])] if coloured else []):
        source = _Source(rgb, level, light)
        for cut in cuts:
            mine: list[Letter] = []
            taken = np.zeros((height, width), np.uint8)
            for stroke in STROKES:  # a brush narrower than the pen sees only the letter's thin parts
                hat, most = _hat(level, 2 * int(side * stroke / 2) + 1, light, source)
                least = cv2.max(cv2.multiply(most, cut), APART)  # type: ignore[call-overload]
                new = _shapes(cv2.compare(hat, least, cv2.CMP_GT), taken, source, side)
                for c in new:
                    taken[c.y : c.y + c.h, c.x : c.x + c.w] = 1
                mine += new
            if mine:
                out.append(mine)
    return out


def _hat(level: np.ndarray, k: int, light: bool, source: _Source) -> tuple[np.ndarray, np.ndarray]:
    """How far each point stands out from what is around a brush of ``k``, and the most of that nearby; kept per level."""
    if k not in source.hats:
        brush = np.ones((k, k), np.uint8)
        hat = cv2.morphologyEx(level, cv2.MORPH_TOPHAT if light else cv2.MORPH_BLACKHAT, brush)
        source.hats[k] = hat, cv2.dilate(hat, brush)
    return source.hats[k]


def _shapes(mask: np.ndarray, taken: np.ndarray, source: _Source, side: int) -> list[Letter]:
    height, width = mask.shape
    if not mask.any():
        return []
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    x, y, w, h, area = stats.T
    ok = (x > 0) & (y > 0) & (x + w < width) & (y + h < height) & (h >= SHORT * side) & (h <= TALL * side)
    ok &= (w >= 0.08 * h) & (w <= 3.2 * h) & (area >= 0.16 * w * h)
    ok[0] = False
    found = []
    for i in np.nonzero(ok)[0].tolist():
        x, y, w, h, _ = stats[i].tolist()
        if cv2.countNonZero(taken[y : y + h, x : x + w]) <= 0.2 * w * h:
            found.append(Letter(x, y, w, h, _NONE, (0.0, 0.0, 0.0), (labels, i, source)))
    return found


def _drawn(c: Letter) -> None:
    """Fill in a letter's mask and colour: only shapes that stand in a line are worth it."""
    if c.cut is None:
        return
    labels, i, src = c.cut
    c.cut = None  # and let go of the picture
    here = (slice(c.y, c.y + c.h), slice(c.x, c.x + c.w))
    m = labels[here] == i
    deep = cv2.distanceTransform(cv2.copyMakeBorder(m.view(np.uint8), 1, 1, 1, 1, cv2.BORDER_CONSTANT), cv2.DIST_L2, 3)[
        1:-1, 1:-1
    ]
    most = float(deep.max())
    core = src.rgb[here][deep >= 0.6 * most]
    if most < 2.5:  # a stroke of a few pixels is mixed with what lies beside it: only its strongest pixels are ink
        ink = src.level[here][m]
        strong = ink >= np.percentile(ink, 88) if src.light else ink <= np.percentile(ink, 12)
        core = src.rgb[here][m][strong]
    r, g, b = np.median(core, axis=0).tolist()
    c.mask, c.pen, c.rgb = m, 2 * most, (r, g, b)


def rows(rgb: np.ndarray, least: int = LEAST, side: int = 0) -> list[Row]:
    """Every row of letters in a picture, top to bottom. ``side``: the shorter side of the whole, where this is a strip of it."""
    out: list[Row] = []
    for light in (True, False):
        some = [r for found in _letters(rgb, light, side) for r in _rows_of(rgb, found, light, least)]
        some.sort(key=lambda r: -_fits(r))
        mine: list[Row] = []
        for r in some:  # of one text, cut out in several ways, the one that reads best
            if not any(_over(r, o) for o in mine):
                mine.append(r)
        out += mine
    # one text is found twice: as its letters, and as the edge drawn round them or the gaps in them
    gone: set[int] = set()
    for i, a in enumerate(out):
        for b in out[i + 1 :]:
            if a.light != b.light and _over(a, b):
                better = _is_ink(rgb, a, b, out)
                gone.add(id(b if better else a))
    return sorted((r for r in out if id(r) not in gone and not r.same), key=lambda r: r.base)


def _is_ink(rgb: np.ndarray, a: Row, b: Row, all_: list[Row]) -> bool:
    """Of a light and a dark row in one place: whether ``a`` is the writing, and ``b`` its edge or the gaps in it."""
    x, y = _shut_in(rgb, a, b), _shut_in(rgb, b, a)
    for r, edged in ((a, x), (b, y)):  # words in the colour of the wall need an edge round every one of them
        r.same = r.same and edged < 0.85
    if a.same != b.same:
        return b.same
    # a row in the colour of the picture over and under it is a row of gaps, or words on a wall of their colour: those are
    # shut in all round, and more like writing than their edge is
    p, q = _clear(rgb, a), _clear(rgb, b)
    if (p < 0.6) != (q < 0.6):
        low, high, edged = (a, b, x) if p < 0.6 else (b, a, y)
        if not (edged >= 0.85 and share(low) > share(high)):
            return high is a
    # thin letters of a soft copy come in pieces, and their edge in one: what is shut in all round, and stands out, is the ink
    for r, o, inner, outer, clear in ((a, b, x, y, p), (b, a, y, x, q)):
        mine = sum(len(k.letters) for k in all_ if k.light == r.light and _over(k, o))
        if inner >= 0.95 and outer < 0.8 and clear >= 0.8 and mine >= 0.5 * len(o.letters):
            return r is a
    return _fits(a) * (0.25 + x) >= _fits(b) * (0.25 + y)


def _clear(rgb: np.ndarray, r: Row) -> float:
    """1 where the letters stand out from the picture over and under them; the gaps between bare letters hardly do."""
    off = [min(float(np.abs(g - c.rgb).max()) for g in near) for c, near in zip(r.letters, grounds(rgb, r.letters)) if near]
    return min(1.0, 0.1 + float(np.median(off)) / 45) if off else 1.0


def _shut_in(rgb: np.ndarray, a: Row, b: Row) -> float:
    """How much of the rim of ``a``'s letters has ``b``'s colour: 1 for letters with an edge round them, about half for that edge."""
    ink, edge = (np.median([c.rgb for c in r.letters], axis=0) for r in (a, b))
    three, shares = np.ones((3, 3), np.uint8), []
    for c in a.letters:
        y0, x0 = max(0, c.y - 4), max(0, c.x - 4)
        part = rgb[y0 : c.y + c.h + 4, x0 : c.x + c.w + 4].astype(np.float32)
        on = np.zeros(part.shape[:2], np.uint8)
        on[c.y - y0 : c.y - y0 + c.h, c.x - x0 : c.x - x0 + c.w] = c.mask
        grown = cv2.dilate(on, three)
        like = (np.abs(part - edge).sum(axis=2) < 0.8 * np.abs(part - ink).sum(axis=2)).view(np.uint8) & ~on & 1
        rim = (cv2.dilate(grown, three) & ~on & 1) > 0
        if rim.any():
            shares.append(float(cv2.dilate(like, three)[rim].mean()))
    return float(np.median(shares)) if shares else 0.0


def _rows_of(rgb: np.ndarray, found: list[Letter], light: bool, least: int) -> list[Row]:
    real, bare = [], []
    for ln in _lines(found):
        if len(ln) < least or not _level(ln):
            continue
        for c in ln:
            _drawn(c)
        left = _without_ground(rgb, ln)
        if len([c for c in left if _foots(c, ln)]) >= max(least, 0.2 * len(ln)):
            real += left
        else:
            bare.append(ln)
    return [r for lines, same in ((_lines(real), False), (bare, True)) for ln in lines
            if len(ln) >= least and _is_text(r := Row(ln, light, same))]  # fmt: skip


def _fits(r: Row) -> float:
    """How well shapes make a line of writing: on one foot, at two heights, side by side, over a long way."""
    good = _good(r)
    return (sum(good) / len(good)) ** 2 * sum(min(c.w, 0.9 * r.cap) for c, ok in zip(r.letters, good) if ok)


def share(r: Row) -> float:
    """How many of its shapes stand and measure as letters do."""
    return sum(good := _good(r)) / len(good)


def _good(r: Row) -> list[bool]:
    low = np.array([c.y + c.h for c in r.letters]) - r.base
    good = [abs(d) <= 0.1 * r.cap + 1 or (0.1 < d / r.cap < 0.4 and c.h > 0.6 * r.cap) for d, c in zip(low, r.letters)]
    tall = [0.55 * r.cap <= c.h <= 1.45 * r.cap and c.w <= 1.6 * r.cap for c in r.letters]
    return [a and b for a, b in zip(good, tall)]


def worth(r: Row) -> float:
    """About how many good letters a row holds: 15 and more for a caption, seldom over 4 for shapes in a picture."""
    return _fits(r) / max(1.0, r.cap)


def _over(a: Row, b: Row) -> bool:
    """Whether two rows lie on one place."""
    both = min(a.x1, b.x1) - max(a.x0, b.x0)
    return abs(a.base - b.base) < 0.5 * max(a.cap, b.cap) and both > 0.4 * min(a.x1 - a.x0, b.x1 - b.x0)


def moved(r: Row, down: int) -> Row:
    """The same row in a strip of the picture that starts ``down`` lines lower."""
    return Row([replace(c, y=c.y - down) for c in r.letters], r.light, r.same)


def _level(line: list[Letter]) -> bool:
    """Whether shapes could be a line of writing by where they stand alone: most on one foot, of a few nearly all."""
    base = float(np.median([c.y + c.h for c in line]))
    tall = max(4.0, float(np.percentile([base - c.y for c in line], 88)))
    share = 1.0 if len(line) < 4 else 0.75 if len(line) < 7 else 0.5
    return sum(abs(c.y + c.h - base) <= 0.14 * tall + 1 for c in line) >= share * len(line)


def _lines(found: list[Letter]) -> list[list[Letter]]:
    """Letters one after the other at one height, from left to right."""
    done: list[list[Letter]] = []
    live: list[tuple[list[Letter], int, int, float, int]] = []  # a line, and of its last letters: height, top, foot, end
    for c in sorted(found, key=lambda c: c.x):
        best, foot = None, c.y + c.h
        still = []
        for k in live:
            _, tall, top, low, end = k
            gap = c.x - end
            if gap > 0.95 * tall:
                continue  # letters come from left to right: nothing can be joined to this line any more
            still.append(k)
            if gap < -0.35 * tall or not 0.38 <= c.h / tall <= 2.6 or abs(foot - low) > 0.36 * max(tall, c.h):
                continue
            if min(low, foot) - max(top, c.y) >= 0.55 * min(c.h, low - top) and (best is None or gap < best[0]):
                best = (gap, len(still) - 1)
        live = still
        ln = live.pop(best[1])[0] if best else []
        ln.append(c)
        if not best:
            done.append(ln)
        near = ln[-4:]
        feet = sorted(o.y + o.h for o in near)
        m = len(feet) // 2
        low = feet[m] if len(feet) % 2 else (feet[m - 1] + feet[m]) / 2
        live.append((ln, max(o.h for o in near), min(o.y for o in near), low, max(o.x + o.w for o in near)))
    return done


def _foots(c: Letter, line: list[Letter]) -> bool:
    return abs(c.y + c.h - np.median([o.y + o.h for o in line])) <= 0.4 * max(o.h for o in line)


def grounds(rgb: np.ndarray, line: list[Letter]) -> list[list[np.ndarray]]:
    """For each letter the colours just over and just under it, clear of the letter and of an edge round it."""
    base = float(np.median([c.y + c.h for c in line]))
    cap = max(4.0, float(np.percentile([base - c.y for c in line], 88)))
    height, width = rgb.shape[:2]
    out = []
    for c in line:
        x0, x1 = max(0, int(c.x - 0.5 * cap)), min(width, int(c.x + c.w + 0.5 * cap))
        got = []
        for a, b in ((base - 1.62 * cap, base - 1.3 * cap), (base + 0.42 * cap, base + 0.72 * cap)):
            part = rgb[max(0, int(a)) : min(height, max(int(b), int(a) + 1)), x0:x1]
            if part.size:
                got.append(np.median(part.reshape(-1, 3), axis=0))
        out.append(got)
    return out


def _without_ground(rgb: np.ndarray, line: list[Letter]) -> list[Letter]:
    """The line without patches of the picture that lie in and between its letters, shut in by an edge round them.

    Such a patch has the colour of what lies just over or just under it. Letters in a box do not: there the box does.
    """
    left, bare = [], []
    for c, near in zip(line, grounds(rgb, line)):
        (bare if any(float(np.abs(g - c.rgb).max()) <= ALIKE for g in near) else left).append(c)
    if bare and len(left) >= LEAST:  # white words over a sky that is white in places: what has the ink's colour is a letter
        ink = np.median([c.rgb for c in left], axis=0)
        alike = [c for c in left if float(np.abs(ink - c.rgb).max()) <= ALIKE]
        if len(alike) >= 0.5 * len(left):
            left = sorted(left + [c for c in bare if float(np.abs(ink - c.rgb).max()) <= ALIKE], key=lambda c: c.x)
    return left


def _colours(r: Row) -> int:
    """How many colours most of the letters take."""
    left, n = np.array([c.rgb for c in r.letters]), 0
    most = 0.2 * len(left)
    while len(left) > most:
        near = np.abs(left[:, None] - left[None]).max(axis=2) <= 48
        left, n = left[~near[int(near.sum(axis=1).argmax())]], n + 1
    return n


def _is_text(r: Row) -> bool:
    """Letters of a row sit on one line, are drawn with one pen and in one or two colours; specks and leaves are not."""
    if _colours(r) > (1 if len(r.letters) < 6 else 2):
        return False
    low = np.array([c.y + c.h for c in r.letters]) - r.base
    if float((np.abs(low) <= 0.13 * r.cap).mean()) < 0.55:
        return False
    pens = [c.pen for c in r.letters]
    pen = float(np.median(pens))
    return pen <= 0.5 * r.cap and float((np.abs(np.array(pens) - pen) <= 0.4 * pen + 1).mean()) >= 0.6


def _stands_out(gray: np.ndarray, r: Row) -> float:
    """Grey levels between the letters and the picture just above and below their row."""
    x0, x1, y = r.x0, r.x1, lambda k: round(min(gray.shape[0], max(0.0, r.base - k * r.cap)))
    out = np.concatenate([gray[y(1.9) : y(1.35), x0:x1].ravel(), gray[y(-0.4) : y(-0.9), x0:x1].ravel()])
    ink = np.median([0.299 * c.rgb[0] + 0.587 * c.rgb[1] + 0.114 * c.rgb[2] for c in r.letters])
    return abs(float(ink) - float(np.median(out))) if out.size else 0.0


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

    @property
    def serif(self) -> float:
        """Over 0: feet and thin level strokes, a face with serifs; under 0: a plain one. 0.1 is a clear answer either way."""
        if self.wide <= 0.56 and self.pen >= 0.16 and self.feet < 1.2:
            return min(-0.06, 0.645 + 0.25 * (self.feet - 1.5) - self.thin)  # a poster face: heavy, narrow and without feet
        feet = min(2.2, max(1.0, self.feet))
        lean = 0.11 if self.slant >= 6 else 0.0  # a leaning letter's level strokes run longer
        return 0.645 + 0.25 * (feet - 1.5) + lean - self.thin


def solid(rgb: np.ndarray, r: Row) -> tuple[float, float]:
    """The pen and the capital's height in widths of the letters' own edge: with a pen under 2, no point of a stroke is free of what lies beside it, so its colour
    and its exact shape cannot be told. A small copy and a blurry one both end there."""
    level = (rgb.max(axis=2) if r.light else 255 - rgb.min(axis=2)).astype(np.float32)
    got, edges = [], []
    for c in r.letters:
        part = level[max(0, c.y - 3) : c.y + c.h + 3, max(0, c.x - 3) : c.x + c.w + 3]
        steep = cv2.magnitude(cv2.Sobel(part, cv2.CV_32F, 1, 0, scale=0.125), cv2.Sobel(part, cv2.CV_32F, 0, 1, scale=0.125))
        low, high = np.percentile(part, (5, 95))
        edges.append(max(1.0, float(high - low)) / max(0.1, float(np.percentile(steep, 97))))
        got.append(c.pen / edges[-1])
    return float(np.median(got)), r.cap / float(np.median(edges))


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
        near = (
            cv2.resize(c.mask.astype(np.uint8), (max(1, round(c.w * k)), max(1, round(c.h * k))), interpolation=cv2.INTER_LINEAR)
            > 0
        )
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


def height(rgb: np.ndarray, r: Row) -> float:
    """A capital's height where its edges have half their strength, between the pixels: a blur makes the shapes that were cut out
    larger, but not this."""
    level = (rgb.max(axis=2) if r.light else 255 - rgb.min(axis=2)).astype(np.float32)
    room, got = max(3, round(0.32 * r.cap)), []
    for c in r.letters:
        if abs(c.y + c.h - r.base) > 0.1 * r.cap + 1 or abs(r.base - c.y - r.cap) > 0.06 * r.cap + 1 or c.y < room:
            continue
        line = level[c.y - room : c.y + c.h + room, c.x : c.x + c.w].max(axis=1)
        if len(line) < c.h + 2 * room:
            continue
        top = float(np.median(line[room : room + c.h]))
        ends = []
        for side in (line, line[::-1]):
            half = (top + float(side[: room + 1].min())) / 2
            under = np.nonzero(side[: room + c.h // 3] <= half)[
                0
            ]  # from the letter outwards: over its edge the wall may be bright
            if len(under):
                k = int(under[-1])
                ends.append(k + (half - side[k]) / max(1e-3, side[k + 1] - side[k]))
        if len(ends) == 2:
            got.append(len(line) - 1 - sum(ends))
    return float(np.median(got)) if got and abs(np.median(got) / r.cap - 1) < 0.35 else r.cap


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
