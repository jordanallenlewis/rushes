"""Reviewed local models and this computer's choices. No probes, model loads or network access.

The model ID is the name understood by the engine. A registry pin covers every file, including helpers.
Missing versions remain preferences. Only an explicit choice after a successful trial can replace one.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from . import lan, models, settings
from .cache import read_text_shared

JOBS = {
    "speech": "Turn speech into text",
    "align": "Time each word",
    "face": "Find faces",
    "landmarks": "Find eyes, mouth and pose",
    "matte": "Separate a person in video",
    "thumbnail": "Separate a person in a thumbnail",
    "depth": "Estimate distance",
    "audiotag": "Recognize sounds",
}
# These jobs have no independent choice of downloadable weights. Keep the tool and its switches in charge.
TOOLS = {
    "writing": ("Write titles and a storyboard", "AI services"),
    "pictures": ("Understand pictures", "AI services"),
    "search": ("Search pictures", "SigLIP 2"),
    "voice": ("Read a line aloud", "Your speech program"),
    "image": ("Make a picture", "Your picture service"),
    "video": ("Make a clip", "WanGP"),
    "music": ("Make music", "WanGP"),
    "detect": ("Detect speech", "Silero with Whisper"),
    "clean": ("Clean up sound", "DeepFilterNet or FFmpeg"),
    "read": ("Read screen text", "RapidOCR or Tesseract"),
    "quality": ("Check video quality", "FFmpeg"),
}


@dataclass(frozen=True)
class Model:
    job: str
    engine: str
    model: str
    variant: str
    name: str
    licence: str
    revision: str
    size: int
    module: str
    family: str = ""  # only families the worker protocol can run
    english: bool = False
    source: str = ""

    def choice(self, computer: str = "") -> dict[str, str]:
        return dict(engine=self.engine, model=self.model, variant=self.variant, revision=self.revision, computer=computer)


def revision(entry: dict) -> str:
    """A content revision for single files and sets (including a change to just one helper)."""
    files = sorted((f["name"], f["size"], f["sha256"]) for f in entry["files"])
    return hashlib.sha256(json.dumps(files).encode()).hexdigest()


def catalogue() -> list[Model]:
    from .speech_files import MODEL_REVISIONS, SIZES  # noqa: PLC0415
    from .versions import selected  # noqa: PLC0415

    registry = {m["id"]: m for m in models.load() if m["tier"] == "core" and not m.get("unavailable")}
    result = []
    for mid, pin in MODEL_REVISIONS.items():
        if mid == "turbo":
            continue
        size = SIZES[mid]
        if updated := selected("speech/" + mid, listing=True):
            pin = updated[1]["version"]
            size = sum(f["size"] for f in updated[1]["files"])
        english = mid.endswith(".en")
        name = {"large-v3": "Large v3", "large-v3-turbo": "Turbo"}.get(mid, mid.removesuffix(".en").title())
        variant = "English" if english else "Multilingual"
        result.append(
            Model(
                "speech",
                "asr/faster-whisper",
                mid,
                variant,
                f"{name} {variant}",
                "MIT",
                pin,
                size,
                "faster_whisper",
                "asr",
                english,
                "Hugging Face",
            )
        )

    def add(job: str, engine: str, mid: str, name: str, variant: str = "", family: str = "") -> None:
        if mid not in registry:
            return
        entry = registry[mid]
        size = sum(f["size"] for f in entry["files"])
        module = "mediapipe" if mid.startswith("mediapipe-") else "onnxruntime"
        sources = {urlsplit(f.get("url", "")).hostname for f in entry["files"]}
        source = ", ".join(sorted(s for s in sources if s))
        result.append(
            Model(
                job, engine, mid, variant, name, entry["licence"], revision(entry), size, module, family, job == "align", source
            )
        )

    add("align", "ctc", "wav2vec2-base-960h-onnx", "wav2vec2")
    add("face", "face/yunet", "yunet", "YuNet")
    add("face", "face/mediapipe", "mediapipe-face-detector", "BlazeFace")
    add("landmarks", "mediapipe", "mediapipe-face-landmarker", "Face Landmarker")
    for job in ("matte", "thumbnail"):
        for variant, label in (("general-lite", "General Lite"), ("portrait", "Portrait"), ("hr-matting", "HR Matting")):
            add(job, "matte/birefnet", f"birefnet-{variant}", f"BiRefNet {label}", variant, "matte")
        add(job, "matte/mediapipe", "mediapipe-selfie-multiclass", "MediaPipe Multiclass", "multiclass")
        add(job, "matte/mediapipe", "mediapipe-selfie-segmenter", "MediaPipe Selfie", "selfie")
    add("depth", "depth/vda-small", "video-depth-anything-small-onnx", "Video Depth Anything Small", family="depth")
    add("audiotag", "audiotag/ced-base", "ced-base-onnx", "CED-Base", family="audiotag")
    return result


def enabled(profile, job: str) -> bool:
    """Choosing weights never opts a person into a job."""
    get = profile.get
    skipped = get("stages.skip", [])
    if stage(job) in skipped:
        return False
    if job in ("speech", "align"):
        return get("transcribe.engine") != "none" and (
            get("transcribe.align") != "none" if job == "align" else get("transcribe.engine") != "sidecar"
        )
    if job == "matte":
        return bool(get("matte.enabled"))
    if job == "thumbnail":
        return get("thumbnails.count", 0) > 0 and get("thumbnails.style") == "face"
    if job == "depth":
        return bool(get("bokeh.enabled")) and get("depth.engine") != "depth/flat"
    if job == "landmarks":
        return bool(get("skin.enabled")) or enabled(profile, "thumbnail")
    return get(f"{job}.engine", "auto") not in ("none", "off", f"{job}/none")


def stage(job: str) -> str:
    return {
        "speech": "transcribe",
        "align": "transcribe",
        "face": "analyze",
        "landmarks": "analyze",
        "thumbnail": "thumbnails",
        "depth": "bokeh",
    }.get(job, job)


def path() -> Path:
    return settings.path().with_name("local-models.toml")


def _validate(data: dict) -> dict:
    if data.get("version") != 1 or set(data) - {"version", "languages", "choices"}:
        raise ValueError("This version of Rushes cannot read these local model choices.")
    languages = data.setdefault("languages", [])
    choices = data.setdefault("choices", {})
    if not isinstance(languages, list) or not all(isinstance(v, str) and re.fullmatch("[a-z]{2,3}", v) for v in languages):
        raise ValueError("Choose the languages you usually speak.")
    if not isinstance(choices, dict) or choices.keys() - JOBS.keys():
        raise ValueError("Choose a job that uses local models.")
    for value in choices.values():
        if (
            not isinstance(value, dict)
            or set(value) != {"engine", "model", "variant", "revision", "computer"}
            or not all(
                isinstance(v, str) and re.fullmatch(r"[\w.-]+(?:/[\w.-]+)?" if k == "engine" else r"[\w.:-]{0,150}", v)
                for k, v in value.items()
            )
            or not all(value[k] for k in ("engine", "model", "revision"))
        ):
            raise ValueError("This local model choice is incomplete.")
    return data


def read() -> dict:
    """An absent job means automatic. Keep reading old manual revisions even after a registry update."""
    try:
        return _validate(tomllib.loads(read_text_shared(path(), encoding="utf-8")))
    except FileNotFoundError:
        return _validate({"version": 1})


def save(job: str = "", model: Model | None = None, computer: str = "", *, languages: list[str] | None = None) -> None:
    """Merge under the lock. An explicit reset removes just this job's manual choice."""
    with lan.locked(path()):
        data = read()
        choices = data["choices"]
        if job and model is None:
            choices.pop(job, None)
        elif model is not None:
            if job != model.job or model not in catalogue():
                raise ValueError("That model is no longer available for this job.")
            choices[job] = model.choice(computer)
        if languages is not None:
            data["languages"] = list(dict.fromkeys(languages))
        _validate(data)
        text = f"version = 1\nlanguages = {json.dumps(data['languages'])}\n"
        for key, row in sorted(choices.items()):
            text += f"\n[choices.{key}]\n" + "".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in row.items())
        lan._write_private(path(), text.encode())
