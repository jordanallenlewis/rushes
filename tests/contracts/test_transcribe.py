"""Layer-1 contract of the transcribe family (DESIGN 8.3): CTranslate2 is seeded, asked for its devices and given its
CUDA libraries as components/registry.yaml states."""

from __future__ import annotations

import sys
import types

import numpy as np
import pytest
import soundfile as sf

from rushes import contracts, devices
from rushes.engines import asr
from rushes.engines.ports import EngineCtx

CONTRACT = contracts.invocation("ctranslate2")


@pytest.fixture
def library(monkeypatch):
    """A recorder in place of the ctranslate2 module; returns the list of calls."""
    seen: list[tuple] = []
    module = types.SimpleNamespace(
        set_random_seed=lambda seed: seen.append(("set_random_seed", seed)),
        get_cuda_device_count=lambda: seen.append(("get_cuda_device_count",)) or 2,
    )
    monkeypatch.setitem(sys.modules, "ctranslate2", module)
    return seen


def test_the_seed_is_set_before_the_model_is_made(library, monkeypatch, tmp_path):
    class WhisperModel:
        def __init__(self, model, **kw):
            library.append(("WhisperModel",))
            self.model = None

        def transcribe(self, audio, **kw):
            return [], types.SimpleNamespace(language="en")

    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path)
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=WhisperModel))
    monkeypatch.setattr(asr, "release_model", lambda m: None)
    wav = tmp_path / "a.wav"
    sf.write(wav, np.zeros(1600, dtype="float32"), 16000)
    ctx = EngineCtx(backend="cpu", scratch=tmp_path, params={}, log=lambda s: None)
    asr.faster_whisper.fn(asr.AsrReq(audio=wav, model="small", language="en", batched="off"), ctx)
    calls = [c for c in library if c[0] != "get_cuda_device_count"]
    assert calls == [("set_random_seed", CONTRACT["seed"]), ("WhisperModel",)]


@pytest.mark.parametrize("probe", [asr.cuda_devices, devices._ct2_gpus])  # noqa: SLF001
def test_the_device_count_is_ctranslate2s_own(library, probe):
    assert probe() == 2 and library == [(CONTRACT["device_count"],)]


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_the_cuda_libraries_are_the_ones_ctranslate2_4_loads(monkeypatch, platform):
    loaded: list[str] = []
    monkeypatch.setattr(asr, "_platform", platform)
    monkeypatch.setattr(asr, "_ct2_major", lambda: 4)
    monkeypatch.setattr(asr, "_nvidia_roots", list)
    monkeypatch.setattr(asr, "_load_library", loaded.append)
    asr.cuda_libs_missing.cache_clear()
    try:
        assert asr.cuda_libs_missing() == ()
    finally:
        asr.cuda_libs_missing.cache_clear()
    assert loaded == CONTRACT["cuda_libraries"][platform]
