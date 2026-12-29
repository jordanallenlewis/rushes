#!/usr/bin/env python3
"""Make the offline studio examples from the reviewed CC0 website films and stills.

Run from the checkout with the release masters in .look/site-plugins and their
manifest in .look/site-scenes. Needs FFmpeg with libvpx-vp9 and libwebp.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from rushes.plugin_catalogue import digest, manifest
from rushes.plugin_samples import EXAMPLES, SAMPLES

SOURCE = Path(".look/site-plugins")
BITRATE = {"cinetic": "1950k", "hyperframes": "675k", "bloodshot": "1690k"}


def encode(folder: Path, name: str) -> None:
    scale = ["-vf", "scale=960:540:flags=lanczos"]
    ffmpeg = ["ffmpeg", "-v", "error", "-y", "-i"]
    movie = [*ffmpeg, str(SOURCE / f"{name}.mp4"), "-an", *scale, "-pix_fmt", "yuv420p"]
    movie += ["-c:v", "libvpx-vp9", "-cpu-used", "2", "-threads", "4", "-tile-columns", "1", "-row-mt", "1"]
    movie += ["-b:v", BITRATE[name], "-g", "300", "-fflags", "+bitexact", "-passlogfile", str(folder / name)]
    for step in ("1", "2"):
        subprocess.run([*movie, "-pass", step, str(folder / f"{name}.webm")], check=True)
    poster = f"{name}.webp"
    subprocess.run([*ffmpeg, str(SOURCE / poster), *scale, "-quality", "88", str(folder / poster)], check=True)


def main() -> None:
    masters = json.loads((SOURCE.parent / "site-scenes/manifest.json").read_bytes())
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        renders = {}
        for name, job in EXAMPLES.items():
            spec = manifest("graphics/" + name)
            source = masters[name]
            if (source["version"], source["revision"]) != (spec.version, spec.revision):
                raise ValueError(f"Unreviewed renderer for {name}")
            files = source["output"]["files"]
            for file in (f"{name}.mp4", f"{name}.webp"):
                if digest(SOURCE / file) != files[file]["sha256"]:
                    raise ValueError(f"Unexpected master for {file}")
            encode(folder, name)
            template = spec.jobs[job]["template"]
            renders[spec.id] = {
                "version": spec.version,
                "adapter": spec.adapter,
                "revision": spec.revision,
                "template": template,
                "template_sha256": spec.templates[template],
                "poster_frame": source["output"]["poster_frame"],
                "masters": {k: v["sha256"] for k, v in files.items()},
            }
        outputs = sorted(folder.glob("*.web?"))
        if sum(p.stat().st_size for p in outputs) >= 3_000_000:
            raise ValueError("Studio examples must fit in 3 MB")
        record = {
            "licence": "CC0-1.0",
            "recipe": "scripts/plugin_samples.py",
            "renders": renders,
            "files": {p.name: digest(p) for p in outputs},
        }
        SAMPLES.mkdir(exist_ok=True)
        for path in outputs:
            (SAMPLES / path.name).write_bytes(path.read_bytes())
        (SAMPLES / "manifest.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
