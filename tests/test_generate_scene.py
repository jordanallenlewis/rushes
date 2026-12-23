"""The optional local scene provider (local:flux2-klein) and generate.image's local-only path, with no real model."""

from __future__ import annotations

import sys
import types
from importlib.machinery import ModuleSpec

import pytest
from PIL import Image

from rushes.generate import image, image_ready, providers
from rushes.generate import scene as scene_module
from rushes.generate.providers import Capability, Generated, Limits, Provider, ProviderKind, Request
from rushes.generate.scene import MODEL, SceneProvider


def _fake_stack(monkeypatch, *, gpu_gb: float, pipeline: bool = True, cached: bool = True) -> list[dict]:
    calls: list[dict] = []

    class Pipe:
        @classmethod
        def from_pretrained(cls, model, **kwargs):
            calls.append({"load": model, **kwargs})
            return cls()

        def enable_model_cpu_offload(self):
            calls.append({"offload": True})

        def __call__(self, **kwargs):
            calls.append(kwargs)
            return types.SimpleNamespace(images=[Image.new("RGB", (kwargs["width"], kwargs["height"]), "orange")])

    class Generator:
        def __init__(self, device):
            self.device = device

        def manual_seed(self, seed):
            self.seed = seed
            return self

    cuda = types.SimpleNamespace(
        is_available=lambda: gpu_gb > 0,
        device_count=lambda: 1,
        get_device_properties=lambda _i: types.SimpleNamespace(total_memory=gpu_gb * 1e9),
    )
    torch = types.SimpleNamespace(cuda=cuda, bfloat16="bf16", Generator=Generator)
    diffusers = types.SimpleNamespace(__version__="0.43", **({"Flux2KleinPipeline": Pipe} if pipeline else {}))
    hub = types.SimpleNamespace(try_to_load_from_cache=lambda repo, name: "/cache/model_index.json" if cached else None)
    for name, module in (("torch", torch), ("diffusers", diffusers), ("transformers", types.SimpleNamespace())):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    # a real spec: coverage calls find_spec too and reads .origin
    monkeypatch.setattr("importlib.util.find_spec", lambda name: ModuleSpec(name, None))
    monkeypatch.setattr(scene_module, "_PIPES", {})
    return calls


def test_scene_provider_says_what_to_install_when_the_extra_is_missing(monkeypatch):
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    provider = SceneProvider()
    assert not provider.available()
    assert "pip install 'rushes[generate-local]'" in provider.unavailable_reason()


def test_scene_provider_needs_a_gpu_with_room_for_the_model(monkeypatch):
    _fake_stack(monkeypatch, gpu_gb=8.0)
    reason = SceneProvider().unavailable_reason()
    assert reason is not None and "10 GB" in reason and "found 8.0 GB" in reason
    _fake_stack(monkeypatch, gpu_gb=0.0)
    assert "none found" in SceneProvider().unavailable_reason()


def test_scene_provider_never_downloads_weights_on_its_own(monkeypatch):
    _fake_stack(monkeypatch, gpu_gb=16.0, cached=False)
    reason = SceneProvider().unavailable_reason()
    assert reason == f"the {MODEL} weights are not on this machine; fetch the weights once with: hf download {MODEL}"


def test_scene_provider_names_an_old_diffusers(monkeypatch):
    _fake_stack(monkeypatch, gpu_gb=16.0, pipeline=False)
    assert "has no Flux2KleinPipeline" in SceneProvider().unavailable_reason()


def test_scene_provider_runs_the_distilled_model_offline(monkeypatch, tmp_path):
    calls = _fake_stack(monkeypatch, gpu_gb=16.0)
    provider = SceneProvider()
    assert provider.available() and provider.id == "local:flux2-klein"
    request = Request(Capability.IMAGE, "a bright kitchen", (1280, 720), tmp_path / "scene.png", seed=4)
    made = provider.generate(request)
    assert made.path.is_file() and made.model == MODEL
    assert made.version == "0.43"
    load, offload, run = calls
    assert load == {"load": MODEL, "torch_dtype": "bf16", "local_files_only": True}
    assert offload == {"offload": True}
    assert (run["width"], run["height"]) == (1280, 720)
    assert run["num_inference_steps"] == 4 and run["guidance_scale"] == 1.0 and run["generator"].seed == 4


class _Fixed(Provider):
    """A fake scene generator: a fixed colour, no model."""

    kind = ProviderKind.LOCAL
    capabilities = frozenset({Capability.IMAGE})
    limits = Limits()
    quality_rank = 10_000

    def __init__(self, name: str, kind: ProviderKind = ProviderKind.LOCAL) -> None:
        self.name, self.kind = name, kind

    def available(self, settings=None) -> bool:
        return True

    def generate(self, request: Request) -> Generated:
        request.output.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", request.size, "yellow").save(request.output)
        return Generated(request.output, model="fixed")


