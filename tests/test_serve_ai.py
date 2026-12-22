"""rushes serve: the AI services screen's report and its one-request test, against a fake model server and stand-in
agent programs. No key value, password or other program's login ever reaches a response."""

from __future__ import annotations

import io
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import llm  # noqa: E402
from rushes.agent import detect  # noqa: E402
from rushes.agent.detect import AgentCLI  # noqa: E402
from rushes.serve import ai  # noqa: E402

from .test_agent_detect import program  # noqa: E402
from .test_serve_api import AUTH, make_client  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the stand-in programs are shell scripts")
SECRET = "placeholder-value-for-tests"


class FakeModelServer(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def log_message(self, *a):  # noqa: ANN002
        pass

    def _send(self, doc: dict) -> None:
        raw = json.dumps(doc).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        self._send({"data": [{"id": "fake-model"}]})

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        FakeModelServer.seen.append({"body": body, "auth": self.headers.get("authorization")})
        self._send({"choices": [{"message": {"content": " ready\n"}}]})


@pytest.fixture
def server():
    FakeModelServer.seen = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeModelServer)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    httpd.shutdown()


@pytest.fixture
def setup(tmp_path, monkeypatch, server):
    """A serve root with a profile pointing at the fake server, and two stand-in agent programs (one installed)."""
    root = tmp_path / "root"
    (root / "take1").mkdir(parents=True)
    (root / "profiles").mkdir()
    write_profile(root, f'local_urls = ["{server}"]\nbase_url = "{server}"')
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    program(bin_dir, "demo-agent", 'if [ "$1" = login ]; then echo someone@example.com; exit 1; fi; echo 3.1.4')
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    known = (AgentCLI("demo", "demo-agent", login_args=("login", "status")), AgentCLI("absent", "absent-agent"))
    monkeypatch.setattr(detect.agents, "__defaults__", (known, 5.0))
    monkeypatch.delenv(llm.DETECT_ENV, raising=False)
    monkeypatch.delenv(detect.DETECT_ENV, raising=False)  # the suite turns agent detection off
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    monkeypatch.delenv(detect.DETECT_ENV, raising=False)  # conftest turns it off for every other test
    for p in ai.PROVIDERS:
        monkeypatch.delenv(p.key_env, raising=False)
    llm.reset_probes()
    yield root
    llm.reset_probes()


def write_profile(root, llm_lines: str) -> None:
    text = f'description = "ai screen test"\nextends = "talking-head"\n\n[llm]\n{llm_lines}\n'
    (root / "profiles" / "aitest.toml").write_text(text)


