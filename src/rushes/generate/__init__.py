"""Vendor-neutral media generation: image plates (``image``), sound effects (``sound``), and (with a provider that has
them) B-roll clips, music beds and voice lines. Every result is provenance-labelled as generated; a provider failure is
a notice, never a failed run."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np
import soundfile as sf
from PIL import Image, ImageOps, PngImagePlugin

from ..cache import atomic_write
from ..decision_id import decision_key
from ..decisions import record as record_decision
from ..llm import is_loopback
from ..media import MEDIA_INPUT
from ..util import user_cache_dir
from . import credentials
from .builtin import install_builtin_providers, install_configured_providers
from .providers import (
    PICTURES,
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
from .wangp import install_wangp_provider

SAFETY_CLAUSE = (
    "Safety and composition: depict no real person and no identifiable person's face. "
    "Do not include text, signatures, watermarks, or logos."
)


@dataclass
class GenResult:
    path: Path | None
    provider: str
    model: str | None
    cached: bool
    notices: list[str]
    prompt: str
    seed: int | None
    version: str | None = None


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
        # A flattened profile key: providers.<id>.<field>[.<sub>...]. The id is the longest registered provider id the
        # key starts with (ids may hold dots), else everything before the last dot; deeper parts nest
        # (``templates.video-clip`` -> {"templates": {"video-clip": ...}}).
        known = sorted((p.id for p in all_providers() if remainder.startswith(p.id + ".")), key=len, reverse=True)
        provider_id, field = (known[0], remainder[len(known[0]) + 1 :]) if known else remainder.rsplit(".", 1)
        node = providers.setdefault(provider_id, {})
        *parents, leaf = field.split(".") if known else [field]
        for part in parents:
            node = node.setdefault(part, {})
        node[leaf] = out.pop(key)
    out["providers"] = providers
    install_configured_providers(providers)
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


def _public_settings(settings: dict[str, Any], provider: Provider | None = None) -> dict[str, Any]:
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
        "templates",
        "fps",
        "voice",
        "style",
    )
    public = {k: settings[k] for k in keep if k in settings}
    if where := _endpoint_identity(settings, provider):
        public["endpoint"] = where
    return public


def _endpoint_identity(settings: dict[str, Any], provider: Provider | None = None) -> str:
    """Which server answers: scheme, host, port and path of the address ``provider`` asks (``Provider.address``), without
    user info, query or fragment, so two servers never share a cache entry and no credential reaches the metadata."""
    url = provider.address(settings) if provider is not None else Provider.address(None, settings)  # type: ignore[arg-type]
    if not url:
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return "http://[unreadable"  # an address like no other, and nowhere near
    try:
        port = parts.port
    except ValueError:
        port = None
    host = (parts.hostname or "").lower()
    netloc = f"[{host}]" if ":" in host else host
    if port:
        netloc += f":{port}"
    return urllib.parse.urlunsplit((parts.scheme.lower(), netloc, parts.path.rstrip("/"), "", ""))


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
        "settings": _public_settings(settings, provider),
    }
    return hashlib.sha256(json.dumps(blob, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _metadata_path(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".json")


def was_made(path: Path) -> bool:
    """Whether ``path`` is a picture that ``image`` made (its record lies beside it and names this very file)."""
    try:
        data = json.loads(_metadata_path(path).read_text(encoding="utf-8"))
        return data.get("generated") is True and data.get("sha256") == _hash_file(path)
    except (OSError, ValueError, AttributeError):
        return False


def _identity(path: Path) -> dict[str, Any]:
    """What knows the file again under another name (``rushes.made_facts``)."""
    return {"bytes": path.stat().st_size, "sha256": _hash_file(path)}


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
        data = {**data, **_identity(path)}  # of the file as it is kept, with its record inside
    except Exception as e:  # noqa: BLE001 - metadata failure is a result notice, never a generation failure
        notices.append(f"could not embed generation metadata in {path.name}: {e}")
    try:
        with atomic_write(_metadata_path(path)) as temp:
            temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    except Exception as e:  # noqa: BLE001 - metadata failure is a result notice, never a generation failure
        notices.append(f"could not write generation metadata sidecar for {path.name}: {e}")
    return notices


def _normalise_image(source: Path, output: Path, size: tuple[int, int]) -> tuple[tuple[int, int], bool]:
    try:
        with Image.open(source, formats=PICTURES) as image:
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
    record_decision(Path(work), decision)


def record_use(path: Path, ctx: Any) -> None:
    """A picture made earlier is used again: this run's decisions name it as they name a new one."""
    try:
        metadata = json.loads(_metadata_path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if metadata.get("generated") is True:
        _record_decision(ctx, metadata)


def _cached(path: Path, prompt: str, seed: int | None, notices: list[str], ctx: Any) -> GenResult | None:
    meta_path = _metadata_path(path)
    if not path.is_file() or not meta_path.is_file():
        return None
    try:
        metadata = json.loads(meta_path.read_text(encoding="utf-8"))
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            if list(image.size) != metadata.get("size"):
                return None
    except (OSError, ValueError):
        return None
    _record_decision(ctx, metadata)
    seed = metadata.get("seed", seed)
    return GenResult(path, str(metadata["provider"]), metadata.get("model"), True, notices, prompt, seed, metadata.get("version"))


def _image_providers(settings: dict[str, Any], local_only: bool) -> list[Provider]:
    if not local_only:
        return _provider_order(settings)
    if not settings.get("enabled", False) and settings.get("provider") != "none":
        settings.update(enabled=True, provider="auto", preference=[])
    result = []
    for provider in _provider_order(settings):
        if provider.kind == ProviderKind.NONE:
            result.append(provider)
        elif provider.kind == ProviderKind.LOCAL:
            # Local providers can be backed by a server, including a URL supplied through the environment.
            try:
                base = _endpoint_identity(_provider_settings(settings, provider), provider)
                if base and not is_loopback(base):
                    continue
            except ValueError:  # malformed URL
                continue
            result.append(provider)
    return result


def image_ready(ctx: Any = None, *, local_only: bool = False, prompted: bool = False) -> tuple[str | None, list[str]]:
    """The first image provider (other than the deterministic plate) that can run now, or None and why each that
    was asked cannot. Cheap: nothing is generated. ``local_only`` and ``prompted`` as in ``image``."""
    settings = _settings(ctx)
    reasons: list[str] = []
    for provider in _image_providers(settings, local_only):
        if provider.kind == ProviderKind.NONE or not provider.supports(Capability.IMAGE):
            continue
        if prompted and not provider.follows_prompt:
            continue
        own = _provider_settings(settings, provider)
        if provider.available(own):
            return provider.id, reasons
        if reason := provider.unavailable_reason(own):
            reasons.append(f"{provider.id}: {reason}")
    if not reasons:
        reasons.append(
            "no local image model is installed" if local_only or settings.get("enabled") else "generate.enabled is false"
        )
    return None, reasons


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
    local_only: bool = False,
    prompted: bool = False,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> GenResult:
    """Generate an image, trying configured providers in order and always ending at the deterministic plate.

    ``local_only``: try only local providers (servers must be on loopback), even when ``generate.enabled`` is false.
    ``generate.provider = "none"`` still turns generation off.
    ``prompted``: skip providers that do not draw what the prompt describes (a shader backdrop)."""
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
    # a picture Rushes made itself shows nothing of the footage: it may always be the style reference of the next one
    sent_refs = tuple(p for p in requested_refs if settings.get("send_frames", False) or was_made(p))
    if len(sent_refs) < len(requested_refs):
        notices.append("reference frames were not sent because generate.send_frames is false")
    providers = [get("none")] if blocked else _image_providers(settings, local_only)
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
        if prompted and not provider.follows_prompt and provider.kind != ProviderKind.NONE:
            continue
        if provider.limits.max_size and (width > provider.limits.max_size[0] or height > provider.limits.max_size[1]):
            notices.append(
                f"{provider.id} supports at most {provider.limits.max_size[0]}x{provider.limits.max_size[1]}; tried the next provider"
            )
            continue
        attempt_settings = _provider_settings(settings, provider)
        if not provider.available(attempt_settings):
            if reason := provider.unavailable_reason(attempt_settings):
                notices.append(f"{provider.id} unavailable: {reason}")
            continue
        refs_for_provider = sent_refs[: provider.limits.max_refs] if provider.limits.max_refs else ()
        if sent_refs and not refs_for_provider:
            notices.append(f"{provider.id} does not support image references; references were omitted")
        used_seed = seed if provider.takes_seed(attempt_settings) else None  # a record names only a seed that was sent
        digest = _key(provider, safe_prompt, negative, (width, height), seed, refs_for_provider, attempt_settings)
        output = root / provider.id.replace(":", "-") / f"{digest}.png"
        if hit := _cached(output, safe_prompt, seed, notices, ctx):
            return hit
        request = Request(
            Capability.IMAGE, safe_prompt, (width, height), output, negative, seed, refs_for_provider, attempt_settings,
            progress=progress,
        )  # fmt: skip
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
                **({"version": generated.version} if generated.version else {}),
                "prompt": safe_prompt,
                "negative": negative,
                "seed": used_seed,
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
                used_seed,
                generated.version,
            )
        except Exception as e:  # noqa: BLE001 - a generator must never fail a run
            notices.append(f"{provider.id} failed: {type(e).__name__}: {e}")
    return GenResult(None, "none", None, False, notices + ["no image provider could produce a plate"], safe_prompt, seed)


