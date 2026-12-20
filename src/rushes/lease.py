"""Device leases: one Rushes run at a time on this machine's GPU.

A lease is an OS file lock (flock on Linux and macOS, msvcrt on Windows) on ``<lease folder>/gpu.lock``, so it is
shared by every Rushes process of this user and frees itself when the holder exits, crashes or is killed: no timeout,
no stale lock, no administrator rights. The lease folder does not follow ``RUSHES_CACHE`` / ``XDG_CACHE_HOME`` (two
runs with different caches still share one GPU): ``RUSHES_LEASE_DIR``, else ``%LOCALAPPDATA%\\rushes\\leases`` on
Windows, else ``/tmp/rushes-leases-<uid>`` (a private folder of this user). The file names the holder after byte 0
(byte 0 is the Windows lock region), so a second run can say who holds the device.

There is one lease for the machine's GPUs, whatever the backend. Rushes cannot reliably tell which physical adapter
a Vulkan, ROCm, DirectML or CoreML runtime picks, or map a CUDA index across ``CUDA_VISIBLE_DEVICES`` and
``CUDA_DEVICE_ORDER``; two names for one card would let two runs share it, or stall each other (one holding ``rocm``
and waiting on ``vulkan``, the other the reverse). On a machine with several GPUs two runs therefore take turns. CPU
work never takes the lease, and neither does OpenVINO (Rushes sets no ``device_type``, so it runs on the CPU).

A run (`open_run`) takes the lease the first time one of its engines is about to run on a GPU and keeps it until the
run is over (`close_run`, called with the run lock's release, after any stage thread an interruption left behind has
ended), so the device stays reserved between its stages and across a QA repair re-run. A closed run takes nothing
more. Holds count together only within a run (including both contexts of a draft). A busy device follows
``hardware.remote_busy`` / ``hardware.remote_wait_max``, the same policy as a busy remote worker: wait (at most
``remote_wait_max`` seconds per run, all waits together), then fall back to the engine's next backend with a warning;
fall back at once; or fail. Nothing here is part of a cache key.

The studio may reserve the GPU for as long as it is open (``hardware.reserve = "studio"``): it holds a second lock,
``gpu-studio.lock`` (`hold_studio`), which every run that this studio did not start finds busy. The studio's own runs
(`STUDIO_ENV` in their environment) pass it and still take the GPU lease one at a time. `release_everything` gives up
every reservation on this machine at once, whoever holds it.

A ``rushes worker`` serving another machine does not take the lease (its jobs share the GPU with a local run).
Rushes cannot stop other programs from using a GPU; `rushes.hardware.gpu_programs` names the big ones instead.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .cache import _try_lock, _unlock
from .util import log

LEASE = "gpu"  # the one lease for this machine's GPUs (see the module docstring)
STUDIO = "gpu-studio"  # the reservation an open studio holds, apart from the lease its runs take in turn
STUDIO_ENV = "RUSHES_STUDIO_PID"  # set for the runs a studio starts: its process id
POLL_S = 1.0  # how often a waiting run tries the lock again
SAY_EVERY_S = 60.0  # how often a waiting run says so again (the first time at once)
HOLDER_BYTES = 255  # the holder text is padded to this, so a reader never sees it half rewritten
BIG_GPU_PROGRAM_MIB = 1024  # another program using at least this much GPU memory is named before a run


@dataclass
class _Hold:
    fd: int
    owner: str | None
    count: int = 1


_lock = threading.Lock()
_held: dict[str, _Hold] = {}
_warned: set[str] = set()  # devices whose other GPU programs (or an unusable lease folder) were named in this process


class DeviceBusy(Exception):
    """Another process holds ``device``'s lease; ``holder`` says who (``pid N: what``)."""

    def __init__(self, device: str, holder: str):
        super().__init__(f"the GPU is reserved by another Rushes process ({holder})")
        self.device = device
        self.holder = holder


def lease_dir() -> Path:
    """Where the lease files are: one place per user and machine, whatever the cache settings."""
    if os.environ.get("RUSHES_LEASE_DIR"):
        return Path(os.environ["RUSHES_LEASE_DIR"])
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "rushes" / "leases"
    tmp = "/tmp" if os.path.isdir("/tmp") else tempfile.gettempdir()  # not TMPDIR: two shells may set it differently
    return Path(tmp) / f"rushes-leases-{os.getuid()}"


def _private_dir(d: Path) -> None:
    """Make the lease folder; OSError when it is not this user's own (another user could swap the files)."""
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "posix":
        return
    st = os.lstat(d)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o022:
        raise OSError(f"{d} is not a folder only this user can write")


