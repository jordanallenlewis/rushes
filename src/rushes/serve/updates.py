"""The studio's page about versions, the room left for a project, and what goes on now: ``/api/updates``,
``/api/takes/{take}/room`` and ``/api/going``.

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

from .. import newest
from ..contract import RushesError
from .going import Going
from .runs import LIVE, Runs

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
    runs: Runs,
) -> list[Route]:
    def live_edits() -> set[tuple[str, str]]:
        return {(r.take, r.profile) for r in runs.list() if r.state in LIVE}

    async def answer(request: Request, state: dict[str, Any]) -> Response:
        here = is_here(request)
        if here:
            state = newest.for_edits(state, await anyio.to_thread.run_sync(newest.pending_edits, runs.cwd, live_edits()))
        return ok("serve updates", state | {"page": page_script(ui_dir), "here": here})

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
        return await answer(request, await anyio.to_thread.run_sync(newest.state))

    @handle("serve updates check")
    async def check_ep(request: Request) -> Response:
        owner(request)
        sent = await body(request)
        if set(sent) - {"auto"} or not isinstance(sent.get("auto", False), bool):
            raise RushesError("usage", "unknown field", fix='send {} or {"auto": true}')
        return await answer(request, await anyio.to_thread.run_sync(newest.check, sent.get("auto", False)))

    @handle("serve room")
    async def room_ep(request: Request) -> Response:
        folder = take_dir(request.path_params["take"])
        free = (await anyio.to_thread.run_sync(shutil.disk_usage, folder)).free
        return ok("serve room", {"free": free, "low": free < LOW_ROOM})

    @handle("serve going")
    async def going_ep(request: Request) -> Response:
        update = request.query_params.get("update") == "1"
        if update or request.method == "POST":
            owner(request)
        ask = going.view
        if request.method == "POST":
            sent = await body(request)
            if set(sent) != {"closed"} or not isinstance(sent["closed"], bool):
                raise RushesError("usage", "say whether to take new work", fix='send {"closed": true} or {"closed": false}')
            ask = going.close if sent["closed"] else going.open
        state = await anyio.to_thread.run_sync(ask)
        if update:
            # Look *after* closing admission. A run can hand over to a review stop during the release check.
            # Quitting or switching folders leaves a review intact, so only an update asks about these.
            live = live_edits()
            edits = await anyio.to_thread.run_sync(newest.pending_edits, runs.cwd, live)
            state["edits"] = edits
            if edits:
                work = state["work"]
                if row := next((w for w in work if w["kind"] == "edit"), None):
                    row["count"] += sum((e["take"], e["profile"]) not in live for e in edits)
                else:
                    work.insert(0, {"kind": "edit", "count": len(edits)})
                state["busy"] = True
        return ok("serve going", state)

    return [
        Route("/api/going", going_ep, methods=["GET", "POST"]),
        Route("/api/updates", updates_ep, methods=["GET", "POST"]),
        Route("/api/updates/check", check_ep, methods=["POST"]),
        Route("/api/takes/{take}/room", room_ep),
    ]
