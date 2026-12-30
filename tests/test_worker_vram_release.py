"""A remote worker hands GPU memory back between jobs (an ASR model once stayed beside the matte and depth sessions,
filled a 16 GB card and the next matte spilled to shared memory at 25 s/frame).

Fake engines only (no GPU, no models): each keeps a model object in a cache the worker's release drops, the fake VRAM
probe reports what the resident models take, and the result line carries the before / after numbers."""

from __future__ import annotations

import gc
import sys
import types
import weakref
from pathlib import Path

import numpy as np
import pytest

from rushes import worker as W
from rushes.engines import EngineCtx, Port
from rushes.engines import remote as rm
from rushes.engines.ports import PORTS
from rushes.engines.testing import FakeReq, FakeRes
from rushes.worker import VramPolicy, Worker

TOKEN = "test-token-0123456789"
TOTAL_MIB = 16303
BASE_USED_MIB = 300  # the CUDA context and the owner's desktop


class FakeModel:
    """A model whose device memory the fake probe counts while it is alive."""

    def __init__(self, mib: int) -> None:
        self.mib = mib


CACHE: dict[str, FakeModel] = {}  # what an engine keeps between pieces (an ONNX session, a WhisperModel)
SIZES = {"vramrel/asr": 6000, "vramrel/matte": 9000, "vramrel/depth": 3000}
LOADS: list[str] = []
EXTRA_USED = [0]  # memory other programs take (the owner's game)


def _release_fakes() -> None:
    CACHE.clear()


def _model(eid: str) -> FakeModel:
    if eid not in CACHE:
        LOADS.append(eid)
        CACHE[eid] = FakeModel(SIZES[eid])
    return CACHE[eid]


PORT = PORTS.get("vramrel") or Port("vramrel", core=False)
for _eid, _gb in (("vramrel/asr", 2.0), ("vramrel/matte", 9.0), ("vramrel/depth", 3.0)):
    if _eid not in PORT.engines():

        def _fn(req: FakeReq, ctx: EngineCtx, _eid: str = _eid) -> FakeRes:
            _model(_eid)
            return FakeRes(ok=True, value=req.value, backend=ctx.backend)

        PORT.engine(_eid, licence="MIT", backends=("cuda", "cpu"), params={}, mem_gb=_gb, version="1")(_fn)


def probe(backend: str) -> dict | None:
    if backend != "cuda":
        return None
    gc.collect()
    used = BASE_USED_MIB + EXTRA_USED[0] + sum(m.mib for m in CACHE.values())
    return {"free_mib": TOTAL_MIB - used, "used_mib": used, "total_mib": TOTAL_MIB, "source": "fake"}


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    monkeypatch.setattr(W, "RELEASE_HOOKS", [_release_fakes])
    monkeypatch.setattr(W, "_gpu_memory", lambda: "")
    CACHE.clear()
    LOADS.clear()
    EXTRA_USED[0] = 0
    yield
    CACHE.clear()


def _worker(tmp_path: Path, policy: VramPolicy | None = None) -> Worker:
    return Worker(
        token=TOKEN,
        root=tmp_path / "worker",
        engines=list(SIZES),
        vram_policy=policy,
        vram_probe=probe,
    )


def _run(w: Worker, eid: str, jid: str, backend: str = "cuda") -> tuple[dict, list[dict]]:
    lines: list[dict] = []
    msg = {
        "rushes_worker": rm.PROTOCOL,
        "rushes_worker_minor": rm.PROTOCOL_MINOR,
        "job": jid * 32,
        "lease_s": 20.0,
        "engine": eid,
        "version": "1",
        "backend": backend,
        "params": {},
        "req": rm.encode_value(FakeReq(1), {}),
    }
    return w.run(msg, lines.append), lines


