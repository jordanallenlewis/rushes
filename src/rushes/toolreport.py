"""Which tool did each job in a run, and why the best one did not (out/features.json ``tools``).

The runner snapshots readiness before the first stage. QA and the final summary both use that snapshot and the
producer artifacts. A row records job, best, used, status, why, fix, ready and the version when the producer recorded
one. Status is best, fallback, off or idle (nothing to do). Explicit alternatives remain visible in the artifact.
Only unexpected fallbacks produce notices, and only those with a ready first choice fail the master check.
"""

from __future__ import annotations

import importlib.util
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
    from .util import find_deep_filter  # noqa: PLC0415

    cin, hf = cinetic_status(), tools.hyperframes_status()
    generators = {p["id"]: p for p in generate.provider_status(section("generate") if section else cfg("generate", {}) or {})}

    def gen(*names: str, how: str) -> tuple[bool, str]:
        return any(p["available"] for i, p in generators.items() if any(n in i for n in names)), how

    matte = tools.birefnet_model(cfg("hardware.accel", "auto"), cfg("matte.params.model", "auto"))
    have_ort = importlib.util.find_spec("onnxruntime") is not None
    ready = {
        "Cinetic": (bool(cin["ok"]), "rushes tools install best"),
        "HyperFrames": (bool(hf["ok"]), tools.INSTALL_CMD),
        "earshot": gen("earshot", how="rushes tools install best"),
        "DeepFilterNet": (find_deep_filter() is not None, "rushes tools install deepfilternet"),
        "BiRefNet cut-out": (
            have_ort and any(m["id"] == matte and m["status"] == "fetched" for m in models.listing()),
            f"rushes models fetch {matte}" if have_ort else "rushes tools install best",
        ),
        "a local scene model": gen("flux2", how="rushes tools install best (requires a compatible GPU, docs/generate.md)"),
        "a video generator": gen("wangp", how="run WanGP and set generate.enabled = true (docs/how-to/wangp.md)"),
    }

    if cfg("audio.chain", "voice") == "simple":
        ready["ffmpeg-normalize"] = (bool(shutil.which("ffmpeg-normalize")), "rushes tools install best")
    return ready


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
    ids = _load(outdir, "out/master.json").get("overlay_ids")
    delivered = [c for c in cues if ids is None or c.get("id") in ids]
    engines = {str(c.get("engine") or doc.get("engine")) for c in delivered}
    version = ", ".join(sorted({str(c["version"]) for c in delivered if c.get("version")})) or None
    used = sorted(ENGINE_NAMES.get(e, e) for e in engines)
    if not cfg("graphics.enabled", False):
        return _row(job, best, None, "off", "graphics.enabled = false", "set graphics.enabled = true")
    failed = [
        s["reason"]
        for s in doc.get("skipped", [])
        if s.get("cinetic_status") in ("blank", "failed", "unavailable")
        or (
            "cinetic_status" not in s
            and ("QA removed a blank cue" in s["reason"] or "QA found no non-blank frames" in s["reason"])
        )
    ]
    accepted = []
    for c in cues:
        label = c.get("id") or c.get("kind") or "card"
        if c.get("cinetic_status") == "unsupported" and c.get("engine_reason"):
            accepted.append(f"{label}: {c['engine_reason']}")
        elif ids is not None and c.get("id") not in ids:
            failed.append(f"{label} did not reach the master")
        elif (c.get("engine") or doc.get("engine")) != "graphics/cinetic":
            reason = c.get("engine_reason")
            failed.append(f"{label}: {reason or 'no Cinetic result'}")
    if not cues and not failed:
        return _row(job, best, None, "idle", str(doc.get("reason") or "no card had a place to go"))
    engine = cfg("graphics.engine", "auto")
    if engine not in ("auto", "graphics/cinetic", "cinetic"):
        return _row(
            job, best, " and ".join(used) or None, "fallback", f"graphics.engine = {engine!r}", 'set graphics.engine = "auto"'
        ) | {"version": version}
    fix = ("check the card and re-run graphics and render" if ready[best][0] else ready[best][1]) if failed else ""
    return _row(
        job,
        best,
        " and ".join(used) or None,
        "fallback" if failed else "best" if best in used else "idle",
        "; ".join(failed + accepted),
        fix,
    ) | {"version": version}


