"""Workers on the local network: the worker's own certificate, its pin on the client, and pairing with a short code
(docs/how-to/two-computers.md).

A computer that shares itself (``rushes worker share``, or Share this computer in the studio) serves its engines over
TLS with a certificate it made itself. Pairing gives a client a token for that pair only:

1. The person opens a code on the sharing computer (**Show a code** in the studio, Enter in ``rushes worker share``).
   Nothing on the network can open, replace or close it; a caller that is not paired can only use up its tries.
2. The person types the code on the client. The client reads the worker's certificate from the TLS connection, and both
   sides run SPAKE2 with the code as the password (``POST /v1/pair``): the client's identity and the worker's identity
   with its certificate's sha256 are part of the exchange, so a client that sees another certificate (a relay in the
   middle) ends up with another key than the worker. Nothing sent lets anyone test a guess of the code offline: each
   exchange is one guess, made against the other side.
3. The worker proves first that it knows the code (its confirmation), and the client stores and pins nothing until that
   proof is right; a fake server, or a relay, gets no further. Then the client proves it (``POST /v1/pair/confirm``),
   and only then does the worker send a new random token, keeping only its sha256. The client keeps the token and pins
   the certificate's sha256 (`rushes.workers`): every later connection to a certificate with another sha256 is refused.

A code lasts `CODE_S` seconds, takes `MAX_TRIES` exchanges, and pairs once. The sharing computer lists its pairs and
removes one (`Pairing.pairs`, `Pairing.remove`; Hardware in the studio, ``rushes worker pairs``); the client removes its
own pair with ``DELETE /v1/pair``.

Making a certificate and pairing need the optional ``cryptography`` and ``spake2`` packages (``pip install
'rushes[lan]'``); checking a pin needs only the standard library.

Invariants:
- A wrong, expired or reused code never pairs. Test: tests/test_lan_pairing.py::test_pairing_refuses_wrong_expired_and_reused_codes
- A relay with its own certificate and a fake server never pair, and the client stores nothing. Test: tests/test_lan_pairing.py::test_a_relay_with_its_own_certificate_does_not_pair
- A caller that is not paired cannot open, replace or close a code. Test: tests/test_lan_pairing.py::test_an_unpaired_caller_cannot_open_or_replace_a_code
- A removed pair's token is refused. Test: tests/test_lan_pairing.py::test_a_removed_pair_is_refused
- A pinned client refuses a worker whose certificate changed, and any redirect. Test: tests/test_lan_pairing.py::test_a_changed_certificate_is_refused
"""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CODE_DIGITS = 6
CODE_S = 120.0  # how long an opened code may be typed
MAX_TRIES = 3  # exchanges (guesses) one code takes
CERT_DAYS = 3650
SHARE_PORT = 8792
USED_EVERY_S = 60.0  # a pair's "last used" is written at most this often

# SPAKE2 identities and the two confirmation labels. The worker's identity carries its certificate's sha256, so the
# keys of a client and a worker that see different certificates differ.
CLIENT_ID = b"rushes pair client v1"
WORKER_CONFIRM = b"rushes pair v1: the worker knows the code"
CLIENT_CONFIRM = b"rushes pair v1: the client knows the code"


def worker_identity(cert_fp: str) -> bytes:
    return b"rushes pair worker v1 " + cert_fp.encode()


class PairingRefused(Exception):
    """A pairing request the worker refuses; ``str(e)`` says why in plain words."""


class CertificateChanged(OSError):
    """The worker's certificate is not the pinned one: a new install there, or another machine on its address."""


# ------------------------------------------------------------------------------------------------- files
@contextlib.contextmanager
def locked(f: Path) -> Iterator[None]:
    """An exclusive lock for a read-modify-write of ``f`` (workers.json, pairs.json, the certificate), across threads
    and processes (`rushes.cache.file_lock` on ``.<name>.lock`` beside it)."""
    from .cache import file_lock  # noqa: PLC0415

    with file_lock(f.with_name(f".{f.name}.lock")):
        yield


