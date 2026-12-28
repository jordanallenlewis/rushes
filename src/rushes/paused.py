"""One POSIX supervisor per edit. The supervisor signals its still unreaped child and the groups it registered.

The supervisor leads a new session. The edit leads a separate group in that session. Its number stays
reserved through the last group signal, even if it exits or forks during cancellation. An anonymous file carries the edit's list
of separate groups. While the edit is stopped it cannot reap their leaders. ``ps`` checks ownership
and confirms that every group stopped. If the supervisor itself dies, POSIX sends SIGHUP and
SIGCONT to the newly orphaned stopped group. A program that ignores SIGHUP can continue.

Invariants:
- Pause includes the edit's other sessions. Test: tests/test_paused.py::test_pause_reaches_a_command_in_its_own_session
- A failed stop is undone. Test: tests/test_paused.py::test_a_refused_repeat_stop_undoes_the_first_stop
- A vanished group is forgotten. Test: tests/test_paused.py::test_cleanup_forgets_groups_that_disappeared_during_resume
- Cleanup tries every group. Test: tests/test_paused.py::test_a_refused_kill_does_not_strand_other_groups
- Losing Studio while paused ends the edit. Test: tests/test_paused.py::test_a_killed_studio_frees_the_project
- Cancellation survives Studio. Test: tests/test_paused.py::test_cancel_finishes_after_studio_dies
- Shutdown can send Cancel while a control awaits its reply. Test: tests/test_serve_runs.py::test_shutdown_sends_cancel_before_a_control_reply
- Group cleanup precedes reaping. Test: tests/test_paused.py::test_child_is_never_reaped_before_group_cleanup
- A refused signal is an error unless nothing is left to end. Test: tests/test_paused.py::test_a_refused_signal_is_an_error_while_anything_lives
- The system must show the group stopped before Pause succeeds. Test: tests/test_paused.py::test_mac_pause_needs_evidence_before_the_deadline
- A second pause sends no signal. Test: tests/test_paused.py::test_second_pause_sends_no_signal
- A late reply updates the next view. Test: tests/test_paused.py::test_a_late_answer_shows_up_without_another_command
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
import tempfile
import threading
import time
from sys import executable
from typing import Any, BinaryIO

MAC = sys.platform == "darwin"
GRACE_S, PAUSE_S = 5.0, 3.0
START_S, ANSWER_S = 30.0, 5.0  # how long the server waits for a supervisor: a hung one must not hold it up


@contextlib.contextmanager
def _exit(pid: int):
    """Wait for exit without reaping. A control request also wakes the wait."""
    if hasattr(select, "kqueue"):  # macOS, including Python builds without waitid
        with contextlib.closing(select.kqueue()) as queue:  # a kqueue has no ``with`` of its own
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


def _states(group: int, until: float) -> set[str] | None:
    """How the processes of a group are doing, a letter each: T stopped, Z ended. None when ``ps`` cannot tell."""
    try:
        left = until - time.monotonic()
        if left <= 0:
            return None
        cmd = ["/bin/ps", "-A", "-o", "pgid=,state="]
        rows = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=True, timeout=left).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return {r[1][0] for r in map(str.split, rows.splitlines()) if len(r) == 2 and r[0] == str(group)}


def _pause(pid: int, until: float | None = None) -> None:
    """Stop the edit's group. macOS loses the signal now and then for a program in its first milliseconds, the edit or
    one it has just started: it is sent again until all of them stand still."""
    if until is None:
        until = time.monotonic() + PAUSE_S
    os.killpg(pid, signal.SIGSTOP)
    try:
        while _states(pid, until) not in ({"T"}, {"T", "Z"}):
            if time.monotonic() >= until:
                raise PermissionError("the edit does not stop")
            time.sleep(0.02)
            os.killpg(pid, signal.SIGSTOP)
    except ProcessLookupError:
        raise
    except BaseException:
        os.killpg(pid, signal.SIGCONT)
        raise


def _children(pid: int, fd: int, until: float) -> list[int]:
    """The registered groups still owned by the stopped edit. Never signal a number that has been reused."""
    known = set(os.pread(fd, os.fstat(fd).st_size, 0).split())
    if not known:
        return []
    cmd = ["/bin/ps", "-A", "-o", "pid=,ppid=,pgid=,state="]
    rows = subprocess.run(cmd, capture_output=True, check=True, timeout=until - time.monotonic()).stdout
    # A wrapper may already have ended while its program still holds the output pipe.
    processes = [row.split() for row in rows.splitlines()]
    live = {group for _, _, group, state in processes if not state.startswith(b"Z")}
    return [int(g) for child, parent, g, _ in processes if child == g and child in known and int(parent) == pid and g in live]


def _pause_edit(pid: int, groups: int | None) -> list[int]:
    """Finish any start in progress, then freeze the edit before reading its list of children."""
    if groups is None:
        _pause(pid)
        return []
    import fcntl  # noqa: PLC0415

    until = time.monotonic() + PAUSE_S
    while True:
        try:
            fcntl.lockf(groups, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= until:
                raise PermissionError("a command is still starting") from None
            time.sleep(0.02)
    try:
        _pause(pid, until)
    finally:
        fcntl.lockf(groups, fcntl.LOCK_UN)
    stopped = []
    try:
        for group in _children(pid, groups, until):
            _pause(group, until)
            stopped.append(group)
        return stopped
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        for group in [*stopped, pid]:
            with contextlib.suppress(OSError):
                os.killpg(group, signal.SIGCONT)
        raise PermissionError("a command did not stop") from e


def _resume(pid: int, stopped: list[int]) -> None:
    """The edit goes last so it cannot reap a leader while we still need to signal its group."""
    resumed = []
    try:
        for group in stopped.copy():
            try:
                os.killpg(group, signal.SIGCONT)
                resumed.append(group)
            except ProcessLookupError:
                stopped.remove(group)
        os.killpg(pid, signal.SIGCONT)
    except OSError:
        for group in resumed:
            _pause(group)
        raise
    stopped.clear()


def _finish_groups(groups: list[int]) -> None:
    refused = None
    while groups:
        group = groups.pop()
        try:
            os.killpg(group, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError as e:
            refused = e
            with contextlib.suppress(OSError):
                os.killpg(group, signal.SIGCONT)
    if refused:
        raise refused


def _end(pid: int) -> None:
    """Send the edit's group a signal that ends it. A refusal is an error, unless nothing is left in the group."""
    until = time.monotonic() + 1.0  # an edit that is just ending is not counted as ended for a moment
    while True:
        try:
            return os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            return None
        except PermissionError:
            with _exit(pid) as exited:
                if MAC and exited([], 0) and (states := _states(pid, until)) is not None and states <= {"Z"}:
                    return None
            if time.monotonic() >= until:
                raise
        time.sleep(0.02)


