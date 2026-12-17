"""Turn a small thumbnail creative brief into compositor-ready geometry."""

from __future__ import annotations

import importlib.util
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2  # type: ignore[import-not-found]
import numpy as np
from PIL import Image, ImageFont

from .compositor import FONT


@dataclass(frozen=True)
class AssembleInputs:
    """Real image inputs used to derive a complete thumbnail layout."""

    frame_rgb: np.ndarray
    alpha: np.ndarray
    landmarks: np.ndarray | None
    plates: dict[str, dict[str, Any]]
    panels: dict[str, Path | str]
    canvas: tuple[int, int] = (2560, 1440)
    workdir: Path = Path(".")
    skin_enabled: bool = False
    skin_strength: float = 0.0


@dataclass(frozen=True)
class AssembleResult:
    brief: dict[str, Any]
    assets: dict[str, Path]
    notes: list[str]


@dataclass(frozen=True)
class PanelChoice:
    crop: tuple[int, int, int, int] | None
    reason: str


@dataclass(frozen=True)
class _FaceGeometry:
    head_center: tuple[float, float]
    eye_y: float
    head_height: float
    face: dict[str, float]
    details: list[dict[str, float]]


_PRIVACY_PATTERNS = (
    re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", re.I),
    re.compile(r"(?<![\w$])(?:\+?\d{1,3}[ .-])?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]\d{4}(?!\w)"),
    re.compile(r"(?<![\w$])\+\d{1,3}(?:[ .-]\d{2,4}){3,5}(?!\w)"),
    re.compile(
        r"\b\d{1,6}\s+[A-Za-z0-9.' -]{1,40}\s(?:street|st|road|rd|avenue|ave|lane|ln|drive|dr|boulevard|blvd|way)\b", re.I
    ),
    re.compile(r"\b(?:sk-|ghp_|eyJ)[A-Za-z0-9_.-]{8,}\b"),
    re.compile(r"\b(?=[A-Za-z0-9]{24,}\b)(?=[A-Za-z0-9]*[A-Za-z])(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{24,}\b"),
    re.compile(r"\b[0-9a-f]{32,}\b", re.I),
    re.compile(r"\b(?:password|passwd|pwd)\s*[:=]?\s*\S*", re.I),
    re.compile(r"\b(?:https?://)?[^\s:@/]+:[^\s@/]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b", re.I),
)


def detect_landmarks(frame_rgb: np.ndarray) -> np.ndarray | None:
    """Return the first MediaPipe face's 478 frame-pixel landmarks, if available."""
    if importlib.util.find_spec("mediapipe") is None:
        return None
    try:
        from ..models import model_path  # noqa: PLC0415

        model = model_path("mediapipe-face-landmarker")
        import mediapipe as mp  # noqa: PLC0415
        from mediapipe.tasks.python import BaseOptions, vision  # noqa: PLC0415

        options = vision.FaceLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(model)), num_faces=1)
        with vision.FaceLandmarker.create_from_options(options) as landmarker:
            result = landmarker.detect(
                mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(frame_rgb, dtype=np.uint8))
            )
    except Exception:  # noqa: BLE001 - optional runtime and model failures all mean no landmarks
        return None
    if not result.face_landmarks:
        return None
    height, width = frame_rgb.shape[:2]
    return np.asarray([(point.x * width, point.y * height) for point in result.face_landmarks[0]], np.float32)


def _ocr_rows(image: Image.Image) -> list[tuple[str, float, float]] | None:
    """Return text, confidence, and box-area share; None means OCR is unavailable."""
    try:
        from rapidocr import RapidOCR  # noqa: PLC0415
    except ImportError:
        return None
    try:
        result = RapidOCR()(np.ascontiguousarray(np.asarray(image.convert("RGB"))))
    except Exception:  # noqa: BLE001 - optional OCR/model failures must fail closed
        return None
    area = max(image.width * image.height, 1)
    if hasattr(result, "txts"):
        text_values = result.txts
        texts = list(text_values) if text_values is not None else []
        score_values = getattr(result, "scores", None)
        box_values = getattr(result, "boxes", None)
        scores = list(score_values) if score_values is not None else [1.0] * len(texts)
        boxes = list(box_values) if box_values is not None else [None] * len(texts)
    else:
        raw = result[0] if isinstance(result, tuple) else result
        rows = [] if raw is None else list(raw)
        texts = [str(row[1]) for row in rows if len(row) > 1]
        scores = [float(row[2]) if len(row) > 2 else 1.0 for row in rows if len(row) > 1]
        boxes = [row[0] if row else None for row in rows if len(row) > 1]
    out = []
    for text, score, box in zip(texts, scores, boxes, strict=False):
        box_area = 0.0
        if box is not None:
            points = np.asarray(box, np.float32).reshape(-1, 2)
            if len(points):
                box_area = float(np.ptp(points[:, 0]) * np.ptp(points[:, 1]) / area)
        out.append((str(text), float(score), box_area))
    return out


