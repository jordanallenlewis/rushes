#!/usr/bin/env python3
"""Build the README before/after loop from a finished Rushes run and its raw take.

The loop is a time-aligned split: the left side plays the raw take, the right side plays the Rushes master, at the
same moment of speech (the run's EDL maps each output frame to its source frame). A strip under the picture draws
the whole raw take with the kept pieces solid and the removed time dim, and a playhead that jumps over every cut.

  python scripts/make_readme_demo.py RUN_DIR RAW_VIDEO OUT_DIR --font Inter-Variable.ttf [--start 0 --length 24]

Writes OUT_DIR/before-after.mp4 (H.264, faststart, silent), OUT_DIR/before-after.webp (animated) and
OUT_DIR/poster.png. Only run it on footage you may redistribute (the README uses public-domain NASA footage).
The font is any variable Inter build (OFL-1.1), e.g. ui/node_modules/@fontsource-variable/inter/files/
inter-latin-wght-normal.woff2 after `npm ci` in ui/.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H = 1280, 720  # picture size of the MP4; the WebP is scaled from the same frames
STRIP = 64  # timeline strip under the picture
FADE_S = 0.5  # fade through black at the loop point
BG = (10, 10, 10)


def ffmpeg_frames(args: list[str], w: int, h: int):
    """Yield RGB frames from an ffmpeg command that writes rawvideo rgb24 to stdout."""
    cmd = ["ffmpeg", "-v", "error", *args, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    assert p.stdout is not None
    size, done = w * h * 3, False
    try:
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                done = True
                break
            yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    finally:
        if not done:  # the consumer stopped early: stop the decoder quietly
            p.kill()
        p.stdout.close()
        rc = p.wait()
    if done and rc != 0:
        sys.exit(f"ffmpeg failed: {' '.join(cmd)}")


def window_pieces(pieces: list[dict], t0: float, t1: float) -> list[tuple[float, float, float, float]]:
    """EDL pieces clipped to output [t0, t1): (src0, src1, out0, out1)."""
    out = []
    for p in pieces:
        a, b = max(p["out0"], t0), min(p["out1"], t1)
        if b - a > 1e-3:
            out.append((p["src0"] + a - p["out0"], p["src0"] + b - p["out0"], a, b))
    return out


def src_time(pieces: list[dict], t: float) -> float:
    for p in pieces:
        if p["out0"] <= t < p["out1"]:
            return p["src0"] + t - p["out0"]
    return pieces[-1]["src1"]


def ease(x: float) -> float:
    return 0.5 - 0.5 * np.cos(np.pi * x)


# One wipe cycle, as (seconds, raw share of the width at the end): the finished video first, a wipe to a half split,
# on to the full raw take, and back. Times scale to length / 3 so a loop holds three cycles.
CYCLE = [(3.0, 0.0), (0.7, 0.5), (1.0, 0.5), (0.7, 1.0), (1.6, 1.0), (1.0, 0.0)]


def divider(t: float, length: float) -> float:
    """Raw share of the width (0 = all Rushes, 1 = all raw) at loop time t."""
    k = (length / 3) / sum(d for d, _ in CYCLE)
    t = t % (length / 3)
    prev = 0.0
    for d, target in CYCLE:
        d *= k
        if t < d:
            return prev + (target - prev) * ease(t / d)
        t -= d
        prev = target
    return prev


class Painter:
    def __init__(self, font: Path, raw_len: float, pieces: list[dict], cut_len: float):
        self.f_label = ImageFont.truetype(str(font), 26)
        self.f_label.set_variation_by_axes([600])
        self.f_small = ImageFont.truetype(str(font), 21)
        self.f_small.set_variation_by_axes([500])
        self.raw_len, self.pieces, self.cut_len = raw_len, pieces, cut_len

    def pill(
        self, d: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, anchor_right: bool = False, alpha: float = 1.0
    ) -> None:
        x, y = xy
        tw = d.textlength(text, font=self.f_label)
        pad_x, h = 18, 46
        x0 = x - tw - 2 * pad_x if anchor_right else x
        d.rounded_rectangle((x0, y, x0 + tw + 2 * pad_x, y + h), radius=h // 2, fill=(0, 0, 0, int(170 * alpha)))
        d.text((x0 + pad_x, y + h / 2), text, font=self.f_label, fill=(255, 255, 255, int(255 * alpha)), anchor="lm")

    def frame(self, raw: np.ndarray, cut: np.ndarray, t_out: float, t_rel: float, length: float) -> Image.Image:
        split = int(round(W * divider(t_rel, length)))
        pic = np.concatenate([raw[:, :split], cut[:, split:]], axis=1)
        img = Image.new("RGB", (W, H + STRIP), BG)
        img.paste(Image.fromarray(pic), (0, 0))
        ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        # divider with a small handle
        share = split / W
        if 0 < split < W:
            d.rectangle((split - 1, 0, split + 1, H), fill=(255, 255, 255, 235))
            d.ellipse((split - 9, H // 2 - 9, split + 9, H // 2 + 9), fill=(255, 255, 255, 255))
        self.pill(d, (24, 24), "Raw take", alpha=min(1.0, share / 0.25))
        self.pill(d, (W - 24, 24), "Rushes", anchor_right=True, alpha=min(1.0, (1 - share) / 0.25))
        # timeline strip: whole raw take, kept pieces solid, removed time dim, playhead at the source time
        x0, x1, y = 24, W - 24, H + 22
        bar = 8
        sx = lambda s: x0 + (x1 - x0) * s / self.raw_len
        d.rounded_rectangle((x0, y, x1, y + bar), radius=bar // 2, fill=(255, 255, 255, 46))
        for p in self.pieces:
            d.rectangle((sx(p["src0"]), y, sx(p["src1"]), y + bar), fill=(255, 255, 255, 215))
        px = sx(src_time(self.pieces, t_out))
        d.rounded_rectangle((px - 2, y - 7, px + 2, y + bar + 7), radius=2, fill=(255, 255, 255, 255))
        cap_y = y + bar + 18
        d.text((x0, cap_y), f"Raw take  {self.raw_len:.0f} s", font=self.f_small, fill=(255, 255, 255, 150), anchor="lm")
        n_cuts = len(self.pieces) - 1
        d.text(
            (x1, cap_y),
            f"{n_cuts} cuts  ·  {self.cut_len:.0f} s finished",
            font=self.f_small,
            fill=(255, 255, 255, 150),
            anchor="rm",
        )
        img = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
        fade = min(1.0, t_rel / FADE_S, (length - t_rel) / FADE_S)
        if fade < 1.0:
            img = Image.blend(Image.new("RGB", img.size, BG), img, ease(max(fade, 0.0)))
        return img


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", type=Path, help="finished run folder (work/edl.json, out/master.mp4, out/qa.json)")
    ap.add_argument("raw", type=Path, help="the raw take the run was cut from (the EDL source)")
    ap.add_argument("out", type=Path)
    ap.add_argument("--font", type=Path, required=True, help="variable Inter font file (OFL-1.1)")
    ap.add_argument("--start", type=float, default=0.0, help="window start in the finished video, seconds")
    ap.add_argument("--length", type=float, default=24.0, help="loop length, seconds (20-30)")
    ap.add_argument("--poster-at", type=float, default=None, help="poster time inside the window (default: the first half split)")
    ap.add_argument("--webp-width", type=int, default=800)
    ap.add_argument("--webp-fps", type=int, default=12)
    ap.add_argument("--allow-failed-qa", action="store_true", help="draft assets from a run whose QA failed")
    a = ap.parse_args()

    qa = json.loads((a.run / "out/qa.json").read_text())
    if not qa.get("pass") and not a.allow_failed_qa:
        sys.exit(f"QA failed for {a.run} ({', '.join(qa.get('failed', []))}); re-render, or --allow-failed-qa for a draft")
    edl = json.loads((a.run / "work/edl.json").read_text())
    pieces, fps = edl["pieces"], edl["out_fps"]
    raw_len, cut_len = float(edl["source_duration"]), float(edl["runtime"])
    t0, t1 = a.start, min(a.start + a.length, cut_len)
    length = t1 - t0
    win = window_pieces(pieces, t0, t1)

    scale = f"scale={W}:{H}:flags=lanczos,format=rgb24"
    chains = [f"[0:v]trim={s0:.4f}:{s1:.4f},setpts=PTS-STARTPTS,fps={fps}[p{i}]" for i, (s0, s1, _, _) in enumerate(win)]
    graph = ";".join(chains) + ";" + "".join(f"[p{i}]" for i in range(len(win))) + f"concat=n={len(win)}:v=1:a=0,{scale}[v]"
    raw_frames = ffmpeg_frames(["-i", str(a.raw), "-filter_complex", graph, "-map", "[v]"], W, H)
    cut_frames = ffmpeg_frames(
        ["-ss", f"{t0:.4f}", "-i", str(a.run / "out/master.mp4"), "-t", f"{length:.4f}", "-vf", f"fps={fps},{scale}", "-an"], W, H
    )

    a.out.mkdir(parents=True, exist_ok=True)
    mp4, webp, poster = a.out / "before-after.mp4", a.out / "before-after.webp", a.out / "poster.png"
    painter = Painter(a.font, raw_len, pieces, cut_len)
    # default poster: the middle of the first half split, where both sides show
    k = (length / 3) / sum(d for d, _ in CYCLE)
    poster_at = a.poster_at if a.poster_at is not None else k * (CYCLE[0][0] + CYCLE[1][0] + CYCLE[2][0] / 2)
    enc = subprocess.Popen(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{W}x{H + STRIP}",
            "-r",
            f"{fps}",
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-preset",
            "slow",
            "-crf",
            "24",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-tune",
            "film",
            str(mp4),
        ],
        stdin=subprocess.PIPE,
    )
    assert enc.stdin is not None
    n = 0
    for raw, cut in zip(raw_frames, cut_frames):
        t_rel = n / fps
        if t_rel >= length:
            break
        img = painter.frame(raw, cut, t0 + t_rel, t_rel, length)
        if abs(t_rel - poster_at) < 0.5 / fps:
            img.save(poster, optimize=True)
        enc.stdin.write(img.tobytes())
        n += 1
    enc.stdin.close()
    raw_frames.close()
    cut_frames.close()
    if enc.wait() != 0:
        sys.exit("x264 encode failed")
    hh = round(a.webp_width * (H + STRIP) / W / 2) * 2
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(mp4),
            "-vf",
            f"fps={a.webp_fps},scale={a.webp_width}:{hh}:flags=lanczos",
            "-c:v",
            "libwebp_anim",
            "-lossless",
            "0",
            "-quality",
            "70",
            "-compression_level",
            "6",
            "-loop",
            "0",
            str(webp),
        ],
        check=True,
    )
    print(
        json.dumps(
            {
                "frames": n,
                "seconds": round(n / fps, 2),
                "window": [round(t0, 3), round(t1, 3)],
                "raw_s": round(raw_len, 2),
                "finished_s": round(cut_len, 2),
                "cuts": len(pieces) - 1,
                "files": {p.name: p.stat().st_size for p in (mp4, webp, poster)},
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
