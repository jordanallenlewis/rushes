"""A file that another program has open: on Windows it can then be neither read, replaced, renamed nor removed. When that
program shares it (the studio does, `rushes.util.open_shared`), only replacing it in one step is refused. On Windows a real
open file; elsewhere a stand-in that refuses the same calls."""

from __future__ import annotations

import builtins
import contextlib
import io
import os
import shutil
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from rushes import cache, folders, util

MOMENT = 0.3  # seconds a real program keeps it, where it is let go again
REFUSALS = 3  # calls the stand-in refuses, where it is let go again


@contextlib.contextmanager
def in_use(
    path: Path, *, stays: bool = False, shared: bool = False, refusals: int = REFUSALS, reads: bool = False
) -> Iterator[None]:
    """``path`` is in use from here on: for a moment, or (``stays``) until this ends. The path itself must exist.
    The stand-in only: ``refusals`` calls are refused, or (``reads``) every read and nothing else: the file is let go
    between the read and the write."""
    assert path.is_file(), path
    with _really(path, stays, shared) if sys.platform == "win32" else _stand_in(path, stays or reads, shared, refusals, reads):
        yield


@contextlib.contextmanager
def _really(path: Path, stays: bool, shared: bool) -> Iterator[None]:
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(path), 0x80000000, 7 if shared else 0, None, 3, 0x80, None)  # to read
    assert handle not in (None, wintypes.HANDLE(-1).value), ctypes.FormatError(ctypes.get_last_error())
    if stays:
        try:
            yield
        finally:
            kernel.CloseHandle(handle)
        return
    letting_go = threading.Thread(target=lambda: (time.sleep(MOMENT), kernel.CloseHandle(handle)))
    letting_go.start()
    try:
        yield
    finally:
        letting_go.join()


@contextlib.contextmanager
def _stand_in(held: Path, stays: bool, shared: bool, refusals: int, reads: bool) -> Iterator[None]:
    held, left = Path(os.path.abspath(held)), [None if stays else refusals]
    real = SimpleNamespace(open=io.open, replace=os.replace, rename=os.rename, unlink=os.unlink, rmtree=shutil.rmtree)
    low = os.open

    def look(*paths: object, below: bool = False) -> None:
        for p in paths:
            if not isinstance(p, (str, os.PathLike)):
                continue
            p = Path(os.path.abspath(p))
            if (p == held or (below and p in held.parents)) and left[0] != 0:
                left[0] = None if left[0] is None else left[0] - 1
                raise PermissionError(13, "Access is denied", str(p))

    def opened(file, *a, **k):  # noqa: ANN001, ANN202
        if not shared:
            look(file)
        return real.open(file, *a, **k)

    def descriptor(file, *a, **k):  # noqa: ANN001, ANN202
        if not shared:
            look(file)
        return low(file, *a, **k)

    def moved(how, src, dst, **k):  # noqa: ANN001, ANN202
        if reads:
            pass
        elif not shared:
            look(src, dst, below=True)
        elif Path(os.path.abspath(src)) in held.parents:  # its folder: no, however it is shared
            look(src, below=True)
        elif how is real.replace:
            look(dst)
        return how(src, dst, **k)

    def removed(path, **k):  # noqa: ANN001, ANN202
        if not shared and not reads:
            look(path)
        return real.unlink(path, **k)

    def tree(path, ignore_errors=False, **k):  # noqa: ANN001, ANN202
        """Everything else in the folder goes, as there: only then comes the refusal."""
        if shared or reads or left[0] == 0 or Path(os.path.abspath(path)) not in held.parents:
            return real.rmtree(path, ignore_errors=ignore_errors, **k)
        for at, _, names in os.walk(path):
            for n in names:
                if Path(os.path.abspath(os.path.join(at, n))) != held:
                    real.unlink(os.path.join(at, n))
        if not ignore_errors:
            look(held)

    with pytest.MonkeyPatch.context() as mp:
        for module in (io, builtins):
            mp.setattr(module, "open", opened)
        mp.setattr(os, "replace", lambda s, d, **k: moved(real.replace, s, d, **k))
        mp.setattr(os, "rename", lambda s, d, **k: moved(real.rename, s, d, **k))
        mp.setattr(os, "open", descriptor)
        mp.setattr(os, "unlink", removed)
        mp.setattr(os, "remove", removed)
        mp.setattr(shutil, "rmtree", tree)
        clock = [0.0]
        for module in (cache, folders):
            mp.setattr(module, "_on_windows", lambda: True)
            mp.setattr(module, "_sleep", lambda s: clock.__setitem__(0, clock[0] + s))
        mp.setattr(folders, "_clock", lambda: clock[0])
        mp.setattr(util, "sys", SimpleNamespace(platform="win32", stderr=sys.stderr))
        mp.setattr(util, "time", SimpleNamespace(**(vars(time) | {"sleep": lambda _s: None})))
        yield
