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
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from functools import partial
from http.client import HTTPException, IncompleteRead
from pathlib import Path
from typing import TYPE_CHECKING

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
        from . import versions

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
    root = Path(m["_installed"]) if "_installed" in m else models_dir() / m["id"]
    return [root / f["name"] for f in m["files"]]


def _stamp(p: Path) -> Path:
    return p.with_name(p.name + ".sha256")


def _intact(p: Path, f: dict, *, deep: bool) -> bool:
    """Right size and a stamp (written only after a verified fetch) that matches the pin; ``deep`` re-hashes the file."""
    if not p.is_file() or p.stat().st_size != f["size"]:
        return False
    try:
        if _stamp(p).read_text(encoding="utf-8").strip() != f["sha256"]:
            return False
    except OSError:
        return False
    return not deep or _sha256(p) == f["sha256"]


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def status(m: dict) -> str:
    """``fetched`` (right size on disk), ``unavailable`` (upstream removed it) or ``missing``."""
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
    from .update_catalogue import withdrawal

    if registry is None and (why := withdrawal("model/" + id, m.get("version", m["files"][0]["sha256"]))):
        raise RushesError("missing_tool", why)
    if status(m) != "fetched":
        raise RushesError("missing_tool", f"model {id} is not downloaded", fix=f"rushes models fetch {id}")
    files = _files(m)
    if m.get("_installed"):
        from .versions import verify_files

        verify_files(files[0].parent, m["files"])
    return files[0] if len(files) == 1 else files[0].parent


def remaining(id: str, *, registry: list[dict] | None = None) -> int:
    """Bytes of a model that still have to arrive: without its finished files and what is kept of a broken download."""
    m = _entry(id, registry)
    left = 0
    for p, f in zip(_files(m), m["files"], strict=True):
        if not _intact(p, f, deep=False):
            part = p.with_name(p.name + ".part")
            left += max(0, f["size"] - (part.stat().st_size if part.is_file() else 0))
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
                p.with_name(p.name + ".part").unlink(missing_ok=True)


@contextlib.contextmanager
def _one_at_a_time(id: str, waiting: Callable[[], None] = lambda: None) -> Iterator[None]:
    """Two downloads of one model would write into the same ``.part``: the second waits (and can be stopped: ``waiting``
    may raise), then finds the file. Where no lock can be had it goes on without one; a file of the wrong size is never
    used."""
    with contextlib.ExitStack() as held:
        with contextlib.suppress(OSError):
            held.enter_context(file_lock(user_cache_dir() / "locks" / f"model-{id}.lock", waiting))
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
    os.replace(part, part.with_suffix(""))


def _download(
    f: dict, dest: Path, mid: str, progress: Progress | None = None, *, resume: bool = False, offline: bool = False
) -> None:
    """``resume`` keeps an interrupted download as ``<dest>.part`` and goes on from there."""
    _check_url(f["url"])
    headers = {"user-agent": "rushes-models"}
    part = dest.with_name(dest.name + ".part")
    held = part.stat().st_size if resume and part.is_file() else 0
    if resume:
        # A full disk can interrupt either the last progress check or the stamp after the rename.
        for path in (dest, part):
            if path.is_file() and path.stat().st_size == f["size"] and _sha256(path) == f["sha256"]:
                if path == part:
                    os.replace(part, dest)
                _stamp(dest).write_text(f["sha256"] + "\n", encoding="utf-8")
                return
    if offline:
        raise RushesError("locked", "This download is incomplete. Connect to the internet to finish it.")
    if held >= f["size"]:
        part.unlink()
        held = 0
    if held:
        headers["range"] = f"bytes={held}-"
    req = urllib.request.Request(f["url"], headers=headers)
    try:
        with (
            urllib.request.build_opener(_HttpsOnly).open(req, timeout=TIMEOUT_S) as r,
            _partial(part) if resume else atomic_write(dest) as tmp,
        ):
            h, n = hashlib.sha256(), 0
            promised = str((getattr(r, "headers", None) or {}).get("content-length") or "")
            if held and r.status == 206:
                with open(tmp, "rb") as there:
                    while chunk := there.read(CHUNK):
                        h.update(chunk)
                n = held
            with open(tmp, "ab" if n else "wb") as out:
                while chunk := r.read(CHUNK):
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
            if h.hexdigest() != f["sha256"]:
                raise RushesError(
                    "stage_failed",
                    f"{mid}: {f['name']} sha256 {h.hexdigest()} does not match the pinned {f['sha256']}; nothing stored",
                    fix="retry; if it persists upstream replaced the file, so the registry pin needs a reviewed update",
                )
        _stamp(dest).write_text(f["sha256"] + "\n", encoding="utf-8")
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


def fetch(id: str, *, accept_licence: bool = False, registry: list[dict] | None = None, progress: Progress | None = None) -> Path:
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
            for p, f in zip(_files(m), m["files"], strict=True):
                if not _intact(p, f, deep=True):
                    retry_download(partial(_download, f, p, id, progress, resume=True), f"{id}: {f['name']}")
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
