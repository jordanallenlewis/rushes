"""Device leases (rushes.lease): one Rushes process at a time on each local GPU, freed when its holder dies."""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from rushes import hardware, lease
from rushes.cache import _try_lock, _unlock
from rushes.engines.ports import EngineError

HOLD = """
import sys, time
from rushes import lease
lease.acquire(sys.argv[1], "test holder", wait_s=float(sys.argv[2]))
print("held", flush=True)
time.sleep(600)
"""


def holder_process(device: str, wait_s: float = 0.0) -> subprocess.Popen:
    """Another Rushes process (same user cache) that takes ``device``'s lease, says ``held`` and keeps it."""
    return subprocess.Popen(
        [sys.executable, "-c", HOLD, device, str(wait_s)],
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ.copy(),
    )


def wait_held(p: subprocess.Popen) -> None:
    assert p.stdout is not None and p.stdout.readline().strip() == "held"


@pytest.fixture(autouse=True)
def _clean():
    yield
    lease.release_all()


@pytest.fixture
def other_holds():
    """Hold a device's lease the way another process would (its own descriptor): returns ``hold(device)``."""
    fds: list[int] = []

    def hold(device: str) -> None:
        path = lease._path(device)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        assert _try_lock(fd)
        os.lseek(fd, 1, 0)
        os.write(fd, b"pid 1: rushes run of other (t)")
        fds.append(fd)

    yield hold
    for fd in fds:
        _unlock(fd)
        os.close(fd)


def test_a_second_process_waits_and_a_killed_holder_frees_the_device():
    first = holder_process("fake-0")
    second = None
    try:
        wait_held(first)
        assert not lease.try_acquire("fake-0", "me")
        with pytest.raises(lease.DeviceBusy) as e:
            lease.acquire("fake-0", "me")
        assert f"pid {first.pid}: test holder" in e.value.holder and "reserved by another Rushes process" in str(e.value)
        second = holder_process("fake-0", wait_s=60)
        time.sleep(1.5)
        assert second.poll() is None  # still waiting
        first.kill()  # a crash: no clean-up runs, the OS drops the lock
        first.wait()
        wait_held(second)
        assert f"pid {second.pid}" in lease.holder("fake-0")
        second.kill()
        second.wait()
        assert lease.try_acquire("fake-0", "me")
    finally:
        for p in (first, second):
            if p is not None and p.poll() is None:
                p.kill()
                p.wait()


def test_holds_in_one_process_are_counted():
    assert lease.try_acquire("fake-0", "a") and lease.try_acquire("fake-0", "b")
    lease.release("fake-0")
    assert lease.held() == ["fake-0"]
    lease.release("fake-0")
    assert lease.held() == []


def test_release_all_frees_every_device(other_holds):
    lease.try_acquire("fake-0", "a")
    lease.try_acquire("fake-0", "a")
    lease.try_acquire("fake-1", "a")
    assert lease.release_all() == ["fake-0", "fake-1"] and lease.held() == []
    other_holds("fake-0")  # really unlocked: someone else can take it now


def test_acquire_waits_up_to_its_budget(other_holds):
    other_holds("fake-0")
    now = [0.0]
    said = []
    with pytest.raises(lease.DeviceBusy):
        lease.acquire(
            "fake-0",
            "me",
            wait_s=3,
            on_wait=lambda who, left: said.append((who, left)),
            clock=lambda: now[0],
            sleep=lambda s: now.__setitem__(0, now[0] + s),
        )
    assert [left for _, left in said] == [3, 2, 1] and said[0][0] == "pid 1: rushes run of other (t)"


def test_cpu_and_remote_never_take_a_lease(ctx_factory, other_holds):
    ctx = ctx_factory()
    other_holds("cuda-0")
    t = time.monotonic()
    lease.for_stage(ctx, "cpu")
    lease.for_stage(ctx, "remote:cuda")
    assert time.monotonic() - t < 0.5 and lease.held() == [] and "leases" not in ctx._shared


