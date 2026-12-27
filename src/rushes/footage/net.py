"""The only way out for finding footage (#1100): GET over https, to the hosts a library names, within a size and a time.

Every address, also one a library or a redirect gives, must be https on the usual port, without a login, at a host its
adapter lists. The host's addresses are looked up first and all must be public; the connection then goes to exactly that
address (``rushes.cards`` has the lookup and the pinned socket). Where this computer reaches the internet through a proxy,
the proxy looks the name up: then the list of hosts is what holds.

Invariants:
- An address outside the library's hosts is never asked, nor followed to. Test: tests/test_footage_net.py::test_only_the_hosts_of_the_library
- A host with a private address is never connected to. Test: tests/test_footage_net.py::test_never_a_private_address
- No answer is read past its size or its time. Test: tests/test_footage_net.py::test_size_and_time_have_limits
"""

from __future__ import annotations

import errno
import hashlib
import http.client
import json
import ssl
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .. import __version__
from ..contract import RushesError

CHUNK = 1 << 18
HOPS = 4
JSON_MOST, JSON_S = 6 << 20, 20.0
STILL_S = 30.0  # no byte for this long: the line is dead
Progress = Callable[[int, int], None]


class Refused(RushesError):
    """The library did not answer, or gave something that is not taken."""

    def __init__(self, message: str, fix: str = "try again in a moment"):
        super().__init__("bad_input", message, fix=fix)


class Stopped(Refused):
    def __init__(self) -> None:
        super().__init__("Stopped.", "start it again when you want it")


def no_room() -> Refused:
    return Refused("There is no room for the file on this disk.", "make room, then try again")


@contextmanager
def room() -> Iterator[None]:
    """A disk that is full is said as that, wherever it shows."""
    try:
        yield
    except OSError as e:
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            raise no_room() from None
        raise


def agent() -> str:
    """Who asks, as the libraries want it said: the program, its version and where it comes from. Nothing of the person."""
    from ..newest import PROJECT  # noqa: PLC0415

    return f"rushes/{__version__} (+{PROJECT})"


def checked(url: str, hosts: tuple[str, ...]) -> urllib.parse.SplitResult:
    """The address, when it may be asked. ``hosts``: exact names, or ``.name`` for every host below it."""
    if any(ord(c) < 33 or ord(c) == 127 for c in url):
        raise Refused("The library gave an address that is not one.")
    try:
        u = urllib.parse.urlsplit(url)
        host, port = (u.hostname or "").lower(), u.port
    except ValueError:
        raise Refused("The library gave an address that is not one.") from None
    if u.scheme != "https" or port not in (None, 443) or u.username is not None or u.password is not None:
        raise Refused("The library gave an address that is not a plain https one.")
    if not any(host == h or (h.startswith(".") and host.endswith(h)) for h in hosts):
        raise Refused("The library gave an address at another place. It was not opened.")
    return u


def _proxy(host: str) -> urllib.parse.SplitResult | None:
    found = urllib.request.getproxies().get("https")
    if not found or urllib.request.proxy_bypass(host):
        return None
    return urllib.parse.urlsplit(found if "://" in found else f"http://{found}")


class _Pinned(http.client.HTTPSConnection):
    """A connection to the public address that was checked, never to one looked up again."""

    def __init__(self, host: str, end: float, owner: Any):
        super().__init__(host, timeout=STILL_S)
        self.end, self.owner = end, owner

    def connect(self) -> None:
        from .. import cards  # noqa: PLC0415

        try:
            target = cards._resolve_public_target(f"https://{self.host}/", deadline=self.end)  # noqa: SLF001
        except ValueError:
            raise Refused("The library's address could not be found, or is not a public one.") from None
        self.sock = cards._open_pinned_socket(target, deadline=self.end, clock=time.monotonic, owner=self.owner)  # noqa: SLF001


def _connect(host: str, end: float, owner: Any) -> http.client.HTTPSConnection:
    via = _proxy(host)
    if via is None:
        return _Pinned(host, end, owner)
    conn = http.client.HTTPSConnection(
        via.hostname or "", via.port or 8080, timeout=STILL_S, context=ssl.create_default_context()
    )
    head = {}
    if via.username:
        import base64  # noqa: PLC0415

        who = f"{urllib.parse.unquote(via.username)}:{urllib.parse.unquote(via.password or '')}"
        head["Proxy-Authorization"] = "Basic " + base64.b64encode(who.encode()).decode()
    conn.set_tunnel(host, 443, headers=head)
    return conn


