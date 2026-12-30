"""Layer-1 contract: the FLUX.2 klein pipeline is loaded and called as components/registry.yaml states (DESIGN 8.3)."""

from __future__ import annotations

import contextlib
import sys
import types

import pytest
from PIL import Image

from rushes import contracts
from rushes.generate import scene
from rushes.generate.providers import Capability, Request
from tests.picture_weights import checkpoint

CONTRACT = contracts.invocation("flux2-klein")


@pytest.fixture
def seen(monkeypatch, tmp_path):
    """Generates one 1000x600 image with recorders in place of torch and diffusers."""
    seen: dict = {"loads": []}
    checkpoint(monkeypatch, tmp_path, "flux2-klein")

    class Pipe:
        @classmethod
        def from_pretrained(cls, model, **kw):
            seen["loads"].append([k for k, v in kw.items() if v is None])
            seen["load"] = {k: v for k, v in kw.items() if v is not None}
            return cls()

        def encode_prompt(self, **kw):
            return "words", "ids"

        def __call__(self, **kw):
            seen["call"] = kw
            return types.SimpleNamespace(images=[Image.new("RGB", (8, 8))])

    class Generator:
        def __init__(self, device):
            seen["generator"] = device

        def manual_seed(self, seed):
            return self

    torch = types.SimpleNamespace(
        bfloat16="bfloat16",
        Generator=Generator,
        no_grad=contextlib.nullcontext,
        cuda=types.SimpleNamespace(empty_cache=lambda: None),
    )
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "diffusers", types.SimpleNamespace(**{scene.PIPELINE: Pipe}))
    provider = scene.SceneProvider()
    monkeypatch.setattr(provider, "unavailable_reason", lambda settings=None: None)
    provider.generate(Request(Capability.IMAGE, "an empty studio", (1000, 600), tmp_path / "scene.png", seed=9))
    return seen


def test_the_load_and_the_call_honour_the_contract(seen):
    assert contracts.kwarg_mismatches(seen["load"], CONTRACT["load"]) == []
    assert seen["loads"] == CONTRACT["loads"]
    assert contracts.kwarg_mismatches(seen["call"], CONTRACT["call"]) == []
    assert sorted(seen["call"]) == sorted(CONTRACT["call_arguments"])
    assert seen["call"]["width"] % CONTRACT["size_multiple"] == 0 == seen["call"]["height"] % CONTRACT["size_multiple"]
    assert seen["generator"] == CONTRACT["generator_device"]


@pytest.mark.parametrize(("block", "seen_as"), [("load", "load"), ("call", "call")])
def test_a_dropped_or_wrong_option_fails_the_contract(seen, block, seen_as):
    got, want = seen[seen_as], CONTRACT[block]
    for key, value in want.items():
        dropped = {k: v for k, v in got.items() if k != key}
        assert contracts.kwarg_mismatches(dropped, want) == [f"{key}: missing (contract: {value!r})"]
        assert contracts.kwarg_mismatches(dict(got, **{key: "mutated"}), want)
