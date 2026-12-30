"""The first run (rushes.settings, rushes.devices, `rushes setup`, the studio's setup endpoints): choices land on the
profile keys the command line uses, skipping everything changes nothing, a chosen device that is gone stops the run."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from rushes import devices, firstrun, hardware, lease, settings
from rushes.cli import call, main
from rushes.contract import RushesError
from rushes.engines import PORTS, builtin_ports
from rushes.engines import remote as rm
from rushes.pipeline import load_state, preflight_plan, run
from rushes.profiles import ProfileError, load
from rushes.serve import ai

from .test_lease import end, holder_process, wait_held
from .test_remote_preflight import _fake_client, _health, _matte_ctx, _matte_stage

WORKER = "http://worker.invalid"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for p in ai.PROVIDERS:
        monkeypatch.delenv(p.key_env, raising=False)
    monkeypatch.setattr(hardware, "gpu_programs", lambda b, exclude=(): [])
    yield
    lease.release_all()


@pytest.fixture
def gpu(monkeypatch):
    """One usable NVIDIA GPU; ``gpu["here"] = False`` unplugs it."""
    state = {"here": True}
    caps = {"gpus": {"nvidia": {"devices": ["Test GPU, 1.0, 8192 MiB", "Second GPU, 1.0, 4096 MiB"]}}, "cpu_count": 8}
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: caps)
    monkeypatch.setattr(devices, "gpu_ready", lambda b: state["here"] and b == "cuda")
    return state


@pytest.fixture
def worker(monkeypatch):
    """A worker set up by address, as doctor's probe reports it."""
    st = rm.RemoteStatus("ok", worker=WORKER, machine="Worker GPU", device_memory_gb={"cuda": 16.0})
    monkeypatch.setenv("RUSHES_REMOTE_URL", WORKER)
    monkeypatch.setattr(rm, "doctor_probe", lambda *a, **k: st)
    return st


def answers(*given: str):
    left = list(given)

    def ask(prompt: str) -> str:
        if not left:
            raise EOFError
        return left.pop(0)

    ask.left = left
    return ask


# ------------------------------------------------------------------------------------------------ the settings layer
def test_a_clean_computer_has_no_settings_and_the_defaults():
    assert not settings.exists() and settings.read() == {}
    p = load("talking-head")
    assert p.get("hardware.accel") == "auto" and p.get("hardware.missing") == "fallback" and p.get("llm.provider") == "auto"


def test_settings_sit_between_base_and_the_users_profiles(tmp_path, monkeypatch):
    settings.write({"hardware.accel": "cuda", "llm.provider": "none"})
    p = load("talking-head")
    assert p.get("hardware.accel") == "cuda" and p.source["hardware.accel"] == str(settings.path())
    (tmp_path / "mine.toml").write_text('extends = "talking-head"\n[hardware]\naccel = "rocm"\n')
    mine = load("mine", [str(tmp_path)])
    assert mine.get("hardware.accel") == "rocm" and mine.get("llm.provider") == "none"
    assert load("talking-head", overrides=["hardware.accel=cpu"]).get("hardware.accel") == "cpu"
    monkeypatch.setenv("RUSHES_PROFILE_SEARCH", "builtin")
    assert load("talking-head").get("hardware.accel") == "auto"


def test_an_agent_session_goes_on_without_the_keys_it_may_not_take(monkeypatch):
    settings.write({"llm.provider": "openai", "llm.model": "m", "llm.api_key_env": "MY_KEY", "hardware.accel": "cpu"})
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    p = load("talking-head")
    assert p.get("llm.provider") == "auto" and p.get("llm.api_key_env") == "" and p.get("hardware.accel") == "cpu"
    settings.write({"llm.provider": "none", "llm.model": None, "llm.api_key_env": None})
    assert load("talking-head").get("llm.provider") == "none"  # "no AI" only sends less


def test_bad_settings_are_refused_and_leave_the_file_alone():
    settings.write({"hardware.reserve": "studio"})
    before = settings.path().read_text()
    with pytest.raises(ProfileError, match="hardware.reserve"):
        settings.write({"hardware.reserve": "forever"})
    assert settings.path().read_text() == before and [p.name for p in settings.path().parent.glob(".settings*")] == []
    settings.path().write_text('[captions]\nstyle = "x"\n')
    with pytest.raises(ProfileError, match="does not belong here"):
        load("talking-head")


