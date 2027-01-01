"""Cache keys v2, full rush hashing, atomic writes and the run lock (ADR 0005)."""

from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib
import importlib.util
import json
import locale
import os
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePath
from typing import Any, TypeVar

from .contract import RushesError
from .util import log, short_hash

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]
    import msvcrt

T = TypeVar("T")

_CHUNK = 1 << 20
_SRC: dict[tuple[str, int, int, int, int], tuple[str, list[str]]] = {}  # file identity -> (sha, imported modules)
# These modules control runtime resource use and diagnostics only. Their callers are still fingerprinted, but changing
# pool sizing or sampling must not invalidate cached media whose bytes are independent of those choices.
# Scheduling only: compute sizing, utilization sampling and the GPU lease (when and where work runs, never its bytes; a
# busy-GPU fallback keys its result by the engine that ran; waking the local model) re-key no stage. Neither does when a finished folder is moved.
# Guidance is fingerprinted by content for each eligible job in pipeline.cache_key. Hashing the whole assignment
# table here would also invalidate unrelated jobs and stages that use rules alone.
_CODE_FINGERPRINT_EXCLUDE = frozenset(
    {
        "rushes.compute",
        "rushes.utilization",
        "rushes.lease",
        "rushes.folders",
        "rushes.toolreport",
        "rushes.skill_guides",
        "rushes.engines.lanes",
        "rushes.engines.room",
        "rushes.runplan",
        "rushes.wake",
        "rushes.generated_media",  # the upload detail, from what the stages noted (made_facts): no stage reads its answer
        "rushes.native.audio",  # PCM and control curves match Python byte for byte
        "rushes.native.retakes",
        "rushes.native.planning",
        "rushes.native.highlights",
        "rushes.native.recording",
        "rushes.native.camera",
        "rushes.native.cards",
        "rushes.native.render",
        "rushes.native.music",
        "rushes.native.thumbnails",
        "rushes.native.tableau",
        "rushes.native.reference",
        "rushes.native.exact",  # compiled functions with Python's own answers, to the last bit: who gave one changes nothing
        "rushes.native.v2",  # exact picture reconstruction
        "rushes.native.transcript",
        "rushes.native.broll",
        "rushes.native.broll_picture",
        "rushes.native.edl",  # exact edit decisions, imported only by the cut
        "rushes.agent_rights",  # who may sign: it holds a render back, and changes nothing in one
        # Setting up, updating and choosing on this computer. The answer is in the keys already: the model's name and revision
        # (model_decision.material, the engine's fingerprint) and the plugin's version (its engine's fingerprint).
        "rushes.first_setup",
        "rushes.edge_timing",  # how long Best edge took here: shown in Settings, no picture depends on it
        "rushes.model_advice",
        "rushes.model_choices",
        "rushes.model_decision",
        "rushes.model_devices",
        "rushes.paired_hub",
        "rushes.paired_trial",
        "rushes.plugin_install",
        "rushes.plugin_inventory",
        "rushes.plugin_preferences",
        "rushes.serve.hub_models",
        "rushes.serve.model_work",
        "rushes.serve.start",
        "rushes.update_catalogue",
        "rushes.versions",
    }
)
# The generation layer (rushes#259) keys what it makes itself: every generated asset is cached under the hash of its
# request (capability, provider, model, prompt, size, seed, settings), and a stage that asks for one carries the
# generate.* settings in its key. Its transport code (HTTP, polling, auth) never changes the bytes of a given request,
# so it re-keys no stage, and a stage that only may generate does not carry the whole layer in its code fingerprint.
# The agent programs (rushes#775) are transport in the same way: they start claude or codex and hand its text back. The
# prompt, the schema and the llm.* settings stay in the key (rushes.llm, which builds and checks them, is fingerprinted).
_CODE_FINGERPRINT_EXCLUDE_PACKAGES = ("rushes.generate", "rushes.agent")


def _fingerprinted(module: str) -> bool:
    if module in _CODE_FINGERPRINT_EXCLUDE:
        return False
    return not any(module == p or module.startswith(p + ".") for p in _CODE_FINGERPRINT_EXCLUDE_PACKAGES)


