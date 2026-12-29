"""The speech model on this computer: whether it is there, how big it is, and its download, which can be watched and stopped.

First use can fetch the reviewed default. All other downloads need a choice. The recogniser only opens local files.

Invariants:
- Whether a model is needed is decided as the storyboard decides it. Test: tests/test_speech_model.py::test_the_state_follows_the_recogniser_that_will_run
- Asking for the state opens no connection and loads no model. Test: tests/test_speech_model.py::test_the_state_opens_no_connection
- The offered size is of the model the profile names, or unknown. Test: tests/test_speech_model.py::test_the_language_decides_which_model
- Only the pinned revision is fetched, into the folder the recogniser looks in. Test: tests/test_speech_model.py::test_a_download_makes_the_model_ready
- What has arrived is counted while the large file is still loading. Test: tests/test_speech_model.py::test_the_progress_moves_and_stop_stops
- A pause releases the connection and the model lock and waits for Resume. Test: tests/test_speech_model.py::test_pause_and_resume
- There is one download at a time. Test: tests/test_speech_model.py::test_pressing_twice_is_one_download
- What has arrived is kept and the next try goes on from there. Test: tests/test_speech_model.py::test_the_next_try_goes_on_where_it_stopped
- A file that is not the expected one is never used. Test: tests/test_speech_model.py::test_a_wrong_file_is_never_used
- A failure is told without an address, a code or a program's own text. Test: tests/test_speech_model.py::test_a_refused_connection_is_told_in_plain_words
- A missing model never makes a storyboard without words. Test: tests/test_speech_model.py::test_a_storyboard_is_not_made_without_its_words
- After a setup answer, a missing recogniser needs an explicit download. Test: tests/test_setup_downloads.py::test_missing_speech_after_setup_needs_a_new_explicit_request
- Studio checks the model selected for the edit. Test: tests/test_speech_choice.py::test_saved_choice_reaches_the_recogniser
"""

from __future__ import annotations

import contextlib
import errno
import math
import os
import secrets
import socket
import threading
import time
import urllib.error
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from http.client import HTTPException
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from . import models, origin
from .contract import RushesError
from .engines.ports import EngineError
from .pipeline import StageFailed
from .speech_files import MODEL_REVISIONS, PACKAGES, SIZES
from .util import log, passing_network_error

REASON = "speech_model"  # ``error.reason`` of the JSON envelope, by which a page knows this failure
SAFE = "Your footage is safe."
NO_NETWORK = "Your footage is safe, but Rushes could not download the speech model, so check your internet connection."
OTHER = f"The speech model could not be downloaded. Try again later. {SAFE}"
ANOTHER = "Another speech model is being downloaded. Try again when it is finished."
FIX = "connect to the internet and try again, or put a transcript.srt, transcript.vtt or transcript.json in the take folder"

BIG = "model.bin"
CHOOSE = "Install a speech model in Settings under Local models or add a transcript to the take folder."
LOADER_FILES = {BIG, "config.json", "preprocessor_config.json", "tokenizer.json", "vocabulary.json", "vocabulary.txt"}
TURBO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
TRIES, WAIT_S = 4, 2.0  # connections in a row that bring nothing, and the pause between them


class NoSpeechModel(StageFailed):
    """The words cannot be read because the model is not here and could not be fetched. ``error.reason`` names it."""

    def __init__(self, message: str, fix: str = FIX):
        super().__init__(message, kind="missing_tool", fix=fix, detail=message)

    def as_dict(self) -> dict[str, Any]:
        return {**super().as_dict(), "reason": REASON}


class _Stopped(Exception):
    pass


def repo_of(model: str) -> str | None:
    """Only the reviewed names have a download source."""
    if model not in PACKAGES:
        return None
    return TURBO if "turbo" in model else f"Systran/faster-whisper-{model}"


