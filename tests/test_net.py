"""A key goes to the server it is for and nowhere else (rushes.net): every place that sends one meets a server that
points elsewhere. The other server must never be asked, with the key or without it."""

from __future__ import annotations

import ast
import contextlib
import sys
import threading
import time
import types
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import rushes
from rushes import disclosure, llm, net, reply_cache, wake
from rushes.contract import RushesError
from rushes.engines import remote
from rushes.generate import wangp
from rushes.generate.builtin import OpenAICompatibleProvider
from rushes.generate.providers import Capability, Request

KEY = "dummy-test-key"
CFG = {"provider": "openai-compatible", "model": "m", "api_key_env": "SOME_TEST_KEY", "timeout": 5}


class Door:
    """A server that sends every caller to ``to``; without it, one that answers and notes who came."""

    def __init__(self, to: str = "", code: int = 302):
        self.seen: list[dict] = []
        me = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _any(self):
                me.seen.append({k.lower(): v for k, v in self.headers.items()} | {"path": self.path})
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(code if to and self.path != "/here" else 200)
                if to:
                    self.send_header("Location", to)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            do_GET = do_POST = do_PUT = _any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _model(base: str, tmp: Path) -> None:
    llm.Provider({**CFG, "base_url": f"{base}/v1"}).complete("s", "u")


def _wake(base: str, tmp: Path) -> None:
    wake.Model({**CFG, "base_url": f"{base}/v1"}, f"{base}/v1", None)._one_token("m", time.monotonic() + 5)


def _image_api(base: str, tmp: Path) -> None:
    own = {"base_url_env": "SOME_TEST_URL", "api_key_env": "SOME_TEST_KEY", "timeout_s": 5}
    OpenAICompatibleProvider().generate(Request(Capability.IMAGE, "a lake", (64, 64), tmp / "a.png", settings=own))


def _worker(base: str, tmp: Path) -> None:
    remote.Client(remote.RemoteConfig(url=base, token=KEY))._req("GET", "/v1/health", timeout=5)


# every function that puts a key into a request -> a call of it (None: the client of another library, tested below)
SENDERS = {
    "rushes.llm:Provider._openai": _model,
    "rushes.llm:Provider._anthropic": None,
    "rushes.wake:Model._one_token": _wake,
    "rushes.generate.builtin:OpenAICompatibleProvider.generate": _image_api,
    "rushes.generate.wangp:McpClient._post": lambda base, tmp: wangp.McpClient(base, token=KEY, timeout=5).initialize(),
    "rushes.generate.wangp:_download": lambda base, tmp: wangp._download(f"{base}/f", tmp / "a", time.monotonic() + 5, KEY),
    "rushes.engines.remote:Client._req": _worker,
    # these follow no redirect at all: tests/test_lan_pairing.py::test_a_pinned_request_never_follows_a_redirect and
    # tests/test_hub.py; below for the handler they share
    "rushes.workers:_post": None,
    "rushes.hub:_ask_once": None,
    "rushes.publish.youtube:_service": None,
}


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("SOME_TEST_KEY", KEY)


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("who", [k for k, call in SENDERS.items() if call])
def test_a_key_never_follows_a_redirect(who, code, key, monkeypatch, tmp_path):
    elsewhere = Door()
    door = Door(f"{elsewhere.url}/v1/stolen", code)
    monkeypatch.setenv("SOME_TEST_URL", door.url)
    try:
        with pytest.raises(Exception) as why:  # noqa: PT011 - each says it in its own way; what counts is who was asked
            SENDERS[who](door.url, tmp_path)
    finally:
        door.close()
        elsewhere.close()
    assert door.seen[0]["authorization"] == f"Bearer {KEY}" and len(door.seen) == 1
    assert elsewhere.seen == [], why.value


