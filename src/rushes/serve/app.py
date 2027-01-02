"""The ``rushes serve`` application (Starlette): routes, the guard middleware and the events WebSocket.

Every endpoint that mirrors a CLI command builds that command's argv and answers with ``cli.call``: the envelope
``rushes <cmd> --json`` prints. docs/reference/serve-api.yaml is the spec; docs/reference/serve.md the guide.
"""

from __future__ import annotations

import contextlib
import filecmp
import functools
import ipaddress
import itertools
import json
import math
import mimetypes
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlencode

import anyio
from starlette.applications import Starlette
from starlette.requests import ClientDisconnect, Request
from starlette.responses import HTMLResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from .. import first_setup, firstaid, languages, projects, speech_model
from .. import hidden as hidden_mod
from ..bigtype import draw as type_draw
from ..cache import LINKED, leads_out, remove_links_out
from ..contract import RushesError, envelope
from ..footage import find as footage_find
from ..profiles import ProfileError, ProfileNotFound, checked_name, name_problem
from ..setkeys import is_safe_set_key
from ..util import jload, log, open_shared
from . import asked as asked_mod
from . import example as example_mod
from . import footage as footage_mod
from . import guard, home, spec
from . import history as history_mod
from . import live_plan as live_mod
from . import look as look_mod
from . import media as media_mod
from . import pickup as pickup_mod
from . import start as start_mod
from . import storyboard as story_mod
from .going import RESTARTS, Gate, Going
from .guard import Refused, check_host, check_origin, confine, cookie_name, safe_name, token_ok
from .runs import Runs
from .tokens import TokenReader

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".mts"}
AUDIO_EXT = {".wav", ".flac", ".m4a", ".mp3", ".aac", ".ogg", ".opus"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
# out/ files served as text/plain (never as a page); anything else that is not media is application/octet-stream
TEXT_EXT = {
    ".txt",
    ".srt",
    ".vtt",
    ".ass",
    ".ssa",
    ".md",
    ".csv",
    ".tsv",
    ".edl",
    ".log",
    ".xml",
    ".fcpxml",
    ".otio",
    ".yaml",
    ".yml",
    ".toml",
}
MEDIA_EXT = VIDEO_EXT | {".jpg", ".jpeg", ".png", ".webp", ".gif", ".wav", ".m4a", ".mp3"}
# What the studio's own page and media are sent as. Python reads these from the system, and on Windows any program can
# leave a wrong one in the registry: a script sent as text/plain is refused by the browser and the window stays black.
WEB_TYPES = {
    ".html": "text/html",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".json": "application/json",
    ".webmanifest": "application/manifest+json",
    ".wasm": "application/wasm",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".woff2": "font/woff2",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mp3": "audio/mpeg",
}
# a take's own files as the source routes serve them (by extension; mimetypes has no or odd types for some)
SOURCE_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".avi": "video/x-msvideo",
    ".mts": "video/mp2t",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
}
STATUS = {"usage": 400, "bad_input": 400, "profile_invalid": 400, "locked": 409, "gate_failed": 409, "missing_tool": 503}
DEFAULT_PROFILE = "talking-head"
FOLLOW_POLL_S = 0.15
HEAVY_JOBS = 2
TRASH_EVERY_S = 3600.0  # how often serve empties trashed projects past their undo window
WS_PER_TAKE = 8  # event sockets per take and profile
WS_TOTAL = 32  # event sockets in all
WS_MAX_LINE = 1 << 20  # a partial events line longer than this is dropped (a broken writer must not grow memory)
UPLOAD_RESERVE = 1 << 30  # an upload must leave this much free on the take's disk (507 otherwise)
UPLOADS = 2  # uploads at once per server (429 past that)
SAMPLE_TAKE = spec.SAMPLE_TAKE  # POST /api/takes/example copies the bundled sample take to <root>/sample-take
RESERVED_TAKES = {"profiles", "example"}  # <root>/profiles holds root profiles; "example" is the sample route
# The page URL carries ?t=<token>: never leak it in a Referer; no MIME sniffing; no framing by other sites.
# The UI's policy (ui/index.html carries the same one as a meta tag; tests/test_serve_csp.py keeps them equal), plus
# frame-ancestors, which only a header can set. Event sockets are same-origin, so connect-src 'self' covers ws:.
CSP = (
    "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
    "style-src 'self' 'unsafe-inline'; font-src 'self'; script-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)
SECURITY_HEADERS = (
    (b"referrer-policy", b"no-referrer"),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", CSP.encode()),
)


def select_status_profile(take: str, take_dir: Path, runs: Runs, requested: str | None) -> str:
    """Requested profile, else the newest live run, newest safe run folder, or the default profile."""
    if requested:
        return requested
    if live := runs.live_for_take(take):
        return live.profile
    try:
        rr = confine(take_dir, "_rushes")
    except Refused:
        rr = None
    candidates: list[tuple[int, str]] = []
    if rr is not None and rr.is_dir():
        for entry in rr.iterdir():
            try:
                run = confine(rr, entry.name) if name_problem(entry.name) is None else None
                if run is not None and run.is_dir():
                    candidates.append((run.stat().st_mtime_ns, entry.name))
            except (OSError, Refused):
                continue
    held = [candidate for candidate in candidates if runs.lock_held(candidate[1], take)]
    return max(held or candidates)[1] if candidates else DEFAULT_PROFILE


@dataclass
class Config:
    root: Path
    token: str
    hosts: frozenset[str]
    token_file: Path | None = None
    port: int = 0
    ui_dir: Path | None = None
    profile_paths: tuple[str, ...] = ()
    runs: Runs | None = field(default=None)
    upload_max: int = 64 * 1024**3  # bytes per uploaded file (413 past it)
    share_host: str | None = None  # sharing listens here (None: this device's LAN address)
    share_port: int = 8792  # rushes.lan.SHARE_PORT
    share_again: bool = False  # switch sharing on again when the owner left it on (`rushes serve` and the app)
    once: list[str] = field(default_factory=list)  # a code that opens the studio one time (`rushes serve --open`)
    account: bool = True  # the account of shared styles may be used from this computer (False: `--no-account`)
    supervised: bool = False  # the desktop app waits for the first drawn studio before warming up


def _desktop_help(value: Any, key: str = "") -> Any:
    """Stages also send terminal instructions through errors and run events. Leave project content alone."""
    if isinstance(value, dict):
        return {k: _desktop_help(v, k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_desktop_help(v, key) for v in value]
    if (
        isinstance(value, str)
        and key in {"message", "fix", "warnings", "warning", "error", "why", "reason", "detail", "install", "hint", "log"}
        and "pip install" in value
    ):
        return "This feature needs extra software that is unavailable in the desktop app."
    return value


def _json(env: dict, status: int | None = None) -> Response:
    if status is None:
        status = 200 if env["ok"] else STATUS.get((env.get("error") or {}).get("kind"), 500)
    body = json.dumps(env, default=str)
    if os.getenv("RUSHES_DESKTOP") and "pip install" in body:
        body = json.dumps(_desktop_help(env), default=str)
    return Response(body, status_code=status, media_type="application/json")


def _err(command: str, kind: str, message: str, fix: str, status: int | None = None) -> Response:
    # ``not_found`` is an HTTP API classification, not a CLI error kind/exit status.
    error = RushesError("usage" if kind == "not_found" else kind, message, fix=fix)
    error.envelope_kind = kind
    return _json(envelope(command, False, {}, error), status)


def _ok(command: str, data: object, status: int = 200) -> Response:
    return _json(envelope(command, True, data), status)  # type: ignore[arg-type]


class _Answer(Exception):
    """An error envelope with an HTTP status of its own (411, 413, 429, 507, a 400 / 409 from a write)."""

    def __init__(self, status: int, kind: str, message: str, fix: str):
        self.status, self.kind, self.message, self.fix = status, kind, message, fix


class _NotFound(Exception):
    """404. ``what`` names the missing thing (``not found: take x``); ``plain`` messages are whole sentences already
    (a media file's "no master yet") and go out as they are."""

    def __init__(self, what: str, fix: str = "list takes with GET /api/takes", plain: bool = False, kind: str = "usage"):
        self.what, self.fix, self.plain, self.kind = what, fix, plain, kind


# ------------------------------------------------------------------------------------------------ guard middleware


class Guard:
    """Host (DNS rebinding), Origin and token on every HTTP request and WebSocket handshake, before any route."""

    def __init__(self, app, cfg: Config):  # noqa: ANN001
        self.app, self.cfg = app, cfg
        self.token_reader = TokenReader(cfg.token, cfg.token_file)

    async def __call__(self, scope, receive, send):  # noqa: ANN001
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        if not check_host(headers.get("host"), self.cfg.hosts):
            return await self._refuse(scope, receive, send, 421, "the Host header is not this server's address")
        origin = headers.get("origin")
        if not check_origin(origin, self.cfg.hosts):  # same origin only: no CORS for anyone
            return await self._refuse(scope, receive, send, 403, f"Origin {origin} is not allowed")
        given_q = (query.get("t") or [None])[0]
        code = (query.get("once") or [None])[0]
        if self.cfg.once and token_ok(code, self.cfg.once[0]):  # good for one page load
            self.cfg.once.clear()
            given_q = self.token_reader.current()
        auth = headers.get("authorization", "")
        given_h = auth[7:].strip() if auth.lower().startswith("bearer ") else None
        name = cookie_name(self.cfg.port)
        given_c = None
        if "cookie" in headers:
            c = SimpleCookie()
            try:
                c.load(headers["cookie"])
                given_c = c[name].value if name in c else None
            except Exception:  # noqa: BLE001 (a malformed cookie header is no token)
                given_c = None
        token = self.token_reader.current()
        if not any(token_ok(g, token) for g in (given_h, given_q, given_c)):
            return await self._refuse(scope, receive, send, 401, "missing or wrong session token")
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        method = scope["method"]
        empty = headers.get("content-length") in (None, "0") and "transfer-encoding" not in headers
        control = empty and "/api/runs/" in scope["path"] and scope["path"].rsplit("/", 1)[-1] in {"cancel", "pause", "resume"}
        if method == "POST" and not _is_json(headers.get("content-type")) and not control:
            return await self._refuse(scope, receive, send, 415, "a POST must have Content-Type: application/json")
        add = list(SECURITY_HEADERS)
        if token_ok(given_q, token) and not token_ok(given_c, token):
            add.append((b"set-cookie", f"{name}={token}; Path=/; HttpOnly; SameSite=Lax".encode()))
        if token_ok(given_q, token) and method == "GET" and _navigation(headers):
            # a page load with ?t=: set the cookie and send the browser to the same URL without the token, so it never
            # sits in the address bar, the history or a bookmark
            rest = urlencode(
                [
                    (k, v)
                    for k, v in parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
                    if k not in ("t", "once")
                ]
            )
            loc = scope.get("root_path", "") + scope["path"] + (f"?{rest}" if rest else "")
            resp = Response(status_code=303, headers={"location": loc, "cache-control": "no-store"})
            resp.raw_headers.extend(add)
            return await resp(scope, receive, send)

        async def send_with(msg):  # noqa: ANN001
            if msg["type"] == "http.response.start":
                msg = dict(msg, headers=[*msg.get("headers", []), *add])
            await send(msg)

        return await self.app(scope, receive, send_with)

    async def _refuse(self, scope, receive, send, status: int, message: str):  # noqa: ANN001
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return None
        fix = {
            401: "open the URL the server printed (it carries ?t=<token>), or send Authorization: Bearer <token>",
            421: "use the address the server printed (127.0.0.1 or its LAN address, with the port)",
            403: "load the UI from the server's own address",
            415: "send a JSON body with Content-Type: application/json (an empty object {} is fine)",
        }[status]
        resp = _err("serve", "usage", message, fix, status)
        await resp(scope, receive, send)
        return None


# ------------------------------------------------------------------------------------------------ the app


def build_app(cfg: Config) -> Starlette:
    root = Path(os.path.realpath(cfg.root))
    runs = cfg.runs or Runs(root)
    cfg.runs = runs
    named = [*cfg.profile_paths, *os.environ.get("RUSHES_PROFILE_PATH", "").split(os.pathsep)]
    if os.path.realpath(root / "profiles") in {os.path.realpath(os.path.expanduser(p)) for p in named if p}:
        os.environ.pop("RUSHES_FOUND_PROFILES", None)
    else:  # found there, not named by the person: rushes.profiles looks twice
        os.environ["RUSHES_FOUND_PROFILES"] = str(root / "profiles")
    heavy = anyio.Semaphore(HEAVY_JOBS)  # ffmpeg work on GET (before / after, peaks): never more than this at once
    sockets: dict[Path, int] = {}  # open event sockets per run folder
    pictures_at_once = anyio.Semaphore(4)  # small pictures of search results at a time: what the libraries ask for
    finder = footage_mod.Finder()
    boards, makers = story_mod.Boards(), story_mod.Makers(root)
    speech = speech_model.Fetch()
    interview = example_mod.Interview()
    plans, pickup = live_mod.Plans(), pickup_mod.PickUp(runs)

    def on_done(run: Any, stage: str) -> None:
        if stage == "ingest":  # the recording is known: the light copies are there when the edit is
            threading.Thread(target=plans.prepare, args=(root / run.take, run.outdir), daemon=True).start()

    runs.on_done = on_done
    going = Going()

    looked: set[Path] = set()

    def take_dir(take: str) -> Path:
        if not safe_name(take, spaces=True):
            raise _NotFound(f"take {take!r}")
        try:
            p = confine(root, take)
        except Refused:
            raise _NotFound(f"take {take!r}") from None
        if not p.is_dir():
            raise _NotFound(f"take {take!r}")
        if p not in looked:  # the studio works in the folder before a run does
            remove_links_out(p / "_rushes")
            looked.add(p)
        return p

    def profile_of(value: str | None) -> str:
        return checked_name(value or DEFAULT_PROFILE)

    def profile_flags() -> list[str]:
        dirs = [*cfg.profile_paths, *([str(root / "profiles")] if (root / "profiles").is_dir() else [])]
        return [x for d in dirs for x in ("--profile-path", d)]

    def run_dir(take: str, prof: str) -> tuple[Path, Path]:
        t = take_dir(take)
        try:
            return t, confine(t, "_rushes", prof)
        except Refused:
            raise _NotFound(f"run folder of {take}/{prof}") from None

    def in_run(run: Path, rel: str, fix: str = "") -> Path:
        """A file of the run folder, symlinks resolved: a link that leaves the run folder is 404, like a missing file."""
        try:
            return confine(run, rel)
        except Refused:
            raise _NotFound(rel, fix or "list takes with GET /api/takes") from None

    def rerun_cmd(take: str, prof: str) -> str:
        return f"rushes run {take} --taste {prof}"

    async def cli(argv: list[str], warnings: list[str] | None = None) -> Response:
        from ..cli import call  # noqa: PLC0415

        env, _rc = await anyio.to_thread.run_sync(call, argv)
        return _json({**env, "warnings": list(dict.fromkeys([*(warnings or []), *(env.get("warnings") or [])]))})

    def handle(command: str):  # noqa: ANN202
        """Turn guard / usage exceptions of a handler into envelopes. What a request changes, a person changed: the
        studio is theirs (an agent session stays an agent: ``rushes.origin``)."""
        from .. import origin  # noqa: PLC0415

        def deco(fn):  # noqa: ANN001, ANN202
            async def wrapped(request: Request) -> Response:
                try:
                    with origin.acting(origin.PERSON):
                        return await fn(request)
                except _NotFound as e:
                    return _err(command, e.kind, e.what if e.plain else f"not found: {e.what}", e.fix, 404)
                except _Answer as e:
                    return _err(command, e.kind, e.message, e.fix, e.status)
                except RushesError as e:
                    return _json(envelope(command, False, {}, e))
                except ProfileError as e:  # as `rushes` reports it (cli._as_error)
                    return _json(envelope(command, False, {}, RushesError("profile_invalid", str(e), fix=e.fix, file=e.file)))
                except NotImplementedError as e:
                    return _err(command, "usage", str(e), "not available on this platform", 501)

            return wrapped

        return deco

    # -------------------------------------------------------------------------------- mirrors of CLI commands

    @handle("contract")
    async def contract_ep(request: Request) -> Response:
        from ..cli import call  # noqa: PLC0415

        env, _rc = await anyio.to_thread.run_sync(call, ["contract"])
        if env["ok"]:  # the one per-request flag: the file manager opens on the serve host, so only for a local client
            env["data"]["serve"]["capabilities"]["open_folder"] = _loopback(request)
            env["data"]["serve"]["capabilities"]["readiness"] = _loopback(request)
            env["data"]["serve"]["capabilities"]["local_models"] = local_models.available(_loopback(request))
            env["data"]["serve"]["capabilities"]["updates"] = _loopback(request)
            if not _loopback(request):
                for key in ("scan_ocr", "scan_gitleaks"):
                    env["data"]["serve"]["capabilities"].pop(key, None)
        return _json(env)

    @handle("profile questions")
    async def profile_questions_ep(request: Request) -> Response:
        from ..profile_builder import questions  # noqa: PLC0415

        return _ok("profile questions", questions())

    @handle("profile draft")
    async def profile_draft_ep(request: Request) -> Response:
        from ..profile_builder import ProfileBuilderError, build_profile  # noqa: PLC0415

        body = await _body(request)
        answers = body.get("answers", body)
        keys = body.get("set") if "answers" in body else None  # reviewed keys beside the answers (profile_keys)
        try:
            text = build_profile(answers, keys)
        except ProfileBuilderError as e:
            return _ok("profile draft", {"toml": None, "errors": [str(e)]})
        return _ok("profile draft", {"toml": text, "errors": []})

    previews = media_mod._LRU(12)

    @handle("profile preview")
    async def profile_preview_ep(request: Request) -> Response:
        from . import preview  # noqa: PLC0415

        body = await _body(request)
        if set(body) == {"profile"} and body["profile"]:
            profile_of(_text(body["profile"], "profile"))
        elif "answers" not in body or set(body) - {"answers", "set"}:
            raise RushesError("usage", "invalid taste preview", fix="send a taste name or answers with optional set")
        try:
            async with heavy:
                seconds, frames = await anyio.to_thread.run_sync(preview.render, body, profile_dirs())
        except ProfileNotFound as e:
            raise _NotFound(str(e), "choose a taste from GET /api/profiles", plain=True) from e
        key = secrets.token_hex(12)
        picture = {"take": spec.PREVIEW_TAKE, "profile": key, "stage": "render", "at": 0}
        status = {
            "id": key,
            "state": "done",
            "progress": 1,
            "piece": "Sample frame · framing, blur and captions",
            "seconds": seconds,
            "picture": picture,
        }
        previews.put(key, (status, frames))
        return _ok("profile preview", {"id": key, "expect_s": seconds})

    def preview_of(key: str) -> tuple:
        entry = previews.get(key)
        if not entry:
            raise _NotFound("profile preview", "request a new preview")
        return entry

    @handle("profile preview")
    async def profile_preview_state_ep(request: Request) -> Response:
        return _ok("profile preview", preview_of(request.path_params["id"])[0])

    @handle("profile save")
    async def profile_save_ep(request: Request) -> Response:
        from ..profile_builder import ProfileBuilderError, ProfileExistsError, save_profile  # noqa: PLC0415

        body = await _body(request)
        if "answers" in body:
            unknown = sorted(set(body) - {"answers", "overwrite", "set", "copy_of"})
            if unknown:
                raise RushesError(
                    "usage", f"unknown profile save field {unknown[0]!r}", fix="send answers, overwrite, set and copy_of only"
                )
        answers = body.get("answers", body)
        keys = body.get("set") if "answers" in body else None
        copy_of = checked_name(body["copy_of"]) if "answers" in body and body.get("copy_of") is not None else None
        overwrite = body.get("overwrite", False)
        if not isinstance(overwrite, bool):
            raise RushesError("usage", "overwrite must be true or false", fix='send "overwrite": true or false')
        if answers is body and "overwrite" in answers:
            answers = {key: value for key, value in answers.items() if key != "overwrite"}
        try:
            path = save_profile(answers, overwrite=overwrite, keys=keys, search=profile_dirs(), copy_of=copy_of)
        except ProfileExistsError as e:
            raise RushesError("locked", str(e), fix='send "overwrite": true to replace it') from e
        except ProfileBuilderError as e:
            raise RushesError("usage", str(e), fix="fix the taste answers and preview them again") from e
        return _ok("profile save", {"path": str(path), "name": path.stem})

    @handle("serve open")
    async def open_ep(request: Request) -> Response:
        if not _loopback(request):  # nothing about the serve host's folders goes to another machine
            return _err("serve open", "usage", "folders open only for a client on the serve host", "open the folder there", 403)
        take = request.path_params["take"]
        body = await _body(request)
        prof = profile_of(body.get("profile"))
        what = body.get("what") or "out"
        if what not in ("take", "run", "out"):
            raise RushesError("usage", f"what {what!r}", fix='"what": "out", "run" or "take"')
        if what == "take":  # confine only the folder asked for
            target = take_dir(take)
        else:
            _, run = run_dir(take, prof)
            target = (
                run if what == "run" else in_run(run, "out", f"{rerun_cmd(take, prof)} (the folder is made by the first run)")
            )
        if not target.is_dir():
            raise _NotFound(str(target), f"{rerun_cmd(take, prof)} (the folder is made by the first run)")
        try:
            launch_folder(target)
        except FileNotFoundError as e:
            raise RushesError(
                "missing_tool",
                f"no file manager opener ({e.filename or 'xdg-open'})",
                fix="install xdg-utils, or open the path by hand",
            ) from None
        return _ok("serve open", {"path": str(target)})

    @handle("status")
    async def status_ep(request: Request) -> Response:
        take = request.path_params["take"]
        t = take_dir(take)
        prof = profile_of(select_status_profile(take, t, runs, request.query_params.get("profile")))
        return await cli(["status", str(t), "--profile", prof, *profile_flags()])

    @handle("review-pack")
    async def review_pack_ep(request: Request) -> Response:
        t = take_dir(request.path_params["take"])
        return await cli(["review-pack", str(t), "--profile", profile_of(request.query_params.get("profile")), *profile_flags()])

    @handle("style-match")
    async def style_match_ep(request: Request) -> Response:
        t = take_dir(request.path_params["take"])
        argv = ["style-match", str(t), "--profile", profile_of(request.query_params.get("profile")), *profile_flags()]
        if request.query_params.get("look") != "1":
            return await cli(argv)
        async with heavy:  # the finished video is read again: some seconds of work
            return await cli([*argv, "--look"])

    # ---- the look of a finished video as a new profile (#1049): rushes profile suggest <video> --look
    readings = look_mod.Looks()

    @handle("profile suggest")
    async def look_read_ep(request: Request) -> Response:
        name, n = request.path_params["name"], request.headers.get("content-length")
        if Path(name).suffix.lower() not in VIDEO_EXT:
            raise RushesError("usage", "this is not a video", fix=f"choose a file ending in {' '.join(sorted(VIDEO_EXT))}")
        if n is None or not n.isascii() or not n.isdigit():
            raise _Answer(411, "usage", "an upload needs a Content-Length", "send the file as the body with its length")
        most = min(cfg.upload_max, look_mod.MOST)
        if int(n) > most:
            raise _Answer(413, "usage", f"the video is too large (over {most >> 30} GB)", "choose a smaller copy of it")
        if uploading[0] >= UPLOADS:
            raise _Answer(429, "usage", "another upload is running", "wait for it to finish, then choose the video again")
        if shutil.disk_usage(tempfile.gettempdir()).free - int(n) < UPLOAD_RESERVE:
            raise _Answer(507, "usage", "not enough free disk space to read this video", "free some space, then try again")
        uploading[0] += 1
        coming = [True]

        def arrived() -> None:  # the place is for the way here; the reading has its own turn
            if coming:
                coming.clear()
                uploading[0] -= 1

        try:
            got = await readings.take_in(request.stream(), int(n), Path(name).suffix.lower(), arrived, request.is_disconnected)
            return _ok("profile suggest", got)
        except (ClientDisconnect, look_mod.Gone):
            raise _Answer(400, "usage", "the video did not arrive whole", "choose the file again") from None
        finally:
            arrived()

    async def look_body(request: Request, *more: str) -> tuple[dict, str, dict]:
        body = await _small_body(request)
        if unknown := sorted(set(body) - {"id", "answers", "extends", *more}):
            raise RushesError("usage", f"unknown field {unknown[0]!r}", fix="send id, answers, extends, " + ", ".join(more))
        answers = body.get("answers") or {}
        if not isinstance(answers, dict) or not all(isinstance(v, str) for v in answers.values()):
            raise RushesError("usage", "answers name a choice each", fix='send {"answers": {"letters": "serif"}}')
        return body, profile_of(body.get("extends")), answers

    @handle("profile suggest")
    async def look_picture_ep(request: Request) -> Response:
        body, extends, answers = await look_body(request, "take", "file")
        still = None
        if body.get("take") is not None:
            take, file = _text(body["take"], "take"), _text(body.get("file"), "file")
            take_dir(take)
            if home.is_link(root, take):
                raise _NotFound(f"take {take!r}")
            try:
                async with heavy:
                    still = await anyio.to_thread.run_sync(media_mod.poster, root, take, file, None)
            except media_mod.NotThere as e:
                raise _NotFound(e.message, e.fix, plain=True) from None
        async with heavy:
            got = await anyio.to_thread.run_sync(readings.picture, body.get("id"), extends, answers, profile_dirs(), still)
        return _ok("profile suggest", {"picture": got})

    @handle("profile suggest")
    async def look_save_ep(request: Request) -> Response:
        body, extends, answers = await look_body(request, "name")
        return _ok("profile suggest", readings.save(body.get("id"), _text(body.get("name"), "name"), extends, answers))

    # ---- the style panel (#397): mirrors of rushes profile explain | history | learn | notes
    @handle("profile explain")
    async def profile_explain_ep(request: Request) -> Response:
        return await cli(["profile", "explain", profile_of(request.path_params["profile"]), "--json", *profile_flags()])

    @handle("profile history")
    async def profile_history_ep(request: Request) -> Response:
        return await cli(["profile", "history", profile_of(request.path_params["profile"]), "--json", *profile_flags()])

    @handle("profile restore")
    async def profile_restore_ep(request: Request) -> Response:
        prof = profile_of(request.path_params["profile"])
        body = await _small_body(request)
        n = body.get("n")
        if set(body) != {"n"} or not isinstance(n, int) or isinstance(n, bool) or n < 1:
            raise RushesError("usage", "n is the number of a kept version", fix='send {"n": 1}')
        return await cli(["profile", "restore", f"{prof}@{n}", "--json", *profile_flags()])

    @handle("profile learn")
    async def profile_learn_ep(request: Request) -> Response:
        from ..style_learn import find_takes  # noqa: PLC0415

        prof = profile_of(request.path_params["profile"])
        skipped: list[str] = []
        takes = await anyio.to_thread.run_sync(find_takes, root, prof, skipped)  # the takes under this server's root only
        argv = ["profile", "learn", prof, "--json", "--takes", *[str(t) for t in takes or [root]], *profile_flags()]
        if request.method == "POST":  # accept rows (written into your own profile) or reject them (not offered again)
            body = await _small_body(request)
            if unknown := sorted(set(body) - {"accept", "reject", "ask_again", "name"}):
                raise RushesError("usage", f"unknown field {unknown[0]!r}", fix='send {"accept": [...]} or {"reject": [...]}')
            keys = {k: body.get(k) or [] for k in ("accept", "reject", "ask_again")}
            if not all(isinstance(v, list) and all(isinstance(x, str) and x for x in v) for v in keys.values()):
                raise RushesError(
                    "usage", "accept, reject and ask_again are lists of names", fix='send {"accept": ["captions.position"]}'
                )
            if not any(keys.values()):
                raise RushesError("usage", "nothing to accept or reject", fix='send {"accept": [...]} or {"reject": [...]}')
            argv += [f"--reject={','.join(keys['reject'])}"] if keys["reject"] else []
            argv += ["--write", f"--accept={','.join(keys['accept'])}"] if keys["accept"] else []
            argv += [f"--ask-again={','.join(keys['ask_again'])}"] if keys["ask_again"] else []
            argv += [f"--as={_text(body['name'], 'name')}"] if keys["accept"] and body.get("name") is not None else []
        return await cli(argv, skipped)

    @handle("profile notes")
    async def profile_notes_ep(request: Request) -> Response:
        from ..style_notes import MAX_NOTES_CHARS  # noqa: PLC0415

        prof = profile_of(request.path_params["profile"])
        body = await _small_body(request)
        if unknown := sorted(set(body) - {"text", "write", "accept", "rows"}):
            raise RushesError("usage", f"unknown field {unknown[0]!r}", fix='send {"text": "...", "write": false, "accept": []}')
        if "rows" in body and body.get("write") is not True:
            raise RushesError("usage", "rows are what write writes", fix='send "write": true with "rows"')
        text, write, accept = body.get("text"), body.get("write", False), body.get("accept") or []
        if text is not None and (not isinstance(text, str) or len(text) > MAX_NOTES_CHARS):
            raise RushesError("usage", f"text must be a string of at most {MAX_NOTES_CHARS} characters", fix="shorten the notes")
        if not isinstance(write, bool) or not (isinstance(accept, list) and all(isinstance(k, str) for k in accept)):
            raise RushesError(
                "usage", "write is true or false, accept a list of keys", fix='send "write": true, "accept": ["cut.max_pause"]'
            )
        argv = ["profile", "notes", prof, "--json", *profile_flags()]
        argv += [f"--text={text}"] if text is not None else []  # one argument: text starting with "-" is never a flag
        argv += ["--write"] if write else []
        argv += [f"--accept={','.join(accept)}"] if write and accept else []
        argv += [f"--rows={json.dumps(body['rows'])}"] if "rows" in body else []
        return await cli(argv)

    @handle("signoff status")
    async def signoff_status_ep(request: Request) -> Response:
        t = take_dir(request.path_params["take"])
        return await cli(
            ["signoff", "status", str(t), "--profile", profile_of(request.query_params.get("profile")), *profile_flags()]
        )

    @handle("signoff")
    async def signoff_ep(request: Request) -> Response:
        group = request.path_params["group"]
        if group not in ("cut", "look", "package"):
            raise _NotFound(f"sign-off group {group!r}", "use cut, look or package")
        t = take_dir(request.path_params["take"])
        body = await _body(request)
        argv = [
            "signoff",
            group,
            str(t),
            "--profile",
            profile_of(body.get("profile") or request.query_params.get("profile")),
            *profile_flags(),
        ]
        for k in ("note", "sample"):
            if body.get(k) is not None:
                argv.append(f"--{k}={_text(body[k], k)}")  # one token: a value starting with - stays a value
        return await cli(argv)

    # ---- keep choices from a finished video (rushes keep)
    @handle("keep")
    async def keep_ep(request: Request) -> Response:
        t = take_dir(request.path_params["take"])
        body = await _small_body(request) if request.method == "POST" else {}
        prof = profile_of(request.query_params.get("profile") or body.get("profile"))
        argv = ["keep", str(t), "--profile", prof, "--json", *profile_flags()]
        if request.method == "GET":
            return await cli(argv)
        from ..keep_style import ANSWERS  # noqa: PLC0415

        if unknown := sorted(set(body) - {"profile", "answers", "name", "rev", "close"}):
            raise RushesError("usage", f"unknown field {unknown[0]!r}", fix='send {"rev": "...", "answers": {"<key>": "always"}}')
        if body.get("close") is True:
            if body.get("answers"):
                raise RushesError("usage", "closing the question answers nothing", fix='send "close" or "answers"')
            return await cli([*argv, "--close"])
        answers = body.get("answers")
        if not (isinstance(answers, dict) and answers and all(v in ANSWERS for v in answers.values())):
            raise RushesError("usage", "each answer is always, video or again", fix='"answers": {"captions.position": "always"}')
        if any("," in k for k in answers):
            raise RushesError("usage", "a key holds no comma", fix="send the keys GET lists")
        # what the person saw is what is saved: without the rev of the list there is no telling
        argv += [f"--{v}={k}" for k, v in answers.items()] + [f"--rev={_text(body.get('rev'), 'rev')}"]
        argv += [f"--as={_text(body['name'], 'name')}"] if body.get("name") is not None else []
        return await cli(argv)

    @handle("serve media")
    async def keep_picture_ep(request: Request) -> Response:
        """The scene before or after the choices (``keep_style.picture`` finds it once, then the file is there)."""
        from .. import keep_style  # noqa: PLC0415
        from ..pipeline import Ctx  # noqa: PLC0415
        from ..profiles import load  # noqa: PLC0415

        view = request.path_params["view"]
        take, prof, run = _media(request)
        none = "the change shows in no picture of this video"
        if view not in ("before", "after"):
            raise _NotFound(f"view {view!r}", "choose before or after")

        def find() -> Path:
            p = load(prof, profile_dirs())
            pic = keep_style.picture(Ctx(take_dir(take), run, p), p)
            if pic is None:
                raise _NotFound(none, "read the values instead", plain=True)
            return in_run(run, pic[view])

        async with heavy:
            path = await anyio.to_thread.run_sync(find)
        return Response(path.read_bytes(), media_type="image/png", headers={"Cache-Control": "no-store"})

    def profile_dirs() -> list[str]:
        return [*cfg.profile_paths, *([str(root / "profiles")] if (root / "profiles").is_dir() else [])]

    @handle("feedback show")
    async def feedback_get_ep(request: Request) -> Response:
        from .. import feedback  # noqa: PLC0415
        from ..cli import call  # noqa: PLC0415

        t = take_dir(request.path_params["take"])
        argv = ["feedback", "show", str(t), "--profile", profile_of(request.query_params.get("profile")), *profile_flags()]
        rev = await anyio.to_thread.run_sync(feedback.rev, t)  # first: a save in between is refused, never overwritten
        env, _rc = await anyio.to_thread.run_sync(call, argv)
        if env["ok"]:
            env["data"]["rev"] = rev
        return _json(env)

    @handle("feedback save")
    async def feedback_post_ep(request: Request) -> Response:
        """The studio's feedback, checked and written as <take>/feedback.json: the code of `rushes feedback save`
        (the body is the file; nothing is applied). ``rev``: the version the page read; 409 with ``data.code``
        ``changed`` when another one was saved since."""
        from .. import feedback  # noqa: PLC0415
        from ..profiles import load  # noqa: PLC0415

        take = request.path_params["take"]
        t = take_dir(take)
        prof = profile_of(request.query_params.get("profile"))
        _, run = run_dir(take, prof)
        doc = _parse(await _bounded_body(request, feedback.MAX_BYTES, "the feedback body"))
        seen = request.query_params.get("rev")

        def save() -> dict:
            return feedback.save(t, run, doc, load(prof, profile_dirs(), None, None), seen, with_rev=True)

        try:
            return _ok("feedback save", await anyio.to_thread.run_sync(save))
        except feedback.Changed as e:
            return _json(envelope("feedback save", False, {"code": "changed"}, e))

    @handle("feedback apply")
    async def feedback_apply_ep(request: Request) -> Response:
        from .. import feedback  # noqa: PLC0415

        take = request.path_params["take"]
        t = take_dir(take)
        body = await _body(request)
        prof = profile_of(request.query_params.get("profile") or body.get("profile"))
        _, run = run_dir(take, prof)
        force, dry = body.get("force") is True, body.get("dry_run") is True
        checked = "rev" in body
        if checked and (
            not isinstance(body["rev"], str)
            or not isinstance(body.get("feedback"), dict)
            or body.keys() - {"feedback", "rev", "during", "profile", "force", "dry_run"}
        ):
            raise RushesError("usage", "Apply needs the saved choices and their revision.", fix="Load the choices again.")
        # A preview, a forced run or a co-pilot action never joins the queue.
        queueable = body.keys() <= {"during", "profile"} or (checked and not force and not dry)
        live = runs.live_for(run) if body.get("during") is True and queueable else None
        if checked or live is not None:
            try:
                submitted = await anyio.to_thread.run_sync(feedback.submission, t, body.get("rev"), body.get("feedback"))
            except feedback.Changed as e:
                return _json(envelope("feedback apply", False, {"code": "changed"}, e))

            def write() -> dict:
                ctx, base = history_mod.context(t, run, prof, profile_dirs())
                return feedback.apply_to_run(ctx, base, submitted=submitted, force=force, dry_run=dry)

            if live is None:
                with runs.hold(take):
                    result = await anyio.to_thread.run_sync(write)
                return _json(envelope("feedback apply", True, result, warnings=result["warnings"]))

            def look() -> tuple[dict, set]:
                ctx, base = history_mod.context(t, run, prof, profile_dirs())
                return pickup_mod.peek(ctx, base, pickup_mod.graph_of(ctx.profile), submitted)

            got, touches = await anyio.to_thread.run_sync(look)
            if not got["edits_changed"]:
                return _ok("feedback apply", got | {"waiting": None})

            item = pickup.add(live, "review", f"{len(got['changes'])}", touches, write)
            return _ok("feedback apply", got | {"waiting": item}, 202)
        # edits.json is the take's: a run of any profile this server accepted holds it from the moment it is
        # registered (before its process takes its locks), and no run of the take starts while apply holds it
        with runs.hold(take):
            if "copilot" in body or "action" in body:
                from ..pipeline import Ctx  # noqa: PLC0415
                from ..profiles import load  # noqa: PLC0415

                decision = body.get("copilot")
                action = body.get("action")
                if not isinstance(decision, dict) or action not in ("apply", "undo") or body.keys() - {"copilot", "action"}:
                    raise RushesError("usage", "invalid co-pilot feedback", fix="choose Apply or Undo on one suggestion")
                in_run(run, "out/qa.json")
                in_run(run, feedback.LOG_FILE)

                def scoped() -> dict:
                    profile = load(prof, profile_dirs())
                    return feedback.apply_to_run(Ctx(t, run, profile), profile, decisions=[decision], copilot_action=action)

                return _ok("feedback apply", await anyio.to_thread.run_sync(scoped))
            if "feedback" in body:  # before Apply: what these decisions make again; nothing is saved or written
                pending = body["feedback"]
                if not isinstance(pending, dict) or not dry:
                    raise RushesError("usage", "Missing feedback or revision.", fix="Send the saved choices and their revision.")
                ctx, base = history_mod.context(t, run, prof, profile_dirs())
                job = functools.partial(feedback.apply_to_run, ctx, base, dry_run=True, direction=pending)
                return _ok("feedback apply", await anyio.to_thread.run_sync(job))
            argv = ["feedback", "apply", str(t), "--profile", prof]
            if force:
                argv.append("--force")
            if dry:
                argv.append("--dry-run")
            return await cli([*argv, *profile_flags()])

    @handle("feedback parse")
    async def feedback_parse_ep(request: Request) -> Response:
        """A typed direction as a proposed change (#453): `rushes feedback parse`; it writes no feedback or edits. A
        small body (413 past SMALL_BODY, never read whole); the text and ``at`` are checked again by the command."""
        t = take_dir(request.path_params["take"])
        body = await _small_body(request)
        prof = profile_of(request.query_params.get("profile") or body.get("profile"))
        argv = ["feedback", "parse", str(t), "--profile", prof, f"--text={_text(body.get('text'), 'text')}"]
        if body.get("at") is not None:
            at = body["at"]
            if not isinstance(at, (int, float)) or isinstance(at, bool) or not math.isfinite(at) or at < 0:
                raise RushesError("usage", "at must be a finite number of seconds, 0 or more", fix='"at": 12.5')
            argv.append(f"--at={float(body['at'])}")
        if body.get("id") is not None:
            argv.append(f"--id={_text(body['id'], 'id')}")  # one token: a value starting with - stays a value
        if body.get("propose") is True:
            argv.append("--propose")
        if body.get("no_signoff") is True:
            argv.append("--set=review.signoff=false")
        elif body.get("signoff") is True:
            argv.append("--set=review.signoff=true")
        return await cli([*argv, *profile_flags()])

    @handle("thread show")
    async def thread_get_ep(request: Request) -> Response:
        t = take_dir(request.path_params["take"])
        from ..conversation import history  # noqa: PLC0415

        in_run(t, "thread.json")
        prof = profile_of(request.query_params.get("profile"))
        waiting = [c for c in pickup.view(request.path_params["take"], prof) if c["kind"] == "chat"]
        return _ok("thread show", await anyio.to_thread.run_sync(history, t) | {"waiting": waiting})

    async def _say_during(t: Path, run: Path, prof: str, live: Any, body: dict) -> Response:
        """A change asked for in the conversation while a run works: the run picks it up."""
        from .. import style_mentions  # noqa: PLC0415
        from ..conversation import turn  # noqa: PLC0415
        from ..directions import MAX_TEXT, named_in, parse_to_run  # noqa: PLC0415

        if len(body["text"]) > MAX_TEXT:
            raise RushesError("usage", "Invalid message.", fix="Ask a short question or describe a change.")
        said = [body.get(k) for k in ("text", "at", "id", "undo", "words")]
        text, at, about, undo, words = said
        meant: list[int] = []

        def look() -> set | dict:
            ctx, base = history_mod.context(t, run, prof, profile_dirs())
            stages = []
            if body["mode"] == "change":
                try:
                    style = style_mentions.resolve(text, ctx.profile, profile_dirs())
                except style_mentions.Unavailable:
                    return set()  # the plain answer comes when the run ends
                if style and style.whole and (prompt := style.confirmation(body.get("confirm_style"))):
                    return prompt
                if style and style.whole:
                    return {"cut"}
                parsed = parse_to_run(ctx, base, style.text if style else text, at=at, selected=about)
                meant.extend(named_in(parsed))  # "the last sentence" is the one it is now, not after this run
                stages = [c.get("stage") for c in parsed.get("changes") or []]
                if not stages:  # not understood without help: it is read, and answered, when this run ends
                    return set()
            graph = pickup_mod.graph_of(ctx.profile)
            return set().union(*(pickup_mod.touched(graph, s) for s in stages or [None]))

        def write() -> dict:
            ctx, _ = history_mod.context(t, run, prof, profile_dirs())
            return turn(
                ctx,
                body["mode"],
                text,
                at,
                about,
                undo,
                words,
                meant=meant,
                profile_dirs=profile_dirs(),
                confirm_style=body.get("confirm_style"),
            )

        touches = await anyio.to_thread.run_sync(look)
        if isinstance(touches, dict):
            return _ok("thread say", touches)
        item = pickup.add(live, "chat", str(words or text), touches, write)
        return _ok(
            "thread say", {"message": None, "reply": None, "rerun_from": None, "next": None, "run": None, "waiting": item}, 202
        )

    @handle("thread say")
    async def thread_say_ep(request: Request) -> Response:
        """A message of the take's thread (#40): `rushes thread say`, then, when it changed the edit, the same run the
        studio's Run starts (the body's signoff / no_signoff, never chosen here): the cache re-runs from the earliest
        stage it touches. A small body; text and at are checked again by the command."""
        take = request.path_params["take"]
        t = take_dir(take)
        body = await _small_body(request)
        keys = {"profile", "text", "at", "id", "propose", "signoff", "no_signoff", "run", "mode", "undo", "words", "during", "board", "confirm_style"}  # fmt: skip
        unknown = sorted(set(body) - keys)
        if unknown:
            raise RushesError("usage", f"unknown field {unknown[0]!r}", fix='send {"profile": "...", "text": "..."}')
        if "confirm_style" in body:
            checked_name(body["confirm_style"])
            if body.get("mode") != "change":
                raise RushesError("usage", "Only a change can apply a taste.", fix="Send a change request.")
        prof = profile_of(request.query_params.get("profile") or body.get("profile"))
        argv = ["thread", "say", str(t), "--profile", prof, f"--text={_text(body.get('text'), 'text')}"]
        if body.get("at") is not None:
            at = body["at"]
            if not isinstance(at, (int, float)) or isinstance(at, bool) or not math.isfinite(at) or at < 0:
                raise RushesError("usage", "at must be a finite number of seconds, 0 or more", fix='"at": 12.5')
            argv.append(f"--at={float(at)}")
        if body.get("id") is not None:
            argv.append(f"--id={_text(body['id'], 'id')}")  # one token: a value starting with - stays a value
        if body.get("propose") is True:
            argv.append("--propose")
        run_body = {"profile": prof, **{k: body[k] for k in ("signoff", "no_signoff") if k in body}}
        _run_argv(t, run_body)  # a bad signoff choice is refused before anything is written
        from ..cli import call  # noqa: PLC0415

        _, folder = run_dir(take, prof)
        board = body.get("board")
        if board is not None and not (
            isinstance(board, dict) and isinstance(board.get("rev"), str) and type(board.get("ops")) is int and board["ops"] >= 0
        ):
            raise RushesError("usage", "Invalid storyboard version.", fix="Reload the storyboard.")
        on_board = body.get("mode") == "change" and (body.get("id") or "").startswith("board:")
        if (
            not on_board
            and body.get("during") is True
            and body.get("mode") in ("change", "undo")
            and (live := runs.live_for(folder)) is not None
        ):
            return await _say_during(t, folder, prof, live, body)
        # Questions read edit snapshots and record the conversation and model attempts.
        with contextlib.nullcontext() if body.get("mode") == "ask" or on_board else runs.hold(take):
            if "mode" in body:
                from ..conversation import turn  # noqa: PLC0415
                from ..pipeline import Ctx  # noqa: PLC0415
                from ..profiles import load  # noqa: PLC0415

                _, run = run_dir(take, prof)
                in_run(run, "work/draft/review.json")
                in_run(run, "work/edl.json")
                in_run(run, "work/ai_jobs.json")
                in_run(run, "feedback_log.json")
                in_run(run, "work/events.ndjson")
                in_run(run, "work/storyboard/proposal.json")
                in_run(run, "work/flags.json")
                for name in ("thread.json", "edits.json", "feedback.json"):
                    in_run(t, name)

                def converse() -> dict:
                    ctx = Ctx(t, run, load(prof, profile_dirs()))
                    args = [body.get(k) for k in ("at", "id", "undo", "words")]
                    more = {"profile_dirs": profile_dirs(), "confirm_style": body.get("confirm_style")}
                    return turn(ctx, body["mode"], body["text"], *args, seen=board, **more)

                env = envelope("thread say", True, await anyio.to_thread.run_sync(converse))
            else:
                env, _rc = await anyio.to_thread.run_sync(call, [*argv, *profile_flags()])
        if not env["ok"] or not env["data"].get("next") or body.get("run") is False:
            if env["ok"]:
                env["data"]["run"] = None
            return _json(env)
        started = await _start(request, run_body)
        env["data"]["run"] = json.loads(started.body)["data"]
        return _json(env)

    @handle("version list")
    async def versions_ep(request: Request) -> Response:
        t = take_dir(request.path_params["take"])
        prof = profile_of(request.query_params.get("profile"))
        return await cli(["version", "list", str(t), "--profile", prof, *profile_flags()])

    def _version_n(v: object) -> str:
        if not isinstance(v, str) or not v.isdigit() or len(v) > 6:
            raise RushesError("usage", f"version {v!r} is not a version number", fix="list them with GET versions")
        return str(int(v))

    @handle("version compare")
    async def versions_compare_ep(request: Request) -> Response:
        t = take_dir(request.path_params["take"])
        q = request.query_params
        a, b = _version_n(q.get("a")), _version_n(q.get("b"))
        return await cli(["version", "compare", str(t), a, b, "--profile", profile_of(q.get("profile")), *profile_flags()])

    @handle("version revert")
    async def versions_revert_ep(request: Request) -> Response:
        take = request.path_params["take"]
        t = take_dir(take)
        body = await _small_body(request)
        prof = profile_of(request.query_params.get("profile") or body.get("profile"))
        n = _version_n(request.path_params["n"])
        with runs.hold(take):  # edits.json and out/ are rewritten: no run of the take starts meanwhile
            return await cli(["version", "revert", str(t), n, "--profile", prof, *profile_flags()])

    # -------------------------------------------------------------------------------- outputs and frame history

    exports = media_mod._LRU(32)
    packing = threading.Lock()

    @handle("export")
    async def export_ep(request: Request) -> Response:
        from .. import nle  # noqa: PLC0415
        from ..artifacts import read_artifact  # noqa: PLC0415
        from ..audio.soundpack import pack_dir  # noqa: PLC0415
        from ..cache import RunLock  # noqa: PLC0415
        from ..media import VIDEO_EXT as videos  # noqa: PLC0415

        take = request.path_params["take"]
        body = await _small_body(request)
        fmt = _text(body.get("format"), "format")
        if fmt not in nle.FORMATS or body.keys() - {"format", "profile"}:
            raise RushesError("usage", "Choose an editor.", fix="format: " + ", ".join(nle.FORMATS))
        prof = profile_of(request.query_params.get("profile") or _text(body.get("profile", ""), "profile"))
        t, run = run_dir(take, prof)
        name = f"timeline-{fmt}.zip"
        if t != root / take or run != t / "_rushes" / prof or (t / "edits.json").is_symlink():
            raise _NotFound("project")
        for rel in ("work", "work/overlays", "out", f"out/{name}", "out/captions.srt", "out/master.json"):
            if in_run(run, rel) != run / rel:
                raise _NotFound(rel)
        for folder in (run / "work", run / "work/overlays"):
            for record in folder.glob("*.json"):
                if record.is_symlink():
                    raise _NotFound(record.name)
        edl = run / "work/edl.json"
        if (
            not edl.is_file()
            or not (run / "work/ingest.json").is_file()
            or not (await anyio.to_thread.run_sync(read_artifact, edl, "edl")).get("pieces")
        ):
            raise RushesError("usage", "There is no cut to export yet.", fix="Run the edit first.")
        key = secrets.token_hex(12)
        job = (take, prof, key)
        pack = pack_dir().resolve()

        def source(path: Path, folder: str) -> Path:
            # Hold the checked file under a private name for ffprobe, the tag cleaner and the zip writer.
            base = pack if path.is_relative_to(pack) else t
            media = path.suffix.lower() in videos | AUDIO_EXT | IMAGE_EXT
            if not media and path != run / "out/captions.srt":
                raise RushesError("usage", "The timeline names a file that is not media.", fix="Run the edit again.")
            if not path.is_relative_to(base) or path.resolve() != path:
                raise RushesError("usage", "The timeline uses media outside the project.", fix="Use rushes export locally.")
            copy = Path(folder) / (secrets.token_hex(12) + path.suffix)
            if not path.exists():
                return copy  # offline: keep its relink target
            with os.fdopen(guard.open_beneath(base, path.relative_to(base).as_posix()), "rb") as opened:
                try:
                    os.link(path, copy, follow_symlinks=False)
                except OSError:  # another drive or a file system without hard links
                    with copy.open("xb") as out:
                        shutil.copyfileobj(opened, out)
                else:
                    if not os.path.samestat(os.fstat(opened.fileno()), copy.lstat()):
                        raise Refused(path.name)
            return copy

        def progress(done: int, total: int) -> None:
            exports.put(job, {"state": "running", "done": done, "total": total})

        def make() -> None:
            try:
                with runs.hold(take), RunLock(run), tempfile.TemporaryDirectory(dir=run) as folder:
                    ctx, _ = history_mod.context(t, run, prof, profile_dirs())
                    dst = Path(folder) / name
                    info = nle.export_zip(ctx, fmt, dst, source=lambda p: source(p, folder), progress=progress)
                    with home.Folder(run, "out") as out:
                        if out.fd is None:
                            dst.replace(out.path / name)
                        else:
                            os.replace(dst, name, dst_dir_fd=out.fd)
                exports.put(
                    job, {"state": "done", "path": f"out/{name}", "missing": len(info["missing"]) + len(info["withheld"])}
                )
            except Refused:
                exports.put(
                    job, RushesError("usage", "An export file changed or is linked.", fix="Run the edit again.").as_dict()
                )
            except Exception as e:  # noqa: BLE001 - return the failure to the caller of the task
                from ..cli import _as_error  # noqa: PLC0415

                exports.put(job, _as_error(e).as_dict())
            finally:
                packing.release()

        if not packing.acquire(blocking=False):
            raise RushesError("locked", "Another export is in progress.", fix="Wait for it to finish.")
        progress(0, 0)
        try:
            threading.Thread(target=make, daemon=True).start()
        except RuntimeError:
            packing.release()
            raise RushesError("stage_failed", "Could not start the export.", fix="Try again in a moment.") from None
        return _ok("export", {"id": key}, 202)

    @handle("export")
    async def export_state_ep(request: Request) -> Response:
        take, prof = request.path_params["take"], profile_of(request.query_params.get("profile"))
        run_dir(take, prof)
        result = exports.get((take, prof, request.path_params["id"]))
        if not result:
            raise _NotFound("export", "start a new export")
        if "kind" in result:
            return _err("export", result["kind"], result["message"], result["fix"])
        return _ok("export", result)

    @handle("serve outputs")
    async def outputs_ep(request: Request) -> Response:
        take = request.path_params["take"]
        prof = profile_of(request.query_params.get("profile"))
        _, run = run_dir(take, prof)
        files = [  # regular files only: a link (even one inside the run), a folder or an odd name is not listed
            {"path": f"out/{name}", "size": st.st_size, "mtime": round(st.st_mtime, 3), "kind": _kind(name)}
            for name, st in await anyio.to_thread.run_sync(guard.files_beneath, run, "out")
            if safe_name(name)
        ]
        return _ok("serve outputs", {"take": take, "profile": prof, "running": runs.live_for(run) is not None, "files": files})

    @handle("serve media")
    async def file_ep(request: Request) -> Response:
        take, prof, run = _media(request)
        name = request.path_params["name"]
        if not safe_name(name) or name.startswith("."):
            raise _NotFound(f"file {name!r}", "a file name directly under out/")
        headers = {"Cache-Control": "no-store"}
        if request.query_params.get("download"):
            headers["Content-Disposition"] = f'attachment; filename="{name}"'
        return _send_beneath(
            run, f"out/{name}", (f"out/{name} is not there yet", "wait for the stage that writes it"), headers, _media_type(name)
        )

    @handle("serve frames")
    async def frames_ep(request: Request) -> Response:
        take = request.path_params["take"]
        prof = profile_of(request.query_params.get("profile"))
        stage = request.query_params.get("stage") or ""
        if not safe_name(stage):
            raise RushesError("usage", f"stage {stage!r}", fix="?stage=<a stage name>, e.g. matte")
        _, run = run_dir(take, prof)
        ev = in_run(run, "work/events.ndjson", rerun_cmd(take, prof))
        frames = await anyio.to_thread.run_sync(_kept_frames, run, ev, stage)
        return _ok("serve frames", {"stage": stage, "frames": frames})

    @handle("serve compare")
    async def compare_ep(request: Request) -> Response:
        from . import media  # noqa: PLC0415

        take = request.path_params["take"]
        prof = profile_of(request.query_params.get("profile"))
        _, run = run_dir(take, prof)
        stages = await anyio.to_thread.run_sync(media.compare_stages, run, rerun_cmd(take, prof))
        return _ok("serve compare", {"stages": stages})

    @handle("serve media")
    async def kept_frame_ep(request: Request) -> Response:
        take, prof, run = _media(request)
        stage, k = request.path_params["stage"], request.path_params["k"]
        if not safe_name(stage) or not k.isdigit() or len(k) > 6:
            raise _NotFound(f"kept frame {stage}/{k}", "list them with GET /api/takes/{take}/frames?stage=")
        return _send_beneath(
            run,
            f"work/live/{stage}/{int(k)}.jpg",
            (f"kept frame {k} of {stage}", "list them with GET /api/takes/{take}/frames?stage="),
            {"Cache-Control": "no-store"},
            "image/jpeg",
        )

    # -------------------------------------------------------------------------------- runs

    def _run_argv(t: Path, body: dict) -> list[str]:
        from ..pipeline import STAGE_NAMES  # noqa: PLC0415
        from .spec import capabilities  # noqa: PLC0415

        prof = profile_of(body.get("profile"))
        argv = ["run", str(t), "--profile", prof, *profile_flags()]
        for k, flag in (("from", "--from"), ("to", "--to")):
            if body.get(k):
                argv += [flag, _stage(body[k], STAGE_NAMES)]
        if body.get("only"):
            argv += ["--only", *(_stage(s, STAGE_NAMES) for s in _list(body["only"], "only"))]
        for s in _list(body.get("set") or [], "set"):
            if "=" not in s or "\n" in s:
                raise RushesError("usage", f"set entry {s!r} is not KEY=VALUE", fix='"set": ["cut.max_pause=0.6"]')
            key = s.split("=", 1)[0].strip()
            if not is_safe_set_key(key):  # creative keys only: never network, credential, path or plugin keys
                raise RushesError(
                    "usage",
                    f"{key} cannot be set over the API",
                    fix="set it in the profile file, or run rushes run --set on the command line; the API takes the keys in rushes.setkeys.SAFE_SET_KEYS",
                )
            argv.append(f"--set={s}")
        if body.get("force"):
            argv.append("--force")
        if body.get("retry_model"):
            argv.append("--retry-model")
        if "signoff" in body:  # hands-on: the render waits for sign-off. Only on: off is no_signoff
            if body["signoff"] is not True:
                raise RushesError(
                    "usage", f"signoff {body['signoff']!r}", fix='"signoff": true, or "no_signoff": true to render without'
                )
            if body.get("no_signoff"):
                raise RushesError("usage", "signoff and no_signoff together", fix="send one of them")
            argv.append("--set=review.signoff=true")  # a fixed value, not through the set allowlist
        if body.get("no_signoff"):
            argv.append("--no-signoff")
        if "storyboard" in body:  # who approves the storyboard. "off" is no answer here: that is for a person's command line
            if body["storyboard"] not in ("ask", "auto"):
                raise RushesError("usage", f"storyboard {body['storyboard']!r}", fix='"storyboard": "ask" or "auto"')
            argv.append(f"--set=review.storyboard={body['storyboard']}")  # a fixed value, not through the set allowlist
        tier = body.get("tier") or "full"
        if tier not in ("full", "draft"):
            raise RushesError("usage", f"tier {tier!r}", fix='"tier": "full" or "draft"')
        level = body.get("copilot", "off")
        if level not in ("off", "advise", "run-it"):
            raise RushesError("usage", "unknown co-pilot level", fix="choose off, advise or run-it")
        if level != "off":
            if tier != "full" or any(body.get(k) for k in ("from", "to", "only")):
                raise RushesError("usage", "the co-pilot needs a full run", fix="drop partial stage and draft flags")
            argv += ["--copilot", level]
        if tier == "draft":
            from ..cli import build_parser  # noqa: PLC0415

            if not capabilities(build_parser())["draft"]:
                raise NotImplementedError("the draft tier (R1) is not in this build")
            if any(body.get(k) for k in ("from", "to", "only", "no_signoff", "signoff", "retry_model")):
                raise RushesError(
                    "usage",
                    "the draft tier runs its own stage set",
                    fix="drop from, to, only, signoff, no_signoff and retry_model for a draft",
                )
            argv += ["--tier", "draft"]
            if body.get("height") is not None:
                if body["height"] not in (480, 720):
                    raise RushesError("usage", f"height {body['height']!r}", fix='"height": 480 or 720')
                argv += ["--height", str(body["height"])]
        return argv

    async def _start(request: Request, body: dict) -> Response:
        take = request.path_params["take"]
        t = take_dir(take)
        argv = _run_argv(t, body)
        prof = argv[argv.index("--profile") + 1]
        _, outdir = run_dir(take, prof)
        if start_mod.read(t):  # chosen on the start page, and maybe no storyboard was made yet
            await anyio.to_thread.run_sync(lambda: start_mod.apply(t, _load_profile(prof)))
        events = "--tier" not in argv  # the draft tier takes no --events (it runs its own stage set)
        run = await anyio.to_thread.run_sync(runs.start, take, prof, outdir, argv, events)
        return _ok("serve run", run.view(), 202)

    @handle("serve run")
    async def run_ep(request: Request) -> Response:
        return await _start(request, await _body(request))

    @handle("serve run")
    async def rerun_ep(request: Request) -> Response:
        body = await _body(request)
        if not body.get("stage"):
            raise RushesError("usage", "rerun needs a stage", fix='{"profile": "talking-head", "stage": "captions"}')
        return await _start(request, {**body, "only": [body["stage"]], "force": True, "from": None, "to": None, "tier": "full"})

    @handle("serve runs")
    async def runs_ep(request: Request) -> Response:
        return _ok("serve runs", [r.view() for r in runs.list()])

    def _run_of(request: Request):  # noqa: ANN202
        run = runs.get(request.path_params["run_id"])
        if run is None:
            raise _NotFound(f"run {request.path_params['run_id']!r}", "list runs with GET /api/runs", kind="not_found")
        return run

    @handle("serve runs")
    async def run_get_ep(request: Request) -> Response:
        return _ok("serve runs", _run_of(request).view())

    def _control(action: str):  # noqa: ANN202
        @handle(f"serve {action}")
        async def ep(request: Request) -> Response:
            run = _run_of(request)
            try:
                await anyio.to_thread.run_sync(getattr(runs, action), run)
            except RushesError as e:
                if e.kind != "locked":  # control is locked only when the edit ended
                    raise
                return _json(envelope(f"serve {action}", False, {"code": "run_ended"}, e))
            return _ok(f"serve {action}", run.view())

        return ep

    # -------------------------------------------------------------------------------- serve-only data

    @handle("serve takes")
    async def takes_ep(request: Request) -> Response:
        rows = await anyio.to_thread.run_sync(_takes, root, runs)
        going = makers.going()
        return _ok("serve takes", [r | {"making": going[r["take"]]} if r["take"] in going else r for r in rows])

    # -------------------------------------------------------------------------------- projects: name, delete, restore

    def project_profiles(body: dict) -> list[str]:
        profiles = body.get("profiles", [body["profile"]] if "profile" in body else [])
        if not isinstance(profiles, list) or not profiles or len(profiles) > 64:
            raise RushesError("usage", "name the projects to delete", fix='send {"profiles": ["talking-head"]}')
        if not all(isinstance(p, str) and p for p in profiles):
            raise RushesError("usage", "each profile is a name", fix='send {"profiles": ["talking-head"]}')
        return [profile_of(p) for p in profiles]

    @handle("project rename")
    async def project_name_ep(request: Request) -> Response:
        t = take_dir(request.path_params["take"])
        body = await _small_body(request)
        name = body.get("name")
        if name is not None and not isinstance(name, str):
            raise RushesError("usage", "name must be text or null", fix='send {"profile": "...", "name": "..."}')
        flag = ["--clear"] if name is None or not name.strip() else [f"--name={name}"]
        return await cli(["project", "rename", str(t), "--profile", profile_of(body.get("profile")), *flag])

    @handle("project delete")
    async def project_delete_ep(request: Request) -> Response:
        take = request.path_params["take"]
        t = take_dir(take)
        body = await _small_body(request)
        unknown = sorted(set(body) - {"profile", "profiles", "dry_run", "permanent", "hide"})
        if unknown:
            raise RushesError("usage", f"unknown field {unknown[0]!r}", fix='send {"profiles": [...], "dry_run": false}')
        profiles = project_profiles(body)
        argv = ["project", "delete", str(t), *[x for prof in profiles for x in ("--profile", prof)]]
        argv += ["--dry-run"] if body.get("dry_run") is True else []
        argv += ["--permanent"] if body.get("permanent") is True else []
        argv += ["--hide"] if body.get("hide") is True else []
        # Lock order (Runs): the registry first, for the whole delete, so a run this server accepted (registered before
        # its process runs) refuses the delete and no run of these folders starts until the delete is over; the CLI
        # delete inside then takes the folders' run locks, which a run started by this server holds from acceptance on.
        with runs.hold_folders([t / "_rushes" / prof for prof in profiles]):
            if body.get("dry_run") is not True:
                for prof in profiles:
                    makers.stop(take, prof)
            return await cli(argv)

    @handle("project hide")
    async def project_hide_ep(request: Request) -> Response:
        t = take_dir(request.path_params["take"])
        body = await _small_body(request)
        if set(body) - {"hidden"} or not isinstance(body.get("hidden", True), bool):
            raise RushesError("usage", "send only hidden: true or false", fix='send {"hidden": true}')
        return await cli(["project", "hide" if body.get("hidden", True) else "unhide", str(t)])

    @handle("project restore")
    async def project_restore_ep(request: Request) -> Response:
        t = take_dir(request.path_params["take"])
        body = await _small_body(request)
        tid = body.get("id")
        if not isinstance(tid, str) or not tid:
            raise RushesError("usage", "restore needs the trash id", fix='send {"id": "<trash_id from the delete>"}')
        # a restore recreates <take>/_rushes/<profile>: no run of it may start meanwhile (the id starts with the profile)
        with runs.hold_folders([t / "_rushes" / tid.split("~", 1)[0]]):
            return await cli(["project", "restore", str(t), f"--id={tid}"])

    @handle("project trash")
    async def trash_ep(request: Request) -> Response:
        return await cli(["project", "trash", str(root)])

    @handle("serve qa")
    async def qa_ep(request: Request) -> Response:
        take = request.path_params["take"]
        prof = profile_of(request.query_params.get("profile"))
        folder, run = run_dir(take, prof)
        p = in_run(run, "out/qa.json", f"{rerun_cmd(take, prof)} --to qa")
        if not p.is_file():
            raise _NotFound("out/qa.json", f"{rerun_cmd(take, prof)} --to qa")
        qa = jload(p)
        if report := qa.get("copilot"):
            from .. import feedback  # noqa: PLC0415

            log = in_run(run, feedback.LOG_FILE)
            applied = {row["entry"] for row in jload(log)["applied"] if "previous" in row} if log.is_file() else set()
            for decision in feedback.copilot_items(report):
                decision["active"] = feedback.entry_fp(decision["decision"]) in applied
        if match := (qa.get("info") or {}).get("storyboard_match"):  # the title and the thumbnail are made after the check
            from .. import pipeline  # noqa: PLC0415
            from ..artifacts import read_artifact  # noqa: PLC0415
            from ..profiles import load  # noqa: PLC0415
            from ..storyboard import check  # noqa: PLC0415

            edited = folder / "edits.json"
            waits = False
            with contextlib.suppress(RushesError):  # a style that is gone: what is there is compared as it is
                ctx = pipeline.Ctx(take_dir(take), run, load(prof, profile_dirs()))
                made = pipeline.load_state(ctx)["stages"].get("thumbnails", {})
                steps = await anyio.to_thread.run_sync(pipeline.load_stages)  # a studio that has made nothing yet knows no steps
                waits = pipeline.still_asks(ctx, steps["thumbnails"], made)
            check.add_named(match, run, read_artifact(edited, "edits") if edited.is_file() else {}, waits=waits)
        return _ok("serve qa", qa)

    def ingest_settings(prof: str) -> dict:
        """The profile's [ingest] main / audio globs and audio_track, as a run of this server would read them (the
        defaults when the profile does not load: the waveform is a preview, the run reports profile errors)."""
        from ..profiles import load  # noqa: PLC0415

        try:
            sec = load(prof, profile_dirs(), None, None).section("ingest")
        except Exception:  # noqa: BLE001
            sec = {}
        return {k: sec.get(k) for k in ("main", "audio", "audio_track")}

    @handle("serve data")
    async def data_ep(request: Request) -> Response:
        from . import media  # noqa: PLC0415

        take, name = request.path_params["take"], request.path_params["name"]
        prof = profile_of(request.query_params.get("profile"))
        _, run = run_dir(take, prof)
        if name == "peaks":
            n = _int(request.query_params.get("n"), 2000, 100, 20000, "n")
            of = request.query_params.get("of", "video")
            if of not in ("video", "source"):
                raise RushesError("usage", f"of must be video or source, got {of!r}", fix="leave it out for the finished video")

            def own(n: int) -> dict:  # the take's own audio: asked for, or before any master or draft
                return media.source_peaks(root, take, prof, n, ingest_settings(prof))

            try:
                async with heavy:
                    if of == "source":
                        doc = await anyio.to_thread.run_sync(own, n)
                    else:
                        doc = await anyio.to_thread.run_sync(media.peaks, run, n, rerun_cmd(take, prof), own)
                return _ok("serve data", doc)
            except media.NotThere as e:
                raise _NotFound(e.message, e.fix, plain=True) from None
        rel = {"words": "work/words_out.json", "edl": "work/edl.json"}.get(name)
        if rel is None:
            raise _NotFound(f"data {name!r}", "use words, edl or peaks")
        p = in_run(run, rel, f"{rerun_cmd(take, prof)} --to cut")
        if not p.is_file():
            raise _NotFound(rel, f"{rerun_cmd(take, prof)} --to cut")
        return _ok("serve data", jload(p))

    # -------------------------------------------------------------------------------- media

    def _media(request: Request) -> tuple[str, str, Path]:
        take, prof = request.path_params["take"], request.path_params["profile"]
        profile_of(prof)
        return take, prof, run_dir(take, prof)[1]

    def _file(p: Path, what: str, fix: str, request: Request, no_store: bool = False) -> Response:
        if not p.is_file():
            raise _NotFound(what, fix)
        headers = {"Cache-Control": "no-store"} if no_store else None
        try:
            fd = open_shared(p)
        except OSError:
            raise _NotFound(what, fix) from None
        return FdResponse(fd, mimetypes.guess_type(p.name)[0] or "application/octet-stream", headers)

    @handle("serve media")
    async def master_ep(request: Request) -> Response:
        take, prof, run = _media(request)
        return _file(in_run(run, "out/master.mp4"), "out/master.mp4", rerun_cmd(take, prof), request)

    @handle("serve media")
    async def draft_ep(request: Request) -> Response:
        take, prof, run = _media(request)
        return _file(
            in_run(run, "work/draft/draft.mp4"),
            "work/draft/draft.mp4",
            f"{rerun_cmd(take, prof)} --tier draft (R1: the draft tier)",
            request,
        )

    @handle("serve media")
    async def preview_ep(request: Request) -> Response:
        take, prof, run = _media(request)
        rel = request.path_params["path"]
        try:
            p = confine(run, rel)
        except Refused:
            raise _NotFound(f"preview {rel!r}") from None
        top = p.relative_to(Path(os.path.realpath(run))).parts[:1] if p.is_relative_to(Path(os.path.realpath(run))) else ()
        if top not in (("out",), ("work",), ("versions",)) or p.suffix.lower() not in MEDIA_EXT:
            raise _NotFound(f"preview {rel!r}", "previews are images and videos under out/, work/ or versions/")
        return _file(p, f"preview {rel}", rerun_cmd(take, prof), request)

    @handle("serve media")
    async def live_ep(request: Request) -> Response:
        take, prof, run = _media(request)
        stage = request.path_params["stage"]
        if not safe_name(stage):
            raise _NotFound(f"live frame {stage!r}")
        return _file(
            in_run(run, f"work/live/{stage}.jpg"),
            f"live frame of {stage}",
            "start a run; the long stages write one every second or two",
            request,
            no_store=True,
        )

    @handle("serve media")
    async def beforeafter_ep(request: Request) -> Response:
        from . import media  # noqa: PLC0415

        stage = request.path_params["stage"]
        if request.path_params["take"] == spec.PREVIEW_TAKE:
            _, frames = preview_of(request.path_params["profile"])
            view = request.query_params.get("view")
            if stage != "render" or view not in ("before", "after"):
                raise _NotFound("preview frame", "choose before or after")
            return Response(frames[view], media_type="image/png", headers={"Cache-Control": "no-store"})
        take, prof, run = _media(request)
        at = _float(request.query_params.get("at"), "at")
        view = request.query_params.get("view") or "side"
        if view not in ("side", "before", "after"):
            raise RushesError("usage", f"view {view!r}", fix="view=side, before or after")
        h = _int(request.query_params.get("h"), 360, 120, 1080, "h")
        try:
            async with heavy:
                png = await anyio.to_thread.run_sync(media.before_after, root, run, stage, at, view, h, rerun_cmd(take, prof))
        except media.NotThere as e:
            raise _NotFound(e.message, e.fix, plain=True) from None
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})

    def source_name(request: Request) -> tuple[str, str]:
        """The take and a source file name directly in it (a video or audio extension), else 404."""
        take, name = request.path_params["take"], request.path_params["name"]
        take_dir(take)
        if not safe_name(name, spaces=True) or Path(name).suffix.lower() not in SOURCE_TYPES:
            raise _NotFound(f"source {name!r}", "list the take's files with GET /api/takes/{take}/files")
        return take, name

    @handle("serve media")
    async def source_ep(request: Request) -> Response:
        take, name = source_name(request)
        # one descriptor opened beneath the root without following a link (the take folder or the file): never _rushes
        return _send_beneath(
            root,
            f"{take}/{name}",
            (f"not found: source {name!r}", "list the take's files with GET /api/takes/{take}/files"),
            {"Cache-Control": "private, no-store"},
            SOURCE_TYPES[Path(name).suffix.lower()],
        )

    @handle("serve media")
    async def source_poster_ep(request: Request) -> Response:
        from . import media  # noqa: PLC0415

        take, name = source_name(request)
        raw = request.query_params.get("at")
        at = None if raw in (None, "") else _float(raw, "at")
        if home.is_link(root, take):
            raise _NotFound(f"take {take!r}")
        try:
            async with heavy:
                jpg = await anyio.to_thread.run_sync(media.poster, root, take, name, at)
        except media.NotThere as e:
            raise _NotFound(e.message, e.fix, plain=True) from None
        headers = {"Cache-Control": "private, no-store"}
        if request.method == "HEAD":  # the headers of the GET, no body (the poster is cached for the GET that follows)
            return Response(None, media_type="image/jpeg", headers=headers | {"Content-Length": str(len(jpg))})
        return Response(jpg, media_type="image/jpeg", headers=headers)

    # -------------------------------------------------------------------------------- storyboard

    @handle("storyboard show")
    async def storyboard_ep(request: Request) -> Response:
        take, prof = request.path_params["take"], profile_of(request.query_params.get("profile"))
        t, run = run_dir(take, prof)
        rev, stamp = request.query_params.get("rev"), request.query_params.get("stamp") or ""
        if rev and not story_mod.REV.fullmatch(rev):
            raise RushesError("usage", "rev is not a version of the storyboard", fix="take it from GET /storyboard")
        making = makers.view(take, prof)
        got = await anyio.to_thread.run_sync(story_mod.view, boards, t, run, prof, profile_dirs(), making, rev, stamp, plans.font)
        if "plugins" in got:
            got["plugin_owner"] = _loopback(request)
            if got["plugins"] and got["plugin_owner"] and (not os.getenv("RUSHES_DESKTOP") or os.getenv("RUSHES_MANAGED") == "1"):
                p = await anyio.to_thread.run_sync(story_mod._profile, prof, profile_dirs())
                if grant := plugin_taste(p):
                    got["plugin_taste"] = grant
        if "strategy" in got:
            got["strategy"]["offer"] = await anyio.to_thread.run_sync(asked_mod.offer, prof, profile_dirs(), t)
        return _ok("storyboard show", got)

    @handle("storyboard show")
    async def storyboard_plugin_ep(request: Request) -> Response:
        if not _loopback(request):
            raise _Answer(403, "usage", "Preview this plugin on the computer running Rushes.", "Open the storyboard there.")
        prof = profile_of(request.query_params.get("profile"))
        take, run = run_dir(request.path_params["take"], prof)
        async with heavy:
            png = await anyio.to_thread.run_sync(story_mod.plugin_still, boards, take, run, prof, request.path_params["beat"])
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})

    @handle("storyboard edit")
    async def storyboard_edits_ep(request: Request) -> Response:
        take, prof = request.path_params["take"], profile_of(request.query_params.get("profile"))
        t, run = run_dir(take, prof)
        if request.query_params.get("table") == "1":
            body = _parse(await _bounded_body(request, TABLE_BODY, "the table", 413))
            if len(json.dumps({k: v for k, v in body.items() if k != "table"}).encode()) > SMALL_BODY:
                raise _Answer(413, "usage", "This edit is too large.", "Send fewer changes at a time.")
        else:
            body = await _small_body(request)
        edit = functools.partial(story_mod.edit, boards, t, run, prof, body, profile_dirs(), plugin_owner=_loopback(request))
        return _ok("storyboard edit", await anyio.to_thread.run_sync(edit))

    @handle("storyboard numbers")
    async def storyboard_numbers_ep(request: Request) -> Response:
        """A table for the project, and how its numbers would look on a part. It writes no edit."""
        take, prof = request.path_params["take"], profile_of(request.query_params.get("profile"))
        t, run = run_dir(take, prof)
        body = _parse(await _bounded_body(request, TABLE_BODY, "the table", 413))
        async with heavy:
            got = await anyio.to_thread.run_sync(story_mod.try_numbers, t, run, prof, body, profile_dirs())
        return _ok("storyboard numbers", got)

    @handle("edits list")
    async def edits_ep(request: Request) -> Response:
        prof = profile_of(request.query_params.get("profile"))
        t, run = run_dir(request.path_params["take"], prof)
        return _ok("edits list", await anyio.to_thread.run_sync(history_mod.show, t, run, prof, profile_dirs()))

    @handle("edits step")
    async def edits_step_ep(request: Request) -> Response:
        """No ``runs.hold``: an undo is taken while a run is working (``edit_log.write``)."""
        body = await _small_body(request)
        prof = profile_of(request.query_params.get("profile") or body.get("profile"))
        t, run = run_dir(request.path_params["take"], prof)
        return _ok("edits step", await anyio.to_thread.run_sync(history_mod.step, t, run, prof, profile_dirs(), body, boards))

    @handle("edits shorts")
    async def shorts_ep(request: Request) -> Response:
        """The Shorts a person chooses by their first and last sentence. No ``runs.hold``, as for a step."""
        body = await _small_body(request) if request.method == "POST" else None
        prof = profile_of(request.query_params.get("profile") or (body or {}).get("profile"))
        t, run = run_dir(request.path_params["take"], prof)
        for name in ("work/edl.json", "work/sentences.json", "work/words.json", "out/shorts.json"):
            in_run(run, name)
        return _ok("edits shorts", await anyio.to_thread.run_sync(history_mod.shorts, t, run, prof, profile_dirs(), body))

    @handle("edits compare")
    async def edits_compare_ep(request: Request) -> Response:
        t, q = take_dir(request.path_params["take"]), request.query_params
        return _ok(
            "edits compare", await anyio.to_thread.run_sync(history_mod.compare, t, q.get("a"), q.get("b"), profile_dirs())
        )

    @handle("storyboard make")
    async def storyboard_make_ep(request: Request) -> Response:
        take = request.path_params["take"]
        body = await _small_body(request)
        prof = profile_of(body.get("profile"))
        if body.get("stop") is True:
            run_dir(take, prof)
            return _ok("storyboard make", {"making": makers.stop(take, prof)})
        silent = body.get("silent") is True
        language = body.get("language")
        if language is not None and silent:
            raise RushesError("usage", "A silent recording has no speech language.", fix="Choose a recording with speech.")
        return _ok("storyboard make", {"making": await anyio.to_thread.run_sync(make_board, take, prof, silent, language)}, 202)

    def make_board(take: str, prof: str, silent: bool, language: Any = None) -> dict:
        """``silent``: the person says that nobody speaks, so no speech model is fetched. Where somebody does, the
        storyboard still says that it needs the model."""
        t, run = run_dir(take, prof)
        loaded = _load_profile(prof)
        start_mod.apply(t, loaded)
        loaded = story_mod.speech_profile(t, loaded)
        if language is None:
            loaded = languages.saved(loaded, t, run)
        first = (
            None if silent or speech.view(loaded, t)["state"] in ("ready", "none") else lambda made: await_speech(made, loaded, t)
        )
        # the download serves every storyboard that waits: it ends with the last one
        prepare = None if language is None else lambda: story_mod.choose_language(t, run, loaded, language)
        with runs.hold(take) if prepare else contextlib.nullcontext():
            return makers.start(take, prof, profile_flags(), first, lambda: makers.waiting() or speech.stop(), silent, prepare)

    def _load_profile(prof: str) -> Any:
        from ..profiles import load  # noqa: PLC0415

        return load(prof, profile_dirs())

    def await_speech(made: story_mod.Making, prof: Any, t: Path) -> None:
        """The speech model is fetched before the storyboard begins, and the page sees how far it is."""
        begun = speech.start(prof, automatic=True)
        if made.stopped and not makers.waiting():
            speech.stop()
        while not made.stopped:
            made.waits = begun if begun["state"] == "failed" else speech.view(prof, t)
            if made.waits["state"] in ("ready", "none"):
                return
            if made.waits["state"] != "downloading":
                raise RushesError(
                    "missing_tool",
                    str(made.waits.get("message") or "The download of the speech model was stopped. Your footage is safe."),
                    fix="Try again.",
                )
            time.sleep(0.25)

    # -------------------------------------------------------------------------------- before the first storyboard

    @handle("serve start")
    async def start_ep(request: Request) -> Response:
        """What the start page shows of a project, and each choice as it is made (``rushes.serve.start``)."""
        t = take_dir(request.path_params["take"])
        if request.method == "GET":
            return _ok("serve start", await anyio.to_thread.run_sync(start_mod.view, t))
        body = await _small_body(request)
        if body.get("style") is not None:
            profile_of(body["style"] if isinstance(body["style"], str) else "?")
        return _ok("serve start", await anyio.to_thread.run_sync(start_mod.save, t, body))

    @handle("serve start")
    async def discard_ep(request: Request) -> Response:
        """Remove a project that never got a recording. ``mine``: the marks of files the asker itself was sending: they
        hold nothing up."""
        take = request.path_params["take"]
        t = take_dir(take)
        body = await _small_body(request)
        mine = body.get("mine", [])
        if set(body) - {"mine"} or not isinstance(mine, list) or not all(isinstance(m, str) for m in mine):
            raise RushesError("usage", "removing takes the marks of your own uploads, or nothing", fix='send {"mine": []}')
        await anyio.to_thread.run_sync(start_mod.discard, t, frozenset(mine))
        return _ok("serve start", {"take": take, "removed": True})

    @handle("serve speech")
    async def speech_ep(request: Request) -> Response:
        """The speech model: whether it is here, how large it is, how far its download is; POST fetches or stops it."""
        body = await _small_body(request) if request.method == "POST" else {}
        actions = set(body) - {"profile"}
        if len(actions) > 1 or actions - {"stop", "pause"} or any(not isinstance(body[key], bool) for key in actions):
            raise RushesError("usage", "Choose one speech download action.", fix="Send a profile with stop or pause.")
        prof = profile_of(body.get("profile") or request.query_params.get("profile"))
        take = request.query_params.get("take")
        t, run = run_dir(take, prof) if take else (None, None)

        def answer() -> dict:
            loaded = _load_profile(prof)
            if t is not None and run is not None:
                loaded = languages.saved(story_mod.speech_profile(t, loaded), t, run)
            if body.get("stop") is True:
                speech.stop()
            elif "pause" in body:
                speech.pause(loaded, body["pause"])
            elif request.method == "POST":
                speech.start(loaded)
            result = speech.view(loaded, t) | {"tools": _tools_missing(), "transcript": ""}
            if t is not None:
                from ..storyboard.read import material  # noqa: PLC0415

                found = material(t)
                sides = speech_model.transcripts(t, found)
                result["one"] = len(sides) == 1
                own = next((t / n for n in start_mod.TRANSCRIPTS if (t / n).is_file()), None)
                if own and own in sides.values() and all(sides.values()):
                    result["transcript"] = own.name
                elif own:
                    result["transcript_problem"] = (
                        "Rushes cannot tell which recording this transcript belongs to, so it will not use it."
                    )
            return result

        return _ok("serve speech", await anyio.to_thread.run_sync(answer))

    @handle("footage list")
    async def footage_ep(request: Request) -> Response:
        """What the panel shows before anybody is asked, and how far a file on its way is."""
        prof = profile_of(request.query_params.get("profile"))
        t, run = run_dir(request.path_params["take"], prof)
        part = request.query_params.get("part") or ""
        return _ok("footage list", await anyio.to_thread.run_sync(finder.view, t, run, prof, profile_dirs(), part))

    @handle("footage find")
    async def footage_find_ep(request: Request) -> Response:
        body = await _small_body(request)
        prof = profile_of(body.get("profile"))
        t, run = run_dir(request.path_params["take"], prof)
        return _ok("footage find", await anyio.to_thread.run_sync(finder.find, t, run, prof, profile_dirs(), body))

    @handle("footage use")
    async def footage_get_ep(request: Request) -> Response:
        body = await _small_body(request)
        prof = profile_of(body.get("profile"))
        t, run = run_dir(request.path_params["take"], prof)
        return _ok("footage use", await anyio.to_thread.run_sync(finder.get, t, run, prof, profile_dirs(), body), 202)

    @handle("serve media")
    async def found_ep(request: Request) -> Response:
        """The small picture or the preview of a search result, by its id. The browser never asks a library itself."""
        prof = profile_of(request.query_params.get("profile"))
        t, run = run_dir(request.path_params["take"], prof)
        key, what = (
            request.path_params["id"],
            {"picture.jpg": "picture", "preview.mp4": "preview"}.get(request.path_params["what"]),
        )
        missing = ("there is no preview of this one", "look at it on its own page")
        if what is None:
            raise _NotFound(*missing, plain=True)
        try:
            async with pictures_at_once:
                rel = await anyio.to_thread.run_sync(footage_find.look, t, run, key, what)
        except (RushesError, OSError):
            raise _NotFound(*missing, plain=True) from None
        kind = "image/jpeg" if what == "picture" else "video/mp4"
        return _send_beneath(t, rel, missing, {"Cache-Control": "private, max-age=3600"}, kind)

    @handle("project private")
    async def project_private_ep(request: Request) -> Response:
        body = await _small_body(request)
        prof = profile_of(body.get("profile"))
        t, _ = run_dir(request.path_params["take"], prof)
        if not isinstance(body.get("private"), bool):
            raise RushesError("usage", "private must be true or false", fix='send {"profile": "...", "private": true}')
        return _ok("project private", await anyio.to_thread.run_sync(projects.set_private, t, prof, body["private"]))

    @handle("storyboard approve")
    async def storyboard_approve_ep(request: Request) -> Response:
        take = request.path_params["take"]
        body = await _small_body(request)
        prof = profile_of(body.get("profile"))
        t, run = run_dir(take, prof)
        return _ok("storyboard approve", await anyio.to_thread.run_sync(story_mod.decide, t, run, prof, body, profile_dirs()))

    @handle("storyboard page")
    async def storyboard_page_ep(request: Request) -> Response:
        """Open a page at an address, or (``/shot``) cut the chosen part of it. Neither changes the storyboard."""
        body = await _small_body(request)
        prof = profile_of(request.query_params.get("profile") or body.get("profile"))
        t, _ = run_dir(request.path_params["take"], prof)
        do = story_mod.cut_page if request.url.path.endswith("/shot") else story_mod.open_page
        return _ok("storyboard page", await anyio.to_thread.run_sync(do, t, prof, profile_dirs(), body))

    @handle("storyboard page")
    async def storyboard_own_page_ep(request: Request) -> Response:
        """A screenshot of the person's own as the body, for a page that cannot be opened."""
        q = request.query_params
        prof = profile_of(q.get("profile"))
        t, _ = run_dir(request.path_params["take"], prof)
        raw = await _bounded_body(request, story_mod.pages.OWN_MOST, "the picture", 413)
        own = functools.partial(story_mod.own_page, t, prof, profile_dirs(), raw, q.get("address") or "", q.get("look") or "dark")
        return _ok("storyboard page", await anyio.to_thread.run_sync(own))

    @handle("serve media")
    async def page_picture_ep(request: Request) -> Response:
        t, key = take_dir(request.path_params["take"]), request.path_params["key"]
        missing = ("this page is not kept any more", "open its address again")
        if not story_mod.pages.ID.fullmatch(key):
            raise _NotFound(*missing, plain=True)
        return _send_beneath(t, f"{story_mod.pages.KEPT}/{key}/page.jpg", missing, {"Cache-Control": "no-store"}, "image/jpeg")

    LIGHT = {"Cache-Control": "private, max-age=3600"}  # the folder's name is the hash of what is in it

    def light_key(request: Request) -> tuple[Path, str]:
        t, key = take_dir(request.path_params["take"]), request.path_params["key"]
        if not story_mod.KEY.fullmatch(key):
            raise _NotFound(f"light copy {key!r}", "take the address from GET /api/takes/{take}/storyboard")
        return t, key

    @handle("serve media")
    async def light_ep(request: Request) -> Response:
        t, key = light_key(request)
        part = request.path_params["path"]
        missing = ("this light copy is not there yet", "it is made while the storyboard is made")
        if not story_mod.PART.fullmatch(part):
            raise _NotFound(*missing, plain=True)
        kind = mimetypes.guess_type(part)[0] or "application/octet-stream"
        kind = {"wav": "audio/wav", "webm": "video/webm"}.get(part.rsplit(".", 1)[-1], kind)
        return _send_beneath(t, f"_rushes/{story_mod.read.LOOK_DIR}/{key}/{part}", missing, LIGHT, kind)

    @handle("serve look-frame")
    async def look_frame_ep(request: Request) -> Response:
        """The uncomposited pictures for comparing looks in Review. No run is started."""
        take, prof = request.path_params["take"], profile_of(request.query_params.get("profile"))
        t, run = run_dir(take, prof)
        at = _float(request.query_params.get("at", "0"), "at")

        def build() -> dict:
            return media_mod.look_frame(root, history_mod.context(t, run, prof, profile_dirs())[0], at)

        try:
            async with heavy:
                data = await anyio.to_thread.run_sync(build)
        except media_mod.NotThere as e:
            raise _NotFound(e.message, e.fix, plain=True) from None
        result = _ok("serve look-frame", data)
        result.headers["Cache-Control"] = "private, no-store"
        return result

    @handle("serve live")
    async def live_plan_ep(request: Request) -> Response:
        """The edit as the studio plays it before it is rendered, and the changes that wait for the run."""
        take, prof = request.path_params["take"], profile_of(request.query_params.get("profile"))
        t, run = run_dir(take, prof)
        waiting = pickup.view(take, prof)
        if not in_run(run, "work/edl.json").is_file():
            return _ok("serve live", {"state": "none", "waiting": waiting})

        def build() -> dict:
            return plans.build(history_mod.context(t, run, prof, profile_dirs())[0])

        got = await anyio.to_thread.run_sync(build)
        if got.get("rev") and got["rev"] == request.query_params.get("rev"):
            got = {"state": "ready", "same": True, "rev": got["rev"], "making": got["making"]}
        return _ok("serve live", got | {"waiting": waiting})

    @handle("serve media")
    async def live_sound_ep(request: Request) -> Response:
        _, _, run = _media(request)
        name = request.path_params["name"]
        missing = ("the mix is not there yet", "wait for the audio step")
        if name not in ("mix", "mix_sfx", "voice_bus"):
            raise _NotFound(*missing, plain=True)
        return _send_beneath(run, f"work/{name}.wav", missing, {"Cache-Control": "no-store"}, "audio/wav")

    @handle("serve media")
    async def live_font_ep(request: Request) -> Response:
        """A font the captions are drawn with, by the address the live edit gave it: never by a path."""
        take_dir(request.path_params["take"])
        file = plans.fonts.get(request.path_params["key"])
        if file is None or not file.is_file():
            raise _NotFound("no such font", "take the address from GET /api/takes/{take}/live", plain=True)
        kind = "font/otf" if file.suffix.lower() == ".otf" else "font/ttf"
        return Response(await anyio.to_thread.run_sync(file.read_bytes), media_type=kind, headers=LIGHT)

    @handle("serve media")
    async def music_ep(request: Request) -> Response:
        """A track to hear before the music is decided: found by the profile, never by a path in the address."""
        take_dir(request.path_params["take"])
        prof, mood = profile_of(request.query_params.get("profile")), request.path_params["mood"]
        missing = ("no music for this", "choose another mood")
        if not asked_mod.MOOD.fullmatch(mood):
            raise _NotFound(*missing, plain=True)
        async with heavy:
            file = await anyio.to_thread.run_sync(asked_mod.track, prof, profile_dirs(), mood)
        if file is None:
            raise _NotFound(*missing, plain=True)
        kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        return _send_beneath(file.resolve().parent, file.resolve().name, missing, {"Cache-Control": "private, no-store"}, kind)

    @handle("serve media")
    async def type_font_ep(request: Request) -> Response:
        """The faces the large words are set in, for the storyboard: named by the pair and the size, never by a path."""
        missing = ("no such font", "take the pair from GET /storyboard")
        pair, level = type_draw.PAIRS.get(request.path_params["pair"]), request.path_params["level"]
        if pair is None or level not in ("small", "big"):
            raise _NotFound(*missing, plain=True)
        return _send_beneath(
            type_draw.FONTS, getattr(pair, level), missing, {"Cache-Control": "private, max-age=86400"}, "font/ttf"
        )

    @handle("serve media")
    async def light_still_ep(request: Request) -> Response:
        t, key = light_key(request)
        at = _float(request.query_params.get("at") or "0", "at")
        try:
            async with heavy:
                jpg = await anyio.to_thread.run_sync(story_mod.still, t, key, at)
        except (Refused, OSError, subprocess.SubprocessError):
            raise _NotFound("no picture there yet", "it is made while the storyboard is made", plain=True) from None
        return Response(jpg, media_type="image/jpeg", headers=LIGHT)

    # -------------------------------------------------------------------------------- events

    async def events_ws(ws: WebSocket) -> None:
        try:
            take = ws.path_params["take"]
            prof = profile_of(ws.query_params.get("profile"))
            _, run = run_dir(take, prof)
        except (_NotFound, RushesError):
            await ws.close(code=1008)
            return
        # accepted first: a browser is told the code only of a socket that was open (else it sees a plain failure)
        if not run.is_dir():  # never run with this profile: nothing to follow (reconnect after starting a run)
            await ws.accept()
            await ws.close(code=4404)
            return
        if sockets.get(run, 0) >= WS_PER_TAKE or sum(sockets.values()) >= WS_TOTAL:
            await ws.accept()
            await ws.close(code=1013)  # try again later
            return
        sockets[run] = sockets.get(run, 0) + 1
        try:
            await _events_socket(ws, run)
        finally:
            sockets[run] -= 1

    async def _events_socket(ws: WebSocket, run: Path) -> None:
        await ws.accept()
        path = run / "work" / "events.ndjson"
        async with anyio.create_task_group() as tg:

            async def watch() -> None:
                try:
                    while (await ws.receive())["type"] != "websocket.disconnect":
                        pass
                finally:
                    tg.cancel_scope.cancel()

            tg.start_soon(watch)
            try:
                await _follow(ws, path)
            except (WebSocketDisconnect, RuntimeError, OSError):
                pass
            tg.cancel_scope.cancel()

    # -------------------------------------------------------------------------------- new project (home page)

    @handle("profile list")
    async def profiles_ep(request: Request) -> Response:
        from ..profiles import list_profiles  # noqa: PLC0415

        rows = await anyio.to_thread.run_sync(list_profiles, profile_dirs())  # the dirs a run of this server searches
        level = await anyio.to_thread.run_sync(asked_mod.levels, {n: p for n, p, _d in rows}, profile_dirs())
        paths = {n: Path(p) for n, p, _d in rows}
        rows = [{"name": n, "description": str(d or ""), "level": level.get(n, "")} for n, _p, d in rows if n != "base"]
        rows = [r for r in rows if name_problem(r["name"]) is None]  # each one can be asked for
        if request.query_params.get("facts") == "1":
            facts = await anyio.to_thread.run_sync(drawn_from, paths)
            for row in rows:
                card = facts.get(row["name"], {})
                row.update(length=card.pop("length", 0), captionLock=card.pop("captionLock", ""), facts=card)
        return _ok("profile list", rows)

    drawn_kept: dict[str, tuple[int, dict]] = {}  # profile file -> (when it changed, what a card is drawn from)

    def drawn_from(paths: dict[str, Path]) -> dict[str, dict]:
        """The few settings a style's card is drawn from, the same as on the page of shared styles."""
        from ..hub import DRAWN, _facts  # noqa: PLC0415

        out = {}
        for name, path in paths.items():
            with contextlib.suppress(RushesError, ProfileError, OSError, ValueError):
                changed = path.stat().st_mtime_ns
                if (kept := drawn_kept.get(str(path))) is None or kept[0] != changed:
                    values = _load_profile(name).values
                    mode, lock = start_mod.subtitles(values)
                    fit = str(values.get("picture.fit") or "pad")
                    extra = {
                        "length": start_mod.own_length(values),
                        "captionLock": lock,
                        "captions.mode": mode,
                        "picture.fit": fit,
                        "camoverlay.style": values.get("camoverlay.style", "rounded") if values.get("camoverlay.enabled") else "",
                        "camoverlay.corner": values.get("camoverlay.corner", "auto"),
                    }
                    kept = drawn_kept[str(path)] = (changed, _facts(values, DRAWN) | extra)
                out[name] = dict(kept[1])
        return out

    def new_take_name(name: object) -> str:
        if not home.new_name_ok(name):
            raise RushesError(
                "usage",
                f"{name!r} is not a take folder name",
                fix="letters, digits, spaces, '.', '_' and '-', starting with a letter or digit, up to 128 characters, "
                "not ending in '.' or a space",
            )
        assert isinstance(name, str)
        if name.lower() in RESERVED_TAKES:
            raise RushesError("usage", f"{name!r} is a reserved name", fix="pick another name")
        return name

    @handle("serve take new")
    async def take_new_ep(request: Request) -> Response:
        body = await _small_body(request)
        unknown = sorted(set(body) - {"name", "exist_ok", "file"})
        if unknown:
            raise RushesError("usage", f"unknown field {unknown[0]!r}", fix='send {"name": "...", "exist_ok": false}')
        if "file" in body:  # named after a recording, always a new one
            if set(body) != {"file"} or not isinstance(body["file"], str) or len(body["file"]) > 1024:
                raise RushesError("usage", "file is the name of one recording", fix='send {"file": "beach.mp4"}')
            return _ok("serve take new", await anyio.to_thread.run_sync(start_mod.create, root, body["file"]), 201)
        name = new_take_name(body.get("name"))
        exist_ok = body.get("exist_ok", False)
        if not isinstance(exist_ok, bool):
            raise RushesError("usage", "exist_ok must be true or false", fix='send "exist_ok": true or false')
        try:
            path = confine(root, name)
        except Refused:
            raise RushesError("usage", f"{name!r} is not a take folder name", fix="pick another name") from None
        if home.is_link(root, name):
            raise RushesError("usage", f"{name!r} is a link", fix="pick another name")
        taken = RushesError(
            "locked", f"{name!r} already exists", fix='pick another name, or send "exist_ok": true to use the existing folder'
        )
        try:
            created = await anyio.to_thread.run_sync(home.mkdir_beneath, root, name)
        except home.Exists:
            raise taken from None
        if not created and not exist_ok:
            raise taken
        if created:
            await anyio.to_thread.run_sync(start_mod.seed, path)
        return _ok("serve take new", {"take": name, "path": str(path), "created": created}, 201 if created else 200)

    def open_take(take: str) -> home.Folder:
        """The take folder held open without following a link: 404 for a link (even one inside the root)."""
        take_dir(take)
        try:
            return home.Folder(root, take)
        except Refused:
            raise _NotFound(f"take {take!r}") from None

    @handle("serve take files")
    async def take_files_ep(request: Request) -> Response:
        take = request.path_params["take"]
        t = take_dir(take)
        with open_take(take):  # a link to a folder (inside the root or not) is not listed
            pass
        files, other = [], 0
        marks = await anyio.to_thread.run_sync(start_mod.upload_marks, t)
        for name, st in await anyio.to_thread.run_sync(guard.files_beneath, root, take):
            if not safe_name(name, spaces=True):
                continue  # hidden (.x.part uploads), odd names: never listed or counted
            ext = Path(name).suffix.lower()
            if ext in VIDEO_EXT | AUDIO_EXT:
                kind = "video" if ext in VIDEO_EXT else "audio"
                seen = await anyio.to_thread.run_sync(_probe, t / name)
                facts = {k: seen[k] for k in ("duration", "width", "height")}
                if name in marks:
                    facts["mark"] = marks[name]
                if seen.get("broken") or not st.st_size:
                    facts["broken"] = True  # it does not open: an unfinished copy, or no recording at all
                files.append({"name": name, "size": st.st_size, "mtime": round(st.st_mtime, 3), "kind": kind, **facts})
            else:
                other += 1
        return _ok("serve take files", {"take": take, "path": str(t), "files": files, "other": other})

    uploading = [0]
    reserved: dict[int, int] = {}  # device -> bytes promised to the uploads running on it (their Content-Length)
    admit = threading.Lock()  # check and add happen with no await between: two uploads never see the same free space
    resuming: set[tuple[str, str]] = set()  # (take, name) of the resumable uploads writing a chunk now

    def expire_uploads(folder: home.Folder, take: str) -> None:
        """Only remove stale, regular media partials outside an active transfer."""
        cutoff = time.time() - 7 * 86400
        with os.scandir(folder.fd if folder.fd is not None else folder.path) as entries:
            for entry in entries:
                if not entry.name.startswith(".") or not entry.name.endswith(".resume"):
                    continue
                name = entry.name[1:].removesuffix(".resume").partition("~")[0]
                if not home.new_name_ok(name):
                    continue
                if (take, name) in resuming or Path(name).suffix.lower() not in VIDEO_EXT | AUDIO_EXT:
                    continue
                with contextlib.suppress(OSError):
                    if entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_mtime < cutoff:
                        folder.remove(entry.name)

    def _upload_name(name: str) -> None:
        if not home.new_name_ok(name) or Path(name).suffix.lower() not in VIDEO_EXT | AUDIO_EXT:
            raise RushesError(
                "usage",
                f"{name!r} is not a video or audio file name",
                fix=f"a plain file name ending in one of {' '.join(sorted(VIDEO_EXT | AUDIO_EXT))}",
            )

    def _mark(request: Request) -> str:
        """``?mark=``: what tells the file being sent from another one of its name; "" when the sender does not say."""
        mark = request.query_params.get("mark", "")
        if mark and not start_mod.MARK.fullmatch(mark):
            raise RushesError("usage", "this mark cannot be used", fix="send 8 to 64 of the characters 0-9 and a-f")
        return mark

    @handle("serve upload")
    async def upload_status_ep(request: Request) -> Response:
        """How far a resumable upload got: ``offset`` bytes have arrived (send the rest from there); ``done`` when the
        file is in the take already, and ``there``: the name under which the very file ``mark`` stands for was sent."""
        take, name = request.path_params["take"], request.path_params["name"]
        _upload_name(name)
        mark = _mark(request)
        with open_take(take) as folder:
            try:
                expire_uploads(folder, take)
                offset = folder.partial_size(name, mark)
            except Refused:
                raise RushesError("locked", f"{home.Folder.resume_name(name)} is not a plain file", fix="remove it") from None
            done = folder.regular(name)
        there = {"there": start_mod.sent_before(take_dir(take), mark)} if mark else {}
        return _ok("serve upload", {"take": take, "file": name, "offset": offset, "done": done} | there)

    async def _resume_chunk(request: Request, take: str, name: str, length: int, header: str) -> Response:
        """One chunk of a resumable upload (#44): ``Content-Range: bytes S-E/T`` appends bytes S..E of a T-byte file
        to the kept partial; the last chunk publishes it under its name (never over a file). A chunk that does not
        start where the upload is gets 416 and the offset to send from; what arrived before a dropped connection is
        kept, so a retry (after GET of the same URL) goes on from there."""
        import re  # noqa: PLC0415

        m = re.fullmatch(r"bytes (\d{1,15})-(\d{1,15})/(\d{1,15})", header.strip())
        if not m:
            raise RushesError(
                "usage", f"Content-Range {header!r}", fix="bytes <first>-<last>/<total>, e.g. bytes 0-8388607/52428800"
            )
        first, last, total = (int(x) for x in m.groups())
        if last < first or last >= total or length != last - first + 1:
            raise RushesError(
                "usage",
                f"Content-Range {header!r} does not match a {length}-byte body",
                fix="send bytes first..last of the file, last below the total",
            )
        if total > cfg.upload_max:
            raise _Answer(
                413, "usage", f"{name} is too large (over {cfg.upload_max} bytes)", "copy it into the take folder instead"
            )
        key, mark = (take, name), _mark(request)
        if key in resuming or uploading[0] >= UPLOADS:
            raise _Answer(429, "usage", "another upload is running", "wait for it to finish, then send this chunk again")
        resuming.add(key)
        uploading[0] += 1
        try:
            with open_take(take) as folder:
                if folder.lexists(name):
                    raise RushesError(
                        "locked", f"{name} is already in {take}", fix="rename the file, or remove the one in the take folder"
                    )
                free = (await anyio.to_thread.run_sync(shutil.disk_usage, folder.path)).free
                dev = os.stat(folder.path).st_dev
                with admit:
                    if free - reserved.get(dev, 0) - (total - first) < UPLOAD_RESERVE:
                        raise _Answer(
                            507, "usage", f"not enough free disk space for {name}", "free some space on the take's disk"
                        )
                    reserved[dev] = reserved.get(dev, 0) + length
                try:
                    try:
                        temp, fd = await anyio.to_thread.run_sync(folder.open_resume, name, first, mark)
                    except home.Mismatch as e:
                        raise _Answer(
                            416, "usage", f"the upload of {name} is at byte {e.have}", f"send from byte {e.have}"
                        ) from None
                    except Refused:
                        raise RushesError(
                            "locked", f"{home.Folder.resume_name(name, mark)} is not a plain file", fix="remove it"
                        ) from None
                    got = 0
                    try:
                        try:
                            async for chunk in request.stream():
                                if got + len(chunk) > length:
                                    raise _Answer(
                                        400, "usage", "the body is longer than its Content-Length", "send the chunk as it is"
                                    )
                                if chunk:
                                    await anyio.to_thread.run_sync(home.write_all, fd, chunk)
                                    got += len(chunk)
                        except ClientDisconnect:
                            pass  # what arrived stays: the retry goes on from there
                        await anyio.to_thread.run_sync(os.fsync, fd)
                    finally:
                        os.close(fd)
                    if got != length:
                        raise _Answer(
                            400, "usage", f"the chunk ended after {got} of {length} bytes", f"send from byte {first + got}"
                        )
                    if last + 1 < total:
                        return _ok("serve upload", {"take": take, "file": name, "offset": last + 1, "size": total}, 202)
                    try:
                        await anyio.to_thread.run_sync(folder.publish, temp, name)  # removes the partial in every case
                    except home.Exists:
                        raise RushesError(
                            "locked", f"{name} is already in {take}", fix="rename the file, or remove the one in the take folder"
                        ) from None
                    await anyio.to_thread.run_sync(start_mod.remember, take_dir(take), name, mark)
                    return _ok("serve upload", {"take": take, "file": name, "size": total}, 201)
                finally:
                    with admit:
                        reserved[dev] -= length
        finally:
            uploading[0] -= 1
            resuming.discard(key)

    @handle("serve upload")
    async def upload_ep(request: Request) -> Response:
        take, name = request.path_params["take"], request.path_params["name"]
        if name in start_mod.TRANSCRIPTS:  # what was said, written down by the person: no speech model is needed
            raw = await _bounded_body(request, start_mod.TRANSCRIPT_MOST, "the transcript", 413)

            def put() -> bytes:
                folder_path = take_dir(take)
                files = [folder_path / n for n, _ in guard.files_beneath(root, take) if n[0] != "."]
                sides = speech_model.transcripts(folder_path, files)
                if len(sides) > 1:
                    raise RushesError(
                        "usage",
                        "Rushes cannot tell which recording this transcript belongs to, so it kept your files as they were.",
                    )
                seconds = _probe(next(iter(sides)))["duration"] if sides else None
                text = start_mod.transcript(raw, name, seconds)
                with open_take(take) as folder:
                    if any(folder.lexists(old) and not folder.regular(old) for old in start_mod.TRANSCRIPTS):
                        raise RushesError("locked", "The transcript in this project is a link.", fix="Remove the link by hand.")
                    temp, fd = folder.create_temp(name)
                    try:
                        home.write_all(fd, text)
                    finally:
                        os.close(fd)
                    for old in start_mod.TRANSCRIPTS:  # a corrected one takes the place of the one before
                        if folder.regular(old):
                            folder.remove(old)
                    folder.publish(temp, name)
                return text

            text = await anyio.to_thread.run_sync(put)
            return _ok("serve upload", {"take": take, "file": name, "size": len(text)}, 201)
        _upload_name(name)
        mark = _mark(request)
        n = request.headers.get("content-length")
        if n is None or not n.isascii() or not n.isdigit():
            raise _Answer(411, "usage", "an upload needs a Content-Length", "send the file as the body with its length")
        length = int(n)
        if not request.headers.get("content-range") or request.headers["content-range"].startswith("bytes 0-"):
            with open_take(take) as folder:
                expire_uploads(folder, take)
        if request.headers.get("content-range") is not None:
            return await _resume_chunk(request, take, name, length, request.headers["content-range"])
        if length > cfg.upload_max:
            raise _Answer(
                413, "usage", f"{name} is too large (over {cfg.upload_max} bytes)", "copy it into the take folder instead"
            )
        if uploading[0] >= UPLOADS:
            raise _Answer(429, "usage", "another upload is running", "wait for it to finish, then send this file again")
        uploading[0] += 1
        try:
            with open_take(take) as folder:
                if folder.lexists(name):
                    raise RushesError(
                        "locked", f"{name} is already in {take}", fix="rename the file, or remove the one in the take folder"
                    )
                free = (await anyio.to_thread.run_sync(shutil.disk_usage, folder.path)).free
                dev = os.stat(folder.path).st_dev
                with admit:
                    if free - reserved.get(dev, 0) - length < UPLOAD_RESERVE:
                        raise _Answer(
                            507, "usage", f"not enough free disk space for {name}", "free some space on the take's disk"
                        )
                    reserved[dev] = reserved.get(dev, 0) + length
                try:
                    temp, fd = await anyio.to_thread.run_sync(folder.create_temp, name)
                    try:
                        got = 0
                        try:
                            try:
                                async for chunk in request.stream():
                                    got += len(chunk)
                                    if got > length:
                                        raise _Answer(
                                            400, "usage", "the body is longer than its Content-Length", "send the file as it is"
                                        )
                                    if chunk:
                                        await anyio.to_thread.run_sync(home.write_all, fd, chunk)
                            except ClientDisconnect:
                                pass  # ends short: answered below (the client is gone)
                            if got != length:
                                raise _Answer(
                                    400, "usage", f"the upload ended after {got} of {length} bytes", "send the file again"
                                )
                            await anyio.to_thread.run_sync(os.fsync, fd)
                        finally:
                            os.close(fd)
                    except BaseException:
                        folder.remove(temp)
                        raise
                    try:
                        await anyio.to_thread.run_sync(folder.publish, temp, name)  # removes the temp in every case
                    except home.Exists:
                        raise RushesError(
                            "locked", f"{name} is already in {take}", fix="rename the file, or remove the one in the take folder"
                        ) from None
                    await anyio.to_thread.run_sync(start_mod.remember, take_dir(take), name, mark)
                finally:
                    with admit:
                        reserved[dev] -= length
        finally:
            uploading[0] -= 1
        return _ok("serve upload", {"take": take, "file": name, "size": got}, 201)

    @handle("serve example")
    async def example_ep(request: Request) -> Response:
        body = await _small_body(request)
        if body == {"interview": "progress"}:
            return _ok("serve example", interview.progress())
        if body == {"interview": "cancel"}:
            interview.cancel()
            return _ok("serve example", {"cancelled": True})
        if body == {"interview": "start"}:
            try:
                result = await anyio.to_thread.run_sync(interview.open, root)
            except (home.Exists, Refused):
                raise RushesError("locked", "The example project changed while it was opening.") from None
            if result is not None:
                return _ok("serve example", result, 201 if result.get("created") else 200)
        elif body:
            raise RushesError("usage", "unknown example request", fix='send {} or {"interview": "start"}')
        src = spec.example_source()
        if not (src / "take.mp4").is_file():
            raise NotImplementedError("the bundled sample take is not in this install")
        if home.is_link(root, SAMPLE_TAKE):
            raise RushesError("locked", f"{SAMPLE_TAKE} is a link", fix=f"remove {root / SAMPLE_TAKE} and try again")

        def copy() -> bool:
            new = home.mkdir_beneath(root, SAMPLE_TAKE)
            with home.Folder(root, SAMPLE_TAKE) as folder:
                if folder.regular("take.mp4"):
                    record, own = src / "take.mp4.json", root / SAMPLE_TAKE / "take.mp4"
                    if record.is_file() and not folder.lexists(record.name) and filecmp.cmp(src / "take.mp4", own, False):
                        home.copy_new(folder, record, record.name)  # a copy from before the sample had its record
                    return False  # already there: nothing else copied
                for name in ("take.mp4", "take.mp4.json", "transcript.json", "MANIFEST.md"):
                    if (src / name).is_file() and not folder.lexists(name):
                        home.copy_new(folder, src / name, name)
                if new:
                    start_mod.seed(root / SAMPLE_TAKE)
                return True

        try:
            created = await anyio.to_thread.run_sync(copy)
        except (home.Exists, Refused):
            raise RushesError(
                "locked", f"{SAMPLE_TAKE} exists and is not a folder", fix=f"remove {root / SAMPLE_TAKE} and try again"
            ) from None
        data = {"take": SAMPLE_TAKE, "path": str(root / SAMPLE_TAKE), "created": created}
        if body:
            data["fallback"] = True
        return _ok("serve example", data, 201 if created else 200)

    # -------------------------------------------------------------------------------- AI services

    def llm_section(value: str | None) -> tuple[str, dict, bool, bool]:
        """(profile, its [llm], whether the profile names its own provider, which then wins over the settings, and whether
        its own file does). Without a profile: what holds for all of them."""
        from .. import settings  # noqa: PLC0415
        from ..profiles import BUILTIN, load  # noqa: PLC0415

        prof = profile_of(value)
        p = load(prof if value else "builtin:base", extra=profile_dirs())
        shared = (str((BUILTIN / "base.toml").resolve()), str(settings.path()))
        keys = ("llm.provider", "llm.routing", "llm.frames", "llm.pins", "llm.services")
        sources = {p.source.get(key) for key in keys}
        return prof, p.section("llm"), not sources <= set(shared), bool(value) and str(p.path) in sources

    @handle("serve ai")
    async def ai_ep(request: Request) -> Response:
        from . import ai  # noqa: PLC0415

        asked = request.query_params.get("profile")
        prof, llm_cfg, own, here = await anyio.to_thread.run_sync(llm_section, asked)
        if request.query_params.get("job") == "copilot":
            return _ok("serve ai", {"copilot": await anyio.to_thread.run_sync(ai.copilot_available, llm_cfg)})
        got = await anyio.to_thread.run_sync(ai.services, llm_cfg, prof)
        can = bool(asked) and await anyio.to_thread.run_sync(ai.can_choose, prof, profile_dirs())
        return _ok("serve ai", {**got, "own": own, "here": here, "can_choose": can})

    @handle("serve ai choose")
    async def ai_choose_ep(request: Request) -> Response:
        from . import ai  # noqa: PLC0415

        body = await _small_body(request)
        if body.get("service") == "jobs" and set(body) == {"service", "jobs"}:
            await anyio.to_thread.run_sync(ai.choose_jobs, body["jobs"])
            return _ok("serve ai choose", {"service": "jobs"})
        unknown = sorted(set(body) - {"service", "model", "profile"})
        if unknown:
            raise RushesError("usage", f"unknown field {unknown[0]!r}", fix='send "service" and, for a provider, "model"')
        prof = checked_name(_text(body["profile"], "profile")) if "profile" in body else None  # never "for all" by mistake
        service, model = body.get("service"), body.get("model")
        known = ("none", *ai.TEST_SERVICES, *(("inherit",) if prof else ()))
        if service not in known:
            raise RushesError("usage", f"service {service!r}", fix=f'"service": one of {", ".join(known)}')
        if model is not None and (not isinstance(model, str) or len(model) > 200 or not model.isprintable()):
            raise RushesError("usage", "model is not a model name", fix="one line of text, at most 200 characters")
        model = (model or "").strip() or None
        if prof:
            off = await anyio.to_thread.run_sync(ai.choose_for, prof, profile_dirs(), service, model)
            return _ok("serve ai choose", {"service": service, "profile": prof, "off_too": off})
        await anyio.to_thread.run_sync(ai.choose, service, model)
        return _ok("serve ai choose", {"service": service})

    signing_in = threading.Lock()

    @handle("serve ai signin")
    async def ai_signin_ep(request: Request) -> Response:
        from . import ai  # noqa: PLC0415

        body = await _small_body(request)
        if not signing_in.acquire(blocking=False):
            raise _Answer(429, "usage", "A sign-in is running", "Finish it before starting another.")
        try:
            return _ok("serve ai signin", await anyio.to_thread.run_sync(ai.signin, body))
        finally:
            signing_in.release()

    ai_testing = threading.Lock()

    @handle("serve ai test")
    async def ai_test_ep(request: Request) -> Response:
        from . import ai  # noqa: PLC0415

        body = await _small_body(request)
        unknown = sorted(set(body) - {"service", "profile"})
        if unknown:
            raise RushesError("usage", f"unknown field {unknown[0]!r}", fix='send "service" and optionally "profile"')
        service = body.get("service")
        if service not in ai.TEST_SERVICES:
            raise RushesError("usage", f"service {service!r}", fix=f'"service": one of {", ".join(ai.TEST_SERVICES)}')
        prof, llm_cfg, *_ = await anyio.to_thread.run_sync(llm_section, body.get("profile"))
        if not ai_testing.acquire(blocking=False):
            raise _Answer(429, "usage", "another test is running", "wait for it to finish, then test again")
        try:
            return _ok("serve ai test", {**await anyio.to_thread.run_sync(ai.test, llm_cfg, service), "profile": prof})
        finally:
            ai_testing.release()

    shown = threading.Event()  # the studio's page drew itself since this server started

    @handle("serve studio shown")
    async def studio_shown_ep(request: Request) -> Response:
        """A page can load and stay empty (a script the browser refuses), so the studio says itself that it drew. The
        desktop app asks here: it gives the page no way to reach it."""
        if request.method == "POST":
            if body := await _small_body(request):
                raise RushesError("usage", f"unknown field {sorted(body)[0]!r}", fix="send {}")
            if not shown.is_set():
                shown.set()
                if cfg.supervised:
                    from . import warm  # noqa: PLC0415

                    warm.first_start()
        return _ok("serve studio shown", {"shown": shown.is_set()})

    @handle("serve studio choices")
    async def studio_choices(request: Request) -> Response:
        from . import choices  # noqa: PLC0415

        body = _parse(await _bounded_body(request, 5 << 20, "studio choices", 413))
        return _ok("serve studio choices", await anyio.to_thread.run_sync(choices.sync, root, body))

    # -------------------------------------------------------------------------------- first run and settings

    @handle("serve setup")
    async def setup_ep(request: Request) -> Response:
        projects = bool(await anyio.to_thread.run_sync(_takes, root, runs))
        status = await anyio.to_thread.run_sync(first_setup.status, projects, _loopback(request))
        if request.query_params.get("version") != "1":
            status = {key: status[key] for key in ("first", "done")}
        return _ok("serve setup", status)

    @handle("serve setup")
    async def setup_storage_ep(request: Request) -> Response:
        if not _loopback(request):
            raise _Answer(403, "usage", "Check folders on the computer running Rushes.", "Open Setup there.")
        if await _small_body(request):
            raise RushesError("usage", "The projects folder is set when Rushes starts.")
        return _ok("serve setup", await anyio.to_thread.run_sync(first_setup.storage, root))

    @handle("serve setup")
    async def setup_tools_ep(request: Request) -> Response:
        from .. import tools  # noqa: PLC0415

        if os.getenv("RUSHES_DESKTOP") and os.getenv("RUSHES_MANAGED") != "1":
            why = "The app can add these tools only to its current engine. A different engine is running."
            if request.method == "POST":
                raise RushesError("usage", why, fix="You can continue editing with the installed tools.")
            return _ok("serve setup", {"items": [], "guides": [why]})
        if request.method != "POST":
            return _ok("serve setup", await anyio.to_thread.run_sync(tools.best_plan))
        if not _loopback(request):
            raise _Answer(403, "usage", "Only the owner can install tools.", "Open Setup on that computer.")
        body = await _small_body(request)
        argv = ["tools", "install", "best", "--yes"]
        if body:
            if set(body) != {"runtimes"} or not local_models.available(True):
                raise RushesError("usage", "Choose the missing tools shown in Setup.")
            for runtime in tools.setup_runtimes(body["runtimes"]):
                argv.extend(("--setup-runtime", runtime))
        run = await anyio.to_thread.run_sync(runs.start, "setup", "tools", tools.user_data_dir() / "install", argv, False)
        return _ok("serve setup", run.view(), 202)

    @handle("serve setup")
    async def setup_done_ep(request: Request) -> Response:
        from .. import settings  # noqa: PLC0415

        if not _loopback(request):
            raise _Answer(403, "usage", "Only the owner can save setup.", "Open Setup on that computer.")
        body = await _small_body(request)
        if not body:  # Original studio client. Do not replace any of the owner's choices.
            await anyio.to_thread.run_sync(settings.write, {})
            state = await anyio.to_thread.run_sync(first_setup.read_state)
            body = {"revision": state["revision"], "step": state["step"], "finish": True, "source": "legacy"}
        try:
            result = await anyio.to_thread.run_sync(first_setup.save, body)
        except first_setup.Stale:
            raise _Answer(409, "locked", "Setup changed in another window.", "Review the newer choices and try again.") from None
        return _ok("serve setup", {"done": True} if body.get("source") == "legacy" else result)

    @handle("telemetry status")
    async def telemetry_ep(request: Request) -> Response:
        """`rushes telemetry status`; a POST decides first: ``enabled`` (on, off), ``seen`` (the notice was read) or
        ``reset`` (a new id)."""
        from .. import telemetry  # noqa: PLC0415

        if request.method == "POST":
            body = await _small_body(request)
            if set(body) - {"enabled", "seen", "reset"} or not all(isinstance(v, bool) for v in body.values()):
                raise RushesError("usage", "enabled, seen and reset are true or false", fix='send for example {"enabled": false}')

            def decide() -> None:
                if "enabled" in body:
                    telemetry.choose(body["enabled"])
                if body.get("reset"):
                    telemetry.reset()
                if body.get("seen") and telemetry.address():
                    telemetry.seen()

            await anyio.to_thread.run_sync(decide)
        return _ok("telemetry status", await anyio.to_thread.run_sync(telemetry.status))

    @handle("telemetry show")
    async def telemetry_report_ep(request: Request) -> Response:
        from .. import telemetry  # noqa: PLC0415

        kind, bodies = await anyio.to_thread.run_sync(telemetry.example)
        return _ok("telemetry show", {"kind": kind, "reports": [b.decode("ascii") for b in bodies]})

    @handle("serve hardware")
    async def hardware_ep(request: Request) -> Response:
        from .. import devices  # noqa: PLC0415

        return _ok("serve hardware", await anyio.to_thread.run_sync(devices.report))

    @handle("serve hardware")
    async def hardware_choose_ep(request: Request) -> Response:
        from .. import devices  # noqa: PLC0415

        body = await _small_body(request)
        unknown = sorted(set(body) - {"gpu", "worker", "reserve"})
        if unknown:
            raise RushesError("usage", f"unknown field {unknown[0]!r}", fix='send "gpu", "worker" and "reserve"')
        for k in ("gpu", "worker"):
            if body.get(k) is not None and not isinstance(body[k], bool):
                raise RushesError("usage", f"{k} must be true or false", fix=f'send "{k}": true or false')
        if body.get("reserve") not in (None, "run", "studio"):
            raise RushesError("usage", f"reserve {body['reserve']!r}", fix='"reserve": "run" or "studio"')

        def save() -> dict:
            devices.choose(gpu=body.get("gpu"), worker=body.get("worker"), reserve=body.get("reserve"))
            devices.hold_for_studio()
            return devices.report()

        return _ok("serve hardware", await anyio.to_thread.run_sync(save))

    @handle("serve hardware live")
    async def hardware_live_ep(request: Request) -> Response:
        from . import live  # noqa: PLC0415

        return _ok("serve hardware live", await anyio.to_thread.run_sync(live.sample, root))

    @handle("serve hardware release")
    async def hardware_release_ep(request: Request) -> Response:
        from .. import lease  # noqa: PLC0415

        if body := await _small_body(request):
            raise RushesError("usage", f"unknown field {sorted(body)[0]!r}", fix="send {}")
        return _ok("serve hardware release", await anyio.to_thread.run_sync(lease.release_everything))

    # -------------------------------------------------------------------------------- workers and sharing (#776)

    def _pair_error(e: Exception) -> RushesError:
        return RushesError("usage", str(e), fix="check the address and the code shown on the other computer")

    def worker_id(request: Request) -> str:
        wid = request.path_params["worker"]
        if not (wid.isalnum() and len(wid) <= 40):
            raise _Answer(404, "not_found", "no such device", "GET /api/workers lists them")
        return wid

    from .. import readiness  # noqa: PLC0415
    from .local_models import LocalModels  # noqa: PLC0415

    local_parts = readiness.Preparation(activate_if_idle=going.activate_if_idle)
    from . import hub_models  # noqa: PLC0415

    local_models = LocalModels(local_parts, speech)
    hub_work = hub_models.HubModels()

    @handle("serve local models")
    async def hub_models_ep(request: Request) -> Response:
        if not local_models.available(_loopback(request)):
            raise _Answer(403, "usage", "Choose local models on this computer.", "Open Settings on that computer.")
        body = await _small_body(request)
        name = checked_name(body.pop("profile")) if "profile" in body else profile_of(None)
        result = await anyio.to_thread.run_sync(hub_models.answer, hub_work, shared.get("on"), name, profile_dirs(), body)
        return _ok("serve local models", result)

    @handle("serve local models")
    async def local_models_ep(request: Request) -> Response:
        if not local_models.available(_loopback(request)):
            raise _Answer(403, "usage", "Choose local models on this computer.", "Open Settings on that computer.")
        if request.method == "GET" and request.query_params.get("progress") == "setup":
            return _ok("serve local models", local_models.progress(hub_work))
        if request.method == "GET" and request.query_params.get("progress") == "1":
            return _ok("serve local models", local_models.work.view())
        action = await _small_body(request) if request.method == "POST" else None
        prof = (
            checked_name(action.pop("profile"))
            if action is not None and "profile" in action
            else profile_of(request.query_params.get("profile"))
        )
        if action and "remove" in action and any(w["kind"] != "other" or w["count"] > 1 for w in going.view()["work"]):
            raise RushesError("locked", "Rushes is working now.", fix="Wait for the work to finish and try again.")
        result = await anyio.to_thread.run_sync(local_models.answer, prof, profile_dirs(), action)
        return _ok("serve local models", result)

    @handle("serve readiness")
    async def readiness_ep(request: Request) -> Response:
        wid = worker_id(request)
        ids = None
        if request.method == "POST":
            if not _loopback(request):
                raise _Answer(403, "usage", "Approve downloads on this computer.", "Open Hardware there.")
            body = await _small_body(request)
            pause = set(body) == {"pause"} and isinstance(body["pause"], bool)
            if pause or body in ({"stop": True}, {"remove": readiness.filters.ID}):
                if wid != "local":
                    raise RushesError("usage", "Do this on that computer.", fix="Open Hardware there.")
                if "remove" in body and any(w["kind"] != "other" for w in going.view()["work"]):
                    raise RushesError("usage", "Rushes is working now and may use them.", fix="Try again when it is done.")
                try:
                    if pause:
                        local_parts.pause(body["pause"])
                    else:
                        await anyio.to_thread.run_sync(local_parts.cancel if "stop" in body else local_parts.remove)
                except ValueError as e:
                    raise RushesError("usage", str(e), fix="Stop the download, then try again.") from e
                return _ok("serve readiness", await anyio.to_thread.run_sync(readiness.check, wid, local_parts, None))
            if set(body) != {"ids"} or not isinstance(body["ids"], list):
                raise RushesError("usage", "Choose only missing parts.", fix="Send an array of ids.")
            ids = body["ids"]
        try:
            result = await anyio.to_thread.run_sync(readiness.check, wid, local_parts, ids)
        except ValueError as e:
            raise RushesError("usage", str(e), fix="Check the computer and try again.") from e
        return _ok("serve readiness", result)

    @handle("serve sharing preparation")
    async def approval_ep(request: Request) -> Response:
        if not _loopback(request):
            raise _Answer(403, "usage", "Only the owner can approve downloads.", "Open Hardware there.")
        body = await _small_body(request)
        sharing = shared.get("on")
        if not sharing:
            raise RushesError("usage", "Sharing is off.", fix="Switch on Others may use this device first.")
        parts = sharing.worker.preparation
        if set(body) == {"automatic"} and isinstance(body["automatic"], bool):
            try:
                await anyio.to_thread.run_sync(parts.allow_all, body["automatic"])
            except ValueError as e:
                raise RushesError("bad_input", str(e), fix="Free some disk space, then switch it again.") from e
        elif set(body) == {"key", "allow"} and isinstance(body["allow"], bool):
            try:
                await anyio.to_thread.run_sync(parts.decide, body["key"], body["allow"])
            except ValueError as e:
                raise RushesError("usage", str(e), fix="Check the request again.") from e
        elif set(body) == {"stop"}:
            try:
                await anyio.to_thread.run_sync(parts.stop, body["stop"])
            except ValueError as e:
                raise RushesError("usage", str(e), fix="Check the request again.") from e
        else:
            raise RushesError("usage", "Invalid decision.", fix="Choose Allow or Not now.")
        return _ok("serve sharing preparation", sharing_state())

    @handle("serve workers")
    async def workers_ep(request: Request) -> Response:
        from .. import workers  # noqa: PLC0415

        return _ok(
            "serve workers",
            {
                "local": workers.local_name(),
                "workers": await anyio.to_thread.run_sync(workers.rows, request.query_params.get("only") == "paired"),
                "sharing": sharing_state(),
            },
        )

    @handle("serve workers search")
    async def workers_search_ep(request: Request) -> Response:
        from .. import discovery  # noqa: PLC0415

        await _small_body(request)
        return _ok("serve workers search", await anyio.to_thread.run_sync(discovery.search))

    def firewall_answer(request: Request, body: dict, on: bool) -> str | None:
        if ("allow" in body or "forget" in body) and not _loopback(request):
            raise _Answer(403, "usage", "Only the person at this device can allow this.", "Open Hardware there.")
        if "allow" not in body:
            return None
        shown = body.pop("allow")
        if on is not True or not isinstance(shown, str) or not shown:
            raise RushesError("usage", "Reload the page to see the current firewall question.")
        return shown

    @handle("serve workers pair")
    async def workers_pair_ep(request: Request) -> Response:
        from .. import workers  # noqa: PLC0415

        body = await _small_body(request)
        share = body.pop("share", False)
        allow = firewall_answer(request, body, share)
        if set(body) != {"address", "code"} or not all(isinstance(body[k], str) for k in body) or not isinstance(share, bool):
            raise RushesError("usage", "send the address and the code", fix='{"address": "...", "code": "123456"}')

        def pair() -> dict:
            started = False
            with sharing_lock:
                if share and "on" not in shared:
                    start_sharing(allow)
                    if firewall_stops():
                        asked = sharing_state()
                        if "waiting" not in shared:
                            shared.pop("firewall", None)
                        return {"worker": None, "pair": None, "sharing": asked}
                    started = "on" in shared
            try:
                entry = workers.pair(body["address"], body["code"], studio=True)
            except BaseException:
                if started:  # it was off before, and nobody is paired who could use it
                    stop_again()
                raise
            if share:
                set_sharing(True)  # the owner's switch in that dialog: kept for the next start
            keeper.nudge()
            made = {"both": bool(entry.get("link")), "reached": entry.get("reached")}
            row = workers.row(workers.config_of(entry["id"]), patient=True)
            return {"worker": row, "workers": workers.rows(), "pair": made, "sharing": sharing_state()}

        try:
            return _ok("serve workers pair", await anyio.to_thread.run_sync(pair))
        except workers.PairError as e:
            raise _pair_error(e) from e

    @handle("serve workers both")
    async def workers_both_ep(request: Request) -> Response:
        """The other direction for a pair made before: this owner's click. The other one's comes on that device."""
        from .. import workers  # noqa: PLC0415

        wid = worker_id(request)
        if body := await _small_body(request):
            raise RushesError("usage", f"unknown field {sorted(body)[0]!r}", fix="send {}")

        def both() -> dict:
            if workers.find(wid) is None:
                raise _Answer(404, "not_found", "that device is not paired here", "GET /api/workers lists them")
            sharing = set_sharing(True)
            if firewall_stops():
                return {"number": None, "state": "firewall", "workers": workers.rows(), "sharing": sharing}
            if not sharing["on"]:
                raise workers.PairError(sharing["error"] or "this device cannot be shared now")
            offer = workers.use_both_ways(wid)
            return {**offer, "workers": workers.rows(), "sharing": sharing}

        try:
            return _ok("serve workers both", await anyio.to_thread.run_sync(both))
        except workers.PairError as e:
            raise _pair_error(e) from e

    @handle("serve computer name")
    async def computer_name_ep(request: Request) -> Response:
        from .. import workers  # noqa: PLC0415

        wid = worker_id(request)
        body = await _small_body(request)
        name = body.get("name")
        if set(body) != {"name"} or not isinstance(name, str) or len(name) > 60 or not name.isprintable():
            raise RushesError("usage", "Use up to 60 printable characters.", fix="Send an empty name to reset it.")
        try:
            await anyio.to_thread.run_sync(workers.set_name, wid, name)
        except workers.PairError as e:
            raise _Answer(404, "not_found", str(e), "GET /api/workers lists them") from e
        keeper.nudge()
        return _ok("serve computer name", {"name": name})

    @handle("serve workers test")
    async def workers_test_ep(request: Request) -> Response:
        from .. import workers  # noqa: PLC0415

        wid = worker_id(request)
        if body := await _small_body(request):
            raise RushesError("usage", f"unknown field {sorted(body)[0]!r}", fix="send {}")

        def test() -> dict:
            t0 = time.monotonic()
            r = workers.row(workers.config_of(wid))
            ms = (time.monotonic() - t0) * 1000
            mem = max((d["memory_gb"] or 0 for d in r["devices"]), default=0) or None
            msg = {
                "ok": f"Answered in {ms:.0f} ms. No footage was sent."
                + (" Its graphics card is not known yet." if r["checking"] else ""),
                "busy": "It answers, but its GPU is busy now.",
                "update": r["why"],
            }.get(r["state"], f"It does not answer ({r['why']}).")
            return {"ok": r["state"] in ("ok", "busy"), "name": r["name"], "memory_gb": mem, "message": msg, "worker": r}

        try:
            return _ok("serve workers test", await anyio.to_thread.run_sync(test))
        except workers.PairError as e:
            raise _Answer(404, "not_found", str(e), "GET /api/workers lists them") from e

    @handle("serve workers device")
    async def workers_device_ep(request: Request) -> Response:
        from .. import workers  # noqa: PLC0415

        wid = worker_id(request)
        body = await _small_body(request)
        if set(body) != {"backend", "on"} or not isinstance(body["on"], bool) or not isinstance(body["backend"], str):
            raise RushesError("usage", "send the device and the choice", fix='{"backend": "cuda", "on": false}')
        if wid == workers.ENV_ID:
            raise RushesError("usage", "the device RUSHES_REMOTE_URL names is chosen as a whole", fix="POST /api/hardware")

        def switch() -> dict:
            workers.set_device(wid, body["backend"], body["on"])
            return {"workers": workers.rows()}

        try:
            return _ok("serve workers device", await anyio.to_thread.run_sync(switch))
        except workers.PairError as e:
            raise _Answer(404, "not_found", str(e), "GET /api/workers lists them") from e

    @handle("serve workers remove")
    async def workers_remove_ep(request: Request) -> Response:
        from .. import workers  # noqa: PLC0415

        wid = worker_id(request)
        if body := await _small_body(request):
            raise RushesError("usage", f"unknown field {sorted(body)[0]!r}", fix="send {}")
        if wid == workers.ENV_ID:
            raise RushesError("usage", "this device is named by RUSHES_REMOTE_URL", fix="unset it where Rushes starts")
        if not await anyio.to_thread.run_sync(workers.remove, wid):
            raise _Answer(404, "not_found", "no such device", "GET /api/workers lists them")
        return _ok("serve workers remove", {"workers": await anyio.to_thread.run_sync(workers.rows)})

    shared: dict[str, Any] = {}  # "on": the running `rushes.worker.Sharing`, "error": why it could not start
    sharing_lock = threading.Lock()
    from ..mesh import Keeper  # noqa: PLC0415

    keeper = Keeper()  # started with the server (`lifespan`)
    paired_news: list[dict] = []  # the last pair made with this computer, announced beside the switch

    def sharing_state() -> dict:
        from .. import lan  # noqa: PLC0415
        from ..copies import ABOUT  # noqa: PLC0415
        from ..worker import SHARE_ABOUT, share_folder, share_pairs  # noqa: PLC0415
        from . import share_again  # noqa: PLC0415

        s = shared.get("on")
        code = s.pairing.current() if s is not None else None
        pairs = s.pairs() if s is not None else share_pairs().pairs()
        news = paired_news[-1] if paired_news and any(p["id"] == paired_news[-1]["id"] for p in pairs) else None
        return {
            "on": s is not None,
            "address": s.url if s is not None else None,
            "code": lan.shown(code[0]) if code else None,
            "code_s": round(code[1]) if code else None,
            "about": SHARE_ABOUT,
            "jobs": s.jobs() if s is not None else 0,
            "error": shared.get("error"),
            "restored": s is not None and "restored" in shared,
            "waiting": s is None and "waiting" in shared,
            "pairs": pairs,
            "paired": news,
            "asks": s.pairing.asks() if s is not None else [],
            "declined": s is None and share_again.declined(share_folder()),
            "automatic": s.worker.preparation.standing() if s else False,
            "preparation": s.worker.preparation.snapshot() if s else None,
            "firewall": firewall_state(s),
            "copies": share_store().usage() | {"about": ABOUT},
        }

    store: dict[str, Any] = {}

    def share_store() -> Any:
        """The copies of footage paired devices sent (`rushes.copies`), with sharing on or off: what is in use the store
        reads from the disk, not from the worker."""
        from .. import copies  # noqa: PLC0415

        root = copies.share_root()
        if store.get("root") != root:  # one for as long as the studio is open: it notices when the clock is set
            store.update(root=root, store=copies.Store(root))
        return store["store"]

    def busy_here() -> str:
        """This device's own edit comes first: a run of this studio, whatever it uses, or one that holds the GPU."""
        from ..worker import OWN_EDIT, own_edit  # noqa: PLC0415

        if going.closed:
            return RESTARTS
        return OWN_EDIT if any(r.state == "running" and not r.exited for r in runs.list()) else own_edit()

    def firewall_state(s: Any) -> dict:
        """What the firewall was last seen to do, and whether another device has connected (the proof)."""
        from .. import firewall  # noqa: PLC0415

        answer, at = shared.get("firewall") or (None, 0.0)
        out = kept_out() if s is not None else []
        # who once got in proves nothing about a network that is public now, or about a device that gets no answer today
        reached = bool(getattr(s, "reached", False)) and not out and not (answer is not None and answer.stops)
        every = FIREWALL_LATER_S if reached else FIREWALL_AGAIN_S
        if s is not None and answer is not None and time.monotonic() - at > every:
            shared["firewall"] = (answer, time.monotonic())  # one look at a time, behind this answer

            def look() -> None:
                found = firewall.check(shared["host"], cfg.share_port).told()  # it is on already
                if shared.get("on") is s:
                    shared["firewall"] = (found, time.monotonic())
                    if found.state != answer.state:
                        keeper.nudge()  # the paired devices try to get through now

            threading.Thread(target=look, daemon=True, name="rushes-firewall").start()
        asks = answer is not None and answer.state == "ask" and not answer.unread and sys.platform == "win32"
        return {
            **(
                answer.public()
                if answer is not None
                else {"id": "", "state": None, "text": "", "steps": [], "command": "", "undo": ""}
            ),
            "scope": firewall.scope(cfg.share_port) if asks else "",
            "reached": reached,
            "kept_out": out,
            "permission": firewall.permitted(),
            **({"undo": shared["undo"]} if s is None and shared.get("undo") else {}),
        }

    def kept_out() -> list[str]:
        try:
            return keeper.files.kept_out()
        except OSError:  # it cannot be read now: the next look
            return []

    def forget_permission() -> dict:
        from .. import firewall  # noqa: PLC0415

        with sharing_lock:
            shared.pop("error", None)
            if shared.get("on") is None and not firewall.forget():
                shared["error"] = "The Windows permission is still there. To remove it, choose Yes when Windows asks."
        return sharing_state()

    def firewall_stops() -> bool:
        return "on" not in shared and "firewall" in shared and shared["firewall"][0].stops

    def stop_again() -> None:
        with sharing_lock:
            if s := shared.pop("on", None):
                s.stop()
            shared.pop("firewall", None)

    def start_sharing(shown: str | None = None) -> None:
        """Caller holds ``sharing_lock``. Every way to switch sharing on comes through here, so nothing listens before the
        firewall lets others in (Windows would ask about Python). ``shown`` is the question the person answered."""
        from .. import firewall, lan  # noqa: PLC0415
        from ..worker import Sharing, _share_host  # noqa: PLC0415

        notes: list[str] = []
        try:
            lan.require_pairing()
            shared["host"] = host = _share_host(cfg.share_host)
            answer = firewall.allow(host, cfg.share_port, shown) if shown else firewall.check(host, cfg.share_port)
            shared["firewall"] = (answer, time.monotonic())
            if answer.stops:
                shared["error"] = None
                return
            shared["on"] = s = Sharing.start(
                host=host, port=cfg.share_port, announce=answer.announce, show=notes.append, busy_check=busy_here
            )
        except (RuntimeError, OSError, ValueError) as e:
            shared["error"] = str(e)
            shared.pop("firewall", None)
        else:
            s.pairing.on_pair = paired_news.append
            shared["error"] = next((n for n in notes if "certificate" in n), None)

    def set_sharing(on: bool, allow: str | None = None) -> dict:
        """The owner's switch: what it is set to is kept for the next start."""
        from .. import firewall  # noqa: PLC0415
        from ..worker import share_folder  # noqa: PLC0415
        from . import share_again  # noqa: PLC0415

        with sharing_lock:
            for k in ("error", "restored"):
                shared.pop(k, None)
            if on:
                if "on" not in shared:
                    start_sharing(allow)
                elif allow:
                    answer = firewall.allow(shared["host"], cfg.share_port, allow, sharing=True)
                    shared["firewall"] = (answer, time.monotonic())
            else:
                shared.pop("waiting", None)
                if s := shared.pop("on", None):
                    s.stop()
                if before := shared.pop("firewall", None):
                    shared["undo"] = before[0].undo  # how to take back a permission the person gave in a terminal
            try:
                if s := shared.get("on"):
                    share_again.remember(share_folder(), s.server.server_address[0])
                elif not on:
                    share_again.forget(share_folder())
            except OSError as e:
                shared["error"] = f"this choice could not be saved for the next start ({e.strerror or e})"
        keeper.nudge()  # the devices this one is paired with learn it now
        return sharing_state()

    def share_again_now() -> bool:
        """One try to bring sharing back as the owner left it; whether to try again later."""
        from ..worker import share_folder  # noqa: PLC0415
        from . import share_again  # noqa: PLC0415

        with sharing_lock:
            if "on" in shared:
                return False
            wanted, why = share_again.why_not(share_folder(), cfg.share_host)
            if wanted and why is None:
                start_sharing()
            elif why:
                shared["error"] = why
                shared.pop("firewall", None)
            if wanted and "on" not in shared:
                shared["waiting"] = True
                return True
            if shared.pop("waiting", None) and not wanted:
                shared.pop("error", None)
                shared.pop("firewall", None)
            if "on" in shared:
                shared["restored"] = True
            return False

    def keep_sharing(closing: threading.Event) -> None:
        from .share_again import PAUSES  # noqa: PLC0415

        last = None
        for pause in itertools.chain(PAUSES, itertools.repeat(PAUSES[-1])):
            if closing.wait(pause) or not share_again_now():
                break
            why = shared.get("error") or ("the firewall keeps other devices out" if firewall_stops() else None)
            if why != last:
                last = why
                log(f"sharing is not on again yet: {why}")
        if "restored" in shared:
            log("sharing was on before and is on again")

    @handle("serve sharing")
    async def sharing_ep(request: Request) -> Response:
        if request.method == "GET":
            return _ok("serve sharing", await anyio.to_thread.run_sync(sharing_state))  # it imports the worker
        body = await _small_body(request)
        on = body.get("on")
        allow = firewall_answer(request, body, on)
        forget = on is False and body == {"on": False, "forget": True}
        if not isinstance(on, bool) or not (forget or body == {"on": on}):
            raise RushesError("usage", "send on: true or false", fix='{"on": true}')
        if forget:
            return _ok("serve sharing", await anyio.to_thread.run_sync(forget_permission))
        return _ok("serve sharing", await anyio.to_thread.run_sync(set_sharing, on, allow))

    @handle("serve sharing code")
    async def sharing_code_ep(request: Request) -> Response:
        from .. import lan  # noqa: PLC0415

        if body := await _small_body(request):
            raise RushesError("usage", f"unknown field {sorted(body)[0]!r}", fix="send {}")
        s = shared.get("on")
        try:
            if s is None:
                lan.require_pairing()
                raise RushesError("usage", "switch on Others may use this device first", fix='POST /api/sharing {"on": true}')
            s.show_code()
        except RuntimeError as e:
            raise _Answer(503, "missing_tool", str(e), "Restart Rushes after installing.") from e
        return _ok("serve sharing code", sharing_state())

    @handle("serve sharing copies clear")
    async def sharing_copies_ep(request: Request) -> Response:
        from .. import copies  # noqa: PLC0415

        if not _loopback(request):
            raise _Answer(403, "usage", "Only the person at this device can clear the copies.", "Open Hardware there.")
        if body := await _small_body(request):
            raise RushesError("usage", f"unknown field {sorted(body)[0]!r}", fix="send {}")

        def clear() -> dict:
            try:
                done = share_store().clear()
            except OSError as e:
                raise RushesError("bad_input", f"cannot look at the copies ({e.strerror or e})", fix="Try again.") from e
            return sharing_state() | {"cleared": done | {"said": copies.said(done)}}

        return _ok("serve sharing copies clear", await anyio.to_thread.run_sync(clear))

    @handle("serve sharing pair remove")
    async def sharing_pair_remove_ep(request: Request) -> Response:
        from .. import mesh  # noqa: PLC0415

        pid = request.path_params["pair"]
        if body := await _small_body(request):
            raise RushesError("usage", f"unknown field {sorted(body)[0]!r}", fix="send {}")
        s = shared.get("on")

        def remove() -> bool:
            return s.remove_pair(pid) if s is not None else mesh.end(mesh.Files.at(), pair=pid)

        if not (pid.isalnum() and len(pid) <= 40) or not await anyio.to_thread.run_sync(remove):
            raise _Answer(404, "not_found", "no such pair", "GET /api/sharing lists them")
        return _ok("serve sharing pair remove", sharing_state())

    @handle("serve sharing pair answer")
    async def sharing_pair_answer_ep(request: Request) -> Response:
        """The owner's answer to a paired device that asks for the other direction (`rushes.lan.Pairing.ask`)."""
        from .. import lan  # noqa: PLC0415

        pid = request.path_params["pair"]
        body = await _small_body(request)
        if set(body) != {"allow"} or not isinstance(body["allow"], bool):
            raise RushesError("usage", "send allow: true or false", fix='{"allow": true}')
        s = shared.get("on")
        try:
            if s is None:
                raise lan.PairingRefused("that question is no longer open: ask again on the other device")
            await anyio.to_thread.run_sync(s.pairing.answer, pid, body["allow"])
        except lan.PairingRefused as e:
            raise RushesError("usage", str(e), fix="GET /api/sharing lists the open ones") from e
        return _ok("serve sharing pair answer", sharing_state())

    checking = threading.Lock()

    @handle("serve setup check")
    async def setup_check_ep(request: Request) -> Response:
        from .. import devices  # noqa: PLC0415
        from . import ai  # noqa: PLC0415

        if body := await _small_body(request):
            raise RushesError("usage", f"unknown field {sorted(body)[0]!r}", fix="send {}")
        if not checking.acquire(blocking=False):
            raise _Answer(429, "usage", "another check is running", "wait for it to finish, then check again")
        try:
            return _ok("serve setup check", await anyio.to_thread.run_sync(devices.check, ai.check_row))
        finally:
            checking.release()

    doctoring = threading.Lock()

    @handle("serve doctor")
    async def doctor_ep(request: Request) -> Response:
        """Return the CLI verdict without local paths or network diagnostics."""
        from ..cli import call  # noqa: PLC0415

        if not doctoring.acquire(blocking=False):
            raise _Answer(429, "usage", "the check is running", "wait for it to finish")
        try:
            env, _rc = await anyio.to_thread.run_sync(call, ["doctor"])
        finally:
            doctoring.release()
        error = env["error"]
        report = None
        if error and error["kind"] != "missing_tool":
            error = RushesError(error["kind"], "The check failed.", fix="Run rushes doctor on the server.").as_dict()
        else:
            tools = env["data"]["caps"]["tools"]
            report = {"caps": {"tools": {name: True if tools.get(name) else None for name in ("ffmpeg", "ffprobe")}}}
        data = {"ok": env["ok"], "report": report, "error": error, "warnings": []}
        return _ok("serve doctor", data)

    # -------------------------------------------------------------------------------- UI

    async def placeholder(request: Request) -> Response:
        return HTMLResponse(_PLACEHOLDER)

    routes = [
        Route("/api/contract", contract_ep),
        Route("/api/profile/questions", profile_questions_ep),
        Route("/api/profile/preview", profile_preview_ep, methods=["POST"]),
        Route("/api/profile/preview/{id}", profile_preview_state_ep, methods=["GET"]),
        Route("/api/hardware/live", hardware_live_ep, methods=["GET"]),
        Route("/api/profile/draft", profile_draft_ep, methods=["POST"]),
        Route("/api/profile/save", profile_save_ep, methods=["POST"]),
        Route("/api/look/video/{name}", look_read_ep, methods=["PUT"]),
        Route("/api/look/picture", look_picture_ep, methods=["POST"]),
        Route("/api/look/save", look_save_ep, methods=["POST"]),
        Route("/api/ai", ai_ep),
        Route("/api/ai/signin", ai_signin_ep, methods=["POST"]),
        Route("/api/ai/test", ai_test_ep, methods=["POST"]),
        Route("/api/ai/choose", ai_choose_ep, methods=["POST"]),
        Route("/api/studio/shown", studio_shown_ep, methods=["GET", "POST"]),
        Route("/api/studio/choices", studio_choices, methods=["POST"]),
        Route("/api/setup", setup_ep, methods=["GET"]),
        Route("/api/setup", setup_done_ep, methods=["POST"]),
        Route("/api/setup/storage", setup_storage_ep, methods=["POST"]),
        Route("/api/setup/tools", setup_tools_ep, methods=["GET", "POST"]),
        Route("/api/setup/check", setup_check_ep, methods=["POST"]),
        Route("/api/telemetry", telemetry_ep, methods=["GET", "POST"]),
        Route("/api/telemetry/report", telemetry_report_ep, methods=["GET"]),
        Route("/api/doctor", doctor_ep),
        Route("/api/hardware", hardware_ep, methods=["GET"]),
        Route("/api/hardware", hardware_choose_ep, methods=["POST"]),
        Route("/api/hardware/release", hardware_release_ep, methods=["POST"]),
        Route("/api/local-models/hub", hub_models_ep, methods=["POST"]),
        Route("/api/local-models", local_models_ep, methods=["GET", "POST"]),
        Route("/api/workers", workers_ep, methods=["GET"]),
        Route("/api/workers", workers_pair_ep, methods=["POST"]),
        Route("/api/workers/search", workers_search_ep, methods=["POST"]),
        Route("/api/workers/{worker}/readiness", readiness_ep, methods=["GET", "POST"]),
        Route("/api/sharing/preparation", approval_ep, methods=["POST"]),
        Route("/api/workers/{worker}/name", computer_name_ep, methods=["POST"]),
        Route("/api/workers/{worker}/both", workers_both_ep, methods=["POST"]),
        Route("/api/workers/{worker}/test", workers_test_ep, methods=["POST"]),
        Route("/api/workers/{worker}/device", workers_device_ep, methods=["POST"]),
        Route("/api/workers/{worker}/remove", workers_remove_ep, methods=["POST"]),
        Route("/api/sharing", sharing_ep, methods=["GET", "POST"]),
        Route("/api/sharing/code", sharing_code_ep, methods=["POST"]),
        Route("/api/sharing/copies/clear", sharing_copies_ep, methods=["POST"]),
        Route("/api/sharing/pairs/{pair}/remove", sharing_pair_remove_ep, methods=["POST"]),
        Route("/api/sharing/pairs/{pair}/answer", sharing_pair_answer_ep, methods=["POST"]),
        Route("/api/takes", takes_ep, methods=["GET"]),
        Route("/api/takes", take_new_ep, methods=["POST"]),
        Route("/api/takes/example", example_ep, methods=["POST"]),
        Route("/api/speech", speech_ep, methods=["GET", "POST"]),
        Route("/api/profiles", profiles_ep),
        Route("/api/profiles/{profile}/explain", profile_explain_ep),
        Route("/api/profiles/{profile}/history", profile_history_ep),
        Route("/api/profiles/{profile}/restore", profile_restore_ep, methods=["POST"]),
        Route("/api/profiles/{profile}/learn", profile_learn_ep, methods=["GET", "POST"]),
        Route("/api/profiles/{profile}/notes", profile_notes_ep, methods=["POST"]),
        Route("/api/takes/{take}/files", take_files_ep),
        Route("/api/takes/{take}/start", start_ep, methods=["GET", "POST"]),
        Route("/api/takes/{take}/discard", discard_ep, methods=["POST"]),
        Route("/api/takes/{take}/name", project_name_ep, methods=["POST"]),
        Route("/api/takes/{take}/delete", project_delete_ep, methods=["POST"]),
        Route("/api/takes/{take}/restore", project_restore_ep, methods=["POST"]),
        Route("/api/takes/{take}/hide", project_hide_ep, methods=["POST"]),
        Route("/api/trash", trash_ep),
        Route("/api/takes/{take}/upload/{name}", upload_ep, methods=["PUT"]),
        Route("/api/takes/{take}/upload/{name}", upload_status_ep, methods=["GET"]),
        Route("/api/takes/{take}/status", status_ep),
        Route("/api/takes/{take}/run", run_ep, methods=["POST"]),
        Route("/api/takes/{take}/rerun", rerun_ep, methods=["POST"]),
        Route("/api/runs", runs_ep),
        Route("/api/runs/{run_id}", run_get_ep),
        Route("/api/runs/{run_id}/cancel", _control("cancel"), methods=["POST"]),
        Route("/api/runs/{run_id}/pause", _control("pause"), methods=["POST"]),
        Route("/api/runs/{run_id}/resume", _control("resume"), methods=["POST"]),
        WebSocketRoute("/api/events/{take}", events_ws),
        Route("/api/takes/{take}/review-pack", review_pack_ep),
        Route("/api/takes/{take}/style-match", style_match_ep),
        Route("/api/takes/{take}/feedback", feedback_get_ep, methods=["GET"]),
        Route("/api/takes/{take}/feedback", feedback_post_ep, methods=["POST"]),
        Route("/api/takes/{take}/feedback/apply", feedback_apply_ep, methods=["POST"]),
        Route("/api/takes/{take}/feedback/parse", feedback_parse_ep, methods=["POST"]),
        Route("/api/takes/{take}/thread", thread_get_ep, methods=["GET"]),
        Route("/api/takes/{take}/thread", thread_say_ep, methods=["POST"]),
        Route("/api/takes/{take}/versions", versions_ep),
        Route("/api/takes/{take}/versions/compare", versions_compare_ep),
        Route("/api/takes/{take}/versions/{n}/revert", versions_revert_ep, methods=["POST"]),
        Route("/api/takes/{take}/outputs", outputs_ep),
        Route("/api/takes/{take}/export", export_ep, methods=["POST"]),
        Route("/api/takes/{take}/export/{id}", export_state_ep),
        Route("/api/takes/{take}/frames", frames_ep),
        Route("/api/takes/{take}/compare", compare_ep),
        Route("/api/takes/{take}/keep", keep_ep, methods=["GET", "POST"]),
        Route("/api/takes/{take}/signoff", signoff_status_ep),
        Route("/api/takes/{take}/signoff/{group}", signoff_ep, methods=["POST"]),
        Route("/api/takes/{take}/qa", qa_ep),
        Route("/api/takes/{take}/open", open_ep, methods=["POST"]),
        Route("/api/takes/{take}/storyboard", storyboard_ep, methods=["GET"]),
        Route("/api/takes/{take}/storyboard/plugin/{beat}", storyboard_plugin_ep, methods=["GET"]),
        Route("/api/takes/{take}/storyboard/edits", storyboard_edits_ep, methods=["POST"]),
        Route("/api/takes/{take}/edits", edits_ep, methods=["GET"]),
        Route("/api/takes/{take}/edits", edits_step_ep, methods=["POST"]),
        Route("/api/takes/{take}/live", live_plan_ep, methods=["GET"]),
        Route("/api/takes/{take}/look-frame", look_frame_ep, methods=["GET"]),
        Route("/api/takes/{take}/edits/compare", edits_compare_ep, methods=["GET"]),
        Route("/api/takes/{take}/storyboard/numbers", storyboard_numbers_ep, methods=["POST"]),
        Route("/api/takes/{take}/shorts", shorts_ep, methods=["GET", "POST"]),
        Route("/api/takes/{take}/storyboard/make", storyboard_make_ep, methods=["POST"]),
        Route("/api/takes/{take}/storyboard/approve", storyboard_approve_ep, methods=["POST"]),
        Route("/api/takes/{take}/storyboard/page", storyboard_page_ep, methods=["POST"]),
        Route("/api/takes/{take}/storyboard/page/shot", storyboard_page_ep, methods=["POST"]),
        Route("/api/takes/{take}/storyboard/page/own", storyboard_own_page_ep, methods=["PUT"]),
        Route("/api/takes/{take}/footage", footage_ep, methods=["GET"]),
        Route("/api/takes/{take}/footage/find", footage_find_ep, methods=["POST"]),
        Route("/api/takes/{take}/footage/get", footage_get_ep, methods=["POST"]),
        Route("/api/takes/{take}/private", project_private_ep, methods=["POST"]),
        Route("/media/{take}/@found/{id}/{what}", found_ep, methods=["GET"]),
        Route("/api/takes/{take}/data/{name}", data_ep),
        # before /media/{take}/{profile}/...: "source" in the profile place is the take's own files
        Route("/media/{take}/source/{name}", source_ep, methods=["GET", "HEAD"]),
        Route("/media/{take}/source/{name}/poster.jpg", source_poster_ep, methods=["GET", "HEAD"]),
        # "@" starts no profile name, so this never hides one
        Route("/media/{take}/@font/{key}", live_font_ep),
        Route("/media/{take}/{profile}/@sound/{name}.wav", live_sound_ep),
        Route("/media/{take}/@music/{mood}", music_ep, methods=["GET", "HEAD"]),
        Route("/media/{take}/@type/{pair}/{level}", type_font_ep, methods=["GET", "HEAD"]),
        Route("/media/{take}/@page/{key}.jpg", page_picture_ep),
        Route("/media/{take}/@light/{key}/still.jpg", light_still_ep),
        Route("/media/{take}/@light/{key}/{path:path}", light_ep, methods=["GET", "HEAD"]),
        Route("/media/{take}/{profile}/master", master_ep),
        Route("/media/{take}/{profile}/draft", draft_ep),
        Route("/media/{take}/{profile}/preview/{path:path}", preview_ep),
        Route("/media/{take}/{profile}/live/{stage}.jpg", live_ep),
        Route("/media/{take}/{profile}/live/{stage}/{k}.jpg", kept_frame_ep),
        Route("/media/{take}/{profile}/file/{name}", file_ep),
        Route("/media/{take}/{profile}/beforeafter/{stage}", beforeafter_ep),
        Route("/media/{take}/{profile}/keep/{view}", keep_picture_ep),
    ]
    from .looks import Looks  # noqa: PLC0415
    from .shared import SignIn  # noqa: PLC0415 - the hub's client only where the studio is
    from .shared import routes as hub_routes

    looks = Looks(runs)
    signing = SignIn()
    routes += hub_routes(handle, _small_body, _ok, _json, take_dir, runs, profile_dirs, cfg.account, going, looks, _file, signing)
    from .plugins import routes as plugin_routes  # noqa: PLC0415
    from .plugins import taste as plugin_taste
    from .setup_movie import routes as movie_routes
    from .updates import routes as update_routes  # noqa: PLC0415

    routes += movie_routes(handle, _small_body, _ok, _loopback, _Answer, _file, root, profile_dirs, local_models.work)
    routes += plugin_routes(handle, _small_body, _ok, _loopback, _Answer, _file, root, runs, profile_dirs)
    routes += update_routes(handle, _small_body, _ok, _loopback, _Answer, take_dir, cfg.ui_dir, going, runs)

    def downloads() -> int:
        there = [local_parts, *([s.worker.preparation] if (s := shared.get("on")) else [])]
        # A storyboard waiting for speech already counts as work.
        speech_only = speech.downloading() and not makers.waiting()
        return int(speech_only) + sum(p.downloading() for p in there)

    going.sources += [
        ("feedback", pickup.count_going),  # before edits so a handoff cannot fall between the two counts
        ("edit", lambda: sum(not r.done.is_set() for r in runs.list())),
        ("storyboard", makers.count_going),
        ("download", downloads),
        ("other", lambda: int(packing.locked())),
        ("device", lambda: s.jobs() + s.receiving() if (s := shared.get("on")) else 0),
    ]
    for ext, kind in WEB_TYPES.items():
        mimetypes.add_type(kind, ext)
    if cfg.ui_dir is not None and (cfg.ui_dir / "index.html").is_file():
        routes.append(Mount("/", StaticFiles(directory=cfg.ui_dir, html=True), name="ui"))
    else:
        routes.append(Route("/", placeholder))

    def cleanup() -> None:
        empty_trash(root)
        readiness.filters.tidy()
        # A new take can have a partial upload before it has a _rushes folder.
        with contextlib.suppress(OSError):
            for entry in root.iterdir():
                if not safe_name(entry.name, spaces=True):
                    continue
                with contextlib.suppress(OSError, Refused), home.Folder(root, entry.name) as folder:
                    expire_uploads(folder, entry.name)

    async def periodic_cleanup() -> None:
        while True:
            await anyio.sleep(TRASH_EVERY_S)
            await anyio.to_thread.run_sync(cleanup, abandon_on_cancel=True)

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):  # noqa: ANN202
        from .. import copies, devices, lease  # noqa: PLC0415

        try:  # hardware.reserve = "studio": from now until the studio closes
            await anyio.to_thread.run_sync(devices.hold_for_studio)
        except ProfileError as e:
            log(f"WARNING: {e}; the GPU is not reserved for the studio")
        await anyio.to_thread.run_sync(cleanup)
        closing = threading.Event()
        if cfg.share_again:
            threading.Thread(target=keep_sharing, args=(closing,), daemon=True, name="rushes-share-again").start()
            keeper.start()
        # old copies go while sharing is off, too; while it is on its worker sees to them
        tidier = copies.Tidier(lambda: None if "on" in shared else share_store(), log).start()
        threading.Thread(target=tidier.once, daemon=True, name="rushes-copies-start").start()

        def stop_services() -> None:
            closing.set()
            hub_work.stop()
            local_models.work.stop()
            tidier.stop()
            keeper.stop()
            lease.release_all_of(lease.STUDIO)

        async with anyio.create_task_group() as tg:
            tg.start_soon(periodic_cleanup)
            yield
            end = runs.shutdown(stop_services, makers.shutdown, speech.stop, finder.shutdown, looks.shutdown, signing.shutdown)
            tg.cancel_scope.cancel()
        while pickup.count_going() and (left := end - time.monotonic()) > 0:
            await anyio.sleep(min(left, pickup_mod.LOOK_S))

    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.runs, app.state.makers, app.state.going, app.state.pickup = runs, makers, going, pickup
    app.add_middleware(Gate, going=going, refuse=lambda: _err("serve", "locked", RESTARTS, "wait a moment, then try again", 503))
    app.add_middleware(Guard, cfg=cfg)
    return app


