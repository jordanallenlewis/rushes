"""Run a program on a file from outside: for a limited time, and no longer than somebody wants it (#1100)."""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable

from .net import Stopped


def run(cmd: list[str], seconds: float, stop: Callable[[], bool] | None = None) -> tuple[int, bytes]:
    """``(exit code, what it printed)``. Raises ``subprocess.TimeoutExpired`` after ``seconds`` and ``Stopped`` as soon as
    ``stop`` says so; the program is ended in both cases before this returns."""
    end = time.monotonic() + seconds
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as p:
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
            p.kill()
            raise
