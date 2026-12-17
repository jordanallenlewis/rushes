"""Vendor-neutral media generation: images (``image``) and sound effects (``sound``)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import soundfile as sf
from PIL import Image, ImageOps, PngImagePlugin

from ..cache import atomic_write
from ..decision_id import decision_key
from ..util import user_cache_dir
from .builtin import install_builtin_providers
from .providers import (
    Capability,
    Generated,
    Limits,
    Provider,
    ProviderKind,
    Request,
    all_providers,
    get,
    register,
    unregister,
)

SAFETY_CLAUSE = (
    "Safety and composition: depict no real person and no identifiable person's face. "
    "Do not include text, signatures, watermarks, or logos."
)
_DECISION_LOCK = threading.Lock()


@dataclass
class GenResult:
    path: Path | None
    provider: str
    model: str | None
    cached: bool
    notices: list[str]
    prompt: str
    seed: int | None


def plate_prompt(
    topic: str,
    mood: str = "cinematic",
    palette: str | Iterable[str] = "",
    known_names: Iterable[str] = (),
) -> str:
    """Build a thumbnail background prompt, deliberately without people, lettering or marks."""
    topic = _replace_known_names(str(topic), known_names)
    colours = ", ".join(str(x) for x in palette) if not isinstance(palette, str) else palette
    palette_note = f" Palette: {colours}." if colours.strip() else ""
    return (
        f"Cinematic background plate about {topic}. Mood: {mood}.{palette_note} "
        "Environment and abstract visual storytelling only; no people, faces, characters, text, lettering, or logos. "
        "Strong depth and one controlled bright area that can be composed away from a later subject cutout."
    )


def _settings(ctx: Any) -> dict[str, Any]:
    if ctx is None:
        return {}
    if isinstance(ctx, dict):
        section = ctx.get("generate")
        if isinstance(section, dict):
            out = dict(section)
        else:
            out = {k.removeprefix("generate."): v for k, v in ctx.items() if str(k).startswith("generate.")}
        if "hardware.accel" in ctx:
            out["accel"] = ctx["hardware.accel"]
        return _nested_provider_settings(out)
    profile = getattr(ctx, "profile", ctx)
    if hasattr(profile, "section"):
        out = dict(profile.section("generate"))
    elif hasattr(profile, "get"):
        keys = ("enabled", "provider", "preference", "send_frames", "timeout_s", "max_per_run", "providers")
        out = {k: profile.get(f"generate.{k}") for k in keys if profile.get(f"generate.{k}") is not None}
    else:
        out = {}
    getter = getattr(ctx, "p", None)
    if callable(getter):
        out["accel"] = getter("hardware.accel", "auto")
        with_caps = getattr(ctx, "_caps", None)
        if with_caps is not None:
            out["caps"] = with_caps
    return _nested_provider_settings(out)


def profile_settings(ctx: Any) -> dict[str, Any]:
    """The ``[generate]`` settings of a pipeline context, profile or flat dict (provider tables nested by id)."""
    return _settings(ctx)


def _nested_provider_settings(settings: dict[str, Any]) -> dict[str, Any]:
    out = dict(settings)
    providers = dict(out.get("providers") or {}) if isinstance(out.get("providers"), dict) else {}
    for key in list(out):
        if not key.startswith("providers."):
            continue
        remainder = key.removeprefix("providers.")
        if "." not in remainder:
            continue
        provider_id, field = remainder.rsplit(".", 1)
        providers.setdefault(provider_id, {})[field] = out.pop(key)
    out["providers"] = providers
    return out


def _accents(ctx: Any) -> list[str]:
    values: list[str] = []
    getter = getattr(ctx, "p", None)
    if callable(getter):
        for key in ("brand_values.accent_color", "cards.accent", "brand_values.outline_color"):
            value = getter(key, "")
            if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
                values.append(value)
    elif isinstance(ctx, dict):
        for key in ("brand_values.accent_color", "cards.accent", "brand_values.outline_color"):
            value = ctx.get(key)
            if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
                values.append(value)
    return list(dict.fromkeys(values)) or ["#172033", "#e7c85b"]


def _cache_root(ctx: Any, cache_dir: Path | str | None) -> Path:
    if cache_dir is not None:
        return Path(cache_dir)
    if ctx is not None:
        work = getattr(ctx, "work", None)
        if work is not None:
            return Path(work) / "generate"
        outdir = getattr(ctx, "outdir", None)
        if outdir is not None:
            return Path(outdir) / "work" / "generate"
    return user_cache_dir() / "generate"


def _hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as source:
        while block := source.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def _known_name_patterns(known_names: Iterable[str]) -> list[tuple[str, re.Pattern[str]]]:
    patterns = []
    for value in known_names:
        name = " ".join(str(value).split())
        if name:
            patterns.append((name, re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.I)))
    return patterns


def _replace_known_names(text: str, known_names: Iterable[str]) -> str:
    for _name, pattern in _known_name_patterns(known_names):
        text = pattern.sub("a person", text)
    return text


def _safe_prompt(prompt: str, known_names: Iterable[str] = ()) -> str:
    known_names = tuple(known_names)
    prompt = " ".join(str(prompt).split())
    if not prompt:
        raise ValueError("generation prompt must not be empty")
    for name, pattern in _known_name_patterns(known_names):
        likeness = re.compile(
            rf"\b(?:portrait|photo|photograph|image|face)\s+of\s+(?:Dr\.?|Mr\.?|Ms\.?|Mrs\.?)?\s*{pattern.pattern}",
            re.I,
        )
        if likeness.search(prompt):
            raise ValueError(f"generation prompts may not request a known person's likeness ({name!r})")
    return f"{SAFETY_CLAUSE}\n\n{_replace_known_names(prompt, known_names)}"


def _normalise_preference(values: Any) -> list[str]:
    if isinstance(values, str):
        values = [values]
    return [str(v) for v in (values or []) if str(v)]


def _provider_order(settings: dict[str, Any]) -> list[Provider]:
    fallback = get("none")
    assert fallback is not None
    if not settings.get("enabled", False):
        return [fallback]
    chosen = str(settings.get("provider") or "auto")
    if chosen == "none":
        return [fallback]
    if chosen != "auto":
        pinned = get(chosen)
        return [pinned, fallback] if pinned and pinned is not fallback else [fallback]
    listed = _normalise_preference(settings.get("preference"))
    result: list[Provider] = []
    for provider_id in listed:
        provider = get(provider_id)
        if provider is not None and provider not in result:
            result.append(provider)
    local = sorted(
        (p for p in all_providers() if p.kind == ProviderKind.LOCAL and p not in result),
        key=lambda p: (-p.quality_rank, p.id),
    )
    result.extend(local)
    result.append(fallback)
    return result


def _provider_settings(settings: dict[str, Any], provider: Provider) -> dict[str, Any]:
    shared = {key: value for key, value in settings.items() if key != "providers"}
    configured = (settings.get("providers") or {}).get(provider.id, {})
    if isinstance(configured, dict):
        shared.update(configured)
    return shared


def _public_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Settings that affect bytes and are safe for cache metadata (never environment values or caps)."""
    keep = (
        "model",
        "timeout_s",
        "send_frames",
        "accel",
        "base_url_env",
        "api_key_env",
        "sizes",
        "fields",
        "accent_colours",
        "style",
    )
    return {k: settings[k] for k in keep if k in settings}


