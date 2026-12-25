#!/usr/bin/env python3
"""What the colour near white costs when two parts of a recording are matched: a whole 1080p job (read, correct, encode)
with the correction as it is, against the same job with the brightness and colour curves alone.

    uv run python scripts/bench_light.py                         # a third of the video is corrected, x264 medium
    uv run python scripts/bench_light.py --share 1 --preset ultrafast --deep
    uv run python scripts/bench_light.py --ramp                  # a new correction every four frames

The footage is made: a room with a window and camera noise. Both jobs take turns, the best of the runs counts."""

from __future__ import annotations

import argparse
import json
import resource
import subprocess
import tempfile
import time
from pathlib import Path

from rushes.exposure_match import _lut, filters

FPS = 30
LIFT = (0.0, 1.0, 0, 0, 1.33, 1.05)
FF = ["ffmpeg", "-v", "error", "-nostdin", "-y"]


def footage(path: Path, frames: int, deep: bool) -> Path:
    room = f"gradients=s=1920x1080:r={FPS}:seed=3:c0=0x786f66:c1=0x4a4640:x0=0:y0=0:x1=1919:y1=1079:speed=0.00001,"
    room += "drawbox=80:90:430:640:0xd4e8ef:fill,drawbox=820:220:280:320:0x785a4a:fill,drawbox=700:560:560:520:0x6e7e93:fill,"
    room += f"noise=alls=5:allf=t,format={'yuv420p10le' if deep else 'yuv420p'}"
    encode = ["-c:v", "libx265", "-x265-params", "log-level=error"] if deep else ["-c:v", "libx264"]
    cmd = [*FF, "-f", "lavfi", "-i", room, "-frames:v", str(frames), *encode, "-preset", "veryfast", "-crf", "17", str(path)]
    subprocess.run(cmd, check=True)
    return path


def job(src: Path, chain: str, preset: str, out: Path) -> tuple[float, float]:
    """Processor and clock seconds of one job."""
    before, clock = resource.getrusage(resource.RUSAGE_CHILDREN), time.perf_counter()
    vf = f"null{chain},format=yuv420p"
    subprocess.run([*FF, "-i", str(src), "-vf", vf, "-c:v", "libx264", "-preset", preset, "-crf", "20", str(out)], check=True)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    return after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, time.perf_counter() - clock


def measure(
    frames: int = 60, share: float = 1 / 3, preset: str = "medium", deep: bool = False, ramp: bool = False, runs: int = 3
) -> dict:
    part = max(1, round(frames * share))
    step = 4 if ramp else part
    spans = [
        (a, min(part, a + step), (*LIFT[:4], round(LIFT[4] - 0.005 * k, 3), LIFT[5])) for k, a in enumerate(range(0, part, step))
    ]
    curves = "".join(f",{_lut(p)}:enable='between(n,{a},{b - 1})'" for a, b, p in spans)
    chains = {"curves": curves, "whole": filters(spans, 0, frames, "yuv420p", fps=FPS)}
    with tempfile.TemporaryDirectory() as tmp:
        src = footage(Path(tmp) / "room.mkv", frames, deep)
        got: dict[str, list] = {k: [] for k in chains}
        for _ in range(runs):
            for name, chain in chains.items():
                got[name].append(job(src, chain, preset, Path(tmp) / "out.mp4"))
    best = {k: [min(run[i] for run in v) for i in (0, 1)] for k, v in got.items()}
    more = [100 * (best["whole"][i] / best["curves"][i] - 1) for i in (0, 1)]
    return dict(
        frames=frames, corrected=part, preset=preset, ten_bit=deep, ramp=ramp, seconds=best,
        more_processor_percent=round(more[0], 1), more_time_percent=round(more[1], 1),
    )  # fmt: skip


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frames", type=int, default=120)
    ap.add_argument("--share", type=float, default=1 / 3, help="of the video that is corrected")
    ap.add_argument("--preset", default="medium", help="of x264; ultrafast stands in for a fast encoder on a graphics card")
    ap.add_argument("--deep", action="store_true", help="a 10-bit recording")
    ap.add_argument("--ramp", action="store_true")
    ap.add_argument("--runs", type=int, default=3)
    a = ap.parse_args()
    print(json.dumps(measure(a.frames, a.share, a.preset, a.deep, a.ramp, a.runs)))
