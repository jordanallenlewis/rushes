"""Outlines (#1048): pictograms, letters and the map, as lists of points. No path parser and no font file is needed to
draw a score, so the renderer and the storyboard's player draw the same thing.

A shape is ``[[colour, [polygon, ...]], ...]``, back to front; a polygon is ``[x0, y0, x1, y1, ...]`` and overlapping
polygons of one layer cut holes (even-odd). Shapes are centred on 0, 0; a pictogram's longer side is 1, a letter's em is 1.
"""

from __future__ import annotations

import functools
import json
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

DATA = Path(__file__).resolve().parents[1] / "data" / "scenes"
EM = 900  # letters are traced at this size
LINE = 48 / 1024  # a pictogram's line, a share of its 1024 grid

Polys = list[list[float]]
Shape = list[list]


@functools.lru_cache(maxsize=1)
def icons() -> dict[str, dict]:
    return json.loads((DATA / "icons.json").read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=1)
def world() -> dict:
    return json.loads((DATA / "world.json").read_text(encoding="utf-8"))


def _fill(polys: Polys, size: int, pad: int = 0) -> np.ndarray:
    m = np.zeros((size + 2 * pad, size + 2 * pad), np.uint8)
    pts = [np.round((np.asarray(p, np.float64).reshape(-1, 2) + pad) * 16).astype(np.int32) for p in polys]
    if pts:
        cv2.fillPoly(m, pts, 255, cv2.LINE_8, 4)
    return m


def _trace(mask: np.ndarray, mode: int, tol: float, least: int = 12) -> Polys:
    found, _ = cv2.findContours(mask, mode, cv2.CHAIN_APPROX_NONE)
    out = []
    for c in found:
        if len(c) >= least and cv2.contourArea(c) > least:
            p = cv2.approxPolyDP(c, tol, True).reshape(-1, 2).astype(float)
            if len(p) >= 3:
                out.append([float(v) for v in p.reshape(-1)])
    return out


@functools.lru_cache(maxsize=256)
def _measure(name: str) -> tuple[float, float, float, float, float]:
    """Centre, longer side, width and height of a pictogram on its grid."""
    row = icons()[name]
    p = np.concatenate([np.asarray(q, float).reshape(-1, 2) for q in row["line"] + row["tint"]])
    (x0, y0), (x1, y1) = p.min(0), p.max(0)
    return (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0), x1 - x0, y1 - y0


def _unit(polys: Polys, name: str) -> Polys:
    cx, cy, size, *_ = _measure(name)
    return [[round(((v - (cy if k % 2 else cx)) / size), 4) for k, v in enumerate(p)] for p in polys]


def extent(name: str) -> tuple[float, float]:
    """Width and height of a pictogram as drawn at size 1."""
    _, _, size, w, h = _measure(name)
    return w / size, h / size


@functools.lru_cache(maxsize=64)
def _body(name: str) -> tuple[Polys, Polys]:
    """The filled silhouette, and the middle of its outline, on the grid."""
    row = icons()[name]
    m = np.maximum(_fill(row["line"], 1024, 64), _fill(row["tint"], 1024, 64))
    # lines that nearly close (a cup's handle, an open lid) still make one body
    whole = np.zeros_like(m)
    outer, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    cv2.drawContours(whole, outer, -1, 255, cv2.FILLED)
    inside = cv2.erode(whole, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (49, 49)))
    count, part = cv2.connectedComponents(whole)
    for k in range(1, count):  # a part that is only a line stays as it is
        if not inside[part == k].any():
            inside[part == k] = 255

    def back(polys: Polys) -> Polys:
        return [[v - 64 for v in p] for p in polys]

    full = back(_trace(whole, cv2.RETR_EXTERNAL, 1.0))
    return full, back(_trace(inside, cv2.RETR_EXTERNAL, 1.0, 40)) or full


