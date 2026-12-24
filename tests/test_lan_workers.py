"""Several workers in one run (#776): pieces of a stage go to every chosen worker, one that is killed gives its pieces
back, and the result, its key and its gates do not depend on which worker made a piece. Two real workers on loopback
(one named by RUSHES_REMOTE_URL, one paired over TLS), PyTorch's CPU as their GPU."""

from __future__ import annotations

import shutil
import sys
import threading

import numpy as np
import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("cryptography")
pytest.importorskip("spake2")

import rushes.worker as worker_mod  # noqa: E402
from rushes import workers  # noqa: E402
from rushes.artifacts import read_artifact  # noqa: E402
from rushes.engines import builtin_ports, frames  # noqa: E402
from rushes.engines import remote as rm  # noqa: E402
from rushes.media import count_frames  # noqa: E402
from rushes.pipeline import load_stages, load_state, run_stage  # noqa: E402
from rushes.stages import skin as skin_stage  # noqa: E402
from rushes.worker import Sharing, Worker  # noqa: E402

from . import test_skin as ts  # noqa: E402
from .conftest import has_ffmpeg  # noqa: E402
from .test_remote import TOKEN, Running  # noqa: E402

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
CPU = torch.device("cpu")
SPANS = [(0.0, 0.3), (0.4, 0.7), (0.8, 1.1), (1.2, 1.5)]
ENGINES = ["skin/torch", "bokeh/torch"]


