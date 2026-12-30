"""Model weights: hashed downloads, separate from `rushes run` (`rushes models list|fetch|path`).

Rushes never hosts weights. ``components/registry.yaml`` (the ``models:`` list) points at the upstream release file of
each model with a sha256 pin and a size. ``fetch`` is the only code that touches the network: it streams to a ``.part``
file next to the target, checks size and sha256, and renames into place, so a wrong download stores nothing. One that breaks
off keeps its ``.part``, and the next try goes on from there.
``model_path`` is offline: it returns the verified location or raises ``missing_tool`` with the fetch command.
A plugin-tier model (non-permissive licence) needs ``accept_licence``. If upstream removes a file the entry is
``unavailable`` and engines report it (DESIGN section 19).

The **core set** (``core_set: true`` in the registry; `core_ids`) is the permissively licensed models a default run
uses (face finding, face landmarks, the MediaPipe segmenters: 21 MB; the CTC word aligner the built-in profiles' filler
cuts need: 378 MB): ``rushes models fetch --core`` fetches them all, and
``rushes doctor`` names that command while any is missing. A run never downloads on its own: when a stage degrades
for a missing model, `degraded` logs one WARNING per run with the command and emits a ``notice`` event (``fix``) for
the GUI. With ``models.auto_fetch_core = true`` in the profile it fetches the model instead, on first need, with
progress events.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import importlib
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from functools import lru_cache, partial
from http.client import HTTPException, IncompleteRead
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .cache import atomic_write, file_lock, replace_shared
from .contract import RushesError
from .util import link_into_place, log, retry_download, user_cache_dir

if TYPE_CHECKING:
    from .pipeline import Ctx

CHUNK = 1 << 20
TIMEOUT_S = 60
CORE_CMD = "rushes models fetch --core"
# progress(model id, file name, bytes so far, file size): called per chunk while a file downloads, and with an empty name
# while another program fetches the same model
Progress = Callable[[str, str, int, int], None]


def models_dir() -> Path:
    """``RUSHES_MODELS``, else ``<user cache>/models`` (``$XDG_CACHE_HOME/rushes/models`` on Linux)."""
    env = os.environ.get("RUSHES_MODELS")
    return Path(env) if env else user_cache_dir() / "models"


def load(path: Path | None = None) -> list[dict]:
    """The registry's ``models:`` list. Each call returns its own copy (the parse is kept: ``deps.load_models``)."""
    from .deps import load_models  # noqa: PLC0415

    rows = load_models(path)
    if path is None:
        # The stage key includes the selected content in pipeline.cache_key. It need not
        # include the installer, release checks and unrelated plugin inventory.
        versions = importlib.import_module(".versions", __package__)
        for row in rows:
            if installed := versions.selected("model/" + row["id"], listing=True):
                root, release = installed
                row.update(files=release["files"], version=release["version"], _installed=str(root))
    return rows


def _entry(id: str, registry: list[dict] | None) -> dict:
    reg = load() if registry is None else registry
    for m in reg:
        if m["id"] == id:
            return m
    raise RushesError("usage", f"no model {id!r} in the registry", fix="rushes models list")


def _files(m: dict) -> list[Path]:
    if "_installed" in m:
        return [Path(m["_installed"]) / f["name"] for f in m["files"]]
    # Two tools use the same landmarker. Keep old installs usable in either location.
    mid = m["id"]
    if mid in ("face-landmarker", "mediapipe-face-landmarker"):
        mid = "mediapipe-face-landmarker"
        if not (models_dir() / mid).exists() and (models_dir() / "face-landmarker").exists():
            mid = "face-landmarker"
    return [models_dir() / mid / f["name"] for f in m["files"]]


def _safe(p: Path, root: Path | None = None) -> bool:
    """A managed file must stay under the model store, without links to personal files."""
    try:
        at = root or models_dir()
        rel = p.relative_to(at)
        if not rel.parts or ".." in rel.parts:
            return False
        for part in rel.parts:
            at = at / part
            if at.is_symlink() or getattr(at, "is_junction", lambda: False)():
                return False
        return not p.exists() or (p.is_file() and p.stat().st_nlink == 1)
    except (ValueError, OSError):
        return False


