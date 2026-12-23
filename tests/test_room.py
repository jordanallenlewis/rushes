"""Which device has the memory for a model, and what happens when none has (`rushes.engines.room`)."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from rushes import worker
from rushes.engines import room
from rushes.engines.matte import plan_batch
from rushes.engines.matte_birefnet import batch_frame_mib
from rushes.engines.ports import EngineCtx, EngineError, FnEngine, Manifest

BIREFNET = "matte/birefnet"


def _need(model: str) -> float:
    return room.need_mib(BIREFNET, {"model": model, "precision": "fp16"}, "cuda")


_OPEN: list = []


@pytest.fixture(autouse=True)
def _no_children_left():
    yield
    while _OPEN:
        _OPEN.pop()._warm_children.clear()


def _worker(tmp_path: Path, free, monkeypatch):  # noqa: ANN001, ANN202
    """A worker on a fake card; ``free()`` is what it has left. Its children are only names."""
    w = worker.Worker(token="t" * 20, root=tmp_path, vram_probe=lambda _b: {"free_mib": free(), "used_mib": 0, "total_mib": 1})
    _OPEN.append(w)
    started: list[str] = []

    class Child(SimpleNamespace):
        alive = True

    def new(key, eid, backend, params):  # noqa: ANN001, ANN202
        started.append(params["model"])
        process = SimpleNamespace(is_alive=lambda: child.alive)
        child = Child(key=key, busy=True, process=process, last_used=0.0, cancel=threading.Event())
        return child

    def stop(child, *, graceful=True):  # noqa: ANN001, ANN202, ARG001
        child.alive = False
        with w._warm_lock:
            if child in w._warm_children:
                w._warm_children.remove(child)

    monkeypatch.setattr(w, "_new_warm_child", new)
    monkeypatch.setattr(w, "_stop_warm_child", stop)
    monkeypatch.setattr(room, "SETTLE_S", 0.0)
    return w, started


def _take(w, model: str, *, must_fit: bool, log=lambda _s: None):  # noqa: ANN001, ANN202
    params = {"model": model, "precision": "fp16"}

    def admit() -> str | None:
        return w.room.admit(
            _need(model), "cuda", others=w._others_hold_memory, must_fit=must_fit, check=lambda: None, log=log, pause=0.01
        )

    return w._take_warm_child((model,), BIREFNET, "cuda", params, admit)[0]


@pytest.mark.parametrize(
    ("free", "fits", "batch"),
    [(5600, {"portrait", "general-lite"}, 1), (7500, {"portrait", "general-lite"}, 1), (13150, {"portrait", "general-lite"}, 3)],
    ids=["6 GB", "8 GB", "16 GB"],
)
def test_a_model_that_does_not_fit_is_refused_before_it_loads(tmp_path, monkeypatch, free, fits, batch):
    w, started = _worker(tmp_path, lambda: free, monkeypatch)
    for model in ("hr-matting", "portrait", "general-lite"):
        if model in fits:
            _take(w, model, must_fit=True)
        else:
            with pytest.raises(EngineError) as e:
                _take(w, model, must_fit=True)
            assert e.value.kind == "oom" and "14.7 GB of free graphics memory" in e.value.message
            _take(w, model, must_fit=False)  # nowhere else to go: it tries, as before
            assert started.pop() == model
    assert set(started) == fits
    assert plan_batch(4, free_mib=free, frame_mib=batch_frame_mib(1024, "fp16"))[0] == batch


def test_a_job_that_can_never_fit_is_told_so_before_it_queues(tmp_path, monkeypatch):
    w, _ = _worker(tmp_path, lambda: 13150, monkeypatch)
    assert w.room.hopeless(_need("hr-matting"), "cuda") is None  # nothing seen yet
    _take(w, "portrait", must_fit=False)
    assert "12.8 GB is free" in w.room.hopeless(_need("hr-matting"), "cuda")
    assert w.room.hopeless(_need("portrait"), "cuda") is None and w.room.hopeless(0.0, "cuda") is None


def test_the_second_job_waits_for_the_memory_of_the_first(tmp_path, monkeypatch):
    left = [7000]
    w, started = _worker(tmp_path, lambda: left[0], monkeypatch)
    first = _take(w, "portrait", must_fit=False)
    left[0] = 2000
    said, second = [], []
    t = threading.Thread(target=lambda: second.append(_take(w, "general-lite", must_fit=True, log=said.append)))
    t.start()
    t.join(0.3)
    assert t.is_alive() and started == ["portrait"] and len(said) == 1 and "waiting for the other jobs" in said[0]
    left[0] = 7000
    w._release_warm_child(first)  # done: its process still holds the memory until it is ended
    t.join(5)
    assert second and started == ["portrait", "general-lite"]


def test_a_gpu_memory_error_is_out_of_memory():
    def full(_req, _ctx):  # noqa: ANN001, ANN202
        raise RuntimeError("bfc_arena.cc:360 Available memory of 472987136 is smaller than requested bytes of 1644167168")

    def broken(_req, _ctx):  # noqa: ANN001, ANN202
        raise RuntimeError("no kernel image is available")

    manifest = Manifest("toy/x", "toy", "1", "MIT", "inproc", ("cuda",), params_schema={})
    for fn, kind in ((full, "oom"), (broken, "unavailable")):
        with pytest.raises(EngineError) as e:
            FnEngine(manifest, fn).run(None, EngineCtx("cuda", Path(), {}, lambda _s: None))
        assert e.value.kind == kind


def test_only_measured_models_are_refused():
    assert room.need_mib("skin/torch", {}, "cuda") == 0.0
    assert room.need_mib(BIREFNET, {"model": "portrait"}, "cpu") == 0.0
    assert room.need_mib(BIREFNET, {"model": "auto"}, "cuda") == 0.0
