"""The projects of the devices this one is paired with, for this device's studio (ADR 0027).

`Pool` keeps what each device last said about its projects: ``GET /api/mesh`` answers from memory and asks the devices
beside it, so one that is off holds up nothing. The last list is kept on this disk (mode 0600, beside the pairs) and
stays visible while the device is off; it goes with the pair or the permission.

The page asks for a project elsewhere at ``/mesh/<device>/`` followed by the studio's own address. `Pool.pass_on` sends
that to the device over the pinned connection of the pair (`rushes.lan`), when the route passes
(`rushes.serve.mesh_table`), and sends back a bounded answer with a few checked headers. The device's address comes from
its pair and never from the request. ``<device>`` is the start of its certificate's sha256.

A file is fetched in pieces of `PIECE` bytes and only as fast as the page takes them (`Pool.media`): it is refused in the
middle when the file on the other device changed, so two versions never mix.

Invariants:
- Only paired devices are asked, at the address and certificate of their pair, and a redirect is no answer. Test: tests/test_mesh_projects.py::test_the_studio_asks_nobody_else
- The page's token, cookies and addresses are not sent on, and a holder's headers are not believed. Test: tests/test_mesh_projects.py::test_a_hostile_holder
- A page from elsewhere cannot use a paired device. Test: tests/test_mesh_projects.py::test_a_web_page_cannot_use_it
- Nonsense from a device never keeps it from being asked again, and only known fields of its list reach the page. Test: tests/test_mesh_projects.py::test_nonsense_does_not_stick
- Nothing is changed on a device with another release of Rushes. Test: tests/test_mesh_projects.py::test_another_release_can_only_be_looked_at
"""

from __future__ import annotations

import contextlib
import http.client
import json
import re
import threading
import time
import urllib.parse
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse

from .. import lan, mesh, workers
from ..contract import RushesError, envelope
from . import mesh_table
from .guard import safe_name
from .mesh_holder import ANSWER_MAX, AT_ONCE, BODY_MAX, OWN_HEADER, PIECE, PREFIX, UPLOAD_MAX, VERSION_HEADER, _version, release
from .mesh_table import PROJECTS_V, Pass

ONLINE_S, OFFLINE_S = 4.0, 15.0  # a device is asked again after this long, while a page looks
CONNECT_S = 3.0
READ_S = 120.0  # an answer may take this long; one that changes something `WORK_S` (a message with a local model)
WORK_S = 900.0
LINE_MAX = 4 << 20  # one event
KEEP_S = 30.0  # the kept list is written at most this often
DEVICE_RE = re.compile(r"[0-9a-f]{16}")
TYPES = re.compile(r"(?:video|audio)/[a-z0-9.+-]{1,60}|image/(?:jpeg|png|webp|gif|avif|bmp)|text/plain(?:; ?charset=utf-8)?")
SANDBOX = "default-src 'none'; sandbox"


class Away(Exception):
    """The device does not answer now."""


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str, fix: str = ""):
        self.status, self.code, self.message, self.fix = status, code, message, fix


def device_id(pin: str) -> str:
    return pin[:16]


@dataclass
class _Device:
    said: dict[str, Any] = field(default_factory=dict)  # its last hello, checked
    state: str = "checking"  # checking | ready | offline | not_shared | not_allowed | closed | update | bad_answer
    seen: float | None = None
    asked: float = 0.0
    asking: bool = False
    changed: threading.Condition = field(default_factory=threading.Condition)
    # one place stays free for asking how it is; the holder takes `AT_ONCE` of a pair
    places: anyio.CapacityLimiter = field(default_factory=lambda: anyio.CapacityLimiter(AT_ONCE - 1))