def _write_private(f: Path, data: bytes) -> None:
    """Replace ``f`` with ``data`` atomically, mode 0600 (riding out a Windows reader that holds it open)."""
    from .cache import _replace  # noqa: PLC0415

    tmp = f.with_name(f".{f.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        _replace(tmp, f)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _read_json(f: Path) -> Any:
    from .cache import read_text_shared  # noqa: PLC0415

    try:
        return json.loads(read_text_shared(f, encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------- certificates
def fingerprint(der: bytes) -> str:
    """The sha256 of a DER certificate, as lower-case hex: what a client pins."""
    return hashlib.sha256(der).hexdigest()


_CERT_RE = re.compile(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", re.S)


def _check_pem(pem: Path) -> str:
    """The fingerprint of the certificate in ``pem`` once its key and certificate load together; ValueError (or
    ssl.SSLError, OSError) when they do not."""
    text = pem.read_text(encoding="ascii")
    m = _CERT_RE.search(text)
    if m is None or "PRIVATE KEY-----" not in text:
        raise ValueError("it holds no certificate and key")
    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(pem)  # the key must match the certificate
    return fingerprint(ssl.PEM_cert_to_DER_cert(m.group(0)))


def _make_pem(pem: Path) -> None:
    try:
        from cryptography import x509  # noqa: PLC0415
        from cryptography.hazmat.primitives import hashes, serialization  # noqa: PLC0415
        from cryptography.hazmat.primitives.asymmetric import ec  # noqa: PLC0415
        from cryptography.x509.oid import NameOID  # noqa: PLC0415
    except ImportError as e:
        raise RuntimeError("sharing needs the cryptography package: pip install 'rushes[lan]'") from e
    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "rushes worker")])
    now = datetime.datetime.now(datetime.UTC)
    c = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(k.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=CERT_DAYS))
        .sign(k, hashes.SHA256())
    )
    key_pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    _write_private(pem, key_pem + c.public_bytes(serialization.Encoding.PEM))


def ensure_cert(folder: Path) -> tuple[Path, str, str | None]:
    """``(worker.pem, fingerprint, note)`` of this computer's worker certificate in ``folder``: one file with the key
    and the certificate (an EC P-256 key, self-signed, mode 0600), made once under a lock, so two first starts make one.
    A file that does not load (damaged, empty, a key that does not match) is made again; ``note`` then says so.
    RuntimeError when the ``cryptography`` package is missing."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    pem = folder / "worker.pem"
    note = None
    with locked(pem):
        try:
            return pem, _check_pem(pem), None
        except FileNotFoundError:
            pass
        except (ValueError, ssl.SSLError) as e:
            note = (
                f"this computer's sharing certificate could not be used ({type(e).__name__}): made a new one; computers "
                "paired before must remove it and pair again"
            )
        except OSError as e:  # it may be fine: a new one would drop every pair for a passing error
            raise RuntimeError(f"cannot read this computer's sharing certificate {pem} ({e.strerror or e})") from e
        _make_pem(pem)
        return pem, _check_pem(pem), note


def server_context(pem: Path) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(pem)
    return ctx


def _client_context() -> ssl.SSLContext:
    """TLS without a certificate authority: the worker's certificate is self-signed, and its pin is checked after the
    handshake (`PinnedConnection`), before a byte of the request is sent."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


class PinnedConnection(http.client.HTTPSConnection):
    """An HTTPS connection that refuses a peer whose certificate sha256 is not ``pin``."""

    def __init__(self, *args: Any, pin: str, **kw: Any):
        kw["context"] = _client_context()
        super().__init__(*args, **kw)
        self.pin = pin

    def connect(self) -> None:
        super().connect()
        der = self.sock.getpeercert(binary_form=True) or b""  # type: ignore[union-attr]
        if not hmac.compare_digest(fingerprint(der), self.pin):
            self.sock.close()  # type: ignore[union-attr]
            raise CertificateChanged("the worker's certificate is not the one paired with")