def _part(dest: Path) -> Path:
    return dest.with_name(dest.name + ".part")


def _restart(part: Path) -> Path:
    return part.with_name(part.name + ".restart")


def _keep_longer(part: Path, held: int) -> None:
    """A conflicting reply shares the part's identity. A failed move leaves both for the next try."""
    other = _restart(part)
    if other.is_file():
        if other.stat().st_size > held:
            replace_shared(other, part)
        else:
            other.unlink()
    _identity(other).unlink(missing_ok=True)


def _identity(part: Path) -> Path:
    return part.with_name(part.name + ".identity")


def _pin(m: dict, f: dict) -> str:
    pin = "|".join(str(x) for x in (m["id"], m.get("pinned_version", ""), f["name"], f["size"], f["sha256"]))
    return pin + "|" + f["git"] if f.get("git") else pin


def _shared_id(pin: str) -> str:
    return pin.removeprefix("mediapipe-") if pin.startswith("mediapipe-face-landmarker|") else pin


def _held(part: Path, identity: str) -> int:
    try:
        if part.is_file():
            saved = _identity(part).read_text(encoding="utf-8")
            # Both landmarker names share one file. Older downloads recorded either name.
            if _shared_id(saved) == _shared_id(identity):
                return part.stat().st_size
    except (FileNotFoundError, UnicodeError):
        pass
    return 0


@lru_cache(maxsize=256)
def _checked(p: Path, fingerprint: tuple) -> str:
    return _sha256(p)


def digest(p: Path) -> str:
    """Reuse a hash only for unchanged bytes on the same file; never trust just the size or the stamp."""
    st = p.stat()
    return _checked(p, (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))


def _stamp(p: Path) -> Path:
    return p.with_name(p.name + ".sha256")


def _intact(p: Path, f: dict, *, deep: bool, root: Path | None = None) -> bool:
    """Check both the verification stamp and content. A deep check bypasses the process hash cache."""
    if root is None and not p.is_relative_to(models_dir()):
        root = importlib.import_module(".update_catalogue", __package__).folder() / "versions"
    if not p.is_file() or not _safe(p, root) or not _safe(_stamp(p), root) or p.stat().st_size != f["size"]:
        return False
    try:
        if _stamp(p).read_text(encoding="utf-8").strip() != f["sha256"]:
            return False
    except (OSError, UnicodeError):
        return False
    return (_sha256(p) if deep else digest(p)) == f["sha256"] and _git_matches(p, f)


def _git_matches(path: Path, f: dict) -> bool:
    """An ordinary Git helper must satisfy its Hub blob ID as well as the pinned SHA-256."""
    if not f.get("git"):
        return True
    blob = hashlib.sha1(f"blob {f['size']}\0".encode(), usedforsecurity=False)
    with path.open("rb") as content:
        while chunk := content.read(CHUNK):
            blob.update(chunk)
    return blob.hexdigest() == f["git"]


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def status(m: dict, *, deep: bool = False) -> str:
    """``fetched`` (all bytes verified), ``unavailable`` (upstream removed it) or ``missing``."""
    if all(_intact(p, f, deep=deep) for p, f in zip(_files(m), m["files"], strict=True)):
        return "fetched"
    return "unavailable" if m.get("unavailable") else "missing"


def listing(registry: list[dict] | None = None) -> list[dict]:
    return [
        {
            "id": m["id"],
            "name": m.get("name", m["id"]),
            "licence": m["licence"],
            "tier": m["tier"],
            "size": sum(f["size"] for f in m["files"]),
            "status": status(m),
        }
        for m in (load() if registry is None else registry)
    ]


