"""Managed plugins use the same subprocess protocol as personal installs, with a reviewed contract and job limits."""

import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from rushes.engines.graphics import GraphicsReq, GraphicsRes
from rushes.engines.ports import EngineCtx, EngineError, Manifest
from rushes.engines.subprocess_adapter import JobLimits, SubprocessEngine
from rushes.ffpipe import Pipe

from .programs import gone

REVIEWED = Manifest(
    id="graphics/example",
    family="graphics",
    licence="MIT",
    version="1",
    isolation="subprocess",
    backends=("cpu",),
    params_schema={"type": "object", "additionalProperties": False},
)
REQ = GraphicsReq(Path("."), {}, 1, 1, 20, 20)

PROGRAM = """
import json, os, subprocess, sys, time
from pathlib import Path

manifest = json.loads(sys.argv[1])
mode = sys.argv[2]
msg = json.load(sys.stdin)
home = Path.home()
assert home.samefile(Path.cwd()) and home.samefile(os.environ["TMP"])
assert "PLUGIN_SECRET" not in os.environ and "GPU_ACCESS_KEY" not in os.environ
assert "loopback-only" in os.environ["NODE_OPTIONS"]
assert "PYTHONPATH" not in os.environ

if msg["op"] == "manifest":
    print(json.dumps({"ok": True, "manifest": manifest}))
elif msg["op"] == "probe":
    print(json.dumps({"ok": True, "available": True}))
else:
    folder = Path(msg["req"]["out_dir"])
    clip = folder / "clip.mov"
    clip.write_text(str(home))
    if mode == "hang":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        (folder / "child.pid").write_text(str(child.pid))
        while True:
            print('{"progress":0.1}', flush=True)
            time.sleep(0.02)
    if mode == "garbage":
        print("garbage")
    if mode == "progress":
        print('{"progress":true}')
    if mode == "large":
        print("x" * 1100000)
    if mode == "many":
        clip.write_bytes(bytes(65536))
    if mode == "link":
        (folder / "other").hardlink_to(clip)
    if mode == "symlink":
        (folder / "other").symlink_to(clip)
        clip = folder / "other"
    if mode == "duplicate":
        print(json.dumps({"ok": True, "res": {"clip": clip.name, "frames": 1}}))
    print(json.dumps({"ok": True, "res": {"clip": clip.name, "frames": 1}}))
"""


def _engine(mode="", *, limits=None, **changes):
    manifest = {**dataclasses.asdict(REVIEWED), **changes}
    return SubprocessEngine(
        [sys.executable, "-I", "-c", PROGRAM, json.dumps(manifest), mode],
        expected=REVIEWED,
        request_type=GraphicsReq,
        limits=limits or JobLimits(),
    )


@pytest.fixture
def job(tmp_path):
    return EngineCtx(backend="cpu", scratch=tmp_path, params={}, log=lambda *_: None)


def test_managed_environment(job, monkeypatch):
    for key in ["PLUGIN_SECRET", "GPU_ACCESS_KEY", "NODE_OPTIONS", "PYTHONPATH"]:
        monkeypatch.setenv(key, "private")
    engine = _engine()
    assert engine.manifest is REVIEWED
    assert engine.probe("cpu")
    result = engine.run(REQ, job)
    assert result == GraphicsRes(job.scratch.resolve() / "clip.mov", 1)
    assert not Path(result.clip.read_text()).exists()


def test_windows_hides_adapter_and_film(monkeypatch):
    """The studio starts a Python adapter, which starts the native film and encoder."""
    from rushes import procs

    flags = []

    def start(_cmd, **kwargs):
        flags.append(kwargs.get("creationflags", 0))
        raise OSError("test launch")

    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(subprocess, "Popen", start)
    with pytest.raises(EngineError, match="cannot start"):
        _ = _engine().manifest
    with pytest.raises(OSError, match="test launch"):
        Pipe(["film.exe"], stdout=True)
    assert flags == [procs.start_flags() | subprocess.CREATE_NO_WINDOW, subprocess.CREATE_NO_WINDOW]


