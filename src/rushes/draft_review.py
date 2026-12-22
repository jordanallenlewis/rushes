"""One optional review after a draft. Findings cannot change the timeline or start a render."""

from __future__ import annotations

import base64
import json
import math
import subprocess
import time
from pathlib import Path

from . import disclosure, llm, roles
from .artifacts import read_artifact
from .util import log, run

PROMPT = """Review these draft frames, caption cues, cuts and sound measurements as data. Times are seconds.
Return JSON only: {"findings":[{"kind":"caption"|"cut"|"picture"|"sound","time":number,"reason":"explain what to fix"}]}.
For a typo include replacement with the corrected whole caption. Report only visible or measured problems."""


def sample(path: Path, t: float) -> str:
    result = run(
        ["ffmpeg", "-v", "error", "-ss", str(t), "-i", path, "-frames:v", "1", "-vf", "scale=320:-2", "-f", "mjpeg", "pipe:1"],
        capture_output=True,
        timeout=15,
    )
    if not result.stdout:
        raise ValueError("empty frame")
    return base64.b64encode(result.stdout).decode("ascii")


def review(
    cfg: dict, master: Path, duration: float, cuts: list[float], captions: list[dict], sound: dict, offset: float = 0
) -> list[dict]:
    cfg = roles.for_job(cfg, "review")
    if not roles.order(cfg):
        return []
    times = sorted(set([round(duration * i / 8, 3) for i in range(8)] + [t for t in cuts[:4] if 0 < t < duration - 0.1]))
    try:
        images = [sample(master, t + offset) for t in times]
    except (OSError, ValueError, subprocess.SubprocessError):
        roles.record(cfg, "rules", "sampling failed")
        return []
    data = {
        "times": times,
        "cuts": cuts[:300],
        "captions": [{k: c.get(k) for k in ("t0", "t1", "text")} for c in captions[:300]],
        "sound": sound,
    }
    text = {"type": "string", "minLength": 1, "maxLength": 300, "pattern": r"\S"}
    fields = {
        "kind": {"enum": ["caption", "cut", "picture", "sound"]},
        "time": {"type": "number", "minimum": 0, "maximum": duration},
        "reason": text,
        "replacement": text,
    }
    schema = {
        "type": "object",
        "required": ["findings"],
        "properties": {
            "findings": {
                "type": "array",
                "maxItems": 20,
                "items": {
                    "type": "object",
                    "properties": fields,
                    "required": ["kind", "time", "reason"],
                    "additionalProperties": False,
                },
            }
        },
    }
    answer = llm.ask_tiers(
        {**cfg, "images": images},
        PROMPT,
        json.dumps(data),
        schema,
        lambda d: ["invalid time" for f in d["findings"] if not math.isfinite(f["time"])],
        label="review",
        retries=0,
        budget=llm.TierBudget(2, time.monotonic() + float(cfg.get("timeout", 300))),
    )
    return answer.data["findings"] if answer.data else []


def after_render(ctx, dctx, video: dict) -> dict:
    from .stages.render import lead_pad_frames  # noqa: PLC0415

    cfg = ctx.profile.section("llm")
    if not cfg.get("routing"):
        return {}
    findings = []
    if roles.order(roles.for_job(cfg, "review")):
        edl = read_artifact(ctx.w("edl.json"), "edl")
        offset = lead_pad_frames(edl, video["fps"]) / video["fps"]
        cues = read_artifact(dctx.w("captions.json"), "captions").get("cues", [])
        audio = read_artifact(ctx.w("audio.json"), "audio").get("out", {})
        sound = {k: audio[k] for k in ("I", "TP", "LRA", "clipped") if k in audio}
        with disclosure.bound(ctx):
            findings = review(
                cfg,
                Path(video["file"]),
                video["frames"] / video["fps"] - offset,
                [p["out1"] for p in edl["pieces"][:-1]],
                cues,
                sound,
                offset,
            )
        log(f"draft review: {len(findings)} suggestions")
    return {"findings": findings, "ai_jobs": roles.attempts(ctx)}


def suggestions(findings: list[dict], captions: list[dict]) -> list[dict]:
    """Only the current pack supplies the id and revision for a feedback change."""
    from .feedback import check_entry  # noqa: PLC0415

    result = []
    for f in findings:
        item = {k: f[k] for k in ("time", "kind", "reason")}
        if f["kind"] == "caption" and f.get("replacement"):
            matches = [c for c in captions if c["t0"] <= f["time"] < c["t1"] and not c.get("stale")]
            if len(matches) == 1:
                cue = matches[0]
                entry = {"id": cue["id"], "rev": cue["rev"], "action": "change", "text": f["replacement"]}
                if not check_entry(entry, {cue["id"]: ("captions", cue)}):
                    item["decision"] = entry
        result.append(item)
    return result