def device_id(backend: str) -> str | None:
    """The lease a model ``backend`` takes (`LEASE`), None for the CPU, OpenVINO and a remote worker."""
    if not backend or backend.startswith("remote:"):
        return None
    from .hardware import model_backend  # noqa: PLC0415

    return None if model_backend(backend) in ("cpu", "openvino") else LEASE


def _path(device: str) -> Path:
    return lease_dir() / f"{device}.lock"


def _in_place(fd: int, path: Path) -> bool:
    """``fd`` is still the file at ``path``: `release_everything` removes the file, and with it every hold of it."""
    try:
        return os.path.samestat(os.fstat(fd), os.stat(path))
    except OSError:
        return False


def holder(device: str) -> str:
    """Who holds ``device``'s lease, omitting legacy project names (``unknown`` when unreadable)."""
    if device == LEASE and reserved_by_studio():
        device = STUDIO
    try:
        with open(_path(device), "rb") as f:
            f.seek(1)
            label = f.read().decode(errors="replace").strip() or "unknown"
            # Older runs wrote their take and profile here. Never copy those into another project's notices.
            if device == LEASE and not re.fullmatch(r"pid [0-9]+: run [0-9a-f]{16}", label):
                pid = re.match(r"pid [0-9]+\b", label)
                return pid[0] if pid else "unknown"
            return label
    except OSError:
        return "unknown"


def _locked_elsewhere(device: str) -> bool:
    """Another process holds ``device``'s lock file right now. A probe takes the lock for an instant, so it looks again
    before it believes another probe."""
    try:
        fd = os.open(_path(device), os.O_RDWR)
    except OSError:
        return False
    try:
        for _ in range(3):
            if _try_lock(fd):
                _unlock(fd)
                return False
            time.sleep(0.02)
        return True
    finally:
        os.close(fd)


def reserved_by_studio() -> bool:
    """An open studio, not this process and not the one that started it, keeps the GPU for its own runs."""
    with _lock:
        if STUDIO in _held:
            return False
    mine = os.environ.get(STUDIO_ENV)
    if mine and holder(STUDIO).startswith(f"pid {mine}:"):
        return False
    return _locked_elsewhere(STUDIO)


def try_acquire(device: str, who: str, *, owner: str | None = None) -> bool:
    """Take ``device``'s lease now (counted only for the same owner); False when another run
    holds it, or an open studio keeps the GPU for its own runs. OSError when the lease file cannot be made or
    written (nothing stays locked)."""
    if device == LEASE and device not in held() and reserved_by_studio():
        return False
    with _lock:
        held_ = _held.get(device)
        if held_ is not None:
            if held_.owner != owner:
                return False
            held_.count += 1
            return True
        path = _path(device)
        _private_dir(path.parent)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        if not _try_lock(fd):
            os.close(fd)
            return False
        if not _in_place(fd, path):  # released (the file removed) between the open and the lock: try again later
            _unlock(fd)
            os.close(fd)
            return False
        try:
            os.lseek(fd, 1, 0)
            os.write(fd, f"pid {os.getpid()}: {who}".encode()[:HOLDER_BYTES].ljust(HOLDER_BYTES))
            os.ftruncate(fd, 1 + HOLDER_BYTES)
        except BaseException:
            try:
                _unlock(fd)
            finally:
                os.close(fd)
            raise
        _held[device] = _Hold(fd, owner)
        return True


def release(device: str, *, owner: str | None = None) -> None:
    """Give back one hold of ``device``; the lock goes when the last one does."""
    with _lock:
        held = _held.get(device)
        if held is None or held.owner != owner:
            return
        held.count -= 1
        if held.count > 0:
            return
        del _held[device]
        try:
            _unlock(held.fd)
        finally:
            os.close(held.fd)


def release_all() -> list[str]:
    """Give back every lease this process holds, whatever the count: the devices released."""
    with _lock:
        out = sorted(_held)
        for hold in _held.values():
            fd = hold.fd
            try:
                _unlock(fd)
            finally:
                os.close(fd)
        _held.clear()
    return out


def hold_studio() -> bool:
    """Reserve the GPU for this studio until `release` or exit; False when another studio has it. Idempotent."""
    with _lock:
        mine = _held.get(STUDIO)
    if mine is not None:
        if _in_place(mine.fd, _path(STUDIO)):
            return True
        release(STUDIO)  # someone released every reservation: take it anew
    return try_acquire(STUDIO, "the Rushes studio")


def studio_held() -> bool:
    """This process is a studio whose reservation stands."""
    with _lock:
        mine = _held.get(STUDIO)
    return mine is not None and _in_place(mine.fd, _path(STUDIO))


