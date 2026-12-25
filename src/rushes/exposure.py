"""Measured, static exposure correction for camera rushes.

The decision uses the subject and the whole scene.  A face box improves the subject
sample, but never decides by itself: highlight headroom is required too.  The
result is one bounded gain for the take and role, expressed as a luma-only curve.

Invariants:
- A lift never pushes skin or sky that still has detail to white. Test: tests/test_exposure.py::test_a_lift_stops_where_highlights_would_clip
"""

from __future__ import annotations

import functools
import io
import math
import subprocess
from pathlib import Path
from typing import Callable, Sequence

import numpy as np
from PIL import Image

BLACK, WHITE = 16.0, 235.0
MAX_STOPS = 1.2
TARGET_SUBJECT = 148.0
DEAD_BAND_STOPS = 0.18
SAMPLES = 7
CLIP_LEVEL = 250  # an 8-bit colour channel at or over this holds no detail
BRIGHT = 90  # 8-bit luma: a darker saturated colour (a blue lamp, a stage light) may fill one channel, it never bleaches
HEADROOM_STEP = 0.1  # stops
MAX_NEW_CLIP = 0.02  # of the frame: a lamp may go white, a patch of sky may not
MAX_NEW_SKIN_CLIP = 0.01  # of the face box


def sample_times(pieces: Sequence[dict], count: int = SAMPLES) -> list[float]:
    """Even positions in the concatenated ranges, returned in take time."""
    spans = [(float(p["src0"]), float(p["src1"])) for p in pieces if float(p["src1"]) > float(p["src0"])]
    total = sum(b - a for a, b in spans)
    if total <= 0:
        return []
    out = []
    for q in (np.arange(count, dtype=float) + 0.5) * total / count:
        left = float(q)
        for a, b in spans:
            if left <= b - a:
                out.append(a + left)
                break
            left -= b - a
    return out


def nearest_box(track: dict | None, t: float) -> list[float] | None:
    rows = [r for r in (track or {}).get("faces") or [] if r.get("box")]
    if not rows:
        return None
    row = min(rows, key=lambda r: abs(float(r["t"]) - t))
    return list(row["box"]) if abs(float(row["t"]) - t) <= 0.75 else None


def decode_frame(path: Path, at: float, width: int = 480) -> np.ndarray:
    """Decode one bounded proxy frame.  No caller decodes a continuous clip."""
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-threads",
        "2",
        "-ss",
        f"{max(0.0, at):.3f}",
        "-i",
        str(path),
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:-2:flags=area",
        "-c:v",
        "png",
        "-f",
        "image2pipe",
        "-",
    ]
    got = subprocess.run(cmd, capture_output=True, check=False)
    if got.returncode or not got.stdout:
        raise RuntimeError(got.stderr.decode("utf-8", "replace")[-500:])
    return np.asarray(Image.open(io.BytesIO(got.stdout)).convert("RGB"), np.uint8)


def _luma(rgb: np.ndarray) -> np.ndarray:
    a = rgb.astype(np.float32)
    return 0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]


def _crop(y: np.ndarray, box: Sequence[float] | None) -> tuple[np.ndarray, str]:
    h, w = y.shape
    if box is not None:
        x, top, bw, bh = (float(v) for v in box)
        # Face plus chest: skin is represented, while clothing and surroundings keep
        # the decision from treating every dark complexion as underexposure.
        x0, x1 = x - 0.35 * bw, x + 1.35 * bw
        y0, y1 = top - 0.15 * bh, top + 2.35 * bh
        reason = "face track with the surrounding subject area"
    else:
        # Keep the fallback tight enough that a bright window beside or behind a
        # centred presenter cannot become most of the "subject" percentile.
        x0, x1, y0, y1 = 0.33, 0.67, 0.15, 0.9
        reason = "robust centre subject area (no nearby face box)"
    ix0, ix1 = max(0, round(x0 * w)), min(w, round(x1 * w))
    iy0, iy1 = max(0, round(y0 * h)), min(h, round(y1 * h))
    return y[iy0:iy1, ix0:ix1], reason


