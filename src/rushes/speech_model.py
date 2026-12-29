"""The speech model on this computer: whether it is there, how big it is, and its download, which can be watched and stopped.

The recogniser fetches its weights by itself the first time somebody's words are read. This says so beforehand (``state``),
fetches them where a page can show it (``Fetch``), and gives the failure plain words where they are needed (``unavailable``).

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
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import math
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from fnmatch import fnmatch
from http.client import HTTPException, IncompleteRead
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from .engines.ports import EngineError
from .pipeline import StageFailed
from .util import log

REASON = "speech_model"  # ``error.reason`` of the JSON envelope, by which a page knows this failure
SAFE = "Your footage is safe."
NO_NETWORK = "Your footage is safe, but Rushes could not download the speech model, so check your internet connection."
OTHER = f"The speech model could not be downloaded. Try again later. {SAFE}"
ANOTHER = "Another speech model is being downloaded. Try again when it is finished."
FIX = "connect to the internet and try again, or put a transcript.srt, transcript.vtt or transcript.json in the take folder"

BIG = "model.bin"
WANTED = ("config.json", "preprocessor_config.json", BIG, "tokenizer.json", "vocabulary.*")  # what faster-whisper asks for
# Bytes of those files together, to the nearest million: the weights in 16 bits as the model's layers add up, and 3 MB of
# word lists. For the offer only: a download counts with the sizes the hub gives.
SIZES = {
    "tiny": 78_000_000,
    "tiny.en": 78_000_000,
    "base": 148_000_000,
    "base.en": 148_000_000,
    "small": 486_000_000,
    "small.en": 486_000_000,
    "medium": 1_531_000_000,
    "medium.en": 1_531_000_000,
    "large-v3": 3_090_000_000,
    "large-v3-turbo": 1_621_000_000,
    "turbo": 1_621_000_000,
}
TURBO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
CHUNK = 1 << 18
TIMEOUT_S = 15
TRIES, WAIT_S = 4, 2.0  # connections in a row that bring nothing, and the pause between them


class NoSpeechModel(StageFailed):
    """The words cannot be read because the model is not here and could not be fetched. ``error.reason`` names it."""

    def __init__(self, message: str, fix: str = FIX):
        super().__init__(message, kind="missing_tool", fix=fix, detail=message)

    def as_dict(self) -> dict[str, Any]:
        return {**super().as_dict(), "reason": REASON}


class _Stopped(Exception):
    pass


class _NoRoom(Exception):
    pass


# ------------------------------------------------------------------------------------------------------------- the state
def repo_of(model: str) -> str | None:
    """The hub's folder of a model name, as faster-whisper names it (without importing it for the pinned ones)."""
    from .engines.asr import MODEL_REVISIONS  # noqa: PLC0415

    if "/" in model:
        return model
    if model in MODEL_REVISIONS:
        return TURBO if "turbo" in model else f"Systran/faster-whisper-{model}"
    try:
        from faster_whisper.utils import _MODELS  # noqa: PLC0415
    except ImportError:
        return None
    return _MODELS.get(model)


def _pin(model: str) -> str | None:
    from .engines.asr import MODEL_REVISIONS  # noqa: PLC0415

    return MODEL_REVISIONS.get(model)


def _root() -> Path:
    """The folder the recogniser looks in: ``RUSHES_MODELS``, else the hub's own."""
    from huggingface_hub import constants  # noqa: PLC0415

    return Path(os.environ.get("RUSHES_MODELS") or constants.HF_HUB_CACHE).expanduser().resolve()


def cached(model: str) -> bool:
    """Whether the recogniser can load ``model`` (a name, a hub id or a folder) without a connection."""
    from .versions import speech

    if installed := speech(model):
        from .models import _intact

        root, row = installed
        return all(_intact(root / f["name"], f, deep=False) for f in row["files"])
    return original_cached(model)


