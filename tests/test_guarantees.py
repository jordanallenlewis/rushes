"""The guarantees in docs/explanation/threat-model.md that no other file tests: what a run connects to, who the studio
answers, and that every guarantee on that page names a test that exists."""

import ast
import http.server
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from .conftest import ROOT, SAMPLE, has_ffmpeg

PAGE = ROOT / "docs" / "explanation" / "threat-model.md"
MODEL_PORTS = {8080, 11434, 1234}  # where a language model server on this computer is looked for (SECURITY.md)

# Loaded by every Python program a run starts: writes down each address it asks for, then lets it go on. A name that is
# looked up counts too: that alone is a question to a server.
RECORDER = """
import os, sys
def _note(event, args):
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        to = args[1]
    elif event in ("socket.getaddrinfo", "socket.gethostbyname"):
        to = (args[0], args[1] if event == "socket.getaddrinfo" else 0)
    else:
        return
    if isinstance(to, tuple) and to[0]:
        name = to[0].decode() if isinstance(to[0], bytes) else to[0]
        line = f"{name} {to[1] or 0}\\n"
        fd = os.open(os.environ["RECORD_TO"], os.O_WRONLY | os.O_APPEND | os.O_CREAT)
        os.write(fd, line.encode())
        os.close(fd)
sys.addaudithook(_note)
"""


def strace() -> str | None:
    """strace, where it is installed and may be used: it sees every program, ffmpeg too."""
    exe = shutil.which("strace")
    ok = exe and subprocess.run([exe, "-qq", "-o", os.devnull, "true"], capture_output=True, check=False).returncode == 0
    return exe if ok else None


def connections(tmp_path: Path, argv: list[str], timeout: float = 900, **env: str) -> tuple[subprocess.CompletedProcess, set]:
    """Run ``argv`` as on a computer where Rushes was just installed; every (address, port) it asked for."""
    hook, record, trace = tmp_path / "hook", tmp_path / "asked.txt", tmp_path / "trace.txt"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text(RECORDER)
    record.touch()
    drop = re.compile(r"(?i)^(RUSHES_|XDG_|COV_|PYTEST_|.*_PROXY$|.*_API_KEY$|HF_)")
    base = {k: v for k, v in os.environ.items() if not drop.match(k)}
    home = {"HOME": str(tmp_path / "home"), "USERPROFILE": str(tmp_path / "home"), "LOCALAPPDATA": str(tmp_path / "home")}
    (tmp_path / "home").mkdir()
    spy = [exe, "-f", "-qq", "-e", "trace=connect,sendto", "-e", "signal=none", "-o", str(trace)] if (exe := strace()) else []
    done = subprocess.run(
        [*spy, *argv],
        env={**base, **home, "PYTHONPATH": str(hook), "RECORD_TO": str(record), **env},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )
    asked = {(host, int(port)) for host, port in (line.rsplit(" ", 1) for line in record.read_text().splitlines())}
    asked = {(host, port) for host, port in asked if port or not here(host)}  # an address of this computer read as a name
    if spy:
        for line in trace.read_text(errors="replace").splitlines():
            port = re.search(r"sin6?_port=htons\((\d+)\)", line)
            to = re.search(r'inet_addr\("([^"]+)"\)|inet_pton\(AF_INET6, "([^"]+)"', line)
            if port and to:
                asked.add((to[1] or to[2], int(port[1])))
    return done, asked


def rushes(*args: str) -> list[str]:
    return [sys.executable, "-m", "rushes", *args]


def here(host: str) -> bool:
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture
def take(tmp_path) -> Path:
    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    folder = tmp_path / "take"
    folder.mkdir()
    for name in ("take.mp4", "transcript.json"):
        shutil.copy(SAMPLE / name, folder / name)
    return folder


@pytest.fixture
def service():
    """A service that refuses everything, and the port it listens on."""

    class No(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _no(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_error(503)

        do_GET = do_POST = do_HEAD = do_PUT = _no

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), No)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def test_the_recorder_sees_a_program_that_a_program_starts(tmp_path, service):
    code = f"import socket; s = socket.socket(); s.connect(('127.0.0.1', {service}))"
    done, asked = connections(
        tmp_path, [sys.executable, "-c", f"import subprocess, sys; subprocess.run([sys.executable, '-c', {code!r}])"]
    )
    assert done.returncode == 0 and ("127.0.0.1", service) in asked


