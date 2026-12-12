"""Core image providers: deterministic, manifest CLI, generic HTTP and optional local diffusion."""

from __future__ import annotations

import base64
import importlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tomllib
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..hardware import detect, model_backend
from ..llm import is_loopback
from .providers import Capability, Generated, Limits, Provider, ProviderKind, Request, register

DATA = Path(__file__).resolve().parent.parent / "data" / "generate"
IMAGE = frozenset({Capability.IMAGE})


def _image_ok(path: Path, size: tuple[int, int], *, resize_near: bool = False) -> None:
    try:
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im:
            got = im.size
            if got[0] >= size[0] and got[1] >= size[1]:
                return
            ratios = got[0] / size[0], got[1] / size[1]
            if resize_near and min(ratios) >= 0.85:
                im.convert("RGB").resize(size, Image.Resampling.LANCZOS).save(path, format="PNG")
                return
    except (OSError, ValueError) as e:
        raise RuntimeError(f"output is not a decodable image: {e}") from e
    raise RuntimeError(f"output image is {got[0]}x{got[1]}, smaller than requested {size[0]}x{size[1]}")


def _colour(value: str, default: tuple[int, int, int]) -> tuple[int, int, int]:
    value = str(value).lstrip("#")
    try:
        return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)) if len(value) == 6 else default
    except ValueError:
        return default


class NoneProvider(Provider):
    name = "none"
    kind = ProviderKind.NONE
    capabilities = IMAGE
    limits = Limits()
    quality_rank = -1000

    def available(self, settings: dict[str, Any] | None = None) -> bool:
        return True

    def generate(self, request: Request) -> Generated:
        width, height = request.size
        rng = np.random.default_rng(request.seed if request.seed is not None else 0)
        colours = request.settings.get("accent_colours") or ["#172033", "#e7c85b"]
        a = np.asarray(_colour(colours[0], (23, 32, 51)), dtype=np.float32)
        b = np.asarray(_colour(colours[-1], (231, 200, 91)), dtype=np.float32)
        yy, xx = np.mgrid[0:height, 0:width]
        diagonal = np.clip((0.72 * xx / max(1, width - 1) + 0.28 * yy / max(1, height - 1)), 0, 1)[..., None]
        plate = a * (1 - diagonal) + b * diagonal
        noise = rng.normal(0, 5.0, (height, width, 1))
        vignette = 1.0 - 0.24 * ((xx / max(1, width - 1) - 0.5) ** 2 + (yy / max(1, height - 1) - 0.5) ** 2)
        plate = np.clip((plate + noise) * vignette[..., None], 0, 255).astype(np.uint8)
        request.output.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(plate, "RGB").save(request.output, format="PNG")
        return Generated(request.output, model="procedural-gradient-noise")


def _manifests() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in sorted(DATA.glob("*.toml")):
        doc = tomllib.loads(path.read_text())
        for item in doc.get("provider", []):
            out.append(dict(item))
    return out


