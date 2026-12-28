"""A run with paired workers (#776): preflight, ``hardware.remote = "on"``, transcription and the missing-model check
see them like the worker RUSHES_REMOTE_URL names; a silent worker in a pool gives its piece back within about 45 s;
a paired worker on another Rushes version gets no pieces; a bad probe timeout does not hide the pairs."""

from __future__ import annotations

import importlib.util
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from rushes import __version__, devices, runplan, workers
from rushes.engines import PORTS, builtin_ports
from rushes.engines import remote as rm
from rushes.pipeline import preflight_plan
from rushes.stages import transcribe as tr

from .test_remote_preflight import _health, _matte_ctx, _matte_stage

PAIRED = "https://127.0.0.21:8792"


def _pair(url: str = PAIRED, wid: str = "w1") -> None:
    workers._add({"id": wid, "url": url, "token": "t" * 43, "pin": "a" * 64, "name": "", "off": []})  # noqa: SLF001


def _fakes(monkeypatch, answers: dict[str, list]) -> dict[str, rm.Client]:  # noqa: ANN001
    """One fake client per worker URL, answering health from its list (the last answer repeats)."""
    clock = [0.0]
    clients: dict[str, rm.Client] = {}

    def make(cfg: rm.RemoteConfig) -> rm.Client:
        if cfg.url not in clients:
            c = rm.Client(cfg, clock=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))
            queue = list(answers[cfg.url])

            def health(max_age=float("inf"), *, wait_s=0, queue=queue, last=answers[cfg.url][-1]):  # noqa: ANN001, ARG001
                a = queue.pop(0) if queue else last
                if isinstance(a, BaseException):
                    raise a
                return a

            monkeypatch.setattr(c, "health", health)
            monkeypatch.setattr(c, "known", lambda: None)
            clients[cfg.url] = c
        return clients[cfg.url]

    monkeypatch.setattr(rm, "shared_client", make)
    return clients


def _matte_engine(monkeypatch):  # noqa: ANN001, ANN202
    builtin_ports()
    engine = PORTS["matte"].engines()["matte/birefnet"]
    monkeypatch.setattr(engine, "_probe", lambda backend: backend == "cpu")
    monkeypatch.setattr("rushes.models.model_path", lambda model: Path(f"/{model}"))
    return engine


def _ours(health: dict) -> dict:
    return {**health, "version": __version__}  # a paired worker must run this Rushes version


def test_preflight_waits_for_a_paired_worker_as_for_the_one_named_by_address(ctx_factory, monkeypatch):
    engine = _matte_engine(monkeypatch)
    monkeypatch.delenv("RUSHES_REMOTE_URL", raising=False)
    _pair()
    down = rm.EngineError("unavailable", "worker is starting")
    clients = _fakes(monkeypatch, {PAIRED: [down, down, _ours(_health(engine, models=["birefnet-general-lite"]))]})
    ctx = _matte_ctx(ctx_factory, **{"hardware.accel": "auto", "hardware.remote_cold_start_s": 10})
    plan = preflight_plan(ctx, {"matte": _matte_stage()}, ["matte"])["matte"]
    assert plan["backend"] == "remote:cuda" and plan["decision"] == "remote"
    assert plan["attempts"] == 3 and clients[PAIRED].cold_start["attempts"] == 3


def test_every_member_of_a_pool_is_checked_for_the_model(ctx_factory, monkeypatch):
    engine = _matte_engine(monkeypatch)
    env = "http://127.0.0.20:8477"
    monkeypatch.setenv("RUSHES_REMOTE_URL", env)
    _pair()
    has = _health(engine, models=["birefnet-general-lite"])
    clients = _fakes(monkeypatch, {env: [has], PAIRED: [_ours(_health(engine, models=[]))]})
    ctx = _matte_ctx(ctx_factory, **{"hardware.accel": "auto"})
    plan = preflight_plan(ctx, {"matte": _matte_stage()}, ["matte"])["matte"]
    assert clients[PAIRED].blocked_engines == {"matte/birefnet": "remote worker lacks model birefnet-general-lite"}
    assert clients[env].blocked_engines == {}
    assert plan["backend"] == "remote:cuda" and plan["decision"] == "remote"  # the first worker keeps the pieces
    assert [c["available"] for c in plan["candidates"]][0] is False  # the member left out is listed with its fix
    assert plan["candidates"][0]["computer"] == "w1"  # ... under its own name, not the other worker's
    # the run's record and its plan say it in the same words, with a code the studio can offer the fix for
    (why,) = ctx.state["stages"]["matte"]["mesh"]["w1"]["left_out"].values()
    assert (why["code"], why["models"]) == ("model_missing", ["birefnet-general-lite"]) and "models fetch" in why["fix"]
    devices_, left = runplan._helpers(ctx, "matte", "matte", plan)
    assert devices_ == {"env": "remote:cuda"} and left == [{"id": "w1", **why}]


