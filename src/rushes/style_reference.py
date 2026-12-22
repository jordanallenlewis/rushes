"""Learn from my own reference videos (``rushes profile suggest <video>... --style``): measured style targets.

A creator who already has finished videos in their style measures them, and the numbers become ``style.targets`` (and
point at the profile keys that move each one). The first measurement is the shot rhythm: shot boundaries from FFmpeg's
scene detection (``scdet`` on a small proxy), giving ``cuts_per_min``, ``mean_piece_s`` and ``runtime_s``, the same
metrics ``rushes style-match`` scores a run on.

Invariants:

- Only local files the user points at are read; nothing is downloaded, and nothing is kept but numbers: no frame, no
  audio, no file is written.
- One video: each target is its measured value with the default tolerance. Several: the median per metric, and half
  the spread (largest minus smallest) as the tolerance, never under ``MIN_TOLERANCE_SHARE`` of the value.
- ``rhythm`` is pure: the same shot boundaries and runtime always give the same numbers.
"""

from __future__ import annotations

import re
import statistics
from pathlib import Path
from typing import Any

SCDET_THRESHOLD = 10.0  # scdet's score (0-100) over which a frame starts a new shot; FFmpeg's own default
MIN_SHOT_S = 0.25  # boundaries closer than this are one change (a flash, a dissolve's frames)
MIN_TOLERANCE_SHARE = 0.05
METRICS = ("runtime_s", "cuts_per_min", "mean_piece_s")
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


def measure(path: Path) -> dict[str, Any]:
    """One reference video's numbers: ``{file, shots, runtime_s, cuts_per_min, mean_piece_s}``."""
    from . import media  # noqa: PLC0415

    path = Path(path)
    probed = media.probe(path)
    runtime = float((probed.get("format") or {}).get("duration") or 0)
    changes = shot_changes(path)
    return {"file": path.name, "shots": len(changes) + 1, **rhythm(changes, runtime)}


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
        out[metric] = row | {"confidence": conf, "reason": f"shot changes by FFmpeg scene detection: {reason}"}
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
        f"{v['file']}: {v['shots']} shots, {v['cuts_per_min']:g} cuts/min, mean shot {v['mean_piece_s']:g} s" for v in d["videos"]
    ]
    lines += [
        f"{k}: {v['value']:g} ({v['reason']}; confidence {v['confidence']:.0%}); moved by {', '.join(v['keys'])}"
        for k, v in d["targets"].items()
    ]
    lines += ["", "proposed targets (add them to your profile; nothing was written):", d["toml"]]
    return "\n".join(lines)