class Pool:
    def __init__(self, files: mesh.Files):
        self.files, self.kept = files, files.folder / "mesh-projects.json"
        self._lock = threading.Lock()
        self._devices: dict[str, _Device] = {}
        self._written: tuple[float, set[str]] = (0.0, set())  # when the list was kept, and of which devices
        doc = {}
        with contextlib.suppress(OSError):
            doc = lan.read_doc(self.kept).get("devices")
        for did, d in doc.items() if isinstance(doc, dict) else []:
            if DEVICE_RE.fullmatch(did) and isinstance(d, dict) and isinstance(d.get("seen"), (int, float)):
                if said := _hello(d.get("said")):
                    self._devices[did] = _Device(said, "checking", d["seen"])

    # ---------------------------------------------------------------------------------------- the devices
    def _rows(self) -> dict[str, dict[str, Any]]:
        """The devices this one may use, by id: ``{**row, "own": what this owner said about it}``."""
        got = self.files.read()
        own = {g.get("link"): (g.get("own") is True, g["id"]) for g in got.grants if g.get("link") and "pending" not in g}
        return {
            device_id(w["pin"]): w | dict(zip(("own", "grant"), own.get(w.get("link"), (False, "")), strict=True))
            for w in got.access
            if "pending" not in w
        }

    def _device(self, did: str) -> _Device:
        with self._lock:
            return self._devices.setdefault(did, _Device())

    def row(self, did: str) -> dict[str, Any]:
        row = self._rows().get(did) if DEVICE_RE.fullmatch(did) else None
        if row is None:
            raise Refused(404, "not_paired", "That device is not in your device mesh.", "Pair with it in Hardware.")
        return row

    def view(self) -> list[dict[str, Any]]:
        """Every device and its projects as last known; the ones that are due are asked now, behind this answer."""
        rows, out = self._rows(), []
        with self._lock:
            for did in [d for d in self._devices if d not in rows]:
                del self._devices[did]
        for did, w in rows.items():
            d = self._device(did)
            self._look(did, w, d)
            said, state = d.said, d.state
            v = said.get("version", "")
            full = bool(v) and release(v) == release(_version())
            out.append(
                {
                    "device": did,
                    "worker": w["id"],
                    "name": w.get("name") or w.get("peer") or said.get("name") or urllib.parse.urlsplit(w["url"]).hostname,
                    "state": state,
                    "level": "none" if state == "update" or not said.get("allowed") else "full" if full else "look",
                    "version": v,
                    "update": None if full or not v else workers.update_side(v),
                    "hosted_ai": said.get("hosted_ai", False),
                    "own": w["own"],
                    "pair": w["grant"],
                    "seen": d.seen,
                    "capabilities": said.get("capabilities", {}),
                    "takes": said.get("takes", []),
                }
            )
        self._keep()
        return sorted(out, key=lambda r: str(r["name"]).lower())

    def _look(self, did: str, w: dict[str, Any], d: _Device, wait: float = 0.0) -> None:
        """Ask the device how it is when that is due, beside this request; ``wait`` for an answer that long."""
        with d.changed:
            due = time.monotonic() - d.asked >= (ONLINE_S if d.state == "ready" else OFFLINE_S)
            if (due or not d.asked) and not d.asking:
                d.asking = True
                threading.Thread(target=self._ask, args=(w, d), daemon=True, name=f"rushes-mesh-{did[:4]}").start()
            if wait:
                d.changed.wait_for(lambda: not d.asking, wait)

    def look_again(self) -> None:
        """Something changed on this device (a permission, a pair): ask them all when the page asks next."""
        with self._lock:
            for d in self._devices.values():
                d.asked = 0.0

    def _ask(self, w: dict[str, Any], d: _Device) -> None:
        state, said = "offline", None
        try:
            if w.get("sharing") is False:
                state = "not_shared"
            else:
                status, _, raw = self._call(w, "GET", PREFIX, limit=ANSWER_MAX, wait=READ_S)
                doc = lan.parse(raw)
                if status == 200 and isinstance(doc, dict):
                    said = _hello(doc.get("data"))
                    state = "update" if said is None else "ready" if said["allowed"] else "not_allowed"
                elif status == 404:
                    state = "update"  # a Rushes from before projects were shared
                elif status == 503:
                    state = "closed"
        except (Away, OSError):
            pass
        except (Refused, ValueError):
            state = "bad_answer"  # it is there, but says nothing this studio takes
        finally:  # whatever happened: it is asked again the next time
            with d.changed:
                d.asking, d.asked, d.state = False, time.monotonic(), state
                if said is not None:
                    d.said, d.seen = said, time.time()
                d.changed.notify_all()

    def _keep(self) -> None:
        now = time.monotonic()
        with self._lock:
            doc = {k: {"said": d.said, "seen": d.seen} for k, d in self._devices.items() if d.said.get("allowed")}
            when, which = self._written
            if when and which == doc.keys() and now - when < KEEP_S:  # one that came or went is written at once
                return
            self._written = (now, set(doc))
        with contextlib.suppress(OSError):
            data = json.dumps({"devices": doc}).encode()
            if doc or self.kept.exists():
                lan._write_private(self.kept, data)  # noqa: SLF001

    # ---------------------------------------------------------------------------------------- one call
    @staticmethod
    def _open(w: dict[str, Any], method: str, path: str, headers: dict[str, str], body: bytes, wait: float) -> tuple[Any, Any]:
        """``(connection, answer)`` of one request to the device of ``w``; `Away` when it does not answer."""
        at = urllib.parse.urlsplit(w["url"])
        conn = lan.PinnedConnection(at.hostname or "", at.port or lan.SHARE_PORT, pin=w["pin"], timeout=CONNECT_S)
        say = {"Authorization": f"Bearer {w['token']}", VERSION_HEADER: _version(), "User-Agent": "rushes-mesh/1", **headers}
        if w["own"]:
            say[OWN_HEADER] = "1"
        try:
            conn.connect()
            conn.sock.settimeout(wait)
            conn.request(method, path, body or None, say)
            return conn, conn.getresponse()
        except (OSError, http.client.HTTPException) as e:
            conn.close()
            raise Away(type(e).__name__) from e

    def _call(
        self,
        w: dict[str, Any],
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
        body: bytes = b"",
        *,
        limit: int,
        wait: float,
    ) -> tuple[int, dict[str, str], bytes]:
        conn, r = self._open(w, method, path, headers or {}, body, wait)
        until, data = time.monotonic() + wait, bytearray()
        try:
            while method != "HEAD" and (part := r.read(1 << 16)):
                data += part
                if len(data) > limit or time.monotonic() > until:
                    raise Refused(502, "bad_answer", "That device sent something this one does not take.")
        except (OSError, http.client.HTTPException) as e:
            raise Away(type(e).__name__) from e
        finally:
            conn.close()
        length = r.headers.get("Content-Length")
        if method != "HEAD" and length is not None and length != str(len(data)):
            raise Away("cut short")
        if not 200 <= r.status < 600 or 300 <= r.status < 400:
            raise Refused(502, "bad_answer", "That device sent something this one does not take.")
        return r.status, {k.lower(): v for k, v in r.headers.items()}, bytes(data)

    # ---------------------------------------------------------------------------------------- a request of the page
    def _ready(self, did: str, rule: Pass) -> tuple[dict[str, Any], _Device]:
        """The device's pair, once it is known that this request makes sense there."""
        w = self.row(did)
        d = self._device(did)
        if not d.said:
            self._look(did, w, d, wait=CONNECT_S + 2)
        if rule.changes and d.said and release(d.said["version"]) != release(_version()):
            side = workers.update_side(d.said["version"])
            raise Refused(
                409,
                "update",
                "The two devices run different releases of Rushes, so you can look at this project, not change it.",
                f"Update Rushes on {'this device' if side == 'this computer' else 'that device'}.",
            )
        return w, d

    async def pass_on(self, request: Request) -> Response:
        """``/mesh/<device>/…``: this request's route, on that device."""
        try:
            only_this_page(request.headers.get("sec-fetch-site"))
            did = request.path_params["device"]
            raw = request.scope.get("raw_path") or request.scope["path"].encode()
            path = "/" + raw.decode("latin-1").split("?", 1)[0].split("/", 3)[3]
            found = mesh_table.find(request.method, path)
            if found is None or not isinstance(rule := found[1], Pass):
                raise Refused(404, "stays", "That works only on the device itself.")
            query = mesh_table.kept_query(rule, request.scope.get("query_string", b"").decode("latin-1"))
            if query is None:
                raise Refused(404, "stays", "That works only on the device itself.")
            w, d = await anyio.to_thread.run_sync(self._ready, did, rule)
            target = PREFIX + path + (f"?{query}" if query else "")
            if rule.kind == "media":
                return await self._media(request, w, d, target)
            body = await _bounded(request, UPLOAD_MAX if rule.kind == "upload" else BODY_MAX)
            headers = {"Content-Type": "application/octet-stream" if rule.kind == "upload" else "application/json"}
            if rule.kind == "upload" and (part := request.headers.get("content-range")):
                headers["Content-Range"] = part[:100]
            if not body and request.method == "GET":
                headers = {}

            def call() -> tuple[int, dict[str, str], bytes]:
                wait = WORK_S if rule.changes else READ_S
                return self._call(w, request.method, target, headers, body, limit=ANSWER_MAX, wait=wait)

            status, _, data = await self._do(d, call)
            if status == 401:
                raise Refused(403, "not_paired", "That device no longer knows this one.", "Pair again in Hardware.")
            try:
                lan.parse(data)
            except ValueError:
                raise Refused(502, "bad_answer", "That device sent something this one does not take.") from None
            return Response(data, status, {"cache-control": "no-store", "content-security-policy": SANDBOX}, "application/json")
        except Refused as e:
            return _refusal(e)
        except Away:
            return _refusal(Refused(503, "offline", "That device does not answer.", "It goes on when the device is back."))

    @staticmethod
    async def _do(d: _Device, call: Any) -> Any:
        try:
            return await anyio.to_thread.run_sync(call, limiter=d.places)
        except Away:
            with d.changed:  # the next look at the list asks at once
                d.asked = 0.0
                if d.state == "ready":
                    d.state = "offline"
            raise

    # ---------------------------------------------------------------------------------------- media
    async def _media(self, request: Request, w: dict[str, Any], d: _Device, target: str) -> Response:
        async def fetch(first: int, last: int, tag: str = "") -> tuple[int, dict[str, str], bytes]:
            headers = {"Range": f"bytes={first}-{last}"} | ({"If-Range": tag} if tag else {})
            return await self._do(d, lambda: self._call(w, "GET", target, headers, limit=max(ANSWER_MAX, PIECE), wait=READ_S))

        async def begin(first: int, last: int | None) -> tuple[int, dict[str, str], bytes]:
            return await fetch(first, min(first + PIECE - 1, last if last is not None else first + PIECE - 1))

        asked = _range(request.headers.get("range"))
        first, last = 0, None
        if asked and asked[0] is None:  # the last n bytes: how long it is comes first
            _, top, _ = await fetch(0, 0)
            total = (_part(top) or (0, 0, 0))[2]
            first, last = max(0, total - (asked[1] or 0)), None
        elif asked:
            first, last = asked[0], asked[1]
        status, top, data = await begin(first, last)
        tag = top.get("etag", "")
        same = request.headers.get("if-range") in (None, tag, top.get("last-modified"))
        if asked and not same and status in (206, 416):
            asked, first, last = None, 0, None
            status, top, data = await begin(0, None)
            tag = top.get("etag", "")
        headers = _media_headers(top)
        if status == 416 and not asked:
            return Response(b"", 200, headers)  # an empty file
        if status != 206:
            if status >= 400 and not (status == 416):
                raise _said(status, data)
            if status == 416:
                size = re.fullmatch(r"bytes \*/(\d{1,15})", top.get("content-range", ""))
                headers["content-range"] = f"bytes */{size.group(1) if size else 0}"
                return Response(b"", 416, headers)
            return Response(b"" if request.method == "HEAD" else data, 200, headers | {"content-length": str(len(data))})
        part = _part(top)
        if part is None or part[0] != first or len(data) != part[1] - part[0] + 1:
            raise Refused(502, "bad_answer", "That device sent something this one does not take.")
        total = part[2]
        end = min(last, total - 1) if last is not None else total - 1
        headers |= {"accept-ranges": "bytes", "content-length": str(end - first + 1)}
        if asked:
            headers["content-range"] = f"bytes {first}-{end}/{total}"
        if request.method == "HEAD":
            return Response(b"", 206 if asked else 200, headers)

        async def pieces() -> AsyncIterator[bytes]:
            at, piece = first, data
            while True:
                yield piece[: end + 1 - at]
                at += len(piece)
                if at > end:
                    return
                status, top, piece = await fetch(at, min(at + PIECE - 1, end), tag)
                got = _part(top)
                # another file, no more permission, or a device that makes it up: the page sees a broken download
                if status != 206 or top.get("etag", "") != tag or got is None or got[0] != at or got[2] != total:
                    raise Away("the file changed")
                if not piece or len(piece) != got[1] - got[0] + 1:
                    raise Away("cut short")

        return StreamingResponse(_quiet(pieces()), 206 if asked else 200, headers)

    # ---------------------------------------------------------------------------------------- events
    async def events(self, ws: Any) -> None:
        """``WS /mesh/<device>/api/events/<take>``: the events of a run there."""
        try:
            only_this_page(ws.headers.get("sec-fetch-site"))
            raw = ws.scope.get("raw_path") or ws.scope["path"].encode()
            path = "/" + raw.decode("latin-1").split("?", 1)[0].split("/", 3)[3]
            found = mesh_table.find("WS", path)
            if found is None or not isinstance(rule := found[1], Pass):
                raise Refused(404, "stays", "")
            query = mesh_table.kept_query(rule, ws.scope.get("query_string", b"").decode("latin-1"))
            w, _ = await anyio.to_thread.run_sync(self._ready, ws.path_params["device"], rule)
        except Refused:
            return await ws.close(code=1008)
        await ws.accept()
        target = PREFIX + path + (f"?{query}" if query else "")
        try:
            conn, r = await anyio.to_thread.run_sync(self._open, w, "GET", target, {}, b"", 30.0)
        except Away:
            return await ws.close(code=1013)
        code = 1013 if r.status in (429, 503) else 4403
        lines = _lines(r) if r.status == 200 else iter(())
        async with anyio.create_task_group() as tg:

            async def gone() -> None:
                with contextlib.suppress(Exception):
                    while (await ws.receive())["type"] != "websocket.disconnect":
                        pass
                tg.cancel_scope.cancel()

            tg.start_soon(gone)
            try:
                while (item := await anyio.to_thread.run_sync(next, lines, None, abandon_on_cancel=True)) is not None:
                    if "event" in item:
                        await ws.send_text(json.dumps(item["event"]))
                    if isinstance(item.get("close"), int):
                        code = item["close"] if item["close"] in (1000, 1001, 1008, 1013, 4404, 4403) else 1011
                        break
                    code = 1011  # it stopped without a word: the page connects again
                await ws.close(code=code)
            except Exception:  # noqa: BLE001 - the page or the device went away
                pass
            finally:
                _shut(conn)
            tg.cancel_scope.cancel()


