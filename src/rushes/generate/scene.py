"""Optional local scene generator: FLUX.2 [klein] 4B (Apache-2.0 weights) through diffusers.

Pulled from upstream, never vendored: the ``generate-local`` extra installs diffusers, torch, transformers and
accelerate, and the weights come from the model's own Hugging Face repository, fetched once by the user with
``hf download``. Rushes never downloads them on its own (``local_files_only``): with no weights on disk the provider
is unavailable and says what to run. It needs a CUDA (or ROCm) GPU with about 10 GB; the pipeline keeps idle parts in
system memory (model CPU offload), so the peak is about 9 GB.
"""

from __future__ import annotations

import importlib
import importlib.util
import threading
from pathlib import Path
from typing import Any

from .providers import Capability, Generated, Limits, Provider, ProviderKind, Request

MODEL = "black-forest-labs/FLUX.2-klein-4B"
PIPELINE = "Flux2KleinPipeline"
MIN_GPU_GB = 10.0
STEPS = 4  # the distilled model's own step count
GUIDANCE = 1.0
INSTALL = "pip install 'rushes[generate-local]' (a CUDA or ROCm build of torch from pytorch.org)"

_LOCK = threading.Lock()
_PIPES: dict[str, Any] = {}


def _fetch_hint(model: str) -> str:
    return f"fetch the weights once with: hf download {model}"


def _weights_on_disk(model: str) -> bool:
    if Path(model).is_dir():
        return (Path(model) / "model_index.json").is_file()
    try:
        from huggingface_hub import try_to_load_from_cache  # noqa: PLC0415 - comes with diffusers
    except ImportError:
        return False
    return isinstance(try_to_load_from_cache(model, "model_index.json"), str)


def _gpu_gb() -> float:
    torch = importlib.import_module("torch")
    if not torch.cuda.is_available():
        return 0.0
    return max(torch.cuda.get_device_properties(i).total_memory for i in range(torch.cuda.device_count())) / 1e9


class SceneProvider(Provider):
    """``local:flux2-klein``: a bright, photographic staged scene from a text prompt (no reference image)."""

    name = "flux2-klein"
    kind = ProviderKind.LOCAL
    capabilities = frozenset({Capability.IMAGE})
    limits = Limits(max_size=(2048, 2048))
    quality_rank = 70  # ahead of the generic local:diffusers (40), which needs a model named in the profile

    def __init__(self) -> None:
        self._reasons: dict[tuple[str, str], str | None] = {}

    @staticmethod
    def _model(settings: dict[str, Any] | None) -> str:
        return str((settings or {}).get("model") or MODEL)

    def unavailable_reason(self, settings: dict[str, Any] | None = None) -> str | None:
        """Cache the runtime probe, but recheck weights that may be installed between runs."""
        model = self._model(settings)
        accel = str((settings or {}).get("accel") or "auto")
        if accel == "cpu":
            return "the scene model requires a GPU and hardware.accel is cpu"
        key = (model, accel)
        try:
            if key not in self._reasons:
                self._reasons[key] = self._runtime_reason()
            if reason := self._reasons[key]:
                return reason
            if not _weights_on_disk(model):
                return f"the {model} weights are not on this machine; {_fetch_hint(model)}"
        except Exception:  # noqa: BLE001 - optional native libraries and lazy imports can fail during discovery
            return f"the scene model runtime could not be loaded: {INSTALL}"
        return None

    @staticmethod
    def _runtime_reason() -> str | None:
        reason: str | None = None
        try:
            have = all(importlib.util.find_spec(name) is not None for name in ("diffusers", "torch", "transformers"))
        except (ImportError, ValueError):
            have = False
        if not have:
            reason = f"the scene model needs diffusers, torch and transformers: {INSTALL}"
        elif not hasattr(importlib.import_module("diffusers"), PIPELINE):
            reason = f"the installed diffusers has no {PIPELINE}: upgrade it ({INSTALL})"
        elif (gb := _gpu_gb()) < MIN_GPU_GB:
            reason = f"the scene model needs a CUDA or ROCm GPU with {MIN_GPU_GB:.0f} GB" + (
                f" (found {gb:.1f} GB)" if gb else " (none found)"
            )
        return reason

    def address(self, settings: dict[str, Any]) -> str:
        return ""  # it runs here, whatever else its table holds

    def available(self, settings: dict[str, Any] | None = None) -> bool:
        return self.unavailable_reason(settings) is None

    def _pipe(self, model: str) -> Any:
        with _LOCK:
            if model not in _PIPES:
                torch = importlib.import_module("torch")
                pipeline = getattr(importlib.import_module("diffusers"), PIPELINE)
                pipe = pipeline.from_pretrained(model, dtype=torch.bfloat16, local_files_only=True)
                pipe.enable_model_cpu_offload()
                _PIPES[model] = pipe
            return _PIPES[model]

    def generate(self, request: Request) -> Generated:
        if reason := self.unavailable_reason(request.settings):
            raise RuntimeError(reason)
        torch = importlib.import_module("torch")
        model = self._model(request.settings)
        pipe = self._pipe(model)
        # the model works in multiples of 16 px; generate.image fits the result to the requested size
        width, height = (max(256, round(side / 16) * 16) for side in request.size)
        seed = request.seed if request.seed is not None else 1
        image = pipe(
            prompt=request.prompt,
            width=width,
            height=height,
            num_inference_steps=STEPS,
            guidance_scale=GUIDANCE,
            generator=torch.Generator("cpu").manual_seed(seed),
        ).images[0]
        request.output.parent.mkdir(parents=True, exist_ok=True)
        image.save(request.output, format="PNG")
        version = getattr(importlib.import_module("diffusers"), "__version__", None)
        return Generated(request.output, model=model, version=version)
