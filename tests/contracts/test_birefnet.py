"""Layer-1 contract: BiRefNet's ONNX Runtime session is built as components/registry.yaml states (DESIGN 8.3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from rushes import contracts, hardware
from rushes.engines import matte_birefnet as mb

CONTRACT = contracts.invocation("birefnet")


@pytest.fixture
def session(monkeypatch):
    """Builds a session with a recorder in place of hardware.ort_session; returns build(backend) -> kwargs."""
    seen: list[dict] = []
    monkeypatch.setattr(hardware, "ort_session", lambda model, providers, **kw: seen.append(kw) or object())
    monkeypatch.setattr(hardware, "gpu_memory_mib", lambda backend: None)

    def build(backend: str) -> dict:
        mb._new_session(Path("m.onnx"), Path("m.onnx"), backend, 2, "default", False)
        return seen[-1]

    return build


@pytest.mark.parametrize("backend", ["cpu", "cuda"])
def test_the_session_honours_the_contract(session, backend):
    kw = session(backend)
    assert contracts.kwarg_mismatches(kw, CONTRACT["session"][backend]) == []
    if backend == "cuda":
        for provider, want in CONTRACT["provider_options"].items():
            assert contracts.kwarg_mismatches(kw["provider_options"][provider], want) == []


@pytest.mark.parametrize("key", ["cudnn_conv_use_max_workspace", "arena_extend_strategy"])
def test_a_mutated_provider_option_fails_the_contract(session, key):
    opts = dict(session("cuda")["provider_options"]["CUDAExecutionProvider"], **{key: "mutated"})
    want = CONTRACT["provider_options"]["CUDAExecutionProvider"]
    assert contracts.kwarg_mismatches(opts, want) == [f"{key}: 'mutated' (contract: {want[key]!r})"]
