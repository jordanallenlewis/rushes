"""``rushes serve --runner``: a command of the owner's own takes the place of `rushes` for the edits the studio starts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request

import pytest

from rushes.contract import RushesError
from rushes.serve import main as serve_main
from rushes.serve import spec

pytest.importorskip("uvicorn")
pytest.importorskip("starlette")

STAND_IN = """
import json, os, sys
kind, _, n = sys.argv[sys.argv.index("--events") + 1].partition(":")
if kind == "handle":  # Windows: a program inherits handles, not descriptors
    import msvcrt
    fd = msvcrt.open_osfhandle(int(n), 0)
else:
    fd = int(n)
os.write(fd, (json.dumps({"type": "run_start", "run": "elsewhere"}) + "\\n").encode())
print(json.dumps({"ok": True, "command": "run", "data": {"argv": sys.argv[1:]}, "error": None}))
"""


def _start(root, data, *flags):  # noqa: ANN001, ANN202
    cmd = [sys.executable, "-m", "rushes", "serve", "--root", str(root), "--json", *flags]
    return subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={**os.environ, "RUSHES_DATA": str(data)}
    )


def _ask(ready: dict, method: str, path: str, body: dict | None = None) -> dict:
    head = {"Authorization": f"Bearer {ready['token']}", "Content-Type": "application/json"}
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{ready['port']}{path}", data, head, method=method)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)["data"]


def _why(run: dict) -> str:
    """What a run that did not end well says itself, for the log of a failed test."""
    said = {k: v for k, v in run.items() if k != "stderr_tail"}
    return f"{json.dumps(said, indent=1)}\nits last lines:\n{run['stderr_tail']}"


def test_an_edit_starts_the_owners_command(tmp_path):
    root = tmp_path / "takes"
    (root / "one").mkdir(parents=True)
    script = tmp_path / "elsewhere.py"
    script.write_text(STAND_IN)
    p = _start(root, tmp_path / "data", "--supervised", str(spec.API), "--runner", f"'{sys.executable}' '{script}'")
    try:
        ready = json.loads(p.stdout.readline())
        run = _ask(ready, "POST", "/api/takes/one/run", {"profile": "talking-head"})
        until = time.monotonic() + 30
        while run["state"] == "running" and time.monotonic() < until:
            time.sleep(0.1)
            run = _ask(ready, "GET", f"/api/runs/{run['run_id']}")
        assert (run["state"], run["events_run"]) == ("done", "elsewhere"), _why(run)
        assert run["envelope"]["data"]["argv"][:2] == ["run", str((root / "one").resolve())]
    finally:
        p.kill()
        p.wait()


def test_a_command_that_is_not_there_is_said_at_the_start():
    assert serve_main.runner(None) is None
    assert serve_main.runner(f"'{sys.executable}' 'a b'") == [sys.executable, "a b"]
    for bad in ("", "no-such-program-here x", "'open"):
        with pytest.raises(RushesError):
            serve_main.runner(bad)
