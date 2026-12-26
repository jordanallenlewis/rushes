"""Draw one designed thumbnail from a small description (`rushes.thumbs.formats`) and real frames of the recording.

A **design** is a plain dict: the ``format``, its ``words``, the ``pictures`` (a frame, what counts in it, a cut-out when
there is one), the ``side`` the words stand on, and a few numbers a round may turn (`rushes.thumbs.rounds`): how large the
subject is (``share``), how dark the ground behind the words (``ground``), how large the type (``type``). The same design
always gives the same picture, at any size: a cheap look at 480 pixels and the finished one differ only in sharpness.

- **One subject.** The frame is cut so that the face, the thing or the readable part of a screen is large and stands away
  from the words. The frame itself is never stretched.
- **A person stays in the picture they were filmed in.** Their surroundings are turned down and go out of focus behind them;
  the person is not touched. Only ``over`` puts them before another picture of the video: then their light, colour,
  sharpness and grain are moved towards it, the edge is cleaned, and they throw a shadow on it. No pixel of a face is made.
- **The words stand on the picture.** What lies behind them is turned down (or up, on a light wall) just as far as they
  need, in the picture's own hue. No box, outline or glow; the sticker format has a sticker because that is its idea.
- **The corner where the length is shown** (`CORNER`) never carries words.

Invariants:
- A face is only cut, scaled and graded with its picture. Test: tests/test_thumbs_person.py::test_the_face_stays_the_real_one
- Words never lie on a face or in the corner where the length is shown. Test: tests/test_thumbs_design.py::test_words_keep_off_the_face_and_the_length_corner
- The same design gives the same picture. Test: tests/test_thumbs_design.py::test_a_design_draws_the_same_picture_again
"""

from __future__ import annotations

import colorsys
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .band import WHITE, contrast_ratio, dominant_accent, parse_hex
from .compositor import edge_halo
from .lettering import HEAVY, READS, TEXT, Block, accent_of, dark_of, paint, set_words, word_box
from .own import capitals
from .pictures import subject_map
from .staged import clean_edges, key_light, match_light

MARGIN = 0.05  # of the width, on every side
CORNER = (0.8, 0.83)  # right of and below this the length of the video is shown
HEAD_ROOM = 0.35  # of the face's height above its box: hair
SHADOW = 0.45  # how much a person darkens the picture right behind them
LARGE = 3.4  # contrast of a figure as tall as half the picture
READS_WELL = 4.9  # contrast the ground is turned to; `READS` is the least
CLOSEST = {"person": 0.42, "thing": 0.42, "screen": 0.2, "whole": 0.78}  # smallest part of a frame's height that is shown
Box = tuple[float, float, float, float]
# Words that have a colour of their own: ice in orange would say the opposite.
COLD = frozenset("cold colder coldest cool cooler freeze freezes freezing frozen ice icy snow frost winter".split())
HOT = frozenset("hot hotter hottest heat burn burns burning fire flame melts boiling lava".split())


@dataclass
class Drawn:
    image: Image.Image
    words: str
    text: np.ndarray  # where the letters are, 0 to 1
    lines: list[np.ndarray]
    subject: Box | None  # what counts, on the canvas in pixels: x0 y0 x1 y1
    face: Box | None
    metrics: dict[str, Any] = field(default_factory=dict)


@lru_cache(maxsize=24)
def _read(path: str, stamp: int) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), np.uint8)


def read(path: str | Path) -> np.ndarray:
    return _read(str(path), Path(path).stat().st_mtime_ns)


@lru_cache(maxsize=24)
def _read_small(path: str, stamp: int, width: int, cover: bool) -> np.ndarray:
    whole = _read_cut(path, stamp)[1] if cover else _read(path, stamp)
    return cv2.resize(whole, (width, round(whole.shape[0] * width / whole.shape[1])), interpolation=cv2.INTER_AREA)


def _fitting(path: str, width: int, *, cover: bool = False) -> np.ndarray:
    """A frame, or the cover of its cut-out, no larger than a canvas of ``width`` can use: small drafts are quick."""
    stamp = Path(path).stat().st_mtime_ns
    whole = _read_cut(path, stamp)[1] if cover else _read(path, stamp)
    use = width * 9 // 4
    return whole if whole.shape[1] <= use * 1.2 else _read_small(path, stamp, use, cover)


@lru_cache(maxsize=8)
def _read_cut(path: str, stamp: int) -> tuple[np.ndarray, np.ndarray]:
    with Image.open(path) as image:
        rgba = np.asarray(image.convert("RGBA"), np.uint8)
    return rgba[..., :3], rgba[..., 3].astype(np.float32) / 255


def subject_box(rgb: np.ndarray) -> Box:
    """What stands out in a picture, as shares of it (x, y, width, height): the smallest box with most of `subject_map`."""
    where = subject_map(rgb)
    rows, cols = where.sum(axis=1).cumsum(), where.sum(axis=0).cumsum()
    y0, y1 = (float(np.searchsorted(rows, q) / where.shape[0]) for q in (0.12, 0.88))
    x0, x1 = (float(np.searchsorted(cols, q) / where.shape[1]) for q in (0.12, 0.88))
    # the map fades out towards the ends of a thing: an ear or a wing tip lies a little further out
    wide, tall = max(0.08, x1 - x0) * 1.16, max(0.08, y1 - y0) * 1.24
    x0, y0 = max(0.0, (x0 + x1) / 2 - wide / 2), max(0.0, (y0 + y1) / 2 - tall / 2)
    return x0, y0, min(wide, 1 - x0), min(tall, 1 - y0)


def view_of(
    size: tuple[int, int],
    shape: tuple[float, float],
    focus: Box,
    share: float,
    at: tuple[float, float],
    closest: float,
    beyond: tuple[float, float] = (0.0, 0.0),
) -> Box:
    """The part (x, y, width, height, in pixels) of a frame of ``size`` that shows ``focus`` (shares of the frame) at
    ``share`` of the height of a picture with the proportions ``shape``, its middle at ``at`` of that picture. It stays inside
    the frame and is at least ``closest`` of its height, so the picture stays sharp. ``beyond``: how far (of its own width) it
    may reach past the left and the right edge, where `_run_on` goes on with the wall behind the person."""
    width, height = size
    aspect = shape[0] / shape[1]
    most = min(height, width / aspect)
    fw, fh = focus[2] * width, focus[3] * height
    tall = float(np.clip(max(fh / share, fw / (aspect * 0.92)), min(most, closest * height), most))
    wide = tall * aspect
    x = (focus[0] + focus[2] / 2) * width - at[0] * wide
    y = (focus[1] + focus[3] / 2) * height - at[1] * tall
    return float(np.clip(x, -beyond[0] * wide, width - wide + beyond[1] * wide)), float(np.clip(y, 0, height - tall)), wide, tall


def _cut(rgb: np.ndarray, view: Box, size: tuple[int, int]) -> np.ndarray:
    x, y, w, h = view
    image = Image.fromarray(rgb).resize(size, Image.Resampling.LANCZOS, box=(x, y, x + w, y + h), reducing_gap=3.0)
    return np.asarray(image, np.float32) / 255


def _cut_mask(mask: np.ndarray, view: Box, size: tuple[int, int]) -> np.ndarray:
    x, y, w, h = view
    image = Image.fromarray(mask).resize(size, Image.Resampling.BILINEAR, box=(x, y, x + w, y + h))
    return np.clip(np.asarray(image, np.float32), 0, 1)


RUN_ON = 0.42  # of the picture's width: how much of it may be wall that goes on past the frame


