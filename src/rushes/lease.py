"""Device leases: one Rushes process at a time on each GPU of this machine.

A lease is an OS file lock (flock on Linux and macOS, msvcrt on Windows) on ``<user cache>/leases/<device>.lock``, so
it is shared by every Rushes process of this user and frees itself when the holder exits, crashes or is killed: no
timeout, no stale lock, no administrator rights. The file names the holder after byte 0 (byte 0 is the Windows lock
region), so a second run can say who holds the device.

A run takes the lease of a local GPU the first time one of its engines is about to run there and keeps it until the
run ends (`release_run`), so the device stays reserved between its stages. Within one process the lease is counted,
not re-locked (two stage threads, or a draft's two runs, share it). A busy device follows ``hardware.remote_busy`` /
``hardware.remote_wait_max``, the same policy as a busy remote worker: wait, then fall back to the engine's next
backend; fall back at once; or fail. CPU work never takes a lease, and nothing here is part of a cache key.

`acquire` and `release` know nothing of runs or engines: a remote worker can grant the same lease to one client.
Rushes cannot stop other programs from using a GPU; `rushes.hardware.gpu_programs` names the big ones instead.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .cache import _try_lock, _unlock
from .util import log, user_cache_dir

POLL_S = 1.0  # how often a waiting run tries the lock again
BIG_GPU_PROGRAM_MIB = 1024  # another program using at least this much GPU memory is named before a run

_lock = threading.Lock()
_held: dict[str, list[int]] = {}  # device -> [descriptor, count] held by this process
_warned: set[str] = set()  # devices whose other GPU programs were already named in this process


class DeviceBusy(Exception):
    """Another process holds ``device``'s lease; ``holder`` says who (``pid N: what``)."""

    def __init__(self, device: str, holder: str):
        super().__init__(f"{device} is reserved by another Rushes process ({holder})")
        self.device = device
        self.holder = holder


def lease_dir() -> Path:
    return user_cache_dir() / "leases"


def device_id(backend: str) -> str | None:
    """The lease name of the local device a model ``backend`` runs on (``cuda-0``), None for the CPU and a remote
    worker (no local lease)."""
    if not backend or backend == "cpu" or backend.startswith("remote:"):
        return None
    from .hardware import model_backend, ort_device  # noqa: PLC0415

    b = model_backend(backend)
    dev = ort_device(b) if b in ("cuda", "rocm") else "0"
    return re.sub(r"[^A-Za-z0-9_.-]", "_", f"{b}-{dev}")


def _path(device: str) -> Path:
    return lease_dir() / f"{device}.lock"


def holder(device: str) -> str:
    """Who holds ``device``'s lease, as its holder wrote it (``unknown`` when it cannot be read)."""
    try:
        with open(_path(device), "rb") as f:
            f.seek(1)
            return f.read().decode(errors="replace").strip() or "unknown"
    except OSError:
        return "unknown"


def try_acquire(device: str, who: str) -> bool:
    """Take ``device``'s lease for this process now (counted when this process holds it already); False when another
    process holds it."""
    with _lock:
        held = _held.get(device)
        if held is not None:
            held[1] += 1
            return True
        path = _path(device)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        if not _try_lock(fd):
            os.close(fd)
            return False
        os.ftruncate(fd, 1)
        os.lseek(fd, 1, 0)
        os.write(fd, f"pid {os.getpid()}: {who}".encode())
        _held[device] = [fd, 1]
        return True


def release(device: str) -> None:
    """Give back one hold of ``device``; the lock goes when the last one does."""
    with _lock:
        held = _held.get(device)
        if held is None:
            return
        held[1] -= 1
        if held[1] > 0:
            return
        del _held[device]
        try:
            _unlock(held[0])
        finally:
            os.close(held[0])


def release_all() -> list[str]:
    """Give back every lease this process holds, whatever the count: the devices released."""
    with _lock:
        out = sorted(_held)
        for fd, _ in _held.values():
            try:
                _unlock(fd)
            finally:
                os.close(fd)
        _held.clear()
    return out