def entry(model: str) -> dict:
    """The installer's record. Aliases of one release share a folder and lock."""
    repo = repo_of(model)
    if not repo:
        raise ValueError(CHOOSE)
    revision, files = PACKAGES[model]
    name = "large-v3-turbo" if model == "turbo" else model
    return {
        "id": f"speech-{name}-{revision}",
        "name": name,
        "licence": "MIT",
        "tier": "core",
        "pinned_version": revision,
        "files": [
            {
                "name": filename,
                "size": size,
                "sha256": digest,
                "url": f"https://huggingface.co/{repo}/resolve/{revision}/{filename}",
            }
            for filename, size, digest in files
        ],
    }


def _serving() -> bool:
    from .engines import remote  # noqa: PLC0415

    return remote.SERVING.get() or bool(os.environ.get(remote.SERVING_ENV))


def identity(model: str) -> dict[str, str]:
    """What the recogniser opens, including helpers. Never put a folder path in a record or key."""
    from .model_choices import revision  # noqa: PLC0415
    from .versions import speech  # noqa: PLC0415

    if updated := speech(model):
        return {"model": model, "revision": updated[1]["version"], "digest": revision(updated[1])}
    if model in PACKAGES:
        return {"model": model, "revision": MODEL_REVISIONS[model], "digest": revision(entry(model))}
    files = []
    if folder := _folder(model):
        for name in LOADER_FILES:
            p = folder / name
            if p.is_file():
                files.append({"name": name, "size": p.stat().st_size, "sha256": models.digest(p)})
    return {"model": "local folder", "digest": revision({"files": files}) if files else "missing"}


def auto_fetch(model: str) -> bool:
    from .first_setup import read_state  # noqa: PLC0415

    if model not in ("small", "small.en") or _serving() or origin.guarded():
        return False
    # Once setup has offered a download, only the explicit installer may get it.
    # A cancelled job, a smaller model or a deferral must not trigger a second download.
    state = read_state()
    return not (state.get("dismissed") or state.get("choices", {}).get("speech"))


def _only_reviewed(folder: Path, record: dict) -> bool:
    """An alternate vocabulary or preprocessor can silently change what the loader reads."""
    extra = LOADER_FILES.difference(f["name"] for f in record["files"])
    return not any((folder / name).exists() or (folder / name).is_symlink() for name in extra)


def _snapshot(repo: Path, record: dict) -> Path | None:
    """Hub snapshots can link to the repository's own blobs. Never trust or write cache metadata."""
    folder = repo / "snapshots" / record["pinned_version"]
    if not folder.is_dir() or folder.resolve() != folder or not _only_reviewed(folder, record):
        return None
    for f in record["files"]:
        file = (folder / f["name"]).resolve()
        if file.parent not in (folder, repo / "blobs") or not file.is_file() or file.stat().st_size != f["size"]:
            return None
        if models.digest(file) != f["sha256"]:
            return None
    return folder


def _folder(model: str) -> Path | None:
    from .versions import speech  # noqa: PLC0415

    if updated := speech(model):
        root, record = updated
        if not _only_reviewed(root, record):
            raise RushesError("missing_tool", "The tested files have changed. Check Settings, Updates.")
        return root
    return _original(model)


def original_cached(model: str) -> bool:
    """Settings can offer a replacement even when the original revision has been withdrawn."""
    return _original(model) is not None


def _original(model: str) -> Path | None:
    repo = repo_of(model)
    if repo is None:
        # A local profile can name its own folder. Missing tokenizers trigger a separate library download.
        if _serving() or not model:
            return None
        own = Path(model).expanduser()
        if all((own / n).is_file() for n in (BIG, "config.json", "tokenizer.json")) and any(
            (own / n).is_file() for n in ("vocabulary.txt", "vocabulary.json")
        ):
            return own
        return None
    record = entry(model)
    root = models.models_dir()
    managed = root / record["id"]
    if models.status(record) == "fetched" and _only_reviewed(managed, record):
        return managed
    # Older Rushes versions put snapshots directly in RUSHES_MODELS. The Hub cache also stays discoverable.
    roots = [root]
    with contextlib.suppress(ImportError):
        from huggingface_hub import constants  # noqa: PLC0415

        roots.append(Path(constants.HF_HUB_CACHE).expanduser())
    repos = [repo]
    if repo == TURBO:  # renamed upstream, same pinned commit
        repos.append("dropbox-dash/faster-whisper-large-v3-turbo")
    for cache in roots:
        for name in repos:
            with contextlib.suppress(OSError, RuntimeError):
                if found := _snapshot(cache.resolve() / ("models--" + name.replace("/", "--")), record):
                    return found
    return None


