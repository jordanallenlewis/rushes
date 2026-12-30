"""Bind a single approved scene to its local renderer. A profile or PATH lookup cannot substitute another program."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from .. import versions
from ..contract import RushesError
from ..engines.ports import BoundEngine, EngineError
from ..engines.select import select
from ..plugin_catalogue import digest
from ..plugin_render import ManagedGraphics

if TYPE_CHECKING:
    from ..pipeline import Ctx


def bind(ctx: Ctx, frozen: dict, *, probe: bool = False) -> BoundEngine:
    from .plugins import verify

    try:
        verify(frozen, ctx.work)
    except RushesError as exc:
        if exc.kind != "missing_tool":
            raise
        raise EngineError("unavailable", exc.message) from exc
    eid = frozen["id"]
    # Scope the approved grant to this selection. Do not let another program or personal copy stand in for it.
    values = ctx.profile.values | {"plugins.allow": [eid]}
    if frozen.get("job") == "3d-orbit":
        values["hardware.accel"] = "cpu"  # The orbit film uses the native CPU tracer even on a GPU-capable install.
    profile = replace(ctx.profile, values=values)
    local = replace(ctx, profile=profile, apply_take_profile=False)
    with versions.using(versions.approved(frozen)):
        bound = select("graphics", local, choice=eid, remote="off", probe=probe)
    if not isinstance(bound.engine, ManagedGraphics) or bound.engine.offer["files_sha256"] != frozen["files_sha256"]:
        raise EngineError("unavailable", "The plugin has changed since approval.")
    return bound


def proof(use: BoundEngine, cue: dict, clip: Path) -> dict:
    receipt = getattr(getattr(use, "engine", None), "receipt", None)
    if not receipt:
        return {}
    frozen = cue.get("plugin") or {}
    return {
        "receipt": {
            **receipt,
            "clip_sha256": digest(clip),
            "f0": cue["f0"],
            "f1": cue["f1"],
            "ask": cue.get("ask", ""),
            "references": frozen.get("references", []),
            **({"input_sha256": frozen["input_sha256"]} if "input_sha256" in frozen else {}),
        }
    }


def results(doc: dict, asks: list[dict]) -> list[str]:
    """Record the actual choice, including a decision to stop. Never imply a recording was agreed to when it wasn't."""
    stopped = []
    for ask in asks:
        if not (choice := ask.get("plugin")):
            continue
        key = ask["key"]
        cue = next((c for c in doc["cues"] if c.get("ask") == key), {})
        receipt = cue.get("receipt") or {}
        skipped = next((s for s in doc["skipped"] if s.get("ask") == key), {})
        why = ""
        used = receipt.get("id", "")
        if not used:
            why = skipped.get("reason") or doc.get("reason") or "The plugin could not draw this card."
            if not skipped:
                skipped = {"ask": key, "kind": ask["kind"], "reason": why}
                doc["skipped"].append(skipped)
            if choice["fallback"] == "recording":
                skipped["fallback"] = used = "recording"
            else:
                stopped.append(why)
        doc.setdefault("plugins", []).append(
            {
                "ask": key,
                "suggested": choice["id"],
                "used": used,
                "why": why,
                "reason": choice["reason"],
                "licence": receipt.get("licence", ""),
                "ready": skipped.get("unavailable") is not True,
                "references": choice.get("references", []),
            }
        )
    return stopped


@versions.job()
def still(choice: dict, work: Path) -> bytes:
    """Draw a small local preview. Only the reviewed template and approved data can reach the runner."""
    import subprocess
    from tempfile import TemporaryDirectory

    from ..engines.graphics import GraphicsReq
    from ..engines.ports import EngineCtx
    from ..templates import resolve
    from .plugins import verify

    verify(choice, work)
    with versions.using(versions.approved(choice)):
        engine = ManagedGraphics(choice["id"])
    if engine.offer["files_sha256"] != choice["files_sha256"]:
        raise RushesError("missing_tool", "The plugin has changed. Review the suggestion again.")
    if choice["id"] == "graphics/bloodshot":
        # A low frame rate keeps the CPU trace for a still small.
        req = GraphicsReq(resolve(choice["template"]), choice["params"], choice["duration"], 6, 288, 162)
    elif choice["template"] in ("title-card/waves", "phrase-card/night"):
        req = GraphicsReq(resolve(choice["template"]), choice["params"], choice["duration"], 24, 576, 324)
    else:
        params = {**choice["params"], "scale": 0.5}
        height = 106 if choice["kind"] == "phrase-card" else 210
        req = GraphicsReq(resolve(choice["template"]), params, choice["duration"], 24, 576, height)
    with TemporaryDirectory() as folder:
        result = engine.run(req, EngineCtx("cpu", Path(folder), {}, lambda _line: None))
        return subprocess.check_output(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-ss",
                str(req.duration * 0.65),
                "-i",
                str(result.clip),
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgba",
                "-f",
                "image2pipe",
                "-vcodec",
                "png",
                "-",
            ],
            timeout=15,
        )
