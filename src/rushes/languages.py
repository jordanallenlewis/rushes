"""Speech decisions shared by the storyboard, the edit and delivery.

An empty confirmed tag means keep all speech and ask. An explicit tag keeps its
region and script, even when the recogniser needs just the base language.
"""

from __future__ import annotations

import copy
import importlib
import json
import re
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from .artifacts import read_artifact
from .cache import read_text_shared
from .engines.asr_model import ENGLISH_ONLY

if TYPE_CHECKING:
    from .pipeline import Ctx
    from .profiles import Profile

MIN_CONFIDENCE = 0.8
ENGLISH_EVIDENCE = frozenset(
    "the and that is was are it to in with you we for of this what but your my they have will can hello yes very".split()
)


def tag(value: object) -> str:
    if isinstance(value, str) and re.fullmatch(r"[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*", value):
        return value
    return ""


def base(language: str | None) -> str:
    return (language or "").partition("-")[0].lower()


def saved(profile: Profile, take: Path, outdir: Path) -> Profile:
    """Apply the new default only to a new project. Per-file corrections supersede old defaults."""
    from .profiles import BUILTIN, _locked

    key = "transcribe.language"
    if (
        profile.get(key) != "auto"
        or profile.source.get(key) != str(BUILTIN / "base.toml")
        or key in profile.made
        or _locked([key], profile.get("locks") or [])
        or (take / "_rushes" / "languages.json").is_file()
    ):
        return profile

    run = outdir.parent.parent if outdir.parts[-2:] in (("work", "storyboard"), ("work", "draft")) else outdir
    # A fixed speech language from Setup belongs only to projects created after that choice.
    # It comes last so an existing run, an explicit taste and per-file corrections always win.
    start = take / "_rushes" / "start.json"
    for path, keys in (
        (run / "state.json", ("profile_values", key)),
        (run / "work/storyboard/proposal.json", ("made", "style", key)),
        (run / "work/draft/state.json", ("profile_values", key)),
        (start, ("language",)),
    ):
        if not path.is_file() or path.is_symlink() or (path == start and path.parent.is_symlink()):
            continue
        try:
            data = json.loads(read_text_shared(path))
            if path == start and (not isinstance(data, dict) or data.get("schema") != "rushes.start/1"):
                continue
            for part in keys:
                data = data.get(part) if isinstance(data, dict) else None
        except (OSError, ValueError, RecursionError):
            continue
        if data == "auto":
            break
        if tag(data):
            return replace(profile, values={**profile.values, key: data}, source={**profile.source, key: path.name})
    return profile


def choices(take: Path) -> dict[str, str]:
    """File-specific corrections made in Studio, independent of the interface language."""
    path = take / "_rushes" / "languages.json"
    from .contract import RushesError

    if not path.is_file():
        return {}
    try:
        if not path.is_symlink() and not path.parent.is_symlink():
            values = json.loads(read_text_shared(path))
            if isinstance(values, dict) and all(tag(v) for v in values.values()):
                return values
    except (ValueError, OSError):
        pass
    raise RushesError("bad_input", "The saved speech languages could not be read.", fix="Check _rushes/languages.json.")


def using(ctx: Ctx, language: str) -> Ctx:
    """Keep the multilingual model that was offered for automatic recognition, so nothing more is downloaded. English is
    read by the English model when it is already here: it hears a doubled word the other one leaves out."""
    # loaded by name: which models are on this computer is no part of what the cut stage is made of
    cached = importlib.import_module(".speech_model", __package__).cached
    out = copy.copy(ctx)
    get = ctx.profile.get
    english = (
        base(language) == "en"
        and bool(get("transcribe.english_only", True))
        and (model := str(get("transcribe.model", "small") or "small")) in ENGLISH_ONLY
        and cached(f"{model}.en")
    )
    values = {**ctx.profile.values, "transcribe.language": language, "transcribe.english_only": english}
    out.profile = replace(ctx.profile, values=values)
    return out


def for_file(ctx: Ctx, name: str) -> Ctx:
    if ctx.p("transcribe.language", "en") == "auto" and (choice := choices(ctx.take).get(name)):
        return using(ctx, choice)
    return ctx


def decision(requested: str, detected: str = "", confidence: float | None = None) -> dict:
    detected = tag(detected)
    confirmed = tag(requested)
    if requested == "auto" and (confidence is None or MIN_CONFIDENCE <= confidence <= 1):
        confirmed = detected
    return dict(requested=requested, detected=detected, confirmed=confirmed, confidence=confidence)


