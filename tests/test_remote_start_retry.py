"""A remote worker whose model fails to start (the first jobs after a restart): the matte goes back to the worker,
says why, and reports the device that really computes (issue 836). A real `rushes.worker.Worker` over HTTP; its engine
fails the model start on scripted calls. Nothing here sleeps for real except the shortened retry pauses."""

from __future__ import annotations

import io
import json
import threading

import numpy as np
import pytest

from rushes.artifacts import read_artifact
from rushes.engines import BoundEngine, Engines, Manifest
from rushes.engines import remote as rm
from rushes.engines.matte import MATTE, MatteReq, MatteRes, write_alpha
from rushes.engines.ports import FnEngine, ProviderCreationError
from rushes.events import Events
from rushes.stages import matte as stage_matte
from rushes.worker import Worker, make_server

from .test_matte import FPS, _ctx, _ramp_clip, ffmpeg_only, user_cache  # noqa: F401 - the autouse cache fixture

TOKEN = "test-token-0123456789"
ENGINE_ID = "matte/restart-fake"
REASON = "provider error: fake: the device is out of memory"


class Card:
    """Which of the worker's jobs fail to start the model; every job the worker's card and this computer ran."""

    def __init__(self) -> None:
        self.fail: set[int] = set()
        self.remote: list[int] = []
        self.local: list[int] = []
        self.lock = threading.Lock()

    def engine(self) -> FnEngine:
        def run(req: MatteReq, ctx) -> MatteRes:  # noqa: ANN001
            worker = threading.current_thread() is not threading.main_thread() and not threading.current_thread().name.startswith(
                "rushes-matte"
            )
            with self.lock:
                if worker:
                    call = len(self.remote) + 1
                    self.remote.append(req.f0)
                else:
                    self.local.append(req.f0)
            if worker and call in self.fail:
                raise ProviderCreationError("unavailable", f"onnxruntime runs m.onnx on the processor; {REASON}")
            out = ctx.scratch / "alpha.mkv"
            write_alpha(out, [np.full((90, 160), 0.6, np.float32)] * (req.f1 - req.f0), (160, 90), FPS)
            return MatteRes(out, req.f1 - req.f0)

        manifest = Manifest(ENGINE_ID, "matte", "1", "MIT", "inproc", ("cuda", "cpu"), {}, unit="range", mem_gb=0.1)
        return FnEngine(manifest, run)


@pytest.fixture
def card(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    monkeypatch.setattr(rm, "START_PAUSES_S", (0.01, 0.01, 0.01), raising=False)
    state = Card()
    engine = state.engine()
    MATTE.register(engine)
    worker = Worker(token=TOKEN, root=tmp_path / "worker", engines=[ENGINE_ID])
    server = make_server(worker, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = rm.Client(rm.RemoteConfig(url=f"http://127.0.0.1:{server.server_address[1]}", token=TOKEN))
    state.bound = lambda ctx: BoundEngine(
        rm.RemoteEngine(
            engine, client, notify=lambda s: ctx.events.progress(message=s, force=True), resume=ctx.events.end_message
        ),
        ("remote:cuda",),
    )
    state.local_bound = lambda: BoundEngine(engine, ("cpu",))
    yield state
    server.shutdown()
    server.server_close()
    MATTE._engines.pop(ENGINE_ID, None)


def _run_matte(card, ctx_factory, tmp_path, monkeypatch):
    main = _ramp_clip(tmp_path / "take.mp4", seconds=2.0)
    ctx, _ = _ctx(ctx_factory, main, 2.0, [(0.0, 0.2), (0.3, 0.5), (0.6, 0.8)])
    sink = io.StringIO()
    ctx.events = Events(sinks=[sink], throttle_s=0.0, work_file=False)
    ctx.events.start_run(ctx.outdir, ["matte"], take="take", profile="t")
    ctx.events.stage_start("matte", lane="remote:fake card")
    ctx.stage = "matte"
    remote, local = card.bound(ctx), card.local_bound()
    monkeypatch.setattr(Engines, "select", lambda _self, _family, **kw: local if kw.get("remote") == "off" else remote)
    stage_matte.matte(ctx)
    return ctx, [json.loads(x) for x in sink.getvalue().splitlines() if x.strip()]


@ffmpeg_only
def test_pieces_go_back_to_the_worker_after_a_failed_start(card, ctx_factory, tmp_path, monkeypatch):
    card.fail = {2, 3}  # the first piece is made, then the worker restarts and its next two jobs do not start
    ctx, events = _run_matte(card, ctx_factory, tmp_path, monkeypatch)

    assert card.local == [] and len(card.remote) == 5
    doc = read_artifact(ctx.w("matte.json"), "matte")
    assert {p["backend"] for p in doc["pieces"].values()} == {"remote:cuda"}
    assert not ctx.state["stages"]["matte"].get("fallbacks")
    progress = [e for e in events if e["type"] == "progress"]
    assert any(REASON in (e.get("message") or "") for e in progress)  # said while it waits
    assert {e["lane"] for e in progress} == {"remote:fake card"}
    ctx.events.heartbeat("matte", 0.0)
    assert ctx.events._last_message.get("matte") == "working"  # not the wait that is long over


@ffmpeg_only
def test_a_worker_that_never_starts_is_left_after_a_few_tries_with_the_reason_and_the_real_lane(
    card, ctx_factory, tmp_path, monkeypatch
):
    card.fail = set(range(1, 100))
    ctx, events = _run_matte(card, ctx_factory, tmp_path, monkeypatch)

    assert card.local == [0, 9, 18]
    assert all(card.remote.count(f0) <= 4 for f0 in set(card.remote)) and max(map(card.remote.count, card.remote)) == 4
    record = ctx.state["stages"]["matte"]
    assert REASON in record["fallbacks"][0]["error"]
    at = next(i for i, e in enumerate(events) if e["type"] == "notice" and e["kind"] == "warning")
    assert "Running the matte locally on cpu" in events[at]["message"] and REASON in events[at]["message"]
    after = [e for e in events[at:] if e["type"] == "progress"]
    assert after and {e["lane"] for e in after} == {"cpu"}


def test_a_worker_warning_is_passed_on_once_however_many_pieces_repeat_it(tmp_path):
    """Issue 660: one fp32 switch warned again on every later piece."""
    said: list[str] = []
    engine = Card().engine()

    class Client:
        cfg = rm.RemoteConfig(url="http://127.0.0.1:1")

        def has_blob(self, sha):  # noqa: ANN001
            return True

        def run(self, msg, on_log, *, on_warning=None, **_kw):  # noqa: ANN001
            on_warning("using fp32")
            return {"job": msg["job"], "res": None}

        def delete_job(self, job):  # noqa: ANN001
            return None

    from rushes.engines import EngineCtx

    remote = rm.RemoteEngine(engine, Client(), warn=said.append)
    ctx = EngineCtx(backend="remote:cuda", scratch=tmp_path, params={}, log=lambda s: None)
    for _ in range(3):
        remote._transfer(remote.client, {"piece": 1}, ctx, 0, None, recheck=False)

    assert said == ["using fp32"]