@pytest.mark.skipif(not has_ffmpeg() or strace() is None, reason="needs ffmpeg and strace")
def test_the_recorder_sees_ffmpeg(tmp_path, service):
    _, asked = connections(tmp_path, ["ffmpeg", "-v", "quiet", "-i", f"http://127.0.0.1:{service}/x.mp4", "-f", "null", "-"])
    assert ("127.0.0.1", service) in asked


@pytest.mark.e2e
def test_a_default_run_connects_to_nothing_but_a_model_on_this_computer(take, tmp_path):
    """The whole edit with nothing set up and nothing switched off: from the recording to the finished video."""
    done, asked = connections(tmp_path, rushes("run", str(take), "--profile", "talking-head", "--json"))
    assert (take / "_rushes" / "talking-head" / "out" / "master.mp4").is_file(), done.stderr[-2000:]
    assert {port for _, port in asked} == MODEL_PORTS  # it did look, so the recorder was there
    assert all(here(host) for host, _ in asked), asked


@pytest.mark.skipif(sys.platform == "win32", reason="a Python program there connects to itself (socketpair)")
def test_a_run_without_a_model_connects_to_nothing(take, tmp_path):
    args = ("--profile", "talking-head", "--set", "llm.provider=none", "--to", "plan", "--json")
    done, asked = connections(tmp_path, rushes("run", str(take), *args))
    assert done.returncode == 0, done.stderr[-2000:]
    assert asked == set()


@pytest.mark.e2e
def test_the_whole_edit_with_a_worker_and_no_model_connects_to_the_worker_only(take, tmp_path, service):
    args = ("--profile", "talking-head", "--set", "llm.provider=none", "--json")
    done, asked = connections(tmp_path, rushes("run", str(take), *args), RUSHES_REMOTE_URL=f"http://127.0.0.1:{service}")
    assert (take / "_rushes" / "talking-head" / "out" / "master.mp4").is_file(), done.stderr[-2000:]
    assert asked == {("127.0.0.1", service)}


def test_a_service_you_set_up_is_the_only_one_added(take, tmp_path, service):
    args = ("--profile", "talking-head", "--to", "plan", "--json")
    done, asked = connections(tmp_path, rushes("run", str(take), *args), RUSHES_REMOTE_URL=f"http://127.0.0.1:{service}")
    assert done.returncode == 0, done.stderr[-2000:]
    assert {port for _, port in asked} == MODEL_PORTS | {service} and all(here(host) for host, _ in asked)


# ------------------------------------------------------------------------------------------------ who the studio answers


