"""What a computer of the device mesh is ready for, what it misses, and the download of that (docs/how-to/two-computers.md,
"Check for missing parts").

Two computers exchange ids, sizes and states only. What a part is called, what it does, its licence, how to get it and why
a download stopped are this computer's own words, and what is downloaded is chosen by id from Rushes' own pinned list.

Invariants:
- Only parts of the pinned list are downloaded, and one that does not match its hash is not kept. Test: tests/test_readiness.py::test_disk_and_hash
- No text of the other computer is shown. Test: tests/test_readiness.py::test_no_text_of_the_other_computer_is_shown
- A full disk pauses a download, keeps what arrived and goes on by itself. Test: tests/test_readiness.py::test_a_full_disk_pauses_and_goes_on
- A pause chosen here waits for Resume or Cancel and releases the download lock. Test: tests/test_readiness.py::test_studio_pause
- Nothing is downloaded for another computer before the owner of this one allowed it here. Test: tests/test_readiness.py::test_allowed_once_is_enough_to_try_again
- Explicit choices are checked on the destination and wait for its own work. Test: tests/test_choice_preparation.py::test_approval_waits_for_the_destination
- A paired worker needs the speech files before an edit can run there. Test: tests/test_readiness.py::test_workers_do_not_download_speech_on_first_use
"""

from __future__ import annotations

import contextlib
import errno
import functools
import http.client
import importlib.util
import json
import os
import platform
import re
import secrets
import sys
import threading
import time
import urllib.error
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__, deps, filters, hardware, models, workers
from .cache import RunLock
from .contract import RushesError
from .models import available
from .util import log

if TYPE_CHECKING:
    from .model_choices import Model

TASKS = {
    "matte/birefnet": "Separate a person",
    "skin/torch": "Smooth skin",
    "bokeh/torch": "Blur the background",
    "asr/faster-whisper": "Turn speech into text",
    "depth/vda-small": "Measure depth",
    "audiotag/ced-base": "Recognise sounds",
    "matte_finish/tiles": "Finish edges on the processor",
    "encode/ffmpeg": "Export video",
}
ALIGN = "align/words"  # no engine and never sent to another computer: only this one's own list has it
PACKAGES = {
    "ffmpeg": ("FFmpeg", "", ""),
    "onnxruntime": ("Picture tools", "onnxruntime", "matte"),
    "mediapipe": ("Face tracking", "mediapipe", "face"),
    "pytorch": ("Graphics filters", "torch", "gpu"),
    "faster-whisper": ("Speech tools", "faster_whisper", "asr"),
    "ctranslate2": ("Speech processing", "ctranslate2", "asr"),
    "nvidia-cuda-libraries": ("NVIDIA support", "", "cuda"),
}
LABELS = {
    "yunet": "Face detection",
    "mediapipe-face-detector": "Face detection",
    "mediapipe-face-landmarker": "Face landmarks",
    "mediapipe-selfie-multiclass": "Skin detection",
    "video-depth-anything-small-onnx": "Depth",
    "ced-base-onnx": "Sound recognition",
    "wav2vec2-base-960h-onnx": "Word timing",
}
NVIDIA = "nvidia-cuda-libraries"
SEPARATES = "Separates you from the background"
DOES = {  # what a part is good for, to somebody who never heard its name; every other model is one that separates
    "ffmpeg": "Reads footage and writes the finished video",
    "yunet": "Finds faces so captions can stay clear",
    "mediapipe-face-detector": "Finds faces so captions can stay clear",
    "onnxruntime": "Runs the models that work on the picture",
    "mediapipe": "Follows a face through the picture",
    "pytorch": "Smooths skin and blurs the background on the graphics card",
    "faster-whisper": "Turns speech into text",
    "ctranslate2": "Runs the speech model",
    NVIDIA: "Runs the models on the graphics card instead of the processor",
    "mediapipe-face-landmarker": "Finds the face, for smoother skin",
    "mediapipe-selfie-multiclass": "Tells skin from hair and clothes",
    "video-depth-anything-small-onnx": "Measures how far away things are, for the blur behind you",
    "ced-base-onnx": "Recognises laughter, applause and music",
    "wav2vec2-base-960h-onnx": "Finds where every word starts and ends, for cleaner cuts",
}
ACTIVE = ("waiting", "downloading", "paused")
ENDED = ("done", "failed", "declined")
PAUSE_S = (5.0, 10.0, 30.0)  # a paused download looks at the disk again after each of these, the last one again and again
QUIET_S = 600.0  # after Not now, this long before the same computer may ask again
LOOK_S = 2.0  # while files arrive, the free space is looked at this often
# Every sentence about a request that goes from one computer to the other. The one that receives it shows only these.
SAY = {
    "checking": "The available tasks are not known yet. You can try again shortly.",
    "wait": "Too many checks. Try again shortly.",
    "soon": "Please wait five seconds before trying again.",
    "choose": "Choose only missing models for this computer.",
    "unknown": "Unknown or restricted part.",
    "other": "Another request is in progress. Try again later.",
    "here": "Add the graphics filters on the computer itself.",
    "gone": "Sharing stopped or pairing removed.",
    "busy": "A job is running. Try again when it finishes.",
    "full": "Not enough disk space. Free some space and try again.",
    "expired": "Approval expired. Try again.",
    "no": "The owner chose Not now.",
    "later": "The owner chose Not now. Ask again in ten minutes, or let them allow it there under Hardware.",
    "ended": "The owner stopped the download.",
    "withdrawn": "Request cancelled.",
    "cancelled": "Download cancelled.",
    "failed": "Download failed or the file did not pass verification. Try again.",
    "locked": "Another download is running. Try again later.",
    "broken": "The download was interrupted. What has arrived is kept, so trying again goes on from there.",
}
AFTER = "Paused: this computer works on an edit. The download goes on by itself after it."
UNSAID = "That computer did not do it. Open Hardware there: it says why."
UPDATES = {
    "menu": "You can check for updates in Settings on that computer.",
    "package": "Install the latest Rushes .deb with the package manager and reopen Rushes.",
    "installer": "Download and run the latest Rushes installer for that computer.",
    "python": "Run python -m pip install -U 'rushes[serve,lan]' and restart Rushes.",
}
_LOCK = threading.Lock()
_GOING: dict[int, list[str]] = {}  # each download of this process, paused ones too -> its models


@functools.lru_cache(maxsize=1)
def _probe(minute: int) -> tuple[dict, dict, dict]:
    from .worker import worker_engines  # noqa: PLC0415

    filters.sync()
    engines = worker_engines(list(TASKS))
    caps = hardware.detect(accel="cpu")  # the encoder and vendor lists do not need Vulkan
    working = caps["ffmpeg"].get("working_encoders", {})
    backends = {eid: [b for b in e.manifest.backends if e.probe(b)] for eid, e in engines.items() if eid != "encode/ffmpeg"}
    backends["encode/ffmpeg"] = [b for b, encoders in hardware.ENCODERS.items() if any(working.get(e) for e in encoders.values())]
    if not caps["ffmpeg"]["present"] or not caps.get("tools", {}).get("ffprobe", True):
        backends["encode/ffmpeg"] = []
    else:
        backends["encode/ffmpeg"].append("cpu")
    memory = {b: hardware.gpu_vram_gb(b) for b in backends.get("matte/birefnet", []) if b != "cpu"}
    return backends, caps.get("gpus") or {}, memory


