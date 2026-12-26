"""Check sendable work offline. Only locally selected, hash-pinned model ids can reach fetch."""

from __future__ import annotations

import errno
import functools
import http.client
import importlib.util
import os
import secrets
import sys
import threading
import time
import urllib.error
from typing import Any

from . import __version__, deps, filters, hardware, models, workers
from .cache import RunLock
from .contract import RushesError
from .util import log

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
    "onnxruntime": ("Picture tools", "onnxruntime", "matte"),
    "mediapipe": ("Face tracking", "mediapipe", "face"),
    "pytorch": ("Graphics filters", "torch", "gpu"),
    "faster-whisper": ("Speech tools", "faster_whisper", "asr"),
    "ctranslate2": ("Speech processing", "ctranslate2", "asr"),
    "nvidia-cuda-libraries": ("NVIDIA support", "", "cuda"),
}
LABELS = {
    "mediapipe-face-landmarker": "Face landmarks",
    "mediapipe-selfie-multiclass": "Skin detection",
    "video-depth-anything-small-onnx": "Depth",
    "ced-base-onnx": "Sound recognition",
    "wav2vec2-base-960h-onnx": "Word timing",
}
NVIDIA = "nvidia-cuda-libraries"
ACTIVE = ("waiting", "downloading")
UPDATES = {
    "menu": "Choose Check for Updates in the desktop menu.",
    "package": "Install the latest Rushes .deb with the package manager and reopen Rushes.",
    "installer": "Download and run the latest Rushes installer for that computer.",
    "python": "Run python -m pip install -U 'rushes[serve,lan]' and restart Rushes.",
}
_LOCK = threading.Lock()


@functools.lru_cache(maxsize=1)
def _probe(minute: int) -> tuple[dict, set, dict]:
    from .worker import worker_engines  # noqa: PLC0415

    filters.sync()
    engines = worker_engines(list(TASKS))
    caps = hardware.detect()
    vendors = set(caps.get("gpus") or {})
    working = caps["ffmpeg"].get("working_encoders", {})
    backends = {eid: [b for b in e.manifest.backends if e.probe(b)] for eid, e in engines.items() if eid != "encode/ffmpeg"}
    backends["encode/ffmpeg"] = [b for b, encoders in hardware.ENCODERS.items() if any(working.get(e) for e in encoders.values())]
    if caps["ffmpeg"]["present"]:
        backends["encode/ffmpeg"].append("cpu")
    memory = {b: hardware.gpu_vram_gb(b) for b in backends.get("matte/birefnet", []) if b != "cpu"}
    return backends, vendors, memory


def probe() -> tuple[dict, set, dict]:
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
    return {
        "message": f"Update Rushes on {side}.",
        "step": UPDATES.get(method, UPDATES["installer"]),
        "can_update": side == "this computer" and method == "menu",
    }


def filters_part(vendors: set, local: bool) -> dict:
    """The graphics filters of the desktop app: a download on the computer itself, for a paired one to be read only. NVIDIA's
    libraries come with them, so their owner chooses them there, as with NVIDIA support."""
    refused = filters.refusal(vendors)
    fix = refused or ("" if local else "Open Rushes there, then Hardware, and choose Add graphics filters.")
    licence = licences()[filters.ID]
    if not refused and "nvidia" in vendors:
        licence += ", with NVIDIA libraries under NVIDIA's own licence"
    return dict(
        id=filters.ID,
        name=PACKAGES[filters.ID][0],
        licence=licence,
        size=None if refused else filters.size(),
        download=local and not refused,
        finish=not refused,
        fix=fix,
    )


def manual(pid: str, method: str, graphics_mb: int) -> dict:
    """A part no button downloads. ``finish``: something can be done about it on the computer that misses it."""
    name, _, extra = PACKAGES[pid]
    mb = graphics_mb if pid == NVIDIA else 0
    fix = f"Run python -m pip install 'rushes[{extra}]' in the Rushes environment and restart Rushes."
    if method != "python":
        fix = "Part of the installation is missing. Install Rushes again."
    if mb:
        fix = "In Hardware choose Install NVIDIA support and review the licence."
    return dict(
        id=pid,
        name=name,
        licence=licences()[pid],
        size=mb * 10**6 if mb else None,
        download=False,
        finish=True,
        fix=fix,
    )