def model_path(id: str, *, registry: list[dict] | None = None) -> Path:
    """The verified local file (the folder for a multi-file model); offline."""
    m = _entry(id, registry)
    if registry is None:
        catalogue = importlib.import_module(".update_catalogue", __package__)
        if why := catalogue.withdrawal("model/" + id, m.get("version", m["files"][0]["sha256"])):
            raise RushesError("missing_tool", why)
    files = _files(m)
    if m.get("_installed"):
        importlib.import_module(".versions", __package__).verify_files(files[0].parent, m["files"])
    if status(m) != "fetched":
        raise RushesError("missing_tool", f"model {id} is not downloaded", fix=f"rushes models fetch {id}")
    return files[0] if len(files) == 1 else files[0].parent


def remaining(id: str, *, registry: list[dict] | None = None) -> int:
    """Bytes of a model that still have to arrive: without its finished files and what is kept of a broken download."""
    m = _entry(id, registry)
    return sum(_left(p, m, f) for p, f in zip(_files(m), m["files"], strict=True))


def _left(dest: Path, m: dict, f: dict, *, deep: bool = False) -> int:
    # A rename or a stamp may still be due, even when all the bytes are here.
    if "_installed" in m:
        return 0 if _intact(dest, f, deep=deep) else f["size"]
    part = _part(dest)
    other = _restart(part)
    identity = _pin(m, f)
    repair = _held(other, identity) if _safe(other) and _safe(_identity(other)) else 0
    for path in (dest, part, other) if repair else (dest, part):
        if path.is_file() and _safe(path) and path.stat().st_size == f["size"]:
            if (_sha256(path) if deep else digest(path)) == f["sha256"] and _git_matches(path, f):
                return 0
    held = _held(part, identity) if _safe(part) and _safe(_identity(part)) else 0
    held = max(held, repair)
    return f["size"] - held if held < f["size"] else f["size"]


def drop_partial(id: str, *, registry: list[dict] | None = None) -> None:
    """Delete what is kept of a model's broken download. Never waits: while another download of it goes on, it is that one's."""

    class Going(Exception):
        pass

    def going() -> None:
        raise Going

    with contextlib.suppress(Going), _one_at_a_time(id, going):
        for p in _files(_entry(id, registry)):
            with contextlib.suppress(OSError):
                part = _part(p)
                other = _restart(part)
                if _safe(other) and _safe(_identity(other)) and _identity(other).is_file():
                    other.unlink(missing_ok=True)
                    _identity(other).unlink()
                if _safe(part) and _safe(_identity(part)):
                    part.unlink(missing_ok=True)
                    _identity(part).unlink(missing_ok=True)


@contextlib.contextmanager
def _one_at_a_time(id: str, waiting: Callable[[], None] = lambda: None) -> Iterator[None]:
    """Two downloads of one model would write into the same ``.part``: the second waits (and can be stopped: ``waiting``
    may raise), then finds the file. The two landmarker IDs share a lock."""
    key = "mediapipe-face-landmarker" if id == "face-landmarker" else id
    with file_lock(user_cache_dir() / "locks" / f"model-{key}.lock", waiting):
        yield


def _check_url(url: str) -> None:
    u = urllib.parse.urlparse(url)
    loopback = u.hostname in {"127.0.0.1", "localhost", "::1"}
    if u.scheme != "https" and not (u.scheme == "http" and loopback):
        raise RushesError("usage", "The model address is not secure.", fix="You can use an HTTPS address.")


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Every redirect target goes through the same scheme check as the registry url."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@contextlib.contextmanager
def _partial(part: Path) -> Iterator[Path]:
    """Like `atomic_write`, but what arrived stays in ``part`` when the connection drops, for the next try."""
    part.parent.mkdir(parents=True, exist_ok=True)
    yield part


