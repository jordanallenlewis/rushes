"""Device leases (rushes.lease): one Rushes run at a time on this machine's GPU, freed when its holder dies or its run
is over (after any stage thread it left behind), waits that stop when the run does, and loud fallbacks."""

from __future__ import annotations

import _thread
import contextlib
import dataclasses
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from types import SimpleNamespace

import pytest

from rushes import hardware, lease
from rushes.cache import _try_lock, _unlock
from rushes.engines.ports import EngineError

REAL_GPU_PROGRAMS = hardware.gpu_programs
HOLD = """
import os, sys, time
from rushes import lease
lease.acquire(sys.argv[1], "test holder", wait_s=float(sys.argv[2]))
print("held", os.getpid(), flush=True)
time.sleep(600)
"""


def holder_process(device: str, wait_s: float = 0.0) -> subprocess.Popen:
    """Another Rushes process (same lease folder) that takes ``device``'s lease, says ``held`` and keeps it."""
    return subprocess.Popen(
        [sys.executable, "-c", HOLD, device, str(wait_s)],
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ.copy(),
    )


def wait_held(p: subprocess.Popen) -> int:
    """The id of the process that holds it: not ``p.pid`` on Windows, where a virtual environment's Python is a launcher.
    One that says nothing fails this test and does not hang the run."""
    lines: list[str] = []
    reader = threading.Thread(target=lambda: lines.append(p.stdout.readline()), daemon=True)
    reader.start()
    reader.join(60)
    state = "still runs" if p.poll() is None else f"ended with {p.returncode}"
    assert lines and lines[0].startswith("held "), f"the holder said {lines or 'nothing'} and {state}"
    return int(lines[0].split()[1])


def end(p: subprocess.Popen) -> None:
    """Kill it as a crash does. On Windows ``p`` can be a launcher; the pipe ends when the Python behind it is gone too.
    The system there lets go of a dead process's locks a moment later: look for that with ``wait_until``."""
    p.kill()
    p.communicate()


def wait_until(cond, what: str) -> None:
    end = time.monotonic() + 60
    while not cond():
        assert time.monotonic() < end, what
        time.sleep(0.02)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(hardware, "gpu_programs", lambda b: [])
    yield
    lease.release_all()


@pytest.fixture
def other_holds():
    """Hold a device's lease the way another process would (its own descriptor): returns ``hold(device)``."""
    fds: list[int] = []

    def hold(device: str = lease.LEASE) -> None:
        path = lease._path(device)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        assert _try_lock(fd)
        os.lseek(fd, 1, 0)
        os.write(fd, b"pid 1: rushes run of other (t)")
        fds.append(fd)

    def free() -> None:
        while fds:
            fd = fds.pop()
            _unlock(fd)
            os.close(fd)

    hold.free = free
    yield hold
    free()


def run_ctx(ctx_factory, **values):
    ctx = ctx_factory(**values)
    ctx.stage = "matte"
    lease.open_run(ctx)
    return ctx


def test_a_second_process_waits_and_a_killed_holder_frees_the_device():
    first = holder_process("fake-0")
    second = None
    try:
        first_pid = wait_held(first)
        assert not lease.try_acquire("fake-0", "me")
        with pytest.raises(lease.DeviceBusy) as e:
            lease.acquire("fake-0", "me")
        assert f"pid {first_pid}: test holder" in e.value.holder and "reserved by another Rushes process" in str(e.value)
        second = holder_process("fake-0", wait_s=60)
        time.sleep(1.5)
        assert second.poll() is None  # still waiting
        end(first)  # a crash: no clean-up runs, the OS drops the lock
        second_pid = wait_held(second)
        assert lease.holder("fake-0") == f"pid {second_pid}: test holder"
        end(second)
        wait_until(lambda: lease.try_acquire("fake-0", "me"), "a dead process kept the device")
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


