"""Hard cuts on the analysis samples and on individual frames at the ends of kept pieces."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .media import MEDIA_INPUT, cfr_filter
from .util import run

# Hard cut: the luma difference between two samples is at least SCENE_MIN (0..1) and SCENE_RATIO times the median
# difference of the samples around it (so steady motion such as scrolling is not a cut).
SCENE_MIN = 0.08
SCENE_RATIO = 3.0
SCENE_CONTEXT = 5  # samples on each side for that median


def frame_diffs(frames, skip: frozenset[int] | set[int] = frozenset()) -> np.ndarray:  # noqa: ANN001
    """Mean absolute luma difference to the previous frame, 0..1 (0 for the first frame). ``skip``: indices of damaged
    frames; they read 0 and the next frame is compared with the one before them."""
    out, prev = [], None
    for i, g in enumerate(frames):
        if i in skip:
            out.append(0.0)
            continue
        f = g.astype(np.int16)
        if prev is None:
            out.append(0.0)
        else:
            np.subtract(f, prev, out=prev)
            out.append(float(np.abs(prev, out=prev).mean()) / 255.0)
        prev = f
    return np.array(out, float)


def cut_samples(diffs: np.ndarray) -> list[int]:
    """Sample indices that start a new scene (hard cuts)."""
    cuts = []
    for i in range(1, len(diffs)):
        if diffs[i] < SCENE_MIN:
            continue
        ctxv = np.concatenate([diffs[max(1, i - SCENE_CONTEXT) : i], diffs[i + 1 : i + 1 + SCENE_CONTEXT]])
        base = float(np.median(ctxv)) if len(ctxv) else 0.0
        if diffs[i] >= SCENE_MIN and diffs[i] >= SCENE_RATIO * base:
            cuts.append(i)
    return cuts


def grey_filter(start: int, end: int, fps: float) -> str:
    return f"{cfr_filter(fps)},trim=start_pts={start}:end_pts={end},scale=160:90:flags=area,format=gray"


def grey_frames(rush: Path, start: int, end: int, fps: float) -> np.ndarray:
    """Read [start, end) on the same frame grid as the render, keeping the rush's timestamps across the seek."""
    seek = max(0, start - 1) / fps
    vf = grey_filter(start, end, fps)
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-copyts", "-start_at_zero", "-ss", f"{seek:.6f}"]
    cmd += ["-threads", "1", *MEDIA_INPUT, "-i", rush, "-map", "0:v:0", "-an", "-filter_threads", "1"]
    cmd += ["-vf", vf, "-fps_mode", "passthrough", "-frames:v", str(end - start), "-f", "rawvideo", "-"]
    raw = run(cmd, capture_output=True).stdout
    if not raw:
        raise OSError("No pictures at this cut.")
    return np.frombuffer(raw, np.uint8).reshape(-1, 90, 160)
