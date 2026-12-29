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
import hashlib
import importlib
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from functools import lru_cache, partial
from http.client import HTTPException, IncompleteRead
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .cache import atomic_write, file_lock
from .contract import RushesError
from .util import log, retry_download, user_cache_dir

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


def _identity(part: Path) -> Path:
    return part.with_name(part.name + ".identity")


def _pin(m: dict, f: dict) -> str:
    pin = "|".join(str(x) for x in (m["id"], m.get("pinned_version", ""), f["name"], f["size"], f["sha256"]))
    return pin + "|" + f["git"] if f.get("git") else pin


def _held(part: Path, identity: str) -> int:
    try:
        if part.is_file() and _identity(part).read_text(encoding="utf-8") == identity:
            return part.stat().st_size
    except (OSError, UnicodeError):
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


def status(m: dict) -> str:
    """``fetched`` (all bytes verified), ``unavailable`` (upstream removed it) or ``missing``."""
    if all(_intact(p, f, deep=False) for p, f in zip(_files(m), m["files"], strict=True)):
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
    left = 0
    for p, f in zip(_files(m), m["files"], strict=True):
        if not _intact(p, f, deep=False):
            part = p.with_name(p.name + ".part")
            held = _held(part, _pin(m, f))
            left += f["size"] - (held if held <= f["size"] else 0)
    return left


def drop_partial(id: str, *, registry: list[dict] | None = None) -> None:
    """Delete what is kept of a model's broken download. Never waits: while another download of it goes on, it is that one's."""

    class Going(Exception):
        pass

    def going() -> None:
        raise Going

    with contextlib.suppress(Going), _one_at_a_time(id, going):
        for p in _files(_entry(id, registry)):
            with contextlib.suppress(OSError):
                part = p.with_name(p.name + ".part")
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
        raise RushesError("usage", f"refusing non-https model url {url}", fix="registry urls must be https")


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Every redirect target goes through the same scheme check as the registry url."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@contextlib.contextmanager
def _partial(part: Path) -> Iterator[Path]:
    """Like `atomic_write`, but what arrived stays in ``part`` when the connection drops, for the next try."""
    part.parent.mkdir(parents=True, exist_ok=True)
    try:
        yield part
    except RushesError as e:
        if not isinstance(e.__cause__, HTTPException):  # wrong content: nothing of it is worth keeping
            part.unlink(missing_ok=True)
        raise


