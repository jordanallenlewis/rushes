"""Stop a piece of work before each of its file steps, as a killed program or a power cut does (`at_every_step`).

The work runs in a child process whose audit hook sees every file that is opened for writing, moved, linked or removed. No
``finally`` and no ``except`` runs in it any more: what lies on the disk then is all that is left."""

from __future__ import annotations

import os
import shutil
import signal
import sys
import traceback
import warnings
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

KILLED, WRONG, HANGS_S = 9, 7, 120
MOVES = {"os.rename", "os.remove", "os.link", "os.rmdir", "os.mkdir", "os.truncate"}
needs_fork = pytest.mark.skipif(not hasattr(os, "fork"), reason="a child process with the same objects needs fork")


def _why(folder: Path) -> Path:
    return folder.with_name(f"{folder.name}.failed")


def _child(work: Callable[[], object], folder: Path, stop: int) -> None:
    """Run ``work`` until the step ``stop`` below ``folder``. A file that is written in its own place counts twice: as it
    was, and emptied."""
    seen, busy = 0, False

    def step(event: str, args: tuple) -> None:
        nonlocal seen, busy
        if busy or not (event in MOVES or event == "open"):
            return
        if event == "open":
            path, mode, flags = args
            writes = isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
            if isinstance(path, int) or not (writes or any(c in str(mode or "") for c in "wax+")):
                return
        names = [os.fsdecode(a) for a in args[:2] if isinstance(a, str | bytes | os.PathLike)]
        if not any(n.startswith(str(folder)) or not os.path.isabs(n) for n in names):
            return
        if seen == stop:
            os._exit(KILLED)
        seen += 1
        name = Path(names[0]) if names else Path()
        if event == "open" and name.is_file() and not name.name.startswith(".") and ".part" not in name.name:
            if seen == stop:
                busy = True
                os.truncate(name, 0)
                os._exit(KILLED)
            seen += 1

    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(HANGS_S)  # a fork of a program with threads can wait for one that is not there
    sys.addaudithook(step)
    try:
        work()
    except BaseException:  # noqa: BLE001 - the parent says that the work failed by itself
        busy = True
        _why(folder).write_text(traceback.format_exc(), encoding="utf-8")
        os._exit(WRONG)
    os._exit(0)


def at_every_step(work: Callable[[], object], folder: Path) -> Iterator[int]:
    """Yield after every stop of ``work``, with ``folder`` as the stop left it, and once more after the whole work. ``folder``
    is as it was before each try."""
    folder = Path(folder)
    kept = folder.with_name(f"{folder.name}.before")
    shutil.copytree(folder, kept, symlinks=True)
    code, stop = KILLED, 0
    while code == KILLED:
        if stop:
            shutil.rmtree(folder)
            shutil.copytree(kept, folder, symlinks=True)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)  # other threads of the test run; the child starts none of its own
            pid = os.fork()
        if pid == 0:
            _child(work, folder, stop)
        code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        why = _why(folder).read_text(encoding="utf-8") if code == WRONG else f"it ended with {code}"
        assert code in (0, KILLED), f"the work failed by itself (step {stop}):\n{why}"
        yield stop
        stop += 1
    shutil.rmtree(kept)