def original_cached(model: str) -> bool:
    """The pinned Hub copy, including when Settings needs to show a replacement for a withdrawn revision."""
    if Path(model).is_dir():
        return True
    try:
        from huggingface_hub import try_to_load_from_cache  # noqa: PLC0415
    except ImportError:
        return False
    repo, pin = repo_of(model), _pin(model)
    if repo is None:
        return False

    def there(name: str) -> bool:
        return isinstance(try_to_load_from_cache(repo, name, cache_dir=_root(), revision=pin), str)

    needed = (BIG, "config.json", *(["tokenizer.json"] if pin else []))
    return all(map(there, needed)) and any(map(there, ("vocabulary.txt", "vocabulary.json")))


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


def _model(prof: Any) -> str:
    from .engines.asr_model import profile_model  # noqa: PLC0415

    return profile_model(prof.get)


def state(prof: Any, take: Path | None = None) -> dict:
    """``{state, size, name}``. ``ready``: nothing has to be downloaded to read the words; ``missing``: the first words need a
    download of ``size`` bytes (None: not known); ``none``: no recogniser is installed. No connection, no model is loaded."""
    from .stages import transcribe as T  # noqa: PLC0415

    model = _model(prof)
    out = {"state": "ready", "size": None, "name": "English speech model" if model.endswith(".en") else "Speech model"}
    if take is not None:
        from .storyboard.read import material  # noqa: PLC0415

        found = material(take) if take.is_dir() else []
        if found and all(transcripts(take, found).values()):
            return out
    ctx: Any = SimpleNamespace(p=prof.get, take=take)
    if T.asr_engine(ctx, sidecar=False) == "whisper.cpp":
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
    if any(isinstance(x, _NoRoom) or getattr(x, "errno", None) in (errno.ENOSPC, errno.EDQUOT) for x in seen):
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

    root = _root()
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

    def view(self, prof: Any, take: Path | None = None) -> dict:
        """``state``, or ``{state: downloading, done, total, left}`` (``total`` None until it is known, ``left`` in seconds or
        None), or ``{state: failed, message, reason}``; ``size`` and ``name`` are always there."""
        now, job = state(prof, take), self._job
        if now["state"] != "missing" or job is None or job.model != _model(prof):
            return now
        if job.paused or not job.over:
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

    def start(self, prof: Any) -> dict:
        """Begin, or go on where an earlier try ended. Pressed twice, it is the same download."""
        now, model = state(prof), _model(prof)
        with self._lock:
            going = self._job if self._job and (self._job.paused or not self._job.over) else None
            if going and going.model != model:
                return {**now, "state": "failed", "message": ANOTHER, "reason": "other"} if now["state"] == "missing" else now
            if now["state"] == "missing" and going is None:
                job = self._job = _Job(model)
                job.thread = threading.Thread(target=self._run, args=(job,), name="speech-model", daemon=True)
                job.thread.start()
        return self.view(prof)

    def downloading(self) -> bool:
        job = self._job
        return job is not None and not job.over and not job.paused

    def pause(self, prof: Any, on: bool) -> None:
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