def test_a_run_holds_its_gpu_until_it_ends(ctx_factory, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.setattr(hardware, "gpu_programs", lambda b: [])
    ctx = ctx_factory()
    lease.for_stage(ctx, "cuda")
    lease.for_stage(ctx, "cuda")  # a second stage of the same run: no second hold
    assert lease.held() == ["cuda-0"] and ctx._shared["leases"] == ["cuda-0"]
    assert "rushes run of take (t)" in lease.holder("cuda-0")
    lease.release_run(ctx)
    assert lease.held() == []


@pytest.mark.parametrize("mode", ["fallback", "wait"])
def test_a_busy_gpu_falls_back_to_the_next_backend(ctx_factory, other_holds, monkeypatch, mode):
    from rushes.engines import BoundEngine, FnEngine, builtin_ports
    from rushes.engines.matte_birefnet import birefnet

    builtin_ports()
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    other_holds("cuda-0")
    ctx = ctx_factory(**{"hardware.remote_busy": mode, "hardware.remote_wait_max": 0.2})
    ctx.stage = "matte"
    ctx.on_backend = lambda bound, b: lease.for_stage(ctx, b)
    said = []
    monkeypatch.setattr(ctx.events, "progress", lambda **k: said.append(k["message"]))
    seen = []
    bound = BoundEngine(FnEngine(birefnet.manifest, lambda req, ectx: seen.append(ectx.backend)), ("cuda", "cpu"))
    _, used, _ = bound.attempt(0, ctx)
    assert used == "cpu" and seen == ["cpu"]
    rec = ctx.state["stages"]["matte"]
    assert rec["fallbacks"][0] == {"from": "cuda", "to": "cpu", "kind": "unavailable"}
    note = rec["notices"][0]
    assert note["kind"] == "device_busy" and note["policy"] == mode and note["holder"] == "pid 1: rushes run of other (t)"
    assert lease.held() == []
    waited = any("waiting for cuda-0 (reserved by pid 1: rushes run of other (t))" in m for m in said)
    assert waited == (mode == "wait")


def test_doctor_warns_about_other_gpu_programs(monkeypatch, capsys):
    import json

    from rushes.cli import main

    monkeypatch.setattr(hardware, "gpu_programs", lambda b: [{"pid": 4242, "name": "game.exe", "mib": 6144}])
    main(["doctor", "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert doc["data"]["gpu_programs"][0]["name"] == "game.exe"
    assert any("game.exe (pid 4242) is using 6.0 GB" in w for w in doc["warnings"])


def test_fail_policy_stops_the_stage(ctx_factory, other_holds, monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    other_holds("cuda-0")
    ctx = ctx_factory(**{"hardware.remote_busy": "fail"})
    with pytest.raises(EngineError) as e:
        lease.for_stage(ctx, "cuda")
    assert e.value.kind == "unavailable" and e.value.fallback is False and "remote_busy = fail" in e.value.message


def test_a_held_lease_never_changes_a_cache_key(ctx_factory, other_holds, monkeypatch):
    from rushes.pipeline import cache_key, load_stages

    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    ctx = ctx_factory(**{"hardware.accel": "cuda"})
    st = load_stages()["matte"]
    before = cache_key(ctx, st)
    other_holds("cuda-0")
    assert cache_key(ctx, st) == before


def test_gpu_programs_names_the_big_ones(monkeypatch):
    monkeypatch.setattr(hardware, "which", lambda name: "/bin/true")
    out = f"4242, /opt/game/bin/game.exe, 6144\n{os.getpid()}, python, 900\n77, C:\\Apps\\chat.exe, 300\n88, viewer, [N/A]\n"
    monkeypatch.setattr(hardware, "_cmd", lambda args, timeout=10: out)
    progs = hardware.gpu_programs("cuda")
    assert progs == [{"pid": 4242, "name": "game.exe", "mib": 6144}, {"pid": 77, "name": "chat.exe", "mib": 300}]
    assert lease.gpu_program_lines(progs) == [
        "game.exe (pid 4242) is using 6.0 GB of GPU memory; Rushes will share the GPU with it"
    ]
    assert hardware.gpu_programs("cpu") == []