MEDIA_SUFFIX = {Capability.VIDEO_CLIP: ".mp4", Capability.MUSIC: ".wav", Capability.VOICE: ".wav"}
MAX_MEDIA_S = 600.0
# What came back is another program's file, perhaps another computer's: only a container that holds its own pictures and
# sound is opened. A play list, whatever it is called, would have ffmpeg copy the files of this computer that it names.
MADE_INPUT = (*MEDIA_INPUT, "-protocol_whitelist", "file")


def _media_ok(path: Path, capability: Capability) -> float:
    """The asset's duration in seconds; raises when it is not a decodable clip of the wanted kind."""
    from ..media import audio_streams, probe, video_stream  # noqa: PLC0415 - ffprobe only when media is generated

    try:
        info = probe(path, *MADE_INPUT)
        duration = float(info["format"]["duration"])
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"output is not decodable media: {e}") from e
    if capability is Capability.VIDEO_CLIP and video_stream(info) is None:
        raise RuntimeError("output has no video stream")
    if capability is not Capability.VIDEO_CLIP and not audio_streams(info):
        raise RuntimeError("output has no audio stream")
    if not duration > 0:
        raise RuntimeError("output has no duration")
    return duration


MEDIA_MARK = {Capability.VIDEO_CLIP: "clip", Capability.MUSIC: "music", Capability.VOICE: "voice"}


