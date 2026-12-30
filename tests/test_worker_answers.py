"""A paired computer answers at once while its graphics card is still being looked at (#1216)."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rushes import devices, hardware, procs, utilization, workers
from rushes import worker as worker_mod
from rushes.engines import remote as rm

from .conftest import pid_alive
from .test_remote import AUTO, cfg, worker_factory  # noqa: F401 - a fixture

VULKAN = "GPU0:\n\tvendorID = 0x1002\n\tdeviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU\n\tdeviceName = Card B\n"
# a program that starts another one, writes both ids down and hangs
HANGS = (
    "import os,subprocess,sys,time;"
    "c=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']);"
    "open(sys.argv[1]+'.part','w').write(f'{os.getpid()} {c.pid}');os.replace(sys.argv[1]+'.part',sys.argv[1]);"
    "time.sleep(60)"
)


def soon(true, seconds=15.0):
    end = time.monotonic() + seconds
    while not true():
        if time.monotonic() > end:
            return False
        time.sleep(0.02)
    return True


@pytest.fixture
def stuck(monkeypatch, tmp_path):
    """``vulkaninfo`` hangs on this computer, with a limit far beyond any test's patience for an answer."""
    monkeypatch.setattr(hardware, "CHECK_S", 30.0)
    ids = tmp_path / "ids"
    check = hardware.Check(sys.executable, "-c", HANGS, str(ids))
    monkeypatch.setattr(hardware, "_VULKAN", check)
    real = hardware.which
    monkeypatch.setattr(hardware, "which", lambda name: sys.executable if name == "vulkaninfo" else real(name))
    yield check, ids
    if soon(ids.exists, 5):  # nothing outlives the test: end what the check would have ended after its limit
        for pid in map(int, ids.read_text().split()):
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=30)
            elif pid_alive(pid):
                os.kill(pid, signal.SIGKILL)
    soon(lambda: check._running is None)


def test_a_check_that_hangs_is_ended_with_what_it_started(monkeypatch, tmp_path):
    monkeypatch.setattr(hardware, "CHECK_S", 3.0)
    ids = tmp_path / "ids"
    check = hardware.Check(sys.executable, "-c", HANGS, str(ids))
    t = time.monotonic()
    assert check.ask() is None  # never answered: not known
    assert time.monotonic() - t < 12
    assert soon(ids.exists), "the program never came up"
    assert soon(lambda: not any(pid_alive(int(p)) for p in ids.read_text().split()))
    ids.unlink()
    t = time.monotonic()
    assert check.ask() is None and time.monotonic() - t < 1 and not ids.exists()  # not asked again at once


def test_the_last_good_answer_is_kept_while_the_check_hangs(monkeypatch):
    check = hardware.Check(sys.executable, "-c", "print('Card A')")
    assert check.ask().strip() == "Card A"
    monkeypatch.setattr(hardware, "CHECK_S", 0.3)
    check.command = [sys.executable, "-c", "import time; time.sleep(60)"]
    assert check.ask().strip() == "Card A"