@pytest.mark.parametrize("who", ["rushes.llm:Provider._openai", "rushes.wake:Model._one_token"])
def test_a_server_on_the_network_cannot_send_the_key_on_either(who, key, monkeypatch, tmp_path):
    """The same where the server is not this computer, which takes another way through the code."""
    elsewhere = Door()
    door = Door(f"{elsewhere.url}/v1/stolen")
    for module in (llm, wake):
        monkeypatch.setattr(module, "is_loopback", lambda url: False)
    monkeypatch.setattr(disclosure, "refusal", lambda *a, **kw: None)
    try:
        with contextlib.suppress(Exception):
            SENDERS[who](door.url, tmp_path)
    finally:
        door.close()
        elsewhere.close()
    assert door.seen and elsewhere.seen == []


def test_a_question_without_a_key_stays_with_its_server_too(tmp_path):
    elsewhere = Door()
    door = Door(f"{elsewhere.url}/v1/models")
    llm.reset_probes()
    try:
        llm.probe(f"{door.url}/v1", 5, strict=False)
        reply_cache._props(f"{door.url}/v1", 5)
    finally:
        door.close()
        elsewhere.close()
        llm.reset_probes()
    assert len(door.seen) == 2 and elsewhere.seen == []


def test_a_redirect_on_the_same_server_is_followed():
    door = Door("/here")
    try:
        req = urllib.request.Request(f"{door.url}/there", headers={"authorization": f"Bearer {KEY}"})
        assert net.opener(door.url).open(req, timeout=5).read() == b"{}"
    finally:
        door.close()
    assert [r["path"] for r in door.seen] == ["/there", "/here"]


def test_what_follows_nothing_follows_nothing():
    from rushes import hub, lan

    assert lan.NoRedirect is net.NoRedirect and hub.net is net
    door = Door("/here")
    try:
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.build_opener(net.NoRedirect()).open(f"{door.url}/there", timeout=5)
    finally:
        door.close()
    assert len(door.seen) == 1


def test_the_client_of_another_library_is_told_to_stay(key, monkeypatch):
    httpx = pytest.importorskip("httpx")
    elsewhere = Door()
    door = Door(f"{elsewhere.url}/v1/messages")

    class Messages:
        def __init__(self, line, key):
            self.line, self.key = line, key

        def create(self, **kw):
            r = self.line.post(f"{door.url}/v1/messages", headers={"x-api-key": self.key}, json={})
            if r.status_code != 200:
                raise ValueError(f"HTTP {r.status_code}")

    class Client:
        def __init__(self, api_key="", http_client=None, **kw):
            self.messages = Messages(http_client or httpx.Client(follow_redirects=True), api_key)

    given = types.SimpleNamespace(Anthropic=Client, APIError=ValueError, DefaultHttpxClient=httpx.Client)
    monkeypatch.setitem(sys.modules, "anthropic", given)
    monkeypatch.setattr(disclosure, "refusal", lambda *a, **kw: None)
    try:
        with pytest.raises(llm.LLMError):
            llm.Provider({"provider": "anthropic", "model": "m", "api_key_env": "SOME_TEST_KEY"}).complete("s", "u")
    finally:
        door.close()
        elsewhere.close()
    assert door.seen[0]["x-api-key"] == KEY and elsewhere.seen == []


def test_a_worker_that_points_elsewhere_is_named(key):
    elsewhere = Door()
    door = Door(f"{elsewhere.url}/v1/health")
    try:
        with pytest.raises(RushesError, match="another origin") as why:
            _worker(door.url, Path())
    finally:
        door.close()
        elsewhere.close()
    assert KEY not in str(why.value) and "RUSHES_REMOTE_URL" in (why.value.fix or "")


