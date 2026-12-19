"""Layer-1 contract: Video Depth Anything Small is called as components/registry.yaml states (DESIGN 8.3)."""

from __future__ import annotations

import types
from pathlib import Path

import numpy as np
import pytest

from rushes import contracts, hardware
from rushes.engines import depth
from rushes.engines.ports import EngineCtx

CONTRACT = contracts.invocation("video-depth-anything")


@pytest.fixture
def capture(monkeypatch, tmp_path):
    """Runs depth.vda_small on 40 white 1280x720 frames with recorders in place of ONNX Runtime and the writer."""
    seen: dict = {"windows": [], "session": None}

    class Sess:
        def get_inputs(self):
            return [types.SimpleNamespace(name="frames")]

        def get_providers(self):
            return ["CPUExecutionProvider"]

        def run(self, out, feeds):
            x = feeds["frames"]
            seen["windows"].append(x)
            return [np.ones((1, x.shape[1], x.shape[3], x.shape[4]), np.float32) * len(seen["windows"])]

    def session(model, providers, **kw):
        seen["session"] = kw
        return Sess()

    depth._session.cache_clear()
    monkeypatch.setattr(hardware, "ort_session", session)
    monkeypatch.setattr(hardware, "gpu_memory_mib", lambda backend: None)
    monkeypatch.setattr(hardware, "model_backend", lambda backend: backend)
    monkeypatch.setattr(depth, "_model", lambda: Path("vda.onnx"))
    monkeypatch.setattr(depth, "display_size", lambda rush: (1280, 720))
    monkeypatch.setattr(depth, "decode_range", lambda *a, **k: iter([np.full((720, 1280, 3), 255, np.uint8)] * 40))
    monkeypatch.setattr(depth, "write_alpha", lambda out, frames, size, fps: len(list(frames)))

    def run(backend: str = "cpu") -> list[dict]:
        diag: list[dict] = []
        ctx = EngineCtx(backend=backend, scratch=tmp_path, params={}, log=lambda s: None, diagnostics=diag.append)
        depth.vda_small.fn(depth.DepthReq(rush=str(tmp_path / "a.mkv"), f0=0, f1=40, fps=30.0), ctx)
        depth._session.cache_clear()
        return diag

    yield seen, run
    depth._session.cache_clear()


def test_the_input_honours_the_contract(capture):
    seen, run = capture
    diag = run()
    want = CONTRACT["input"]
    x = seen["windows"][0]
    assert x.shape[:3] == (1, want["window"], 3) and x.dtype == np.float32  # layout [1, T, 3, H, W]
    h, w = x.shape[3:]
    assert min(h, w) == want["short_side"] and h % want["multiple"] == 0 and w % want["multiple"] == 0
    mean, std = (np.array(CONTRACT["normalise"][k], np.float32) for k in ("mean", "std"))
    assert np.allclose(x[0, 0, :, 0, 0], (1.0 - mean) / std, atol=1e-5)  # white, normalised as the contract says
    assert len(seen["windows"]) == 2  # 40 frames: windows at 0 and 40 - 32 = 8 with step 22
    ran = diag[-1]["ran"]
    assert (ran["window"], ran["step"]) == (want["window"], want["step"]) and ran["component"] == "video-depth-anything"


def test_the_cuda_session_honours_the_contract(capture):
    seen, run = capture
    run("cuda")
    got = seen["session"]["provider_options"]["CUDAExecutionProvider"]
    want = CONTRACT["session"]["cuda"]["provider_options"]["CUDAExecutionProvider"]
    assert contracts.kwarg_mismatches(got, want) == []
    assert contracts.kwarg_mismatches(dict(got, arena_extend_strategy="kNextPowerOfTwo"), want)


@pytest.mark.parametrize("key", ["window", "step", "short_side"])
def test_a_mutated_input_fails_the_contract(capture, key):
    seen, run = capture
    run()
    x = seen["windows"][0]
    got = {"window": x.shape[1], "step": depth.STEP, "short_side": min(x.shape[3:])}
    assert contracts.kwarg_mismatches(got, {k: CONTRACT["input"][k] for k in got}) == []
    got[key] += 1
    assert contracts.kwarg_mismatches(got, {k: CONTRACT["input"][k] for k in got}) == [
        f"{key}: {got[key]!r} (contract: {CONTRACT['input'][key]!r})"
    ]
