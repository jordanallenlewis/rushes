"""Check a reviewed local model in a fresh interpreter, using only the bundled sample.

Like bench, the child owns the engine and reports its own peak resident memory. The
supervisor can stop even a stuck native call and its decoder. The caller reserves
the model allowance plus OVERHEAD before starting the child.
"""

from __future__ import annotations

import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import closed, hardware, model_advice, model_choices, models, procs
from .contract import RushesError
from .model_choices import Model

OVERHEAD = 256 << 20
LIMIT_S = 60
_FAILED = "The model could not finish the sample. Check the installation or try another model."
_MEMORY = "The sample reached its memory limit. Try a smaller model."


def _environment(threads: int) -> dict[str, str]:
    """Keep local cache and device selection. Leave service settings and sign-ins behind."""
    env = closed.page_env()
    for key in ("HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES", "CUDA_DEVICE_ORDER", "RUSHES_DESKTOP"):
        if key in os.environ:
            env[key] = os.environ[key]
    for key in ("HF_HOME", "HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        if key in os.environ:
            env[key] = str(Path(os.environ[key]).expanduser().resolve())
    env.update(
        RUSHES_MODELS=str(models.models_dir().resolve()),
        RUSHES_SERVING="1",  # disables even the default speech model's first-use download
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        OMP_NUM_THREADS=str(threads),
        OPENBLAS_NUM_THREADS=str(threads),
        MKL_NUM_THREADS=str(threads),
    )
    return env


def _offline(event: str, args: tuple) -> None:
    # Also applies on systems without a network namespace.
    if event in ("urllib.Request", "socket.connect", "socket.getaddrinfo", "socket.sendto"):
        raise PermissionError("The sample runs offline.")


def _measure(m: Model, backend: str, threads: int, scratch: Path, timed: bool) -> dict:
    if m.job in ("speech", "align"):
        from .sample_audio import prepare  # noqa: PLC0415
    else:
        from .sample_picture import prepare  # noqa: PLC0415

    start = time.perf_counter()
    run_pass, workload, duration = prepare(m, backend, threads, scratch)
    if not workload or duration is not None and (not math.isfinite(duration) or duration <= 0):
        raise ValueError("Missing sample workload.")
    prepared = time.perf_counter()

    def elapsed() -> float:
        before = time.perf_counter()
        run_pass()  # validates the result, including every repeat
        # ONNX Runtime and CTranslate2 already return completed host data.
        torch = sys.modules.get("torch")
        if torch and backend in ("cuda", "rocm") and torch.cuda.is_initialized():
            torch.cuda.synchronize()
        elif torch and backend == "mps":
            torch.mps.synchronize()
        return time.perf_counter() - before

    warm = elapsed()
    load = prepared - start
    seconds = None
    if timed:
        median = statistics.median(elapsed() for _ in range(3))
        # A lazy engine opens its weights on the first call.
        load += max(0, warm - median)
        seconds = median if duration is None else 60 * median / duration
    return dict(seconds=seconds, load=load, workload=workload)


def _child() -> None:
    sys.addaudithook(_offline)
    from .bench import _peak_rss_gb  # noqa: PLC0415

    job, model, revision, backend, threads, mode = sys.argv[1:]
    m = next(x for x in model_choices.catalogue() if (x.job, x.model, x.revision) == (job, model, revision))
    try:
        if backend != "cpu":
            from .worker import preload_gpu_runtime  # noqa: PLC0415

            preload_gpu_runtime()  # like a worker job, before any ONNX session exists
        doc = _measure(m, backend, int(threads), Path.cwd(), mode == "timed")
    except MemoryError:
        raise SystemExit(2) from None
    peak = _peak_rss_gb()
    doc["ram"] = round(peak * 1e9) if peak else None
    Path("result.json").write_text(json.dumps(doc, allow_nan=False), encoding="utf-8")


def _ram(proc: subprocess.Popen) -> int:
    if not procs.WINDOWS:
        return round(hardware.rss_mb([proc.pid]) * 1e6)
    import ctypes  # noqa: PLC0415

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_uint32),
            ("page_faults", ctypes.c_uint32),
            ("peak_working_set", ctypes.c_size_t),
            ("other", ctypes.c_size_t * 7),
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    handle = ctypes.c_void_p(int(proc._handle))  # type: ignore[attr-defined]
    ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
    return counters.peak_working_set


