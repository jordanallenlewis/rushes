"""The hole check of stored mattes, screened on a paired computer's processor (#903): a real worker on loopback."""

from __future__ import annotations

import copy
import types

import numpy as np
import pytest

from rushes.engines import builtin_ports
from rushes.engines import matte as mt
from rushes.engines import remote as rm
from rushes.engines.ports import EngineCtx, EngineError
from rushes.engines.qa_alpha import QaAlphaReq, screen
from rushes.stages import qa
from rushes.worker import Worker

from .conftest import has_ffmpeg
from .test_remote import TOKEN, Running

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
SIZE = (240, 180)


def _frames(n: int, holes: dict[int, float]) -> list[np.ndarray]:
    out = []
    for i in range(n):
        a = np.zeros(SIZE[::-1], np.float32)
        a[15:170, 30:210] = 1
        if i in holes:
            a[70:74, 55:185] = holes[i]
        out.append(np.rint(a * 65535).astype(np.uint16))
    return out


def _ectx(tmp_path) -> EngineCtx:  # noqa: ANN001
    return EngineCtx("cpu", tmp_path, {}, lambda _s: None, threads=4)


def test_only_frames_that_cannot_fail_are_cleared(tmp_path):
    path = tmp_path / "a.mkv"
    mt.write_alpha(path, _frames(30, {7: 0.45, 20: 0.7}), SIZE, 30.0, raw=True)
    assert screen.run(QaAlphaReq(path, 0, 30, [None] * 30), _ectx(tmp_path)).clear == [i for i in range(30) if i not in (7, 20)]
    away = [[[0, 80, 240, 100]]] * 25  # nobody shows the damaged rows
    assert screen.run(QaAlphaReq(path, 5, 30, away), _ectx(tmp_path)).clear == list(range(5, 30))
    for bad in (QaAlphaReq(path, 5, 5, []), QaAlphaReq(path, 0, 9, [None])):
        with pytest.raises(EngineError) as e:
            screen.run(bad, _ectx(tmp_path))
        assert e.value.kind == "bad_input"


@pytest.fixture
def paired(tmp_path, monkeypatch):
    builtin_ports()
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    w = Running(Worker(token=TOKEN, root=tmp_path / "worker", engines=["qa_alpha/screen"]))
    yield w
    w.stop()
    rm.reset_clients()


def _check(ctx, pieces) -> tuple[dict, dict]:  # noqa: ANN001
    docs = {"matte": {"role": "main", "pieces": pieces}}
    r = types.SimpleNamespace(ctx=ctx, art=lambda _p, name, default: docs.get(name, default), gates={}, info={})
    qa.interior_alpha_family(r)
    return r.gates, r.info


def test_the_check_is_the_same_with_and_without_a_paired_device(ctx_factory, monkeypatch, paired):
    monkeypatch.setattr(qa, "SCREEN_FRAMES", 40)
    ctx = ctx_factory()
    ctx.w("matte").mkdir(parents=True, exist_ok=True)
    pieces, at = {}, 100
    for key, n, holes in (("0000", 90, {41: 0.45}), ("0001", 35, {}), ("0002", 50, {3: 0.7, 4: 0.7})):
        mt.write_alpha(ctx.w(f"matte/{key}.mkv"), _frames(n, holes), SIZE, 30.0, raw=True)
        pieces[key], at = {"frames": n, "src": [at, at + n]}, at + n
    alone = copy.deepcopy(_check(ctx, pieces))
    assert not alone[0]["matte_interior_dips"] and not paired.worker.stats["runs"]
    monkeypatch.setenv("RUSHES_REMOTE_URL", paired.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    rm.reset_clients()
    assert _check(ctx, pieces) == alone
    assert paired.worker.stats["runs"] >= 1
    paired.stop()  # gone in the middle of a run: the rest is screened here
    assert _check(ctx, pieces) == alone


def test_a_device_whose_processor_is_off_screens_nothing(ctx_factory, monkeypatch, paired):
    monkeypatch.setenv("RUSHES_REMOTE_URL", paired.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    ctx = ctx_factory(**{"hardware.remote": "off"})
    assert qa._screened(ctx, [("0000", {"frames": 900})], lambda *_a: None) == {}