def sidecar(path: Path, requested: str) -> dict:
    """Imported words may carry a label. Never infer English from an unlabelled subtitle."""
    info = decision(requested)
    if requested == "auto" and path.suffix.lower() == ".json":
        data = json.loads(read_text_shared(path))
        if isinstance(data, dict):
            info["confirmed"] = tag(data.get("language"))
    if requested == "auto" and path.suffix.lower() in (".srt", ".vtt"):
        info["confirmed"] = tag(path.stem.rpartition(".")[2]) if "." in path.stem else ""
        if path.suffix.lower() == ".vtt":
            header = read_text_shared(path).split("\n\n", 1)[0]
            if match := re.search(r"(?im)^Language:[ \t]*(\S+)", header):
                declared = tag(match[1])
                if info["confirmed"] and declared.lower() != info["confirmed"].lower():
                    declared = ""
                info["confirmed"] = declared
    return info


def labelled_subtitle(stem: Path) -> Path | None:
    """Accept one language for a file. Never silently pick a translation among several."""
    if not stem.parent.is_dir():
        return None
    candidates = sorted(
        p
        for p in stem.parent.iterdir()
        if p.suffix in (".srt", ".vtt")
        and p.stem.startswith(stem.name + ".")
        and tag(p.stem[len(stem.name) + 1 :])
        and p.is_file()
    )
    labels = {p.stem for p in candidates}
    return candidates[0] if len(labels) == 1 else None


def common(files: dict[str, dict]) -> str:
    """One label only if all speaking files agree."""
    labels = {item["confirmed"] for item in files.values() if not item.get("silent")}
    return labels.pop() if len(labels) == 1 else ""


def confirmed(ctx: Ctx) -> str:
    path = ctx.w("transcribe.json")
    record = read_artifact(path, "transcribe") if path.is_file() else {}
    if "confirmed" in record:
        return tag(record["confirmed"])
    requested = str(ctx.p("transcribe.language", "en"))
    if requested == "auto":
        return tag(record.get("language", "en" if record else ""))  # legacy runs predate the language field
    return tag(requested)


def english_conflict(words: list[dict]) -> bool:
    """A guessed language must not enable English cuts against another writing system.

    This is a veto, never a text-based choice of language.
    """
    import unicodedata

    letters = [c for word in words for c in word["w"] if c.isalpha()]
    if any("LATIN" not in unicodedata.name(c, "") for c in letters) or any(c in "¿¡" for word in words for c in word["w"]):
        return True
    # Short repeated phrases are particularly easy to misclassify. Never
    # discard a repeat on a model guess alone without evidence of English.
    tokens = re.findall(r"[^\W\d_]+", " ".join(w["w"] for w in words).casefold())
    return len(set(tokens)) < len(tokens) and ENGLISH_EVIDENCE.isdisjoint(tokens)


def of_script(text: str) -> str:
    """The language of a script Rushes has spoken itself: English with two words only English has, otherwise unknown."""
    only_english = {"the", "and", "you", "your", "this", "that", "with", "they", "have"}
    found = only_english.intersection(re.findall(r"[^\W\d_]+", text.casefold()))
    return "en" if len(found) >= 2 and not english_conflict([{"w": w} for w in text.split()]) else ""


NAMES = {
    "en": "English",
    "es": "Spanish",
    "pt": "Portuguese",
    "hi": "Hindi",
    "ar": "Arabic",
    "id": "Indonesian",
    "ru": "Russian",
    "ja": "Japanese",
    "fr": "French",
    "ko": "Korean",
    "tr": "Turkish",
    "zh": "Chinese",
    "de": "German",
    "it": "Italian",
}


def describe(files: dict[str, dict]) -> str:
    """One explanation per edit, even for several clips."""
    speaking = [item for item in files.values() if not item.get("silent")]
    if not speaking:
        return ""
    language = common(files)
    if language:
        name = NAMES.get(base(language), language)
        if language != base(language):
            name += f" ({language})"
        line = name + (", heard automatically." if all(d["detected"] for d in speaking) else ".")
        if base(language) == "en":
            return line
    else:
        line = "The speech language is unclear or differs between recordings."
    return (
        f"{line} Rushes captions the speech and keeps all takes, including fillers and repeats. Only English has automatic cuts. "
        "To correct the language, read again with --set transcribe.language=es (replace es with your language code)."
    )