def _own_address() -> str | None:
    """An address of this computer that others could reach (nothing is sent: a UDP socket only picks its way)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
        except OSError:
            return None
        found = s.getsockname()[0]
    return None if ipaddress.ip_address(found).is_loopback else found


def test_the_studio_listens_on_this_computer_only_and_asks_for_its_token(tmp_path):
    pytest.importorskip("websockets")
    env = {**os.environ, "RUSHES_DATA": str(tmp_path / "data")}
    server = subprocess.Popen(
        rushes("serve", "--root", str(tmp_path), "--port", "0"),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        ready = json.loads(server.stdout.readline())
        assert ready["host"] == "127.0.0.1" and ready["lan"] is False
        address = f"http://127.0.0.1:{ready['port']}/api/takes"
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(address, timeout=30)
        assert refused.value.code == 401
        asked = urllib.request.Request(address, headers={"Authorization": f"Bearer {ready['token']}"})
        assert urllib.request.urlopen(asked, timeout=30).status == 200
        if other := _own_address():
            with pytest.raises(OSError):
                socket.create_connection((other, ready["port"]), timeout=5).close()
    finally:
        server.terminate()
        server.wait(30)


@pytest.mark.parametrize("host", ["127.0.0.1", "10.1.2.3"])
def test_no_address_of_the_studio_answers_without_the_token(tmp_path, host):
    pytest.importorskip("httpx")
    from starlette.routing import Route, WebSocketRoute
    from starlette.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from rushes.serve.app import Config, build_app
    from rushes.serve.guard import allowed_hosts

    app = build_app(Config(root=tmp_path, token="t" * 43, hosts=allowed_hosts(host, 8765), port=8765))
    client = TestClient(app, base_url=f"http://{host}:8765")
    asked = 0
    for route in app.routes:
        path = re.sub(r"\{[^}]*\}", "x", route.path)
        if isinstance(route, WebSocketRoute):
            with pytest.raises(WebSocketDisconnect), client.websocket_connect(path):
                pass
        for method in route.methods if isinstance(route, Route) else ():
            for sent in ({}, {"Authorization": "Bearer wrong"}, {"Cookie": "rushes_t_8765=wrong"}):
                got = client.request(method, path, headers={"Content-Type": "application/json", **sent})
                assert got.status_code == 401, (method, path)
                asked += 1
    assert asked > 200


def test_the_makers_of_two_libraries_get_no_usage_reports():
    """By name: what the page promises must not shrink with the list in the code."""
    code = "import rushes, os; print(os.environ['ORT_DISABLE_TELEMETRY'], os.environ['HF_HUB_DISABLE_TELEMETRY'])"
    env = {k: v for k, v in os.environ.items() if not k.endswith("DISABLE_TELEMETRY")}
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True, timeout=120)
    assert done.stdout.split() == ["1", "1"]


def test_an_upload_is_sent_as_private_and_a_public_answer_is_an_error(tmp_path, monkeypatch):
    from rushes.publish import youtube

    video, sent = tmp_path / "v.mp4", []
    video.write_bytes(b"x")
    http = types.SimpleNamespace(MediaFileUpload=lambda *a, **k: None)
    monkeypatch.setitem(sys.modules, "googleapiclient", types.ModuleType("googleapiclient"))
    monkeypatch.setitem(sys.modules, "googleapiclient.http", http)

    def service(says: str) -> types.SimpleNamespace:
        listed = types.SimpleNamespace(execute=lambda: {"items": [{"status": {"privacyStatus": says}}]})
        videos = types.SimpleNamespace(
            insert=lambda **k: (
                sent.append(k["body"]["status"]["privacyStatus"]) or types.SimpleNamespace(next_chunk=lambda: (None, {"id": "v"}))
            ),
            list=lambda **k: listed,
        )
        return types.SimpleNamespace(videos=lambda: videos)

    meta = {"video": str(video), "snippet": {"title": "t"}}
    assert youtube.upload(meta, service=service("private"))["read_back"] == "private"
    with pytest.raises(youtube.PublishError, match="privacy mismatch"):
        youtube.upload(meta, service=service("public"))
    assert sent == ["private", "private"]


def test_a_pairing_code_ends_after_two_minutes(tmp_path):
    from rushes import lan

    pytest.importorskip("spake2")
    now = [0.0]
    pairing = lan.Pairing(tmp_path / "pairs.json", "0" * 64, clock=lambda: now[0])
    pairing.open()
    now[0] = 119.0
    assert pairing.current() is not None
    now[0] = 121.0
    assert pairing.current() is None
    with pytest.raises(lan.PairingRefused):
        pairing.begin(b"00", "somebody")


def test_an_image_service_on_the_internet_is_not_asked_about_a_take_with_a_secret(ctx_factory, tmp_path, monkeypatch):
    from rushes import disclosure
    from rushes.artifacts import write_artifact
    from rushes.generate import builtin
    from rushes.generate.providers import Capability, Request

    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    said = "the key is " + "AKIA" + "ABCDEFGHIJKLMNOP"
    write_artifact(ctx.w("sentences.json"), "sentences", [{"id": 0, "t0": 0.0, "t1": 1.0, "text": said}])
    monkeypatch.setenv("MY_URL", "https://images.example.com")
    monkeypatch.setattr(builtin.urllib.request, "build_opener", lambda *a: pytest.fail("it was asked"))
    request = Request(
        prompt="a room", output=tmp_path / "a.png", size=(8, 8), settings={"base_url_env": "MY_URL"}, capability=Capability.IMAGE
    )
    with disclosure.bound(ctx), pytest.raises(RuntimeError, match="refused before any outbound call"):
        builtin.OpenAICompatibleProvider().generate(request)


# ------------------------------------------------------------------------------------------------ the page


def _tests_in(file: Path) -> set[str]:
    return {n.name for n in ast.walk(ast.parse(file.read_text(encoding="utf-8"))) if isinstance(n, ast.FunctionDef)}


def test_every_guarantee_names_a_test_that_exists():
    text = PAGE.read_text(encoding="utf-8")
    table = text.split("## What Rushes guarantees", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in table.splitlines() if line.startswith("| ") and not line.startswith("| Guarantee")]
    assert len(rows) >= 15
    for row in rows:
        named = re.findall(r"`(tests/[\w/]+\.py)::(\w+)`", row)
        assert named, f"no test: {row}"
        for file, test in named:
            assert test in _tests_in(ROOT / file), f"{file}::{test}"


def test_the_threat_model_is_where_people_look():
    assert "docs/explanation/threat-model.md" in (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "explanation/threat-model.md" in (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