def empty_trash(root: Path) -> int:
    """Delete every trashed project under ``root`` past its undo window; the bytes freed. One bad take does not stop
    the others."""
    freed = 0
    try:
        takes = projects.takes_under(root)
    except OSError as e:
        print(f"rushes serve: could not look for trashed projects: {e}", file=sys.stderr)
        return 0
    for t in takes:
        try:
            freed += projects.purge(t)["bytes"]
        except (OSError, RushesError) as e:
            print(f"rushes serve: could not empty the trash of {t.name}: {e}", file=sys.stderr)
    return freed


async def _follow(ws: WebSocket, path: Path) -> None:
    """Send every complete line of ``path`` from the top, then follow it. A truncated or replaced file (a new run)
    is sent again from its top: the new run_start (seq 0) tells the client to reset."""
    pos, head, buf, skipping = 0, b"", b"", False
    while True:
        try:
            if os.path.realpath(path) != str(path):  # a symlink (anywhere): not followed
                raise FileNotFoundError(path)
            st = path.stat()
            with open(path, "rb") as f:
                first = f.readline(WS_MAX_LINE)
                if head and (st.st_size < pos or first != head):
                    pos, head, buf, skipping = 0, b"", b"", False  # truncated by a new run: its run_start has a new run id
                if not head and first.endswith(b"\n"):
                    head = first
                f.seek(pos)
                chunk = f.read(WS_MAX_LINE)  # bounded per read; a backlog drains over the next polls
        except FileNotFoundError:
            chunk = b""
        if chunk:
            pos += len(chunk)
            *lines, buf = (buf + chunk).split(b"\n")
            for line in lines:
                if skipping:  # the tail of a dropped runaway line
                    skipping = False
                    continue
                if line.strip():
                    text = line.decode("utf-8", errors="replace")
                    if os.getenv("RUSHES_DESKTOP") and "pip install" in text:
                        with contextlib.suppress(ValueError):
                            text = json.dumps(_desktop_help(json.loads(text)))
                    await ws.send_text(text)
            if len(buf) > WS_MAX_LINE:
                buf, skipping = b"", True  # a runaway partial line: dropped up to its newline
        if len(chunk) < WS_MAX_LINE:
            await anyio.sleep(FOLLOW_POLL_S)


