"""Child processes of an agent session: own process group, stopped as a group (SIGTERM, then SIGKILL to all after a grace).

Tool children (`rushes ...`) and the agent program each start in a new session, so stopping one also stops whatever
it started (ffmpeg, Node, the agent's MCP server). ``stop_all`` stops every live child; ``rushes mcp`` calls it when it
exits or is terminated. A ``rushes mcp`` that is SIGKILLed cannot do that: on Linux each tool child arms
PR_SET_PDEATHSIG (``rushes.agent.child``) and takes its whole group down when the server dies. On macOS such children
run until their command finishes or its timeout would have passed; they are not stopped. A paused child cannot act on any
signal but SIGKILL, so on both a helper process ends it when the server is gone (``rushes.paused``).

Windows has no process group to signal: each child gets a Job Object (``rushes.procs``). Stopping it ends every process
in the job at once, without a grace, and the job ends with the program that holds it, however that program ends.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
from typing import Any

from .. import paused
from .. import procs as jobs

GRACE_S = 10.0  # the agent adapter's grace: SIGTERM to the agent's group, SIGKILL after this
SERVER_GRACE_S = 4.0  # `rushes mcp` stopping its tool children; shorter, so it finishes inside the adapter's grace

_LIVE: set[subprocess.Popen] = set()
_WATCHED: dict[subprocess.Popen, paused.Watch] = {}  # the children that are paused
_LOCK = threading.Lock()


def popen(argv: list[str], **kw: Any) -> subprocess.Popen:
    """Start ``argv`` in its own process group and remember it until it is reaped."""
    if os.name == "posix":
        kw["start_new_session"] = True
    else:  # pragma: no cover - Windows
        group = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        kw["creationflags"] = kw.get("creationflags", 0) | group | jobs.start_flags()
    p = subprocess.Popen(argv, **kw)
    jobs.put_in_job(p)  # Windows: the child runs only once it is in its job; nothing elsewhere
    with _LOCK:
        _LIVE.add(p)
    return p


def forget(p: subprocess.Popen) -> None:
    with _LOCK:
        _LIVE.discard(p)
        jobs.close_job(p)
    _unwatch(p)


def _unwatch(p: subprocess.Popen) -> None:
    with _LOCK:
        watch = _WATCHED.pop(p, None)
    if watch is not None:
        watch.over()


def stop_group(p: subprocess.Popen, grace: float = GRACE_S, *, whole: bool = False) -> None:
    """SIGTERM the child, then SIGKILL its process group once it has exited or ``grace`` seconds have passed, whichever
    is first. Only the child is asked, not the group: a run whose ffmpeg stops before the run hears of it would note
    that the step failed. ``whole`` asks all of them, for a program that is not ours. The group is killed even when the
    leader already exited (members it left behind still hold the group); one with no members left is ignored (ESRCH)."""
    try:
        if whole or os.name != "posix":
            _signal(p, signal.SIGTERM)
        else:
            p.send_signal(signal.SIGTERM)  # nothing when it has ended
        if hasattr(signal, "SIGCONT"):
            _signal(p, signal.SIGCONT)  # a paused process cannot handle SIGTERM
        try:
            p.wait(grace)
        except subprocess.TimeoutExpired:
            pass
        _signal(p, getattr(signal, "SIGKILL", signal.SIGTERM))
        p.wait()
    finally:
        forget(p)


def _signal(p: subprocess.Popen, sig: int) -> None:
    try:
        if os.name == "posix":
            os.killpg(p.pid, sig)
        else:  # pragma: no cover - Windows
            with _LOCK:
                if (job := getattr(p, "_rushes_job", None)) is not None:
                    jobs.terminate_job(job)
    except (ProcessLookupError, PermissionError):
        pass


def hold(p: subprocess.Popen, on: bool) -> bool:
    """Pause the child's whole group, or let it go on. False: this system has no signal for it (Windows). OSError: it was
    not paused, because nothing would end it should this process be killed."""
    if not hasattr(signal, "SIGSTOP"):  # pragma: no cover - Windows
        return False
    if on:
        with _LOCK:
            watch = _WATCHED.get(p)
            if p not in _LIVE or (watch and watch.proc.poll() is None):
                return True
        if watch:
            _unwatch(p)
        watch = paused.Watch(p.pid)  # the job lock serializes controls, leave stop_all free to run
        with _LOCK:
            if p in _LIVE:
                _WATCHED[p] = watch
                _signal(p, signal.SIGSTOP)
                return True
        watch.over()  # the job ended during startup
    else:
        _signal(p, signal.SIGCONT)
        _unwatch(p)
    return True


def reap_group(p: subprocess.Popen) -> None:
    """SIGKILL what is left of ``p``'s group after the leader exited normally (no-op when the group is empty)."""
    _signal(p, getattr(signal, "SIGKILL", signal.SIGTERM))


def live() -> list[subprocess.Popen]:
    with _LOCK:
        return [p for p in _LIVE if p.poll() is None]


def stop_all(grace: float = SERVER_GRACE_S) -> None:
    threads = [threading.Thread(target=stop_group, args=(p, grace), daemon=True) for p in live()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(grace + 5)
