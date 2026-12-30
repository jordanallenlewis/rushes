"""Public constraints on local model advice. Profile loading already resolves each key's layers.

Invariants:
- The base speech model leaves room for a choice. Test: tests/test_model_origins.py::test_precedence
- Private paths stay on this computer. Test: tests/test_model_origins.py::test_private_speech
"""

from __future__ import annotations

import os

from . import profiles, settings
from .engines.asr_model import model_for

_BASE = str((profiles.BUILTIN / "base.toml").resolve())
_ASR = "asr/faster-whisper"
_PERSON = {"matte/birefnet": "matte.params.model", "matte/mediapipe": "matte.params.mediapipe_model"}


def origin(profile: profiles.Profile, key: str) -> str:
    """Classify a loaded setting without disclosing the file that supplied it."""
    source = profile.source.get(key)
    if source == _BASE or key in profile.made or key not in profile.values:
        return "automatic"
    if source == "--set":
        return source
    if source == str(settings.path()):
        return "settings"
    if source and profile.chain and source not in {str(f) for f in profile.chain}:
        return "hardware"
    return "profile"


def languages(profile: profiles.Profile, usual: list[str] | None = None) -> tuple[str, ...]:
    """An explicit 'auto' needs multilingual weights even on an English-speaking computer."""
    key = "transcribe.language"
    spoken = profile.get(key)
    codes = [spoken] if spoken and origin(profile, key) != "automatic" else usual or [spoken or "en"]
    return tuple(dict.fromkeys(code.strip().lower().split("-")[0] or "auto" for code in codes))


def _chosen(profile: profiles.Profile, key: str) -> str:
    value = profile.get(key)
    return value if value and value != "auto" and origin(profile, key) != "automatic" else ""


def _speech(profile: profiles.Profile, usual: list[str] | None) -> dict[str, str]:
    key = "transcribe.engine"
    recognizer = _chosen(profile, key)
    if recognizer in ("none", "sidecar"):
        reason = "This profile skips speech recognition." if recognizer == "none" else "This profile needs a supplied transcript."
        return {"origin": origin(profile, key), "reason": reason}
    env = os.environ.get("RUSHES_WHISPER_MODEL")
    file_key = "transcribe.whisper_cpp_model"
    if recognizer == "whisper.cpp" or (not recognizer and (env or profile.get(file_key))):
        return {
            "origin": "RUSHES_WHISPER_MODEL" if env else origin(profile, file_key if profile.get(file_key) else key),
            "engine": "whisper.cpp",
            "reason": "Check that whisper.cpp and your speech file are available on this computer.",
        }
    if engine := _chosen(profile, "asr.engine"):
        key = "asr.engine"
        if engine not in ("faster-whisper", _ASR):
            return {"origin": origin(profile, key), "reason": "Check the speech tool selected in this profile."}
    if model := _chosen(profile, "transcribe.model"):
        from .engines.asr import MODEL_REVISIONS

        source = origin(profile, "transcribe.model")
        if model not in MODEL_REVISIONS:
            return {"origin": source, "reason": "Check the custom speech model in this profile or choose a reviewed one."}
        if model.endswith(".en"):
            # Preserve an exact pin. Advice can show a language mismatch and an edit may have a transcript.
            return {"origin": source, "engine": _ASR, "model": model}
        codes = languages(profile, usual)
        name = model_for(model, codes[0] if len(codes) == 1 else "auto", profile.get("transcribe.english_only", True))
        return {"origin": source, "engine": _ASR, "model": "large-v3-turbo" if name == "turbo" else name}
    return {"origin": origin(profile, key), "engine": _ASR} if recognizer or engine else {}


def _engine(profile: profiles.Profile, family: str) -> dict[str, str]:
    key = f"{family}.engine"
    engine = _chosen(profile, key)
    if engine and "/" not in engine:
        engine = f"{family}/{engine}"
    if family == "matte":
        for candidate, param in _PERSON.items():
            if (not engine or engine == candidate) and (variant := _chosen(profile, param)):
                from .engines import matte_birefnet, matte_mediapipe

                variants = matte_birefnet.MODELS if candidate == "matte/birefnet" else matte_mediapipe.MODELS
                if variant not in variants:
                    return {"origin": origin(profile, param), "reason": "Choose a supported model for separating a person."}
                return {"origin": origin(profile, param), "engine": candidate, "model": variants[variant], "variant": variant}
    if not engine:
        return {}
    if engine not in (*_PERSON, "face/yunet", "face/mediapipe", "depth/flat", "depth/vda-small", "audiotag/ced-base"):
        return {"origin": origin(profile, key), "reason": "Check the tool selected in this profile."}
    return {"origin": origin(profile, key), "engine": engine}


def _service(profile: profiles.Profile, job: str) -> dict[str, str]:
    """Recognise existing choices without probing a service or copying its configuration."""
    if profile.get("llm.provider") == "none":
        return {"origin": origin(profile, "llm.provider"), "reason": "AI services are off."}
    if job == "pictures" and not profile.get("llm.frames"):
        return {"origin": origin(profile, "llm.frames"), "reason": "Sharing pictures is off."}
    if job in ("writing", "pictures"):
        # Choosing local service detection in the studio writes provider=auto, the same value as base.
        for key in ("llm.routing", "llm.local_model", "llm.model", "llm.provider", "llm.base_url", "llm.local_urls"):
            if profile.get(key) and origin(profile, key) != "automatic":
                return {"origin": origin(profile, key), "reason": "Your AI service settings choose the model for this job."}
    elif _chosen(profile, "generate.provider"):
        return {
            "origin": origin(profile, "generate.provider"),
            "reason": "Your generation settings choose the tool for this job.",
        }
    return {}


def resolve(
    profile: profiles.Profile, job: str, saved: dict[str, str] | None = None, usual: list[str] | None = None
) -> dict[str, str]:
    """Constraints for a job, before checking availability. A reason blocks automatic substitution.

    A profile can name just the engine. Keep a compatible computer choice in that case, including its exact revision.
    Never copy a private reference into a suggestion.
    """
    pin = {}
    if job == "speech":
        pin = _speech(profile, usual)
    elif job in ("matte", "thumbnail", "face", "depth", "audiotag"):
        pin = _engine(profile, "matte" if job == "thumbnail" else job)
        if job == "matte" and not pin and profile.get("matte.params.edge") == "best":
            # The faster automatic CPU choice cannot do the close-up pass.
            pin = {"origin": origin(profile, "matte.params.edge"), "engine": "matte/birefnet"}
    elif job == "align" and (mode := _chosen(profile, "transcribe.align")):
        if mode == "none":
            pin = {"origin": origin(profile, "transcribe.align"), "reason": "This profile skips word timing."}
        else:
            pin = {"origin": origin(profile, "transcribe.align"), "engine": mode}
    elif job in ("writing", "pictures", "voice", "image", "video", "music"):
        pin = _service(profile, job)
    if not saved or not saved.get("engine") or "reason" in pin or "model" in pin:
        return pin or {"origin": "automatic"}
    if pin and pin["engine"] != saved["engine"]:
        return pin
    if saved.get("path") or saved.get("server"):
        return {"origin": "manual", "reason": "Check the file or service you chose on this computer."}
    choice = {key: saved[key] for key in ("engine", "model", "variant", "revision", "computer") if key in saved}
    return {"origin": "manual", **choice}