def test_many_ask_and_the_program_runs_once(tmp_path):
    log = tmp_path / "log"
    code = "import sys,time; open(sys.argv[1],'a').write('x'); time.sleep(1); print('Card A')"
    check, got = hardware.Check(sys.executable, "-c", code, str(log)), []
    threads = [threading.Thread(target=lambda: got.append(check.ask().strip())) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert got == ["Card A"] * 4 and log.read_text() == "x"


def test_a_program_that_cannot_start_has_no_answer(tmp_path):
    assert hardware.Check(str(tmp_path / "none")).ask() is None


def test_the_worker_answers_and_works_while_vulkaninfo_hangs(worker_factory, stuck):  # noqa: F811
    check, ids = stuck
    w = worker_factory(device_memory=lambda b: 16.0)
    t = time.monotonic()
    client = rm.Client(cfg(w.url))
    h = client.health()
    assert time.monotonic() - t < 9
    assert h["device_memory_gb"]["cuda"] == 16.0 and h["engines"]
    assert rm.checking(h) == ["devices"] and not rm.still_looking(h)
    # The worker publishes engines before device detection even starts. Time the next request during the hang.
    assert soon(ids.exists) and check._running is not None
    t = time.monotonic()
    assert rm.Client(cfg(w.url)).live_health()["engines"] and time.monotonic() - t < 1.5
    assert check._running is not None


def test_a_paired_worker_offers_work_before_it_has_a_name(worker_factory, monkeypatch):  # noqa: F811
    w = worker_factory(device_memory=lambda b: 16.0)
    naming, go = threading.Event(), threading.Event()

    def name():
        naming.set()
        go.wait(5)
        return "Card A"

    monkeypatch.setattr(w.worker, "_read_machine", name)
    monkeypatch.setattr(hardware, "detect", lambda **kw: {})
    monkeypatch.setattr(w.worker, "pairing", object())
    try:
        w.worker.health(0)
        assert naming.wait(3)
        row = workers.row(cfg(w.url))
        assert row["state"] == "ok" and row["checking"] and row["why"] == rm.NOT_KNOWN
        assert any(d["memory_gb"] == 16 for d in row["devices"])
        assert w.worker.health()["checking"] == ["devices"]
    finally:
        go.set()
    assert soon(lambda: w.worker.health()["machine"] == "Card A")


@pytest.mark.parametrize("models", [False, True])
def test_a_slow_reading_never_hides_a_live_worker(worker_factory, monkeypatch, models):  # noqa: F811
    from rushes import model_devices

    w = worker_factory(device_memory=lambda b: 16.0)
    monkeypatch.setattr(hardware, "detect", lambda **kw: {})
    w.worker.health()
    client = rm.Client(cfg(w.url, probe_timeout=1.5))
    go = threading.Event()

    def delayed(*args):
        go.wait(5)
        return {"at": 123} if models else {"cpu": {"util": 23}}

    reading = Mock(side_effect=delayed)
    monkeypatch.setattr(utilization, "meters", (lambda: {}) if models else reading)
    if models:
        monkeypatch.setattr(model_devices, "worker_reading", reading)
    try:
        ask = client.model_health if models else client.live_health
        first = ask()
        assert first["engines"] and ask()["engines"]
        if models:
            assert not first["local_models"] and "models" in rm.checking(first)
        assert reading.call_count == 1
    finally:
        go.set()
    answer = ask()
    if models:
        assert answer["local_models"]["at"] == 123
    else:
        assert answer["meters"]["cpu"]["util"] == 23
    assert reading.call_count == 1


def test_a_late_poll_starts_a_fresh_reading():
    reading = worker_mod._Reading()
    reading.pending = worker_mod.Future()
    reading.pending.set_result((time.monotonic() - 60, {}, {"old": True}))
    assert reading.get({}, lambda: {"new": True}) == {"new": True}


def test_a_paired_worker_answers_during_a_model_check(worker_factory, monkeypatch):  # noqa: F811
    from rushes import model_devices
    from rushes.engines import ports

    w = worker_factory(device_memory=lambda b: 16.0)
    worker = w.worker
    monkeypatch.setattr(hardware, "detect", lambda **kw: {})
    monkeypatch.setattr(utilization, "meters", lambda: {})
    monkeypatch.setattr(model_devices, "worker_reading", lambda engines: {"at": 123})
    worker.health()
    monkeypatch.setattr(worker, "pairing", object())
    monkeypatch.setattr(ports, "manifest_models", lambda m: ("small",))
    go = threading.Event()
    monkeypatch.setattr(worker_mod.model_pin, "installed", lambda *_: go.wait(3) and {"small": ["a", "b"]} or {})
    try:
        answer = rm.Client(cfg(w.url, probe_timeout=1.5)).model_health()
        assert answer["engines"] and not answer["local_models"] and "models" in rm.checking(answer)
    finally:
        go.set()
    assert soon(lambda: worker.health(0)["engines"]["remotetest/copy"].get("models") == ["small"])


def slow_look(monkeypatch, w):
    """The look at the engines ends only when the returned event is set."""
    go, look = threading.Event(), worker_mod.Worker._probe_engines

    def probe(self):
        go.wait(30)
        look(self)

    monkeypatch.setattr(worker_mod.Worker, "_probe_engines", probe)
    w.worker._probed, w.worker._machine = None, "Card A"
    return go


def test_a_first_answer_does_not_wait_for_the_look(worker_factory, monkeypatch):  # noqa: F811
    w = worker_factory(device_memory=lambda b: 16.0)
    go = slow_look(monkeypatch, w)
    try:
        t = time.monotonic()
        h = w.worker.health(0.2)
        assert time.monotonic() - t < 2
        assert h["checking"] == ["engines", "devices"] and h["engines"] == {} and h["machine"] == "Card A"
        monkeypatch.setattr(rm, "DOCTOR_PROBE_S", 1.5)
        st = rm.doctor_probe_config(cfg(w.url))
        assert st.state == "ok" and st.checking and st.reason == rm.NOT_KNOWN
        row = workers.row(cfg(w.url))
        assert row["state"] == "ok" and row["checking"] and "unreachable" not in row["why"]
        client = rm.Client(cfg(w.url, probe_timeout=2.0))
        assert rm.why_not_offered(AUTO, client) == ("not_offered", rm.NOT_KNOWN)
        assert rm.left_out(AUTO, client)["code"] == "not_known"
    finally:
        go.set()
    assert not rm.still_looking(rm.Client(cfg(w.url)).health())  # asks again until it is known


def test_what_the_worker_said_before_is_used_meanwhile(worker_factory, monkeypatch):  # noqa: F811
    w = worker_factory(device_memory=lambda b: 16.0)
    w.worker.health()  # finish the first device check before simulating a restart
    before = rm.Client(cfg(w.url)).health()
    assert before["engines"]
    saved = rm.Client(cfg(w.url)).known()["saved_at"]
    go = slow_look(monkeypatch, w)
    try:
        client = rm.Client(cfg(w.url, probe_timeout=2.0))
        h = client.health()
        assert h["engines"] == before["engines"] and h["device_memory_gb"]["cuda"] == 16.0 and not rm.still_looking(h)
        assert h["saved_at"] == client.known()["saved_at"] == saved  # an answer from memory is not a new one
    finally:
        go.set()


@pytest.mark.parametrize("live", [False, True])
def test_old_clients_wait_for_the_whole_answer(worker_factory, monkeypatch, live):  # noqa: F811
    w = worker_factory(device_memory=lambda b: 16.0)
    monkeypatch.setattr(worker_mod, "ANSWER_WAIT_S", 0)
    monkeypatch.setattr(utilization, "meters", lambda: {})
    monkeypatch.setattr(hardware, "detect", lambda **kw: {"cpu_name": "Processor"})
    client = rm.Client(cfg(w.url))
    go = slow_look(monkeypatch, w)
    release = threading.Timer(0.2, go.set)
    release.start()
    try:
        path = "/v1/health?live=1" if live else "/v1/health"
        with client._req("GET", path, timeout=5) as response:
            answer = json.load(response)
    finally:
        go.set()
        release.cancel()
    assert answer["engines"] and answer["device_memory_gb"] == {"cuda": 16.0}
    assert answer["components"]
    keys = {
        "rushes_worker",
        "rushes_worker_minor",
        "version",
        "busy",
        "machine",
        "computer",
        "components",
        "graphics_filters",
        "engines",
        "device_memory_gb",
        "cpu_jobs",
    }
    assert set(answer) == (keys | {"meters"} if live else keys)


def test_expired_engines_are_checked_again_before_a_run(worker_factory, monkeypatch):  # noqa: F811
    w = worker_factory(device_memory=lambda b: 24.0)
    monkeypatch.setattr(hardware, "detect", lambda **kw: {})
    assert w.worker.health()["device_memory_gb"] == {"cuda": 24.0}
    w.worker._probed = (float("-inf"), w.worker._probed[1])
    w.worker.engine_ids = ["fake/ok"]  # CPU only
    monkeypatch.setattr(worker_mod, "ANSWER_WAIT_S", 0.02)
    client = rm.Client(cfg(w.url))
    ask, answers = client._ask_health, []
    go = threading.Event()
    probe = w.worker._probe_engines

    def delayed():
        go.wait(5)
        probe()

    def record(*args, **kwargs):
        answers.append(ask(*args, **kwargs))
        go.set()
        return answers[-1]

    monkeypatch.setattr(w.worker, "_probe_engines", delayed)
    monkeypatch.setattr(client, "_ask_health", record)
    try:
        h = client.health()
        assert rm.still_looking(answers[0]) and len(answers) > 1
        assert h["device_memory_gb"] == {} and list(h["engines"]) == ["fake/ok"]
        assert client.health() is h
    finally:
        go.set()


@pytest.mark.parametrize("ready_at", [14, 100])
def test_wake_uses_the_remaining_wake_time(monkeypatch, ready_at):
    now, wakes = 0.0, []

    def sleep(seconds):
        nonlocal now
        now += seconds

    def ask(*args, **kwargs):
        if now < 3 or now == 4:  # the worker drops one request after it starts
            raise rm.WorkerDisconnected("unavailable", "asleep")
        if now < ready_at:
            return {"checking": ["engines"], "engines": {}}
        return {"engines": {"ok": {}}}

    monkeypatch.setattr(rm, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep))
    client = rm.Client(cfg("http://localhost", probe_timeout=10, wake_timeout=20), wake=lambda: wakes.append(now))
    monkeypatch.setattr(client, "_ask_health", ask)
    h = client.health()
    assert wakes == [0] and now == min(ready_at, 20)
    assert bool(h["engines"]) == (ready_at < 20)


