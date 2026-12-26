"""When a movement on the picture arrives, measured on its own pictures (#1056).

A card starts to move on its cue and stands some frames later; how many depends on the card, the renderer and the frame
rate. A sweep has to arrive with it, so the frame is read from the drawn clip: the one in which its largest
movement has died away.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

OVER = 0.2  # of its fastest: a movement this slow has arrived
LOOK_S = 0.8  # an entrance is over by then
USUAL_S = 0.12  # without pictures to measure: the cards' own entrance
W, H = 160, 90
JUMP = 0.2  # of the area that appears at once: a movement over less than this in all is a detail
CHANGED = 24.0  # of 255: a point that changes by this much counts in full, however bright it is
STILL = 0.0005  # of the picture: less than this in every frame is no movement


def pictures(clip: Path, first: int, count: int, fps: float) -> np.ndarray:
    """``count`` frames of ``clip`` from ``first``, small: ``(n, H, W, 4)`` with the colours as they lie over black."""
    seek = ["-ss", f"{(first - 0.5) / fps:.6f}"] if first else []
    cmd = ["ffmpeg", "-v", "error", "-nostdin", *seek, "-i", str(clip), "-map", "0:v:0", "-an", "-frames:v", str(count)]
    cmd += ["-vf", f"scale={W}:{H}:flags=area,format=rgba", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=False, timeout=60).stdout
    n = len(raw) // (W * H * 4)
    rgba = np.frombuffer(raw, np.uint8, n * W * H * 4).reshape(n, H, W, 4).astype(np.float32)
    rgba[..., :3] *= rgba[..., 3:] / 255
    return rgba


def arrives(rgba: np.ndarray, before: np.ndarray | None = None) -> int:
    """The frame in which the largest movement in ``rgba`` is over. A small one after it (a label that is written) does not
    count, nor what goes on evenly all the time (a slow push). 0 when nothing moves, and when it is all there at once:
    ``before`` is the picture before the first one (nothing, if it is not given)."""
    if len(rgba) < 3:
        return 0
    moved = np.array([_area(a, b) for a, b in zip(rgba, rgba[1:], strict=False)])
    moved = np.maximum(moved - np.percentile(moved, 25), 0)
    fast = int(np.argmax(moved))
    slow = moved < OVER * moved[fast]
    ends = np.flatnonzero(slow[fast:])
    end = fast + int(ends[0]) if len(ends) else len(moved)
    starts = np.flatnonzero(slow[:fast])
    way = moved[int(starts[-1]) + 1 if len(starts) else 0 : end].sum()
    if moved[fast] < STILL or way < JUMP * _area(rgba[0], np.zeros_like(rgba[0]) if before is None else before):
        return 0
    return end


def _area(a: np.ndarray, b: np.ndarray) -> float:
    """How much of the picture differs between ``a`` and ``b`` (0..1)."""
    return float(np.minimum(np.abs(a - b).max(-1) / CHANGED, 1.0).mean())


def frames(clip: str | Path | None, fps: float, first: int = 0, room: int | None = None, shape: bool = False) -> int:
    """How many frames after frame ``first`` of ``clip`` its movement has arrived; ``room``: the next change comes that many
    frames later. ``shape``: only the outline counts (a camera picture moves inside its card)."""
    count = max(1, round(LOOK_S * fps)) + 1
    if room is not None:
        count = min(count, max(1, room))
    usual = min(count - 1, round(USUAL_S * fps))
    if not clip or not Path(clip).is_file():
        return usual
    try:
        rgba = pictures(Path(clip), max(0, first - 1), count + (first > 0), fps)
    except (OSError, subprocess.SubprocessError):
        return usual
    if len(rgba) <= (first > 0):
        return usual
    rgba = rgba[..., 3:] if shape else rgba
    return arrives(rgba[1:], rgba[0]) if first else arrives(rgba)
