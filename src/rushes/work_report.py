"""Presentation only. The execution graph and cache still include pass-through stages."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .artifacts import chosen_shorts, read_artifact
from .contract import RushesError

if TYPE_CHECKING:
    from .pipeline import Ctx


def work_report(ctx: Ctx, names: list[str]) -> dict:
    off = {}
    skip = ctx.p("stages.skip") or []
    switches = {"chapterstrip": "chapters.strip", "sfx": "sound.sfx"}
    if "spokentype" in names and (ctx.p("graphics.type") or {}).get("where", "off") == "off":
        off["spokentype"] = "Turned off in this style"
    for name in names:
        if name in skip:
            off[name] = "Skipped for this edit"
        elif name == "shorts" and chosen_shorts(ctx.take):
            continue  # somebody chose them, whatever the style makes by itself
        elif (
            ctx.p(f"{name}.enabled", True) is False
            or ctx.p(switches.get(name, f"{name}.mode")) in (False, "off", "none")
            or ctx.p(f"{name}.style") in ("off", "none")
            or ctx.p(f"{name}.engine") in ("off", "none")
            or ctx.p(f"{name}.count") == 0
        ):
            off[name] = "Turned off in this style"
    if "bokeh" in names and ("matte" in skip or ctx.p("matte.enabled") is False):
        off.setdefault("bokeh", "Background separation is off")
    if "broll" in names and not ctx.p("broll.inserts"):
        off.setdefault("broll", "No extra footage selected")
    if "chapterstrip" in names and ctx.p("render.height", 0) > ctx.p("render.width", 0):
        off.setdefault("chapterstrip", "Chapter labels are hidden in vertical video")
    camera_steps = {"camoverlay", "layout"}.intersection(names).difference(off)
    if ctx.p("broll.inserts"):
        camera_steps.discard("camoverlay")  # The main camera can also appear over an insert.
    if camera_steps:
        from .stages.ingest import choose_rushes, media_files  # noqa: PLC0415

        try:
            _, camera, _ = choose_rushes(ctx, media_files(ctx.take))
            if camera is None:
                for step in camera_steps:
                    off[step] = "No second camera"
        except (OSError, RushesError):
            pass  # Let ingest diagnose an unusable take.
    if "transcribe" in names and ctx.p("transcribe.engine") == "auto":
        from .stages.transcribe import asr_engine  # noqa: PLC0415

        if asr_engine(ctx) == "none":
            off.setdefault("transcribe", "No transcript or speech recogniser available")
    cut = ctx.p("cut.engine", "words")
    if "transcribe" in off or ctx.p("transcribe.engine") == "none":
        for name in ("retakes", "captions"):
            if name in names:
                off.setdefault(name, "No transcript requested")
        if cut == "words":
            cut = "silence"
    return {"unneeded": off, "cut_mode": cut}


def nothing_to_do(ctx: Ctx, name: str) -> dict[str, str]:
    """Read the stage's own result, including on cache hits."""
    if name not in ("skin", "matte", "transcribe", "broll", "camoverlay", "chapterstrip", "scenes"):
        return {}
    try:
        if name == "chapterstrip":
            labels = read_artifact(ctx.w("overlays/chapterstrip.json"), "overlays")
            return {} if labels.get("overlays") else {name: "No chapter labels to show"}
        doc = read_artifact(ctx.w(f"{name}.json"), name)
        if name in ("skin", "matte"):
            pieces = doc.get("pieces", {})
            if pieces and all(p.get("skipped") for p in pieces.values()):
                return {
                    name: "No face found" if all("face" in p["skipped"] for p in pieces.values()) else "No suitable shots found"
                }
            if "no presenter" in (doc.get("reason") or ""):
                return {name: "No presenter found"}
        elif name == "broll" and not doc.get("spans"):
            return {name: "No matching inserts"}
        elif name == "scenes" and not doc.get("scenes"):
            return {name: "Nothing in the words to draw"}
        elif name == "camoverlay" and not doc.get("overlays"):
            return {name: "No camera shots to place"}
        elif name == "transcribe" and doc.get("words") == 0:
            return {n: "No words found" for n in ("transcribe", "retakes", "captions")}
    except (OSError, RushesError, TypeError, AttributeError):
        pass
    return {}
