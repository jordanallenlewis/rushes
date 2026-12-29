"""Read the picture plan's colour for the live edit and the storyboard."""

from __future__ import annotations

import re
import subprocess
from functools import lru_cache
from typing import Any

from ..util import log

RAMP = 17  # grey steps the colour of the plan is read on
PATCH = 16
COLOURS = ((180, 90, 90), (90, 160, 90), (90, 100, 180), (190, 150, 110))


@lru_cache(maxsize=64)
def grade(chain: str) -> dict | None:
    """The plan's colour as a browser applies it: a curve per channel read on a grey ramp, and how much of the colour is
    left, read on four patches. None: the chain could not be read (the page then says that the colour is missing)."""
    import numpy as np  # noqa: PLC0415

    if not chain:
        return {}
    greys = [(round(255 * k / (RAMP - 1)),) * 3 for k in range(RAMP)]
    patches = [*greys, *COLOURS]
    row = np.repeat(np.array(patches, np.uint8), PATCH, axis=0)
    frame = np.repeat(row[None], PATCH, axis=0)
    size = f"{len(patches) * PATCH}x{PATCH}"
    colour = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
    out = "scale=in_color_matrix=bt709:in_range=tv,format=rgb24"

    def through(graph: str) -> Any:
        cmd = ["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", size, "-i", "-"]
        cmd += ["-vf", graph, "-frames:v", "1", "-f", "rawvideo", "-"]
        r = subprocess.run(cmd, input=frame.tobytes(), capture_output=True, check=False, timeout=20)
        if r.returncode or len(r.stdout) != frame.size:
            raise OSError(r.stderr.decode(errors="replace")[-200:])
        got = np.frombuffer(r.stdout, np.uint8).reshape(frame.shape)[PATCH // 2]
        return got[PATCH // 2 :: PATCH].astype(float) / 255

    try:
        seen = through(f"{colour},{chain},{out}")
    except (OSError, subprocess.SubprocessError) as e:
        log(f"live edit: the colour of the plan could not be read ({e})")
        return None
    curves = [[round(float(v), 4) for v in seen[:RAMP, c]] for c in range(3)]
    grid = np.linspace(0, 1, RAMP)
    plain = np.array(COLOURS, float) / 255
    curved = np.stack([np.interp(plain[:, c], grid, seen[:RAMP, c]) for c in range(3)], axis=1)
    spread = lambda a: float((a.max(axis=1) - a.min(axis=1)).sum())  # noqa: E731
    left = spread(seen[RAMP:]) / max(1e-3, spread(curved))
    return {"curves": curves, "colour": round(min(3.0, max(0.0, left)), 3)}


def colour_chain(pre: list[str]) -> str:
    """The picture plan's filters without those that look at more than one pixel (noise, sharpness): a flat patch shows
    nothing of them, and some need a real picture."""
    return ",".join(f for f in pre if not re.match(r"(hqdn3d|nlmeans|unsharp|cas|bm3d|deband|atadenoise|vaguedenoiser)\b", f))
