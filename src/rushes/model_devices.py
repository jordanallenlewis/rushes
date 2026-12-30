"""Dated model inventory for advice. A reading never loads weights, wakes a computer or tests an upload.

The worker reports only reviewed IDs and its own usable resources. The requesting computer checks versions,
applies its switches and uses only the live answer. The last reading of a silent peer is for display only.
"""

from __future__ import annotations

import json
import os
import platform
import time
from typing import Any

from . import __version__, compute, devices, hardware, model_choices, models, readiness, settings, speech_model, workers
from .engines import lanes, model_pin, remote, room
from .mediapipe_runtime import mediapipe_available

MIB = 1 << 20
GIB = 1 << 30


def _rocm() -> tuple[int, int] | None:
    """Free and total bytes on the one visible card the engine uses."""
    if hardware.which("rocm-smi"):
        try:
            data = hardware._cmd(["rocm-smi", "-d", hardware.ort_device("rocm"), "--showmeminfo", "vram", "--json"], timeout=2)
            for info in json.loads(data).values():
                total = int(info["VRAM Total Memory (B)"])
                used = int(info["VRAM Total Used Memory (B)"])
                if 0 <= used <= total:
                    return total - used, total
        except (ValueError, TypeError, KeyError, AttributeError):
            pass
    return None


def _cards(backends: set[str], cpu: str, free: int, ram: int) -> dict:
    if not backends:
        return {}
    gpus, _ = hardware.graphics()
    cards = {}
    for b in sorted(backends):
        vendor = devices.VENDOR.get(b, "")
        names = gpus.get(vendor, {}).get("devices", [])
        index = hardware.ort_device(b)
        i = int(index) if index.isdecimal() else -1
        name, *meta = [s.strip() for s in names[i].split(",")] if 0 <= i < len(names) else [b]
        driver = meta[0] if meta else platform.mac_ver()[0] if b == "coreml" else ""
        shared = devices._builtin(vendor, name, None, cpu)
        available = None
        if shared:
            available, total = free, ram
        elif reading := hardware.gpu_memory_mib(b):
            available, total = (n * MIB for n in reading)
        elif b == "rocm" and (stats := _rocm()):
            available, total = stats
        else:
            total = int((hardware.gpu_vram_gb(b) or 0) * GIB)
        if available is not None:
            available = max(0, available - int(room.reservations.pending(b) * MIB))
        cards[b] = dict(name=name, driver=driver, total=total, free=available, shared=shared)
    return cards


def _engines(items: list[model_choices.Model], offered: dict | None) -> tuple[dict, dict]:
    from .worker import worker_engines  # noqa: PLC0415

    # The face detectors' normal probes require the files. Here we ask whether installing them would suffice.
    choices = {m.engine: m for m in items if offered is None or (m.family and m.engine in offered)}
    engines = worker_engines(list(choices))
    backends, versions, ready = {}, {}, {}
    for eid, model in choices.items():
        if model.module == "mediapipe":
            if not mediapipe_available():
                continue
        elif not readiness.installed(model.module):
            continue
        if model.family == "asr" and not readiness.installed("ctranslate2"):
            continue
        engine = engines.get(eid)
        if offered is not None:
            candidates = [b for b in offered[eid]["backends"] if b != "cpu"]
        elif model.family == "face" or not model.family:
            candidates = ["cpu"]
        elif engine:
            candidates = [b for b in engine.manifest.backends if engine.probe(b)]
        else:
            continue
        for b in candidates:
            if b not in ready:
                ready[b] = b == "cpu" or devices.gpu_ready(b)
        if usable := [b for b in candidates if ready[b]]:
            backends[eid] = usable
            versions[eid] = engine.manifest.version if engine else __version__
    return backends, versions


def _files(items: list[model_choices.Model]) -> tuple[dict, dict]:
    registry = models.load()
    have, left = {}, {}
    for m in items:
        if m.model in left:
            continue
        left[m.model] = m.size
        try:
            if m.job == "speech":
                left[m.model] = speech_model.remaining(m.model)
                if left[m.model] or not speech_model.cached(m.model):
                    continue
            else:
                left[m.model] = models.remaining(m.model, registry=registry)
                if left[m.model] or models.status(models._entry(m.model, registry)) != "fetched":
                    continue
            have[m.model] = m.revision
            left[m.model] = 0
        except OSError:  # a download or removal ended while the files were being listed
            continue
    return have, left


def local(profile: Any, offered: dict | None = None) -> dict:
    """One reading, with byte counts. Pending allocations have not yet affected the free memory reading."""
    items = model_choices.catalogue()
    engines, versions = _engines(items, offered)
    installed, remaining = _files([m for m in items if offered is None or m.engine in engines])
    cpu = hardware.cpu_name() or ""
    threads = compute.thread_count(profile.get("hardware.threads"), reserve=profile.get("hardware.reserve_cores", 1))
    total = hardware.total_ram_gb()
    limit = min(total, hardware.max_memory_gb(profile.get("hardware.max_memory_gb"), total))
    ram = max(0, int(limit * GIB - room.reservations.claimed("cpu") * MIB))
    free = max(0, min(ram, hardware.free_memory_bytes() - int(room.reservations.pending("cpu") * MIB)))
    cards = _cards({b for names in engines.values() for b in names if b != "cpu"}, cpu, free, ram)
    try:
        disk = readiness.available()
    except OSError:
        disk = 0
    return dict(
        at=int(time.time()),
        cpu=cpu,
        cores=compute.available_cores(),
        threads=threads,
        ram=ram,
        free=free,
        disk=disk,
        cards=cards,
        engines=engines,
        versions=versions,
        installed=installed,
        remaining=remaining,
    )


