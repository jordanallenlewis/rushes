"""Work between two devices that use each other (rushes.mesh, rushes.worker): each can hand a step to the other, each one's
own edit comes first without anybody waiting, and work never travels on."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import pytest

pytest.importorskip("cryptography")
pytest.importorskip("spake2")

from rushes import lease, workers  # noqa: E402
from rushes import worker as worker_mod  # noqa: E402
from rushes.engines import EngineCtx, EngineError, Port, select  # noqa: E402
from rushes.engines import remote as rm  # noqa: E402
from rushes.engines.ports import PORTS  # noqa: E402

from .test_mesh import Device, device  # noqa: E402, F401

PORT = PORTS.get("meshtest") or Port("meshtest", core=False)
MEET: list[threading.Barrier] = []


@dataclass(frozen=True)
class Req:
    value: int


@dataclass(frozen=True)
class Res:
    value: int
    backend: str
    where: str  # the folder it ran in, which names the device
    onward: str  # the backends this step could use from there


if "meshtest/step" not in PORT.engines():

    @PORT.engine("meshtest/step", licence="MIT", backends=("cuda", "cpu"), params={}, version="1")
    def _step(req: Req, ctx: EngineCtx) -> Res:
        if MEET:
            MEET[0].wait(10)  # both devices are at work for each other at this moment
        onward = rm.offers(PORT.engines()["meshtest/step"], "auto")
        return Res(req.value + 1, ctx.backend, str(ctx.scratch), "yes" if onward else "no")


@pytest.fixture
def two(device, monkeypatch):  # noqa: ANN001, ANN201, F811
    monkeypatch.delenv("RUSHES_REMOTE_URL", raising=False)
    rm.reset_clients()
    MEET.clear()
    busy = {"desk": "", "tower": ""}
    devices = [
        device(n).share(
            engines=["meshtest/step"], type_prefixes=("rushes.", "tests.", "test_mesh_work"), busy_check=lambda n=n: busy[n]
        )
        for n in ("desk", "tower")
    ]
    devices[0].pair(devices[1])
    yield (*devices, busy)
    MEET.clear()


def _edit(d: Device, ctx_factory, **values):  # noqa: ANN001, ANN003, ANN202
    """The step of an edit on ``d``, bound the way a run binds it."""
    ctx = ctx_factory(**{"meshtest.engine": "meshtest/step", **values})
    ctx.stage = "mesh"
    with d.at():
        return select("meshtest", ctx), ctx


def test_each_device_runs_an_edit_that_uses_the_other(two, ctx_factory):
    desk, tower, _ = two
    for here, there in ((desk, tower), (tower, desk)):
        bound, ctx = _edit(here, ctx_factory)
        assert bound.backends[0] == "remote:cuda"
        got = bound.run(Req(1), ctx)
        assert got.value == 2 and str(there.home) in got.where


def test_both_can_work_for_each_other_at_the_same_time(two, ctx_factory):
    desk, tower, _ = two
    MEET.append(threading.Barrier(2))
    steps = [(*_edit(d, ctx_factory), other) for d, other in ((desk, tower), (tower, desk))]
    out: dict[str, Res] = {}
    ts = [threading.Thread(target=lambda b=b, c=c, o=o: out.__setitem__(o.name, b.run(Req(1), c))) for b, c, o in steps]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    assert str(tower.home) in out["tower"].where and str(desk.home) in out["desk"].where


def test_work_from_another_device_is_never_sent_on(two, ctx_factory, monkeypatch):
    desk, tower, _ = two
    bound, ctx = _edit(desk, ctx_factory)
    with tower.at():  # what runs on the tower sees the tower's own list, in which the desk stands
        assert rm.offers(PORT.engines()["meshtest/step"], "auto")
        got = bound.run(Req(1), ctx)
        assert str(tower.home) in got.where and got.onward == "no"
        monkeypatch.setenv(rm.SERVING_ENV, "1")  # and in the process of a job
        assert not rm.offers(PORT.engines()["meshtest/step"], "auto")


def test_the_own_edit_comes_first_and_nobody_waits(two, ctx_factory):
    """Both edit at once, so both refuse the other: each does its own work at once instead of waiting for the other."""
    desk, tower, busy = two
    steps = [_edit(d, ctx_factory) for d in (desk, tower)]
    busy |= dict.fromkeys(busy, worker_mod.OWN_EDIT)
    t0 = time.monotonic()
    for (bound, ctx), d in zip(steps, (desk, tower), strict=True):
        got = bound.run(Req(1), ctx)
        assert got.value == 2 and got.backend in ("cuda", "cpu")
        assert str(desk.home) not in got.where and str(tower.home) not in got.where, d.name  # not on a worker
        assert any("own edit comes first" in n["message"] for n in ctx.state["stages"]["mesh"]["notices"])
    assert time.monotonic() - t0 < 10  # remote_wait_max is half an hour

    client = rm.Client(rm.RemoteConfig(url=tower.sharing.url, token=desk.uses()[0]["token"], pin=tower.pin))
    with pytest.raises(rm.WorkerBusy) as e:
        client.while_busy(
            lambda _left: rm.RemoteEngine(PORT.engines()["meshtest/step"], client)._run_remote(  # noqa: SLF001
                Req(1), EngineCtx(backend="remote:cuda", scratch=desk.home, params={}, log=lambda s: None), 0
            ),
            rm.BusyPolicy("wait", 1800),
            lambda *a: pytest.fail("it waits"),
        )
    assert e.value.own_work


def test_an_edit_that_holds_the_graphics_chip_is_the_own_edit():
    assert worker_mod.own_edit() == ""
    assert lease.try_acquire(lease.LEASE, "a run", owner="run-1")
    try:
        assert worker_mod.own_edit() == worker_mod.OWN_EDIT
    finally:
        lease.release(lease.LEASE, owner="run-1")
    assert worker_mod.own_edit() == ""


def test_a_quiet_device_is_not_asked(two, ctx_factory):
    desk, tower, _ = two
    tower.stop()
    tower.tick()  # it says so
    bound, _ = _edit(desk, ctx_factory)
    assert all(not b.startswith("remote:") for b in bound.backends)
    with desk.at():
        assert workers.rows()[0]["state"] == "off"


def test_a_removed_device_can_no_longer_hand_over_work(two, ctx_factory):
    desk, tower, _ = two
    bound, ctx = _edit(desk, ctx_factory)
    with tower.at():
        assert workers.remove(tower.uses()[0]["id"])
    engine = bound.engine
    with pytest.raises(EngineError):
        engine.run(Req(1), EngineCtx(backend="remote:cuda", scratch=desk.home, params={}, log=lambda s: None))
    got = bound.run(Req(1), ctx)  # the edit goes on here
    assert str(tower.home) not in got.where
