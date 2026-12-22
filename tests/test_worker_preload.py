"""Which folder the worker loads the CUDA files from (`rushes.worker.preload_gpu_runtime`)."""

import importlib.machinery
import importlib.util
import sys
import types

import pytest

from rushes import worker


@pytest.mark.parametrize(
    ("torch", "asked"),
    [
        (None, {"directory": ""}),  # no PyTorch: the NVIDIA wheels
        ("without", {"directory": ""}),  # PyTorch that takes CUDA from the NVIDIA wheels: its own folder holds nothing
        ("with", {}),  # PyTorch that brings the CUDA files itself: the runtime finds them there
    ],
)
def test_the_cuda_files_come_from_where_they_are(tmp_path, monkeypatch, torch, asked):
    calls = []
    ort = types.ModuleType("onnxruntime")
    ort.__spec__ = importlib.machinery.ModuleSpec("onnxruntime", None)
    ort.get_available_providers = lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"]
    ort.preload_dlls = lambda **kw: calls.append(kw)
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    lib = tmp_path / "torch" / "lib"
    lib.mkdir(parents=True)
    (lib / "torch_cuda.dll").touch()
    if torch == "with":
        (lib / "cublas64_13.dll").touch()
    spec = importlib.machinery.ModuleSpec("torch", None, is_package=True)
    spec.submodule_search_locations = [str(tmp_path / "torch")]
    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name, *a: (spec if torch else None) if name == "torch" else real(name, *a)
    )
    worker.preload_gpu_runtime()
    assert calls == [asked]


def test_a_served_workers_gpu_children_load_the_cuda_files_too(tmp_path, monkeypatch):
    """A spawned child starts without the runtime its parent loaded: ``serve`` must have its children load it."""
    made = {}

    class Fake:
        def __init__(self, **kw):
            made.update(kw)

        def engines(self):
            return {}

        def serve(self, _server):
            return None

    monkeypatch.setattr(worker, "Worker", Fake)
    monkeypatch.setattr(worker, "make_server", lambda *a: None)
    monkeypatch.setattr(worker, "preload_gpu_runtime", lambda: None)
    token = tmp_path / "token"
    token.write_text("test-token-0123456789")

    assert worker.main(["serve", "--token-file", str(token), "--root", str(tmp_path / "root")]) == 0
    assert made["gpu_runtime"] is True