# ------------------------------------------------------------------------------------------------ rushes setup
def test_skipping_every_step_changes_nothing_and_ends_the_first_run(gpu, worker, capsys):
    before = load("talking-head").values
    ask = answers("s", "s", "s")
    firstrun.run(ask)
    out = capsys.readouterr().out
    assert ask.left == [] and out.count("Skipped. Nothing was changed.") == 3
    assert "4 of 4: Footage" in out and "rushes run <folder>" in out
    assert settings.exists() and settings.read() == {} and load("talking-head").values == before


def test_the_end_of_the_input_skips_the_rest(gpu, capsys):
    firstrun.run(answers())
    assert settings.read() == {} and "rushes run <folder>" in capsys.readouterr().out


def test_choosing_everything_writes_the_command_lines_keys(gpu, worker, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-real-key")
    row = {"what": "Video export", "where": "GPU", "state": "ok", "text": "2 s of 1080p video in 0.5 s (fake)"}
    monkeypatch.setattr(devices, "check", lambda f: {"rows": [row], "estimate": {"speed": 4.0, "encoder": "fake"}, "ok": True})
    firstrun.run(answers("yes", "studio", "yes", "openai", "some-model", "yes"))
    assert settings.read() == {
        "hardware.accel": "cuda",
        "hardware.remote": "on",
        "hardware.reserve": "studio",
        "hardware.missing": "stop",
        "llm.provider": "openai",
        "llm.model": "some-model",
        "llm.api_key_env": "OPENAI_API_KEY",
        "llm.detect": False,
    }
    assert "sk-test" not in settings.path().read_text()
    out = capsys.readouterr().out
    assert "one Rushes run at a time" in out and "locked" not in out.lower()
    assert "Video export: GPU: 2 s" in out and "about 4x real time" in out
    load("talking-head")  # every value is valid in a profile


def test_enter_keeps_the_defaults(gpu, monkeypatch):
    monkeypatch.setattr(devices, "check", lambda f: {"rows": [], "estimate": None, "ok": True})
    firstrun.run(answers("", "", "", ""))
    got = settings.read()
    assert got["hardware.accel"] == "cuda" and got["hardware.reserve"] == "run" and got["llm.provider"] == "auto"


def test_not_using_the_gpu_keeps_the_worker(gpu, worker):
    devices.choose(gpu=False, worker=True)
    got = settings.read()
    assert got["hardware.accel"] == "cpu" and got["hardware.encode"] == "cpu" and got["hardware.remote"] == "on"
    devices.choose(gpu=True, worker=False)
    got = settings.read()
    assert got["hardware.accel"] == "cuda" and "hardware.encode" not in got and got["hardware.remote"] == "off"
    devices.choose(gpu=False)
    assert "hardware.missing" not in settings.read()  # nothing is chosen by name any more


def test_the_command_reports_as_json_and_needs_a_terminal_to_ask(gpu, worker, monkeypatch, capsys):
    env, rc = call(["setup", "--json"])
    assert rc == 0 and env["command"] == "setup" and env["data"]["done"] is False
    assert env["data"]["hardware"]["worker"]["name"] == "Worker GPU" and env["data"]["ai"]["none"]["in_use"] is False
    assert not settings.exists()
    monkeypatch.setattr(sys, "stdin", open(os.devnull))  # noqa: SIM115
    assert main(["setup"]) != 0 and "needs a terminal" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ the report
def test_the_report_names_one_gpu_in_use_and_why_not_the_other(gpu, worker):
    r = devices.report()
    assert [(g["name"], g["usable"], g["memory_gb"]) for g in r["gpus"]] == [("Test GPU", True, 8), ("Second GPU", False, 4)]
    assert "one GPU at a time" in r["gpus"][1]["why"]
    assert r["gpu"] == {"available": True, "chosen": True, "missing": None}
    assert r["worker"]["state"] == "ok" and r["worker"]["chosen"] and r["reserve"] == "run"
    assert r["reserved"] == {"studio": False, "run": None}


def test_the_report_names_big_programs_and_a_gpu_that_is_gone(gpu, monkeypatch):
    rows = [{"pid": 7, "name": "game", "mib": 4096}, {"pid": 8, "name": "small", "mib": 20}]
    monkeypatch.setattr(hardware, "gpu_programs", lambda b, exclude=(): rows)
    r = devices.report()
    assert [p["name"] for p in r["programs"]["big"]] == ["game"]
    assert any("game (pid 7) is using 4.0 GB" in x for x in firstrun.hardware_lines(r))
    devices.choose(gpu=True)
    gpu["here"] = False
    r = devices.report()
    assert "not found" in r["gpu"]["missing"] and r["gpu"]["chosen"]
    devices.choose(gpu=True)  # kept chosen, not replaced by the CPU
    assert settings.read()["hardware.accel"] == "cuda"


# ------------------------------------------------------------------------------------------------ a device that is gone
@pytest.fixture
def matte(monkeypatch):
    builtin_ports()
    engine = PORTS["matte"].engines()["matte/birefnet"]
    monkeypatch.setattr(engine, "_probe", lambda backend: backend == "cpu")
    monkeypatch.setattr("rushes.models.model_path", lambda model: Path(f"/{model}"))
    return engine


def test_a_chosen_worker_that_is_gone_stops_the_run_before_any_work(ctx_factory, monkeypatch, matte):
    _fake_client(monkeypatch, matte, [rm.EngineError("unavailable", "connection refused")], [0.0])
    ran = []
    stages = {"matte": _matte_stage(lambda ctx: ran.append(True))}
    monkeypatch.setattr("rushes.pipeline.load_stages", lambda: stages)
    chosen = {"hardware.remote": "on", "hardware.missing": "stop", "hardware.remote_cold_start_s": 0}
    ctx = _matte_ctx(ctx_factory, **chosen)
    assert run(ctx, only=["matte"]) is False and ran == []
    rec = load_state(ctx)["stages"]["matte"]
    assert rec["phase"] == "preflight" and "the device you chose, http://worker.invalid, does not answer" in rec["error"]
    assert "Only the CPU is left" in rec["error"] and "rushes setup" in rec["fix"]


def test_a_chosen_worker_without_an_address_stops_too(ctx_factory, matte):
    ctx = _matte_ctx(ctx_factory, **{"hardware.remote": "on", "hardware.missing": "stop"})
    with pytest.raises(RushesError, match="RUSHES_REMOTE_URL is not set") as e:
        preflight_plan(ctx, {"matte": _matte_stage()}, ["matte"])
    assert e.value.envelope_kind == "engine_unavailable"


def test_doctor_names_what_is_gone_without_waking_the_worker(monkeypatch, capsys):
    settings.write({"hardware.remote": "on", "hardware.missing": "stop"})
    env, _rc = call(["doctor", "--json"])
    assert any("RUSHES_REMOTE_URL is not set" in w and "rushes setup" in w for w in env["warnings"])
    assert env["data"]["reservation"] == {"held_by": None, "reserve": "run"}

    def never(cfg):
        raise AssertionError("doctor asked the worker in a way that may wake it")

    monkeypatch.setattr(rm, "shared_client", never)
    monkeypatch.setenv("RUSHES_REMOTE_URL", WORKER)
    assert devices.missing(load("talking-head").get, ask_worker=False)[0] == []


def test_fallback_goes_on_with_a_warning(ctx_factory, monkeypatch, matte):
    said = []
    monkeypatch.setattr("rushes.pipeline.log", said.append)
    _fake_client(monkeypatch, matte, [rm.EngineError("unavailable", "connection refused")], [0.0])
    chosen = {"hardware.remote": "on", "hardware.missing": "fallback", "hardware.remote_cold_start_s": 0}
    plan = preflight_plan(_matte_ctx(ctx_factory, **chosen), {"matte": _matte_stage()}, ["matte"])["matte"]
    assert plan["backend"] == "cpu"
    assert any(s.startswith("WARNING: the device you chose") and "far slower" in s for s in said)


def test_a_chosen_worker_is_used_when_this_computers_gpu_is_not(ctx_factory, monkeypatch, matte):
    _fake_client(monkeypatch, matte, [_health(matte, models=["birefnet-general-lite"])], [0.0])
    ctx = _matte_ctx(ctx_factory, **{"hardware.accel": "cpu", "hardware.remote": "on", "hardware.missing": "stop"})
    assert preflight_plan(ctx, {"matte": _matte_stage()}, ["matte"])["matte"]["backend"] == "remote:cuda"


def test_a_chosen_gpu_that_is_gone(gpu, monkeypatch):
    values = {"hardware.accel": "cuda", "hardware.remote": "auto"}
    assert devices.missing(lambda k, d=None: values.get(k, d)) == ([], "this computer's GPU")
    gpu["here"] = False
    gone, left = devices.missing(lambda k, d=None: values.get(k, d))
    assert left is None and "hardware.accel = cuda" in gone[0]
    values["hardware.accel"] = "auto"  # nothing chosen by name: nothing to miss
    assert devices.missing(lambda k, d=None: values.get(k, d))[0] == []


def test_a_named_gpu_an_engine_cannot_use_is_said_in_the_run(ctx_factory, matte):
    ctx = _matte_ctx(ctx_factory, **{"hardware.accel": "cuda", "hardware.remote": "off"})
    ctx.stage = "matte"
    bound = ctx.engines.select("matte")
    assert bound.backends == ("cpu",) and [n["kind"] for n in bound.notices] == ["device_missing"]
    assert ctx.engines.select("matte", probe=True).notices == []


# ------------------------------------------------------------------------------------------------ reservations
def test_a_studio_reservation_is_busy_for_others_and_open_to_its_own_runs(monkeypatch):
    studio = holder_process(lease.STUDIO)
    try:
        pid = wait_held(studio)
        assert lease.reserved_by_studio() and lease.busy(lease.LEASE)
        assert not lease.try_acquire(lease.LEASE, "me")
        assert lease.holder(lease.LEASE) == f"pid {pid}: test holder"
        monkeypatch.setenv(lease.STUDIO_ENV, str(pid))  # a run that studio started
        assert not lease.busy(lease.LEASE) and lease.try_acquire(lease.LEASE, "me")
    finally:
        end(studio)
    monkeypatch.delenv(lease.STUDIO_ENV)
    assert not lease.reserved_by_studio()  # a studio that died reserves nothing


def test_one_action_releases_every_reservation(gpu, capsys):
    studio, other = holder_process(lease.STUDIO), None
    try:
        studio_pid = wait_held(studio)
        env = {**os.environ, lease.STUDIO_ENV: str(studio_pid)}
        code = "import os, time\nfrom rushes import lease\nlease.acquire('gpu', 'a run')\nprint('held', os.getpid(), flush=True)\ntime.sleep(600)"
        other = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, env=env)
        other_pid = wait_held(other)
        assert main(["setup", "--release"]) == 0
        out = capsys.readouterr().out
        assert f"pid {studio_pid}" in out and f"pid {other_pid}: a run" in out
        assert other.poll() is None
        if os.name == "nt":  # a file that another process has open stays, and the hold with it, until that process ends
            assert len(lease.release_everything()["kept"]) == 2 and lease.reserved_by_studio()
            for p in (other, studio):
                end(p)
        assert not lease.busy(lease.LEASE) and not lease.reserved_by_studio()
        assert lease.try_acquire(lease.LEASE, "me")
        lease.release_all()
        assert main(["setup", "--release"]) == 0 and "No GPU reservation" in capsys.readouterr().out
    finally:
        for p in (studio, other):
            if p is not None:
                p.kill()
                p.wait()