@pytest.mark.parametrize(("probe", "window", "ready_at"), [(2, 5, 4), (10, 60, 11.5), (2, 5, 100)])
def test_a_run_waits_for_the_graphics_card_of_a_computer_that_just_started(monkeypatch, probe, window, ready_at):
    now = 0.0

    def sleep(seconds):
        nonlocal now
        now += seconds

    def ask(*args, **kwargs):
        return {"engines": {"ok": {}}} if now >= ready_at else {"checking": ["engines"], "engines": {}}

    monkeypatch.setattr(rm, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep))
    client = rm.Client(cfg("http://localhost", probe_timeout=probe))
    monkeypatch.setattr(client, "_ask_health", ask)
    monkeypatch.setattr(client, "now", lambda: now)
    monkeypatch.setattr(client, "pause", sleep)
    h = client.wait_for_cold_start(window)
    ready = ready_at < window
    assert bool(h["engines"]) == ready and client.cold_start["decision"] == ("remote" if ready else "local")
    assert now <= window + probe


def test_a_page_takes_the_first_answer(monkeypatch):
    asked = []
    monkeypatch.setattr(rm.Client, "_ask_health", lambda *a, **k: asked.append(1) or {"checking": ["engines"], "engines": {}})
    from rushes import workers

    row = workers.row(cfg("http://localhost"))
    assert asked == [1] and row["checking"]


