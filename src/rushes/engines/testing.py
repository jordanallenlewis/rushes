"""Fake engines and the engine contract every adapter and third-party engine must pass on CPU without weights.

Invariants:
- The flaky GPU fixture reports negative inputs as bad input before simulating driver failure. Test: tests/test_engines.py::test_bad_input_does_not_fall_back
- The exception fixture must simulate GPU memory exhaustion on request. Test: tests/test_engines.py::test_inproc_exception_on_cpu_propagates_and_gpu_oom_maps
"""

from __future__ import annotations

import contextlib
import dataclasses
import gc
import json
import os
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema

from .ports import EngineCtx, EngineError, Manifest, Port, ProviderCreationError, is_permissive

FAKE_PORT: Port = Port("fake", core=False)
WORKER_TEST_PORT: Port = Port("workertest", core=False)

_GAIN = {"gain": {"type": "integer", "minimum": 1, "default": 1, "description": "Multiplier applied to the value."}}


@dataclass(frozen=True)
class FakeReq:
    value: int


@dataclass(frozen=True)
class FakeRes:
    ok: bool
    value: int
    backend: str


@dataclass(frozen=True)
class WorkerIsolationReq:
    action: str = "normal"
    seconds: float = 0.0


@dataclass(frozen=True)
class WorkerIsolationRes:
    pid: int
    started: float
    ended: float
    loads: int = 0


_WORKER_LOADS = 0
_WORKER_PARAMS = {"variant": {"type": "string", "default": "default"}}


@WORKER_TEST_PORT.engine("workertest/isolation", licence="MIT", backends=("cuda", "cpu"), params=_WORKER_PARAMS, version="1")
def worker_isolation(req: WorkerIsolationReq, ctx: EngineCtx) -> WorkerIsolationRes:
    """Pickle-safe worker-process probe used by the isolation contract tests."""
    global _WORKER_LOADS  # noqa: PLW0603 - deliberately models a process-local loaded session

    if _WORKER_LOADS == 0:
        _WORKER_LOADS += 1
    started = time.monotonic()
    if req.action == "crash":
        os._exit(23)
    if req.action == "slow_crash":  # the pipe is gone before the process is, as on a busy machine
        for item in gc.get_objects():
            if type(item).__name__ in ("Connection", "PipeConnection"):
                with contextlib.suppress(OSError):
                    item.close()
        time.sleep(req.seconds)
        os._exit(23)
    if req.action == "stderr_crash":
        print("second-job-stderr", file=sys.stderr, flush=True)
        os._exit(23)
    if req.action == "stderr":
        print("first-job-stderr", file=sys.stderr, flush=True)
    if req.action == "oom":
        raise EngineError("oom", "fake worker out of memory")
    if req.action == "bad_input":
        raise EngineError("bad_input", "fake bad input")
    if req.action in ("provider_once", "provider_always"):
        from ..events import tick  # noqa: PLC0415 - only the isolated-worker fixture needs progress

        marker = ctx.scratch.parent / "provider-failed-once"
        if req.action == "provider_always" or not marker.exists():
            tick(2, force=True)
            marker.write_text("failed", encoding="utf-8")
            (ctx.scratch / "partial").write_text("discard me", encoding="utf-8")
            ctx.log("fake provider creation failed")
            if ctx.diagnostics is not None:
                ctx.diagnostics({"provider_failure_pid": os.getpid()})
            raise ProviderCreationError("unavailable", "fake provider unavailable")
        marker.unlink()
        tick(1, force=True)
        tick(3, force=True)
        if (ctx.scratch / "partial").exists():
            raise EngineError("failed", "the retry kept output from its first attempt")
    if req.action == "atexit_crash":  # a runtime that dies in interpreter teardown (CTranslate2 + CUDA on Windows)
        import atexit

        atexit.register(os._exit, 23)
    if req.action == "stuck":
        time.sleep(max(30.0, req.seconds))
    ctx.log("child log")
    if ctx.warn is not None:
        ctx.warn("child warning")
    if ctx.diagnostics is not None:
        ctx.diagnostics({"child": os.getpid()})
    if req.action == "locked":
        gate = ctx.infer_lock
        if gate is not None:
            with gate:
                started = time.monotonic()
                time.sleep(req.seconds)
                ended = time.monotonic()
        else:
            time.sleep(req.seconds)
            ended = time.monotonic()
    else:
        time.sleep(req.seconds)
        ended = time.monotonic()
    return WorkerIsolationRes(os.getpid(), started, ended, _WORKER_LOADS)