def test_mismatched_manifest():
    for change in [{"jobs": ["another"]}, {"licence": "BSD"}, {"first_frame_mask": 0}, {"backends": ["cuda"]}]:
        with pytest.raises(EngineError, match="manifest differs"):
            _engine(**change).manifest  # noqa: B018


def test_command_and_request_are_typed(job):
    with pytest.raises(ValueError, match="fixed program"):
        SubprocessEngine(["example"], expected=REVIEWED, request_type=GraphicsReq)
    for req in [{}, dataclasses.replace(REQ, duration=float("nan"))]:
        with pytest.raises(EngineError) as err:
            _engine().run(req, job)
        assert err.value.kind == "bad_input"
    job.params = {"unknown": 2}
    with pytest.raises(EngineError, match="invalid engine parameters"):
        _engine().run(REQ, job)


@pytest.mark.parametrize(
    "mode",
    [
        "garbage",
        "progress",
        "large",
        "duplicate",
        "link",
        pytest.param("symlink", marks=pytest.mark.skipif(os.name == "nt", reason="symlink privilege")),
    ],
)
def test_bad_output(mode, job):
    with pytest.raises(EngineError) as err:
        _engine(mode).run(REQ, job)
    assert err.value.kind == "protocol"


def test_output_limit(job):
    with pytest.raises(EngineError, match="output limit exceeded"):
        _engine("many", limits=JobLimits(bytes=2048)).run(REQ, job)


def test_cancel_stops_children(job):
    marker = job.scratch / "child.pid"
    job.cancelled = lambda: marker.exists()
    with pytest.raises(EngineError, match="cancelled"):
        _engine("hang").run(REQ, job)
    assert gone(int(marker.read_text()))


def test_progress_cannot_extend_deadline(job):
    with pytest.raises(EngineError, match="time limit exceeded"):
        _engine("hang", limits=JobLimits(seconds=1)).run(REQ, job)
    assert gone(int((job.scratch / "child.pid").read_text()))


@pytest.mark.skipif(os.name == "nt", reason="Windows enforces hard limits in its job object")
def test_group_limits(job):
    with pytest.raises(EngineError, match="too many processes"):
        _engine("hang", limits=JobLimits(seconds=5, processes=1)).run(REQ, job)
    with pytest.raises(EngineError, match="memory limit exceeded"):
        _engine("hang", limits=JobLimits(seconds=5, memory=1024)).run(REQ, job)


@pytest.mark.node
def test_browser_children(tmp_path):
    """Puppeteer asks for a separate group. A browser must still go with its renderer and start without a console."""
    from rushes import tools

    node, reason = tools.find_node()
    if not node:
        pytest.skip(reason)
    check_browser_children(tmp_path, node)


def check_browser_children(tmp_path, node):
    from rushes import closed, procs

    from .programs import end

    script = tmp_path / "Navigateur privé.cjs"
    script.write_text(
        """
        const { spawn } = require('node:child_process');
        const child = spawn(process.argv[2], ['-c', process.argv[3]], {
          detached: true, windowsHide: false, stdio: ['ignore', 'pipe', 'ignore']
        });
        child.stdout.once('data', message => {
          console.log(process.pid, message.toString().trim());
          child.stdout.destroy();
          child.unref();
        });
        """,
        encoding="utf-8",
    )
    code = (
        "import ctypes, os, time\n"
        "group = ctypes.windll.kernel32.GetConsoleWindow() if os.name == 'nt' else os.getpgrp()\n"
        "print(os.getpid(), group, flush=True)\n"
        "time.sleep(30)"
    )
    env = closed.page_env() | closed.node_env(9) | {"RUSHES_RENDER_JOB": "1"}
    result = procs.run_group(
        [node, str(script), sys.executable, code],
        timeout=20,
        env=env,
        encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert result.returncode == 0, result.stderr
    parent, child, group = map(int, result.stdout.split())
    if not gone(child):
        end(child)
        pytest.fail("A browser process survived its renderer.")
    assert group == (0 if os.name == "nt" else parent)