def _kind(name: str) -> str:
    """video | image | audio | json | text | other, by extension."""
    ext = Path(name).suffix.lower()
    for kind, exts in (("video", VIDEO_EXT), ("image", IMAGE_EXT), ("audio", AUDIO_EXT), ("json", {".json"}), ("text", TEXT_EXT)):
        if ext in exts:
            return kind
    return "other"


def _media_type(name: str) -> str:
    """Text as text/plain and JSON as JSON (never rendered as a page; nosniff comes from the guard), media by type,
    anything else (HTML and SVG included) as application/octet-stream."""
    kind = _kind(name)
    if kind in ("text", "json"):
        return f"{'application/json' if kind == 'json' else 'text/plain'}; charset=utf-8"
    if kind == "other":
        return "application/octet-stream"
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def _send_beneath(run: Path, rel: str, missing: tuple[str, str], headers: dict, media_type: str) -> Response:
    """Send ``run/rel`` from one descriptor opened without following a link in any part of ``rel``: that descriptor
    is what is streamed (a part swapped for a link after the check is never followed, and the path is never opened
    again). A link, a folder or a missing file is 404."""
    try:
        fd = guard.open_beneath(run, rel)
    except Refused:
        raise _NotFound(*missing, plain=True) from None
    return FdResponse(fd, media_type, headers)