def cached(model: str) -> bool:
    """Offline. A reviewed model must have all its expected bytes before it is offered as ready."""
    return _folder(model) is not None


def remaining(model: str) -> int:
    if cached(model):
        return 0
    record = entry(model)
    return models.remaining(record["id"], registry=[record])


def drop_partial(model: str) -> None:
    record = entry(model)
    models.drop_partial(record["id"], registry=[record])


def verified_path(model: str, *, fetch: bool = False) -> Path:
    """A folder for the offline loader. First use may fetch only the reviewed default on this computer."""
    if folder := _folder(model):
        return folder
    if fetch and auto_fetch(model):
        try:
            return fetch_reviewed(model)
        except (RushesError, OSError) as exc:
            if error := unavailable(exc, model):
                raise error from exc
            message = OTHER
    else:
        message = CHOOSE
    err = EngineError("unavailable", message, fix=CHOOSE, envelope_kind="missing_tool", cause=REASON)
    err.fallback = False
    raise err


_SOUND: dict[tuple, bool] = {}  # (path, size, time) -> whether there is a sound track


def _has_sound(p: Path) -> bool:
    """Unknown counts as yes. Probed once for every file."""
    from .media import audio_streams, probe_media  # noqa: PLC0415

    st = p.stat()
    key = (str(p), st.st_size, st.st_mtime_ns)
    if key not in _SOUND:
        try:
            _SOUND[key] = bool(audio_streams(probe_media(p)))
        except Exception:  # noqa: BLE001 - a file that does not open yet
            return True
        if len(_SOUND) > 2000:
            _SOUND.clear()
    return _SOUND.get(key, True)


def transcripts(take: Path, files: list[Path], sound: set[Path] | None = None) -> dict[Path, Path | None]:
    """The transcript for each recording with sound, using the reader's probes when available."""
    from .footage_log import sidecar_of  # noqa: PLC0415
    from .media import AUDIO_EXT, VIDEO_EXT  # noqa: PLC0415
    from .stages.transcribe import _sidecar  # noqa: PLC0415

    recorded = [
        p for p in files if p.suffix.lower() in VIDEO_EXT | AUDIO_EXT and (p in sound if sound is not None else _has_sound(p))
    ]
    own = _sidecar(take) if len(recorded) == 1 else None
    return {p: sidecar_of(p) or own for p in recorded}


def _effective(prof: Any) -> Any:
    from . import model_decision, profiles  # noqa: PLC0415

    return model_decision.apply(prof) if isinstance(prof, profiles.Profile) else prof


def _model(prof: Any) -> str:
    from .engines.asr_model import profile_model  # noqa: PLC0415

    return profile_model(prof.get)


