"""Which tool did each job in a run, and why the best one did not (out/features.json ``tools``).

Rushes has a first-choice tool for each job and a fallback that always runs, so a run never stops because an optional
tool is missing. The cost is silence: a video can be finished with the fallback while the better tool sits installed
and switched off. ``collect(outdir, cfg)`` reads the run's own artifacts for what ran, and the machine for what could
have, and returns one row per job::

    {"job", "best", "used", "status", "why", "fix"}

``status``: ``best`` (the first choice did it), ``fallback`` (something else did it), ``off`` (the profile switched
the job off), ``idle`` (the job had nothing to do). ``ready`` says whether the first choice can run on this machine:
``attention(rows)`` picks the rows a person should see, the jobs where it can run and did not, or where the profile
asks for a result the run could not make. It never fails a run.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

Cfg = Callable[[str, Any], Any]  # a profile lookup: cfg("graphics.enabled", False)
Ready = dict[str, tuple[bool, str]]  # tool -> (can run here, how to get it)


def machine(cfg: Cfg, section: Callable[[str], dict] | None = None) -> Ready:
    """Whether each first-choice tool can run on this machine, and the command or key that gets it. No network, no
    model load. ``section``: a profile's ``section(name)`` (its values are flat dotted keys, which ``cfg("generate")``
    does not gather); without it the section is looked up as one value."""
    from . import generate, models, tools  # noqa: PLC0415
    from .engines.graphics_cinetic import cinetic_status  # noqa: PLC0415
    from .generate.earshot_sfx import INSTALL as EARSHOT  # noqa: PLC0415

    cin, hf = cinetic_status(), tools.hyperframes_status()
    generators = {p["id"]: p for p in generate.provider_status(section("generate") if section else cfg("generate", {}) or {})}

    def gen(*names: str, how: str) -> tuple[bool, str]:
        return any(p["available"] for i, p in generators.items() if any(n in i for n in names)), how

    return {
        "Cinetic": (bool(cin["ok"]), str(cin["fix"])),
        "HyperFrames": (bool(hf["ok"]), tools.INSTALL_CMD),
        "earshot": gen("earshot", how=EARSHOT),
        "DeepFilterNet": (shutil.which("deep-filter") is not None, "put the deep-filter program on PATH (docs/stages/audio.md)"),
        "BiRefNet cut-out": (
            any(m["id"].startswith("birefnet") and m["status"] == "fetched" for m in models.listing()),
            "rushes models fetch birefnet-portrait",
        ),
        "a local scene model": gen("flux2", how="install the generate-local extra and fetch the model (docs/generate.md)"),
        "a video generator": gen("wangp", how="run WanGP and set generate.enabled = true (docs/how-to/wangp.md)"),
    }


def _load(outdir: Path, rel: str) -> dict:
    try:
        doc = json.loads((Path(outdir) / rel).read_text())
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _row(job: str, best: str, used: str | None, status: str, why: str = "", fix: str = "") -> dict:
    return {"job": job, "best": best, "used": used, "status": status, "why": why, "fix": fix}


ENGINE_NAMES = {"graphics/cinetic": "Cinetic", "graphics/hyperframes": "HyperFrames"}


def _graphics(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best, doc = "motion graphics", "Cinetic", _load(outdir, "work/graphics.json")
    cues = doc.get("cues") or []
    used = sorted({ENGINE_NAMES.get(str(c.get("engine") or doc.get("engine")), str(doc.get("engine"))) for c in cues})
    if not cfg("graphics.enabled", False):
        return _row(job, best, None, "off", "graphics.enabled = false", "set graphics.enabled = true")
    if not cues:
        return _row(job, best, None, "idle", str(doc.get("reason") or "no card had a place to go"))
    if best in used:
        return _row(job, best, " and ".join(used), "best")
    ok, how = ready[best]
    engine = cfg("graphics.engine", "auto")
    if ok and engine != "auto":
        return _row(job, best, used[0], "fallback", f"graphics.engine = {engine!r}", 'set graphics.engine = "auto"')
    why = "Cinetic does not draw these cards" if ok else "Cinetic is not ready on this machine"
    return _row(job, best, used[0], "fallback", why, "" if ok else how)


def _sfx(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "sound effects", "earshot"
    events = _load(outdir, "work/sfx.json").get("events") or []
    if str(cfg("sound.sfx", "off") or "off") in ("off", "none", "False"):
        return _row(job, best, None, "off", "sound.sfx is off", 'set sound.sfx = "subtle"')
    if not events:
        return _row(job, best, None, "idle", "no picture event to sound")
    if any(e.get("generated") for e in events):
        return _row(job, best, "earshot", "best")
    ok, how = ready[best]
    source = cfg("sound.sfx_source", "auto")
    if ok and source != "auto":
        return _row(job, best, "built-in sounds", "fallback", f"sound.sfx_source = {source!r}", 'set sound.sfx_source = "auto"')
    why = "earshot made no sound that fits" if ok else "earshot is not installed"
    return _row(job, best, "built-in sounds", "fallback", why, "" if ok else how)


def _denoise(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "voice clean-up", "DeepFilterNet"
    audio = _load(outdir, "work/audio.json")  # the voice chain writes ``stages``, the simple chain a list of ``steps``
    steps = [str(x) for x in audio.get("steps") or [] if str(x).startswith("denoise")]
    done = str((audio.get("stages") or {}).get("denoise") or "") or (steps[0] if steps else "")
    if "DeepFilterNet" in done:
        return _row(job, best, best, "best")
    if "afftdn" not in done:
        return _row(job, best, None, "idle", done or "the room was quiet enough")
    ok, how = ready[best]
    why = f"audio.denoise = {cfg('audio.denoise', 'auto')!r}" if ok else "DeepFilterNet is not installed"
    return _row(job, best, "ffmpeg afftdn", "fallback", why, 'set audio.denoise = "auto"' if ok else how)


def _background(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "background blur", "BiRefNet cut-out"
    if not cfg("bokeh.enabled", False):
        return _row(job, best, None, "off", "bokeh.enabled = false", "set bokeh.enabled = true and matte.enabled = true")
    if not cfg("matte.enabled", False):
        why = "bokeh.enabled is true, but the cut-out it needs is off (matte.enabled = false)"
        return _row(job, best, None, "fallback" if ready[best][0] else "off", why, "set matte.enabled = true")
    bokeh, matte = _load(outdir, "work/bokeh.json"), _load(outdir, "work/matte.json")
    if any(not p.get("skipped") for p in (bokeh.get("pieces") or {}).values()):
        return _row(job, best, str(matte.get("engine") or best), "best")
    return _row(job, best, None, "idle", str(bokeh.get("reason") or "no shot needed it"))


def _broll(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "generated B-roll", "a video generator"
    asked = [n for n, i in (cfg("broll.inserts", {}) or {}).items() if str((i or {}).get("generate") or "").strip()]
    if not asked:
        return _row(job, best, None, "idle", "no insert asks for a generated clip")
    made = [n for n, r in (_load(outdir, "work/ingest.json").get("broll") or {}).items() if (r or {}).get("generated")]
    if made:
        return _row(job, best, best, "best")
    why = f"{len(asked)} insert(s) ask for a generated clip and got none"
    return _row(job, best, None, "fallback", why, ready[best][1])


def _thumbnails(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best, doc = "thumbnails", "a local scene model", _load(outdir, "out/thumbnails.json")
    staged = doc.get("staged") or {}
    if not doc.get("items"):
        return _row(job, best, None, "idle", "no thumbnails in this run")
    if staged.get("used"):
        return _row(job, best, "staged scenes", "best")
    ok, how = ready[best]
    return _row(
        job,
        best,
        "frames from the video",
        "fallback",
        str(staged.get("reason") or "staged scenes did not run"),
        "" if ok else how,
    )


JOBS = (_graphics, _sfx, _denoise, _background, _broll, _thumbnails)


def collect(outdir: Path, cfg: Cfg, ready: Ready | None = None, section: Callable[[str], dict] | None = None) -> list[dict]:
    """One row per job, in a fixed order. ``ready``: what this machine can run (default: ask it, with ``section``)."""
    have = machine(cfg, section) if ready is None else ready
    rows = []
    for job in JOBS:
        row = job(Path(outdir), cfg, have)
        rows.append({**row, "ready": have.get(row["best"], (True, ""))[0]})
    return rows


def attention(rows: list[dict]) -> list[dict]:
    """The rows a person should see: the first choice was ready and something else did the job, or the profile asked for
    a result nothing could make."""
    return [r for r in rows if r["status"] == "fallback" and (r["ready"] or r["used"] is None)]


def line(row: dict) -> str:
    """One row in words, for the log."""
    did = {"best": row["used"], "fallback": row["used"] or "not done", "off": "off", "idle": "nothing to do"}[row["status"]]
    why = f" ({row['why']})" if row["why"] else ""
    return f"{row['job']}: {did}{why}" + (f"; {row['fix']}" if row["status"] == "fallback" and row["fix"] else "")
