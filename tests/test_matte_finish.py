"""The second half of a remote matte piece on the paired computer's processor (#866): a real worker on loopback."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from rushes.engines import builtin_ports
from rushes.engines import matte as mt
from rushes.engines import remote as rm
from rushes.engines.matte_finish import finish
from rushes.engines.ports import EngineCtx, EngineError
from rushes.engines.processors import Processors, jobs, offers_processor, too_large
from rushes.stages.matte import _Room
from rushes.worker import Worker, processor_jobs

from .conftest import has_ffmpeg
from .test_matte import FPS, _ramp_clip
from .test_remote import TOKEN, Running

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


@pytest.fixture
def worker(tmp_path, monkeypatch):
    builtin_ports()
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("RUSHES_WORKER_CPU_JOBS", "1")
    w = Running(Worker(token=TOKEN, root=tmp_path / "worker", engines=["matte_finish/tiles"]))
    monkeypatch.setenv("RUSHES_REMOTE_URL", w.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    rm.reset_clients()
    yield w
    w.stop()
    rm.reset_clients()


def _stage(**values):  # noqa: ANN003, ANN202
    said: list[str] = []
    events = SimpleNamespace(notice=lambda _kind, text, **_k: said.append(text))
    return SimpleNamespace(p=lambda k, d=None: values.get(k, d), stage="matte", events=events, said=said)


def _ectx(tmp_path: Path) -> EngineCtx:
    scratch = tmp_path / "scratch"
    scratch.mkdir(exist_ok=True)
    return EngineCtx("remote:cuda", scratch, {"temporal": 0.6}, lambda _s: None, threads=2)


def _piece(rush: Path, tmp_path: Path, stride: int, place) -> tuple[mt.MatteRes, list]:  # noqa: ANN001
    sent = []

    def send(low, timings):  # noqa: ANN001, ANN202
        path = tmp_path / f"low-{len(sent)}-{stride}-{place is None}.mkv"
        frames = (
            mt._quant_lo(mt.resize(x[..., 0].astype(np.float32) / 255, (low.width, low.height))) for x in mt.read_rgb(low.proxy)
        )
        n = mt.write_alpha(path, frames, (low.width, low.height), FPS, raw=True)
        sent.append(n)
        return mt.MatteLowRes(path, n)

    token = mt.FINISH_PLACE.set(place) if place is not None else None
    try:
        req = mt.MatteReq(rush, 3, 21, FPS, stride=stride)
        return mt.run_matte_remote(req, _ectx(tmp_path), send, 64, lambda w, h: (64, 37)), sent
    finally:
        if token is not None:
            mt.FINISH_PLACE.reset(token)


@ffmpeg_only
@pytest.mark.parametrize("stride", [1, 2])
def test_a_piece_finished_there_is_the_piece_finished_here(tmp_path, worker, stride):
    rush = _ramp_clip(tmp_path / "take.mp4", seconds=2.0)
    here, _ = _piece(rush, tmp_path, stride, None)
    expected = list(mt.read_alpha(here.alpha, raw=True))
    there = Processors.of(_stage(), "matte_finish/tiles", rush, 18)
    assert there is not None and there.places == 1
    room = _Room(lambda: 2**30, lambda: False, there)
    room.finishing = 1  # another piece is being finished here
    made, _ = _piece(rush, tmp_path, stride, lambda: room.place(0, 10))
    found = list(mt.read_alpha(made.alpha, raw=True))
    assert worker.worker.stats["runs"] == 1 and room.finished == {"here": 0, "worker": 1}
    assert len(found) == len(expected) == made.frames == 18
    assert max(int(np.abs(a.astype(int) - b.astype(int)).max()) for a, b in zip(found, expected)) <= 1
    assert there.take() is not None  # its place is free again


class _There:
    """One place on a paired computer; ``ok``: whether it manages the piece."""

    def __init__(self, ok: bool = True):
        self.free, self.ok, self.done = 1, ok, []

    def take(self):  # noqa: ANN202
        if not self.free:
            return None
        self.free -= 1
        return self

    def give(self, _client) -> None:  # noqa: ANN001
        self.free += 1

    def finish(self, _client, req):  # noqa: ANN001, ANN202
        self.done.append(req)
        return req if self.ok else None


@pytest.mark.parametrize("fps,frames,size", [(0.0, 1, (32, 18)), (30.0, mt.MAX_LOW_FRAMES + 1, (32, 18)), (30.0, 1, (33, 18))])
def test_finish_checks_the_low_alpha_before_decoding(monkeypatch, fps, frames, size):
    monkeypatch.setattr(mt, "display_size", lambda _: (64, 36))
    monkeypatch.setattr(mt, "probe_media", lambda _: {"streams": [{"codec_type": "video", "width": size[0], "height": size[1]}]})
    monkeypatch.setattr(mt, "_finish", lambda *a, **kw: pytest.fail("started processing invalid input"))
    ctx = EngineCtx("cpu", Path("scratch"), {}, lambda _: None)
    with pytest.raises(EngineError) as error:
        mt.finish_low(mt.MatteReq(Path("rush"), 0, frames, fps), ctx, Path("low"), 32, 0.6)
    assert error.value.kind == "bad_input"


def test_a_prefetched_piece_cannot_keep_the_next_pieces_frame_budget(monkeypatch):
    import contextlib
    import io

    monkeypatch.setattr(mt, "display_size", lambda _: (3840, 2160))
    monkeypatch.setattr(mt, "_retain_limit", lambda _: mt.RETAIN_BYTES)
    monkeypatch.setattr(mt.tempfile, "TemporaryFile", lambda **kw: io.BytesIO())
    monkeypatch.setattr(mt.tempfile, "SpooledTemporaryFile", lambda **kw: pytest.fail("retained in lent memory"))

    class Prepared(Exception):  # noqa: N818
        pass

    def stop(*args):  # noqa: ANN002, ANN202
        raise Prepared

    monkeypatch.setattr(mt, "write_rgb", stop)
    monkeypatch.setattr(mt, "decode_range", lambda *a, **kw: iter(()))
    ctx = EngineCtx("cpu", Path("scratch"), {}, lambda _: None, threads=1)
    req = mt.MatteReq(Path("rush"), 0, 16, 30.0, stride=3)
    token = mt.HOLDS_FRAMES.set(lambda: contextlib.nullcontext())
    try:
        with mt.frame_budget(16 * 3840 * 2160 * 3), pytest.raises(Prepared):
            mt.run_matte_remote(req, ctx, stop, 1024, lambda *_: (1024, 1024))
    finally:
        mt.HOLDS_FRAMES.reset(token)


def test_an_older_worker_without_finish_gets_no_processor_work():
    client = SimpleNamespace(cfg=SimpleNamespace(off=(), pin=""), blocked_engines=set(), health_or_known=lambda: {"engines": {}})
    assert not offers_processor(finish, client)


def test_the_first_piece_is_finished_here_and_the_next_one_there():
    there = _There()
    room = _Room(lambda: 10, lambda: False, there)
    with room.place(0, 10) as first, room.place(1, 10) as second:
        assert first is None and second("piece 1") == "piece 1"
        assert room.used == 10  # what is finished there takes no memory here
    assert there.done == ["piece 1"] and there.free == 1 and room.used == room.finishing == 0
    assert room.finished == {"here": 1, "worker": 1}


def test_without_a_free_processor_a_piece_waits_for_memory_here():
    there = _There()
    there.free = 0
    room, order = _Room(lambda: 10, lambda: False, there), []

    def second() -> None:
        with room.place(1, 10) as place:
            order.append(("second", place))

    with room.place(0, 10):
        t = threading.Thread(target=second)
        t.start()
        t.join(0.3)
        order.append(("first", None))
    t.join(10)
    assert order == [("first", None), ("second", None)]


@ffmpeg_only
def test_only_a_worker_that_offers_the_engine_and_is_switched_on_takes_pieces(tmp_path, worker, monkeypatch):
    rush = _ramp_clip(tmp_path / "take.mp4", seconds=0.4)
    assert Processors.of(_stage(), finish.manifest.id, rush, 10) is not None
    assert Processors.of(_stage(**{"hardware.remote": "off"}), finish.manifest.id, rush, 10) is None
    assert Processors.of(_stage(**{"hardware.remote_families": ["skin"]}), finish.manifest.id, rush, 10) is None
    (cfg,) = rm.configs_from_env()
    client = rm.shared_client(cfg)
    assert offers_processor(finish, client) and jobs(client) == 1
    monkeypatch.setattr(client, "cfg", __import__("dataclasses").replace(cfg, off=frozenset({"cpu"})))
    assert not offers_processor(finish, client)
    monkeypatch.setattr(client, "cfg", cfg)
    monkeypatch.setitem(client.health_or_known()["engines"][finish.manifest.id], "version", "another")
    assert not offers_processor(finish, client)


def test_a_source_that_takes_longer_to_send_than_the_work_saves_stays_here(tmp_path, monkeypatch):
    from rushes.engines import frames

    source = tmp_path / "take.mov"
    source.write_bytes(b"x" * 1000)
    held = [False]
    client = SimpleNamespace(has_blob=lambda _sha: held[0], health_or_known=lambda: {"machine": "card"})
    monkeypatch.setattr(frames, "transfer_rate", lambda _name: 1000.0)
    assert not too_large(client, source, 100)  # a second for five seconds' allowance
    assert too_large(client, source, 10)
    held[0] = True
    assert not too_large(client, source, 10)


def test_a_failing_processor_hands_its_piece_back_and_is_said_once(tmp_path):
    client = SimpleNamespace(cfg=None)
    there = Processors(finish, [(client, 2)])
    warned: list[str] = []
    there.warn = warned.append

    class Broken:
        def run(self, _req, _ctx):  # noqa: ANN001, ANN202
            raise EngineError("unavailable", "gone")

    there.engines[id(client)] = Broken()
    assert there.take() is client and there.take() is client and there.take() is None
    assert there.run(client, None, _ectx(tmp_path)) is None and there.run(client, None, _ectx(tmp_path)) is None
    there.give(client)
    assert len(warned) == 1 and there.take() is None


def test_a_processor_job_does_not_wait_for_the_gpu(tmp_path, worker):
    """The GPU lock is held by a model job for minutes; the processor's work goes on beside it."""
    rush = _ramp_clip(tmp_path / "take.mp4", seconds=2.0)
    there = Processors.of(_stage(), "matte_finish/tiles", rush, 18)
    room = _Room(lambda: 2**30, lambda: False, there)
    room.finishing = 1
    done = threading.Event()

    def go() -> None:
        _piece(rush, tmp_path, 1, lambda: room.place(0, 10))
        done.set()

    with worker.worker.gpu:
        t = threading.Thread(target=go, daemon=True)
        t.start()
        assert done.wait(60)


