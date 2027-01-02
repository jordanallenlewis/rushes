"""The studio's page about versions, the room left for a project, and what goes on now: ``/api/updates``,
``/api/takes/{take}/room`` and ``/api/going``.

The app keeps its own installer. Catalogue changes run through the supervised Setup job."""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anyio
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from .. import newest, update_catalogue, updates, util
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
        if (
            set(sent) - {"auto", "opening"}
            or any(type(v) is not bool for v in sent.values())
            or (sent.get("opening") and not sent.get("auto"))
        ):
            raise RushesError("usage", "unknown field", fix='send {} or {"auto": true}')
        return answer(request, await anyio.to_thread.run_sync(newest.check, sent.get("auto", False), sent.get("opening", False)))

    @handle("serve updates catalogue")
    async def catalogue_ep(request: Request) -> Response:
        owner(request)
        allowed = not os.getenv("RUSHES_DESKTOP") or os.getenv("RUSHES_MANAGED") == "1"
        if request.method == "GET":
            return ok("serve updates catalogue", (await anyio.to_thread.run_sync(updates.state)) | {"owner": allowed})
        if not allowed:
            raise refuse(403, "usage", "Only the owner can change this installation.", "Use the computer that runs Rushes.")
        data = await body(request)
        if request.url.path.endswith("/check"):
            if set(data) - {"auto", "offline", "metered"} or any(type(v) is not bool for v in data.values()):
                raise RushesError("usage", "Unknown check settings.")
            if not newest.testing() and (not data.get("auto") or not any(ask() for _, ask in going.sources)):
                await anyio.to_thread.run_sync(lambda: update_catalogue.check(**data))
            return ok("serve updates catalogue", await anyio.to_thread.run_sync(updates.state))
        action, eid = data.get("action"), data.get("id")
        install = action in ("update", "undo")
        if (
            set(data) - ({"action", "id", "revision", "offline"} if install else {"action", "id"})
            or not isinstance(eid, str)
            or action not in ("update", "undo", "keep", "later", "resume")
            or (install and (type(data.get("offline", False)) is not bool or not isinstance(data.get("revision"), str)))
        ):
            raise RushesError("usage", "Choose a listed update.")
        if action in ("keep", "later", "resume"):
            return ok("serve updates catalogue", await anyio.to_thread.run_sync(updates.preference, eid, action))
        if any(r.state in LIVE and r.take == "setup" for r in runs.list()):
            raise RushesError("locked", "Wait for the current installation to finish before updating.")
        revision = data["revision"]
        expected = await anyio.to_thread.run_sync(updates.confirm, eid, action == "undo", revision)
        argv = ["updates", action, eid, "--expected", expected, "--revision", revision]
        if data.get("offline"):
            argv.append("--offline")
        argv.append("--yes")
        run = await anyio.to_thread.run_sync(runs.start, "setup", "tools", util.user_data_dir() / "install", argv, False)
        return ok("serve updates catalogue", run.view(), 202)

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
        Route("/api/updates/catalogue", catalogue_ep, methods=["GET", "POST"]),
        Route("/api/updates/catalogue/check", catalogue_ep, methods=["POST"]),
        Route("/api/takes/{take}/room", room_ep),
    ]
