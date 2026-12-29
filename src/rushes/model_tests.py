"""Offline checks of installed models. Timings stay beside this computer's preferences.

Only a completed measurement is reusable. The speed is for the warm engine. Advice adds the cold
start, queue and round trip once, so changing the network does not invalidate a local observation.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
from contextlib import ExitStack
from pathlib import Path

from . import hardware, lan, lease, model_advice, model_choices, models, speech_model
from .cache import RunLock, read_text_shared
from .contract import RushesError
from .engines import room
from .model_choices import Model

VERSION = 1
MIB = 1 << 20


def _path() -> Path:
    return model_choices.path().with_name("local-model-times.json")


def fingerprint(m: Model, device: dict, backend: str) -> str:
    card = device["cards"].get(backend, {})
    # The packaged workloads use fixed settings independent of the user's edit. Bump VERSION if these change.
    precision = "fp32"
    if m.job == "speech":
        precision = "fp16" if backend == "cuda" else "int8"
    elif m.engine == "matte/birefnet" and backend == "cuda":
        precision = "fp16"
    identity = [
        VERSION,
        m.job,
        m.choice(device["id"]),
        backend,
        device.get("versions", {}).get(m.engine),
        device["cpu"],
        device.get("cores"),
        device["threads"],
        card.get("name"),
        card.get("total"),
        card.get("driver"),
        precision,
        8 if m.job == "speech" and backend == "cuda" else 1,
        {"depth": 32, "align": (20, 1), "speech": (10, "en", 16000, 42)}.get(m.job, 1),
    ]
    if m.job == "speech":
        identity.append(model_choices.revision(speech_model.entry(m.model)))
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def _read() -> dict:
    try:
        data = json.loads(read_text_shared(_path(), encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def valid(result: dict) -> bool:
    return (
        isinstance(result, dict)
        and set(result) == {"seconds", "load", "workload", "ram", "graphics"}
        and isinstance(result["workload"], str)
        and 0 < len(result["workload"]) <= 200
        and all(type(n) in (int, float) and 0 <= n < 1e7 and math.isfinite(n) for n in (result["seconds"], result["load"]))
        and result["seconds"] > 0
        and all(n is None or (type(n) is int and 0 <= n < 2**63) for n in (result["ram"], result["graphics"]))
    )


def has_results() -> bool:
    return _path().is_file()


def remember(m: Model, d: dict, backend: str) -> None:
    """A passed sample is eligible for automatic use, but is never a speed measurement."""
    with lan.locked(_path()):
        data = _read()
        data.setdefault(fingerprint(m, d, backend), True)
        lan._write_private(_path(), json.dumps(data).encode())


def passed(devices: list[dict]) -> set[tuple]:
    stored = _read()
    return {
        (m.job, m.model, d["id"], b)
        for m in model_choices.catalogue()
        for d in devices
        if d["online"] and d["installed"].get(m.model) == m.revision
        for b in d["engines"].get(m.engine, [])
        if (entry := stored.get(fingerprint(m, d, b))) is True or valid(entry)
    }


def record(m: Model, d: dict, backend: str, result: dict) -> None:
    if not valid(result):
        raise ValueError("The speed test did not finish.")
    with lan.locked(_path()):
        data = _read()
        data[fingerprint(m, d, backend)] = result
        lan._write_private(_path(), json.dumps(data).encode())


def include(devices: list[dict]) -> None:
    stored = _read()
    if not stored:
        return
    for d in devices:
        if not d["online"]:
            continue
        for m in model_choices.catalogue():
            for b in d["engines"].get(m.engine, []):
                result = stored.get(fingerprint(m, d, b))
                if valid(result):
                    d.setdefault("timings", {})[m.job, m.model, b] = result


def check(m: Model, d: dict, backend: str, *, timed: bool, cancel: threading.Event) -> dict:
    """On the destination, recheck free memory under the same gate that worker loads use."""
    from . import model_trial  # noqa: PLC0415

    def free(b: str) -> int | None:
        if b == "cpu":
            return hardware.free_memory_bytes() // MIB
        if reading := hardware.gpu_memory_mib(b):
            return reading[0]
        if b == "rocm":
            from .model_devices import _rocm  # noqa: PLC0415

            if usage := _rocm():
                return usage[0] // MIB
        return None

    def ready() -> None:
        if cancel.is_set():
            raise InterruptedError

    ram, graphics = model_advice.memory(m, backend)
    shared = bool(d["cards"].get(backend, {}).get("shared"))
    if shared:
        ram, graphics = max(ram, graphics) + model_advice.GIB, 0
    ram += model_trial.OVERHEAD
    key = speech_model.entry(m.model)["id"] if m.job == "speech" else m.model
    try:
        # BiRefNet's child takes the source lock itself when building the converted copy.
        guard = RunLock(models.models_dir()) if m.engine == "matte/birefnet" else models._one_at_a_time(key, ready)
        with guard, ExitStack() as stack:
            if device := lease.device_id(backend):
                if not lease.try_acquire(device, "local model test", owner="local-model-test"):
                    raise RushesError("locked", "The graphics card is busy.", fix="Try again when it is free.")
                stack.callback(lease.release, device, owner="local-model-test")
            stack.enter_context(room.reservations.hold("cpu", ram / MIB, free, limit_mib=d["ram"] / MIB, wait_s=5, check=ready))
            if graphics:
                stack.enter_context(room.reservations.hold(backend, graphics / MIB, free, wait_s=5, check=ready))
            return model_trial.run(m, backend, d["threads"], timed=timed, cancel=cancel, shared=shared)
    except TimeoutError:
        raise RushesError(
            "locked", "This computer is low on memory.", fix="Close some programs or try a smaller model."
        ) from None
