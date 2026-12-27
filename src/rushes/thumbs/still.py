"""A presenter-supplied still as the preferred thumbnail subject (``thumbnails.subject_still``).

Many presenters shoot one deliberate thumbnail photo (a good expression, even light). The picker only searches the
recorded take, so this module lets a profile name one or more such stills. Each still is

1. resolved and validated (it exists, decodes as an image, is large enough, has one detectable face);
2. scored with the same landmark measure and the same gates as a video frame: eye contact, eyes open, mouth closed or
   smiling, no pursed lips, a sharp face and room for the whole head. Eye openness and face focus are taken against
   the take's own levels (the same baselines the picker uses) so a still and a frame are judged on one scale; with no
   usable take face the documented absolute levels apply;
3. offered ahead of the video frames when every gate passes, or rejected with the reason when one fails.

The still then goes through the same matte, grade and compositor path as a frame. Nothing here generates or edits a
face: the still is only measured and either used as it is or left out. Every verdict is auditable in the record.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from . import integrity
from .pick import (
    LIMITS,
    MEASURE_W,
    expression_score,
    eye_contact,
    face_sharpness,
    frame_flattering,
    grab_rgb,
    hand_occluder,
    whole_head_visible,
)

SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp")
MIN_SHORT_EDGE = 540  # px; a smaller photo cannot fill a 720 p thumbnail's subject without visible softness
MAX_PIXELS = 120_000_000  # decode bound (a 120 MP photo is already beyond any camera a presenter owns)
MAX_LONG_EDGE = 3840  # working copy: a larger photo is reduced, never enlarged
# With no usable take face to compare against, the absolute levels apply (EAR of open eyes, Laplacian variance of a
# face crop at MEASURE_W): conservative so that only a clearly open, in-focus face passes.
ABSOLUTE_OPEN_EAR = 0.28
ABSOLUTE_FACE_SHARPNESS = 80.0
BASELINE_SAMPLES = 8
MAX_HAND = 0.02

Measure = Callable[[float, np.ndarray], dict | None]


def as_list(value: Any) -> list[str]:
    """The profile value as a list of path strings (a single string is one path)."""
    if value is None:
        return []
    items = [value] if isinstance(value, (str, Path)) else list(value)
    return [str(item).strip() for item in items if str(item).strip()]


def resolve(value: Any, bases: list[Path]) -> list[tuple[str, Path | None]]:
    """``(as written, absolute path or None)``: a relative path is looked up under each base directory in turn
    (the profile file's folder first, then the take folder). ``None`` means no file was found."""
    out: list[tuple[str, Path | None]] = []
    for written in as_list(value):
        path = Path(written).expanduser()
        options = [path] if path.is_absolute() else [(base / path) for base in bases]
        found = next((option.resolve() for option in options if option.is_file()), None)
        out.append((written, found))
    return out


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate(path: Path) -> tuple[bool, str | None]:
    """Cheap checks before any model runs: an image file of a usable size."""
    if path.suffix.lower() not in SUFFIXES:
        return False, f"not an image file type ({path.suffix or 'no extension'}); use one of {', '.join(SUFFIXES)}"
    try:
        with Image.open(path) as image:
            width, height = image.size
            image.verify()
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        return False, f"cannot be read as an image: {error}"
    if width * height > MAX_PIXELS:
        return False, f"too large to decode safely ({width}x{height})"
    if min(width, height) < MIN_SHORT_EDGE:
        return False, f"too small ({width}x{height}; the short edge must be at least {MIN_SHORT_EDGE}px)"
    return True, None


def working_copy(path: Path, dst: Path) -> Path:
    """The still as an upright RGB PNG (EXIF orientation applied, long edge at most ``MAX_LONG_EDGE``)."""
    with Image.open(path) as image:
        image = ImageOps.exif_transpose(image).convert("RGB")
        scale = MAX_LONG_EDGE / max(image.size)
        if scale < 1:
            image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
        dst.parent.mkdir(parents=True, exist_ok=True)
        image.save(dst)
    return dst


def take_baseline(rush: Path, faces: list[dict], offset: float, measure: Measure | None) -> dict:
    """Open-eye EAR (75th percentile) and sharp-face level (90th percentile) of frames spread over the take, the
    same definitions the picker uses; empty values when the take gives no measurable face."""
    if measure is None or not faces:
        return {"open_level": None, "sharp_level": None, "samples": 0}
    times = sorted(float(row["t"]) for row in faces)
    count = min(BASELINE_SAMPLES, len(times))
    chosen = [times[round(i * (len(times) - 1) / max(count - 1, 1))] for i in range(count)]
    ears: list[float] = []
    focus: list[float] = []
    for t in chosen:
        rgb = grab_rgb(rush, round(t + offset, 3))
        if rgb is None:
            continue
        m = measure(t + offset, rgb)
        if not m:
            continue
        if m.get("ear") is not None:
            ears.append(float(m["ear"]))
        sharp = face_sharpness(rgb, m.get("box"))
        if sharp:
            focus.append(sharp["sharpness"])
    return {
        "open_level": float(np.percentile(ears, 75)) if ears else None,
        "sharp_level": float(np.percentile(focus, 90)) if focus else None,
        "samples": len(chosen),
    }


def score(path: Path, measure: Measure | None, baseline: dict, limits: dict | None = None) -> dict:
    """The verdict on one still (score the working copy, so the face box is in the pixels that are matted): ``{"pass", "reason", ...scores}`` with the same fields as a picked frame's record
    (``eye_open``, ``expression``, ``face_sharpness_rel`` ...), so the item gates read it like any frame."""
    lim = {**LIMITS, **(limits or {})}
    record: dict[str, Any] = {"t": None, "limits": dict(lim), "still": True}
    if measure is None:
        return {**record, "pass": False, "reason": "no face landmark engine is installed, so the still cannot be checked"}
    with Image.open(path) as image:
        full = ImageOps.exif_transpose(image).convert("RGB")
        scale = min(1.0, MEASURE_W / full.width)
        small = full.resize((max(1, round(full.width * scale)), max(1, round(full.height * scale))), Image.Resampling.LANCZOS)
    rgb = np.asarray(small, np.uint8)
    m = measure(0.0, rgb)
    if not m:
        return {**record, "pass": False, "reason": "no face found in the still"}
    box = m.get("box")
    if not box:
        return {**record, "pass": False, "reason": "the face engine gave no face box, so head room cannot be checked"}
    height, width = rgb.shape[:2]
    m = {**m, "hand_occluder": hand_occluder(rgb, box)}
    open_level = baseline.get("open_level") or ABSOLUTE_OPEN_EAR
    sharp_level = baseline.get("sharp_level") or ABSOLUTE_FACE_SHARPNESS
    contact = eye_contact(m, 1.0)  # a photo is taken to camera: the lens pose is not in question, the iris is
    expr = expression_score(m, None, None, None, open_level=open_level, limits=lim)
    focus = face_sharpness(rgb, box)
    rel = None if focus is None else focus["sharpness"] / sharp_level
    x0, y0, x1, y1 = (float(v) for v in box[:4])
    normalised = {"box": [x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height]}
    head_room = whole_head_visible(normalised, 0)
    record |= {
        "eye_contact": contact,
        "expression": expr,
        "eye_open": expr.get("eye_open"),
        "pucker": expr.get("pucker"),
        "hand_occluder": round(float(m["hand_occluder"]), 4),
        "face_sharpness": None if focus is None else round(focus["sharpness"], 3),
        "face_sharpness_rel": None if rel is None else round(rel, 4),
        "whole_head": head_room,
        "baseline": {k: (None if v is None else round(float(v), 4)) for k, v in baseline.items()},
        # x, y, width, height in the scored image's own pixels (what the matte takes as ``face_box``)
        "face_box_px": [
            round(v, 1)
            for v in (
                x0 * full.width / width,
                y0 * full.height / height,
                (x1 - x0) * full.width / width,
                (y1 - y0) * full.height / height,
            )
        ],
        "image_size": [full.width, full.height],
        "total": round(float(expr.get("score") or 0.0), 4),
    }
    ok, why = frame_flattering(record, lim)
    reasons = []
    if not contact["pass"]:
        reasons.append("not looking at the camera")
    if not expr.get("pass"):
        reasons.append(f"expression: {expr.get('reason', 'rejected')}")
    if not ok:
        reasons.append(why or "failed the flattering-frame gate")
    if integrity.broken(integrity.sample(rgb), normalised["box"]):
        reasons.append("black blocks obscure the picture")
    if not head_room:
        reasons.append("the head is cropped or too close to the edge (no room for hair or jaw)")
    if m["hand_occluder"] > MAX_HAND:
        reasons.append("a hand is in front of the face or neck")
    return {**record, "pass": not reasons, "reason": "; ".join(dict.fromkeys(reasons)) or None}
