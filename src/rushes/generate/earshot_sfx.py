"""Optional ``local:earshot`` provider: sound effects rendered on the CPU from a request in plain words.

earshot (MIT, https://github.com/Leonxlnx/earshot) is not vendored and not on PyPI under its own name (the PyPI
project ``earshot`` is an unrelated library), so it is installed from its upstream repository at the pinned commit in
the ``earshot`` dependency group (docs/generate.md). It is imported only when a sound is made.
"""

from __future__ import annotations

import importlib.metadata
from pathlib import Path
from typing import Any

from .providers import Capability, Generated, Limits, Provider, ProviderKind, Request

UPSTREAM = "github.com/Leonxlnx/earshot"
INSTALL = 'uv sync --group earshot  (or: pip install "earshot @ git+https://github.com/Leonxlnx/earshot@v1.0.0")'
AXES = ("bright", "hard", "ring", "size", "space", "width", "energy", "motion")
# sound.sfx_character -> earshot's shared axes (each -1..1); a provider table's `axes` overrides single values.
CHARACTERS: dict[str, dict[str, float]] = {
    "neutral": {},
    "calm": {"bright": -0.3, "hard": -0.4, "energy": -0.3},
    "crisp": {"bright": 0.4, "hard": 0.3},
    "retro": {"bright": -0.2, "width": -0.6, "space": -0.2, "hard": 0.2},
}


def _distribution() -> importlib.metadata.Distribution | None:
    """earshot's installed distribution, only when it is this earshot (its metadata names the upstream repository)."""
    try:
        dist = importlib.metadata.distribution("earshot")
    except importlib.metadata.PackageNotFoundError:
        return None
    urls = " ".join(dist.metadata.get_all("Project-URL") or []) + " " + str(dist.metadata.get("Home-page") or "")
    return dist if UPSTREAM.lower() in urls.lower() else None


def axes_for(settings: dict[str, Any]) -> dict[str, float]:
    """The axis offsets for a request: the character preset, then the provider table's ``axes``, clamped to -1..1."""
    out = dict(CHARACTERS.get(str(settings.get("character") or "neutral"), {}))
    extra = settings.get("axes")
    if isinstance(extra, dict):
        out.update({str(k): float(v) for k, v in extra.items() if str(k) in AXES})
    return {k: max(-1.0, min(1.0, float(v))) for k, v in out.items() if k in AXES}


class EarshotProvider(Provider):
    name = "earshot"
    kind = ProviderKind.LOCAL
    capabilities = frozenset({Capability.SFX})
    limits = Limits()
    quality_rank = 50
    output_licence = "earshot output: free for any use, no credit required (earshot is MIT)"

    def available(self, settings: dict[str, Any] | None = None) -> bool:
        return _distribution() is not None

    def version(self) -> str | None:
        dist = _distribution()
        return dist.version if dist is not None else None

    def generate(self, request: Request) -> Generated:
        if request.duration_s is None or request.duration_s <= 0:
            raise ValueError("a sound effect needs a positive duration_s")
        try:
            from earshot.make import make
        except ImportError as e:
            raise RuntimeError(f"earshot is not installed: {INSTALL}") from e
        settings = request.settings
        options: dict[str, Any] = dict(axes_for(settings))
        if settings.get("theme"):
            options["theme"] = settings["theme"]
        request.output.parent.mkdir(parents=True, exist_ok=True)
        result = make(  # request.output is a scratch file; rushes.generate.sound() fits it to the length and caches it
            request.prompt,
            str(request.output),
            seed=int(request.seed or 0),
            dur=float(request.duration_s),
            sr=int(request.sample_rate or 48000),
            mono=True,
            **options,
        )
        files = [Path(f) for f in result.get("files") or []]
        if not files or not files[0].is_file():
            raise RuntimeError("earshot wrote no file")
        notices = []
        if result.get("not_in_sound"):
            notices.append(f"earshot: {result.get('sound')} does not contain {', '.join(map(str, result['not_in_sound']))}")
        return Generated(
            files[0], model=f"earshot {self.version() or 'unknown'}", id=str(result.get("sound") or ""), notices=notices
        )