class PinnedHandler(urllib.request.HTTPSHandler):
    def __init__(self, pin: str):
        super().__init__(context=_client_context())
        self.pin = pin

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(lambda host, **kw: PinnedConnection(host, pin=self.pin, **kw), req)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A shared worker never redirects: a 3xx is an error (`urllib.error.HTTPError`), never followed, so the token
    never goes to another address and the studio never asks one on a worker's word."""

    def redirect_request(self, *args: Any, **kw: Any) -> None:
        return None


_OPENERS: dict[str, urllib.request.OpenerDirector] = {}
_OPENERS_LOCK = threading.Lock()


def opener(pin: str) -> urllib.request.OpenerDirector:
    """A urllib opener that speaks only to the worker with this certificate (no proxy: a LAN worker is direct; no
    redirect)."""
    with _OPENERS_LOCK:
        if pin not in _OPENERS:
            _OPENERS[pin] = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(), PinnedHandler(pin))
        return _OPENERS[pin]


def peer_fingerprint(url: str, timeout: float = 10.0) -> str:
    """The sha256 of the certificate the worker at ``url`` (https) shows now: read once, at pairing."""
    p = urllib.parse.urlsplit(url)
    if p.scheme != "https" or not p.hostname:
        raise ValueError("a shared worker's address starts with https://")
    with socket.create_connection((p.hostname, p.port or SHARE_PORT), timeout=timeout) as raw:
        with _client_context().wrap_socket(raw, server_hostname=p.hostname) as s:
            return fingerprint(s.getpeercert(binary_form=True) or b"")


# ------------------------------------------------------------------------------------------------- the code
# SPAKE2 from the ``spake2`` package (MIT). Its arithmetic is not constant time, so in principle the time an exchange
# takes says something about the secrets in it. That is acceptable here: the password is a one-time code that an
# attacker could only use while it is open (two minutes, `CODE_S`), with three exchanges at most (`MAX_TRIES`), from the
# local network; each side's own SPAKE2 secret is new for every exchange; and a timing leak gives no way to test guesses
# offline beyond the one guess each exchange is anyway.
def _confirm(key: bytes, label: bytes, transcript: bytes) -> str:
    return hmac.new(key, label + transcript, hashlib.sha256).hexdigest()


def require_pairing() -> tuple[Any, Any]:
    try:
        from spake2 import SPAKE2_A, SPAKE2_B  # noqa: PLC0415
    except ImportError as e:
        raise RuntimeError('Pairing needs spake2. Run pip install "rushes[lan]"') from e
    return SPAKE2_A, SPAKE2_B


def _spake(side: str, code: str, cert_fp: str) -> Any:
    SPAKE2_A, SPAKE2_B = require_pairing()
    cls = SPAKE2_A if side == "client" else SPAKE2_B
    return cls(normal_code(code).encode(), idA=CLIENT_ID, idB=worker_identity(cert_fp))


def _key(exchange: Any, their_msg: bytes) -> bytes:
    """The shared key from the other side's message; ValueError for anything that is not one. The package raises many
    kinds of error for a message made up by an attacker (`NotOnCurve` and `SPAKEError` share no base class)."""
    try:
        return exchange.finish(their_msg)
    except Exception as e:  # noqa: BLE001 - see above
        raise ValueError("not a pairing message") from e


def _same(got: str, want: str) -> bool:
    return hmac.compare_digest(got.encode("utf-8", "replace"), want.encode())


class ClientExchange:
    """The client's side of one pairing exchange over the certificate ``cert_fp`` it sees: `msg` goes to the worker,
    `finish` checks the worker's answer and returns the client's own confirmation."""

    def __init__(self, code: str, cert_fp: str):
        self._s = _spake("client", code, cert_fp)
        self.msg: bytes = self._s.start()

    def finish(self, their_msg: bytes, their_confirm: str) -> str:
        """The client's confirmation once the worker proved it knows the code; PairingRefused (a wrong code, or not
        the computer whose certificate this client saw) otherwise."""
        try:
            key = _key(self._s, their_msg)
        except ValueError as e:
            raise PairingRefused("the other computer did not answer the pairing exchange") from e
        transcript = self.msg + their_msg
        if not _same(str(their_confirm), _confirm(key, WORKER_CONFIRM, transcript)):
            raise PairingRefused("wrong code")
        return _confirm(key, CLIENT_CONFIRM, transcript)


