"""Run ffmpeg and report its frames while it runs (``-progress``), for the in-piece progress of `rushes.events`.

Outside an open piece (`rushes.events.Events.piece`, or `rushes.events.relay`) a command runs exactly as given. Inside
one, ``-progress <file>`` is added and the file's last ``frame=`` is passed to `rushes.events.tick` every ``POLL_S``.
The output files are the same either way; the progress file lives in a temporary folder (the run's ``work/scratch``
when there is one) and is removed after.

ffmpeg never gets the caller's stdin (it would read keys from it, and on a terminal it changes the terminal's mode, which
stops a background job). ``stall_s`` stops a command whose progress has not moved for that long (a stuck encoder, #11):
the result is a `Stalled`, so the caller can retry differently or fail with a clear message instead of waiting forever.
On Windows every stop ends the program and all it started: ``ffmpeg`` there is often a small starter of the real one.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path
from threading import Event

from . import procs
from .events import piece_open, piece_scratch, tick
from .util import fitting_command, last_words

POLL_S = 0.25  # how often a running command's -progress file is read


class Stalled(subprocess.CompletedProcess):
    """The result of a command stopped by ``run(stall_s=...)``: its progress did not move for ``stall_s`` seconds."""

    def __init__(self, args: list[str], returncode: int, stdout, stderr, stall_s: float) -> None:
        super().__init__(args, returncode, stdout, stderr)
        self.stall_s = stall_s


def run(
    args: list[str],
    *,
    text: bool = True,
    scratch: Path | None = None,
    cancel: Event | None = None,
    stall_s: float | None = None,
) -> subprocess.CompletedProcess:
    """``subprocess.run(args, capture_output=True, text=text)`` with stdin closed, reporting frames inside an open
    piece. Never raises on a non-zero exit (callers decide). ``cancel`` stops a live process so a caller can restart it
    with a changed resource allocation. ``stall_s``: kill the process once its ``-progress`` output has not moved for
    that many seconds and return a `Stalled`."""
    with fitting_command(args) as fitting:
        return _run(fitting, text, scratch, cancel, stall_s)


def _run(
    args: list[str], text: bool, scratch: Path | None, cancel: Event | None, stall_s: float | None
) -> subprocess.CompletedProcess:
    report = piece_open()
    if (not report and cancel is None and stall_s is None) or not args:
        words = {"encoding": "utf-8", "errors": "replace"} if text else {}
        return subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, **words)  # noqa: S603
    scratch = scratch or (piece_scratch() if report else None)  # never the system temp folder when the run has one
    if scratch is not None:
        scratch.mkdir(parents=True, exist_ok=True)
    name = f"ff-progress-pid{os.getpid()}-"  # whose it is: what a killed run leaves is removed by the next (workfiles)
    with tempfile.TemporaryDirectory(prefix=name, dir=scratch, ignore_cleanup_errors=procs.WINDOWS) as d:
        prog, out, err = Path(d) / "progress", Path(d) / "out", Path(d) / "err"
        with open(out, "wb") as fo, open(err, "wb") as fe:
            watch = report or stall_s is not None
            cmd = [args[0], "-progress", str(prog), *args[1:]] if watch else args
            flags = procs.start_flags()
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=fo, stderr=fe, creationflags=flags)  # noqa: S603
            procs.put_in_job(proc)  # Windows: it runs only once it is in its job; nothing elsewhere
            mark, moved, stalled = None, time.monotonic(), False
            try:
                while True:
                    if cancel is not None and cancel.is_set():
                        procs._kill(proc)
                        rc = proc.wait()
                        break
                    try:
                        rc = proc.wait(timeout=POLL_S)
                        break
                    except subprocess.TimeoutExpired:
                        n = frames_done(prog) if report else 0
                        if n:
                            tick(n)
                        if stall_s is not None:
                            now, m = time.monotonic(), progress_mark(prog)
                            if m != mark:
                                mark, moved = m, now
                            elif now - moved >= stall_s:
                                procs._kill(proc)  # SIGKILL / TerminateProcess: a stuck ffmpeg ignores one SIGTERM
                                rc, stalled = proc.wait(), True
                                break
            except BaseException:
                procs._kill(proc)
                proc.wait()
                raise
            finally:
                procs.close_job(proc)
        n = frames_done(prog) if report else 0
        if n:
            tick(n, force=True)
        so, se = out.read_bytes(), last_words(rc, err.read_bytes())
    if stalled:
        note = f"\nrushes: ffmpeg made no progress for {stall_s:g} s and was stopped\n".encode()
        if text:
            return Stalled(args, rc, so.decode(errors="replace"), (se + note).decode(errors="replace"), stall_s)
        return Stalled(args, rc, so, se + note, stall_s)
    if text:
        return subprocess.CompletedProcess(args, rc, so.decode(errors="replace"), se.decode(errors="replace"))
    return subprocess.CompletedProcess(args, rc, so, se)


def progress_mark(prog: Path) -> tuple[str, ...]:
    """What has moved in an ffmpeg -progress file: the last block's frame, out_time_us and total_size (empty when
    there is none yet). ffmpeg rewrites the block every stats period even when stuck, so the values, not the file's
    size, tell progress from a hang."""
    try:
        with open(prog, "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 4096))
            tail = f.read().decode(errors="replace")
    except OSError:
        return ()
    found: dict[str, str] = {}
    for line in reversed(tail.splitlines()):
        key, _, value = line.partition("=")
        if key in ("frame", "out_time_us", "total_size") and key not in found:
            found[key] = value.strip()
        if len(found) == 3:
            break
    return tuple(found.get(k, "") for k in ("frame", "out_time_us", "total_size"))


def frames_done(prog: Path) -> int:
    """The last ``frame=`` of an ffmpeg -progress file (0 when there is none yet)."""
    try:
        with open(prog, "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 4096))
            tail = f.read().decode(errors="replace")
    except OSError:
        return 0
    for line in reversed(tail.splitlines()):
        if line.startswith("frame="):
            try:
                return int(line[6:].strip())
            except ValueError:
                return 0
    return 0
