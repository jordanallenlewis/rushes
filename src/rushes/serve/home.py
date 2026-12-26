"""Filesystem helpers of the home page's "New project" flow: a new take folder under the root, new files in it
(uploads, the bundled sample take), never overwriting and never following a link. Standard library only.

Every write is relative to a descriptor of the take folder opened without following a link (openat-style, POSIX).
Without openat (Windows) the same steps go by path after an lstat check: best effort, racy, documented as such.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import json
import os
import secrets
import stat
import threading
import time
from collections.abc import Callable
from pathlib import Path

from ..cache import rename_shared
from ..contract import RushesError
from . import guard
from .guard import Refused, safe_name

# Device names Windows reserves in any folder, with or without an extension (CON.mp4 is the console there).
_WINDOWS_DEVICES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_BINARY = getattr(os, "O_BINARY", 0)
_LINK_AT = os.link in os.supports_dir_fd and os.unlink in os.supports_dir_fd


_RENAME_NOREPLACE = 1  # renameat2 flag (Linux 3.15+)
_UNSUPPORTED = {errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP}


def _renameat2() -> object | None:
    """libc's ``renameat2`` (Linux), or None."""
    if os.name == "nt":
        return None
    try:
        fn = ctypes.CDLL(None, use_errno=True).renameat2
    except (OSError, AttributeError):
        return None
    fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    fn.restype = ctypes.c_int
    return fn


def rename_noreplace(dfd: int, old: str, new: str) -> bool:
    """Rename ``old`` to ``new`` in the folder ``dfd`` atomically, failing when ``new`` exists (renameat2 with
    RENAME_NOREPLACE). True when done; False when this system or file system cannot do that (nothing was renamed);
    ``FileExistsError`` when the name is taken."""
    fn = _renameat2()
    if fn is None:
        return False
    if fn(dfd, os.fsencode(old), dfd, os.fsencode(new), _RENAME_NOREPLACE) == 0:  # type: ignore[operator]
        return True
    err = ctypes.get_errno()
    if err == errno.EEXIST:
        raise FileExistsError(new)
    if err in _UNSUPPORTED:
        return False
    raise OSError(err, os.strerror(err), new)


_PUBLISH_LOCK = threading.Lock()  # the check-then-rename publish where the file system has no atomic no-replace


class Mismatch(Exception):
    """A resumable upload's chunk does not start where the upload is: ``have`` bytes have arrived."""

    def __init__(self, have: int):
        self.have = have


class Exists(Exception):
    """The name is already taken (a file, a folder or a link): nothing was written."""


def new_name_ok(name: object) -> bool:
    """A name a new take folder or file may have: a safe single segment (spaces allowed), not ending in a dot or a
    space (Windows drops those), not a Windows device name."""
    if not isinstance(name, str) or not safe_name(name, spaces=True) or name[-1] in ". ":
        return False
    return name.split(".", 1)[0].strip().lower() not in _WINDOWS_DEVICES


def mkdir_beneath(root: Path, name: str) -> bool:
    """Create the folder ``root/name`` with one mkdir relative to the resolved root. True when made; False when a real
    folder (not a link) of that name is already there; ``Exists`` when anything else holds the name."""
    real = os.path.realpath(root)
    if guard._AT and os.mkdir in os.supports_dir_fd:  # noqa: SLF001
        rfd = os.open(real, os.O_RDONLY | guard._DIRECTORY)  # noqa: SLF001
        try:
            try:
                os.mkdir(name, 0o755, dir_fd=rfd)
                return True
            except FileExistsError:
                st = os.stat(name, dir_fd=rfd, follow_symlinks=False)
        finally:
            os.close(rfd)
    else:  # Windows: by path
        p = os.path.join(real, name)
        try:
            os.mkdir(p, 0o755)
            return True
        except FileExistsError:
            st = os.lstat(p)
    if stat.S_ISDIR(st.st_mode):
        return False
    raise Exists(name)


def is_link(root: Path, name: str) -> bool:
    return os.path.islink(os.path.join(os.path.realpath(root), name))


