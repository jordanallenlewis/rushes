"""The projects of this device, answered to its paired ones (ADR 0027, docs/design/plans/mesh-projects.md).

A request comes in on the port that shares this device (`rushes.worker`), over TLS and with a pair's token, under
``/v1/projects``. `Holder.serve` checks, in this order: the owner's permission for that pair, the route
(`rushes.serve.mesh_table`), the project, the limits. Then the studio's own handler answers in this process, through a
router that holds only the routes that pass. Nothing is copied and nobody but this device writes.

- ``GET /v1/projects`` says which contract this is, the Rushes version, whether the projects are open to the caller and,
  when they are, what the studio can do and the list. Every pair may ask it; without the permission it says no more than that.
- ``/v1/projects/api/…`` and ``/v1/projects/media/…`` are the studio's own addresses. Answers are whole and bounded: a
  file comes in pieces of at most `PIECE` bytes (``Range``).
- ``GET /v1/projects/api/events/{take}`` streams the events of a run, one JSON object a line: ``{"event": …}``, an empty
  line every few seconds, and ``{"close": <code>}`` at the end.

A project is known by its folder's exact name. One the owner keeps on this device (`Kept`), one hidden from the list, and
a link do not exist for a paired device, whatever route it asks.

Invariants:
- Without the owner's yes a paired device sees no project, and taking it back ends playback and events. Test: tests/test_mesh_projects.py::test_permission_is_read_every_time
- A project kept here, a hidden one, a link and another spelling do not exist. Test: tests/test_mesh_projects.py::test_a_project_kept_here_does_not_exist
- No answer holds a folder outside a project, a command line or a log. Test: tests/test_mesh_projects.py::test_answers_hold_no_folder_of_the_holder
- Hosted AI is used only between two devices of one person. Test: tests/test_mesh_projects.py::test_hosted_ai_needs_both_owners_to_say_it_is_theirs
- What a device started stops when its pair ends, or when it is no longer the owner's own and uses their AI services. Test: tests/test_mesh_projects.py::test_a_run_ends_with_the_word_of_the_owner
- Somebody else changes a project, never the owner's styles. Test: tests/test_mesh_projects.py::test_somebody_else_changes_no_style
- Bodies, answers and requests at once are bounded. Test: tests/test_mesh_projects.py::test_limits
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import select
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import anyio
from starlette.routing import Route, Router, WebSocketRoute

from .. import hidden, hosted, lan, workers
from ..contract import RushesError, envelope
from ..util import log
from . import home, mesh_table
from .going import RESTARTS, Going
from .guard import safe_name
from .mesh_table import PROJECTS_V, Pass
from .runs import LIVE

PREFIX = "/v1/projects"
OWN_HEADER, VERSION_HEADER = "Rushes-Own", "Rushes-Version"
BODY_MAX = 2 << 20  # a JSON body; the handlers have smaller limits of their own
UPLOAD_MAX = 16 << 20  # a piece of an upload (the studio sends 8 MB)
ANSWER_MAX = 32 << 20
PIECE = 4 << 20  # of a file
AT_ONCE = 6  # requests of one pair
STREAMS = 4  # event streams of one pair
DRAIN_S = 5.0
LOOK_S = 0.25  # and this often whether anybody still reads it
CHECK_S = 2.0  # an event stream looks this often whether it may go on
SEND_HEADERS = {
    "content-type", "content-length", "content-range", "accept-ranges", "etag", "last-modified", "cache-control",
    "content-disposition",
}  # fmt: skip
MEDIA_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".mts", ".wav", ".flac", ".m4a", ".mp3", ".aac", ".ogg", ".opus"}
NOT_A_PROJECT = {"profiles", "example"}
# What this device's studio can do that a paired one gets no route for.
ONLY_HERE = (
    "open_folder", "keep", "style", "hub", "setup", "sharing", "workers", "readiness", "telemetry", "doctor", "example",
    "ai_services", "mesh_projects", "profile_keys", "profile_preview", "hardware_live", "lan", "stage_devices",
)  # fmt: skip


def release(version: str) -> tuple[int, ...]:
    """The release line of a version: changes pass only between two devices of the same one."""
    return workers._version_tuple(version)[:2]  # noqa: SLF001


class Kept:
    """The projects the owner keeps on this device: a file in the project, which goes along when its folder gets another
    name or place, and their folders in ``projects.json`` beside the pairs, for one whose ``_rushes`` was deleted. Either
    is enough."""

    MARK = Path("_rushes", ".kept-here")

    def __init__(self, folder: Path):
        self.file = folder / "projects.json"

    def all(self) -> set[str]:
        rows = lan.read_doc(self.file).get("kept")
        return {r for r in rows if isinstance(r, str)} if isinstance(rows, list) else set()

    def has(self, take: Path, folders: set[str] | None = None) -> bool:
        return os.path.lexists(take / self.MARK) or str(take.resolve()) in (self.all() if folders is None else folders)

    def set(self, take: Path, kept: bool) -> None:
        key, mark = str(take.resolve()), take / self.MARK
        if kept and take.is_dir():
            with contextlib.suppress(OSError):  # a disk that is only for reading: the list holds it
                mark.parent.mkdir(exist_ok=True)
                mark.touch()
        elif not kept:
            mark.unlink(missing_ok=True)
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with lan.locked(self.file):
            now = self.all()
            new = now | {key} if kept else now - {key}
            if new != now:
                lan._write_private(self.file, json.dumps({"kept": sorted(new)}, indent=2).encode())  # noqa: SLF001


class _Refused(Exception):
    def __init__(self, status: int, code: str, message: str, fix: str = ""):
        self.status, self.code, self.message, self.fix = status, code, message, fix


GONE = (404, "not_found", "That project is not on that device, or its owner keeps it there.", "Open the list again.")


class Holder:
    def __init__(
        self,
        root: Path,
        runs: Any,
        routes: list[Any],
        capabilities: Callable[[], dict],
        folder: Path,
        makers: Any = None,
        going: Going | None = None,
    ):
        self.root, self.runs, self.makers = Path(os.path.realpath(root)), runs, makers
        self.going = going or Going()  # what stopping this engine would end; it takes nothing new while it is closed
        self.pairs = folder / "pairs.json"
        self.kept = Kept(folder)
        self._capabilities = capabilities
        self.router = Router(routes=[r for r in map(_passing, routes) if r is not None])
        self.portal: Any = None  # the studio's event loop, while it runs (`rushes.serve.app` lifespan)
        self._lock = threading.Lock()
        self._busy: dict[tuple[str, str], int] = {}
        home_dir = str(Path.home())
        places = {str(root), str(self.root)}
        self._hide = [(p, "") for p in sorted(places, key=len, reverse=True)]
        self._hide += [(p, "~") for p in {home_dir, os.path.realpath(home_dir)} if len(p) > 1]

    # ---------------------------------------------------------------------------------------- projects
    def shown(self, take: str) -> bool:
        """``take`` is a project a paired device may know of: a folder of exactly this name, not a link."""
        if not safe_name(take, spaces=True) or take.lower() in NOT_A_PROJECT:
            return False
        try:
            return take in os.listdir(self.root) and self._open(take, hidden.hidden_set() | self.kept.all())
        except OSError:
            return False

    def _open(self, take: str, not_these: set[str]) -> bool:
        d = self.root / take
        if home.is_link(self.root, take) or not d.is_dir() or str(d.resolve()) in not_these or d.resolve() != d:
            return False
        if os.path.lexists(d / Kept.MARK):
            return False
        names = os.listdir(d)
        return (
            "_rushes" in names
            or any(Path(n).suffix.lower() in MEDIA_EXT for n in names)
            or all(n.startswith(".") for n in names)  # just made: the footage is still on its way
        )

    def _names(self, takes: list[str]) -> set[str]:
        """Those of ``takes`` that are shown, with one look at the lists."""
        not_these = hidden.hidden_set() | self.kept.all()
        good = set()
        for t in takes:
            with contextlib.suppress(OSError):
                if t.lower() not in NOT_A_PROJECT and self._open(t, not_these):
                    good.add(t)
        return good

    def _run_shown(self, run: Any) -> bool:
        """A run of a project (setting up a tool is a run of this device too, and is nobody else's business)."""
        return Path(run.outdir).is_relative_to(self.root) and self.shown(run.take)

    # ---------------------------------------------------------------------------------------- what they started
    def stop_ended(self) -> None:
        """Stop what a paired device started here once its pair is gone, or once it uses this owner's AI services and is no
        longer called their own."""
        mine = [r for r in self.runs.list() if r.by and r.state in LIVE and not r.exited]
        making = [m for m in (self.makers.going() if self.makers else []) if m[2].by]
        if not mine and not making:
            return
        try:
            own = {p["id"]: p.get("own") is True for p in lan.pair_rows(lan.read_doc(self.pairs)) if "pending" not in p}
        except OSError:
            return  # it cannot be read now: nothing is known to have changed

        def ends(x: Any) -> bool:
            return x.by["id"] not in own or (x.hosted and not own[x.by["id"]])

        for run in filter(ends, mine):
            with contextlib.suppress(RushesError):  # it ended meanwhile
                self.runs.cancel(run)
                log(f"projects: run {run.run_id} stopped, the device that started it (pair {run.by['id']}) may no longer")
        for take, prof, made in making:
            if ends(made):
                self.makers.stop(take, prof)

    def watch(self, closing: threading.Event) -> None:
        """The pairs can change in another process (`rushes worker`), and by the word of the other device."""
        while not closing.wait(CHECK_S):
            try:
                self.stop_ended()
            except Exception as e:  # noqa: BLE001 - it has to go on looking
                log(f"projects: could not look after the runs of paired devices ({type(e).__name__})")

    # ---------------------------------------------------------------------------------------- a request
    def serve(self, h: Any, pair_id: str, pair: Callable[[], dict | None]) -> None:
        """Answer the request of ``h`` (`rushes.worker` has checked its token). ``pair``: that pair as it is now."""
        h.close_connection = True  # one request a connection: nothing left unread can be taken for the next one
        route, status, read = "-", 500, False
        try:
            url = urllib.parse.urlsplit(h.path)
            inner = url.path.removeprefix(PREFIX)
            if inner == "":
                route = PREFIX
                if h.command not in ("GET", "HEAD"):
                    raise _Refused(405, "not_found", "That is only for reading.")
                with self._place(pair_id, "json", AT_ONCE):
                    status = self._send(h, 200, {}, _bytes(envelope("mesh projects", True, self._hello(h, pair()))))
                return
            events = h.command == "GET" and inner.startswith("/api/events/")
            found = mesh_table.find("WS" if events else h.command, inner)
            route = found[0] if found else "-"
            self._allowed(pair())  # before anything else is said, so that a refusal tells nothing about the projects
            if found is None or not isinstance(found[1], Pass):
                why = found[1].why if found else "there is nothing at that address"
                raise _Refused(404, "stays", f"Only at that device: {why}.")
            _, rule, values = found
            if rule.changes and release(h.headers.get(VERSION_HEADER, "")) != release(_version()):
                raise _Refused(409, "update", "The two devices run different releases of Rushes: you can look, not change.")
            query = mesh_table.kept_query(rule, url.query)
            if query is None:
                raise _Refused(404, "stays", "Only at that device.")
            if ("take" in values and not self.shown(values["take"])) or (
                "run_id" in values and not ((run := self.runs.get(values["run_id"])) and self._run_shown(run))
            ):
                raise _Refused(*GONE)
            if events:
                with self._place(pair_id, "events", STREAMS):
                    status = self._events(h, inner, query, pair)
                return
            with self._place(pair_id, "json", AT_ONCE), self.going.taking(h.command, inner) as taken:
                if not taken:
                    raise _Refused(503, "locked", RESTARTS, "Wait a moment, then try again.")
                read = True
                body = self._read(h, rule)
                if (h.command, route) == ("POST", "/api/takes"):
                    self._new(body)
                row = pair()
                self._allowed(row)
                status, headers, data = self._ask(h, rule, inner, query, body, row)
                self.stop_ended()  # a run this very request started, when the owner took it back meanwhile
                self._allowed(pair())
                if rule.kind != "media":
                    data = self._clean(route, data, headers)
                    headers.pop("content-length", None)
                self._send(h, status, headers, data)
        except _Refused as e:
            status = e.status
            if not read or e.status == 413:
                _drain(h)
            error = RushesError("usage", e.message, fix=e.fix)
            self._send(h, status, {}, _bytes(envelope("mesh projects", False, {"code": e.code}, error)))
        finally:
            if status >= 400 or h.command not in ("GET", "HEAD"):  # never the address: it holds names of projects
                log(
                    f"projects: {h.command if h.command in ('GET', 'HEAD', 'POST', 'PUT') else '-'} {route} {status} (pair {pair_id})"
                )

    @staticmethod
    def _allowed(row: dict | None) -> None:
        if row is None:
            raise _Refused(401, "not_paired", "This device is no longer paired with that one.")
        if row["projects"] is not True:
            raise _Refused(403, "not_allowed", "The owner of that device has not opened its projects to this one.")

    @contextlib.contextmanager
    def _place(self, pair_id: str, kind: str, most: int) -> Iterator[None]:
        key = (pair_id, kind)
        with self._lock:
            if self._busy.get(key, 0) >= most:
                raise _Refused(429, "busy", "That device is busy with what you asked before.", "It goes on by itself.")
            self._busy[key] = self._busy.get(key, 0) + 1
        try:
            yield
        finally:
            with self._lock:
                self._busy[key] -= 1

    def _read(self, h: Any, rule: Pass) -> bytes:
        if h.command in ("GET", "HEAD"):
            return b""
        n = h.headers.get("Content-Length") or ""
        if h.headers.get("Transfer-Encoding") or not (n.isascii() and n.isdigit()):
            raise _Refused(411, "bad", "That request does not say how long it is.")
        if int(n) > (UPLOAD_MAX if rule.kind == "upload" else BODY_MAX):
            raise _Refused(413, "too_large", "That is too much for one request.")
        body = h.rfile.read(int(n))
        if len(body) != int(n):
            raise _Refused(400, "bad", "The connection broke before all of it arrived.")
        return body

    def _new(self, body: bytes) -> None:
        """A new project never opens a folder that is there already and is not shown."""
        try:
            doc = lan.parse(body or b"{}")
        except ValueError:
            return  # the handler says what is wrong with it
        name = doc.get("name") if isinstance(doc, dict) else None
        if doc.get("exist_ok") if isinstance(doc, dict) else False:
            if not (isinstance(name, str) and self.shown(name)):
                raise _Refused(409, "taken", "Pick another name.")

    # ---------------------------------------------------------------------------------------- the studio's handlers
    def _ask(self, h: Any, rule: Pass, path: str, query: str, body: bytes, row: dict) -> tuple[int, dict[str, str], bytes]:
        given = {}
        if body:
            given["content-type"] = "application/octet-stream" if rule.kind == "upload" else "application/json"
        given["content-length"] = str(len(body))
        if rule.kind == "upload" and (part := h.headers.get("Content-Range")):
            given["content-range"] = part[:100]
        if rule.kind == "media" and h.command == "GET":
            given["range"] = piece(h.headers.get("Range"))
            if tag := h.headers.get("If-Range"):
                given["if-range"] = tag[:200]
        scope = self._scope("http", h.command, path, query, given)
        try:
            return self._portal().call(self._answer, scope, body, _both_own(h, row), row)
        except _Refused:
            raise
        except Exception as e:  # noqa: BLE001 - what went wrong in here is for this device's own log
            log(f"projects: {type(e).__name__} in a request of a paired device")
            raise _Refused(500, "failed", "That did not work on that device.") from None

    def _portal(self) -> Any:
        if self.portal is None:
            raise _Refused(503, "closed", "Rushes is closing on that device.")
        return self.portal

    @staticmethod
    def _scope(kind: str, method: str, path: str, query: str, headers: dict[str, str]) -> dict[str, Any]:
        return {
            "type": kind,
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "scheme": "http" if kind == "http" else "ws",
            "method": method,
            "path": urllib.parse.unquote(path),
            "raw_path": path.encode(),
            "root_path": "",
            "query_string": query.encode(),
            "headers": [(k.encode(), v.encode("latin-1", "replace")) for k, v in headers.items()],
            "client": ("mesh", 0),  # never an address: no handler takes a paired device for this computer
            "server": None,
            "state": {},
            "subprotocols": [],
        }

    async def _answer(self, scope: dict, body: bytes, hosted_ai: bool, row: dict) -> tuple[int, dict[str, str], bytes]:
        sent, out, top = False, bytearray(), {}

        async def receive() -> dict:
            nonlocal sent
            if sent:
                await anyio.sleep_forever()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(msg: dict) -> None:
            if msg["type"] == "http.response.start":
                top.update(status=msg["status"], headers=msg.get("headers") or [])
            elif msg["type"] == "http.response.body":
                if len(out) + len(msg.get("body") or b"") > ANSWER_MAX:
                    raise _Refused(413, "too_large", "That is too much to send in one piece.")
                out.extend(msg.get("body") or b"")

        with hosted.kept_local(not hosted_ai):
            token = hosted.FOR.set({"id": row["id"], "name": row["name"]})
            try:
                await self.router(scope, receive, send)
            finally:
                hosted.FOR.reset(token)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in top["headers"]}
        return top["status"], headers, bytes(out)

    # ---------------------------------------------------------------------------------------- events
    def _events(self, h: Any, path: str, query: str, pair: Callable[[], dict | None]) -> int:
        lines: queue.Queue[dict] = queue.Queue(maxsize=256)
        scope = self._scope("websocket", "GET", path, query, {})
        take = urllib.parse.unquote(path.rsplit("/", 1)[1])

        async def follow() -> None:
            opened = False

            async def receive() -> dict:
                nonlocal opened
                if opened:
                    await anyio.sleep_forever()
                opened = True
                return {"type": "websocket.connect"}

            async def send(msg: dict) -> None:
                item = None
                if msg["type"] == "websocket.send":
                    with contextlib.suppress(ValueError):
                        item = {"event": self._redact(json.loads(msg.get("text") or ""))}
                elif msg["type"] == "websocket.close":
                    item = {"close": msg.get("code", 1000)}
                while item is not None:
                    try:
                        return lines.put_nowait(item)
                    except queue.Full:  # the other device reads slower than the run writes
                        await anyio.sleep(0.05)

            try:
                await self.router(scope, receive, send)
            finally:
                with contextlib.suppress(queue.Full):
                    lines.put_nowait({"close": 1011})

        job = self._portal().start_task_soon(follow)
        try:
            h.send_response(200)
            h.send_header("Content-Type", "application/x-ndjson")
            h.send_header("Connection", "close")
            h.end_headers()
            checked = time.monotonic()
            while True:
                try:
                    item = lines.get(timeout=min(CHECK_S, LOOK_S))
                except queue.Empty:
                    if _gone(h.connection):  # the page was closed: its place is free at once, not after the next line
                        return 200
                    item = None
                    if time.monotonic() - checked < CHECK_S:
                        continue
                if time.monotonic() - checked >= CHECK_S:
                    checked = time.monotonic()
                    row = pair()
                    if row is None or row["projects"] is not True or not self.shown(take):
                        item = {"close": 4403}
                    elif self.portal is None:
                        item = {"close": 1001}
                h.wfile.write((json.dumps(item) if item else "").encode() + b"\n")
                h.wfile.flush()
                if item and "close" in item:
                    return 200
        except OSError:  # the other device closed the page
            return 200
        finally:
            job.cancel()

    # ---------------------------------------------------------------------------------------- what goes out
    def _hello(self, h: Any, row: dict | None) -> dict:
        if row is None:
            raise _Refused(401, "not_paired", "This device is no longer paired with that one.")
        out = {
            "projects": PROJECTS_V,
            "version": _version(),
            "name": workers.local_name(),
            "allowed": row["projects"] is True,
            "asked": row["projects"] is not None,
        }
        if row["projects"] is not True:
            return out
        caps = {**self._capabilities(), **dict.fromkeys(ONLY_HERE, False)}
        _, _, raw = self._portal().call(self._answer, self._scope("http", "GET", "/api/takes", "", {}), b"", False, row)
        takes = json.loads(self._clean("/api/takes", raw, {}))["data"]
        return out | {"hosted_ai": _both_own(h, row), "capabilities": caps, "takes": takes}

    def _clean(self, route: str, data: bytes, headers: dict[str, str]) -> bytes:
        """A JSON answer without the projects that stay here, this device's folders, command lines and logs."""
        if not data:
            return data
        try:
            doc = json.loads(data)
        except ValueError:
            raise _Refused(502, "failed", "That did not work on that device.") from None
        headers["content-type"] = "application/json"
        if isinstance(doc, dict) and doc.get("ok") and isinstance(rows := doc.get("data"), list):
            if route == "/api/takes":
                names = self._names([r["take"] for r in rows])
                doc["data"] = [{**r, "hidden": False, "kept": False} for r in rows if r["take"] in names]
            elif route == "/api/runs":
                runs = {r.run_id: r for r in self.runs.list()}
                doc["data"] = [r for r in rows if (run := runs.get(r["run_id"])) and self._run_shown(run)]
        return _bytes(self._redact(doc))

    def _redact(self, v: Any) -> Any:
        if isinstance(v, str):
            for place, put in self._hide:
                if place in v:
                    v = v.replace(place + os.sep, put + os.sep if put else "").replace(place, put or ".")
            return v
        if isinstance(v, list):
            return [self._redact(x) for x in v]
        if isinstance(v, dict):
            if "run_id" in v and "argv" in v:
                v = {**v, "argv": [], "pid": None, "stderr_tail": "", "started_by": None}
            return {self._redact(k): self._redact(x) for k, x in v.items()}
        return v

    @staticmethod
    def _send(h: Any, status: int, headers: dict[str, str], data: bytes) -> int:
        """The whole answer. An OSError (the other side is gone) is the server's to note (`_SharedServer.handle_error`)."""
        good = {k: v for k, v in headers.items() if k in SEND_HEADERS and v.isprintable()}
        good.setdefault("content-type", "application/json")
        if h.command != "HEAD" or "content-length" not in good:
            good["content-length"] = str(len(data))
        h.send_response(status)
        for k, v in good.items():
            h.send_header(k, v)
        h.send_header("Connection", "close")
        h.end_headers()
        if h.command != "HEAD":
            h.wfile.write(data)
        return status