def _origin(module: str, seen: dict[str, Path | None] | None = None, folders: dict[Path, set[str]] | None = None) -> Path | None:
    """The source file of ``module``, found without running it. ``find_spec("a.b.c")`` imports ``a.b``, so a name taken
    from ``from .skin_torch import f`` would load torch here, and a broken torch would end a run that never uses it.
    ``seen`` and ``folders`` hold what one fingerprint has found and listed already: it asks for thousands of names, most
    of them functions, in a few folders. They live as long as that fingerprint, so a new file is always found."""
    seen = {} if seen is None else seen
    folders = {} if folders is None else folders
    if module not in seen:
        seen[module] = _find(module, seen, folders)
    return seen[module]


def _find(module: str, seen: dict[str, Path | None], folders: dict[Path, set[str]]) -> Path | None:
    parent, _, name = module.rpartition(".")
    if parent:
        package = _origin(parent, seen, folders)
        if package is None or package.name != "__init__.py":
            return None  # `name` is a function or constant of a plain module, not a module
        folder = package.parent
        if folder not in folders:
            folders[folder] = set(os.listdir(folder))
        # by the exact name: Windows and macOS would find ``ports.py`` for the constant ``PORTS`` too
        listed = folders[folder]
        if name in listed and (path := folder / name / "__init__.py").is_file():
            return path
        return path if f"{name}.py" in listed and (path := folder / f"{name}.py").is_file() else None
    try:
        spec = importlib.util.find_spec(module)
    except (ImportError, ValueError):
        return None
    return Path(spec.origin) if spec and spec.origin and spec.origin.endswith(".py") else None