def test_a_wait_says_so_once_then_every_minute_not_every_poll(other_holds):
    other_holds("fake-0")
    now = [0.0]
    said = []
    polls = []

    def sleep(s):
        polls.append(s)
        now[0] += s

    with pytest.raises(lease.DeviceBusy):
        lease.acquire(
            "fake-0", "me", wait_s=150, on_wait=lambda who, left: said.append((who, left)), clock=lambda: now[0], sleep=sleep
        )
    assert [left for _, left in said] == [150, 90, 30] and said[0][0] == "pid 1: rushes run of other (t)"
    assert len(polls) == 150  # it still tries the lock every second


def test_a_cancelled_wait_stops_at_once(other_holds):
    other_holds("fake-0")
    now, polls = [0.0], []

    def sleep(s):
        polls.append(s)
        now[0] += s

    with pytest.raises(KeyboardInterrupt):
        lease.acquire("fake-0", "me", wait_s=60, cancelled=lambda: True, clock=lambda: now[0], sleep=sleep)
    assert polls == []


def test_cpu_openvino_and_remote_never_take_a_lease(ctx_factory, other_holds):
    ctx = run_ctx(ctx_factory, **{"hardware.remote_busy": "fail"})  # whoever asks for the busy device fails
    other_holds()
    for b in ("cpu", "openvino", "remote:cuda"):
        lease.for_stage(ctx, b)
    assert lease.held() == [] and ctx._shared["leases"].devices == []


def test_every_gpu_backend_shares_one_lease(monkeypatch):
    """Finding 6: one card must never have two names (cuda-0 vs cuda-GPU-…; rocm vs vulkan), or two runs share it, or
    each holds one name and waits for the other."""
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "GPU-1234abcd")
    names = {lease.device_id(b) for b in ("cuda", "rocm", "vulkan", "directml", "coreml", "metal", "mps")}
    assert names == {lease.LEASE}


def test_the_lease_folder_does_not_follow_the_cache(monkeypatch, tmp_path):
    """Finding 5: two runs with different caches still share one GPU."""
    monkeypatch.delenv("RUSHES_LEASE_DIR")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "a"))
    a = lease.lease_dir()
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "b"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "c"))
    assert lease.lease_dir() == a and tmp_path not in a.parents


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_a_lease_folder_others_can_write_is_refused(tmp_path):
    d = tmp_path / "open"
    d.mkdir()
    d.chmod(0o777)
    with pytest.raises(OSError):
        lease._private_dir(d)


def test_a_run_holds_its_gpu_until_it_is_closed_and_then_takes_nothing(ctx_factory):
    ctx = run_ctx(ctx_factory)
    lease.for_stage(ctx, "cuda")
    lease.for_stage(ctx, "vulkan")  # a second stage of the same run: no second hold
    assert lease.held() == [lease.LEASE] and ctx._shared["leases"].devices == [lease.LEASE]
    assert re.fullmatch(rf"pid {os.getpid()}: run [0-9a-f]{{16}}", lease.holder(lease.LEASE))
    lease.close_run(ctx)
    assert lease.held() == []
    with pytest.raises(KeyboardInterrupt):  # a late stage thread of the closed run
        lease.for_stage(ctx, "cuda")
    assert lease.held() == []
    assert not lease.open_run(ctx).closed  # the next run on a reused Ctx starts open


def test_a_waiting_stage_stops_when_its_run_is_cancelled_or_closed_and_holds_nothing(ctx_factory, other_holds, monkeypatch):
    """Finding 2: a wait follows cancellation, and a thread that would get the lease after its run ended never keeps
    it."""
    for how in ("cancelled", "closed"):
        ctx = run_ctx(ctx_factory, **{"hardware.remote_wait_max": 60})
        other_holds()
        out, waits = [], threading.Event()
        monkeypatch.setattr(ctx.events, "progress", lambda waits=waits, **k: waits.set())  # it says so when it begins to wait

        def wait(ctx=ctx, out=out):
            try:
                lease.for_stage(ctx, "cuda")
                out.append("took")
            except BaseException as e:  # noqa: BLE001
                out.append(type(e).__name__)

        t = threading.Thread(target=wait, daemon=True)
        t.start()
        assert waits.wait(60) and t.is_alive()
        if how == "cancelled":
            ctx._shared["cancelled"] = True
        else:
            lease.close_run(ctx)
        other_holds.free()  # the GPU becomes free at the same moment
        t.join(60)
        assert not t.is_alive() and out == ["KeyboardInterrupt"], how
        if how == "cancelled":
            lease.close_run(ctx)
        assert lease.held() == [], how


