"""The studio's page about versions, the room left for a project, and what goes on now: ``/api/updates``,
``/api/updates/edits`` (what an update would make again), ``/api/takes/{take}/room`` and ``/api/going``.

Nothing here installs anything. The desktop app updates itself and hears only its own window; any other installation is
updated by hand (``rushes.newest``)."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anyio
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from .. import newest, open_edit
from ..contract import RushesError
from .going import Going

LOW_ROOM = 5 << 30  # with less than this free, a project's working files and videos may not fit


def page_script(ui_dir: Path | None) -> str | None:
    """The name of the studio's own script, which holds a hash of its content: a page that runs another one is from
    before an update."""
    if ui_dir is None:
        return None
    try:
        page = (ui_dir / "index.html").read_text(encoding="utf-8")
    except OSError:
        return None
    found = re.search(r'<script[^>]*\ssrc="[^"]*assets/([\w.-]+\.js)"', page)
    return found[1] if found else None


def routes(
    handle: Callable,
    body: Callable,
    ok: Callable[..., Response],
    is_here: Callable[[Request], bool],
    refuse: Callable[..., Exception],
    take_dir: Callable[[str], Path],
    ui_dir: Path | None,
    going: Going,
    root: Path,
) -> list[Route]:
    def waits() -> int:
        """How many edits the update waits for ("Update after this edit"). The person finishes them, so nothing here ends
        it but that."""
        wait = newest.waiting()
        return len(open_edit.before_update(root, wait["steps"])["edits"]) if wait else 0

    going.sources.append(("person", waits))

    def answer(request: Request, state: dict[str, Any]) -> Response:
        return ok("serve updates", state | {"page": page_script(ui_dir), "here": is_here(request)})

    def owner(request: Request) -> None:
        if not is_here(request):
            raise refuse(403, "usage", "Only the person at that device can do this.", "Open Settings, Updates there.")

    @handle("serve updates")
    async def updates_ep(request: Request) -> Response:
        if request.method == "POST":
            owner(request)
            sent = await body(request)
            if set(sent) != {"auto"} or not isinstance(sent["auto"], bool):
                raise RushesError("usage", "say whether to look automatically", fix='send {"auto": true} or {"auto": false}')
            await anyio.to_thread.run_sync(newest.set_auto, sent["auto"])
        return answer(request, await anyio.to_thread.run_sync(newest.state))

    @handle("serve updates check")
    async def check_ep(request: Request) -> Response:
        owner(request)
        sent = await body(request)
        if set(sent) - {"auto"} or not isinstance(sent.get("auto", False), bool):
            raise RushesError("usage", "unknown field", fix='send {} or {"auto": true}')
        return answer(request, await anyio.to_thread.run_sync(newest.check, sent.get("auto", False)))

    @handle("serve updates edits")
    async def edits_ep(request: Request) -> Response:
        """The edits in work that would lose finished steps to an update. ``steps``: those of the new version, as the
        app's release list has them; without it those of the newest release the engine knows. ``wait``: whether the update
        waits until these edits are finished (``person`` in ``/api/going``)."""
        owner(request)
        sent = await body(request)
        if set(sent) - {"steps", "wait"} or not isinstance(sent.get("wait", False), bool):
            raise RushesError("usage", "unknown field", fix='send {"steps": {...}, "wait": true}, both optional')
        theirs = open_edit.known_steps(sent["steps"]) if "steps" in sent else await anyio.to_thread.run_sync(newest.steps)
        if "wait" in sent:  # an answer without an error means that it is on disk
            try:
                await anyio.to_thread.run_sync(newest.wait_for_edits, theirs, sent["wait"])
            except OSError as e:
                raise refuse(500, "internal", f"Rushes could not note that: {e}", "Free some space, then try again.") from e
        got = await anyio.to_thread.run_sync(open_edit.before_update, root, theirs)
        return ok("serve updates edits", got | {"waits": await anyio.to_thread.run_sync(newest.waiting) is not None})

    @handle("serve room")
    async def room_ep(request: Request) -> Response:
        folder = take_dir(request.path_params["take"])
        free = (await anyio.to_thread.run_sync(shutil.disk_usage, folder)).free
        return ok("serve room", {"free": free, "low": free < LOW_ROOM})

    @handle("serve going")
    async def going_ep(request: Request) -> Response:
        if request.method == "GET":
            return ok("serve going", await anyio.to_thread.run_sync(going.view))
        owner(request)
        sent = await body(request)
        if set(sent) != {"closed"} or not isinstance(sent["closed"], bool):
            raise RushesError("usage", "say whether to take new work", fix='send {"closed": true} or {"closed": false}')
        return ok("serve going", await anyio.to_thread.run_sync(going.close if sent["closed"] else going.open))

    return [
        Route("/api/going", going_ep, methods=["GET", "POST"]),
        Route("/api/updates", updates_ep, methods=["GET", "POST"]),
        Route("/api/updates/check", check_ep, methods=["POST"]),
        Route("/api/updates/edits", edits_ep, methods=["POST"]),
        Route("/api/takes/{take}/room", room_ep),
    ]
