"""Staged-scene thumbnails: the real presenter placed in a generated scene, a few large words, and the checks.

Two layouts:

- ``scene``: one staged scene, cover-fitted to the canvas. The presenter's real cut-out (never generated or altered in
  shape) stands on the free side as a bust running off the bottom edge (a deliberate crop), face about a third of the
  frame high, with a soft drop shadow on the scene. With ``person = "none"`` the scene carries the thumbnail alone.
- ``before_after``: two matching scenes side by side, before on the left, a white seam between them, no person.

Placement matches the scene's light without burning out the face: a bounded Lab colour shift towards the scene's
light around the person, a bounded exposure move, a gentle left-right shading and a key-side rim from the direction the
scene is lit from, and a light wrap of the scene into the outline. The face takes a smaller share of every move and its
highlights are capped. The cut-out's edge is cleaned first: the crown outline smoothed, the matte ramp tightened, and
the old background's colour (a backlit glow) in the edge band replaced with the colour just inside it.

Type is real type (Inter Bold, OFL), at most three words, as large as the free area allows, near the top: white or a
deep navy by the scene behind it, with a white pill only when neither reads. ``checks`` fails a thumbnail whose text
is unreadable at 320 px wide, whose face is covered or burnt out, whose cut-out has a halo, or whose words are over
the limit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2  # type: ignore[import-not-found]
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .compositor import edge_halo
from .concept import MAX_WORDS, word_count
from .own import balanced, font_for, whole
from .score import spectral_residual, text_contrast

FONT = Path(__file__).parents[1] / "data" / "fonts" / "Inter-700.woff2"
FACE_SHARE = 0.36  # face box height over canvas height
FACE_X = 0.27  # face centre from the near canvas side, as a share of the width
FACE_TOP = 0.27  # face box top, as a share of the height
FACE_TOP_UNDER_WORDS = 0.40  # the same with words above the head
WORDS_OVER_PERSON = 0.27  # height of the words' box above the person, share of the canvas height
WORDS_ALONE = 0.34  # height of the words' box with no person
MARGIN = 0.05
TRACKING = -0.035  # em; display type is set tight
INK = (11, 29, 58)  # deep navy for light scenes
SEAM = 0.006  # before/after seam width, share of the canvas width
FACE_CLIP = 252 / 255
LIMITS: dict[str, float] = {
    "min_text_px_320": 12.0,
    "min_text_contrast": 3.0,
    "max_face_covered": 0.02,
    "max_face_clipped": 0.005,
    "max_face_lightness": 88.0,
    "max_edge_halo": 3.0,
    "max_words": float(MAX_WORDS),
}


@dataclass
class Person:
    """The real presenter: a cut-out frame (RGB uint8), its alpha (0..1) and the face box ``(x, y, w, h)`` in its pixels."""

    rgb: np.ndarray
    alpha: np.ndarray
    face: tuple[float, float, float, float]


@dataclass
class Staged:
    image: Image.Image
    layout: str
    words: str
    side: str
    masks: dict[str, np.ndarray] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _float(image: Image.Image | np.ndarray) -> np.ndarray:
    array = np.asarray(image.convert("RGB") if isinstance(image, Image.Image) else image)
    return array.astype(np.float32) / (255.0 if array.dtype == np.uint8 else 1.0)


def cover(image: Image.Image, size: tuple[int, int], centring: tuple[float, float] = (0.5, 0.5)) -> np.ndarray:
    """``image`` scaled to cover ``size`` and cropped around ``centring``, as float RGB."""
    from PIL import ImageOps  # noqa: PLC0415

    return _float(ImageOps.fit(image.convert("RGB"), size, method=Image.Resampling.LANCZOS, centering=centring))


def _lab(rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(np.clip(rgb, 0, 1).astype(np.float32), cv2.COLOR_RGB2LAB)


def _rgb(lab: np.ndarray) -> np.ndarray:
    return np.clip(cv2.cvtColor(lab.astype(np.float32), cv2.COLOR_LAB2RGB), 0, 1)


def busy(scene: np.ndarray) -> tuple[float, float]:
    """Saliency mass of the left and right halves: where the scene's hero is."""
    tile = cv2.resize(np.uint8(np.clip(scene, 0, 1) * 255), (320, 180), interpolation=cv2.INTER_AREA)
    saliency = spectral_residual(tile)
    return float(saliency[:, :160].sum()), float(saliency[:, 160:].sum())


