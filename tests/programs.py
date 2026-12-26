"""Stand-in programs and process questions that mean the same on every system."""

from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import threading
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

# A run with a program of its own (as ffmpeg is) that ends at once on a polite stop, and notes in ``asked`` that it got one.
# The run is slower to hear of it: a stop that reaches both makes the program end first, and its step count as failed.
RUN_WITH_PROGRAM = """
import pathlib, signal, subprocess, sys, time
ready, asked = map(pathlib.Path, sys.argv[1:3])
helper = '''
import pathlib, signal, sys, time
def stop(*_):
    pathlib.Path(sys.argv[2]).touch()
    sys.exit(255)
signal.signal(signal.SIGTERM, stop)
pathlib.Path(sys.argv[1]).touch()
time.sleep(300)
'''
quiet = {k: subprocess.DEVNULL for k in ("stdin", "stdout", "stderr")}
def stop(*_):
    time.sleep(0.5)
    sys.exit(143)
signal.signal(signal.SIGTERM, stop)
subprocess.Popen([sys.executable, "-c", helper, str(ready), str(asked)], **quiet)
time.sleep(300)
"""


HANG_S = 60.0  # only ends a test that hangs: no test depends on how much of it is used


def is_written(file: Path) -> bool:
    try:
        return file.stat().st_size > 0
    except OSError:
        return False


def read_when_written(file: Path) -> str:
    """The text of a file that a program writes in one go, once it is there."""
    end = time.monotonic() + HANG_S
    while not is_written(file):
        assert time.monotonic() < end, f"no program wrote {file.name}"
        time.sleep(0.02)
    return file.read_text()


def expires_once_written(monkeypatch, limit: float, file: Path) -> None:
    """Make a time limit of ``limit`` seconds (of ``Popen.communicate`` or a ``threading.Timer``) pass at the moment
    ``file`` has text, however long the programs behind it take to start. Any other limit stays as it is, so code that
    waits with a wrong one does not pass."""
    communicate, timer = subprocess.Popen.communicate, threading.Timer

    def communicate_until(self, input=None, timeout=None):  # noqa: A002
        if timeout == limit:
            end = time.monotonic() + HANG_S
            while not is_written(file) and self.poll() is None:
                assert time.monotonic() < end, f"no program wrote {file.name}"
                time.sleep(0.02)
            timeout = 0 if is_written(file) else timeout
        return communicate(self, input, timeout)

    class TimerUntil(timer):
        def run(self) -> None:
            if self.interval == limit:
                end = time.monotonic() + HANG_S
                while not is_written(file) and time.monotonic() < end and not self.finished.wait(0.02):
                    pass
                self.interval = 0
            super().run()

    monkeypatch.setattr(subprocess.Popen, "communicate", communicate_until)
    monkeypatch.setattr(threading, "Timer", TimerUntil)


class ClockUntilWritten:
    """The ``time`` module for code that compares ``time.monotonic()`` with a limit: the clock stands still until
    ``file`` has text, then ``limit`` seconds have passed, and no more: code with a longer limit does not get past it.
    ``goes_on``: from then on it runs, for code that starts to count only when it first looks."""

    def __init__(self, limit: float, file: Path, *, goes_on: bool = False) -> None:
        self.limit, self.file, self.goes_on = limit, file, goes_on
        self.begun, self.reached = time.monotonic(), None

    def __getattr__(self, name: str):
        return getattr(time, name)

    def monotonic(self) -> float:
        now = time.monotonic()
        if self.reached is None:
            if not is_written(self.file):
                assert now < self.begun + HANG_S, f"no program wrote {self.file.name}"
                return self.begun
            self.reached = now
        assert now < self.reached + HANG_S, f"still waiting long after a limit of {self.limit:g} s"
        return self.begun + self.limit + (now - self.reached if self.goes_on else 0.001)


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


def bash() -> str:
    """The bash that runs this repository's scripts. On Windows the plain name starts System32's bash.exe (the Linux
    subsystem) before anything on PATH, so it is the one that came with Git."""
    if os.name != "nt":
        return "bash"
    core = Path(subprocess.run(["git", "--exec-path"], capture_output=True, encoding="utf-8", check=True).stdout.strip())
    for root in core.parents:  # <Git>/mingw64/libexec/git-core
        if (program := root / "bin" / "bash.exe").is_file():
            return str(program)
    raise FileNotFoundError(f"no bash.exe beside Git ({core})")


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


def without_agent_programs(path: str) -> str:
    """``path`` without the agent programs a developer has installed (claude, codex, ...), so no test, and nothing a test
    starts, can run one under their login. A folder that holds one is replaced by a folder of links to everything else
    in it; on Windows, where a link needs special rights, that folder is left out."""
    from rushes.agent.detect import KNOWN

    folders = []
    for folder in path.split(os.pathsep):
        # a relative or empty entry is the working folder, which is not a place this suite installs programs in
        if not folder or not any(shutil.which(cli.exe, path=folder) for cli in KNOWN):
            folders.append(folder)
        elif os.name != "nt":
            links = Path(tempfile.mkdtemp(prefix="rushes-test-path-"))
            atexit.register(shutil.rmtree, links, ignore_errors=True)
            names = {cli.exe for cli in KNOWN}
            for program in Path(folder).iterdir():
                if program.name not in names:
                    (links / program.name).symlink_to(program.absolute())
            folders.append(str(links))
    return os.pathsep.join(folders)
