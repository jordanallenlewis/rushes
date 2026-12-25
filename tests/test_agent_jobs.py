"""Long tool calls in the background: progress, pause, stop (rushes_progress, rushes_job)."""

from __future__ import annotations

import json
import os
import sys
import time

import pytest

from rushes.agent import procs, tools
from rushes.agent.jobs import Jobs, _steps
from rushes.contract import RushesError, envelope

RUN = {"take": "take", "background": True}


@pytest.fixture
def jobs(tmp_path, monkeypatch):
    """Jobs whose child is a small program of the test instead of a real run."""
    (tmp_path / "take").mkdir()
    made = Jobs(tmp_path, lambda tool, args, env: f"beside {tool}")

    def child(code: str) -> Jobs:
        def call(tool, args, *, root, timeout, on_start, extra):
            p = procs.popen([sys.executable, "-c", code])
            on_start(p)
            rc = p.wait()
            procs.forget(p)
            return envelope("run", rc == 0, {"rc": rc}, None if rc == 0 else RushesError("stage_failed", "no"))

        monkeypatch.setattr(tools, "call_tool", call)
        return made

    yield child
    procs.stop_all()
    made.close()


def _until(jobs: Jobs, job: str, state: str) -> dict:
    end = time.monotonic() + 15
    while (got := jobs.progress(job)[0])["state"] != state:
        assert time.monotonic() < end, got
        time.sleep(0.05)
    return got


def test_a_job_runs_ends_and_gives_its_result(jobs):
    it = jobs("pass")
    started = it.start("rushes_run", dict(RUN))
    assert started["job"] == "job-1" and started["state"] == "running" and "result" not in started
    got, beside = it.progress("job-1", wait=15)
    assert got["state"] == "done" and got["result"]["data"] == {"rc": 0} and beside == "beside rushes_run"
    assert [j["job"] for j in it.progress()[0]["jobs"]] == ["job-1"]
    with pytest.raises(RushesError):
        it.control("job-1", "stop")  # it is over
    with pytest.raises(RushesError):
        it.progress("job-9")


def test_a_wrong_call_starts_no_job(jobs):
    it = jobs("pass")
    for args in ({"background": True}, {**RUN, "take": "../elsewhere"}, {**RUN, "set": ["llm.provider=x"]}):
        with pytest.raises(RushesError):
            it.start("rushes_run", args)
    assert it.progress()[0]["jobs"] == []


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot pause a process")
def test_pause_resume_and_stop(jobs, tmp_path):
    ticks = tmp_path / "ticks"
    it = jobs(f"import time\nwhile True:\n    open({str(ticks)!r}, 'a').write('.')\n    time.sleep(0.02)")
    it.start("rushes_run", dict(RUN))
    while not ticks.exists():
        time.sleep(0.02)
    assert it.control("job-1", "pause")["state"] == "paused"
    time.sleep(0.2)
    n = ticks.stat().st_size
    time.sleep(0.3)
    assert ticks.stat().st_size == n  # nothing moves
    it.control("job-1", "resume")
    time.sleep(0.3)
    assert ticks.stat().st_size > n
    it.control("job-1", "pause")
    assert it.control("job-1", "stop")["state"] == "stopped"  # a paused run stops too
    got, _ = it.progress("job-1", wait=15)
    assert got["state"] == "stopped" and got["result"]["ok"] is False


def test_a_job_ends_with_the_server(jobs):
    it = jobs("import time; time.sleep(60)")
    it.start("rushes_run", dict(RUN))
    while not procs.live():
        time.sleep(0.02)
    procs.stop_all()
    assert not procs.live()
    _until(it, "job-1", "failed")


def test_progress_holds_only_steps_and_numbers(tmp_path):
    lines = [
        {"type": "run_start", "stages": ["ingest", "transcribe", "cut"], "take": "private"},
        {"type": "start", "stage": "ingest"},
        {"type": "done", "stage": "ingest", "note": "private"},
        {"type": "start", "stage": "transcribe"},
        {"type": "progress", "stage": "transcribe", "fraction": 0.251, "eta_s": 12.34, "message": "private"},
        {"type": "start", "stage": "private"},
        {"type": "notice", "stage": "transcribe", "message": "private"},
    ]
    path = tmp_path / "e.ndjson"
    path.write_text("\n".join(json.dumps(r) for r in lines) + '\n{"type": "progr')
    got = _steps(path)
    assert got == {"steps_done": 1, "steps": 3, "now": [{"step": "transcribe", "part_done": 0.25, "seconds_left": 12.34}]}
    assert _steps(tmp_path / "gone") == {}


@pytest.mark.parametrize(
    ("kind", "stage", "said"),
    [("needs_answer", "plan", "waits for the storyboard"), ("gate_failed", "render", "waits for sign-off")],
)
def test_a_build_that_waits_for_a_person_did_not_fail(jobs, monkeypatch, kind, stage, said):
    it = jobs("pass")
    env = envelope("run", False, {"stages": {stage: "held"}}, RushesError(kind, "look first", stage=stage))
    monkeypatch.setattr(tools, "call_tool", lambda *a, **k: env)
    it.start("rushes_run", dict(RUN))
    assert _until(it, "job-1", said)["state"] == said


@pytest.mark.parametrize(
    ("kind", "stage", "stages"),
    [("stage_failed", "cut", {"render": "held", "cut": "failed"}), ("bad_input", "plan", {"plan": "held"})],
)
def test_a_build_that_failed_waits_for_nobody(jobs, monkeypatch, kind, stage, stages):
    it = jobs("pass")
    env = envelope("run", False, {"stages": stages}, RushesError(kind, "x", stage=stage))
    monkeypatch.setattr(tools, "call_tool", lambda *a, **k: env)
    it.start("rushes_run", dict(RUN))
    assert _until(it, "job-1", "failed")["state"] == "failed"
