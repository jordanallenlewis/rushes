"""The projects their owner keeps off the device mesh (**Keep off your device mesh**, ``rushes worker projects --keep``).

Such a project does not exist for a paired device (`rushes.serve.mesh_holder`), and its edits use no other device either:
``hardware.remote`` reads ``off`` for it, whatever the profile says (`rushes.pipeline.Ctx.p`), and the client of the other
devices refuses to send anything of it (`rushes.engines.remote.RemoteEngine`), also for a run that had begun.

The mark is a file in the project, which goes along when its folder gets another name or place, and the folder in
``projects.json`` beside the pairs, for a project whose ``_rushes`` was deleted. Either is enough. Whoever sees the mark in
a folder that is not in the list adds it.

Invariants:
- An edit of a kept project sends no footage and no job to another device. Test: tests/test_lan_workers.py::test_a_run_of_a_kept_project_sends_nothing
- The mark counts at once, for a run that goes on too. Test: tests/test_stays_here.py::test_a_mark_during_a_run_stops_the_sending
- A kept project stays kept under another name without its ``_rushes``. Test: tests/test_stays_here.py::test_renamed_and_then_cleaned
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Iterable
from pathlib import Path

from . import lan

MARK = Path("_rushes", ".kept-here")
WHY = "this project is kept off your device mesh"


def folder() -> Path:
    """``worker/`` next to the settings, where the pairs are (`rushes.worker.share_folder`)."""
    from . import settings  # noqa: PLC0415

    return settings.path().with_name("worker")


class Kept:
    def __init__(self, folder: Path):
        self.file = folder / "projects.json"

    def all(self) -> set[str]:
        rows = lan.read_doc(self.file).get("kept")
        return {r for r in rows if isinstance(r, str)} if isinstance(rows, list) else set()

    def has(self, take: Path, folders: set[str] | None = None) -> bool:
        key, listed = str(take.resolve()), self.all() if folders is None else folders
        if not os.path.lexists(take / MARK):
            return key in listed
        if key not in listed:  # it was renamed or moved: from now on it is known by this name, too
            with contextlib.suppress(OSError):
                self._list({key}, set())
        return True

    def set(self, take: Path, kept: bool) -> None:
        key, mark = str(take.resolve()), take / MARK
        if kept and take.is_dir():
            with contextlib.suppress(OSError):  # a disk that is only for reading: the list holds it
                mark.parent.mkdir(exist_ok=True)
                mark.touch()
        elif not kept:
            mark.unlink(missing_ok=True)
        self._list({key} if kept else set(), set() if kept else {key})

    def _list(self, add: set[str], drop: set[str]) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with lan.locked(self.file):
            now = self.all()
            new = (now | add) - drop
            if new != now:
                lan._write_private(self.file, json.dumps({"kept": sorted(new)}, indent=2).encode())  # noqa: SLF001


def holds(paths: Iterable[Path | str | None]) -> bool:
    """One of ``paths`` is a kept project or lies in one. When the list cannot be read now, the answer is yes: footage that
    was not sent can be sent later."""
    kept = Kept(folder())
    try:
        listed = kept.all()
    except OSError:
        return True
    looked: set[Path] = set()
    for p in filter(None, paths):
        for start in {Path(os.path.abspath(p)), Path(os.path.realpath(p))}:
            for d in (start, *start.parents):
                if d not in looked:
                    looked.add(d)
                    if kept.has(d, listed):
                        return True
    return False