def _read_at(fd: int, n: int, pos: int) -> bytes:
    if hasattr(os, "pread"):
        return os.pread(fd, n, pos)
    os.lseek(fd, pos, os.SEEK_SET)  # Windows: one reader per descriptor, so seek + read is safe
    return os.read(fd, n)


class FdResponse(Response):
    """A file sent from an open descriptor, which it always closes (every path: a full send, a range, HEAD, a bad or
    unsatisfiable Range, a client gone). One ``bytes=a-b`` / ``a-`` / ``-n`` range answers 206; an unsatisfiable
    one 416; several answer 206 in parts (``multipart/byteranges``). The whole file is sent for an If-Range that no
    longer matches, and for more than ``most_ranges`` or overlapping ranges (RFC 9110 allows ignoring Range). ETag and
    Last-Modified as Starlette's FileResponse makes them."""

    chunk = 64 * 1024
    most_ranges = 16

    def __init__(self, fd: int, media_type: str, headers: dict | None = None):
        import hashlib  # noqa: PLC0415
        from email.utils import formatdate  # noqa: PLC0415

        self.fd = fd
        st = os.fstat(fd)
        self.size = st.st_size
        super().__init__(None, 200, headers, media_type)
        etag = hashlib.md5(f"{st.st_mtime}-{st.st_size}".encode(), usedforsecurity=False).hexdigest()
        self.headers.setdefault("etag", f'"{etag}"')
        self.headers.setdefault("last-modified", formatdate(st.st_mtime, usegmt=True))
        self.headers["accept-ranges"] = "bytes"

    def _range(self, header: str | None) -> tuple[int, int] | None | bool:
        """(start, end) inclusive; None for the whole file; False when unsatisfiable."""
        if not header or not header.startswith("bytes=") or "," in header:
            return None
        a, _, b = header[6:].strip().partition("-")
        try:
            if a == "":
                n = int(b)
                return (max(0, self.size - n), self.size - 1) if n > 0 and self.size else False
            start = int(a)
            end = int(b) if b else self.size - 1
        except ValueError:
            return None
        if start < 0 or start >= self.size or end < start:
            return False
        return start, min(end, self.size - 1)

    def _several(self, header: str) -> list[tuple[int, int]]:
        """The ranges of ``bytes=a-b,c-d``, in order; [] when one is bad, too many are asked for or two overlap."""
        parts = header.removeprefix("bytes=").split(",")
        if not header.startswith("bytes=") or len(parts) > self.most_ranges:
            return []
        found = [self._range(f"bytes={part.strip()}") for part in parts]
        ranges = sorted(r for r in found if isinstance(r, tuple))
        if len(ranges) != len(parts) or any(b[0] <= a[1] for a, b in itertools.pairwise(ranges)):
            return []
        return ranges

    async def _send_bytes(self, send, start: int, end: int) -> bool:  # noqa: ANN001
        """Send ``start``..``end``; False when the file has become shorter."""
        while start <= end:
            data = await anyio.to_thread.run_sync(_read_at, self.fd, min(self.chunk, end - start + 1), start)
            if not data:
                return False
            start += len(data)
            await send({"type": "http.response.body", "body": data, "more_body": True})
        return True

    async def _send_parts(self, send, ranges: list[tuple[int, int]], head: bool) -> None:  # noqa: ANN001
        """Answer several ranges as one ``multipart/byteranges`` body."""

        mark, kind = secrets.token_hex(13), self.headers["content-type"]
        tops = [
            f"--{mark}\r\nContent-Type: {kind}\r\nContent-Range: bytes {a}-{b}/{self.size}\r\n\r\n".encode("latin-1")
            for a, b in ranges
        ]
        last = f"--{mark}--".encode("latin-1")
        length = sum(len(top) + b - a + 1 + 2 for top, (a, b) in zip(tops, ranges, strict=True)) + len(last)
        self.headers["content-type"] = f"multipart/byteranges; boundary={mark}"
        self.headers["content-length"] = str(length)
        await send({"type": "http.response.start", "status": 206, "headers": self.raw_headers})
        if not head:
            for top, (a, b) in zip(tops, ranges, strict=True):
                await send({"type": "http.response.body", "body": top, "more_body": True})
                if not await self._send_bytes(send, a, b):
                    break
                await send({"type": "http.response.body", "body": b"\r\n", "more_body": True})
        await send({"type": "http.response.body", "body": b"" if head else last, "more_body": False})

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        try:
            hdrs = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            same = hdrs.get("if-range") in (None, self.headers["etag"], self.headers["last-modified"])
            asked = hdrs.get("range") if same else None
            if asked and "," in asked and (ranges := self._several(asked)):
                await self._send_parts(send, ranges, scope.get("method") == "HEAD")
                return
            rng = self._range(asked)
            if rng is False:
                self.status_code = 416
                self.headers["content-range"] = f"bytes */{self.size}"
                self.headers["content-length"] = "0"
                start, end = 0, -1
            elif rng is None:
                start, end = 0, self.size - 1
                self.headers["content-length"] = str(self.size)
            else:
                start, end = rng
                self.status_code = 206
                self.headers["content-range"] = f"bytes {start}-{end}/{self.size}"
                self.headers["content-length"] = str(end - start + 1)
            await send({"type": "http.response.start", "status": self.status_code, "headers": self.raw_headers})
            if scope.get("method") == "HEAD" or self.status_code == 416:
                await send({"type": "http.response.body", "body": b"", "more_body": False})
                return
            pos = start
            while pos <= end:
                n = min(self.chunk, end - pos + 1)
                data = await anyio.to_thread.run_sync(_read_at, self.fd, n, pos)
                if not data:
                    break
                pos += len(data)
                await send({"type": "http.response.body", "body": data, "more_body": pos <= end})
            if pos <= end or start > end:
                await send({"type": "http.response.body", "body": b"", "more_body": False})
        finally:
            os.close(self.fd)