def _publish(dest: Path, f: dict) -> None:
    """Only move verified bytes. If the move or stamp fails, the next try can finish offline."""
    part = _part(dest)
    if part.is_file():
        with part.open("r+b") as saved:
            os.fsync(saved.fileno())
        # A different revision may still work. Leave it in place until the whole download has passed.
        bad = None
        if dest.exists():
            bad = dest.with_name(dest.name + ".damaged")
            number = 0
            while os.path.lexists(bad):
                number += 1
                bad = dest.with_name(f"{dest.name}.damaged-{number}")
            if not _stamp(dest).is_file() or not _safe(bad, dest.parent):
                raise RushesError("usage", "An existing file is in the way.", fix="You can choose another model folder.")
            link_into_place(dest, bad)
        try:
            replace_shared(part, dest)
        except OSError:
            if bad is not None:
                bad.unlink()
            raise
    _identity(part).unlink(missing_ok=True)
    with atomic_write(_stamp(dest)) as stamp:
        stamp.write_text(f["sha256"] + "\n", encoding="utf-8")


@contextlib.contextmanager
def _file_errors() -> Iterator[None]:
    """Keep paths out of notices and the original error number available to the setup screen."""
    try:
        yield
    except OSError as e:
        if e.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)):
            raise RushesError("missing_tool", "The disk is full.", fix="You can free some space and try again.") from e
        raise RushesError(
            "missing_tool", "Rushes could not read or save the model.", fix="You can check the folder and try again."
        ) from e


@_file_errors()
def _download(
    f: dict, dest: Path, mid: str, progress: Progress | None = None, *, resume: bool = False, offline: bool = False
) -> None:
    """Single-file installers own their store. Publish only after every check on this file passes."""
    _download_part(f, dest, mid, progress, resume=resume, offline=offline, identity=_pin({"id": mid}, f), root=dest.parent)
    if resume:
        _publish(dest, f)


def _download_part(
    f: dict,
    dest: Path,
    mid: str,
    progress: Progress | None = None,
    *,
    resume: bool = False,
    response: Callable[[Any], None] | None = None,
    identity: str,
    offline: bool = False,
    root: Path | None = None,
    authorize: Callable[[urllib.request.Request], None] | None = None,
) -> None:
    """``resume`` keeps an interrupted download as ``<dest>.part`` and goes on from there."""
    _check_url(f["url"])
    headers = {"user-agent": "rushes-models"}
    part = _part(dest)
    other = _restart(part)
    if not all(_safe(p, root) for p in (dest, part, other, _identity(part), _identity(other), _stamp(dest))):
        raise RushesError(
            "usage", "The model folder contains a link or an unexpected file.", fix="You can choose a separate model folder."
        )
    held = 0
    if resume:
        if _held(other, identity):
            _keep_longer(part, part.stat().st_size if part.is_file() else 0)
        held = _held(part, identity)
        # A full disk can interrupt either the last progress check or the stamp after the rename.
        for path in (dest, part):
            if path.is_file() and path.stat().st_size == f["size"] and _sha256(path) == f["sha256"]:
                if not _git_matches(path, f):
                    raise RushesError("stage_failed", "The Git file changed.", fix="You can check the revision again.")
                if path == dest:
                    part.unlink(missing_ok=True)
                elif dest.exists() and not _stamp(dest).is_file():
                    raise RushesError(
                        "usage", "A file here does not belong to Rushes.", fix="You can choose a separate model folder."
                    )
                return
        if dest.exists() and not _stamp(dest).is_file():
            raise RushesError("usage", "A file here does not belong to Rushes.", fix="You can choose another model folder.")
        if part.exists() and not held:
            part.unlink()
    if offline:
        raise RushesError("locked", "This download is incomplete. Connect to the internet to finish it.")
    if held >= f["size"]:
        part.unlink()
        held = 0
    # A server may decline a range. Ask for the whole file once, still keeping the saved prefix.
    for offset in [held, 0] if held else [0]:
        if offset:
            headers["range"] = f"bytes={offset}-"
        else:
            headers.pop("range", None)
        req = urllib.request.Request(f["url"], headers=headers)
        if authorize:
            authorize(req)
        try:
            with (
                urllib.request.build_opener(_HttpsOnly).open(req, timeout=TIMEOUT_S) as r,
                _partial(part) if resume else atomic_write(dest) as tmp,
            ):
                if response:
                    response(r)
                if resume and not held:
                    with atomic_write(_identity(part)) as marker:
                        marker.write_text(identity, encoding="utf-8")
                start = offset if getattr(r, "status", 200) == 206 else 0
                said = getattr(r, "headers", None) or {}
                if "text/html" in str(said.get("content-type", "")).lower():
                    raise RushesError(
                        "stage_failed",
                        "A web page arrived instead of the model.",
                        fix="You can check the connection and try again.",
                    )
                span = said.get("content-range")
                if span and span != f"bytes {start}-{f['size'] - 1}/{f['size']}":
                    if offset:
                        continue
                    raise RushesError("stage_failed", "The server sent the wrong part of this file.")
                if _receive(r, tmp, f, mid, progress, start, held):
                    return
                # The saved beginning or the new tail was wrong. Compare with a full response.
        except urllib.error.HTTPError as e:
            if offset and e.code in (400, 403, 405, 416):
                continue
            gone = e.code in (404, 410)
            raise RushesError(
                "engine_unavailable" if gone else "stage_failed",
                f"The model download failed (HTTP {e.code}).",
                fix="You can choose another model." if gone else "You can try again later.",
            ) from e
        except (urllib.error.URLError, HTTPException, ConnectionError, TimeoutError) as e:
            raise RushesError("stage_failed", "The model download stopped.", fix="You can try again later.") from e
        finally:
            if response:
                response(None)
            if resume and not part.exists():
                _identity(part).unlink(missing_ok=True)