def test_every_place_that_sends_a_key_is_known():
    """A function that writes a header for a key, or signs in with a client library, is in ``SENDERS``."""
    root = Path(rushes.__file__).parent
    heads = {"authorization", "proxy-authorization", "x-api-key", "api-key", "x-goog-api-key", "x-auth-token"}
    found = set()

    def says_key(n: ast.AST) -> bool:
        if isinstance(n, ast.Dict):  # {"authorization": ...}
            return any(isinstance(k, ast.Constant) and str(k.value).lower() in heads for k in n.keys)
        if isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Store):  # headers["authorization"] = ...
            return isinstance(n.slice, ast.Constant) and str(n.slice.value).lower() in heads
        if isinstance(n, ast.Call):
            name = getattr(n.func, "attr", None) or getattr(n.func, "id", None)
            if name in ("add_header", "putheader", "add_unredirected_header") and n.args:
                return isinstance(n.args[0], ast.Constant) and str(n.args[0].value).lower() in heads
            return name in ("Anthropic", "OpenAI", "InstalledAppFlow", "from_client_secrets_file")
        return False

    def walk(node: ast.AST, qual: list[str], mod: str) -> None:
        for ch in ast.iter_child_nodes(node):
            deeper = [*qual, ch.name] if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else qual
            if says_key(ch):
                found.add(f"{mod}:{'.'.join(deeper)}")
            walk(ch, deeper, mod)

    for f in root.rglob("*.py"):
        mod = "rushes." + ".".join(f.relative_to(root).with_suffix("").parts)
        walk(ast.parse(f.read_text(encoding="utf-8")), [], mod.removesuffix(".__init__"))
    assert found == set(SENDERS)


def test_a_sign_in_follows_no_redirect(monkeypatch, tmp_path):
    """Signing in and renewing send their secrets in the body, over sessions of another library: both are told to stay."""
    from rushes.publish import youtube

    told = []

    class Session:
        max_redirects = 30

    class Creds:
        expired, refresh_token, valid = True, "r", False

        @staticmethod
        def from_authorized_user_file(*a):
            return Creds()

        def refresh(self, request):
            told.append(request.max_redirects)

        def to_json(self):
            return "{}"

    class Flow:
        oauth2session = Session()

        def run_local_server(self, **kw):
            told.append(self.oauth2session.max_redirects)
            return Creds()

    def module(name, **what):
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**what))

    for name in ("google", "google.auth", "google.auth.transport", "google.oauth2", "googleapiclient"):
        module(name)
    module("google.auth.transport.requests", Request=lambda session: session)
    module("google.oauth2.credentials", Credentials=Creds)
    module("google_auth_oauthlib.flow", InstalledAppFlow=types.SimpleNamespace(from_client_secrets_file=lambda *a: Flow()))
    module("google_auth_oauthlib")
    module("google_auth_httplib2", AuthorizedHttp=lambda creds, http: http)
    line = types.SimpleNamespace(follow_redirects=True)
    module("googleapiclient.discovery", build=lambda *a, http, **kw: http)
    module("googleapiclient.http", build_http=lambda: line)
    module("requests", Session=Session)
    for env, name in (("RUSHES_YOUTUBE_TOKEN", "token.json"), ("RUSHES_YOUTUBE_CLIENT_SECRETS", "client.json")):
        (tmp_path / name).write_text("{}")
        monkeypatch.setenv(env, str(tmp_path / name))
    assert youtube._service().follow_redirects is False and told == [0, 0]


def test_the_upload_client_follows_no_redirect(monkeypatch, tmp_path):
    pytest.importorskip("googleapiclient")
    import datetime

    from google.oauth2.credentials import Credentials

    from rushes.publish import youtube

    token = tmp_path / "token.json"
    later = datetime.datetime.now(datetime.UTC).replace(tzinfo=None) + datetime.timedelta(hours=1)
    token.write_text(Credentials(KEY, refresh_token="r", client_id="c", client_secret="s", expiry=later).to_json())
    monkeypatch.setenv("RUSHES_YOUTUBE_TOKEN", str(token))
    line = youtube._service()._http
    assert line.http.follow_redirects is False
    elsewhere = Door()
    door = Door(f"{elsewhere.url}/stolen")
    try:
        answer, _ = line.request(f"{door.url}/youtube")
        import requests

        with pytest.raises(requests.TooManyRedirects):
            youtube._no_redirect(requests.Session()).post(f"{door.url}/token", data={"refresh_token": KEY})
    finally:
        door.close()
        elsewhere.close()
    assert answer.status == 302 and elsewhere.seen == []
