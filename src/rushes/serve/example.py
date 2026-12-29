"""The studio's example interview. Only opening it can fetch media or make a project."""

from __future__ import annotations

import filecmp
import threading
from pathlib import Path

from .. import examples
from ..cache import file_lock
from ..contract import RushesError
from ..util import user_cache_dir
from . import home, start

SLUG = "example-interview"
NAME = "Example interview"


class _Stopped(Exception):
    pass


class Interview:
    """One transfer per studio. A stopped transfer never opens the bundled project either."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._progress = (0, 0)

    def progress(self) -> dict:
        done, total = self._progress
        return {"done": done, "total": total}

    def cancel(self) -> None:
        self._stop.set()

    def open(self, root: Path) -> dict | None:
        """None asks the caller for the bundled sample. A project error is reported as such."""
        with self._lock:
            self._stop.clear()
            self._progress = (0, 0)

            def check() -> None:
                if self._stop.is_set():
                    raise _Stopped

            def report(name: str, done: int, total: int) -> None:
                check()
                self._progress = (done, total)

            try:
                # Another studio using this cache may already be fetching the same file.
                with file_lock(user_cache_dir() / "locks" / f"{SLUG}.lock", check):
                    check()
                    clip = examples.fetch(SLUG, report, retry=False)
                    check()
            except _Stopped:
                return {"cancelled": True}
            except (RushesError, OSError):
                return {"cancelled": True} if self._stop.is_set() else None
            return _project(root, clip)


def _project(root: Path, clip: Path) -> dict:
    """Reopen the example without replacing edits. An unrelated folder with that name stays untouched."""
    for path in root.glob(f"{NAME}*"):
        if path.name != NAME and not path.name.removeprefix(f"{NAME} ").isdecimal():
            continue
        if path.is_symlink() or not path.is_dir():
            continue
        with home.Folder(root, path.name) as folder:
            if folder.regular("MANIFEST.md") and folder.regular(clip.name) and filecmp.cmp(path / clip.name, clip, shallow=False):
                return {"take": path.name, "path": str(path), "created": False}
    project = start.create(root, f"{NAME}.mp4")
    with home.Folder(root, project["take"]) as folder:
        home.copy_new(folder, clip, clip.name)
        home.copy_new(folder, examples.EXAMPLES_DIR / SLUG / "MANIFEST.md", "MANIFEST.md")
    return project
