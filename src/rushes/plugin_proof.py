"""Link the approved ask, the program's receipt and the overlay bytes the compositor read.

Invariants:
- A cached drawing needs its original evidence and bytes. Test: tests/test_plugin_proof.py::test_cache_requires_the_original_evidence
- A different clip or an unapproved reference fails the check. Test: tests/test_plugin_proof.py::test_changed_drawing
- Only a Bloodshot run can claim the graphics card, with a matching receipt. Test: tests/test_plugin_proof.py::test_bloodshot_backend
- An approved scene keys on the device that drew it. Test: tests/test_bloodshot.py::test_devices
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

from .contract import RushesError

if TYPE_CHECKING:
    from .pipeline import Ctx

PLACEMENT = ("box", "out0", "out1")
STAGES = {"graphics", "render", "qa"}


def _sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def overlays(items: list[dict]) -> dict:
    """Record the exact files from the compositor's inputs, independently of graphics.json."""
    return {
        item["id"]: {**{k: item[k] for k in PLACEMENT}, "clip_sha256": _sha(Path(item["clip"]))}
        for item in items
        if item.get("owner") == "graphics" and item.get("kind") == "graphic" and item.get("clip")
    }


def _clip(cue: dict) -> str:
    path = Path(cue["clip"])
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        return ""
    return _sha(path)


def receipt_problem(cue: dict, master: dict | None = None) -> str:
    """Check every managed drawing, including cards requested outside the storyboard."""
    ran = cue.get("receipt")
    if not isinstance(ran, dict) or any(
        not re.fullmatch("[a-f0-9]{64}", str(ran.get(k)))
        for k in ("request_sha256", "output_sha256", "template_sha256", "files_sha256", "clip_sha256")
    ):
        return "the plugin receipt is missing or incomplete"
    trim = cue.get("auto_trim") or {}
    layers = ran.get("id") == "graphics/bloodshot"
    if (
        ran.get("id") != cue.get("engine")
        or ran.get("version") != cue.get("version")
        or ran.get("result") != "drawn"
        or ran.get("computer") != "local"
        or ran.get("backend") != cue.get("backend", "cpu")
        or (ran.get("backend") != "cpu" and not (layers and ran.get("backend") == "gpu"))
        or not ran.get("licence")
        or ran.get("ask") != cue.get("ask", "")
        or (not trim and not cue.get("backdrop") and ran["output_sha256"] != ran["clip_sha256"])
        or any(ran.get(k) != cue[k] for k in ("f0", "f1"))
        or cue["f1"] - cue["f0"] != cue["frames"]
        or ran.get("frames") != cue["frames"] + trim.get("head_frames", 0) + trim.get("tail_frames", 0)
    ):
        return "the plugin receipt disagrees with the drawing"
    try:
        if ran["clip_sha256"] != _clip(cue):
            return "the saved drawing differs from the plugin receipt"
    except OSError:
        return "the saved drawing is missing or unreadable"
    if master is not None:
        read = (master.get("overlay_proof") or {}).get(cue["id"])
        if cue["id"] not in (master.get("overlay_ids") or []) or read != {
            **{k: cue[k] for k in PLACEMENT},
            "clip_sha256": ran["clip_sha256"],
        }:
            return "the finished video did not use this drawing at the recorded time and position"
    return ""


def choice_problem(choice: dict, summary: dict, cue: dict, master: dict | None) -> str:
    if problem := receipt_problem(cue, master):
        return problem
    ran = cue["receipt"]
    same = ("id", "version", "adapter", "licence", "computer", "files_sha256", "template_sha256", "references", "input_sha256")
    if any(ran.get(k) != choice[k] for k in same):
        return "the plugin, template or references differ from the approved choice"
    if (
        summary.get("used") != choice["id"]
        or summary.get("licence") != choice["licence"]
        or any(cue.get(k) != choice[k] for k in ("template", "kind"))
        or any(cue["params"].get(k) != v for k, v in choice["params"].items())
    ):
        return "the drawing differs from the approved plugin or its settings"
    return ""


def recordings(run: Path, *, drawn: bool) -> list[str]:
    """Which approved asks use the recording. Plan by availability, then key by what actually ran.

    A plugin that failed while ready gets a fresh attempt next time. An unavailable plugin keeps its agreed
    alternative until the approved version can run again.
    """
    path = run / "work/pins/graphics.json"
    if not path.is_file():
        return []
    pins = json.loads(path.read_bytes()).get("asks") or []
    choices = {p["key"]: p["plugin"] for p in pins if p.get("plugin")}
    if not choices:
        return []
    if drawn:
        doc = json.loads((run / "work/graphics.json").read_bytes())
        return sorted(r["ask"] for r in doc.get("plugins") or [] if r["used"] == "recording")
    from .plugin_inventory import for_choice  # noqa: PLC0415

    here = {key: for_choice(choice, run / "work") for key, choice in choices.items()}
    return sorted(
        key
        for key, choice in choices.items()
        if choice["fallback"] == "recording" and (not here[key]["ready"] or here[key]["files_sha256"] != choice["files_sha256"])
    )


def devices(ctx: Ctx, *, drawn: bool) -> dict[str, str]:
    """Per-scene choices can use a different device from the primary graphics engine."""
    path = ctx.work / "pins/graphics.json"
    if not path.is_file():
        return {}
    asks = json.loads(path.read_bytes()).get("asks") or []
    choices = {a["key"]: a["plugin"] for a in asks if (a.get("plugin") or {}).get("id") == "graphics/bloodshot"}
    if not choices:
        return {}
    if drawn:
        doc = json.loads((ctx.work / "graphics.json").read_bytes())
        return {
            cue["ask"]: ran["backend"]
            for cue in doc.get("cues") or []
            if cue.get("ask") in choices and (ran := cue.get("receipt")) and ran.get("id") == "graphics/bloodshot"
        }
    from .storyboard.plugin_draw import bind  # noqa: PLC0415

    planned = {}
    for ask, choice in choices.items():
        try:
            planned[ask] = bind(ctx, choice, probe=True).backend
        except RushesError:
            # The stage handles an unavailable version according to its approved fallback.
            continue
    return planned


def stamp(run: Path, stage: str) -> str | None:
    """Fingerprint all evidence at completion. None for ordinary runs, empty for incomplete evidence.

    A stage's usual key fingerprints inputs. A plugin hit additionally requires its original outputs, including
    the exact finished video that QA looked at. Keep this separate from the key to avoid a dependency on itself.
    """
    if stage not in STAGES:
        return None
    try:
        path = run / "work/graphics.json"
        doc = json.loads(path.read_bytes()) if path.is_file() else {}
        drawn = [c for c in doc.get("cues", []) if "receipt" in c]
        if not drawn and not doc.get("plugins"):
            return None
        if any(Path(c["clip"]).resolve().parent != (run / "work/graphics").resolve() or receipt_problem(c) for c in drawn):
            return ""
        files = [path, *(run / f"work/{d}/graphics.json" for d in ("pins", "overlays", "followed"))]
        if stage != "graphics":
            files += [run / "out/master.json", run / "out/master.mp4"]
        values = [_sha(p) if p.is_file() else None for p in files]
        if stage == "qa":
            info = json.loads((run / "out/qa.json").read_bytes())["info"]
            values.append(info.get("plugin_choices"))
        return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return ""


def intact(run: Path, stage: str, record: dict) -> bool:
    have = stamp(run, stage)
    return have != "" and have == record.get("plugin_proof")
