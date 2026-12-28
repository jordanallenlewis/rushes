"""Agent and tool children. A POSIX supervisor owns each group through exit (rushes.paused).
Windows uses one kill-on-close Job Object per child (rushes.procs).
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import threading
from typing import Any

from .. import paused
from .. import procs as jobs

GRACE_S = 10.0
SERVER_GRACE_S = 4.0  # finish inside the adapter's grace

Process = subprocess.Popen | paused.Watch
_LIVE: set[Process] = set()
_LOCK = threading.Lock()


def popen(argv: list[str], **kw: Any) -> Process:
    """Start the child and remember it until it is reaped."""
    if os.name == "posix":
        p = paused.Watch(argv, agent=True, **kw)
    else:  # Windows
        group = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        kw["creationflags"] = kw.get("creationflags", 0) | group | jobs.start_flags()
        p = subprocess.Popen(argv, **kw)
        jobs.put_in_job(p)
    with _LOCK:
        _LIVE.add(p)
    if os.name != "posix":  # the job ends with its first process: one that has the output open would hold the answer
        threading.Thread(target=lambda: (p.wait(), forget(p)), daemon=True).start()
    return p


def forget(p: Process) -> None:
    with _LOCK:
        _LIVE.discard(p)
        if os.name != "posix":
            jobs.close_job(p)
            return
    p.close()


def control(p: Process, command: str) -> None:
    """Send a control to this child only. An exit closes the channel even before forget()."""
    with _LOCK:
        if p not in _LIVE or p.poll() is not None:
            raise ProcessLookupError
        if os.name != "posix":
            if command in ("pause", "resume"):
                raise NotImplementedError
            jobs.terminate_job(p._rushes_job)
            return
    p.control(command)


def stop_group(p: Process, grace: float = GRACE_S, *, whole: bool = False) -> None:
    """Ask the child to stop first, or the whole group for a program that is not ours."""
    with contextlib.suppress(ProcessLookupError, TimeoutError):  # a late helper still does it
        control(p, f"{'whole' if whole else 'cancel'} {grace}")
    p.wait()
    forget(p)


def live() -> list[Process]:
    with _LOCK:
        return [p for p in _LIVE if p.poll() is None]


def stop_all(grace: float = SERVER_GRACE_S) -> None:
    threads = [threading.Thread(target=stop_group, args=(p, grace), daemon=True) for p in live()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(grace + 5)
