"""Private token-file operations for ``rushes serve`` (kept out of the stage cache dependency graph)."""

from __future__ import annotations

import contextlib
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from .. import cache
from ..cache import SHARING_ATTEMPTS, discard, file_lock, read_text_shared, replace_shared
from .guard import TOKEN_BYTES


def _valid(value: str) -> bool:
    return len(value) >= TOKEN_BYTES and value.isascii() and all(c.isalnum() or c in "_-" for c in value)


def _saved(path: Path, *, attempts: int = SHARING_ATTEMPTS) -> str:
    """The valid token in a regular file; an invalid, missing or symlink path yields none. OSError on Windows: it is there
    and another program has it open, so it may well hold one."""
    if path.is_symlink():
        return ""
    try:
        value = read_text_shared(path, encoding="utf-8", attempts=attempts).strip()
    except (FileNotFoundError, UnicodeDecodeError):
        return ""
    except OSError:
        if not cache._on_windows():  # it lasts: this account may not read it
            return ""
        raise
    return value if _valid(value) else ""


def read_token(path: Path) -> str:
    """Read a valid token from a regular file; invalid, missing, unreadable and symlink paths yield no token."""
    try:
        return _saved(path)
    except OSError:
        return ""


def _fsync_dir(path: Path) -> None:
    if os.name != "posix":
        return
    with contextlib.suppress(OSError):
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _write_private(path: Path, value: str) -> None:
    """Atomically replace ``path`` with a 0600 file containing ``value``."""
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(value + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        replace_shared(tmp, path)
        _fsync_dir(path.parent)
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(fd)
        discard(tmp)
        raise


@contextmanager
def _transaction_lock(path: Path) -> Iterator[None]:
    """Block on the per-token interprocess lock, however long another program holds it."""
    with file_lock(path.with_name(path.name + ".lock")):
        yield


def load_or_create(path: Path, *, new: bool, generate: Callable[[], str]) -> str:
    """Load, create or rotate a token while serialising all transactions for this root. A token that is there and cannot be
    read is an OSError, never a reason for a new one: every open page and paired phone would have to sign in again."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    with _transaction_lock(path):
        if not new and (value := _saved(path)):
            os.chmod(path, 0o600)
            return value
        value = generate()
        _write_private(path, value)
        return value


class TokenReader:
    """Return the stored token, re-reading it only after its file identity or mtime changes."""

    def __init__(self, value: str, path: Path | None):
        self._value = value
        self._path = path
        self._stamp: tuple[int, int, int] | None | object = object() if path is not None else None

    def _stat(self) -> tuple[int, int, int] | None:
        if self._path is None:
            return None
        try:
            st = self._path.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_ino, st.st_size

    def current(self) -> str:
        stamp = self._stat()
        if self._path is not None and stamp != self._stamp:
            try:
                self._value = _saved(self._path, attempts=1)  # every page waits for this answer
            except OSError:  # a scanner has it: the token of before holds, and the next request looks again
                return self._value
            self._stamp = stamp
        return self._value
