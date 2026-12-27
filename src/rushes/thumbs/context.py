"""Real B-roll frames offered to thumbnail creative direction."""

from __future__ import annotations

import io
import subprocess
from collections.abc import Callable
from pathlib import Path

import cv2  # type: ignore[import-not-found]
import numpy as np
from PIL import Image

BROLL_SAMPLES = 6
BROLL_SCORE_W = 480


def _grab_rgb(src: str, at: float, width: int | None) -> np.ndarray | None:
    command = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, at):.3f}", "-i", src, "-frames:v", "1"]
    command += (["-vf", f"scale='min({width},iw)':-2"] if width else []) + ["-f", "image2pipe", "-c:v", "png", "-"]
    raw = subprocess.run(command, capture_output=True).stdout
    return np.asarray(Image.open(io.BytesIO(raw)).convert("RGB")) if raw else None


def frame_stats(rgb: np.ndarray) -> dict[str, float]:
    value = np.asarray(rgb, np.uint8)
    luma = cv2.cvtColor(value, cv2.COLOR_RGB2GRAY)
    channels = value.astype(np.float32)
    maximum, minimum = channels.max(axis=2), channels.min(axis=2)
    colourfulness = float(np.sqrt(np.var(channels[..., 0] - channels[..., 1]) + np.var(channels[..., 1] - channels[..., 2])))
    detail = float(cv2.Laplacian(luma, cv2.CV_32F).var())
    saturation = float(np.mean(maximum - minimum))
    return {"colourfulness": colourfulness, "detail": detail, "luma": float(luma.mean()), "saturation": saturation}


def appeal(stats: dict[str, float]) -> float:
    """How much a real frame has to look at: clear colour, sharp detail, enough light (``frame_stats``)."""
    return stats["colourfulness"] * float(np.log1p(stats["detail"])) * min(1.0, stats["luma"] / 60.0)


def _generated(span: dict) -> bool | None:
    """Whether a B-roll span shows generated media; None when nobody noted it (`rushes.made_facts`)."""
    if span.get("generated"):
        return True
    return {"picture": True, "clip": True, "none": False}.get(str(span.get("made")))


def broll_frames(
    broll: dict | None,
    ingest: dict | None = None,
    samples: int = BROLL_SAMPLES,
    fault: Callable[[str, float], str | None] = lambda _file, _t: None,
) -> list[dict]:
    """Return the strongest real frame from each B-roll insert used by the edit in which ``fault(file, t)`` finds nothing."""
    broll = broll or {}
    inserts = broll.get("inserts") or {}
    metadata = (ingest or {}).get("broll") or {}
    found: dict[str, list[dict]] = {}
    for span in broll.get("spans") or []:
        name = str(span.get("insert") or "")
        path = str((inserts.get(name) or {}).get("file") or (metadata.get(name) or {}).get("file") or "")
        if not path or not Path(path).is_file():
            continue
        fps = float((metadata.get(name) or {}).get("fps") or broll.get("fps") or 30.0)
        first = float(span.get("clip_f0") or 0)
        last = float(span.get("clip_f1") or first + 1)
        for index in range(max(1, samples)):
            at = (first + (last - 1 - first) * (index + 0.5) / max(1, samples)) / fps
            rgb = _grab_rgb(path, at, BROLL_SCORE_W)
            if rgb is None:
                continue
            stats = frame_stats(rgb)
            score = appeal(stats)
            row = {"insert": name, "file": path, "t": round(at, 3), **stats, "score": round(score, 3)}
            row["generated"] = _generated(span)
            found.setdefault(name, []).append(row)
    ranked = (sorted(rows, key=lambda row: -row["score"]) for rows in found.values())
    best = (next((row for row in rows if not fault(row["file"], row["t"])), None) for rows in ranked)
    return sorted((row for row in best if row), key=lambda row: -row["score"])
