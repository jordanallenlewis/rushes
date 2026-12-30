from __future__ import annotations

import os
import pickle
import threading
import time
from pathlib import Path

import pytest

from rushes import worker as worker_module
from rushes.engines.ports import EngineError
from rushes.engines.remote import PROTOCOL, PROTOCOL_MINOR, decode_value, encode_value
from rushes.engines.testing import WorkerIsolationReq, WorkerIsolationRes
from rushes.worker import Worker

from .clock import sleep_here
from .programs import alive

TOKEN = "test-token-0123456789"
ENGINE = "workertest/isolation"
_WORKERS: list[Worker] = []


@pytest.fixture(autouse=True)
def _close_workers():  # noqa: ANN202
    yield
    for worker in _WORKERS:
        worker.close()
    _WORKERS.clear()


def _worker(tmp_path: Path) -> Worker:
    worker = Worker(token=TOKEN, root=tmp_path / "worker", engines=[ENGINE])
    _WORKERS.append(worker)
    return worker


def _run(worker: Worker, jid: str, req: WorkerIsolationReq, lines: list[dict] | None = None) -> tuple[dict, WorkerIsolationRes]:
    emitted = [] if lines is None else lines
    result = worker.run(
        {
            "rushes_worker": PROTOCOL,
            "rushes_worker_minor": PROTOCOL_MINOR,
            "job": jid * 32,
            "lease_s": 20.0,
            "engine": ENGINE,
            "version": "1",
            "backend": "cuda",
            "params": {},
            "req": encode_value(req, {}),
        },
        emitted.append,
    )
    decoded = decode_value(result["res"], lambda *_: None, ("rushes.",))
    assert isinstance(decoded, WorkerIsolationRes)
    return result, decoded


def test_gpu_jobs_reuse_a_warm_child_and_forward_events(tmp_path):
    worker = _worker(tmp_path)
    lines: list[dict] = []
    first_result, first = _run(worker, "a", WorkerIsolationReq(), lines)
    _, second = _run(worker, "b", WorkerIsolationReq())
    assert first.pid != os.getpid() and second.pid == first.pid
    assert first.loads == second.loads == 1
    assert alive(first.pid)
    assert {next(iter(line)) for line in lines if line} >= {"log", "warning", "diagnostics"}
    assert {"before", "after_exit", "child_peak", "first_message_s", "child_total_s"} <= set(first_result["vram"])
    assert first_result["vram"]["reused"] is False


def test_cancel_terminates_a_stuck_child(tmp_path, monkeypatch):
    monkeypatch.setattr(worker_module, "CANCEL_GRACE_S", 0.1)
    worker = _worker(tmp_path)
    errors: list[BaseException] = []

    def run() -> None:
        try:
            _run(worker, "c", WorkerIsolationReq("stuck"))
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    thread = threading.Thread(target=run)
    thread.start()
    deadline = time.monotonic() + 5
    while "c" * 32 not in worker.active and time.monotonic() < deadline:
        time.sleep(0.01)
    assert worker.cancel_job("c" * 32)
    thread.join(5)
    assert errors and isinstance(errors[0], EngineError) and "ended the job" in str(errors[0])


def test_crashing_child_is_an_engine_error(tmp_path):
    with pytest.raises(EngineError, match="exited with code 23") as found:
        _run(_worker(tmp_path), "d", WorkerIsolationReq("crash"))
    assert found.value.kind == "failed"


def test_a_child_that_ends_slowly_still_tells_its_exit_code(tmp_path):
    with pytest.raises(EngineError, match="exited with code 23"):
        _run(_worker(tmp_path), "d", WorkerIsolationReq("slow_crash", 2.5))


def test_cross_process_infer_lock_serializes_split_style_inference(tmp_path):
    worker = _worker(tmp_path)
    got: list[WorkerIsolationRes] = []

    def run(jid: str) -> None:
        got.append(_run(worker, jid, WorkerIsolationReq("locked", 0.3))[1])

    threads = [threading.Thread(target=run, args=(jid,)) for jid in ("e", "f")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert len(got) == 2
    got.sort(key=lambda item: item.started)
    assert got[0].ended <= got[1].started


def test_isolation_can_be_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    _, result = _run(_worker(tmp_path), "0", WorkerIsolationReq())
    assert result.pid == os.getpid()


def test_job_tree_removal_retries_transient_permission_errors(tmp_path, monkeypatch):
    calls = []

    def flaky(path):  # noqa: ANN001, ANN202
        calls.append(path)
        if len(calls) < 3:
            raise PermissionError(32, "file is in use")

    monkeypatch.setattr(worker_module.shutil, "rmtree", flaky)
    sleep_here(monkeypatch, lambda seconds: None)
    worker_module._rmtree(tmp_path / "job")
    assert len(calls) == 3


def test_gpu_engine_protocol_dataclasses_are_pickle_safe():
    from rushes.engines.asr import AsrReq, AsrRes
    from rushes.engines.depth import DepthReq, DepthRes
    from rushes.engines.matte import MatteLowBatchReq, MatteLowBatchRes, MatteLowReq, MatteLowRes

    values = [
        AsrReq(Path("audio.wav")),
        AsrRes([], "en"),
        MatteLowReq(Path("proxy.mkv"), 16, 9, 30.0),
        MatteLowRes(Path("alpha.mkv"), 1),
        MatteLowBatchReq([]),
        MatteLowBatchRes([]),
        DepthReq(Path("rush.mkv"), 0, 1, 30.0),
        DepthRes(None, 1),
    ]
    assert [pickle.loads(pickle.dumps(value)) for value in values] == values


def test_a_crash_in_interpreter_teardown_does_not_lose_the_result(tmp_path):
    _, res = _run(_worker(tmp_path), "e", WorkerIsolationReq("atexit_crash"))
    assert res.pid != os.getpid()


class _ClosedPipe:
    """A Windows pipe whose writer is gone: polling raises instead of reporting EOF."""

    def poll(self, timeout: float = 0.0) -> bool:
        raise BrokenPipeError(109, "The pipe has been ended")


def test_a_closed_pipe_reads_as_nothing_pending():
    assert worker_module._pending(_ClosedPipe()) is False


def test_a_child_that_dies_without_a_result_reports_its_exit_code(tmp_path):
    with pytest.raises(EngineError, match=r"exited with code 23 without a result"):
        _run(_worker(tmp_path), "f", WorkerIsolationReq("crash"))


def test_only_one_gpu_child_runs_at_a_time_by_default(tmp_path):
    worker = _worker(tmp_path)
    runs: list[WorkerIsolationRes] = []

    def go(jid: str) -> None:
        runs.append(_run(worker, jid, WorkerIsolationReq("normal", 1.0))[1])

    threads = [threading.Thread(target=go, args=(j,)) for j in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    a, b = sorted(runs, key=lambda r: r.started)
    assert b.started >= a.ended - 0.05