def free_side(scene: np.ndarray, wanted: str) -> tuple[str, str | None]:
    """The side the person takes: the concept's, unless the scene put its hero there and left the other side free."""
    left, right = busy(scene)
    if wanted == "left" and left > 1.35 * right:
        return "right", "the scene's hero is on the left; the person stands on the right"
    if wanted == "right" and right > 1.35 * left:
        return "left", "the scene's hero is on the right; the person stands on the left"
    return wanted, None


def key_light(scene: np.ndarray) -> tuple[float, np.ndarray]:
    """Where the scene is lit from (-1 left .. 1 right) and the key's colour (RGB, brightest channel 1)."""
    small = cv2.GaussianBlur(cv2.resize(scene, (64, 36), interpolation=cv2.INTER_AREA), (0, 0), 3)
    luma = small @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    # the bright end of each side, so a dark hero object on the lit side does not read as shade
    left, right = float(np.quantile(luma[:, :21], 0.85)), float(np.quantile(luma[:, -21:], 0.85))
    direction = float(np.clip((right - left) / max(0.05, (left + right) / 2) * 1.5, -1, 1))
    flat = small.reshape(-1, 3)
    bright = flat[(flat @ np.array([0.2126, 0.7152, 0.0722], np.float32)) >= np.quantile(luma, 0.95)]
    colour = bright.mean(axis=0) if len(bright) else np.ones(3, np.float32)
    return direction, (colour / max(float(colour.max()), 1e-3)).astype(np.float32)


def clean_edges(rgb: np.ndarray, alpha: np.ndarray, face: tuple[float, float, float, float]) -> tuple[np.ndarray, np.ndarray]:
    """Smooth the crown outline, tighten the matte ramp and replace the old background's colour in the edge band with
    the colour just inside it (the backlight glow a matte keeps). Sizes follow the face width, so any scale works."""
    rgb = np.asarray(rgb, np.float32)
    a = np.clip(np.asarray(alpha, np.float32), 0, 1).copy()
    fx, fy, fw, fh = face
    height = a.shape[0]
    crown = int(np.clip(fy + 0.35 * fh, 0, height))
    if crown > 0:
        size = max(3, int(round(0.15 * fw)) | 1)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
        solid = (a[:crown] > 0.6).astype(np.uint8)
        smooth = cv2.GaussianBlur(cv2.morphologyEx(solid, cv2.MORPH_OPEN, kernel).astype(np.float32), (0, 0), 1 + 0.005 * fw)
        weight = np.clip((crown - np.arange(crown)) / max(1.0, 0.1 * fh), 0, 1)[:, None]
        a[:crown] = a[:crown] * (1 - weight) + np.minimum(a[:crown], smooth) * weight
    a = np.clip((a - 0.25) / 0.7, 0, 1)
    inside = cv2.distanceTransform((a > 0.5).astype(np.uint8), cv2.DIST_L2, 5)
    core = (inside > 0.09 * fw).astype(np.float32)
    sigma = max(1.0, 0.045 * fw)
    weight = cv2.GaussianBlur(core, (0, 0), sigma)
    fill = cv2.GaussianBlur(rgb * core[..., None], (0, 0), sigma) / np.maximum(weight, 1e-4)[..., None]
    band = np.clip(1 - (inside - 0.014 * fw) / (0.075 * fw), 0, 1) * (weight > 0.002)
    lab, fill_lab = _lab(rgb), _lab(fill)
    lab[..., 1:] = lab[..., 1:] * (1 - band[..., None]) + fill_lab[..., 1:] * band[..., None]
    lab[..., 0] -= np.maximum(lab[..., 0] - (fill_lab[..., 0] + 4), 0) * band * 0.85
    return _rgb(lab), a