C2PA = credentials.CONTENT


def _signed(path: Path) -> bool:
    """Whether an MP4 brings content credentials: writing it anew would lose them."""
    with path.open("rb") as f:
        while len(head := f.read(8)) == 8:
            size, start = int.from_bytes(head[:4], "big"), f.tell() - 8
            if size == 1:
                size = int.from_bytes(f.read(8), "big")
            if head[4:] == b"uuid" and f.read(16) == C2PA:
                return True
            if size < 8:
                return False
            f.seek(start + size)
    return False


def _normalise_media(source: Path, output: Path, capability: Capability) -> list[str]:
    """Video: its picture and its sound as delivered, not encoded again, in an .mp4 that ffmpeg wrote here, so that nothing
    else in the file reaches the steps that open it later. Audio: 48 kHz PCM WAV, the same way. Both get a mark inside that
    says what they are, which a copy keeps when it is cut or converted (`rushes.made_facts`).

    Signed content credentials are the one thing that cannot be taken over: the signature is made over the whole file, so any
    other file, also one with the same credentials put back in, counts as forged. So a signed clip stays exactly as it came,
    without our mark, but only when nothing else is in it (`credentials.besides`). When there is, safety comes first: it is
    written anew like any other and loses them, because everybody can put such a box into a file to get the rest past this
    door. Returns a notice then. The same holds for a clip that ffmpeg cannot write anew."""
    output.parent.mkdir(parents=True, exist_ok=True)
    mp4 = capability is Capability.VIDEO_CLIP and source.suffix.lower() == ".mp4"
    besides, signed = "", mp4 and _signed(source)
    if signed and not (besides := credentials.besides(source, MADE_INPUT)):
        with atomic_write(output) as kept:
            shutil.copyfile(source, kept)
        return []
    with tempfile.TemporaryDirectory(prefix="rushes-media-", dir=output.parent) as temp_dir:
        temp = Path(temp_dir) / f"normalised{output.suffix}"
        codec = ["-map", "0:V:0", "-map", "0:a:0?", "-c", "copy"]
        if capability is not Capability.VIDEO_CLIP:
            codec = ["-vn", "-ar", "48000", "-c:a", "pcm_s16le"]
        codec += ["-map_metadata", "-1", "-map_chapters", "-1"]
        codec += ["-metadata", f"comment=rushes.generate: {MEDIA_MARK[capability]}"]
        done = subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-y", *MADE_INPUT, "-i", str(source), *codec, str(temp)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if done.returncode or not temp.is_file():
            if mp4 and not (besides or credentials.besides(source, MADE_INPUT)):  # it plays: keep it without a mark
                with atomic_write(output) as kept:
                    shutil.copyfile(source, kept)
                return []
            raise RuntimeError(f"could not normalise the output: {(done.stderr or '').strip()[-300:]}")
        shutil.move(str(temp), output)
    return [f"the clip lost its signed content credentials, because it also holds {besides}"] if signed else []


