"""Optional local scene generator: FLUX.2 [klein] 4B (Apache-2.0 weights) through diffusers.

Pulled from upstream, never vendored: the ``generate-local`` extra installs diffusers, torch, transformers and
accelerate, and the weights come from the model's own Hugging Face repository, fetched once by the user with
``hf download``. Rushes never downloads them on its own (``local_files_only``): with no weights on disk the provider
is unavailable and says what to run.

It needs a CUDA (or ROCm) GPU with 10 GB and little system memory: the weights are 15 GB, but they go from the files
straight to the card, and never all at once. First the part that reads the prompt, then, once that is forgotten, the part
that paints, and last only the small one that develops the picture.

Invariants:
- The part that reads is gone before the part that paints is loaded. Test:
  tests/test_generate_scene.py::test_the_halves_of_the_model_are_never_in_memory_together
- A machine without the memory is told so before the download and before a run. Test:
  tests/test_generate_scene.py::test_too_little_system_memory_is_said_before_anything_is_loaded
"""

from __future__ import annotations

import gc
import importlib
import importlib.util
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..hardware import mem_headroom_bytes, total_ram_gb
from .providers import Capability, Generated, Limits, Provider, ProviderKind, Request

MODEL = "black-forest-labs/FLUX.2-klein-4B"
PIPELINE = "Flux2KleinPipeline"
MIN_GPU_GB = 10.0
MIN_RAM_GB = 8.0  # of system memory in the machine
SHORT_NOW = "is free: close other programs"  # it has the memory, but not at this moment
FREE_GB = 3.0  # of it free for one picture; its own peak is 1.5 GB
STEPS = 4  # the distilled model's own step count
GUIDANCE = 1.0
INSTALL = "pip install 'rushes[generate-local]' (a CUDA or ROCm build of torch from pytorch.org)"

_LOCK = threading.Lock()
READS = ("text_encoder", "tokenizer")
PAINTS = ("transformer", "vae")


def _forget(torch: Any) -> None:
    gc.collect()
    torch.cuda.empty_cache()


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


def ram_reason() -> str | None:
    """Why this machine has too little system memory for the model, ever; None when it has enough."""
    have = total_ram_gb()
    if have > MIN_RAM_GB - 0.8:  # a machine sold with 8 GB shows a little less
        return None
    return f"the scene model needs a machine with {MIN_RAM_GB:.0f} GB of system memory and this one has {have:.1f} GB"


def memory_reason() -> str | None:
    """Why a picture cannot be made in the system memory of this machine, or in what is free now; None when it can."""
    if short := ram_reason():
        return short
    free = mem_headroom_bytes() / 1024**3
    if free >= FREE_GB:
        return None
    return f"the scene model needs {FREE_GB:.0f} GB of free system memory and {free:.1f} GB {SHORT_NOW}"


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

    def installed(self, settings: dict[str, Any] | None = None) -> bool:
        return self._reason(settings, ram_reason) is None

    def unavailable_reason(self, settings: dict[str, Any] | None = None) -> str | None:
        return self._reason(settings, memory_reason)

    def _reason(self, settings: dict[str, Any] | None, memory: Callable[[], str | None]) -> str | None:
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
            if short := memory():
                return short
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

    def available(self, settings: dict[str, Any] | None = None) -> bool:
        return self.unavailable_reason(settings) is None

    @staticmethod
    def _part(model: str, *without: str) -> Any:
        """The pipeline without some of its parts, its weights read from the files straight into the card's memory."""
        os.environ.setdefault("USE_HUB_KERNELS", "NO")  # transformers would fetch code from the Hub for the card
        torch = importlib.import_module("torch")
        pipeline = getattr(importlib.import_module("diffusers"), PIPELINE)
        parts = dict.fromkeys(without)
        _forget(torch)  # what an earlier part or picture left
        return pipeline.from_pretrained(model, dtype=torch.bfloat16, device_map="cuda", local_files_only=True, **parts)

    @classmethod
    def _words(cls, model: str, prompt: str) -> Any:
        """What the prompt means to the part that paints. The reading part is gone from memory when this returns."""
        torch = importlib.import_module("torch")
        with torch.no_grad():
            return cls._part(model, *PAINTS).encode_prompt(prompt=prompt, device="cuda")[0]

    @classmethod
    def _paint(cls, model: str, prompt: str, size: tuple[int, int], seed: int) -> Any:
        """One picture. The part that reads and the part that paints are never in memory together."""
        torch = importlib.import_module("torch")

        def painted(pipe: Any, step: int, _time: Any, kept: dict[str, Any]) -> dict[str, Any]:
            if step == STEPS - 1:  # only the small part that develops the picture is still needed
                pipe.transformer.to("meta")
                _forget(torch)
            return kept

        try:
            words = cls._words(model, prompt)
            made = cls._part(model, *READS)(
                prompt_embeds=words,
                width=size[0],
                height=size[1],
                num_inference_steps=STEPS,
                guidance_scale=GUIDANCE,
                generator=torch.Generator("cpu").manual_seed(seed),
                callback_on_step_end=painted,
            )
            return made.images[0]
        finally:
            _forget(torch)

    def generate(self, request: Request) -> Generated:
        if reason := self.unavailable_reason(request.settings):
            raise RuntimeError(reason)
        model = self._model(request.settings)
        # the model works in multiples of 16 px; generate.image fits the result to the requested size
        width, height = (max(256, round(side / 16) * 16) for side in request.size)
        seed = request.seed if request.seed is not None else 1
        with _LOCK:
            image = self._paint(model, request.prompt, (width, height), seed)
        request.output.parent.mkdir(parents=True, exist_ok=True)
        image.save(request.output, format="PNG")
        version = getattr(importlib.import_module("diffusers"), "__version__", None)
        return Generated(request.output, model=model, version=version)