def clip_table(curve: Callable[[np.ndarray, float], np.ndarray], limit: float) -> np.ndarray:
    """``table[luma, brightest channel]``: how many ``HEADROOM_STEP`` lifts, up to ``limit`` stops, keep that pixel below
    ``CLIP_LEVEL``. ``curve(codes, stops)`` maps video-range luma. The filters move luma only, so every channel moves by the
    luma's change. A pixel that is already clipped, or too dark to look bleached, never counts."""
    steps = round(limit / HEADROOM_STEP)
    codes = BLACK + (WHITE - BLACK) * np.arange(256) / 255
    table = np.zeros((256, 256), np.uint8)
    peak = np.arange(256)[None, :]
    for step in range(1, steps + 1):
        lift = (curve(codes, step * HEADROOM_STEP) - codes) * 255 / (WHITE - BLACK)
        table += peak + lift[:, None] < CLIP_LEVEL
    table[:, CLIP_LEVEL:] = steps
    table[:BRIGHT] = steps
    return table


def _room(room: np.ndarray, share: float, steps: int) -> int:
    lost = np.cumsum(np.bincount(room.ravel(), minlength=steps + 1))  # lost[k]: pixels that clip at step k + 1
    return int(np.count_nonzero(lost[:steps] <= share * room.size))


def _room_of(rgb: np.ndarray, y: np.ndarray, table: np.ndarray) -> np.ndarray:
    return table[np.clip(np.rint(y), 0, 255).astype(np.uint8), rgb.max(axis=2)]


def face_headroom(rgb: np.ndarray, y: np.ndarray, box: Sequence[float] | None, table: np.ndarray) -> float:
    """The largest lift (stops) that clips almost no new pixel of the face; all of the table's without one."""
    steps = int(table.max())
    if box is not None:
        h, w = y.shape
        x, top, bw, bh = (float(v) for v in box)
        part = np.s_[max(0, round(top * h)) : round((top + bh) * h), max(0, round(x * w)) : round((x + bw) * w)]
        if y[part].size:
            steps = _room(_room_of(rgb[part], y[part], table), MAX_NEW_SKIN_CLIP, steps)
    return round(steps * HEADROOM_STEP, 2)


def headroom(rgb: np.ndarray, y: np.ndarray, box: Sequence[float] | None, table: np.ndarray) -> float:
    """The largest lift (stops) that clips almost no new pixel of the frame (sky, walls) or of the face."""
    steps = _room(_room_of(rgb, y, table), MAX_NEW_CLIP, int(table.max()))
    return min(round(steps * HEADROOM_STEP, 2), face_headroom(rgb, y, box, table))


def _curve(codes: np.ndarray, stops: float) -> np.ndarray:
    return apply_lut(codes, {"applied": True, "gain": 2**stops})


@functools.cache
def _table() -> np.ndarray:
    return clip_table(_curve, MAX_STOPS)


def measure_arrays(frames: Sequence[np.ndarray], boxes: Sequence[Sequence[float] | None] | None = None) -> dict:
    """Robust per-frame percentiles, then medians across frames (odd frames cannot own the result)."""
    boxes = list(boxes or [None] * len(frames))
    rows = []
    reasons = []
    for frame, box in zip(frames, boxes, strict=True):
        y = _luma(frame)
        subject, why = _crop(y, box)
        reasons.append(why)
        rows.append(
            {
                "scene_p50": float(np.percentile(y, 50)),
                "scene_p95": float(np.percentile(y, 95)),
                "scene_p99": float(np.percentile(y, 99)),
                "subject_p50": float(np.percentile(subject, 50)),
                "subject_p75": float(np.percentile(subject, 75)),
                "subject_p90": float(np.percentile(subject, 90)),
                "headroom": headroom(frame, y, box, _table()),
            }
        )
    if not rows:
        return {"samples": 0, "reason": "no frame could be measured"}
    result = {key: round(float(np.median([r[key] for r in rows])), 2) for key in rows[0]}
    # one gain serves the whole take, so its brightest moment sets the limit
    result["headroom"] = min(r["headroom"] for r in rows)
    result |= {"samples": len(rows), "subject_area": max(set(reasons), key=reasons.count)}
    return result


