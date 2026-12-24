"""Record which run-folder files each stage reads and writes (ADR 0020, the declaration check).

``sys.addaudithook`` sees every ``open`` (Python file access), ``os.rename`` (also ``os.replace``: atomic writes) and
``subprocess.Popen`` (ffmpeg and other programs: the paths in their arguments). Each access is attributed to the stage
the calling thread runs (``rushes.pipeline.running_stage``). Audit hooks cannot be removed, so the hook is installed
once per process and records only while a ``recording`` block is open.
"""

from __future__ import annotations

import contextlib
import os
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

_lock = threading.Lock()
_active: dict | None = None  # {"root": str, "acc": {stage: {"read": set, "write": set}}}
_installed = False


def _rel(path: object, cwd: object = None) -> str | None:
    if _active is None or not isinstance(path, (str, bytes, os.PathLike)):
        return None
    try:
        p = os.path.abspath(os.path.join(os.fsdecode(cwd) if cwd else "", os.fsdecode(path)))
    except (TypeError, ValueError):
        return None
    root = _active["root"]
    return p[len(root) + 1 :].replace(os.sep, "/") if p.startswith(root + os.sep) else None


def _argv(args: object) -> list:
    """The arguments of a program about to start. Windows reports them as the one command line it passes on."""
    if isinstance(args, (list, tuple)):
        return list(args)
    if sys.platform != "win32" or not isinstance(args, str) or not args:
        return []
    import ctypes

    split = ctypes.windll.shell32.CommandLineToArgvW
    split.restype = ctypes.POINTER(ctypes.c_wchar_p)
    n = ctypes.c_int()
    found = split(ctypes.c_wchar_p(args), ctypes.byref(n))
    try:
        return [found[i] for i in range(n.value)]
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(ctypes.cast(found, ctypes.c_void_p))


def _note(kind: str, path: object, cwd: object = None) -> None:
    running_stage = getattr(sys.modules.get("rushes.pipeline"), "running_stage", None)  # never import from a hook
    rel = _rel(path, cwd)
    if (
        rel is None
        or running_stage is None
        or (stage := running_stage()) is None
        or ".tmp" in Path(rel).name
        or os.path.isdir(os.path.join(cwd or "", path))
    ):
        return
    with _lock:
        if _active is not None:
            _active["acc"].setdefault(stage, {"read": set(), "write": set()})[kind].add(rel)


def _hook(event: str, args: tuple) -> None:
    if _active is None:
        return
    if event == "open":
        path, mode, flags = (list(args) + [None, None, None])[:3]
        if isinstance(path, int):
            return
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)
        )
        _note("write" if writing else "read", path)
    elif event == "os.rename":
        _note("write", args[1])
    elif event == "subprocess.Popen":
        argv = _argv(args[1]) if len(args) > 1 else []
        cwd = args[2] if len(args) > 2 else None
        prev = None
        for a in argv:
            if isinstance(a, (str, os.PathLike)) and _rel(a, cwd) is not None:
                # ffmpeg: a path after -i (or an existing file) is read; anything else it is given is written
                _note("read" if prev == "-i" or Path(cwd or "", a).exists() else "write", a, cwd)
            prev = a


@contextlib.contextmanager
def recording(root: Path) -> Iterator[dict]:
    """Record accesses under ``root`` while the block runs; yields ``{stage: {"read": [...], "write": [...]}}``."""
    global _active, _installed
    if not _installed:
        sys.addaudithook(_hook)
        _installed = True
    acc: dict = {}
    _active = {"root": os.path.abspath(root), "acc": acc}
    out: dict = {}
    try:
        yield out
    finally:
        _active = None
        out.update({s: {"read": sorted(v["read"]), "write": sorted(v["write"])} for s, v in acc.items()})
