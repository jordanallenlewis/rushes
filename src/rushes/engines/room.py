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
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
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
    ) -> str | None:
        """Blocks until ``need`` fits or no other job holds memory (``others``). None: start; else why it may not."""
        if not need:
            if not others():
                self.seen(backend, self.free(backend))
            return None
        said, since = False, time.monotonic()
        while True:
            check()
            busy, free = others(), self.free(backend)
            if not busy:
                self.seen(backend, free)
            if free is None or free >= need:
                return None
            if busy:
                since = time.monotonic()
                if not said:
                    log(f"queued: {_why(need, free)}; waiting for the other jobs on it")
                    said = True
            elif not must_fit:
                return None
            elif time.monotonic() - since >= SETTLE_S:
                return _why(need, free)
            time.sleep(pause)


def _why(need: float, free: float) -> str:
    return f"it needs about {_gb(need)} of free graphics memory and {_gb(free)} is free"