def match_light(
    rgb: np.ndarray,
    alpha: np.ndarray,
    face: np.ndarray,
    ambient: np.ndarray,
    direction: float,
    key: np.ndarray,
    face_width: float,
) -> tuple[np.ndarray, dict[str, float]]:
    """Move the person towards the scene's light, bounded, with the face taking a smaller share and its highlights
    capped. Returns the new RGB and what moved."""
    lab = _lab(rgb)
    body = (alpha > 0.9) & (face < 0.5)
    if not body.any():
        body = alpha > 0.9
    if not body.any():
        return rgb, {}
    target = _lab(ambient.reshape(1, 1, 3)).reshape(3)
    mean = lab[body].mean(axis=0)
    share = 1 - 0.55 * face  # the face takes 45 % of each move
    shift_ab = np.clip(0.22 * (target[1:] - mean[1:]), -8, 8)
    lab[..., 1:] += shift_ab[None, None, :] * share[..., None]
    lift = float(np.clip(0.25 * (target[0] - mean[0]), -10, 10))
    lab[..., 0] += lift * share
    # the scene's key side: a gentle shading across the person and a rim on the lit edge
    ys, xs = np.nonzero(alpha > 0.5)
    x0, x1 = (xs.min(), xs.max()) if len(xs) else (0, alpha.shape[1] - 1)
    across = np.clip((np.arange(alpha.shape[1]) - x0) / max(1, x1 - x0), 0, 1)[None, :] * 2 - 1
    lab[..., 0] += 6.0 * direction * across * (1 - 0.4 * face)
    if abs(direction) > 0.15:
        inside = cv2.distanceTransform((alpha > 0.5).astype(np.uint8), cv2.DIST_L2, 5)
        rim = np.clip(1 - inside / max(2.0, 0.04 * face_width), 0, 1) * (alpha > 0.05)
        rim *= np.clip(across * np.sign(direction), 0, 1) * min(1.0, abs(direction))
        key_lab = _lab(key.reshape(1, 1, 3)).reshape(3)
        lab[..., 0] += 10.0 * rim * (1 - 0.6 * face)
        lab[..., 1:] += 0.3 * (key_lab[1:] - lab[..., 1:]) * rim[..., None] * (1 - face[..., None])
    # never burn the face out: its highlights stay below the clip point
    skin = (face > 0.5) & (alpha > 0.9)
    if skin.any():
        high = float(np.quantile(lab[..., 0][skin], 0.995))
        if high > 92.0:
            lab[..., 0] -= (high - 92.0) * np.clip(face, 0, 1) * np.clip((lab[..., 0] - 60) / 32, 0, 1)
    out = _rgb(lab)
    return out, {"lift_l": round(lift, 2), "shift_a": round(float(shift_ab[0]), 2), "shift_b": round(float(shift_ab[1]), 2)}


def _font(size: int, words: str = "") -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(font_for(words, FONT)), size)


def _line_width(text: str, font: ImageFont.FreeTypeFont) -> float:
    return font.getlength(text) + (0.0 if whole(text) else TRACKING * font.size * max(0, len(text) - 1))


def _draw_line(draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, font: ImageFont.FreeTypeFont, fill: Any) -> None:
    """One line with tight tracking: each glyph at its kerned advance plus the tracking."""
    x, y = xy
    if whole(text):  # letters that join or carry marks: in one go
        draw.text(xy, text, font=font, fill=fill)
        return
    for index, char in enumerate(text):
        draw.text((x + font.getlength(text[:index]) + TRACKING * font.size * index, y), char, font=font, fill=fill)