def test_the_wait_budget_is_per_run(ctx_factory, other_holds, monkeypatch):
    """Finding 4: a run that waited its hardware.remote_wait_max does not wait again in a later stage."""
    ctx = run_ctx(ctx_factory, **{"hardware.remote_wait_max": 90})
    other_holds()
    now, polls = [0.0], []

    def sleep(s):
        polls.append(s)
        now[0] += s

    monkeypatch.setattr(lease, "acquire", partial(lease.acquire, clock=lambda: now[0], sleep=sleep))
    monkeypatch.setattr(lease, "time", SimpleNamespace(**{**vars(time), "monotonic": lambda: now[0]}))
    with pytest.raises(EngineError) as e:
        lease.for_stage(ctx, "cuda")
    assert sum(polls) == 90 and e.value.notice["waited_s"] == 90
    with pytest.raises(EngineError):
        ctx.stage = "depth"
        lease.for_stage(ctx, "cuda")
    assert sum(polls) == 90  # not a second more
    other_holds.free()
    lease.for_stage(ctx, "cuda")  # free again: a later stage still takes it, without waiting
    assert lease.held() == [lease.LEASE]


@pytest.mark.parametrize("mode", ["fallback", "wait"])
def test_a_busy_gpu_falls_back_loudly(ctx_factory, other_holds, monkeypatch, mode):
    """Finding 3 (ADR 0011): the fallback is a WARNING line, a warning event and a notice with frames and a time
    estimate."""
    from rushes.engines import BoundEngine, FnEngine, builtin_ports
    from rushes.engines.matte_birefnet import birefnet

    builtin_ports()
    other_holds()
    ctx = run_ctx(ctx_factory, **{"hardware.remote_busy": mode, "hardware.remote_wait_max": 0.2})
    ctx.on_backend = lambda bound, b: lease.for_stage(ctx, b)
    said, warned, logged = [], [], []
    monkeypatch.setattr(lease, "log", logged.append)
    monkeypatch.setattr(ctx.events, "progress", lambda **k: said.append(k["message"]))
    monkeypatch.setattr(ctx.events, "notice", lambda kind, msg, **k: warned.append((kind, msg, k.get("stage"))))
    seen = []
    bound = BoundEngine(FnEngine(birefnet.manifest, lambda req, ectx: seen.append(ectx.backend)), ("cuda", "cpu"))
    _, used, _ = bound.attempt(SimpleNamespace(f0=0, f1=250, fps=25.0), ctx)
    assert used == "cpu" and seen == ["cpu"]
    rec = ctx.state["stages"]["matte"]
    assert rec["fallbacks"][0] == {"from": "cuda", "to": "cpu", "kind": "unavailable"}
    note = rec["notices"][0]
    assert note["kind"] == "device_busy" and note["policy"] == mode and note["holder"] == "pid 1"
    assert "other (t)" not in note["message"]
    assert note["frames"] == 250 and note["to"] == "cpu" and "250 frames" in note["message"]
    assert [(k, s) for k, _, s in warned] == [("warning", "matte")] and warned[0][1] == note["message"]
    assert any(line.startswith("WARNING: matte: the GPU is reserved by another Rushes run") for line in logged)
    assert lease.held() == []
    waited = any("waiting for the GPU (reserved by pid 1)" in m for m in said)
    assert waited == (mode == "wait")