def _fetch(job: _Job) -> None:
    """The small files by the hub's own client, then the weights, which make the model ready the moment they are in place. The
    client throws away a file it did not finish, so the large one is loaded here."""
    from huggingface_hub import HfApi, constants, snapshot_download  # noqa: PLC0415
    from huggingface_hub.errors import OfflineModeIsEnabled  # noqa: PLC0415
    from tqdm.auto import tqdm  # noqa: PLC0415

    def silent(self: Any, *args: Any, **kwargs: Any) -> None:
        tqdm.__init__(self, *args, **{**kwargs, "disable": True})

    if constants.HF_HUB_OFFLINE:
        raise OfflineModeIsEnabled("offline mode is switched on for the hub")
    repo, pin, root = repo_of(job.model), _pin(job.model), _root()
    if repo is None:
        raise ValueError("no such model")
    info = HfApi().model_info(repo, revision=pin, files_metadata=True)
    files = {f.rfilename: f for f in info.siblings or [] if any(fnmatch(f.rfilename, w) for w in WANTED)}
    big, commit = files.pop(BIG), info.sha
    if not commit or (pin and commit != pin):
        raise ValueError("the hub answered with another revision")
    if big.lfs is None:
        raise ValueError("the hub gave no checksum for the weights")
    quiet = type("Quiet", (tqdm,), {"__init__": silent})  # no progress bar in the server's log
    small = sum(f.size or 0 for f in files.values())
    size, sha = int(big.lfs.size), str(big.lfs.sha256)
    folder = root / f"models--{repo.replace('/', '--')}"
    part = folder / f"{BIG}.{sha[:16]}.part"
    held = part.stat().st_size if part.is_file() else 0
    job.total, job.done = small + size, min(held, size)
    job.check()
    if small + size - job.done > _room():
        raise _NoRoom
    snapshot_download(
        repo, revision=pin, cache_dir=root, allow_patterns=[w for w in WANTED if w != BIG], max_workers=2, tqdm_class=quiet
    )
    target = folder / "snapshots" / commit / BIG
    with _alone(job, root / ".locks" / folder.name / f"{sha}.lock"):
        if not target.is_file():
            _weights(job, (repo, commit), part, target, size, sha, small)


@contextlib.contextmanager
def _alone(job: _Job, path: Path):  # noqa: ANN202
    """The lock the hub's client takes for the same file: a recogniser that starts meanwhile waits, then finds it there."""
    from filelock import Timeout  # noqa: PLC0415
    from huggingface_hub.utils import WeakFileLock  # noqa: PLC0415

    path.parent.mkdir(parents=True, exist_ok=True)
    while True:
        job.check()
        lock = WeakFileLock(path, timeout=0.5)
        try:
            lock.__enter__()
        except Timeout:
            continue
        break
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


def _weights(job: _Job, where: tuple[str, str], part: Path, target: Path, size: int, sha: str, before: int) -> None:
    """The large file into ``part``, from where it ended last time; moved to ``target`` once it is the expected one."""
    from huggingface_hub import hf_hub_url  # noqa: PLC0415

    from .models import _HttpsOnly  # noqa: PLC0415

    url = hf_hub_url(where[0], BIG, revision=where[1])
    secure = [_HttpsOnly] if url.startswith("https:") else []  # HF_ENDPOINT may name a server in the house
    digest, have = hashlib.sha256(), 0
    if part.is_file() and part.stat().st_size <= size:
        with open(part, "rb") as old:
            while chunk := old.read(1 << 22):
                job.check()
                digest.update(chunk)
                have += len(chunk)
    job.seen.clear()
    job.has(before + have)
    empty = 0
    while have < size:
        job.check()
        first = have
        headers = {"user-agent": "rushes-models"} | ({"range": f"bytes={have}-"} if have else {})
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.build_opener(*secure).open(request, timeout=TIMEOUT_S) as r:
                job.response = r
                if r.status != 206:  # the whole file again, from a server that knows no parts
                    digest, have, first = hashlib.sha256(), 0, 0
                with open(part, "ab" if have else "wb") as out:
                    while have <= size and (chunk := r.read1(CHUNK)):
                        job.check()
                        out.write(chunk)
                        digest.update(chunk)
                        have += len(chunk)
                        job.has(before + have)
            if have < size:
                raise IncompleteRead(b"", size - have)
        except (OSError, HTTPException) as e:
            job.check()
            empty = 0 if have > first else empty + 1
            if _why(e) != "network" or empty >= TRIES or 400 <= getattr(e, "code", 0) < 500:
                raise
            log(f"speech model: {type(e).__name__}: {e}; going on from {have} bytes")
            job.stopped.wait(WAIT_S)
        finally:
            job.response = None
    job.check()
    if have != size or digest.hexdigest() != sha:
        part.unlink(missing_ok=True)
        raise ValueError("the downloaded file is not the expected one")
    os.replace(part, target)