def probe() -> tuple[dict, dict, dict]:
    with _LOCK:
        return _probe(int(time.monotonic() // 60))


@functools.cache
def licences() -> dict:
    return {c["id"]: c["licence"] for c in deps.load()}


def update_method() -> str:
    if os.getenv("RUSHES_DESKTOP"):
        return os.getenv("RUSHES_UPDATE_METHOD", "installer")
    return "python"


def update_notice(side: str, method: str) -> dict:
    here = side == "this computer"
    older = "This computer" if here else "The paired device"
    step = UPDATES.get(method, UPDATES["installer"])
    return {
        "message": f"{older} runs the older version of Rushes.",
        "step": "You can check for updates in Settings here." if here and method == "menu" else step,
        "can_update": here and method == "menu",
    }


BLOCKS = {
    "driver": hardware.NO_NVIDIA_DRIVER,
    "previous": "The desktop app can only add software to its current engine. A different build is running.",
    "hidden": "CUDA_VISIBLE_DEVICES hides the graphics card from Rushes. Models run on the processor.",
    "arm": "Face tracking has no supported package for this system. Rushes can still find faces with YuNet.",
    "cuda": "NVIDIA support is installed, but this step cannot use the card. The driver may need an update.",
    "unsupported": "This build has no NVIDIA download for this computer. Models run on the processor.",
}


def filters_part(vendors: set, local: bool, *, driver_missing: bool = False) -> dict:
    """The graphics filters of the desktop app: a download on the computer itself, for a paired one to be read only. NVIDIA's
    libraries come with them, so their owner chooses them there, as with NVIDIA support."""
    if os.getenv("RUSHES_DESKTOP") == "external":
        refused = "The app cannot change this external engine. Its owner can add rushes[gpu] to its Python environment."
    elif os.getenv("RUSHES_DESKTOP") and os.getenv("RUSHES_MANAGED") != "1":
        refused = BLOCKS["previous"]
    elif "nvidia" in vendors and os.getenv("CUDA_VISIBLE_DEVICES", "0").strip() in ("", "-1"):
        refused = BLOCKS["hidden"]
    elif driver_missing:
        refused = BLOCKS["driver"]
    else:
        refused = filters.refusal(vendors)
    fix = refused or ("" if local else "Open Rushes there, then Hardware, and choose Add graphics filters.")
    licence = licences()[filters.ID]
    if not refused and "nvidia" in vendors:
        licence += ", with NVIDIA libraries under NVIDIA's own licence"
    return dict(
        id=filters.ID,
        name=PACKAGES[filters.ID][0],
        does=DOES[filters.ID],
        licence=licence,
        size=None if refused else filters.size(),
        download=local and not refused,
        finish=not refused,
        fix=fix,
    )


def manual(pid: str, method: str, graphics_mb: int, *, reason: str = "") -> dict:
    """A part no button downloads. ``finish``: something can be done about it on the computer that misses it."""
    name, _, extra = PACKAGES[pid]
    mb = graphics_mb if pid == NVIDIA and not reason else 0
    if reason in BLOCKS:
        fix = BLOCKS[reason]
    elif pid == "ffmpeg":
        if method == "python" or reason == "external":
            fix = "This engine needs both ffmpeg and ffprobe on its PATH. Your system’s FFmpeg package supplies them."
        else:
            fix = "FFmpeg is available in Hardware in the desktop app on the computer that needs it."
    elif method == "python" and not os.getenv("RUSHES_DESKTOP"):
        fix = f"The owner can run python -m pip install 'rushes[{extra}]' in the Rushes environment and restart Rushes."
    elif method == "python" or reason == "external":
        fix = f"The owner can add rushes[{extra}] to the external Python environment and restart Rushes."
    elif mb:
        fix = "In Hardware on the computer with the card, you can review the licence and install NVIDIA support."
    elif pid == NVIDIA:
        fix = "This engine cannot use NVIDIA for this step. Hardware on that computer shows the available options."
    else:
        fix = "This comes with the desktop engine. A new engine from the next app update can replace the missing files."
    return dict(
        id=pid,
        name=name,
        does=DOES[pid],
        licence=licences()[pid],
        size=mb * 10**6 if mb else None,
        download=False,
        finish=reason not in BLOCKS,
        fix=fix,
        **({"reason": reason} if reason else {}),
    )


def model_part(model: dict) -> dict:
    mid = model["id"]
    fix = ""
    if model["status"] == "unavailable":
        fix = "The publisher removed this file. Rushes has no verified replacement for it."
    elif model["tier"] != "core":
        fix = f"After reviewing the licence, the owner can choose to run rushes models fetch {mid} --accept-licence."
    return dict(
        id=mid,
        name=LABELS.get(mid, "Person separation"),
        does=DOES.get(mid, SEPARATES),
        size=model["size"],
        licence=model["licence"],
        download=not fix,
        finish=model["status"] != "unavailable",
        fix=fix,
    )


def speech_part(model: str = "small", *, automatic: bool = False) -> dict:
    from .speech_model import SIZES  # noqa: PLC0415

    return dict(
        id="faster-whisper",
        name="English speech model" if model.endswith(".en") else "Multilingual speech model",
        does="Turns speech into text",
        licence="MIT",
        size=SIZES.get(model),
        download=False,
        weights=True,
        finish=not automatic,
        fix="The first transcription downloads the speech model on this computer."
        if automatic
        else "Install the selected speech model in Settings under Local models.",
    )


def requirements(eid: str, backend: str, memory: dict, local: bool = False) -> tuple[list[str], list[str]]:
    from .engines.ports import required_models  # noqa: PLC0415
    from .stages.skin import LANDMARKER_MODEL, SEGMENTER_MODEL  # noqa: PLC0415
    from .worker import worker_engines  # noqa: PLC0415

    if eid == "skin/torch":
        return ["mediapipe", "pytorch"], [LANDMARKER_MODEL, SEGMENTER_MODEL]
    if eid == "bokeh/torch":
        return ["pytorch"], []
    if eid == "asr/faster-whisper":
        return ["faster-whisper", "ctranslate2"], []
    if eid in ("matte/birefnet", "depth/vda-small", "audiotag/ced-base"):
        with hardware.assume_device_memory(backend, memory.get(backend)):
            engine = worker_engines([eid])[eid]
            # this computer goes on with the models it has; a worker is asked for the one that fits its card
            params = engine.resolve_params({}, backend)[0] if local else {}
            return ["onnxruntime"], list(required_models(engine, params, backend))
    return [], []


def installed(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def speech_cached(model: str = "small") -> bool:
    """A new project needs the multilingual weights even on an English installation."""
    from .speech_model import cached  # noqa: PLC0415

    return cached(model)


def inventory(local: bool) -> dict:
    from . import model_decision, profiles, speech_model  # noqa: PLC0415
    from .align import MODEL_ID  # noqa: PLC0415

    # A worker answers general hardware questions without disclosing its owner's preferences.
    selected = model_decision.apply(profiles.load("base", overrides=["matte.enabled=true"])) if local else None
    choices = (selected.model_decisions or {}) if selected else {}
    speech = choices.get("speech", {}).get("model", "small")
    if selected and speech == "small" and selected.get("transcribe.language") == "en" and selected.get("transcribe.english_only"):
        speech = "small.en"
    backends, gpus, memory = probe()
    vendors = set(gpus)
    driver_missing = gpus.get("nvidia", {}).get("driver_missing", False)
    method = update_method()
    engine = os.getenv("RUSHES_DESKTOP")
    managed = os.getenv("RUSHES_MANAGED") == "1"
    visible = os.getenv("CUDA_VISIBLE_DEVICES", "0").strip() not in ("", "-1")
    graphics_mb = hardware.nvidia_download_mb() if "nvidia" in vendors and not driver_missing else 0

    def package(pid: str) -> dict:
        reason = ""
        if (
            pid == "mediapipe"
            and platform.system() in ("Windows", "Linux")
            and platform.machine().lower() in ("aarch64", "arm64")
        ):
            reason = "arm"
        elif pid == NVIDIA and not visible:
            reason = "hidden"
        elif pid == NVIDIA and driver_missing:
            reason = "driver"
        elif engine == "external":
            reason = "external"
        elif engine and not managed:
            reason = "previous"
        elif pid == NVIDIA and engine and not graphics_mb:
            reason = "cuda" if engine == "cuda" else "unsupported"
        return manual(pid, method, graphics_mb, reason=reason)

    parts: dict[str, dict] = {}
    tasks = []
    registry = {m["id"]: m for m in models.listing()}
    for eid, name in TASKS.items():
        offered = backends.get(eid, [])
        gpu = next((b for b in offered if b != "cpu"), "")
        cpu = eid in workers.PROCESSOR_ENGINES or local
        supported = {"nvidia", "apple", "amd", "intel"}
        if eid.startswith("asr/"):
            supported = {"nvidia"}
        elif eid.endswith("/torch"):
            supported.discard("intel")
        possible = cpu or bool(gpu) or bool(vendors & supported)
        packages, weights = requirements(eid, gpu or ("cuda" if not local and "nvidia" in vendors else "cpu"), memory, local)
        missing = []
        if possible:
            if eid == "encode/ffmpeg" and eid in backends and not offered:
                parts["ffmpeg"] = package("ffmpeg")
                missing.append("ffmpeg")
            for pid in packages:
                if pid == "pytorch" and local and not vendors:
                    continue
                if not installed(PACKAGES[pid][1]):
                    app = pid == filters.ID and method != "python"
                    parts[pid] = filters_part(vendors, local, driver_missing=driver_missing) if app else package(pid)
                    missing.append(pid)
            if (
                eid == "asr/faster-whisper"
                and "faster-whisper" not in missing
                and not (speech_cached() if speech == "small" else speech_cached(speech))
            ):
                automatic = local and not choices.get("speech", {}).get("computer") and speech_model.auto_fetch(speech)
                parts["faster-whisper"] = speech_part(speech, automatic=automatic)
                missing.append("faster-whisper")
            if eid == "matte/birefnet" and choices.get("matte", {}).get("engine") == eid:
                weights = [choices["matte"]["model"]]
            for mid in weights:
                m = registry[mid]
                if m["status"] != "fetched":
                    parts[mid] = model_part(m)
                    missing.append(mid)
            if "nvidia" in vendors and not gpu and packages and "pytorch" not in packages:
                parts[NVIDIA] = package(NVIDIA)
                if not local or "cpu" not in offered:
                    missing.append(NVIDIA)
            # The local processor already does this step. Keep offering the acceleration
            # and, when face models are missing too, keep them grouped with the filters.
            if local and "cpu" in offered and missing == [filters.ID]:
                missing.clear()
        ready = gpu or (cpu and "cpu" in offered)
        state = "missing" if missing else "ready" if ready else "unavailable"
        tasks.append(dict(id=eid, name=name, state=state, missing=missing))
    if local:
        # Local font packs are offered for the current recording. They don't affect
        # readiness to help another machine or require a hardware task.
        for mid, model in registry.items():
            if mid.startswith("noto-") and model["status"] != "fetched":
                parts[mid] = model_part(model) | {"name": model["name"], "does": "Draws captions in the preview and video"}
        detectors = [
            registry[mid]
            for mid, module in (("yunet", "onnxruntime"), ("mediapipe-face-detector", "mediapipe"))
            if mid in registry and installed(module)
        ]
        if detectors and not any(m["status"] == "fetched" for m in detectors):
            detector = detectors[0]
            mid = detector["id"]
            parts[mid] = model_part(detector)
            tasks.append(dict(id="face", name="Find faces", state="missing", missing=[mid]))
        missing = [] if installed("onnxruntime") else ["onnxruntime"]
        if missing:
            parts["onnxruntime"] = package("onnxruntime")
        if (m := registry.get(MODEL_ID)) and m["status"] != "fetched":
            parts[MODEL_ID] = model_part(m)
            missing.append(MODEL_ID)
        tasks.append(
            dict(id=ALIGN, name="Find every word's exact place", state="missing" if missing else "ready", missing=missing)
        )
    out: dict[str, Any] = dict(
        version=__version__, method=method, graphics_mb=graphics_mb, tasks=tasks, parts=list(parts.values())
    )
    if not local:
        from .worker import worker_engines  # noqa: PLC0415

        out["engines"] = {eid: {"version": e.manifest.version} for eid, e in worker_engines(list(TASKS)).items()}
    out["summary"] = summary(tasks, out["parts"])
    if local and managed and filters.ready() is not None:
        out["added"] = [dict(id=filters.ID, name=PACKAGES[filters.ID][0], size=filters.size())]
    return out


def _list(names: list[str]) -> str:
    names = [n[:1].lower() + n[1:] for n in names]
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)


def summary(tasks: list[dict], parts: list[dict]) -> dict:
    """In one or two sentences whether a computer is ready to help, and with what. ``state``: ``ready``, ``partly`` or
    ``not`` (parts are missing), or ``none`` (its hardware does none of this work)."""
    by_id = {p["id"]: p for p in parts}
    can, lacks = [], []
    for t in tasks:
        missing = [by_id[i] for i in t["missing"] if i in by_id]
        # A part that comes by itself with the first use holds nothing up; one that never runs there is no missing part.
        if t["state"] == "ready" or (missing and all(p.get("weights") and not p["finish"] for p in missing)):
            can.append(t["name"])
        elif t["state"] == "missing" and all(p["download"] or p["finish"] or p.get("weights") for p in missing):
            lacks.append(t["name"])
    if can and not lacks:
        return dict(state="ready", text=f"Ready to help. It can {_list(can)}.")
    if can:
        return dict(state="partly", text=f"Partly ready. It can {_list(can)}. Parts are missing to {_list(lacks)}.")
    if lacks:
        return dict(state="not", text=f"Not ready yet. Parts are missing to {_list(lacks)}.")
    return dict(state="none", text="It cannot help with these steps: its hardware does not run them.")


def _ids(ids: Any) -> None:
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 16
        or any(not isinstance(i, str) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Choose one or more different models.")


def validate(ids: Any) -> None:
    _ids(ids)
    allowed = {m["id"] for m in models.load() if m["tier"] == "core" and not m.get("unavailable")} | {filters.ID}
    if not set(ids) <= allowed:
        raise ValueError(SAY["unknown"])


def choice_id(m: Model) -> str:
    """An installer ID. All aliases of one speech release use its pinned ID."""
    from . import speech_model  # noqa: PLC0415

    return speech_model.entry(m.model)["id"] if m.job == "speech" else m.model


def _choices(ids: Any, *, paired: bool) -> dict[str, Model]:
    from . import model_choices  # noqa: PLC0415
    from .engines.ports import is_permissive  # noqa: PLC0415

    _ids(ids)
    known = {choice_id(m): m for m in model_choices.catalogue() if (not paired or m.family) and is_permissive(m.licence)}
    if not set(ids) <= known.keys():
        raise ValueError(SAY["unknown"])
    return {mid: known[mid] for mid in ids}


def _choice_parts(ids: list[str], owner: Preparation) -> list[dict]:
    """Use the destination's own engine offers, memory allowance and verified files. No address travels."""
    from . import model_advice, model_choices, model_devices, origin, settings  # noqa: PLC0415

    if origin.guarded():
        raise ValueError(SAY["unknown"])
    selected = _choices(ids, paired=owner.worker is not None)
    device = owner.model_reading(owner.worker.health()) if owner.worker else model_devices.local(settings.read())
    if not device:
        raise ValueError(SAY["checking"])
    parts = []
    for mid, m in selected.items():
        backends = [b for b in device.get("engines", {}).get(m.engine, []) if model_advice.fits(m, device, b)]
        if not backends or m.model in device["installed"]:
            raise ValueError(SAY["choose"])
        part = dict(id=mid, name=m.name, does=model_choices.JOBS[m.job], size=m.size, licence=m.licence, download=True)
        if m.job == "speech":
            part["speech"] = m.model
        elif m.engine == "matte/birefnet" and backends == ["cuda"]:
            part["workspace"] = m.size
        parts.append(part)
    return parts


def _kept(part: dict) -> dict[str, int]:
    """Resume progress includes complete helper files as well as any interrupted one."""
    from . import speech_model  # noqa: PLC0415

    mid = part["id"]
    entry = speech_model.entry(part["speech"]) if "speech" in part else models._entry(mid, None)
    return {f["name"]: f["size"] - models.remaining(mid, registry=[{**entry, "files": [f]}]) for f in entry["files"]}


class Refused(ValueError):
    """Safe to show at either end of a pair."""


class Stopped(Refused):
    """The person stopped the download: nothing of it stays."""


class Held(Exception):
    """Leave the network and file locks before waiting for the owner."""


class Busy(Refused):
    """This computer works on an edit now."""


class Full(Refused):
    """The disk has no room for the rest: ``need`` more bytes."""

    def __init__(self, need: int):
        super().__init__(f"The download needs {models.amount(need)} more disk space. You can free some space and try again.")
        self.need = need


def paused(need: int, where: str) -> str:
    more = f"{models.amount(need)} more" if need else "more"
    return f"The disk is full. The download will resume when {more} space is free on {where} computer."


def disk_full(e: BaseException) -> bool:
    return getattr(e.__cause__ or e, "errno", None) in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))


class Preparation:
    """The download of missing parts on this computer, one at a time. Another computer only asks (``pair``): the owner of
    this one decides each request here (`decide`), or once for all paired computers (`allow_all`, kept in a file beside
    the pairs). A request that was allowed and did not finish may be asked again without a second question."""

    def __init__(self, worker: Any = None, *, activate_if_idle: Any = None):
        from .worker import _Reading  # noqa: PLC0415

        self.worker = worker
        self._inventory = _Reading()
        self._models = _Reading()
        self.activate_if_idle = activate_if_idle
        self.lock = threading.RLock()
        self.automatic = False
        self.job: dict = {}
        self.last: dict = {}
        self.notify = log
        self.audit = log
        self.reads: dict[str, tuple[float, int]] = {}
        self.allowed: dict[str, set[str]] = {}  # pair -> what the owner allowed it, until that is here
        self.refused: dict[str, float] = {}  # pair -> when the owner chose Not now
        self.kept: Path | None = None  # where `allow_all` is kept
        self.known: set[str] | None = None  # the pairs `allow_all` was said for, and those that joined them
        self.wake = threading.Event()  # a paused download looks again now

    def keep(self, f: Path) -> None:
        """Take up what the owner said before (`allow_all`)."""
        from . import lan  # noqa: PLC0415

        doc = lan._read_json(f)  # noqa: SLF001
        said = doc if isinstance(doc, dict) else {}
        pairs = said.get("pairs")
        with self.lock:
            self.kept = f
            self.known = {p for p in pairs if isinstance(p, str)} if isinstance(pairs, list) else set()
            self.automatic = said.get("allow") is True
            if not self.standing():
                with contextlib.suppress(OSError):
                    f.unlink(missing_ok=True)

    def standing(self) -> bool:
        """Whether the owner's one answer still holds. It is for the devices that were paired when it was given and those
        that joined them, and ends with the last of them: one that is paired after that asks first."""
        with self.lock:
            if not self.automatic or not self.worker:
                return self.automatic
            now = self._paired()
            before = now if self.known is None else self.known
            if now is None or before is None or now == before:
                self.known = before
            elif before and not now & before:
                with contextlib.suppress(Refused):
                    self.allow_all(False)
            else:
                self.known = now
                with contextlib.suppress(Refused):
                    self._save()
            return self.automatic

    def _paired(self) -> set[str] | None:
        """The paired computers now; None when their file cannot be read at this moment, which says nothing."""
        from . import lan  # noqa: PLC0415

        now = {p["id"] for p in self.worker.pairing.pairs()}
        if not now and self.kept is not None:
            try:
                lan.read_doc(self.kept.with_name("pairs.json"))
            except OSError:
                return None
            now = {p["id"] for p in self.worker.pairing.pairs()}
        return now

    def _save(self) -> None:
        from . import lan  # noqa: PLC0415

        if self.kept is None:
            return
        try:
            if self.automatic:
                doc = {"allow": True, "pairs": sorted(self.known or ())}
                lan._write_private(self.kept, json.dumps(doc).encode())  # noqa: SLF001
            else:
                self.kept.unlink(missing_ok=True)
        except OSError as e:
            raise Refused(f"This choice holds until Rushes closes. It could not be saved ({e.strerror or e}).") from e

    def allow_all(self, on: bool) -> None:
        """The owner's one answer for every paired computer. Off also takes back what was allowed one by one."""
        with self.lock:
            self.automatic = on
            self.known = {p["id"] for p in self.worker.pairing.pairs()} if on and self.worker else None
            if on:
                self.refused.clear()
            else:
                self.allowed.clear()
                if self.job.get("state") in ("downloading", "paused"):
                    self.cancel()
            self._save()

    def poll(self, pair: str) -> dict:
        with self.lock:
            now = time.monotonic()
            start, count = self.reads.get(pair, (now, 0))
            if now - start >= 10:
                start, count = now, 0
            if count >= 24:
                raise TimeoutError(SAY["wait"])
            self.reads[pair] = (start, count + 1)
        return self.report(pair)

    def model_reading(self, health: dict) -> dict:
        from . import model_devices  # noqa: PLC0415

        offered = health["engines"]
        if not offered or "models" in health.get("checking", ()):
            return {}
        return self._models.get(offered, lambda: model_devices.worker_reading(offered))

    def _parts(self, pair: str) -> dict:
        if pair and self.worker is not None:
            return self._inventory.get({}, lambda: inventory(False))
        return inventory(self.worker is None)

    def report(self, pair: str = "") -> dict:
        # Only the public inventory can be shared. Attach the requesting pair's current job below.
        result: dict = self._parts(pair).copy() or dict(version=__version__, checking=True, tasks=[], parts=[], summary={})
        if pair:
            for part in result["parts"]:
                part.pop("fix", None)
                part.pop("does", None)
            result.pop("summary")  # the other computer says all of it in its own words
        with self.lock:
            job = self.snapshot()
            if job.get("state") and job["pair"] == pair:
                result["job"] = {k: job[k] for k in ("state", "message", "done", "total", "need")}
                if job.get("choices"):
                    result["job"].update(key=job["key"], files=dict(job["files"]))
                    if job.get("manual") and job["state"] == "paused":
                        result["job"]["manual"] = True
                if not pair:
                    result["job"]["manual"] = job.get("manual", False)
                    result["job"]["current"] = job.get("current", "")
                    if job.get("cancelled"):
                        result["job"]["state"] = "cancelled"
                        result["job"]["message"] = SAY["cancelled"]
                if job["state"] == "failed" and not job.get("choices"):
                    missing = {p["id"] for p in result["parts"] if p["download"]}
                    result["job"]["ids"] = [i for i in job["ids"] if i in missing]
        return result

    def snapshot(self) -> dict:
        with self.lock:
            if self.job.get("state") == "waiting" and time.monotonic() >= self.expires:
                self._state("failed", SAY["expired"])
            return self.job.copy()

    def downloading(self) -> bool:
        """The app can restart over a paused transfer, but not a pending filter activation."""
        with self.lock:
            return self.job.get("state") == "downloading" or bool(self.job.get("activating"))

    def _state(self, state: str, message: str = "", need: int = 0) -> None:
        with self.lock:
            self.job.update(state=state, message=message, need=need)
            self.audit(f"Preparation {state} for {self.job['pair'] or 'local'}: {self.job['ids']} {message}")

    def _check(self, *, queue: bool = False) -> None:
        if self.worker:
            if self.worker._closed or self.job["pair"] not in {p["id"] for p in self.worker.pairing.pairs()}:
                raise Refused(SAY["gone"])
            if queue and self.job.get("choices"):
                return
            trials = getattr(self.worker, "trials", None)
            hub = getattr(self.worker, "model_hub", None)
            if (
                self.worker.active
                or self.worker.running
                or self.worker.busy_check()
                or (trials and trials.busy())
                or (hub and hub.busy())
            ):
                raise Busy(SAY["busy"])

    def _left(self) -> int:
        """Bytes of the models in this request that are not here yet; what arrived before a pause counts as here."""
        from . import speech_model  # noqa: PLC0415

        left = 0
        for part in self.job["parts"]:
            if part["id"] != filters.ID:
                try:
                    left += speech_model.remaining(part["speech"]) if "speech" in part else models.remaining(part["id"])
                except (OSError, RushesError):  # it cannot be looked at now: all of it
                    left += part["size"]
        return left

    def _adds_filters(self) -> bool:
        return filters.ID in self.job["ids"] and filters.ready() is None

    def _lacking(self) -> int:
        """How many bytes more must be free for the rest of this request."""
        added = filters.need() - filters.room() if self._adds_filters() else 0
        left = self._left() + sum(p.get("workspace", 0) for p in self.job["parts"])
        return max(0, added, left - available(left) if left else 0)

    def request(self, ids: list[str], pair: str = "", *, choices: bool = False) -> dict:
        with self.lock:
            if pair and time.monotonic() - self.last.get(pair, float("-inf")) < 5:
                raise TimeoutError(SAY["soon"])
            self.last[pair] = time.monotonic()
        # A cold hardware probe must not hold up the worker's job heartbeats.
        if choices:
            if bool(pair) != (self.worker is not None):
                raise ValueError(SAY["gone"])
            parts = _choice_parts(ids, self)
        else:
            validate(ids)
            if pair and filters.ID in ids:
                raise ValueError(SAY["here"])
            if not (report := self._parts(pair)):
                raise ValueError(SAY["checking"])
            parts = [p for p in report["parts"] if p["download"] and p["id"] in ids]
        with self.lock:
            if (
                self.job.get("state") == "paused"
                and self.job["pair"] == pair
                and self.job.get("choices", False) == choices
                and set(ids) <= set(self.job["ids"])
            ):
                self.wake.set()  # Retry: look at the disk now
                return self.snapshot()
            if self.snapshot().get("state") in ACTIVE:
                raise ValueError(SAY["other"])
            if len(parts) != len(ids):
                raise ValueError(SAY["choose"])
            if pair and time.monotonic() - self.refused.get(pair, float("-inf")) < QUIET_S:
                raise ValueError(SAY["later"])
            self.job = dict(
                key=secrets.token_hex(8), pair=pair, ids=ids, parts=parts, done=0, total=sum(p["size"] for p in parts), need=0
            )
            if choices:
                self.job.update(choices=True, files=dict.fromkeys(ids, 0))
            try:
                self._check(queue=True)
                if short := self._lacking():
                    if filters.ID in ids:
                        need, room = filters.need(), filters.room()
                        said = f"{need / 1e9:.1f} GB of free disk space while they are added, and {room / 1e9:.1f} GB are free"
                        raise Refused(f"The graphics filters need {said}. Free some space and try again.")
                    raise Full(short)
            except ValueError:
                self.job = {}
                raise
            self.expires = time.monotonic() + 300
            self._state("waiting")
            if not pair or self.standing() or set(ids) <= self.allowed.get(pair, set()):
                self._begin()
            else:
                self.notify(
                    f"Pair {pair} requests {', '.join(p['name'] + ' (' + p['licence'] + ')' for p in parts)} "
                    f"({self.job['total'] / 1e6:.1f} MB). Type allow {self.job['key']} or no {self.job['key']}. "
                    f"Type always {self.job['key']} to allow it now and later, for every paired device."
                )
            return self.snapshot()

    def decide(self, key: str, allow: bool, *, always: bool = False) -> None:
        with self.lock:
            if self.snapshot().get("state") != "waiting" or self.job["key"] != key:
                raise ValueError("That request is no longer waiting.")
            pair = self.job["pair"]
            if not allow:
                self.allowed.pop(pair, None)
                self.refused[pair] = time.monotonic()
                self._state("declined", SAY["no"])
                return
            self._begin()
            self.allowed.setdefault(pair, set()).update(self.job["ids"])
            if always:
                self.allow_all(True)

    def _begin(self) -> None:
        """Start the request that waits. Caller holds ``lock``."""
        self._check(queue=True)
        self.wake.clear()
        self._state("downloading")
        if pair := self.job["pair"]:
            self.notify(f"Downloading for {pair}. Type stop {self.job['key']} to stop this download.")
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self, key: str) -> None:
        """The owner of this computer ends the download another one asked for."""
        with self.lock:
            if self.job.get("state") not in ("downloading", "paused") or self.job["key"] != key:
                raise ValueError("That download is no longer going.")
            pair = self.job["pair"]
            self.cancel(pair)
            self.job["ended"] = True
            self.refused[pair] = time.monotonic()

    def pause(self, on: bool, *, pair: str = "") -> None:
        """A pair can pause only the choices it requested. Disk pauses keep their own retry timer."""
        with self.lock:
            if (
                self.job.get("pair", "") != pair
                or self.job.get("cancelled")
                or bool(pair) != (self.worker is not None)
                or (pair and not self.job.get("choices"))
            ):
                raise ValueError(SAY["here"])
            if on and self.job.get("state") == "downloading":
                self.job["manual"] = True
                self._state("paused", "Download paused.")
            elif not on and self.job.get("manual"):
                self.job["manual"] = False
                self._state("downloading")
                self.wake.set()
            else:
                raise ValueError("That download cannot be paused or resumed now.")

    def cancel(self, pair: str | None = None, *, keep: bool = False) -> None:
        """Stop the request of ``pair`` (of anyone when None). ``keep``: Rushes or sharing closes, nobody pressed Stop, so what
        arrived stays for the next time."""
        with self.lock:
            if pair is None:
                self.allowed.clear()
            else:
                self.allowed.pop(pair, None)
            if pair is None or self.job.get("pair") == pair:
                if self.job.get("state") == "waiting":
                    self._state("declined", SAY["withdrawn"])
                elif self.job.get("state") in ("downloading", "paused"):
                    self.job["cancelled"] = True
                    self.job["keep"] = keep
                    self.wake.set()

    def remove(self) -> None:
        """Take the graphics filters off this computer. The caller has made sure that no edit uses them."""
        with self.lock:
            if self.snapshot().get("state") in ACTIVE:
                raise ValueError("A download is going. Stop it first.")
            if os.getenv("RUSHES_MANAGED") != "1":
                raise ValueError("Only the current desktop engine can remove the graphics filters.")
            filters.discard()
            self.job = {}
            _probe.cache_clear()

    def _stopped(self) -> bool:
        return bool(self.job.get("cancelled") or (self.worker and self.worker._closed))

    def _go_on(self) -> None:
        if self._stopped():
            raise Stopped(SAY["ended"] if self.job.get("ended") else SAY["gone"] if self.job.get("keep") else SAY["cancelled"])
        if self.job.get("manual"):
            raise Held

    def _activate(self, publish: Any) -> None:
        """All files and the card have been checked. Only the final marker needs an idle engine."""
        if self.activate_if_idle is None:
            publish()
            return
        self.job["activating"] = True
        try:
            while True:
                self._go_on()
                if self.activate_if_idle(publish):
                    self._state("downloading")
                    return
                if self.job["state"] != "paused":
                    self._state("paused", "Ready to use after the current work finishes.")
                self.wake.wait(1)
                self.wake.clear()
        finally:
            self.job.pop("activating", None)

    def _run(self) -> None:
        from . import speech_model  # noqa: PLC0415

        def progress(mid: str, filename: str, done: int, size: int) -> None:
            nonlocal looked
            self._go_on()
            counts[mid, filename] = done
            if self.job.get("choices"):
                with self.lock:
                    self.job["files"][mid] = min(sizes[mid], sum(n for (i, _), n in counts.items() if i == mid))
                    self.job["done"] = sum(self.job["files"].values())
            else:
                self.job["done"] = min(sum(counts.values()), self.job["total"])
            if mid != filters.ID and time.monotonic() - looked >= LOOK_S:
                looked = time.monotonic()
                if need := self._lacking():  # another program filled the disk: stop before its owner has no room left
                    raise Full(need)

        counts: dict = {}
        sizes = {p["id"]: p["size"] for p in self.job["parts"]}
        _GOING[id(counts)] = self.job["ids"]
        looked = time.monotonic()
        at = [""]
        waits = 0
        try:
            if self.job.get("choices"):
                counts.update({(p["id"], name): n for p in self.job["parts"] for name, n in _kept(p).items()})
                with self.lock:
                    self.job["files"] = {mid: sum(n for (i, _), n in counts.items() if i == mid) for mid in sizes}
                    self.job["done"] = sum(self.job["files"].values())
            while True:
                try:
                    self._fetch_all(progress, at, resumed=waits > 0)
                    break
                except Held:
                    while self.job.get("manual") and not self._stopped():
                        self.wake.wait()
                        self.wake.clear()
                    continue
                except Exception as e:  # noqa: BLE001 - what is not a full disk goes on to the end of this function
                    if isinstance(e, Full):
                        need = e.need
                    elif disk_full(e):
                        need = self._lacking() or self._left() or None  # even the final move can run out of space
                    elif isinstance(e, Busy) and (waits or self.job.get("choices")):
                        need = 0
                    elif isinstance(e, RushesError) and e.kind == "locked" and waits:
                        need = self.job["need"]  # another program fetches models now: it has its turn first
                    else:
                        raise
                self._pause(need, PAUSE_S[min(waits, len(PAUSE_S) - 1)])
                waits += 1
            with self.lock:
                self.allowed.pop(self.job["pair"], None)
                self._state("done")
        except Stopped as e:
            if filters.ID in self.job["ids"] and filters.ready() is None:
                filters.discard()
            gone = [] if self.job.get("keep") else [i for i in self.job["ids"] if i != filters.ID]
            others = [mid for me, ids in list(_GOING.items()) if me != id(counts) for mid in ids]
            for mid in gone:
                if mid not in others:  # another download, perhaps a paused one, goes on from it
                    part = next(p for p in self.job["parts"] if p["id"] == mid)
                    if "speech" in part:
                        speech_model.drop_partial(part["speech"])
                    else:
                        models.drop_partial(mid)
            self._state("failed", str(e))  # after that: the next download starts at once, and what it brings is its own
        except (Refused, filters.Unusable) as e:
            self._state("failed", str(e))
        except Exception as e:  # noqa: BLE001 - keep file paths and upstream errors off the wire
            reason = SAY["broken"] if at[0] == filters.ID else SAY["failed"]
            if isinstance(e, RushesError) and e.kind == "locked":
                reason = SAY["locked"]
            self._state("failed", reason)
        finally:
            _GOING.pop(id(counts), None)

    def _fetch_all(self, progress: Any, at: list[str], *, resumed: bool) -> None:
        """Fetch what is still missing of this request; ``at`` names the part it is at."""
        from . import speech_model  # noqa: PLC0415

        with RunLock(models.models_dir()):
            with self.lock:  # no job starts between this look and the new state
                self._go_on()
                self._check()
                if need := self._lacking():
                    raise Full(need)
                if resumed:
                    self._state("downloading")
            for mid in self.job["ids"]:
                at[0] = mid
                part = next(p for p in self.job["parts"] if p["id"] == mid)
                self.job["current"] = part["name"]
                progress(mid, "", 0, 0)
                if mid == filters.ID:
                    if self._adds_filters():  # a pause for another part must not fetch them twice
                        filters.install(progress, activate=self._activate)
                elif "speech" in part:
                    speech_model.fetch_reviewed(part["speech"], progress=progress)
                else:
                    models.fetch(mid, progress=progress)
                if self.job.get("choices"):
                    with self.lock:
                        self._go_on()
                        self.job["files"][mid] = part["size"]
                        self.job["done"] = sum(self.job["files"].values())
            self.job["done"] = self.job["total"]
            _probe.cache_clear()
            if self.worker:
                with self.worker._probe_lock:
                    if self.worker._probed:
                        self.worker._probed = (float("-inf"), self.worker._probed[1])

    def _pause(self, need: int | None, wait: float) -> None:
        """Hold the download until there is room again and no edit runs here. Nothing is locked meanwhile: jobs of paired
        computers run, and another program may use the models."""
        message = AFTER if need == 0 else paused(need or 0, "this")
        if self.job["state"] != "paused" or message != self.job["message"] or need != self.job["need"]:
            self._state("paused", message, need or 0)
        end = time.monotonic() + wait
        while not self._stopped() and time.monotonic() < end:
            if self.wake.wait(max(0.0, end - time.monotonic())):
                self.wake.clear()
                break
        self._go_on()