def _serve(child: subprocess.Popen, channel: BinaryIO, groups: int | None = None) -> int:
    """Acknowledge a control only after applying it. EOF means the server is gone."""
    pid = child.pid
    stopped: list[int] = []
    try:
        with _exit(pid) as exited:
            channel.write(f"{pid}\n".encode())
            held = False
            while not exited([channel], None):
                line = channel.readline()
                if exited([], 0):
                    break
                if not line and not held:
                    exited([], None)  # a running Studio edit can finish on its own
                    break
                if line in (b"pause\n", b"resume\n"):
                    hold = line == b"pause\n"
                    try:
                        if not hold:
                            _resume(pid, stopped)
                        elif not held:
                            stopped = _pause_edit(pid, groups)
                        held, said = hold, b"ok\n"
                    except (ProcessLookupError, PermissionError):
                        if exited([], 0):  # just now
                            break
                        said = b"refused\n"  # the edit goes on as it was
                    with contextlib.suppress(OSError):
                        channel.write(said)
                    continue
                # Once cancellation starts it needs no further message from the server.
                grace = float(line.split()[1]) if line else GRACE_S
                _finish_groups(stopped)
                os.kill(pid, signal.SIGTERM)
                if held:
                    with contextlib.suppress(ProcessLookupError, PermissionError):  # refused: SIGKILL needs no resume
                        os.killpg(pid, signal.SIGCONT)
                with contextlib.suppress(OSError):
                    channel.write(b"ok\n")
                exited([], grace)
                break
    finally:
        try:
            try:
                _finish_groups(stopped)
            finally:
                _end(pid)
        finally:
            code = child.wait()
    return code