def test_the_studio_reserves_again_after_a_release(gpu):
    devices.choose(gpu=True, reserve="studio")
    assert devices.hold_for_studio() and lease.studio_held()
    assert lease.release_everything()["released"] and not lease.studio_held()
    assert devices.hold_for_studio() and lease.studio_held()
    devices.choose(reserve="run")
    assert not devices.hold_for_studio() and not lease.studio_held()


def test_a_studio_reservation_changes_no_cache_key(ctx_factory, monkeypatch, matte):
    from rushes import pipeline

    monkeypatch.setattr(matte, "_probe", lambda backend: backend in ("cuda", "cpu"))
    st = _matte_stage()
    key = pipeline.cache_key(_matte_ctx(ctx_factory, **{"hardware.accel": "cuda"}), st)
    studio = holder_process(lease.STUDIO)
    try:
        wait_held(studio)
        held = _matte_ctx(ctx_factory, **{"hardware.accel": "cuda", "hardware.reserve": "studio"})
        assert pipeline.cache_key(held, st) == key
    finally:
        studio.kill()
        studio.wait()


# ------------------------------------------------------------------------------------------------ the short test
def test_the_tiny_model_really_runs_on_the_cpu():
    pytest.importorskip("onnxruntime")
    assert devices._run_tiny("cpu") > 0


