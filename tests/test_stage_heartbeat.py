"""Runner progress heartbeats for otherwise silent stages."""

import io
import json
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


def test_silent_stage_emits_regular_heartbeats(ctx_factory, monkeypatch):
    interval = 0.05

    def slow(_ctx):
        time.sleep(0.3)

    ctx = ctx_factory()
    buf, stage = _start(ctx, slow, monkeypatch, interval=interval)
    assert run_stage(ctx, stage)
    ctx.events.end_run(True, None)

    stage_events = [event for event in _events(buf) if event.get("stage") == "slow"]
    heartbeats = [event for event in stage_events if event.get("heartbeat")]
    assert heartbeats
    assert all(event["type"] == "progress" and event["message"] == "working" for event in heartbeats)
    gaps = [right["t"] - left["t"] for left, right in zip(stage_events, stage_events[1:])]
    assert max(gaps) <= interval * 2.5 + 0.4  # slack for a loaded box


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
    def busy(ctx):
        deadline = time.monotonic() + 0.3
        fraction = 0.0
        while time.monotonic() < deadline:
            fraction += 0.01
            ctx.events.progress(fraction=fraction, message="encoding")
            time.sleep(0.02)

    ctx = ctx_factory()
    buf, stage = _start(ctx, busy, monkeypatch)
    assert run_stage(ctx, stage)
    ctx.events.end_run(True, None)
    assert not [event for event in _events(buf) if event.get("heartbeat")]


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
