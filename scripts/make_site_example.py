#!/usr/bin/env python3
"""Refresh the website's example from one run's output folder: one command, then commit site/assets/example/.

    python3 scripts/make_site_example.py <run>/ --before raw-trim.mp4 --youtube https://www.youtube.com/watch?v=...

<run> is the folder `rushes run` wrote (it holds out/ and work/). The script copies and resizes the finished video, the
thumbnails (large and feed size, in the order Rushes ranked them), the captions, the vertical shorts and the
title variants, description and gate results into site/assets/example/, and writes example.json, which the page reads.
Nothing is copied from anywhere else, and only file names (never paths) are written to the JSON.
"""
from __future__ import annotations

import argparse, json, shutil, subprocess, sys
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site" / "assets" / "example"


def ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def video(src: Path, dst: Path, height: int, crf: int = 28) -> None:
    ff("-i", str(src), "-vf", f"scale=-2:{height}", "-c:v", "libx264", "-crf", str(crf), "-preset", "slow", "-c:a", "aac",
       "-b:a", "96k", "-movflags", "+faststart", "-map_metadata", "-1", str(dst))


def poster(src: Path, dst: Path, at: float, width: int) -> None:
    ff("-ss", str(at), "-i", str(src), "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", str(dst))


def image(src: Path, dst: Path, width: int, q: int = 3) -> None:
    ff("-i", str(src), "-vf", f"scale='min({width},iw)':-2", "-q:v", str(q), str(dst))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", help="the run folder (contains out/ and work/)")
    ap.add_argument("--before", help="the raw take (trimmed to the moment the edit covers) for the before/after")
    ap.add_argument("--youtube", default="", help="URL of the unlisted upload of the finished video")
    ap.add_argument("--clip", default="", help="one-line description of the footage, shown under the video")
    ap.add_argument("--credit", default="", help="credit line, shown on the page (default: none)")
    ap.add_argument("--max-thumbs", type=int, default=3)
    ap.add_argument("--out", default=str(SITE))
    a = ap.parse_args()
    run = Path(a.run); out = run / "out"; work = run / "work"; dst = Path(a.out)
    if not (out / "master.mp4").exists():
        sys.exit(f"{out}/master.mp4 not found: pass the run folder (the one that holds out/ and work/)")
    qa = json.loads((out / "qa.json").read_text())
    gates = qa.get("gates", {})
    if dst.exists():
        shutil.rmtree(dst)
    (dst / "thumbs").mkdir(parents=True); (dst / "shorts").mkdir()
    ex: dict = {"schema": "rushes.site-example/1", "clip": a.clip, "credit": a.credit, "youtube": a.youtube}

    video(out / "master.mp4", dst / "after.mp4", 720)
    poster(dst / "after.mp4", dst / "after.jpg", 6, 960)
    ex["after"] = {"video": "after.mp4", "poster": "after.jpg"}
    master = json.loads((out / "master.json").read_text())
    ex["after"]["seconds"] = round(master.get("runtime", 0), 1)
    if a.before:
        video(Path(a.before), dst / "before.mp4", 720)
        poster(dst / "before.mp4", dst / "before.jpg", 6, 960)
        ex["before"] = {"video": "before.mp4", "poster": "before.jpg"}
        d = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", a.before],
                           capture_output=True, text=True).stdout.strip()
        ex["before"]["seconds"] = round(float(d or 0), 1)

    items = json.loads((out / "thumbnails.json").read_text())["items"]
    ranked = sorted(items, key=lambda i: -i.get("score", 0))[: a.max_thumbs]
    ex["thumbnails"] = []
    for n, it in enumerate(ranked, 1):
        image(Path(it["file"]), dst / "thumbs" / f"{n}.jpg", 1280)
        feed = Path(it.get("feed") or "")
        image(feed if feed.exists() else Path(it["file"]), dst / "thumbs" / f"{n}-feed.jpg", 320, 4)
        ex["thumbnails"].append({"rank": n, "large": f"thumbs/{n}.jpg", "feed": f"thumbs/{n}-feed.jpg",
                                 "text": it.get("text", ""), "score": it.get("score"), "passed": bool(it.get("pass"))})

    titles = json.loads((work / "titles.json").read_text())["items"] if (work / "titles.json").exists() else []
    ex["titles"] = [{"title": t["title"], "score": t.get("score"), "tier": t.get("tier", ""), "why": t.get("source", "")}
                    for t in sorted(titles, key=lambda t: -(t.get("score") or 0))]
    desc = out / "description.txt"
    ex["description"] = desc.read_text().strip() if desc.exists() else ""

    ex["captions"] = {}
    for ext in ("srt", "vtt"):
        if (out / f"captions.{ext}").exists():
            shutil.copy(out / f"captions.{ext}", dst / f"captions.{ext}")
            ex["captions"][ext] = f"captions.{ext}"
    ex["captions"]["excerpt"] = ((out / "captions.srt").read_text().strip().split("\n\n")[:3] if (out / "captions.srt").exists() else [])

    ex["shorts"] = []
    sj = out / "shorts.json"
    for n, s in enumerate(json.loads(sj.read_text())["items"] if sj.exists() else [], 1):
        src = Path(s["file"])
        if not src.exists():
            continue
        video(src, dst / "shorts" / f"{n}.mp4", 960)
        poster(dst / "shorts" / f"{n}.mp4", dst / "shorts" / f"{n}.jpg", 3, 360)
        ex["shorts"].append({"video": f"shorts/{n}.mp4", "poster": f"shorts/{n}.jpg", "title": s.get("title", ""), "seconds": round(s.get("dur", 0), 1)})

    ex["gates"] = {"total": len(gates), "passed": sum(1 for v in gates.values() if v), "failed": qa.get("failed", []), "warned": qa.get("warned", [])}
    (dst / "example.json").write_text(json.dumps(ex, indent=1, ensure_ascii=False))
    size = sum(f.stat().st_size for f in dst.rglob("*") if f.is_file()) / 1e6
    print(f"wrote {dst} ({size:.1f} MB): {len(ex['thumbnails'])} thumbnails, {len(ex['titles'])} titles, {len(ex['shorts'])} shorts, "
          f"{ex['gates']['passed']}/{ex['gates']['total']} gates")
    if size > 20:
        print("warning: over 20 MB; lower --max-thumbs or trim the clip", file=sys.stderr)
    return 0


sys.exit(main())
