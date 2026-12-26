"""A tool that was called and broke: what is said of it. The job, the tool and what to do, never only a traceback."""

from __future__ import annotations

import errno
import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

_LIBRARY = re.compile(r"([\w.+-]+\.so[\w.]*): cannot open shared object file")


_ROOT = r"(?:(?:~|\.{1,2}|[A-Za-z]:|\\\\)?[\\/])"  # how a path starts: /, ~/, ../, C:\, \\server
_QUOTED = re.compile(rf"""(['"])({_ROOT}(?:(?!\1(?!\w))[^\n]){{0,400}})\1(?!\w)""")  # an apostrophe inside is none of the two
_PART = r"""(?:[^\s'":\\/|]|[':](?=\w))"""  # spaces only inside a folder name: " and /" is no folder
_BEFORE = r"""(?:(?<![\w/\\.~'"-])|(?<![^\s'"=])(?P<flag>-{1,2}[A-Za-z][\w-]{0,40}?))"""  # -I/srv/x is a path too, and/or is none
_BARE = re.compile(rf"""{_BEFORE}(?!(?<=:)//)(?P<root>{_ROOT}+)(?P<parts>(?:{_PART}(?:(?:{_PART}| )*{_PART})?[\\/]+)*)""")
_FILE = re.compile(
    r"""[^:,;'"\\/\n]{0,200}?\.(?P<kind>so(?:\.\d+)*|[A-Za-z0-9]{1,8})(?!\w|\.\w)"""
)  # a file name at the start of what follows
_NAME = re.compile(r"""[^\s:,;)'"\\/|]+(?: (?!(?:"""  # a folder name: up to a sign or a word that goes on with the sentence
                   r"""to|from|into|and|or|in|on|for|is|are|was|has|does|did|could|cannot|not|failed|with|as|of|at|by)\b(?! [A-ZÀ-ÖØ-Þ]))"""
                   r"""[^\s:,;)'"\\/|~]+){0,8}(?:, [A-ZÀ-ÖØ-Þ][^\s:,;)'"\\/|]*)*""")  # fmt: skip
_WEB = re.compile(r"\b(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS) $")  # what follows is an address on a server
_PROGRAMS = re.compile(r"(?:[^\n]*/)?s?bin/$|/(?:proc|dev|sys)/")  # a program in its folder, or a device: nobody's own names
_SPACE = re.compile(r"\s")
_DISK = r"/(?:srv|home|Users|mnt|media|tmp|var|private|Volumes|opt|root|run|data|usr|etc)/"  # never an address on a server
_API = re.compile(r"""/(?:v\d+|api|mcp)(?:/[a-z\d._?=&%-]*[a-z\d])+(?=[\s:,;)'"?.]*(?:\s|$))""")
_ON_DISK = re.compile(_DISK)
_NEAR = re.compile(  # a path from where a program stands
    r"""(?<![\w/\\.:~-])(?!(?:work|out|docs|_rushes)/)[\w-]+[\\/](?:[\w.-]+[\\/])*(?=[\w-][\w.-]*?\.(?P<kind>[A-Za-z0-9]{1,8})(?![\w/\\]|\.\w))"""
)
KINDS = frozenset(
    "aac aiff ass avi bin bmp braw cfg conf csv cube db dll dng dylib exe exr ffconcat filter flac gguf gif gz heic html ini ipynb "
    "jpeg jpg js json jsonl lock log m4a m4v md mkv mov mp3 mp4 mpg mts mxf nut ogg onnx opus otf part pdf pickle pkl png pt "
    "pth py pyc r3d rs safetensors sh so sock sqlite srt svg tar tflite tif tiff tmp toml ts ttf txt vtt wav webm webp "
    "wmv woff woff2 xml yaml yml zip".split()
)
UNKNOWN = "a file or folder"


def _kind(name: str) -> str:
    return "so" if re.search(r"\.so[.\d]*$", name) else name.rpartition(".")[2].lower() if "." in name else ""


def _last(name: str, whole: str) -> str:
    """The last part of a path as it may be told: a file's name, or a program's. The name of a folder is not: it can be the
    client's."""
    if _kind(name) in KINDS or _PROGRAMS.match(whole[: len(whole) - len(name)]):
        return name
    return "a folder" if _there(whole, Path.is_dir) else name if _there(whole, Path.is_file) else UNKNOWN


def _there(path: str, what: Callable[[Path], bool]) -> bool:
    try:
        return what(Path(path))
    except (OSError, ValueError):  # a name nobody can have: too long, or with a zero in it
        return False


def _address(said: str, at: int = 0) -> bool:
    """An address on a server and no file: ``/v1/models/a-1.5``."""
    found = _API.match(said, at)
    return found is not None and _kind(found[0]) not in KINDS


def _quoted(found: re.Match[str]) -> str:
    sign, path = found[1], found[2]
    name = re.split(r"[\\/]", path.rstrip("\\/"))[-1]
    if _address(path) or not name or len(re.findall(r"[\\/]+", path.rstrip("\\/"))) < 2 and path.startswith("/"):
        return found[0]  # "/mcp" and the like: one name at the root
    told = _last(name, path)
    return f"{sign}{told}{sign}" if told == name else told


def _bare(said: str) -> str:
    out, at = [], 0
    while found := _BARE.search(said, at):
        root, parts, end = found["root"], found["parts"], found.end()
        flag = found["flag"] or ""
        out.append(said[at : found.start()] + flag)
        path = root + parts
        web = _WEB.search(said[max(0, found.start() - 8) : found.start()]) and not _ON_DISK.match(path)
        if web or _address(said, found.start("root")):
            end = next(_SPACE.finditer(said, end), None)
            end = end.start() if end else len(said)
            out.append(said[found.start("root") : end])
        elif not parts and root == "/":  # a lone "/" or one name at the root
            name = _NAME.match(said, end)
            own = bool(name) and _there(root + name[0], Path.is_dir)
            out.append("a folder" if own else root)
            end = name.end() if name and own else end
        else:
            file = _FILE.match(said, end)
            if not (_PROGRAMS.match(path) or file and _kind(file[0]) in KINDS):
                name = _NAME.match(said, end)
                told = _last(name[0], path + name[0]) if name else "a folder"
                out.append(" " * bool(flag) + told)
                end = name.end() if name else end
        at = max(end, found.start() + 1)
    return "".join(out) + said[at:]


def why(error: BaseException) -> str:
    """The error in one line, without the folders of this computer: a program's exit code and the last line it said, else
    the exception."""
    return _why(error)


def plain(said: str) -> str:
    """``said`` with the name of each file and without the folders it is in: they name the person and the project. A path
    that is itself a folder has no name to tell. An address on a server (``POST /v1/images``) stays."""
    said = re.sub(r"(?<=\w)\\ (?=\w)", " ", re.sub(r"\bfile:/+", "/", said))  # a shell writes a space as "\ "
    return _NEAR.sub(lambda m: "" if m["kind"].lower() in KINDS else m[0], _bare(_QUOTED.sub(_quoted, _without_home(said))))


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
        last = [plain(line[-4000:]) for line in said.strip().splitlines()[-1:]]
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
