"""One desktop grant. Only the system browser visits this listener, never the studio.

Invariants:
- The random start link works once. The reply needs the cookie AND independent state from that visit.
- Consume an answer before the exchange. No browser grant can be polled.
- Persist the cancellation secret before launching. Save only the identity checked with the same issuer.
Tests: tests/test_serve_hub.py and tests/test_desktop_account.py.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, cast
from urllib.parse import parse_qsl

from .. import __version__, hub, share
from ..contract import RushesError
from ..hub import HubError
from .guard import passed_on

DESKTOP = "/hub/v1/desktop"
LIFE = 300
POLL = 5
SESSION = 3600
NORMAL = 180 * 86400
OPAQUE = re.compile(r"[A-Za-z0-9_-]{1,160}\Z")
RANDOM = re.compile(r"[A-Za-z0-9_-]{43}\Z")
DENIED = "Sign-in cancelled. You can close this tab."
FAILED = "Rushes could not sign you in. Return to the app and try again."
DONE = "You're signed in. You can close this tab."


def expired() -> HubError:
    return HubError("expired_token", "This sign-in expired.", "Start again.", "usage")


def check_identity(data: dict, session_only: bool) -> dict:
    """An opaque account number or a public handle. No provider information or free text."""
    handle = data.get("handle")
    label = data.get("label")
    account = hub._match(data.get("account_id"), OPAQUE)
    permissions = data.get("permissions")
    expires = hub._match(data.get("expires_at"), hub._TIME)
    try:
        remaining = hub._seconds(expires) - time.time()
    except (ValueError, OSError, OverflowError):
        remaining = 0
    if not (
        account
        and 0 < remaining <= (SESSION if session_only else NORMAL) + 60
        and "handle" in data
        and isinstance(label, str)
        and (
            (handle is None and re.fullmatch(r"Account [0-9]{1,16}", label))
            or (isinstance(handle, str) and share.HANDLE.fullmatch(handle) and label == "@" + handle)
        )
        and permissions in (["hub"], ["hub", "saved"], ["saved", "hub"])
    ):
        raise hub._bad("the account or permissions could not be checked")
    return dict(
        account_id=account,
        handle=handle or "",
        label=label,
        expires_at=expires,
        permissions=sorted(permissions),
        desktop=True,
        session_only=session_only,
    )


def refused(answer: hub.Answer) -> HubError:
    """Never echo text or credentials from an exchange, even on a malformed reply."""
    if answer.status == 401:
        return HubError("signed_out", "This sign-in ended.", "Sign in again.", "usage")
    if answer.status in (429, 503):
        return HubError(
            "rate_limited" if answer.status == 429 else "busy",
            f"Please try again {hub._when(answer.retry_after) or 'later'}.",
            retry_after=answer.retry_after,
        )
    if answer.status == 403:
        return HubError("insufficient_scope", "Check permissions in Connected apps.", kind="usage")
    code = hub._json(answer.body).get("error")
    if code == "access_denied":
        return HubError("access_denied", "Sign-in cancelled.", kind="usage")
    if code in ("expired_token", "invalid_grant"):
        return expired()
    return hub._bad("the site could not confirm this request")


def request(site: str, path: str, *, token: str = "", body: dict | None = None) -> dict:
    answer = hub._ask("GET" if body is None else "POST", path, token=token, body=body, site=site)
    if answer.status != 200:
        raise refused(answer)
    return hub._json(answer.body)


class ReturnPage(BaseHTTPRequestHandler):
    timeout = 1.0

    def log_message(self, format: str, *args: Any) -> None:
        pass  # even malformed requests may contain a code

    def send_error(self, code: int, *args: Any, **kwargs: Any) -> None:
        self.page(400, FAILED)

    def page(self, status: int, text: str, *, clear: bool = False) -> None:
        listener = cast(Listener, self.server)
        nonce = secrets.token_urlsafe(18)
        content = (
            '<!doctype html><html lang="en"><meta charset="utf-8"><title>Rushes</title>'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<script nonce="{nonce}">history.replaceState(null,"","/")</script>'
            f'<style nonce="{nonce}">body{{font:1.15rem/1.5 system-ui;background:#141518;color:#fafafa;'
            "max-width:30rem;margin:16vh auto;padding:2rem}a{color:#6cc5ff}</style>"
            f'<h1>Rushes</h1><p>{text}</p><a href="rushes://">Return to Rushes</a></html>'
        ).encode()
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'none'; frame-ancestors 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'",
        )
        if status == 302 or clear:
            value = "" if clear else listener.cookie
            self.send_header(
                "Set-Cookie", f"{listener.name}={value}; Path=/return; HttpOnly; Max-Age={0 if clear else LIFE}; SameSite=Lax"
            )
        if status == 302:
            self.send_header("Location", listener.destination)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        s = cast(Listener, self.server)
        if (
            self.client_address[0] != "127.0.0.1"
            or self.headers.get_all("Host") != [s.host]
            or passed_on(self.headers)
            or not s.live()
            or len(self.path) > 256
            or self.requestline.split()[1] != self.path
        ):
            return self.page(400, FAILED)
        if not s.started and self.path == s.start:
            s.started = True
            return self.page(302, "")
        cookies = [
            p.strip()
            for line in self.headers.get_all("Cookie", [])
            for p in line.split(";")
            if p.strip().startswith(s.name + "=")
        ]
        path, _, query = self.path.partition("?")
        if not (
            s.started
            and path == "/return"
            and len(cookies) == 1
            and cookies[0].isascii()
            and secrets.compare_digest(cookies[0], f"{s.name}={s.cookie}")
        ):
            return self.page(400, FAILED)
        try:
            args = parse_qsl(query, strict_parsing=True, max_num_fields=2)
        except ValueError:
            return self.page(400, FAILED)
        reply = dict(args)
        state = reply.get("state", "")
        code = hub._match(reply.get("code"), RANDOM)
        if not (
            len(reply) == 2
            and state.isascii()
            and secrets.compare_digest(state, s.state)
            and (code or reply.get("error") == "access_denied")
        ):
            return self.page(400, FAILED)
        s.used = True  # this listener serves one connection at a time
        result = s.finish(code)
        self.page(200, result, clear=True)


class Listener(HTTPServer):
    allow_reuse_address = False
    allow_reuse_port = False
    timeout = 0.2
    finish: Callable[[str], str]
    live: Callable[[], bool]

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), ReturnPage)
        self.host = f"127.0.0.1:{self.server_port}"
        self.start = "/" + secrets.token_urlsafe(32)
        self.name = f"rushes_return_{self.server_port}"
        self.state = secrets.token_urlsafe(32)
        self.cookie = secrets.token_urlsafe(32)
        self.verifier = secrets.token_urlsafe(32)
        self.destination = ""
        self.started = self.used = False
        self.redirect = f"http://{self.host}/return"

    def proof(self) -> dict:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).decode().rstrip("=")
        return dict(redirect_uri=self.redirect, code_challenge=challenge, code_challenge_method="S256", state=self.state)

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass  # a disconnected browser must not produce a traceback


class Grant:
    """The private part never reaches a view, a file in the project or a browser."""

    def __init__(self, site: str, browser: bool, session_only: bool):
        self.site, self.session_only = site, session_only
        self.listener = Listener() if browser else None
        self.ends = time.monotonic() + LIFE
        self.secret = self.token = self.code = self.link = self.handle = ""
        self.identity: dict = {}
        self.offline = self.over = False
        self.every = float(POLL)
        self._lock = threading.Lock()

    def begin(self) -> None:
        system = {"darwin": "mac", "win32": "windows"}.get(sys.platform, "linux")
        listener = self.listener
        body = dict(method="browser" if listener else "code", system=system, version=__version__, session_only=self.session_only)
        if listener:
            body.update(listener.proof())
        data = request(self.site, DESKTOP, body=body)
        self.secret = hub._match(data.get("device_code"), hub._TOKEN)
        request_id = hub._match(data.get("request_id"), OPAQUE)
        life = hub._whole(data.get("expires_in"), 1, LIFE)
        if not (self.secret and request_id and self.secret not in request_id and life):
            raise hub._bad("the sign-in request was incomplete")
        self.ends = min(self.ends, time.monotonic() + life)
        hub.hold_desktop(self.site, self.secret, self.session_only)
        if listener:
            listener.destination = f"{self.site}/hub/connect?request_id={request_id}"
        else:
            self.code = hub._match(data.get("user_code"), re.compile(r"[A-Z]{4}-[A-Z]{4}\Z"))
            self.link = f"{self.site}/hub/device"
            if not self.code or data.get("interval") != POLL:
                raise hub._bad("the device code was missing")

    def live(self) -> bool:
        return not self.over and time.monotonic() < self.ends and self.site == hub.address() and hub.enabled()

    def launch(self) -> None:
        listener = self.listener
        if listener and self.live():
            try:
                webbrowser.open(f"http://{listener.host}{listener.start}")
            except (OSError, webbrowser.Error):
                pass  # the panel offers Open again and Use another device

    def exchange(self, code: str = "") -> bool:
        if not self.live():
            raise expired()
        body = {"grant_type": hub.GRANT, "device_code": self.secret}
        if listener := self.listener:
            if not code:
                raise HubError("access_denied", "Sign-in cancelled.", kind="usage")
            body = dict(
                grant_type="authorization_code", code=code, redirect_uri=listener.redirect, code_verifier=listener.verifier
            )
        answer = hub._ask("POST", DESKTOP + "/token", body=body, site=self.site)
        self.offline = False
        if not listener and answer.status in (429, 503):
            self.every = max(self.every + POLL, float(answer.retry_after))
            self.offline = answer.status == 503
            return False
        if not listener and answer.status == 400:
            error = hub._json(answer.body).get("error")
            if error in ("slow_down", "authorization_pending"):
                if error == "slow_down":
                    self.every += POLL
                return False
        if answer.status != 200:
            raise refused(answer)
        data = hub._json(answer.body)
        self.token = hub._match(data.get("access_token"), hub._TOKEN)
        lifetime = SESSION if self.session_only else NORMAL
        if not self.token or data.get("token_type") != "Bearer" or data.get("expires_in") != lifetime:
            raise hub._bad("the sign-in was invalid")
        self.identity = check_identity(data, self.session_only)
        if self.secret and any(self.secret in self.identity[k] for k in ("account_id", "label")):
            raise hub._bad("the reply contained a private value")
        if not self.live():
            raise expired()
        return self.verify()

    def verify(self) -> bool:
        me = request(self.site, DESKTOP + "/me", token=self.token)
        if self.identity != check_identity(me, self.session_only):
            raise hub._bad("the account changed")
        if not self.live():
            raise expired()
        self.handle = self.identity["handle"]
        return True

    def ask(self) -> bool:
        if not self.live():
            raise expired()
        try:
            return self.verify() if self.token else self.exchange()
        except HubError as e:
            if e.code != "unreachable":
                raise
            self.offline = True
            return False

    def keep(self) -> None:
        with self._lock:
            if not self.live() or not self.identity:
                raise expired()
            hub.keep_desktop(self.site, self.secret, self.token, self.identity, self.session_only)
            self.over, self.token, self.secret = True, "", ""

    def drop(self) -> None:
        with self._lock:
            if self.over:
                return
            self.over = True
        if self.listener:
            self.listener.server_close()
        if self.secret:
            hub.drop_desktop(self.site, self.secret, self.session_only)
        self.token = self.secret = ""


def start(method: str, session_only: bool, unlock: bool) -> Grant | hub.SignIn:
    hub.person_only("sign in")
    site = hub._on()
    if not session_only:
        hub.require_store(unlock=unlock)
    answer = hub._ask("GET", DESKTOP + "/features", site=site)
    if answer.status in (404, 405):
        if site != hub.address():
            raise expired()
        return hub.sign_in(session_only=session_only)
    if answer.status != 200:
        raise refused(answer)
    features = hub._json(answer.body)
    if features.get(method) is not True:
        if features.get("code") is not True:
            raise hub._bad("the site cannot start a sign-in")
        method = "code"
    try:
        grant = Grant(site, method == "browser", session_only)
    except OSError:
        raise HubError("browser", "Rushes could not open the return address.", "Use another device.") from None
    try:
        grant.begin()
        return grant
    except (RushesError, OSError):
        grant.drop()
        raise
