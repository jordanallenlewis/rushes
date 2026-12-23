"""skin and bokeh pieces shared between a remote worker and this machine by measured speed (#147).

The split itself is pure (`frames.split`). The runs go through a real worker process (`tests.frames_worker`): its own
Python, HTTP on loopback, PyTorch's CPU standing in for its GPU; this machine runs the NumPy path at the same time.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pytest

from rushes.engines import frames

from .conftest import has_ffmpeg

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "t" * 32
SPANS = [(0.0, 0.3), (0.4, 0.7), (0.8, 1.1)]  # three pieces of 9 frames
WORKER = "remote:remote worker"


# ------------------------------------------------------------------------------------------------- the split
def test_split_gives_each_piece_to_the_lane_that_finishes_it_first():
    # a worker three times as fast takes three of four equal pieces; the tie (10 s each) goes to the worker
    assert frames.split([(100, {}), (100, {}), (100, {}), (100, {})], 30.0, 10.0) == [True, True, True, False]
    # the longest piece is placed first, on the faster lane; the short one then finishes sooner here
    assert frames.split([(10, {}), (300, {})], 30.0, 10.0) == [False, True]
    # the rush's upload (5 s at 100 MB/s) is counted once, for the first piece that needs it
    rush = {"rush": 500_000_000}
    assert frames.split([(100, rush)] * 4, 30.0, 10.0, rate=1e8) == [True, False, True, True]
    # an upload longer than this machine's whole share sends nothing to the worker
    assert frames.split([(100, {"rush": 3_000_000_000})] * 2, 30.0, 10.0, rate=1e8) == [False, False]
    # without a measured rate the upload is not counted (the bench's speed has the per-piece transfers)
    assert frames.split([(100, {"rush": 3_000_000_000})] * 2, 30.0, 10.0) == [True, True]
    assert frames.split([], 30.0, 10.0) == []


def test_pieces_are_shared_only_with_both_speeds_measured(tmp_path, monkeypatch, ctx_factory):
    from types import SimpleNamespace

    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    eng = SimpleNamespace(manifest=SimpleNamespace(family="skin", id="skin/torch"), name="remote worker")
    monkeypatch.setattr(frames, "speed_name", lambda b, backend: WORKER if backend.startswith("remote:") else backend)
    bound = SimpleNamespace(backends=("remote:cuda", "cpu"), manifest=eng.manifest, engine=eng)
    ctx = ctx_factory()
    assert frames.share(ctx, bound) is None  # nothing measured: the selection's order decides
    frames.save_speeds("skin", {WORKER: 20.0})
    assert frames.share(ctx, bound) is None  # only one lane measured
    frames.save_speeds("skin", {"cpu": 10.0})
    assert frames.share(ctx, bound) == (20.0, 10.0)
    assert frames.share(ctx_factory(**{"hardware.remote": "on"}), bound) is None  # the user chose the worker
    frames.save_speeds("skin", {"cpu": 0.5})  # under SHARE_MIN of the worker: not worth holding this machine's lane
    assert frames.share(ctx, bound) is None
    frames.save_speeds("skin", {"cpu": 500.0})  # this machine far faster: the worker is left out the same way
    assert frames.share(ctx, bound) is None
    assert frames.share(ctx, SimpleNamespace(backends=("cpu",), manifest=eng.manifest, engine=eng)) is None
    frames.save_transfer(WORKER, 123e6)
    assert frames.transfer_rate(WORKER) == pytest.approx(123e6) and frames.speeds("skin") == {WORKER: 20.0, "cpu": 500.0}


def _shares(monkeypatch, frames_each: list[int], there: list[bool], speeds: tuple[float, float]):  # noqa: ANN202
    from types import SimpleNamespace

    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(frames.time, "monotonic", lambda: clock.now)
    jobs = [{"k": k} for k in range(len(frames_each))]
    return clock, frames.Shares(jobs, frames_each, there, speeds)


def test_last_worker_piece_has_a_future_before_request_construction():
    import threading
    from types import SimpleNamespace

    started, resume = threading.Event(), threading.Event()
    job = {}
    shares = frames.Shares([job], [10], [True], (10.0, 1.0))
    ctx = SimpleNamespace(_shared={})
    remote = frames.Remote(ctx, SimpleNamespace(engine=SimpleNamespace(cancel_all=lambda *_: None)))

    def request(_job):  # noqa: ANN001, ANN202
        started.set()
        assert resume.wait(5)
        raise RuntimeError("request failed")

    try:
        remote.serve(shares, request)
        assert started.wait(5) and shares.all_begun()
        future = job["future"]
        resume.set()
        with pytest.raises(RuntimeError, match="request failed"):
            future.result(5)
    finally:
        resume.set()
        remote.close()


def test_cancelling_a_losing_copy_leaves_the_next_skin_batch_usable():
    from types import SimpleNamespace

    from rushes.engines.remote import RemoteEngine

    client = SimpleNamespace(cancel_all=lambda owner, _reason: owner.set())
    engine = RemoteEngine(frames.skin_piece, client)
    bound = frames.BoundEngine(engine, ("remote:cuda",))
    ctx = SimpleNamespace(_shared={}, cancelled=lambda: False)
    first = frames.Remote(ctx, bound)
    first.shares = frames.Shares([{}], [10], [True], (10.0, 1.0))
    first.shares.take(True)
    first.close()
    assert first.bound.engine._cancelled.is_set()
    retry = frames.Remote(ctx, bound)
    try:
        assert not retry.bound.engine._cancelled.is_set()
    finally:
        retry.close()


def test_stop_interrupts_a_piece_taken_over_here():
    from types import SimpleNamespace

    from rushes.pipeline import cancel_run

    ctx = SimpleNamespace(_shared={})
    remote = frames.Remote(ctx, SimpleNamespace(engine=SimpleNamespace(cancel_all=lambda *_: None)))
    shares = frames.Shares([{}, {}], [10, 10], [True, True], (1.0, 10.0))
    job = shares.take(False)
    try:
        remote.width = 0
        remote.serve(shares, lambda _: ())
        cancel_run(ctx)
        with pytest.raises(KeyboardInterrupt):
            shares.check(job)(1)
        with pytest.raises(KeyboardInterrupt):
            shares.take(False)
    finally:
        remote.close()


def test_a_lane_that_runs_dry_takes_what_the_other_would_finish_later(monkeypatch):
    """The worker measured slower than it is (its own bench was old): it ends early and takes over what this computer
    has not begun, but leaves the piece this computer is about to finish."""
    clock, shares = _shares(monkeypatch, [90, 80, 70, 60, 50], [True, False, False, False, True], (10.0, 10.0))
    there, here = shares.take(True), shares.take(False)
    assert (there["k"], here["k"]) == (0, 1)  # each lane's longest first
    clock.now = 3.0
    shares.done(True, there)  # 30 frames/s in truth
    last = shares.take(True)
    assert last["k"] == 4
    clock.now = 5.0
    shares.done(True, last)
    moved = shares.take(True)  # this computer still has 5 s of piece 1, then 130 frames at 10 a second
    assert moved["k"] == 2 and shares.moved == 1
    clock.now = 8.0
    shares.done(False, here)
    assert shares.take(False)["k"] == 3  # its own last piece: begun, so nobody takes it any more
    shares.done(True, moved)
    assert shares.take(True) is None and shares.take(False) is None and shares.all_begun()
    assert shares.count == {True: 3, False: 2}


def test_the_slower_lane_leaves_the_last_piece_to_the_faster_one(monkeypatch):
    clock, shares = _shares(monkeypatch, [100, 100, 100], [True, True, False], (50.0, 5.0))
    shares.take(True)
    here = shares.take(False)
    clock.now = 1.0
    assert shares.take(False) is None  # 20 s here, 3 s on the worker
    assert shares.take(True)["k"] == 1
    assert here["k"] == 2


def test_no_piece_is_left_or_made_twice_after_the_worker_is_lost(monkeypatch):
    _, shares = _shares(monkeypatch, [40, 30, 20, 10], [True, True, True, False], (50.0, 5.0))
    gone = shares.take(True)
    shares.lose(RuntimeError("asleep"))
    assert shares.take(True) is None and not shares.all_begun()
    left = []
    while (job := shares.take(False)) is not None:
        left.append(job["k"])
    assert gone["k"] == 0 and sorted(left) == [1, 2, 3] and shares.all_begun()


def test_the_worker_starts_over_a_piece_this_machine_is_far_too_slow_with(monkeypatch):
    """A real run: the worker made six of seven pieces in five minutes, then sat idle for eight more while this
    computer, busy with other stages, was at the seventh."""
    clock, shares = _shares(monkeypatch, [100, 100], [True, False], (10.0, 10.0))
    there, here = shares.take(True), shares.take(False)
    seen = shares.check(here)
    clock.now = 10.0
    seen(50)
    shares.done(True, there)
    assert shares.take(True) is None and shares._race_target(10.0) is None  # half done in 10 s: as soon ready here
    clock.now = 100.0
    seen(60)  # it nearly stopped: 67 s to go, and the worker makes the whole piece in 10
    assert shares.race() is here and shares.raced_there == 1 and shares._race_target(100.0) is None  # once
    done = object()
    assert shares.claim(True, here, done) and here["future"] is done
    with pytest.raises(frames.Superseded):
        seen(61)
    assert not shares.done(False, here) and shares.done(True, here)
    assert shares.count == {True: 2, False: 0}


def test_a_losing_worker_copy_does_not_count_as_a_second_finished_piece(monkeypatch):
    from types import SimpleNamespace

    clock, shares = _shares(monkeypatch, [100], [False], (100.0, 1.0))
    job = shares.take(False)
    clock.now = 10.0
    shares.check(job)(1)
    assert shares.race() is job and shares.done(False, job)
    # The stage records its split before close cancels the unfinished duplicate.
    record = {}
    shares.note(SimpleNamespace(stage="skin"), SimpleNamespace(record=lambda _: record))
    assert record["shared"]["worker"] == 0 and record["shared"]["here"] == 1


@pytest.mark.parametrize("worker_first", [True, False])
def test_the_first_copy_of_a_piece_is_kept_and_the_other_never_touches_its_file(tmp_path, monkeypatch, worker_first):
    import contextlib
    import threading
    from types import SimpleNamespace

    monkeypatch.setattr(frames, "RACE_AFTER_S", 0.0)
    events = SimpleNamespace(stage_thread=lambda _s: contextlib.nullcontext(), piece=lambda **_k: contextlib.nullcontext())
    cancelled = threading.Event()
    engine = SimpleNamespace(cancel_all=lambda *_a: cancelled.set(), lanes=1)
    ctx = SimpleNamespace(events=events, stage="skin", _shared={})
    dst, started, go = tmp_path / "0000.mkv", threading.Event(), threading.Event()

    def run_piece(_bound, _req, _ctx, out):  # noqa: ANN001, ANN202
        started.set()
        if not go.wait(20) or cancelled.is_set():
            raise RuntimeError("cancelled")
        out.write_text("worker")
        return {"by": "worker"}

    monkeypatch.setattr(frames, "run_piece", run_piece)
    job: dict = {"k": 0}
    shares = frames.Shares([job], [100], [False], (1000.0, 1.0))
    assert shares.take(False) is job
    seen = shares.check(job)
    time.sleep(0.05)
    seen(1)
    remote = frames.Remote(ctx, SimpleNamespace(engine=engine))
    remote.serve(shares, lambda _job: (None, dst, {}))
    assert started.wait(20)
    if worker_first:
        go.set()
        with pytest.raises(frames.Superseded):
            for n in range(2, 2000):
                time.sleep(0.01)
                seen(n)
        dst.write_text("half of this computer's")  # until it lets go, the file is its own
        time.sleep(0.05)
        assert dst.read_text() != "worker" and not shares.done(False, job)
        assert job["future"].result(20) == {"by": "worker"} and dst.read_text() == "worker"
    else:
        dst.write_text("here")
        assert shares.done(False, job) and "future" not in job
        remote.cancel = lambda *_a: (cancelled.set(), go.set())
    remote.close()
    assert dst.read_text() == ("worker" if worker_first else "here") and cancelled.is_set() is not worker_first
    assert [p.name for p in tmp_path.iterdir()] == ["0000.mkv"]


# ------------------------------------------------------------------------------------------------- a worker process
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def worker_proc(tmp_path, monkeypatch):
    """A worker process on loopback (PyTorch's CPU as its "cuda"); this machine sees no GPU of its own."""
    pytest.importorskip("torch")
    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    import rushes.picture.bokeh_torch as bt
    from rushes.engines import builtin_ports
    from rushes.engines import remote as rm
    from rushes.stages import skin as skin_stage

    from . import test_skin as ts

    token, log = tmp_path / "token", tmp_path / "worker.log"
    token.write_text(TOKEN)
    port = _free_port()
    env = {**os.environ, "RUSHES_CACHE": str(tmp_path / "worker-cache"), "PYTHONPATH": str(ROOT)}
    cmd = [sys.executable, "-m", "tests.frames_worker", "serve", "--port", str(port), "--token-file", str(token)]
    cmd += ["--root", str(tmp_path / "worker"), "--engines", "skin/torch,bokeh/torch"]
    with log.open("w") as out:
        proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 120
        while True:
            try:
                with urllib.request.urlopen(f"{url}/v1/health", timeout=5):
                    break
            except urllib.error.HTTPError:  # it answers (without the token): it is up
                break
            except OSError:
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise AssertionError(f"the worker did not start:\n{log.read_text()}") from None
                time.sleep(0.2)
        builtin_ports()
        monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
        monkeypatch.setenv("RUSHES_REMOTE_URL", url)
        monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
        rm.reset_clients()
        monkeypatch.setattr(skin_stage, "skin_device", lambda *a: (None, "cpu"))
        monkeypatch.setattr(bt, "torch_device", lambda *a: None)
        monkeypatch.setattr(
            skin_stage, "open_models", lambda ctx: (ts.FakeLandmarker, None, {"landmarker": "fake", "segmenter": None})
        )
        monkeypatch.setattr(sys.modules["rushes.engines.select"], "probed_backends", lambda eng, accel="auto": ("cpu",))
        yield url, log
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        rm.reset_clients()


def _jobs(log: Path, engine: str) -> int:
    """Pieces the worker process started, by its own log."""
    return sum(f"{engine} on cuda starts" in line for line in log.read_text().splitlines())


def _skin_run(ctx_factory, main: Path, **values):  # noqa: ANN001, ANN003, ANN202
    from rushes.artifacts import read_artifact
    from rushes.media import count_frames
    from rushes.pipeline import load_stages, load_state, run_stage

    from . import test_skin as ts

    ctx, _ = ts._ctx(ctx_factory, main, 1.2, SPANS, **values)
    assert run_stage(ctx, load_stages()["skin"], force=True)
    files = {f.name: ts._yuv(f, 0, count_frames(f)) for f in sorted(ctx.w("skin").glob("*.mkv"))}
    return ctx, read_artifact(ctx.w("skin.json"), "skin"), files, load_state(ctx)["stages"]["skin"]


def test_the_run_plan_says_the_pieces_are_shared_and_why(ctx_factory, worker_proc):
    from rushes.pipeline import load_stages, placement, preflight_plan

    # the worker measured twice as fast: both lanes take pieces, and the stage holds this machine's lane for its share
    frames.save_speeds("skin", {WORKER: 20.0, "cpu": 10.0})
    frames.save_speeds("bokeh", {WORKER: 20.0, "cpu": 10.0})
    stages = load_stages()
    values = {"skin.enabled": True, "bokeh.enabled": True, "depth.engine": "depth/flat", "stages.skip": []}
    plan = preflight_plan(ctx_factory(**values), stages, ["skin", "bokeh"])
    for name in ("skin", "bokeh"):
        assert plan[name]["decision"] == "shared" and "20 frames/s on the worker, 10 here" in plan[name]["why"]
        assert plan[name]["remote_backend"] == "remote:cuda" and plan[name]["remote_lane"] == WORKER
        assert placement(ctx_factory(**values), stages[name]).lane == plan[name]["lane"] == "cpu"


def test_skin_pieces_are_shared_with_a_worker_process(ctx_factory, tmp_path, monkeypatch, worker_proc):
    """Both lanes retouch at once by the measured speeds; the pictures and the QA gates are those of a run made here
    alone, and a re-run keeps every piece from the range cache whichever lane made it."""
    from rushes.stages import skin as skin_stage

    from . import test_skin as ts

    _, log = worker_proc
    # of three equal pieces the worker, twice as fast, takes two (the tie included) and this machine one
    frames.save_speeds("skin", {WORKER: 20.0, "cpu": 10.0})
    main = ts._face_clip(tmp_path / "take.mkv", 36)
    _, doc, files, rec = _skin_run(ctx_factory, main)
    assert _jobs(log, "skin/torch") == 2 and doc["device"] == "torch:cuda + cpu"
    assert [p["frames_on"] for p in doc["pieces"].values()] == ["torch:cuda", "torch:cuda", "cpu"]
    assert rec["shared"]["worker"] == 2 and rec["shared"]["here"] == 1 and "uploads not measured" in rec["shared"]["why"]
    assert not rec.get("fallbacks")

    # a new bench would split them the other way: every piece still comes from the range cache, nothing is made again
    real = skin_stage._retouch_piece

    def no_work(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise AssertionError("a cached piece was made again")

    monkeypatch.setattr(skin_stage, "_retouch_piece", no_work)
    frames.save_speeds("skin", {WORKER: 10.0, "cpu": 20.0})
    _, again, _, _ = _skin_run(ctx_factory, main)
    assert _jobs(log, "skin/torch") == 2 and again["pieces"] == doc["pieces"]
    monkeypatch.setattr(skin_stage, "_retouch_piece", real)

    _, local, want, _ = _skin_run(ctx_factory, main, **{"hardware.remote": "off"})
    assert _jobs(log, "skin/torch") == 2 and local["device"] == "cpu"
    assert files.keys() == want.keys() and len(files) == 3
    for name in files:
        d = np.abs(files[name].astype(np.int16) - want[name].astype(np.int16))
        assert d.max() <= 1 and (d > 0).mean() < 0.001, name
    for key, got in local["pieces"].items():
        assert doc["pieces"][key]["face_frames"] == got["face_frames"]
        assert doc["pieces"][key]["outside_changed"] == got["outside_changed"] == 0
    assert skin_stage.skin_gates(doc)[0] == skin_stage.skin_gates(local)[0]


def test_bokeh_pieces_are_shared_with_a_worker_process(ctx_factory, tmp_path, worker_proc):
    from rushes.artifacts import read_artifact
    from rushes.pipeline import load_stages, load_state, run_stage
    from rushes.stages import bokeh as bokeh_stage

    from . import test_bokeh as tb

    _, log = worker_proc
    frames.save_speeds("bokeh", {WORKER: 20.0, "cpu": 10.0})
    main = tb._clip(tmp_path / "take.mkv", 36)

    def run(**values):  # noqa: ANN003, ANN202
        ctx, _ = tb._ctx(ctx_factory, main, 1.2, SPANS, **values)
        assert run_stage(ctx, load_stages()["bokeh"], force=True)
        out = {k: tb._yuv(ctx.w("bokeh") / f"{k}.mkv", 9) for k in ("0000", "0001", "0002")}
        return read_artifact(ctx.w("bokeh.json"), "bokeh"), load_state(ctx)["stages"]["bokeh"], out

    doc, rec, there = run(**{"hardware.remote": "auto"})  # the helper's default is off
    assert _jobs(log, "bokeh/torch") == 2 and rec["shared"]["worker"] == 2 and rec["shared"]["here"] == 1
    # the worker's pieces were composited by its torch device, this machine's by numpy
    assert [p["frames_on"] for p in doc["pieces"].values()] == ["torch:cpu", "torch:cpu", "cpu"]
    local, _, here = run(**{"hardware.remote": "off"})
    assert _jobs(log, "bokeh/torch") == 2 and all(p["frames_on"] == "cpu" for p in local["pieces"].values())
    gates = bokeh_stage.bokeh_gates(doc)[0]
    # the grain draws differ by device (so do their range-cache keys): the QA gates are the tolerance, as for #318
    assert gates == bokeh_stage.bokeh_gates(local)[0] and all(gates.values())
    assert all(p["subject_changed"] == 0 for p in doc["pieces"].values())
    assert there.keys() == here.keys() and all(len(there[k]) == len(here[k]) == 9 for k in there)


def test_the_bench_measures_both_lanes_and_the_upload(tmp_path, worker_proc, capsys):
    import json

    from rushes import stage_bench

    from . import test_bokeh as tb

    main = tb._clip(tmp_path / "take.mkv", 12)
    argv = [str(main), "--stages", "bokeh", "--devices", "cpu,remote", "--frames", "12", "--save", "--json"]
    assert stage_bench.main(argv) == 0
    rows = {r["device"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows["cpu"]["fps"] > 0 and rows["remote"]["fps"] > 0 and rows["remote"]["upload_mb_s"] > 0
    assert frames.speeds("bokeh") == {"cpu": rows["cpu"]["fps"], WORKER: rows["remote"]["fps"]}
    assert frames.transfer_rate(WORKER) == pytest.approx(rows["remote"]["upload_mb_s"] * 1e6)