def _reach(cover: np.ndarray) -> tuple[float, float]:
    """How far the surroundings may run on past the left and the right edge: not where the person is cut off there."""
    edge = max(2, cover.shape[1] // 200)
    return tuple(0.0 if float((part > 0.5).mean()) > 0.02 else RUN_ON for part in (cover[:, :edge], cover[:, -edge:]))  # type: ignore[return-value]


def _crown(cover: np.ndarray) -> float:
    """Where the head begins, as a share of the frame's height."""
    rows = np.nonzero((cover > 0.5).mean(axis=1) > 0.01)[0]
    return float(rows.min()) / cover.shape[0] if len(rows) else 0.0


def _run_on(rgb: np.ndarray, cover: np.ndarray, view: Box) -> tuple[np.ndarray, np.ndarray, Box]:
    """The frame with its surroundings mirrored past the edge the view reaches over. Only what is out of focus behind the
    person is ever seen of it."""
    left, right = max(0, math.ceil(-view[0])), max(0, math.ceil(view[0] + view[2] - rgb.shape[1]))
    if not left and not right:
        return rgb, cover, view
    pad = ((0, 0), (left, right))
    mirrored = np.pad(cover, pad, mode="symmetric")
    wide = np.pad(rgb, (*pad, (0, 0)), mode="symmetric")
    own = np.zeros_like(mirrored)
    own[:, left : left + rgb.shape[1]] = cover
    ghost = np.where(own > 0, 0, mirrored)  # the person's own mirror image never shows
    if (ghost > 0.02).any():
        hole = cv2.dilate((ghost > 0.02).astype(np.float32), np.ones((25, 25), np.uint8))[..., None]
        person = cv2.dilate((own > 0.02).astype(np.float32), np.ones((25, 25), np.uint8))[..., None]
        base, keep = wide.astype(np.float32), 1 - np.maximum(hole, person)  # nor the person's own colours
        weight = _wide_blur(keep, 90)
        fill = _wide_blur(base * keep, 90) / np.maximum(weight[..., None], 1e-3)
        wide = np.uint8(np.clip(base * (1 - hole) + fill * hole, 0, 255))
    return _plain(wide, left, right), own, (view[0] + left, *view[1:])


def _plain(wide: np.ndarray, left: int, right: int) -> np.ndarray:
    """A plain wall stays plain where it was mirrored: a cable or the leg of a stand in front of it is not shown twice."""
    height, width = wide.shape[:2]
    small = cv2.resize(wide, (max(1, width // 8), max(1, height // 8)), interpolation=cv2.INTER_AREA)
    wall = cv2.medianBlur(small, max(3, min(small.shape[:2]) // 6 | 1))
    outside = np.zeros(width, bool)
    outside[:left], outside[width - right :] = True, True
    small_outside = outside[::8][: small.shape[1]]
    apart = np.abs(small.astype(np.float32) - wall).max(axis=2)[:, small_outside]
    if not apart.size or np.percentile(apart, 85) > 5:
        return wide  # a room with things in it, or a pattern
    near = 48  # the mirrored part goes over into the frame without a step
    ramp = np.ones(width, np.float32)
    ramp[left : width - right] = 0
    if left:
        ramp[:left] = np.clip(np.arange(left, 0, -1) / near, 0, 1)
    if right:
        ramp[width - right :] = np.clip(np.arange(1, right + 1) / near, 0, 1)
    smooth = cv2.resize(wall, (width, height), interpolation=cv2.INTER_CUBIC).astype(np.float32)
    share = ramp[None, :, None]
    return np.uint8(np.clip(wide * (1 - share) + smooth * share + 0.5, 0, 255))


def _onto(box: Box, view: Box, size: tuple[int, int], frame: tuple[int, int]) -> Box:
    """A box in shares of the frame, on the canvas: x0 y0 x1 y1."""
    sx, sy = size[0] / view[2], size[1] / view[3]
    x0, y0 = (box[0] * frame[0] - view[0]) * sx, (box[1] * frame[1] - view[1]) * sy
    return x0, y0, x0 + box[2] * frame[0] * sx, y0 + box[3] * frame[1] * sy


def _luma(rgb: np.ndarray) -> np.ndarray:
    return rgb @ np.array([0.2126, 0.7152, 0.0722], np.float32)


def _smooth(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def tone(rgb: np.ndarray, face: Box | None = None, screen: bool = False) -> np.ndarray:
    """A flat or grey picture gets its full range and its own colours back, a good one is hardly touched. The whole picture
    moves together, so skin keeps its place in it. A recorded screen stays as it is."""
    if screen:
        return rgb
    lab = cv2.cvtColor(rgb.astype(np.float32), cv2.COLOR_RGB2LAB)
    light = lab[..., 0]
    low, high = (float(v) for v in np.percentile(light[::4, ::4], (1, 99)))
    gain = float(np.clip(80 / max(high - low, 1), 1.0, 1.32))
    middle = float(np.median(light[::4, ::4]))
    stretched = np.clip(middle + (light - middle) * gain, 0, None)  # around its own middle: no picture gets darker for it
    over = float(np.percentile(stretched[::4, ::4], 99.5))
    if over > 97:
        stretched = stretched * 97 / over
    unit = np.clip(stretched / 100, 0, 1)
    lab[..., 0] = 100 * (unit + 0.018 * np.sin(2 * math.pi * (unit - 0.5)))
    chroma = np.hypot(lab[..., 1], lab[..., 2])
    typical = float(np.percentile(chroma[::4, ::4], 80))
    lift = float(np.clip(34 / max(typical, 8), 1.04, 1.3))
    hue = np.degrees(np.arctan2(lab[..., 2], lab[..., 1]))
    skin = np.clip(1 - np.abs(hue - 52) / 38, 0, 1) * np.clip(chroma / 12, 0, 1)
    lab[..., 1:] *= (1 + (lift - 1) * (1 - 0.75 * skin) * np.clip(1.6 - chroma / 60, 0, 1))[..., None]
    out = np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0, 1)
    if face is not None:  # a dark face comes up to where a person is easy to see, with its surroundings
        x0, y0, x1, y1 = (max(0, round(v)) for v in face)
        patch = _luma(out[y0:y1, x0:x1])
        if patch.size and (middle := float(np.median(patch))) < 0.34:
            out = out ** float(np.clip(math.log(0.36) / math.log(max(middle, 0.05)), 0.72, 1.0))
    return out


def grain_of(rgb: np.ndarray) -> float:
    """How strong the grain of a picture is (0 to 1 scale), from its evenest parts."""
    gray = _luma(rgb)
    rough = np.abs(gray[1:-1, 1:-1] * 4 - gray[:-2, 1:-1] - gray[2:, 1:-1] - gray[1:-1, :-2] - gray[1:-1, 2:])
    tiles = cv2.resize(rough, (48, 27), interpolation=cv2.INTER_AREA)
    return float(np.quantile(tiles, 0.2)) / 0.7979 / math.sqrt(20)


def add_grain(rgb: np.ndarray, amount: float, where: np.ndarray | float = 1.0) -> np.ndarray:
    if amount < 0.0015:
        return rgb
    noise = np.random.default_rng(7).normal(0, min(amount, 0.03), rgb.shape[:2]).astype(np.float32)
    return np.clip(rgb + (noise * where)[..., None], 0, 1)


def sharp_of(rgb: np.ndarray, where: np.ndarray | None = None) -> float:
    """Fine detail of a picture (or of the part ``where``): low when it is out of focus."""
    fine = np.abs(cv2.Laplacian(_luma(rgb), cv2.CV_32F))
    if where is not None:
        fine = fine[where > 0.9] if (where > 0.9).any() else fine
    return float(np.quantile(fine, 0.95))


def _wide_blur(image: np.ndarray, sigma: float) -> np.ndarray:
    """A strong blur, made small: at this width nobody can tell, and it takes a fraction of the time."""
    step = max(1, int(sigma / 4))
    if step < 2:
        return cv2.GaussianBlur(image, (0, 0), sigma)
    height, width = image.shape[:2]
    small = cv2.resize(image, (max(8, width // step), max(8, height // step)), interpolation=cv2.INTER_AREA)
    return cv2.resize(cv2.GaussianBlur(small, (0, 0), sigma / step), (width, height), interpolation=cv2.INTER_CUBIC)


def _background(rgb: np.ndarray, alpha: np.ndarray, blur: float) -> np.ndarray:
    """What is behind the person, out of focus, without the person's own colours in it."""
    keep = (1 - cv2.dilate(alpha, np.ones((5, 5), np.uint8)))[..., None]
    weight = _wide_blur(keep, blur)
    if weight.ndim == 2:
        weight = weight[..., None]
    soft = _wide_blur(rgb * keep, blur) / np.maximum(weight, 1e-3)
    wide = _wide_blur(rgb * keep, blur * 6)
    wide_weight = _wide_blur(keep, blur * 6)
    wide = wide / np.maximum(wide_weight[..., None] if wide_weight.ndim == 2 else wide_weight, 1e-3)
    sure = np.clip(weight * 12, 0, 1)
    return np.clip(soft * sure + wide * (1 - sure), 0, 1)


class Canvas:
    """A picture being made: what is drawn, what the person covers, and where things are."""

    def __init__(self, size: tuple[int, int], design: dict):
        self.size, self.design = size, design
        self.width, self.height = size
        self.rgb = np.zeros((size[1], size[0], 3), np.float32)
        self.cut = False  # the person is cut out of their surroundings
        self.keep = np.zeros((size[1], size[0]), np.float32)  # what the ground behind words leaves alone
        self.subject: Box | None = None
        self.face: Box | None = None
        self.masks: list[np.ndarray] = []
        self.said: list[str] = []
        self.margin = MARGIN * size[0]
        self.notes: dict[str, Any] = {}
        self.plate: np.ndarray | None = None  # what is behind a person, treated like the picture: shows a halo
        self.alpha: np.ndarray | None = None
        self.where: np.ndarray | None = None  # what the picture is about, before any word or shade
        self.inked: list[Box] = []
        self.band = ""  # on an upright picture: "top" or "bottom", where the words are

    # -- pictures -------------------------------------------------------------------------------------------------------
    # A frame larger than twice the canvas is made smaller once, not in every step.
    def picture(
        self, picture: dict, share: float, at: tuple[float, float], part: Box | None = None
    ) -> tuple[np.ndarray, np.ndarray | None, Box, Box | None]:
        """A frame cut for ``part`` of the canvas (x0 y0 x1 y1 in pixels, the whole by default): its pixels, the person's
        cover, and where what counts and the face are."""
        x0, y0, x1, y1 = part or (0, 0, self.width, self.height)
        size = max(8, round(x1 - x0)), max(8, round(y1 - y0))
        kind = picture.get("kind") or "thing"
        source = _fitting(str(picture["path"]), self.width)
        frame = source.shape[1], source.shape[0]
        focus = tuple(picture.get("focus") or (0.2, 0.2, 0.6, 0.6))
        cover = None
        if picture.get("cutout"):
            cover = _fitting(str(picture["cutout"]), self.width, cover=True)
            cover = cover if cover.shape == source.shape[:2] else None
        view = view_of(frame, size, focus, share, at, CLOSEST[kind], _reach(cover) if cover is not None else (0.0, 0.0))
        if kind == "person":  # all of the hair stays in the picture
            top = _crown(cover) * frame[1] if cover is not None else (focus[1] - HEAD_ROOM * focus[3]) * frame[1]
            view = view[0], float(np.clip(min(view[1], top - 0.03 * view[3]), 0, frame[1] - view[3])), view[2], view[3]
        if picture.get("view"):  # a part that was chosen already (a screen that was read)
            vx, vy, vw, vh = picture["view"]
            view = view_of(frame, size, (vx, vy, vw, vh), 1.0, (0.5, 0.5), 0.05)
        if cover is None:
            rgb, alpha = _cut(source, view, size), None
        else:
            wide, own, inside = _run_on(source, cover, view)
            rgb, alpha = _cut(wide, inside, size), _cut_mask(own, inside, size)
        spot = _onto(focus, view, size, frame)
        spot = spot[0] + x0, spot[1] + y0, spot[2] + x0, spot[3] + y0
        face = _onto(tuple(picture["face"]), view, size, frame) if picture.get("face") else None
        face = (face[0] + x0, face[1] + y0, face[2] + x0, face[3] + y0) if face else None
        local = (face[0] - x0, face[1] - y0, face[2] - x0, face[3] - y0) if face else None
        rgb = tone(rgb, local, kind == "screen")
        if view[3] > size[1] * 1.1:  # made smaller: the detail that is lost comes back a little
            soft = cv2.GaussianBlur(rgb, (0, 0), max(0.6, size[1] / 900))
            rgb = np.clip(rgb + 0.35 * (rgb - soft), 0, 1)
        return rgb, alpha, spot, face

    def scene(self, picture: dict, share: float, at: tuple[float, float], depth: float = 0.5) -> None:
        """The whole canvas is one frame. With a cut-out, the surroundings go out of focus behind the person."""
        rgb, alpha, self.subject, self.face = self.picture(picture, share, at)
        if alpha is not None and depth > 0:
            behind = _background(rgb, alpha, max(1.0, depth * self.width / 90))
            behind = add_grain(behind, grain_of(rgb))
            self.plate, self.alpha = behind, alpha
            rgb = behind * (1 - alpha[..., None]) + rgb * alpha[..., None]
            self.keep = np.maximum(self.keep, alpha)
            self.cut = True
        elif self.face is not None:
            self.keep = np.maximum(self.keep, self._around(self.face))
        elif picture.get("kind") == "thing" and self.subject is not None:
            self.keep = np.maximum(self.keep, 0.75 * self._spot(self.subject))
        self.rgb = rgb
        self.hides([])

    def _around(self, face: Box) -> np.ndarray:
        """A soft shape around the head and the shoulders, where no cut-out says where the person ends."""
        mask = np.zeros((self.height, self.width), np.uint8)
        x0, y0, x1, y1 = face
        w, h, cx = x1 - x0, y1 - y0, (x0 + x1) / 2
        cv2.ellipse(mask, (round(cx), round(y0 + 0.45 * h)), (round(0.72 * w), round(0.86 * h)), 0, 0, 360, 255, -1)
        cv2.ellipse(mask, (round(cx), round(y1 + 1.5 * h)), (round(1.45 * w), round(1.35 * h)), 0, 0, 360, 255, -1)
        return cv2.GaussianBlur(mask.astype(np.float32) / 255, (0, 0), 0.22 * w)

    def _spot(self, box: Box) -> np.ndarray:
        yy, xx = np.mgrid[0 : self.height, 0 : self.width].astype(np.float32)
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        r = np.hypot((xx - cx) / max(8, 0.62 * (box[2] - box[0])), (yy - cy) / max(8, 0.62 * (box[3] - box[1])))
        return _smooth(1.6 - r)

    def spotlight(self, amount: float) -> None:
        """Turn down what is not the subject."""
        if self.subject is None or amount <= 0:
            return
        lit = np.maximum(self._spot(self.subject), self.keep)
        dark = np.asarray(dark_of(np.uint8(self.rgb * 255)), np.float32) / 255
        cover = (amount * (1 - lit))[..., None]
        self.rgb = self.rgb * (1 - cover) + dark * cover * 0.6

    def person_over(self, person: dict, backdrop: dict, share: float, at: tuple[float, float], depth: float) -> None:
        """The person, cut out of their own frame, before another picture of the video."""
        side = "left" if at[0] > 0.5 else "right"
        back, _a, _s, _f = self.picture(backdrop, 0.62, (0.36 if side == "left" else 0.64, 0.46))
        cut_rgb, cover = _read_cut(str(person["cutout"]), Path(person["cutout"]).stat().st_mtime_ns)
        h, w = cover.shape
        x, y, fw, fh = (v * s for v, s in zip(person["face"], (w, h, w, h), strict=True))
        scale = share * self.height / fh
        ox, oy = at[0] * self.width - (x + fw / 2) * scale, at[1] * self.height - (y + fh / 2) * scale
        rows = np.nonzero((cover > 0.5).any(axis=1))[0]
        low = (rows.max() + 1) * scale + oy
        if low < self.height:  # the shoulders always run off the lower edge
            oy += self.height - low + 2
        matrix = np.float32([[scale, 0, ox], [0, scale, oy]])
        how = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
        rgb = np.clip(cv2.warpAffine(cut_rgb.astype(np.float32) / 255, matrix, self.size, flags=how), 0, 1)
        alpha = np.clip(cv2.warpAffine(cover, matrix, self.size, flags=cv2.INTER_LINEAR), 0, 1)
        face = x * scale + ox, y * scale + oy, fw * scale, fh * scale
        rgb, alpha = clean_edges(rgb, alpha, face)
        blur = max(1.0, depth * self.width / 110)
        soft = cv2.GaussianBlur(back, (0, 0), blur)
        ellipse = np.zeros(alpha.shape, np.uint8)
        centre = round(face[0] + fw * scale / 2), round(face[1] + fh * scale / 2)
        cv2.ellipse(ellipse, centre, (max(1, round(face[2] / 2)), max(1, round(face[3] / 2))), 0, 0, 360, 1, -1)
        zone = cv2.GaussianBlur(ellipse.astype(np.float32), (0, 0), max(1.0, face[2] * 0.08))
        direction, key = key_light(soft)
        near = cv2.dilate((alpha > 0.5).astype(np.uint8), np.ones((31, 31), np.uint8)).astype(bool) & (alpha < 0.05)
        ambient = soft[near].mean(axis=0) if near.any() else soft.reshape(-1, 3).mean(axis=0)
        rgb, moved = match_light(rgb, alpha, zone, ambient, direction, key, face[2])
        shadow = cv2.GaussianBlur(alpha, (0, 0), 0.022 * self.width)
        shift = np.float32([[1, 0, -direction * 0.016 * self.width], [0, 1, 0.03 * self.height]])
        shadow = cv2.warpAffine(shadow, shift, self.size, borderMode=cv2.BORDER_REPLICATE)
        soft = soft * (1 - SHADOW * shadow[..., None])
        inside = cv2.distanceTransform((alpha > 0.5).astype(np.uint8), cv2.DIST_L2, 5)
        wrap = np.clip(1 - inside / max(2.0, 0.03 * face[2]), 0, 1) * alpha * 0.2 * (1 - zone)
        rgb = rgb * (1 - wrap[..., None]) + cv2.GaussianBlur(soft, (0, 0), 0.012 * self.width) * wrap[..., None]
        grain = max(grain_of(rgb * (alpha > 0.95)[..., None]) if (alpha > 0.95).any() else 0.0, grain_of(back))
        soft = add_grain(soft, grain)
        self.plate, self.alpha = soft, alpha
        self.rgb = soft * (1 - alpha[..., None]) + rgb * alpha[..., None]
        self.keep, self.cut = alpha, True
        self.face = face[0], face[1], face[0] + face[2], face[1] + face[3]
        self.subject = self.face
        self.notes.update(light=moved, grain=round(grain, 4), over=True)

    # -- words ----------------------------------------------------------------------------------------------------------
    def ground(
        self, box: Box, edge: str, face_free: bool = True, least: float = 0.12, within: np.ndarray | None = None
    ) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
        """Turn the picture down (or up) where the words go, from the ``edge`` they stand at, just as far as they need.
        Returns the colour of the words and what they stand on."""
        x0, y0, x1, y1 = box
        edge = self.band or edge if edge in ("left", "right") else edge
        yy, xx = np.mgrid[0 : self.height, 0 : self.width].astype(np.float32)
        far = 0.46 * self.width  # a long, soft fall: no edge of a dark patch shows
        if edge == "left":
            mask = _smooth(1 - (xx - x1 + 0.05 * far) / far)
        elif edge == "right":
            mask = _smooth(1 - (x0 - xx + 0.05 * far) / far)
        elif edge == "spot":  # only around the words
            mask = _smooth(1 - self._off(box) * 0.9)
        elif edge == "top":
            mask = _smooth(1 - (yy - y1) / (0.3 * self.height))
        else:
            free = 0.3 * self.height
            if self.face is not None:  # the words stand on the clothes, and the face keeps its light
                free = min(free, max(0.02 * self.height, y0 - self.face[3]))
            mask = _smooth(1 - (y0 - yy) / free)
        keep = np.clip(self.keep, 0, 1)
        if self.band == "bottom" and self.face is not None:
            pass
        elif face_free and self.cut:  # behind a person all of it goes down together: half a dark room looks wrong
            mask = np.maximum(mask, 0.62) * (1 - keep)
        elif face_free and self.face is not None:
            mask = mask * (1 - 0.92 * keep)
        elif face_free:  # a thing: the words come first where both want the place
            mask = mask * (1 - 0.92 * keep * _smooth(self._off(box)))
        mask = mask if within is None else mask * within
        area = np.s_[max(0, round(y0)) : max(1, round(y1)), max(0, round(x0)) : max(1, round(x1))]
        dark = np.asarray(dark_of(np.uint8(np.clip(self.rgb, 0, 1) * 255)), np.float32) / 255
        light = np.clip(self.rgb[area].reshape(-1, 3).mean(axis=0) * 0.25 + 0.75, 0, 1)
        ink = tuple(int(v * 255) for v in dark)
        extra = float(self.design.get("ground") or 0.0)

        def turned(to: np.ndarray, amount: float, what: np.ndarray | None = None) -> np.ndarray:
            cover = (amount * mask)[..., None]
            return (self.rgb if what is None else what) * (1 - cover) + to * cover

        here, share = self.rgb[area], mask[area][..., None]

        def reads(to: np.ndarray, amount: float, colour: tuple[int, int, int], worst: float) -> float:
            """The contrast of the words when the picture is turned so far; only the part behind them is worked out."""
            cover = amount * share
            part = cv2.resize(here * (1 - cover) + to * cover, (24, 24), interpolation=cv2.INTER_AREA).reshape(-1, 3)
            at = np.argsort(_luma(part))[round(worst * (len(part) - 1))]
            return contrast_ratio(colour, tuple(int(v) for v in part[at] * 255))  # type: ignore[arg-type]

        def need(to: np.ndarray, colour: tuple[int, int, int], worst: float) -> float:
            return next((a for a in np.arange(0.0, 0.96, 0.06) if reads(to, a, colour, worst) >= READS_WELL), 0.95)

        for_white, for_ink = need(dark, WHITE, 0.96), need(light, ink, 0.04)
        plain = float(_luma(self.rgb[area]).std()) < 0.15
        up = for_ink <= 0.5 and for_ink < for_white and plain and self.design.get("ink") != "white"
        amount = min(0.95, (for_ink if up else max(for_white, least)) + extra)
        if self.plate is not None:
            self.plate = turned(light if up else dark, amount, self.plate)
        self.rgb = turned(light if up else dark, amount)
        on = np.quantile(self.rgb[area].reshape(-1, 3), 0.1 if up else 0.9, axis=0)
        self.notes.update(ground="light" if up else "dark", ground_amount=round(float(amount), 2))
        return (ink if up else WHITE), tuple(int(v * 255) for v in on)  # type: ignore[return-value]

    def _off(self, box: Box) -> np.ndarray:
        """0 in the box, 1 a good way outside it."""
        yy, xx = np.mgrid[0 : self.height, 0 : self.width].astype(np.float32)
        away = np.hypot(np.maximum(np.maximum(box[0] - xx, xx - box[2]), 0), np.maximum(np.maximum(box[1] - yy, yy - box[3]), 0))
        return away / (0.12 * self.width)

    def accent(self, behind: tuple[int, int, int], least: float = READS) -> tuple[int, int, int]:
        light = self.notes.get("ground") == "light"
        if not self.design.get("accent") or self.design["accent"] == "auto":
            words = {part.lower() for word in self.design.get("words") or [] for part in str(word).split()}
            if words & COLD and not (words & HOT and self.design["format"] != "contrast"):
                return accent_of(np.zeros((9, 16, 3), np.uint8), behind, "#3f9bff", on_light=light, least=least)
        return accent_of(np.uint8(np.clip(self.rgb, 0, 1) * 255), behind, self.design.get("accent"), on_light=light, least=least)

    def hides(self, boxes: list[Box]) -> float:
        """How much of what the picture is about lies under words (0 to 1). A person has a cut-out and a face for that."""
        if self.face is not None or "panel" in self.notes or self.notes.get("halves"):
            return 0.0
        if self.where is None:
            self.where = subject_map(np.uint8(np.clip(self.rgb, 0, 1) * 255))
        rows, cols = self.where.shape
        cover = np.zeros(self.where.shape, bool)
        for x0, y0, x1, y1 in boxes:
            cover[
                max(0, round(y0 / self.height * rows)) : round(y1 / self.height * rows),
                max(0, round(x0 / self.width * cols)) : round(x1 / self.width * cols),
            ] = True
        return float(self.where[cover].sum())

    def ground_for(self, box: Box, edge: str, **how: Any) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
        """The ground for words with a large figure: turned a little further when the accent would have to go pale on it.
        Returns the colour of the words and the accent."""
        before = self.rgb, self.plate
        extra = float(self.design.get("ground") or 0.0)
        for more in (0.0, 0.14, 0.28):
            self.rgb, self.plate = before
            self.design = {**self.design, "ground": extra + more}
            colour, behind = self.ground(box, edge, **how)
            accent = self.accent(behind, LARGE)
            if self.notes.get("ground") == "light" or max(accent) - min(accent) >= 0.55 * max(accent):
                break
        self.design = {**self.design, "ground": extra}
        return colour, accent

    def halo(self) -> None:
        """Measured before the words are drawn: a light rim around a cut-out person."""
        if self.plate is not None and self.alpha is not None and "edge_halo" not in self.notes:
            ring = 6.0 * self.width / 1280
            self.notes["edge_halo"] = edge_halo(np.clip(self.rgb, 0, 1), np.clip(self.plate, 0, 1), self.alpha, max(1.5, ring))

    def write(self, block: Block, at: tuple[float, float], colours: list[tuple[int, int, int]]) -> None:
        self.halo()
        for line, mask, colour, box in zip(
            block.lines, paint(block, at, (self.height, self.width)), colours, block.boxes, strict=True
        ):
            self.rgb = self.rgb * (1 - mask[..., None]) + np.asarray(colour, np.float32) / 255 * mask[..., None]
            self.masks.append(mask)
            self.said.append(line)
            self.inked.append((at[0] + box[0], at[1] + box[1], at[0] + box[2], at[1] + box[3]))

    def beside_face(self, side: str) -> float:
        """The free width between a face and the margin on one side."""
        if self.face is None:
            return float(self.width)
        pad = 0.16 * (self.face[2] - self.face[0]) + 0.012 * self.width
        return (self.face[0] - pad if side == "left" else self.width - self.face[2] - pad) - self.margin

    def column(self, side: str, wide: float) -> Box:
        """The room for words on one side: never on the face, never in the corner where the length is shown."""
        if self.upright:
            return self._across()
        x0, x1 = (self.margin, wide * self.width) if side == "left" else ((1 - wide) * self.width, self.width - self.margin)
        if self.face is not None and not self.design.get("words_over_face"):
            pad = 0.16 * (self.face[2] - self.face[0]) + 0.012 * self.width
            if side == "left" and self.face[0] > 0.24 * self.width:
                x1 = min(x1, self.face[0] - pad)
            elif side == "right" and self.face[2] < 0.76 * self.width:
                x0 = max(x0, self.face[2] + pad)
        elif (panel := self.notes.get("panel")) is not None:  # never over the text of a screen
            x0, x1 = (
                (x0, min(x1, panel[0] - 0.012 * self.width)) if side == "left" else (max(x0, panel[2] + 0.012 * self.width), x1)
            )
        elif self.subject is not None:  # a thing that stands aside keeps its place
            if side == "left" and self.subject[0] > 0.42 * self.width:
                x1 = min(x1, self.subject[0] + 0.06 * self.width)
            elif side == "right" and self.subject[2] < 0.58 * self.width:
                x0 = max(x0, self.subject[2] - 0.06 * self.width)
        low = self.height - self.margin if side == "left" else CORNER[1] * self.height - 0.01 * self.height
        return x0, self.margin, x1, low

    @property
    def upright(self) -> bool:
        return self.height > 1.15 * self.width

    def _across(self) -> Box:
        """The room for words on an upright picture: the whole width, above what counts or below it, where there is more."""
        top, low = self.margin, CORNER[1] * self.height
        panel = self.notes.get("panel")
        about = self.face or panel or self.subject
        if about is None:
            about = (0.0, 0.42 * self.height, 0.0, float(self.height))
        tall = about[3] - about[1]
        hair, chin = (HEAD_ROOM * tall, 0.14 * tall) if self.face else (0.02 * self.height, 0.02 * self.height)
        above, below = about[1] - hair - top, low - about[3] - chin
        self.band = "top" if above >= below or panel else "bottom"
        # a thing that fills the picture gives way; beside a face that fills it the words stay small, and the bar says no
        least = (0.08 if self.face else 0.24) * self.height
        if self.band == "top":
            return self.margin, top, self.width - self.margin, top + max(above, least)
        return self.margin, low - max(below, least), self.width - self.margin, low

    def finish(self) -> Drawn:
        self.halo()
        image = Image.fromarray(np.uint8(np.clip(self.rgb, 0, 1) * 255 + 0.5))
        if self.inked:
            self.notes["hides"] = round(self.hides(self.inked), 3)
        text = np.maximum.reduce(self.masks) if self.masks else np.zeros((self.height, self.width), np.float32)
        subject, face = self.subject, self.face
        metrics = {"format": self.design["format"], "words": len(" ".join(self.said).split()), **self.notes}
        metrics["ink"] = [[round(v, 1) for v in box] for box in self.inked]
        return Drawn(image, " ".join(self.said), text, self.masks, subject, face, metrics)


def _beside(canvas: Canvas, side: str, room: Box, top: float, low: float) -> float:
    """How wide words between ``top`` and ``low`` may be before they reach the person's shoulders."""
    if not canvas.cut or canvas.upright:
        return room[2] - room[0]
    rows = canvas.keep[max(0, round(top)) : max(1, round(low))]
    columns = np.nonzero((rows > 0.35).any(axis=0))[0]
    pad = 0.012 * canvas.width
    if not len(columns):
        return room[2] - room[0]
    if side == "left":
        ahead = columns[columns > room[0] + 0.1 * canvas.width]
        return max(0.16 * canvas.width, min(room[2], (ahead.min() if len(ahead) else room[2]) - pad) - room[0])
    behind = columns[columns < room[2] - 0.1 * canvas.width]
    return max(0.16 * canvas.width, room[2] - max(room[0], (behind.max() if len(behind) else room[0]) + pad))


def _place(block: Block, room: Box, up: float = 0.46) -> tuple[float, float]:
    """The corner of a block in its room: on the margin, a little above the middle."""
    return room[0], room[1] + max(0.0, (room[3] - room[1] - block.height) * up)


def _opposite(side: str) -> str:
    return "right" if side == "left" else "left"


def _subject_at(side: str, picture: dict, share: float) -> tuple[float, float]:
    """Where the subject's middle goes when the words stand on ``side``: a face with room for its hair."""
    x = 0.735 if side == "left" else 0.265
    return x, (max(0.43, 0.025 + (0.5 + HEAD_ROOM) * share) if picture.get("kind") == "person" else 0.5)


LEAST_ROOM = 0.32  # of the width: words need this much beside a face


def _stage(canvas: Canvas, design: dict, share: float, side: str) -> str:
    """The picture of a design whose words stand on one side. Returns the side: the other one when a face that cannot be
    moved (no cut-out, or it stands at the edge) leaves no room on the wanted one."""
    first = design["pictures"][0]
    share = share * float(design.get("share") or 1.0)
    at = _subject_at(side, first, share) if not canvas.upright else (0.5, 0.42 if first.get("kind") == "person" else 0.62)
    if first.get("kind") == "screen":
        _panel(canvas, first, _opposite(side))
        return side
    if design.get("over") and first.get("cutout") and len(design["pictures"]) > 1:
        canvas.person_over(first, design["pictures"][1], share, at, float(design.get("depth", 0.35)))
        return side
    canvas.scene(first, share, at, float(design.get("depth", 0.5)))
    if canvas.face is not None and not canvas.upright:
        room = canvas.beside_face(side)
        if room < LEAST_ROOM * canvas.width:
            other = _opposite(side)
            before = canvas.rgb, canvas.keep, canvas.subject, canvas.face, canvas.cut, canvas.plate, canvas.alpha
            canvas.keep = np.zeros_like(canvas.keep)
            canvas.scene(first, share, _subject_at(other, first, share), float(design.get("depth", 0.5)))
            if canvas.beside_face(other) > room:
                canvas.notes["side"] = other
                return other
            canvas.rgb, canvas.keep, canvas.subject, canvas.face, canvas.cut, canvas.plate, canvas.alpha = before
    return side


def _panel(canvas: Canvas, picture: dict, side: str) -> None:
    """A recorded screen as an object: the part that counts, large and a little turned, on the screen's own colour."""
    source = read(picture["path"])
    small = cv2.resize(source, (64, 36), interpolation=cv2.INTER_AREA).reshape(-1, 3)
    bins = (small // 24).astype(int) @ np.array([121, 11, 1])
    common = small[bins == np.bincount(bins).argmax()].mean(axis=0)
    lab = cv2.cvtColor(np.uint8([[common]]), cv2.COLOR_RGB2LAB)[0, 0].astype(np.float32)
    lit = lab[0] > 140
    lab[0] = 226 if lit else 34
    lab[1:] = 128 + np.clip((lab[1:] - 128) * 1.6, -26, 26)
    if canvas.design.get("paper") == "colour":  # another thumbnail stands on the dark one: a strong colour of this screen
        lit = False
        hue = colorsys.rgb_to_hsv(*(v / 255 for v in dominant_accent(source) or (40, 90, 235)))[0]
        lab = cv2.cvtColor(np.uint8([[[round(v * 255) for v in colorsys.hsv_to_rgb(hue, 0.82, 0.8)]]]), cv2.COLOR_RGB2LAB)[
            0, 0
        ].astype(np.float32)
        lab[0] = 92  # dark enough for white words
        if canvas.design.get("accent") in (None, "auto"):
            canvas.design = {**canvas.design, "accent": "#ffffff" if 0.08 < hue < 0.2 else "#ffd21f"}
    ground = cv2.cvtColor(np.uint8([[np.clip(lab, 0, 255)]]), cv2.COLOR_LAB2RGB)[0, 0].astype(np.float32) / 255
    xx = np.linspace(0, 1, canvas.width, dtype=np.float32)[None, :, None]
    yy = np.linspace(0, 1, canvas.height, dtype=np.float32)[:, None, None]
    glow = np.exp(-(((xx - (0.72 if side == "right" else 0.28)) / 0.5) ** 2) - ((yy - 0.45) / 0.7) ** 2)
    canvas.rgb = np.clip(
        ground * (1 + (0.05 if lit else 0.35 if canvas.design.get("paper") else 0.9) * glow) + (0 if lit else 0.012) * glow, 0, 1
    ) * np.ones_like(canvas.rgb)
    w, h = round(canvas.width * 0.56), round(canvas.height * 0.74)
    if canvas.upright:
        w, h = round(canvas.width * 0.88), round(canvas.height * 0.5)
    frame = source.shape[1], source.shape[0]
    focus = tuple(picture.get("focus") or (0.2, 0.2, 0.6, 0.6))
    fx, fy, fw, fh = focus
    aspect = w / h
    wide = float(np.clip(fw * frame[0] * 1.22, 0.2 * frame[0], min(frame[0], frame[1] * aspect)))
    tall = wide / aspect
    x = float(np.clip(fx * frame[0] - 0.06 * wide, 0, frame[0] - wide))
    y = float(np.clip((fy + fh / 2) * frame[1] - 0.42 * tall, 0, frame[1] - tall))
    part = _cut(source, (x, y, wide, tall), (w, h))
    radius = max(3, round(0.018 * canvas.width))
    shape = Image.new("L", (w, h), 0)
    ImageDraw.Draw(shape).rounded_rectangle((0, 0, w - 1, h - 1), radius, fill=255)
    angle = 3.0 if side == "right" else -3.0
    cx = canvas.width * (0.735 if side == "right" else 0.265)
    cy = canvas.height * 0.5
    if canvas.upright:
        cx, cy = canvas.width * 0.5, canvas.height * 0.64
    turn = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    turn[:, 2] += (cx - w / 2, cy - h / 2)
    size = canvas.size
    cover = cv2.warpAffine(np.asarray(shape, np.float32) / 255, turn, size, flags=cv2.INTER_LINEAR)
    pixels = cv2.warpAffine(part, turn, size, flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    shadow = cv2.GaussianBlur(cover, (0, 0), 0.02 * canvas.width)
    shadow = cv2.warpAffine(shadow, np.float32([[1, 0, 0], [0, 1, 0.025 * canvas.height]]), size)
    canvas.rgb = canvas.rgb * (1 - (0.2 if lit else 0.55) * shadow[..., None])
    canvas.rgb = canvas.rgb * (1 - cover[..., None]) + np.clip(pixels, 0, 1) * cover[..., None]
    canvas.keep = np.maximum(canvas.keep, cover)
    corners = np.array(
        [
            [(fx * frame[0] - x) * w / wide, (fy * frame[1] - y) * h / tall],
            [((fx + fw) * frame[0] - x) * w / wide, ((fy + fh) * frame[1] - y) * h / tall],
        ]
    )
    spots = (turn[:, :2] @ corners.T + turn[:, 2:]).T
    canvas.subject = float(spots[:, 0].min()), float(spots[:, 1].min()), float(spots[:, 0].max()), float(spots[:, 1].max())
    canvas.notes["panel"] = [round(cx - w / 2), round(cy - h / 2), round(cx + w / 2), round(cy + h / 2)]


# -- the formats --------------------------------------------------------------------------------------------------------
def _stacked(canvas: Canvas, parts: list[tuple[list[str], Any, float, bool]], side: str, wide: float) -> None:
    """Blocks of type under each other on one margin: ``(words, face, tallest line, accent)``."""
    room = canvas.column(side, wide)
    scale = float(canvas.design.get("type") or 1.0)
    gap = (0.02 if canvas.upright else 0.045) * canvas.height
    most = room[3] - room[1]
    tallest = [part[2] * scale * canvas.height for part in parts]
    widths, top = [room[2] - room[0]] * len(parts), room[1]
    for _again in range(40):
        blocks = [
            set_words(words, face, width, most, most_lines=1 if marked else 3, line_height=tall)
            for (words, face, _t, marked), tall, width in zip(parts, tallest, widths, strict=True)
        ]
        total = sum(block.height for block in blocks) + gap * (len(blocks) - 1)
        if total > most:
            tallest = [tall * 0.94 for tall in tallest]
            gap *= 0.94 if canvas.upright else 1.0
            continue
        top, low = room[1] + (most - total) * 0.46, 0.0
        free = []
        for block in blocks:
            low = (low or top) + block.height
            free.append(_beside(canvas, side, room, low - block.height, low))
            low += gap
        if all(block.width <= width + 1 for block, width in zip(blocks, free, strict=True)):
            break
        widths = [min(old, new) for old, new in zip(widths, free, strict=True)]
    left = room[0] if side == "left" else room[2] - max(block.width for block in blocks)
    room = left, room[1], room[2], room[3]
    box = room[0], top, room[0] + max(block.width for block in blocks), top + total
    colour, accent = canvas.ground_for(box, side)
    for block, (_w, _f, _t, marked) in zip(blocks, parts, strict=True):
        canvas.write(block, (room[0], top), [accent if marked else colour] * len(block.lines))
        top += block.height + gap
    canvas.notes["accent"] = "#{:02x}{:02x}{:02x}".format(*accent)


def draw_number(canvas: Canvas, design: dict) -> None:
    side = design.get("side") or "left"
    side = _stage(canvas, design, 0.46 if design["pictures"][0].get("kind") == "person" else 0.72, side)
    parts: list[tuple[list[str], Any, float, bool]] = []
    small = 0.112
    if design.get("before"):
        words = design["before"].split()
        parts.append((words if design.get("exact") else sentence(words), TEXT, small, False))
    parts.append(([_big(design, design["figure"])], HEAVY, 0.5, True))
    if design.get("unit"):
        parts.append(([_big(design, word) for word in design["unit"].split()], HEAVY, 0.17, False))
    if design.get("after"):
        parts.append((design["after"].split(), TEXT, small, False))
    _stacked(canvas, parts, side, 0.54)


def draw_statement(canvas: Canvas, design: dict) -> None:
    side = design.get("side") or "left"
    side = _stage(canvas, design, 0.48 if design["pictures"][0].get("kind") == "person" else 0.72, side)
    room = canvas.column(side, 0.56)
    words = [str(word) for word in design["words"]] if design.get("exact") else sentence(design["words"])
    scale = float(design.get("type") or 1.0)
    block, at = _column_block(canvas, words, TEXT, side, room, (room[3] - room[1]) * min(1.0, 0.86 * scale), 0.15 * scale)
    box = at[0], at[1], at[0] + block.width, at[1] + block.height
    colour, behind = canvas.ground(box, side)
    accent = canvas.accent(behind)
    canvas.write(block, at, [colour] * len(block.lines))
    key = int(design["mark"]) if design.get("mark") is not None else -1
    if key >= 0 and (under := word_box(block, key)) is not None:
        _underline(canvas, (at[0] + under[0], at[1] + under[1], at[0] + under[2], at[1] + under[3]), block.size, accent)
    canvas.notes["accent"] = "#{:02x}{:02x}{:02x}".format(*accent)


def _big(design: dict, word: object) -> str:
    """A word of a heavy line: in capitals, but as it was typed when a person typed it."""
    return str(word) if design.get("exact") else capitals(str(word))


def sentence(words: list[str]) -> list[str]:
    """Words in sentence case: the first letter is a capital, the rest as they are written."""
    return [str(word)[:1].upper() + str(word)[1:] if index == 0 else str(word) for index, word in enumerate(words)]


def _column_block(
    canvas: Canvas, words: list[str], face: Any, side: str, room: Box, height: float, line: float, lines: int = 4
) -> tuple[Block, tuple[float, float]]:
    """One block of words in the room beside the subject, clear of the person's shoulders, and where it goes."""
    width = room[2] - room[0]
    for _again in range(6):
        block = set_words(words, face, width, height, most_lines=lines, line_height=line * canvas.height)
        at = _place(block, room)
        free = _beside(canvas, side, room, at[1], at[1] + block.height)
        if block.width <= free + 1:
            break
        width = min(width - 1, free)
    return block, (at[0] if side == "left" else room[2] - block.width, at[1])


def _underline(canvas: Canvas, word: Box, size: int, colour: tuple[int, int, int]) -> None:
    """One stroke of a marker under a word: it rises a little and runs out thin."""
    base = word[1] + _baseline(size)
    x0, x1 = word[0], word[2]
    xs = np.linspace(x0 - 0.03 * size, x1 + 0.04 * size, 60)
    u = (xs - xs[0]) / max(1.0, xs[-1] - xs[0])
    middle = base + 0.15 * size + 0.035 * size * np.sin(math.pi * u) - 0.05 * size * u
    half = 0.052 * size * (0.55 + 0.45 * np.sin(math.pi * np.clip(u * 0.92 + 0.12, 0, 1)))
    shape = np.concatenate([np.stack([xs, middle - half], 1), np.stack([xs, middle + half], 1)[::-1]])
    mask = np.zeros((canvas.height, canvas.width), np.uint8)
    cv2.fillPoly(mask, [np.round(shape * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    cover = mask.astype(np.float32)[..., None] / 255
    if canvas.masks:  # letters that reach below the line stay in front
        cover = cover * (1 - np.maximum.reduce(canvas.masks))[..., None]
    canvas.rgb = canvas.rgb * (1 - cover) + np.asarray(colour, np.float32) / 255 * cover


def _baseline(size: int) -> float:
    """From the top of a capital to the line it stands on, in the text face."""
    return 0.728 * size


def _halves(canvas: Canvas, design: dict, slant: float, shares: float) -> np.ndarray:
    """Two frames beside each other. Returns where the right one is (0 to 1)."""
    middle, lean = canvas.width / 2, slant * canvas.width
    parts, spots = [], []
    for index, picture in enumerate(design["pictures"][:2]):
        x0, x1 = (0.0, middle + lean) if index == 0 else (middle - lean, float(canvas.width))
        share, focus = shares * float(design.get("share") or 1.0), picture.get("focus") or (0.2, 0.2, 0.6, 0.6)
        if picture.get("kind") == "screen":  # its words keep clear of the slanted cut
            wide = focus[2] * (1.24 if slant else 1.08)
            picture = {**picture, "focus": [max(0.0, focus[0] - (wide - focus[2]) / 2), focus[1], wide, focus[3]]}
        rgb, _alpha, spot, face = canvas.picture(picture, share, (0.5, 0.6 if slant else 0.52), (x0, 0, x1, canvas.height))
        whole = np.zeros_like(canvas.rgb)
        whole[:, round(x0) : round(x0) + rgb.shape[1]] = rgb[:, : canvas.width - round(x0)]
        parts.append(whole)
        spots.append(spot)
        if face:
            canvas.face = face if canvas.face is None else canvas.face
    yy, xx = np.mgrid[0 : canvas.height, 0 : canvas.width].astype(np.float32)
    seam = middle + lean * (1 - 2 * yy / canvas.height)
    right = np.clip(xx - seam + 0.5, 0, 1)
    canvas.rgb = parts[0] * (1 - right[..., None]) + parts[1] * right[..., None]
    canvas.subject = min(s[0] for s in spots), min(s[1] for s in spots), max(s[2] for s in spots), max(s[3] for s in spots)
    canvas.notes["halves"] = [[round(v, 1) for v in spot] for spot in spots]
    cut = 0.006 * canvas.width  # a clean cut between the two
    gap = np.clip(1 - np.abs(xx - seam) / cut * 1.0, 0, 1) ** 0.5
    canvas.rgb = canvas.rgb * (1 - gap[..., None]) + gap[..., None]
    return right


def draw_contrast(canvas: Canvas, design: dict) -> None:
    screens = any(picture.get("kind") == "screen" for picture in design["pictures"][:2])
    right = _halves(canvas, design, 0.045, 0.66)
    canvas.notes["screens"] = screens
    lean = 0.045 * canvas.width
    words = [_big(design, word).split() for word in design["words"][:2]]
    wide = canvas.width / 2 - canvas.margin - 0.03 * canvas.width - lean * 0.6
    scale = float(design.get("type") or 1.0)
    blocks = [
        set_words(w, HEAVY, wide, 0.4 * canvas.height, most_lines=2, line_height=0.25 * scale * canvas.height) for w in words
    ]
    size = min(block.size for block in blocks)
    if max(block.size for block in blocks) > size:
        face = HEAVY
        tall = 0.725 * size  # the same letters on both sides
        blocks = [set_words(w, face, wide, 0.4 * canvas.height, most_lines=2, line_height=max(4.0, tall)) for w in words]
    top = canvas.margin
    height = max(block.height for block in blocks)
    canvas.keep = np.zeros_like(canvas.keep)
    canvas.design = {**design, "ink": "white"}
    strong = int(design.get("mark") if design.get("mark") is not None else 1)
    for index, block in enumerate(blocks):
        x = canvas.margin if index == 0 else canvas.width / 2 + lean + 0.03 * canvas.width
        # each half on its own: the bright one stays bright
        box = x, top, x + block.width, top + height
        half = 1 - right if index == 0 else right
        colour, accent = canvas.ground_for(box, "top", face_free=False, least=0.95 if screens else 0.12, within=half)
        canvas.write(block, (x, top), [accent if index == strong else colour] * len(block.lines))
    canvas.notes["accent"] = "#{:02x}{:02x}{:02x}".format(*accent)


def draw_before_after(canvas: Canvas, design: dict) -> None:
    _halves(canvas, design, 0.0, 0.8)
    if not design.get("words"):
        return
    words = [str(word) for word in design["words"][:2]]
    wide = canvas.width / 2 - canvas.margin * 1.6
    blocks = [
        set_words(
            [w],
            TEXT,
            wide,
            0.2 * canvas.height,
            most_lines=1,
            line_height=0.105 * float(design.get("type") or 1.0) * canvas.height,
        )
        for w in words
    ]
    top = canvas.margin
    canvas.keep = np.zeros_like(canvas.keep)
    canvas.design = {**design, "ink": "white"}
    for index, block in enumerate(blocks):  # each on its own side: the better one must not be turned down for the other
        x = canvas.margin if index == 0 else canvas.width / 2 + canvas.margin * 0.6
        colour, _behind = canvas.ground((x, top, x + block.width, top + block.height), "spot", face_free=False, least=0.25)
        canvas.write(block, (x, top), [colour] * len(block.lines))


def _alike_colours(one: Any, other: Any) -> bool:
    """Whether a sticker of one colour would be lost on the other."""
    lab = cv2.cvtColor(np.float32([[one, other]]) / 255, cv2.COLOR_RGB2LAB)[0]
    return float(np.linalg.norm(lab[0] - lab[1])) < 45


def draw_callout(canvas: Canvas, design: dict) -> None:
    side = design.get("side") or "left"
    first = design["pictures"][0]
    side = _stage(canvas, design, 0.58 if first.get("kind") == "person" else 0.82, side)
    room = canvas.column(side, 0.5)
    words = [_big(design, word) for word in design["words"]]
    scale = float(design.get("type") or 1.0)
    pad = 0.032 * canvas.width
    block = set_words(
        words,
        HEAVY,
        (room[2] - room[0]) * 0.94 - 2 * pad,
        0.46 * canvas.height if not canvas.upright else room[3] - room[1] - 2 * pad,
        most_lines=2,
        align="center",
        line_height=0.25 * scale * canvas.height,
    )
    w, h = round(block.width + 2 * pad), round(block.height + 1.7 * pad)
    seen = np.uint8(np.clip(canvas.rgb, 0, 1) * 255)
    accent = parse_hex(str(canvas.design.get("accent") or "")) or accent_of(seen, (18, 18, 20))
    upper = seen[: canvas.height // 2]
    behind = np.median(
        (upper[:, : canvas.width // 2] if side == "left" else upper[:, canvas.width // 2 :]).reshape(-1, 3), axis=0
    )
    if parse_hex(str(design.get("accent") or "")) is None and _alike_colours(accent, behind):
        accent = (226, 50, 40) if _alike_colours((255, 210, 31), behind) else (255, 210, 31)
    dark = dark_of(np.uint8(np.clip(canvas.rgb, 0, 1) * 255))
    ink = dark if contrast_ratio(dark, accent) >= READS else WHITE
    shape = Image.new("L", (w * 4, h * 4), 0)
    ImageDraw.Draw(shape).rounded_rectangle((0, 0, w * 4 - 1, h * 4 - 1), round(0.16 * h * 4), fill=255)
    cover = np.asarray(shape.resize((w, h), Image.Resampling.LANCZOS), np.float32) / 255
    letters = paint(block, (pad, 0.85 * pad), (h, w))
    angle = 4.0 if side == "left" else -4.0
    turn = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cx = (room[0] + room[2]) / 2 if side == "left" else (room[0] + room[2]) / 2
    cy = canvas.height * 0.36 if not canvas.upright else (room[1] + room[3]) / 2
    reach = (w * math.sin(math.radians(abs(angle))) + h) / 2
    cx = float(np.clip(cx, canvas.margin + w / 2, canvas.width - canvas.margin - w / 2))
    cy = max(cy, canvas.margin + reach)
    turn[:, 2] += (cx - w / 2, cy - h / 2)
    size = canvas.size
    placed = cv2.warpAffine(cover, turn, size, flags=cv2.INTER_LINEAR)
    lines = [np.clip(cv2.warpAffine(mask, turn, size, flags=cv2.INTER_CUBIC), 0, 1) for mask in letters]
    away = cv2.GaussianBlur(placed, (0, 0), 0.012 * canvas.width)
    away = cv2.warpAffine(away, np.float32([[1, 0, 0], [0, 1, 0.014 * canvas.height]]), size)
    canvas.rgb = canvas.rgb * (1 - 0.45 * away[..., None])
    canvas.rgb = canvas.rgb * (1 - placed[..., None]) + np.asarray(accent, np.float32) / 255 * placed[..., None]
    for line, mask in zip(block.lines, lines, strict=True):
        canvas.rgb = canvas.rgb * (1 - mask[..., None]) + np.asarray(ink, np.float32) / 255 * mask[..., None]
        canvas.masks.append(mask)
        canvas.said.append(line)
        ys, xs = np.nonzero(mask > 0.3)
        canvas.inked.append((float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())))
    canvas.notes.update(
        accent="#{:02x}{:02x}{:02x}".format(*accent),
        sticker=[round(cx - w / 2), round(cy - h / 2), round(cx + w / 2), round(cy + h / 2)],
    )


def draw_object(canvas: Canvas, design: dict) -> None:
    side = design.get("side") or "left"
    first = design["pictures"][0]
    if first.get("kind") == "screen":
        _panel(canvas, first, _opposite(side))
    else:
        middle = 0.5 if not design.get("words") else 0.7 if side == "left" else 0.3
        canvas.scene(first, (0.86 if design.get("words") else 0.72) * float(design.get("share") or 1.0), (middle, 0.5), 0.6)
        canvas.spotlight(0.45)
    if design.get("words"):
        words = [_big(design, word) for word in design["words"]]
        scale = float(design.get("type") or 1.0)
        room = canvas.column(side, 0.5)
        block, at = _column_block(canvas, words, HEAVY, side, room, room[3] - room[1], 0.2 * scale)
        box = at[0], at[1], at[0] + block.width, at[1] + block.height
        colour, _behind = canvas.ground(box, side)
        canvas.write(block, at, [colour] * len(block.lines))


def draw_cinematic(canvas: Canvas, design: dict) -> None:
    first = design["pictures"][0]
    share = float(design.get("share") or 1.0)
    if first.get("kind") == "person":
        canvas.scene(first, 0.5 * share, (0.62 if design.get("side", "left") == "left" else 0.38, 0.43), 0.25)
    else:
        canvas.scene({**first, "kind": "whole" if first.get("kind") != "screen" else "screen"}, 0.62 * share, (0.5, 0.5), 0.0)
        canvas.subject = canvas.subject
    yy, xx = np.mgrid[0 : canvas.height, 0 : canvas.width].astype(np.float32)
    r = np.hypot((xx / canvas.width - 0.5) / 0.72, (yy / canvas.height - 0.5) / 0.72)
    canvas.rgb = canvas.rgb * (1 - 0.14 * _smooth((r - 0.45) / 0.6) * (1 - 0.8 * canvas.keep))[..., None]


def draw_detail(canvas: Canvas, design: dict) -> None:
    """A small thing the video talks about, near, and an arrow to it."""
    side = design.get("side") or "left"
    first = design["pictures"][0]
    if first.get("kind") == "screen":
        _panel(canvas, first, _opposite(side))
    else:
        canvas.scene(first, 0.4 * float(design.get("share") or 1.0), (0.74 if side == "left" else 0.26, 0.6), 0.4)
        canvas.spotlight(0.4)
    words = sentence(design["words"])
    scale = float(design.get("type") or 1.0)
    room = canvas.column(side, 0.44)
    block = set_words(
        words, TEXT, room[2] - room[0], (room[3] - room[1]) * 0.62, most_lines=3, line_height=0.135 * scale * canvas.height
    )
    at = room[0], room[1] + 0.02 * canvas.height
    box = at[0], at[1], at[0] + block.width, at[1] + block.height
    colour, behind = canvas.ground(box, side)
    accent = canvas.accent(behind)
    canvas.write(block, at, [colour] * len(block.lines))
    if canvas.subject is None:
        return
    x0, y0, x1, y1 = canvas.subject
    if first.get("kind") == "screen":  # the very line, marked as with a pen
        middle, half, slope = (y0 + y1) / 2, 0.036 * canvas.height, math.tan(math.radians(3.0)) * (-1 if side == "left" else 1)
        ends = [(x0 - 0.008 * canvas.width, -1), (min(x1, canvas.width) + 0.008 * canvas.width, 1)]
        shape = [(x, middle + slope * (x - (x0 + x1) / 2) + up * half) for x, _s in ends for up in (-1, 1)]
        mask = np.zeros((canvas.height, canvas.width), np.uint8)
        cv2.fillPoly(
            mask, [np.round(np.array([shape[0], shape[2], shape[3], shape[1]]) * 16).astype(np.int32)], 255, cv2.LINE_AA, 4
        )
        pen = mask.astype(np.float32)[..., None] / 255 * 0.34
        canvas.rgb = canvas.rgb * (1 - pen) + np.asarray(accent, np.float32) / 255 * pen
    target = (x0 - 0.012 * canvas.width if side == "left" else x1 + 0.012 * canvas.width), (y0 + y1) / 2
    start = (
        at[0] + block.width * (0.45 if side == "left" else 0.5),
        min(at[1] + block.height + 0.09 * canvas.height, 0.8 * canvas.height),
    )
    _arrow(canvas, start, target, accent)
    canvas.notes.update(accent="#{:02x}{:02x}{:02x}".format(*accent), arrow=[*map(round, start), *map(round, target)])


def _arrow(canvas: Canvas, start: tuple[float, float], end: tuple[float, float], colour: tuple[int, int, int]) -> None:
    """A thick, bent stroke that grows towards its head."""
    a, b = np.array(start), np.array(end)
    along = b - a
    length = max(1.0, float(np.hypot(*along)))
    normal = np.array([-along[1], along[0]]) / length
    bend = (
        a
        + along * 0.45
        + normal * (0.26 * length if along[0] >= 0 else -0.26 * length) * (1 if along[1] < 0.35 * abs(along[0]) else 0.4)
    )
    head = 0.062 * canvas.width
    t = np.linspace(0, 1, 48)[:, None]
    line = (1 - t) ** 2 * a + 2 * (1 - t) * t * bend + t**2 * b
    pointing = b - bend
    pointing = pointing / max(1.0, float(np.hypot(*pointing)))
    line = line[np.hypot(*(line - b).T) > head * 0.72]
    if len(line) < 3:
        return
    steps = np.gradient(line, axis=0)
    sides = np.stack([-steps[:, 1], steps[:, 0]], 1) / np.maximum(np.hypot(*steps.T), 1e-3)[:, None]
    half = (0.007 + 0.009 * np.linspace(0, 1, len(line)))[:, None] * canvas.width
    shaft = np.concatenate([line + sides * half, (line - sides * half)[::-1]])
    across = np.array([-pointing[1], pointing[0]])
    tip = np.array(
        [b, b - pointing * head + across * head * 0.62, b - pointing * head * 0.78, b - pointing * head - across * head * 0.62]
    )
    mask = np.zeros((canvas.height, canvas.width), np.uint8)
    for shape in (shaft, tip):
        cv2.fillPoly(mask, [np.round(shape * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    cover = mask.astype(np.float32)[..., None] / 255
    canvas.rgb = canvas.rgb * (1 - cover) + np.asarray(colour, np.float32) / 255 * cover


def draw_chart(canvas: Canvas, design: dict) -> None:
    """The person, and one line of the numbers that the video itself shows."""
    side = design.get("side") or "left"
    side = _stage(canvas, design, 0.48, side)
    room = canvas.column(side, 0.56)
    values = np.asarray([float(v) for v in design["values"]], np.float32)
    colour, behind = canvas.ground((room[0], room[1], room[2], canvas.height - canvas.margin), side)
    accent = canvas.accent(behind)
    top = room[1]
    if design.get("words"):
        words = [str(word) for word in design["words"]]
        block = set_words(
            words,
            TEXT,
            room[2] - room[0],
            0.34 * canvas.height,
            most_lines=2,
            line_height=0.12 * float(design.get("type") or 1.0) * canvas.height,
        )
        canvas.write(block, (room[0], top), [colour] * len(block.lines))
        top += block.height + 0.07 * canvas.height
    low, high = float(values.min()), float(values.max())
    floor = canvas.height - canvas.margin * 1.2
    ys = floor - (values - low) / max(high - low, 1e-6) * (floor - top - 0.03 * canvas.height)
    xs = np.linspace(room[0], room[2] - 0.03 * canvas.width, len(values))
    points = np.round(np.stack([xs, ys], 1) * 16).astype(np.int32)
    mask = np.zeros((canvas.height, canvas.width), np.uint8)
    cv2.polylines(mask, [points], False, 255, max(3, round(0.014 * canvas.width)), cv2.LINE_AA, 4)
    cv2.circle(mask, tuple(int(v) for v in points[-1]), round(0.017 * canvas.width * 16), 255, -1, cv2.LINE_AA, 4)
    cover = mask.astype(np.float32)[..., None] / 255
    canvas.rgb = canvas.rgb * (1 - cover) + np.asarray(accent, np.float32) / 255 * cover
    canvas.notes["accent"] = "#{:02x}{:02x}{:02x}".format(*accent)


def draw_episode(canvas: Canvas, design: dict) -> None:
    """A series: its number always in the same corner, the picture and the words change."""
    first = design["pictures"][0]
    side = "left"
    side = _stage(canvas, design, 0.5 if first.get("kind") == "person" else 0.72, side)
    number = str(design["number"])
    block = set_words([number], HEAVY, 0.3 * canvas.width, 0.3 * canvas.height, most_lines=1, line_height=0.24 * canvas.height)
    at = canvas.margin, canvas.margin
    boxes = [(at[0], at[1], at[0] + block.width, at[1] + block.height)]
    text = None
    if design.get("words"):
        room = canvas.column(side, 0.54)
        text = set_words(
            [str(w) for w in design["words"]],
            TEXT,
            room[2] - room[0],
            0.44 * canvas.height,
            most_lines=3,
            line_height=0.13 * float(design.get("type") or 1.0) * canvas.height,
        )
        low = canvas.height - canvas.margin - text.height
        boxes.append((room[0], low, room[0] + text.width, low + text.height))
    box = min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)
    colour, behind = canvas.ground(box, side)
    accent = canvas.accent(behind)
    canvas.write(block, at, [accent])
    if text is not None:
        canvas.write(text, (boxes[1][0], boxes[1][1]), [colour] * len(text.lines))
    canvas.notes["accent"] = "#{:02x}{:02x}{:02x}".format(*accent)


DRAWS = {
    "number": draw_number,
    "contrast": draw_contrast,
    "before_after": draw_before_after,
    "detail": draw_detail,
    "callout": draw_callout,
    "statement": draw_statement,
    "chart": draw_chart,
    "cinematic": draw_cinematic,
    "episode": draw_episode,
    "object": draw_object,
}


def draw(design: dict, size: tuple[int, int] = (1280, 720)) -> Drawn:
    canvas = Canvas(size, design)
    if canvas.upright:  # words go across, from the left
        canvas.design = design = {**design, "side": "left"}
    DRAWS[design["format"]](canvas, design)
    return canvas.finish()


def feed(image: Image.Image, width: int = 168) -> Image.Image:
    """The picture as a list of videos shows it."""
    return image.resize((width, round(image.height * width / image.width)), Image.Resampling.BOX, reducing_gap=None)


def soften(image: Image.Image, amount: float) -> Image.Image:
    return image.filter(ImageFilter.GaussianBlur(amount))