@pytest.mark.parametrize("failure", [OSError(), subprocess.CompletedProcess([], 1, "", "driver error")])
def test_failed_checks_keep_only_recent_successes(monkeypatch, failure):
    clock = 0
    monkeypatch.setattr(hardware, "time", SimpleNamespace(monotonic=lambda: clock))
    ok = subprocess.CompletedProcess([], 0, "Card A", "")
    monkeypatch.setattr(procs, "run_group", Mock(side_effect=[ok, failure, failure]))
    check = hardware.Check("vulkaninfo")
    assert check.ask() == "Card A"
    assert check.ask() == "Card A"
    clock = 86400
    assert not check.ask()


@pytest.mark.parametrize("system", ["Linux", "Darwin", "Windows"])
@pytest.mark.parametrize("query", ["machine", "memory", "ready", "meters", "job_log", "utilization"])
def test_nvidia_timeouts_end_the_process_tree(monkeypatch, system, query):
    windows = system == "Windows"
    proc = Mock(pid=123, _handle=456, _rushes_job=None)
    proc.communicate.side_effect = [subprocess.TimeoutExpired("nvidia-smi", 10), ("", "")]
    api = Mock()
    killpg = Mock()
    monkeypatch.setattr(procs, "WINDOWS", windows)
    monkeypatch.setattr(procs, "signal", SimpleNamespace(SIGKILL=9))
    monkeypatch.setattr(procs, "os", SimpleNamespace(name="nt" if windows else "posix", killpg=killpg))
    monkeypatch.setattr(procs, "_api", lambda: api)
    monkeypatch.setattr(hardware.platform, "system", lambda: system)
    monkeypatch.setattr(hardware, "_NVIDIA", hardware.Check("nvidia-smi"))
    monkeypatch.setattr(hardware, "which", lambda name: name)
    monkeypatch.setattr(utilization.shutil, "which", lambda name: name if name == "nvidia-smi" else None)
    monkeypatch.setattr(hardware, "ort_backend_available", lambda b: True)
    monkeypatch.delenv("RUSHES_DESKTOP", raising=False)
    monkeypatch.setattr(subprocess, "Popen", Mock(return_value=proc))
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=subprocess.TimeoutExpired("nvidia-smi", 10)))
    if query == "machine":
        worker_mod.Worker._read_machine()
    elif query == "memory":
        hardware.gpu_vram_gb("cuda")
    elif query == "ready":
        devices.gpu_ready("cuda")
    elif query == "job_log":
        worker_mod._gpu_memory()
    elif query == "utilization":
        monkeypatch.setattr(utilization.Path, "glob", lambda *a: [])
        utilization.gpu_busy()
    else:
        utilization._output(["nvidia-smi"])
    subprocess.Popen.assert_called_once()
    if windows:
        assert subprocess.Popen.call_args.kwargs["creationflags"] & procs.start_flags()
        api.assign.assert_called_once_with(api.create_job.return_value, proc._handle)
        api.terminate.assert_called_with(api.create_job.return_value)
        api.close.assert_called_once_with(api.create_job.return_value)
    else:
        assert subprocess.Popen.call_args.kwargs["start_new_session"]
        killpg.assert_called_with(proc.pid, 9)