def release_everything() -> dict[str, list[str]]:
    """Give up every GPU reservation of this user on this machine, whoever holds it: ``released`` and ``kept`` name
    the holders. A lock lives on its file, so removing the file ends the hold and the next run makes a new one; a run
    that is using the GPU goes on, it just no longer keeps others away. ``kept``: the system refused (Windows does not
    remove a file another process has open); that run's reservation ends with it."""
    out: dict[str, list[str]] = {"released": [], "kept": []}
    for device in (STUDIO, LEASE):
        with _lock:
            mine = device in _held
        if not mine and not _locked_elsewhere(device):
            continue
        try:
            with open(_path(device), "rb") as f:
                f.seek(1)
                who = f.read().decode(errors="replace").strip() or "unknown"
        except OSError:
            who = "unknown"
        if mine:
            release_all_of(device)
        try:
            _path(device).unlink(missing_ok=True)
        except OSError:
            if not mine:
                out["kept"].append(who)
                continue
        out["released"].append(who)
    return out


def release_all_of(device: str) -> None:
    """Give back ``device`` whatever its count in this process."""
    with _lock:
        mine = _held.pop(device, None)
    if mine is not None:
        try:
            _unlock(mine.fd)
        finally:
            os.close(mine.fd)


def busy(device: str, *, owner: str | None = None) -> bool:
    """Another owner holds ``device``'s lease right now (never waits; False for the same owner or when the lease
    folder cannot be used)."""
    with _lock:
        if device in _held:
            return _held[device].owner != owner
    try:
        if not try_acquire(device, "a busy check", owner=owner):
            return True
    except OSError:
        return False
    release(device, owner=owner)
    return False


def held() -> list[str]:
    """The devices this process holds."""
    with _lock:
        return sorted(_held)