def normal_code(code: str) -> str:
    """The digits of a typed code (spaces and dashes dropped)."""
    return "".join(ch for ch in str(code) if ch.isdigit())


def shown(code: str) -> str:
    """A code as a person reads it: ``123 456``."""
    return f"{code[:3]} {code[3:]}"


@dataclass
class _Code:
    code: str
    until: float
    tries: int = 0
    used: bool = False
    sessions: dict[str, tuple[bytes, bytes, str]] = field(default_factory=dict)  # session -> (key, transcript, name)


class Pairing:
    """The worker's side: the code that is open now and the pairs made, kept in ``store`` (token sha256 only)."""

    def __init__(self, store: Path, cert_fp: str, *, clock: Callable[[], float] = time.monotonic):
        self.store, self.cert_fp, self.clock = Path(store), cert_fp, clock
        self.lock = threading.Lock()
        self.code: _Code | None = None
        self.on_code: Callable[[str | None], None] = lambda code: None  # a code opened (or closed: None)
        self.on_pair: Callable[[dict[str, Any]], None] = lambda row: None  # a new pair (its `pairs` row)
        self._written_used: dict[str, float] = {}

    # ---- pairs
    def _entries(self) -> list[dict[str, Any]]:
        doc = _read_json(self.store)
        return (
            [p for p in doc.get("pairs", []) if isinstance(p, dict) and isinstance(p.get("id"), str)]
            if isinstance(doc, dict)
            else []
        )

    def _save(self, pairs: list[dict[str, Any]]) -> None:
        self.store.parent.mkdir(parents=True, exist_ok=True)
        _write_private(self.store, json.dumps({"pairs": pairs}, indent=2).encode())

    def pairs(self) -> list[dict[str, Any]]:
        """The computers paired with this one: ``id``, ``name``, ``added`` and ``used`` (Unix seconds; ``used`` None
        until the first request after pairing). Never the token's hash."""
        return [
            {"id": p["id"], "name": str(p.get("name") or ""), "added": p.get("added"), "used": p.get("used")}
            for p in self._entries()
        ]

    def check(self, token: str) -> str | None:
        """The pair id ``token`` belongs to, or None. Notes the pair as used now (written at most every minute)."""
        if not token:
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        rows = self._entries()
        pid = next((p["id"] for p in rows if hmac.compare_digest(str(p.get("token_sha256", "")), digest)), None)
        now = time.time()
        if pid is not None and now - self._written_used.get(pid, 0.0) >= USED_EVERY_S:
            self._written_used[pid] = now
            with locked(self.store):
                rows = self._entries()
                for p in rows:
                    if p["id"] == pid:
                        p["used"] = int(now)
                        self._save(rows)
        return pid

    def remove(self, pair_id: str) -> bool:
        with self.lock, locked(self.store):
            pairs = self._entries()
            left = [p for p in pairs if p.get("id") != pair_id]
            if len(left) != len(pairs):
                self._save(left)
            return len(left) != len(pairs)

    def forget_all(self) -> None:
        """Remove every pair (a new certificate: the clients pinned the old one)."""
        with self.lock, locked(self.store):
            if self._entries():
                self._save([])

    # ---- the code: opened on this computer only
    def open(self) -> str:
        """Open a new code (the one before it is closed) and return it, to be shown on this computer only. Called by
        the person at this computer, never by a request from the network."""
        require_pairing()
        with self.lock:
            code = "".join(secrets.choice("0123456789") for _ in range(CODE_DIGITS))
            self.code = _Code(code, self.clock() + CODE_S)
        self.on_code(code)
        return code

    def current(self) -> tuple[str, float] | None:
        """``(code, seconds left)`` while a code can still be typed."""
        c = self.code
        if c is None or c.used:
            return None
        left = c.until - self.clock()
        return (c.code, left) if left > 0 else None

    def close(self) -> None:
        with self.lock:
            self.code = None
        self.on_code(None)

    def _live(self) -> _Code:
        """The open code; PairingRefused when there is none. Caller holds ``lock``."""
        c = self.code
        if c is None:
            raise PairingRefused("no pairing code is open on that computer: show a new code there")
        if c.used:
            raise PairingRefused("that code was already used: show a new code on that computer")
        if self.clock() >= c.until:
            self.code = None
            raise PairingRefused("that code has expired: show a new code on that computer")
        return c

    def begin(self, msg: bytes, name: str) -> dict[str, Any]:
        """The worker's answer to a client's first SPAKE2 message: ``session``, ``msg``, ``confirm`` (the worker's
        proof that it knows the code) and ``tries_left``. Every exchange counts as one try, whatever the code."""
        closed = False
        try:
            with self.lock:
                c = self._live()
                if c.tries >= MAX_TRIES:
                    self.code, closed = None, True
                    raise PairingRefused("too many tries with this code: show a new code on that computer")
                c.tries += 1
                s = _spake("worker", c.code, self.cert_fp)
                out = s.start()
                try:
                    key = _key(s, msg)
                except ValueError as e:
                    raise PairingRefused("that is not a pairing message") from e
                transcript = msg + out
                session = secrets.token_hex(16)
                label = "".join(ch for ch in str(name) if ch.isprintable())[:60] or "a computer"
                c.sessions[session] = (key, transcript, label)
                return {
                    "session": session,
                    "msg": out.hex(),
                    "confirm": _confirm(key, WORKER_CONFIRM, transcript),
                    "tries_left": MAX_TRIES - c.tries,
                }
        finally:
            if closed:
                self.on_code(None)

    def confirm(self, session: str, got: str) -> tuple[str, str]:
        """``(token, pair id)`` once the client proved it knows the code in ``session``; PairingRefused otherwise."""
        closed = False
        try:
            with self.lock:
                c = self._live()
                s = c.sessions.pop(str(session), None)
                if s is None:
                    raise PairingRefused("that pairing attempt is not known on that computer: try again")
                key, transcript, label = s
                if not _same(str(got), _confirm(key, CLIENT_CONFIRM, transcript)):
                    if c.tries >= MAX_TRIES and not c.sessions:
                        self.code, closed = None, True
                    raise PairingRefused("wrong code: check the code shown on that computer")
                c.used, closed = True, True
                c.sessions.clear()
                token, pid = secrets.token_urlsafe(32), uuid.uuid4().hex[:12]
                entry = {"id": pid, "name": label, "token_sha256": hashlib.sha256(token.encode()).hexdigest()}
                with locked(self.store):
                    self._save([*self._entries(), {**entry, "added": int(time.time()), "used": None}])
        finally:
            if closed:
                self.on_code(None)
        self.on_pair(next((p for p in self.pairs() if p["id"] == pid), {"id": pid, "name": label}))
        return token, pid


# ------------------------------------------------------------------------------------------------- the network
def private(addr: str) -> bool:
    """``addr`` is loopback or on a private, link-local or overlay network (`remote.own_network`)."""
    from .engines.remote import own_network  # noqa: PLC0415

    try:
        return own_network(addr)
    except ValueError:
        return False


def is_this_computer(addr: str) -> bool:
    """Compare a resolved address with the local route, without sending a packet."""
    ip = ipaddress.ip_address(addr)
    if ip.is_loopback or ip.is_unspecified or addr == lan_address():
        return True
    with (
        contextlib.suppress(OSError),
        socket.socket(socket.AF_INET6 if ip.version == 6 else socket.AF_INET, socket.SOCK_DGRAM) as sock,
    ):
        sock.connect((addr, 9))
        return ipaddress.ip_address(sock.getsockname()[0]) == ip
    return False


def lan_address() -> str | None:
    """This computer's address on its local network (the one it would reach the network through), or None when that
    is not a private address. Nothing is sent: a UDP socket only picks the route."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # TEST-NET-1: never answered, never left the machine for a UDP connect
        addr = s.getsockname()[0]
        ip = ipaddress.ip_address(addr)
        if private(addr) and not ip.is_loopback:
            return addr
    return None