def _lines(words: str, font_size: int, width: float) -> list[str] | None:
    """The words on one line, else split once at the best place, and more often when they are more than the ``MAX_WORDS`` a
    concept has; None when they do not fit ``width``."""
    font = _font(font_size, words)
    parts = words.split()
    options = [[words]] + [[" ".join(parts[:i]), " ".join(parts[i:])] for i in range(1, len(parts))]
    if len(parts) > MAX_WORDS:
        options += [[" ".join(parts[i] for i in row) for row in balanced(parts, rows)] for rows in range(3, MOST_LINES + 1)]
    fitting = [lines for lines in options if all(_line_width(line, font) <= width for line in lines)]
    return min(fitting, key=len) if fitting else None


MOST_LINES = 5


def _set_type(words: str, box: tuple[float, float, float, float]) -> tuple[int, list[str]]:
    """The largest size (and line breaks) at which ``words`` fit ``box`` = (x, y, width, height)."""
    _x, _y, width, height = box
    size = int(height)
    while size > 24:
        lines = _lines(words, size, width)
        if lines is not None and len(lines) * size * 0.95 <= height:
            return size, lines
        size -= 4
    for small in range(size, 3, -1):  # long words of a person: small, and still all of them
        lines = _lines(words, small, width)
        if lines is not None and len(lines) * small * 0.95 <= height:
            return small, lines
    return size, _lines(words, size, width) or [words]


def _x_height(font: ImageFont.FreeTypeFont, line: str) -> float:
    letters = [char for char in line if char.isalnum()]
    probe = "x" if letters and all(char.islower() for char in letters if char.isalpha()) else "H"
    left, top, right, bottom = font.getbbox(probe)
    return float(bottom - top)