def state(prof: Any, take: Path | None = None) -> dict:
    """``{state, size, name}``. ``ready``: nothing has to be downloaded to read the words; ``missing``: the first words need a
    download of ``size`` bytes (None: not known); ``none``: no recogniser is installed. No connection, no model is loaded."""
    from .stages import transcribe as T  # noqa: PLC0415

    prof = _effective(prof)
    out = {"state": "ready", "size": None, "name": "Speech model"}
    if take is not None:
        from .storyboard.read import material  # noqa: PLC0415

        found = material(take) if take.is_dir() else []
        if found and all(transcripts(take, found).values()):
            return out
    if reason := (getattr(prof, "model_decisions", None) or {}).get("speech", {}).get("reason"):
        return {**out, "state": "failed", "message": reason, "reason": "other"}
    model = _model(prof)
    if model.endswith(".en"):
        out["name"] = "English speech model"
    ctx: Any = SimpleNamespace(p=prof.get, take=take)
    if T.asr_engine(ctx, sidecar=False) == "whisper.cpp":
        from .engines.asr_model import check_language

        check_language(str(T._whisper_cpp_model(ctx)), str(prof.get("transcribe.language", "en")))
        return out
    if not T.faster_whisper_here():  # a paired computer has its own model; the storyboard asks this one whenever it can
        return out if T._a_worker() else {**out, "state": "none"}
    return out if cached(model) else {**out, "state": "missing", "size": SIZES.get(model)}


# ----------------------------------------------------------------------------------------------------------- the failure
def _chain(e: BaseException | None) -> list[BaseException]:
    out: list[BaseException] = []
    while e is not None and e not in out:
        out.append(e)
        e = e.__cause__ or e.__context__
    return out


def _why(e: BaseException) -> str:
    """``disk``, ``network``, ``other`` (the hub refused for another reason), or "" when it was no download that failed."""
    seen = _chain(e)
    if any(getattr(x, "errno", None) in (errno.ENOSPC, errno.EDQUOT) for x in seen):
        return "disk"
    home = [(type(x).__module__.partition(".")[0], type(x).__name__) for x in seen]
    if any(name in ("RepositoryNotFoundError", "RevisionNotFoundError", "RemoteEntryNotFoundError") for _, name in home):
        return "other"
    for x, (package, name) in zip(seen, home):
        if isinstance(x, (ConnectionError, TimeoutError, socket.gaierror, HTTPException, urllib.error.URLError)):
            return "network"
        if package.startswith(("httpx", "httpcore", "requests", "urllib3")):
            return "network"
        if package == "huggingface_hub" and name in ("LocalEntryNotFoundError", "IncompleteSnapshotError", "HfHubHTTPError"):
            return "network"
    if any(package in ("huggingface_hub", "hf_xet") for package, _ in home) or _in_the_hub(e):
        return "other"
    return ""


def _in_the_hub(e: BaseException) -> bool:
    """Whether ``e`` came out of the hub's client: its fast download raises plain RuntimeErrors."""
    tb = e.__traceback__
    while tb is not None:
        if tb.tb_frame.f_globals.get("__name__", "").startswith("huggingface_hub"):
            return True
        tb = tb.tb_next
    return False