def decide(measured: dict, mode: str = "auto", strength: float = 1.0) -> dict:
    """Add a conservative exposure decision and its constant curve parameters."""
    out = dict(measured) | {"mode": mode, "strength": float(strength), "max_stops": MAX_STOPS}
    if mode == "off":
        return out | {"applied": False, "stops": 0.0, "gain": 1.0, "reason": "picture.exposure = off"}
    if not measured.get("samples"):
        return out | {"applied": False, "stops": 0.0, "gain": 1.0, "reason": measured.get("reason", "not measured")}
    p75, p95, p99 = (float(measured[k]) for k in ("subject_p75", "scene_p95", "scene_p99"))
    if p95 >= 198 or p99 >= 222:
        return out | {
            "applied": False,
            "stops": 0.0,
            "gain": 1.0,
            "reason": "scene already has a full highlight range; a dark subject alone is not exposure evidence",
        }
    if p75 >= TARGET_SUBJECT - 6:
        return out | {"applied": False, "stops": 0.0, "gain": 1.0, "reason": "subject midtones are in the dead band"}
    x = min(0.98, max(0.02, (p75 - BLACK) / (WHITE - BLACK)))
    target = (TARGET_SUBJECT - BLACK) / (WHITE - BLACK)
    gain = target * (1 - x) / (x * (1 - target))
    stops = max(0.0, math.log2(max(1.0, gain)))
    stops = min(MAX_STOPS, stops) * min(1.0, max(0.0, float(strength)))
    room = float(measured.get("headroom", MAX_STOPS))
    if stops > room and room < DEAD_BAND_STOPS:
        return out | {"applied": False, "stops": 0.0, "gain": 1.0, "reason": "a lift would clip skin or sky"}
    limited = stops > room
    stops = min(stops, room)
    if stops < DEAD_BAND_STOPS:
        return out | {"applied": False, "stops": 0.0, "gain": 1.0, "reason": "required lift is inside the dead band"}
    gain = 2**stops
    return out | {
        "applied": True,
        "stops": round(stops, 4),
        "gain": round(gain, 6),
        "target_subject": TARGET_SUBJECT,
        "reason": "low subject percentiles and unused scene highlights agree; one bounded take-wide curve is used"
        + (", held back so skin and sky keep their detail" if limited else ""),
    }


def measure(path: Path, pieces: Sequence[dict], track: dict | None, offset: float, mode: str, strength: float) -> dict:
    times = sample_times(pieces)
    frames, boxes, used = [], [], []
    for t in times:
        try:
            frames.append(decode_frame(path, t + offset))
            boxes.append(nearest_box(track, t))
            used.append(round(t, 3))
        except (OSError, RuntimeError, ValueError):
            continue
    return decide(measure_arrays(frames, boxes) | {"times": used}, mode, strength)


def filter_for(record: dict | None) -> str:
    """FFmpeg curve: fixed legal black/white, monotone Reinhard shoulder, luma only."""
    if not record or record.get("matched") or not record.get("applied"):
        return ""
    g = float(record["gain"])
    # minval and maxval are the format's own legal black and white (16 and 235 in 8 bit, 64 and 940 in 10 bit).
    x = "((val-minval)/(maxval-minval))"
    # Keep every sub-white input sub-white after integer quantisation.  The
    # shoulder approaches white, but without this cap the last code can round to it.
    curve = f"minval+(maxval-minval)*({g:.6f}*{x})/(1+({g:.6f}-1)*{x})"
    return f"lutyuv=y='if(lte(val,minval),val,if(gte(val,maxval),val,min(maxval-1,{curve})))'"


def apply_lut(values: np.ndarray, record: dict) -> np.ndarray:
    """Reference implementation used by tests and visual QA."""
    a = np.asarray(values, np.float64)
    if not record.get("applied"):
        return a.copy()
    x = np.clip((a - BLACK) / (WHITE - BLACK), 0, 1)
    g = float(record["gain"])
    y = BLACK + (WHITE - BLACK) * g * x / (1 + (g - 1) * x)
    return np.where(a <= BLACK, a, np.where(a >= WHITE, a, np.minimum(234, y)))
