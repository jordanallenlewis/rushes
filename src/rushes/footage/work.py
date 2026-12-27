"""Run a program on a file from outside: for a limited time, and no longer than somebody wants it (#1100)."""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable

from .. import procs
from .net import Stopped

MOST_S, LEAST_S, BYTES_S = 600.0, 20.0, 500_000


def budget(size: int) -> float:
    """How long a program may work on a file of ``size`` bytes: a small file cannot hold the computer up for long."""
    return min(MOST_S, LEAST_S + size / BYTES_S)


def run(cmd: list[str], seconds: float, stop: Callable[[], bool] | None = None) -> tuple[int, bytes]:
    """``(exit code, what it printed)``. Raises ``subprocess.TimeoutExpired`` after ``seconds`` and ``Stopped`` as soon as
    ``stop`` says so; the program is ended in both cases before this returns."""
    end = time.monotonic() + seconds
    # A launcher (e.g. Chocolatey's ffmpeg) passes stdout on to the real program. Stop both before closing the pipe.
    with subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=os.name == "posix",
        creationflags=procs.start_flags(),
    ) as p:
        procs.put_in_job(p)
        try:
            while True:
                if stop is not None and stop():
                    raise Stopped
                left = end - time.monotonic()
                try:
                    out, _ = p.communicate(timeout=max(0.01, min(0.2, left)))
                    return p.returncode, out
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= end:
                        raise
        except BaseException:
            procs._kill_group(p)
            if procs.WINDOWS:
                p.communicate()  # join the pipe reader started by communicate(timeout=...) before Popen closes stdout
            raise
        finally:
            procs.close_job(p)