def test_lists_every_kind_the_same_way_and_never_a_key(setup, server, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    r = make_client(setup).get("/api/ai?profile=aitest", headers=AUTH)
    assert r.status_code == 200, r.text
    assert SECRET not in r.text and "example.com" not in r.text
    d = r.json()["data"]
    assert d["profile"] == "aitest" and d["provider"] == "auto"
    assert d["none"] == {"sends": "nothing", "in_use": False}
    # only the origin is shown: the path of the base URL (and anything private in it) is never reported
    assert (
        d["local"]["url"] == server.removesuffix("/v1") and d["local"]["model"] == "fake-model" and d["local"]["in_use"] is True
    )
    assert d["local"]["sends"] == "text"
    rows = {p["id"]: p for p in d["providers"]}
    assert set(rows) == {p.id for p in ai.PROVIDERS}
    assert rows["openai"]["key_env"] == "OPENAI_API_KEY" and rows["openai"]["key_set"] is True
    assert rows["anthropic"]["key_set"] is False and all(p["sends"] == "text" for p in rows.values())
    agents = {a["id"]: a for a in d["agents"]}
    assert agents["demo"]["installed"] and agents["demo"]["login"] == "signed-out" and agents["demo"]["version"] == "3.1.4"
    assert agents["absent"]["installed"] is False and all(a["sends"] == "text and frames" for a in agents.values())
    assert d["agent_terms_issue"] == 589


def test_no_ai_and_a_named_key_variable(setup, monkeypatch):
    write_profile(setup, 'provider = "none"\nlocal_urls = []\nbase_url = ""\napi_key_env = "MY_KEY"')
    d = make_client(setup).get("/api/ai?profile=aitest", headers=AUTH).json()["data"]
    assert d["none"]["in_use"] is True and d["local"]["url"] is None and d["local"]["in_use"] is False
    assert {p["key_env"] for p in d["providers"]} == {p.key_env for p in ai.PROVIDERS}  # MY_KEY only for its provider
    write_profile(setup, 'provider = "openai"\napi_key_env = "MY_KEY"\nmodel = "m1"')
    d = make_client(setup).get("/api/ai?profile=aitest", headers=AUTH).json()["data"]
    openai = next(p for p in d["providers"] if p["id"] == "openai")
    assert openai["key_env"] == "MY_KEY" and openai["in_use"] and openai["model"] == "m1" and openai["key_set"] is False


def test_local_test_sends_one_short_request_without_a_key(setup, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    c = make_client(setup)
    r = c.post("/api/ai/test", headers=AUTH, json={"service": "local", "profile": "aitest"})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["ok"] and d["sent"] and d["reply"] == "ready" and d["profile"] == "aitest"
    assert len(FakeModelServer.seen) == 1
    sent = FakeModelServer.seen[0]
    assert sent["auth"] is None and sent["body"]["max_tokens"] == 16 and len(sent["body"]["messages"]) == 2


def test_nothing_is_sent_to_a_service_that_is_not_set_up(setup, monkeypatch):
    c = make_client(setup)
    d = c.post("/api/ai/test", headers=AUTH, json={"service": "openai", "profile": "aitest"}).json()["data"]
    assert d["ok"] is False and d["sent"] is False and "OPENAI_API_KEY is not set" in d["message"]
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)  # a key, but the profile names no model for it
    d = c.post("/api/ai/test", headers=AUTH, json={"service": "openai", "profile": "aitest"}).json()["data"]
    assert d["sent"] is False and "llm.model" in d["message"]
    write_profile(setup, 'local_urls = []\nbase_url = ""')
    llm.reset_probes()
    d = c.post("/api/ai/test", headers=AUTH, json={"service": "local", "profile": "aitest"}).json()["data"]
    assert d["sent"] is False and "no local endpoint" in d["message"]
    assert FakeModelServer.seen == []


def test_a_failed_provider_test_never_echoes_the_key(setup, monkeypatch):
    write_profile(setup, 'provider = "openai"\nmodel = "m1"')
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)

    def fail(self, system, user, schema=None, **kw):  # noqa: ANN001, ANN003
        assert self.cfg["api_key_env"] == "OPENAI_API_KEY" and self.cfg["max_tokens"] == 16
        assert self.cfg["timeout"] == 30 and self.cfg["max_retries"] == 0  # one bounded attempt, no silent retries
        raise llm.LLMError(f"openai request failed: bad key {SECRET}")

    monkeypatch.setattr(llm.Provider, "complete", fail)
    r = make_client(setup).post("/api/ai/test", headers=AUTH, json={"service": "openai", "profile": "aitest"})
    assert SECRET not in r.text
    d = r.json()["data"]
    assert d["ok"] is False and d["sent"] is True and "[key]" in d["message"]


@pytest.mark.parametrize(
    ("body", "status"),
    [({"service": "agent:demo"}, 400), ({"service": "local", "key": "x"}, 400), ({"service": "local", "profile": "../x"}, 400)],
)
def test_test_body_is_validated(setup, body, status):
    r = make_client(setup).post("/api/ai/test", headers=AUTH, json=body)
    assert r.status_code == status and r.json()["ok"] is False