def main(argv: list[str]) -> int:
    import fcntl  # POSIX only

    inherited, lock, passed, *cmd = argv
    channel_fd = os.dup(int(inherited))  # the lowest free number: ``select`` takes none above 1023
    os.close(int(inherited))
    fds = tuple(map(int, passed.split())) if passed else ()
    with os.fdopen(channel_fd, "r+b", buffering=0) as channel, tempfile.TemporaryFile() as groups:
        if lock:
            fd = int(lock)
            data = str(os.getpid()).encode()
            os.pwrite(fd, data, 1)
            os.ftruncate(fd, len(data) + 1)
        signal.signal(signal.SIGCHLD, signal.SIG_DFL)  # keep the leader until wait(), even if the server ignored SIGCHLD
        signal.signal(signal.SIGHUP, signal.SIG_DFL)
        env = {**os.environ, "RUSHES_GROUPS_FD": str(groups.fileno())}
        child = subprocess.Popen(cmd, pass_fds=(*fds, groups.fileno()), process_group=0, env=env)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        for fd in fds:
            if str(fd) != lock:
                os.close(fd)
        code = _serve(child, channel, groups.fileno())
        if lock:
            fcntl.flock(int(lock), fcntl.LOCK_UN)  # Studio may still have its copy
    if code < 0:  # report the child's signal through Popen.wait()
        if -code != signal.SIGKILL:
            signal.signal(-code, signal.SIG_DFL)
        os.kill(os.getpid(), -code)
    return code


class Watch:
    """The run lock protects replies. Shutdown only sends. The PID is for display only."""

    def __init__(self, argv: list[str], *, lock_fd: int | None = None, pass_fds=(), **kw: Any):
        self._channel, child = socket.socketpair()
        self._writing = threading.Lock()
        self._owed: list[str] = []
        self._state, self._line = "running", b""
        with child:
            args = [str(child.fileno()), str(lock_fd or ""), " ".join(map(str, pass_fds))]
            cmd = [executable, "-I", "-S", os.path.abspath(__file__), *args, *argv]
            try:
                self.proc = subprocess.Popen(cmd, pass_fds=(*pass_fds, child.fileno()), start_new_session=True, **kw)
            except BaseException:
                self._channel.close()
                raise
        try:
            line = self._answer(START_S)
        except TimeoutError:  # once the channel is closed the supervisor ends what it may still start
            self.close()
            raise OSError("the edit could not start") from None
        if not line:
            self.close()
            self.proc.wait()
            raise OSError("the edit could not start")
        self.pid = int(line)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.proc, name)

    def _answer(self, seconds: float) -> bytes:
        """The next line of the supervisor, nothing when it has ended. TimeoutError after ``seconds``."""
        until = time.monotonic() + seconds
        while not self._line.endswith(b"\n"):
            self._channel.settimeout(max(0.001, until - time.monotonic()) if seconds else 0)
            got = self._channel.recv(1)
            if not got:
                return b""
            self._line += got
        line, self._line = self._line, b""
        if self._owed:
            command = self._owed.pop(0)
            if line == b"ok\n":
                self._state = "paused" if command == "pause" else "running"
        return line

    def send(self, command: str) -> None:
        with self._writing:
            self._channel.sendall(f"{command}\n".encode())

    def control(self, command: str) -> None:
        """TimeoutError: the supervisor does not answer. It still does what it was told once it goes on."""
        try:
            self._channel.settimeout(ANSWER_S)
            self.send(command)
            self._owed.append(command)
            while self._owed:  # answers that came too late for earlier commands go first
                said = self._answer(ANSWER_S)
                if not said:
                    break
        except TimeoutError:
            raise
        except OSError:
            said = b""
        if said == b"ok\n":
            return
        if said == b"refused\n":
            raise PermissionError(f"the system refused to {command} the edit")
        raise ProcessLookupError("the edit has ended")

    def close(self) -> None:
        self._channel.close()


def check(edit: Any) -> None:
    """Pick up late replies without waiting for a control or overwriting a final state."""
    if edit.state == "checking" and edit.lock.acquire(blocking=False):
        try:
            if edit.state == "checking":
                watch = edit.proc
                with contextlib.suppress(OSError):
                    while watch._owed and watch._answer(0):
                        pass
                    if not watch._owed:
                        edit.state = watch._state
        finally:
            edit.lock.release()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
