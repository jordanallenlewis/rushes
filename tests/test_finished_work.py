"""Finished work stays finished: a worker that comes or goes never makes a finished stage old (docs/remote-workers.md)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from rushes import pipeline
from rushes.engines import PORTS, builtin_ports
from rushes.engines import remote as rm
from rushes.pipeline import Stage, load_state, run

from .test_remote_preflight import _fake_client, _health, _matte_ctx

# what `rushes setup` writes when the worker is chosen: without it and with only the CPU left, a run stops
CHOSEN = {"hardware.remote": "on", "hardware.missing": "stop", "hardware.remote_cold_start_s": 0, "captions.max_chars": 30}
NAMES = ["cut", "matte", "captions"]
OFF = rm.EngineError("unavailable", "connection refused")


@pytest.fixture
def matte(monkeypatch):
    builtin_ports()
    engine = PORTS["matte"].engines()["matte/birefnet"]
    monkeypatch.setattr(engine, "_probe", lambda backend: backend == "cpu")
    monkeypatch.setattr("rushes.models.model_path", lambda model: Path(f"/{model}"))
    return engine


@pytest.fixture
def ran(monkeypatch) -> list[str]:
    """The stages that ran, in order; cut -> matte, and captions on its own."""
    out: list[str] = []

    def made(name: str):
        def fn(ctx):
            out.append(name)
            ctx.w(f"{name}.json").write_text("{}")

        return fn

    def st(name: str, reads: list[str], inputs: list[str], engine: str | None = None) -> Stage:
        return Stage(name, made(name), reads, inputs, [f"work/{name}.json"], "", module="rushes.pipeline", engine=engine)

    stages = {
        "cut": st("cut", ["cut"], []),
        "matte": st("matte", ["matte", "hardware.accel", "hardware.remote"], ["work/cut.json"], "matte"),
        "captions": st("captions", ["captions"], []),
    }
    monkeypatch.setattr(pipeline, "load_stages", lambda: stages)
    monkeypatch.setattr(pipeline, "stale_reason", lambda p: None)  # the stand-in files follow no artefact schema
    return out


def _worker(monkeypatch, engine, answer=None):
    """The worker as the next run finds it: on with 16 GB, or ``OFF``."""
    return _fake_client(monkeypatch, engine, [answer or _health(engine, models=["birefnet-portrait"], memory=16.0)], [0.0])


def _finish_on_the_worker(ctx_factory, monkeypatch, matte, ran):
    _worker(monkeypatch, matte)
    ctx = _matte_ctx(ctx_factory, **CHOSEN)
    assert run(ctx, only=NAMES) and sorted(ran) == sorted(NAMES)
    ran.clear()
    return load_state(ctx)["stages"]["matte"]


def test_a_caption_change_with_the_worker_off_does_not_redo_the_matte(ctx_factory, monkeypatch, matte, ran):
    before = _finish_on_the_worker(ctx_factory, monkeypatch, matte, ran)
    assert before["chosen"]["engine"] == "matte/birefnet" and before["chosen"]["backend"] == "remote:cuda"
    assert before["chosen"]["params"]["model"] == "portrait" and "precision" in before["chosen"]["material"]
    _worker(monkeypatch, matte, OFF)
    for chars in (20, 25):  # the record outlives every run it serves
        ctx = _matte_ctx(ctx_factory, **{**CHOSEN, "captions.max_chars": chars})
        assert run(ctx, only=NAMES)
        assert ran == ["captions"]
        ran.clear()
    after = load_state(ctx)["stages"]["matte"]
    assert after["key"] == before["key"]


def test_a_changed_model_runs_the_matte_again(ctx_factory, monkeypatch, matte, ran):
    _finish_on_the_worker(ctx_factory, monkeypatch, matte, ran)
    _worker(monkeypatch, matte, OFF)
    ctx = _matte_ctx(ctx_factory, **{**CHOSEN, "hardware.missing": "fallback", "matte.params.model": "general-lite"})
    assert run(ctx, only=NAMES) and ran == ["matte"]
    assert load_state(ctx)["stages"]["matte"]["chosen"]["backend"] == "cpu"  # the device is chosen fresh


@pytest.mark.parametrize("part", ["manifest", "code_material"])
def test_a_new_engine_version_runs_the_matte_again(ctx_factory, monkeypatch, matte, ran, part):
    _finish_on_the_worker(ctx_factory, monkeypatch, matte, ran)
    new = dataclasses.replace(matte.manifest, version="next") if part == "manifest" else {"alpha_health": "next"}
    monkeypatch.setattr(matte, part, new)
    _worker(monkeypatch, matte, OFF)
    ctx = _matte_ctx(ctx_factory, **{**CHOSEN, "hardware.missing": "fallback"})
    assert run(ctx, only=NAMES) and ran == ["matte"]


def test_force_runs_the_matte_again(ctx_factory, monkeypatch, matte, ran):
    _finish_on_the_worker(ctx_factory, monkeypatch, matte, ran)
    _worker(monkeypatch, matte, OFF)
    ctx = _matte_ctx(ctx_factory, **{**CHOSEN, "hardware.missing": "fallback"})
    assert run(ctx, only=["matte"], force=True) and ran == ["matte"]


def test_a_matte_that_must_run_still_stops_when_the_chosen_worker_is_gone(ctx_factory, monkeypatch, matte, ran):
    """The cut changed, so the matte's input will: its finished result does not excuse the missing worker."""
    _finish_on_the_worker(ctx_factory, monkeypatch, matte, ran)
    _worker(monkeypatch, matte, OFF)
    assert run(_matte_ctx(ctx_factory, **{**CHOSEN, "cut.fade_ms": 7}), only=NAMES) is False and ran == []


def test_a_worker_that_appears_does_not_redo_a_finished_cpu_matte(ctx_factory, monkeypatch, matte, ran):
    values = {**CHOSEN, "hardware.missing": "fallback"}
    _worker(monkeypatch, matte, OFF)
    assert run(_matte_ctx(ctx_factory, **values), only=NAMES)
    ran.clear()
    _worker(monkeypatch, matte)
    assert run(_matte_ctx(ctx_factory, **values), only=NAMES) and ran == []


def test_refine_auto_follows_the_recorded_engine(ctx_factory, monkeypatch, matte):
    """``matte.refine = "auto"`` depends on the engine in front: with the worker gone, the one that ran still decides."""
    st = pipeline.load_stages()["matte"]
    base = {"matte.engine": "auto", "matte.refine": "auto", "bokeh.enabled": True, "stages.skip": []}
    _worker(monkeypatch, matte)
    ctx = _matte_ctx(ctx_factory, **{**CHOSEN, **base})
    monkeypatch.setattr(st, "inputs", [])
    key = pipeline.cache_key(ctx, st)
    record = {"status": "done", "key": key, "chosen": pipeline._engine_choice(ctx, st)}
    assert record["chosen"]["engine"] == "matte/birefnet"
    monkeypatch.setattr(matte, "_probe", lambda backend: False)
    _worker(monkeypatch, matte, OFF)
    assert pipeline.cache_key(ctx, st) != key
    assert pipeline.finished_key(ctx, st, record) == key