def check(wid: str, local: Preparation, ids: list[str] | None = None, *, choices: bool = False) -> dict:
    if ids is not None:
        if choices:
            from . import origin  # noqa: PLC0415

            if origin.guarded():
                raise ValueError(SAY["unknown"])
            _choices(ids, paired=wid != "local")
        else:
            validate(ids)
    if wid == "local":
        if ids is not None:
            local.request(ids, choices=choices)
        return local.report()
    entry = workers.find(wid)
    if not entry or (choices and (not entry.get("pin") or not entry.get("token") or entry.get("sharing") is False)):
        raise ValueError("Choose a paired computer.")
    if ids is not None and not choices:
        before = check(wid, local)
        if before.get("message") or before.get("summary", {}).get("state") == "checking":
            return before
        if not set(ids) <= {p["id"] for p in before["parts"] if p["download"]}:
            raise ValueError("Check again and select missing parts.")
    try:
        url = workers._checked(entry["url"])[0]
        route = "/v1/prepare-models" if choices else "/v1/prepare"
        result = workers._post(
            url,
            route if ids is not None else "/v1/readiness",
            {"ids": ids} if ids is not None else {},
            entry["pin"],
            entry["token"],
            method="POST" if ids is not None else "GET",
        )
        if result.get("version") == __version__ and result.get("tasks") and "engines" not in result:
            # Earlier builds listed the engine versions only in health.
            health = workers._post(url, "/v1/health", {}, entry["pin"], entry["token"], method="GET")
            result["engines"] = health.get("engines") if health.get("version") == __version__ else None
    except (workers.PairError, http.client.HTTPException) as e:
        cause = e.__cause__
        if isinstance(cause, urllib.error.HTTPError):
            if cause.code == 404:
                return {"message": "Update Rushes there.", "step": "Install the latest Rushes release there and reopen Hardware."}
            if cause.code == 401:
                return {"message": "Pairing removed. Pair again."}
            if isinstance(e, workers.PairError) and e.need:
                raise Full(e.need) from e
            raise ValueError(str(e) if str(e) in SAY.values() else UNSAID) from e
        if entry.get("sharing") is False:
            return {"message": "Not shared now.", "step": "Switch on Others may use this device there, under Hardware."}
        return {
            "message": "Computer offline. Reconnect and try again.",
            "step": f"If it is on and shared, its firewall may be keeping this one out: {workers.LOOK_THERE}.",
        }
    if not isinstance(result.get("version"), str) or not 0 < len(result["version"]) <= 64:
        return {"message": "Update Rushes there."}
    if not isinstance(result.get("method", ""), str):
        return {"message": "Update Rushes there."}
    if side := workers.update_side(result["version"]):
        return update_notice(side, update_method() if side == "this computer" else result.get("method", ""))
    if not isinstance(result.get("tasks"), list) or not isinstance(result.get("parts"), list):
        return {"message": "Update Rushes there."}
    try:
        report = remote_report(result)
        if choices and ids is not None and "job" in report and set(report["job"].get("files", {})) != set(ids):
            raise ValueError
        return report
    except (KeyError, TypeError, ValueError):
        return {"message": "Update Rushes there."}


