"""Learn from my own reference videos (``rushes profile suggest <video>... --style``): measured style targets.

A creator who already has finished videos in their style measures them, and the numbers become ``style.targets`` (and
point at the profile keys that move each one), the same metrics ``rushes style-match`` scores a run on:

- shot rhythm: shot boundaries from FFmpeg's scene detection (``scdet`` on a small proxy), giving ``cuts_per_min``,
  ``mean_piece_s`` and ``runtime_s``;
- zoom frequency: at each boundary, the frames just before and after are matched by their features (OpenCV ORB and a
  RANSAC similarity fit); two shots of one scene whose scale differs by ``ZOOM_MIN_SCALE`` or more are a punch-in or
  a punch-out, giving ``zooms_per_min``. A slow push-in inside one shot has no boundary, so it is not counted.

Invariants:

- Only local files the user points at are read; nothing is downloaded, and nothing is kept but numbers: no frame, no
  audio, no file is written.
- One video: each target is its measured value with the default tolerance. Several: the median per metric, and half
  the spread (largest minus smallest) as the tolerance, never under ``MIN_TOLERANCE_SHARE`` of the value.
- ``rhythm`` is pure: the same shot boundaries and runtime always give the same numbers; ``zoom_scale`` is pure too.
- Two shots are one scene only when enough features match under one similarity (``MIN_INLIERS``, ``MIN_INLIER_SHARE``);
  unrelated shots and flat frames give no scale, so they are never a zoom.
"""

from __future__ import annotations

import re
import statistics
import subprocess
from pathlib import Path
from typing import Any

SCDET_THRESHOLD = 10.0  # scdet's score (0-100) over which a frame starts a new shot; FFmpeg's own default
MIN_SHOT_S = 0.25  # boundaries closer than this are one change (a flash, a dissolve's frames)
MIN_TOLERANCE_SHARE = 0.05
METRICS = ("runtime_s", "cuts_per_min", "mean_piece_s", "zooms_per_min")
HOW = {
    "runtime_s": "the video's duration",
    "cuts_per_min": "shot changes by FFmpeg scene detection",
    "mean_piece_s": "shot changes by FFmpeg scene detection",
    "zooms_per_min": "punch-ins and -outs between shots of one scene, by feature matching (OpenCV)",
}
ZOOM_MIN_SCALE = 1.08  # neighbouring shots of one scene this much bigger or smaller: a punch-in or -out
ZOOM_PROXY = (320, 180)  # frames are matched at this size (both alike, so the aspect does not matter)
ZOOM_EDGE_S = 0.12  # the frames compared lie this far either side of a boundary (under MIN_SHOT_S / 2)
MIN_INLIERS = 12
MIN_INLIER_SHARE = 0.5
_SCD = re.compile(r"lavfi\.scd\.time:\s*([0-9.]+)")


def shot_changes(path: Path, threshold: float = SCDET_THRESHOLD) -> list[float]:
    """Times (s) where a new shot starts, from FFmpeg ``scdet`` on a 160-px-wide proxy, at most one per
    ``MIN_SHOT_S``."""
    from .util import stderr_of  # noqa: PLC0415

    err = stderr_of(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-an", "-sn", "-dn"]
        + ["-vf", f"scale=160:-2,scdet=threshold={threshold:g}", "-f", "null", "-"]
    )
    out: list[float] = []
    for m in _SCD.finditer(err):
        t = float(m.group(1))
        if t > 0 and (not out or t - out[-1] >= MIN_SHOT_S):
            out.append(t)
    return out


def rhythm(changes: list[float], runtime: float) -> dict[str, float | None]:
    """``runtime_s``, ``cuts_per_min`` (shot changes per minute) and ``mean_piece_s`` (mean shot length)."""
    if runtime <= 0:
        return dict.fromkeys(METRICS)
    cuts = [t for t in changes if 0 < t < runtime]
    return {
        "runtime_s": round(runtime, 3),
        "cuts_per_min": round(len(cuts) * 60.0 / runtime, 3),
        "mean_piece_s": round(runtime / (len(cuts) + 1), 3),
    }


def zoom_scale(a: Any, b: Any) -> float | None:
    """How much bigger ``b`` shows the scene of ``a`` (two grey frames of one size): the scale of the similarity that
    maps ``a``'s features onto ``b``'s (above 1: a punch-in). None when they do not show one scene. The closer one of them
    is, the less of the other's picture it shows, so the fewer of the points can match: at 1.6 about half of them do, at
    1.0 nearly all, and in two different scenes one in ten."""
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    orb = cv2.ORB_create(nfeatures=1000)
    ka, da = orb.detectAndCompute(a, None)
    kb, db = orb.detectAndCompute(b, None)
    if da is None or db is None or len(ka) < MIN_INLIERS or len(kb) < MIN_INLIERS:
        return None
    matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(da, db)
    if len(matches) < MIN_INLIERS:
        return None
    pa = np.float32([ka[m.queryIdx].pt for m in matches])
    pb = np.float32([kb[m.trainIdx].pt for m in matches])
    fit, inl = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC, ransacReprojThreshold=3.0)
    if fit is None or inl is None:
        return None
    n = int(inl.sum())
    scale = float(np.hypot(fit[0, 0], fit[1, 0]))
    if n < MIN_INLIERS or n / len(matches) * min(2.0, max(scale, 1 / max(scale, 0.01))) < MIN_INLIER_SHARE:
        return None
    return round(scale, 4)