def _key(
    provider: Provider,
    prompt: str,
    negative: str | None,
    size: tuple[int, int],
    seed: int | None,
    refs: tuple[Path, ...],
    settings: dict[str, Any],
) -> str:
    blob = {
        "provider": provider.id,
        "model": settings.get("model"),
        "prompt": prompt,
        "negative": negative,
        "size": list(size),
        "seed": seed,
        "refs": [_hash_file(path) for path in refs],
        "settings": _public_settings(settings),
    }
    return hashlib.sha256(json.dumps(blob, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _metadata_path(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".json")


def _write_metadata(path: Path, data: dict[str, Any]) -> list[str]:
    notices: list[str] = []
    text = json.dumps(data, sort_keys=True, separators=(",", ":"))
    try:
        with Image.open(path) as image:
            image.load()
            pnginfo = PngImagePlugin.PngInfo()
            for key, value in image.info.items():
                if isinstance(key, str) and isinstance(value, str):
                    pnginfo.add_text(key, value)
            pnginfo.add_text("rushes.generate", text)
            with atomic_write(path) as temp:
                image.save(temp, format="PNG", pnginfo=pnginfo)
    except Exception as e:  # noqa: BLE001 - metadata failure is a result notice, never a generation failure
        notices.append(f"could not embed generation metadata in {path.name}: {e}")
    try:
        with atomic_write(_metadata_path(path)) as temp:
            temp.write_text(json.dumps(data, indent=2) + "\n")
    except Exception as e:  # noqa: BLE001 - metadata failure is a result notice, never a generation failure
        notices.append(f"could not write generation metadata sidecar for {path.name}: {e}")
    return notices


def _normalise_image(source: Path, output: Path, size: tuple[int, int]) -> tuple[tuple[int, int], bool]:
    try:
        with Image.open(source) as image:
            image.load()
            native = image.size
            normalised = ImageOps.fit(image.convert("RGB"), size, method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
            output.parent.mkdir(parents=True, exist_ok=True)
            with atomic_write(output) as temp:
                normalised.save(temp, format="PNG")
    except (OSError, ValueError) as e:
        raise RuntimeError(f"output is not a decodable image: {e}") from e
    return native, native != size


def _relative_asset(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def _record_decision(ctx: Any, metadata: dict[str, Any]) -> None:
    if ctx is None:
        return
    decision = {
        "id": decision_key("generated", [metadata["provider"], metadata["cache_key"]]),
        "generated": True,
        "capability": metadata.get("capability", "image"),
        **{k: metadata.get(k) for k in ("provider", "model", "prompt", "seed", "asset", "generation_id")},
        **{k: metadata[k] for k in ("version", "length_s") if k in metadata},
    }
    shared = getattr(ctx, "_shared", None)
    if isinstance(shared, dict):
        items = shared.setdefault("generate_decisions", [])
        items[:] = [item for item in items if not isinstance(item, dict) or item.get("id") != decision["id"]]
        items.append(decision)
    work = getattr(ctx, "work", None)
    if work is None:
        return
    path = Path(work) / "decisions.json"
    with _DECISION_LOCK:
        current: dict[str, Any] = {"schema": "rushes.decisions/1", "decisions": []}
        try:
            loaded = json.loads(path.read_text())
            if isinstance(loaded, dict) and isinstance(loaded.get("decisions"), list):
                current = loaded
        except (OSError, ValueError):
            pass
        current["decisions"] = [
            item for item in current["decisions"] if not isinstance(item, dict) or item.get("id") != decision["id"]
        ] + [decision]
        with atomic_write(path) as temp:
            temp.write_text(json.dumps(current, indent=2) + "\n")


def _cached(path: Path, prompt: str, seed: int | None, notices: list[str], ctx: Any) -> GenResult | None:
    meta_path = _metadata_path(path)
    if not path.is_file() or not meta_path.is_file():
        return None
    try:
        metadata = json.loads(meta_path.read_text())
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            if list(image.size) != metadata.get("size"):
                return None
    except (OSError, ValueError):
        return None
    _record_decision(ctx, metadata)
    return GenResult(path, str(metadata["provider"]), metadata.get("model"), True, notices, prompt, seed)


def image(
    prompt: str,
    size: tuple[int, int],
    *,
    ctx: Any = None,
    negative: str | None = None,
    seed: int | None = None,
    refs: Iterable[Path | str] = (),
    cache_dir: Path | str | None = None,
    known_names: Iterable[str] = (),
) -> GenResult:
    """Generate an image, trying configured providers in order and always ending at the deterministic plate."""
    known_names = tuple(known_names)
    try:
        width, height = int(size[0]), int(size[1])
    except (TypeError, ValueError, IndexError) as e:
        raise ValueError("image size must be a (width, height) pair") from e
    if width < 1 or height < 1:
        raise ValueError("image width and height must be positive")
    requested_refs = tuple(Path(path) for path in refs)
    missing = [str(path) for path in requested_refs if not path.is_file()]
    if missing:
        raise ValueError(f"generation reference does not exist: {missing[0]}")
    settings = _settings(ctx)
    settings["accent_colours"] = _accents(ctx)
    notices: list[str] = []
    try:
        safe_prompt = _safe_prompt(prompt, known_names)
        blocked = False
    except ValueError as e:
        safe_prompt = f"{SAFETY_CLAUSE}\n\n{_replace_known_names(' '.join(str(prompt).split()), known_names)}"
        notices.append(f"generation prompt blocked: {e}; used the deterministic plate")
        blocked = True
    sent_refs = requested_refs if settings.get("send_frames", False) else ()
    if requested_refs and not sent_refs:
        notices.append("reference frames were not sent because generate.send_frames is false")
    providers = [get("none")] if blocked else _provider_order(settings)
    maximum = max(0, int(settings.get("max_per_run", 0) or 0))
    shared = getattr(ctx, "_shared", None)
    if maximum and isinstance(shared, dict) and int(shared.get("generate_count", 0)) >= maximum:
        providers = [get("none")]  # type: ignore[list-item]
        notices.append(f"generate.max_per_run = {maximum} reached; used the deterministic plate")
    root = _cache_root(ctx, cache_dir)
    root.mkdir(parents=True, exist_ok=True)
    for provider in providers:
        if provider is None or not provider.supports(Capability.IMAGE):
            continue
        if provider.limits.max_size and (width > provider.limits.max_size[0] or height > provider.limits.max_size[1]):
            notices.append(
                f"{provider.id} supports at most {provider.limits.max_size[0]}x{provider.limits.max_size[1]}; tried the next provider"
            )
            continue
        attempt_settings = _provider_settings(settings, provider)
        if not provider.available(attempt_settings):
            continue
        refs_for_provider = sent_refs[: provider.limits.max_refs] if provider.limits.max_refs else ()
        if sent_refs and not refs_for_provider:
            notices.append(f"{provider.id} does not support image references; references were omitted")
        digest = _key(provider, safe_prompt, negative, (width, height), seed, refs_for_provider, attempt_settings)
        output = root / provider.id.replace(":", "-") / f"{digest}.png"
        if hit := _cached(output, safe_prompt, seed, notices, ctx):
            return hit
        request = Request(
            Capability.IMAGE, safe_prompt, (width, height), output, negative, seed, refs_for_provider, attempt_settings
        )
        try:
            generated: Generated = provider.generate(request)
            if not generated.path.is_file():
                raise RuntimeError("provider returned no file")
            native_size, resized = _normalise_image(generated.path, output, (width, height))
            generated.path = output
            metadata = {
                "schema": "rushes.generated-asset/1",
                "generated": True,
                "capability": "image",
                "provider": provider.id,
                "model": generated.model,
                "prompt": safe_prompt,
                "negative": negative,
                "seed": seed,
                "generation_id": generated.id,
                "size": [width, height],
                "native_size": list(native_size),
                "resized": resized,
                "refs": [_hash_file(path) for path in refs_for_provider],
                "cache_key": digest,
                "asset": _relative_asset(generated.path, root),
            }
            metadata_notices = _write_metadata(generated.path, metadata)
            _record_decision(ctx, metadata)
            if provider.kind != ProviderKind.NONE and isinstance(shared, dict):
                shared["generate_count"] = int(shared.get("generate_count", 0)) + 1
            return GenResult(
                generated.path,
                provider.id,
                generated.model,
                False,
                notices + generated.notices + metadata_notices,
                safe_prompt,
                seed,
            )
        except Exception as e:  # noqa: BLE001 - a generator must never fail a run
            notices.append(f"{provider.id} failed: {type(e).__name__}: {e}")
    return GenResult(None, "none", None, False, notices + ["no image provider could produce a plate"], safe_prompt, seed)


@dataclass
class SoundResult:
    path: Path | None
    provider: str
    model: str | None
    cached: bool
    notices: list[str]
    prompt: str
    seed: int | None
    length_s: float
    record: dict[str, Any] | None = None  # the provenance (sidecar) of a generated sound


SOUND_FADE_IN_S = 0.005  # a window cut into a take ramps in this long, so the cut cannot click
SOUND_FADE_OUT_S = 0.02  # and out this long (at most a quarter of the sound)


def sound_providers(choice: str, settings: dict[str, Any] | None = None) -> list[Provider]:
    """Who may make a sound effect: ``pack``/``none`` = nobody (the caller keeps its bundled sounds); a provider id =
    that provider; ``auto`` = the ``generate.preference`` providers that make sounds, then local ones by quality rank.
    No installed sound provider gives an empty list, so a run without one is unchanged."""
    choice = str(choice or "auto")
    if choice in ("pack", "none"):
        return []
    if choice != "auto":
        pinned = get(choice)
        return [pinned] if pinned is not None and pinned.supports(Capability.SFX) else []
    result: list[Provider] = []
    for provider_id in _normalise_preference((settings or {}).get("preference")):
        provider = get(provider_id)
        if provider is not None and provider.supports(Capability.SFX) and provider not in result:
            result.append(provider)
    result.extend(
        sorted(
            (p for p in all_providers() if p.kind == ProviderKind.LOCAL and p.supports(Capability.SFX) and p not in result),
            key=lambda p: (-p.quality_rank, p.id),
        )
    )
    return result


def fit_sound(y: np.ndarray, n: int, sr: int) -> np.ndarray:
    """A mono take made exactly ``n`` samples long: a longer one keeps the ``n``-sample window around its loudest
    sample (short ramps at a cut edge), a shorter one ends in silence."""
    y = np.asarray(y, np.float32)
    y = y.mean(1) if y.ndim > 1 else y
    if len(y) <= n:
        return np.pad(y, (0, n - len(y)))
    peak = int(np.argmax(np.abs(y)))
    start = min(max(0, peak - n // 3), len(y) - n)
    out = y[start : start + n].copy()
    if start > 0:
        a = min(round(SOUND_FADE_IN_S * sr), n // 4)
        out[:a] *= np.linspace(0.0, 1.0, a, dtype=np.float32)
    if start + n < len(y):
        b = min(round(SOUND_FADE_OUT_S * sr), n // 4)
        if b:
            out[-b:] *= np.linspace(1.0, 0.0, b, dtype=np.float32)
    return out


def _sound_key(provider: Provider, version: str | None, prompt: str, seed: int | None, n: int, sr: int, settings: dict) -> str:
    blob = {
        "provider": provider.id,
        "version": version,
        "prompt": prompt,
        "seed": seed,
        "samples": n,
        "sr": sr,
        "settings": {k: settings[k] for k in ("model", "character", "axes", "theme") if k in settings},
    }
    return hashlib.sha256(json.dumps(blob, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _cached_sound(path: Path, n: int, ctx: Any) -> dict[str, Any] | None:
    meta_path = _metadata_path(path)
    if not path.is_file() or not meta_path.is_file():
        return None
    try:
        metadata = json.loads(meta_path.read_text())
        if sf.info(str(path)).frames != n:
            return None
    except (OSError, ValueError, RuntimeError):
        return None
    _record_decision(ctx, metadata)
    return metadata


def sound(
    prompt: str,
    length_s: float,
    *,
    ctx: Any = None,
    seed: int | None = None,
    provider: str = "auto",
    character: str = "neutral",
    sample_rate: int = 48000,
    cache_dir: Path | str | None = None,
) -> SoundResult:
    """A sound effect from a request in plain words, exactly ``length_s`` long (mono WAV at ``sample_rate``).

    Providers come from ``sound_providers(provider)``; each failure becomes a notice and the next is tried. With no
    provider (none installed, or ``provider = "pack"``) the result has ``path = None`` and the caller uses its own sound.
    The cache key is provider, provider version, prompt, seed, length, sample rate and character settings; a
    ``.wav.json`` sidecar and ``work/decisions.json`` (with a pipeline context) record the provenance."""
    prompt = " ".join(str(prompt).split())
    if not prompt:
        raise ValueError("generation prompt must not be empty")
    sr = int(sample_rate)
    n = round(float(length_s) * sr)
    if n < 1:
        raise ValueError("a sound effect needs a positive length")
    settings = _settings(ctx)
    notices: list[str] = []
    root = _cache_root(ctx, cache_dir) / "sfx"
    for chosen in sound_providers(provider, settings):
        attempt = _provider_settings(settings, chosen) | {"character": str(character or "neutral")}
        if not chosen.available(attempt):
            continue
        version = chosen.version()
        digest = _sound_key(chosen, version, prompt, seed, n, sr, attempt)
        output = root / chosen.id.replace(":", "-") / f"{digest}.wav"
        if (hit := _cached_sound(output, n, ctx)) is not None:
            return SoundResult(output, chosen.id, hit.get("model"), True, notices, prompt, seed, n / sr, hit)
        output.parent.mkdir(parents=True, exist_ok=True)
        scratch = Path(tempfile.mkdtemp(prefix=".take-", dir=output.parent))
        try:
            request = Request(Capability.SFX, prompt, (0, 0), scratch / "take.wav", None, seed, (), attempt, n / sr, sr)
            generated: Generated = chosen.generate(request)
            if not generated.path.is_file():
                raise RuntimeError("provider returned no file")
            y, native_sr = sf.read(str(generated.path), dtype="float32", always_2d=True)
            if native_sr != sr:
                from scipy.signal import resample_poly

                g = np.gcd(int(native_sr), sr)
                y = resample_poly(y, sr // g, int(native_sr) // g, axis=0).astype(np.float32)
            native_s = len(y) / sr
            with atomic_write(output) as temp:
                sf.write(str(temp), fit_sound(y, n, sr), sr, subtype="FLOAT", format="WAV")
            metadata = {
                "schema": "rushes.generated-asset/1",
                "generated": True,
                "capability": "sfx",
                "provider": chosen.id,
                "model": generated.model,
                "version": version,
                "prompt": prompt,
                "seed": seed,
                "generation_id": generated.id,
                "length_s": round(n / sr, 6),
                "native_length_s": round(native_s, 6),
                "sample_rate": sr,
                "character": attempt["character"],
                "licence": chosen.output_licence or f"the terms of {chosen.id}",
                "cache_key": digest,
                "asset": _relative_asset(output, root.parent),
            }
            with atomic_write(_metadata_path(output)) as temp:
                temp.write_text(json.dumps(metadata, indent=2) + "\n")
            _record_decision(ctx, metadata)
            return SoundResult(
                output, chosen.id, generated.model, False, notices + generated.notices, prompt, seed, n / sr, metadata
            )
        except Exception as e:  # noqa: BLE001 - a generator must never fail a run
            notices.append(f"{chosen.id} failed: {type(e).__name__}: {e}")
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    return SoundResult(None, "none", None, False, notices, prompt, seed, n / sr)


def provider_status(settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Provider inventory for ``rushes doctor`` and diagnostics."""
    settings = settings or {}
    return [
        {
            "id": provider.id,
            "kind": provider.kind.value,
            "available": provider.available(_provider_settings(_nested_provider_settings(settings), provider)),
            "capabilities": [capability.value for capability in sorted(provider.capabilities, key=str)],
            "unsupported": [capability.value for capability in Capability if not provider.supports(capability)],
        }
        for provider in sorted(all_providers(), key=lambda item: item.id)
    ]


Capabilities = Capability
install_builtin_providers()

__all__ = [
    "Capability",
    "Capabilities",
    "GenResult",
    "SoundResult",
    "Limits",
    "Provider",
    "ProviderKind",
    "all_providers",
    "image",
    "plate_prompt",
    "profile_settings",
    "provider_status",
    "register",
    "sound",
    "sound_providers",
    "unregister",
]
