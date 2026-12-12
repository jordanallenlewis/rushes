"""Runner progress heartbeats for otherwise silent stages."""

import io
import json
import threading
import time

import pytest

from rushes import pipeline
from rushes.events import Events
from rushes.pipeline import Stage, StageFailed, run_stage

from .conftest import has_ffmpeg


def _events(buf: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in buf.getvalue().splitlines()]


def _start(ctx, fn, monkeypatch, *, interval=0.05):
    monkeypatch.setattr(pipeline, "HEARTBEAT_S", interval)
    buf = io.StringIO()
    ctx.events = Events(sinks=[buf], throttle_s=0.0, work_file=False)
    ctx.events.start_run(ctx.outdir, ["slow"], take=str(ctx.take), profile="t")
    stage = Stage("slow", fn, [], [], [], "fake slow stage")
    return buf, stage


class SteppedHeartbeat:
    """Runs the real heartbeat thread on a clock that only the stage moves. ``advance`` returns once the thread has
    looked at the new time and waits again, so no outcome depends on how fast either thread is scheduled."""

    def __init__(self, monkeypatch):
        self.now, self.due, self.released = 0.0, None, False
        self.cond = threading.Condition()
        self.run, self.stop = pipeline._heartbeat, None
        monkeypatch.setattr("rushes.events._clock", lambda: self.now)
        monkeypatch.setattr(pipeline, "_heartbeat", self._heartbeat)

    def _heartbeat(self, ctx, stage, stop, interval):
        self.stop = stop
        self.run(ctx, stage, self, interval)  # stands in for the stop event

    def is_set(self):
        return self.stop.is_set()

    def wait(self, timeout):
        with self.cond:
            self.due = self.now + timeout
            self.cond.notify_all()
            self.cond.wait_for(lambda: self.released or self.now >= self.due)
            self.due = None
        if self.released:
            self.stop.wait()

    def _parked(self):
        assert self.cond.wait_for(lambda: self.due is not None and self.now < self.due, timeout=60), "heartbeat thread hangs"

    def advance(self, seconds):
        with self.cond:
            self._parked()
            self.now += seconds
            self.cond.notify_all()
            self._parked()

    def release(self):
        with self.cond:
            self.released = True
            self.cond.notify_all()


def test_silent_stage_emits_regular_heartbeats(ctx_factory, monkeypatch):
    clock = SteppedHeartbeat(monkeypatch)
    counts = []

    def slow(_ctx):
        try:
            for _ in range(4):
                for seconds in (29, 1):
                    clock.advance(seconds)
                    counts.append(sum(bool(event.get("heartbeat")) for event in _events(buf)))
        finally:
            clock.release()

    ctx = ctx_factory()
    buf, stage = _start(ctx, slow, monkeypatch, interval=30.0)
    assert run_stage(ctx, stage)
    ctx.events.end_run(True, None)

    assert counts == [0, 1, 1, 2, 2, 3, 3, 4]  # one every 30 s, never early
    heartbeats = [event for event in _events(buf) if event.get("heartbeat")]
    assert all(event["type"] == "progress" and event["message"] == "working" for event in heartbeats)


@pytest.mark.parametrize("fails", [False, True])
def test_heartbeat_thread_stops_before_terminal_event(ctx_factory, monkeypatch, fails):
    def finish(_ctx):
        time.sleep(0.12)
        if fails:
            raise StageFailed("expected failure")

    ctx = ctx_factory()
    buf, stage = _start(ctx, finish, monkeypatch)
    assert run_stage(ctx, stage) is not fails
    terminal = "error" if fails else "done"
    before = _events(buf)
    assert before[-1]["type"] == terminal
    time.sleep(0.15)
    assert _events(buf) == before
    ctx.events.end_run(not fails, "slow" if fails else None)


def test_frequent_stage_progress_suppresses_heartbeats(ctx_factory, monkeypatch):
    clock = SteppedHeartbeat(monkeypatch)
    quiet = []

    def busy(ctx):
        try:
            for step in range(1, 16):  # 300 s of work, a report every 20 s: each one restarts the 30 s wait
                clock.advance(20)
                ctx.events.progress(fraction=step / 100, message="encoding")
            quiet.extend(_events(buf))
            clock.advance(29)
            assert _events(buf) == quiet
            clock.advance(1)  # silent for the whole interval now: the thread was awake all along
        finally:
            clock.release()

    ctx = ctx_factory()
    buf, stage = _start(ctx, busy, monkeypatch, interval=30.0)
    assert run_stage(ctx, stage)
    ctx.events.end_run(True, None)
    assert len([event for event in quiet if event["type"] == "progress"]) == 15
    assert not [event for event in quiet if event.get("heartbeat")]
    [heartbeat] = [event for event in _events(buf) if event.get("heartbeat")]
    assert (heartbeat["fraction"], heartbeat["message"]) == (0.15, "encoding")


def test_heartbeat_never_repeats_older_state_after_new_progress(ctx_factory, monkeypatch):
    """Progress reported while the heartbeat is being decided lands after it, not between the check and the event."""
    clock = SteppedHeartbeat(monkeypatch)
    reports = []

    def slow(ctx):
        real = ctx.events.progress

        def progress(**fields):
            if fields.get("heartbeat"):  # decided, not yet written: another thread of the stage reports now
                report = threading.Thread(target=real, kwargs={"message": "encoding", "stage": "slow", "force": True})
                reports.append(report)
                report.start()
                report.join(0.5)  # it has to wait for the heartbeat; without the shared lock it gets in first
            real(**fields)

        monkeypatch.setattr(ctx.events, "progress", progress)
        try:
            clock.advance(30)
            [report] = reports
            report.join()
        finally:
            clock.release()

    ctx = ctx_factory()
    buf, stage = _start(ctx, slow, monkeypatch, interval=30.0)
    assert run_stage(ctx, stage)
    ctx.events.end_run(True, None)
    messages = [event["message"] for event in _events(buf) if event["type"] == "progress"]
    assert messages == ["working", "encoding"]


@pytest.mark.e2e
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_sample_pipeline_has_no_silent_stage_gap(sample_run):
    events = [json.loads(line) for line in (sample_run.out / "work" / "events.ndjson").read_text().splitlines()]
    starts = {event["stage"] for event in events if event["type"] == "start"}
    for stage in starts:
        stage_events = [event for event in events if event.get("stage") == stage and event["type"] not in ("waiting",)]
        assert stage_events[0]["type"] == "start"
        assert stage_events[-1]["type"] in ("done", "error")
        gaps = [right["t"] - left["t"] for left, right in zip(stage_events, stage_events[1:])]
        assert not gaps or max(gaps) <= 60.0, (stage, max(gaps))