def _compute(req: FakeReq, ctx: EngineCtx) -> FakeRes:
    if req.value < 0:
        raise EngineError("bad_input", f"value must be >= 0, got {req.value}")
    return FakeRes(ok=True, value=req.value * int(ctx.params.get("gain", 1)), backend=ctx.backend)


@FAKE_PORT.engine("fake/ok", licence="MIT", backends=("cpu",), params=_GAIN)
def fake_ok(req: FakeReq, ctx: EngineCtx) -> FakeRes:
    return _compute(req, ctx)


@FAKE_PORT.engine("fake/flaky-gpu", licence="Apache-2.0", backends=("cuda", "cpu"), params=_GAIN)
def fake_flaky_gpu(req: FakeReq, ctx: EngineCtx) -> FakeRes:
    """Listed for CUDA, probes fine, then fails at run time on anything but CPU (a driver mismatch)."""
    if req.value >= 0 and ctx.backend != "cpu":
        raise EngineError("unavailable", f"fake driver mismatch on {ctx.backend}")
    return _compute(req, ctx)


@FAKE_PORT.engine("fake/raises-on-gpu", licence="MIT", backends=("cuda", "cpu"), params=_GAIN)
def fake_raises_on_gpu(req: FakeReq, ctx: EngineCtx) -> FakeRes:
    """Raises a plain runtime error on any GPU backend (an out-of-memory one when params.oom is set)."""
    if ctx.backend != "cpu":
        if ctx.params.get("oom"):
            raise type("OutOfMemoryError", (RuntimeError,), {})("fake GPU out of memory")
        raise RuntimeError(f"fake driver error on {ctx.backend}")
    if req.value < -1:
        raise RuntimeError("a bug on CPU stays a bug")
    return _compute(req, ctx)


def _normal(res: Any, scratch: Path) -> str:
    if dataclasses.is_dataclass(res) and not isinstance(res, type):
        res = dataclasses.asdict(res)
    text = json.dumps(res, sort_keys=True, default=str)
    for folder in (scratch.resolve(), scratch):  # as JSON writes it (Windows: two backslashes), long or short name
        text = text.replace(json.dumps(str(folder))[1:-1], "<scratch>")
    return text


def engine_contract(engine: Any, sample_req: Any) -> None:
    """Assert the manifest is well formed, probes never raise, and a CPU run is deterministic. Raises AssertionError."""
    m = engine.manifest
    assert isinstance(m, Manifest), "manifest must be a rushes.engines.Manifest"
    assert m.family and m.id.startswith(m.family + "/"), f"id {m.id!r} must be <family>/<name>"
    assert m.version, "version must be set"
    assert m.isolation in ("inproc", "subprocess"), f"isolation {m.isolation!r}"
    assert m.isolation == "subprocess" or is_permissive(m.licence), f"{m.licence} engines must run as a subprocess"
    assert m.backends and m.backends[-1] == "cpu", "backends must end with cpu (the tested baseline)"
    assert m.unit in ("whole", "range"), f"unit {m.unit!r}"
    assert m.overlap_s >= 0 and (m.unit == "range" or m.overlap_s == 0), "overlap_s is for range engines only"
    assert m.mem_gb > 0, "mem_gb must be positive"
    jsonschema.Draft202012Validator.check_schema(m.params_schema)
    for b in (*m.backends, "no-such-backend"):
        try:
            r = engine.probe(b)
        except Exception as e:  # noqa: BLE001
            raise AssertionError(f"probe({b!r}) raised {e!r}; probes never raise") from e
        assert isinstance(r, bool), f"probe({b!r}) returned {r!r}, not a bool"
    assert engine.probe("no-such-backend") is False, "probe must refuse unknown backends"
    assert engine.probe("cpu") is True, "cpu must always be available"
    params = m.param_defaults()
    jsonschema.validate(params, m.params_schema)
    with tempfile.TemporaryDirectory() as d:
        outs = []
        for k in ("a", "b"):
            scratch = Path(d) / k
            scratch.mkdir()
            res = engine.run(sample_req, EngineCtx(backend="cpu", scratch=scratch, params=dict(params), log=lambda s: None))
            assert res is not None, "run returned nothing"
            outs.append(_normal(res, scratch))
        assert outs[0] == outs[1], "two CPU runs of the same request differ"
