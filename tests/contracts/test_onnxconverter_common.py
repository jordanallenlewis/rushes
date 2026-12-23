"""Layer-1 contract: the fp16 copy of BiRefNet is converted and load-checked as components/registry.yaml states
(DESIGN 8.3)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from rushes import contracts
from rushes.engines import matte_birefnet as mb

CONTRACT = contracts.invocation("onnxconverter-common")


@pytest.fixture
def seen(monkeypatch):
    """Runs both converters and the load check with recorders in place of the converters and ONNX Runtime."""
    seen: dict = {}

    def recorder(name):
        return lambda model, **kw: seen.__setitem__(name, kw) or model

    class Options:
        graph_optimization_level = None

    def session(path, sess_options=None, providers=None):
        seen["load_check"] = {
            "providers": providers,
            "graph_optimization_level": sess_options.graph_optimization_level,
        }

    ort = SimpleNamespace(
        SessionOptions=Options,
        InferenceSession=session,
        GraphOptimizationLevel=SimpleNamespace(ORT_DISABLE_ALL="ORT_DISABLE_ALL"),
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    monkeypatch.setitem(sys.modules, "onnxruntime.transformers", SimpleNamespace())
    fallback = SimpleNamespace(convert_float_to_float16=recorder("fallback"))
    monkeypatch.setitem(sys.modules, "onnxruntime.transformers.float16", fallback)

    converters = mb._fp16_converters(None, SimpleNamespace(convert_float_to_float16=recorder("convert")))
    seen["order"] = []
    for name, convert in converters:
        seen["order"].append(name)
        convert(object())
    assert mb._fp16_loads(Path("m.onnx")) == ""
    return seen


@pytest.mark.parametrize("block", ["convert", "fallback", "load_check"])
def test_the_call_honours_the_contract(seen, block):
    assert contracts.kwarg_mismatches(seen[block], CONTRACT[block]) == []
    assert sorted(seen[block]) == sorted(CONTRACT[block])


def test_the_maker_of_the_recipe_goes_first(seen):
    assert seen["order"] == CONTRACT["order"]


@pytest.mark.parametrize("block", ["convert", "fallback", "load_check"])
def test_a_dropped_or_wrong_option_fails_the_contract(seen, block):
    got, want = seen[block], CONTRACT[block]
    for key, value in want.items():
        dropped = {k: v for k, v in got.items() if k != key}
        assert contracts.kwarg_mismatches(dropped, want) == [f"{key}: missing (contract: {value!r})"]
        assert contracts.kwarg_mismatches(dict(got, **{key: "mutated"}), want)
