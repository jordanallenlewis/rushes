"""Layer-1 contract: ONNX Runtime sessions are built as components/registry.yaml states (DESIGN 8.3)."""

from __future__ import annotations

import ast
import sys
import types
from pathlib import Path

import pytest

from rushes import align, contracts, hardware, worker

CONTRACT = contracts.invocation("onnxruntime")
SRC = Path(__file__).resolve().parents[2] / "src" / "rushes"
CUDA, DML, CPU = "CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"


@pytest.fixture
def ort(monkeypatch):
    """A recorder in place of onnxruntime that offers CUDA, DirectML and the CPU."""
    seen: dict = {"sessions": [], "runs": [], "preload": [], "telemetry_off": 0}

    class Options:
        def __init__(self):  # onnxruntime's own defaults
            self.enable_cpu_mem_arena = True
            self.enable_mem_pattern = True
            self.graph_optimization_level = "ORT_ENABLE_ALL"
            self.inter_op_num_threads = 0
            self.intra_op_num_threads = 0
            self.config: dict = {}

        def add_session_config_entry(self, key, value):
            self.config[key] = value

    class RunOptions:
        def __init__(self):
            self.config: dict = {}

        def add_run_config_entry(self, key, value):
            self.config[key] = value

    class Session:
        def __init__(self, path, sess_options=None, providers=None, provider_options=None):
            self.providers = list(providers)
            seen["sessions"].append(
                {"options": dict(vars(sess_options)), "providers": self.providers, "provider_options": provider_options}
            )

        def get_providers(self):
            return self.providers

        def get_inputs(self):
            return [types.SimpleNamespace(name="x")]

        def run(self, outputs, inputs, run_options=None):
            seen["runs"].append(dict(run_options.config) if run_options else {})
            return []

    def telemetry_off():
        seen["telemetry_off"] += 1

    fake = types.SimpleNamespace(
        SessionOptions=Options,
        RunOptions=RunOptions,
        InferenceSession=Session,
        GraphOptimizationLevel=types.SimpleNamespace(ORT_ENABLE_ALL="ORT_ENABLE_ALL", ORT_DISABLE_ALL="ORT_DISABLE_ALL"),
        get_available_providers=lambda: [CUDA, DML, CPU],
        preload_dlls=lambda **kw: seen["preload"].append(kw),
        disable_telemetry_events=telemetry_off,
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", fake)
    monkeypatch.setattr(hardware, "gpu_memory_mib", lambda backend: None)
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "1")
    return seen


def _options(seen: dict, backend: str, **kw) -> dict:
    hardware.ort_session(Path("m.onnx"), [backend], **kw)
    return seen["sessions"][-1]["options"]


def _mutations_fail(got: dict, want: dict) -> None:
    """A dropped option and a wrong one each break the contract."""
    for key, value in want.items():
        dropped = {k: v for k, v in got.items() if k != key}
        assert contracts.kwarg_mismatches(dropped, want) == [f"{key}: missing (contract: {value!r})"]
        assert contracts.kwarg_mismatches(dict(got, **{key: "mutated"}), want) == [f"{key}: 'mutated' (contract: {value!r})"]


@pytest.mark.parametrize(
    ("backend", "kw", "blocks"),
    [
        ("cpu", {}, ["session"]),
        ("cpu", {"low_memory": True}, ["session", "low_memory"]),
        ("directml", {}, ["session", "directml"]),
        ("cuda", {}, ["session"]),
    ],
)
def test_the_session_options_honour_the_contract(ort, backend, kw, blocks):
    got = _options(ort, backend, **kw)
    want = {k: v for block in blocks for k, v in CONTRACT[block].items()}
    assert contracts.kwarg_mismatches(got, want) == []
    _mutations_fail(got, want)


def test_the_cuda_provider_and_run_options_honour_the_contract(ort):
    sess = hardware.ort_session(Path("m.onnx"), ["cuda"])
    call = ort["sessions"][-1]
    assert call["providers"][-1] == CPU  # the CPU is always the last provider
    got = call["provider_options"][call["providers"].index(CUDA)]
    assert contracts.kwarg_mismatches(got, CONTRACT["provider_options"][CUDA]) == []
    _mutations_fail(got, CONTRACT["provider_options"][CUDA])
    sess.run(None, {})
    assert contracts.kwarg_mismatches(ort["runs"][-1], CONTRACT["run_config"]) == []
    _mutations_fail(ort["runs"][-1], CONTRACT["run_config"])


def test_telemetry_is_turned_off_by_the_environment_and_the_call(ort):
    import os

    import rushes

    assert contracts.kwarg_mismatches(rushes.LIBRARY_TELEMETRY_OFF, CONTRACT["env"]) == []
    assert contracts.kwarg_mismatches(os.environ, CONTRACT["env"]) == []
    hardware.ort_session(Path("m.onnx"), ["cpu"])
    assert bool(ort["telemetry_off"]) is CONTRACT["disable_telemetry_events"]


def test_a_telemetry_setting_of_the_user_is_kept(ort, monkeypatch):
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    hardware.ort_session(Path("m.onnx"), ["cpu"])
    assert ort["telemetry_off"] == 0


def test_the_cuda_libraries_are_preloaded_as_the_contract_states(ort, monkeypatch):
    monkeypatch.setattr("importlib.util.find_spec", lambda name: object())
    monkeypatch.setattr(worker, "_torch_holds_cuda", lambda: False)
    worker.preload_gpu_runtime()
    assert contracts.kwarg_mismatches(ort["preload"][-1], CONTRACT["preload_dlls"]) == []
    _mutations_fail(ort["preload"][-1], CONTRACT["preload_dlls"])


def test_word_alignment_uses_the_same_session(ort):
    align.onnx_emitter(Path("wav2vec2.onnx"), threads=3)
    got = ort["sessions"][-1]["options"]
    assert contracts.kwarg_mismatches(got, CONTRACT["session"]) == [] and got["intra_op_num_threads"] == 3


def test_no_other_module_builds_a_session():
    """One entry point: the only other session is the fp16 load check, which onnxconverter-common's contract states."""
    built = {
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "InferenceSession"
    }
    assert built == {"hardware.py", "engines/matte_birefnet.py"}
