"""A tool that was called and broke: what is said of it. The job, the tool and what to do, never only a traceback."""

from __future__ import annotations

import errno
import os
import re
import subprocess
from pathlib import Path

_LIBRARY = re.compile(r"([\w.+-]+\.so[\w.]*): cannot open shared object file")


_FOLDER = r"(?:~|[A-Za-z]:|\\\\)?[\\/]"  # how a full path starts: /, ~/, C:\, \\server
_QUOTED = re.compile(rf"""(['"]){_FOLDER}(?:(?!\1)[^\n])*[\\/]((?:(?!\1)[^\\/\n])*)\1""")
_PART = r"""(?:[^\s'":\\/]|[':](?=\w))"""  # spaces only inside a folder name: " and /" is no folder
_BARE = re.compile(rf"""(?<![\w/\\.~'"-])(?!(?<=:)//){_FOLDER}+(?:{_PART}(?:(?:{_PART}| )*{_PART})?[\\/]+)+""")


def why(error: BaseException) -> str:
    """The error in one line, without the folders of this computer: a program's exit code and the last line it said, else
    the exception."""
    return _why(error)


def plain(said: str) -> str:
    """``said`` with the name of each file and without the folders it is in: they name the person and the project."""
    return _BARE.sub("", _QUOTED.sub(r"\1\2\1", _without_home(re.sub(r"\bfile:/+", "/", said))))


def _without_home(said: str) -> str:
    """Windows doubles the backslashes of a path in an error, and some programs write it with slashes."""
    home = str(Path.home())
    if len(home) < 2:
        return said
    ways = {home, home.replace("\\", "\\\\"), home.replace("\\", "/")}
    either = "|".join(re.escape(way) for way in sorted(ways, key=len, reverse=True))
    return re.sub(either, "~", said, flags=re.IGNORECASE if "\\" in home else 0)


def _said(error: BaseException) -> str:
    if not isinstance(error, subprocess.CalledProcessError):
        return str(error)
    said = error.stderr or error.stdout or ""
    return said.decode("utf-8", "replace") if isinstance(said, bytes) else str(said)


def _why(error: BaseException) -> str:
    if isinstance(error, subprocess.CalledProcessError):
        said = _said(error)
        last = plain(said).strip().splitlines()[-1:]
        return f"exit code {error.returncode}" + (f": {last[0].strip()[:200]}" if last else "")
    whole = str(error)
    if isinstance(error, OSError):  # a folder has no file name to keep: its own name can be the client's
        for path in (error.filename, error.filename2):
            if path and Path(os.fsdecode(path)).is_dir():
                whole = whole.replace(repr(path), "a folder")
    said = plain(" ".join(whole.split()))
    return f"{type(error).__name__}: {said[:300]}" if said else type(error).__name__


def fix(error: BaseException, otherwise: str) -> str:
    """What helps: room on the disk or in memory, a missing system library by name, else ``otherwise``."""
    if isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EDQUOT):
        return "free some disk space, then run again"
    if isinstance(error, MemoryError):
        return "close other programs to free memory, then run again"
    library = _LIBRARY.search(_said(error))
    return f"install the system library {library[1]}, then run again" if library else otherwise
