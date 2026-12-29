"""Which faster-whisper model a profile names: a leaf module, so plans and stage keys can ask without importing the
engine (which reaches the transcribe stage)."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

ENGLISH_ONLY = ("tiny", "base", "small", "medium")  # sizes that have an English-only .en model


def check_language(model: str, language: str) -> None:
    """Fail before downloading or running an English-only model on an unknown language."""
    if language.lower().split("-")[0] != "en" and re.search(r"\.en(?:$|[-.])", model.lower().rsplit("/", 1)[-1]):
        from ..pipeline import StageFailed

        raise StageFailed(
            "This speech model only understands English.",
            fix="Choose a multilingual model, or set transcribe.language = en for English speech.",
            detail="Choose a multilingual speech model to hear the language automatically.",
        )


def model_for(model: str, language: str, english_only: bool = True) -> str:
    """The faster-whisper model to load: the English-only ``.en`` variant of tiny/base/small/medium when the take is
    English (it spelled a names-heavy fixture better: small 0.286 -> small.en 0.214 word error rate with the same
    vocabulary), else the name as given. Automatic recognition starts with the multilingual
    model; `languages.using` may choose the English one afterwards."""
    check_language(model, language)
    lang = language.split("-")[0].lower()
    return f"{model}.en" if english_only and lang == "en" and model in ENGLISH_ONLY else model


def profile_model(get: Callable[..., Any]) -> str:
    """`model_for` with the profile's own ``transcribe.*`` values (``get`` is a ``key, default`` lookup: ``ctx.p`` or a
    profile's ``get``), the one place that names the model a run loads, so plans and the run agree."""
    return model_for(
        str(get("transcribe.model", "small") or "small"),
        str(get("transcribe.language", "en")),
        bool(get("transcribe.english_only", True)),
    )