def _mb(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{math.ceil(n / 1e6)} MB"


def _room() -> int:
    """Bytes a download may fill, with the room left for the owner that every download leaves."""
    from .copies import disk_room  # noqa: PLC0415

    root = models.models_dir()
    free, keep = disk_room(next(p for p in (root, *root.parents) if p.exists()))
    return max(0, free - keep)


def _no_room(need: int | None) -> str:
    said = "There is not enough room for the speech model."
    short = (need or 0) - _room()
    if need and short > 0:
        return f"{said} It needs {_mb(need)}. Free at least {_mb(short)} on this disk and try again. {SAFE}"
    return f"{said}{f' It needs {_mb(need)}.' if need else ''} Free some space on this disk and try again. {SAFE}"


def unavailable(e: BaseException, model: str) -> EngineError | None:
    """The recogniser's own error when ``e``, raised while it loaded ``model``, means that the weights could not be fetched;
    else None. The technical text goes to the log only."""
    if isinstance(e, ValueError) and type(e).__name__ in ("ValueError", "HFValidationError"):
        return None  # no such model name: the setting is wrong, not the connection
    why = _why(e)
    if not why:
        return None
    log(f"speech model {model}: {type(e).__name__}: {e}")
    message = {"network": NO_NETWORK, "disk": ""}.get(why, OTHER) or _no_room(SIZES.get(model))
    fix = "free some space on the disk and try again" if why == "disk" else FIX
    err = EngineError("unavailable", message, fix=fix, envelope_kind="missing_tool", cause=REASON)
    err.fallback = False  # the processor needs the same file as the graphics card
    return err


# ---------------------------------------------------------------------------------------------------------- the download
@dataclass
class _Job:
    model: str
    done: int = 0
    total: int = 0
    over: bool = False
    paused: bool = False
    key: str = field(default_factory=lambda: secrets.token_hex(8))
    message: str = ""
    reason: str = ""
    stopped: threading.Event = field(default_factory=threading.Event)
    response: Any = None
    thread: threading.Thread | None = None
    seen: deque = field(default_factory=deque)  # (time, bytes) of the last ten seconds

    def check(self) -> None:
        if self.stopped.is_set():
            raise _Stopped

    def has(self, done: int) -> None:
        now = time.monotonic()
        self.done = done
        if not self.seen or now - self.seen[-1][0] >= 0.25:
            self.seen.append((now, done))
        while len(self.seen) > 1 and now - self.seen[0][0] > 10:
            self.seen.popleft()

    def left(self) -> int | None:
        if not self.seen:
            return None
        at, had = self.seen[0]
        took, got = time.monotonic() - at, self.done - had
        return math.ceil((self.total - self.done) * took / got) if took >= 1 and got > 0 else None

    def end(self) -> None:
        """Stop, also in the middle of waiting for a line that has gone quiet."""
        self.stopped.set()
        with contextlib.suppress(Exception):  # closing it from here would wait for the reader
            self.response.fp.raw._sock.shutdown(socket.SHUT_RDWR)


class Fetch:
    """The one download of a speech model on this server, in the background."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._job: _Job | None = None

    def transfer(self) -> dict | None:
        """Observe a download from another view, independently of the current taste."""
        with self._lock:
            job = self._job
            if not job or job.over and not job.paused:
                return None
            return dict(
                id=job.key,
                model=job.model,
                state="paused" if job.paused else "downloading",
                done=job.done,
                size=job.total or SIZES.get(job.model),
            )

    def control(self, key: str, action: str) -> None:
        """A late click cannot pause a different profile's download."""
        with self._lock:
            job = self._job
            if not job or job.key != key or (job.over and not job.paused):
                raise ValueError
            if action == "cancel":
                job.end()
                self._job = None
            elif action == "pause":
                job.paused = True
                job.end()
            elif action == "resume" and job.paused:
                self._begin(job.model)
            else:
                raise ValueError

    def _begin(self, model: str) -> None:
        job = self._job = _Job(model)
        job.thread = threading.Thread(target=self._run, args=(job,), name="speech-model", daemon=True)
        job.thread.start()

    def view(self, prof: Any, take: Path | None = None) -> dict:
        """``state``, or ``{state: downloading, done, total, left}`` (``total`` None until it is known, ``left`` in seconds or
        None), or ``{state: failed, message, reason}``; ``size`` and ``name`` are always there."""
        prof = _effective(prof)
        job = self._job
        finishing = job is not None and not job.over
        now = state(prof, take)
        if job is None or now["state"] == "failed" or job.model != _model(prof):
            return now
        # A final file becomes visible just before the installer checks the complete package and
        # releases its lock. Keep the progress bar until it has finished that check.
        if now["state"] != "missing" and not (finishing and take is None and now["state"] == "ready"):
            return now
        if job.paused or finishing:
            return {
                **now,
                "state": "downloading",
                "done": job.done,
                "total": job.total or None,
                "left": None if job.paused else job.left(),
                "paused": job.paused,
            }
        if job.message:
            return {**now, "state": "failed", "message": job.message, "reason": job.reason}
        return now

    def start(self, prof: Any, *, automatic: bool = False) -> dict:
        """Begin, or go on where an earlier try ended. Pressed twice, it is the same download."""
        prof = _effective(prof)
        now = state(prof)
        if now["state"] == "failed":
            return now
        model = _model(prof)
        with self._lock:
            going = self._job if self._job and (self._job.paused or not self._job.over) else None
            if going and going.model != model:
                return {**now, "state": "failed", "message": ANOTHER, "reason": "other"} if now["state"] == "missing" else now
            if now["state"] == "missing" and going is None:
                selected = (getattr(prof, "model_decisions", None) or {}).get("speech", {}).get("computer")
                if model not in PACKAGES or origin.guarded() or (automatic and (selected or not auto_fetch(model))):
                    return {**now, "state": "failed", "message": CHOOSE, "reason": "other"}
                self._begin(model)
        return self.view(prof)

    def downloading(self) -> bool:
        job = self._job
        return job is not None and not job.over and not job.paused

    def pause(self, prof: Any, on: bool) -> None:
        prof = _effective(prof)
        with self._lock:
            job = self._job
            if job is None or job.model != _model(prof) or (job.over and not job.paused) or job.paused == on:
                return
            if on:
                job.paused = True
                job.end()
                return
            self._job = None
        self.start(prof)

    def stop(self) -> None:
        """End the download now. What has arrived stays for the next time."""
        with self._lock:
            job = self._job
            if job is None or (job.over and not job.paused):
                return
            self._job = None
        job.end()
        if job.thread is not None:
            job.thread.join(2.0)

    @staticmethod
    def _run(job: _Job) -> None:
        from .stages.transcribe import _quiet_hub  # noqa: PLC0415

        try:
            with _quiet_hub():
                _fetch(job)
            if not cached(job.model):
                raise OSError("the downloaded folder is not complete")
        except _Stopped:
            pass
        except Exception as e:  # noqa: BLE001 - whatever it was, the page gets a sentence and the log the rest
            if not job.stopped.is_set():
                log(f"speech model {job.model}: {type(e).__name__}: {e}")
                job.reason = _why(e) or "other"
                need = max(0, job.total - job.done) if job.total else SIZES.get(job.model)
                job.message = {"network": NO_NETWORK, "disk": ""}.get(job.reason, OTHER) or _no_room(need)
        finally:
            job.over = True


def fetch_reviewed(model: str, progress: models.Progress | None = None) -> Path:
    """An explicit installation. Preparation can pass its usual file progress callback."""
    return _fetch(_Job(model), progress)


def _fetch(job: _Job, progress: models.Progress | None = None) -> Path:
    """Use the common installer, including its lock, resume identity, verification and disk allowance."""
    from huggingface_hub import constants  # noqa: PLC0415

    record = entry(job.model)
    if folder := _folder(job.model):
        return folder
    if origin.guarded():
        raise RushesError("usage", CHOOSE, fix=CHOOSE)
    if constants.HF_HUB_OFFLINE:
        raise ConnectionError("offline mode is switched on for the hub")
    mid = record["id"]
    job.total = sum(f["size"] for f in record["files"])
    counts = {f["name"]: f["size"] - models.remaining(mid, registry=[{**record, "files": [f]}]) for f in record["files"]}
    job.has(sum(counts.values()))

    def report(model: str, name: str, done: int, size: int) -> None:
        job.check()
        if name:
            counts[name] = done
            job.has(sum(counts.values()))
        if progress:
            progress(model, name, done, size)

    def response(opened: Any) -> None:
        job.response = opened
        if opened is not None:
            job.check()

    def retry(run: Callable[[], None], label: str) -> None:
        empty = 0
        while True:
            job.check()
            before = job.done
            try:
                return run()
            except (OSError, RushesError) as e:
                job.check()
                empty = 0 if job.done > before else empty + 1
                if empty >= TRIES or not any(map(passing_network_error, _chain(e))):
                    raise
                log(f"{label} stopped after {job.done} bytes. Trying again.")
                job.stopped.wait(WAIT_S)

    folder = models.fetch(mid, registry=[record], progress=report, response=response, retry=retry)
    if not _only_reviewed(folder, record):
        raise OSError("the speech model folder contains an unexpected file")
    return folder