@contextmanager
def _open(
    url: str, hosts: tuple[str, ...], seconds: float, stop: Callable[[], bool] | None = None
) -> Iterator[tuple[http.client.HTTPResponse, float]]:  # fmt: skip
    from ..cards import _SocketOwner  # noqa: PLC0415

    end = time.monotonic() + seconds
    for _ in range(HOPS + 1):
        u = checked(url, hosts)
        if stop is not None and stop():  # also before each redirect
            raise Stopped
        owner = _SocketOwner()
        conn = _connect(u.hostname or "", end, owner)

        def over(conn: http.client.HTTPSConnection = conn, owner: Any = owner) -> None:
            owner.close()
            if conn.sock is not None:
                conn.sock.close()

        watch = threading.Timer(max(0.1, end - time.monotonic()), over)  # also ends a server that drips its headers
        watch.daemon = True
        watch.start()
        try:
            path = urllib.parse.quote(u.path or "/", safe="/%:@!$&'()*+,;=-._~")
            query = urllib.parse.quote(u.query, safe="/%?:@!$&'()*+,;=-._~")
            conn.request(
                "GET", path + (f"?{query}" if query else ""), headers={"User-Agent": agent(), "Accept-Encoding": "identity"}
            )
            r = conn.getresponse()
            if r.status in (301, 302, 303, 307, 308):
                url = urllib.parse.urljoin(url, r.headers.get("Location") or "")
                continue
            if r.status in (429, 503):
                raise Refused("The library is busy.", "wait a minute, then search again")
            if r.status != 200:
                raise Refused(f"The library answered with an error ({r.status}).")
            yield r, end
            return
        except (OSError, http.client.HTTPException, AttributeError, ValueError) as e:
            # AttributeError, ValueError: http.client on a socket the watch closed under it
            late = time.monotonic() >= end
            raise Refused("The library took too long." if late else "The library is not reachable.") from e
        finally:
            watch.cancel()
            conn.close()
    raise Refused("The library sent the request from place to place.")


def _blocks(r: http.client.HTTPResponse, end: float, most: int, stop: Callable[[], bool] | None = None) -> Iterator[bytes]:
    got = 0
    if (said := r.headers.get("Content-Length") or "").isdigit() and int(said) > most:
        raise Refused(f"The file is larger than {most >> 20} MB.", "choose another one")
    while data := r.read1(CHUNK):
        got += len(data)
        if got > most:
            raise Refused(f"The file is larger than {most >> 20} MB.", "choose another one")
        if time.monotonic() > end:
            raise Refused("The library took too long.")
        if stop is not None and stop():
            raise Stopped
        yield data
    if said.isdigit() and got != int(said):
        raise Refused("The file did not arrive whole.")


def read(
    url: str, hosts: tuple[str, ...], *, most: int = JSON_MOST, seconds: float = JSON_S, stop: Callable[[], bool] | None = None
) -> bytes:  # fmt: skip
    with _open(url, hosts, seconds, stop) as (r, end):
        return b"".join(_blocks(r, end, most, stop))


def read_json(url: str, hosts: tuple[str, ...], *, seconds: float = JSON_S, stop: Callable[[], bool] | None = None) -> Any:
    try:
        return json.loads(read(url, hosts, seconds=min(seconds, JSON_S), stop=stop))
    except (ValueError, RecursionError):
        raise Refused("The library gave an answer Rushes cannot read.") from None


def download(
    url: str, hosts: tuple[str, ...], dst: Path, *, most: int, seconds: float, tell: Progress | None = None,
    stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Bring one file to ``dst``: ``{bytes, sha256, sha1}``. On any fault nothing is left there."""
    long, short, got = hashlib.sha256(), hashlib.sha1(usedforsecurity=False), 0
    try:
        # the file outside the connection: what the disk says is not taken for an answer of the library
        with open(dst, "xb") as out, _open(url, hosts, seconds, stop) as (r, end):
            said = r.headers.get("Content-Length") or ""
            total = int(said) if said.isdigit() else 0
            for data in _blocks(r, end, most, stop):
                try:
                    out.write(data)
                except OSError:
                    raise no_room() from None
                long.update(data)
                short.update(data)
                got += len(data)
                if tell is not None:
                    tell(got, total)
    except BaseException:
        dst.unlink(missing_ok=True)
        raise
    if not got:
        dst.unlink(missing_ok=True)
        raise Refused("The library sent an empty file.")
    return {"bytes": got, "sha256": long.hexdigest(), "sha1": short.hexdigest()}