def acquire(
    device: str,
    who: str,
    *,
    owner: str | None = None,
    wait_s: float = 0.0,
    on_wait: Callable[[str, float], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> float:
    """Take ``device``'s lease, waiting up to ``wait_s`` seconds: the seconds waited. ``on_wait(holder, seconds
    left)`` is called when the wait starts and then every `SAY_EVERY_S`; the lock is tried every `POLL_S`. `DeviceBusy`
    when it is still held after that; KeyboardInterrupt as soon as ``cancelled()`` says the run is over."""
    t0 = clock()
    said = None
    while not try_acquire(device, who, owner=owner):
        if cancelled is not None and cancelled():
            raise KeyboardInterrupt(f"waiting for {device} was interrupted")
        now = clock()
        left = wait_s - (now - t0)
        if left <= 0:
            raise DeviceBusy(device, holder(device))
        if on_wait is not None and (said is None or now - said >= SAY_EVERY_S):
            said = now
            on_wait(holder(device), left)
        sleep(min(POLL_S, left))
    return clock() - t0


# ------------------------------------------------------------------------------------------------- runs
class RunLeases:
    """What one run holds: its devices, the seconds it has waited for them (``hardware.remote_wait_max`` is a budget
    per run), whether it gave up waiting (later stages do not wait again), and whether it is over (``closed``)."""

    def __init__(self, owner: str | None = None) -> None:
        self.owner = owner or secrets.token_hex(8)
        self.devices: list[str] = []
        self.waited = 0.0
        self.gave_up = False
        self.closed = False
        self.lock = threading.Lock()

    def close(self) -> None:
        with self.lock:
            self.closed = True
            devices, self.devices = self.devices, []
        for device in devices:
            release(device, owner=self.owner)


def open_run(ctx: Any, *, owner: str | None = None) -> RunLeases:
    """``ctx``'s run leases, new when it has none or its last run is closed (a Ctx reused for another run)."""
    with _lock:
        run = ctx._shared.get("leases")
        if run is None or run.closed:
            run = ctx._shared["leases"] = RunLeases(owner)
        return run


def close_run(ctx: Any) -> None:
    """Give back what ``ctx``'s run holds; from now on it takes nothing more (a late stage thread is refused)."""
    run = ctx._shared.get("leases")
    if run is not None:
        run.close()


def for_stage(ctx: Any, backend: str) -> None:
    """Hold the lease of the local GPU ``backend`` runs on until ``ctx``'s run is over (`close_run`), following the
    busy policy. A busy device that may fall back raises an ``unavailable`` EngineError with a ``device_busy`` notice,
    so the engine moves to its next backend (`fallback_notice` completes the notice and warns);
    ``hardware.remote_busy = "fail"`` stops the stage. While it waits, the stage gives up its lane slot and memory
    claim (``ctx.park``, the scheduler's). Outside a run (no `open_run`) nothing is reserved."""
    device = device_id(backend)
    run = ctx._shared.get("leases")
    if device is None or run is None:
        return
    stage = getattr(ctx, "stage", None)
    with run.lock:
        if run.closed:
            raise KeyboardInterrupt(f"{stage or 'run'}: the run was interrupted")
        if device in run.devices:
            return
    from .engines.ports import EngineError  # noqa: PLC0415
    from .engines.remote import policy_from  # noqa: PLC0415

    policy = policy_from(ctx.p)
    owner = run.owner
    who = f"run {owner}"

    def tell(by: str, left: float) -> None:
        msg = f"waiting for the GPU (reserved by {by}); up to {left:.0f} s more (hardware.remote_wait_max)"
        log(f"{stage or 'run'}: {msg}")
        ctx.events.progress(message=msg, stage=stage, force=True)

    def gone() -> bool:
        return run.closed or bool(ctx._shared.get("cancelled"))

    wait_s = max(0.0, policy.wait_max - run.waited) if policy.mode == "wait" and not run.gave_up else 0.0
    # Readmission on leaving park can raise after acquire succeeds, before the run owns the hold.
    try:
        with contextlib.ExitStack() as pending:
            if not try_acquire(device, who, owner=owner):
                if wait_s <= 0:
                    raise DeviceBusy(device, holder(device))
                park = getattr(ctx, "park", None)
                with park(f"lease:{device}") if park is not None else contextlib.nullcontext():
                    t0 = time.monotonic()
                    try:
                        acquire(device, who, owner=owner, wait_s=wait_s, on_wait=tell, cancelled=gone)
                        pending.callback(release, device, owner=owner)
                    finally:
                        run.waited += time.monotonic() - t0
            else:
                pending.callback(release, device, owner=owner)
            with run.lock:
                if gone():
                    raise KeyboardInterrupt(f"{stage or 'run'}: the run was interrupted")
                if device not in run.devices:
                    run.devices.append(device)
                    pending.pop_all()  # close_run now owns this hold
    except DeviceBusy as e:
        run.gave_up = run.gave_up or policy.mode == "wait"
        if policy.mode == "fail":
            err = EngineError(
                "unavailable",
                f"{e} (hardware.remote_busy = fail)",
                fix='re-run when it is free, or set hardware.remote_busy = "wait" or "fallback"',
            )
            err.fallback = False
            raise err from None
        err = EngineError("unavailable", str(e), fix="wait for the other run, or run on the CPU")
        err.notice = {
            "kind": "device_busy",
            "policy": policy.mode,
            "device": device,
            "holder": e.holder,
            "waited_s": round(run.waited),
        }
        raise err from None
    except OSError as e:  # the lease folder cannot be used: run without a lease rather than fail working GPU stages
        if f"dir:{lease_dir()}" not in _warned:
            _warned.add(f"dir:{lease_dir()}")
            log(f"WARNING: GPU lease unavailable ({e}); this run does not reserve the GPU (set RUSHES_LEASE_DIR)")
        return
    warn_gpu_programs(backend)


def fallback_notice(ctx: Any, notice: dict, engine_id: str, req: Any, from_b: str, to_b: str) -> dict:
    """Complete a ``device_busy`` notice for the stage record and qa (frames, a time estimate on ``to_b``), and say it
    loudly: a WARNING line and a warning event (ADR 0011: never a silent fallback to the CPU)."""
    from .engines.remote import _human, _span, cpu_estimate_s  # noqa: PLC0415

    frames, secs = _span(req)
    est = cpu_estimate_s(engine_id, to_b, secs)
    how = (
        f"waited {notice.get('waited_s', 0)} s (hardware.remote_wait_max)"
        if notice.get("policy") == "wait"
        else "hardware.remote_busy = fallback"
    )
    msg = f"the GPU is reserved by another Rushes run ({notice.get('holder')}); {how}; running {engine_id} on {to_b} instead"
    if frames is not None:
        msg += f", {frames} frames"
    if est is not None:
        msg += f", about {_human(est)} at the DESIGN 13 budget (real {to_b} speed can be much slower)"
    out = {**notice, "engine": engine_id, "from": from_b, "to": to_b, "frames": frames, "estimate_s": est, "message": msg}
    stage = getattr(ctx, "stage", None)
    log(f"WARNING: {stage or engine_id}: {msg}")
    ev = getattr(ctx, "events", None)
    if ev is not None:
        ev.notice("warning", msg, fix="wait for the other run to end, or re-run this stage then", stage=stage)
    return out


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
