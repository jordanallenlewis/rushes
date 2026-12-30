"""The optional local scene provider (local:flux2-klein) and generate.image's local-only path, with no real model."""

from __future__ import annotations

import contextlib
import sys
import types
from importlib.machinery import ModuleSpec
from pathlib import Path

import pytest
from PIL import Image

from rushes.generate import image, image_ready, providers
from rushes.generate import scene as scene_module
from rushes.generate.providers import Capability, Generated, Limits, Provider, ProviderKind, Request
from rushes.generate.scene import MODEL, SceneProvider

from .picture_weights import checkpoint


def _fake_stack(monkeypatch, tmp_path, *, gpu_gb: float, pipeline: bool = True, cached: bool = True) -> list[dict]:
    calls: list[dict] = []

    class Pipe:
        """Says when it is loaded, used and freed, and with which of its parts."""

        def __init__(self, parts):
            self.parts = parts
            self.transformer = types.SimpleNamespace(to=lambda device: calls.append({"transformer": device}))

        @classmethod
        def from_pretrained(cls, model, **kwargs):
            assert (Path(model) / "model_index.json").samefile(folder / "model_index.json")
            parts = [p for p in ("text_encoder", "tokenizer", "transformer", "vae") if p not in kwargs]
            calls.append({"load": parts, "model": model, **{k: v for k, v in kwargs.items() if v is not None}})
            return cls(parts)

        def __del__(self):
            calls.append({"freed": self.parts})

        def encode_prompt(self, **kwargs):
            calls.append(kwargs)
            return f"meaning of {kwargs['prompt']}", "ids"

        def __call__(self, **kwargs):
            calls.append(kwargs)
            for step in range(kwargs["num_inference_steps"]):
                calls.append({"step": step})
                kwargs["callback_on_step_end"](self, step, 0, {})
            calls.append({"develop": True})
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
        empty_cache=lambda: calls.append({"card": "emptied"}),
        get_device_properties=lambda _i: types.SimpleNamespace(total_memory=gpu_gb * 1e9),
    )
    torch = types.SimpleNamespace(cuda=cuda, bfloat16="bf16", Generator=Generator, no_grad=contextlib.nullcontext)
    diffusers = types.SimpleNamespace(__version__="0.43", **({"Flux2KleinPipeline": Pipe} if pipeline else {}))
    folder = checkpoint(monkeypatch, tmp_path, "flux2-klein", hub=True)

    def find(repo, name, *, revision):
        assert repo == MODEL and revision == folder.name
        return str(folder / name) if cached else None

    hub = types.SimpleNamespace(try_to_load_from_cache=find)
    for name, module in (("torch", torch), ("diffusers", diffusers), ("transformers", types.SimpleNamespace())):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    # a real spec: coverage calls find_spec too and reads .origin
    monkeypatch.setattr("importlib.util.find_spec", lambda name: ModuleSpec(name, None))
    monkeypatch.setattr(scene_module, "mem_headroom_bytes", lambda: 12 * 1024**3)
    monkeypatch.setattr(scene_module, "total_ram_gb", lambda: 16.0)
    return calls


def test_scene_provider_says_what_to_install_when_the_extra_is_missing(monkeypatch):
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    provider = SceneProvider()
    assert not provider.available()
    assert "pip install 'rushes[generate-local]'" in provider.unavailable_reason()


def test_scene_provider_needs_a_gpu_with_room_for_the_model(monkeypatch, tmp_path):
    _fake_stack(monkeypatch, tmp_path, gpu_gb=8.0)
    reason = SceneProvider().unavailable_reason()
    assert reason is not None and "10 GB" in reason and "found 8.0 GB" in reason
    _fake_stack(monkeypatch, tmp_path, gpu_gb=0.0)
    assert "none found" in SceneProvider().unavailable_reason()


def test_scene_provider_never_downloads_weights_on_its_own(monkeypatch, tmp_path):
    _fake_stack(monkeypatch, tmp_path, gpu_gb=16.0, cached=False)
    reason = SceneProvider().unavailable_reason()
    assert reason == f"the reviewed {MODEL} files are missing or incomplete. Install them with rushes tools install best."


def test_scene_provider_names_an_old_diffusers(monkeypatch, tmp_path):
    _fake_stack(monkeypatch, tmp_path, gpu_gb=16.0, pipeline=False)
    assert "has no Flux2KleinPipeline" in SceneProvider().unavailable_reason()


