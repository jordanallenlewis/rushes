"""What reached this server, when the page that sent it never heard the answer (#1148).

A page gives what it sends a name of its own: a save, a message, the recording a half-sent file belongs to. When the
answer is lost, the page asks by that name instead of guessing. Kept short. The names of saves are on disk as well
(``_rushes/saves.json``): a page may be opened again days later, after a restart.

Invariants:
- A message with a name is taken in once, however often it is sent. Test: tests/test_serve_arrivals.py::test_a_message_goes_in_once
- Of two choices a page made, the older never replaces the newer, however late it comes in. Test: tests/test_serve_arrivals.py::test_an_older_choice_never_wins
- Bytes of two recordings never end up in one file. Test: tests/test_serve_arrivals.py::test_two_recordings_of_one_name_never_mix
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from ..cache import atomic_write

NAME = re.compile(r"[\w.-]{1,64}")
SAVES_FILE = "saves.json"
KEPT = 100  # names of saves and messages, per take
SENDING_S = 5.0  # a recording that got bytes within this time is still being sent


def named(value: str | None) -> str | None:
    """The name a page sent, or None: one that is no name counts as none."""
    return value if value and NAME.fullmatch(value) else None


def _read(path: Path) -> Iterator[str]:
    with contextlib.suppress(OSError, ValueError, AttributeError, TypeError, RecursionError):
        if path.is_file() and not path.is_symlink() and not path.parent.is_symlink() and path.stat().st_size < 1 << 16:
            yield from [n for n in json.loads(path.read_text(encoding="utf-8")).get("saves") if isinstance(n, str) and named(n)]


class Arrivals:
    def __init__(self) -> None:
        self._names: dict[tuple[str, str], list[str]] = {}
        self._owner: dict[tuple[str, str], tuple[str, float]] = {}
        self._newest: dict[str, int] = {}
        self._choosing = threading.Lock()
        self._lock = threading.Lock()

    def in_order(self, page: str | None, n: str | None, choose: Callable[[], Any]) -> bool:
        """Do what a page chose, unless it chose something newer that is here already: then False and nothing is done."""
        with self._choosing:
            at = int(n) if n and n.isascii() and n.isdigit() and len(n) < 16 else None
            if page is None or at is None:
                choose()
                return True
            if at < self._newest.get(page, -1):
                return False
            choose()
            self._newest.pop(page, None)
            self._newest[page] = at
            for old in list(self._newest)[:-KEPT]:
                del self._newest[old]
            return True

    def saved(self, take: Path, name: str | None) -> None:
        """A save arrived: its name is kept beside the project's runs, where there is a place for it."""
        if name is None or not self.begin("save", str(take), name):
            return
        folder = take / "_rushes"
        with contextlib.suppress(OSError):
            if folder.is_dir() and not folder.is_symlink():
                with atomic_write(folder / SAVES_FILE) as tmp:
                    tmp.write_text(json.dumps({"saves": self.recent("save", str(take))}), encoding="utf-8")

    def saves(self, take: Path) -> list[str]:
        """The names of the last saves, oldest first, also those from before a restart."""
        if not (rows := self.recent("save", str(take))):
            for name in _read(take / "_rushes" / SAVES_FILE):
                self.begin("save", str(take), name)
            rows = self.recent("save", str(take))
        return rows

    def begin(self, kind: str, take: str, name: str | None) -> bool:
        """Note that ``name`` came in; False when it did before."""
        if name is None:
            return True
        with self._lock:
            rows = self._names.setdefault((kind, take), [])
            if name in rows:
                return False
            rows.append(name)
            del rows[:-KEPT]
            return True

    def forget(self, kind: str, take: str, name: str | None) -> None:
        """It did not work: the same may be sent again."""
        with self._lock:
            rows = self._names.get((kind, take), [])
            if name in rows:
                rows.remove(name)

    def recent(self, kind: str, take: str) -> list[str]:
        """The names that came in, oldest first."""
        with self._lock:
            return list(self._names.get((kind, take), []))

    def other(self, take: str, file: str, of: str | None) -> bool:
        """Whether the part of ``file`` that is here belongs to another recording than ``of``."""
        had = self._owner.get((take, file))
        return bool(of and had and had[0] != of)

    def busy(self, take: str, file: str, of: str | None) -> bool:
        """Whether another recording under that name got bytes a moment ago."""
        return self.other(take, file, of) and time.monotonic() - self._owner[(take, file)][1] < SENDING_S

    def belongs(self, take: str, file: str, of: str | None) -> None:
        if of:
            self._owner[(take, file)] = (of, time.monotonic())

    def done(self, take: str, file: str) -> None:
        self._owner.pop((take, file), None)