def test_a_paired_computer_on_which_nothing_can_run_is_said_during_the_step(ctx_factory, monkeypatch):
    engine = _matte_engine(monkeypatch)
    env = "http://127.0.0.20:8477"
    monkeypatch.setenv("RUSHES_REMOTE_URL", env)
    _pair()
    has = _health(engine, models=["birefnet-general-lite"])
    _fakes(monkeypatch, {env: [has], PAIRED: [_ours({**has, "engines": {}})]})
    ctx = _matte_ctx(ctx_factory, **{"hardware.accel": "auto"}).for_stage("matte")
    said = []
    monkeypatch.setattr(type(ctx.events), "open_stages", property(lambda _s: ["matte"]))
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **kw: said.append((kind, message, kw["fix"])))
    for _ in range(2):
        ctx.engines.select("matte")
    assert len(said) == 1 and said[0][0] == "notice" and "cannot run matte/birefnet" in said[0][1]


def test_remote_on_counts_a_paired_worker(monkeypatch):
    monkeypatch.delenv("RUSHES_REMOTE_URL", raising=False)
    on = {"hardware.remote": "on", "hardware.accel": "cpu"}
    get = lambda k, d=None: on.get(k, d)  # noqa: E731
    assert devices.missing(get, ask_worker=False)[0] == [
        "the device you chose has no address here (RUSHES_REMOTE_URL is not set)"
    ]
    _pair()
    assert devices.missing(get, ask_worker=False) == ([], "the other device")
    _fakes(monkeypatch, {PAIRED: [{"rushes_worker": rm.PROTOCOL, "engines": {}}]})
    assert devices.missing(get) == ([], "the other device")
    assert devices._worker_row("on") is None  # noqa: SLF001 - the Hardware screen lists it as a paired row
    _fakes(monkeypatch, {PAIRED: [rm.EngineError("unavailable", "no answer in 2 s")]})
    gone, _ = devices.missing(get)
    assert gone == ["the device you chose, https://127.0.0.21:8792, does not answer (no answer in 2 s)"]


def test_transcription_without_local_faster_whisper_uses_a_paired_worker(ctx_factory, monkeypatch):
    monkeypatch.delenv("RUSHES_REMOTE_URL", raising=False)
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None if name == "faster_whisper" else real(name, *a))
    monkeypatch.delitem(__import__("sys").modules, "faster_whisper", raising=False)
    monkeypatch.setattr(tr, "which", lambda name: None)
    monkeypatch.delenv("RUSHES_WHISPER_BIN", raising=False)
    ctx = ctx_factory(**{"transcribe.engine": "auto"})
    assert tr.asr_engine(ctx, sidecar=False) == "none"
    _pair()
    assert tr.asr_engine(ctx, sidecar=False) == "faster-whisper"  # a paired worker may run it


def test_a_bad_probe_timeout_does_not_hide_the_paired_workers(monkeypatch):
    monkeypatch.delenv("RUSHES_REMOTE_URL", raising=False)
    monkeypatch.setenv("RUSHES_REMOTE_PROBE_TIMEOUT", "soon")
    _pair()
    (cfg,) = rm.configs_from_env()
    assert cfg.url == PAIRED and cfg.probe_timeout == 10.0


def test_a_paired_worker_on_another_rushes_version_gets_no_pieces(monkeypatch):
    builtin_ports()
    engine = PORTS["matte"].engines()["matte/birefnet"]
    other = {**_health(engine, models=["birefnet-general-lite"]), "version": "0.0.1"}
    paired = rm.Client(rm.RemoteConfig(PAIRED, pin="a" * 64))
    monkeypatch.setattr(paired, "health_or_known", lambda: other)
    assert rm.all_remote_backends(engine, paired) == ()
    kind, why = rm.why_not_offered(engine, paired)
    assert kind == "version_mismatch" and "runs Rushes 0.0.1" in why and "update the other device" in why
    monkeypatch.setattr(paired, "health_or_known", lambda: {**other, "version": __version__})
    assert rm.all_remote_backends(engine, paired) == ("remote:cuda",)
    named = rm.Client(rm.RemoteConfig("http://127.0.0.20:8477"))  # RUSHES_REMOTE_URL: engine versions only, as before
    monkeypatch.setattr(named, "health_or_known", lambda: other)
    assert rm.all_remote_backends(engine, named) == ("remote:cuda",)


