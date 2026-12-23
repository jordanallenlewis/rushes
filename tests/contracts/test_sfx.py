"""Layer-1 contract of the sfx family (DESIGN 8.3): earshot's ``make`` is called as components/registry.yaml states."""

from __future__ import annotations

import inspect
import sys
import types

import numpy as np
import pytest
import soundfile as sf

from rushes import contracts, generate
from rushes.generate import Capability, earshot_sfx

CONTRACT = contracts.invocation("earshot")
SEED, SECONDS, RATE = 5, 0.35, 44100
WANT = {k: {"$seed": SEED, "$seconds": SECONDS, "$rate": RATE}.get(v, v) for k, v in CONTRACT["kwargs"].items()}


@pytest.fixture
def call(monkeypatch, tmp_path):
    """Runs the provider with a recorder in place of earshot.make.make; returns (args, kwargs)."""
    seen: list = []

    def make(*args, **kw):
        seen.append((args, kw))
        sf.write(args[1], np.zeros(100, np.float32), kw["sr"])
        return {"files": [args[1]]}

    module = types.ModuleType("earshot.make")
    module.make = make  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "earshot", types.ModuleType("earshot"))
    monkeypatch.setitem(sys.modules, "earshot.make", module)
    provider = earshot_sfx.EarshotProvider()
    monkeypatch.setattr(provider, "version", lambda: "1.0.0")
    settings = {"character": "retro", "theme": "arcade", "axes": {"ring": 0.5, "volume": 1}, "api_key": "x"}
    out = tmp_path / "take.wav"
    provider.generate(generate.Request(Capability.SFX, "a soft whoosh", (0, 0), out, None, SEED, (), settings, SECONDS, RATE))
    (found,) = seen
    assert found[0] == ("a soft whoosh", str(out))
    return found


def test_the_call_honours_the_contract(call):
    _args, kw = call
    assert contracts.kwarg_mismatches(kw, WANT) == []
    extra = set(kw) - set(WANT)
    assert extra <= set(CONTRACT["options"]) and {"theme", "ring", "width"} <= extra


@pytest.mark.parametrize("key", sorted(CONTRACT["kwargs"]))
def test_a_mutated_kwarg_fails_the_contract(call, key):
    _args, kw = call
    assert contracts.kwarg_mismatches({k: v for k, v in kw.items() if k != key}, WANT)
    assert contracts.kwarg_mismatches(kw | {key: "other"}, WANT)


def test_the_installed_earshot_takes_that_call():
    """Skipped where the optional dependency group is not installed (``uv sync --group earshot``)."""
    make = pytest.importorskip("earshot.make").make
    inspect.signature(make).bind("a soft whoosh", "take.wav", **WANT)
