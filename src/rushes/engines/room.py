"""Whether a job for a graphics card has the memory it needs there, across the steps of a run.

A job says what one frame of its model needs (`need_mib`); a device admits it against what is free on it at that moment
(`Gate.admit`). While other jobs hold the memory the job waits for them. When nothing of Rushes holds any and there is
still too little, a job that has somewhere else to go (another device, or a smaller model: ``EngineCtx.must_fit``) is
refused before its model loads, as ``oom``; any other job starts with the smallest batch, as before. The processor comes
last. Nothing here knows a computer or a card, and nothing here changes a picture or a key.

Invariants:
- A job is refused before its model loads, and only when it has somewhere else to go. Test: tests/test_room.py::test_a_model_that_does_not_fit_is_refused_before_it_loads
- A job waits while other jobs hold the memory it needs. Test: tests/test_room.py::test_the_second_job_waits_for_the_memory_of_the_first
- A GPU runtime's memory error counts as out of memory. Test: tests/test_room.py::test_a_gpu_memory_error_is_out_of_memory
- Concurrent loads leave one margin and count resident memory once. Test: tests/test_room.py::test_reserve_before_loading
- Unknown free memory only admits one conservative load. Test: tests/test_room.py::test_unknown_memory
"""

from __future__ import annotations

import contextlib
import math
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

SETTLE_S = 3.0  # a process that just ended gives its GPU memory back within this time
_FULL = ("available memory of", "failed to allocate memory", "out of memory", "outofmemory")


def memory_full(error: BaseException | str) -> bool:
    """The GPU had no memory left. ONNX Runtime raises a plain ``RuntimeError`` for it."""
    text = (error if isinstance(error, str) else f"{type(error).__name__}: {error}").lower()
    return any(t in text for t in _FULL)


def need_mib(engine_id: str, params: Mapping[str, Any], backend: str) -> float:
    """Free GPU memory one frame of the model needs, or 0 when nobody measured it: a manifest's ``mem_gb`` is main
    memory for some engines, so it refuses no job."""
    if engine_id != "matte/birefnet":
        return 0.0
    from ..hardware import model_backend  # noqa: PLC0415
    from .matte import VRAM_MARGIN_MIB  # noqa: PLC0415
    from .matte_birefnet import INPUT_SIZE, batch_frame_mib  # noqa: PLC0415

    size = INPUT_SIZE.get(str(params.get("model") or ""))
    if size is None or model_backend(backend) != "cuda":
        return 0.0
    precision = str(params.get("precision") or "auto")
    return batch_frame_mib(size, "fp16" if precision == "auto" else precision) + VRAM_MARGIN_MIB


def _gb(mib: float) -> str:
    return f"{mib / 1024:.1f} GB"


@dataclass(eq=False)
class Claim:
    """One peak in MiB, excluding the common graphics margin."""

    peak: float
    _cv: threading.Condition
    _resident: float = 0
    pid: int | None = None

    def resident(self, mib: float) -> None:
        """Report only memory attributed to this job and already visible in the device reading."""
        if not math.isfinite(mib) or mib < 0:
            raise ValueError("Invalid memory reading.")
        with self._cv:
            self._resident = mib
            self._cv.notify_all()


