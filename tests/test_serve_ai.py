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
from rushes.contract import RushesError  # noqa: E402
from rushes.serve import ai  # noqa: E402

from .programs import set_home  # noqa: E402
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


@pytest.mark.parametrize(
    ("mode", "pins", "expected"),
    [
        ("best", [], (True, True)),
        ("first", [], (True, False)),
        ("local", [], (False, False)),
        ("first", ["notes=cli:claude-code", "storyboard=off"], (False, True)),
        ("best", ["notes=local"], (True, False)),
    ],
)
def test_service_report_follows_the_jobs_without_a_local_server(mode, pins, expected):
    cfg = {"provider": "auto", "routing": mode, "services": ["cli:claude-code"], "pins": pins}
    jobs = ai.services(cfg, "vlog")["routing"]["jobs"]
    active = {job["id"]: job["active"] for job in jobs}
    assert (active["storyboard"], active["notes"]) == expected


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


@pytest.fixture
def signin_root(tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.delenv(detect.DETECT_ENV, raising=False)
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    return folder


@pytest.mark.parametrize(("name", "args"), [("claude", "auth login"), ("codex", "login"), ("codex", "login --device-auth")])
def test_program_signin(signin_root, monkeypatch, name, args, capfd):
    cli = next(c for c in detect.KNOWN if c.exe == name)
    monkeypatch.setattr(detect.agents, "__defaults__", ((cli,), 5.0))
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    monkeypatch.setenv("DISPLAY", "test-display")
    monkeypatch.setattr(ai, "device_terminal", lambda: True)
    program(
        signin_root,
        name,
        f"""
case "$*" in
  --version) echo 2.1.50 ;;
  *status) test -f "$0.done" ;;
  *--help) echo 'Usage: {name} {args.split(" --")[0]} [OPTIONS] --device-auth' ;;
  "{args}")
    test -z "$OPENAI_API_KEY" && test "$DISPLAY" = test-display || exit 2
    echo '{SECRET}'; echo '{SECRET}' >&2
    : > "$0.done" ;;
  *) exit 2 ;;
esac""",
    )
    device = "--device-auth" in args
    row = ai.services({}, "talking-head")["agents"][0]
    assert row["login"] == "signed-out" and row["signin"]
    assert row["device"] == (name == "codex")
    assert ai.signin({"service": f"cli:{cli.id}", "device": device}) == {"ok": True}
    assert (SECRET in str(capfd.readouterr())) == device
    assert ai.services({}, "talking-head")["agents"][0]["login"] == "signed-in"


def test_signin_rejects_unavailable_or_unsafe_commands(signin_root, monkeypatch):
    folder = signin_root
    program(folder, "claude", 'if [ "$1" = --version ]; then echo 2.1.40; else : > "$0.called"; fi')
    program(
        folder,
        "codex",
        'case "$*" in --version) echo 1.0.0;; *status) exit 1;; *--help) echo usage;; *) : > "$0.called";; esac',
    )
    for body in (
        {"service": "cli:claude-code"},
        {"service": "cli:codex", "device": True},
        {"service": "cli:codex", "args": []},
        {"service": "cli:codex", "device": "false"},
        {"service": "demo-agent"},
        {"service": []},
    ):
        with pytest.raises(RushesError):
            ai.signin(body)
    monkeypatch.setenv(detect.DETECT_ENV, "0")
    with pytest.raises(RushesError):
        ai.signin({"service": "cli:codex"})
    assert not list(folder.glob("*.called"))


def test_signin_no_terminal_or_failed_browser(signin_root, monkeypatch, capfd):
    monkeypatch.setattr(ai, "device_terminal", lambda: False)
    program(
        signin_root,
        "codex",
        f"""
case "$*" in
  --version) echo 1.0.0 ;;
  *status) exit 1 ;;
  *--help) echo 'Usage: codex login --device-auth' ;;
  *) echo '{SECRET}' >&2; exit 1 ;;
esac""",
    )
    with pytest.raises(RushesError):
        ai.signin({"service": "cli:codex", "device": True})
    assert ai.signin({"service": "cli:codex"}) == {"ok": False}
    assert SECRET not in str(capfd.readouterr())


def test_profile_choices_can_be_changed_and_removed_without_touching_settings(tmp_path):
    from rushes import profiles, settings

    folder = tmp_path / "profiles"
    folder.mkdir()
    write_profile(tmp_path, 'provider = "none"')
    c = make_client(tmp_path)
    for service, provider in (("cli:claude-code", "cli:claude-code"), ("local", "auto"), ("none", "none"), ("inherit", "auto")):
        r = c.post("/api/ai/choose", headers=AUTH, json={"profile": "aitest", "service": service})
        assert r.status_code == 200, r.text
        cfg = profiles.load("aitest", [str(folder)]).section("llm")
        assert cfg["provider"] == provider and not cfg["api_key_env"] and not cfg["model"]
        assert cfg["detect"] is (service != "cli:claude-code")
        assert c.get("/api/ai?profile=aitest", headers=AUTH).json()["data"]["own"] == (service != "inherit")
    assert not settings.exists()


@pytest.mark.parametrize("choice", ["openai", "local", "none", "inherit"])
@pytest.mark.parametrize(
    "original", ['provider = "none"', "detect = false", 'pins = ["notes=off"]', 'model = "private"', "frames = false"]
)
def test_do_not_replace_service_settings_a_child_inherits(tmp_path, monkeypatch, original, choice):
    from rushes import profiles, settings

    folder = tmp_path / "profiles"
    folder.mkdir()
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    settings.write({"llm.provider": "openai", "llm.model": "default", "llm.frames": True})
    write_profile(tmp_path, original)
    (folder / "child.toml").write_text('extends = "aitest"\n')
    (folder / "private.toml").write_text('extends = "child"\n')
    dirs = [str(folder)]
    before = profiles.load("private", dirs).section("llm")
    path = folder / "aitest.toml"
    saved = path.read_bytes()
    with pytest.raises(RushesError, match="other profiles"):
        ai.choose_profile("aitest", dirs, choice, "another" if choice == "openai" else None)
    assert path.read_bytes() == saved
    assert profiles.load("private", dirs).section("llm") == before


@pytest.mark.parametrize("choice", ["openai", "local", "none", "inherit"])
@pytest.mark.parametrize(
    "original", ['provider = "none"', "detect = false", 'pins = ["notes=off"]', 'model = "private"', "frames = false"]
)
def test_service_choice_keeps_what_another_project_inherits(tmp_path, monkeypatch, original, choice):
    from rushes import profiles, settings
    from rushes.profile_builder import save_profile, user_profiles_dir

    set_home(monkeypatch, tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    settings.write({"llm.provider": "openai", "llm.model": "default", "llm.frames": True})
    folder = user_profiles_dir()
    folder.mkdir(parents=True)
    (folder / "show.toml").write_text(f'extends = "vlog"\n[llm]\n{original}\n')
    project = tmp_path / "first" / "profiles"
    project.mkdir(parents=True)
    (project / "private.toml").write_text('extends = "show"\n')
    other = tmp_path / "second"
    other.mkdir()
    before = profiles.load("private", [str(project)]).section("llm")
    body = {"profile": "show", "service": choice, "model": "another"}
    response = make_client(other).post("/api/ai/choose", headers=AUTH, json=body)
    assert response.status_code == 200, response.text
    assert profiles.load("private", [str(project)]).section("llm") == before
    save_profile({"name": "Show", "base_profile": "vlog"}, overwrite=True)
    assert profiles.load("private", [str(project)]).section("llm") == before


@pytest.mark.parametrize("base", ["vlog", "short-vertical", "gameplay", "screen-tutorial", "talking-head"])
@pytest.mark.parametrize("service", ["openai", "local", "none", "cli:claude-code"])
def test_service_copy_starts_off_and_keeps_the_original_style(tmp_path, monkeypatch, base, service):
    from rushes import profiles, settings

    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    settings.write({"llm.provider": "openai", "llm.model": "default"})
    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "show.toml").write_text(f'extends = "{base}"\n[cut]\nmax_pause = 1.7\n')
    dirs = [str(folder)]
    ai.choose_profile("show", dirs, "none", None)
    c = make_client(tmp_path)
    saved = c.post("/api/profile/save", headers=AUTH, json={"name": "New show", "extends": "show"})
    assert saved.status_code == 200, saved.text
    copy = profiles.load("new-show", dirs)
    assert copy.get("llm.provider") == "none" and copy.section("cut") == profiles.load("show", dirs).section("cut")
    ai.choose_profile("new-show", dirs, service, "another")
    assert profiles.load("new-show", dirs).get("llm.provider") == ("auto" if service == "local" else service)
    assert profiles.load("show", dirs).get("llm.provider") == "none"


def test_make_a_profile_for_a_service_without_changing_the_family(tmp_path, monkeypatch):
    from rushes import profiles

    set_home(monkeypatch, tmp_path)
    folder = tmp_path / "profiles"
    folder.mkdir()
    source = folder / "show.toml"
    source.write_text('extends = "vlog"\n[cut]\nmax_pause = 1.7\n[llm]\nprovider = "none"\n')
    (folder / "private.toml").write_text('extends = "show"\n')
    before = source.read_bytes()
    c = make_client(tmp_path)
    choice = {"profile": "show", "service": "local"}
    refused = c.post("/api/ai/choose", headers=AUTH, json=choice)
    assert refused.status_code == 400
    assert "Nothing changed" in refused.json()["error"]["message"]
    body = {"name": "Public show", "extends": "show"}
    saved = c.post("/api/profile/save", headers=AUTH, json=body)
    assert saved.status_code == 200, saved.text
    name = saved.json()["data"]["name"]
    assert name == "public-show"
    assert c.post("/api/ai/choose", headers=AUTH, json={**choice, "profile": name}).status_code == 200
    for taken in (name, "private", "show", "vlog", "../outside"):
        assert c.post("/api/profile/save", headers=AUTH, json={**body, "name": taken}).is_error
    copy = profiles.load(name, [str(folder)])
    assert copy.get("cut.max_pause") == 1.7 and copy.get("llm.provider") == "auto"
    assert profiles.load("private", [str(folder)]).get("llm.provider") == "none"
    assert source.read_bytes() == before


def test_leave_a_shared_choice_alone_when_inheritance_cannot_be_checked(tmp_path):
    folder = tmp_path / "profiles"
    folder.mkdir()
    write_profile(tmp_path, 'provider = "none"')
    (folder / "other.toml").write_text('extends = "missing"\n')
    path = folder / "aitest.toml"
    before = path.read_bytes()
    with pytest.raises(RushesError, match="Nothing changed"):
        ai.choose_profile("aitest", [str(folder)], "local", None)
    assert path.read_bytes() == before


@pytest.mark.parametrize("choice", ["none", "local", "inherit"])
def test_leave_a_hand_written_table_alone_when_it_cannot_be_edited(tmp_path, choice):
    path = tmp_path / "show.toml"
    path.write_text('llm = { provider = "none" }\n')
    before = path.read_bytes()
    with pytest.raises(RushesError, match="Nothing changed"):
        ai.choose_profile("show", [str(tmp_path)], choice, None)
    assert path.read_bytes() == before


def test_turning_services_off_still_clears_inherited_job_choices(tmp_path):
    from rushes import profiles, settings

    (tmp_path / "profiles").mkdir()
    write_profile(tmp_path, "")
    dirs = [str(tmp_path / "profiles")]
    settings.write({"llm.routing": "best", "llm.frames": True, "llm.services": ["cli:claude-code"], "llm.model": "demo"})
    ai.choose_profile("aitest", dirs, "none", None)
    cfg = profiles.load("aitest", dirs).section("llm")
    assert not cfg["routing"] and not cfg["frames"] and not cfg["services"] and not cfg["model"]
    ai.choose_profile("aitest", dirs, "inherit", None)
    assert profiles.load("aitest", dirs).get("llm.frames")


@pytest.mark.parametrize("previous", [None, "local", "cli:claude-code"])
def test_turning_services_off_keeps_profiles_usable_in_agent_sessions(tmp_path, monkeypatch, previous):
    from rushes import profiles
    from rushes.profile_builder import save_profile

    folder = tmp_path / ".config" / "rushes" / "profiles"
    set_home(monkeypatch, tmp_path)
    save_profile({"name": "Garden"}, directory=folder)
    (folder / "child.toml").write_text('extends = "garden"\n')
    if previous:
        ai.choose_profile("garden", [], previous, None)
    ai.choose_profile("garden", [], "none", None)
    monkeypatch.setenv("RUSHES_PROFILE_SEARCH", "builtin,user")
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert profiles.load("garden").get("llm.provider") == "none"
    assert profiles.load("child").get("llm.provider") == "auto"


def test_profile_choice_is_not_copied_or_lost_on_replace(tmp_path):
    from rushes import profiles, settings
    from rushes.profile_builder import save_profile

    folder = tmp_path / "profiles"
    path = save_profile({"name": "Harbour"}, directory=folder)
    (folder / "other.toml").write_text('extends = "harbour"\n')
    settings.write({"llm.provider": "none"})
    c = make_client(tmp_path)
    r = c.post("/api/ai/choose", headers=AUTH, json={"profile": "harbour", "service": "cli:claude-code"})
    assert r.status_code == 200, r.text
    assert profiles.load("other", [str(folder)]).get("llm.provider") == "none"
    save_profile({"name": "Harbour", "pacing": "tight"}, directory=folder, overwrite=True)
    assert profiles.load(str(path)).get("llm.provider") == "cli:claude-code"


def test_only_a_saved_profile_can_be_changed(tmp_path):
    from rushes import settings

    folder = tmp_path / "profiles"
    folder.mkdir()
    write_profile(tmp_path, "")
    path = folder / "aitest.toml"
    before = path.read_bytes()
    (folder / "alias.toml").symlink_to(path)
    c = make_client(tmp_path)
    for profile in ("", None, False, [], "../aitest", "missing", "alias", "talking-head", "base"):
        r = c.post("/api/ai/choose", headers=AUTH, json={"profile": profile, "service": "none"})
        assert 400 <= r.status_code < 500, r.text
    for extra in ({"key": "k"}, {"service": "jobs", "jobs": {}}, {"service": "other"}, {"model": "a\nb"}):
        body = {"profile": "aitest", "service": "local", **extra}
        assert c.post("/api/ai/choose", headers=AUTH, json=body).status_code == 400
    assert not settings.exists() and path.read_bytes() == before


def test_storyboard_and_questions_use_only_the_saved_service(tmp_path, monkeypatch):
    from rushes import profiles, settings
    from rushes.pipeline import Ctx
    from rushes.storyboard.propose import Story

    calls = []

    def answer(self, system, user, schema=None, **kwargs):
        calls.append((self.cfg["job"], self.cfg["provider"], self.cfg["model"]))
        return '{"answer":"The harbour opens the story."}'

    monkeypatch.setattr(llm.Provider, "complete", answer)
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    settings.write({"llm.provider": "none"})
    (tmp_path / "profiles").mkdir()
    take = tmp_path / "take"
    take.mkdir()
    write_profile(tmp_path, "")
    c = make_client(tmp_path)
    for service in ("openai", "none"):
        choice = {"profile": "aitest", "service": service}
        if service == "openai":
            choice["model"] = "example"
        assert c.post("/api/ai/choose", headers=AUTH, json=choice).status_code == 200
        p = profiles.load("aitest", [str(tmp_path / "profiles")])
        ctx = Ctx(take, take / "_rushes" / p.name, p)
        story = Story(ctx, {}, [], lambda *a: None)
        result = story.ask("opening", "What comes first?", {"type": "object"})
        r = c.post("/api/takes/take/thread", headers=AUTH, json={"profile": p.name, "mode": "ask", "text": "What opens it?"})
        assert r.status_code == 200, r.text
        reply = r.json()["data"]["reply"]["text"]
        if service == "openai":
            assert result and result["answer"] == reply == "The harbour opens the story."
        else:
            assert result is None and "profile" in reply
        assert calls == [("storyboard", "openai", "example"), ("notes", "openai", "example")]


def test_settings_are_separate_from_a_profile_named_like_the_default(tmp_path):
    from rushes import settings

    settings.write({"llm.provider": "none"})
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles/talking-head.toml").write_text('extends = "builtin:talking-head"\n[llm]\nprovider = "auto"\n')
    c = make_client(tmp_path)
    assert c.get("/api/ai?profile=talking-head", headers=AUTH).json()["data"]["own"]
    defaults = c.get("/api/ai", headers=AUTH).json()["data"]
    assert not defaults["own"] and defaults["provider"] == "none"


def test_misplaced_profile_cannot_change_the_default(tmp_path):
    from rushes import settings

    c = make_client(tmp_path)
    r = c.post("/api/ai/choose?profile=harbour", headers=AUTH, json={"service": "none"})
    assert r.status_code == 400 and not settings.exists()


def test_a_profile_choice_never_writes_through_a_linked_profiles_folder(tmp_path):
    folder = tmp_path / "other"
    folder.mkdir()
    (tmp_path / "profiles").symlink_to(folder, target_is_directory=True)
    write_profile(tmp_path, "")
    path = folder / "aitest.toml"
    before = path.read_bytes()
    c = make_client(tmp_path)
    r = c.post("/api/ai/choose", headers=AUTH, json={"profile": "aitest", "service": "none"})
    assert r.status_code == 400 and path.read_bytes() == before


def test_profile_choice_stays_in_one_profile(tmp_path, monkeypatch):
    from rushes import profiles, settings

    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    (tmp_path / "profiles").mkdir()
    write_profile(tmp_path, "")
    settings.write({"llm.provider": "none", "llm.routing": "local", "llm.frames": True, "llm.pins": ["notes=off"]})
    before = settings.path().read_bytes()
    path = tmp_path / "profiles" / "aitest.toml"
    path.write_text(path.read_text() + "# Keep this comment\ntimeout = 42\n")
    dirs = [str(path.parent)]
    c = make_client(tmp_path)
    body = {"profile": "aitest", "service": "openai", "model": "demo"}
    r = c.post("/api/ai/choose", headers=AUTH, json=body)
    assert r.status_code == 200, r.text
    assert SECRET not in r.text + path.read_text()
    assert "# Keep this comment" in path.read_text()
    cfg = profiles.load("aitest", dirs).section("llm")
    assert cfg["timeout"] == 42 and cfg["provider"] == "openai" and cfg["model"] == "demo"
    assert cfg["api_key_env"] == "OPENAI_API_KEY" and not cfg["detect"] and not cfg["frames"]
    for job in ("storyboard", "notes", "copilot"):
        tiers, _ = llm.tiers({**cfg, "job": job})
        assert [t.provider.cfg["provider"] for t in tiers] == ["openai"]
    assert c.get("/api/ai?profile=aitest&job=copilot", headers=AUTH).json()["data"]["copilot"]
    assert c.get("/api/ai?profile=aitest", headers=AUTH).json()["data"]["own"]
    assert not c.get("/api/ai", headers=AUTH).json()["data"]["own"]
    assert profiles.load("talking-head", dirs).get("llm.provider") == "none"
    assert settings.path().read_bytes() == before


def test_profile_choice_leaves_settings_in_a_profile_folder_alone(tmp_path, monkeypatch):
    from rushes import settings

    folder = tmp_path / "profiles"
    folder.mkdir()
    monkeypatch.setenv("RUSHES_SETTINGS", str(folder / "settings.toml"))
    settings.write({"llm.provider": "none"})
    before = settings.path().read_bytes()
    c = make_client(tmp_path)
    r = c.post("/api/ai/choose", headers=AUTH, json={"profile": "settings", "service": "local"})
    assert r.status_code == 400 and settings.path().read_bytes() == before