def model_part(model: dict) -> dict:
    mid = model["id"]
    downloadable = model["status"] != "unavailable" and model["tier"] == "core"
    return dict(
        id=mid,
        name=LABELS.get(mid, "Person separation"),
        size=model["size"],
        licence=model["licence"],
        download=downloadable,
        finish=model["status"] != "unavailable",
        fix="" if downloadable else "Review this model and its licence on the computer.",
    )


def speech_part() -> dict:
    return dict(
        id="faster-whisper",
        name="English speech model",
        licence="MIT",
        size=None,
        download=False,
        weights=True,
        finish=False,
        fix="The first transcription with the default English model downloads it on that computer.",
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


def speech_cached() -> bool:
    from .engines.asr import MODEL_REVISIONS  # noqa: PLC0415

    try:
        from huggingface_hub import try_to_load_from_cache  # noqa: PLC0415
    except ImportError:
        return False
    return all(
        isinstance(
            try_to_load_from_cache(
                "Systran/faster-whisper-small.en",
                name,
                cache_dir=os.getenv("RUSHES_MODELS"),
                revision=MODEL_REVISIONS["small.en"],
            ),
            str,
        )
        for name in ("model.bin", "config.json", "tokenizer.json")
    )


def inventory(local: bool) -> dict:
    from .align import MODEL_ID  # noqa: PLC0415

    backends, vendors, memory = probe()
    method = update_method()
    raw = os.getenv("RUSHES_GRAPHICS_MB", "") if os.getenv("RUSHES_DESKTOP") == "cpu" else ""
    graphics_mb = int(raw) if raw.isdecimal() else 0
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
            for pid in packages:
                if pid == "pytorch" and local and not vendors:
                    continue
                if not installed(PACKAGES[pid][1]):
                    app = pid == filters.ID and method != "python"
                    parts[pid] = filters_part(vendors, local) if app else manual(pid, method, graphics_mb)
                    missing.append(pid)
            if eid == "asr/faster-whisper" and "faster-whisper" not in missing and not speech_cached():
                parts["faster-whisper"] = speech_part()
                missing.append("faster-whisper")
            for mid in weights:
                m = registry[mid]
                if m["status"] != "fetched":
                    parts[mid] = model_part(m)
                    missing.append(mid)
            if "nvidia" in vendors and not gpu and packages and "pytorch" not in packages:
                parts[NVIDIA] = manual(NVIDIA, method, graphics_mb)
                missing.append(NVIDIA)
        ready = gpu or (cpu and "cpu" in offered)
        state = "missing" if missing else "ready" if ready else "unavailable"
        tasks.append(dict(id=eid, name=name, state=state, missing=missing))
    if local:
        missing = [] if installed("onnxruntime") else ["onnxruntime"]
        if missing:
            parts["onnxruntime"] = manual("onnxruntime", method, graphics_mb)
        if (m := registry.get(MODEL_ID)) and m["status"] != "fetched":
            parts[MODEL_ID] = model_part(m)
            missing.append(MODEL_ID)
        tasks.append(
            dict(id=ALIGN, name="Find every word's exact place", state="missing" if missing else "ready", missing=missing)
        )
    out = dict(version=__version__, method=method, graphics_mb=graphics_mb, tasks=tasks, parts=list(parts.values()))
    if local and filters.ready() is not None:
        out["added"] = [dict(id=filters.ID, name=PACKAGES[filters.ID][0], size=filters.size())]
    return out


def available() -> int:
    from .worker import disk_room  # noqa: PLC0415

    path = models.models_dir()
    free, keep = disk_room(next(p for p in (path, *path.parents) if p.exists()))
    return max(0, free - keep)


def validate(ids: Any) -> None:
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 16
        or any(not isinstance(i, str) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("Choose one or more different models.")
    allowed = {m["id"] for m in models.load() if m["tier"] == "core" and not m.get("unavailable")} | {filters.ID}
    if not set(ids) <= allowed:
        raise ValueError("Unknown or restricted part.")


class Refused(ValueError):
    """Safe to show at either end of a pair."""


class Stopped(Refused):
    """The person stopped the download: nothing of it stays."""


class Preparation:
    """One owner decision per request. The sharing permission lasts only for this listener."""

    def __init__(self, worker: Any = None):
        self.worker = worker
        self.lock = threading.RLock()
        self.automatic = False
        self.job: dict = {}
        self.last: dict = {}
        self.notify = log
        self.audit = log
        self.reads: dict[str, tuple[float, int]] = {}

    def poll(self, pair: str) -> dict:
        with self.lock:
            now = time.monotonic()
            start, count = self.reads.get(pair, (now, 0))
            if now - start >= 10:
                start, count = now, 0
            if count >= 24:
                raise TimeoutError("Too many checks. Try again shortly.")
            self.reads[pair] = (start, count + 1)
        return self.report(pair)

    def report(self, pair: str = "") -> dict:
        result = inventory(self.worker is None)
        if pair:
            for part in result["parts"]:
                part.pop("fix", None)
        with self.lock:
            job = self.snapshot()
            if job.get("state") and job["pair"] == pair:
                result["job"] = {k: job[k] for k in ("state", "message", "done", "total")}
        return result

    def snapshot(self) -> dict:
        with self.lock:
            if self.job.get("state") == "waiting" and time.monotonic() >= self.expires:
                self._state("failed", "Approval expired. Try again.")
            return self.job.copy()

    def _state(self, state: str, message: str = "") -> None:
        with self.lock:
            self.job.update(state=state, message=message)
            self.audit(f"Preparation {state} for {self.job['pair'] or 'local'}: {self.job['ids']} {message}")

    def _check(self) -> None:
        if self.worker:
            if self.worker._closed or self.job["pair"] not in {p["id"] for p in self.worker.pairing.pairs()}:
                raise Refused("Sharing stopped or pairing removed.")
            if self.worker.active or self.worker.running or self.worker.busy_check():
                raise Refused("A job is running. Try again when it finishes.")
        if filters.ID in self.job["ids"]:
            need, room = filters.need(), filters.room()
            if need > room:
                said = f"{need / 1e9:.1f} GB of free disk space while they are added, and {room / 1e9:.1f} GB are free"
                raise Refused(f"The graphics filters need {said}. Free some space and try again.")
        elif self.job["total"] > available():
            raise Refused("Not enough disk space. Free some space and try again.")

    def request(self, ids: list[str], pair: str = "") -> dict:
        with self.lock:
            if pair and time.monotonic() - self.last.get(pair, float("-inf")) < 5:
                raise TimeoutError("Please wait five seconds before trying again.")
            self.last[pair] = time.monotonic()
        validate(ids)
        if pair and filters.ID in ids:
            raise ValueError("Add the graphics filters on the computer itself.")
        # A cold hardware probe must not hold up the worker's job heartbeats.
        parts = [p for p in inventory(self.worker is None)["parts"] if p["download"] and p["id"] in ids]
        with self.lock:
            if self.snapshot().get("state") in ACTIVE:
                raise ValueError("Another request is in progress. Try again later.")
            if len(parts) != len(ids):
                raise ValueError("Choose only missing models for this computer.")
            self.job = dict(
                key=secrets.token_hex(8), pair=pair, ids=ids, parts=parts, done=0, total=sum(p["size"] for p in parts)
            )
            try:
                self._check()
            except ValueError:
                self.job = {}
                raise
            self.expires = time.monotonic() + 300
            self._state("waiting")
            if not pair or self.automatic:
                self.decide(self.job["key"], True)
            else:
                self.notify(
                    f"Pair {pair} requests {', '.join(p['name'] + ' (' + p['licence'] + ')' for p in parts)} "
                    f"({self.job['total'] / 1e6:.1f} MB). Type allow {self.job['key']} or no {self.job['key']}."
                )
            return self.snapshot()

    def decide(self, key: str, allow: bool) -> None:
        with self.lock:
            if self.snapshot().get("state") != "waiting" or self.job["key"] != key:
                raise ValueError("That request is no longer waiting.")
            if not allow:
                self._state("declined", "The owner chose Not now.")
                return
            self._check()
            self._state("downloading")
            threading.Thread(target=self._run, daemon=True).start()

    def cancel(self, pair: str | None = None) -> None:
        with self.lock:
            if pair is None or self.job.get("pair") == pair:
                if self.job.get("state") == "waiting":
                    self._state("declined", "Request cancelled.")
                elif self.job.get("state") == "downloading":
                    self.job["cancelled"] = True

    def remove(self) -> None:
        """Take the graphics filters off this computer. The caller has made sure that no edit uses them."""
        with self.lock:
            if self.snapshot().get("state") in ACTIVE:
                raise ValueError("A download is going. Stop it first.")
            filters.discard()
            self.job = {}
            _probe.cache_clear()

    def _run(self) -> None:
        def progress(mid: str, filename: str, done: int, size: int) -> None:
            if self.job.get("cancelled") or (self.worker and self.worker._closed):
                raise Stopped("Download cancelled.")
            counts[mid, filename] = done
            self.job["done"] = sum(counts.values())

        counts: dict = {}
        mid = ""
        try:
            with RunLock(models.models_dir()):
                self._check()
                for mid in self.job["ids"]:
                    progress(mid, "", 0, 0)
                    if mid == filters.ID:
                        filters.install(progress)
                    else:
                        models.fetch(mid, progress=progress)
                self.job["done"] = self.job["total"]
                _probe.cache_clear()
                if self.worker:
                    with self.worker._probe_lock:
                        if self.worker._probed:
                            self.worker._probed = (float("-inf"), self.worker._probed[1])
            self._state("done")
        except Stopped as e:
            if filters.ID in self.job["ids"] and filters.ready() is None:
                filters.discard()
            self._state("failed", str(e))
        except (Refused, filters.Unusable) as e:
            self._state("failed", str(e))
        except Exception as e:  # noqa: BLE001 - keep file paths and upstream errors off the wire
            reason = "Download failed or the file did not pass verification. Try again."
            if mid == filters.ID:
                reason = "The download was interrupted. What has arrived is kept, so trying again goes on from there."
            if getattr(e.__cause__ or e, "errno", None) == errno.ENOSPC:
                reason = "Not enough disk space. Free some space and try again."
            elif isinstance(e, RushesError) and e.kind == "locked":
                reason = "Another download is running. Try again later."
            self._state("failed", reason)


def check(wid: str, local: Preparation, ids: list[str] | None = None) -> dict:
    if ids is not None:
        validate(ids)
    if wid == "local":
        if ids is not None:
            local.request(ids)
        return local.report()
    entry = workers.find(wid)
    if not entry:
        raise ValueError("Choose a paired computer.")
    if ids is not None:
        before = check(wid, local)
        if before.get("message"):
            return before
        if not set(ids) <= {p["id"] for p in before["parts"] if p["download"]}:
            raise ValueError("Check again and select missing parts.")
    try:
        url = workers._checked(entry["url"])[0]
        result = workers._post(
            url,
            "/v1/prepare" if ids is not None else "/v1/readiness",
            {"ids": ids} if ids is not None else {},
            entry["pin"],
            entry["token"],
            method="POST" if ids is not None else "GET",
        )
    except (workers.PairError, http.client.HTTPException) as e:
        cause = e.__cause__
        if isinstance(cause, urllib.error.HTTPError):
            if cause.code == 404:
                return {"message": "Update Rushes there.", "step": "Install the latest Rushes release there and reopen Hardware."}
            if cause.code == 401:
                return {"message": "Pairing removed. Pair again."}
            raise ValueError(str(e)) from e
        return {"message": "Computer offline. Reconnect and try again."}
    if not isinstance(result.get("version"), str) or not 0 < len(result["version"]) <= 64:
        return {"message": "Update Rushes there."}
    if not isinstance(result.get("method", ""), str):
        return {"message": "Update Rushes there."}
    if side := workers.update_side(result["version"]):
        return update_notice(side, update_method() if side == "this computer" else result.get("method", ""))
    if not isinstance(result.get("tasks"), list) or not isinstance(result.get("parts"), list):
        return {"message": "Update Rushes there."}
    try:
        return remote_report(result)
    except (KeyError, TypeError, ValueError):
        return {"message": "Update Rushes there."}


def remote_filters(size: int | None, nvidia: bool) -> dict:
    """What a paired app may add, in this computer's own words."""
    fix = "They do not run on that computer's graphics. There this work runs on the processor."
    if size:
        fix = "Open Rushes there, then Hardware, and choose Add graphics filters."
    licence = licences()[filters.ID] + (", with NVIDIA libraries under NVIDIA's own licence" if size and nvidia else "")
    name = PACKAGES[filters.ID][0]
    return dict(id=filters.ID, name=name, licence=licence, size=size, download=False, finish=bool(size), fix=fix)


def remote_report(result: dict) -> dict:
    """Treat labels, licences, sizes and instructions as local copy, even for a paired peer."""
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
            parts[pid] = manual(pid, result["method"], graphics)
        elif isinstance(pid, str) and (pid in LABELS or pid.startswith("birefnet-")):
            parts[pid] = model_part(registry[pid])
        else:
            raise ValueError
    tasks = []
    for item in result["tasks"]:
        eid, state, missing = item["id"], item["state"], item["missing"]
        if state not in ("ready", "missing", "unavailable") or not isinstance(missing, list) or not set(missing) <= parts.keys():
            raise ValueError
        tasks.append(dict(id=eid, name=TASKS[eid], state=state, missing=missing))
    report = dict(version=__version__, tasks=tasks, parts=list(parts.values()))
    if job := result.get("job"):
        if job["state"] not in (*ACTIVE, "done", "failed", "declined") or not isinstance(job["message"], str):
            raise ValueError
        if not all(type(job[k]) is int for k in ("done", "total")):
            raise ValueError
        report["job"] = {k: job[k] for k in ("state", "message", "done", "total")}
    return report


def describe(reports: dict) -> str:
    from .engines.remote import printable  # noqa: PLC0415

    lines = []
    for wid, r in reports.items():
        lines.append(printable(wid + " " + r.get("message", "") + " " + r.get("step", "")))
        for t in r.get("tasks", []):
            lines.append(printable(f"  {t['name']} · {t['state']}"))
        for p in r.get("parts", []):
            size = f"{p['size'] / 1e6:.1f} MB" if p["size"] else "size varies"
            lines.append(printable(f"  {p['name']} · {size} · {p['licence']} {p.get('fix', '')}"))
        if job := r.get("job"):
            lines.append(printable(job["message"] or job["state"]))
    return "\n".join(lines)


def terminal(wid: str | None, prepare: bool, json_output: bool) -> dict:
    from .engines.remote import printable  # noqa: PLC0415

    local = Preparation()
    targets = [wid] if wid else ["local", *(w["id"] for w in workers.entries())]
    reports = {i: check(i, local) for i in targets}
    if not prepare or not wid or not reports[wid].get("parts"):
        return reports
    print(describe(reports), file=sys.stderr)
    selected = []
    for part in reports[wid]["parts"]:
        if part["download"]:
            print(f"Download {printable(part['name'])}? [y/N] ", file=sys.stderr, flush=True)
            if sys.stdin.readline().strip().lower() in {"y", "yes"}:
                selected.append(part["id"])
    if selected:
        reports[wid] = check(wid, local, selected)
        while (job := reports[wid].get("job", {})).get("state") in ACTIVE:
            if not json_output:
                print(
                    "Waiting for approval on the shared computer."
                    if job["state"] == "waiting"
                    else f"Downloaded {job['done'] / 1e6:.1f} of {job['total'] / 1e6:.1f} MB",
                    file=sys.stderr,
                )
            time.sleep(1)
            reports[wid] = check(wid, local)
    return reports
