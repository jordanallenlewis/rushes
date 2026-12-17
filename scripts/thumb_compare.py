#!/usr/bin/env python3
"""Compare an automatic thumbnail with a visual reference."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import cv2  # type: ignore[import-not-found]
import numpy as np
from PIL import Image


def retouch_diff(img_a: Any, img_b: Any, zone: np.ndarray) -> dict[str, float]:
    """Summarize same-frame retouch deltas inside a caller-supplied zone."""
    a = np.asarray(Image.open(img_a).convert("RGB") if isinstance(img_a, (str, Path)) else img_a, np.float32)
    b = np.asarray(Image.open(img_b).convert("RGB") if isinstance(img_b, (str, Path)) else img_b, np.float32)
    if a.shape != b.shape or zone.shape != a.shape[:2]:
        raise ValueError("images must match and zone must have their height and width")
    selected = zone > 0.5
    if not selected.any():
        return {"mean_abs_rgb": 0.0, "p95_abs_rgb": 0.0, "changed_fraction": 0.0}
    delta = np.abs(a - b).mean(axis=2)[selected]
    return {
        "mean_abs_rgb": float(delta.mean()),
        "p95_abs_rgb": float(np.percentile(delta, 95)),
        "changed_fraction": float((delta >= 1).mean()),
    }


def _text_region(rgb: np.ndarray) -> tuple[np.ndarray, tuple[int, int, int, int] | None]:
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    candidate = (((hsv[..., 1] > 90) & (hsv[..., 2] > 155)) | ((hsv[..., 1] < 65) & (gray > 195))).astype(np.uint8)
    radius = max(2, round(rgb.shape[1] * 0.008))
    joined = cv2.morphologyEx(candidate, cv2.MORPH_CLOSE, np.ones((radius, radius), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(joined, 8)
    choices = [index for index in range(1, count) if stats[index, cv2.CC_STAT_AREA] >= rgb.shape[0] * rgb.shape[1] * 0.001]
    if not choices:
        return candidate.astype(bool), None
    index = max(choices, key=lambda item: stats[item, cv2.CC_STAT_AREA])
    x, y, width, height, _ = stats[index]
    return labels == index, (int(x), int(y), int(width), int(height))


def _face_metrics(
    rgb: np.ndarray, landmarks: bool
) -> tuple[float | None, float | None, float | None, float | None, float | None]:
    points = None
    if landmarks:
        try:
            from rushes.thumbs.assemble import detect_landmarks

            points = detect_landmarks(rgb)
        except Exception:  # noqa: BLE001 - this script degrades to OpenCV's local detector
            points = None
    if points is not None:
        forehead, chin = points[10], points[152]
        head_height = float(chin[1] - forehead[1])
        center = ((forehead + chin) / 2).astype(int)
        rx, ry = max(2, round(head_height * 0.42)), max(2, round(head_height * 0.56))
        face_size = head_height / rgb.shape[0]
    else:
        if not hasattr(cv2, "CascadeClassifier"):  # OpenCV 5 moved the Haar cascades out of the core build
            print(
                "thumb_compare: face metrics skipped: this OpenCV build has no Haar cascades; pass --landmarks with "
                "the face extra installed (pip install 'rushes[face]')",
                file=sys.stderr,
            )
            return None, None, None, None, None
        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        faces = cascade.detectMultiScale(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), 1.1, 5)
        if not len(faces):
            return None, None, None, None, None
        x, y, width, height = max(faces, key=lambda box: box[2] * box[3])
        center = np.array((x + width // 2, y + height // 2))
        rx, ry, face_size = width // 2, height // 2, float(height / rgb.shape[0])
    mask = np.zeros(rgb.shape[:2], np.uint8)
    cv2.ellipse(mask, tuple(center), (rx, ry), 0, 0, 360, 1, -1)
    luma = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    values = luma[mask > 0]
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    chroma = np.linalg.norm(lab[..., 1:3] - 128, axis=2)[mask > 0]
    return (
        face_size,
        float(np.percentile(values, 10)),
        float(np.median(values)),
        float(np.percentile(values, 90)),
        float(np.median(chroma)),
    )


def _visible_edges(rgb: np.ndarray) -> str:
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 80, 180)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, max(30, round(min(rgb.shape[:2]) * 0.12)), minLineLength=40, maxLineGap=4)
    if lines is None:
        return "none"
    height, width = gray.shape
    found: set[str] = set()
    for x0, y0, x1, y1 in np.asarray(lines).reshape(-1, 4):
        if abs(x1 - x0) <= 3 and height * 0.015 < x0 < width * 0.985:
            found.add("vertical")
        if abs(y1 - y0) <= 3 and height * 0.015 < y0 < height * 0.985:
            found.add("horizontal")
    return ",".join(sorted(found)) or "none"


def _measure(path: Path, *, landmarks: bool) -> dict[str, Any]:
    rgb = np.asarray(Image.open(path).convert("RGB"))
    text_mask, box = _text_region(rgb)
    if box:
        x, y, width, height = box
        area = width * height / (rgb.shape[0] * rgb.shape[1])
        width_fraction, height_fraction = width / rgb.shape[1], height / rgb.shape[0]
        luma = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        plate_values = luma[y : y + height, x : x + width][~text_mask[y : y + height, x : x + width]]
        plate_contrast = float(plate_values.std()) if len(plate_values) else 0.0
    else:
        area = width_fraction = height_fraction = plate_contrast = 0.0
    face_size, face_p10, face_median, face_p90, face_chroma = _face_metrics(rgb, landmarks)
    return {
        "text block area": area,
        "text block width": width_fraction,
        "text block height": height_fraction,
        "face size": face_size,
        "face luma p10": face_p10,
        "face luma median": face_median,
        "face luma p90": face_p90,
        "face chroma median": face_chroma,
        "plate local contrast": plate_contrast,
        "visible source edges": _visible_edges(rgb),
        "bottom gap": None,
    }


def _format(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("auto", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--brief", type=Path, help="automatic render brief; uses its exact compositor edge and gap metrics")
    parser.add_argument("--landmarks", action="store_true", help="use MediaPipe landmark head geometry when available")
    args = parser.parse_args(argv)
    automatic = _measure(args.auto, landmarks=args.landmarks)
    reference = _measure(args.reference, landmarks=args.landmarks)
    if args.brief:
        from rushes.thumbs.compositor import render_brief

        brief = json.loads(args.brief.read_text(encoding="utf-8"))
        metrics = render_brief(brief, base_dir=args.brief.parent).metrics
        automatic.update(
            {
                "text block area": metrics["text_block_area_fraction"],
                "text block width": metrics["text_block_width_fraction"],
                "text block height": metrics["text_block_height_fraction"],
                "plate local contrast": metrics["plate_text_contrast"],
                "visible source edges": (
                    f"v={metrics['subject_straight_vertical_edge_px']}, h={metrics['subject_straight_horizontal_edge_px']}"
                ),
                "bottom gap": metrics["subject_bottom_gap"],
            }
        )
    print(f"{'metric':<28} {'auto':>18} {'reference':>18}")
    print("-" * 66)
    for key in automatic:
        print(f"{key:<28} {_format(automatic[key]):>18} {_format(reference[key]):>18}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
