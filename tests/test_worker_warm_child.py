from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from rushes import worker as worker_module
from rushes.engines.ports import EngineError
from rushes.engines.remote import PROTOCOL, PROTOCOL_MINOR, decode_value, encode_value
from rushes.engines.testing import WorkerIsolationReq, WorkerIsolationRes
from rushes.worker import VramPolicy, Worker

TOKEN = "test-token-0123456789"
ENGINE = "workertest/isolation"


def _worker(tmp_path: Path, *, policy: VramPolicy | None = None, probe=None) -> Worker:  # noqa: ANN001
    return Worker(token=TOKEN, root=tmp_path / "worker", engines=[ENGINE], vram_policy=policy, vram_probe=probe)


def _run(
    worker: Worker,
    jid: int,
    req: WorkerIsolationReq,
    *,
    params: dict | None = None,
    emit=None,
) -> tuple[dict, WorkerIsolationRes]:
    result = worker.run(
        {
            "rushes_worker": PROTOCOL,
            "rushes_worker_minor": PROTOCOL_MINOR,
            "job": f"{jid:032x}",
            "lease_s": 20.0,
            "engine": ENGINE,
            "version": "1",
            "backend": "cuda",
            "params": params or {},
            "req": encode_value(req, {}),
        },
        emit or (lambda _line: None),
    )
    decoded = decode_value(result["res"], lambda *_: None, ("rushes.",))
    assert isinstance(decoded, WorkerIsolationRes)
    return result, decoded