def test_the_check_says_what_ran_where_and_estimates_only_what_it_measured(monkeypatch):
    monkeypatch.setattr(devices, "_check_model", lambda p: devices._row("Model calculation", "CPU", "ok", "Ran in 3 ms"))
    measured = {"speed": 5.0, "encoder": "x"}
    monkeypatch.setattr(devices, "_check_encode", lambda p: devices._row("Video export", "CPU", "ok", "t", estimate=measured))
    c = devices.check(ai.check_row)
    assert [r["what"] for r in c["rows"]] == ["Model calculation", "Video export", "AI"]  # no worker: no line about one
    assert c["estimate"] == measured and c["ok"] and c["rows"][2]["state"] == "skipped"
    monkeypatch.setattr(devices, "_check_encode", lambda p: devices._row("Video export", "CPU", "failed", "t"))
    c = devices.check(ai.check_row)
    assert c["estimate"] is None and c["ok"] is False


def test_the_check_names_a_chosen_gpu_that_is_gone(gpu):
    devices.choose(gpu=True)
    gpu["here"] = False
    row = devices._check_model(load("talking-head"))
    assert row["state"] == "failed" and "not found" in row["text"]


# ------------------------------------------------------------------------------------------------ the studio
@pytest.fixture
def client(tmp_path):
    pytest.importorskip("starlette")
    pytest.importorskip("httpx")
    from .test_serve_api import AUTH, make_client

    root = tmp_path / "root"
    root.mkdir()
    c = make_client(root)
    c.headers.update(AUTH)
    return c