def test_keep_warm_none_releases_the_model_after_every_job(tmp_path):
    w = _worker(tmp_path, VramPolicy(keep_warm="none"))
    res, _ = _run(w, "vramrel/asr", "a")
    assert CACHE == {} and w.sessions.key is None
    vram = res["vram"]
    assert vram["released"] is True and vram["kept_warm"] is False
    assert vram["after_load"]["used_mib"] == BASE_USED_MIB + 6000
    assert vram["after_release"]["used_mib"] == BASE_USED_MIB
    _run(w, "vramrel/asr", "b")
    assert LOADS == ["vramrel/asr", "vramrel/asr"]  # built fresh each job


def test_a_model_is_released_after_its_job_and_collected(tmp_path):
    """The model object itself goes: nothing else holds it once the worker releases (weakref is dead)."""
    w = _worker(tmp_path, VramPolicy(keep_warm="none"))
    refs: list[weakref.ref] = []
    real = _model

    def tracking(eid: str) -> FakeModel:
        m = real(eid)
        refs.append(weakref.ref(m))
        return m

    globals()["_model"] = tracking
    try:
        _run(w, "vramrel/matte", "c")
    finally:
        globals()["_model"] = real
    gc.collect()
    assert refs and all(r() is None for r in refs)


def test_default_policy_keeps_the_last_engine_warm_when_there_is_headroom(tmp_path):
    w = _worker(tmp_path)  # keep_warm "last", 512 MiB headroom
    res, lines = _run(w, "vramrel/matte", "d")
    assert set(CACHE) == {"vramrel/matte"} and res["vram"]["kept_warm"] is True and res["vram"]["released"] is False
    _run(w, "vramrel/matte", "e")  # the next piece reuses it: one load
    assert LOADS == ["vramrel/matte"]
    assert any(isinstance(x.get("log"), str) and x["log"].startswith("vram: before load") for x in lines), lines
    assert any(isinstance(x.get("diagnostics"), dict) and "vram" in x["diagnostics"] for x in lines), lines


def test_keep_warm_releases_when_the_job_leaves_too_little_headroom(tmp_path):
    w = _worker(tmp_path, VramPolicy(keep_warm="last", headroom_mib=2048))
    EXTRA_USED[0] = 6000  # the owner's apps: 16303 - 300 - 6000 - 9000 = 1003 MiB free after the matte job
    res, _ = _run(w, "vramrel/matte", "f")
    vram = res["vram"]
    assert vram["after_load"]["free_mib"] == 1003
    assert vram["released"] is True and CACHE == {} and w.sessions.key is None
    assert vram["after_release"]["free_mib"] == 1003 + 9000


def test_switching_engines_evicts_the_previous_one_before_the_next_loads(tmp_path):
    """The incident: ASR, then matte, then depth. Two engines' models never sit in VRAM together."""
    w = _worker(tmp_path)
    peaks: list[int] = []
    for i, eid in enumerate(("vramrel/asr", "vramrel/matte", "vramrel/depth", "vramrel/matte")):
        res, _ = _run(w, eid, "0123456789"[i])
        assert set(CACHE) == {eid}, (eid, CACHE)
        peaks.append(res["vram"]["after_load"]["used_mib"])
        if i:
            prev = ("vramrel/asr", "vramrel/matte", "vramrel/depth")[i - 1]
            assert res["vram"]["evicted"] == [prev]
            assert res["vram"]["after_evict"]["used_mib"] == BASE_USED_MIB  # nothing resident when it loads
    assert peaks == [BASE_USED_MIB + SIZES[e] for e in ("vramrel/asr", "vramrel/matte", "vramrel/depth", "vramrel/matte")]
    assert max(peaks) < TOTAL_MIB - 4000


def test_low_free_memory_before_load_releases_leftovers_even_with_nothing_tracked(tmp_path):
    """Nothing tracked as resident, but less free memory than the engine declares: caches are dropped first."""
    w = _worker(tmp_path)
    CACHE["vramrel/depth"] = FakeModel(3000)  # a leftover the session tracker does not know about
    EXTRA_USED[0] = 5000  # 16303 - 300 - 5000 - 3000 = 8003 MiB free < matte's 9 GB
    res, _ = _run(w, "vramrel/matte", "7")
    vram = res["vram"]
    assert vram["before_load"]["free_mib"] == 8003 and vram["need_mib"] == 9 * 1024
    assert vram["after_evict"]["free_mib"] == 11003 and set(CACHE) == {"vramrel/matte"}