def _gone(pid: int, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


def test_many_jobs_reuse_one_loaded_child(tmp_path):
    worker = _worker(tmp_path)
    try:
        results = [_run(worker, i + 1, WorkerIsolationReq())[1] for i in range(8)]
        assert len({result.pid for result in results}) == 1
        assert {result.loads for result in results} == {1}
    finally:
        pid = results[0].pid
        worker.close()
    assert _gone(pid)


def test_new_configuration_ends_the_idle_child_first(tmp_path):
    worker = _worker(tmp_path)
    try:
        first = _run(worker, 1, WorkerIsolationReq(), params={"variant": "a"})[1]
        second = _run(worker, 2, WorkerIsolationReq(), params={"variant": "b"})[1]
        assert second.pid != first.pid
        assert _gone(first.pid)
    finally:
        worker.close()


def test_idle_timeout_ends_a_warm_child(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_WORKER_CHILD_IDLE_S", "0.1")
    worker = _worker(tmp_path)
    try:
        pid = _run(worker, 1, WorkerIsolationReq())[1].pid
        assert _gone(pid, 3.0)
        deadline = time.monotonic() + 3.0  # the reaper clears the key just after the process is gone
        while worker.sessions.key is not None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert worker.sessions.key is None
    finally:
        worker.close()


def test_zero_idle_timeout_disables_reuse(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_WORKER_CHILD_IDLE_S", "0")
    worker = _worker(tmp_path)
    try:
        first = _run(worker, 1, WorkerIsolationReq())[1]
        assert _gone(first.pid)
        second = _run(worker, 2, WorkerIsolationReq())[1]
        assert second.pid != first.pid
        assert _gone(second.pid)
    finally:
        worker.close()


def test_cancelled_child_is_not_reused(tmp_path, monkeypatch):
    monkeypatch.setattr(worker_module, "CANCEL_GRACE_S", 0.05)
    worker = _worker(tmp_path)
    errors: list[BaseException] = []

    def stuck() -> None:
        try:
            _run(worker, 1, WorkerIsolationReq("stuck"))
        except BaseException as error:  # noqa: BLE001
            errors.append(error)

    thread = threading.Thread(target=stuck)
    thread.start()
    deadline = time.monotonic() + 4
    child_pid = 0
    while time.monotonic() < deadline:
        with worker._warm_lock:
            child_pid = worker._warm_children[0].process.pid if worker._warm_children else 0
        if child_pid:
            break
        time.sleep(0.01)
    worker.cancel_job(f"{1:032x}")
    thread.join(5)
    try:
        assert errors and isinstance(errors[0], EngineError)
        assert child_pid and _gone(child_pid)
        assert _run(worker, 2, WorkerIsolationReq())[1].pid != child_pid
    finally:
        worker.close()


@pytest.mark.parametrize("action", ["crash", "oom"])
def test_crash_and_oom_end_the_child_then_a_new_job_works(tmp_path, action):
    worker = _worker(tmp_path)
    try:
        with pytest.raises(EngineError):
            _run(worker, 1, WorkerIsolationReq(action))
        _, result = _run(worker, 2, WorkerIsolationReq())
        assert result.loads == 1
    finally:
        worker.close()


def test_ordinary_engine_error_keeps_the_child(tmp_path):
    worker = _worker(tmp_path)
    try:
        with pytest.raises(EngineError) as found:
            _run(worker, 1, WorkerIsolationReq("bad_input"))
        assert found.value.kind == "bad_input"
        with worker._warm_lock:
            pid = worker._warm_children[0].process.pid
        result = _run(worker, 2, WorkerIsolationReq())[1]
        assert result.pid == pid and result.loads == 1
    finally:
        worker.close()


def test_provider_creation_failure_retries_in_a_fresh_child(tmp_path):
    worker = _worker(tmp_path)
    lines = []
    try:
        _, result = _run(worker, 1, WorkerIsolationReq("provider_once"), emit=lines.append)
        first_pid = next(line["diagnostics"]["provider_failure_pid"] for line in lines if "diagnostics" in line)
        assert result.pid != first_pid
        assert result.loads == 1
        assert _gone(first_pid)
        assert [line["frames"] for line in lines if "frames" in line] == [2, 3]
        assert any("retrying once in a fresh child" in line.get("log", "") for line in lines)
        assert any("provider_retry" in line.get("diagnostics", {}) for line in lines)
    finally:
        worker.close()


def test_provider_creation_failure_only_retries_once(tmp_path):
    worker = _worker(tmp_path)
    try:
        with pytest.raises(EngineError) as found:
            _run(worker, 1, WorkerIsolationReq("provider_always"))
        assert found.value.kind == "unavailable"
        assert found.value.message == "fake provider unavailable"
    finally:
        worker.close()


def test_cancelled_provider_creation_failure_is_not_retried(tmp_path):
    worker = _worker(tmp_path)
    lines = []

    def cancel_on_failure(line):  # noqa: ANN001
        lines.append(line)
        if line.get("log") == "fake provider creation failed":
            worker.cancel_job(f"{1:032x}")

    try:
        with pytest.raises(EngineError, match="ended the job"):
            _run(worker, 1, WorkerIsolationReq("provider_always"), emit=cancel_on_failure)
        failures = [line for line in lines if "provider_failure_pid" in line.get("diagnostics", {})]
        assert len(failures) == 1
        assert not any("provider_retry" in line.get("diagnostics", {}) for line in lines)
    finally:
        worker.close()


def test_keep_warm_none_ends_the_child(tmp_path):
    worker = _worker(tmp_path, policy=VramPolicy(keep_warm="none"))
    try:
        result, child = _run(worker, 1, WorkerIsolationReq())
        assert result["vram"]["released"] is True
        assert _gone(child.pid)
    finally:
        worker.close()


def test_headroom_pressure_ends_the_child(tmp_path):
    probe = lambda _backend: {"free_mib": 100, "used_mib": 900, "total_mib": 1000, "source": "test"}
    worker = _worker(tmp_path, policy=VramPolicy(headroom_mib=512), probe=probe)
    try:
        result, child = _run(worker, 1, WorkerIsolationReq())
        assert result["vram"]["released"] is True
        assert _gone(child.pid)
    finally:
        worker.close()


def test_second_job_crash_stderr_tail_is_scoped_to_that_job(tmp_path):
    worker = _worker(tmp_path)
    try:
        first = _run(worker, 1, WorkerIsolationReq("stderr"))[1]
        with pytest.raises(EngineError) as found:
            _run(worker, 2, WorkerIsolationReq("stderr_crash"))
        assert "second-job-stderr" in found.value.message
        assert "first-job-stderr" not in found.value.message
        assert _gone(first.pid)
    finally:
        worker.close()


def test_worker_close_stops_warm_children(tmp_path):
    worker = _worker(tmp_path)
    pid = _run(worker, 1, WorkerIsolationReq())[1].pid
    worker.close()
    assert _gone(pid)


def test_child_that_died_while_idle_is_replaced(tmp_path):
    worker = _worker(tmp_path)
    try:
        first = _run(worker, 1, WorkerIsolationReq())[1]
        process = worker._warm_children[0].process
        process.terminate()
        process.join(5)
        assert not process.is_alive()
        assert _run(worker, 2, WorkerIsolationReq())[1].pid != first.pid
    finally:
        worker.close()


def test_the_workers_log_says_why_the_model_did_not_start(tmp_path):
    worker = _worker(tmp_path)
    lines: list[dict] = []
    try:
        with pytest.raises(EngineError):
            _run(worker, 1, WorkerIsolationReq("provider_always"), emit=lines.append)
        said = [line["log"] for line in lines if line.get("log", "").startswith("model provider")]
        assert len(said) == 2 and all("fake provider unavailable" in line for line in said)
    finally:
        worker.close()
