"""``rushes select compare <take>``: a blinded A/B pair of cut-only proxies, today's cut against the earned-value cut.

Both cuts are built from the run's own transcript and analysis (a run that has reached ``cut`` at least), each in its
own folder under ``work/compare/``, so the run itself is never touched. Each goes through the scan stage like the
master (``rushes.safe_output``): its scan drops apply and its redaction boxes are blurred in its proxy. The two proxies get the same treatment (cut
only, no graphics, a 10 ms audio fade at every join, the same size and encoder) and are named A and B in a random
order; which is which is written only to ``key.json``, to be opened after the choice.
"""

from __future__ import annotations

import os
import random
import secrets
import shutil
from dataclasses import replace
from pathlib import Path

from . import hdr
from .artifacts import read_artifact
from .contract import RushesError
from .pipeline import Ctx
from .source_tags import DROP
from .util import jsave, log, now, run

INPUTS = (
    "ingest.json", "words.json", "sentences.json", "flags.json", "plan.json", "analysis.json", "transcribe.json",
    "voice.wav", "qa-heal.json", "salience.json", "scan.json",
)  # fmt: skip
VARIANTS = {"baseline": "off", "selector": "earned-value"}
FADE_S = 0.01


def _seed(ctx: Ctx, sub: Ctx) -> None:
    for name in INPUTS:
        src = ctx.w(name)
        if src.exists():
            try:
                os.link(src, sub.w(name))
            except OSError:
                shutil.copy2(src, sub.w(name))


def build_cuts(ctx: Ctx) -> dict[str, dict]:
    """The two EDLs, built side by side in ``work/compare/<variant>/`` and scanned like the master's; each carries
    its redaction boxes under ``redact``."""
    from .safe_output import safe_edl  # noqa: PLC0415

    missing = [n for n in ("ingest.json", "words.json", "sentences.json") if not ctx.w(n).exists()]
    if missing:
        raise RushesError(
            "usage",
            f"{ctx.outdir} has no {', '.join(missing)}: nothing to compare yet",
            fix=f"run the take up to the cut first: rushes run {ctx.take} --to cut",
        )
    root = ctx.w("compare")
    shutil.rmtree(root, ignore_errors=True)
    edls = {}
    for name, value in VARIANTS.items():
        sub = Ctx(take=ctx.take, outdir=root / name, profile=ctx.profile)
        values = {**sub.profile.values, "cut.selector": value, "render.export_timeline": False}
        sub.profile = replace(sub.profile, values=values)
        _seed(ctx, sub)
        edl, boxes = safe_edl(sub, f"the {name} cut")
        edls[name] = {**edl, "redact": boxes}
    return edls


def render_proxy(ingest: dict, voice: Path, edl: dict, dst: Path, height: int, boxes: list[dict] | None = None) -> None:
    """A cut-only proxy: each piece encoded alone (bounded memory on any take length), then joined without
    re-encoding. ``boxes`` (the cut's redaction) are blurred on the source picture before the scale, as in the master."""
    from .redact import frame_size  # noqa: PLC0415
    from .safe_output import blur_lines  # noqa: PLC0415
    from .timeline import from_dicts, heard_in, video_offset_s  # noqa: PLC0415

    src = ingest["main"]
    offset = video_offset_s(ingest, "main")
    fps = float(edl.get("out_fps") or edl.get("fps") or 30.0)
    sw, sh = frame_size(src) if boxes else (0, 0)
    seg = dst.with_suffix("")
    seg.mkdir(parents=True, exist_ok=True)
    listing = []
    pieces = from_dicts(edl["pieces"], fps)
    for i, p in enumerate(pieces):
        a, b = p.src0, p.src1
        sound = heard_in(pieces, i)  # at a split join its first or last frames carry the sound of its neighbour
        start = max(0.0, a + offset)
        f = seg / f"{i:04d}.mp4"
        fades = [f"afade=t=in:d={FADE_S}"] if not p.sound0 else []  # a sound that runs on over the join is not faded there
        fades += [f"afade=t=out:st={max(0.0, b - a - FADE_S):.3f}:d={FADE_S}"] if not p.sound1 else []
        fade = ",".join([*fades, "aresample=48000"])
        blur = blur_lines(boxes or [], p, sw, sh, fps, "0:v", "bl")
        video = [*blur, f"[{'bl' if blur else '0:v'}]scale=-2:{height}{hdr.then(src)},format=yuv420p[v]"]
        audio = ["-map", "1:a:0", "-af", fade]
        if len(sound) > 1:
            parts = "".join(f"[{n}:a:0]" for n in range(1, len(sound) + 1))
            video.append(f"{parts}concat=n={len(sound)}:v=0:a=1,{fade}[a]")
            audio = ["-map", "[a]"]
        voices = [x for s0, s1 in sound for x in ("-ss", f"{s0:.6f}", "-to", f"{s1:.6f}", "-i", voice)]
        run(
            ["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{start:.6f}", "-to", f"{start + b - a:.6f}", "-i", src,
             *voices, "-filter_complex", ";".join(video), "-map", "[v]", *audio,
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-r", "30", "-c:a", "aac", "-b:a", "128k",
             "-ac", "2", *DROP, str(f)]
        )  # fmt: skip
        listing.append(f"file '{f.name}'")
    (seg / "list.txt").write_text("\n".join(listing) + "\n", encoding="utf-8")
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            seg / "list.txt",
            "-c",
            "copy",
            *DROP,
            dst,
        ]
    )
    shutil.rmtree(seg)


def compare(ctx: Ctx, height: int = 360, rng: random.Random | None = None) -> dict:
    """Write ``work/compare/A.mp4``, ``B.mp4`` and ``key.json``. Returns the paths (never which is which)."""
    edls = build_cuts(ctx)
    root = ctx.w("compare")
    base, sel = edls["baseline"], edls["selector"]
    if base["kept_sentences"] == sel["kept_sentences"]:
        log("select compare: the selector keeps the same sentences as today's cut; nothing to compare")
        return {"identical": True, "kept_sentences": base["kept_sentences"]}
    order = list(VARIANTS)
    (rng or secrets.SystemRandom()).shuffle(order)
    ingest = read_artifact(ctx.w("ingest.json"), "ingest")
    files = {}
    for label, name in zip("AB", order):
        files[label] = root / f"{label}.mp4"
        render_proxy(ingest, ctx.w("voice.wav"), edls[name], files[label], height, edls[name]["redact"])
    key = {
        "created": now(),
        "A": order[0],
        "B": order[1],
        "kept_sentences": {k: edls[k]["kept_sentences"] for k in order},
        "runtime_s": {k: round(edls[k]["runtime"], 3) for k in order},
        "selection": str(root / "selector" / "work" / "selection.json"),
    }
    jsave(root / "key.json", key)
    return {"identical": False, "A": str(files["A"]), "B": str(files["B"]), "key": str(root / "key.json")}