class Reservations:
    """Loads within this process. Across runs the existing device lease still applies.

    Use 'cpu' for RAM. On a shared-memory device reserve the combined peak there only once.
    """

    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._loads: dict[str, list[Claim]] = {}

    def pending(self, backend: str) -> float:
        """Deduct from measured free memory. Resident allocations already reduced that reading."""
        with self._cv:
            loads = self._loads.get(backend, ())
            if any(job.pid and job.peak for job in loads):
                from ..hardware import gpu_programs

                # Only a PID-specific measurement identifies a child's allocations. A global change in
                # free memory could be another program's. Without attribution keep the claim pending.
                found = {p["pid"]: p["mib"] for p in gpu_programs(backend)}
                for job in loads:
                    if job.pid:
                        job._resident = found.get(job.pid, 0)
            return sum(max(0, job.peak - job._resident) for job in loads)

    def claimed(self, backend: str) -> float:
        """Deduct from the Rushes allowance, which includes resident memory."""
        with self._cv:
            return sum(max(job.peak, job._resident) for job in self._loads.get(backend, ()))

    def _unknown(self, backend: str) -> bool:
        return any(not job.peak for job in self._loads.get(backend, ()))

    @contextlib.contextmanager
    def worker(self, backend: str) -> Iterator[Claim]:
        """The gate books a worker claim on admission. Always drop it on cancellation, failure or completion."""
        claim = Claim(0, self._cv)
        try:
            yield claim
        finally:
            with self._cv:
                loads = self._loads.get(backend, [])
                if claim in loads:
                    loads.remove(claim)
                    self._cv.notify_all()

    @contextlib.contextmanager
    def hold(
        self,
        backend: str,
        peak_mib: float,
        free: Callable[[str], int | None],
        *,
        limit_mib: float | None = None,
        wait_s: float = 0,
        conservative: bool = False,
        check: Callable[[], None] | None = None,
    ) -> Iterator[Claim]:
        """Check raw free memory and claim the peak atomically. Wait up to wait_s, checking for cancellation."""
        from .matte import VRAM_MARGIN_MIB

        if not math.isfinite(peak_mib) or peak_mib <= 0:
            raise ValueError("A known memory requirement is needed.")
        margin = 0 if backend == "cpu" else VRAM_MARGIN_MIB
        deadline = time.monotonic() + wait_s
        claim = Claim(peak_mib, self._cv)
        with self._cv:
            while True:
                if check:
                    check()
                pending = self.pending(backend)
                reading = free(backend)
                fits = (
                    conservative and not self._loads.get(backend)
                    if reading is None
                    else not self._unknown(backend) and reading - pending >= peak_mib + margin
                )
                if fits and (limit_mib is None or self.claimed(backend) + peak_mib <= limit_mib):
                    self._loads.setdefault(backend, []).append(claim)
                    break
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("There is too little free memory. Close other programs or try again later.")
                self._cv.wait(min(left, 0.25))
        try:
            yield claim
        finally:
            with self._cv:
                self._loads[backend].remove(claim)
                self._cv.notify_all()


reservations = Reservations()


class Gate:
    """The memory of one device. ``free()``: MiB free on it now, or None when it cannot be read."""

    def __init__(self, free: Callable[[str], int | None]):
        self.free = free
        self.alone: dict[str, int] = {}  # what was free while no job of Rushes held any
        self._lock = threading.Lock()

    def seen(self, backend: str, free: int | None) -> None:
        if free is not None:
            with self._lock:
                self.alone[backend] = free

    def hopeless(self, need: float, backend: str) -> str | None:
        """Why waiting for the other jobs is no use: there was too little even without them. None: it may fit."""
        with self._lock:
            most = self.alone.get(backend)
        return _why(need, most) if need and most is not None and most < need else None

    def admit(
        self,
        need: float,
        backend: str,
        *,
        others: Callable[[], bool],
        must_fit: bool,
        check: Callable[[], None],
        log: Callable[[str], None],
        pause: float = 0.25,
        claim: Claim | None = None,
    ) -> str | None:
        """Blocks until ``need`` fits or no other job holds memory (``others``). None: start; else why it may not."""
        from .matte import VRAM_MARGIN_MIB

        said, since = False, time.monotonic()
        with reservations._cv:
            loads = reservations._loads.setdefault(backend, [])
            if claim is not None and claim in loads:  # a retry starts with fresh readings
                loads.remove(claim)
                claim.pid, claim._resident = None, 0
        while True:
            check()
            active = others()  # may release idle sessions, outside the shared lock
            with reservations._cv:
                busy = active or bool(loads)
                pending = reservations.pending(backend)
                free = self.free(backend)
                if not busy:
                    self.seen(backend, free)
                available = None if free is None else max(0, free - pending)
                fits = need and available is not None and available >= need and not reservations._unknown(backend)
                if fits or (not busy and (not need or available is None or not must_fit)):
                    if claim is not None:
                        claim.peak = max(0, need - VRAM_MARGIN_MIB)
                        loads.append(claim)
                    return None
            if busy:
                since = time.monotonic()
                if not said:
                    why = _why(need, available) if need and available is not None else "memory needs are unknown"
                    log(f"queued: {why}; waiting for the other jobs on it")
                    said = True
            elif available is not None and time.monotonic() - since >= SETTLE_S:
                return _why(need, available)
            time.sleep(pause)


def _why(need: float, free: float) -> str:
    return f"it needs about {_gb(need)} of free graphics memory and {_gb(free)} is free"
