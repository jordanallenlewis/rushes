"""A paired computer answers at once while its graphics card is still being looked at (#1216)."""

import os
import signal
import subprocess
import sys
import threading
import time

import pytest

from rushes import devices, hardware, workers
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
    yield check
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


def test_a_program_that_cannot_start_is_an_answer(tmp_path):
    assert hardware.Check(str(tmp_path / "none")).ask() == ""


def test_the_worker_answers_and_works_while_vulkaninfo_hangs(worker_factory, stuck):  # noqa: F811
    w = worker_factory(device_memory=lambda b: 16.0)
    w.worker._probed, w.worker._names = None, (False, [])
    t = time.monotonic()
    client = rm.Client(cfg(w.url))
    h = client.health()
    assert time.monotonic() - t < 9 and stuck._running is not None  # the check still hangs
    assert h["device_memory_gb"]["cuda"] == 16.0 and h["engines"]
    assert rm.checking(h) == ["devices"] and not rm.still_looking(h)
    t = time.monotonic()
    assert rm.Client(cfg(w.url)).live_health()["engines"] and time.monotonic() - t < 1.5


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
    before = rm.Client(cfg(w.url)).health()
    assert before["engines"]
    saved = rm.Client(cfg(w.url)).known()["saved_at"]
    go = slow_look(monkeypatch, w)
    try:
        client = rm.Client(cfg(w.url, probe_timeout=2.0))
        h = client.health()
        assert h["engines"] == before["engines"] and h["device_memory_gb"]["cuda"] == 16.0 and not rm.still_looking(h)
        assert client.known()["saved_at"] == saved  # an answer from memory is not a new one
    finally:
        go.set()


def test_memory_that_was_not_told_this_time_keeps_its_last_value(worker_factory):  # noqa: F811
    w = worker_factory(device_memory=lambda b: 16.0)
    assert w.worker.health()["device_memory_gb"] == {"cuda": 16.0}
    w.worker.device_memory = lambda b: None
    w.worker._probed = (float("-inf"), w.worker._probed[1])
    assert w.worker.health()["device_memory_gb"] == {"cuda": 16.0}


def test_names_known_before_stay_and_unknown_ones_are_said(worker_factory, monkeypatch):  # noqa: F811
    w = worker_factory(device_memory=lambda b: 16.0)
    caps = {"gpus": {}, "not_known": [], "vulkan_devices": [], "cpu_name": "Processor A"}
    monkeypatch.setattr(hardware, "detect", lambda **k: caps)
    monkeypatch.setattr(devices, "worker_components", lambda b, c: [{"name": "Card A", "kind": "GPU"}])
    w.worker._probed = None
    h = w.worker.health()
    assert h["checking"] == [] and h["components"][0]["name"] == "Card A"
    caps["not_known"] = ["vulkaninfo"]
    monkeypatch.setattr(devices, "worker_components", lambda b, c: [{"name": "Processor A", "kind": "CPU"}])
    w.worker._name_devices()
    assert w.worker.health()["components"][0]["name"] == "Card A" and w.worker.health()["checking"] == []