def _integral_sum(integral: np.ndarray, x: int, y: int, width: int, height: int) -> float:
    return float(integral[y + height, x + width] - integral[y, x + width] - integral[y + height, x] + integral[y, x])


PANEL_CROP_FRACTIONS = (1.0, 0.75, 0.55, 0.4)  # crop widths tried, as fractions of the widest 16:10 crop (>= 1200 px)
PANEL_ZOOM_PREFERENCE = 0.35  # score = structure density x (widest / crop width) ** this


def _ranked_panel_crops(image: Image.Image) -> list[tuple[int, int, int, int]]:
    width, height = image.size
    aspect = 16 / 10
    max_width = min(width, round(height * aspect))
    if max_width < 1200:
        return []
    gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)
    edges = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    structure = cv2.GaussianBlur(np.minimum(edges, 255), (0, 0), 2)
    integral = cv2.integral(structure)
    minimum = 1200
    widths = sorted({max(minimum, round(max_width * fraction)) for fraction in PANEL_CROP_FRACTIONS}, reverse=True)
    ranked: list[tuple[float, tuple[int, int, int, int]]] = []
    for crop_width in widths:
        crop_height = round(crop_width / aspect)
        x_step = max(1, (width - crop_width) // 8)
        y_step = max(1, (height - crop_height) // 8)
        xs = sorted({*range(0, width - crop_width + 1, x_step), width - crop_width})
        ys = sorted({*range(0, height - crop_height + 1, y_step), height - crop_height})
        for y in ys:
            for x in xs:
                density = _integral_sum(integral, x, y, crop_width, crop_height) / (crop_width * crop_height)
                # fewer, larger elements: a tighter crop shows its widgets bigger in the panel, so it is preferred
                # unless it holds clearly less structure than a wider one (#131)
                score = density * (max_width / crop_width) ** PANEL_ZOOM_PREFERENCE
                candidate = (x, y, x + crop_width, y + crop_height)
                ranked.append((score, candidate))
    return [crop for _, crop in sorted(ranked, key=lambda item: (-item[0], item[1]))]


def choose_panel_crop(image_path: Path | str) -> PanelChoice:
    """Choose a ranked 16:10 UI crop, then privacy-scan only that crop row by row."""
    image = Image.open(image_path).convert("RGB")
    candidates = _ranked_panel_crops(image)
    if not candidates:
        return PanelChoice(None, "panel has no 1200 px-wide 16:10 source crop")
    private = uncertain = blurry = False
    for candidate in candidates[:12]:
        cropped = image.crop(candidate)
        crop_gray = np.asarray(cropped.convert("L"))
        if float(cv2.Laplacian(crop_gray, cv2.CV_32F).var()) < 18:
            blurry = True
            continue
        rows = _ocr_rows(cropped)
        if rows is None:
            return PanelChoice(None, "ocr unavailable: not using the panel")
        if any(any(pattern.search(text) for pattern in _PRIVACY_PATTERNS) for text, _, _ in rows):
            private = True
            continue
        if any(confidence < 0.55 and box_area >= 0.01 for _, confidence, box_area in rows):
            uncertain = True
            continue
        return PanelChoice(candidate, "privacy-checked dense-structure 16:10 crop, zoomed to fewer, larger elements")
    if private:
        return PanelChoice(None, "private text detected in every usable crop: not using the panel")
    if uncertain:
        return PanelChoice(None, "uncertain OCR on large text in every usable crop: not using the panel")
    if blurry:
        return PanelChoice(None, "panel crops are blurry: not using the panel")
    return PanelChoice(None, "no privacy-safe panel crop")


def _face_geometry(landmarks: np.ndarray | None, bbox: tuple[int, int, int, int], notes: list[str]) -> _FaceGeometry:
    x0, y0, x1, y1 = bbox
    points_value = None if landmarks is None else np.asarray(landmarks)
    if points_value is not None and points_value.ndim == 2 and points_value.shape[0] >= 478 and points_value.shape[1] >= 2:
        points = np.asarray(points_value[:, :2], np.float64)
        forehead, chin = points[10], points[152]
        head_height = max(float(chin[1] - forehead[1]), 1.0)
        eye_points = points[[33, 133, 362, 263]]
        eye_y = float(eye_points[:, 1].mean())
        face_min, face_max = points.min(axis=0), points.max(axis=0)
        center = (float((face_min[0] + face_max[0]) / 2), float((forehead[1] + chin[1]) / 2))
        face = {
            "cx": center[0],
            "cy": center[1],
            "rx": max(float((face_max[0] - face_min[0]) * 0.52), 1.0),
            "ry": max(head_height * 0.58, 1.0),
        }
        left_eye = points[[33, 133]].mean(axis=0)
        right_eye = points[[362, 263]].mean(axis=0)
        mouth = points[[61, 291, 13, 14]].mean(axis=0)
        eye_rx = max(float(np.linalg.norm(right_eye - left_eye) * 0.18), 1.0)
        details = [
            {"cx": float(point[0]), "cy": float(point[1]), "rx": eye_rx, "ry": eye_rx * 0.5} for point in (left_eye, right_eye)
        ]
        details.append({"cx": float(mouth[0]), "cy": float(mouth[1]), "rx": eye_rx * 1.5, "ry": eye_rx * 0.55})
        return _FaceGeometry(center, eye_y, head_height, face, details)

    matte_height = max(y1 - y0, 1)
    head_height = matte_height * 0.28
    center_x = (x0 + x1) / 2
    center_y = y0 + head_height / 2
    eye_y = y0 + head_height * 0.43
    notes.append(f"landmarks unavailable: head height fell back to 28% of matte height ({head_height:.1f} px)")
    face = {"cx": center_x, "cy": center_y, "rx": head_height * 0.4, "ry": head_height * 0.55}
    eye_dx = head_height * 0.18
    details = [
        {"cx": center_x - eye_dx, "cy": eye_y, "rx": head_height * 0.1, "ry": head_height * 0.05},
        {"cx": center_x + eye_dx, "cy": eye_y, "rx": head_height * 0.1, "ry": head_height * 0.05},
        {"cx": center_x, "cy": y0 + head_height * 0.76, "rx": head_height * 0.16, "ry": head_height * 0.06},
    ]
    return _FaceGeometry((center_x, center_y), eye_y, head_height, face, details)


def _content_inset(image: Image.Image) -> list[float] | None:
    """Normalized left/top/right/bottom crop that drops letterbox bars, legends and dark corners around a plate's content."""
    small = np.asarray(image.convert("L").resize((320, max(1, round(320 * image.height / max(image.width, 1))))), np.float32)
    lit = small > 25
    rows = np.nonzero(lit.mean(axis=1) >= 0.25)[0]
    cols = np.nonzero(lit.mean(axis=0) >= 0.25)[0]
    if not len(rows) or not len(cols):
        return None
    h, w = small.shape
    initial = (cols[0] / w, rows[0] / h, (cols[-1] + 1) / w, (rows[-1] + 1) / h)
    left, top, right, bottom = initial
    for step in range(26):
        fraction = step / 100
        dx, dy = (initial[2] - initial[0]) * fraction, (initial[3] - initial[1]) * fraction
        left, top, right, bottom = initial[0] + dx, initial[1] + dy, initial[2] - dx, initial[3] - dy
        x0, x1 = round(left * w), round(right * w)
        y0, y1 = round(top * h), round(bottom * h)
        box = small[y0:y1, x0:x1]
        if not box.size:
            return None
        patch_h, patch_w = max(1, round(box.shape[0] * 0.06)), max(1, round(box.shape[1] * 0.06))
        corners = (
            box[:patch_h, :patch_w],
            box[:patch_h, -patch_w:],
            box[-patch_h:, :patch_w],
            box[-patch_h:, -patch_w:],
        )
        edge_dark = (
            (box[:patch_h] <= 25).mean(axis=1).max(),
            (box[-patch_h:] <= 25).mean(axis=1).max(),
            (box[:, :patch_w] <= 25).mean(axis=0).max(),
            (box[:, -patch_w:] <= 25).mean(axis=0).max(),
        )
        if min(float(corner.mean()) for corner in corners) > 25 and max(float(value) for value in edge_dark) <= 0.6:
            break
    inset = [round(float(left), 4), round(float(top), 4), round(float(right), 4), round(float(bottom), 4)]
    if inset == [0.0, 0.0, 1.0, 1.0] or (inset[2] - inset[0]) < 0.4 or (inset[3] - inset[1]) < 0.4:
        return None
    return inset


def plate_usable(path: Path | str, *, footage: bool = True) -> tuple[bool, str]:
    """Reject footage when dark corner wedges survive the maximum safe inset."""
    if not footage:
        return True, "usable"
    image = Image.open(path).convert("RGB")
    inset = _content_inset(image)
    if inset:
        image = image.crop(
            (
                round(inset[0] * image.width),
                round(inset[1] * image.height),
                round(inset[2] * image.width),
                round(inset[3] * image.height),
            )
        )
    gray = np.asarray(image.convert("L"), np.float32)
    patch_h, patch_w = max(1, round(gray.shape[0] * 0.25)), max(1, round(gray.shape[1] * 0.25))
    corners = (
        gray[:patch_h, :patch_w],
        gray[:patch_h, -patch_w:],
        gray[-patch_h:, :patch_w],
        gray[-patch_h:, -patch_w:],
    )
    dark_wedge = any(0.25 < float((corner <= 25).mean()) < 0.98 and float(corner.std()) > 10 for corner in corners)
    return (False, "dark corners") if dark_wedge else (True, "usable")


def _relative(path: Path, workdir: Path) -> str:
    return Path(os.path.relpath(path.resolve(), workdir.resolve())).as_posix()


def _shift_region(region: dict[str, float], x: int, y: int) -> dict[str, float]:
    return {**region, "cx": region["cx"] - x, "cy": region["cy"] - y}


def _font_size_for_width(text: str, target_width: float) -> int:
    sample = ImageFont.truetype(FONT, 100)
    return max(8, round(100 * target_width / max(float(sample.getlength(text)), 1)))


def _side_is_cut(alpha: np.ndarray, side: str) -> bool:
    """Detect a matte or shoulder reaching a crop side, including a one-pixel antialias gap."""
    band = alpha[:, :3] if side == "left" else alpha[:, -3:]
    lower = band[alpha.shape[0] // 3 :]
    return bool((band > 0.05).any() and ((band > 0.05).mean() >= 0.002 or (lower > 0.05).any()))


def _likely_text_bearing(frame: np.ndarray, alpha: np.ndarray) -> bool:
    """Conservatively spot rows of glyph-like high-contrast components without running OCR."""
    gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 90, 180)
    edges[alpha <= 0.05] = 0
    count, _, stats, centers = cv2.connectedComponentsWithStats(edges, 8)
    height, width = gray.shape
    glyphs = []
    for index in range(1, count):
        x, y, w, h, area = stats[index]
        if 4 <= w <= width * 0.12 and 7 <= h <= height * 0.12 and 12 <= area <= w * h * 0.8:
            glyphs.append((x, y, w, h, centers[index][1]))
    for glyph in glyphs:
        peers = [other for other in glyphs if abs(other[4] - glyph[4]) <= max(glyph[3], other[3]) * 0.55]
        if len(peers) >= 4 and max(item[0] + item[2] for item in peers) - min(item[0] for item in peers) >= width * 0.12:
            return True
    return False


def _mirror_region(region: dict[str, float], width: int) -> dict[str, float]:
    return {**region, "cx": width - region["cx"]}


def _headline(lines: list[dict[str, Any]], subject_side: str, canvas: tuple[int, int]) -> tuple[dict[str, Any], float]:
    width, height = canvas
    margin = width * 0.03
    column_width = width * 0.47
    x = margin if subject_side == "right" else width - margin - column_width
    emphasized = {index for index, line in enumerate(lines) if line.get("emphasis")}
    if not emphasized:
        emphasized = {0}
    emphasis_target = max(width * 0.40, column_width * 0.9)
    emphasis_sizes = {index: _font_size_for_width(str(lines[index]["text"]), emphasis_target) for index in emphasized}
    normal_cap = max(8, int(min(emphasis_sizes.values()) / 1.8))
    sizes = []
    for index, line in enumerate(lines):
        target = emphasis_target if index in emphasized else column_width * 0.74
        size = _font_size_for_width(str(line["text"]), target)
        sizes.append(emphasis_sizes[index] if index in emphasized else min(size, normal_cap))

    def dimensions(
        current_lines: list[dict[str, Any]], current_sizes: list[int]
    ) -> tuple[list[float], list[float], float, float]:
        rendered = []
        for line, size in zip(current_lines, current_sizes, strict=True):
            bbox = ImageFont.truetype(FONT, size).getbbox(str(line["text"]))
            rendered.append(float(bbox[3] + max(3, round(size * 0.02)) + max(4, round(size * 0.035))))
        current_gaps = [
            max(current_sizes[index], current_sizes[index + 1]) * 0.08 for index in range(max(0, len(current_lines) - 1))
        ]
        block = sum(rendered) + sum(current_gaps)
        start = max(height * 0.03, (height * 0.60 - block) / 2)
        return rendered, current_gaps, block, start

    rendered_heights, gaps, block_height, y = dimensions(lines, sizes)
    if len(lines) == 2 and block_height < height * 0.5:
        width_scales = []
        for line, size in zip(lines, sizes, strict=True):
            length = ImageFont.truetype(FONT, size).getlength(str(line["text"]))
            width_scales.append(column_width / max(float(length), 1))
        grow = min(height * 0.52 / max(block_height, 1), min(width_scales))
        if grow > 1:
            sizes = [round(size * grow) for size in sizes]
            emphasized_size = min(sizes[index] for index in emphasized)
            sizes = [
                size if index in emphasized else min(size, max(8, int(emphasized_size / 1.8))) for index, size in enumerate(sizes)
            ]
            rendered_heights, gaps, block_height, y = dimensions(lines, sizes)
    available = height * 0.94 - y
    if block_height > available:
        ratio = max(8 / max(sizes), available / block_height)
        sizes = [max(8, round(size * min(ratio, 1.0))) for size in sizes]
        emphasized_size = min(sizes[index] for index in emphasized)
        sizes = [
            size if index in emphasized else min(size, max(8, int(emphasized_size / 1.8))) for index, size in enumerate(sizes)
        ]
        rendered_heights, gaps, block_height, y = dimensions(lines, sizes)
    support_sizes = [size for index, size in enumerate(sizes) if index not in emphasized]
    ratio_broken = bool(support_sizes) and min(sizes[index] for index in emphasized) < max(support_sizes) * 1.8
    if (y + block_height > height * 0.94 or ratio_broken) and len(lines) > 1:
        kept = min(emphasized)
        lines = [lines[kept]]
        sizes = [sizes[kept]]
        emphasized = {0}
        rendered_heights, gaps, block_height, y = dimensions(lines, sizes)
        if y + block_height > height * 0.94:
            ratio = (height * 0.94 - y) / block_height
            sizes = [max(8, round(sizes[0] * ratio))]
            rendered_heights, gaps, block_height, y = dimensions(lines, sizes)
    specs = []
    for index, (line, size, rendered_height) in enumerate(zip(lines, sizes, rendered_heights, strict=True)):
        color = str(line.get("color", "hot" if line.get("emphasis") else "white"))
        glow = [1.0, 110 / 255, 30 / 255] if color == "hot" else [40 / 255, 170 / 255, 1.0]
        is_lit = color in {"hot", "cyan"}
        specs.append(
            {
                "text": str(line["text"]),
                "x": x,
                "y": y,
                "max_width": column_width,
                "start_size": size,
                "style": color if color in {"white", "hot", "cyan"} else "white",
                "glow": glow if is_lit else False,
                "extrude": ([0.47, 0.1, 0.0] if color == "hot" else [0.0, 0.2, 0.3]) if is_lit else [0.0, 0.0, 0.0],
                "depth": max(4, round(size * 0.035)),
                "stroke": max(3, round(size * 0.02)),
            }
        )
        y += rendered_height + (gaps[index] if index < len(gaps) else 0)
    return {"order": "front", "tuck": False, "lines": specs}, y


def assemble(creative: dict[str, Any], inputs: AssembleInputs) -> AssembleResult:
    """Assemble a deterministic full compositor brief from real image inputs."""
    frame = np.asarray(inputs.frame_rgb)
    alpha = np.asarray(inputs.alpha, np.float32)
    if frame.ndim != 3 or frame.shape[2] != 3 or frame.dtype != np.uint8:
        raise ValueError("frame_rgb must be an HxWx3 uint8 array")
    if alpha.shape != frame.shape[:2] or not np.isfinite(alpha).all() or alpha.min() < 0 or alpha.max() > 1:
        raise ValueError("alpha must be a finite HxW array in the range 0..1 matching frame_rgb")
    if creative.get("schema") not in {"rushes.thumb-creative/1", "rushes.thumb-creative/2"}:
        raise ValueError("creative must use rushes.thumb-creative/1 or rushes.thumb-creative/2")
    side = creative.get("subject_side")
    if side not in {"left", "right"}:
        raise ValueError("creative subject_side must be left or right")
    lines = creative.get("lines")
    if not isinstance(lines, list) or not lines or any(not isinstance(line, dict) or not line.get("text") for line in lines):
        raise ValueError("creative lines must contain at least one non-empty text line")
    plate_id = str(creative.get("plate", ""))
    if plate_id not in inputs.plates:
        raise ValueError(f"unknown plate id: {plate_id}")

    mask_y, mask_x = np.where(alpha > 0.05)
    if not len(mask_x):
        raise ValueError("alpha contains no subject")
    notes: list[str] = []
    matte_bbox = (int(mask_x.min()), int(mask_y.min()), int(mask_x.max()) + 1, int(mask_y.max()) + 1)
    source_crops_hair = matte_bbox[1] <= 1
    if source_crops_hair:
        notes.append("source crops the hair")
    face = _face_geometry(inputs.landmarks, matte_bbox, notes)
    frame_height, frame_width = frame.shape[:2]
    subject_width = matte_bbox[2] - matte_bbox[0]
    headroom = face.head_height * 0.22
    x_pad = subject_width * 0.06
    crop_x0 = max(0, int(np.floor(matte_bbox[0] - x_pad)))
    crop_x1 = min(frame_width, int(np.ceil(matte_bbox[2] + x_pad)))
    crop_y0 = max(0, int(np.floor(min(matte_bbox[1], face.head_center[1] - face.head_height / 2) - headroom)))
    crop_y1 = frame_height
    if matte_bbox[3] < frame_height:
        # Carry the final matte row through the real frame's remaining pixels so a subject cannot float above the canvas.
        alpha = alpha.copy()
        last = alpha[matte_bbox[3] - 1]
        alpha[matte_bbox[3] :] = last
    crop_frame = frame[crop_y0:crop_y1, crop_x0:crop_x1]
    crop_alpha = alpha[crop_y0:crop_y1, crop_x0:crop_x1]
    frame_edge_band = max(3, round(frame_width * 0.01))
    cut_left = _side_is_cut(crop_alpha, "left") or (
        crop_x0 == 0
        and matte_bbox[0] <= frame_edge_band
        and bool((alpha[frame_height // 3 :, : frame_edge_band + 1] > 0.05).any())
    )
    cut_right = _side_is_cut(crop_alpha, "right") or (
        crop_x1 == frame_width
        and matte_bbox[2] >= frame_width - frame_edge_band
        and bool((alpha[frame_height // 3 :, -frame_edge_band - 1 :] > 0.05).any())
    )

    workdir = Path(inputs.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    rgb_path = workdir / "subject-rgb.png"
    alpha_path = workdir / "subject-alpha.png"
    Image.fromarray(crop_frame, "RGB").save(rgb_path)
    Image.fromarray(np.uint8(np.clip(crop_alpha * 255, 0, 255)), "L").save(alpha_path)

    canvas_width, canvas_height = inputs.canvas
    minimum_scale = canvas_height * 0.34 / face.head_height
    head_size_scale = canvas_height * 0.415 / face.head_height
    scale = head_size_scale
    if not source_crops_hair:
        hair_above_eye = max(face.eye_y - matte_bbox[1], 1.0)
        hair_scale_limit = (canvas_height / 3 - canvas_height * 0.03) / hair_above_eye
        scale = max(minimum_scale, min(scale, hair_scale_limit))
    scale = min(scale, canvas_height * 0.45 / face.head_height)
    scale_cap = min(head_size_scale * 1.25, canvas_height * 0.60 / face.head_height)
    if face.head_height / frame_height >= 0.6:
        scale_cap = min(scale_cap, 1.0)
    scale = min(scale, scale_cap)
    rendered_width = crop_frame.shape[1] * scale
    column_limit = canvas_width * (2 / 3)
    squeeze = min(1.0, max(0.96, column_limit / max(rendered_width, 1)))
    head_x = face.head_center[0] - crop_x0
    head_y = face.head_center[1] - crop_y0
    eye_y = face.eye_y - crop_y0
    face_region = _shift_region(face.face, crop_x0, crop_y0)
    detail_regions = [_shift_region(region, crop_x0, crop_y0) for region in face.details]
    flip = False
    desired_cut_side = side
    if cut_left != cut_right and ((cut_left and desired_cut_side == "right") or (cut_right and desired_cut_side == "left")):
        if not _likely_text_bearing(crop_frame, crop_alpha):
            flip = True
            cut_left, cut_right = cut_right, cut_left
            head_x = crop_frame.shape[1] - head_x
            face_region = _mirror_region(face_region, crop_frame.shape[1])
            detail_regions = [_mirror_region(region, crop_frame.shape[1]) for region in detail_regions]
            notes.append(f"flipped subject horizontally so the source-frame cut sits on the canvas {desired_cut_side} edge")
        else:
            notes.append("did not flip a text-bearing subject crop")

    target_head_x = canvas_width * (1 / 6 if side == "left" else 5 / 6)
    edge_scale = scale
    if cut_left and cut_right:
        edge_scale = max(edge_scale, canvas_width / max(crop_frame.shape[1] * squeeze, 1.0))
    elif cut_left and desired_cut_side == "right":
        edge_scale = max(edge_scale, target_head_x / max(head_x * squeeze, 1.0))
    elif cut_right and desired_cut_side == "left":
        edge_scale = max(edge_scale, (canvas_width - target_head_x) / max((crop_frame.shape[1] - head_x) * squeeze, 1.0))
    scale = min(edge_scale, scale_cap)
    effective_scale = scale * squeeze
    if (desired_cut_side == "left" and cut_left) or (desired_cut_side == "right" and cut_right):
        target_head_x = (
            head_x * effective_scale
            if desired_cut_side == "left"
            else canvas_width - (crop_frame.shape[1] - head_x) * effective_scale
        )

    def vertical_placement(value: float) -> tuple[float, float]:
        eye_target = canvas_height / 3
        if not source_crops_hair:
            eye_target = max(eye_target, canvas_height * 0.03 + (face.eye_y - matte_bbox[1]) * value)
        return eye_target, eye_target + (head_y - eye_y) * value

    target_eye_y, target_head_y = vertical_placement(scale)
    alpha_rows = np.where(crop_alpha > 0.05)[0]
    subject_bottom = float(alpha_rows.max() + 1)
    if source_crops_hair:
        scale = max(scale, canvas_height * 1.02 / max(subject_bottom, 1))
        target_head_y = head_y * scale
    bottom_y = target_head_y + (subject_bottom - head_y) * scale
    if not source_crops_hair and bottom_y < canvas_height * 1.02 and scale < scale_cap:
        low, high = scale, scale_cap
        for _ in range(24):
            candidate_scale = (low + high) / 2
            _, candidate_head_y = vertical_placement(candidate_scale)
            candidate_bottom = candidate_head_y + (subject_bottom - head_y) * candidate_scale + canvas_height * 0.08
            if candidate_bottom >= canvas_height * 1.02:
                high = candidate_scale
            else:
                low = candidate_scale
        scale = high
        target_eye_y, target_head_y = vertical_placement(scale)
        bottom_y = target_head_y + (subject_bottom - head_y) * scale
    if not source_crops_hair:
        target_head_y += min(max(canvas_height * 1.02 - bottom_y, 0.0), canvas_height * 0.08)

    effective_scale = scale * squeeze
    if (desired_cut_side == "left" and cut_left) or (desired_cut_side == "right" and cut_right):
        target_head_x = (
            head_x * effective_scale
            if desired_cut_side == "left"
            else canvas_width - (crop_frame.shape[1] - head_x) * effective_scale
        )
    placed_left = target_head_x - head_x * effective_scale
    placed_right = placed_left + crop_frame.shape[1] * effective_scale
    visible_cut = (cut_left and 1 < placed_left < canvas_width - 1) or (cut_right and 1 < placed_right < canvas_width - 1)
    if visible_cut:
        notes.append("source edge visible: needs a look")

    headline, type_bottom = _headline(lines, side, inputs.canvas)
    headline_center_x = canvas_width * (0.25 if side == "right" else 0.75)
    mood = creative.get("mood", "warm")
    warm = mood == "warm"
    hot = [1.0, 0.52, 0.18] if warm else [0.78, 0.3, 1.0]
    cool = [0.35, 0.8, 0.95] if warm else [0.18, 0.9, 1.0]
    plate_entry = inputs.plates[plate_id]
    plate_path = Path(plate_entry["path"])
    plate_image = Image.open(plate_path)
    usable, plate_reason = plate_usable(plate_path, footage=plate_entry.get("kind") in {"broll", "screen", "footage"})
    if not usable:
        notes.append(f"plate rejected: {plate_reason}")
    plate_aspect = plate_image.width / max(plate_image.height, 1)
    canvas_aspect = canvas_width / canvas_height
    zoom = max(1.0, min(1.2, (plate_aspect / canvas_aspect) ** 0.25))

    brief: dict[str, Any] = {
        "schema": "rushes.thumb-brief/1",
        "canvas": {"width": canvas_width, "height": canvas_height},
        "plate": {
            "file": _relative(plate_path, workdir),
            "flip": False,
            "anchor": [1 / 3 if side == "left" else 2 / 3, 0.5],
            "zoom": zoom,
            **({"crop_inset": inset} if (inset := _content_inset(plate_image)) else {}),
            "tone": 0.94 if warm else 0.9,
            "saturation": 1.14 if warm else 1.06,
            "contrast": 1.1 if warm else 1.14,
            "vignette": 0.24,
            "darken_pools": [
                {
                    "cx": headline_center_x,
                    "cy": canvas_height * 0.34,
                    "rx": canvas_width * 0.29,
                    "ry": canvas_height * 0.48,
                    "k": 0.34,
                },
                {
                    "cx": target_head_x,
                    "cy": target_head_y,
                    "rx": face.face["rx"] * scale * 1.6,
                    "ry": face.head_height * scale * 0.8,
                    "k": 0.12,
                },
            ],
        },
        "subject": {
            "rgb": rgb_path.name,
            "alpha": alpha_path.name,
            "crop": [0, 0, crop_frame.shape[1], crop_frame.shape[0]],
            "scale": scale,
            "squeeze": squeeze,
            "placement": [target_head_x, target_head_y],
            "head_anchor": [head_x, head_y],
            "flip": flip,
            "retouch": {
                "enabled": bool(inputs.skin_enabled and inputs.skin_strength > 0),
                "strength": float(np.clip(inputs.skin_strength, 0.0, 1.0)) if inputs.skin_enabled else 0.0,
            },
            "grade": {
                "black_point": "auto",
                "black_floor": 0.025,
                "s_curve": 0.12,
                "skin_vibrance": 0.1,
                "match_plate": {"strength": 0.6},
                "face": face_region,
                "local_contrast": 0.04,
                "local_contrast_radius": max(12.0, face.head_height * 0.06),
                "face_shadow_lift": 0.085,
                "face_local_sharpen": 0.08,
                "face_sharpen_radius": max(8.0, face.head_height * 0.025),
                "eye_mouth_sharpen": 0.35,
                "eye_mouth_radius": 2.0,
                "eye_mouth_regions": detail_regions,
                "global_sharpen": 0.05,
                "global_sharpen_radius": 1.4,
            },
            "rims": {
                "side": -1.0 if side == "left" else 1.0,
                "hot": hot,
                "cool": cool,
                "opacity": [0.52, 0.34],
                "width": max(4.0, face.head_height * scale * 0.01),
                "power": 3.0,
                "bounce": 0.035,
                "bounce_direction": side,
            },
            "edge_cleanup": {
                # a crisp ~1.5 px edge at any canvas size (2 px from 1440p up): no soft, haloed paste-on ramp
                "edge_px": 1.5 if canvas_height < 1440 else 2.0,
                "band_darken": 0.06,
                "band_width": max(3.0, face.head_height * scale * 0.008),
                "light_wrap": 0.08,
                "contact_shadow": 0.42,
                "shadow_blur": canvas_height * 0.022,
                "shadow_offset": [canvas_width * 0.012, canvas_height * 0.012],
            },
        },
        "headline": headline,
        "output_sizes": [1280, 320],
    }
    assets = {"subject_rgb": rgb_path, "subject_alpha": alpha_path, "plate": plate_path}

    panel_id = creative.get("panel")
    if panel_id is not None:
        if panel_id not in inputs.panels:
            raise ValueError(f"unknown panel id: {panel_id}")
        panel_path = Path(inputs.panels[panel_id])
        choice = choose_panel_crop(panel_path)
        if choice.crop is None:
            notes.append(choice.reason)
        else:
            transform_pad = 120
            panel_width = round(canvas_width * 0.52)
            panel_height = panel_width * 10 / 16
            content_y = max(type_bottom + canvas_height * 0.025, canvas_height - panel_height - canvas_height * 0.035)
            content_x = canvas_width * (0.035 if side == "right" else 0.535)
            brief["panel"] = {
                "file": _relative(panel_path, workdir),
                "crop": list(choice.crop),
                "tilt": -2.0 if side == "right" else 2.0,
                "perspective": 0.06,
                "x": round(content_x - transform_pad),
                "y": round(content_y - transform_pad),
                "width": panel_width,
                "glow": hot if warm else cool,
            }
            assets["panel"] = panel_path
    return AssembleResult(brief, assets, notes)


def plain_brief(title: str, inputs: AssembleInputs) -> AssembleResult:
    """Assemble the deterministic no-panel creative fallback."""
    if not inputs.plates:
        raise ValueError("plain brief needs at least one plate")
    creative = {
        "schema": "rushes.thumb-creative/2",
        "plate_topic": None,
        "lines": [{"text": title, "emphasis": True, "color": "white"}],
        "claim": title,
        "subject_side": "right",
        "plate": next(iter(inputs.plates)),
        "panel": None,
        "mood": "warm",
    }
    return assemble(creative, inputs)