async def _quiet(pieces: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """A device that goes away in the middle ends the download short, which the page sees; it is no error of this studio."""
    with contextlib.suppress(Away, Refused):
        async for p in pieces:
            yield p


def _shut(conn: Any) -> None:
    """End a connection another thread may be reading."""
    import socket  # noqa: PLC0415

    with contextlib.suppress(OSError, AttributeError):
        socket.socket.shutdown(conn.sock, socket.SHUT_RDWR)


def _lines(r: Any) -> Iterator[dict]:
    try:
        while line := r.readline(LINE_MAX + 1):
            if len(line) > LINE_MAX:
                return
            if line.strip():
                doc = lan.parse(line)
                if isinstance(doc, dict):
                    yield doc
            else:
                yield {}
    except (OSError, ValueError, http.client.HTTPException, AttributeError):
        return


def only_this_page(site: str | None) -> None:
    """Refuse what a page of another origin started, also one on another port of this computer. A browser says so itself;
    a program that has the token is no page."""
    if site not in (None, "same-origin", "none"):
        raise Refused(403, "elsewhere", "Another web page cannot use your devices.")


async def _bounded(request: Request, most: int) -> bytes:
    n = request.headers.get("content-length")
    if n is not None and (not n.isdigit() or int(n) > most):
        raise Refused(413, "too_large", "That is too much for one request.")
    out = bytearray()
    async for part in request.stream():
        out += part
        if len(out) > most:
            raise Refused(413, "too_large", "That is too much for one request.")
    return bytes(out)


def _refusal(e: Refused) -> Response:
    error = RushesError("usage", e.message, fix=e.fix)
    return Response(json.dumps(envelope("mesh", False, {"code": e.code}, error)), e.status, media_type="application/json")


def _said(status: int, data: bytes) -> Refused:
    """What the device answered instead of a file, with its words but none of its headers."""
    try:
        doc = lan.parse(data)
        message, code = str(doc["error"]["message"])[:300], str((doc.get("data") or {}).get("code") or "failed")[:40]
    except (ValueError, KeyError, TypeError, AttributeError):
        message, code = "That device has no such file.", "failed"
    return Refused(status if status in (400, 403, 404, 409, 413, 429, 503) else 502, code, message)


def _hello(doc: Any) -> dict[str, Any] | None:
    """A device's hello in the one form the page gets, or None for another contract or nonsense."""
    if not isinstance(doc, dict) or doc.get("projects") != PROJECTS_V or not isinstance(doc.get("version"), str):
        return None
    caps, takes = doc.get("capabilities"), doc.get("takes")
    good = [t for t in map(_take, takes[:5000]) if t is not None] if isinstance(takes, list) else []
    return {
        "projects": PROJECTS_V,
        "version": doc["version"][:40],
        "name": mesh.said_name(doc.get("name")),
        "allowed": doc.get("allowed") is True,
        "hosted_ai": doc.get("hosted_ai") is True,
        "capabilities": {k: v for k, v in caps.items() if _CAPABILITY.fullmatch(k) and isinstance(v, bool)}
        if isinstance(caps, dict)
        else {},
        "takes": good if doc.get("allowed") is True else [],
    }


def _text(v: Any) -> str | None:
    return "".join(ch for ch in v[:300] if ch.isprintable()) if isinstance(v, str) else None


def _number(v: Any) -> float | None:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e15 else None


def _flag(v: Any) -> bool:
    return v is True


# What the list of projects shows, and what each is (ui/src/lib/types.ts). Anything else a device says is not passed on.
_SOURCE = {"file": _text, "role": _text, "from": _text} | dict.fromkeys(
    ("duration", "width", "height", "fps", "size", "audio", "offset"), _number
)
_RUN = {
    "profile": _text, "status": _text, "master": _flag, "draft": _flag, "running": _text, "storyboard": _flag,
    "updated": _number, "name": _text, "name_source": _text, "title": _text,
}  # fmt: skip
_CAPABILITY = re.compile(r"[a-z][a-z0-9_]{0,59}")


def _rows(rows: Any, form: dict[str, Any], needs: str) -> list[dict[str, Any]]:
    good = [{k: take(r[k]) for k, take in form.items() if k in r} for r in rows[:500] if isinstance(r, dict)]
    return [r for r in good if r.get(needs)]


def _take(t: Any) -> dict[str, Any] | None:
    """A project of a device's list: the known fields, each of its kind."""
    if not isinstance(t, dict) or not isinstance(t.get("take"), str) or not safe_name(t["take"], spaces=True):
        return None
    if not all(isinstance(t.get(k), list) for k in ("videos", "sources", "profiles", "runs")):
        return None
    names = {k: [s for s in map(_text, t[k][:500]) if s] for k in ("videos", "profiles")}
    runs = [{"status": "none", "running": None, "outdir": ""} | r for r in _rows(t["runs"], _RUN, "profile")]
    return {"take": t["take"], "path": t["take"], **names, "sources": _rows(t["sources"], _SOURCE, "file"), "runs": runs}


def _range(header: str | None) -> tuple[int | None, int | None] | None:
    """``(first, last or None)``, ``(None, n)`` for the last n bytes, None for the whole file (several ranges too)."""
    m = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", (header or "").replace(" ", ""))
    if not m or not (m.group(1) or m.group(2)):
        return None
    if not m.group(1):
        return None, int(m.group(2))
    first, last = int(m.group(1)), int(m.group(2)) if m.group(2) else None
    return None if last is not None and last < first else (first, last)


def _part(top: dict[str, str]) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"bytes (\d{1,15})-(\d{1,15})/(\d{1,15})", top.get("content-range", ""))
    if not m:
        return None
    a, b, n = (int(x) for x in m.groups())
    return (a, b, n) if a <= b < n else None


def _media_headers(top: dict[str, str]) -> dict[str, str]:
    """The headers of a picture, a sound or a video from another device: nothing a browser would run as a page."""
    kind = top.get("content-type", "").lower()
    known = TYPES.fullmatch(kind) or kind in ("application/json", "application/json; charset=utf-8")
    out = {"content-type": kind if known else "application/octet-stream", "content-security-policy": SANDBOX}
    if not known or top.get("content-disposition", "").startswith("attachment"):
        out["content-disposition"] = "attachment"
        name = re.search(r"filename=\"?([A-Za-z0-9._ -]{1,120})", top.get("content-disposition", ""))
        if name:
            out["content-disposition"] = f'attachment; filename="{name.group(1).strip()}"'
    if re.fullmatch(r'(W/)?"[\x21\x23-\x7e]{1,128}"', top.get("etag", "")):
        out["etag"] = top["etag"]
    if re.fullmatch(r"[A-Za-z0-9 :,]{20,40}", top.get("last-modified", "")):
        out["last-modified"] = top["last-modified"]
    out["cache-control"] = "no-store" if "no-store" in top.get("cache-control", "") else "private, no-cache"
    return out


def folder() -> Path:
    from ..worker import share_folder  # noqa: PLC0415

    return share_folder()
