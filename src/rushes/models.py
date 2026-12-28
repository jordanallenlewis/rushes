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
import os
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from http.client import HTTPException
from pathlib import Path
from typing import IO, TYPE_CHECKING

from . import firstaid, util
from .cache import file_lock, replace_shared
from .contract import RushesError
from .util import log, user_cache_dir

if TYPE_CHECKING:
    from .pipeline import Ctx

CHUNK = 1 << 20
TIMEOUT_S = 60
SPARE_BYTES = 50 * 10**6  # left free on the disk beside a download, or as much again as a smaller one takes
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

    return load_models(path)


def _entry(id: str, registry: list[dict] | None) -> dict:
    reg = load() if registry is None else registry
    for m in reg:
        if m["id"] == id:
            return m
    raise RushesError("usage", f"no model {id!r} in the registry", fix="rushes models list")


def _files(m: dict) -> list[Path]:
    root = models_dir() / m["id"]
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
    except (OSError, UnicodeError):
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
    if status(m) != "fetched":
        raise RushesError("missing_tool", f"model {id} is not downloaded", fix=f"rushes models fetch {id}")
    files = _files(m)
    return files[0] if len(files) == 1 else files[0].parent


def _part(dest: Path) -> Path:
    """What has arrived of a download so far. It stays when the connection breaks, and the next try goes on from there."""
    return dest.with_name(dest.name + ".part")


def _beside(part: Path) -> Path:
    """A second start of the same file, while it is shorter than the first."""
    return part.with_name(part.name + ".new")


def _arrived(dest: Path) -> int:
    try:
        return _part(dest).stat().st_size
    except OSError:
        return 0


def remaining(id: str, *, registry: list[dict] | None = None) -> int:
    """Bytes of a model that still have to arrive: without its finished files and what is kept of a broken download."""
    m = _entry(id, registry)
    left = 0
    for p, f in zip(_files(m), m["files"], strict=True):
        if not (p.is_file() and p.stat().st_size == f["size"]):  # one without its stamp is only checked again
            left += max(0, f["size"] - _arrived(p))
    return left


def drop_partial(id: str, *, registry: list[dict] | None = None) -> None:
    """Delete what is kept of a model's broken download. Never waits: while another download of it goes on, it is that one's."""

    class Going(Exception):
        pass

    def going() -> None:
        raise Going

    with contextlib.suppress(Going), _one_at_a_time(id, going):
        for p in _files(_entry(id, registry)):
            for part in (_part(p), _beside(_part(p))):
                with contextlib.suppress(OSError):
                    part.unlink(missing_ok=True)


@contextlib.contextmanager
def _one_at_a_time(id: str, waiting: Callable[[], None] = lambda: None) -> Iterator[None]:
    """Two downloads of one model would write into the same ``.part``: the second waits (and can be stopped: ``waiting``
    may raise), then finds the file. The lock is beside the file, for two containers that share only the models. Where none
    can be had (a folder nobody may write to, a network disk without locks) it goes on without one: `_download` says what is
    wrong, when something is, and a file of the wrong size is never used."""
    with contextlib.ExitStack() as held:
        with contextlib.suppress(OSError):
            held.enter_context(file_lock(models_dir() / id / ".lock", waiting))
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


def _room(need: int, what: str, root: Path) -> None:
    """Refuse a download the disk of ``root`` has no room for before it starts, not after half an hour."""
    there = next((p for p in (root, *root.absolute().parents) if p.exists()), None)
    if there is None:
        raise RushesError(
            "stage_failed", f"Cannot reach the folder {root}.", fix="reconnect the drive or set RUSHES_MODELS to another folder"
        )
    free = shutil.disk_usage(there).free
    need += min(need, SPARE_BYTES)
    if free < need:
        other = ", or set RUSHES_MODELS to a folder on another disk" if models_dir() in (root, *root.parents) else ""
        raise RushesError(
            "stage_failed",
            f"There is not enough free space for {what}: it needs {need / 1e6:.0f} MB with some to spare, and {there} has {free / 1e6:.0f} MB.",
            fix=f"free some space{other}, then run the same command again",
        ) from OSError(errno.ENOSPC, "not enough free space")  # the studio goes by the number