def worker_reading(offered: dict) -> dict:
    """Optional live health field. A problem reading the model store never blocks other work."""
    try:
        return local(settings.read(), offered) if offered else {}
    except Exception:  # noqa: BLE001 - health remains usable without this optional field
        return {}


def _text(value: Any) -> str:
    return remote.printable(remote.redact_url(value), 120) if isinstance(value, str) and "://" not in value else ""


def _number(value: Any) -> int:
    return value if type(value) is int and 0 <= value < 2**63 else 0


def offer(health: Any) -> dict:
    """Allow-list the optional wire fields. Ignore unrecognized model and engine versions."""
    from .worker import worker_engines  # noqa: PLC0415

    raw = health.get("local_models")
    if not isinstance(raw, dict) or not _number(raw.get("at")):
        return {}
    info = {k: _number(raw.get(k)) for k in ("at", "threads", "cores", "ram", "free", "disk")}
    info.update(
        cpu=_text(raw.get("cpu")),
        version=_text(health.get("version")),
        hub_models=health.get("hub_models") is True,
        engines={},
        versions={},
        installed={},
        remaining={},
        cards={},
    )
    items = model_choices.catalogue()
    engines = worker_engines(list({m.engine for m in items if m.family}))
    try:
        for eid, engine in engines.items():
            entry = health["engines"].get(eid)
            # An older worker can advertise an engine without being able to confirm which weights ran.
            if not entry or not remote.engine_matches(engine.manifest, entry) or not isinstance(entry.get("model_digests"), dict):
                continue
            use = [
                b for b in engine.manifest.backends if b != "cpu" and b in entry["backends"] and b in raw["engines"].get(eid, ())
            ]
            if use:
                info["engines"][eid] = use
                info["versions"][eid] = engine.manifest.version
            for b in use:
                card = raw["cards"][b]
                info["cards"][b] = dict(
                    name=_text(card.get("name")),
                    driver=_text(card.get("driver")),
                    total=_number(card.get("total")),
                    free=_number(card["free"]) if card.get("free") is not None else None,
                    shared=card.get("shared") is True,
                )
        for m in items:
            if m.engine in info["engines"]:
                if raw["installed"].get(m.model) == m.revision and model_pin.matches(health["engines"][m.engine], m.choice()):
                    info["installed"][m.model] = m.revision
                    info["remaining"][m.model] = 0
                elif (
                    type(left := raw["remaining"].get(m.model)) is int and 0 <= left <= m.size and m.model not in raw["installed"]
                ):
                    info["remaining"][m.model] = left
    except (KeyError, TypeError, AttributeError):
        return {}
    return info


def readings(profile: Any) -> list[dict]:
    from . import runplan  # noqa: PLC0415

    names = settings.computer_names()
    here = local(profile)
    rows = [
        dict(
            here, id="local", name=names.get("local") or "This computer", online=True, paired=False, busy=False, queue=0, upload=0
        )
    ]
    mode = profile.get("hardware.remote", "auto")
    if mode == "off" or remote.SERVING.get() or os.getenv(remote.SERVING_ENV) or os.getenv("RUSHES_AGENT_GUARD") == "1":
        return rows
    if (
        mode != "on"
        and profile.get("hardware.accel") == "cpu"
        and not any(profile.get(f"hardware.where.{stage}") == "remote" for stage in hardware.WHERE_STAGES)
    ):
        return rows
    try:
        configs = {c.worker_id or "env": c for c in remote.configs_from_env()}
    except (ValueError, OSError):
        return rows
    if not configs:
        return rows
    families = profile.get("hardware.remote_families")
    for row in runplan.paired(timed=False, models=True, answer_s=5):
        wid = row["id"]
        cfg = configs.get(wid)
        if not cfg:
            continue
        paired = bool(cfg.pin and cfg.worker_id)
        label = (workers.find(wid) or {}).get("name") if paired else names.get("env")
        name = label or _text(row.get("name")) or ("Paired computer" if paired else "Other computer")
        data = row.get("local_models") or {}
        ok = bool(data) and row["state"] in ("ok", "busy")
        if paired and (not data.get("version") or workers.update_side(data["version"])):
            ok = False
        busy = row["state"] == "busy"
        engines = {}
        if ok:
            for eid, candidates in data["engines"].items():
                family = eid.partition("/")[0]
                if (families and family not in families) or (cfg.families is not None and family not in cfg.families):
                    continue
                if allowed := [b for b in candidates if b not in cfg.off]:
                    engines[eid] = allowed
        rate = row.get("upload_mb_s", 0) * 1e6 or lanes.UPLOAD_BYTES_S
        rows.append(
            dict(
                data,
                id=wid,
                name=name,
                online=ok,
                checking=not data and row["state"] in ("ok", "busy"),
                at=data.get("at", 0),
                paired=paired,
                hub_models=bool(paired and ok and data.get("hub_models")),
                busy=busy,
                queue=remote.BUSY_MARK_DEFAULT_S if busy else 0,
                upload=rate,
                engines=engines,
            )
        )
    return rows
