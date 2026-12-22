"""Workers on the local network: the worker's own certificate, its pin on the client, and pairing with a short code
(docs/how-to/two-computers.md).

A computer that shares itself (``python -m rushes.worker share``, or Share this computer in the studio) serves its
engines over TLS with a certificate it made itself. Pairing gives a client a token for that pair only:

1. The client asks the worker to open a code (``POST /v1/pair/start``). The worker shows a six-digit code on its own
   screen and never sends it.
2. The person types the code on the client. The client reads the worker's certificate from the TLS connection and sends
   ``proof = HMAC-SHA256(code, certificate sha256)``, not the code (``POST /v1/pair``). The worker checks the proof
   against its own certificate, so a code typed into a connection that ends anywhere else does not pair.
3. The worker answers with a new random token and keeps only its sha256. The client keeps the token and pins the
   certificate's sha256 (`rushes.workers`): every later connection to a certificate with another sha256 is refused.

A code lasts `CODE_S` seconds, takes `MAX_TRIES` wrong proofs, and pairs once. Either side removes the pair: the client
with ``DELETE /v1/pair`` (its own token), the worker by forgetting it (`Pairing.remove`). Six digits are short, so the
pin protects every connection after pairing; pair on a network you trust.

Making a certificate needs the optional ``cryptography`` package (``pip install 'rushes[lan]'``); checking a pin needs
only the standard library.

Invariants:
- A wrong, expired or reused code, and a proof made over another certificate, never pairs. Test: tests/test_lan_pairing.py::test_pairing_refuses_wrong_expired_and_reused_codes
- A removed pair's token is refused. Test: tests/test_lan_pairing.py::test_a_removed_pair_is_refused
- A pinned client refuses a worker whose certificate changed. Test: tests/test_lan_pairing.py::test_a_changed_certificate_is_refused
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
import secrets
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CODE_DIGITS = 6
CODE_S = 120.0  # how long an opened code may be typed
MAX_TRIES = 3  # wrong proofs before the code is closed
OPEN_EVERY_S = 5.0  # a new code at most this often: each code is a few guesses, so codes cannot be opened in a loop
CERT_DAYS = 3650
SHARE_PORT = 8792


class PairingRefused(Exception):
    """A pairing request the worker refuses; ``str(e)`` says why in plain words."""


class CertificateChanged(OSError):
    """The worker's certificate is not the pinned one: a new install there, or another machine on its address."""


# ------------------------------------------------------------------------------------------------- certificates
def fingerprint(der: bytes) -> str:
    """The sha256 of a DER certificate, as lower-case hex: what a client pins."""
    return hashlib.sha256(der).hexdigest()


def ensure_cert(folder: Path) -> tuple[Path, Path, str]:
    """``(cert.pem, key.pem, fingerprint)`` of this computer's worker certificate in ``folder``, made once (an EC P-256
    key, self-signed, mode 0600). RuntimeError when the ``cryptography`` package is missing."""
    cert, key = folder / "cert.pem", folder / "key.pem"
    if not (cert.is_file() and key.is_file()):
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
        folder.mkdir(parents=True, exist_ok=True)
        key_pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        _write_private(key, key_pem)
        _write_private(cert, c.public_bytes(serialization.Encoding.PEM))
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    return cert, key, fingerprint(der)


def server_context(cert: Path, key: Path) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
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


_OPENERS: dict[str, urllib.request.OpenerDirector] = {}
_OPENERS_LOCK = threading.Lock()


def opener(pin: str) -> urllib.request.OpenerDirector:
    """A urllib opener that speaks only to the worker with this certificate (no proxy: a LAN worker is direct)."""
    with _OPENERS_LOCK:
        if pin not in _OPENERS:
            _OPENERS[pin] = urllib.request.build_opener(urllib.request.ProxyHandler({}), PinnedHandler(pin))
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
def normal_code(code: str) -> str:
    """The digits of a typed code (spaces and dashes dropped)."""
    return "".join(ch for ch in str(code) if ch.isdigit())