@contextlib.contextmanager
def _written(part: Path, *, new: bool, size: int, read: Callable[[int], bytes]) -> Iterator[IO[bytes]]:
    """Keep the longest download. Without room for a second copy, check the prefix before appending."""
    had = part.stat().st_size if new and part.exists() else 0
    if not had or shutil.disk_usage(part.parent).free <= size:
        if had:
            with open(part, "rb") as saved:
                while had:
                    chunk = read(min(had, CHUNK))
                    if not chunk:
                        raise ConnectionResetError("the connection ended early")
                    if saved.read(len(chunk)) != chunk:
                        raise RushesError(
                            "stage_failed",
                            "The download differs from the saved part.",
                            fix="free space for a second copy and try again",
                        )
                    had -= len(chunk)
        with open(part, "ab") as out:
            yield out
        return
    beside = _beside(part)
    try:
        with open(beside, "wb") as out:
            yield out
    finally:
        if beside.exists() and beside.stat().st_size > had:
            os.replace(beside, part)
        beside.unlink(missing_ok=True)


def _changed_upstream(f: dict, mid: str, size: str) -> RushesError:
    return RushesError(
        "stage_failed",
        f"{mid}: {f['name']} is {size} bytes, the registry pins {f['size']}; nothing stored",
        fix="update Rushes: the file was replaced where it comes from",
    )


def _download(f: dict, dest: Path, mid: str, progress: Progress | None = None, *, resume: bool = True) -> None:
    """One try. Without ``resume`` the whole file is asked for, and what is here stays until it comes."""
    _check_url(f["url"])
    part, have = _part(dest), _arrived(dest)
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_file() and dest.stat().st_size == f["size"] and _sha256(dest) == f["sha256"]:
            _stamp(dest).write_text(f["sha256"] + "\n", encoding="utf-8")  # a full disk had no room for the stamp
            return
        if have > f["size"]:
            part.unlink()
            have = 0
        if have < f["size"]:
            _room(f["size"] - have, mid, dest.parent)
            have = have if resume else 0
            headers = {"user-agent": "rushes-models"} | ({"range": f"bytes={have}-"} if have else {})
            req = urllib.request.Request(f["url"], headers=headers)
            with urllib.request.build_opener(_HttpsOnly).open(req, timeout=TIMEOUT_S) as r:
                said = getattr(r, "headers", None) or {}
                if "text/html" in str(said.get("content-type", "")):  # the network's own page, as in a hotel
                    raise RushesError(
                        "stage_failed",
                        f"{mid}: a web page came instead of the file, probably the login page of this network.",
                        fix="open a browser, sign in to the network, then run the same command again",
                    )
                if have and not (
                    r.status == 206 and (said.get("content-range") or f"bytes {have}-").startswith(f"bytes {have}-")
                ):
                    have = 0  # a server that cannot go on in the middle sends the whole file
                length = said.get("content-length")
                if length is not None:
                    if not (len(length) <= 20 and length.isascii() and length.isdigit()):
                        raise RushesError("stage_failed", f"{mid}: invalid download length", fix="try again later")
                    total = have + int(length)
                    if total != f["size"]:
                        raise _changed_upstream(f, mid, str(total) if total < f["size"] else f"more than {f['size']}")
                with _written(part, new=not have, size=f["size"], read=r.read1) as out:
                    n = out.tell()
                    while chunk := r.read1(CHUNK):
                        n += len(chunk)
                        if n > f["size"]:
                            raise _changed_upstream(f, mid, f"more than {f['size']}")
                        out.write(chunk)
                        if progress is not None:
                            progress(mid, f["name"], n, f["size"])
            if n < f["size"]:
                raise ConnectionResetError("the connection ended early")
        got = _sha256(part)
        if got != f["sha256"]:
            part.unlink()
            if have:  # what an earlier try left did not fit: once more from the start
                return _download(f, dest, mid, progress)
            raise RushesError(
                "stage_failed",
                f"{mid}: {f['name']} sha256 {got} does not match the pinned {f['sha256']}; nothing stored",
                fix="run the same command again; if that does not help, update Rushes",
            )
        with part.open("r+b") as out:
            os.fsync(out.fileno())
        replace_shared(part, dest)
        _stamp(dest).write_text(f["sha256"] + "\n", encoding="utf-8")
    except RushesError:
        if _part(dest).exists() and _arrived(dest) >= f["size"]:
            part.unlink(missing_ok=True)
        raise
    except urllib.error.HTTPError as e:
        if e.code in (400, 403, 416) and have:  # a firewall or a server may refuse every request for a part of a file
            return _download(f, dest, mid, progress, resume=False)
        if e.code in (404, 410):
            raise RushesError(
                "engine_unavailable",
                f"{mid}: upstream no longer serves {f['url']} (HTTP {e.code})",
                fix="update Rushes; until then use another model or the cpu fallback engine",
            ) from e
        raise _failed(e, f, dest, mid) from e
    except (urllib.error.URLError, HTTPException, TimeoutError, OSError) as e:
        raise _failed(e, f, dest, mid) from e