def held() -> list[str]:
    """The devices this process holds."""
    with _lock:
        return sorted(_held)


def acquire(
    device: str,
    who: str,
    *,
    wait_s: float = 0.0,
    on_wait: Callable[[str, float], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> float:
    """Take ``device``'s lease, waiting up to ``wait_s`` seconds (``on_wait(holder, seconds left)`` before each
    pause): the seconds waited. `DeviceBusy` when it is still held after that."""
    t0 = clock()
    while not try_acquire(device, who):
        left = wait_s - (clock() - t0)
        if left <= 0:
            raise DeviceBusy(device, holder(device))
        if on_wait is not None:
            on_wait(holder(device), left)
        sleep(min(POLL_S, left))
    return clock() - t0


# ------------------------------------------------------------------------------------------------- runs
def for_stage(ctx: Any, backend: str) -> None:
    """Hold the lease of the local GPU ``backend`` runs on for the rest of ``ctx``'s run (`release_run`), following the
    busy policy. A busy device that may fall back raises an ``unavailable`` EngineError, so the engine moves to its
    next backend with a ``device_busy`` notice; ``hardware.remote_busy = "fail"`` stops the stage."""
    device = device_id(backend)
    if device is None:
        return
    leases = ctx._shared.setdefault("leases", [])
    if device in leases:
        return
    from .engines.ports import EngineError  # noqa: PLC0415
    from .engines.remote import policy_from  # noqa: PLC0415

    policy = policy_from(ctx.p)
    stage = getattr(ctx, "stage", None)
    who = f"rushes run of {Path(str(ctx.take)).name} ({ctx.profile.name})"

    def tell(by: str, left: float) -> None:
        msg = f"waiting for {device} (reserved by {by}); up to {left:.0f} s more (hardware.remote_wait_max)"
        log(f"{stage or 'run'}: {msg}")
        ctx.events.progress(message=msg, stage=stage, force=True)

    wait_s = policy.wait_max if policy.mode == "wait" else 0.0
    try:
        acquire(device, who, wait_s=wait_s, on_wait=tell)
    except DeviceBusy as e:
        if policy.mode == "fail":
            err = EngineError(
                "unavailable",
                f"{e} (hardware.remote_busy = fail)",
                fix='re-run when it is free, or set hardware.remote_busy = "wait" or "fallback"',
            )
            err.fallback = False
            raise err from None
        how = f"waited {wait_s:.0f} s (hardware.remote_wait_max)" if policy.mode == "wait" else "hardware.remote_busy = fallback"
        err = EngineError("unavailable", str(e), fix="wait for the other run, or run on the CPU")
        err.notice = {
            "kind": "device_busy",
            "policy": policy.mode,
            "device": device,
            "holder": e.holder,
            "message": f"{e}; {how}; running on the next backend instead",
        }
        raise err from None
    leases.append(device)
    warn_gpu_programs(backend)


def release_run(ctx: Any) -> None:
    """Give back the leases ``ctx``'s run took."""
    for device in ctx._shared.pop("leases", None) or []:
        release(device)


def warn_gpu_programs(backend: str) -> None:
    """Log, once per device and process, the other programs using a lot of the GPU's memory (where the driver says).
    Rushes never closes them."""
    device = device_id(backend)
    if device is None or device in _warned:
        return
    _warned.add(device)
    from .hardware import gpu_programs  # noqa: PLC0415

    for line in gpu_program_lines(gpu_programs(backend)):
        log(f"WARNING: {device}: {line}")


def gpu_program_lines(programs: list[dict]) -> list[str]:
    """One warning per program from `rushes.hardware.gpu_programs` at or above `BIG_GPU_PROGRAM_MIB`."""
    return [
        f"{p['name']} (pid {p['pid']}) is using {p['mib'] / 1024:.1f} GB of GPU memory; Rushes will share the GPU with it"
        for p in programs
        if p["mib"] >= BIG_GPU_PROGRAM_MIB
    ]
