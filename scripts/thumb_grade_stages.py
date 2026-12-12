#!/usr/bin/env python3
"""Render a thumbnail brief cumulatively and print each face-region stage delta."""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

import cv2  # type: ignore[import-not-found]
import numpy as np

from rushes.thumbs.compositor import _ellipse, _transform_region, render_brief


def _neutral(brief: dict) -> dict:
    out = copy.deepcopy(brief)
    subject, grade = out["subject"], out["subject"]["grade"]
    subject["retouch"] = {**subject["retouch"], "enabled": False, "strength": 0.0}
    for key in (
        "local_contrast",
        "face_local_sharpen",
        "eye_mouth_sharpen",
        "global_sharpen",
        "skin_vibrance",
        "body_darken",
        "body_saturation",
        "body_s_curve",
        "s_curve",
    ):
        grade[key] = 0.0
    grade.update(black_point=0.0, black_floor=0.0, contrast=1.0, warmth=[0.0, 0.0], body_cast=[0.0, 0.0, 0.0])
    grade["match_plate"] = {"strength": 0.0}
    subject["rims"] = {**subject["rims"], "opacity": 0.0, "bounce": 0.0}
    subject["edge_cleanup"] = {**subject["edge_cleanup"], "band_darken": 0.0, "light_wrap": 0.0}
    recolor = subject["edge_cleanup"].get("recolor_cool_edge")
    if recolor:
        recolor["enabled"] = False
    return out


def _face_mask(brief: dict) -> np.ndarray:
    width, height = brief["canvas"]["width"], brief["canvas"]["height"]
    subject, grade = brief["subject"], brief["subject"]["grade"]
    head_x, head_y = subject["head_anchor"]
    place_x, place_y = subject["placement"]
    sx, sy = subject["scale"] * subject["squeeze"], subject["scale"]
    ox, oy = round(place_x - head_x * sx), round(place_y - head_y * sy)
    return _ellipse((height, width), _transform_region(grade["face"], sx, sy, ox, oy)) > 0.5


def _diff(before: np.ndarray, after: np.ndarray, face: np.ndarray) -> dict[str, float]:
    delta = after.astype(np.float32) - before.astype(np.float32)
    luma = delta @ np.array([0.299, 0.587, 0.114], np.float32)
    gradient = np.hypot(cv2.Sobel(luma, cv2.CV_32F, 1, 0), cv2.Sobel(luma, cv2.CV_32F, 0, 1))
    lab0 = cv2.cvtColor(before, cv2.COLOR_RGB2LAB).astype(np.float32)
    lab1 = cv2.cvtColor(after, cv2.COLOR_RGB2LAB).astype(np.float32)
    chroma = np.linalg.norm(lab1[..., 1:3] - lab0[..., 1:3], axis=2)
    rgb = np.abs(delta).mean(axis=2)[face]
    return {
        "mean_abs_rgb": float(rgb.mean()),
        "p95_abs_rgb": float(np.percentile(rgb, 95)),
        "max_luma_change_gradient": float(gradient[face].max()),
        "median_chroma_delta": float(np.median(chroma[face])),
    }


def _resolve_assets(brief: dict, base: Path, hint: str) -> None:
    """Resolve a copied brief whose per-candidate assets still sit in the original work subdirectories."""
    suffix = hint.rsplit("_", 1)[-1] if "_" in hint else ""
    values = [(brief["plate"], "file"), (brief["subject"], "rgb"), (brief["subject"], "alpha")]
    if brief.get("panel"):
        values.append((brief["panel"], "file"))
    for owner, key in values:
        value = Path(owner[key])
        if value.is_absolute() or (base / value).exists():
            continue
        preferred = base / f"candidate-{suffix}" / value.name
        matches = [preferred] if preferred.exists() else list(base.rglob(value.name))
        if len(matches) == 1:
            owner[key] = str(matches[0].resolve())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("brief", type=Path)
    parser.add_argument("--base-dir", type=Path, help="asset directory (defaults to the brief directory)")
    args = parser.parse_args()
    original = json.loads(args.brief.read_text(encoding="utf-8"))
    base = args.base_dir or args.brief.parent
    _resolve_assets(original, base, args.brief.stem)
    current = _neutral(original)
    stages = [("source", current)]

    current = copy.deepcopy(current)
    current["subject"]["retouch"] = copy.deepcopy(original["subject"]["retouch"])
    stages.append(("retouch", current))

    current = copy.deepcopy(current)
    face_keys = {"face_local_sharpen", "eye_mouth_sharpen", "skin_vibrance", "match_plate"}
    for key, value in original["subject"]["grade"].items():
        if key not in face_keys:
            current["subject"]["grade"][key] = copy.deepcopy(value)
    stages.append(("tonal_grade", current))

    current = copy.deepcopy(current)
    for key in face_keys - {"match_plate"}:
        current["subject"]["grade"][key] = copy.deepcopy(original["subject"]["grade"][key])
    stages.append(("face_detail", current))

    current = copy.deepcopy(current)
    current["subject"]["rims"] = copy.deepcopy(original["subject"]["rims"])
    stages.append(("rim", current))

    current = copy.deepcopy(current)
    current["subject"]["edge_cleanup"] = copy.deepcopy(original["subject"]["edge_cleanup"])
    stages.append(("edge_cleanup", current))

    current = copy.deepcopy(current)
    current["subject"]["grade"]["match_plate"] = copy.deepcopy(original["subject"]["grade"].get("match_plate", {"strength": 0}))
    stages.append(("match_plate", current))

    face = _face_mask(original)
    previous = None
    for name, brief in stages:
        image = np.asarray(render_brief(brief, base_dir=base).image)
        if previous is not None:
            values = " ".join(f"{key}={value:.4f}" for key, value in _diff(previous, image, face).items())
            print(f"{name}: {values}")
        previous = image
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