def _cached_media(path: Path, prompt: str, seed: int | None, notices: list[str], ctx: Any) -> GenResult | None:
    meta_path = _metadata_path(path)
    if not path.is_file() or not meta_path.is_file():
        return None
    try:
        metadata = json.loads(meta_path.read_text(encoding="utf-8"))
        _media_ok(path, Capability(metadata["capability"]))
    except (OSError, ValueError, KeyError, RuntimeError):
        return None
    _record_decision(ctx, metadata)
    seed = metadata.get("seed", seed)
    return GenResult(path, str(metadata["provider"]), metadata.get("model"), True, notices, prompt, seed, metadata.get("version"))


def _generate_media(
    capability: Capability,
    prompt: str,
    *,
    size: tuple[int, int],
    duration_s: float,
    options: dict[str, Any],
    ctx: Any,
    seed: int | None,
    cache_dir: Path | str | None,
    blocked_notice: str | None = None,
    refs: tuple[Path, ...] = (),
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> GenResult:
    """One video-clip, music or voice asset from the first provider that has the capability, else no asset.

    There is no deterministic fallback for these capabilities: callers treat ``path is None`` as "leave it out", so a
    run without a reachable generator is exactly the run it would have been without asking for one."""
    if not 0 < duration_s <= MAX_MEDIA_S:
        raise ValueError(f"{capability.value} length must be between 0 and {MAX_MEDIA_S:.0f} seconds")
    settings = _settings(ctx)
    notices: list[str] = [blocked_notice] if blocked_notice else []
    if blocked_notice:
        return GenResult(None, "none", None, False, notices, prompt, seed)
    providers = _provider_order(settings)
    maximum = max(0, int(settings.get("max_per_run", 0) or 0))
    shared = getattr(ctx, "_shared", None)
    if maximum and isinstance(shared, dict) and int(shared.get("generate_count", 0)) >= maximum:
        return GenResult(
            None, "none", None, False, [f"generate.max_per_run = {maximum} reached; nothing generated"], prompt, seed
        )
    root = _cache_root(ctx, cache_dir)
    suffix = MEDIA_SUFFIX[capability]
    for provider in providers:
        if provider is None or not provider.supports(capability):
            continue
        attempt_settings = _provider_settings(settings, provider)
        if not provider.available(attempt_settings):
            continue
        used_seed = seed if provider.takes_seed(attempt_settings) else None
        own_refs = refs[: provider.limits.max_refs]
        if refs and not own_refs:
            notices.append(f"{provider.id} does not support image references; references were omitted")
        blob = {
            "capability": capability.value,
            "provider": provider.id,
            "model": attempt_settings.get("model"),
            "prompt": prompt,
            "size": list(size),
            "duration_s": round(float(duration_s), 3),
            "options": options,
            "seed": seed,
            "settings": _public_settings(attempt_settings, provider),
            **({"refs": [_hash_file(path) for path in own_refs]} if own_refs else {}),
        }
        digest = hashlib.sha256(json.dumps(blob, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
        output = root / provider.id.replace(":", "-") / f"{digest}{suffix}"
        if hit := _cached_media(output, prompt, seed, notices, ctx):
            return hit
        output.parent.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(prefix="rushes-generate-", dir=output.parent) as temp_dir:
                request = Request(
                    capability,
                    prompt,
                    size,
                    Path(temp_dir) / f"generated{suffix}",
                    seed=seed,
                    refs=own_refs,
                    settings=attempt_settings,
                    duration_s=float(duration_s),
                    options=dict(options),
                    progress=progress,
                )
                generated: Generated = provider.generate(request)
                if not generated.path.is_file():
                    raise RuntimeError("provider returned no file")
                if _media_ok(generated.path, capability) > MAX_MEDIA_S:
                    raise RuntimeError(f"output is longer than {MAX_MEDIA_S:.0f} seconds")
                generated.notices += _normalise_media(generated.path, output, capability)
            actual = _media_ok(output, capability)
            metadata = {
                "schema": "rushes.generated-asset/1",
                "generated": True,
                "capability": capability.value,
                "provider": provider.id,
                "model": generated.model,
                **({"version": generated.version} if generated.version else {}),
                "prompt": prompt,
                "options": options,
                "seed": used_seed,
                "generation_id": generated.id,
                "size": list(size),
                "duration_s": round(actual, 3),
                "requested_duration_s": round(float(duration_s), 3),
                "licence": provider.output_licence or f"the terms of {provider.id}",
                "cache_key": digest,
                "asset": _relative_asset(output, root),
                **_identity(output),
            }
            metadata_notices: list[str] = []
            try:
                with atomic_write(_metadata_path(output)) as temp:
                    temp.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
            except Exception as e:  # noqa: BLE001 - metadata failure is a result notice, never a generation failure
                metadata_notices.append(f"could not write generation metadata sidecar for {output.name}: {e}")
            _record_decision(ctx, metadata)
            if isinstance(shared, dict):
                shared["generate_count"] = int(shared.get("generate_count", 0)) + 1
            return GenResult(
                output,
                provider.id,
                generated.model,
                False,
                notices + generated.notices + metadata_notices,
                prompt,
                used_seed,
                generated.version,
            )
        except Exception as e:  # noqa: BLE001 - a generator must never fail a run
            output.unlink(missing_ok=True)
            notices.append(f"{provider.id} failed: {type(e).__name__}: {e}")
    return GenResult(None, "none", None, False, notices + [f"no {capability.value} provider could produce it"], prompt, seed)


def video_clip(
    prompt: str,
    size: tuple[int, int],
    seconds: float = 5.0,
    *,
    ctx: Any = None,
    seed: int | None = None,
    cache_dir: Path | str | None = None,
    known_names: Iterable[str] = (),
    refs: Iterable[Path | str] = (),
    progress: Callable[[dict[str, Any]], None] | None = None,
    video_fps: float = 0.0,
) -> GenResult:
    """Generate a short B-roll clip (no people's likeness, no text). ``path`` is None when no provider could.
    ``video_fps``: the rate of the video it goes into; the clip gets enough pictures to last ``seconds`` when it plays at
    a rate that fits (``media.play_rate``).

    ``refs``: pictures Rushes made itself (``was_made``) whose style the clip takes over; any other file is not sent."""
    try:
        width, height = int(size[0]), int(size[1])
    except (TypeError, ValueError, IndexError) as e:
        raise ValueError("clip size must be a (width, height) pair") from e
    if width < 1 or height < 1:
        raise ValueError("clip width and height must be positive")
    blocked = None
    try:
        safe = _safe_prompt(prompt, tuple(known_names))
    except ValueError as e:
        safe, blocked = " ".join(str(prompt).split()), f"generation prompt blocked: {e}; no clip generated"
    return _generate_media(
        Capability.VIDEO_CLIP,
        safe,
        size=(width, height),
        duration_s=seconds,
        options={"video_fps": round(float(video_fps), 3)} if video_fps else {},
        ctx=ctx,
        seed=seed,
        cache_dir=cache_dir,
        blocked_notice=blocked,
        refs=tuple(p for p in map(Path, refs) if was_made(p)),
        progress=progress,
    )


def music(
    style: str,
    seconds: float = 30.0,
    *,
    ctx: Any = None,
    seed: int | None = None,
    cache_dir: Path | str | None = None,
) -> GenResult:
    """Generate an instrumental music bed described by ``style`` (genre, instruments, mood, tempo)."""
    style = " ".join(str(style).split())
    if not style:
        raise ValueError("music style must not be empty")
    return _generate_media(
        Capability.MUSIC,
        style,
        size=(0, 0),
        duration_s=seconds,
        options={"instrumental": True},
        ctx=ctx,
        seed=seed,
        cache_dir=cache_dir,
    )


def voice(
    text: str,
    *,
    voice_description: str = "",
    ctx: Any = None,
    seed: int | None = None,
    cache_dir: Path | str | None = None,
    max_seconds: float = 60.0,
) -> GenResult:
    """Generate a spoken line in a described synthetic voice. Rushes never sends a voice sample: no cloning."""
    text = " ".join(str(text).split())
    if not text:
        raise ValueError("voice text must not be empty")
    options = {"voice": " ".join(str(voice_description).split())} if voice_description else {}
    return _generate_media(
        Capability.VOICE,
        text,
        size=(0, 0),
        duration_s=max_seconds,
        options=options,
        ctx=ctx,
        seed=seed,
        cache_dir=cache_dir,
    )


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
        metadata = json.loads(meta_path.read_text(encoding="utf-8"))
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
                temp.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
            _record_decision(ctx, metadata)
            return SoundResult(
                output, chosen.id, generated.model, False, notices + generated.notices, prompt, seed, n / sr, metadata
            )
        except Exception as e:  # noqa: BLE001 - a generator must never fail a run
            notices.append(f"{chosen.id} failed: {type(e).__name__}: {e}")
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    return SoundResult(None, "none", None, False, notices, prompt, seed, n / sr)


def used_by(settings: dict[str, Any], capability: Capability) -> list[tuple[Provider, dict[str, Any]]]:
    """Every provider that may draw what a request describes, with its own settings. With ``generate.enabled`` off only
    local ones: a person who asks for a picture has not allowed a paid service by that."""
    if settings.get("provider") == "none":
        return []
    if not settings.get("enabled", False):
        settings = {**settings, "enabled": True, "provider": "auto", "preference": []}
    rows = [p for p in _provider_order(settings) if p.supports(capability) and p.follows_prompt and p.kind != ProviderKind.NONE]
    return [(p, _provider_settings(settings, p)) for p in rows]


def provider_status(settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Provider inventory for ``rushes doctor`` and diagnostics."""
    settings = _nested_provider_settings(settings or {})  # also registers the providers the profile itself defines
    out: list[dict[str, Any]] = []
    for provider in sorted(all_providers(), key=lambda item: item.id):
        own = _provider_settings(settings, provider)
        available = provider.available(own)
        reason = None if available else provider.unavailable_reason(own)
        out.append(
            {
                "id": provider.id,
                "kind": provider.kind.value,
                "available": available,
                "capabilities": [capability.value for capability in sorted(provider.capabilities, key=str)],
                "unsupported": [capability.value for capability in Capability if not provider.supports(capability)],
                **({"reason": reason} if reason else {}),
            }
        )
    return out


Capabilities = Capability
install_builtin_providers()
install_wangp_provider()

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
    "image_ready",
    "music",
    "plate_prompt",
    "profile_settings",
    "provider_status",
    "register",
    "sound",
    "sound_providers",
    "unregister",
    "used_by",
    "video_clip",
    "was_made",
    "voice",
]