def test_fail_policy_stops_the_stage(ctx_factory, other_holds):
    other_holds()
    ctx = run_ctx(ctx_factory, **{"hardware.remote_busy": "fail"})
    with pytest.raises(EngineError) as e:
        lease.for_stage(ctx, "cuda")
    assert e.value.kind == "unavailable" and e.value.fallback is False and "remote_busy = fail" in e.value.message


def test_an_unusable_lease_folder_runs_without_a_lease(ctx_factory, monkeypatch, tmp_path):
    """Finding 10: a GPU stage that worked before never fails because the lease file cannot be made."""
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("")
    monkeypatch.setenv("RUSHES_LEASE_DIR", str(blocker))
    logged = []
    monkeypatch.setattr(lease, "log", logged.append)
    ctx = run_ctx(ctx_factory)
    lease.for_stage(ctx, "cuda")
    lease.for_stage(ctx, "cuda")
    assert lease.held() == [] and sum("WARNING: GPU lease unavailable" in x for x in logged) == 1


def test_a_failed_holder_write_leaves_nothing_locked(monkeypatch, other_holds):
    """Finding 10: a full disk after the lock must not keep the device locked until the process exits."""

    def full(fd, data):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(lease.os, "write", full)
        with pytest.raises(OSError):
            lease.try_acquire("fake-0", "me")
    assert lease.held() == []
    other_holds("fake-0")  # the lock really went


def test_skin_takes_the_lease_and_falls_back_to_numpy_loudly(ctx_factory, other_holds, monkeypatch):
    """Finding 7: skin runs PyTorch on the GPU without an engine; it reserves the GPU too."""
    from rushes.pipeline import StageFailed
    from rushes.stages.skin import _reserve_gpu

    cuda = SimpleNamespace(type="cuda")
    ctx = run_ctx(ctx_factory)
    ctx.stage = "skin"
    assert _reserve_gpu(ctx, cuda, "torch:cuda") == (cuda, "torch:cuda") and lease.held() == [lease.LEASE]
    lease.close_run(ctx)
    other_holds()
    warned = []
    ctx = run_ctx(ctx_factory, **{"hardware.remote_busy": "fallback"})
    ctx.stage = "skin"
    monkeypatch.setattr(ctx.events, "notice", lambda kind, msg, **k: warned.append(kind))
    assert _reserve_gpu(ctx, cuda, "torch:cuda") == (None, "cpu")
    assert ctx.state["stages"]["skin"]["notices"][0]["kind"] == "device_busy" and warned == ["warning"]
    ctx = run_ctx(ctx_factory, **{"hardware.remote_busy": "fail"})
    ctx.stage = "skin"
    with pytest.raises(StageFailed) as e:
        _reserve_gpu(ctx, cuda, "torch:cuda")
    assert e.value.kind == "engine_unavailable"


def _fake_run(tmp_path, monkeypatch, fn, **values):
    from rushes import pipeline
    from rushes.pipeline import Stage
    from rushes.profiles import Profile

    monkeypatch.setattr(pipeline, "load_stages", lambda: {"s0": Stage("s0", fn, [], [], [], "fake s0")})
    take = tmp_path / "take"
    take.mkdir(exist_ok=True)
    prof = Profile(name="t", path=tmp_path / "t.toml", values={"hardware.accel": "cpu", **values})
    return pipeline.Ctx(take=take, outdir=tmp_path / "out", profile=prof)