@pytest.fixture
def two(tmp_path, monkeypatch):
    """Worker A (RUSHES_REMOTE_URL, plain HTTP) and worker B (shared and paired: TLS with a pinned certificate)."""
    import rushes.picture.bokeh_torch as bt

    builtin_ports()
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    for eng in (frames.skin_piece, frames.bokeh_piece):
        monkeypatch.setattr(eng, "_probe", lambda b: b in ("cuda", "cpu"))
    here = threading.local()  # set on the workers' job threads only
    ran: dict[int, int] = {}
    real_run = Worker.run

    def run(self, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        here.worker = True
        got = real_run(self, *a, **k)
        ran[id(self)] = ran.get(id(self), 0) + 1
        return got

    monkeypatch.setattr(Worker, "run", run)
    on_worker = lambda: getattr(here, "worker", False)  # noqa: E731
    monkeypatch.setattr(skin_stage, "skin_device", lambda *a: (CPU, "torch:cpu") if on_worker() else (None, "cpu"))
    monkeypatch.setattr(bt, "torch_device", lambda *a: CPU if on_worker() else None)
    models = (ts.FakeLandmarker, None, {"landmarker": "fake", "segmenter": None})
    monkeypatch.setattr(skin_stage, "open_models", lambda ctx: models)

    a = Running(Worker(token=TOKEN, root=tmp_path / "a", engines=ENGINES))
    monkeypatch.setenv("RUSHES_REMOTE_URL", a.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    b = Sharing.start(host="127.0.0.1", port=0, root=tmp_path / "b", folder=tmp_path / "b-cfg", engines=ENGINES)
    workers.pair(b.url, b.show_code())
    rm.reset_clients()
    monkeypatch.setattr(sys.modules["rushes.engines.select"], "probed_backends", lambda eng, accel="auto": ("cpu",))
    yield a, b, lambda w: ran.get(id(w), 0)
    a.stop()
    b.stop()
    rm.reset_clients()


def _skin(ctx_factory, main, **values):  # noqa: ANN001, ANN003, ANN202
    ctx, _ = ts._ctx(ctx_factory, main, 1.6, SPANS, **values)
    assert run_stage(ctx, load_stages()["skin"])
    files = {f.name: ts._yuv(f, 0, count_frames(f)) for f in sorted(ctx.w("skin").glob("*.mkv"))}
    return ctx, read_artifact(ctx.w("skin.json"), "skin"), files


def _kill_on_second_piece(monkeypatch, sharing: Sharing) -> threading.Event:
    """Worker B dies in the middle of its second piece, once its first piece is back here: its listener closes and the
    open answer breaks off."""
    real, calls, killed, delivered = worker_mod._stream_run, [], threading.Event(), threading.Event()
    collected = rm.Client.delete_job  # the client deletes a job once it has its files
    monkeypatch.setattr(
        rm.Client, "delete_job", lambda self, job: (collected(self, job), self.cfg.url == sharing.url and delivered.set())
    )

    def stream(worker, msg, write):  # noqa: ANN001, ANN202
        if worker is sharing.worker:
            calls.append(1)
            if len(calls) == 2:
                assert delivered.wait(60)
                threading.Thread(target=sharing.server.shutdown, daemon=True).start()
                sharing.server.server_close()
                killed.set()
                raise ConnectionResetError("the computer went to sleep")
        return real(worker, msg, write)

    monkeypatch.setattr(worker_mod, "_stream_run", stream)
    return killed


def test_pieces_run_on_both_workers_and_a_killed_one_gives_its_pieces_back(ctx_factory, tmp_path, monkeypatch, two):
    a, b, ran = two
    killed = _kill_on_second_piece(monkeypatch, b)
    main = ts._face_clip(tmp_path / "take.mkv", 48)
    ctx, doc, files = _skin(ctx_factory, main)
    assert killed.is_set()
    assert ran(a.worker) >= 2 and ran(b.worker) == 1  # B finished one piece before it died; A made the rest
    rec = load_state(ctx)["stages"]["skin"]
    assert [(e["engine"], e["backend"]) for e in rec["engines"]] == [("skin/torch", "remote:cuda")]
    assert sum(rec["engines"][0]["worker_pieces"].values()) == len(SPANS)
    assert len(rec["engines"][0]["worker_pieces"]) == 2
    assert not rec.get("fallbacks")  # nothing ran on this computer: the other worker took the pieces
    assert doc["device"] == "torch:cuda" and len(files) == len(SPANS)

    # the same result as this computer makes, with the same gates
    shutil.rmtree(ctx.outdir)
    _, local, want = _skin(ctx_factory, main, **{"hardware.remote": "off"})
    assert files.keys() == want.keys()
    for name in files:
        d = np.abs(files[name].astype(np.int16) - want[name].astype(np.int16))
        assert d.max() <= 1 and (d > 0).mean() < 0.001, name
    assert skin_stage.skin_gates(doc)[0] == skin_stage.skin_gates(local)[0]


def test_the_key_does_not_depend_on_which_workers_answer(ctx_factory, tmp_path, monkeypatch, two):
    """Made with both workers, the stage is a cache hit with only one of them: the key names no computer."""
    a, b, ran = two
    main = ts._face_clip(tmp_path / "take.mkv", 48)
    ctx, _, _ = _skin(ctx_factory, main)
    assert ran(a.worker) and ran(b.worker)
    before = ran(a.worker) + ran(b.worker)
    b.stop()
    rm.reset_clients()
    assert run_stage(ctx, load_stages()["skin"])
    assert ran(a.worker) + ran(b.worker) == before


def test_a_device_switched_off_is_not_used(ctx_factory, tmp_path, two):
    a, b, ran = two
    (entry,) = workers.entries()
    workers.set_device(entry["id"], "cuda", False)
    rm.reset_clients()
    main = ts._face_clip(tmp_path / "take.mkv", 48)
    _skin(ctx_factory, main)
    assert ran(b.worker) == 0 and ran(a.worker) == len(SPANS)


@pytest.mark.parametrize(
    "chosen",
    [{}, {"hardware.remote": "on", "hardware.missing": "stop"}, {"hardware.where.skin": "remote"}],
    ids=["auto", "on", "this step there"],
)
def test_a_run_of_a_kept_project_sends_nothing(ctx_factory, tmp_path, monkeypatch, two, chosen):
    """A project its owner keeps off the device mesh: neither the paired device nor the one RUSHES_REMOTE_URL names is
    asked, gets a piece of footage or a job, whatever the profile says. The step is made here."""
    from rushes import stays_here

    got = {"health": 0, "put_chunk": 0, "run": 0}
    lock = threading.Lock()

    def count(name, real):  # noqa: ANN001, ANN202
        def counted(self, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
            with lock:
                got[name] += 1
            return real(self, *a, **k)

        return counted

    for name in got:
        monkeypatch.setattr(Worker, name, count(name, getattr(Worker, name)))
    main = ts._face_clip(tmp_path / "take.mkv", 48)
    kept = stays_here.Kept(stays_here.folder())
    kept.set(ctx_factory().take, True)
    ctx, _, files = _skin(ctx_factory, main, **chosen)
    assert got == {"health": 0, "put_chunk": 0, "run": 0} and len(files) == len(SPANS)

    shutil.rmtree(ctx.outdir)  # without the mark the same run uses them
    kept.set(ctx.take, False)
    rm.reset_clients()
    _skin(ctx_factory, main, **chosen)
    assert got["put_chunk"] >= 1 and got["run"] == len(SPANS)