class ManifestCliProvider(Provider):
    kind = ProviderKind.CLI
    capabilities = IMAGE
    limits = Limits()

    def __init__(self, manifest: dict[str, Any]):
        self.manifest = manifest
        self.name = str(manifest["name"])
        self.quality_rank = int(manifest.get("quality_rank", 50))

    def available(self, settings: dict[str, Any] | None = None) -> bool:
        command = list(self.manifest.get("command") or [])
        return bool(command and shutil.which(str(command[0])))

    def generate(self, request: Request) -> Generated:
        request.output.parent.mkdir(parents=True, exist_ok=True)
        model = str(request.settings.get("model") or self.manifest.get("model") or "")
        workdir = request.output.parent.resolve()
        values = {"workdir": str(workdir), "model": model, "output": str(request.output.resolve())}
        declared = str(self.manifest.get("output") or "{output}").format_map(values)
        provider_output = Path(declared)
        if not provider_output.is_absolute():
            provider_output = workdir / provider_output
        instruction = (
            f"{request.prompt}\n\nCreate one {request.size[0]}x{request.size[1]} image and save it exactly at "
            f"{provider_output}. Do not merely describe it."
        )
        values["prompt"] = instruction
        command = [str(part).format_map(values) for part in self.manifest["command"]]
        timeout = float(request.settings.get("timeout_s", 300))
        try:
            done = subprocess.run(command, cwd=workdir, capture_output=True, text=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise RuntimeError(f"command failed: {e}") from e
        if done.returncode:
            detail = (done.stderr or done.stdout).strip()[-500:]
            raise RuntimeError(f"command exited {done.returncode}" + (f": {detail}" if detail else ""))
        if not provider_output.is_file():
            raise RuntimeError(f"command completed without writing {provider_output.name}")
        _image_ok(provider_output, request.size, resize_near=True)
        if provider_output.resolve() != request.output.resolve():
            provider_output.replace(request.output)
        return Generated(request.output, model=model or None)


class OpenAICompatibleProvider(Provider):
    name = "openai-compatible"
    kind = ProviderKind.HTTP_API
    capabilities = IMAGE
    limits = Limits()
    quality_rank = 60

    @staticmethod
    def _env(settings: dict[str, Any], key: str) -> str:
        env_name = str(settings.get(key) or "")
        return os.environ.get(env_name, "") if env_name else ""

    def available(self, settings: dict[str, Any] | None = None) -> bool:
        settings = settings or {}
        return bool(self._env(settings, "base_url_env"))

    def generate(self, request: Request) -> Generated:
        base = self._env(request.settings, "base_url_env").rstrip("/")
        if not base:
            raise RuntimeError("base URL environment variable is unset")
        endpoint = f"{base}/images/generations" if base.endswith("/v1") else f"{base}/v1/images/generations"
        body: dict[str, Any] = {
            "prompt": request.prompt,
            "size": f"{request.size[0]}x{request.size[1]}",
            "response_format": "b64_json",
        }
        model = str(request.settings.get("model") or "")
        if model:
            body["model"] = model
        if request.seed is not None:
            body["seed"] = request.seed
        if request.negative:
            body["negative_prompt"] = request.negative
        headers = {"content-type": "application/json"}
        if key := self._env(request.settings, "api_key_env"):
            headers["authorization"] = f"Bearer {key}"
        req = urllib.request.Request(endpoint, data=json.dumps(body).encode(), headers=headers)
        try:
            opener = (
                urllib.request.build_opener(urllib.request.ProxyHandler({}))
                if is_loopback(base)
                else urllib.request.build_opener()
            )
            with opener.open(req, timeout=float(request.settings.get("timeout_s", 300))) as response:
                doc = json.loads(response.read())
            item = doc["data"][0]
            raw = base64.b64decode(item["b64_json"], validate=True)
            with Image.open(io.BytesIO(raw)) as im:
                im.load()
                request.output.parent.mkdir(parents=True, exist_ok=True)
                im.convert("RGB").save(request.output, format="PNG")
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"image API request failed: {e}") from e
        _image_ok(request.output, request.size)
        return Generated(request.output, model=model or item.get("model"), id=item.get("id"))


class DiffusersProvider(Provider):
    name = "diffusers"
    kind = ProviderKind.LOCAL
    capabilities = IMAGE
    limits = Limits()
    quality_rank = 40

    def available(self, settings: dict[str, Any] | None = None) -> bool:
        try:
            return importlib.util.find_spec("diffusers") is not None and importlib.util.find_spec("torch") is not None
        except (ImportError, ValueError):
            return False

    @staticmethod
    def _device(settings: dict[str, Any]) -> str:
        accel = str(settings.get("accel") or "auto")
        if accel != "auto":
            return "cuda" if model_backend(accel) == "rocm" else ("mps" if accel in ("mps", "metal") else model_backend(accel))
        caps = settings.get("caps") or detect(probe_encoders=False)
        if (caps.get("gpus") or {}).get("nvidia"):
            return "cuda"
        if (caps.get("gpus") or {}).get("amd"):
            return "cuda"
        if (caps.get("gpus") or {}).get("apple"):
            return "mps"
        return "cpu"

    def generate(self, request: Request) -> Generated:
        torch = importlib.import_module("torch")
        DiffusionPipeline = importlib.import_module("diffusers").DiffusionPipeline

        model = str(request.settings.get("model") or request.settings.get("local_model") or "")
        if not model:
            raise RuntimeError("generate.model or generate.local_model is required for local:diffusers")
        device = self._device(request.settings)
        pipe = DiffusionPipeline.from_pretrained(model)
        pipe = pipe.to(device)
        generator = torch.Generator(device=device).manual_seed(request.seed) if request.seed is not None else None
        kwargs = {"prompt": request.prompt, "width": request.size[0], "height": request.size[1], "generator": generator}
        if request.negative:
            kwargs["negative_prompt"] = request.negative
        image = pipe(**kwargs).images[0]
        request.output.parent.mkdir(parents=True, exist_ok=True)
        image.save(request.output, format="PNG")
        _image_ok(request.output, request.size)
        return Generated(request.output, model=model)


def install_builtin_providers() -> None:
    register(NoneProvider(), replace=True)
    register(DiffusersProvider(), replace=True)
    register(OpenAICompatibleProvider(), replace=True)
    for manifest in _manifests():
        register(ManifestCliProvider(manifest), replace=True)