@functools.lru_cache(maxsize=64)
def pictogram(name: str) -> Shape:
    """Three tones: the body light, its main part in the accent, the lines in ink."""
    row = icons()[name]
    return [["soft", _unit(_body(name)[0], name)], ["accent", _unit(row["tint"], name)], ["ink", _unit(row["line"], name)]]


@functools.lru_cache(maxsize=64)
def outline(name: str) -> Polys:
    """The middle of the silhouette's line, largest part first: what draws itself, and what one thing turns into."""
    return sorted(_unit(_body(name)[1], name), key=lambda p: -area(p))


def line_width(name: str) -> float:
    return LINE * 1024 / _measure(name)[2]


def area(p: list[float]) -> float:
    q = np.asarray(p, float).reshape(-1, 2)
    x, y = q[:, 0], q[:, 1]
    return float(abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) / 2)


# ------------------------------------------------------------------------------------------------------------ turning
def even(p: list[float], n: int) -> np.ndarray:
    """``n`` points at even steps along a closed polygon, clockwise, from its topmost point on."""
    q = np.asarray(p, float).reshape(-1, 2)
    if float(np.dot(q[:, 0], np.roll(q[:, 1], -1)) - np.dot(q[:, 1], np.roll(q[:, 0], -1))) < 0:
        q = q[::-1]
    q = np.roll(q, -int(np.argmin(q[:, 1] + 0.001 * np.abs(q[:, 0]))), axis=0)
    ring = np.vstack([q, q[:1]])
    d = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(ring, axis=0).T))])
    at = np.linspace(0, d[-1], n, endpoint=False)
    return np.stack([np.interp(at, d, ring[:, 0]), np.interp(at, d, ring[:, 1])], 1)


def pairs(a: Polys, b: Polys, n: int = 180) -> list[tuple[list[float], list[float]]]:
    """The parts of two outlines matched for turning one into the other: both sides have as many points, and a part
    without a partner shrinks into (or grows out of) the middle of the nearest one."""

    def mid(p: list[float]) -> np.ndarray:
        return np.asarray(p, float).reshape(-1, 2).mean(0)

    def flat(q: np.ndarray) -> list[float]:
        return [round(float(v), 4) for v in q.reshape(-1)]

    out = []
    for k in range(max(len(a), len(b))):
        pa, pb = (a[k] if k < len(a) else None), (b[k] if k < len(b) else None)
        if pa is not None and pb is not None:
            qa, qb = even(pa, n), even(pb, n)
            # the start point that moves the points least
            shift = min(range(0, n, 4), key=lambda s: float(((qa - qa.mean(0) - np.roll(qb, s, 0) + qb.mean(0)) ** 2).sum()))
            out.append((flat(qa), flat(np.roll(qb, shift, 0))))
        elif pa is not None:
            near = min(b, key=lambda p: float(((mid(p) - mid(pa)) ** 2).sum()))
            out.append((flat(even(pa, n)), flat(np.repeat(mid(near)[None], n, 0))))
        else:
            near = min(a, key=lambda p: float(((mid(p) - mid(pb)) ** 2).sum()))  # type: ignore[arg-type]
            out.append((flat(np.repeat(mid(near)[None], n, 0)), flat(even(pb, n))))  # type: ignore[arg-type]
    return out


# ------------------------------------------------------------------------------------------------------------ letters
@functools.lru_cache(maxsize=16)
def _font(path: str) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, EM, layout_engine=ImageFont.Layout.BASIC)


