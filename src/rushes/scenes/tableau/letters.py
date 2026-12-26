"""Numbers and words of the scene's own material: cut out of paper on a second sheet, or printed and hatched with a pen."""

from __future__ import annotations

import functools
import math
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..style import FONTS
from .look import Look, rgb

EVERY = str(FONTS / "inter" / "Inter-700.ttf")  # for scripts the display face does not have
PAD = 34


@dataclass
class Part:
    rgba: np.ndarray  # uint8, premultiplied
    shade: np.ndarray  # uint8, its shadow
    x: float  # from where the words start to its left edge
    y: float  # from the baseline to its top
    up: float  # its pixels for one unit


@functools.lru_cache(maxsize=16)
def _face(look_face: str) -> tuple[ImageFont.FreeTypeFont, bytes]:
    f = ImageFont.truetype(look_face, 1000)
    return f, bytes(f.getmask("\uffff"))


@functools.lru_cache(maxsize=512)
def face_for(text: str, look_face: str) -> str:
    """The style's face, or the plain one when it lacks a letter of ``text``."""
    f, missing = _face(look_face)
    return EVERY if any(not c.isspace() and bytes(f.getmask(c)) == missing for c in text) else look_face


def _pieces(text: str, look: Look, size: float) -> list[tuple[str, ImageFont.FreeTypeFont, float]]:
    """A number's signs, each with its face and from where it stands. The "about" sign is always the plain face's: in a
    display face it can look like a minus."""
    out, x, plain = [], 0.0, face_for(text, look.face)
    a, b = (text.index(" of "), text.index(" of ") + 4) if " of " in text else (0, 0)  # the word between two numbers is small
    for i, c in enumerate(text):
        f = _font(EVERY if c in "~≈−-+" else plain, 0.55 * size if a <= i < b else size)
        out.append((c, f, x))
        x += f.getlength(c) + 0.012 * size
    return out


@functools.lru_cache(maxsize=256)
def _font(path: str, size: float) -> ImageFont.FreeTypeFont:
    cap = -_face(path)[0].getbbox("H", anchor="ls")[1]
    return ImageFont.truetype(path, max(4, round(size * 1000 / cap)))


def measure(text: str, size: float, look: Look, role: str = "label") -> tuple[float, float, float, float]:
    """The box round the words from where they start; ``size`` is the height of a capital."""
    if role == "number":
        boxes = [(x, f.getbbox(c, anchor="ls")) for c, f, x in _pieces(text, look, size * 4)]
        l, r = boxes[0][0] + boxes[0][1][0], max(x + b[2] for x, b in boxes)
        t, b = min(b[1] for _, b in boxes), max(b[3] for _, b in boxes)
    else:
        l, t, r, b = _font(face_for(text, look.face), size * 4).getbbox(text, anchor="ls")
    more = 0.045 * size
    return l / 4 - more, t / 4 - more, r / 4 + more, b / 4 + more


def parts(text: str, size: float, role: str, look: Look, k: float) -> list[Part]:
    """Each letter of a number, each word of a label. ``k``: pixels for one unit."""
    up = 1.12 * k
    big = role == "number"
    made, x, pad = [], 0.0, round(PAD * up)
    plain = _font(face_for(text, look.face), size * up)
    pieces = _pieces(text, look, size * up) if big else [(w, plain, -1.0) for w in text.split()]
    for i, (piece, font, at) in enumerate(pieces):
        x = at / up if big else x
        l, a, r, b = font.getbbox(piece, anchor="ls")
        mask = Image.new("L", (max(1, r - l) + 2 * pad, max(1, b - a) + 2 * pad), 0)
        ImageDraw.Draw(mask).text((pad - l, pad - a), piece, font=font, fill=255, anchor="ls")
        rgba, shade = _cut(np.asarray(mask, np.float32) / 255, look, big, 40 + i, up, size)
        made.append(Part(rgba, shade, x + (l - pad) / up, (a - pad) / up, up))
        x += font.getlength(piece + " ") / up
    return made


def fibres(h: int, w: int, rng: np.random.Generator, s: float, wrap: bool = False) -> np.ndarray:
    """The grain of paper: short soft streaks and a fine tooth, about -1 to 1."""
    noise = rng.normal(0, 1, (h, w)).astype(np.float32)
    if wrap:
        noise = np.concatenate([noise, noise[:, : int(24 * s)]], 1)
    g = cv2.GaussianBlur(noise, (0, 0), 3.2 * s, sigmaY=0.8 * s) * 2.0 + cv2.GaussianBlur(noise, (0, 0), 0.7 * s) * 0.8
    return g[:, int(12 * s) : int(12 * s) + w] if wrap else g


