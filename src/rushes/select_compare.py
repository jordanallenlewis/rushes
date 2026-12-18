"""``rushes select compare <take>``: a blinded A/B pair of cut-only proxies, today's cut against the earned-value cut.

Both cuts are built from the run's own transcript and analysis (a run that has reached ``cut`` at least), each in its
own folder under ``work/compare/``, so the run itself is never touched. The two proxies get the same treatment (cut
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

from .artifacts import read_artifact
from .contract import RushesError
from .pipeline import Ctx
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
    """The two EDLs, built side by side in ``work/compare/<variant>/``."""
    from .stages.cut import build_edl  # noqa: PLC0415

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
        edls[name] = build_edl(sub)
    return edls


def render_proxy(src: str, pieces: list[dict], dst: Path, height: int) -> None:
    """A cut-only proxy: each piece encoded alone (bounded memory on any take length), then joined without re-encoding."""
    seg = dst.with_suffix("")
    seg.mkdir(parents=True, exist_ok=True)
    listing = []
    for i, p in enumerate(pieces):
        a, b = float(p["src0"]), float(p["src1"])
        f = seg / f"{i:04d}.mp4"
        fade = f"afade=t=in:d={FADE_S},afade=t=out:st={max(0.0, b - a - FADE_S):.3f}:d={FADE_S}"
        run(
            ["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", src,
             "-vf", f"scale=-2:{height},format=yuv420p", "-af", f"{fade},aresample=48000", "-c:v", "libx264",
             "-preset", "veryfast", "-crf", "28", "-r", "30", "-c:a", "aac", "-b:a", "128k", "-ac", "2", str(f)]
        )  # fmt: skip
        listing.append(f"file '{f.name}'")
    (seg / "list.txt").write_text("\n".join(listing) + "\n")
    run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "concat", "-safe", "0", "-i", seg / "list.txt", "-c", "copy", dst])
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
    src = read_artifact(ctx.w("ingest.json"), "ingest")["main"]
    files = {}
    for label, name in zip("AB", order):
        files[label] = root / f"{label}.mp4"
        render_proxy(src, edls[name]["pieces"], files[label], height)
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
