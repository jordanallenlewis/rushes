"""``rushes serve --supervised``: what the desktop app relies on (docs/desktop.md, "Always in sync")."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

import pytest

from rushes import __version__
from rushes.cli import build_parser
from rushes.serve import main as serve_main
from rushes.serve import runs, spec

pytest.importorskip("uvicorn")
pytest.importorskip("starlette")


def _start(root, data, *flags):  # noqa: ANN001, ANN202
    env = {**os.environ, "RUSHES_DATA": str(data)}
    cmd = [sys.executable, "-m", "rushes", "serve", "--root", str(root), "--json", *flags]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)


def _get(ready: dict, path: str, token: str | None) -> int:
    req = urllib.request.Request(f"http://127.0.0.1:{ready['port']}{path}")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_supervised_server_lives_as_long_as_its_stdin(tmp_path):
    root = tmp_path / "takes"
    root.mkdir()
    p = _start(root, tmp_path / "data", "--supervised", str(spec.API))
    try:
        ready = json.loads(p.stdout.readline())
        assert ready["host"] == "127.0.0.1" and ready["port"] > 0 and not ready["lan"]
        assert (ready["api"], ready["api_min"], ready["version"]) == (spec.API, spec.API_MIN, __version__)
        assert _get(ready, "/api/runs", ready["token"]) == 200
        assert _get(ready, "/api/runs", None) == 401
        p.stdin.close()  # what happens when the app quits, or crashes
        assert p.wait(timeout=20) == 0
        assert ready["token"] not in p.stderr.read()  # the app keeps stderr in a log file
    finally:
        p.kill()
        p.wait()


def test_a_started_server_tries_to_share_again(tmp_path):
    """The owner left sharing on, but on another network: the new start says so and opens nothing."""
    from rushes import worker

    (tmp_path / "takes").mkdir()
    folder = worker.share_folder()
    folder.mkdir(parents=True)
    (folder / "sharing.json").write_text('{"on": true, "networks": ["198.51.100.0/24"]}')
    (folder / "pairs.json").write_text('{"pairs": [{"id": "p1", "name": "Editor", "token_sha256": "0"}]}')
    p = _start(tmp_path / "takes", tmp_path / "data", "--supervised", str(spec.API))
    try:
        ready = json.loads(p.stdout.readline())
        ask = urllib.request.Request(f"http://127.0.0.1:{ready['port']}/api/sharing")
        ask.add_header("Authorization", f"Bearer {ready['token']}")
        state, end = {}, time.monotonic() + 30
        while not state.get("waiting") and time.monotonic() < end:
            time.sleep(0.2)
            with urllib.request.urlopen(ask, timeout=10) as r:
                state = json.loads(r.read())["data"]
        assert state["waiting"] and state["error"] and not state["on"] and state["code"] is None
    finally:
        p.communicate(timeout=20)


def test_supervised_token_is_never_stored(tmp_path):
    root = tmp_path / "takes"
    root.mkdir()
    data = tmp_path / "data"
    tokens = []
    for _ in range(2):
        p = _start(root, data, "--supervised", str(spec.API))
        tokens.append(json.loads(p.stdout.readline())["token"])
        p.communicate(timeout=20)  # closes stdin
    assert tokens[0] != tokens[1]
    assert not (data / "serve" / "tokens").exists()


@pytest.mark.parametrize(("api", "old"), [(spec.API + 1, "engine"), (spec.API_MIN - 1, "app")])
def test_unsupported_api_is_refused_before_anything_starts(tmp_path, api, old):
    p = _start(tmp_path, tmp_path / "data", f"--supervised={api}")
    out, _ = p.communicate(timeout=20)
    env = json.loads(out.splitlines()[0])  # one line, like the ready line
    assert p.returncode == 2
    assert not env["ok"] and env["error"]["kind"] == "usage"
    assert env["data"] == {"update": old, "api": spec.API, "api_min": spec.API_MIN, "version": __version__}
    assert "update" in env["error"]["fix"]


def test_plain_serve_is_unchanged():
    assert build_parser().parse_args(["serve"]).supervised is None
    assert serve_main.refuse_supervisor(spec.API) is None


def test_stderr_tail_without_pread(monkeypatch):
    """Windows: no tail while the run's process may still write at the shared position, the real tail after."""
    monkeypatch.delattr(os, "pread", raising=False)
    run = runs.Run("r", "take", "talking-head", "out", [])
    with tempfile.TemporaryFile() as log:
        run.log = log
        log.write(b"x" * 10 + b"the end")
        log.flush()
        assert run.stderr_tail() == ""
        assert log.seek(0, io.SEEK_CUR) == 17
        run.done.set()
        assert run.stderr_tail(7) == "the end"


def test_nothing_waits_on_the_supervisors_pipe(tmp_path):
    """On Windows every library and child process that looks at standard input waited for the watching read, for good."""
    code = (
        "import os, subprocess, sys, threading\n"
        "from rushes.serve.main import stop_at_eof, take_stdin\n"
        "gone = threading.Event()\n"
        "stop_at_eof(take_stdin(), gone.set)\n"
        "assert os.read(0, 1) == b''\n"
        "child = subprocess.run([sys.executable, '-c', 'import sys; print(len(sys.stdin.read()))'], capture_output=True, timeout=30)\n"
        "assert child.stdout.strip() == b'0'\n"
        "import scipy.linalg\n"
        "assert not gone.is_set()\n"
        "print('ready', flush=True)\n"
        "assert gone.wait(30)\n"
    )
    p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        t = threading.Timer(60, p.kill)
        t.start()
        assert p.stdout.readline().strip() == "ready"
        p.stdin.close()
        assert p.wait(30) == 0
        t.cancel()
    finally:
        p.kill()
