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


@functools.lru_cache(maxsize=256)
def _font(path: str, size: float) -> ImageFont.FreeTypeFont:
    cap = -_face(path)[0].getbbox("H", anchor="ls")[1]
    return ImageFont.truetype(path, max(4, round(size * 1000 / cap)))


def measure(text: str, size: float, look: Look) -> tuple[float, float, float, float]:
    """The box round the words from where they start; ``size`` is the height of a capital."""
    font = _font(face_for(text, look.face), size * 4)
    l, t, r, b = font.getbbox(text, anchor="ls")
    more = 0.045 * size + (0.012 * size * len(text) if text[:1] and " " not in text else 0.0)
    return l / 4 - more, t / 4 - more, r / 4 + more, b / 4 + more


def parts(text: str, size: float, role: str, look: Look, k: float) -> list[Part]:
    """Each letter of a number, each word of a label. ``k``: pixels for one unit."""
    up = 1.12 * k
    big = role == "number"
    font = _font(face_for(text, look.face), size * up)
    made, x, pad = [], 0.0, round(PAD * up)
    pieces = list(text) if big else text.split()
    for i, piece in enumerate(pieces):
        l, a, r, b = font.getbbox(piece, anchor="ls")
        mask = Image.new("L", (max(1, r - l) + 2 * pad, max(1, b - a) + 2 * pad), 0)
        ImageDraw.Draw(mask).text((pad - l, pad - a), piece, font=font, fill=255, anchor="ls")
        rgba, shade = _cut(np.asarray(mask, np.float32) / 255, look, big, 40 + i, up, size)
        made.append(Part(rgba, shade, x + (l - pad) / up, (a - pad) / up, up))
        x += font.getlength(piece if big else piece + " ") / up + (0.012 * size if big else 0)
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
        soft = cv2.GaussianBlur(m, (0, 0), (0.7 + 0.9 * heavy) * up)
        gx, gy = cv2.Sobel(soft, cv2.CV_32F, 1, 0) * up, cv2.Sobel(soft, cv2.CV_32F, 0, 1) * up
        lit = np.clip((gx + gy) * 0.55, -0.5, 0.6)  # its edge takes the light from the upper left
        colour = ink[None, None] * (1 + 0.055 * grain[..., None]) + (0.42 * (0.55 + 0.45 * heavy) * lit)[..., None]
        n = max(1, round((3.2 + 4.0 * heavy) * up))
        a = np.maximum(m, cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * n + 1, 2 * n + 1))))
        s = round((2 + 3 * heavy) * up)
        drop = cv2.GaussianBlur(cv2.copyMakeBorder(m, s, 0, s, 0, cv2.BORDER_CONSTANT)[:h, :w], (0, 0), (1.6 + 1.9 * heavy) * up)
        under = rgb(look.back)[None, None] * (1 + 0.05 * grain[..., None]) * (1 - 0.55 * drop[..., None])
        colour = colour * m[..., None] + under * (1 - m[..., None])
    rgba = np.concatenate([np.clip(colour, 0, 1) * a[..., None], a[..., None]], -1)
    far = 0.55 * cv2.GaussianBlur(a, (0, 0), (1.5 + 1.5 * heavy) * up) + 0.45 * cv2.GaussianBlur(a, (0, 0), (4 + 6 * heavy) * up)
    return (rgba * 255 + 0.5).astype(np.uint8), (far * 255 + 0.5).astype(np.uint8)
