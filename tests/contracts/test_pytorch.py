"""Layer-1 contract: PyTorch resamples, runs and caps memory for skin and bokeh as components/registry.yaml states
(DESIGN 8.3). No PyTorch needed: a recorder stands in for it."""

from __future__ import annotations

import contextlib
import importlib
import sys
import types

import numpy as np
import pytest

import rushes.picture
from rushes import contracts, hardware
from rushes.picture import bokeh_torch

CONTRACT = contracts.invocation("pytorch")
SKIN = "rushes.picture.skin_torch"


class Tensor:
    """Stands for any tensor: every operation gives another one."""

    shape = (2, 8, 10)

    def __getattr__(self, name):
        return lambda *a, **kw: Tensor()

    def __getitem__(self, key):
        return Tensor()


for _op in ("add", "radd", "sub", "rsub", "mul", "rmul", "truediv", "and", "ge", "le", "gt", "lt"):
    setattr(Tensor, f"__{_op}__", lambda self, *other: Tensor())


class Fake(types.ModuleType):
    """A module that records the keyword arguments of each call by function name."""

    def __init__(self, name: str, seen: dict):
        super().__init__(name)
        self._seen = seen

    def __getattr__(self, name):
        def call(*args, **kw):
            self._seen.setdefault(name, []).append(kw)
            return Tensor()

        return call


@pytest.fixture
def seen(monkeypatch):
    """``skin_torch`` imported over the recorder; the real module (if any) is back afterwards."""
    seen: dict = {}
    torch, nn, functional = (Fake(n, seen) for n in ("torch", "torch.nn", "torch.nn.functional"))
    torch.nn, nn.functional = nn, functional
    for name, module in (("torch", torch), ("torch.nn", nn), ("torch.nn.functional", functional)):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setitem(sys.modules, SKIN, None)  # so the recorder's copy is removed again
    del sys.modules[SKIN]
    monkeypatch.setattr(rushes.picture, "skin_torch", None, raising=False)
    skin = importlib.import_module(SKIN)

    skin.resize(Tensor(), (4, 5))
    seen["skin_resize"] = seen.pop("interpolate")[0]
    points = np.array([[0.0, 0.0], [4.0, 0.0], [0.0, 4.0], [4.0, 4.0]])
    skin.warp_prev(Tensor(), (0, 0, 10, 8), points, (0, 0, 10, 8), points)
    seen["skin_warp"] = seen.pop("grid_sample")[0]

    frames = bokeh_torch.TorchFrames.__new__(bokeh_torch.TorchFrames)
    frames.torch = torch
    frames.matrix, frames.rng, frames.dev = "bt709", "tv", "cuda"
    frames.lay = types.SimpleNamespace(bits=8, chroma_size=lambda w, h: (w // 2, h // 2))
    frames.size = (8, 8)
    picture = Tensor()
    picture.shape = (7, 9)  # not an integer factor of (4, 4): the general path
    frames._area(picture, (4, 4))
    seen["bokeh_downsample"] = seen.pop("interpolate")[0]
    monkeypatch.setattr(bokeh_torch, "_scale", lambda lay, rng: (16.0, 219.0, 128.0, 224.0))
    frames._expand(np.zeros((4, 4, 3)), np.zeros((4, 4, 3)))
    seen["bokeh_upsample"] = seen.pop("interpolate")[0]

    frames.gate = contextlib.nullcontext()
    frames._frame = lambda *a: None
    torch.inference_mode = lambda: seen.setdefault("inference_mode", contextlib.nullcontext())
    frames.frame((), np.zeros((2, 2)), 0)
    return seen


BLOCKS = ["skin_resize", "skin_warp", "bokeh_downsample", "bokeh_upsample"]


@pytest.mark.parametrize("block", BLOCKS)
def test_the_resampling_honours_the_contract(seen, block):
    got = {k: v for k, v in seen[block].items() if k != "size"}
    want = CONTRACT[block]
    assert contracts.kwarg_mismatches(got, want) == [] and sorted(got) == sorted(want)


def test_a_bokeh_frame_runs_without_autograd(seen):
    assert ("inference_mode" in seen) is CONTRACT["bokeh_frame_inference_mode"]


@pytest.mark.parametrize("block", BLOCKS)
def test_a_dropped_or_wrong_option_fails_the_contract(seen, block):
    got, want = seen[block], CONTRACT[block]
    for key, value in want.items():
        dropped = {k: v for k, v in got.items() if k != key}
        assert contracts.kwarg_mismatches(dropped, want) == [f"{key}: missing (contract: {value!r})"]
        assert contracts.kwarg_mismatches(dict(got, **{key: "mutated"}), want)


def test_a_shared_gpu_is_capped_on_its_own_device(monkeypatch):
    calls = []
    cuda = types.SimpleNamespace(
        current_device=lambda: 1,
        get_device_properties=lambda i: types.SimpleNamespace(total_memory=8 * 1024**3),
        set_per_process_memory_fraction=lambda *a: calls.append(a),
    )
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=cuda))
    monkeypatch.setattr(hardware, "shared_memory_gpu", lambda device: True)
    hardware.cap_shared_gpu_memory(types.SimpleNamespace(type="cuda", index=None), 2.0)
    (got,) = calls
    assert got == (2.0 / 8, 1) and len(got) == CONTRACT["memory_cap_arguments"]  # the fraction, and whose it is