def is_zoom(scale: float | None) -> bool:
    """A scale change of at least ``ZOOM_MIN_SCALE`` either way (a punch-in or a punch-out)."""
    return scale is not None and scale > 0 and max(scale, 1 / scale) >= ZOOM_MIN_SCALE


def edge_frames(path: Path, t: float) -> tuple[Any, Any] | None:
    """The grey proxy frames just before and just after a boundary at ``t`` (s); None when they cannot be read."""
    import numpy as np  # noqa: PLC0415

    w, h = ZOOM_PROXY
    t0 = max(0.0, t - ZOOM_EDGE_S)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{t0:.3f}", "-i", str(path)]
    cmd += ["-t", f"{t - t0 + ZOOM_EDGE_S:.3f}", "-an", "-sn", "-dn", "-vf", f"scale={w}:{h},format=gray"]
    got = subprocess.run([*cmd, "-f", "rawvideo", "-"], capture_output=True, check=False).stdout
    n = len(got) // (w * h)
    if n < 2:
        return None
    frames = np.frombuffer(got[: n * w * h], np.uint8).reshape(n, h, w)
    return frames[0], frames[-1]


def zooms(path: Path, changes: list[float]) -> int:
    """The shot boundaries of ``path`` that are a punch-in or -out (``is_zoom`` of the frames either side)."""
    return sum(1 for t in changes if (fr := edge_frames(path, t)) is not None and is_zoom(zoom_scale(*fr)))


def measure(path: Path) -> dict[str, Any]:
    """One reference video's numbers: ``{file, shots, zooms, runtime_s, cuts_per_min, mean_piece_s, zooms_per_min}``."""
    from . import media  # noqa: PLC0415

    path = Path(path)
    probed = media.probe(path)
    runtime = float((probed.get("format") or {}).get("duration") or 0)
    changes = shot_changes(path)
    z = zooms(path, [t for t in changes if 0 < t < runtime])
    per_min = round(z * 60.0 / runtime, 3) if runtime > 0 else None
    return {"file": path.name, "shots": len(changes) + 1, "zooms": z, **rhythm(changes, runtime), "zooms_per_min": per_min}


def targets(measured: list[dict]) -> dict[str, dict]:
    """``style.targets`` from the measured videos: per metric ``{value, tolerance?, confidence, reason, keys}``."""
    from .style_match import METRICS as SM  # noqa: PLC0415

    out: dict[str, dict] = {}
    for metric in METRICS:
        vals = [float(m[metric]) for m in measured if m.get(metric) is not None]
        if not vals:
            continue
        med = round(statistics.median(vals), 3)
        row: dict[str, Any] = {"value": med}
        if len(vals) > 1:
            spread = max(vals) - min(vals)
            row["tolerance"] = round(max(spread / 2, abs(med) * MIN_TOLERANCE_SHARE), 3)
            reason = f"median of {len(vals)} videos ({min(vals):g}-{max(vals):g}); tolerance half the spread"
        else:
            reason = "measured on one video; the default tolerance (15 %)"
        conf = 0.9 if len(vals) >= 3 else 0.7 if len(vals) == 2 else 0.5
        out[metric] = row | {"confidence": conf, "reason": f"{HOW[metric]}: {reason}"}
        out[metric]["keys"] = list(SM[metric][1])
    return out


def suggest(videos: list[str | Path]) -> dict:
    """Measure ``videos`` and propose ``style.targets``. Raises ``FileNotFoundError`` for anything that is not a
    local file (a URL included: nothing is ever downloaded)."""
    paths = [Path(v) for v in videos]
    if missing := [str(p) for p in paths if not p.is_file()]:
        raise FileNotFoundError(", ".join(missing))
    measured = [measure(p) for p in paths]
    t = targets(measured)
    toml = ["[style.targets]"] + [
        f"{k} = {{ value = {v['value']:g}" + (f", tolerance = {v['tolerance']:g}" if "tolerance" in v else "") + " }"
        for k, v in t.items()
    ]
    return {"videos": measured, "targets": t, "toml": "\n".join(toml)}


def text_report(d: dict) -> str:
    lines = [
        f"{v['file']}: {v['shots']} shots, {v['cuts_per_min']:g} cuts/min, mean shot {v['mean_piece_s']:g} s, "
        f"{v.get('zooms', 0)} zoom(s)"
        for v in d["videos"]
    ]
    lines += [
        f"{k}: {v['value']:g} ({v['reason']}; confidence {v['confidence']:.0%}); moved by {', '.join(v['keys'])}"
        for k, v in d["targets"].items()
    ]
    lines += ["", "proposed targets (add them to your profile; nothing was written):", d["toml"]]
    return "\n".join(lines)