def test_the_studios_first_run_skipped(client):
    assert client.get("/api/setup").json()["data"] == {"done": False, "first": True}
    assert client.post("/api/setup", json={}).json()["data"] == {"done": True}
    assert client.get("/api/setup").json()["data"] == {"done": True, "first": False} and settings.read() == {}


def test_the_studio_chooses_devices_and_releases_them(client, gpu, worker):
    r = client.post("/api/hardware", json={"gpu": True, "worker": True, "reserve": "studio"})
    d = r.json()["data"]
    assert r.status_code == 200 and d["reserve"] == "studio" and d["reserved"]["studio"] is True
    assert settings.read()["hardware.remote"] == "on" and load("talking-head").get("hardware.accel") == "cuda"
    assert len(client.post("/api/hardware/release", json={}).json()["data"]["released"]) == 1
    assert client.get("/api/hardware").json()["data"]["reserved"]["studio"] is False
    for bad in ({"gpu": "yes"}, {"reserve": "always"}, {"path": "/x"}):
        assert client.post("/api/hardware", json=bad).status_code == 400


def test_an_open_studio_holds_the_gpu_and_gives_it_back(tmp_path, gpu):
    pytest.importorskip("starlette")
    from .test_serve_api import make_client

    devices.choose(gpu=True, reserve="studio")
    with make_client(tmp_path):
        assert lease.studio_held()
    assert not lease.studio_held()