def _prefix(path: Path, read: Callable[[int], bytes], held: int) -> Path:
    """Skip a repeated beginning. Only a conflicting reply needs space for a second copy."""
    with path.open("rb") as saved:
        pos = 0
        while pos < held:
            chunk = read(min(CHUNK, held - pos))
            if not chunk:
                raise IncompleteRead(b"", held - pos)
            if saved.read(len(chunk)) != chunk:
                target = _restart(path)
                if target.exists():
                    raise RushesError("usage", "An existing file is in the way.", fix="You can choose another model folder.")
                with atomic_write(target) as tmp, tmp.open("wb") as changed:
                    with atomic_write(_identity(target)) as marker:
                        marker.write_bytes(_identity(path).read_bytes())
                    saved.seek(0)
                    while pos:
                        same = saved.read(min(pos, CHUNK))
                        if not same:
                            raise OSError("The saved part changed during the download.")
                        changed.write(same)
                        pos -= len(same)
                    changed.write(chunk)
                return target
            pos += len(chunk)
    return path


def _receive(r: Any, path: Path, f: dict, mid: str, progress: Progress | None, start: int, held: int) -> bool:
    """Append only new bytes, even if the server starts at zero. Never truncate a longer part."""
    size = f["size"]
    length = (getattr(r, "headers", None) or {}).get("content-length")
    if length is not None:
        if not re.fullmatch(r"[0-9]{1,20}", str(length)):
            raise RushesError("stage_failed", "The server sent an invalid file length.")
        if start + int(length) != size:
            how = "more than" if start + int(length) > size else "less than"
            raise RushesError("stage_failed", f"The server offered {how} the expected {size} bytes.")
    read = getattr(r, "read1", r.read)
    target = _prefix(path, read, held) if held and not start else path
    try:
        with open(target, "ab") as out:
            n = out.tell()
            while chunk := read(CHUNK):
                n += len(chunk)
                if n > size:
                    raise RushesError("stage_failed", f"The server sent more than the expected {size} bytes.")
                out.write(chunk)
                if progress and n < size:
                    out.flush()  # setup checks the file size before deciding how much room is still needed
                    progress(mid, f["name"], n, size)
        if n < size:
            raise IncompleteRead(b"", size - n)
        if _sha256(target) != f["sha256"]:
            if not held or target != path:
                target.unlink()
            else:
                with path.open("r+b") as out:
                    out.truncate(held)
            if start:
                return False
            raise RushesError(
                "stage_failed",
                "The downloaded file failed its content check (sha256).",
                fix="You can try again or choose another model.",
            )
        if not _git_matches(target, f):
            target.unlink()
            raise RushesError("stage_failed", "The Git file changed.", fix="You can check the revision again.")
        if progress:
            progress(mid, f["name"], size, size)
        return True
    finally:
        if target != path:
            _keep_longer(path, held)


