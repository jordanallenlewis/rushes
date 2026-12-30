"""Compare runnable local model and computer pairs without changing either.

A minute of footage is the common workload, except for one thumbnail. Times include one load,
the queue and the trip in both directions. A budget is never displayed as a measured speed.
"""

from __future__ import annotations

import time
from typing import Any

from . import hardware, model_choices, model_origins
from .engines.budgets import BUDGETS
from .model_choices import Model
from .profiles import Profile

GIB = 1 << 30
STALE = 300
# Conservative planning allowances in GiB, not measurements. Derived from the engine manifests,
# the Small int8 benchmark and BiRefNet's own card thresholds. Include one clip and its decoder.
SPEECH_GB = {"tiny": 1, "base": 1.5, "small": 2, "medium": 4, "large-v3-turbo": 5, "large-v3": 8}
RAM_GB = {"align": 1.03, "face": 0.5, "landmarks": 1, "depth": 3, "audiotag": 1}
# Input and result bytes for a one-minute estimate. Speech is mono 16 kHz. Picture jobs
# use a proxy, except cut-outs for a single picture.
TRANSFER = {"speech": 2_000_000, "matte": 300_000_000, "thumbnail": 4_000_000, "depth": 240_000_000, "audiotag": 2_000_000}


def memory(m: Model, backend: str) -> tuple[int, int]:
    """Host and graphics allowances in bytes for a single instance."""
    if m.job == "speech":
        peak = SPEECH_GB[m.model.removesuffix(".en")]
    elif m.engine == "matte/birefnet":
        peak = {"general-lite": 6.5, "portrait": 9, "hr-matting": 23}[m.variant]
    else:
        peak = RAM_GB.get(m.job, 1)
    if backend == "cpu":
        return int(peak * GIB), 0
    return int(min(peak, 2) * GIB), int(peak * GIB)


def _evidence(m: Model, d: dict, backend: str) -> tuple[float | None, float, str, str]:
    """Reference runs from docs/design/plans/model-choice.md. Unknown unless settings match."""
    measured = d.get("timings", {}).get((m.job, m.model, backend))
    if measured:
        return measured["seconds"], measured["load"], "Measured", measured["workload"]
    if backend == "cpu":
        threads = d["threads"]
        if m.model == "small" and threads == 8 and "12700K" in d["cpu"]:
            return 7.8, 0, "Estimated", "Small, 8 threads, 13 minutes of speech, int8."
        if m.job == "align" and threads == 16:
            return 12, 0, "Estimated", "English on 16 cores takes 5 to 12 seconds per minute."
        if m.job == "matte" and threads == 24 and m.variant in ("multiclass", "general-lite"):
            return (
                (355 if m.variant == "multiclass" else 13320),
                0,
                "Estimated",
                "10 seconds at 1080p and 30 frames per second, including startup.",
            )
    elif m.job == "matte" and m.variant == "portrait" and "5080" in d["cards"][backend]["name"]:
        return 834, 0, "Estimated", "10 seconds at 1080p and 30 frames per second, including startup."
    return None, 0, "Unknown", "There is no comparable speed test yet."


def _quality(m: Model, languages: tuple[str, ...]) -> float | None:
    # docs/stages/transcribe.md, names-heavy English fixture. Score is 100 × (1 − word error rate).
    return {"small.en": 78.6, "small": 71.4}.get(m.model) if languages == ("en",) else None


def _allowed(p: Profile, m: Model, d: dict, backend: str) -> bool:
    where = p.get(f"hardware.where.{model_choices.stage(m.job)}", "auto")
    remote = hardware.where_value("hardware.remote", where, p.get("hardware.remote"))
    accel = hardware.model_backend(str(hardware.where_value("hardware.accel", where, p.get("hardware.accel"))))
    if d["id"] != "local":
        families = p.get("hardware.remote_families")
        if not m.family or backend == "cpu" or remote == "off" or (families and m.family not in families):
            return False
        if d["busy"] and p.get("hardware.remote_busy") != "wait":
            return False
        if remote == "on":
            return True
    elif where == "remote" and m.family:
        return False
    if backend == "cpu":
        return where != "gpu" or not m.family
    return accel not in hardware.MODEL_BACKENDS or accel == backend


def _default(m: Model, d: dict, backend: str, english: bool) -> bool:
    if m.job == "speech":
        return m.model == ("small.en" if english else "small")
    if m.job == "face":
        return m.model == "yunet"
    if m.job in ("matte", "thumbnail"):
        gb = (d["cards"].get(backend, {}).get("total") or 0) / GIB
        if m.job == "matte" and backend == "cpu":
            return m.variant == "multiclass"
        return m.variant == ("hr-matting" if gb >= 24 else "portrait" if gb >= 10 else "general-lite")
    return True


def _allowances(m: Model, d: dict, backend: str) -> tuple[int, int]:
    ram, graphics = memory(m, backend)
    if d["cards"].get(backend, {}).get("shared"):
        return max(ram, graphics) + GIB, 0
    return ram, graphics


def fits(m: Model, d: dict, backend: str) -> bool:
    ram, graphics = _allowances(m, d, backend)
    card = d["cards"].get(backend, {})
    return ram <= d["ram"] and (not graphics or graphics + GIB <= (card.get("total") or 0))


