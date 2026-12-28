"""Ends a paused run when the studio that paused it is gone, so that it does not hold its project for ever.

The server of an agent's tools (``rushes mcp``) pauses its runs in the same way: here it is "the studio" too.

A paused run is stopped (SIGSTOP): it uses nothing, keeps its folder's lock and cannot act by itself. While the studio is
open it offers Resume and Cancel. When the studio is killed or crashes, nobody can: the next one does not know the run.
So for as long as a run is paused, a small helper process, this file, waits on a pipe whose other end only the studio
holds:

- A byte arrives (the run goes on, ended or was cancelled): the helper ends and touches nothing.
- The pipe closes without one: the studio is gone. A run that is still stopped is ended as Cancel does it: SIGTERM to the
  run, SIGCONT to its group, SIGKILL for what is left. The steps it finished stay. A run that is not stopped is left alone.

The pipe closes only when the studio's process ends, never because it is slow or the computer sleeps. A process is
always meant by its id and its start time together, so an id the system gives out again is never touched.
Windows cannot pause a run, so nothing here runs there.

Invariants:
- A paused run ends with its studio, and its project is free. Test: tests/test_paused.py::test_a_killed_studio_frees_the_project
- No helper outlives the pause. Test: tests/test_paused.py::test_no_helper_is_left
- Only that one run is ended. Test: tests/test_paused.py::test_only_the_run_of_the_studio_that_is_gone_ends
"""

# Started by path as a program of its own (python -I -S), so only the standard library is imported here.
from __future__ import annotations

import os
import selectors
import signal
import subprocess
import sys
import time

GRACE_S = 5.0  # as Cancel in the studio
START_S = 2.0  # wait only for the helper to start, never time the pause
SOON_S = 2.0  # the studio may be gone in the moment between starting the helper and stopping the run
READY = b"r"
COLUMNS = ("-o", "pid=", "-o", "pgid=", "-o", "state=", "-o", "lstart=")  # one each: macOS reads "a=,b=" as one heading


def _ps(*args: str) -> list[list[str]]:
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C", "TZ": "UTC"}
    done = subprocess.run(["ps", *args], capture_output=True, encoding="utf-8", env=env, check=False)  # noqa: S603, S607
    return [line.split(None, 3) for line in done.stdout.splitlines()]


def table() -> dict[int, tuple[int, str, str]]:
    """Every process: its id, and its group, its state (``T``: stopped, ``Z``: ended) and when it started."""
    if sys.platform.startswith("linux"):
        found = {}
        for name in os.listdir("/proc"):
            if name.isdigit() and (row := _proc(int(name))):
                found[int(name)] = row
        return found
    rows = _ps("-A", *COLUMNS)
    return {int(r[0]): (int(r[1]), r[2][:1], r[3]) for r in rows if len(r) == 4}


def _proc(pid: int) -> tuple[int, str, str] | None:
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            rest = f.read().rpartition(b")")[2].decode().split()  # the name before it may hold anything
    except OSError:
        return None
    return int(rest[2]), rest[0], rest[19]


def look(pid: int) -> tuple[int, str, str] | None:
    """The group, state and start time of ``pid``; None when there is no such process."""
    if sys.platform.startswith("linux"):
        return _proc(pid)
    rows = _ps("-p", str(pid), *COLUMNS)
    return (int(rows[0][1]), rows[0][2][:1], rows[0][3]) if rows and len(rows[0]) == 4 else None


def _stopped(row: tuple[int, str, str]) -> bool:
    group, state, _ = row
    # During vfork the leader can be waiting in D for its stopped child. D alone can just mean slow I/O.
    return state == "T" or (state == "D" and any(g == group and s == "T" for g, s, _ in table().values()))


def stopped(pid: int) -> bool:
    """Whether ``pid`` is a paused process. False where that cannot be told."""
    if os.name != "posix":
        return False
    try:
        row = look(pid)
        return row is not None and _stopped(row)
    except (OSError, ValueError, IndexError):
        return False


def _send(pid: int, started: str, sig: int) -> None:
    row = look(pid)
    if row and row[1] != "Z" and row[2] == started:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def end(pid: int, started: str) -> None:
    """End the paused run ``pid`` and everything in its group, as Cancel does."""
    seen: dict[int, str] = {}  # its group, each by id and start time: they can still be told apart when the run is gone

    def alive() -> bool:
        now = table()
        me = now.get(pid)
        if me is None or me[1] == "Z" or me[2] != started:
            return False
        seen.update({p: row[2] for p, row in now.items() if row[0] == pid})
        return True

    if not alive():
        return
    _send(pid, started, signal.SIGTERM)
    for p, at in seen.items():
        _send(p, at, signal.SIGCONT)  # a stopped process cannot act on SIGTERM
    until = time.monotonic() + GRACE_S
    while alive() and time.monotonic() < until:
        time.sleep(0.1)
    for p, at in seen.items():
        _send(p, at, signal.SIGKILL)


def main(argv: list[str]) -> int:
    pid, started = int(argv[0]), argv[1]
    os.write(1, READY)
    os.close(1)
    if os.read(0, 1):
        return 0  # the studio is there and says it is over
    until = time.monotonic() + SOON_S
    while (row := look(pid)) and row[2] == started and row[1] != "Z":
        if _stopped(row):
            end(pid, started)
            break
        if time.monotonic() >= until:
            break
        time.sleep(0.05)
    return 0


class Watch:
    """The helper for the run ``pid``, from before it is stopped until ``over``. The studio's side of the pipe is not
    inherited by any other program, so it closes with the studio and only then."""

    def __init__(self, pid: int):
        row = look(pid)
        if row is None:
            raise ProcessLookupError(pid)
        cmd = [sys.executable, "-I", "-S", os.path.abspath(__file__), str(pid), row[2]]
        self.proc = subprocess.Popen(  # noqa: S603 (this file)
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,  # what ends the studio's group (Ctrl-C) does not end the helper first
            cwd="/",
        )
        try:
            with self.proc.stdout as pipe, selectors.DefaultSelector() as ready:  # type: ignore[union-attr]
                ready.register(pipe, selectors.EVENT_READ)
                if not ready.select(START_S) or pipe.read(1) != READY:
                    raise OSError("the helper for a paused run did not start")
        except OSError:
            self.proc.kill()
            self.over()
            raise

    def over(self) -> None:
        """The run goes on, ended or was cancelled: the helper ends, and nothing else does."""
        try:
            self.proc.stdin.write(b"x")  # type: ignore[union-attr]
            self.proc.stdin.close()  # type: ignore[union-attr]
        except OSError:
            pass  # it is gone already
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # stay until the pipe tells us what happened to the server
    raise SystemExit(main(sys.argv[1:]))
