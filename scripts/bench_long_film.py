#!/usr/bin/env python3
"""Time the render of a made long project and the most memory it takes (#1027).

Makes a recording of moving test pictures, an edit of many pieces with a card every minute and a finished sound, then
runs the render step alone. Memory is what this process and every program it starts hold together, looked at ten times a
second (Linux). ``--frames`` also prints one checksum over all pictures of the finished video, to compare two versions.

    uv run python scripts/bench_long_film.py --work /tmp/long --minutes 120 --size 320x180
    uv run python scripts/bench_long_film.py --work /tmp/uhd --minutes 2 --size 3840x2160 --out-size 1920x1080 --pieces 12
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import threading
import time
from pathlib import Path

FPS = 30


def ff(*args: object) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, args)], check=True)


def make(work: Path, minutes: float, size: str, pieces: int) -> None:
    """The recording (a fifth longer than the edit), the card and the sound; kept for the next version's turn."""
    take = work / "take"
    take.mkdir(parents=True, exist_ok=True)
    long = minutes * 60 * 1.2
    if not (take / "take.mp4").exists():
        part, unit = work / "part.mp4", min(long, 60.0)
        picture = f"testsrc2=s={size}:r={FPS}:d={unit},noise=alls=2:allf=t"
        ff("-f", "lavfi", "-i", picture, "-c:v", "libx264", "-preset", "veryfast", "-g", 60, "-pix_fmt", "yuv420p", part)
        ff("-stream_loop", round(long / unit) - 1, "-i", part, "-c", "copy", work / "loop.mp4")
        (work / "loop.mp4").rename(take / "take.mp4")
    ff("-f", "lavfi", "-i", "color=c=blue:s=64x32:d=5:r=30", "-vf", "format=yuva420p", "-c:v", "ffv1", work / "card.mkv")


def project(work: Path, minutes: float, size: str, out_size: str, pieces: int, threads: int):  # noqa: ANN201
    import numpy as np
    import soundfile as sf

    from rushes import overlays
    from rushes.artifacts import write_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.cut import timeline

    w, h = map(int, size.split("x"))
    W, H = map(int, out_size.split("x"))
    take = work / "take" / "take.mp4"
    prof = load("talking-head", hardware="cpu", overrides=[f"render.width={W}", f"render.height={H}"])
    prof.values.update({"matte.enabled": False, "skin.enabled": False, "bokeh.enabled": False, "graphics.enabled": True})
    prof.values["hardware.threads"] = threads
    run = work / f"run-{os.getpid()}"
    ctx = Ctx(take=work / "take", outdir=run, profile=prof)
    each = minutes * 60 / pieces
    cut = [{"src0": round(k * each * 1.15, 3), "src1": round(k * each * 1.15 + each, 3), "sids": [k]} for k in range(pieces)]
    runtime = timeline(cut, FPS)
    ing = {"main": str(take), "cam": None, "duration": minutes * 72, "fps": FPS, "offsets": {}, "warnings": [], "width": w}
    ing |= {"height": h, "codec": "h264", "rotation": 0, "audio_streams": 0, "audio_file": None}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    edl = {"engine": "words", "fps": FPS, "out_fps": FPS, "source": str(take), "pieces": cut, "runtime": runtime}
    edl |= {"source_duration": minutes * 72, "cut_sentences": [], "kept_sentences": [], "chapters": [], "reject": []}
    write_artifact(ctx.w("edl.json"), "edl", edl | {"warnings": []})
    plan = {"layout": "single", "fit": "pad", "pre": [], "width": W, "height": H, "pip": None, "plugins_skipped": []}
    write_artifact(ctx.w("picture.json"), "picture", plan)
    rng, sr = np.random.default_rng(1), 48000
    with sf.SoundFile(ctx.w("mix.wav"), "w", sr, 2, "FLOAT") as f:
        left = round((runtime - 0.5) * sr)
        while left > 0:
            f.write(rng.normal(0, 0.05, (min(left, 10 * sr), 2)).astype(np.float32))
            left -= 10 * sr
        f.write(np.zeros((sr // 2, 2), np.float32))
    ctx.stage = "graphics"
    for k in range(max(1, int(minutes))):
        at = 20.0 + 60 * k
        if at + 5 < runtime:
            overlays.register(ctx, f"card{k}", "graphic", at, at + 5, (0.1, 0.7, 0.3, 0.2), work / "card.mkv", 0)
    ctx.stage = "render"
    return ctx


def tree_mb(root: int) -> float:
    """Memory of ``root`` and all it started, shared pages counted once per program."""
    parent, rss = {}, {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            rows = dict(x.split(":", 1) for x in (d / "status").read_text().splitlines() if ":" in x)
            parent[int(d.name)], rss[int(d.name)] = int(rows["PPid"]), int(rows.get("VmRSS", "0").split()[0]) / 1000
        except (OSError, KeyError, ValueError, IndexError):
            continue

    def ours(pid: int) -> bool:
        while pid > 1:
            if pid == root:
                return True
            pid = parent.get(pid, 0)
        return False

    return sum(mb for pid, mb in rss.items() if ours(pid))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", type=Path, required=True, help="folder for the made project (kept)")
    ap.add_argument("--minutes", type=float, default=120)
    ap.add_argument("--size", default="320x180", help="the recording")
    ap.add_argument("--out-size", help="the finished video (default: as the recording)")
    ap.add_argument("--pieces", type=int, default=1200)
    ap.add_argument("--threads", type=int, default=0, help="hardware.threads (0: as the profile)")
    ap.add_argument("--frames", action="store_true", help="also a checksum of the finished pictures")
    a = ap.parse_args()
    import rushes
    from rushes.compute import available_cores
    from rushes.stages.render import render

    make(a.work, a.minutes, a.size, a.pieces)
    ctx = project(a.work, a.minutes, a.size, a.out_size or a.size, a.pieces, a.threads)
    pieces_done: list[float] = []
    peak, over = [0.0], threading.Event()

    def watch() -> None:
        while not over.wait(0.1):
            peak[0] = max(peak[0], tree_mb(os.getpid()))

    told = ctx.events.progress

    def progress(**fields: object) -> None:
        if fields.get("piece") is not None:
            pieces_done.append(time.monotonic())
        told(**fields)

    ctx.events.progress = progress
    t = threading.Thread(target=watch)
    t.start()
    t0 = time.monotonic()
    try:
        render(ctx)
    finally:
        secs = time.monotonic() - t0
        over.set()
        t.join()
    master = json.loads(ctx.o("master.json").read_text())
    row = {
        "rushes": str(Path(rushes.__file__).parent),
        "cores": available_cores(),
        "minutes": a.minutes,
        "seconds": round(secs, 1),
    }
    row |= {"pieces_seconds": round(max(pieces_done, default=t0) - t0, 1), "peak_mb": round(peak[0]), "frames": master["frames"]}
    if a.frames:
        cmd = ["ffmpeg", "-v", "error", "-i", str(ctx.o("master.mp4")), "-map", "0:v", "-f", "framemd5", "-"]
        row["pictures"] = hashlib.md5(subprocess.run(cmd, capture_output=True, check=True).stdout).hexdigest()  # noqa: S324
    print(json.dumps(row))


if __name__ == "__main__":
    main()