def test_an_interrupted_run_keeps_the_gpu_until_its_straggling_stage_thread_ends(tmp_path, monkeypatch):
    """Finding 1, through the real runner: a stage thread still on the GPU after the interruption keeps the lease (as
    it keeps the run lock); the reaper gives both back once it has ended."""
    from rushes import pipeline

    started, release = threading.Event(), threading.Event()

    def gpu_stage(ctx):
        lease.for_stage(ctx, "cuda")
        started.set()
        release.wait(120)  # a long ONNX call that ignores cancellation

    ctx = _fake_run(tmp_path, monkeypatch, gpu_stage)
    stop = pipeline.stop_threads
    monkeypatch.setattr(pipeline, "stop_threads", lambda ex, children, timeout=30.0: stop(ex, children, 0.3))
    threading.Thread(target=lambda: started.wait(60) and _thread.interrupt_main(), daemon=True).start()
    with pytest.raises(KeyboardInterrupt):
        pipeline.run(ctx, only=["s0"])
    try:
        assert lease.held() == [lease.LEASE]  # the straggler is still on the GPU
    finally:
        release.set()
    wait_until(lambda: lease.held() == [], "the reaper never gave the GPU back")


def test_a_qa_repair_rerun_keeps_the_gpu(tmp_path, monkeypatch):
    """Nit: the second ``_run`` of a QA repair does not give the GPU back in between."""
    from rushes import pipeline

    seen = []

    def gpu_stage(ctx):
        lease.for_stage(ctx, "cuda")
        seen.append(lease.held())

    ctx = _fake_run(tmp_path, monkeypatch, gpu_stage, **{"hardware.schedule": "serial"})
    real = pipeline._run
    calls = []

    def twice(c, *a, **k):
        ok = real(c, None, None, False, ["s0"])
        calls.append(lease.held())
        if len(calls) == 1:
            c._shared["qa_heal"] = {"audio": True}
            return False
        return ok

    monkeypatch.setattr(pipeline, "_run", twice)
    assert pipeline.run(ctx) is True
    assert calls == [[lease.LEASE], [lease.LEASE]] and lease.held() == []


def test_a_fallback_from_a_busy_gpu_is_keyed_by_what_ran(ctx_factory, monkeypatch):
    """Finding 11: a CPU result made because another run held the GPU is not stored under the GPU key (a later run
    would reuse CPU output); an out-of-memory fallback keeps the planned key as before."""
    from rushes import pipeline
    from rushes.engines import BoundEngine, Engines, builtin_ports
    from rushes.engines.ports import port

    builtin_ports()
    ctx = ctx_factory()
    st = dataclasses.replace(pipeline.load_stages()["matte"], uses_engine=None)  # in use, whatever the layout
    eng = port("matte").engines()["matte/birefnet"]
    monkeypatch.setattr(Engines, "select", lambda self, family, probe=False, **k: BoundEngine(eng, ("cuda", "cpu")))
    planned = pipeline._engine_fp(ctx, st)
    assert planned is not None
    ran = {"engines": [{"family": "matte", "engine": "matte/birefnet", "backend": "cpu"}]}
    assert pipeline._ran_engine_fp(ctx, st, ran) is None  # an OOM fallback: unchanged
    busy = {**ran, "notices": [{"kind": "device_busy"}]}
    fp = pipeline._ran_engine_fp(ctx, st, busy)
    assert fp is not None and pipeline.cache_key(ctx, st, fp) != pipeline.cache_key(ctx, st)


