"""Workers on the local network: the worker's own certificate, its pin on the client, and pairing with a short code
(docs/how-to/two-computers.md).

A computer that shares itself (``rushes worker share``, or Others may use this device in the studio) serves its engines over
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

**Both directions** come from this one exchange (version 2). The client also sends its own certificate's sha256, its
port and its name; both proofs cover all of it, so neither side can end up with a certificate, a port or a name the other
did not send. With its proof the client sends a token for itself (its sha256 is in the proof). The worker keeps both
rows pending until the client, which decided last, uses its new token once (``POST /v1/pair/here``); so a connection that
breaks at any step leaves no pair that counts (`rushes.mesh`). A worker or client from before version 2 leaves these
fields out and pairs in one direction, as before; only the computer whose certificate is in the exchange can do that,
since anyone in between has another key.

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
- The client's certificate, port, name and token are covered by the proofs. Test: tests/test_mesh.py::test_nothing_in_the_exchange_can_be_swapped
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
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CODE_DIGITS = 6
CODE_S = 120.0  # how long an opened code may be typed
MAX_TRIES = 3  # exchanges (guesses) one code takes
CERT_DAYS = 3650
SHARE_PORT = 8792
REACH_S = 3.0  # a new pair: how long this device tries to reach the other one before it says it cannot
USED_EVERY_S = 60.0  # a pair's "last used" is written at most this often

# SPAKE2 identities and the two confirmation labels. The worker's identity carries its certificate's sha256, so the
# keys of a client and a worker that see different certificates differ.
CLIENT_ID = b"rushes pair client v1"
WORKER_CONFIRM = b"rushes pair v1: the worker knows the code"
CLIENT_CONFIRM = b"rushes pair v1: the client knows the code"
VERSION = 2  # of the exchange: 2 pairs both directions
BOTH_WORKER_CONFIRM = b"rushes pair v2: the worker knows the code"
BOTH_CLIENT_CONFIRM = b"rushes pair v2: the client knows the code"
BOTH_LINK = b"rushes pair v2: the link's id"
ASK_S = 300.0  # how long a paired device's question for the other direction stands
ASK_AGAIN_S = 600.0  # after Not now, this long before that device may ask again


def worker_identity(cert_fp: str) -> bytes:
    return b"rushes pair worker v1 " + cert_fp.encode()


class PairingRefused(Exception):
    """A pairing request the worker refuses; ``str(e)`` says why in plain words."""


class NotPaired(Exception):
    """The caller's token belongs to no pair of this device, known for sure (its file was read)."""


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


BODY_S, BODY_BYTES_S = 20.0, 64 << 10  # a request's body gets this long, and the time it takes at this rate


def read_body(h: Any, n: int) -> bytes:
    """The ``n`` bytes of the body of ``h`` (an http.server handler), fewer when the connection ends. TimeoutError when all
    of it takes too long: a device that sends a byte now and then would hold back an update of this one."""
    end, out = time.monotonic() + BODY_S + n / BODY_BYTES_S, bytearray()
    each = h.connection.gettimeout()
    try:
        while len(out) < n:
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError("the body of a request took too long")
            h.connection.settimeout(left if each is None else min(left, each))
            if not (part := h.rfile.read1(min(n - len(out), 1 << 20))):
                break
            out += part
    finally:
        with contextlib.suppress(OSError):
            h.connection.settimeout(each)
    return bytes(out)


def parse(raw: bytes | str) -> Any:
    """JSON another device sent. ValueError for whatever is none: also for nesting without end, and for the numbers JSON
    does not have (NaN), which a page could not read."""

    def none(what: str) -> Any:
        raise ValueError(f"{what} is not JSON")

    try:
        return json.loads(raw, parse_constant=none)
    except RecursionError:
        raise ValueError("nested too deeply") from None