def _kept_frames(run: Path, events: Path, stage: str) -> list[dict]:
    """The kept live frames of ``stage`` in the run's latest events (``frame`` events with ``kept``), oldest first,
    each only while its file is still there."""
    out: list[dict] = []
    if not events.is_file():
        return out
    with open(events, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if not isinstance(e, dict):
                continue
            if e.get("type") == "run_start":
                out = []  # one run per file, but a truncated-and-rewritten file starts over
            elif e.get("type") == "frame" and e.get("stage") == stage and isinstance(e.get("kept"), int):
                out.append(
                    {"k": e["kept"], "seq": e.get("seq"), "t_out": e.get("t_out"), "piece": e.get("piece"), "kind": e.get("kind")}
                )
    return [x for x in out if _regular_beneath(run, f"work/live/{stage}/{x['k']}.jpg")]


def _regular_beneath(base: Path, rel: str) -> bool:
    try:
        os.close(guard.open_beneath(base, rel))
    except Refused:
        return False
    return True


def _is_json(content_type: str | None) -> bool:
    """The media type is exactly application/json (parameters such as charset allowed)."""
    return (content_type or "").split(";", 1)[0].strip().lower() == "application/json"


def _navigation(headers: dict[str, str]) -> bool:
    """A browser page load (not a fetch, a <video> or an <img>)."""
    mode = headers.get("sec-fetch-mode")
    if mode is not None:
        return mode == "navigate"
    return "text/html" in headers.get("accept", "")


def _loopback(request: Request) -> bool:
    """Whether the person is at this computer: connected from it, and not passed on by a proxy that runs on it."""
    try:
        return (
            request.client is not None
            and not guard.passed_on(request.headers)
            and ipaddress.ip_address(request.client.host).is_loopback
        )
    except ValueError:
        return False


def launch_folder(path: Path) -> None:
    """Open ``path`` in the OS file manager on this machine: an argument list, never a shell."""
    cmd = {"darwin": ["open"], "win32": ["explorer"]}.get(sys.platform, ["xdg-open"])
    subprocess.Popen(
        [*cmd, str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
    )  # noqa: S603


def _inside(base: Path, *parts: str) -> Path | None:
    """``confine`` for listings: the resolved path, or None when it leaves ``base`` (then it is left out)."""
    try:
        return confine(base, *parts)
    except Refused:
        return None


def _takes(root: Path, runs: Runs) -> list[dict]:
    out = []
    hidden_paths = hidden_mod.hidden_set()
    for entry in sorted(root.iterdir()) if root.is_dir() else []:
        if not safe_name(entry.name, spaces=True):
            continue
        d = _inside(root, entry.name)  # a take folder that is a symlink out of the root is not listed
        if d is None or not d.is_dir():
            continue
        media = []
        for p in sorted(d.iterdir()):
            q = _inside(d, p.name) if p.suffix.lower() in VIDEO_EXT | AUDIO_EXT else None
            if q is not None and q.is_file():  # a linked file outside the take is not probed or listed
                media.append(p)
        videos = [p.name for p in media if p.suffix.lower() in VIDEO_EXT]
        linked = leads_out(d / "_rushes")
        rr = None if linked else _inside(d, "_rushes")
        names = sorted(p.name for p in rr.iterdir() if name_problem(p.name) is None) if rr is not None and rr.is_dir() else []
        runs_dirs = {n: od for n in names if (od := _inside(rr, n)) is not None and od.is_dir()}
        profiles = list(runs_dirs)
        begun = start_mod.name_of(d) if rr is not None else None
        if not videos and not profiles and not begun and not linked:
            continue
        rows = []
        for prof, od in runs_dirs.items():
            live = runs.live_for(od)
            master = _inside(od, "out/master.mp4")
            if master and not master.is_file():
                master = None
            state = _saved_state(od)
            rows.append(
                {
                    "profile": prof,
                    "outdir": str(od),
                    "status": _state(od, state) if state is not None else "none",
                    "master": master is not None,
                    "checks": _master_checks(od, master, state) if master and state else None,
                    "draft": bool((f := _inside(od, "work/draft/draft.mp4")) and f.is_file()),
                    "running": live.run_id if live else None,
                    "storyboard": bool((f := _inside(od, "work/storyboard/proposal.json")) and f.is_file()),
                    "updated": _updated(od),
                    **({"length": _probe(master)["duration"]} if master else {}),
                    **_named(entry.name, od),
                }
            )
        ingest = next((f for od in runs_dirs.values() if (f := _inside(od, "work/ingest.json")) and f.is_file()), None)
        srcs = _sources(media, ingest)
        out.append(
            {
                "take": entry.name,
                "path": str(d),
                "videos": videos,
                "sources": srcs,
                "profiles": profiles,
                "runs": rows,
                "hidden": str(d.resolve()) in hidden_paths,
                **({"name": begun["name"], "name_source": begun["source"], "updated": begun["updated"]} if begun else {}),
                **({"note": f"Its _rushes folder {LINKED}"} if linked else {}),
            }
        )
    return out


def _tools_missing() -> str:
    """What this computer lacks so that no video can be made at all, in words; empty when nothing does."""
    if all(shutil.which(x) for x in ("ffmpeg", "ffprobe")):
        return ""
    return "Rushes needs FFmpeg to read and make videos, and it is not on this computer."


def _named(take: str, od: Path) -> dict:
    """The run's display name (#256): ``name``, ``name_source`` (manual, title or take), the video's ``title``."""
    n = projects.display_name(take, od)
    return {"name": n["name"], "name_source": n["source"], "title": n["title"]}


_PROBES = media_mod._LRU(2048)  # (path, size, mtime) -> probe summary: listing many takes stays cheap, memory bounded


def _probe(p: Path) -> dict:
    st = p.stat()
    key = (str(p), st.st_size, st.st_mtime_ns)
    if (hit := _PROBES.get(key)) is not None:
        return hit
    from ..media import audio_streams, fps_of, video_stream  # noqa: PLC0415

    try:
        pr = media_mod.probe_file(p)  # ffprobe with a timeout, capped output, at most a few at once
        vs = video_stream(pr)
        info = {
            "duration": round(float(pr.get("format", {}).get("duration") or 0), 3) or None,
            "audio": len(audio_streams(pr)),
        }
        size = (vs.get("width"), vs.get("height")) if vs else (None, None)
        if vs and any(abs(int(x.get("rotation") or 0)) % 180 == 90 for x in vs.get("side_data_list") or []):
            size = size[::-1]  # as it is shown: a phone held upright writes a lying picture and a turn
        info |= (
            {"width": size[0], "height": size[1], "fps": round(fps_of(vs), 3)}
            if vs
            else {"width": None, "height": None, "fps": None}
        )
    except RushesError:  # too slow: listed without its numbers this time, tried again next time
        return {"duration": None, "width": None, "height": None, "fps": None, "audio": None}
    except Exception:  # noqa: BLE001 (an unreadable file is listed without its numbers)
        info = {"duration": None, "width": None, "height": None, "fps": None, "audio": None, "broken": True}
    _PROBES.put(key, info)
    return info


def guess_role(name: str, is_video: bool) -> str | None:
    n = name.lower()
    for role in ("cam", "screen", "program"):
        if n.startswith(role):
            return role
    return None if is_video else "audio"


def _sources(media: list[Path], ingest: Path | None) -> list[dict]:
    """Every video and audio file of a take with its role: from the run's work/ingest.json when ingest ran (main, cam,
    audio, with the sync offset), else guessed from the file name (cam*, screen*, program*; the largest other video is
    main). Numbers from ffprobe, cached per file."""
    roles: dict[str, str] = {}
    offsets: dict = {}
    video_delays: dict = {}
    if ingest is not None:
        try:
            ing = jload(ingest)
            for role, key in (("main", "main"), ("cam", "cam"), ("audio", "audio_file")):
                if ing.get(key):
                    roles[(ing.get("originals") or {}).get(key, Path(ing[key]).name)] = role
            offsets = ing.get("offsets") or {}
            video_delays = ing.get("video_delays") or {}
        except ValueError:
            pass
    vids = [p for p in media if p.suffix.lower() in VIDEO_EXT]
    if not roles:
        rest = [p for p in vids if guess_role(p.name, True) is None]
        if rest:
            roles[max(rest, key=lambda p: p.stat().st_size).name] = "main"
    out = []
    for p in media:
        role = roles.get(p.name) or guess_role(p.name, p.suffix.lower() in VIDEO_EXT)
        row = {"file": p.name, "role": role, "size": p.stat().st_size, "from": "ingest" if p.name in roles and ingest else "name"}
        row |= {k: v for k, v in _probe(p).items() if k != "broken"}
        if role in offsets:
            row["offset"] = offsets[role]
        if role in video_delays:
            delay = video_delays[role] or {}
            row["video_delay_ms"] = delay.get("video_delay_ms", 0)
            row["video_delay_source"] = delay.get("source", "none")
        out.append(row)
    return out


def _updated(od: Path) -> float | None:
    """When the run folder last changed (epoch seconds): its state.json, else the folder itself."""
    p = _inside(od, "state.json")
    try:
        return round((p if p is not None and p.is_file() else od).stat().st_mtime, 3)
    except OSError:
        return None


def _master_checks(od: Path, master: Path, state: dict) -> dict | None:
    """Only count a report for the video it checked. A render alone leaves the previous QA stage in state."""
    report = _inside(od, "out/qa.json")
    if not report or not report.is_file():
        return None
    try:
        stages = state["stages"]
        render, qa = stages["render"], stages["qa"]
        if render["status"] != "done" or qa["status"] not in ("done", "failed"):
            return None
        if not render["at"] or not qa["at"] or qa["at"] < render["at"]:
            return None
        if report.stat().st_mtime_ns < master.stat().st_mtime_ns:
            return None
        # A failed check keeps the previous successful check's input record.
        if qa["status"] == "done" and (recorded := (qa.get("inputs") or {}).get("out/master.mp4")):
            from ..pipeline import run_file_fp  # noqa: PLC0415

            if recorded != run_file_fp(od, state.get("files") or {}, master, "qa"):
                return None
        result = jload(report)
        gates = result["gates"]
        if not isinstance(gates, dict) or not gates or not all(isinstance(ok, bool) for ok in gates.values()):
            return None
        if not all(isinstance(result.get(key, []), list) for key in ("failed", "warned")):
            return None
        warned = set(result.get("warned", []))
        misses = {k for k, ok in gates.items() if not ok}
        failed = misses - warned
        if not warned <= misses or len(warned) != len(result.get("warned", [])):
            return None
        if "failed" in result and (set(result["failed"]) != failed or len(result["failed"]) != len(failed)):
            return None
        if result["pass"] is not (not failed) or (not failed and qa["status"] != "done"):
            return None
        return {"passed": len(gates) - len(misses), "warned": len(warned), "failed": len(failed)}
    except (OSError, KeyError, AttributeError, ValueError, TypeError, RecursionError):
        return None


def _saved_state(od: Path) -> dict | None:
    p = _inside(od, "state.json")
    if p is None or not p.is_file():
        return None
    try:
        return jload(p)
    except (OSError, ValueError):
        return None


def _state(od: Path, state: dict | None = None) -> str:
    if state is None:
        state = _saved_state(od)
    if state is None:
        return "none"
    stages = state.get("stages", {})
    # A newer render supersedes the old final check, including a failure.
    render, qa = stages.get("render", {}), stages.get("qa", {})
    if render.get("status") == "done" and qa.get("status") == "failed" and qa.get("at") and qa["at"] < (render.get("at") or ""):
        stages = {k: v for k, v in stages.items() if k != "qa"}
    if any(v.get("status") == "failed" for v in stages.values()):
        return "failed"
    if any(v.get("status") == "held" for v in stages.values()):
        return "waiting"  # for its person: a sign-off or the storyboard
    return "done" if (f := _inside(od, "out/master.mp4")) and f.is_file() else "partial"


async def _bounded_body(request: Request, limit: int, what: str, status: int = 400) -> bytes:
    """The request body, refused as soon as it is known to pass ``limit`` bytes (Content-Length, or while it streams):
    never buffered past ``limit + 1``. ``status`` 413 answers with that status instead of 400."""
    msg, fix = f"{what} is too large (over {limit} bytes)", "send ids, votes and short notes only"
    too_big: Exception = _Answer(413, "usage", msg, fix) if status == 413 else RushesError("usage", msg, fix=fix)
    n = request.headers.get("content-length")
    if n is not None and (not n.isdigit() or int(n) > limit):
        raise too_big
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk[: limit + 1 - len(buf)]  # never more than limit + 1 bytes held
        if len(buf) > limit:
            raise too_big
    return bytes(buf)


async def _body(request: Request) -> dict:
    return _parse(await request.body())


FIREWALL_AGAIN_S = 30.0  # while no other computer gets in, the firewall is read again this often
FIREWALL_LATER_S = 300.0  # ... and this often once one did: the network may be another one, or public, by now
SMALL_BODY = 64 << 10  # a JSON body of the new-project endpoints: names and flags only
TABLE_BODY = 5 << 20  # a table of 2 MB as JSON text, for a picture of numbers


async def _small_body(request: Request) -> dict:
    """``_body`` for the endpoints that take a few short fields: 413 past SMALL_BODY bytes, never read whole."""
    return _parse(await _bounded_body(request, SMALL_BODY, "the request body", 413))


def _parse(raw: bytes) -> dict:
    if not raw.strip():
        return {}
    try:
        body = json.loads(raw)
    except ValueError:
        raise RushesError("usage", "the request body is not JSON", fix="send a JSON object") from None
    if not isinstance(body, dict):
        raise RushesError("usage", "the request body must be a JSON object", fix="send a JSON object")
    return body


def _text(v: object, name: str) -> str:
    if not isinstance(v, str):
        raise RushesError("usage", f"{name} must be a string", fix=f'"{name}": "..."')
    return v


def _list(v: object, name: str) -> list[str]:
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise RushesError("usage", f"{name} must be a list of strings", fix=f'"{name}": ["..."]')
    return v


def _stage(s: object, names: list[str]) -> str:
    if s not in names:
        raise RushesError("usage", f"unknown stage {s!r}", fix=f"use one of: {' '.join(names)}")
    return s  # type: ignore[return-value]


def _float(v: str | None, name: str) -> float:
    try:
        x = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise RushesError("usage", f"{name} must be a number of seconds", fix=f"?{name}=12.5") from None
    if not (x >= 0 and x < 1e7):
        raise RushesError("usage", f"{name} out of range", fix=f"?{name}=12.5")
    return x


def _int(v: str | None, default: int, lo: int, hi: int, name: str) -> int:
    if v is None:
        return default
    try:
        x = int(v)
    except ValueError:
        raise RushesError("usage", f"{name} must be an integer", fix=f"?{name}={default}") from None
    if not lo <= x <= hi:
        raise RushesError("usage", f"{name} must be {lo}-{hi}", fix=f"?{name}={default}")
    return x


_PLACEHOLDER = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Rushes</title>
<meta name="color-scheme" content="dark light">
<style>body{{font:15px/1.5 system-ui,sans-serif;max-width:40rem;margin:3rem auto;padding:0 1rem}}</style>
</head><body>
<h1>The studio pages are missing</h1>
<p>The local API is running. Ask the server owner to
<a href="{firstaid.INSTALL_PAGE}#from-git">build the studio pages</a> and restart Rushes.</p>
</body></html>
"""