def test_the_worker_says_how_many_pieces_its_processor_takes(monkeypatch):
    from rushes import compute, hardware

    monkeypatch.delenv("RUSHES_WORKER_CPU_JOBS", raising=False)
    monkeypatch.setattr(compute, "thread_count", lambda **_k: 16)
    monkeypatch.setattr(hardware, "total_ram_gb", lambda: 64.0)
    assert processor_jobs() == 2
    monkeypatch.setattr(hardware, "total_ram_gb", lambda: 8.0)
    assert processor_jobs() == 1
    monkeypatch.setenv("RUSHES_WORKER_CPU_JOBS", "3")
    assert processor_jobs() == 3


def test_the_paired_processor_is_a_device_with_its_own_switch(worker, tmp_path, monkeypatch):
    import dataclasses

    from rushes import workers

    monkeypatch.setenv("RUSHES_CONFIG", str(tmp_path / "config"))
    (cfg,) = rm.configs_from_env()
    (cpu,) = [d for d in workers.row(cfg)["devices"] if d["backend"] == "cpu"]
    assert cpu["on"] and cpu["kind"] == "CPU" and cpu["name"]
    assert not any(c["kind"] == "CPU" for c in workers.row(cfg)["components"])  # one row, not two
    off = workers.row(dataclasses.replace(cfg, off=frozenset({"cpu"})))
    assert [d["on"] for d in off["devices"] if d["backend"] == "cpu"] == [False]
    assert workers.PROCESSOR_ENGINES == {finish.manifest.id, "qa_alpha/screen"}


