"""The cut and its check may share only successfully read pictures of the same recording."""

import os
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from rushes import holds, picture_cache, pipeline
from rushes.picture_cache import PictureCache

FACES = [{"t": 0, "box": [0, 0, 1, 1]}]


def _edges(ctx, source, fps=30.0, length=60):
    pieces = [{"src0": 0, "src1": length / fps, "f0": 0, "f1": length}]
    return holds._edge_pictures(source, pieces, fps, 0, FACES, ctx.work)


def test_only_successful_reads_are_kept_and_misses_run_in_parallel(ctx_factory, monkeypatch):
    ctx = ctx_factory()
    source = ctx.take / "camera.mp4"
    source.write_bytes(b"movie")
    together = threading.Barrier(2, timeout=10)
    calls = []

    def read(path, start, end, fps):
        calls.append(start)
        if len(calls) <= 2:
            together.wait()
            if start:
                raise OSError("missing edge")
        return np.full((end - start, 90, 160), start, np.uint8)

    monkeypatch.setattr(holds, "grey_frames", read)
    monkeypatch.setattr(holds, "thread_count", lambda: 2)
    first = _edges(ctx, source)
    with pytest.raises(OSError, match="missing edge"):
        first(45, 75)
    assert sorted(calls) == [0, 45]
    again = _edges(ctx, source)
    assert calls[2:] == [45]
    np.testing.assert_array_equal(again(0, 15), first(0, 15))
    assert np.all(again(45, 75) == 45)
    _edges(ctx, source)
    assert len(calls) == 3


def test_edges_are_bound_to_source_filter_range_and_rate(ctx_factory, monkeypatch):
    ctx = ctx_factory()
    source = ctx.take / "camera.mp4"
    source.write_bytes(b"A")
    calls = []

    def read(path, start, end, fps):
        calls.append((start, end))
        return np.full((end - start, 90, 160), path.read_bytes()[0], np.uint8)

    monkeypatch.setattr(holds, "grey_frames", read)
    _edges(ctx, source)
    _edges(ctx, source, length=61)
    assert len(calls) == 3 and calls[-1] == (46, 76)
    _edges(ctx, source, fps=30.1)
    assert len(calls) == 5
    monkeypatch.setattr(holds, "grey_filter", lambda *args: "different")
    _edges(ctx, source)
    assert len(calls) == 7
    stamp = source.stat().st_mtime_ns
    other = ctx.take / "new.mp4"
    other.write_bytes(b"B")
    os.utime(other, ns=(stamp, stamp))
    other.replace(source)
    assert np.all(_edges(ctx, source)(0, 15) == ord("B"))
    assert len(calls) == 9


@pytest.mark.parametrize("fault", ["missing", "truncated", "damaged", "swapped"])
def test_bad_edge_is_read_afresh(ctx_factory, monkeypatch, fault):
    ctx = ctx_factory()
    source = ctx.take / "camera.mp4"
    source.write_bytes(b"A")
    calls = []

    def read(path, start, end, fps):
        calls.append(start)
        return np.full((end - start, 90, 160), start, np.uint8)

    monkeypatch.setattr(holds, "grey_frames", read)
    _edges(ctx, source)
    a, b = sorted(ctx.work.rglob("*.pixels"), key=lambda p: p.stat().st_size)
    if fault == "missing":
        b.unlink()
    elif fault == "truncated":
        b.write_bytes(b.read_bytes()[:30])
    elif fault == "damaged":
        b.write_bytes(b.read_bytes()[:-1] + b"!")
    else:
        b.write_bytes(a.read_bytes())
    assert np.all(_edges(ctx, source)(45, 75) == 45)
    assert calls[2:] == [45]


def test_pixels_are_bounded_and_never_an_input_or_artifact(ctx_factory, monkeypatch):
    ctx = ctx_factory()
    source = ctx.take / "camera.mp4"
    source.write_bytes(b"A")
    stages = pipeline.load_stages()

    def keys():
        return [pipeline.cache_key(ctx, stages[s]) for s in ("cut", "qa")]

    before = keys()
    monkeypatch.setattr(picture_cache, "MAX_BYTES", 100)
    store = PictureCache(ctx.work, source)
    store.save((store.key(i), bytes(32)) for i in range(10))
    files = list(ctx.work.rglob("*.pixels"))
    assert len(files) == 1 and files[0].stat().st_size <= 100
    assert keys() == before
    for s in ("cut", "qa"):
        pipeline._record_produced(ctx, s, "key", {}, stages[s])
    assert not pipeline.load_state(ctx)["files"]
    files[0].unlink()
    assert keys() == before


def test_readers_see_complete_entries_during_replacement(ctx_factory, monkeypatch):
    ctx = ctx_factory()
    source = ctx.take / "camera.mp4"
    source.write_bytes(b"A")
    cache = PictureCache(ctx.work, source)
    key = cache.key("edge")
    cache.save([(key, b"old")])
    writing = threading.Event()
    finish = threading.Event()
    original = type(source).write_bytes

    def write(path, raw):
        original(path, raw[:5])
        writing.set()
        assert finish.wait(10)
        return original(path, raw)

    monkeypatch.setattr(type(source), "write_bytes", write)
    with ThreadPoolExecutor(1) as pool:
        replacement = pool.submit(cache.save, [(key, b"new")])
        try:
            assert writing.wait(10)
            assert PictureCache(ctx.work, source).read(key, 3) == b"old"
        finally:
            finish.set()
        replacement.result()
    assert cache.read(key, 3) == b"new"