def test_doctor_warns_about_other_gpu_programs(monkeypatch, capsys):
    import json

    from rushes.cli import main

    monkeypatch.setattr(hardware, "gpu_programs", lambda b: [{"pid": 4242, "name": "game.exe", "mib": 6144}])
    main(["doctor", "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert doc["data"]["gpu_programs"][0]["name"] == "game.exe"
    assert any("game.exe (pid 4242) is using 6.0 GB" in w for w in doc["warnings"])


def test_gpu_programs_names_the_big_ones(monkeypatch):
    monkeypatch.setattr(hardware, "gpu_programs", REAL_GPU_PROGRAMS)
    monkeypatch.setattr(hardware, "which", lambda name: "/bin/true")
    # pids above any system's limit: a real run of this test once had pid 4242 itself
    out = f"2000004242, /opt/game/bin/game.exe, 6144\n{os.getpid()}, python, 900\n2000000077, C:\\Apps\\chat.exe, 300\n88, viewer, [N/A]\n"
    monkeypatch.setattr(hardware, "_cmd", lambda args, timeout=10: out)
    progs = hardware.gpu_programs("cuda")
    assert progs == [{"pid": 2000004242, "name": "game.exe", "mib": 6144}, {"pid": 2000000077, "name": "chat.exe", "mib": 300}]
    assert lease.gpu_program_lines(progs) == [
        "game.exe (pid 2000004242) is using 6.0 GB of GPU memory; Rushes will share the GPU with it"
    ]
    assert hardware.gpu_programs("cpu") == []


def test_a_stuck_nvidia_smi_never_blocks(monkeypatch):
    """Nit: `subprocess.run` waits for a killed process; a tool stuck in the kernel would block doctor or a stage."""
    ends = threading.Event()
    monkeypatch.setattr(hardware, "_cmd", lambda args, timeout=10: ends.wait(60) and "never")
    assert hardware._cmd_bounded(["nvidia-smi"], timeout=0) == ""
    assert not ends.is_set()  # it answered while the tool still ran
    ends.set()


def test_independent_runs_in_one_process_contend(ctx_factory):
    first = run_ctx(ctx_factory)
    second = run_ctx(ctx_factory, **{"hardware.remote_busy": "fail"})
    lease.for_stage(first, "cuda")
    with ThreadPoolExecutor(1) as pool:
        with pytest.raises(EngineError, match="remote_busy = fail"):
            pool.submit(lease.for_stage, second, "cuda").result()
    lease.close_run(first)
    lease.for_stage(second, "cuda")
    assert second._shared["leases"].devices == [lease.LEASE]


def test_interrupted_readmission_releases_gpu(ctx_factory, other_holds):
    ctx = run_ctx(ctx_factory, **{"hardware.remote_busy": "wait", "hardware.remote_wait_max": 5})
    other_holds()

    @contextlib.contextmanager
    def park(why):
        other_holds.free()
        yield
        assert lease.held() == [lease.LEASE]
        raise KeyboardInterrupt

    ctx.park = park
    with pytest.raises(KeyboardInterrupt):
        lease.for_stage(ctx, "cuda")
    lease.close_run(ctx)
    assert lease.held() == []
    other_holds()


def test_skin_busy_result_misses_cache_when_gpu_returns(ctx_factory, other_holds, monkeypatch):
    from rushes import pipeline
    from rushes.stages import skin

    ctx = run_ctx(ctx_factory, **{"skin.enabled": True, "hardware.remote_busy": "fallback"})
    cuda = SimpleNamespace(type="cuda")
    monkeypatch.setattr(skin, "skin_device", lambda *a: (cuda, "torch:cuda"))
    devices = []

    def retouch(ctx):
        devices.append(skin._reserve_gpu(ctx, cuda, "torch:cuda")[1])

    st = dataclasses.replace(pipeline.load_stages()["skin"], fn=retouch, outputs=[], inputs=[])
    other_holds()
    assert pipeline.run_stage(ctx, st)
    other_holds.free()
    assert pipeline.run_stage(ctx, st)
    assert devices == ["cpu", "torch:cuda"]
    assert pipeline.run_stage(ctx, st)
    assert devices == ["cpu", "torch:cuda"]
    record = pipeline.load_state(ctx)["stages"]["skin"]
    assert record["key"] == pipeline.cache_key(ctx, st)
    assert not record.get("notices") and record.get("frames_on") != "cpu"


def test_draft_contexts_share_gpu_until_outer_lock_closes(ctx_factory, tmp_path):
    from rushes.pipeline import run_lock

    shared = ctx_factory(**{"hardware.remote_busy": "fail"})
    draft = ctx_factory(**{"hardware.remote_busy": "fail"})
    with run_lock(shared.outdir, shared, draft):
        lease.for_stage(shared, "cuda")
        with run_lock(tmp_path / "draft", draft):
            lease.for_stage(draft, "cuda")
        assert lease.held() == [lease.LEASE]
    assert lease.held() == []
