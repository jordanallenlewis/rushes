"""Only complete passes of the bundled sample may contribute a speed."""

import os
import subprocess
import sys
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from rushes import closed, hardware, model_advice, model_choices, model_trial
from rushes.contract import RushesError


def model(job="speech"):
    return next(m for m in model_choices.catalogue() if m.job == job)


@pytest.mark.parametrize(
    "job,duration,timed,score",
    [("speech", 10, True, 18), ("thumbnail", None, True, 3), ("align", 10, False, None)],
)
def test_one_warmup_then_the_median_of_three_complete_passes(monkeypatch, tmp_path, job, duration, timed, score):
    calls = []
    clock = iter([0, 5, 5, 16, 16, 19, 19, 20, 20, 27])
    monkeypatch.setattr(model_trial, "time", SimpleNamespace(perf_counter=lambda: next(clock)))

    def prepare(m, backend, threads, scratch):
        assert (m, backend, threads, scratch) == (model(job), "cuda", 1, tmp_path)
        calls.append("load")
        return lambda: calls.append("work"), "Sample", duration

    module = "sample_picture" if job == "thumbnail" else "sample_audio"
    monkeypatch.setitem(sys.modules, f"rushes.{module}", SimpleNamespace(prepare=prepare))
    cuda = SimpleNamespace(is_initialized=lambda: True, synchronize=lambda: calls.append("done"))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=cuda))
    result = model_trial._measure(model(job), "cuda", 1, tmp_path, timed)
    assert calls == ["load"] + ["work", "done"] * (4 if timed else 1)
    assert result == {"seconds": score, "load": 5 + (11 - 3 if timed else 0), "workload": "Sample"}


def _stand_in(monkeypatch, code):
    original = closed.closed_command

    def launch(command):
        assert command[:4] == [sys.executable, "-P", "-m", "rushes.model_trial"]
        return original([sys.executable, "-P", "-c", code, *command[4:]])

    monkeypatch.setattr(closed, "closed_command", launch)


_CHECK = """
import os, sys
from rushes import model_trial, sample_audio, speech_model, worker

preloaded = []
worker.preload_gpu_runtime = lambda: preloaded.append(True)

def prepare(m, backend, threads, scratch):
    assert preloaded == ([] if backend == "cpu" else [True])
    assert not speech_model.auto_fetch("small.en")
    assert os.getenv("HF_HUB_OFFLINE") == os.getenv("OMP_NUM_THREADS") == "1"
    assert not {"HF_TOKEN", "RUSHES_REMOTE_URL", "RUSHES_SETTINGS"}.intersection(os.environ)
    assert scratch.name.startswith("rushes-trial-")
    try:
        sys.audit("socket.connect", None, None)
    except PermissionError:
        pass
    else:
        raise AssertionError("A sample could open a connection.")
    count = 0
    def check():
        nonlocal count
        count += 1
        if count == 4:
            raise ValueError("private engine detail")
    return check, "Test pass", 10

sample_audio.prepare = prepare
model_trial._child()
"""


def test_child_runs_offline_and_reports_no_score_for_a_check(monkeypatch):
    _stand_in(monkeypatch, _CHECK)
    monkeypatch.setenv("HF_TOKEN", "unused")
    monkeypatch.setenv("RUSHES_REMOTE_URL", "unused")
    result = model_trial.run(model(), "cpu", 1, timed=False, cancel=threading.Event())
    assert result["workload"] == "Test pass"
    assert result["seconds"] is None
    assert result["graphics"] is None and result["ram"] > 0
    assert os.environ["HF_TOKEN"] == "unused"


def test_failure_on_last_pass_gets_no_timing_or_engine_details(monkeypatch):
    _stand_in(monkeypatch, _CHECK)
    with pytest.raises(RushesError, match="could not finish") as err:
        model_trial.run(model(), "cpu", 1, timed=True, cancel=threading.Event())
    assert "private" not in str(err.value)