def test_local_only_tries_local_providers_while_generation_is_off(tmp_path):
    local, hosted = _Fixed("fixed-scene"), _Fixed("fixed-hosted", ProviderKind.HTTP_API)
    providers.register(local, replace=True)
    providers.register(hosted, replace=True)
    try:
        off = {"generate": {"enabled": False, "provider": "auto", "preference": ["api:fixed-hosted"]}}
        assert image("a sunny street", (64, 36), ctx=off, cache_dir=tmp_path).provider == "none"
        made = image("a sunny street", (64, 36), ctx=off, cache_dir=tmp_path, local_only=True)
        assert made.provider == "local:fixed-scene"  # never the hosted one the preference names
        opted_out = {"generate": {"enabled": False, "provider": "none"}}
        assert image("a sunny street", (64, 36), ctx=opted_out, cache_dir=tmp_path, local_only=True).provider == "none"
    finally:
        providers.unregister(local.id)
        providers.unregister(hosted.id)


def test_an_unavailable_local_provider_says_why(monkeypatch, tmp_path):
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    monkeypatch.setattr(providers.get("local:flux2-klein"), "_reasons", {})
    made = image("a sunny street", (64, 36), ctx={"generate": {"enabled": False}}, cache_dir=tmp_path, local_only=True)
    assert made.provider == "none"
    assert any(note.startswith("local:flux2-klein unavailable: ") for note in made.notices)


def test_prompted_requests_skip_providers_that_ignore_the_prompt(tmp_path):
    shader = _Fixed("fixed-shader")
    shader.follows_prompt = False
    providers.register(shader, replace=True)
    try:
        off = {"generate": {"enabled": False}}
        assert image("a street", (64, 36), ctx=off, cache_dir=tmp_path, local_only=True).provider == "local:fixed-shader"
        made = image("a street", (64, 36), ctx=off, cache_dir=tmp_path, local_only=True, prompted=True)
        assert made.provider == "none"
        assert image_ready(off, local_only=True, prompted=True)[0] is None
    finally:
        providers.unregister(shader.id)


def test_image_ready_names_the_provider_or_says_why_not(monkeypatch):
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    monkeypatch.setattr(providers.get("local:flux2-klein"), "_reasons", {})
    off = {"generate": {"enabled": False}}
    ready, why = image_ready(off, local_only=True, prompted=True)
    assert ready is None and any(line.startswith("local:flux2-klein: the scene model needs") for line in why)
    assert image_ready(off) == (None, ["generate.enabled is false"])
    local = _Fixed("fixed-scene")
    providers.register(local, replace=True)
    try:
        assert image_ready(off, local_only=True, prompted=True)[0] == "local:fixed-scene"
    finally:
        providers.unregister(local.id)


@pytest.mark.parametrize("enabled", [False, True])
def test_local_only_skips_remote_wangp(monkeypatch, tmp_path, enabled):
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    provider = providers.get("local:wangp")
    calls = []
    monkeypatch.setattr(provider, "generate", lambda request: calls.append(request))
    monkeypatch.setenv("TEST_SCENE_URL", "https://example.invalid")
    ctx = {
        "generate": {"enabled": enabled, "provider": provider.id, "providers": {provider.id: {"base_url_env": "TEST_SCENE_URL"}}},
        "hardware.accel": "cpu",
    }
    ready = image_ready(ctx, local_only=True, prompted=True)[0]
    image("a street", (64, 36), ctx=ctx, cache_dir=tmp_path, local_only=True, prompted=True)
    assert not calls and ready is None
    monkeypatch.setenv("TEST_SCENE_URL", "http://127.0.0.1:9000")
    assert image_ready(ctx, local_only=True, prompted=True)[0] == provider.id


@pytest.mark.parametrize("broken_module", ["diffusers", "torch"])
def test_broken_scene_import_is_unavailable(monkeypatch, broken_module):
    _fake_stack(monkeypatch, gpu_gb=16)

    original = scene_module.importlib.import_module

    def broken(name):
        if name == broken_module:
            raise OSError("missing native library")
        return original(name)

    monkeypatch.setattr(scene_module.importlib, "import_module", broken)
    assert not SceneProvider().available()


def test_scene_cpu_policy_overrides_cached_gpu(monkeypatch, tmp_path):
    _fake_stack(monkeypatch, gpu_gb=16)
    provider = SceneProvider()
    assert provider.available({"accel": "auto"})
    assert not provider.available({"accel": "cpu"})
    with pytest.raises(RuntimeError, match="cpu"):
        provider.generate(Request(Capability.IMAGE, "street", (64, 36), tmp_path / "scene.png", settings={"accel": "cpu"}))


def test_scene_availability_tracks_new_weights(monkeypatch):
    _fake_stack(monkeypatch, gpu_gb=16, cached=False)
    provider = SceneProvider()
    assert not provider.available()
    _fake_stack(monkeypatch, gpu_gb=16)
    assert provider.available()