def remote_filters(size: int | None, nvidia: bool) -> dict:
    """What a paired app may add, in this computer's own words."""
    fix = "That computer cannot add the filters now. Hardware there shows its graphics and driver requirements."
    if size:
        fix = "Open Rushes there, then Hardware, and choose Add graphics filters."
    licence = licences()[filters.ID] + (", with NVIDIA libraries under NVIDIA's own licence" if size and nvidia else "")
    name = PACKAGES[filters.ID][0]
    return dict(
        id=filters.ID, name=name, does=DOES[filters.ID], licence=licence, size=size, download=False, finish=bool(size), fix=fix
    )


def remote_report(result: dict) -> dict:
    """Treat labels, licences, sizes and instructions as local copy, even for a paired peer."""
    from .engines.remote import engine_matches  # noqa: PLC0415
    from .worker import worker_engines  # noqa: PLC0415

    graphics = result.get("graphics_mb", 0)
    if type(graphics) is not int or not 0 <= graphics <= 100000:
        raise ValueError
    registry = {m["id"]: m for m in models.listing()}
    parts = {}
    for item in result["parts"]:
        pid = item["id"]
        if pid in parts:
            raise ValueError
        if pid == "faster-whisper" and item.get("weights") is True:
            parts[pid] = speech_part()
        elif pid == filters.ID and result["method"] != "python":
            offered, nvidia = item.get("finish") is True, "NVIDIA" in str(item.get("licence"))
            size = item.get("size")
            if offered and (type(size) is not int or not 0 < size < 10**11):
                raise ValueError
            parts[pid] = remote_filters(size if offered else None, nvidia)
        elif pid in PACKAGES:
            reason = item.get("reason", "")
            if reason not in ("", "external", *BLOCKS):
                raise ValueError
            parts[pid] = manual(pid, result["method"], graphics, reason=reason)
        elif isinstance(pid, str) and (pid in LABELS or pid.startswith("birefnet-")):
            parts[pid] = model_part(registry[pid])
        else:
            raise ValueError
    tasks = []
    engines = worker_engines(list(TASKS))
    versions = result.get("engines")
    for item in result["tasks"]:
        eid, state, missing = item["id"], item["state"], item["missing"]
        if state not in ("ready", "missing", "unavailable") or not isinstance(missing, list) or not set(missing) <= parts.keys():
            raise ValueError
        if state == "ready" or any(parts[i]["download"] or parts[i].get("weights") for i in missing):
            info = versions.get(eid) if isinstance(versions, dict) else None
            if not isinstance(info, dict) or not isinstance(info.get("version"), str) or not info["version"]:
                return {"message": "Rushes could not check the versions of the parts on the other computer."}
            if not engine_matches(engines[eid].manifest, info):
                state, missing = "missing", [*missing, eid]
                name = TASKS[eid]
                fix = f"Update Rushes on both computers so they use the same code to {name.lower()}."
                parts[eid] = dict(
                    id=eid, name="Rushes update", does=name, licence="Apache-2.0", size=None, download=False, finish=True, fix=fix
                )
        tasks.append(dict(id=eid, name=TASKS[eid], state=state, missing=missing))
    report = dict(version=__version__, tasks=tasks, parts=list(parts.values()), summary=summary(tasks, list(parts.values())))
    if result.get("checking") is True and not tasks:
        report["summary"] = dict(state="checking", text="The available tasks are not known yet.")
    if job := result.get("job"):
        report["job"] = remote_job(job)
        if job["state"] == "failed" and "ids" in job and "key" not in report["job"]:
            ids = job["ids"]
            if ids != []:
                validate(ids)
            if not all(i in parts and parts[i]["download"] for i in ids):
                raise ValueError
            report["job"]["ids"] = ids
    return report


