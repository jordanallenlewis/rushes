"""What reached this server, when the page that sent it never heard the answer (#1148).

A page gives what it sends a name of its own: a save, a message, the recording a half-sent file belongs to. When the
answer is lost, the page asks by that name instead of guessing. Kept in memory and short: after a restart nobody is told
anything, and the page goes by what it finds.

Invariants:
- A message with a name is taken in once, however often it is sent. Test: tests/test_serve_arrivals.py::test_a_message_goes_in_once
- Bytes of two recordings never end up in one file. Test: tests/test_serve_arrivals.py::test_two_recordings_of_one_name_never_mix
"""

from __future__ import annotations

import re
import threading
import time

NAME = re.compile(r"[\w.-]{1,64}")
KEPT = 100  # names of saves and messages, per take
SENDING_S = 5.0  # a recording that got bytes within this time is still being sent


def named(value: str | None) -> str | None:
    """The name a page sent, or None: one that is no name counts as none."""
    return value if value and NAME.fullmatch(value) else None


class Arrivals:
    def __init__(self) -> None:
        self._names: dict[tuple[str, str], list[str]] = {}
        self._owner: dict[tuple[str, str], tuple[str, float]] = {}
        self._lock = threading.Lock()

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
