"""What stopping this engine would end now: one answer for everybody who may stop it (``GET /api/going``).

The desktop app asks before it updates, quits or changes the folder, and the studio's page offers "when this finishes" by
it. Whatever changes something is counted by itself: every request but GET counts while it is answered, so an endpoint of
tomorrow is in it too. What goes on after its request has ended (an edit, a storyboard, a download, a job of a paired
device) is asked of the one that keeps it.

``Going.close`` refuses new work from that moment and only then looks, so nothing can begin between the last look and the
end. The app closes it right before it stops the engine. It opens again when told, or by itself after ``CLOSED_S``."""

from __future__ import annotations

import contextlib
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from typing import Any

CLOSED_S = 60.0
# files are sent one by one: with the next one on its way, nothing is in between
UPLOAD_AFTER_S = 5.0
# asking and looking: nothing is lost when one of these is cut off, and they work while the engine is closed
FREE = frozenset({"/api/going", "/api/updates", "/api/updates/check", "/api/studio/shown", "/api/workers/search"})
RESTARTS = "Rushes restarts in a moment to update."
KINDS = ("edit", "storyboard", "upload", "feedback", "download", "device", "other")
_UPLOAD = re.compile(r"/api/takes/[^/]+/upload/")
_FEEDBACK = re.compile(r"/api/takes/[^/]+/(feedback|thread)(/|$)")


def kind_of(path: str) -> str:
    return "upload" if _UPLOAD.match(path) else "feedback" if _FEEDBACK.match(path) else "other"


class Going:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: Counter[str] = Counter()
        self._uploaded = float("-inf")
        self._closed_until = float("-inf")
        self._switching = False
        #: name of a kind -> how many go on now, outside a request
        self.sources: list[tuple[str, Callable[[], int]]] = []

    @property
    def closed(self) -> bool:
        return self._switching or time.monotonic() < self._closed_until

    def activate_if_idle(self, publish: Callable[[], None]) -> bool:
        """Only publish a checked runtime between edits. Gate both local and paired starts
        during the final check and marker write. Never clear a concurrent updater's close."""
        with self._lock:
            if self.closed or any(self._requests.values()):
                return False
            self._switching = True
        try:
            if any(ask() for kind, ask in self.sources if kind != "download"):
                return False
            publish()
            return True
        finally:
            with self._lock:
                self._switching = False

    def enter(self, kind: str) -> bool:
        """Count a request in, or say that nothing new is taken now."""
        with self._lock:
            if self.closed:
                return False
            self._requests[kind] += 1
            return True

    def leave(self, kind: str) -> None:
        with self._lock:
            self._requests[kind] -= 1
            if kind == "upload":
                self._uploaded = time.monotonic()

    @contextlib.contextmanager
    def taking(self, method: str, path: str) -> Iterator[bool]:
        """Around the answer to a request for the studio's address ``path`` (``/api/...``), whoever hands it to a handler:
        `Gate` for the studio's own, and what answers a paired device past it. False: refuse it (503, ``locked``, `RESTARTS`),
        the engine is about to stop. From any thread."""
        if method in ("GET", "HEAD", "OPTIONS") or path in FREE:
            yield True
            return
        kind = kind_of(path)
        if not self.enter(kind):
            yield False
            return
        try:
            yield True
        finally:
            self.leave(kind)

    def view(self) -> dict[str, Any]:
        # requests first: one that ends after this look has handed its edit or download on by then
        with self._lock:
            count = Counter({k: n for k, n in self._requests.items() if n > 0})
            if not count["upload"] and time.monotonic() - self._uploaded < UPLOAD_AFTER_S:
                count["upload"] = 1
            closed = self.closed
        for kind, ask in self.sources:
            count[kind] += ask()
        work = [{"kind": k, "count": count[k]} for k in KINDS if count[k] > 0]
        return {"busy": bool(work), "closed": closed, "work": work}

    def close(self) -> dict[str, Any]:
        with self._lock:
            self._closed_until = time.monotonic() + CLOSED_S
        return self.view()

    def open(self) -> dict[str, Any]:
        with self._lock:
            self._closed_until = float("-inf")
        return self.view()


class Gate:
    """Counts the requests that change something, and refuses them while the engine is closed. Inside the guard, so only
    requests with the token get here."""

    def __init__(self, app: Any, going: Going, refuse: Callable[[], Any]):
        self.app, self.going, self.refuse = app, going, refuse

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        with self.going.taking(scope["method"], scope["path"]) as taken:
            await (self.app if taken else self.refuse())(scope, receive, send)