@functools.lru_cache(maxsize=1024)
def glyph(path: str, ch: str) -> Polys:
    """A letter's outline: left edge at 0, baseline at 0, em 1."""
    font = _font(path)
    pad = 60
    img = Image.new("L", (int(font.getlength(ch)) + 2 * pad + 400, int(EM * 1.6)), 0)
    ImageDraw.Draw(img).text((pad + 100, EM * 1.1), ch, font=font, fill=255, anchor="ls")
    big = cv2.resize(np.asarray(img), None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    mask = (big > 127).astype(np.uint8)
    polys = _trace(mask, cv2.RETR_CCOMP, 0.8)
    return [[round((v / 2 - (EM * 1.1 if k % 2 else pad + 100)) / EM, 4) for k, v in enumerate(p)] for p in polys]


def advance(path: str, ch: str) -> float:
    return _font(path).getlength(ch) / EM


def advances(path: str, text: str, tracking: float) -> list[float]:
    """The left edge of every letter and the end of the last, in em, kerned and tracked."""
    font = _font(path)
    xs = [0.0]
    for k, ch in enumerate(text):
        more = k + 1 < len(text)
        step = font.getlength(text[k : k + 2]) - font.getlength(text[k + 1]) if more else font.getlength(ch)
        xs.append(xs[-1] + step / EM + (tracking if more else 0.0))
    return xs


def text(path: str, s: str, tracking: float = -0.018) -> tuple[Polys, float]:
    """A line of text (left edge and baseline at 0, em 1) and its width."""
    xs = advances(path, s, tracking)
    out = [
        [round(v + (0 if k % 2 else x), 4) for k, v in enumerate(p)] for ch, x in zip(s, xs) if ch != " " for p in glyph(path, ch)
    ]
    return out, xs[-1]


# ------------------------------------------------------------------------------------------------------------ the map
def _mercator(lat: np.ndarray | float) -> np.ndarray:
    a = np.clip(np.asarray(lat, float), -80, 84) * np.pi / 180
    return np.log(np.tan(np.pi / 4 + a / 2)) * 180 / np.pi


def latitude(y: float) -> float:
    """The latitude of a height on the flat map (north is positive)."""
    return math.degrees(2 * math.atan(math.exp(math.radians(y))) - math.pi / 2)


def from_map(view: dict, w: float, h: float, x: float, y: float) -> tuple[float, float]:
    """Longitude and latitude of a point of a ``w`` x ``h`` frame that shows ``view["view"]`` round ``view["middle"]``."""
    x0, y0, x1, y1 = view["view"]
    return (x0 + x / w * (x1 - x0) + view["middle"] + 540) % 360 - 180, latitude(-(y0 + y / h * (y1 - y0)))


def flat_map(lon: float, lat: float, middle: float = 0.0) -> tuple[float, float]:
    """Mercator, in degrees of longitude, y down, with ``middle`` as the central longitude."""
    return (lon - middle + 540) % 360 - 180, float(-_mercator(lat))


def land_mask(view: tuple[float, float, float, float], middle: float, w: int, h: int, only: set[str] | None = None) -> np.ndarray:
    """Which of ``w`` x ``h`` cells of ``view`` (x0, y0, x1, y1 on the flat map) are land, or belong to ``only``."""
    k = 4
    m = np.zeros((h * k, w * k), np.uint8)
    sx, sy = w * k / (view[2] - view[0]), h * k / (view[3] - view[1])
    for land in world()["lands"]:
        if only is not None and not only & set(land["names"]):
            continue
        for ring in land["rings"]:
            q = np.asarray(ring, float).reshape(-1, 2) / 10
            for off in (-360, 0, 360):
                x = (q[:, 0] - middle + off - view[0]) * sx
                if x.max() < 0 or x.min() > w * k:
                    continue
                y = (-_mercator(q[:, 1]) - view[1]) * sy
                cv2.fillPoly(m, [np.round(np.stack([x, y], 1)).astype(np.int32)], 255)
    return cv2.resize(m, (w, h), interpolation=cv2.INTER_AREA) > 110


def gap(box: tuple[float, float, float, float], at: tuple[float, float]) -> float:
    """How far a point lies from a box (0 inside it)."""
    return math.hypot(max(box[0] - at[0], 0.0, at[0] - box[2]), max(box[1] - at[1], 0.0, at[1] - box[3]))


def meet(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