def proof(code: str, cert_fp: str) -> str:
    """What the client sends instead of the code: it binds the code to the certificate the client sees."""
    return hmac.new(normal_code(code).encode(), cert_fp.encode(), hashlib.sha256).hexdigest()


def shown(code: str) -> str:
    """A code as a person reads it: ``123 456``."""
    return f"{code[:3]} {code[3:]}"


@dataclass
class _Code:
    code: str
    until: float
    tries: int = 0
    used: bool = False


class Pairing:
    """The worker's side: the code that is open now and the pairs made, kept in ``store`` (token sha256 only)."""

    def __init__(self, store: Path, cert_fp: str, *, clock: Callable[[], float] = time.monotonic):
        self.store, self.cert_fp, self.clock = Path(store), cert_fp, clock
        self.lock = threading.Lock()
        self.code: _Code | None = None
        self.opened_at = -OPEN_EVERY_S
        self.on_code: Callable[[str | None], None] = lambda code: None  # a code opened (or closed: None)

    # ---- pairs
    def pairs(self) -> list[dict[str, Any]]:
        try:
            doc = json.loads(self.store.read_text())
        except (OSError, ValueError):
            return []
        return [p for p in doc.get("pairs", []) if isinstance(p, dict)] if isinstance(doc, dict) else []

    def _save(self, pairs: list[dict[str, Any]]) -> None:
        self.store.parent.mkdir(parents=True, exist_ok=True)
        _write_private(self.store, json.dumps({"pairs": pairs}, indent=2).encode())

    def check(self, token: str) -> str | None:
        """The pair id ``token`` belongs to, or None."""
        if not token:
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        return next((p["id"] for p in self.pairs() if hmac.compare_digest(str(p.get("token_sha256", "")), digest)), None)

    def remove(self, pair_id: str) -> bool:
        with self.lock:
            pairs = self.pairs()
            left = [p for p in pairs if p.get("id") != pair_id]
            self._save(left)
            return len(left) != len(pairs)

    # ---- the code
    def open(self) -> str:
        """Open a new code (the one before it is closed) and return it, to be shown on this computer only."""
        with self.lock:
            now = self.clock()
            if now - self.opened_at < OPEN_EVERY_S:
                raise PairingRefused("a pairing code was opened a moment ago: wait a few seconds")
            self.opened_at = now
            code = "".join(secrets.choice("0123456789") for _ in range(CODE_DIGITS))
            self.code = _Code(code, now + CODE_S)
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

    def pair(self, got: str, name: str) -> tuple[str, str]:
        """``(token, pair id)`` for a right ``proof`` of the open code; PairingRefused otherwise."""
        with self.lock:
            c = self.code
            if c is None:
                raise PairingRefused("no pairing code is open on that computer: start pairing again")
            if c.used:
                raise PairingRefused("that code was already used: start pairing again for a new one")
            if self.clock() >= c.until:
                self.code = None
                raise PairingRefused("that code has expired: start pairing again for a new one")
            if not hmac.compare_digest(str(got), proof(c.code, self.cert_fp)):
                c.tries += 1
                if c.tries >= MAX_TRIES:
                    self.code = None
                    raise PairingRefused("wrong code, and too many tries: start pairing again for a new one")
                raise PairingRefused("wrong code: check the code shown on that computer")
            c.used = True
            token, pid = secrets.token_urlsafe(32), uuid.uuid4().hex[:12]
            label = "".join(ch for ch in str(name) if ch.isprintable())[:60] or "a computer"
            entry = {"id": pid, "name": label, "token_sha256": hashlib.sha256(token.encode()).hexdigest()}
            self._save([*self.pairs(), {**entry, "added": int(time.time())}])
        self.on_code(None)
        return token, pid


# ------------------------------------------------------------------------------------------------- the network
def private(addr: str) -> bool:
    """``addr`` is loopback or on a private, link-local or overlay network (`remote.own_network`)."""
    from .engines.remote import own_network  # noqa: PLC0415

    try:
        return own_network(addr)
    except ValueError:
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


def _write_private(f: Path, data: bytes) -> None:
    tmp = f.with_name(f".{f.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        os.replace(tmp, f)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
