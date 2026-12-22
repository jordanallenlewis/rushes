"""The device chosen per stage (#93, #56): hardware.where.<stage> moves that stage, and only it, and says when it cannot."""

from __future__ import annotations

import pytest

from rushes.engines import PORTS, builtin_ports
from rushes.pipeline import preflight_plan

from .test_remote_preflight import _fake_client, _health, _matte_ctx, _matte_stage


@pytest.fixture
def matte(monkeypatch):
    builtin_ports()
    engine = PORTS["matte"].engines()["matte/birefnet"]
    monkeypatch.setattr(engine, "_probe", lambda backend: backend == "cpu")
    monkeypatch.setattr("rushes.models.model_path", lambda model: f"/{model}")
    _fake_client(monkeypatch, engine, [_health(engine, models=["birefnet-general-lite"])], [0.0])
    return engine


def _plan(ctx_factory, **values):  # noqa: ANN003, ANN202
    ctx = _matte_ctx(ctx_factory, **values)
    said = []
    ctx.events.notice = lambda level, msg, **k: said.append((level, msg))  # type: ignore[method-assign]
    return preflight_plan(ctx, {"matte": _matte_stage()}, ["matte"])["matte"], said


def test_a_stage_set_to_this_computers_cpu_leaves_the_worker(ctx_factory, matte):
    auto = {"hardware.accel": "auto"}
    assert _plan(ctx_factory, **auto)[0]["backend"] == "remote:cuda"  # auto: the worker, as before
    plan, said = _plan(ctx_factory, **auto, **{"hardware.where.matte": "cpu"})
    assert plan["backend"] == "cpu" and not said
    # another stage's choice does not move this one
    assert _plan(ctx_factory, **auto, **{"hardware.where.skin": "cpu"})[0]["backend"] == "remote:cuda"


def test_a_stage_set_to_the_worker_uses_it_and_never_overrides_remote_off(ctx_factory, matte):
    assert _plan(ctx_factory)[0]["backend"] == "cpu"  # hardware.accel = cpu alone keeps the worker out
    plan, _ = _plan(ctx_factory, **{"hardware.where.matte": "remote"})
    assert plan["backend"] == "remote:cuda"  # chosen for this step: the worker, as hardware.remote = on would
    plan, said = _plan(ctx_factory, **{"hardware.where.matte": "remote", "hardware.remote": "off"})
    assert plan["backend"] == "cpu"
    assert [lv for lv, m in said if "hardware.remote = off" in m and "runs on cpu instead" in m] == ["warning"]


def test_a_stage_set_to_a_gpu_this_computer_lacks_says_so(ctx_factory, matte):
    plan, said = _plan(ctx_factory, **{"hardware.where.matte": "gpu", "hardware.accel": "auto"})
    assert plan["backend"] == "cpu"  # never the worker, which auto would use: "this computer's GPU" was asked for
    assert any(lv == "warning" and "its engine can use no GPU here" in m for lv, m in said)


def test_the_run_endpoint_takes_a_device_per_stage(tmp_path, monkeypatch):
    pytest.importorskip("starlette")
    from rushes.serve import runs
    from rushes.serve.spec import capabilities

    from .test_serve_api import AUTH, make_client

    root = tmp_path / "root"
    (root / "take1").mkdir(parents=True)
    (root / "take1" / "take.mp4").write_bytes(b"\x00" * 10)
    started = []

    def start(self, take, profile, outdir, argv, events=True):  # noqa: ANN001, ANN202
        started.append(argv)
        raise runs.RushesError("locked", "not started in this test")

    monkeypatch.setattr(runs.Runs, "start", start)
    c = make_client(root)
    c.post("/api/takes/take1/run", json={"set": ["hardware.where.matte=cpu"]}, headers=AUTH)
    assert started and "--set=hardware.where.matte=cpu" in started[0]
    from rushes.cli import build_parser

    assert capabilities(build_parser())["stage_devices"] is True
    for bad in (["hardware.where.shorts=cpu"], ["hardware.remote=on"]):  # shorts has no device choice
        assert c.post("/api/takes/take1/run", json={"set": bad}, headers=AUTH).status_code == 400, bad