def test_scene_provider_runs_the_distilled_model_offline(monkeypatch, tmp_path):
    calls = _fake_stack(monkeypatch, tmp_path, gpu_gb=16.0)
    provider = SceneProvider()
    assert provider.available() and provider.id == "local:flux2-klein"
    request = Request(Capability.IMAGE, "a bright kitchen", (1280, 720), tmp_path / "scene.png", seed=4)
    made = provider.generate(request)
    assert made.path.is_file() and made.model == MODEL
    assert made.version == "0.43"
    loads = [c for c in calls if "load" in c]
    common = {
        "model": loads[0]["model"],
        "dtype": "bf16",
        "device_map": "cuda",
        "local_files_only": True,
        "use_safetensors": True,
        "trust_remote_code": False,
    }
    assert loads == [{"load": ["text_encoder", "tokenizer"], **common}, {"load": ["transformer", "vae"], **common}]
    (run,) = (c for c in calls if "width" in c)
    assert run["prompt_embeds"] == "meaning of a bright kitchen"
    assert (run["width"], run["height"]) == (1280, 720)
    assert run["num_inference_steps"] == 4 and run["guidance_scale"] == 1.0 and run["generator"].seed == 4


def test_the_halves_of_the_model_are_never_in_memory_together(monkeypatch, tmp_path):
    calls = _fake_stack(monkeypatch, tmp_path, gpu_gb=16.0)
    for n in range(2):
        SceneProvider().generate(Request(Capability.IMAGE, "a kitchen", (640, 360), tmp_path / f"{n}.png", seed=n))
    story = []
    for c in calls:
        key = next(iter(c))
        if key in ("load", "freed"):
            story.append(f"{key} {c[key][0]}")
        elif key in ("transformer", "step", "develop", "card"):
            story.append(f"{key} {c[key]}")
    one = [
        "card emptied", "load text_encoder", "freed text_encoder", "card emptied",
        "load transformer", "step 0", "step 1", "step 2", "step 3",
        "transformer meta", "card emptied", "develop True", "freed transformer", "card emptied",
    ]  # fmt: skip
    assert story == one * 2  # and the second picture starts with empty hands


def test_a_failed_picture_is_freed_before_the_next(monkeypatch, tmp_path):
    calls = _fake_stack(monkeypatch, tmp_path, gpu_gb=16.0)
    monkeypatch.setattr(scene_module, "STEPS", "four")
    with pytest.raises(TypeError):
        SceneProvider().generate(Request(Capability.IMAGE, "a kitchen", (640, 360), tmp_path / "x.png"))
    monkeypatch.setattr(scene_module, "STEPS", 4)
    SceneProvider().generate(Request(Capability.IMAGE, "a kitchen", (640, 360), tmp_path / "y.png"))
    keys = [f"{k} {c[k][0]}" for c in calls for k in ("load", "freed") if k in c]
    assert keys == ["load text_encoder", "freed text_encoder", "load transformer", "freed transformer"] * 2


def test_too_little_system_memory_is_said_before_anything_is_loaded(monkeypatch, tmp_path):
    calls = _fake_stack(monkeypatch, tmp_path, gpu_gb=16.0)
    monkeypatch.setattr(scene_module, "mem_headroom_bytes", lambda: 2 * 1024**3)
    provider = SceneProvider()
    assert provider.unavailable_reason() == (
        "the scene model needs 3 GB of free system memory and 2.0 GB is free: close other programs"
    )
    with pytest.raises(RuntimeError, match="3 GB of free system memory"):
        provider.generate(Request(Capability.IMAGE, "a kitchen", (640, 360), tmp_path / "x.png"))
    monkeypatch.setattr(scene_module, "total_ram_gb", lambda: 4.0)
    assert "a machine with 8 GB of system memory and this one has 4.0 GB" in provider.unavailable_reason()
    assert calls == []
    monkeypatch.setattr(scene_module, "total_ram_gb", lambda: 15.5)  # as a machine with 16 GB
    monkeypatch.setattr(scene_module, "mem_headroom_bytes", lambda: 9 * 1024**3)
    assert provider.available()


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
def test_broken_scene_import_is_unavailable(monkeypatch, tmp_path, broken_module):
    _fake_stack(monkeypatch, tmp_path, gpu_gb=16)

    original = scene_module.importlib.import_module

    def broken(name):
        if name == broken_module:
            raise OSError("missing native library")
        return original(name)

    monkeypatch.setattr(scene_module.importlib, "import_module", broken)
    assert not SceneProvider().available()


def test_scene_cpu_policy_overrides_cached_gpu(monkeypatch, tmp_path):
    _fake_stack(monkeypatch, tmp_path, gpu_gb=16)
    provider = SceneProvider()
    assert provider.available({"accel": "auto"})
    assert not provider.available({"accel": "cpu"})
    with pytest.raises(RuntimeError, match="cpu"):
        provider.generate(Request(Capability.IMAGE, "street", (64, 36), tmp_path / "scene.png", settings={"accel": "cpu"}))


def test_scene_availability_tracks_new_weights(monkeypatch, tmp_path):
    _fake_stack(monkeypatch, tmp_path, gpu_gb=16, cached=False)
    provider = SceneProvider()
    assert not provider.available()
    _fake_stack(monkeypatch, tmp_path, gpu_gb=16)
    assert provider.available()
