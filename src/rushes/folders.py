"""Whole folders put in place: made under a temporary name, then renamed. Standard library only.

Windows refuses to rename a folder while any file below it is open ("A directory cannot be renamed if it or any of its
subdirectories contains a file that has open handles", FILE_RENAME_INFORMATION), and other programs do open new files
for some milliseconds after their writer closed them. That refusal ("WinError 5, Access is denied") is waited out here
for a bounded time. Elsewhere a refusal is real and raised at once. Single files: ``rushes.cache``.

Two processes that make the same folder take turns (``make_folder``): the second finds the first one's result.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path

WAIT_S = 20.0  # how long a folder in use is waited for
SHORT_WAIT_S = 5.0  # where someone waits for the answer, or where the run goes on without the folder

# this module's own names, so that a test fakes them here and not for every thread of the process
_sleep = time.sleep
_clock = time.monotonic


def _on_windows() -> bool:
    return sys.platform == "win32"


class FolderInUse(PermissionError):
    """A folder could not be moved or removed because something still has a file in it open."""

    def __init__(self, folder: Path, seconds: float):
        super().__init__(13, "the folder is in use", str(folder))
        self.said = f"the folder {folder} is still in use after waiting {seconds:.0f} s"
        self.fix = (
            "close the programs that may have a file in it open (File Explorer, a video player, an editor, a backup or "
            "sync program), then try again"
        )

    def __str__(self) -> str:
        return f"{self.said}: {self.fix}"


def _wait_out(op: Callable[[], None], folder: Path, seconds: float, again: Callable[[], None] | None = None) -> None:
    """``op()``, tried again while Windows refuses it because ``folder`` is in use, for at most ``seconds``. ``again()``
    runs before each new try and may raise to stop."""
    end, delay = _clock() + seconds, 0.005
    while True:
        try:
            return op()
        except PermissionError as e:
            if not _on_windows():
                raise
            if _clock() >= end:
                raise FolderInUse(folder, seconds) from e
        _sleep(delay)
        delay = min(delay * 2, 0.5)
        if again is not None:
            again()


def move_folder(src: Path, dst: Path, *, seconds: float = WAIT_S, again: Callable[[], None] | None = None) -> None:
    """Rename the folder ``src`` to ``dst`` on the same disk. A folder already at ``dst`` is an error at once.
    ``again()`` runs before each new try: it raises when ``src`` may no longer be moved."""
    _wait_out(lambda: os.rename(src, dst), Path(src), seconds, again)


def remove_folder(path: Path, *, seconds: float = WAIT_S) -> None:
    """Remove a folder (a link is unlinked, never followed); one that is not there is fine."""

    def remove() -> None:
        with contextlib.suppress(FileNotFoundError):
            if os.path.islink(path):
                os.unlink(path)
            else:
                shutil.rmtree(path)

    _wait_out(remove, Path(path), seconds)


def replace_folder(src: Path, dst: Path, *, seconds: float = WAIT_S) -> None:
    """Put the folder ``src`` at ``dst``. What is there is moved aside whole first and comes back if ``src`` cannot be
    moved, so ``dst`` is never half of one folder or half of another."""
    src, dst = Path(src), Path(dst)
    for last in (False, False, True):
        old = dst.with_name(f".{dst.name}.{uuid.uuid4().hex}.old")
        try:
            move_folder(dst, old, seconds=seconds)
        except FileNotFoundError:
            old = None
        try:
            move_folder(src, dst, seconds=seconds)
        except BaseException as e:
            theirs = os.path.lexists(dst)  # another process put its own there meanwhile
            if old is not None and not theirs:
                move_folder(old, dst, seconds=seconds)
            elif old is not None:
                _discard(old)
            if theirs and isinstance(e, OSError) and not last:
                continue
            raise
        if old is not None:
            _discard(old)
        return


def _discard(path: Path) -> None:
    """Remove a folder nobody needs; what is still in use stays under its temporary name."""
    with contextlib.suppress(OSError):
        remove_folder(path, seconds=1.0)


def left_behind(dest: Path, kind: str) -> list[Path]:
    """The folders of ``dest`` that a maker which was killed left: ``new`` (half made) or ``old`` (moved aside), newest first."""
    ours = re.compile(rf"\.{re.escape(dest.name)}\.[0-9a-f]{{32}}\.{kind}")
    found = [p for p in dest.parent.glob(f".*.{kind}") if ours.fullmatch(p.name)]
    return sorted(found, key=lambda p: p.lstat().st_mtime, reverse=True)


def make_folder(dest: Path, whole: Callable[[Path], bool], build: Callable[[Path], object], *, lock: Path | None = None) -> Path:
    """``dest``, made once by ``build(<temporary folder>)`` unless ``whole(dest)`` already holds. One maker at a time
    across threads and processes (``lock``, else ``.<name>.lock`` beside it, freed by the system when its process ends).
    What a maker that was killed left is tidied up first: the older folder comes back if it had not been replaced yet."""
    dest = Path(dest)
    if whole(dest):
        return dest
    from .cache import file_lock  # noqa: PLC0415 - keeps this module importable on its own

    dest.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(lock or dest.with_name(f".{dest.name}.lock")):
        for old in left_behind(dest, "old"):
            if os.path.lexists(dest):
                _discard(old)
            else:
                move_folder(old, dest)
        if whole(dest):  # made while this one waited
            return dest
        for left in left_behind(dest, "new"):  # a killed maker's: a live one would hold the lock
            _discard(left)
        tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.new")
        tmp.mkdir()
        try:
            build(tmp)
            replace_folder(tmp, dest)
        finally:
            _discard(tmp)
    return dest