def test_one_hung_nvidia_command_is_enough(monkeypatch):
    timeout = subprocess.TimeoutExpired("nvidia-smi", 10)
    run = Mock(side_effect=timeout)
    monkeypatch.setattr(hardware, "_NVIDIA", hardware.Check("nvidia-smi"))
    monkeypatch.setattr(hardware, "which", lambda name: name if name == "nvidia-smi" else None)
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(procs, "run_group", run)
    assert hardware.gpu_vram_gb("cuda") is None
    hardware.graphics()
    assert not worker_mod.Worker._read_machine()
    assert run.call_count == 1


def test_a_partial_answer_does_not_revive_an_old_card(monkeypatch):
    client = rm.Client(cfg("http://localhost"))
    client._remember({"rushes_worker": rm.PROTOCOL, "engines": {"old": {"backends": ["cuda"]}}, "machine": "Old Card"})
    saved = client.known()["saved_at"]
    monkeypatch.setattr(rm, "_wall", lambda: saved + 29 * 86400)
    h = client._with_known({"checking": ["engines"], "engines": {}})
    assert rm.still_looking(h) and not h["engines"]
    monkeypatch.setattr(rm.Client, "_ask_health", lambda *a, **kw: h)
    row = workers.row(cfg(client.cfg.url, probe_timeout=0))
    assert row["checking"] and not row["devices"] and not row["machine"]


def test_a_missing_name_is_not_borrowed_and_saved_again(monkeypatch):
    client = rm.Client(cfg("http://localhost"))
    client._remember({"rushes_worker": rm.PROTOCOL, "engines": {"old": {}}, "components": [{"name": "Old Card"}]})
    monkeypatch.setattr(client, "_ask_health", lambda *a, **kw: {"checking": ["devices"], "engines": {"cpu": {}}})
    assert not client.health().get("components")
    assert not client.known()["components"]


def test_a_new_card_does_not_inherit_memory_or_names(worker_factory, monkeypatch):  # noqa: F811
    w = worker_factory(device_memory=lambda b: 24.0).worker
    caps = {"gpus": {"nvidia": {"devices": ["Card A"]}}}
    monkeypatch.setattr(hardware, "detect", lambda **kw: caps)
    assert w.health()["device_memory_gb"] == {"cuda": 24.0}
    w.device_memory = lambda b: None
    caps.update(gpus={}, not_known=["vulkaninfo"])
    w._probed = (float("-inf"), w._probed[1])
    h = w.health()
    assert h["device_memory_gb"] == {"cuda": None}
    assert "devices" in h["checking"] and all(c["name"] != "Card A" for c in h["components"])


def test_interrupt_ends_a_running_check(monkeypatch, tmp_path):
    ids = tmp_path / "ids"
    check = hardware.Check(sys.executable, "-c", HANGS, str(ids))
    wait = threading.Event.wait

    def interrupt(event, timeout=None):
        if check._running and event is check._running[1]:
            assert soon(ids.exists, 5)
            raise KeyboardInterrupt
        return wait(event, timeout)

    monkeypatch.setattr(threading.Event, "wait", interrupt)
    with pytest.raises(KeyboardInterrupt):
        check.ask()
    try:
        assert soon(lambda: check._running is None, 2)
    finally:
        if check._running is not None:
            for pid in map(int, ids.read_text().split()):
                if pid_alive(pid):
                    os.kill(pid, signal.SIGTERM)


def test_old_client_waits_for_names_during_a_partial_check(worker_factory, monkeypatch):  # noqa: F811
    w = worker_factory(device_memory=lambda b: 16.0)
    naming, go = threading.Event(), threading.Event()

    def detect(**kwargs):
        naming.set()
        go.wait(5)
        return {"cpu_name": "Processor"}

    monkeypatch.setattr(hardware, "detect", detect)
    client = rm.Client(cfg(w.url))
    try:
        assert "devices" in rm.checking(client.live_health())
        assert naming.wait(3)
        release = threading.Timer(0.2, go.set)
        release.start()
        with client._req("GET", "/v1/health", timeout=5) as response:
            assert json.load(response)["components"]
    finally:
        go.set()


def test_model_reading_is_requested_only_by_the_chooser(worker_factory, monkeypatch):  # noqa: F811
    from rushes import model_devices

    w = worker_factory(device_memory=lambda b: 16.0)
    monkeypatch.setattr(utilization, "meters", lambda: {})
    monkeypatch.setattr(model_devices, "worker_reading", lambda engines: {"at": 123})
    client = rm.Client(cfg(w.url))
    assert "local_models" not in client.live_health()
    assert client.model_health()["local_models"] == {"at": 123}
    assert "local_models" not in client.live_health()
