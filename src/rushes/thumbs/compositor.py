"""Deterministic, brief-driven thumbnail compositor.

This module only draws an already-made creative brief.  It does not choose a
frame, write copy, matte a subject, or infer a layout.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from jsonschema import Draft202012Validator
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ..mediapipe_runtime import mediapipe_available, model_option

try:
    import cv2  # type: ignore[import-not-found]
except ImportError as exc:  # pragma: no cover - exercised only without the thumbs image stack
    raise RuntimeError("thumbnail compositor needs OpenCV (install the Rushes thumbs extra)") from exc


SCHEMA_ID = "rushes.thumb-brief/1"
FONT = Path(__file__).parents[1] / "data" / "fonts" / "Anton-Regular.ttf"
_RGB = {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1}, "minItems": 3, "maxItems": 3}
_POINT = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}
_BOX = {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4}
_REGION = {
    "type": "object",
    "additionalProperties": False,
    "required": ["cx", "cy", "rx", "ry"],
    "properties": {
        "cx": {"type": "number"},
        "cy": {"type": "number"},
        "rx": {"type": "number", "exclusiveMinimum": 0},
        "ry": {"type": "number", "exclusiveMinimum": 0},
    },
}

BRIEF_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": SCHEMA_ID,
    "type": "object",
    "additionalProperties": False,
    "required": ["schema", "canvas", "plate", "subject", "headline", "output_sizes"],
    "properties": {
        "schema": {"const": SCHEMA_ID},
        "canvas": {
            "type": "object",
            "additionalProperties": False,
            "required": ["width", "height"],
            "properties": {
                "width": {"type": "integer", "minimum": 64},
                "height": {"type": "integer", "minimum": 64},
            },
        },
        "plate": {
            "type": "object",
            "additionalProperties": False,
            "required": ["file", "flip", "anchor", "zoom", "tone", "saturation", "contrast", "vignette", "darken_pools"],
            "properties": {
                "file": {"type": "string", "minLength": 1},
                "flip": {"type": "boolean"},
                "anchor": _POINT,
                "zoom": {"type": "number", "exclusiveMinimum": 0},
                "tone": {"type": "number", "minimum": 0},
                "saturation": {"type": "number", "minimum": 0},
                "contrast": {"type": "number", "minimum": 0},
                "brightness": {"type": "number"},
                "vignette": {"type": "number", "minimum": 0},
                "vignette_scale": {"type": "number", "minimum": 0},
                "crop_inset": _BOX,
                "resize_steps": {"enum": ["combined", "cover_then_zoom"]},
                "darken_pools": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["cx", "cy", "rx", "ry", "k"],
                        "properties": {
                            "cx": {"type": "number"},
                            "cy": {"type": "number"},
                            "rx": {"type": "number", "exclusiveMinimum": 0},
                            "ry": {"type": "number", "exclusiveMinimum": 0},
                            "k": {"type": "number", "minimum": 0, "maximum": 1},
                        },
                    },
                },
            },
        },
        "subject": {"$ref": "#/$defs/subject"},
        "panel": {"$ref": "#/$defs/panel"},
        "headline": {
            "type": "object",
            "additionalProperties": False,
            "required": ["lines", "order"],
            "properties": {
                "order": {"enum": ["behind", "front"]},
                "tuck": {"type": "boolean"},
                "lines": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/line"}},
            },
        },
        "output_sizes": {
            "type": "array",
            "uniqueItems": True,
            "items": {"type": "integer", "minimum": 16},
        },
    },
    "$defs": {
        "subject": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "rgb",
                "alpha",
                "crop",
                "scale",
                "squeeze",
                "placement",
                "head_anchor",
                "flip",
                "grade",
                "retouch",
                "rims",
                "edge_cleanup",
            ],
            "properties": {
                "rgb": {"type": "string", "minLength": 1},
                "alpha": {"type": "string", "minLength": 1},
                "crop": _BOX,
                "scale": {"type": "number", "exclusiveMinimum": 0},
                "squeeze": {"type": "number", "exclusiveMinimum": 0},
                "placement": _POINT,
                "head_anchor": _POINT,
                "flip": {"type": "boolean"},
                "retouch": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["enabled", "strength"],
                    "properties": {
                        "enabled": {"type": "boolean"},
                        "strength": {"type": "number", "minimum": 0, "maximum": 1},
                        "remove_intruders": {"type": "boolean"},
                    },
                },
                "grade": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["black_point", "s_curve", "skin_vibrance", "face", "face_local_sharpen", "eye_mouth_regions"],
                    "properties": {
                        "black_point": {"oneOf": [{"type": "number", "minimum": 0, "maximum": 0.99}, {"const": "auto"}]},
                        "black_floor": {"type": "number", "minimum": 0, "maximum": 1},
                        "s_curve": {"type": "number", "minimum": 0, "maximum": 1},
                        "skin_vibrance": {"type": "number"},
                        "face": _REGION,
                        "local_contrast": {"type": "number"},
                        "local_contrast_radius": {"type": "number", "exclusiveMinimum": 0},
                        "face_shadow_lift": {"type": "number", "minimum": 0, "maximum": 1},
                        "contrast": {"type": "number", "minimum": 0},
                        "warmth": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                        "warmth_end_y": {"type": "number"},
                        "face_local_sharpen": {"type": "number", "minimum": 0},
                        "face_sharpen_radius": {"type": "number", "exclusiveMinimum": 0},
                        "eye_mouth_sharpen": {"type": "number", "minimum": 0},
                        "eye_mouth_radius": {"type": "number", "exclusiveMinimum": 0},
                        "eye_mouth_regions": {"type": "array", "items": _REGION},
                        "global_sharpen": {"type": "number", "minimum": 0},
                        "global_sharpen_radius": {"type": "number", "exclusiveMinimum": 0},
                        "body_start_y": {"type": "number"},
                        "body_end_y": {"type": "number"},
                        "body_darken": {"type": "number", "minimum": 0, "maximum": 1},
                        "body_saturation": {"type": "number"},
                        "body_s_curve": {"type": "number", "minimum": 0, "maximum": 1},
                        "body_cast": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                        "match_plate": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["strength"],
                            "properties": {"strength": {"type": "number", "minimum": 0, "maximum": 1}},
                        },
                    },
                },
                "rims": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["side", "hot", "cool", "opacity"],
                    "properties": {
                        "side": {"type": "number", "minimum": -1, "maximum": 1},
                        "hot": _RGB,
                        "cool": _RGB,
                        "opacity": {
                            "oneOf": [
                                {"type": "number", "minimum": 0},
                                {"type": "array", "items": {"type": "number", "minimum": 0}, "minItems": 2, "maxItems": 2},
                            ]
                        },
                        "width": {"type": "number", "exclusiveMinimum": 0},
                        "power": {"type": "number", "exclusiveMinimum": 0},
                        "bounce": {"type": "number", "minimum": 0},
                        "bounce_direction": {"enum": ["left", "right"]},
                    },
                },
                "edge_cleanup": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["band_darken", "contact_shadow"],
                    "properties": {
                        "guided_refine": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["radius", "epsilon", "low", "width", "erode", "blur"],
                            "properties": {
                                "radius": {"type": "integer", "minimum": 1},
                                "epsilon": {"type": "number", "exclusiveMinimum": 0},
                                "low": {"type": "number"},
                                "width": {"type": "number", "exclusiveMinimum": 0},
                                "erode": {"type": "integer", "minimum": 0},
                                "blur": {"type": "number", "minimum": 0},
                            },
                        },
                        "estimate_foreground": {"type": "boolean"},
                        "edge_px": {"type": "number", "minimum": 0},
                        "recolor_cool_edge": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": [
                                "enabled",
                                "core_erode",
                                "core_max_y",
                                "blur",
                                "b_threshold",
                                "light_threshold",
                                "inner_start",
                                "inner_width",
                            ],
                            "properties": {
                                "enabled": {"type": "boolean"},
                                "core_erode": {"type": "integer", "minimum": 1},
                                "core_max_y": {"type": "number"},
                                "blur": {"type": "number", "exclusiveMinimum": 0},
                                "b_threshold": {"type": "number"},
                                "light_threshold": {"type": "number"},
                                "inner_start": {"type": "number"},
                                "inner_width": {"type": "number", "exclusiveMinimum": 0},
                            },
                        },
                        "band_darken": {"type": "number", "minimum": 0, "maximum": 1},
                        "band_width": {"type": "number", "exclusiveMinimum": 0},
                        "light_wrap": {"type": "number", "minimum": 0},
                        "contact_shadow": {"type": "number", "minimum": 0, "maximum": 1},
                        "shadow_blur": {"type": "number", "minimum": 0},
                        "shadow_offset": _POINT,
                        "shadow_wrap": {"type": "boolean"},
                    },
                },
            },
        },
        "panel": {
            "type": "object",
            "additionalProperties": False,
            "required": ["file", "crop", "tilt", "perspective", "x", "y", "width", "glow"],
            "properties": {
                "file": {"type": "string", "minLength": 1},
                "crop": _BOX,
                "tilt": {"type": "number"},
                "perspective": {"type": "number"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "width": {"type": "integer", "minimum": 16},
                "glow": _RGB,
            },
        },
        "line": {
            "type": "object",
            "additionalProperties": False,
            "required": ["text", "y", "max_width", "start_size", "style", "glow", "extrude", "depth", "stroke"],
            "oneOf": [{"required": ["x"]}, {"required": ["align"]}],
            "properties": {
                "text": {"type": "string", "minLength": 1},
                "x": {"type": "number"},
                "align": {"enum": ["left", "center", "right"]},
                "y": {"type": "number"},
                "max_width": {"type": "number", "exclusiveMinimum": 0},
                "start_size": {"type": "integer", "minimum": 8},
                "style": {
                    "oneOf": [
                        {"enum": ["white", "hot", "cyan"]},
                        {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["top", "bottom"],
                            "properties": {"top": _RGB, "bottom": _RGB},
                        },
                    ]
                },
                "glow": {"oneOf": [{"type": "boolean"}, _RGB]},
                "extrude": _RGB,
                "depth": {"type": "integer", "minimum": 0},
                "stroke": {"type": "integer", "minimum": 0},
            },
        },
    },
}


@dataclass(frozen=True)
class RenderResult:
    image: Image.Image
    metrics: dict[str, Any]
    # Canvas-sized float32 masks (0..1) of where things landed: ``subject`` (placed alpha), ``face`` (the graded face
    # ellipse), ``text`` (union of the headline glyph masks) and ``panel`` (the focal panel's alpha, absent without
    # one). The feed-size scorer (rushes.thumbs.score) reads them; they are not written to disk.
    masks: dict[str, np.ndarray] = field(default_factory=dict)


class BriefError(ValueError):
    """A thumbnail brief does not conform to ``rushes.thumb-brief/1``."""


def _validate(brief: dict[str, Any]) -> None:
    errors = sorted(Draft202012Validator(BRIEF_SCHEMA).iter_errors(brief), key=lambda e: list(e.absolute_path))
    if errors:
        error = errors[0]
        path = ".".join(str(part) for part in error.absolute_path) or "brief"
        raise BriefError(f"invalid thumbnail brief at {path}: {error.message}")
    if brief["headline"].get("tuck", False) and brief["headline"]["order"] != "behind":
        raise BriefError("invalid thumbnail brief at headline.tuck: tuck is allowed only when order is 'behind'")


def _path(base: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else base / path


def _load_rgb(path: Path) -> np.ndarray:
    if path.suffix.lower() == ".npy":
        value = np.load(path)
        if value.ndim != 3 or value.shape[2] != 3:
            raise BriefError(f"subject RGB array must have shape HxWx3: {path}")
        return np.clip(value.astype(np.float32) * (255 if value.max(initial=0) <= 1 else 1), 0, 255)
    return np.asarray(Image.open(path).convert("RGB"), np.float32)


def _load_alpha(path: Path) -> np.ndarray:
    value = np.load(path) if path.suffix.lower() == ".npy" else np.asarray(Image.open(path).convert("L"))
    if value.ndim != 2:
        raise BriefError(f"subject alpha must have shape HxW: {path}")
    integer_input = np.issubdtype(value.dtype, np.integer)
    value = value.astype(np.float32)
    return np.clip(value / (255 if integer_input or value.max(initial=0) > 2 else 1), 0, 1)


def _ellipse(shape: tuple[int, int], spec: dict[str, float], blur: float = 0) -> np.ndarray:
    out = np.zeros(shape, np.float32)
    cv2.ellipse(out, (round(spec["cx"]), round(spec["cy"])), (round(spec["rx"]), round(spec["ry"])), 0, 0, 360, 1, -1)
    return cv2.GaussianBlur(out, (0, 0), blur) if blur else out


def _soft_mask(mask: np.ndarray, radius: float, *, minimum: float = 2.0) -> np.ndarray:
    """Feather a local adjustment by at least 15% of its feature radius."""
    sigma = max(minimum, float(radius) * 0.15)
    soft = cv2.GaussianBlur(np.float32(np.clip(mask, 0, 1)), (0, 0), sigma)
    return np.clip(soft, 0, 1)


def _guided_filter(guide: np.ndarray, src: np.ndarray, radius: int, epsilon: float) -> np.ndarray:
    kernel = (2 * radius + 1, 2 * radius + 1)
    box = lambda value: cv2.boxFilter(value, -1, kernel, borderType=cv2.BORDER_REFLECT)
    mean_g, mean_p = box(guide), box(src)
    aa = (box(guide * src) - mean_g * mean_p) / (box(guide * guide) - mean_g * mean_g + epsilon)
    bb = mean_p - aa * mean_g
    return np.clip(box(aa) * guide + box(bb), 0, 1)


def _plate(spec: dict[str, Any], size: tuple[int, int], base: Path) -> np.ndarray:
    width, height = size
    image = Image.open(_path(base, spec["file"])).convert("RGB")
    if spec["flip"]:
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if inset := spec.get("crop_inset"):
        left, top, right, bottom = inset
        image = image.crop((image.width * left, image.height * top, image.width * right, image.height * bottom))
    scale = max(width / image.width, height / image.height)
    if spec.get("resize_steps", "combined") == "cover_then_zoom":
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
        image = image.resize((round(image.width * spec["zoom"]), round(image.height * spec["zoom"])), Image.Resampling.LANCZOS)
    else:
        image = image.resize(
            (round(image.width * scale * spec["zoom"]), round(image.height * scale * spec["zoom"])),
            Image.Resampling.LANCZOS,
        )
    anchor_x, anchor_y = spec["anchor"]
    x0 = round((image.width - width) * anchor_x)
    y0 = round((image.height - height) * anchor_y)
    out = np.asarray(image.crop((x0, y0, x0 + width, y0 + height)), np.float32) / 255
    hsv = cv2.cvtColor(out, cv2.COLOR_RGB2HSV)
    hsv[..., 1] = np.clip(hsv[..., 1] * spec["saturation"], 0, 1)
    out = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
    out = np.clip((out - 0.5) * spec["contrast"] + 0.5 + spec.get("brightness", 0), 0, 1) * spec["tone"]
    yy, xx = np.mgrid[:height, :width].astype(np.float32)
    vignette = 1 - spec["vignette"] * np.clip(
        ((xx / width - 0.5) ** 2 + (yy / height - 0.5) ** 2) * spec.get("vignette_scale", 2.2), 0, 1
    )
    out *= vignette[..., None]
    for pool in spec["darken_pools"]:
        distance = np.sqrt(((xx - pool["cx"]) / pool["rx"]) ** 2 + ((yy - pool["cy"]) / pool["ry"]) ** 2)
        out *= (1 - pool["k"] * np.clip(1 - distance, 0, 1) ** 1.2)[..., None]
    return out


def _face_zone_from_landmarks(u8: np.ndarray, points: np.ndarray, parts: dict[str, list[int]]) -> tuple[np.ndarray, float] | None:
    """Build the conservative retouch zone from pixel landmarks."""
    height, width = u8.shape[:2]

    def hull(name: str) -> np.ndarray:
        return cv2.convexHull(points[parts[name]].astype(np.int32))

    oval = np.zeros((height, width), np.uint8)
    cv2.fillConvexPoly(oval, hull("oval"), 1)
    face_w = float(points[parts["oval"], 0].max() - points[parts["oval"], 0].min())
    oval = cv2.erode(oval, np.ones((max(3, round(face_w * 0.04)),) * 2, np.uint8))

    keep_out = np.zeros((height, width), np.uint8)
    for name in ("left_eye", "right_eye", "left_brow", "right_brow", "lips"):
        cv2.fillConvexPoly(keep_out, hull(name), 1)
    feature_margin = max(3, round(face_w * 0.025))
    keep_out = cv2.dilate(keep_out, np.ones((feature_margin,) * 2, np.uint8))

    # Protect only the nose ridge/tip and nostril openings. The alar sides and
    # nasolabial cheeks deliberately remain available for faint blemish repair.
    nose = np.zeros((height, width), np.uint8)
    ridge = points[parts["nose_ridge"]].astype(np.int32)
    ridge_width = max(2, round(face_w * 0.018))
    cv2.polylines(nose, [ridge], False, 1, ridge_width, cv2.LINE_AA)
    nostril_radius = max(2, round(face_w * 0.018))
    for index in parts["nostrils"]:
        cv2.circle(nose, tuple(np.rint(points[index]).astype(int)), nostril_radius, 1, -1)
    keep_out = np.maximum(keep_out, nose)

    mouth_y = float(points[parts["lips"], 1].min())
    keep_out[int(mouth_y - face_w * 0.02) :] = 1
    zone = oval.astype(np.float32) * (1 - keep_out)

    lab = cv2.cvtColor(u8, cv2.COLOR_RGB2LAB).astype(np.float32)
    inside = oval > 0
    light = lab[..., 0]
    floor = float(np.percentile(light[inside], 35)) * 0.8
    ycc = cv2.cvtColor(u8, cv2.COLOR_RGB2YCrCb)
    skin = (ycc[..., 1] > 133) & (ycc[..., 1] < 180) & (ycc[..., 2] > 77) & (ycc[..., 2] < 135) & (light > floor)
    zone *= skin
    return (zone, float(points[:, 1].max())) if zone.any() else None


def _face_zone(u8: np.ndarray) -> tuple[np.ndarray, float] | None:
    """Landmark skin zone excluding eyes, brows, lips, nose ridge, nostrils, beard and hair.

    Returns (zone, chin_y), or None when no landmarker or no face is available: retouch then touches nothing (no guessed region).
    """
    if not mediapipe_available():
        return None
    try:
        from ..models import model_path  # noqa: PLC0415

        model = model_path("mediapipe-face-landmarker")
    except Exception:  # noqa: BLE001 - model not downloaded
        return None
    import mediapipe as mp  # noqa: PLC0415
    from mediapipe.tasks.python import BaseOptions, vision  # noqa: PLC0415

    height, width = u8.shape[:2]
    options = vision.FaceLandmarkerOptions(base_options=BaseOptions(**model_option(model)), num_faces=1)
    with vision.FaceLandmarker.create_from_options(options) as landmarker:
        result = landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(u8)))
    if not result.face_landmarks:
        return None
    points = np.array([(p.x * width, p.y * height) for p in result.face_landmarks[0]], np.float32)
    links = vision.FaceLandmarksConnections

    def ids(connections: list[Any]) -> list[int]:
        return sorted({c.start for c in connections} | {c.end for c in connections})

    parts = {
        "oval": ids(links.FACE_LANDMARKS_FACE_OVAL),
        "left_eye": ids(links.FACE_LANDMARKS_LEFT_EYE),
        "right_eye": ids(links.FACE_LANDMARKS_RIGHT_EYE),
        "left_brow": ids(links.FACE_LANDMARKS_LEFT_EYEBROW),
        "right_brow": ids(links.FACE_LANDMARKS_RIGHT_EYEBROW),
        "lips": ids(links.FACE_LANDMARKS_LIPS),
        "nose_ridge": [168, 6, 197, 195, 5, 4, 1],
        "nostrils": [98, 327],
    }
    return _face_zone_from_landmarks(u8, points, parts)


def _remove_intruders(u8: np.ndarray, chin_y: float, strength: float) -> np.ndarray:
    """Heal skin-coloured blobs that enter from the bottom edge well below the chin (a fingertip, a hand), never the neck."""
    height, width = u8.shape[:2]
    ycc = cv2.cvtColor(u8, cv2.COLOR_RGB2YCrCb)
    skin = ((ycc[..., 1] > 138) & (ycc[..., 1] < 180) & (ycc[..., 2] > 77) & (ycc[..., 2] < 130) & (ycc[..., 0] > 60)).astype(
        np.uint8
    )
    skin[: int(chin_y + 0.12 * height)] = 0
    count, labels, stats, _ = cv2.connectedComponentsWithStats(skin, connectivity=8)
    mask = np.zeros((height, width), np.uint8)
    for index in range(1, count):
        x, y, w, h, area = stats[index]
        if y + h >= height - 2 and area >= 60 and area < 0.03 * height * width:
            mask[labels == index] = 1
    if not mask.any():
        return u8
    mask = cv2.dilate(mask, np.ones((13, 13), np.uint8))
    healed = cv2.inpaint(u8, mask, 7, cv2.INPAINT_TELEA)
    feather = cv2.GaussianBlur(mask.astype(np.float32), (0, 0), 4)[..., None] * strength
    return np.uint8(np.clip(u8 * (1 - feather) + healed * feather, 0, 255))


def _retouch(u8: np.ndarray, spec: dict[str, Any], zone: np.ndarray | None = None) -> np.ndarray:
    """Frequency-separation blemish healing and restrained cheek-redness reduction inside the landmark skin zone."""
    if not spec["enabled"] or spec["strength"] == 0:
        return u8.astype(np.float32) / 255
    strength = float(spec["strength"])
    height, width = u8.shape[:2]
    found = _face_zone(u8) if zone is None else None
    chin_y = found[1] if found else None
    if found:
        zone = found[0]
    if spec.get("remove_intruders", True) and chin_y is not None:
        u8 = _remove_intruders(u8, chin_y, strength)
    rgb = u8.astype(np.float32) / 255
    if zone is None:
        return rgb
    zone = cv2.erode(np.uint8(zone > 0.5), np.ones((5, 5), np.uint8)).astype(np.float32)
    radius = np.sqrt(max(float(np.count_nonzero(zone)), 1.0) / np.pi)
    zone_soft = _soft_mask(zone, radius)
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    light, red_channel = lab[..., 0], lab[..., 1]
    red_blur = cv2.GaussianBlur(red_channel, (0, 0), 14)
    light_blur = cv2.GaussianBlur(light, (0, 0), 14)
    spots = (((red_channel - red_blur) > 3.2) | (((light_blur - light) > 7) & ((red_channel - red_blur) > 1.5))) & (zone > 0.5)
    spots = cv2.morphologyEx(spots.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(spots, connectivity=8)
    keep = np.zeros((height, width), np.uint8)
    for index in range(1, count):
        if 4 <= stats[index, cv2.CC_STAT_AREA] <= 700:
            keep[labels == index] = 1
    mask = cv2.GaussianBlur(cv2.dilate(keep, np.ones((9, 9), np.uint8)).astype(np.float32), (0, 0), 2)
    mask = (mask * zone_soft * strength)[..., None]
    low = cv2.GaussianBlur(rgb, (0, 0), 3)
    high = rgb - low
    clear = 1 - np.clip(cv2.dilate(keep, np.ones((15, 15), np.uint8)), 0, 1).astype(np.float32)
    surround = (
        cv2.GaussianBlur(low * clear[..., None], (0, 0), 9) / np.maximum(cv2.GaussianBlur(clear, (0, 0), 9), 0.05)[..., None]
    )
    # Match the hand compositor's frequency separation: replace blemish-scale
    # low colour and retain 40% of the spot's high band at full strength.
    low2 = low * (1 - mask) + surround * mask
    rgb = np.clip(low2 + high * (1 - 0.6 * mask), 0, 1)
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    red_channel = lab[..., 1]
    cheek = zone_soft
    reference = float(np.median(red_channel[zone > 0.5]))
    red_delta = np.clip(0.30 * strength * np.clip(red_channel - reference, 0, None), 0, 1.25)
    # Broad red patches (beside the nose, on the chin) are too large for the spot healer. Pull their a* toward the
    # skin around them by colour only: lightness and texture are untouched, and the pull is capped to a few units.
    patch_scale = max(8.0, radius * 0.16)
    wide_red = cv2.GaussianBlur(red_channel, (0, 0), patch_scale)
    patch = np.clip(red_channel - wide_red - 2.0, 0, 6.0)
    red_delta = red_delta + np.clip(1.2 * strength, 0, 0.6) * patch
    lab[..., 1] = red_channel - red_delta * cheek
    return np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0, 1)


def _transform_region(region: dict[str, float], scale_x: float, scale_y: float, ox: int, oy: int) -> dict[str, float]:
    return {
        "cx": region["cx"] * scale_x + ox,
        "cy": region["cy"] * scale_y + oy,
        "rx": region["rx"] * scale_x,
        "ry": region["ry"] * scale_y,
    }


def _straight_vertical_edge_px(alpha: np.ndarray, source_edges: tuple[int, int]) -> int:
    """Return the longest near-vertical, non-canvas-edge alpha transition."""
    height, width = alpha.shape
    transitions = (alpha[:, 1:] > 0.5) != (alpha[:, :-1] > 0.5)
    near = cv2.dilate(transitions.astype(np.uint8), np.ones((1, 7), np.uint8)) > 0
    margin = round(width * 0.015)
    source_columns = np.zeros(near.shape[1], bool)
    for edge in source_edges:
        if margin < edge < width - margin:
            source_columns[max(edge - 3, 0) : min(edge + 4, near.shape[1])] = True
    near &= source_columns[None, :]
    runs = np.zeros(near.shape[1], np.int32)
    longest = 0
    for row in near:
        runs = (runs + 1) * row
        longest = max(longest, int(runs.max(initial=0)))
    return min(longest, height)


def _straight_horizontal_edge_px(alpha: np.ndarray, source_edges: tuple[int, int]) -> int:
    """Return the longest near-horizontal, non-canvas-top alpha transition."""
    height, width = alpha.shape
    transitions = (alpha[1:] > 0.5) != (alpha[:-1] > 0.5)
    near = cv2.dilate(transitions.astype(np.uint8), np.ones((7, 1), np.uint8)) > 0
    margin = round(height * 0.015)
    source_rows = np.zeros(near.shape[0], bool)
    for edge in source_edges:
        if margin < edge < height - margin:
            source_rows[max(edge - 3, 0) : min(edge + 4, near.shape[0])] = True
    near &= source_rows[:, None]
    runs = np.zeros(near.shape[0], np.int32)
    longest = 0
    for column in near.T:
        runs = (runs + 1) * column
        longest = max(longest, int(runs.max(initial=0)))
    return min(longest, width)


def _bottom_gap(alpha: np.ndarray) -> tuple[int, float]:
    """Measure bottom contact across the broad, lowest part of a subject."""
    height = alpha.shape[0]
    occupied = alpha > 0.5
    rows = np.where(occupied, np.arange(height)[:, None], -1)
    lowest = rows.max(axis=0)
    lowest = lowest[lowest >= 0]
    if not len(lowest) or int(lowest.max()) < round(height * 0.9):
        return 0, 1.0
    near_bottom = lowest[lowest >= int(lowest.max()) - max(2, round(height * 0.02))]
    contact = float((near_bottom >= height - 1).mean())
    tenth = int(np.percentile(near_bottom, 10, method="lower"))
    return max(0, height - 1 - tenth), contact


def _skin_clipped_fraction(rgb: np.ndarray, alpha: np.ndarray, face: np.ndarray) -> float:
    skin = (face > 0.5) & (alpha > 0.95)
    return float(np.any(rgb >= 252 / 255, axis=2)[skin].mean()) if skin.any() else 0.0


def _face_chroma_metrics(before: np.ndarray, after: np.ndarray, pixels: np.ndarray) -> tuple[float, float]:
    """Return median C* delta and circular hue delta for an already-located face."""
    if not pixels.any():
        return 0.0, 0.0
    before_lab = cv2.cvtColor(np.float32(np.clip(before, 0, 1)), cv2.COLOR_RGB2LAB)
    after_lab = cv2.cvtColor(np.float32(np.clip(after, 0, 1)), cv2.COLOR_RGB2LAB)
    before_ab = np.median(before_lab[pixels, 1:3], axis=0)
    after_ab = np.median(after_lab[pixels, 1:3], axis=0)
    before_c = float(np.median(np.linalg.norm(before_lab[pixels, 1:3], axis=1)))
    after_c = float(np.median(np.linalg.norm(after_lab[pixels, 1:3], axis=1)))
    before_hue = float(np.degrees(np.arctan2(before_ab[1], before_ab[0])))
    after_hue = float(np.degrees(np.arctan2(after_ab[1], after_ab[0])))
    hue_delta = abs((after_hue - before_hue + 180) % 360 - 180)
    return after_c - before_c, hue_delta


def _match_plate_grade(
    rgb: np.ndarray,
    background: np.ndarray,
    alpha: np.ndarray,
    face: np.ndarray,
    strength: float,
) -> tuple[np.ndarray, float, list[float], float, float, float]:
    """Apply a bounded, spatially smooth exposure/cast delta relative to the local plate."""
    face_pixels = (face > 0.5) & (alpha > 0.95)
    if strength <= 0:
        return rgb, 1.0, [0.0, 0.0], _skin_clipped_fraction(rgb, alpha, face), 0.0, 0.0

    body = (alpha > 0.5) & (face < 0.1)
    if not body.any():
        return rgb, 1.0, [0.0, 0.0], _skin_clipped_fraction(rgb, alpha, face), 0.0, 0.0
    radius = max(3, round(min(rgb.shape[:2]) * 0.025))
    local_plate = cv2.dilate(body.astype(np.uint8), np.ones((radius, radius), np.uint8)) > 0
    subject_luma = cv2.cvtColor(np.float32(np.clip(rgb, 0, 1)), cv2.COLOR_RGB2GRAY)
    plate_luma = cv2.cvtColor(np.float32(np.clip(background, 0, 1)), cv2.COLOR_RGB2GRAY)
    source_level = float(np.median(subject_luma[body]))
    target_level = float(np.median(plate_luma[local_plate]))
    ratio = np.clip(target_level / max(source_level, 1e-4), 0.8, 1.25)
    requested_gain = float(1 + strength * (ratio - 1))

    subject_lab = cv2.cvtColor(np.float32(np.clip(rgb, 0, 1)), cv2.COLOR_RGB2LAB)
    plate_lab = cv2.cvtColor(np.float32(np.clip(background, 0, 1)), cv2.COLOR_RGB2LAB)
    cast = np.median(plate_lab[local_plate, 1:3], axis=0) - np.median(subject_lab[body, 1:3], axis=0)
    cast = np.clip(cast * strength, -2.5, 2.5)

    face_radius = np.sqrt(max(float(np.count_nonzero(face > 0.5)), 1.0) / np.pi)
    face_soft = _soft_mask(face, face_radius) * alpha
    subject_light = subject_lab[..., 0] / 100
    face_level = float(np.median(subject_light[face_pixels])) if face_pixels.any() else source_level
    # Plate colour belongs on clothes, not on skin. The broad feather avoids a colour seam at ears and hair.
    cast_weight = alpha * (1 - face_soft)

    def apply(gain: float) -> np.ndarray:
        # One monotonic curve covers the whole subject. It lifts midtones but converges smoothly to unchanged black
        # and white, so neither a protected-highlight extension nor a face-shaped gain field can become visible.
        delta = gain - 1.0
        # The curve acts on Lab L* only: scaling RGB by a luma ratio also scales chroma, which made skin pinker and the
        # irises bluer than the unmatched frame (measured a* +8 on cheeks, eye saturation +55% against the hand grade).
        lab = subject_lab.copy()
        light = np.clip(lab[..., 0] / 100, 0, 1)
        lab[..., 0] = np.clip(light + 2.0 * delta * light * (1 - light), 0, 1) * 100
        lab[..., 1] += cast[0] * cast_weight
        lab[..., 2] += cast[1] * cast_weight
        if face_pixels.any() and face_level < 0.543:
            # Bring an under-exposed face toward a normal skin midtone with one smooth rational curve in Lab L*. The
            # broad feather changes only curve strength; unlike an ellipse gain, it has no constant-level disc edge.
            curve_strength = min(1.0, strength * 1.6)
            target = face_level + curve_strength * (0.543 - face_level)
            knee = face_level * (1 - target) / max(target * (1 - face_level), 1e-4)
            face_curve = subject_light / np.maximum(subject_light + knee * (1 - subject_light), 1e-4)
            # No contrast step after the lift: it burned out the highlights of a normally lit face and crushed its shadows.
            lab[..., 0] = lab[..., 0] * (1 - face_soft) + face_curve * 100 * face_soft
        lab[..., 1:3] = lab[..., 1:3] * (1 - face_soft[..., None]) + subject_lab[..., 1:3] * face_soft[..., None]
        # Lifting an under-exposed face washes out its colour, so chroma is restored in proportion to the lift. A
        # properly exposed face is not lifted and gets no boost (the boost alone made such skin pink).
        lift_share = float(np.clip((0.543 - face_level) / 0.2, 0, 1))
        lab[..., 1:3] *= 1 + 0.55 * lift_share * face_soft[..., None]
        shoulder = np.maximum(lab[..., 0] - 85, 0)
        lab[..., 0] = np.where(shoulder > 0, 85 + 10 * np.tanh(shoulder / 10), lab[..., 0])
        result = np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0, 1)
        # Compress only out-of-gamut highlights, continuously and along the same hue ray. Unlike a face-region
        # desaturation this leaves ordinary skin chroma alone and cannot draw an ellipse at the head boundary.
        for _ in range(4):
            risk = np.clip((result.max(axis=2) - 0.985) / 0.015, 0, 1)
            if float(risk.max()) <= 0:
                break
            lab[..., 1:3] *= 1 - 0.35 * risk[..., None]
            result = np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0, 1)
        return result

    gain = requested_gain
    matched = apply(gain)
    clipped = _skin_clipped_fraction(matched, alpha, face)
    while clipped > 0.005 and gain > 0.8:
        gain = max(0.8, gain - 0.01)
        matched = apply(gain)
        clipped = _skin_clipped_fraction(matched, alpha, face)
    chroma_shift, hue_shift = _face_chroma_metrics(rgb, matched, face_pixels)
    return matched, float(gain), [float(cast[0]), float(cast[1])], clipped, chroma_shift, hue_shift


def harden_edge(alpha: np.ndarray, edge_px: float) -> np.ndarray:
    """Re-centre a soft matte ramp on its 0.5 contour, ``edge_px`` wide at the output scale. A model matte computed at
    ~1 MP and scaled to the subject carries a ramp tens of pixels wide whose translucent pixels still hold the old
    (often bright) background: on a new plate that reads as a pale halo and a blurred, pasted-on edge. Only the ramp
    changes; solid subject and clear background stay as they were."""
    if edge_px <= 0:
        return alpha
    alpha = np.asarray(alpha, np.float32)
    # signed distance (px) to the 0.5 contour, from the local slope of the ramp: (alpha - 0.5) / |grad alpha|
    gx = cv2.Sobel(alpha, cv2.CV_32F, 1, 0, ksize=3) / 8.0
    gy = cv2.Sobel(alpha, cv2.CV_32F, 0, 1, ksize=3) / 8.0
    slope = np.maximum(np.hypot(gx, gy), 1e-3)
    ramp = np.clip((alpha - 0.5) / slope / max(edge_px, 0.5) + 0.5, 0.0, 1.0)
    ramp = ramp * ramp * (3.0 - 2.0 * ramp)
    return np.where((alpha > 0.0) & (alpha < 1.0), ramp, alpha).astype(np.float32)


HEAD_HALF_WIDTH = 1.5  # the head's half-width in face-oval radii (ears and hair), for the bleed gate


def _head_bleeds(
    alpha: np.ndarray,
    origin: tuple[int, int],
    size: tuple[int, int],
    chin_y: float,
    head_x: tuple[float, float] | None = None,
) -> bool:
    """Whether the head (subject above the chin line, within ``head_x`` canvas columns when given) leaves the canvas
    at the top or a side. Shoulders running off the bottom or a side are the intended bust framing, not a bleed."""
    ox, oy = origin
    width, height = size
    rows = max(0, min(alpha.shape[0], round(chin_y - oy)))
    head = alpha[:rows] > 0.5
    if head_x is not None:
        columns = np.arange(alpha.shape[1]) + ox
        head &= ((columns >= head_x[0]) & (columns <= head_x[1]))[None, :]
    ys, xs = np.nonzero(head)
    if not len(xs):
        return False
    return bool(oy + int(ys.min()) < 0 or ox + int(xs.min()) < 0 or ox + int(xs.max()) >= width)


def edge_halo(canvas: np.ndarray, plate: np.ndarray, alpha: np.ndarray, ring_px: float = 6.0) -> float:
    """Mean luma (0-255) by which the composite outside the subject's 0.5 contour, within ``ring_px``, is brighter
    than the plate there: a bright fringe carried over from the source background (a halo). 0 when there is none."""
    outside = alpha < 0.5
    if outside.all() or not outside.any():
        return 0.0
    distance = cv2.distanceTransform(outside.astype(np.uint8), cv2.DIST_L2, 5)
    ring = outside & (distance <= ring_px)
    if not ring.any():
        return 0.0
    luma = np.asarray([0.2126, 0.7152, 0.0722], np.float32)
    lift = (canvas[ring] @ luma - plate[ring] @ luma) * 255
    return round(float(np.clip(lift, 0, None).mean()), 3)


def _subject(
    spec: dict[str, Any], size: tuple[int, int], base: Path, background: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool, float, float, list[float], float, float, tuple[int, int, int, int]]:
    width, height = size
    full_rgb = _load_rgb(_path(base, spec["rgb"]))
    full_alpha = _load_alpha(_path(base, spec["alpha"]))
    x, y, crop_width, crop_height = (round(value) for value in spec["crop"])
    rgb = full_rgb[y : y + crop_height, x : x + crop_width]
    alpha = full_alpha if full_alpha.shape == (crop_height, crop_width) else full_alpha[y : y + crop_height, x : x + crop_width]
    if rgb.shape[:2] != alpha.shape:
        raise BriefError(f"subject RGB crop {rgb.shape[:2]} and alpha {alpha.shape} do not match")
    if spec["flip"]:
        rgb, alpha = rgb[:, ::-1].copy(), alpha[:, ::-1].copy()
    refine = spec["edge_cleanup"].get("guided_refine")
    if refine:
        gray = cv2.cvtColor(rgb.astype(np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32) / 255
        alpha = _guided_filter(gray, alpha, refine["radius"], refine["epsilon"])
        alpha = np.clip((alpha - refine["low"]) / refine["width"], 0, 1)
        if refine["erode"]:
            alpha = cv2.erode(alpha, np.ones((refine["erode"], refine["erode"]), np.uint8))
        if refine["blur"]:
            alpha = cv2.GaussianBlur(alpha, (0, 0), refine["blur"])
    rgb = _retouch(np.uint8(np.clip(rgb, 0, 255)), spec["retouch"])
    new_width = round(rgb.shape[1] * spec["scale"] * spec["squeeze"])
    new_height = round(rgb.shape[0] * spec["scale"])
    interpolation = cv2.INTER_AREA if spec["scale"] < 1 else cv2.INTER_LANCZOS4
    rgb = cv2.resize(rgb, (new_width, new_height), interpolation=interpolation)
    alpha = cv2.resize(alpha, (new_width, new_height), interpolation=cv2.INTER_AREA if spec["scale"] < 1 else cv2.INTER_LINEAR)
    source_head_x, source_head_y = spec["head_anchor"]
    place_x, place_y = spec["placement"]
    ox = round(place_x - source_head_x * spec["scale"] * spec["squeeze"])
    oy = round(place_y - source_head_y * spec["scale"])
    grade = spec["grade"]
    face_spec = _transform_region(grade["face"], spec["scale"] * spec["squeeze"], spec["scale"], ox, oy)
    bleeds = _head_bleeds(
        alpha,
        (ox, oy),
        (width, height),
        face_spec["cy"] + face_spec["ry"],
        (face_spec["cx"] - HEAD_HALF_WIDTH * face_spec["rx"], face_spec["cx"] + HEAD_HALF_WIDTH * face_spec["rx"]),
    )
    if edge_px := spec["edge_cleanup"].get("edge_px"):
        alpha = harden_edge(alpha, float(edge_px))
    canvas_rgb = np.zeros((height, width, 3), np.float32)
    canvas_alpha = np.zeros((height, width), np.float32)
    x0, y0, x1, y1 = max(ox, 0), max(oy, 0), min(ox + new_width, width), min(oy + new_height, height)
    if x1 <= x0 or y1 <= y0:
        raise BriefError("subject placement is entirely outside the canvas")
    canvas_rgb[y0:y1, x0:x1] = rgb[y0 - oy : y1 - oy, x0 - ox : x1 - ox]
    canvas_alpha[y0:y1, x0:x1] = alpha[y0 - oy : y1 - oy, x0 - ox : x1 - ox]
    if spec["edge_cleanup"].get("estimate_foreground", False):
        try:
            from pymatting import estimate_foreground_ml  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError("subject.edge_cleanup.estimate_foreground needs the Rushes thumbs extra (pymatting)") from exc
        canvas_rgb = estimate_foreground_ml(canvas_rgb.astype(np.float64), canvas_alpha.astype(np.float64)).astype(np.float32)
    face = _ellipse((height, width), face_spec)
    face_radius = min(face_spec["rx"], face_spec["ry"])
    face_soft_2d = _soft_mask(face, face_radius) * canvas_alpha
    cool_edge = spec["edge_cleanup"].get("recolor_cool_edge")
    if cool_edge and cool_edge["enabled"]:
        lab_edge = cv2.cvtColor(np.uint8(np.clip(canvas_rgb * 255, 0, 255)), cv2.COLOR_RGB2LAB).astype(np.float32)
        distance_in = cv2.distanceTransform((canvas_alpha > 0.5).astype(np.uint8), cv2.DIST_L2, 5)
        yy_edge = np.arange(height, dtype=np.float32)[:, None]
        alpha_u8 = np.uint8(np.clip(canvas_alpha * 255, 0, 255))
        core = (cv2.erode(alpha_u8, np.ones((cool_edge["core_erode"], cool_edge["core_erode"]), np.uint8)) > 128).astype(
            np.float32
        )
        core *= yy_edge < cool_edge["core_max_y"]
        numerator = cv2.GaussianBlur(lab_edge * core[..., None], (0, 0), cool_edge["blur"])
        denominator = cv2.GaussianBlur(core, (0, 0), cool_edge["blur"])[..., None]
        skin_lab = numerator / np.maximum(denominator, 0.02)
        cool = np.clip((cool_edge["b_threshold"] - lab_edge[..., 2]) / 8, 0, 1)
        cool *= np.clip((lab_edge[..., 0] - cool_edge["light_threshold"]) / 30, 0, 1)
        weight = (
            cool
            * np.clip(1 - (distance_in - cool_edge["inner_start"]) / cool_edge["inner_width"], 0, 1)
            * (canvas_alpha > 0.02)
            * (yy_edge < cool_edge["core_max_y"])
        )
        weight = _soft_mask(weight, face_radius)[..., None] * (1 - 0.9 * face_soft_2d[..., None])
        target = skin_lab.copy()
        target[..., 0] = np.minimum(lab_edge[..., 0], skin_lab[..., 0] * 1.08)
        mixed = lab_edge * (1 - weight) + target * weight
        canvas_rgb = cv2.cvtColor(np.uint8(np.clip(mixed, 0, 255)), cv2.COLOR_LAB2RGB).astype(np.float32) / 255
    face_soft = face_soft_2d[..., None]
    f = np.clip(canvas_rgb, 0, 1)
    lab = cv2.cvtColor(f, cv2.COLOR_RGB2LAB)
    light = lab[..., 0] / 100
    if amount := grade.get("local_contrast", 0):
        light = np.clip(light + amount * (light - cv2.GaussianBlur(light, (0, 0), grade.get("local_contrast_radius", 40))), 0, 1)
    light = np.clip(0.5 + (light - 0.5) * grade.get("contrast", 1), 0, 1)
    lab[..., 0] = light * 100
    warm_a, warm_b = grade.get("warmth", [0, 0])
    if warm_a or warm_b:
        yy = np.arange(height, dtype=np.float32)[:, None]
        skin = np.clip(1 - (yy - grade.get("warmth_end_y", height * 0.45)) / max(height * 0.14, 1), 0, 1)
        lab[..., 1] += warm_a * canvas_alpha * skin
        lab[..., 2] += warm_b * canvas_alpha * skin
    f = np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0, 1)
    if amount := grade.get("face_shadow_lift", 0):
        luma = cv2.cvtColor(f, cv2.COLOR_RGB2GRAY)
        # Lift only the lower half of the tonal range.  The squared shoulder is
        # continuous and reaches exactly zero at 0.5, so highlights do not rise.
        shadows = np.clip(1 - luma / 0.5, 0, 1) ** 2 * face_soft[..., 0]
        f = np.clip(f + amount * (1 - f) * shadows[..., None], 0, 1)
    if amount := grade["face_local_sharpen"]:
        lab = cv2.cvtColor(f, cv2.COLOR_RGB2LAB)
        light = lab[..., 0] / 100
        sharp = np.clip(light + amount * (light - cv2.GaussianBlur(light, (0, 0), grade.get("face_sharpen_radius", 18))), 0, 1)
        lab[..., 0] = (light * (1 - face_soft[..., 0]) + sharp * face_soft[..., 0]) * 100
        f = np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0, 1)
    if grade["skin_vibrance"]:
        hsv = cv2.cvtColor(f, cv2.COLOR_RGB2HSV)
        hsv[..., 1] = np.clip(hsv[..., 1] * (1 + grade["skin_vibrance"] * face_soft[..., 0]), 0, 1)
        f = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
    if amount := grade.get("eye_mouth_sharpen", 0):
        detail = np.zeros((height, width), np.float32)
        for region in grade["eye_mouth_regions"]:
            transformed = _transform_region(region, spec["scale"] * spec["squeeze"], spec["scale"], ox, oy)
            detail = np.maximum(detail, _ellipse((height, width), transformed))
        detail_radius = max(min(region["rx"], region["ry"]) for region in grade["eye_mouth_regions"])
        detail = _soft_mask(detail, detail_radius)[..., None]
        blurred = cv2.GaussianBlur(f, (0, 0), grade.get("eye_mouth_radius", 2.2))
        f = np.clip(f + (f - blurred) * amount * detail, 0, 1)
    if amount := grade.get("global_sharpen", 0):
        blurred = cv2.GaussianBlur(f, (0, 0), grade.get("global_sharpen_radius", 1.6))
        f = np.clip(f + (f - blurred) * amount, 0, 1)
    yy = np.arange(height, dtype=np.float32)[:, None]
    body_start = grade.get("body_start_y", height + 1)
    body_end = grade.get("body_end_y", height + 2)
    body = np.clip((yy - body_start) / max(body_end - body_start, 1), 0, 1)
    f *= 1 - grade.get("body_darken", 0) * body[..., None]
    if grade.get("body_saturation", 0):
        hsv = cv2.cvtColor(np.float32(f), cv2.COLOR_RGB2HSV)
        hsv[..., 1] = np.clip(hsv[..., 1] * (1 + grade["body_saturation"] * body), 0, 1)
        f = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
    if amount := grade.get("body_s_curve", 0):
        curve = f * f * (3 - 2 * f)
        f = f * (1 - amount * body[..., None]) + curve * amount * body[..., None]
    if cast := grade.get("body_cast"):
        f += np.asarray(cast, np.float32) * body[..., None] * (1 - f)
    black_point = grade["black_point"]
    if black_point == "auto":
        tee = (canvas_alpha > 0.95) & (yy > body_start)
        black_point = max(float(np.percentile(cv2.cvtColor(f, cv2.COLOR_RGB2GRAY)[tee], 5)) - 10 / 255, 0) if tee.any() else 0
    f = np.clip((f - black_point) / (1 - black_point), 0, 1)
    floor = grade.get("black_floor", 0)
    f = floor + f * (1 - floor)
    if amount := grade["s_curve"]:
        curve = f * f * (3 - 2 * f)
        f = np.clip(f * (1 - amount) + curve * amount, 0, 1)
    rim = spec["rims"]
    gradient = cv2.GaussianBlur(canvas_alpha, (0, 0), 16)
    gx = cv2.Sobel(gradient, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gradient, cv2.CV_32F, 0, 1, ksize=3)
    normals = -np.dstack([gx, gy])
    normals /= np.maximum(np.linalg.norm(normals, axis=2, keepdims=True), 1e-6)
    distance = cv2.distanceTransform((canvas_alpha > 0.5).astype(np.uint8), cv2.DIST_L2, 5)

    def rim_mask(direction: tuple[float, float]) -> np.ndarray:
        vector = np.asarray(direction, np.float32)
        vector /= np.linalg.norm(vector)
        return (
            np.clip((normals * vector).sum(2), 0, 1) ** rim.get("power", 3)
            * np.exp(-distance / rim.get("width", 6))
            * (canvas_alpha > 0.5)
        )

    opacity = rim["opacity"] if isinstance(rim["opacity"], list) else [rim["opacity"], rim["opacity"]]
    # Coloured edge light is useful on clothes, but on a head it reads as purple/blue skin contamination, and on dark
    # hair as a purple tint: the whole head (everything above the chin line, not only the face oval) is guarded.
    chin_y = face_spec["cy"] + face_spec["ry"]
    head_rows = np.clip((chin_y + face_radius * 0.5 - np.arange(height, dtype=np.float32)) / max(face_radius * 0.5, 1), 0, 1)
    face_edge_guard = 1 - 0.92 * face_soft_2d
    head = (head_rows[:, None] * (canvas_alpha > 0.02))[..., None]

    def rim_colour(colour: list[float]) -> np.ndarray:
        # on the head the rim keeps its brightness but loses its hue: a neutral light, never a purple or blue tint
        value = np.asarray(colour, np.float32)
        neutral = np.full(3, float(value @ np.asarray([0.2126, 0.7152, 0.0722], np.float32)), np.float32)
        return value * (1 - head) + neutral * head

    hot_mask = rim_mask((rim["side"], -0.2)) * face_edge_guard
    cool_mask = rim_mask((-rim["side"], -0.5)) * face_edge_guard
    f += rim_colour(rim["hot"]) * hot_mask[..., None] * opacity[0] * (1 - 0.5 * f)
    f += rim_colour(rim["cool"]) * cool_mask[..., None] * opacity[1] * (1 - 0.5 * f)
    if bounce := rim.get("bounce", 0):
        axis = np.linspace(0, 1, width, dtype=np.float32)
        if rim.get("bounce_direction", "right") == "left":
            axis = axis[::-1]
        bounce_mask = (axis**2)[None, :] * canvas_alpha * (1 - 0.85 * face_soft_2d)
        f += np.asarray(rim["hot"], np.float32) * bounce * bounce_mask[..., None]
    f = np.clip(f, 0, 1)
    edge = spec["edge_cleanup"]
    distance_inside = cv2.distanceTransform((canvas_alpha > 0.5).astype(np.uint8), cv2.DIST_L2, 5)
    if wrap_amount := edge.get("light_wrap", 0):
        wrap_mask = np.exp(-distance_inside / 7) * (canvas_alpha > 0.02) * (1 - 0.9 * face_soft_2d)
        wrap = wrap_mask[..., None] * wrap_amount
        blurred_background = cv2.GaussianBlur(background, (0, 0), 30)
        f = np.clip(f * (1 - wrap * 0.6) + blurred_background * 1.6 * wrap * 0.6, 0, 1)
    if edge["band_darken"]:
        band = np.exp(-distance_inside / edge.get("band_width", 5))[..., None] * (canvas_alpha > 0.02)[..., None]
        f *= 1 - edge["band_darken"] * band
    match = grade.get("match_plate")
    if match:
        f, match_gain, match_cast, clipped, face_chroma_shift, face_hue_shift = _match_plate_grade(
            np.clip(f, 0, 1), background, canvas_alpha, face, match["strength"]
        )
    else:
        match_gain, match_cast = 1.0, [0.0, 0.0]
        face_chroma_shift = face_hue_shift = 0.0
        clipped = _skin_clipped_fraction(f, canvas_alpha, face)
    return (
        np.clip(f, 0, 1),
        canvas_alpha,
        face,
        bleeds,
        clipped,
        match_gain,
        match_cast,
        face_chroma_shift,
        face_hue_shift,
        (
            ox,
            ox + new_width,
            oy,
            oy + new_height,
        ),
    )


_STYLES = {
    "white": ((255, 255, 255), (214, 228, 248)),
    "hot": ((255, 214, 80), (255, 110, 30)),
    "cyan": ((120, 255, 240), (40, 170, 255)),
}


def _text_layer(size: tuple[int, int], spec: dict[str, Any]) -> tuple[Image.Image, np.ndarray, dict[str, Any]]:
    width, height = size
    font_size = spec["start_size"]
    while font_size > 40:
        font = ImageFont.truetype(FONT, font_size)
        if font.getlength(spec["text"]) <= spec["max_width"]:
            break
        font_size -= 4
    font = ImageFont.truetype(FONT, font_size)
    length = font.getlength(spec["text"])
    if "x" in spec:
        x = spec["x"]
    elif spec["align"] == "center":
        x = (width - length) / 2
    elif spec["align"] == "right":
        x = width - length
    else:
        x = 0
    y = spec["y"]
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    glow = spec["glow"]
    if glow:
        color = tuple(round(c * 255) for c in glow) if isinstance(glow, list) else (255, 100, 30)
        glow_layer = Image.new("RGBA", size, (0, 0, 0, 0))
        ImageDraw.Draw(glow_layer).text((x, y), spec["text"], font=font, fill=color + (255,))
        glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(30))
        layer.alpha_composite(glow_layer)
        layer.alpha_composite(glow_layer)
    extrude = tuple(round(c * 255) for c in spec["extrude"])
    for index in range(spec["depth"], 0, -1):
        draw.text(
            (x + index * 0.7, y + index),
            spec["text"],
            font=font,
            fill=extrude + (255,),
            stroke_width=max(spec["stroke"] - 2, 0),
            stroke_fill=(0, 0, 0, 255),
        )
    draw.text((x, y), spec["text"], font=font, fill=(0, 0, 0, 255), stroke_width=spec["stroke"], stroke_fill=(0, 0, 0, 255))
    mask_image = Image.new("L", size, 0)
    ImageDraw.Draw(mask_image).text((x, y), spec["text"], font=font, fill=255)
    mask = np.asarray(mask_image, np.float32) / 255
    style = spec["style"]
    top, bottom = (
        _STYLES[style]
        if isinstance(style, str)
        else (tuple(round(c * 255) for c in style["top"]), tuple(round(c * 255) for c in style["bottom"]))
    )
    bbox = font.getbbox(spec["text"])
    glyph_height = max(bbox[3] - bbox[1], 1)
    ratio = np.clip((np.arange(height)[:, None] - (y + bbox[1])) / glyph_height, 0, 1)
    gradient = np.empty((height, width, 3), np.float32)
    for channel in range(3):
        gradient[..., channel] = top[channel] * (1 - ratio) + bottom[channel] * ratio
    layer.paste(Image.fromarray(np.uint8(gradient)), (0, 0), mask_image)
    clipped = (
        x + bbox[0] - spec["stroke"] < 0
        or y + bbox[1] - spec["stroke"] < 0
        or x + bbox[2] + spec["stroke"] + spec["depth"] * 0.7 > width
        or y + bbox[3] + spec["stroke"] + spec["depth"] > height
    )
    return layer, mask, {"font_size": font_size, "glyph_height": glyph_height, "clipped": clipped}


def _blend(canvas: np.ndarray, layer: Image.Image) -> None:
    rgba = np.asarray(layer, np.float32) / 255
    canvas[:] = canvas * (1 - rgba[..., 3:4]) + rgba[..., :3] * rgba[..., 3:4]


def _plate_for_type(
    plate: np.ndarray, layers: list[tuple[Image.Image, np.ndarray, dict[str, Any]]], lines: list[dict[str, Any]]
) -> tuple[np.ndarray, float]:
    """Measure the padded type area, then shade the entire text side just enough for contrast."""
    union = np.maximum.reduce([mask for _, mask, _ in layers])
    ys, xs = np.where(union > 0)
    if not len(xs):
        return plate, 0.0
    height, width = union.shape
    pad_x, pad_y = round(width * 0.025), round(height * 0.025)
    x0, x1 = max(0, int(xs.min()) - pad_x), min(width, int(xs.max()) + 1 + pad_x)
    y0, y1 = max(0, int(ys.min()) - pad_y), min(height, int(ys.max()) + 1 + pad_y)
    type_lumas = []
    for line in lines:
        style = line["style"]
        colors = (
            _STYLES[style]
            if isinstance(style, str)
            else (
                tuple(round(value * 255) for value in style["top"]),
                tuple(round(value * 255) for value in style["bottom"]),
            )
        )
        type_lumas.append(min(0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2] for c in colors) / 255)
    type_luma = min(type_lumas)

    def measure(value: np.ndarray) -> tuple[np.ndarray, float]:
        sample = cv2.cvtColor(np.float32(np.clip(value[y0:y1, x0:x1], 0, 1)), cv2.COLOR_RGB2GRAY)
        level = float(sample.mean())
        return sample, (max(type_luma, level) + 0.05) / (min(type_luma, level) + 0.05)

    sample, contrast = measure(plate)
    if contrast >= 2.5:
        return plate, contrast

    # Smoothstep across the frame, mirrored for right-hand text. Multiplying all
    # channels equally preserves hue. Mean luma is linear in the shade strength.
    distance = np.linspace(0, 1, width, dtype=np.float32)
    if x0 + x1 > width:
        distance = distance[::-1]
    t = np.clip((distance - 0.30) / 0.60, 0, 1)
    shade = 1 - t * t * (3 - 2 * t)
    target = (type_luma + 0.05) / 2.5 - 0.05
    reduction = float((sample * shade[x0:x1]).mean())
    strength = min(0.96, (float(sample.mean()) - target + 1e-6) / max(reduction, 1e-6))
    out = plate * (1 - strength * shade[None, :, None])
    return out, measure(out)[1]


PANEL_CLARITY = 0.35  # local-contrast gain on the screenshot panel; tones and colours are kept


def _panel(spec: dict[str, Any], base: Path) -> np.ndarray:
    image = Image.open(_path(base, spec["file"])).convert("RGB").crop(tuple(spec["crop"]))
    value = np.asarray(image, np.float32) / 255
    # The screenshot keeps its own tones and colours: a dark UI stays dark, a light one light. Only local clarity is
    # added (detail over a 22 px surround), so its type and widgets stay crisp after the downscale. A global lift or
    # contrast stretch around mid-grey turned dark interfaces pale grey-purple (#131).
    lab = cv2.cvtColor(value, cv2.COLOR_RGB2LAB)
    light = lab[..., 0] / 100
    light = np.clip(light + PANEL_CLARITY * (light - cv2.GaussianBlur(light, (0, 0), 22)), 0, 1)
    lab[..., 0] = light * 100
    value = np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0, 1)
    width = spec["width"]
    height = round(width * value.shape[0] / value.shape[1])
    value = cv2.resize(value, (width, height), interpolation=cv2.INTER_AREA)
    alpha = np.zeros((height, width), np.float32)
    radius = 26
    cv2.rectangle(alpha, (radius, 0), (width - radius, height), 1, -1)
    cv2.rectangle(alpha, (0, radius), (width, height - radius), 1, -1)
    for cx, cy in ((radius, radius), (width - radius, radius), (radius, height - radius), (width - radius, height - radius)):
        cv2.circle(alpha, (cx, cy), radius, 1, -1)
    alpha = cv2.GaussianBlur(alpha, (0, 0), 0.8)
    border = cv2.GaussianBlur(alpha - cv2.erode(alpha, np.ones((11, 11), np.uint8)), (0, 0), 0.8)
    horizontal = np.linspace(0, 1, width, dtype=np.float32)[None, :, None]
    border_color = np.array([0.15, 0.95, 1]) * (1 - horizontal) + np.array([0.75, 0.35, 1]) * horizontal
    value = np.clip(value * (1 - border[..., None]) + border_color * border[..., None], 0, 1)
    rgba = np.dstack([value, alpha])
    if spec["tilt"] or spec["perspective"]:
        pad = 120
        large = np.zeros((height + pad * 2, width + pad * 2, 4), np.float32)
        large[pad : pad + height, pad : pad + width] = rgba
        source = np.float32([[pad, pad], [pad + width, pad], [pad + width, pad + height], [pad, pad + height]])
        perspective = spec["perspective"]
        destination = source + np.float32(
            [
                [0, perspective * height],
                [0, -perspective * height],
                [0, perspective * height * 0.2],
                [0, -perspective * height * 0.2],
            ]
        )
        matrix = cv2.getPerspectiveTransform(source, destination)
        large = cv2.warpPerspective(large, matrix, (large.shape[1], large.shape[0]), flags=cv2.INTER_LANCZOS4)
        rotation = cv2.getRotationMatrix2D((large.shape[1] / 2, large.shape[0] / 2), spec["tilt"], 1)
        rgba = cv2.warpAffine(large, rotation, (large.shape[1], large.shape[0]), flags=cv2.INTER_LANCZOS4)
    return rgba


def _put_panel(canvas: np.ndarray, rgba: np.ndarray, spec: dict[str, Any]) -> np.ndarray:
    """Draw the panel onto ``canvas`` in place and return its canvas-sized alpha."""
    height, width = canvas.shape[:2]
    panel_height, panel_width = rgba.shape[:2]
    x, y = spec["x"], spec["y"]
    alpha = np.zeros((height, width), np.float32)
    color = np.zeros((height, width, 3), np.float32)
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + panel_width, width), min(y + panel_height, height)
    if x1 <= x0 or y1 <= y0:
        return alpha
    alpha[y0:y1, x0:x1] = rgba[y0 - y : y1 - y, x0 - x : x1 - x, 3]
    color[y0:y1, x0:x1] = rgba[y0 - y : y1 - y, x0 - x : x1 - x, :3]
    glow = cv2.GaussianBlur(alpha, (0, 0), 45)[..., None] * np.asarray(spec["glow"], np.float32) * 0.55
    shadow = np.roll(cv2.GaussianBlur(alpha, (0, 0), 30), (40, 30), (0, 1))
    shadow[:40] = 0
    shadow[:, :30] = 0
    canvas[:] = np.clip(canvas * (1 - 0.5 * shadow[..., None]) + glow, 0, 1)
    canvas[:] = canvas * (1 - alpha[..., None]) + color * alpha[..., None]
    return alpha


def in_corner(mask: np.ndarray | None, *, centre: bool = False) -> bool:
    """The duration label takes the bottom right 40 by 17 pixels of a 168 by 94 tile."""
    if mask is None:
        return False
    h, w = mask.shape
    if centre:
        y, x = np.nonzero(mask > 0.5)
        return bool(len(x) and x.mean() > 0.76 * w and y.mean() > 0.81 * h)
    return bool((mask[int(h * 0.81) :, int(w * 0.76) :] > 0.5).any())


def ground_shadow(canvas: np.ndarray, alpha: np.ndarray) -> None:
    """Anchor a visible base only. A bust running off the canvas has no ground in view."""
    h, w = alpha.shape
    ys = np.flatnonzero((alpha > 0.5).any(axis=1))
    if not len(ys) or ys[-1] >= h - 1:
        return
    floor = int(ys[-1])
    footprint = alpha[max(0, floor - h // 40) : floor + 1].max(axis=0)
    if floor < h * 0.55 or not footprint.any():
        return
    shade = np.zeros_like(alpha)
    shade[floor, :] = footprint
    shade = cv2.GaussianBlur(shade, (0, 0), max(1, w * 0.025), sigmaY=max(1, h * 0.009))
    canvas *= 1 - (0.38 / max(float(shade.max()), 1e-6)) * shade[..., None]


def match_texture(rgb: np.ndarray, plate: np.ndarray, alpha: np.ndarray, face: np.ndarray) -> tuple[np.ndarray, dict]:
    """Match fine detail and grain in opaque clothing to the scene, without touching the face or matte ramp."""
    inside, outside = (alpha > 0.98) & (face < 0.05), alpha < 0.02
    if not inside.any() or not outside.any():
        return rgb, {}

    def levels(image: np.ndarray, mask: np.ndarray) -> tuple[float, float]:
        gray = cv2.cvtColor(np.float32(image), cv2.COLOR_RGB2GRAY)
        fine = np.abs(gray - cv2.GaussianBlur(gray, (0, 0), 1.0))
        noise, edge = np.percentile(fine[mask][::4], [50, 95])
        return float(noise), float(edge)

    grain, sharp = levels(rgb, inside)
    target, edges = levels(plate, outside)
    gain = float(np.clip((edges - sharp) / max(0.02, sharp), -0.35, 0.18))
    noise = min(0.012, max(0.0, target - grain * (1 + gain)))
    change = gain * (rgb - cv2.GaussianBlur(rgb, (0, 0), 0.9))
    if noise:
        change += noise * np.random.default_rng(0).standard_normal((*alpha.shape, 1), dtype=np.float32)
    return np.clip(rgb + change * inside[..., None], 0, 1), {"grain_added": round(noise, 5), "detail_gain": round(gain, 4)}


def render_brief(brief: dict, *, base_dir: Path | None = None, strict: bool = False) -> RenderResult:
    """Validate and render a thumbnail brief, returning its RGB image and quality metrics."""
    _validate(brief)
    base = Path.cwd() if base_dir is None else Path(base_dir)
    size = (brief["canvas"]["width"], brief["canvas"]["height"])
    canvas = _plate(brief["plate"], size, base)
    panel_alpha = None
    if panel := brief.get("panel"):
        panel_alpha = _put_panel(canvas, _panel(panel, base), panel)
    layers = [_text_layer(size, line) for line in brief["headline"]["lines"]]
    canvas, plate_text_contrast = _plate_for_type(canvas, layers, brief["headline"]["lines"])
    if plate_text_contrast < 2.5 and any(line["stroke"] for line in brief["headline"]["lines"]):
        # A bright detail at the subject end can outlast the falloff.
        for index, line in enumerate(brief["headline"]["lines"]):
            size_px = layers[index][2]["font_size"]
            layers[index] = _text_layer(
                size,
                {
                    **line,
                    "stroke": max(line["stroke"], round(size_px * 0.045)),
                    "depth": max(line["depth"], round(size_px * 0.065)),
                },
            )
    if brief["headline"]["order"] == "behind":
        for layer, _, _ in layers:
            _blend(canvas, layer)
    subject, alpha, face, bleeds, skin_clipped, match_gain, match_cast, face_chroma_shift, face_hue_shift, source_edges = (
        _subject(brief["subject"], size, base, canvas)
    )
    edge = brief["subject"]["edge_cleanup"]
    texture = {}
    if brief["subject"]["grade"].get("match_plate"):
        subject, texture = match_texture(subject, canvas, alpha, face)
    if edge["contact_shadow"]:
        shadow = cv2.GaussianBlur(alpha, (0, 0), edge.get("shadow_blur", 40))
        dx, dy = (round(value) for value in edge.get("shadow_offset", [40, 30]))
        shadow = np.roll(shadow, (dy, dx), (0, 1))
        if not edge.get("shadow_wrap", False):
            if dy > 0:
                shadow[:dy] = 0
            if dx > 0:
                shadow[:, :dx] = 0
        canvas *= 1 - edge["contact_shadow"] * shadow[..., None]
        ground_shadow(canvas, alpha)
    plate_only = canvas.copy()
    canvas[:] = canvas * (1 - alpha[..., None]) + subject * alpha[..., None]
    halo = edge_halo(canvas, plate_only, alpha)
    if brief["headline"]["order"] == "front":
        for layer, _, _ in layers:
            _blend(canvas, layer)
    visible: list[float] = []
    for _, mask, _ in layers:
        visible.append(1 - float((mask * alpha).sum() / mask.sum())) if brief["headline"][
            "order"
        ] == "behind" and mask.sum() else visible.append(1.0)
    scale_320 = 320 / size[0]
    vertical_edge = _straight_vertical_edge_px(alpha, source_edges[:2])
    horizontal_edge = _straight_horizontal_edge_px(alpha, source_edges[2:])
    bottom_gap, bottom_contact = _bottom_gap(alpha)
    text_union = np.maximum.reduce([mask for _, mask, _ in layers])
    text_y, text_x = np.where(text_union > 0)
    if len(text_x):
        text_width = (int(text_x.max()) + 1 - int(text_x.min())) / size[0]
        text_height = (int(text_y.max()) + 1 - int(text_y.min())) / size[1]
        text_area = text_width * text_height
    else:
        text_width = text_height = text_area = 0.0
    metrics = {
        **texture,
        "skin_clipped_fraction": skin_clipped,
        "duration_clear": not in_corner(text_union) and not in_corner(face) and not in_corner(panel_alpha, centre=True),
        "subject_match_gain": match_gain,
        "subject_match_cast": match_cast,
        "face_chroma_shift": face_chroma_shift,
        "face_hue_shift_deg": face_hue_shift,
        "subject_straight_vertical_edge_px": vertical_edge,
        "subject_straight_horizontal_edge_px": horizontal_edge,
        "subject_bottom_gap": bottom_gap,
        "subject_bottom_contact_fraction": bottom_contact,
        "text_block_area_fraction": text_area,
        "text_block_width_fraction": text_width,
        "text_block_height_fraction": text_height,
        "plate_text_contrast": plate_text_contrast,
        "text_visible_fraction": visible,
        "text_clipped": any(info["clipped"] for _, _, info in layers),
        "min_text_height_px_at_320": min(info["glyph_height"] for _, _, info in layers) * scale_320,
        "subject_bleeds_off_frame": bleeds,
        "edge_halo": halo,
    }
    failures = []
    if skin_clipped > 0.005:
        failures.append(f"skin_clipped_fraction {skin_clipped:.4%} exceeds 0.5%")
    if vertical_edge >= size[1] * 0.12:
        failures.append(
            f"subject_vertical_edge: subject_straight_vertical_edge_px {vertical_edge} is at least 12% of canvas height"
        )
    if horizontal_edge >= size[0] * 0.12:
        failures.append(
            f"subject_horizontal_edge: subject_straight_horizontal_edge_px {horizontal_edge} is at least 12% of canvas width"
        )
    if bottom_gap > 0 or bottom_contact < 0.9:
        failures.append(
            f"subject_bottom_gap: gap is {bottom_gap} px and bottom contact is {bottom_contact:.1%} (requires at least 90%)"
        )
    if metrics["text_clipped"]:
        failures.append("text_clipped is true")
    if strict and failures:
        raise BriefError("thumbnail hard gate failed: " + "; ".join(failures))
    masks = {"subject": alpha, "face": face, "text": text_union}
    if panel_alpha is not None:
        masks["panel"] = panel_alpha
    return RenderResult(Image.fromarray(np.uint8(np.clip(canvas * 255, 0, 255)), "RGB"), metrics, masks)


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render a rushes.thumb-brief/1 thumbnail")
    parser.add_argument("brief", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sizes", help="comma-separated output widths (overrides output_sizes)")
    parser.add_argument("--strict", action="store_true", help="raise when a hard quality gate fails")
    args = parser.parse_args(argv)
    brief = json.loads(args.brief.read_text(encoding="utf-8"))
    if args.sizes is not None:
        brief["output_sizes"] = [int(value) for value in args.sizes.split(",") if value]
    result = render_brief(brief, base_dir=args.brief.parent, strict=args.strict)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result.image.save(args.output)
    for width in brief["output_sizes"]:
        resized = result.image.resize((width, round(width * result.image.height / result.image.width)), Image.Resampling.LANCZOS)
        resized.save(args.output.with_name(f"{args.output.stem}_{width}{args.output.suffix}"))
    print(json.dumps(result.metrics, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_main())