class Folder:
    """A take folder ``root/name`` (or one inside it: ``root, name, "_rushes"``) held open without following a link (a descriptor on POSIX, a checked path
    elsewhere). Use as a context manager; ``Refused`` when it is a link, missing or not a folder."""

    def __init__(self, root: Path, *names: str):
        self.fd: int | None = None
        self.path = Path(os.path.realpath(root)).joinpath(*names)
        what = "/".join(names)
        try:
            if guard._AT:  # noqa: SLF001
                self.fd = guard._open_dir_beneath(root, list(names))  # noqa: SLF001
            else:
                self.path = guard._no_links(root, list(names))  # noqa: SLF001
                if not self.path.is_dir():
                    raise Refused(what)
        except OSError:
            raise Refused(what) from None

    def __enter__(self) -> Folder:
        return self

    def __exit__(self, *exc: object) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def lexists(self, name: str) -> bool:
        try:
            if self.fd is not None:
                os.stat(name, dir_fd=self.fd, follow_symlinks=False)
            else:
                os.lstat(self.path / name)
        except FileNotFoundError:
            return False
        return True

    def regular(self, name: str) -> bool:
        try:
            st = os.stat(name, dir_fd=self.fd, follow_symlinks=False) if self.fd is not None else os.lstat(self.path / name)
        except OSError:
            return False
        return stat.S_ISREG(st.st_mode)

    def names(self) -> list[str]:
        return os.listdir(self.fd if self.fd is not None else self.path)

    def mkdir(self, name: str) -> None:
        """Make the folder ``name`` in here unless there is one (or anything else of that name)."""
        with contextlib.suppress(FileExistsError):
            if self.fd is not None:
                os.mkdir(name, 0o755, dir_fd=self.fd)
            else:
                os.mkdir(self.path / name, 0o755)

    def rmdir(self, name: str) -> bool:
        """Remove the folder ``name``, only when it is empty."""
        try:
            if self.fd is not None:
                os.rmdir(name, dir_fd=self.fd)
            else:
                os.rmdir(self.path / name)
        except OSError:
            return False
        return True

    def create_temp(self, name: str) -> tuple[str, int]:
        """A new hidden ``.<name>.<hex>.part`` opened for writing (O_CREAT | O_EXCL | O_NOFOLLOW, mode 0644)."""
        temp = f".{name}.{secrets.token_hex(8)}.part"
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | guard._NOFOLLOW | _BINARY  # noqa: SLF001
        if self.fd is not None:
            fd = os.open(temp, flags, 0o644, dir_fd=self.fd)
        else:
            fd = os.open(self.path / temp, flags, 0o644)
        return temp, fd

    @staticmethod
    def resume_name(name: str) -> str:
        """Where a resumable upload of ``name`` keeps what has arrived so far (hidden, never listed)."""
        return f".{name}.resume"

    def partial_size(self, name: str) -> int:
        """Bytes of ``name``'s resumable upload that have arrived (0: none). ``Refused`` when it is not a plain file."""
        temp = self.resume_name(name)
        try:
            st = os.stat(temp, dir_fd=self.fd, follow_symlinks=False) if self.fd is not None else os.lstat(self.path / temp)
        except FileNotFoundError:
            return 0
        if not stat.S_ISREG(st.st_mode):
            raise Refused(temp)
        return st.st_size

    def open_resume(self, name: str, offset: int) -> tuple[str, int]:
        """``name``'s resumable upload opened to write at ``offset`` (made when missing, never through a link).
        ``Mismatch`` with what has arrived when that is not ``offset``: a chunk must follow the last one."""
        temp = self.resume_name(name)
        flags = os.O_CREAT | os.O_WRONLY | guard._NOFOLLOW | _BINARY  # noqa: SLF001
        if self.fd is None and os.path.islink(self.path / temp):  # Windows has no O_NOFOLLOW
            raise Refused(temp)
        try:
            fd = os.open(temp, flags, 0o644, dir_fd=self.fd) if self.fd is not None else os.open(self.path / temp, flags, 0o644)
        except OSError:
            raise Refused(temp) from None
        st = os.fstat(fd)
        if self.fd is None and not os.path.samestat(st, os.lstat(self.path / temp)):  # swapped for a link meanwhile
            os.close(fd)
            raise Refused(temp)
        if not stat.S_ISREG(st.st_mode) or st.st_size != offset:
            os.close(fd)
            raise Mismatch(st.st_size if stat.S_ISREG(st.st_mode) else 0)
        os.lseek(fd, offset, os.SEEK_SET)
        return temp, fd

    def remove(self, name: str) -> None:
        try:
            if self.fd is not None:
                os.unlink(name, dir_fd=self.fd)
            else:
                os.unlink(self.path / name)
        except FileNotFoundError:
            pass

    def publish(self, temp: str, name: str) -> None:
        """Give the finished ``temp`` its final ``name`` without ever replacing a file: a hard link (fails when the name
        is taken), then the temp name is removed. Where hard links are not available (some network or FAT file
        systems) the temp is renamed with renameat2 RENAME_NOREPLACE (Linux), which is atomic and refuses a taken name.
        Where neither exists the name is checked and the temp renamed under one lock (no clobber by another upload of
        this server). Windows: ``os.rename`` there refuses an existing name. ``Exists`` when the
        name is taken; the temp is removed in every case."""
        try:
            if self.fd is not None:
                if _LINK_AT:
                    try:
                        os.link(temp, name, src_dir_fd=self.fd, dst_dir_fd=self.fd, follow_symlinks=False)
                        return
                    except FileExistsError:
                        raise Exists(name) from None
                    except OSError:
                        pass  # no hard links on this file system: the atomic no-replace rename below
                try:
                    if rename_noreplace(self.fd, temp, name):
                        return
                except FileExistsError:
                    raise Exists(name) from None
                # Neither a hard link nor RENAME_NOREPLACE (a sandboxed kernel such as gVisor, some network file
                # systems): refuse a taken name, then rename, both under one process-wide lock so two uploads of this
                # server cannot both pass the check. Only a writer outside this server can still race the two steps.
                with _PUBLISH_LOCK:
                    if self.lexists(name):
                        raise Exists(name)
                    os.rename(temp, name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
                return
            if os.name != "nt":
                raise RushesError(
                    "stage_failed",
                    "this system cannot publish a file safely without openat",
                    fix="copy the file into the take folder yourself",
                )
            if self.lexists(name):
                raise Exists(name)
            try:
                rename_shared(self.path / temp, self.path / name)  # Windows refuses to replace an existing file
            except FileExistsError:
                raise Exists(name) from None
        finally:
            self.remove(temp)


def write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        view = view[n:]


def copy_new(folder: Folder, src: Path, name: str) -> None:
    """Copy ``src`` into ``folder`` as ``name`` through a temp file and ``publish`` (never overwrites)."""
    temp, fd = folder.create_temp(name)
    try:
        try:
            with open(src, "rb") as f:
                while chunk := f.read(1 << 20):
                    write_all(fd, chunk)
            os.fsync(fd)
        finally:
            os.close(fd)
    except BaseException:
        folder.remove(temp)
        raise
    folder.publish(temp, name)


# ------------------------------------------------------------------------------------------------ projects without footage
# A project somebody made that has no footage and no run yet is only a folder. ``_rushes/started.json`` in it says that
# Rushes made it (or was told to use it), so the project list shows it and leaves every other folder alone. The mark is
# in the folder, so it moves with the folder and goes with it.
STARTED_FILE = "started.json"
STARTED_SCHEMA = "rushes.started/1"


def mark_started(root: Path, name: str, made: bool) -> None:
    """Mark ``root/name`` as a project. ``made``: Rushes made the folder, so it may remove it again while it is empty. A
    mark that is there stays as it is. A folder that takes no mark is still a folder to put footage in: no error."""
    doc = {"schema": STARTED_SCHEMA, "made": made, "at": round(time.time(), 3)}
    with contextlib.suppress(OSError, Refused):
        with Folder(root, name) as take:
            take.mkdir("_rushes")
        with Folder(root, name, "_rushes") as rushes:
            if rushes.lexists(STARTED_FILE):
                return
            temp, fd = rushes.create_temp(STARTED_FILE)
            try:
                write_all(fd, (json.dumps(doc, indent=2) + "\n").encode())
            finally:
                os.close(fd)
            with contextlib.suppress(Exists):
                rushes.publish(temp, STARTED_FILE)


def started(take: Path) -> dict | None:
    """The mark of ``mark_started`` in the take folder, or None (no mark, a link, not ours)."""
    p = Path(take) / "_rushes" / STARTED_FILE
    try:
        if p.is_symlink() or p.parent.is_symlink() or not p.is_file() or p.stat().st_size > 4096:
            return None
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return doc if isinstance(doc, dict) and doc.get("schema") == STARTED_SCHEMA else None


def discard(root: Path, name: str, partial: Callable[[str], bool]) -> bool:
    """Take a project back that never ran and holds nothing: its mark goes, the parts of files that never arrived whole
    (``partial`` knows their names) go, and so does the folder when Rushes made it. False, with nothing touched, when
    anything else is in the folder: footage is never deleted. Folders go with rmdir alone, so a file that comes in
    meanwhile stays, and its folder with it."""
    mark = started(Path(os.path.realpath(root)) / name)
    if mark is None:
        return False
    with Folder(root, name) as take:
        parts = [n for n in take.names() if partial(n) and take.regular(n)]
        if set(take.names()) - {*parts, "_rushes"}:
            return False
        with Folder(root, name, "_rushes") as rushes:
            if set(rushes.names()) != {STARTED_FILE}:
                return False
            for n in parts:
                take.remove(n)
            rushes.remove(STARTED_FILE)
        take.rmdir("_rushes")
    if mark.get("made") is True:
        path = Path(os.path.realpath(root)) / name
        with contextlib.suppress(OSError):  # not empty any more, or in use: the folder stays, without its mark
            os.rmdir(path)
    return True
