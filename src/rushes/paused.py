"""One POSIX supervisor per edit. Only the supervisor signals its own, still unreaped child.

The supervisor leads a new session. The edit leads a separate group in that session. Its number stays
reserved through the last group signal, even if it exits or forks during cancellation. No process table
or lock file is used to find it: ``ps`` is only asked when macOS refuses a signal to the group, which it
does when nothing but the ended edit is left in it. If the supervisor itself dies, POSIX sends SIGHUP and
SIGCONT to the newly orphaned stopped group. A program that ignores SIGHUP can continue.

Invariants:
- Losing Studio while paused ends the edit. Test: tests/test_paused.py::test_a_killed_studio_frees_the_project
- Cancellation survives Studio. Test: tests/test_paused.py::test_cancel_finishes_after_studio_dies
- Group cleanup precedes reaping. Test: tests/test_paused.py::test_child_is_never_reaped_before_group_cleanup
- A refused signal is an error unless nothing is left to signal. Test: tests/test_paused.py::test_a_refused_signal_is_an_error_while_anything_lives
- The edit's exit code is always collected. Test: tests/test_paused.py::test_the_exit_code_is_collected_when_the_last_signal_is_refused
"""

# Also run by path with python -I -S. Keep this file independent of the package and the working directory.
from __future__ import annotations

import contextlib
import os
import select
import signal
import socket
import subprocess
import sys
import threading
import time
from sys import executable
from typing import Any, BinaryIO

GRACE_S = 5.0


@contextlib.contextmanager
def _exit(pid: int):
    """Wait for exit without reaping. A control request also wakes the wait."""
    if hasattr(select, "kqueue"):  # macOS, including Python builds without waitid
        with select.kqueue() as queue:
            event = select.kevent(pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD, fflags=select.KQ_NOTE_EXIT)
            try:
                queue.control([event], 0)
            except ProcessLookupError:  # already exited
                yield lambda pipe, timeout: True
                return
            yield lambda pipe, timeout: queue in select.select([queue, *pipe], [], [], timeout)[0]
        return
    try:
        fd = os.pidfd_open(pid)
    except (AttributeError, OSError):  # older Linux

        def exited(pipe, timeout):
            end = None if timeout is None else time.monotonic() + timeout
            while not os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT | os.WNOHANG):
                if end is not None and time.monotonic() >= end or select.select(pipe, [], [], 0.1)[0]:
                    return False
            return True

        yield exited
    else:
        try:
            yield lambda pipe, timeout: fd in select.select([fd, *pipe], [], [], timeout)[0]
        finally:
            os.close(fd)


def _anyone(group: int) -> bool:
    """Whether anything but ended processes is in the group; also True when ``ps`` cannot tell."""
    try:
        rows = subprocess.run(["/bin/ps", "-A", "-o", "pgid=,state="], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return True
    return any(row[0] == str(group) and row[1][0] != "Z" for row in map(str.split, rows.splitlines()) if len(row) == 2)


def _signal(pid: int, sig: int, soon: float = 0.0) -> bool:
    """Signal the edit's group: False when nothing is left in it. macOS answers EPERM for a group of ended processes
    only, Linux nothing. Any other refusal is raised, after ``soon`` seconds."""
    until = time.monotonic() + soon
    while True:
        try:
            os.killpg(pid, sig)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            with _exit(pid) as exited:
                if exited([], 0) and not _anyone(pid):
                    return False
            if time.monotonic() >= until:
                raise
        time.sleep(0.02)


def _serve(child: subprocess.Popen, channel: BinaryIO, agent: bool) -> int:
    """Acknowledge a control only after applying it. EOF means the server is gone."""
    pid = child.pid
    try:
        with _exit(pid) as exited:
            channel.write(f"{pid}\n".encode())
            held = False
            while not exited([channel], None):
                line = channel.readline()
                if exited([], 0):
                    break
                if not line and not (held or agent):
                    exited([], None)  # a running Studio edit can finish on its own
                    break
                if line in (b"pause\n", b"resume\n"):
                    hold = line == b"pause\n"
                    try:
                        if not _signal(pid, signal.SIGSTOP if hold else signal.SIGCONT):
                            break
                        held, said = hold, b"ok\n"
                    except PermissionError:
                        said = b"refused\n"  # the edit goes on as it was
                    with contextlib.suppress(OSError):
                        channel.write(said)
                    continue
                # Once cancellation starts it needs no further message from the server.
                grace = float(line.split()[1]) if line else GRACE_S
                if line.startswith(b"whole "):
                    _signal(pid, signal.SIGTERM, 1.0)
                else:
                    os.kill(pid, signal.SIGTERM)
                if held:
                    _signal(pid, signal.SIGCONT, 1.0)
                with contextlib.suppress(OSError):
                    channel.write(b"ok\n")
                exited([], grace)
                break
    finally:
        try:
            _signal(pid, signal.SIGKILL, 1.0)
        finally:
            code = child.wait()
    return code


def main(argv: list[str]) -> int:
    import fcntl  # POSIX only

    channel_fd, mode, lock, passed, *cmd = argv
    fds = tuple(map(int, passed.split())) if passed else ()
    with os.fdopen(int(channel_fd), "r+b", buffering=0) as channel:
        if lock:
            fd = int(lock)
            data = str(os.getpid()).encode()
            os.pwrite(fd, data, 1)
            os.ftruncate(fd, len(data) + 1)
        signal.signal(signal.SIGCHLD, signal.SIG_DFL)  # keep the leader until wait(), even if the server ignored SIGCHLD
        signal.signal(signal.SIGHUP, signal.SIG_DFL)
        child = subprocess.Popen(cmd, pass_fds=fds, process_group=0)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        for fd in fds:
            if str(fd) != lock:
                os.close(fd)
        code = _serve(child, channel, mode == "agent")
        if lock:
            fcntl.flock(int(lock), fcntl.LOCK_UN)  # Studio may still have its copy
    if code < 0:  # report the child's signal through Popen.wait()
        if -code != signal.SIGKILL:
            signal.signal(-code, signal.SIG_DFL)
        os.kill(os.getpid(), -code)
    return code


class Watch:
    """Server end of the private channel. The PID is for display only."""

    def __init__(self, argv: list[str], *, agent: bool = False, lock_fd: int | None = None, pass_fds=(), **kw: Any):
        self._lock = threading.Lock()
        server, child = socket.socketpair()
        with server, child:
            args = [str(child.fileno()), "agent" if agent else "studio", str(lock_fd or ""), " ".join(map(str, pass_fds))]
            cmd = [executable, "-I", "-S", os.path.abspath(__file__), *args, *argv]
            self.proc = subprocess.Popen(cmd, pass_fds=(*pass_fds, child.fileno()), start_new_session=True, **kw)
            self._pipe = os.fdopen(server.detach(), "r+b", buffering=0)
        line = self._pipe.readline()
        if not line:
            self.close()
            self.proc.wait()
            raise OSError("the edit could not start")
        self.pid = int(line)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.proc, name)

    def control(self, command: str) -> None:
        with self._lock:
            try:
                self._pipe.write(f"{command}\n".encode())
                said = self._pipe.readline()
            except (OSError, ValueError):
                said = b""
            if said == b"ok\n":
                return
            if said == b"refused\n":
                raise PermissionError(f"the system refused to {command} the edit")
            raise ProcessLookupError("the edit has ended")

    def close(self) -> None:
        with self._lock:
            self._pipe.close()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