def remote_job(job: dict) -> dict:
    """How a request goes on another computer: its state and numbers, and why in this computer's own words."""
    state, said, done, total, need = job["state"], job["message"], job["done"], job["total"], job.get("need", 0)
    if state not in (*ACTIVE, *ENDED) or not all(type(n) is int and 0 <= n < 10**12 for n in (done, total, need)) or done > total:
        raise ValueError
    if state == "paused":
        text = paused(need, "that") if need or said == paused(0, "this") else AFTER.replace("this", "that")
    else:
        text = said if said in SAY.values() else UNSAID if state in ("failed", "declined") else ""
    view = dict(state=state, message=text, done=done, total=total, need=need)
    if "key" in job:
        key, files = job["key"], job.get("files")
        if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{16}", key) or not isinstance(files, dict):
            raise ValueError
        selected = _choices(list(files), paired=True)
        if any(type(n) is not int or not 0 <= n <= selected[mid].size for mid, n in files.items()):
            raise ValueError
        if sum(files.values()) != done or sum(m.size for m in selected.values()) != total:
            raise ValueError
        view.update(key=key, files=dict(files))
        if state == "paused" and job.get("manual") is True:
            view.update(manual=True, message="Download paused.")
    return view


def amount(n: int | None) -> str:
    return models.amount(n) if n else "size varies"