def test_the_vram_report_is_in_the_result_and_cpu_jobs_report_unknown(tmp_path):
    w = _worker(tmp_path)
    res, _ = _run(w, "vramrel/depth", "8")
    vram = res["vram"]
    for k in ("before_load", "after_load"):
        assert set(vram[k]) == {"free_mib", "used_mib", "total_mib", "source"}
    assert vram["before_load"]["used_mib"] == BASE_USED_MIB and vram["after_load"]["used_mib"] == BASE_USED_MIB + 3000
    assert W.vram_line(vram).startswith(f"vram: before load {BASE_USED_MIB}/{TOTAL_MIB} MiB used")
    res, _ = _run(w, "vramrel/depth", "9", backend="cpu")
    assert res["vram"]["before_load"] is None and res["vram"]["after_load"] is None
    assert "unknown" in W.vram_line(res["vram"])


def test_policy_from_cli_and_environment(monkeypatch):
    monkeypatch.delenv("RUSHES_WORKER_KEEP_WARM", raising=False)
    monkeypatch.delenv("RUSHES_WORKER_WARM_HEADROOM_GB", raising=False)
    assert VramPolicy.from_env() == VramPolicy("last", 512)
    monkeypatch.setenv("RUSHES_WORKER_KEEP_WARM", "none")
    monkeypatch.setenv("RUSHES_WORKER_WARM_HEADROOM_GB", "2")
    assert VramPolicy.from_env() == VramPolicy("none", 2048)
    assert VramPolicy.from_env("last", 1.5) == VramPolicy("last", 1536)  # flags win
    with pytest.raises(ValueError):
        VramPolicy.from_env("all")
    monkeypatch.setenv("RUSHES_WORKER_WARM_HEADROOM_GB", "lots")
    with pytest.raises(ValueError):
        VramPolicy.from_env()


def test_vram_probe_is_none_on_cpu_and_reads_nvidia_smi_on_cuda(monkeypatch):
    from rushes import hardware

    monkeypatch.setattr(hardware, "gpu_memory_mib", lambda backend: (15000, 16303))
    assert W.vram_probe("cpu") is None
    assert W.vram_probe("cuda") == {"free_mib": 15000, "used_mib": 1303, "total_mib": 16303, "source": "nvidia-smi"}
    monkeypatch.setattr(hardware, "gpu_memory_mib", lambda backend: None)
    assert W.vram_probe("cuda") is None  # no nvidia-smi, torch not loaded: unknown, never an error


def test_the_asr_engine_unloads_its_whisper_model_after_the_job(tmp_path, monkeypatch):
    """faster-whisper / CTranslate2: the model is unloaded and dropped when the job ends, not left for the collector."""
    import soundfile as sf

    from rushes.engines import asr

    unloads: list[int] = []
    alive: list[weakref.ref] = []

    class Ct2Whisper:
        def unload_model(self) -> None:
            unloads.append(1)

    class WhisperModel:
        def __init__(self, *a, **kw) -> None:
            self.model = Ct2Whisper()
            alive.append(weakref.ref(self))

        def transcribe(self, audio, **kw):  # noqa: ANN001, ANN201
            word = types.SimpleNamespace(word=" hi", start=0.0, end=0.5)
            return iter([types.SimpleNamespace(words=[word])]), types.SimpleNamespace(language="en")

    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = WhisperModel  # type: ignore[attr-defined]
    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path)
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    wav = tmp_path / "a.wav"
    sf.write(str(wav), np.zeros(1600, np.float32), 16000)
    ctx = EngineCtx("cuda", tmp_path, {}, lambda s: None)
    res = asr.ASR.engines()["asr/faster-whisper"].run(asr.AsrReq(wav), ctx)
    assert res.words == [{"w": "hi", "t0": 0.0, "t1": 0.5}]
    gc.collect()
    assert unloads == [1] and alive and alive[0]() is None
