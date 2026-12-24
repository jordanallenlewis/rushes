"""Says that a process runs from the engine folder of the desktop app, so the app does not delete that folder under it.

The app keeps one folder per engine version and deletes the older ones after an update (``desktop/core/src/managed.rs``).
An edit that was started in a terminal is not the app's, so nobody else would tell. Each process holds a lock on
``in-use`` in the folder until it ends, however it ends: the system lets go of it."""

from __future__ import annotations

import os
import sys
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]
    import msvcrt

MARKER, IN_USE = "rushes-engine.json", "in-use"
_held: int | None = None


def hold(folder: Path | None = None) -> bool:
    """Hold this process's engine folder. False when it is not the desktop app's, or when it cannot be written."""
    global _held  # noqa: PLW0603
    folder = folder or Path(sys.prefix)
    if _held is not None or not (folder / MARKER).is_file():
        return _held is not None
    try:
        fd = os.open(folder / IN_USE, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError:
        return False
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        else:  # no shared locks here: every process has a byte of its own, and the app asks for all of them
            os.lseek(fd, os.getpid(), os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError:
        os.close(fd)
        return False
    _held = fd
    return True