def _option(m: Model, d: dict, backend: str, languages: tuple[str, ...], english: bool) -> dict | None:
    local = d["id"] == "local"
    installed = d["installed"].get(m.model) == m.revision
    if not installed and not local and not d["paired"]:
        return None
    left = 0 if installed else d["remaining"].get(m.model, m.size)
    disk = left + (m.size if backend == "cuda" and m.engine == "matte/birefnet" else 0)
    if disk > d["disk"] - d.get("edit_bytes", 0):
        return None
    if not fits(m, d, backend):
        return None
    ram, graphics = _allowances(m, d, backend)
    card = d["cards"].get(backend, {})
    busy = d["busy"] or ram > d["free"] or bool(graphics and (card.get("free") or 0) < graphics + GIB)
    seconds, load, evidence, method = _evidence(m, d, backend)
    transfer = 0 if local else TRANSFER[m.job] / max(1, d["upload"])
    finish = None if seconds is None else round(seconds + load + d["queue"] + transfer, 3)
    device = "cpu" if backend == "cpu" else "igpu" if card.get("shared") else "dgpu"
    target = 1 if m.job == "thumbnail" else 60 * BUDGETS.get(m.engine, {}).get(device, 1)
    slow = finish is not None and finish > target
    if busy:
        reason = "It fits, but this computer is busy. Try again when it is free."
    elif not local and finish is not None:
        reason = "The time includes sending the work there and bringing the result back."
    elif m.job == "speech":
        reason = "It recognizes English and fits in memory." if m.english else "It can recognize speech in several languages."
    elif m.job == "align":
        reason = "It can time English words on this computer."
    else:
        reason = (
            "It fits in memory and keeps the pictures here."
            if local and m.job != "audiotag"
            else "This computer has room to run it."
        )
    return {
        **m.choice(d["id"]),
        "name": m.name,
        "where": d["name"],
        "backend": backend,
        "licence": m.licence,
        "source": m.source,
        "installed": installed,
        "can_try": local or d["paired"],
        "size": m.size,
        "extra": left,
        "disk": disk,
        "ram": ram,
        "graphics": graphics,
        "speed": finish,
        "evidence": evidence,
        "measurement": d.get("timings", {}).get((m.job, m.model, backend)),
        "method": method,
        "unit": "task" if m.job == "thumbnail" else "minute",
        "quality": _quality(m, languages),
        "default": _default(m, d, backend, english),
        "busy": busy,
        "slow": slow,
        "reason": reason,
    }


def _rank(o: dict) -> tuple:
    # For an unknown time the documented default wins. When all timed options are slow, choose the quickest.
    speed = o["speed"]
    quality = -(o["quality"] or 0) if not o["slow"] else 0
    unknown = speed is None
    return (
        unknown and not o["default"],
        o["busy"],
        unknown,
        not o["default"] if unknown else o["slow"],
        quality,
        speed or 0,
        o["extra"],
        o["model"],
        o["computer"],
        o["backend"] == "cpu",
        o["backend"],
    )


def _matches(o: dict, pin: dict) -> bool:
    return all(not pin.get(k) or o[k] == pin[k] for k in ("engine", "model", "variant", "revision", "computer"))


def advise(profile: Profile, devices: list[dict], preferences: dict | None = None) -> dict[str, Any]:
    """One ordered, editable set. Keep the saved choice visible even when unavailable or overridden."""
    prefs = model_choices.read() if preferences is None else preferences
    usual = prefs.get("languages", [])
    languages = model_origins.languages(profile, usual)
    english = languages == ("en",) and profile.get("transcribe.english_only", True)
    items = model_choices.catalogue()
    now = time.time()
    fresh = [d for d in devices if d["online"] and abs(now - d["at"]) <= STALE]
    rows = []
    for job, title in model_choices.JOBS.items():
        saved = prefs.get("choices", {}).get(job, {})
        pin = model_origins.resolve(profile, job, saved, usual)
        constraint = model_origins.resolve(profile, job, usual=usual)
        options = []
        on = model_choices.enabled(profile, job) and (job != "align" or languages == ("en",))
        for m in items:
            if not on or m.job != job or constraint.get("reason") or (m.english and languages != ("en",)):
                continue
            if job == "matte" and profile.get("matte.params.edge") == "best" and m.engine != "matte/birefnet":
                continue
            if m.job == "speech" and m.english and not english and pin.get("model") != m.model:
                continue
            for d in fresh:
                candidates = [
                    o
                    for b in d["engines"].get(m.engine, [])
                    if _allowed(profile, m, d, b) and (o := _option(m, d, b, languages, english))
                ]
                if candidates:
                    options.append(min(candidates, key=_rank))
        options.sort(key=_rank)
        suggested = next((o for o in options if _matches(o, constraint)), None)
        actual = next((o for o in options if _matches(o, pin)), None)
        reason = pin.get("reason", "")
        if not actual and on and not reason:
            if any(d["id"] == pin.get("computer") and d.get("checking") for d in devices):
                reason = "The models available on that computer are not known yet."
            elif pin.get("model"):
                reason = "This choice is unavailable. Check the computer and language or choose another model."
            else:
                reason = "Check the available space and tools in Hardware or choose another computer."
        rows.append(
            dict(
                job=job,
                title=title,
                enabled=on,
                origin=pin["origin"],
                saved=saved,
                reason=reason,
                suggested=suggested,
                current=actual,
                options=options,
            )
        )
    return {
        "rows": rows,
        "languages": list(languages),
        "devices": [
            dict(id=d["id"], name=d["name"], online=d in fresh, checking=d.get("checking", False), disk=d.get("disk", 0))
            for d in devices
        ],
        "tools": [
            dict(title=title, name=name, reason=model_origins.resolve(profile, job).get("reason", ""))
            for job, (title, name) in model_choices.TOOLS.items()
        ],
    }
