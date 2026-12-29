"""Public-client Hugging Face grants. Only gated read access, only on request."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, cast

from .. import hf_access, model_hub
from ..hf_access import AGAIN, Grant
from ..model_hub import Refused
from .guard import passed_on

CALLBACK = "/oauth/huggingface/callback"
SCOPE = "gated-repos"
LIFE = 300


def _post(endpoint: str, **params: str) -> dict:
    if not hf_access.CLIENT_ID:
        raise Refused(AGAIN)
    form = urllib.parse.urlencode({"client_id": hf_access.CLIENT_ID, **params}).encode()
    req = urllib.request.Request(f"{model_hub.SITE}/oauth/{endpoint}", data=form, headers={"Accept": "application/json"})
    try:
        try:
            response = urllib.request.build_opener(model_hub._NoRedirect).open(req, timeout=8)
        except urllib.error.HTTPError as exc:
            if exc.code != 400:
                raise Refused(AGAIN) from None
            response = exc
        with response:
            data = json.loads(response.read(16384) or b"{}")
            if isinstance(data, dict) and (response.status == 200 or data.get("error")):
                return data
    except (OSError, ValueError, HTTPException, RecursionError):
        pass
    raise Refused(AGAIN)


def _exchange(previous: str = "", **params: str) -> Grant:
    data = _post("token", **params)
    return _issued(data, previous)


def _issued(data: dict, previous: str = "") -> Grant:
    life = data.get("expires_in")
    if (
        data.get("error")
        or data.get("scope", SCOPE) != SCOPE
        or type(life) is not int
        or life <= 0
        or str(data.get("token_type", "Bearer")).lower() != "bearer"
        or not isinstance(data.get("access_token"), str)
        or not isinstance(data.get("refresh_token", ""), str)
    ):
        raise Refused(AGAIN)
    return Grant(data["access_token"], data.get("refresh_token") or previous, time.time() + life, oauth=True)


def renew(grant: Grant) -> Grant:
    if not grant.oauth or time.time() < grant.expires:
        return grant
    if not grant.refresh:
        raise Refused(AGAIN)
    return _exchange(grant.refresh, grant_type="refresh_token", refresh_token=grant.refresh)


def revoke(grant: Grant | None) -> None:
    if grant and grant.oauth:
        for kind, value in (("refresh_token", grant.refresh), ("access_token", grant.access)):
            if value:
                with contextlib.suppress(Refused):
                    _post("revoke", token=value, token_type_hint=kind)


class _Callback(BaseHTTPRequestHandler):
    timeout = 1

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_GET(self) -> None:
        listener = cast(_Listener, self.server)
        path, _, query = self.path.partition("?")
        try:
            pairs = urllib.parse.parse_qsl(query, strict_parsing=True, max_num_fields=2)
        except ValueError:
            pairs = []
        args = dict(pairs)
        state, code = args.get("state", ""), args.get("code", "")
        good = (
            path == CALLBACK
            and self.requestline.split()[1] == self.path
            and self.headers.get_all("Host") == [listener.host]
            and not passed_on(self.headers)
            and self.client_address[0] == "127.0.0.1"
            and len(args) == 2
            and state.isascii()
            and secrets.compare_digest(state, listener.state)
            and (0 < len(code) <= 2048 or args.get("error") == "access_denied")
        )
        if good:
            listener.code = code
        self.send_response(200 if good else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; script-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(
            b'<!doctype html><meta name="color-scheme" content="dark"><title>Rushes</title>'
            b'<script>history.replaceState(null,"","/")</script><p>Return to Rushes to continue.</p>'
        )


class _Listener(HTTPServer):
    allow_reuse_address = False
    timeout = 0.2
    code: str | None = None

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Callback)
        self.host = f"127.0.0.1:{self.server_port}"
        self.state = secrets.token_urlsafe(32)

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass


def browser(cancel: threading.Event) -> Grant:
    if not hf_access.CLIENT_ID or cancel.is_set():
        raise Refused(AGAIN)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    with _Listener() as listener:
        redirect = f"http://{listener.host}{CALLBACK}"
        query = urllib.parse.urlencode(
            dict(
                client_id=hf_access.CLIENT_ID,
                response_type="code",
                redirect_uri=redirect,
                scope=SCOPE,
                state=listener.state,
                code_challenge=challenge,
                code_challenge_method="S256",
            )
        )
        end = time.monotonic() + LIFE
        url = f"{model_hub.SITE}/oauth/authorize?{query}"
        # A browser launcher can block while its window is open. Serve the callback independently.
        failed = threading.Event()
        threading.Thread(target=_open, args=(url, failed), daemon=True).start()
        while listener.code is None and not cancel.is_set() and not failed.is_set() and time.monotonic() < end:
            listener.handle_request()
    if not listener.code or cancel.is_set() or time.monotonic() >= end:
        raise Refused(AGAIN)
    return _exchange(grant_type="authorization_code", code=listener.code, code_verifier=verifier, redirect_uri=redirect)


def _open(url: str, failed: threading.Event) -> None:
    try:
        if webbrowser.open(url) is not False:
            return
    except (webbrowser.Error, OSError):
        pass
    failed.set()


def device(cancel: threading.Event, show: Callable[[str, str], None]) -> Grant:
    """Poll on the destination only. The short code and official page are the only public fields."""
    from .. import paired_hub  # noqa: PLC0415

    if cancel.is_set():
        raise Refused(AGAIN)
    data = _post("device", scope=SCOPE)
    secret = data.get("device_code")
    code = data.get("user_code")
    url = data.get("verification_uri")
    interval, life = data.get("interval", 5), data.get("expires_in")
    if (
        not isinstance(secret, str)
        or not 8 <= len(secret) <= 2048
        or not isinstance(code, str)
        or not paired_hub.CODE.fullmatch(code)
        or secret in code
        or url != paired_hub.VERIFY
        or type(interval) is not int
        or interval <= 0
        or type(life) is not int
        or life <= 0
    ):
        raise Refused(AGAIN)
    end = time.monotonic() + min(life, 1800)
    show(code, url)
    while (left := end - time.monotonic()) > 0:
        if cancel.wait(min(interval, left)) or time.monotonic() >= end:
            break
        response = _post("token", grant_type="urn:ietf:params:oauth:grant-type:device_code", device_code=secret)
        error = response.get("error")
        if not error:
            grant = _issued(response)
            if time.monotonic() < end and not cancel.is_set():
                return grant
            revoke(grant)
            break
        if error == "slow_down":
            interval += 5
        elif error != "authorization_pending":
            break
    raise Refused(AGAIN)