@pytest.mark.parametrize("reason", ["cancelled", "time limit", "memory limit"])
def test_supervisor_stops_and_reaps_a_stuck_worker(monkeypatch, reason):
    _stand_in(monkeypatch, "import time; time.sleep(30)")
    cancel = threading.Event()
    started = []

    def ram(proc):
        started.append(proc)
        if reason == "cancelled":
            cancel.set()
        return (model_advice.memory(model(), "cpu")[0] + model_trial.OVERHEAD + 1) if reason == "memory limit" else 0

    monkeypatch.setattr(model_trial, "_ram", ram)
    if reason == "time limit":
        clock = SimpleNamespace(monotonic=lambda: 60 if started else 0)
        monkeypatch.setattr(model_trial, "time", clock)
    else:
        monkeypatch.setattr(model_trial, "LIMIT_S", 3)
    with pytest.raises(RushesError, match=reason) as err:
        model_trial.run(model(), "cpu", 1, timed=True, cancel=cancel)
    assert err.value.kind == ("interrupted" if reason == "cancelled" else "stage_failed")
    assert started[0].returncode is not None


@pytest.mark.parametrize("mib", [1024, 2049])
def test_card_limit_counts_only_the_child(monkeypatch, mib):
    _stand_in(monkeypatch, _CHECK if mib == 1024 else "import time; time.sleep(30)")
    monkeypatch.setattr(model_trial, "LIMIT_S", 10)
    seen = threading.Event()
    proc_id = []
    m = next(m for m in model_choices.catalogue() if m.model == "small.en")

    def memory(proc):
        proc_id.append(proc.pid)
        seen.set()
        return 0

    def programs(backend):
        seen.wait(1)
        return [{"pid": proc_id[0], "mib": mib}, {"pid": 0, "mib": 6000}]

    monkeypatch.setattr(model_trial, "_ram", memory)
    monkeypatch.setattr(hardware, "gpu_programs", programs)
    if mib == 1024:
        result = model_trial.run(m, "cuda", 1, timed=False, cancel=threading.Event())
        assert result["graphics"] == mib << 20
    else:
        with pytest.raises(RushesError, match="memory limit"):
            model_trial.run(m, "cuda", 1, timed=True, cancel=threading.Event())


def test_shared_graphics_uses_one_memory_pool(monkeypatch):
    _stand_in(monkeypatch, _CHECK)
    m = next(m for m in model_choices.catalogue() if m.model == "medium.en")
    host, card = model_advice.memory(m, "coreml")
    assert host < card
    monkeypatch.setattr(model_trial, "_ram", lambda _: card + model_trial.OVERHEAD)
    result = model_trial.run(m, "coreml", 1, timed=False, cancel=threading.Event(), shared=True)
    assert result["ram"] == card + model_trial.OVERHEAD
    monkeypatch.setattr(model_trial, "_ram", lambda _: card + model_trial.OVERHEAD + 1)
    with pytest.raises(RushesError, match="memory limit"):
        model_trial.run(m, "coreml", 1, timed=False, cancel=threading.Event(), shared=True)


def test_no_start_for_a_cancelled_sample_or_stale_revision(monkeypatch):
    monkeypatch.setattr(closed, "closed_command", lambda _: pytest.fail("unexpected process"))
    with pytest.raises(RushesError, match="Choose a model"):
        model_trial.run(replace(model(), revision="stale"), "cpu", 1, timed=False, cancel=threading.Event())
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(RushesError, match="cancelled"):
        model_trial.run(model(), "cpu", 1, timed=False, cancel=cancel)


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux counts the parent's memory in ru_maxrss")
def test_the_memory_of_a_sample_leaves_out_the_program_that_started_it():
    held = bytearray(b"x") * (400 << 20)
    code = "from rushes.bench import _peak_rss_gb; print(_peak_rss_gb())"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert len(held) and 0 < float(out) < 0.3
