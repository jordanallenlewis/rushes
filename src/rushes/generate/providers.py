"""Provider contracts and registry for optional media generation."""

from __future__ import annotations

from abc import ABC, abstractmethod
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


@dataclass
class Generated:
    path: Path
    model: str | None = None
    id: str | None = None
    notices: list[str] = field(default_factory=list)
    version: str | None = None


class Refused(RuntimeError):
    """Nothing was asked of the provider, because this edit may not use it for that: a rule said no, no tool failed."""


class Provider(ABC):
    name: str
    kind: ProviderKind
    capabilities: frozenset[Capability]
    limits: Limits
    quality_rank: int = 0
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

    def version(self) -> str | None:
        """The installed engine's version, part of the cache key (None: the provider's model setting only)."""
        return None

    @abstractmethod
    def available(self, settings: dict[str, Any] | None = None) -> bool:
        """Cheap, side-effect-free availability check."""

    def installed(self, settings: dict[str, Any] | None = None) -> bool:
        """It is set up and can run on this computer, also when something is in its way at this moment."""
        return self.available(settings)

    def broke(self, settings: dict[str, Any] | None = None) -> bool:
        """It is set up, and is not asked now only because it did not answer a moment ago."""
        return False

    def unavailable_reason(self, settings: dict[str, Any] | None = None) -> str | None:
        """Why the provider cannot run here and how to fix it, for a provider that can say (None: unknown or fine)."""
        return None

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