def type_layer(
    canvas: np.ndarray, words: str, box: tuple[float, float, float, float], align: str = "left"
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Draw ``words`` into ``box`` = (x, y, width, height) over ``canvas``: returns the new canvas, the glyph mask
    and the type's metrics. White or deep navy, whichever reads better on the scene; a white pill only when neither
    reaches 4.5:1 at 320 px wide."""
    height, width = canvas.shape[:2]
    size, lines = _set_type(words, box)
    font = _font(size, words)
    x0, y0, box_width, _box_height = box
    leading = size * 0.95
    positions = []
    for index, line in enumerate(lines):
        line_width = _line_width(line, font)
        x = {"left": x0, "right": x0 + box_width - line_width}.get(align, x0 + (box_width - line_width) / 2)
        positions.append((x, y0 + index * leading - font.getbbox("H")[1] * 0.6, line, line_width))
    line_masks = []
    for x, y, line, _ in positions:
        line_image = Image.new("L", (width, height), 0)
        _draw_line(ImageDraw.Draw(line_image), (x, y), line, font, 255)
        line_masks.append(np.asarray(line_image, np.float32) / 255)
    mask = np.maximum.reduce(line_masks)
    ys, xs = np.nonzero(mask > 0.05)
    ink = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1) if len(xs) else (0, 0, 1, 1)
    pill = False
    tile_size = (320, round(height * 320 / width))
    small_masks = [cv2.resize(line_mask, tile_size, interpolation=cv2.INTER_AREA) for line_mask in line_masks]

    def paint(base: np.ndarray, fill: np.ndarray, shadow: bool) -> np.ndarray:
        out = base.copy()
        if shadow:  # a soft shadow, at most 28 % dark, a little below the glyphs
            soft = _shift(cv2.GaussianBlur(mask, (0, 0), max(2.0, size * 0.06)), round(size * 0.03), 0)
            out *= 1 - 0.28 * soft[..., None]
        return out * (1 - mask[..., None]) + fill[None, None, :] * mask[..., None]

    def reads(out: np.ndarray) -> float:
        """The weakest line's contrast at 320 px wide: one line on a calm patch must not carry another on a busy one."""
        tile = cv2.resize(np.uint8(np.clip(out, 0, 1) * 255), tile_size, interpolation=cv2.INTER_AREA)
        return min(float(text_contrast(tile, small) or 0.0) for small in small_masks)

    tries = [paint(canvas, np.ones(3, np.float32), shadow=True), paint(canvas, np.array(INK, np.float32) / 255, False)]
    contrasts = [reads(out) for out in tries]
    best = int(np.argmax(contrasts))
    out, contrast = tries[best], contrasts[best]
    if contrast < 4.5:  # neither colour reads on this scene: a white pill behind dark type
        pill = True
        pad_x, pad_y = size * 0.22, size * 0.16
        pill_image = Image.new("L", (width, height), 0)
        ImageDraw.Draw(pill_image).rounded_rectangle(
            (ink[0] - pad_x, ink[1] - pad_y, ink[2] + pad_x, ink[3] + pad_y), radius=size * 0.14, fill=255
        )
        backing = np.asarray(pill_image.filter(ImageFilter.GaussianBlur(1)), np.float32)[..., None] / 255
        out = canvas * (1 - backing) + backing
        out = paint(out, np.array(INK, np.float32) / 255, shadow=False)
        contrast = reads(out)
    glyph = min(_x_height(font, line) for line in lines)
    metrics = {
        "font_size": size,
        "lines": lines,
        "pill": pill,
        "text_px_at_320": round(glyph * 320 / width, 2),
        "text_contrast_320": round(contrast, 2),
        "text_box": list(ink),
    }
    return out, mask, metrics


def _shift(image: np.ndarray, down: int, right: int) -> np.ndarray:
    """``image`` moved by whole pixels, the uncovered edge left empty (no wrap-around)."""
    out = np.zeros_like(image)
    height, width = image.shape[:2]
    ys, yd = (slice(0, height - down), slice(down, height)) if down >= 0 else (slice(-down, height), slice(0, height + down))
    xs, xd = (slice(0, width - right), slice(right, width)) if right >= 0 else (slice(-right, width), slice(0, width + right))
    out[yd, xd] = image[ys, xs]
    return out


def _face_ellipse(shape: tuple[int, int], box: tuple[float, float, float, float]) -> np.ndarray:
    x, y, w, h = box
    mask = np.zeros(shape, np.uint8)
    cv2.ellipse(mask, (round(x + w / 2), round(y + h / 2)), (max(1, round(w / 2)), max(1, round(h / 2))), 0, 0, 360, 1, -1)
    return mask.astype(np.float32)


def _place(
    person: Person, size: tuple[int, int], side: str, face_top: float = FACE_TOP
) -> tuple[np.ndarray, np.ndarray, tuple[float, ...], list[str]]:
    """The person scaled and positioned on the canvas: RGB, alpha, the face box on the canvas, notes."""
    width, height = size
    fx, fy, fw, fh = person.face
    scale = FACE_SHARE * height / fh
    cx = (FACE_X if side == "left" else 1 - FACE_X) * width
    ox = cx - (fx + fw / 2) * scale
    oy = face_top * height - fy * scale
    notes: list[str] = []
    rows = np.nonzero((person.alpha > 0.5).any(axis=1))[0]
    bottom = (rows.max() + 1) * scale + oy if len(rows) else height
    if bottom < height:  # the cut-out ends above the canvas edge: lower it so the bust runs off the bottom
        oy += height - bottom + 0.02 * height
        notes.append("the cut-out was lowered so the bust runs off the bottom edge")
    top = rows.min() * scale + oy if len(rows) else 0
    if top < 0.03 * height:
        notes.append("the head reaches the top edge")
    matrix = np.float32([[scale, 0, ox], [0, scale, oy]])
    rgb = cv2.warpAffine(
        person.rgb.astype(np.float32) / 255, matrix, size, flags=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
    )
    alpha = cv2.warpAffine(person.alpha.astype(np.float32), matrix, size, flags=cv2.INTER_LINEAR)
    face = (fx * scale + ox, fy * scale + oy, fw * scale, fh * scale)
    return np.clip(rgb, 0, 1), np.clip(alpha, 0, 1), face, notes


def _calm_top(plate: np.ndarray, top: float) -> tuple[tuple[float, float, float, float], str]:
    """Where the words go when no person stands in the scene: across the top, unless the scene's hero reaches up
    there, then the top-left or top-right corner, whichever is calmer."""
    height, width = plate.shape[:2]
    tile = cv2.resize(np.uint8(np.clip(plate, 0, 1) * 255), (320, 180), interpolation=cv2.INTER_AREA)
    band = np.nan_to_num(spectral_residual(tile))[: round(180 * (top / height + WORDS_ALONE))]
    narrow = 0.48
    left, middle, right = (float(third.mean()) for third in np.array_split(band, 3, axis=1))
    if middle <= 1.15 * min(left, right):
        return (width * MARGIN, top, width * (1 - 2 * MARGIN), height * WORDS_ALONE), "center"
    if left <= right:
        return (width * MARGIN, top, width * (narrow - MARGIN), height * WORDS_ALONE * 0.85), "left"
    return (width * (1 - narrow), top, width * (narrow - MARGIN), height * WORDS_ALONE * 0.85), "right"


def compose_scene(
    scene: Image.Image, person: Person | None, words: str, side: str, size: tuple[int, int] = (1280, 720)
) -> Staged:
    """One staged scene with the person on ``side`` (``none``: no person) and the words near the top."""
    width, height = size
    plate = cover(scene, size)
    notes: list[str] = []
    masks: dict[str, np.ndarray] = {}
    metrics: dict[str, Any] = {}
    canvas = plate.copy()
    if person is not None and side != "none":
        side, why = free_side(plate, side)
        if why:
            notes.append(why)
        rgb, alpha, face_box, place_notes = _place(person, size, side, FACE_TOP_UNDER_WORDS if words else FACE_TOP)
        notes += place_notes
        rgb, alpha = clean_edges(rgb, alpha, face_box)
        face = cv2.GaussianBlur(_face_ellipse(alpha.shape, face_box), (0, 0), max(1.0, face_box[2] * 0.08))
        direction, key = key_light(plate)
        near = cv2.dilate((alpha > 0.5).astype(np.uint8), np.ones((31, 31), np.uint8)).astype(bool) & (alpha < 0.05)
        ambient = plate[near].mean(axis=0) if near.any() else plate.reshape(-1, 3).mean(axis=0)
        rgb, moved = match_light(rgb, alpha, face, ambient, direction, key, face_box[2])
        shadow = cv2.GaussianBlur(alpha, (0, 0), 0.02 * width)
        shadow = _shift(shadow, round(0.025 * height), round(-direction * 0.015 * width))
        canvas = canvas * (1 - 0.35 * shadow[..., None])
        # light wrap: the scene's own light leaks a little into the outline
        inside = cv2.distanceTransform((alpha > 0.5).astype(np.uint8), cv2.DIST_L2, 5)
        wrap = np.clip(1 - inside / max(2.0, 0.025 * face_box[2]), 0, 1) * alpha * 0.22 * (1 - face)
        rgb = rgb * (1 - wrap[..., None]) + cv2.GaussianBlur(plate, (0, 0), 0.01 * width) * wrap[..., None]
        canvas = canvas * (1 - alpha[..., None]) + rgb * alpha[..., None]
        masks["subject"], masks["face"] = alpha, (_face_ellipse(alpha.shape, face_box) * (alpha > 0.5))
        skin = (masks["face"] > 0.5) & (alpha > 0.95)
        metrics.update(
            {
                "light_direction": round(direction, 3),
                "light_match": moved,
                "face_box": [round(v, 1) for v in face_box],
                "face_clipped_fraction": round(float(np.any(canvas >= FACE_CLIP, axis=2)[skin].mean()), 5) if skin.any() else 0.0,
                "face_lightness": round(float(_lab(canvas)[..., 0][skin].mean()), 2) if skin.any() else None,
                "edge_halo": edge_halo(canvas, plate, alpha),
            }
        )
    if words:
        top = height * MARGIN * 1.2
        if side == "left":  # the words sit above the person's head, on the person's side: the hero stays clear
            box = (width * MARGIN, top, width * (0.5 - MARGIN), height * WORDS_OVER_PERSON)
        elif side == "right":
            box = (width * 0.5, top, width * (0.5 - MARGIN), height * WORDS_OVER_PERSON)
        else:
            box, align = _calm_top(plate, top)
        canvas, text, type_metrics = type_layer(canvas, words, box, align="left" if side != "none" else align)
        masks["text"] = text
        metrics.update(type_metrics)
    return _finish(canvas, "scene", words, side, masks, metrics, notes)


def compose_before_after(before: Image.Image, after: Image.Image, words: str, size: tuple[int, int] = (1280, 720)) -> Staged:
    """Two matching scenes side by side, before on the left, a white seam, the words centred near the top."""
    width, height = size
    seam = max(2, round(SEAM * width))
    half = (width - seam) // 2
    canvas = np.ones((height, width, 3), np.float32)
    canvas[:, :half] = cover(before, (half, height))
    canvas[:, width - half :] = cover(after, (half, height))
    masks: dict[str, np.ndarray] = {}
    metrics: dict[str, Any] = {"seam_px": seam}
    if words:
        box = (width * MARGIN, height * MARGIN * 1.2, width * (1 - 2 * MARGIN), height * WORDS_ALONE * 0.8)
        canvas, text, type_metrics = type_layer(canvas, words, box, align="center")
        masks["text"] = text
        metrics.update(type_metrics)
    return _finish(canvas, "before_after", words, "none", masks, metrics, [])


def _finish(canvas, layout, words, side, masks, metrics, notes) -> Staged:  # noqa: ANN001
    face, text = masks.get("face"), masks.get("text")
    if face is not None and text is not None and (face > 0.5).any():
        metrics["face_covered"] = round(float((text[face > 0.5] > 0.3).mean()), 4)
    metrics["words"] = word_count(words)
    image = Image.fromarray(np.uint8(np.clip(canvas, 0, 1) * 255 + 0.5), "RGB")
    return Staged(image, layout, words, side, masks, metrics, notes)


def checks(staged: Staged, limits: dict[str, Any] | None = None) -> dict[str, bool]:
    """The gates a staged thumbnail must pass; any False makes it ``needs_a_look``."""
    lim = {**LIMITS, **dict(limits or {})}
    m = staged.metrics
    readable = m["words"] == 0 or (
        float(m.get("text_px_at_320") or 0) >= float(lim["min_text_px_320"])
        and float(m.get("text_contrast_320") or 0) >= float(lim["min_text_contrast"])
    )
    lightness = m.get("face_lightness")
    return {
        "text_readable_at_320": bool(readable),
        "face_not_covered": float(m.get("face_covered", 0.0)) <= float(lim["max_face_covered"]),
        "face_not_burnt_out": float(m.get("face_clipped_fraction", 0.0)) <= float(lim["max_face_clipped"])
        and (lightness is None or float(lightness) <= float(lim["max_face_lightness"])),
        "no_cutout_halo": float(m.get("edge_halo", 0.0)) <= float(lim["max_edge_halo"]),
        "words_within_limit": m["words"] <= int(lim["max_words"]),
    }


REASONS = {
    "text_readable_at_320": "the words do not read at 320 px wide",
    "face_not_covered": "the words cover the face",
    "face_not_burnt_out": "the face is burnt out",
    "no_cutout_halo": "a bright halo rims the cut-out",
    "words_within_limit": f"more than {MAX_WORDS} words",
}