def test_one_test_at_a_time(setup, monkeypatch):
    started, release = threading.Event(), threading.Event()

    def slow(cfg, service):  # noqa: ANN001
        started.set()
        release.wait(10)
        return {"service": service, "ok": True, "sent": False, "message": ""}

    monkeypatch.setattr(ai, "test", slow)
    c = make_client(setup)
    first = threading.Thread(target=lambda: c.post("/api/ai/test", headers=AUTH, json={"service": "local"}))
    first.start()
    assert started.wait(10)
    r = c.post("/api/ai/test", headers=AUTH, json={"service": "local"})
    release.set()
    first.join(10)
    assert r.status_code == 429


def test_both_routes_need_the_token(setup):
    c = make_client(setup)
    assert c.get("/api/ai").status_code == 401
    assert c.post("/api/ai/test", json={"service": "local"}).status_code == 401


def test_a_hosted_test_is_not_refused_for_want_of_a_take(setup, monkeypatch):
    """The connection test sends a fixed sentence, no take data, so the take-bound disclosure check does not apply."""
    write_profile(setup, 'provider = "openai"\nmodel = "m1"')
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    seen: list[dict] = []

    class Opener:
        def open(self, req, timeout=None):  # noqa: ANN001
            seen.append({"url": req.full_url, "auth": req.get_header("Authorization")})
            return io.BytesIO(json.dumps({"choices": [{"message": {"content": "ready"}}]}).encode())

    monkeypatch.setattr(llm.urllib.request, "build_opener", lambda *a: Opener())
    d = make_client(setup).post("/api/ai/test", headers=AUTH, json={"service": "openai", "profile": "aitest"}).json()["data"]
    assert d["ok"] is True and d["sent"] is True and d["reply"] == "ready", d
    assert seen == [{"url": "https://api.openai.com/v1/chat/completions", "auth": f"Bearer {SECRET}"}]


def test_an_explicit_endpoint_is_tested_not_whatever_discovery_finds(setup, server):
    """A dead configured endpoint must fail even while another local server answers."""
    write_profile(setup, f'provider = "openai-compatible"\nbase_url = "http://127.0.0.1:9/v1"\nlocal_urls = ["{server}"]')
    d = make_client(setup).post("/api/ai/test", headers=AUTH, json={"service": "local", "profile": "aitest"}).json()["data"]
    assert d["ok"] is False and "127.0.0.1:9" in d["message"], d
    assert FakeModelServer.seen == []


def test_an_explicit_endpoint_is_in_use_even_with_detection_off(setup, server):
    write_profile(setup, f'provider = "openai-compatible"\nbase_url = "{server}"\nmodel = "m1"\ndetect = false')
    d = make_client(setup).get("/api/ai?profile=aitest", headers=AUTH).json()["data"]
    assert d["local"]["url"] == server.removesuffix("/v1") and d["local"]["in_use"] is True and d["none"]["in_use"] is False


@pytest.mark.parametrize("service", ["cli:codex", "cli:claude-code"])
def test_choose_program(service):
    from rushes import settings
    from rushes.profiles import load

    assert service in ai.TEST_SERVICES

    ai.choose(service)
    cfg = load("talking-head").section("llm")
    assert ai.services(cfg, "talking-head")["provider"] == service
    assert settings.read()["llm.provider"] == service
    assert settings.read()["llm.detect"] is False  # else a local model server answers before the program you chose


def test_local_test_allows_cold_start(monkeypatch):
    def answer(self, *args, **kwargs):
        assert self.cfg["timeout"] > 60
        return "ready"

    monkeypatch.setattr(llm.Provider, "complete", answer)
    assert ai.test({"provider": "openai-compatible", "base_url": "http://127.0.0.1:8080"}, "local")["ok"]


def test_signed_out_program_test_sends_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv(detect.DETECT_ENV, raising=False)
    program(tmp_path, "claude", 'if [ "$1" = --version ]; then echo 2.1.100; exit; fi; exit 1')
    result = ai.test({}, "cli:claude-code")
    assert not result["sent"] and not result["ok"] and "signed out" in result["message"]