def _read_json(f: Path) -> Any:
    from .cache import read_text_shared  # noqa: PLC0415

    try:
        return json.loads(read_text_shared(f, encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_doc(f: Path) -> dict[str, Any]:
    """The JSON object in ``f``; {} when there is none or it is damaged. OSError when it cannot be read *now*: a caller
    that would write it back, or say that something is not in it, must not take that for an empty file."""
    from .cache import read_text_shared  # noqa: PLC0415

    try:
        doc = json.loads(read_text_shared(f, encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


def pair_rows(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows of pairs.json, pending ones too."""
    rows = doc.get("pairs")
    return [p for p in rows if isinstance(p, dict) and isinstance(p.get("id"), str)] if isinstance(rows, list) else []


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


def server_context(pem: Path, callers: Iterable[bytes] = ()) -> ssl.SSLContext:
    """TLS of a shared device. ``callers``: certificates (DER) of devices that may prove who they are with their own
    certificate (mutual TLS): TLS checks that the caller holds the key and that the certificate is one of these, and who it
    was is ``getpeercert(binary_form=True)``. A caller without a certificate is let in as before, as nobody."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(pem)
    for der in callers:
        with contextlib.suppress(ssl.SSLError, ValueError):
            ctx.load_verify_locations(cadata=der)
            ctx.verify_mode = ssl.CERT_OPTIONAL
    # Each certificate stands for itself. Without this OpenSSL looks for an issuer by name, and all of ours have one name.
    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    return ctx


class CallerCerts:
    """`server_context` as it has to be now: with the certificates of the devices that were introduced and did not call yet
    (`rushes.members`), read again when their file changed."""

    def __init__(self, pem: Path, files: Any):
        self.pem, self.files = pem, files
        self.lock, self.seen = threading.Lock(), ("never", 0.0)
        self.ctx = server_context(pem)

    def __call__(self) -> ssl.SSLContext:
        from .members import Members  # noqa: PLC0415

        m = Members(self.files)
        with self.lock:
            try:
                st = m.path.stat()
                now = f"{st.st_mtime_ns} {st.st_size} {st.st_ino}"
            except OSError:
                now = ""
            # an introduction ends by the clock, too
            if now != self.seen[0] or time.monotonic() > self.seen[1]:
                try:
                    self.ctx, self.seen = server_context(self.pem, m.callers() if now else ()), (now, time.monotonic() + 60.0)
                except (OSError, ValueError, KeyError, TypeError):
                    pass  # as it was; the next connection looks again
            return self.ctx


def certificate(pem: Path) -> bytes:
    """The certificate in ``pem`` (DER), without its key."""
    m = _CERT_RE.search(Path(pem).read_text(encoding="ascii"))
    if m is None:
        raise ValueError("it holds no certificate")
    return ssl.PEM_cert_to_DER_cert(m.group(0))


def one_certificate(der: bytes) -> bool:
    """``der`` is one certificate TLS can load, and nothing else."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    try:
        ctx.load_verify_locations(cadata=der)
    except (ssl.SSLError, ValueError):
        return False
    return ctx.cert_store_stats()["x509"] == 1 and ssl.PEM_cert_to_DER_cert(ssl.DER_cert_to_PEM_cert(der)) == der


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

    def __init__(self, *args: Any, pin: str, pem: Path | None = None, **kw: Any):
        kw["context"] = _client_context()
        if pem is not None:  # it proves who it is, too (mutual TLS)
            kw["context"].load_cert_chain(pem)
        super().__init__(*args, **kw)
        self.pin = pin

    def connect(self) -> None:
        super().connect()
        der = self.sock.getpeercert(binary_form=True) or b""  # type: ignore[union-attr]
        if not hmac.compare_digest(fingerprint(der), self.pin):
            self.sock.close()  # type: ignore[union-attr]
            raise CertificateChanged("the worker's certificate is not the one paired with")


class PinnedHandler(urllib.request.HTTPSHandler):
    def __init__(self, pin: str, source: str = "", pem: Path | None = None):
        super().__init__(context=_client_context())
        self.pin, self.source, self.pem = pin, source, pem

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        kw: dict[str, Any] = {"pin": self.pin, "pem": self.pem} | ({"source_address": (self.source, 0)} if self.source else {})
        return self.do_open(lambda host, **more: PinnedConnection(host, **kw, **more), req)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A shared worker never redirects: a 3xx is an error (`urllib.error.HTTPError`), never followed, so the token
    never goes to another address and the studio never asks one on a worker's word."""

    def redirect_request(self, *args: Any, **kw: Any) -> None:
        return None


_OPENERS: dict[tuple[str, str], urllib.request.OpenerDirector] = {}
_OPENERS_LOCK = threading.Lock()


def opener(pin: str, source: str = "", pem: Path | None = None) -> urllib.request.OpenerDirector:
    """A urllib opener that speaks only to the worker with this certificate (no proxy: a LAN worker is direct; no
    redirect). ``source``: call from this address of this computer, the one it listens on. ``pem``: show this
    device's own certificate, with the proof that it holds the key."""
    with _OPENERS_LOCK:
        key = (pin, source, str(pem or ""))
        if key not in _OPENERS:
            _OPENERS[key] = urllib.request.build_opener(
                urllib.request.ProxyHandler({}), NoRedirect(), PinnedHandler(pin, source, pem)
            )
        return _OPENERS[key]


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


def check_offer(doc: Any) -> dict[str, Any] | None:
    """What a client says about itself for the other direction, in the one form both sides sign; None when it is none:
    its certificate's sha256, the port it listens on (0: it does not), and whether it is shared now."""
    if not isinstance(doc, dict) or set(doc) != {"cert", "port", "sharing"}:
        return None
    cert, port, sharing = doc["cert"], doc["port"], doc["sharing"]
    if not isinstance(cert, str) or not re.fullmatch(r"[0-9a-f]{64}", cert) or not isinstance(sharing, bool):
        return None
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port < 65536 or (sharing and not port):
        return None
    return {"cert": cert, "port": port, "sharing": sharing}


def good_token(token: Any) -> bool:
    return isinstance(token, str) and 32 <= len(token) <= 128 and token.isascii()


def join_link(caller: str, called: str) -> str:
    """The id of a link made by an introduction: both tokens are in it, so neither device chooses it."""
    return hashlib.sha256(f"rushes join|{caller}|{called}".encode()).hexdigest()[:24]


def _signed(client_msg: bytes, worker_msg: bytes, offer: dict[str, Any], client_name: str, worker_name: str) -> bytes:
    """Everything both sides said so far, in one form: what the proofs of version 2 cover."""
    said = [VERSION, client_msg.hex(), worker_msg.hex(), offer, client_name, worker_name]
    return json.dumps(said, sort_keys=True, separators=(",", ":")).encode()


def _link(key: bytes, transcript: bytes) -> str:
    """The id both sides give the new link; neither chooses it."""
    return _confirm(key, BOTH_LINK, transcript)[:24]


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
        self.link = ""  # set by `finish_both`

    def finish_both(self, answer: dict[str, Any], offer: dict[str, Any], name: str, token: str) -> str:
        """`finish` for an exchange that pairs both directions: the client's proof covers its own certificate, port,
        name and ``token``, and `link` is the id of the new link."""
        try:
            theirs = bytes.fromhex(str(answer.get("msg") or ""))
            key = _key(self._s, theirs)
        except ValueError as e:
            raise PairingRefused("the other computer did not answer the pairing exchange") from e
        transcript = _signed(self.msg, theirs, offer, name, str(answer.get("name") or ""))
        if not _same(str(answer.get("confirm") or ""), _confirm(key, BOTH_WORKER_CONFIRM, transcript)):
            raise PairingRefused("wrong code")
        self.link = _link(key, transcript)
        return _confirm(key, BOTH_CLIENT_CONFIRM, transcript + hashlib.sha256(token.encode()).digest())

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
    # session -> (key, transcript, name, what the client says about itself or None: one direction)
    sessions: dict[str, tuple[bytes, bytes, str, dict[str, Any] | None]] = field(default_factory=dict)
    # the session that paired -> (its proof, the answer), for a client whose connection broke before it read it
    done: dict[str, tuple[str, dict[str, Any]]] = field(default_factory=dict)


class Pairing:
    """The worker's side: the code that is open now and the pairs made, kept in ``store`` (token sha256 only)."""

    def __init__(self, store: Path, cert_fp: str, *, clock: Callable[[], float] = time.monotonic):
        from .mesh import Files  # noqa: PLC0415

        self.store, self.cert_fp, self.clock = Path(store), cert_fp, clock
        self.files = Files.at(self.store.parent)  # both files of this device
        self.lock = threading.Lock()
        self.code: _Code | None = None
        self.on_code: Callable[[str | None], None] = lambda code: None  # a code opened (or closed: None)
        self.on_pair: Callable[[dict[str, Any]], None] = lambda row: None  # a new pair (its `pairs` row)
        self.on_ask: Callable[[dict[str, Any]], None] = lambda row: None  # a paired device asks (`asks` row)
        self._met: dict[str, list[float]] = {}  # pair id -> when it called about the mesh
        self._written_used: dict[str, float] = {}
        self._asked: dict[str, dict[str, Any]] = {}  # pair id -> what it asks (`ask`)
        self._not_now: dict[str, tuple[str, float]] = {}  # pair id -> (the link refused, when)

    # ---- pairs
    def _entries(self) -> list[dict[str, Any]]:
        doc = _read_json(self.store)
        return pair_rows(doc) if isinstance(doc, dict) else []

    def _save(self, pairs: list[dict[str, Any]]) -> None:
        self.store.parent.mkdir(parents=True, exist_ok=True)
        _write_private(self.store, json.dumps({"pairs": pairs}, indent=2).encode())

    def _row(self, p: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": p["id"],
            "name": str(p.get("name") or ""),
            "added": p.get("added"),
            "used": p.get("used"),
            "both": bool(p.get("link")),
            # what this owner said about it (`rushes.mesh.Files.say`); None: not asked yet, so no
            "own": p["own"] if isinstance(p.get("own"), bool) else None,
            "projects": p["projects"] if isinstance(p.get("projects"), bool) else None,
            "via": str(p.get("via") or ""),  # the own device that introduced it (`rushes.members`); "": a typed code
        }

    def pairs(self) -> list[dict[str, Any]]:
        """The computers paired with this one: ``id``, ``name``, ``added`` and ``used`` (Unix seconds; ``used`` None
        until the first request after pairing), and ``both``: this one may use it too. Never the token's hash. A pair that
        is not finished is none."""
        return [self._row(p) for p in self._entries() if "pending" not in p]

    def pair(self, pair_id: str) -> dict[str, Any] | None:
        """The row of one pair as the file says now, or None: it was removed."""
        return next((p for p in self.pairs() if p["id"] == pair_id), None)

    def check(self, token: str) -> str | None:
        """The pair id ``token`` belongs to, or None. Notes the pair as used now (written at most every minute)."""
        if not token:
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        rows = [p for p in self._entries() if "pending" not in p]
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

    def unknown(self, token: str) -> bool:
        """``token`` is known to belong to no pair here, not even an unfinished one: the device that sent it may forget
        its pair. False when the file cannot be read now."""
        try:
            return self.files.read().by_token(token) is None
        except OSError:
            return False

    def remove(self, pair_id: str) -> bool:
        """End a pair here, both directions, without a word to the other device (`rushes.mesh.end` tells it)."""
        self._asked.pop(pair_id, None)
        with self.lock:
            return self.files.forget(pair=pair_id, tell=False)[0]

    def drop(self, token: str) -> bool:
        """The other device ended its pair (``DELETE /v1/pair``), or takes back one that is not finished."""
        row = self.files.read().by_token(token)
        return row is not None and self.remove(row["id"])

    def forget_all(self) -> None:
        """Remove every pair (a new certificate: the clients pinned the old one)."""
        with self.lock:
            for p in self._entries():
                self.files.forget(pair=p["id"], tell=True)

    # ---- a paired device about itself
    def here(self, token: str, address: str, body: dict[str, Any]) -> dict[str, Any]:
        """``POST /v1/pair/here``: `rushes.mesh.Files.here`, and for a new pair whether this device reaches that one."""
        answer, new = self.files.here(token, address, body)
        if new is None:
            return answer
        if (c := self.code) is not None:
            c.done.clear()  # the client has its token: nothing here keeps it any longer
        w = self.files.read().reach(new["link"])
        if w is not None and w.get("sharing"):
            try:
                answer["reached"] = peer_fingerprint(w["url"], REACH_S) == w["pin"]
            except (OSError, ValueError):
                answer["reached"] = False
        self.on_pair(self._row(new) | {"reached": answer.get("reached")})
        return answer

    def meet(self, pair_id: str, body: Any) -> dict[str, Any]:
        """``POST /v1/mesh``: one of this owner's own devices about the mesh (`rushes.members.Members.meet`)."""
        from . import members  # noqa: PLC0415

        with self.lock:
            now = self.clock()
            calls = [t for t in self._met.get(pair_id, []) if now - t < members.CALLS_S]
            if len(calls) >= members.CALLS:
                raise PairingRefused("too many calls: try again in a minute")
            self._met[pair_id] = [*calls, now]
        try:
            got = members.Members(self.files).meet(pair_id, body)
        except members.NotOwn:
            raise PairingRefused("that device's owner has not said that this one is their own, too") from None
        if got is None:
            raise PairingRefused("that is not a message about the mesh")
        return {"ok": True, "mesh": got}

    def join(self, der: bytes | None, address: str, body: Any) -> dict[str, Any]:
        """``POST /v1/pair/join``: a device this one was introduced to (`rushes.members`) pairs in both directions, without a
        code. ``der`` is the certificate it proved to hold in the TLS handshake; nothing it says about itself counts. As with
        a code, the pair is pending until the caller uses its token (`here`)."""
        from .members import Members  # noqa: PLC0415
        from .mesh import PairedBefore, said_name, url_at  # noqa: PLC0415
        from .workers import local_name  # noqa: PLC0415

        pin = fingerprint(der) if der else ""
        said = Members(self.files).expected(pin) if pin else None
        if said is None:
            raise PairingRefused("no device of this mesh introduced that one")
        offer = check_offer({"cert": pin} | {k: body.get(k) for k in ("port", "sharing")})
        token = body.get("token")
        url = url_at(address, offer["port"] or SHARE_PORT) if offer else None
        if offer is None or url is None or not good_token(token):
            raise PairingRefused("that is not a pairing message")
        mine, name = secrets.token_urlsafe(32), said_name(body.get("name")) or "a device"
        link = join_link(token, mine)
        access = {"url": url, "token": token, "peer": name, "sharing": offer["sharing"]}
        try:
            pid = self.files.reserve(link=link, name=name, token=mine, pin=pin, access=access, said=said)
        except PairedBefore:
            raise PairingRefused("the two are paired already") from None
        return {"ok": True, "link": link, "token": mine, "id": pid, "name": local_name()}

    def ask(self, pair_id: str, address: str, body: dict[str, Any]) -> dict[str, Any]:
        """``POST /v1/pair/offer``: a device that may use this one asks this owner to use it too, or (with only its
        ``link``) what the owner answered. It is shown here and changes nothing until the owner agrees (`answer`)."""
        from .mesh import LINK_RE, number, said_name, url_at  # noqa: PLC0415

        link = body.get("link")
        if not isinstance(link, str) or not LINK_RE.match(link):
            raise PairingRefused("that is not an offer")
        rows = self.files.read()
        g = next((p for p in rows.grants if p["id"] == pair_id), None)
        if g is None:
            raise PairingRefused("that is not an offer")
        w = rows.reach(link)
        if w is not None and (w.get("for") == pair_id or g.get("link") == link):
            return {"ok": True, "state": "agreed"}
        with self.lock:
            now = self.clock()
            old = self._asked.get(pair_id)
            if old is not None and old["until"] <= now:
                del self._asked[pair_id]
                old = None
            if old is not None and old["link"] == link:
                return {"ok": True, "state": "waiting"}
            refused, when = self._not_now.get(pair_id, ("", -ASK_AGAIN_S))
            if refused == link:
                return {"ok": True, "state": "refused"}
            if set(body) == {"link"}:
                return {"ok": True, "state": "none"}
            if g.get("link"):
                raise PairingRefused("you may already use each other")
            if now - when < ASK_AGAIN_S:
                raise PairingRefused("that device's owner chose Not now: ask again later")
            offer = check_offer({k: body.get(k) for k in ("cert", "port", "sharing")})
            token = body.get("token")
            if offer is None or not good_token(token):
                raise PairingRefused("that is not an offer")
            url = url_at(address, offer["port"])
            if url is None or offer["cert"] == self.cert_fp:
                raise PairingRefused("that device can only be used where it listens itself, on this network")
            self._asked[pair_id] = {
                "link": link,
                "token": token,
                "pin": offer["cert"],
                "url": url,
                "sharing": offer["sharing"],
                "peer": said_name(body.get("name")),
                "until": now + ASK_S,
                "number": number(self.cert_fp, offer["cert"], link, token),
            }
        row = next((a for a in self.asks() if a["id"] == pair_id), None)
        if row is not None:
            self.on_ask(row)
        return {"ok": True, "state": "waiting"}

    def asks(self) -> list[dict[str, Any]]:
        """The paired devices that ask this owner to use them too: ``id`` and ``name`` of the pair as it is known here (not
        as the caller says), ``address``, ``number`` (their screen shows the same one) and the seconds left."""
        with self.lock:
            now = self.clock()
            for k in [k for k, a in self._asked.items() if a["until"] <= now]:
                del self._asked[k]
            asked = dict(self._asked)
        names = {p["id"]: p["name"] for p in self.pairs()}
        return [
            {"id": k, "name": names[k], "address": a["url"], "number": a["number"], "left_s": round(a["until"] - now)}
            for k, a in asked.items()
            if k in names
        ]

    def answer(self, pair_id: str, yes: bool) -> None:
        """This owner's answer to `ask`: called by the person at this device, never by a request from the network."""
        with self.lock:
            a = self._asked.pop(pair_id, None)
            if a is None or a["until"] <= self.clock():
                raise PairingRefused("that question is no longer open: ask again on the other device")
            if not yes:
                self._not_now[pair_id] = (a["link"], self.clock())
        if yes:
            self.files.agree(pair_id, a)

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

    def begin(self, msg: bytes, name: str, offer: Any = None) -> dict[str, Any]:
        """The worker's answer to a client's first SPAKE2 message: ``session``, ``msg``, ``confirm`` (the worker's
        proof that it knows the code) and ``tries_left``. Every exchange counts as one try, whatever the code. With an
        ``offer`` (`check_offer`) it pairs both directions, and the answer says so (``v``) and gives this device's
        ``name``."""
        from .workers import local_name  # noqa: PLC0415

        both = check_offer(offer)
        if offer is not None and (both is None or both["cert"] == self.cert_fp):
            raise PairingRefused("that is not a pairing message")
        mine = local_name() if both else ""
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
                transcript = _signed(msg, out, both, str(name), mine) if both else msg + out
                session = secrets.token_hex(16)
                label = "".join(ch for ch in str(name) if ch.isprintable())[:60] or "a computer"
                c.sessions[session] = (key, transcript, label, both)
                return {
                    "session": session,
                    "msg": out.hex(),
                    "confirm": _confirm(key, BOTH_WORKER_CONFIRM if both else WORKER_CONFIRM, transcript),
                    "tries_left": MAX_TRIES - c.tries,
                } | ({"v": VERSION, "name": mine} if both else {})
        finally:
            if closed:
                self.on_code(None)

    def confirm(self, session: str, got: str, *, token: Any = None, address: str = "") -> dict[str, Any]:
        """``{token, id}`` once the client proved it knows the code in ``session``; PairingRefused otherwise. In an
        exchange for both directions ``token`` is the client's, for this device, and the pair stays pending until the
        client uses the one it gets (`here`). The same proof asked again gets the same answer: its connection broke."""
        from .mesh import digest, url_at  # noqa: PLC0415

        proof = f"{got} {digest(token) if isinstance(token, str) else ''}"
        closed, row = False, None
        try:
            with self.lock:
                if self.code is not None and (before := self.code.done.get(str(session))) and _same(proof, before[0]):
                    return before[1]
                c = self._live()
                s = c.sessions.pop(str(session), None)
                if s is None:
                    raise PairingRefused("that pairing attempt is not known on that computer: try again")
                key, transcript, label, both = s
                if both is None:
                    want = _confirm(key, CLIENT_CONFIRM, transcript)
                else:
                    if not good_token(token):
                        raise PairingRefused("that is not a pairing message")
                    want = _confirm(key, BOTH_CLIENT_CONFIRM, transcript + hashlib.sha256(token.encode()).digest())
                if not _same(str(got), want):
                    if c.tries >= MAX_TRIES and not c.sessions:
                        self.code, closed = None, True
                    raise PairingRefused("wrong code: check the code shown on that computer")
                c.used, closed = True, True
                c.sessions.clear()
                mine = secrets.token_urlsafe(32)
                if both is None:
                    pid = uuid.uuid4().hex[:12]
                    entry = {"id": pid, "name": label, "token_sha256": digest(mine)}
                    with locked(self.store):
                        self._save([*self._entries(), {**entry, "added": int(time.time()), "used": None}])
                    row = next((p for p in self.pairs() if p["id"] == pid), {"id": pid, "name": label, "both": False})
                else:
                    url = url_at(address, both["port"] or SHARE_PORT)
                    if url is None:
                        raise PairingRefused("that device can only be paired on this network")
                    access = {"url": url, "token": token, "peer": label, "sharing": both["sharing"]}
                    pid = self.files.reserve(link=_link(key, transcript), name=label, token=mine, pin=both["cert"], access=access)
                answer = {"token": mine, "id": pid}
                c.done[str(session)] = (proof, answer)
        finally:
            if closed:
                self.on_code(None)
        if row is not None:
            self.on_pair(row)
        return answer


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