def describe(reports: dict) -> str:
    from .engines.remote import printable  # noqa: PLC0415

    named = {w["id"]: w["name"] for w in workers.entries()}
    lines = []
    for wid, r in reports.items():
        head = " ".join(x for x in (wid, "(this computer)" if wid == "local" else named.get(wid, "")) if x)
        said = " ".join(x for x in (r.get("message", ""), r.get("step", ""), (r.get("summary") or {}).get("text", "")) if x)
        lines.append(printable(f"{head}: {said}", 600))
        for t in r.get("tasks", []):
            lines.append("  " + printable(f"{t['name']} · {t['state']}"))
        for p in r.get("parts", []):
            lines.append(
                "  " + printable(f"{p['does']} ({p['name']}) · {amount(p['size'])} · {p['licence']} {p.get('fix', '')}", 600)
            )
        if job := r.get("job"):
            lines.append(
                "  " + printable((job["message"] or {"done": "Downloaded and checked."}.get(job["state"], job["state"])), 600)
            )
    return "\n".join(lines)


def _choose(parts: list[dict]) -> list[str]:
    """What the person at the terminal wants of the parts that can be downloaded: all with one answer, or some."""
    from .engines.remote import printable  # noqa: PLC0415

    def ask(question: str) -> str:
        print(question, end=" ", file=sys.stderr, flush=True)
        return sys.stdin.readline().strip().lower()

    if len(parts) > 1:
        total = sum(p["size"] for p in parts)
        said = ask(f"Download everything that is missing ({amount(total)})? [y]es, [n]o, [s]ome:")
        if said in {"y", "yes"}:
            return [p["id"] for p in parts]
        if said not in {"s", "some"}:
            return []
    return [
        p["id"]
        for p in parts
        if ask(f"Download {printable(p['name'])} ({amount(p['size'])}, {p['licence']})? [y/N]") in {"y", "yes"}
    ]


