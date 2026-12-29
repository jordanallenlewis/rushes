#!/usr/bin/env python3
"""Regenerate the offline comparisons from both tested installs. Run after installing in Settings → Plugins.

Run with `python scripts/plugin_samples.py` in a source checkout. Requires FFmpeg with libvpx-vp9 and libopus.
Review the six outputs and their hashes together before shipping a new version.
"""

from __future__ import annotations

import json
import math
import subprocess
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from rushes.plugin_catalogue import digest, template_digest
from rushes.plugin_install import use
from rushes.plugin_inventory import status
from rushes.plugin_render import sample
from rushes.plugin_samples import DURATION, FPS, SAMPLES, START, request

W, H = 480, 270
TAKE = Path(__file__).resolve().parents[1] / "examples" / "sample-take" / "take.mp4"
POSTER = 1.8


def dusk(frame: int) -> bytes:
    """A drifting landscape, drawn here under CC0. One full period per loop."""
    t = math.tau * frame / (FPS * DURATION)
    y, x = np.ogrid[:H, :W]
    sky = (y / H) ** 1.55
    rgb = [14, 24, 57] + sky[..., None] * np.array([139, 78, 108])
    radius = np.hypot(x - 379, y - 57 - 3 * math.cos(t))
    rgb = rgb + np.exp(-radius[..., None] / 51) * [95, 42, 15]
    sun = (22.5 - radius).clip(0, 1)[..., None]
    rgb += sun * ([255, 213, 139] - rgb)
    for layer, color in enumerate(([159, 117, 170], [96, 77, 145], [51, 50, 102], [24, 28, 66])):
        u = x / W + (layer + 1) * 0.008 * math.sin(t)
        ridge = 182 + 22 * layer + 20 * np.sin(7 * u + layer * 2) + 8 * np.cos(13 * u + layer)
        depth = y - ridge
        tint = np.exp(-depth.clip(0) / 26)[..., None] * [24, 15, 9]
        rgb += depth.clip(0, 1)[..., None] * (color + tint - rgb)
    return rgb.astype(np.uint8).tobytes()


def encode(folder: Path, name: str, background: Path, clip: Path | None = None) -> None:
    """Keep the picture, sound, framing and poster time identical for both sides of each comparison."""
    video, poster = folder / f"{name}.webm", folder / f"{name}.webp"
    cmd = ["ffmpeg", "-v", "error", "-filter_complex_threads", "1"]
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", str(background)]
    cmd += ["-ss", str(START), "-t", str(DURATION), "-i", str(TAKE)]
    if clip:
        cmd += [
            "-i",
            str(clip),
            "-filter_complex",
            "[0:v][2:v]overlay=(W-w)/2:(H-h)/2:format=rgb:alpha=straight[v]",
            "-map",
            "[v]",
        ]
    else:
        cmd += ["-map", "0:v"]
    cmd += ["-map", "1:a:0", "-c:a", "libopus", "-b:a", "32k", "-ac", "1", "-c:v", "libvpx-vp9", "-crf", "23"]
    cmd += ["-b:v", "0", "-threads", "2", "-pix_fmt", "yuv420p", "-fflags", "+bitexact", str(video)]
    subprocess.run(cmd, check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-ss", str(POSTER), "-i", str(video), "-frames:v", "1", str(poster)], check=True)


def main() -> None:
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        background = folder / "dusk.rgb"
        with background.open("wb") as stream:
            for frame in range(round(FPS * DURATION)):
                stream.write(dusk(frame))
        encode(folder, "before", background)
        renders = {}
        for name in ("cinetic", "hyperframes"):
            eid = f"graphics/{name}"
            with use(eid):
                info = status(eid)
                if not info["ready"]:
                    raise RuntimeError(f"{eid} needs a verified install. {info['reason']}")
                req = request(eid)
                scratch = folder / name
                scratch.mkdir()
                clip = sample(eid, req, scratch)
            encode(folder, name, background, clip)
            renders[eid] = {
                "version": info["version"],
                "adapter": info["adapter"],
                "revision": info["revision"],
                "template_sha256": template_digest(req.template),
                "request": {**asdict(req), "template": f"{req.template.parent.name}/{req.template.name}"},
                "clip_sha256": digest(clip),
            }
        outputs = sorted(folder.glob("*.web*"))
        manifest = {
            "licence": "CC0-1.0",
            "recipe": "scripts/plugin_samples.py",
            "take_sha256": digest(TAKE),
            "audio_start_s": START,
            "poster_s": POSTER,
            "renders": renders,
            "files": {p.name: digest(p) for p in outputs},
        }
        SAMPLES.mkdir(exist_ok=True)
        for path in outputs:
            (SAMPLES / path.name).write_bytes(path.read_bytes())
        (SAMPLES / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