def _publish(dest: Path, f: dict) -> None:
    """The last stamp makes the whole set visible to model_path."""
    part = dest.with_name(dest.name + ".part")
    if part.is_file():
        os.replace(part, dest)
    _identity(part).unlink(missing_ok=True)
    with atomic_write(_stamp(dest)) as stamp:
        stamp.write_text(f["sha256"] + "\n", encoding="utf-8")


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
    part = dest.with_name(dest.name + ".part")
    if not all(_safe(p, root) for p in (dest, part, _identity(part), _stamp(dest))):
        raise RushesError(
            "usage", "The model folder contains a link or an unexpected file.", fix="Choose a separate model folder."
        )
    held = _held(part, identity) if resume else 0
    if resume:
        # A full disk can interrupt either the last progress check or the stamp after the rename.
        for path in (dest, part):
            if path.is_file() and path.stat().st_size == f["size"] and _sha256(path) == f["sha256"]:
                if not _git_matches(path, f):
                    raise RushesError("stage_failed", "The Git file changed.", fix="Check the revision again.")
                if path == dest:
                    part.unlink(missing_ok=True)
                elif dest.exists() and not _stamp(dest).is_file():
                    raise RushesError("usage", "A file here does not belong to Rushes.", fix="Choose a separate model folder.")
                return
        if dest.exists():
            if not _stamp(dest).is_file():
                raise RushesError("usage", "A file here does not belong to Rushes.", fix="Choose a separate model folder.")
            # Keep a damaged managed file out of the loader's folder. Never replace a personal file.
            bad = dest.with_name(dest.name + ".damaged")
            if not _safe(bad) or bad.exists():
                raise RushesError("usage", "A damaged copy is already here.", fix="Move the damaged copy and try again.")
            os.replace(dest, bad)
            _stamp(dest).unlink()
        if part.exists() and not held:
            part.unlink()
    if offline:
        raise RushesError("locked", "This download is incomplete. Connect to the internet to finish it.")
    if held >= f["size"]:
        part.unlink()
        held = 0
    if held:
        headers["range"] = f"bytes={held}-"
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
            h, n = hashlib.sha256(), 0
            promised = str((getattr(r, "headers", None) or {}).get("content-length") or "")
            if held and r.status == 206:
                with open(tmp, "rb") as there:
                    while chunk := there.read(CHUNK):
                        h.update(chunk)
                n = held
            with open(tmp, "ab" if n else "wb") as out:
                while chunk := (r.read1(CHUNK) if response else r.read(CHUNK)):
                    h.update(chunk)
                    n += len(chunk)
                    out.write(chunk)
                    if n > f["size"]:
                        break
                    if progress is not None:
                        progress(mid, f["name"], n, f["size"])
            all_sent = promised.isdecimal() and int(promised) == n - (held if held and r.status == 206 else 0)
            if resume and n < f["size"] and not all_sent:  # the connection broke; a file that is shorter there is wrong
                raise RushesError("stage_failed", f"{mid}: {f['name']} stopped at {n} of {f['size']} bytes", fix="retry") from (
                    IncompleteRead(b"", f["size"] - n)
                )
            if n != f["size"]:
                raise RushesError(
                    "stage_failed",
                    f"{mid}: {f['name']} is {'more than ' if n > f['size'] else ''}{n} bytes, the registry pins {f['size']}; nothing stored",
                    fix=f"retry `rushes models fetch {mid}`; if it persists upstream changed the file, run `rushes deps check`",
                )
            if not _git_matches(tmp, f):
                raise RushesError("stage_failed", "The Git file changed.", fix="Check the revision again.")
            if h.hexdigest() != f["sha256"]:
                raise RushesError(
                    "stage_failed",
                    f"{mid}: {f['name']} sha256 {h.hexdigest()} does not match the pinned {f['sha256']}; nothing stored",
                    fix="retry; if it persists upstream replaced the file, so the registry pin needs a reviewed update",
                )
    except RushesError:
        raise
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            raise RushesError(
                "engine_unavailable",
                f"{mid}: upstream no longer serves {f['url']} (HTTP {e.code})",
                fix="the registry entry is unavailable; use another model or the cpu fallback engine",
            ) from e
        raise RushesError("stage_failed", f"{mid}: download failed, HTTP {e.code}", fix="retry later") from e
    except (urllib.error.URLError, HTTPException, TimeoutError, OSError) as e:
        raise RushesError("stage_failed", f"{mid}: download failed: {e}", fix="check the network and retry") from e

    finally:
        if response:
            response(None)
        if resume and not part.exists():
            _identity(part).unlink(missing_ok=True)


def _room(left: int) -> None:
    # Free-space policy affects installation, not a stage's output fingerprint.
    disk_room = importlib.import_module(".copies", __package__).disk_room

    root = models_dir()
    free, keep = disk_room(next(p for p in (root, *root.parents) if p.exists()))
    if left > max(0, free - keep):
        import errno  # noqa: PLC0415

        raise RushesError(
            "missing_tool", "There is not enough space to install this model.", fix="Free some space and try again."
        ) from OSError(errno.ENOSPC, "Disk full")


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
    if not all(_intact(p, f, deep=True) for p, f in zip(_files(m), m["files"], strict=True)):
        if m.get("_installed"):
            raise RushesError("missing_tool", "This model has changed. Restore the previous version in Settings, Updates.")
        with _one_at_a_time(id, lambda: progress(id, "", 0, 0) if progress else None):
            verified = []
            for p, f in zip(_files(m), m["files"], strict=True):
                if not _intact(p, f, deep=True):
                    download = partial(
                        _download_part,
                        f,
                        p,
                        id,
                        progress,
                        resume=True,
                        response=response,
                        identity=_pin(m, f),
                        authorize=authorize,
                    )

                    def once(run: Callable = download) -> None:
                        _room(remaining(id, registry=[m]))
                        run()

                    (retry or retry_download)(once, f"{id}: {f['name']}")
                    verified.append((p, f))
            # Keep even complete helpers as resumable parts until all pins have passed.
            for p, f in verified:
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


def fetch_core(*, registry: list[dict] | None = None, progress: Progress | None = None) -> list[dict]:
    """Fetch every missing core-set model (verified, as `fetch`); ``[{id, path}]`` of what was fetched."""
    reg = load() if registry is None else registry
    return [{"id": i, "path": str(fetch(i, registry=reg, progress=progress))} for i in missing_core(reg)]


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
