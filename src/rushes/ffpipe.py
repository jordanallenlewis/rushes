"""A subprocess that streams raw frames through stdin or stdout, its stderr in a temporary file.

Reading frames from (or writing them to) an ffmpeg pipe while stderr is also a pipe can stall: once ffmpeg has written
a pipe buffer's worth of messages it blocks on stderr, and the stream stops. ``Pipe`` sends stderr to an unnamed
temporary file instead, so it can never fill, and keeps the text for the error message on failure.

On Windows ``ffmpeg`` is often a small starter of the real one (winget, Chocolatey): every end here ends both, because the
real one would keep its output file in use.
"""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Sequence

from . import procs
from .util import fitting_command, last_words


class Pipe:
    """``Pipe(cmd, stdin=True)`` (feed frames to ``.stdin``) or ``Pipe(cmd, stdout=True)`` (read frames from
    ``.stdout``). End with ``finish()`` -> ``(exit code, stderr text)`` once the stream has ended by itself (the real exit
    code), ``stop()`` when a reader's consumer stops early (the process is killed, its code means nothing), or
    ``abort()`` on an error."""

    def __init__(self, cmd: Sequence[str], *, stdin: bool = False, stdout: bool = False):
        self._err = tempfile.TemporaryFile()
        self._command = fitting_command(cmd)  # its filter files live until the process has ended
        try:
            self.proc = subprocess.Popen(  # noqa: S603 - the callers build the command
                self._command.__enter__(),
                stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                stdout=subprocess.PIPE if stdout else subprocess.DEVNULL,
                stderr=self._err,
                creationflags=procs.start_flags(),
            )
            procs.put_in_job(self.proc)  # Windows: it runs only once it is in its job; nothing elsewhere
        except BaseException:
            self._err.close()
            self._command.__exit__(None, None, None)
            raise
        self.stdin, self.stdout = self.proc.stdin, self.proc.stdout

    def stderr_text(self) -> str:
        """Everything the process wrote to stderr so far, stripped."""
        if self._err.closed:
            return ""
        self._err.flush()
        self._err.seek(0)
        return self._err.read().decode(errors="replace").strip()

    def _close_pipes(self) -> None:
        for f in (self.stdin, self.stdout):
            if f:
                try:
                    f.close()
                except OSError:  # BrokenPipeError on a stdin the process stopped reading
                    pass

    def finish(self) -> tuple[int, str]:
        """Close the pipes, wait for the process; ``(exit code, stderr text)``."""
        self._close_pipes()
        code = self.proc.wait()
        procs.close_job(self.proc)
        text = last_words(code, self.stderr_text().encode()).decode()
        self._err.close()
        self._command.__exit__(None, None, None)
        return code, text

    def stop(self) -> tuple[int, str]:
        """For a reader whose consumer stopped early: kill the process if it still runs, then ``finish``. The code is
        then ``-9`` (killed) or ``-13`` (it hit the closed pipe), which callers treat as no failure."""
        if self.stdout:
            self.stdout.close()
        procs._kill(self.proc)
        return self.finish()

    def abort(self) -> None:
        """Kill the process and release everything (an error elsewhere: its result is not wanted)."""
        procs._kill(self.proc)
        self._close_pipes()
        self.proc.wait()
        procs.close_job(self.proc)
        self._err.close()
        self._command.__exit__(None, None, None)