def test_the_studio_chooses_an_ai_service_without_ever_taking_a_key(client, monkeypatch):
    assert client.post("/api/ai/choose", json={"service": "none"}).status_code == 200
    d = client.get("/api/ai").json()["data"]
    assert d["none"]["in_use"] and not d["local"]["in_use"] and d["own"] is False
    r = client.post("/api/ai/choose", json={"service": "openai", "model": "m"})
    assert r.status_code == 400 and "OPENAI_API_KEY is not set" in r.json()["error"]["message"]
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-real-key")
    assert client.post("/api/ai/choose", json={"service": "openai"}).status_code == 400  # no model name
    assert client.post("/api/ai/choose", json={"service": "openai", "model": "m"}).status_code == 200
    d = client.get("/api/ai").json()["data"]
    assert next(p for p in d["providers"] if p["id"] == "openai")["in_use"] and not d["local"]["in_use"]
    assert "sk-test" not in settings.path().read_text()
    assert client.post("/api/ai/choose", json={"service": "local"}).status_code == 200
    assert settings.read() == {"llm.provider": "auto"}
    for bad in ({"service": "x"}, {"service": "none", "key": "k"}, {"service": "openai", "model": "a\nb"}):
        assert client.post("/api/ai/choose", json=bad).status_code == 400


def test_the_studios_check_answers_with_rows(client, monkeypatch):
    monkeypatch.setattr(devices, "check", lambda f: {"rows": [f()], "estimate": None, "ok": True})
    d = client.post("/api/setup/check", json={}).json()["data"]
    assert d["rows"][0]["what"] == "AI" and json.dumps(d)


def test_concurrent_settings_writes_do_not_lose_each_other():
    import threading  # noqa: PLC0415

    orig = settings.read
    gate = threading.Barrier(2, timeout=0.5)

    def slow_read():
        out = orig()
        try:
            gate.wait()  # both writers read before either replaces, unless the write holds a lock
        except threading.BrokenBarrierError:
            pass
        return out

    settings.read = slow_read
    try:
        a = threading.Thread(target=settings.write, args=({"hardware.accel": "cuda"},))
        b = threading.Thread(target=settings.write, args=({"llm.provider": "none"},))
        a.start()
        b.start()
        a.join()
        b.join()  # noqa: E702
    finally:
        settings.read = orig
    assert orig() == {"hardware.accel": "cuda", "llm.provider": "none"}


def test_install_best_is_a_fixed_studio_job(client, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    import anyio
    import httpx

    from rushes import tools
    from rushes.serve.runs import Runs

    seen = []

    def start(self, take, profile, outdir, argv, events):
        seen.append((argv, events))
        return SimpleNamespace(view=lambda: {"run_id": "install"})

    monkeypatch.setattr(Runs, "start", start)
    monkeypatch.setattr(tools, "can_install_runtimes", lambda: True)

    async def inline(fn, *args):
        return fn(*args)

    monkeypatch.setattr(anyio.to_thread, "run_sync", inline)

    async def check():
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url=str(client.base_url), headers=dict(client.headers)) as api:
            assert (await api.get("/api/setup/tools")).json()["data"]["guides"]
            assert (await api.head("/api/setup/tools")).status_code == 200 and not seen
            assert (await api.post("/api/setup/tools", json={"tool": "other"})).status_code == 400
            assert (await api.post("/api/setup/tools", json={})).status_code == 202
            for bad in ([], {}, ["arbitrary-package"], ["onnxruntime", "onnxruntime"], [[]], "faster-whisper"):
                assert (await api.post("/api/setup/tools", json={"runtimes": bad})).status_code == 400
            runtimes = {"runtimes": ["faster-whisper", "onnxruntime"]}
            assert (await api.post("/api/setup/tools", json=runtimes)).status_code == 202
            monkeypatch.setenv("RUSHES_DESKTOP", "cpu")
            monkeypatch.delenv("RUSHES_MANAGED", raising=False)
            blocked = (await api.get("/api/setup/tools")).json()["data"]
            assert not blocked["items"] and "different engine" in blocked["guides"][0]
            assert (await api.post("/api/setup/tools", json={})).status_code == 400

    asyncio.run(check())
    base = ["tools", "install", "best", "--yes"]
    assert seen == [(base, False), ([*base, "--setup-runtime", "faster-whisper", "--setup-runtime", "onnxruntime"], False)]