def available(need: int = 0) -> int:
    """For large requests include any shortfall in the reserve. A small file can use the last MiB."""
    disk_room = importlib.import_module(".copies", __package__).disk_room
    root = models_dir()
    here = next((p for p in (root, *root.parents) if p.exists()), None)
    if here is None:
        raise RushesError("missing_tool", "The model folder is unavailable.", fix="You can reconnect the drive.")
    free, keep = disk_room(here)
    if need > 1 << 20:
        return free - keep
    return max(min(free, 1 << 20), free - keep)


def amount(n: int) -> str:
    if n < 1000:
        return f"{n} byte" if n == 1 else f"{n} bytes"
    if n < 10**6:
        return f"{n / 1000:.1f} kB"
    return f"{n / 1e6:.1f} MB" if n < 10**9 else f"{n / 1e9:.1f} GB"


def _room(left: int) -> None:
    if left and left > (room := available(left)):
        raise RushesError(
            "missing_tool",
            f"There is not enough space. The download needs {amount(left)}. Another {amount(left - room)} would let it continue.",
            fix="You can free some space or choose another disk.",
        ) from OSError(errno.ENOSPC, "Disk full")


@_file_errors()
def fetch(
    id: str,
    *,
    accept_licence: bool = False,
    registry: list[dict] | None = None,
    progress: Progress | None = None,
    response: Callable[[Any], None] | None = None,
    retry: Callable | None = None,
    authorize: Callable[[urllib.request.Request], None] | None = None,
) -> Path:
    """Download and verify a model (the only network use); returns :func:`model_path`. Safe to repeat."""
    m = _entry(id, registry)
    if m["tier"] != "core" and not accept_licence:
        raise RushesError(
            "licence_blocked",
            f"{id} is {m['licence']} (tier {m['tier']}): not a permissive licence",
            fix=f"read the licence, then run `rushes models fetch {id} --accept-licence`",
        )
    if m.get("unavailable"):
        raise RushesError(
            "engine_unavailable", f"{id}: upstream removed this file; the registry marks it unavailable", fix="use another model"
        )
    if status(m, deep=True) != "fetched":
        if m.get("_installed"):
            raise RushesError("missing_tool", "This model has changed. Restore the previous version in Settings, Updates.")
        with _one_at_a_time(id, lambda: progress(id, "", 0, 0) if progress else None):
            files = zip(_files(m), m["files"], strict=True)
            pending = [(p, f) for p, f in files if not _intact(p, f, deep=True)]

            def once(i: int) -> None:
                _room(sum(_left(p, m, f, deep=True) for p, f in pending[i:]))
                p, f = pending[i]
                _download_part(f, p, id, progress, resume=True, response=response, identity=_pin(m, f), authorize=authorize)

            for i, (_, f) in enumerate(pending):
                (retry or retry_download)(partial(once, i), f"{id}: {f['name']}")
            # Keep even complete helpers as resumable parts until all pins have passed.
            for p, f in pending:
                _publish(p, f)
    return model_path(id, registry=registry)


# ------------------------------------------------------------------------------------------------- the core set
def core_ids(registry: list[dict] | None = None) -> list[str]:
    """The core set: entries flagged ``core_set: true`` that are permissive (``tier: core``) and still available."""
    reg = load() if registry is None else registry
    return [m["id"] for m in reg if m.get("core_set") and m.get("tier") == "core" and not m.get("unavailable")]