@ffmpeg_only
def test_a_paired_computer_finishes_pieces_over_its_pinned_tls_connection(tmp_path, monkeypatch):
    pytest.importorskip("spake2")  # the pairing of rushes[lan]
    from rushes import workers
    from rushes.worker import Sharing

    builtin_ports()
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    for name in ("RUSHES_REMOTE_URL", "RUSHES_REMOTE_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    rush = _ramp_clip(tmp_path / "take.mp4", seconds=2.0)
    here, _ = _piece(rush, tmp_path, 1, None)
    expected = list(mt.read_alpha(here.alpha, raw=True))
    there = [finish.manifest.id]
    shared = Sharing.start(host="127.0.0.1", port=0, root=tmp_path / "b", folder=tmp_path / "b-cfg", engines=there)
    try:
        workers.pair(shared.url, shared.show_code())
        rm.reset_clients()
        (entry,) = workers.entries()
        processors = Processors.of(_stage(), finish.manifest.id, rush, 18)
        assert shared.url.startswith("https://") and processors is not None
        room = _Room(lambda: 2**30, lambda: False, processors)
        room.finishing = 1
        made, _ = _piece(rush, tmp_path, 1, lambda: room.place(0, 10))
        assert room.finished["worker"] == 1 and shared.worker.stats["runs"] == 1
        assert np.array_equal(expected, list(mt.read_alpha(made.alpha, raw=True)))
        workers.set_device(entry["id"], "cpu", False)
        rm.reset_clients()
        assert Processors.of(_stage(), finish.manifest.id, rush, 18) is None
    finally:
        shared.stop()
        rm.reset_clients()
