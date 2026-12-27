"""Provider contracts and registry for optional media generation."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class Capability(StrEnum):
    image = "image"
    image_edit = "image-edit"
    image_transparent = "image-transparent"
    video_clip = "video-clip"
    music = "music"
    voice = "voice"
    sfx = "sfx"

    IMAGE = image
    IMAGE_EDIT = image_edit
    IMAGE_TRANSPARENT = image_transparent
    VIDEO_CLIP = video_clip
    MUSIC = music
    VOICE = voice
    SFX = sfx


class ProviderKind(StrEnum):
    LOCAL = "local"
    HTTP_API = "http-api"
    CLI = "cli"
    NONE = "none"


@dataclass(frozen=True)
class Limits:
    max_size: tuple[int, int] | None = None
    max_refs: int = 0
    transparency: bool = False


@dataclass
class Request:
    capability: Capability
    prompt: str
    size: tuple[int, int]
    output: Path
    negative: str | None = None
    seed: int | None = None
    refs: tuple[Path, ...] = ()
    settings: dict[str, Any] = field(default_factory=dict)
    # The wanted length in seconds: exact for sound capabilities; for video-clip, music and voice None means the
    # provider's default. Images ignore it.
    duration_s: float | None = None
    sample_rate: int | None = None  # sound capabilities
    # video-clip, music and voice: per-capability options such as a voice description ("voice") or a music style
    # caption ("style").
    options: dict[str, Any] = field(default_factory=dict)
    # Told how far the work is, ``{"share": 0..1 or None}``, by a provider that knows. It raises KeyboardInterrupt when
    # somebody stopped the work: a provider that works elsewhere then ends the work there too.
    progress: Callable[[dict[str, Any]], None] | None = None


# What a picture that came back may be. Pillow opens many more kinds, some by starting another program on the file.
PICTURES = ("PNG", "JPEG", "WEBP", "GIF", "BMP", "TIFF")


class StillWorking(KeyboardInterrupt):
    """Stopped, and the service did not say which job it was: it may go on with it."""


@dataclass
class Generated:
    path: Path
    model: str | None = None
    id: str | None = None
    notices: list[str] = field(default_factory=list)
    version: str | None = None


def configured_address(settings: dict[str, Any]) -> str:
    url = str(settings.get("url") or "").strip()
    if not url and settings.get("base_url_env"):
        url = os.environ.get(str(settings["base_url_env"]), "").strip()
    return url


class Provider(ABC):
    name: str
    kind: ProviderKind
    capabilities: frozenset[Capability]
    limits: Limits
    quality_rank: int = 0
    title: str = ""  # its name for a person, where that is not `name`
    follows_prompt: bool = True  # draws what the prompt describes (False: abstract art or a fixed pattern)
    output_licence: str | None = None  # the terms of what it makes, for provenance records (None: see the provider)

    @property
    def id(self) -> str:
        if self.kind == ProviderKind.NONE:
            return "none"
        prefix = "api" if self.kind == ProviderKind.HTTP_API else self.kind.value
        return f"{prefix}:{self.name}"

    def supports(self, capability: Capability) -> bool:
        return capability in self.capabilities

    def address(self, settings: dict[str, Any]) -> str:
        """The address ``generate`` will ask with these settings, "" for a provider that runs inside Rushes. What a person
        is told, what an agent may use and what the cache keeps apart all come from here: never from a second reading."""
        return configured_address(settings)

    def takes_seed(self, settings: dict[str, Any]) -> bool:
        """Whether a seed reaches what draws. Where it does not, no record says that one was used."""
        return True

    def version(self) -> str | None:
        """The installed engine's version, part of the cache key (None: the provider's model setting only)."""
        return None

    @abstractmethod
    def available(self, settings: dict[str, Any] | None = None) -> bool:
        """Cheap, side-effect-free availability check."""

    def unavailable_reason(self, settings: dict[str, Any] | None = None) -> str | None:
        """Why the provider cannot run here and how to fix it, for a provider that can say (None: unknown or fine)."""
        return None

    def model(self, settings: dict[str, Any], capability: Capability) -> str:
        """The model that will answer, as far as the settings say."""
        return str(settings.get("model") or "")

    def look(self, settings: dict[str, Any]) -> dict[str, Any]:
        """What a person is told before they ask for something: ``ready``, ``why`` not in plain words, and where they are
        known the ``name`` of the service and the ``capabilities`` it has right now. May ask the service, for seconds."""
        ready = self.available(settings)
        return {"ready": ready, "why": "" if ready else self.unavailable_reason(settings) or "It is not set up."}

    @abstractmethod
    def generate(self, request: Request) -> Generated:
        """Generate one asset, or raise; orchestration catches every provider failure."""


_REGISTRY: dict[str, Provider] = {}


def register(provider: Provider, *, replace: bool = False) -> Provider:
    if provider.id in _REGISTRY and not replace:
        raise ValueError(f"generation provider already registered: {provider.id}")
    _REGISTRY[provider.id] = provider
    return provider


def unregister(provider_id: str) -> None:
    _REGISTRY.pop(provider_id, None)


def get(provider_id: str) -> Provider | None:
    return _REGISTRY.get(provider_id)


def all_providers() -> list[Provider]:
    return list(_REGISTRY.values())