TRIES = 5  # a paired computer that does not answer while it downloads is asked this often


def terminal(wid: str | None, prepare: bool, json_output: bool, everything: bool = False) -> dict:
    local = Preparation()
    targets = [wid] if wid else ["local", *(w["id"] for w in workers.entries())]
    reports = {i: check(i, local) for i in targets}
    if not prepare or not wid or not reports[wid].get("parts"):
        return reports
    print(describe(reports), file=sys.stderr)
    offered = [p for p in reports[wid]["parts"] if p["download"]]
    selected = [p["id"] for p in offered] if everything else _choose(offered)
    if not selected:
        return reports
    reports[wid] = check(wid, local, selected)
    last, missed = "", 0
    try:
        while (job := reports[wid].get("job", {})).get("state") in ACTIVE or 0 < missed < TRIES:
            if job:
                line = {
                    "waiting": "Waiting for approval on the shared computer.",
                    "paused": job["message"],
                }.get(job["state"], f"Downloaded {job['done'] / 1e6:.1f} of {job['total'] / 1e6:.1f} MB")
                if not json_output and line != last:
                    print(line, file=sys.stderr, flush=True)
                last = line
            time.sleep(1)
            now = check(wid, local)
            missed = missed + 1 if now.get("message") and "job" not in now else 0  # one answer that does not come ends nothing
            reports[wid] = now
    except KeyboardInterrupt:
        if wid == "local":  # what arrived stays: the same command goes on from there
            print("Stopped. What has arrived is kept: run the same command again to go on.", file=sys.stderr)
        else:
            print("The other computer goes on by itself. rushes worker check says how it goes.", file=sys.stderr)
    return reports
