"""Layer-1 contract: faster-whisper is called as components/registry.yaml says (DESIGN 8.3)."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes import contracts
from rushes.engines import asr
from rushes.engines.ports import EngineCtx

CONTRACT = contracts.invocation("faster-whisper")


@pytest.fixture
def capture(monkeypatch, tmp_path):
    """A recorder in place of faster_whisper.WhisperModel; returns (calls, run(backend, prompt) -> diagnostics)."""
    calls: dict = {}

    class WhisperModel:
        def __init__(self, model, **kw):
            calls["init"] = {"model": model, **kw}
            self.model = None

        def transcribe(self, audio, **kw):
            calls["transcribe"] = kw
            return [], types.SimpleNamespace(language="en")

    class BatchedInferencePipeline:
        def __init__(self, model):
            calls["batched_model"] = model

        def transcribe(self, audio, **kw):
            calls["batched"] = kw
            return [], types.SimpleNamespace(language="en")

    monkeypatch.setitem(
        sys.modules,
        "faster_whisper",
        types.SimpleNamespace(WhisperModel=WhisperModel, BatchedInferencePipeline=BatchedInferencePipeline),
    )
    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path)
    monkeypatch.setattr(asr, "speech_clips", lambda samples: [{"start": 0.0, "end": 0.1}])
    monkeypatch.setattr(asr, "release_model", lambda m: None)
    wav = tmp_path / "a.wav"
    sf.write(wav, np.zeros(1600, dtype="float32"), 16000)

    def run(backend: str, prompt: str | None = "A primer.", batched: str = "off") -> list[dict]:
        diag: list[dict] = []
        ctx = EngineCtx(backend=backend, scratch=tmp_path, params={}, log=lambda s: None, diagnostics=diag.append)
        asr.faster_whisper.fn(asr.AsrReq(audio=Path(wav), model="small", language="en", prompt=prompt, batched=batched), ctx)
        return diag

    return calls, run


@pytest.mark.parametrize("backend", ["cpu", "cuda"])
def test_the_call_honours_the_contract(capture, backend):
    calls, run = capture
    diag = run(backend)
    assert contracts.kwarg_mismatches(calls["transcribe"], CONTRACT["flags"]) == []
    assert calls["init"]["compute_type"] == CONTRACT["precision"][backend]
    assert calls["transcribe"]["initial_prompt"] == "A primer."  # the context the contract names
    ran = diag[-1]["ran"]
    assert ran["component"] == "faster-whisper" and ran["compute_type"] == CONTRACT["precision"][backend]
    assert ran["flags"]["initial_prompt"] is True and "A primer." not in str(ran)  # recorded, never the text


@pytest.mark.parametrize("key", sorted(CONTRACT["flags"]))
def test_a_mutated_kwarg_fails_the_contract(capture, key):
    calls, run = capture
    run("cpu")
    mutated = dict(calls["transcribe"], **{key: not calls["transcribe"][key]})
    assert contracts.kwarg_mismatches(mutated, CONTRACT["flags"]) == [
        f"{key}: {mutated[key]!r} (contract: {CONTRACT['flags'][key]!r})"
    ]
    dropped = {k: v for k, v in calls["transcribe"].items() if k != key}
    assert contracts.kwarg_mismatches(dropped, CONTRACT["flags"])


@pytest.mark.parametrize(("backend", "batched"), [("cuda", "auto"), ("cpu", "on")])
def test_the_batched_path_honours_the_contract(capture, backend, batched):
    """The batched pipeline (the default on CUDA) takes every flag of the contract but the one upstream removed."""
    calls, run = capture
    diag = run(backend, batched=batched)
    want = CONTRACT["batched"]
    got = calls["batched"]
    assert "transcribe" not in calls  # the sequential model was not used to decode
    flags = {k: v for k, v in CONTRACT["flags"].items() if k not in want["omits"]}
    assert contracts.kwarg_mismatches(got, flags) == []
    assert all(k not in got for k in want["omits"])
    assert got["batch_size"] == want["batch_size"] and got["clip_timestamps"] == [{"start": 0.0, "end": 0.1}]
    assert got["initial_prompt"] == "A primer."
    assert calls["init"]["compute_type"] == CONTRACT["precision"][backend]
    assert diag[-1]["ran"]["compute_type"] == CONTRACT["precision"][backend]
