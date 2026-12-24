"""Stand-in programs and process questions that mean the same on every system."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from rushes.util import _pid_alive

# A child that ignores a polite stop, for stand-ins that must be ended by force. It inherits no pipe of the test.
STUBBORN = (
    "import signal, subprocess, sys\n"
    "def stubborn(pidfile):\n"
    "    code = 'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(1, flush=True); time.sleep(300)'\n"
    "    p = subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)\n"
    "    p.stdout.readline()\n"  # it ignores the signal from here on
    "    open(pidfile, 'w').write(str(p.pid))\n"
)  # fmt: skip


def fake_program(folder: Path, name: str, body: str) -> Path:
    """A program ``name`` in ``folder`` (made if missing) that runs the Python source ``body``; its path. On Windows it
    is a ``.cmd`` file beside the source, which is how npm and others install programs there."""
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        source = folder / f"{name}-program.py"
        source.write_text(body, encoding="utf-8")
        program = folder / f"{name}.cmd"
        program.write_text(f'@"{sys.executable}" "%~dp0{source.name}" %*\n', encoding="utf-8", newline="\r\n")
        return program
    program = folder / name
    program.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    program.chmod(0o755)
    return program


def set_home(monkeypatch, folder: Path) -> None:
    """Make ``folder`` the home folder: HOME, and USERPROFILE, which is what Windows goes by."""
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))


def alive(pid: int) -> bool:
    """Whether a process runs. ``os.kill(pid, 0)`` asks that on Linux and macOS; on Windows it ends the process."""
    return _pid_alive(pid)


def gone(pid: int, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return False


def end(pid: int) -> None:
    """End one process by force."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False)
    else:
        os.kill(pid, 9)
