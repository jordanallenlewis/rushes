"""The copies of footage that paired devices sent here, and how they go away again.

A device that helps (`rushes.worker`) keeps each file it was sent under its sha256 in ``blobs/`` of its work folder, so
that the next piece of the same edit needs no second upload. They are copies: the original stays on the device that sent
it, and a client whose copy is gone sends it again (`rushes.engines.remote.MissingInput`). `Store` decides which stay:

- ``KEEP_DAYS`` without a use and a copy is removed (`Store.tidy`: at a start and every ``TIDY_EVERY_S``, idle or not);
- together they stay within `Store.limit`, which follows the free space of the disk, so the store shrinks when the owner
  needs the room;
- the owner removes them at once with **Clear copies** or ``rushes worker copies --clear`` (`Store.clear`). There is no
  way to ask for that over the network: a paired device cannot.

What is in use is read from the disk alone, so that the owner's command in another process sees the same as the worker:
a second name (hard link) means that a job reads the file or that its result was not fetched yet, and a date within
``IN_USE_S`` means that a client was told the copy is here (a finished upload, a check, a job that ended) and counts on
it for its next request. A ``.part`` written within ``UPLOAD_S`` is an upload in progress, and a job's folder is dated
again while it runs. A lock on the folder makes "is it here? then I use it" one step for every process. The one
exception: an upload that fits no other way takes the place of the copy promised longest ago.

Invariants:
- A copy no edit used for days goes, on an idle device too. Test: tests/test_copies.py::test_old_copies_go_at_the_start_and_while_the_device_is_idle
- The store shrinks by itself when the disk gets short. Test: tests/test_copies.py::test_the_store_shrinks_by_itself_when_the_disk_gets_short
- A running job keeps its files. Test: tests/test_copies.py::test_a_running_job_keeps_its_files_and_its_result
- An unfinished upload goes on. Test: tests/test_copies.py::test_an_unfinished_upload_goes_on_and_an_abandoned_one_goes
- A promised copy is there for every process. Test: tests/test_copies.py::test_another_process_never_takes_a_promised_copy
- A client sends a removed copy again. Test: tests/test_copies.py::test_a_client_sends_a_removed_copy_again
- Only the owner clears. Test: tests/test_copies.py::test_a_paired_device_cannot_clear
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from .cache import file_lock
from .util import user_cache_dir

# An edit left on Friday evening and taken up on Monday morning finds its copies; one that is finished frees them within
# the week. Longer costs the owner disk space, shorter costs an upload.
KEEP_DAYS = 3
MAX_BYTES = 20_000_000_000  # never more than this by default, however large the disk
DISK_SHARE = 4  # by default at most one part in this many of the space that is free without the copies
KEEP_FREE = 10_000_000_000  # bytes of the disk that copies leave free (5% of a disk under 200 GB)
UNKNOWN_ROOM = 1 << 50  # more than any download asks for
IN_USE_S = 1800.0  # as long as a run waits for a busy device by default (``hardware.remote_wait_max``) before it asks
UPLOAD_S = 3600.0  # a part of a file that grew within this time is an upload in progress
JOB_S = 3600.0  # a job's folder goes this long after its end when nobody fetched the result
TIDY_EVERY_S = 60.0
JUMP_S = 60.0  # the clock and the time that really passed differ by more than this: somebody set the clock

ABOUT = (
    "These are copies of footage that paired devices sent here. Removing them never touches an original: "
    f"a device that needs one again sends it again. One that no edit used for {KEEP_DAYS} days goes by itself."
)

_NAME = re.compile(r"^[0-9a-f]{64}$")
_STEADY = getattr(time, "CLOCK_BOOTTIME", None)  # time.monotonic stands still while a Linux or macOS computer sleeps
if _STEADY is None and sys.platform == "darwin":
    _STEADY = time.CLOCK_MONOTONIC


def wall() -> float:
    return time.time()


def steady() -> float:
    """Seconds that really passed, sleep included, whatever is done to the clock."""
    return time.clock_gettime(_STEADY) if _STEADY is not None else time.monotonic()


def share_root() -> Path:
    """The work folder of this device while it is shared (`rushes.worker.Sharing`)."""
    return user_cache_dir() / "worker-share"


def disk_room(path: Path) -> tuple[int, int]:
    """Free bytes on the disk of ``path``, and how many of them stay free for its owner and a job's own files."""
    disk = shutil.disk_usage(path)
    return disk.free, min(KEEP_FREE, disk.total // 20)


def download_room(path: Path) -> int:
    """Bytes a download may fill on the disk of ``path``. Some network disks report a size of 0: how much they hold is not
    known, and only writing tells."""
    if not shutil.disk_usage(path).total:
        return UNKNOWN_ROOM
    free, keep = disk_room(path)
    return max(0, free - keep)


def size(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB"


def _files(n: int) -> str:
    return f"{n} file" if n == 1 else f"{n} files"


def said(cleared: dict[str, int]) -> str:
    """What `Store.clear` did, for a person."""
    freed, kept, locked = cleared["freed"], cleared["kept"], cleared["locked"]
    if not (freed or kept or locked):
        return "There were no copies to remove."
    out = [f"Freed {size(freed)}." if freed else "Nothing was freed."]
    if kept:
        out.append(f"Kept {size(kept)} in use: a device works with it now or did in the last {IN_USE_S / 60:.0f} minutes.")
    if locked:
        out.append(f"{size(locked)} is open in another program: Rushes removes it when that program lets go.")
    return " ".join(out)


def describe(usage: dict[str, Any]) -> str:
    if not usage["files"]:
        return "Copies of footage from paired devices: none"
    limit = f", at most {size(usage['limit'])} now" if usage["limit"] is not None else ""
    return f"Copies of footage from paired devices: {size(usage['bytes'])} in {_files(usage['files'])}{limit}"


class Store:
    """The copies below one work folder. ``max_bytes``: the owner's own limit (``--max-blob-gb``), else a share of the
    disk. ``running``: the ids of this process's running jobs."""

    def __init__(self, root: Path, max_bytes: int | None = None, running: Callable[[], set[str]] = set) -> None:
        self.root = Path(root)
        self.blobs, self.jobs = self.root / "blobs", self.root / "jobs"
        self.max_bytes = max_bytes
        self.running = running
        self._lock = threading.RLock()
        self._depth = 0
        self._ahead = wall() - steady()

    def blob(self, sha: str) -> Path:
        return self.blobs / sha

    # ---- what is there
    @contextlib.contextmanager
    def held(self) -> Iterator[None]:
        """No other thread or process removes or promises a copy meanwhile. Never hold it while hashing or copying."""
        with self._lock:
            self._depth += 1
            try:
                if self._depth > 1:
                    yield
                    return
                with file_lock(self.root / "copies.lock"):
                    self._settle()
                    yield
            finally:
                self._depth -= 1

    def _list(self) -> list[tuple[Path, os.stat_result]]:
        """Every complete and partial copy; one that goes away meanwhile is left out."""
        out = []
        with contextlib.suppress(FileNotFoundError):
            for p in self.blobs.iterdir():
                if _NAME.match(p.name) or p.name.endswith(".part"):
                    with contextlib.suppress(OSError):
                        out.append((p, p.stat()))  # not scandir's: on Windows that one does not count the names
        return out

    def used(self) -> int:
        """Bytes of all copies. A file that a job's folder names too is one file on the disk and counts once."""
        return sum(st.st_size for _, st in self._list())

    def limit(self) -> int:
        """The bytes copies may take now."""
        free, keep = disk_room(self.blobs)
        without = self.used() + free
        most = self.max_bytes if self.max_bytes is not None else min(MAX_BYTES, without // DISK_SHARE)
        return min(most, max(0, without - keep))

    def usage(self) -> dict[str, Any]:
        files = self._list()
        limit = None
        with contextlib.suppress(OSError):
            limit = self.limit()
        return {"bytes": sum(st.st_size for _, st in files), "files": len(files), "limit": limit}

    @staticmethod
    def _in_use(p: Path, st: os.stat_result) -> bool:
        age = abs(wall() - st.st_mtime)
        return age < UPLOAD_S if p.name.endswith(".part") else st.st_nlink > 1 or age < IN_USE_S

    # ---- use
    def promise(self, sha: str) -> bool:
        """Whether the copy is here; when it is, it stays for the client's next request (`IN_USE_S`)."""
        with self.held():
            now = wall()
            try:
                os.utime(self.blob(sha), (now, now))
            except FileNotFoundError:
                return False
            except OSError:
                return self.blob(sha).is_file()
            return True

    def link(self, sha: str, dst: Path) -> bool:
        """Give a job the copy under a second name; False where the disk has no hard links (the job copies it)."""
        with self.held():
            try:
                os.link(self.blob(sha), dst)
            except FileNotFoundError:
                raise
            except OSError:
                return False
            return True

    def keep(self, sha: str, result: Path) -> None:
        """Keep a job's result as a copy too, as a second name of the same file. One that does not fit is left out."""
        with self.held(), contextlib.suppress(OSError):  # no hard links here: the client uploads it
            if self.promise(sha):
                return
            os.link(result, self.blob(sha))
            self.promise(sha)
            limit = self.limit()
            if self.make_room(limit) > limit:
                self.blob(sha).unlink()

    # ---- removing
    def _remove(self, p: Path, st: os.stat_result) -> int | None:
        """Remove one copy: the bytes the disk got back. None when another program holds it open (Windows)."""
        try:
            p.unlink()
        except FileNotFoundError:
            return 0
        except OSError:
            return None
        return st.st_size if st.st_nlink <= 1 else 0

    def make_room(self, limit: int, *, for_upload: bool = False) -> int:
        """Remove the copies unused longest until all of them take ``limit`` bytes; what they take then. ``for_upload``:
        when that is not enough but would be with the promised ones, those go too, the one promised first at first."""
        with self.held():
            files = self._list()
            total = sum(st.st_size for _, st in files)
            whole = sorted((f for f in files if not f[0].name.endswith(".part")), key=lambda f: f[1].st_mtime)
            for promised in (False, True) if for_upload else (False,):
                rest = [(p, st) for p, st in whole if self._in_use(p, st) is promised and st.st_nlink == 1]
                if promised and total - sum(st.st_size for _, st in rest) > limit:
                    break
                for p, st in rest:
                    if total <= limit:
                        return total
                    if self._remove(p, st) is not None:
                        total -= st.st_size
            return total

    def sweep(self, older_than_s: float = JOB_S) -> int:
        """Remove the folders of jobs whose result nobody fetched, never a running one; the bytes the disk got back."""
        freed = 0
        with self.held():
            running, now = self.running(), wall()
            with contextlib.suppress(FileNotFoundError):
                for d in list(self.jobs.iterdir()):
                    with contextlib.suppress(OSError):
                        if d.name in running:
                            os.utime(d, (now, now))  # what other processes see
                        elif now - d.stat().st_mtime > older_than_s:
                            only = [st.st_size for f in d.rglob("*") if f.is_file() and (st := f.stat()).st_nlink == 1]
                            shutil.rmtree(d)
                            freed += sum(only)
        return freed

    def tidy(self) -> int:
        """Remove what is old, abandoned or over the limit; the bytes the disk got back."""
        if not self.blobs.is_dir():
            return 0
        with self.held():
            self._settle(look=True)
            freed = self.sweep()
            now = wall()
            for p, st in self._list():
                if not self._in_use(p, st) and (p.name.endswith(".part") or now - st.st_mtime >= KEEP_DAYS * 86400):
                    freed += self._remove(p, st) or 0
            before = self.used()
            self.make_room(self.limit())
            return freed + before - self.used()

    def clear(self) -> dict[str, Any]:
        """The owner removes every copy that is not in use: ``{freed, removed, kept, kept_files, locked, locked_files}``
        and the `usage` after it. ``locked``: another program holds them open; `tidy` tries them again."""
        out = dict.fromkeys(("freed", "removed", "kept", "kept_files", "locked", "locked_files"), 0)
        if self.blobs.is_dir():
            with self.held():
                self._settle(look=True)
                out["freed"] += self.sweep()
                for p, st in self._list():
                    if self._in_use(p, st):
                        what = "kept"
                    elif (got := self._remove(p, st)) is not None:
                        out["freed"] += got
                        out["removed"] += 1
                        continue
                    else:
                        what = "locked"
                        with contextlib.suppress(OSError):
                            os.utime(p, (1, 1))  # as old as can be: gone at the next `tidy` that can
                    out[what] += st.st_size
                    out[what + "_files"] += 1
        return out | self.usage()

    # ---- the clock
    def _settle(self, *, look: bool = False) -> None:
        """Ages are the clock's, which people and time servers set. When it jumped since the last time, every date moves
        with it, so a copy is as old as before. ``look``: also find dates in the future (the clock was set back before
        this start, nobody knows by how much); they count from now."""
        now = wall()
        ahead = now - steady()
        jump, self._ahead = ahead - self._ahead, ahead
        jump = jump if abs(jump) > JUMP_S else 0.0
        if not (jump or look):
            return
        with contextlib.suppress(FileNotFoundError):
            for p in (*self.blobs.iterdir(), *(self.jobs.iterdir() if self.jobs.is_dir() else ())):
                with contextlib.suppress(OSError):
                    at = p.stat().st_mtime
                    if jump > 0 or at > now + JUMP_S:
                        at = min(at + jump, now)
                        os.utime(p, (at, at))


class Tidier:
    """`Store.tidy` every `TIDY_EVERY_S` in a thread of its own, until `stop`. ``store`` gives the store of each time, or
    None when there is nothing to do."""

    def __init__(self, store: Callable[[], Store | None], log: Callable[[str], None]) -> None:
        self._store, self._log, self._end = store, log, threading.Event()

    def start(self) -> Tidier:
        threading.Thread(target=self._run, daemon=True, name="rushes-copies").start()
        return self

    def stop(self) -> None:
        self._end.set()

    def once(self) -> None:
        try:
            if (s := self._store()) is not None and (freed := s.tidy()):
                self._log(f"removed {size(freed)} of footage copies from paired devices (old, or the disk needs the room)")
        except OSError as e:  # the next time tries again
            self._log(f"footage copies: {type(e).__name__}: {e.strerror or e}")

    def _run(self) -> None:
        while not self._end.wait(TIDY_EVERY_S):
            self.once()