def _read_source(path: Path, module: str) -> tuple[str, list[str]]:
    st = path.stat()
    k = (str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
    if k not in _SRC:
        data = path.read_bytes()
        pkg = module if path.name == "__init__.py" else module.rpartition(".")[0]
        names: list[str] = []
        try:
            tree = ast.parse(data)
        except SyntaxError:
            tree = ast.Module(body=[], type_ignores=[])
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    parts = pkg.split(".")
                    parts = parts[: len(parts) - node.level + 1]
                    base = ".".join(parts + ([node.module] if node.module else []))
                names.append(base)
                names += [f"{base}.{a.name}" for a in node.names]
        _SRC[k] = (hashlib.sha256(data).hexdigest(), names)
    return _SRC[k]


def fingerprint_modules(module: str) -> dict[str, str]:
    """module name -> source sha for ``module`` and every same-package module it imports, transitively."""
    root = module.split(".")[0]
    seen: dict[str, str] = {}
    found: dict[str, Path | None] = {}
    folders: dict[Path, set[str]] = {}
    todo = [module]
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        path = _origin(m, found, folders)
        if path is None:
            continue
        sha, imports = _read_source(path, m)
        seen[m] = sha
        todo += [n for n in imports if (n == root or n.startswith(root + ".")) and _fingerprinted(n)]
        parent = m.rpartition(".")[0]
        if parent:  # importing a.b.c runs a/__init__ and a/b/__init__
            todo.append(parent)
    return seen


def code_fingerprint(module: str) -> str:
    """sha of the module and every module of the same top-level package it imports, transitively."""
    return hashlib.sha256(json.dumps(sorted(fingerprint_modules(module).items())).encode()).hexdigest()[:16]


def _blake_file(path: Path) -> str:
    h = hashlib.blake2b(digest_size=32)
    with open(path, "rb") as f:
        while chunk := f.read(_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def hashes_memo(outdir: Path) -> Path:
    """Where full rush hashes are memoised for a run folder: ``<take>/_rushes/hashes.json``, shared by its profiles."""
    return Path(outdir).parent / "hashes.json"


_MEMO_LOCK = threading.Lock()  # stages running at once (ADR 0020) share the take's memo: one reader-writer at a time


def rush_hashes(paths: list[Path], memo: Path) -> list[str]:
    """Full-file hashes for ``paths``; the memo is read once and rewritten once, only if something changed."""
    with _MEMO_LOCK:
        return _rush_hashes(paths, Path(memo))


def _rush_hashes(paths: list[Path], memo: Path) -> list[str]:
    table: dict[str, Any] = {}
    if memo.exists():
        try:
            table = json.loads(memo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            table = {}
    out, dirty = [], False
    for path in map(Path, paths):
        st = path.stat()
        ident = [st.st_size, st.st_mtime_ns, st.st_ino]
        k = str(path.resolve())
        hit = table.get(k)
        if hit and hit.get("id") == ident:
            out.append(hit["hash"])
            continue
        digest = _blake_file(path)
        table[k] = {"id": ident, "hash": digest}
        out.append(digest)
        dirty = True
    if dirty:
        with atomic_write(memo) as tmp:
            tmp.write_text(json.dumps(table, indent=1), encoding="utf-8")
    return out


def rush_hash(path: Path, memo: Path) -> str:
    """blake2b-256 of the whole file, memoised in ``memo`` by (path, size, mtime_ns, inode)."""
    return rush_hashes([Path(path)], memo)[0]


def stage_key(
    name: str,
    version: int,
    module: str,
    engine_fp: str | None,
    tool_fp: str | None,
    profile_subset: dict,
    input_fps: list[str],
    *,
    fingerprint: Callable[[str], str] | None = None,
) -> str:
    blob = {
        "stage": name,
        "version": version,
        "code": (fingerprint or code_fingerprint)(module),
        "engine": engine_fp,
        "tool": tool_fp,
        "profile": profile_subset,
        "inputs": list(input_fps),
    }
    return short_hash(hashlib.sha256(json.dumps(blob, sort_keys=True, default=str).encode()).hexdigest())


def _fsync_dir(d: Path) -> None:
    if os.name != "posix":
        return
    with contextlib.suppress(OSError):
        fd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


_UMASK_LOCK = threading.Lock()


# Windows sharing violations: a reader opening a file while another handle replaces it, or ``os.replace`` onto a file
# a reader holds open, fails with "Access is denied" (PermissionError) for a moment. Both sides of every atomically
# written file that is polled while a run writes it (state.json, progress and artifact JSON) ride it out with a short
# bounded backoff (about 2 s in all). Elsewhere a PermissionError is real and raised at once.
SHARING_ATTEMPTS = 12


def _on_windows() -> bool:
    return sys.platform == "win32"


# The retry's clock and platform check are this module's own names, so a test can fake them here without replacing
# time.sleep or sys.platform for every other thread in the process (a polling thread then spun on the faked sleep).
_sleep = time.sleep


def _sharing_retry(op: Callable[[], T], path: Path, what: str, attempts: int = SHARING_ATTEMPTS) -> T:
    """``op()``, retried on a Windows sharing violation (PermissionError) up to ``attempts`` times with backoff.

    After the last try the PermissionError is raised again with a message naming the file and the bound.
    """
    delay = 0.005
    for i in range(attempts):
        try:
            return op()
        except PermissionError as e:
            if not _on_windows():
                raise
            if i == attempts - 1:
                raise PermissionError(
                    e.errno,
                    f"{what} {path}: still locked by another reader or writer after {attempts} tries "
                    f"(Windows sharing violation; {e.strerror or e})",
                    str(path),
                ) from e
            _sleep(delay)
            delay = min(delay * 2, 0.4)
    raise AssertionError("unreachable")  # pragma: no cover


def _replace(tmp: Path, path: Path, *, attempts: int = SHARING_ATTEMPTS) -> None:
    """``os.replace`` that rides out a reader holding ``path`` open on Windows (see ``_sharing_retry``)."""
    _sharing_retry(lambda: os.replace(tmp, path), path, "cannot replace", attempts)


def discard(path: Path) -> None:
    """Remove a file nobody wants any more, if it is there. On Windows a program that was just killed can hold it for a
    moment (the ffmpeg of a package manager is a small program that starts the real one). A file that cannot go stays:
    whoever clears up after an error keeps that error."""
    with contextlib.suppress(OSError):
        _sharing_retry(lambda: path.unlink(missing_ok=True), path, "cannot remove")


def replace_shared(tmp: Path, path: Path) -> None:
    """``os.replace`` of a file or folder just written. On Windows a virus scanner opens new files at once, and a file
    another thread reads cannot be replaced: both are waited for (about 2 seconds in all)."""
    _replace(tmp, path)


def rename_shared(src: Path, dst: Path) -> None:
    """``os.rename`` with the same wait. On Windows it refuses a taken name (FileExistsError)."""
    _sharing_retry(lambda: os.rename(src, dst), src, "cannot move")


def decode_text(raw: bytes) -> str:
    """Text a Rushes file or a user's text file holds: UTF-8 (a byte order mark is dropped), line ends as ``\\n``.

    On Windows, earlier versions of Rushes and some editors wrote the computer's own code page: a file that is not UTF-8 is read
    as that there, so an older project still opens."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        if not _on_windows():
            raise
        text = raw.decode(locale.getencoding(), errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_text_shared(path: str | Path, *, encoding: str | None = None, attempts: int = SHARING_ATTEMPTS) -> str:
    """``Path.read_text`` for a file another thread or process may be replacing atomically right now. Without
    ``encoding`` it is read as ``decode_text`` says.

    On Windows opening ``path`` while ``os.replace`` swaps it in fails with a sharing violation for a moment; retry
    it like the writer does (``_sharing_retry``). Use it (or ``util.jload``) for state.json and any artifact that is
    read while a run writes it.
    """
    path = Path(path)

    def read() -> str:
        try:
            return path.read_text(encoding=encoding or "utf-8-sig")
        except UnicodeDecodeError:
            if encoding:
                raise
            return decode_text(path.read_bytes())

    return _sharing_retry(read, path, "cannot read", attempts)


@contextmanager
def atomic_write(path: Path) -> Iterator[Path]:
    """Yield a temp path next to ``path``; rename it into place only if the block finishes.

    The result keeps the existing file's mode, or 0o666 & ~umask for a new one (mkstemp alone would make it 0600).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(fd)
    tmp = Path(name)
    try:
        yield tmp
        try:  # stat, not exists() then stat(): a concurrent cache GC may delete the target in between (#494)
            mode = path.stat().st_mode & 0o7777
        except FileNotFoundError:
            with _UMASK_LOCK:  # os.umask is process-wide: read it while no other thread can see the 0 (ADR 0020)
                umask = os.umask(0)
                os.umask(umask)
            mode = 0o666 & ~umask
        if tmp.is_file():
            os.chmod(tmp, mode)
            with open(tmp, "r+b") as f:
                os.fsync(f.fileno())
        _replace(tmp, path)
        _fsync_dir(path.parent)
    except BaseException:
        if tmp.is_dir():
            import shutil  # noqa: PLC0415

            shutil.rmtree(tmp, ignore_errors=True)
        else:
            with contextlib.suppress(OSError):
                tmp.unlink()
        raise


@contextlib.contextmanager
def file_lock(path: Path, waiting: Callable[[], None] | None = None) -> Iterator[None]:
    """A blocking exclusive lock on ``path`` (created), across threads and processes; fcntl on POSIX, msvcrt on
    Windows (byte 0, retried: msvcrt's blocking mode gives up after ten seconds). ``waiting`` is called again and again
    while another one holds it, and may raise to give up."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        if waiting is not None:
            while True:
                try:
                    if fcntl is not None:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    else:
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except (BlockingIOError, PermissionError):  # taken: what flock and msvcrt say
                    waiting()
                    time.sleep(0.2)
        elif fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        else:
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    continue
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_UN)
            else:
                os.lseek(fd, 0, 0)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


# A run started by ``rushes serve`` inherits the folder's lock, already taken by the server when it accepted the run
# (so no delete or second run can get in between the acceptance and the run's own lock): the open descriptor's number
# is in this variable. The edit keeps one private copy for the draft, feedback and full run.
INHERITED_LOCK_ENV = "RUSHES_RUN_LOCK_FD"
_inherited: tuple[int, int] | None = None  # process, descriptor


def _inherited_lock(path: Path) -> int | None:
    """Borrow the supervisor's lock only in the edit process and only for the same file."""
    global _inherited
    try:
        pid, fd = _inherited or (os.getpid(), int(os.environ[INHERITED_LOCK_ENV]))
        if pid != os.getpid() or not os.path.samestat(os.fstat(fd), os.stat(path)):
            return None
    except (KeyError, ValueError, OverflowError, OSError):
        return None
    if _inherited is None:
        os.set_inheritable(fd, False)
        _inherited = pid, fd
        os.environ.pop(INHERITED_LOCK_ENV, None)
    return os.dup(fd)


class RunLock:
    """Advisory exclusive lock on ``<outdir>/.lock``; a second holder gets ``RushesError("locked")``.

    ``transfer()`` (POSIX) hands a taken lock to a child process: the descriptor goes to the child (``pass_fds``) with
    ``INHERITED_LOCK_ENV`` naming it, the child's own ``RunLock`` of the folder adopts it, and the parent closes its copy
    without unlocking, so the folder is locked without a gap from the parent's ``reserve`` until the child is done.
    """

    def __init__(self, outdir: Path):
        self.path = Path(outdir) / ".lock"
        self._fd: int | None = None
        self._adopted = False

    def transfer(self) -> int:
        """The held descriptor, for ``pass_fds``; this object no longer releases it (``disown`` closes the copy)."""
        if self._fd is None:
            raise RuntimeError("RunLock.transfer before __enter__")
        return self._fd

    def disown(self) -> None:
        """Close this copy without unlocking or writing to the transferred file."""
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def _refused(self) -> RushesError:
        # A file can be stale or edited. It cannot prove which process holds the OS lock.
        return RushesError(
            "locked",
            "the project is locked and Rushes cannot tell who holds it",
            fix="check for a running or paused edit in Studio or rushes_job. "
            "If the session is gone and the lock stays, save your work and restart your computer.",
        )

    def reserve(self) -> RunLock:
        """Take the lock for transfer. The supervisor publishes its number before starting the edit."""
        remove_links_out(self.path.parent)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        plain = not os.path.islink(self.path)
        if plain:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | _NOFOLLOW, 0o644)
            info = os.fstat(fd)
            if not (plain := stat.S_ISREG(info.st_mode) and info.st_nlink < 2):  # a second name: another file's text
                os.close(fd)
        if not plain:  # its text would be written into whatever is there
            raise RushesError("locked", "the project lock is not a plain file", fix="remove the damaged lock, then try again")
        self._take(fd)
        return self

    def _take(self, fd: int) -> None:
        if not _try_lock(fd):
            os.close(fd)
            raise self._refused()
        self._fd = fd

    def __enter__(self) -> RunLock:
        remove_links_out(self.path.parent)
        fd = _inherited_lock(self.path) if fcntl is not None else None
        self._adopted = fd is not None
        if fd is not None:
            self._take(fd)
            return self
        self.reserve()
        fd = self.transfer()
        try:
            data = str(os.getpid()).encode()
            os.lseek(fd, 1, 0)
            os.write(fd, data)
            os.ftruncate(fd, len(data) + 1)
        except OSError:
            self.disown()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        if self._fd is not None and not self._adopted:
            _unlock(self._fd)
        self.disown()  # an adopted descriptor shares the supervisor's lock


def _is_link(e: os.DirEntry[str]) -> bool:
    if e.is_symlink():
        return True
    if os.name != "nt" or not e.is_dir(follow_symlinks=False):
        return False
    return e.stat(follow_symlinks=False).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT  # a junction


# The whole answer in one text: the command line shows only the message, the studio a note beside the project.
LINKED = (
    "is a link to another folder, and Rushes does not write through links. Your work there is untouched. "
    "If you made this link, delete it and move the folder it leads to into its place. If you did not, only delete the link."
)


def leads_out(own: Path) -> bool:
    """Whether the ``_rushes`` folder ``own`` is a link to another place, or to one that is not there now (a drive that is
    not plugged in): Rushes leaves such a take alone."""
    if os.path.lexists(own) and not os.path.exists(own):
        return True
    return not _below(os.path.realpath(own), os.path.realpath(own.parent))


def skipped_take(take: Path) -> str:
    """What is said of a take that is left alone (`leads_out`): its name, never the path of the folder."""
    return f"skipped {take.name}: its _rushes folder {LINKED}"


def remove_links_out(folder: Path) -> None:
    """Take away the links in ``<take>/_rushes`` that lead out of it (the link, never its target). Rushes makes none; a
    folder from somebody else may hold them, and every step would write, or clear, through them. ``folder``: that folder
    or one below it; any other folder (``--out``, the models) is the person's own and stays as it is."""
    at = Path(os.path.abspath(folder))
    own = next((p for p in (at, *at.parents) if p.name == "_rushes"), None)
    if own is None:
        return
    if leads_out(own):
        raise RushesError(
            "usage",
            f"{own} {LINKED}",
        )
    if not own.is_dir():
        return
    home, left, gone = os.path.realpath(own), [str(own)], []
    while left:
        try:
            with os.scandir(left.pop()) as there:
                rows = list(there)
        except OSError:  # gone meanwhile, or not ours to read
            continue
        for e in rows:
            with contextlib.suppress(FileNotFoundError):
                if not _is_link(e):
                    if e.is_dir(follow_symlinks=False):
                        left.append(e.path)
                elif not _below(os.path.realpath(e.path), home):
                    gone.append(e.path)
    if gone:
        projects = importlib.import_module("rushes.projects")  # kept out of the static stage-code graph
        private = projects.private_mark(own.parent)
        for path in gone:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
        if private and not projects.private_mark(own.parent):  # a link was what said so: the take stays private
            projects.set_private(own.parent, None, True)
        gone = [os.path.relpath(path, own) for path in gone]
        more = f" and {len(gone) - 5} more" if len(gone) > 5 else ""
        log(f"removed links in {own} that led out of it (their targets are untouched): {', '.join(sorted(gone)[:5])}{more}")


def _below(path: str, folder: str) -> bool:
    """Whether ``path`` lies in ``folder``, which may be a whole drive (``/``, ``E:\\``)."""
    a, b = PurePath(path), PurePath(folder)
    return a != b and a.is_relative_to(b)


def _try_lock(fd: int) -> bool:
    """An exclusive, non-blocking lock on the open file ``fd`` (flock, or msvcrt on byte 0). False when held."""
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            os.lseek(fd, 0, 0)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError:
        return False
    return True


def _unlock(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
    else:
        os.lseek(fd, 0, 0)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_AT = bool(_NOFOLLOW and _DIRECTORY and os.open in os.supports_dir_fd and os.unlink in os.supports_dir_fd)


class EditsLock:
    """The take's ``edits.json`` is shared by every profile (each with its own run folder and ``RunLock``), so it has
    its own lock: a run of any profile holds it shared for as long as it runs, and ``rushes feedback apply`` holds it
    exclusively while it reads and rewrites edits.json. Two applies cannot interleave, and apply never rewrites
    edits.json under a running stage; runs of several profiles still run together. Non-blocking: a conflict is
    ``RushesError("locked")``.

    Built from exclusive locks only, so it works the same where the OS has no shared locks (Windows): the gate
    ``<take>/.edits.lock``, and one reader file per run in ``<take>/.edits.lock.d/``, locked by that run. A run takes
    the gate (refused while an apply holds it), makes and locks its reader file, and lets the gate go. Apply holds the
    gate and is refused while any reader file is locked; a reader file nobody holds (a run that died) is removed.

    Neither the gate nor the reader folder is ever followed through a link (a link there is refused as ``locked``):
    the folder is opened once with O_NOFOLLOW and every reader file is listed, opened and removed relative to that
    descriptor. Where that is not possible (Windows) a linked folder is refused by lstat and stale reader files are
    left in place, never deleted. A take folder where the lock files cannot be made (read-only) is not locked:
    edits.json cannot be written there either."""

    def __init__(self, take: Path, *, shared: bool):
        self.path = Path(take) / ".edits.lock"
        self.readers = Path(take) / ".edits.lock.d"
        self.shared = shared
        self._fd: int | None = None
        self._dir: int | None = None  # the reader folder's descriptor (openat platforms)
        self._reader: str | None = None

    def _locked(self, doing: str) -> RushesError:
        return RushesError(
            "locked",
            f"{doing} {self.path.parent / 'edits.json'}",
            fix="wait for it to finish (any profile of the take), then try again",
        )

    def _link(self, p: Path) -> RushesError:
        return RushesError(
            "locked",
            f"{p} is a link: the edits lock is never taken through one",
            fix=f"remove {p} (the take's own lock files are plain files and a plain folder)",
        )

    def _open_readers(self) -> int | None:
        """The reader folder, made when missing and never followed through a link: a descriptor (openat platforms),
        else None after an lstat check."""
        if os.path.islink(self.readers):
            raise self._link(self.readers)
        with contextlib.suppress(FileExistsError):
            self.readers.mkdir()
        if not _AT:
            if os.path.islink(self.readers) or not self.readers.is_dir():
                raise self._link(self.readers)
            return None
        try:
            return os.open(self.readers, os.O_RDONLY | _DIRECTORY | _NOFOLLOW)
        except OSError:
            raise self._link(self.readers) from None

    def __enter__(self) -> EditsLock:
        if os.path.islink(self.path):
            raise self._link(self.path)
        try:
            gate = os.open(self.path, os.O_RDWR | os.O_CREAT | _NOFOLLOW, 0o644)
        except OSError:
            if os.path.islink(self.path):
                raise self._link(self.path) from None
            return self  # a read-only take: nothing can write edits.json there either
        if not _try_lock(gate):
            os.close(gate)
            raise self._locked("feedback is being applied to" if self.shared else "another feedback apply is writing")
        try:
            self._dir = self._open_readers()
            if self.shared:
                self._reader = f"{os.getpid()}-{os.urandom(6).hex()}.lock"
                flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | _NOFOLLOW
                fd = (
                    os.open(self._reader, flags, 0o644, dir_fd=self._dir)
                    if self._dir is not None
                    else os.open(self.readers / self._reader, flags, 0o644)
                )
                _try_lock(fd)  # a new file of ours: always free
                self._fd = fd
            else:
                self._check_readers()
                self._fd, gate = gate, -1
        except BaseException:
            self._release()
            raise
        finally:
            if gate != -1:
                _unlock(gate)
                os.close(gate)
        return self

    def _check_readers(self) -> None:
        """Apply's check: refuse while a reader file is locked; remove one nobody holds (openat platforms only)."""
        names = os.listdir(self._dir) if self._dir is not None else os.listdir(self.readers)
        for name in sorted(n for n in names if n.endswith(".lock")):
            try:
                if self._dir is not None:
                    rfd = os.open(name, os.O_RDWR | _NOFOLLOW, dir_fd=self._dir)
                else:
                    rfd = os.open(self.readers / name, os.O_RDWR)
            except OSError:
                continue  # gone, or a link: neither is a run's reader file
            try:
                if not _try_lock(rfd):
                    raise self._locked("a run of this take is using")
                _unlock(rfd)
            finally:
                os.close(rfd)
            if self._dir is not None:
                with contextlib.suppress(OSError):
                    os.unlink(name, dir_fd=self._dir)  # nobody held it: a run that died

    def _release(self) -> None:
        if self._fd is not None:
            _unlock(self._fd)
            os.close(self._fd)
            self._fd = None
        if self._reader is not None:
            with contextlib.suppress(OSError):
                if self._dir is not None:
                    os.unlink(self._reader, dir_fd=self._dir)
                else:
                    (self.readers / self._reader).unlink()
            self._reader = None
        if self._dir is not None:
            os.close(self._dir)
            self._dir = None

    def __exit__(self, *exc: object) -> None:
        self._release()