def _passing(route: Any) -> Any:
    """``route`` with only the methods that pass, or None."""
    if isinstance(route, WebSocketRoute):
        return route if isinstance(mesh_table.TABLE.get(("WS", route.path)), Pass) else None
    if not isinstance(route, Route):
        return None  # the studio's own page
    good = [m for m in route.methods or () if isinstance(mesh_table.TABLE.get(("GET" if m == "HEAD" else m, route.path)), Pass)]
    return Route(route.path, route.endpoint, methods=good) if good else None


def piece(header: str | None) -> str:
    """The ``Range`` one request gets: what it asks for, up to `PIECE` bytes; the first piece without a usable one."""
    first, last = 0, PIECE - 1
    if header and header.startswith("bytes=") and "," not in header:
        a, _, b = header[6:].strip().partition("-")
        if a.isascii() and a.isdigit():
            first = int(a)
            last = first + PIECE - 1
            if b.isascii() and b.isdigit():
                last = min(last, int(b))
        elif not a and b.isascii() and b.isdigit() and int(b) <= PIECE:
            return f"bytes=-{int(b)}"
    return f"bytes={first}-{last}"


def _drain(h: Any) -> None:
    """Take what is still being sent before a refusal: closed on, the other side sees a broken connection and not the
    reason."""
    n = h.headers.get("Content-Length") or ""
    if h.command in ("GET", "HEAD") or not (n.isascii() and n.isdigit()) or int(n) > UPLOAD_MAX:
        return
    left, until = int(n), time.monotonic() + DRAIN_S
    with contextlib.suppress(OSError):
        h.connection.settimeout(DRAIN_S)
        while left > 0 and time.monotonic() < until and (part := h.rfile.read1(min(left, 1 << 16))):
            left -= len(part)


def _gone(conn: Any) -> bool:
    """The other side closed the connection. It sends nothing after its request, so anything to read is the end of it."""
    if hasattr(select, "poll"):
        poll = select.poll()  # select() takes no descriptor over 1023
        poll.register(conn, select.POLLIN)
        return bool(poll.poll(0))
    return bool(select.select([conn], [], [], 0)[0])


def _both_own(h: Any, row: dict | None) -> bool:
    """Both owners say that the other device is theirs: then it is one person, who may use their own AI services here."""
    return bool(row and row["own"] is True and h.headers.get(OWN_HEADER) == "1")


def _bytes(doc: Any) -> bytes:
    return json.dumps(doc).encode()


def _version() -> str:
    from .. import __version__  # noqa: PLC0415

    return __version__
