"""One process prepares the sample run, the others wait for it: on Windows too, where the lock is another one (#954)."""

from __future__ import annotations

import multiprocessing
import os
import sys
import time
from pathlib import Path

import pytest

from rushes import cache
from tests import once as shared

WORKERS = 4


class _Msvcrt:
    """The part of Windows' ``msvcrt`` that `cache.file_lock` uses, kept by this system's own lock: one holder, no waiting,
    and "taken" is EACCES."""

    LK_UNLCK, LK_NBLCK = 0, 2

    @staticmethod
    def locking(fd: int, mode: int, _bytes: int) -> None:
        import fcntl

        try:
            fcntl.flock(fd, fcntl.LOCK_UN if mode == _Msvcrt.LK_UNLCK else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise PermissionError(13, "Permission denied") from None


class _NoLock(_Msvcrt):
    @staticmethod
    def locking(_fd: int, _mode: int, _bytes: int) -> None:
        return None


def _worker(root: Path, lock: str) -> None:
    if lock != "this system's":
        cache.fcntl, cache.msvcrt = None, {"windows": _Msvcrt, "none": _NoLock}[lock]
    me = str(os.getpid())

    def build(base: Path) -> None:
        (root / "builders").mkdir(exist_ok=True)
        (root / "builders" / me).touch()
        until = time.monotonic() + 60  # the others ask while this one builds: that is what the lock is for
        while len(list(root.glob("asks-*"))) < WORKERS and time.monotonic() < until:
            time.sleep(0.01)
        base.mkdir(exist_ok=True)
        (base / "half").touch()
        time.sleep(0.5)  # long enough for them to go in, where nothing holds them back
        (base / "half").unlink(missing_ok=True)
        (base / "session.json").write_text(me)

    (root / f"asks-{me}").touch()
    base = shared.once(root, "sample-run", "session.json", build)
    whole = (base / "session.json").exists() and not (base / "half").exists()
    (root / f"got-{me}").write_text("whole" if whole else "half")


def _run(root: Path, lock: str) -> tuple[int, list[str]]:
    """How many built it, and what each got."""
    spawn = multiprocessing.get_context("spawn")
    ps = [spawn.Process(target=_worker, args=(root, lock)) for _ in range(WORKERS)]
    for p in ps:
        p.start()
    for p in ps:
        p.join(120)
    assert [p.exitcode for p in ps] == [0] * WORKERS or lock == "none"
    return len(list((root / "builders").iterdir())), [f.read_text() for f in root.glob("got-*")]


@pytest.mark.parametrize("lock", ["this system's", "windows"])
def test_one_process_prepares_the_sample(tmp_path, lock):
    if lock == "windows" and sys.platform == "win32":
        pytest.skip("this system's lock is the Windows one")
    assert _run(tmp_path, lock) == (1, ["whole"] * WORKERS)


def test_without_a_lock_several_prepare_it(tmp_path):
    """The fault of #954, so that the test above is known to see it."""
    assert _run(tmp_path, "none")[0] > 1


def test_a_build_that_failed_is_said_by_every_process_and_not_tried_again(tmp_path):
    tried = []

    def build(_base: Path) -> None:
        tried.append(1)
        raise RuntimeError("no such encoder")

    with pytest.raises(RuntimeError):
        shared.once(tmp_path, "sample-run", "session.json", build)
    with pytest.raises(pytest.fail.Exception, match="no such encoder"):
        shared.once(tmp_path, "sample-run", "session.json", build)
    assert tried == [1]
