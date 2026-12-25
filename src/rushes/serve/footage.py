"""Finding footage over HTTP (#1100): the words, the results, and a file on its way into the project.

The page asks this server and this server asks the libraries, only when the person presses a button. A file may take
minutes, so it comes in a thread of its own and the page looks how far it is.

Invariants:
- Opening the panel asks no library. Test: tests/test_serve_footage.py::test_opening_the_panel_asks_nobody
- A file that is stopped leaves nothing. Test: tests/test_serve_footage.py::test_a_stopped_file_leaves_nothing
- "Stopped" is said once nothing is left, not before. Test: tests/test_serve_footage.py::test_stopped_is_said_when_nothing_is_left
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import projects
from ..contract import RushesError
from ..footage import find as F
from ..util import log

ENDS_S = 5.0  # a server that closes waits this long for the files on their way to be taken away again


@dataclass
class Coming:
    """One file on its way."""

    id: str
    part: str
    got: int = 0
    total: int = 0
    done: dict[str, Any] | None = None
    error: str = ""
    stop: threading.Event = field(default_factory=threading.Event)
    over: threading.Event = field(default_factory=threading.Event)  # its thread has ended and tidied up

    def view(self) -> dict[str, Any]:
        """``state``: coming, stopping (asked to, not there yet), then done, stopped or failed."""
        if not self.over.is_set():
            state = "stopping" if self.stop.is_set() else "coming"
        else:
            state = "done" if self.done else "stopped" if self.stop.is_set() else "failed"
        return {
            "id": self.id, "part": self.part, "state": state, "got": self.got, "total": self.total, "error": self.error,
            "file": self.done,
        }  # fmt: skip

    def tell(self, got: int, total: int) -> None:
        self.got, self.total = got, total


def _load(prof: str, dirs: list[str]) -> Any:
    from ..profiles import ProfileError, load  # noqa: PLC0415

    try:
        return load(prof, dirs)
    except ProfileError as e:
        raise RushesError("profile_invalid", str(e), fix="repair the style, then try again") from None


class Finder:
    def __init__(self) -> None:
        self._coming: dict[tuple[str, str], Coming] = {}  # one per project: the page shows one at a time
        self._lock = threading.Lock()

    def view(self, take: Path, run: Path, prof: str, dirs: list[str], part: str) -> dict[str, Any]:
        about = F.words_for(take, run, _load(prof, dirs), part) if part else None
        now = self._coming.get((str(take), prof))
        return {
            "private": projects.is_private(run, take), "asked": F.asked(), "words": about["words"] if about else "",
            "seconds": about["seconds"] if about else None, "coming": now.view() if now else None,
        }  # fmt: skip

    def find(self, take: Path, run: Path, prof: str, dirs: list[str], body: dict) -> dict[str, Any]:
        words, kind = body.get("words"), body.get("kind", "video")
        if not isinstance(words, str) or not isinstance(kind, str):
            raise RushesError("usage", "There are no words to search with.", fix="type one to three words")
        return F.find(take, run, _load(prof, dirs), words, kind)

    def get(self, take: Path, run: Path, prof: str, dirs: list[str], body: dict) -> dict[str, Any]:
        """Start to bring a result in (pressed twice: the same one), or stop it."""
        spot = (str(take), prof)
        key, part, words = str(body.get("id") or ""), str(body.get("part") or ""), str(body.get("words") or "")[: F.WORDS_CHARS]
        with self._lock:
            old = self._coming.get(spot)
            going = old is not None and not old.over.is_set()
            if body.get("stop") is True:
                if old is not None and going:
                    old.stop.set()
                return {"coming": old.view() if old else None}
            if old is not None and going:
                if old.stop.is_set():
                    raise RushesError("locked", "The last file is still being stopped.", fix="try again in a moment")
                if (old.id, old.part) == (key, part):
                    return {"coming": old.view()}
                raise RushesError("locked", "Another file is on its way.", fix="wait for it, or stop it")
            profile = _load(prof, dirs)
            F.kept(take, key)
            F.words_for(take, run, profile, part)
            new = self._coming[spot] = Coming(key, part)
        threading.Thread(target=self._bring, args=(new, take, run, profile, words), daemon=True).start()
        return {"coming": new.view()}

    @staticmethod
    def _bring(one: Coming, take: Path, run: Path, prof: Any, words: str) -> None:
        try:
            one.done = F.get(take, run, prof, one.id, one.part, words, tell=one.tell, stop=one.stop.is_set)
        except RushesError as e:
            one.error = e.message
        except Exception as e:  # noqa: BLE001 - the page says so; the thread must not end without a word
            log(f"footage: {type(e).__name__}: {e}")
            one.error = "This file could not be brought in."
        finally:
            one.over.set()

    def shutdown(self) -> None:
        end = time.monotonic() + ENDS_S
        there = list(self._coming.values())
        for one in there:
            one.stop.set()
        for one in there:
            one.over.wait(max(0.0, end - time.monotonic()))