def _watch(
    proc: subprocess.Popen, backend: str, ram: int, graphics: int, cancel: threading.Event, deadline: float
) -> tuple[int, int]:
    peak_ram = peak_graphics = 0
    stop = threading.Event()

    def sample_card() -> None:
        # A slow driver query must never hold up cancellation or the deadline.
        nonlocal peak_graphics
        while not stop.is_set():
            for row in hardware.gpu_programs(backend):
                if row["pid"] == proc.pid:
                    peak_graphics = max(peak_graphics, row["mib"] << 20)
            stop.wait(0.2)

    if backend == "cuda":
        threading.Thread(target=sample_card, daemon=True).start()
    try:
        while True:
            if cancel.is_set():
                raise RushesError("interrupted", "The sample was cancelled.")
            if time.monotonic() >= deadline:
                raise RushesError("stage_failed", "The sample reached its one-minute time limit. Try a smaller model.")
            peak_ram = max(peak_ram, _ram(proc))
            if peak_ram > ram or peak_graphics > graphics:
                raise RushesError("stage_failed", _MEMORY)
            if proc.returncode is not None:
                return peak_ram, peak_graphics
            try:
                proc.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                pass
    finally:
        stop.set()


def run(m: Model, backend: str, threads: int, *, timed: bool, cancel: threading.Event, shared: bool = False) -> dict:
    """Return seconds per minute (per task for a still), startup seconds and peak bytes. Checks alone get no score."""
    if cancel.is_set():
        raise RushesError("interrupted", "The sample was cancelled.")
    if backend not in hardware.MODEL_BACKENDS or threads < 1 or m not in model_choices.catalogue():
        raise RushesError("bad_input", "Choose a model and a computer from Local models.")
    host, card = model_advice.memory(m, backend)
    limit = (max(host, card) if shared else host) + OVERHEAD
    command = [sys.executable, "-P", "-m", "rushes.model_trial", m.job, m.model, m.revision, backend, str(threads)]
    command.append("timed" if timed else "check")
    deadline = time.monotonic() + LIMIT_S
    try:
        with tempfile.TemporaryDirectory(prefix="rushes-trial-") as scratch, closed.closed_command(command) as child:
            proc = subprocess.Popen(
                child.command,
                cwd=scratch,
                env=_environment(threads),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=os.name == "posix",
                creationflags=procs.start_flags(),
            )
            try:
                procs.put_in_job(proc)
                ram, graphics = _watch(proc, backend, limit, card, cancel, deadline)
            finally:
                if proc.returncode is None:
                    procs._kill_group(proc)
                    proc.wait()
                procs.close_job(proc)
            if proc.returncode:
                raise RushesError("stage_failed", _MEMORY if proc.returncode == 2 else _FAILED)
            doc = json.loads((Path(scratch) / "result.json").read_text(encoding="utf-8"))
            ram = max(ram, doc["ram"] or 0)
            if ram > limit:
                raise RushesError("stage_failed", _MEMORY)
            if timed and not (0 < doc["seconds"] < math.inf):
                raise ValueError("Missing timing.")
            return dict(
                seconds=doc["seconds"], load=doc["load"], workload=doc["workload"], ram=ram or None, graphics=graphics or None
            )
    except (OSError, ValueError, TypeError, KeyError) as e:
        raise RushesError("stage_failed", _FAILED) from e


if __name__ == "__main__":
    _child()