def _sfx(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "sound effects", "earshot"
    doc = _load(outdir, "work/sfx.json")
    events = doc.get("events") or []
    if str(cfg("sound.sfx", "off") or "off") in ("off", "none", "False"):
        return _row(job, best, None, "off", "sound.sfx is off", 'set sound.sfx = "subtle"')
    earshot = {"earshot", "local:earshot"}
    skipped = doc.get("skipped") or []
    failures = [e["generation_failure"] for e in events + skipped if e.get("generation_failure")]
    for e in skipped:
        if (
            e.get("asset")
            and not e.get("generation_failure")
            and not ((e.get("generated") or {}).get("provider") in earshot and e.get("reason"))
        ):
            failures.append("no recorded earshot result and placement reason")
    if not events:
        if failures:
            return _row(job, best, None, "fallback", "; ".join(failures))
        reasons = [e["reason"] for e in skipped if (e.get("generated") or {}).get("provider") in earshot and e.get("reason")]
        return _row(job, best, None, "idle", "; ".join(reasons) or "no picture event to sound")
    mix = _load(outdir, "out/master.json").get("mix", doc.get("mix"))
    if mix is not None and (mix != "work/mix_sfx.wav" or mix != doc.get("mix")):
        return _row(job, best, None, "fallback", "the effects mix did not reach the master", "re-run sfx and render")
    providers = {g["provider"]: g.get("version") for e in events if (g := e.get("generated")) and g.get("provider")}
    if providers:
        good = not failures and all((e.get("generated") or {}).get("provider") in earshot for e in events)
        return _row(
            job,
            best,
            " and ".join(sorted(providers)),
            "best" if good else "fallback",
            "" if good else "; ".join(failures) or "earshot did not deliver every sound",
        ) | {"version": ", ".join(str(v or "unknown") for v in providers.values())}
    ok, how = ready[best]
    source = cfg("sound.sfx_source", "auto")
    if ok and source not in ("auto", "local:earshot", "earshot"):
        return _row(job, best, "built-in sounds", "fallback", f"sound.sfx_source = {source!r}", 'set sound.sfx_source = "auto"')
    why = ("; ".join(failures) or "no earshot result recorded") if ok else "earshot is not installed"
    return _row(job, best, "built-in sounds", "fallback", why, "" if ok else how)


def _denoise(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "voice clean-up", "DeepFilterNet"
    if cfg("audio.denoise", "auto") == "off":
        return _row(job, best, None, "off", "audio.denoise is off")
    audio = _load(outdir, "work/audio.json")  # the voice chain writes ``stages``, the simple chain a list of ``steps``
    steps = [str(x) for x in audio.get("steps") or [] if str(x).startswith("denoise")]
    done = str((audio.get("stages") or {}).get("denoise") or "") or (steps[0] if steps else "")
    if "DeepFilterNet" in done:
        return _row(job, best, best, "best") | {"version": audio.get("denoise_version")}
    if "afftdn" not in done and cfg("audio.denoise", "auto") == "deepfilternet":
        return _row(job, best, None, "fallback", "no denoised audio was recorded")
    if "afftdn" not in done:
        return _row(job, best, None, "idle", done or "the room was quiet enough")
    ok, how = ready[best]
    why = "DeepFilterNet is not installed"
    if ok:
        why, how = "DeepFilterNet produced no usable audio", "check deep-filter and re-run audio"
        if cfg("audio.denoise", "auto") == "afftdn":
            why, how = "audio.denoise = 'afftdn'", 'set audio.denoise = "auto"'
    return _row(job, best, "ffmpeg afftdn", "fallback", why, how) | {"version": audio.get("denoise_version")}


def _loudness(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "loudness", "ffmpeg-normalize"
    audio = _load(outdir, "work/audio.json")
    step = next((s for s in audio.get("steps", []) if s.startswith("loudness:")), "")
    if not step:
        return _row(job, best, None, "fallback", "no normalized mix was recorded")
    if best in step:
        row = _row(job, best, best, "best")
    else:
        row = _row(job, best, "ffmpeg loudnorm", "fallback", "ffmpeg-normalize did not produce the mix")
    return row | {"version": audio.get("loudness_version")}


def _background(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "background blur", "BiRefNet cut-out"
    if not cfg("bokeh.enabled", False):
        return _row(job, best, None, "off", "bokeh.enabled = false", "set bokeh.enabled = true and matte.enabled = true")
    if not cfg("matte.enabled", False):
        why = "bokeh.enabled is true, but the cut-out it needs is off (matte.enabled = false)"
        return _row(job, best, None, "fallback" if ready[best][0] else "off", why, "set matte.enabled = true")
    bokeh, matte = _load(outdir, "work/bokeh.json"), _load(outdir, "work/matte.json")
    pieces = list((bokeh.get("pieces") or {}).values())
    if any(
        str(p.get("skipped")).startswith("no matte for this piece") or (not p.get("skipped") and not p.get("frames"))
        for p in pieces
    ):
        return _row(job, best, None, "fallback", "no cut-out reached the blur")
    if any(not p.get("skipped") and p.get("frames", 0) > 0 for p in pieces):
        engine = matte.get("engine")
        if engine == "matte/birefnet":
            return _row(job, best, engine, "best") | {"version": matte.get("version")}
        return _row(job, best, engine, "fallback", "no BiRefNet cut-out was used")
    return _row(job, best, None, "idle", str(bokeh.get("reason") or "no shot needed it"))


def _broll(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best = "generated B-roll", "a video generator"
    asked = [n for n, i in (cfg("broll.inserts", {}) or {}).items() if str((i or {}).get("generate") or "").strip()]
    if not asked:
        return _row(job, best, None, "idle", "no insert asks for a generated clip")
    ingested = _load(outdir, "work/ingest.json").get("broll") or {}
    asked = [n for n in asked if not (ingested.get(n) or {}).get("file") or ingested[n].get("generated")]
    if not asked:
        return _row(job, best, None, "idle", "the take supplied the requested footage")
    ids = _load(outdir, "out/master.json").get("overlay_ids")
    spans = _load(outdir, "work/broll.json").get("spans") or []
    made = {s.get("insert"): s["generated"] for s in spans if s.get("generated") and (ids is None or s.get("overlay") in ids)}
    # Before placement a partial run can report what ingest produced. A master always needs a matching span.
    if not (outdir / "out/master.json").exists() and not (outdir / "work/broll.json").exists():
        made = {n: i["generated"] for n, i in ingested.items() if i.get("generated")}
    missing = set(asked) - made.keys()
    if not missing:
        versions = sorted({made[n]["model"] for n in asked if made[n].get("model")})
        return _row(job, best, ", ".join(sorted({made[n].get("provider") or best for n in asked})), "best") | {
            "version": ", ".join(versions) or None
        }
    why = f"{len(missing)} requested generated insert(s) did not reach the master"
    return _row(job, best, None, "fallback", why, ready[best][1])


def wants_scene(cfg: Cfg) -> bool:
    return (
        cfg("generate.provider", "auto") in ("auto", "local:flux2-klein")
        and cfg("thumbnails.provider_plate", True)
        and bool(cfg("thumbnails.count", 3))
        and cfg("thumbnails.style", "auto") not in ("poster", "band")
    )


def thumbnail_row(outdir: Path, cfg: Cfg, ready: Ready) -> dict:
    job, best, doc = "thumbnails", "a local scene model", _load(outdir, "out/thumbnails.json")
    staged = doc.get("staged") or {}
    if not wants_scene(cfg):
        return _row(job, best, None, "off", "staged scenes are disabled")
    if not doc.get("items"):
        return _row(job, best, None, "idle", "no thumbnails in this run")
    if staged.get("used") and any(i.get("staged") for i in doc["items"]):
        scenes = [scene for item in doc["items"] for scene in (item.get("staged") or {}).get("scenes", {}).values()]
        names = sorted({s["provider"] for s in scenes if s.get("provider")})
        versions = sorted({s["model"] for s in scenes if s.get("model")})
        return _row(job, best, ", ".join(names) or "staged scenes", "best") | {"version": ", ".join(versions) or None}
    ok, how = ready[best]
    return _row(
        job,
        best,
        "frames from the video",
        "fallback",
        str(staged.get("reason") or "staged scenes did not run"),
        "" if ok else how,
    )


JOBS = (_graphics, _sfx, _denoise, _background, _broll, thumbnail_row)


def requests(cfg: Cfg, *, after_qa: bool = True) -> list[tuple[str, str, str]]:
    """Jobs for which the profile wants the first choice, with their stages."""
    jobs = {}
    if cfg("graphics.enabled", False) and cfg("graphics.engine", "auto") in ("auto", "graphics/cinetic", "cinetic"):
        jobs["graphics"] = ("motion graphics", "Cinetic")
    if cfg("sound.sfx", "off") not in ("off", "none", False) and cfg("sound.sfx_source", "auto") in (
        "auto",
        "local:earshot",
        "earshot",
    ):
        jobs["sfx"] = ("sound effects", "earshot")
    if cfg("audio.denoise", "auto") in ("auto", "deepfilternet"):
        jobs["audio"] = ("voice clean-up", "DeepFilterNet")
    if (
        cfg("bokeh.enabled", False)
        and cfg("matte.enabled", False)
        and cfg("matte.engine", "matte/birefnet") in ("auto", "matte/birefnet")
    ):
        jobs["bokeh"] = ("background blur", "BiRefNet cut-out")
    generation = cfg("generate.provider", "auto") in ("auto", "local:wangp")
    if (
        generation
        and cfg("generate.enabled", True)
        and cfg("broll.enabled", True)
        and any((i or {}).get("generate") for i in (cfg("broll.inserts", {}) or {}).values())
    ):
        jobs["broll"] = ("generated B-roll", "a video generator")
    if after_qa and wants_scene(cfg):
        jobs["thumbnails"] = ("thumbnails", "a local scene model")
    skipped = set(cfg("stages.skip", []) or [])
    if "matte" in skipped:
        skipped.add("bokeh")
    result = [(stage, *pair) for stage, pair in jobs.items() if stage not in skipped]
    if cfg("audio.chain", "voice") == "simple" and "audio" not in skipped:
        result.append(("audio", "loudness", "ffmpeg-normalize"))
    return result


def preflight(cfg: Cfg, ready: Ready, stages: list[str]) -> list[str]:
    return [
        f"{job}: {tool} is not ready; {ready[tool][1]}"
        for stage, job, tool in requests(cfg)
        if stage in stages and not ready[tool][0]
    ]


def unexpected(rows: list[dict], cfg: Cfg) -> list[dict]:
    """Keep deliberate alternatives in the audit trail, quiet in the UI and QA."""
    wanted = {(job, tool) for _, job, tool in requests(cfg, after_qa=any(r["job"] == "thumbnails" for r in rows))}
    return [r for r in rows if r["status"] == "fallback" and (r["job"], r["best"]) in wanted]


def collect(
    outdir: Path, cfg: Cfg, ready: Ready | None = None, section: Callable[[str], dict] | None = None, *, after_qa: bool = True
) -> list[dict]:
    """One row per job. QA must never read a concurrent or stale thumbnail artifact."""
    have = machine(cfg, section) if ready is None else ready
    rows = []
    jobs = (*JOBS, _loudness) if cfg("audio.chain", "voice") == "simple" else JOBS
    for job in jobs:
        if job is thumbnail_row and not after_qa:
            continue
        row = job(Path(outdir), cfg, have)
        ok, how = have[row["best"]]
        if row["status"] == "fallback" and not row["fix"]:
            row["fix"] = how
        rows.append({**row, "ready": ok})
    return rows


def attention(rows: list[dict]) -> list[dict]:
    """The rows a person should see: the first choice was ready and something else did the job, or the profile asked for
    a result nothing could make."""
    return [r for r in rows if r["status"] == "fallback" and (r["ready"] or r["used"] is None)]


def line(row: dict) -> str:
    """One row in words, for the log."""
    did = {"best": row["used"], "fallback": row["used"] or "not done", "off": "off", "idle": "nothing to do"}[row["status"]]
    if row.get("version"):
        did = f"{did} ({row['version']})"
    why = f" ({row['why']})" if row["why"] else ""
    return f"{row['job']}: {did}{why}" + (f"; {row['fix']}" if row["status"] == "fallback" and row["fix"] else "")
