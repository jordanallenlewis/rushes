"""When a movement on the picture arrives, measured on its own pictures (#1056).

A card starts to move on its cue and stands some frames later; how many depends on the card, the renderer and the frame
rate. A sweep has to arrive with it, so the frame is read from the drawn clip: the first by which ``SHARE`` of what
moves has moved.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

SHARE = 0.9
LOOK_S = 0.8  # an entrance is over by then
USUAL_S = 0.12  # without pictures to measure: the cards' own entrance
W, H = 160, 90
STILL = 0.05  # of 255: less than this in every frame is no movement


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


def arrives(rgba: np.ndarray) -> int:
    """The frame by which ``SHARE`` of the movement in ``rgba`` has happened; what goes on evenly all the time (a slow
    push) does not count. 0 when nothing moves."""
    if len(rgba) < 3:
        return 0
    moved = np.abs(np.diff(rgba, axis=0)).mean((1, 2, 3))
    moved = np.maximum(moved - np.percentile(moved, 25), 0)
    if moved.max() < STILL:
        return 0
    return int(np.searchsorted(np.cumsum(moved), SHARE * moved.sum())) + 1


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
        rgba = pictures(Path(clip), first, count, fps)
    except (OSError, subprocess.SubprocessError):
        return usual
    if not len(rgba):
        return usual
    return arrives(rgba[..., 3:] if shape else rgba)