def missing_core(registry: list[dict] | None = None) -> list[str]:
    """Core-set models that are not fetched (offline)."""
    reg = load() if registry is None else registry
    return [i for i in core_ids(reg) if status(_entry(i, reg)) != "fetched"]


@_file_errors()
def fetch_core(*, registry: list[dict] | None = None, progress: Progress | None = None) -> list[dict]:
    """Fetch every missing core-set model (verified, as `fetch`); ``[{id, path}]`` of what was fetched."""
    reg = load() if registry is None else registry
    core = set(core_ids(reg))
    todo = [m for m in reg if m["id"] in core and status(m, deep=True) != "fetched"]
    sizes = {p: _left(p, m, f, deep=True) for m in todo for p, f in zip(_files(m), m["files"], strict=True)}
    _room(sum(sizes.values()))
    return [{"id": m["id"], "path": str(fetch(m["id"], registry=reg, progress=progress))} for m in todo]


def fix_for(ids: list[str], registry: list[dict] | None = None) -> str:
    """The one command that fetches ``ids``: ``rushes models fetch --core`` when they are all in the core set."""
    core = set(core_ids(registry))
    if ids and all(i in core for i in ids):
        return CORE_CMD
    return "; ".join(f"rushes models fetch {i}" for i in ids) or CORE_CMD


def degraded(ctx: Ctx, ids: list[str], what: str, *, fix: str | None = None) -> bool:
    """A stage is about to degrade (``what``) because models ``ids`` are not downloaded.

    With ``models.auto_fetch_core`` on, fetch them now (permissive models only; progress events) and return True: the
    caller tries again. Otherwise (or when the fetch fails) log one WARNING per run naming the command, emit a
    ``notice`` event with the fix (``fix``, default `fix_for`), and return False. Never touches the network unless the
    profile asked for it."""
    ids = [i for i in dict.fromkeys(ids) if i]
    if not ids:
        return False
    fix = fix or fix_for(ids)
    problem = ""
    failed = [i for i in ids if f"fetch-failed:{i}" in ctx.model_notices]
    if ctx.p("models.auto_fetch_core", False) and failed:
        problem = " (models.auto_fetch_core: the fetch failed earlier in this run)"
    elif ctx.p("models.auto_fetch_core", False):
        try:
            reg = load()
            for mid in ids:
                if _entry(mid, reg).get("tier") != "core":
                    raise RushesError("licence_blocked", f"{mid} is not a permissive model", fix=fix)
                last = [-1.0]

                def tell(m: str, name: str, done: int, total: int, _last: list[float] = last) -> None:
                    if not name:  # another program fetches this one now
                        return
                    frac = done / total if total else 1.0
                    if frac - _last[0] >= 0.05 or done >= total:
                        _last[0] = frac
                        ctx.events.progress(message=f"fetching {m} ({name}): {frac:.0%} of {total / 1e6:.1f} MB")

                fetch(mid, registry=reg, progress=tell)
                log(f"models: fetched {mid} (models.auto_fetch_core)")
            return True
        except RushesError as e:
            problem = f" (models.auto_fetch_core: {e.message})"
            ctx.model_notices.update(f"fetch-failed:{i}" for i in ids)  # one try per model and run (no network)
    seen = ctx.model_notices  # one notice per subject (what) and fix: analyze's face models and transcribe's aligner
    names = ", ".join(ids)  # share `rushes models fetch --core` but are different news
    msg = f"{what}: {'core model' if fix == CORE_CMD else 'model'}{'s' if len(ids) > 1 else ''} {names} "
    msg += f"{'are' if len(ids) > 1 else 'is'} not downloaded{problem}"
    if f"{what}\n{fix}" not in seen:
        seen.add(f"{what}\n{fix}")
        log(f"WARNING: {msg}; run: {fix}")
        ctx.events.notice("warning", msg, fix=fix, models=ids)
    return False
