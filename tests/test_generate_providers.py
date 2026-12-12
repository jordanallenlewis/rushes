from __future__ import annotations

import sys
import types

from PIL import Image

from rushes.generate.builtin import DiffusersProvider, ManifestCliProvider, _manifests
from rushes.generate.providers import Capability, Request


def test_declared_capabilities_are_unsupported_by_image_providers():
    provider = DiffusersProvider()
    assert provider.supports(Capability.IMAGE)
    for capability in Capability:
        if capability is not Capability.IMAGE:
            assert not provider.supports(capability)


def test_diffusers_availability_is_a_lazy_module_check(monkeypatch):
    seen = []
    monkeypatch.setattr("importlib.util.find_spec", lambda name: seen.append(name) or object())
    assert DiffusersProvider().available()
    assert seen == ["diffusers", "torch"]


def test_diffusers_uses_stub_pipeline_without_real_extra(monkeypatch, tmp_path):
    class Pipeline:
        device = None

        @classmethod
        def from_pretrained(cls, model):
            cls.model = model
            return cls()

        def to(self, device):
            self.device = device
            return self

        def __call__(self, **kwargs):
            assert kwargs["width"] == 64 and kwargs["height"] == 32
            return types.SimpleNamespace(images=[Image.new("RGB", (64, 32), "navy")])

    class Generator:
        def __init__(self, device):
            self.device = device

        def manual_seed(self, _seed):
            return self

    monkeypatch.setitem(sys.modules, "diffusers", types.SimpleNamespace(DiffusionPipeline=Pipeline))
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(Generator=Generator))
    output = tmp_path / "local.png"
    request = Request(
        Capability.IMAGE,
        "safe background",
        (64, 32),
        output,
        seed=3,
        settings={"model": "stub/model", "accel": "cpu"},
    )
    result = DiffusersProvider().generate(request)
    assert result.path == output and result.model == "stub/model"
    assert Image.open(output).size == (64, 32)


def test_cli_manifest_builds_headless_command_and_resizes_near_output(monkeypatch, tmp_path):
    manifest = next(item for item in _manifests() if item["name"] == "codex")
    provider = ManifestCliProvider(manifest)
    seen = {}

    def run(command, **kwargs):
        seen["command"] = command
        seen["kwargs"] = kwargs
        Image.new("RGB", (90, 90), "teal").save(tmp_path / "result.png")
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("shutil.which", lambda _name: "/usr/bin/tool")
    monkeypatch.setattr("subprocess.run", run)
    request = Request(
        Capability.IMAGE,
        "safe empty room",
        (100, 100),
        tmp_path / "result.png",
        settings={"timeout_s": 12},
    )
    assert provider.available()
    result = provider.generate(request)
    command = seen["command"]
    assert command[:3] == ["codex", "exec", "--skip-git-repo-check"]
    assert command[command.index("-C") + 1] == str(tmp_path.resolve())
    assert command[command.index("-s") + 1] == "workspace-write"
    assert command[command.index("-c") + 1] == "model_reasoning_effort=low"
    assert seen["kwargs"]["timeout"] == 12
    assert Image.open(result.path).size == (100, 100)