def _failed(e: BaseException, f: dict, dest: Path, mid: str) -> RushesError:
    """One sentence and a next step for a download that did not finish, with what is kept of it."""
    plain = firstaid.explain(e, f["url"])
    if plain is None:
        plain = RushesError("stage_failed", f"The download failed: {e}", fix="run the same command again")
    here = _arrived(dest)
    kept = f" {here / 1e6:.1f} of {f['size'] / 1e6:.1f} MB are here and stay; the next try goes on from there." if here else ""
    return RushesError("stage_failed", f"{mid}: {plain.message}{kept}", fix=plain.fix)


def download(f: dict, dest: Path, mid: str, progress: Progress | None = None) -> None:
    """``_download``, again after a passing network problem. A slow line that breaks now and then gets there: the tries
    are counted anew whenever more of the file is here than ever before. (More than after the last try is not enough: a
    server that begins again each time and breaks at varying places would be asked for ever.) Where going on brought nothing
    at the end, the whole file is asked for once: what is here must not stand in the way of every later command."""
    with contextlib.suppress(OSError):
        _beside(_part(dest)).unlink(missing_ok=True)  # left by a command that was killed
    n, best = 0, _arrived(dest)
    while True:
        before = _arrived(dest)
        try:
            return _download(f, dest, mid, progress)
        except RushesError as e:
            here, passing = _arrived(dest), util.passing_network_error(e.__cause__)
            if passing and here >= best + CHUNK:
                n = 0
            best = max(best, here)
            if not passing or n == len(util.DOWNLOAD_WAITS_S):
                if before and here == before and not firstaid.disk_full(e):
                    break
                raise
            wait = util.DOWNLOAD_WAITS_S[n]
            n += 1
            log(f"{e.message} Trying again in {wait:.0f} s ({n} of {len(util.DOWNLOAD_WAITS_S)}).")
        time.sleep(wait)
    _download(f, dest, mid, progress, resume=False)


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
    pairs = list(zip(_files(m), m["files"], strict=True))
    if not all(_intact(p, f, deep=True) for p, f in pairs):
        with _one_at_a_time(id, lambda: progress(id, "", 0, 0) if progress else None):
            for p, f in pairs:
                if not _intact(p, f, deep=True):
                    download(f, p, id, progress)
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
    todo = missing_core(reg)
    if todo:
        _room(sum(remaining(i, registry=reg) for i in todo), "the models", models_dir())
    return [{"id": i, "path": str(fetch(i, registry=reg, progress=progress))} for i in todo]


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