def _cut(m: np.ndarray, look: Look, big: bool, seed: int, up: float, size: float) -> tuple[np.ndarray, np.ndarray]:
    h, w = m.shape
    grain = fibres(h, w, np.random.default_rng(seed), max(0.6, 0.5 * up))
    ink = rgb(look.number if big else look.label)
    heavy = min(1.0, size / 200.0)  # small words get finer edges
    if look.pen:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        inner = cv2.erode(m, np.ones((3, 3), np.uint8), iterations=max(1, round((1.0 + 1.8 * heavy) * up)))
        gap = 4.0 + 3.5 * heavy
        wave = np.sin((yy + 0.35 * xx) * 2 * math.pi / (gap * up) + 0.35 * grain)
        dark = -0.55 + 1.25 * np.clip((yy / h - 0.2) * 0.9 + (xx / w - 0.3) * 0.5, 0, 1)
        lines = np.clip((wave + dark) * 1.5 * up + 0.5, 0, 1) * inner * (0.62 if big else 0.30)
        fill = ink[None, None] * (1 + 0.05 * grain[..., None]) * (1 - lines[..., None])
        edge = (m - inner)[..., None]
        colour = fill * (1 - edge) + rgb(look.line) * edge
        a = m
    else:
        # one thick sheet: its cut edge is light where the light comes from and dark on the other side
        gx, gy = (cv2.Sobel(cv2.GaussianBlur(m, (0, 0), 0.8 * up), cv2.CV_32F, *d) * up for d in ((1, 0), (0, 1)))
        lit = np.clip((gx + 1.3 * gy) * (0.26 + 0.16 * heavy), -0.45, 0.42)
        light, dark = np.maximum(lit, 0)[..., None], np.maximum(-lit, 0)[..., None]
        colour = ink[None, None] * (1 + 0.075 * grain[..., None])
        colour = colour * (1 - 0.9 * dark) + (rgb(look.back) - colour) * 0.62 * light
        a = m
    rgba = np.concatenate([np.clip(colour, 0, 1) * a[..., None], a[..., None]], -1)
    far = 0.55 * cv2.GaussianBlur(a, (0, 0), (1.5 + 1.5 * heavy) * up) + 0.45 * cv2.GaussianBlur(a, (0, 0), (4 + 6 * heavy) * up)
    return (rgba * 255 + 0.5).astype(np.uint8), (far * 255 + 0.5).astype(np.uint8)


def strip(
    text: str, size: float, look: Look, k: float, half: tuple[float, float], seed: int
) -> tuple[np.ndarray, np.ndarray, float]:
    """A name on a cut strip of paper, its shadow, and its pixels for one unit. ``half``: of the strip's width and height."""
    up, pad = 1.12 * k, 16
    w, h = round((2 * half[0] + 2 * pad) * up), round((2 * half[1] + 2 * pad) * up)
    rng = np.random.default_rng(seed)
    x0, y0, x1, y1 = pad * up, pad * up, w - pad * up, h - pad * up
    bent = lambda: float(rng.uniform(-1.6, 1.6)) * up  # noqa: E731 - no hand cuts quite straight
    if look.pen:  # a ribbon with notched ends
        cut = min(0.32 * (y1 - y0), 28 * up)
        shape = [(x0, y0), (x1, y0), (x1 - cut, h / 2), (x1, y1), (x0, y1), (x0 + cut, h / 2)]
    else:
        shape = [(x0 + bent(), y0 + bent()), (w / 2, y0 + bent()), (x1 + bent(), y0 + bent()), (x1 + bent(), y1 + bent()),
                 (w / 2, y1 + bent()), (x0 + bent(), y1 + bent())]  # fmt: skip
    m = np.zeros((h, w), np.uint8)
    p = [np.int32(np.array(shape) * 16)]
    cv2.fillPoly(m, p, 255, cv2.LINE_AA, 4)
    grain = fibres(h, w, rng, max(0.6, 0.5 * up))
    colour = rgb(look.cloud)[None, None] * (1 + 0.045 * grain[..., None])
    a = m.astype(np.float32) / 255
    if look.pen:
        edge = np.zeros((h, w), np.uint8)
        cv2.polylines(edge, p, True, 255, max(1, round(2.2 * up)), cv2.LINE_AA, 4)
        e = (edge.astype(np.float32) / 255 * 0.85)[..., None]
        colour = colour * (1 - e) + rgb(look.line) * e
    else:
        soft = cv2.GaussianBlur(a, (0, 0), 1.2 * up)
        lit = np.clip((cv2.Sobel(soft, cv2.CV_32F, 1, 0) + 1.5 * cv2.Sobel(soft, cv2.CV_32F, 0, 1)) * up * 0.3, -0.3, 0.3)
        colour = colour + 0.30 * lit[..., None]
    font = _font(face_for(text, look.face), size * up)
    l, t, r, b = font.getbbox(text, anchor="ls")
    img = Image.new("L", (w, h), 0)
    ImageDraw.Draw(img).text((w / 2 - (l + r) / 2, h / 2 + size * up / 2), text, font=font, fill=255, anchor="ls")
    ink = (np.asarray(img, np.float32) / 255)[..., None]
    colour = colour * (1 - ink) + rgb(look.label) * (1 + 0.05 * grain[..., None]) * ink
    rgba = np.concatenate([np.clip(colour, 0, 1) * a[..., None], a[..., None]], -1)
    shade = 0.6 * cv2.GaussianBlur(a, (0, 0), 2.6 * up) + 0.4 * cv2.GaussianBlur(a, (0, 0), 7 * up)
    return (rgba * 255 + 0.5).astype(np.uint8), (shade * 255 + 0.5).astype(np.uint8), up


def pin(look: Look, k: float, r: float = 13.0) -> tuple[np.ndarray, np.ndarray]:
    """The round piece that marks a place, and its shadow, at ``k`` pixels for a unit."""
    n = round((2 * r + 24) * k)
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)
    d = np.hypot(xx - n / 2 + 0.5, yy - n / 2 + 0.5) / k
    a = np.clip((r - d) * k + 0.5, 0, 1)
    ring = np.clip((d - 0.62 * r) * k + 0.5, 0, 1)[..., None]
    colour = rgb(look.way) * (1 - ring) + rgb(look.cloud) * ring
    if look.pen:
        edge = np.clip(1.6 - np.abs(d - r + 1.2) / 0.9, 0, 1)[..., None]
        colour = colour * (1 - edge) + rgb(look.line) * edge
    rgba = np.concatenate([colour * a[..., None], a[..., None]], -1)
    return (rgba * 255 + 0.5).astype(np.uint8), (cv2.GaussianBlur(a, (0, 0), 2.2 * k) * 255 + 0.5).astype(np.uint8)