def test_hardware_and_the_run_agree_when_only_the_engine_differs(monkeypatch):
    builtin_ports()
    engine = PORTS["encode"].engines()["encode/ffmpeg"]
    health = _ours(_health(engine, models=[]))
    health["engines"][engine.manifest.id]["version"] = "different"
    monkeypatch.setattr(rm.Client, "_health_once", lambda self, *_, **__: health)  # what a run and a page both ask
    cfg = rm.RemoteConfig(PAIRED, pin="a" * 64, worker_id="one")
    row = workers.row(cfg)
    assert row["state"] == "update" and "older" in row["why"]
    client = rm.Client(cfg)
    assert not rm.all_remote_backends(engine, client)
    assert "older" in rm.why_not_offered(engine, client)[1]
    for version, side in (("0.1.0", "the other device"), ("99.0", "this computer")):
        health["version"] = version
        assert workers.row(cfg)["update"] == side
        assert f"update {side}" in rm.why_not_offered(engine, client)[1]


class _Silent(BaseHTTPRequestHandler):
    """A worker that went to sleep in the middle of a run: the stream starts, then nothing; a cancel never answers."""

    def log_message(self, *a) -> None:  # noqa: ANN002
        pass

    def do_POST(self) -> None:  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        self.wfile.write(b'{"log": "started"}\n')
        self.wfile.flush()
        time.sleep(30)

    def do_DELETE(self) -> None:  # noqa: N802
        time.sleep(30)


def test_a_silent_worker_in_a_pool_counts_as_gone_and_its_piece_moves_on(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Silent)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        client = rm.Client(rm.RemoteConfig(f"http://127.0.0.1:{srv.server_address[1]}", token="t" * 32, heartbeat_s=60))
        msg = {"rushes_worker": rm.PROTOCOL, "job": "c" * 32, "lease_s": 30}
        t0 = time.monotonic()
        with pytest.raises(rm.WorkerDisconnected):
            client.run(msg, lambda s: None, idle_timeout=1.0)
        assert time.monotonic() - t0 < 5  # the silence, not the 15 minutes; the cancel of the job does not hold it
    finally:
        srv.shutdown()
        srv.server_close()

    # the pool passes the limit to each run; one worker keeps the old one
    seen: list = []
    monkeypatch.setattr(rm.Client, "run", lambda self, msg, on_log, **kw: seen.append(kw.get("idle_timeout")) or {})
    builtin_ports()
    engine = PORTS["matte"].engines()["matte/birefnet"]
    a, b = rm.Client(rm.RemoteConfig("http://a.invalid")), rm.Client(rm.RemoteConfig("http://b.invalid"))
    for rem, want in ((rm.RemoteEngine(engine, a, members=[b]), rm.POOL_SILENCE_S), (rm.RemoteEngine(engine, a), None)):
        with pytest.raises(rm.EngineError):  # the fake run answers no job id
            rem._transfer(a, 1, _Ctx(), 0, None, recheck=False)  # noqa: SLF001
        assert seen.pop() == want
    assert rm.POOL_SILENCE_S == 45.0


class _Ctx:
    utilization = None
    backend = "remote:cuda"
    params: dict = {}  # noqa: RUF012
    must_fit = False

    def cancelled(self) -> bool:
        return False

    def log(self, s: str) -> None:
        pass


def test_a_worker_offers_only_the_devices_it_has(monkeypatch):
    """The sound tagger said yes to every backend: a PC with an NVIDIA card was listed with Apple and AMD devices too."""
    from types import SimpleNamespace

    ort = SimpleNamespace(get_available_providers=lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"], __spec__=object())
    monkeypatch.setitem(__import__("sys").modules, "onnxruntime", ort)
    port = next(p for p in builtin_ports() if "audiotag/ced-base" in p.engines())
    eng = port.engines()["audiotag/ced-base"]
    assert [b for b in eng.manifest.backends if eng.probe(b)] == ["cuda", "cpu"]
