"""Compiled array maths, written in Blood (``blood/kernels``), with the Python version always kept as the spare.

``RUSHES_NATIVE`` chooses: ``off`` (the default) uses Python only; ``auto`` uses the library where it loads; ``shadow``
runs both, returns Python's answer and notes the largest difference (``differences``); ``only`` fails without the library
(for tests). ``RUSHES_NATIVE_LIB`` is the path of the library that ``blood/build.sh`` makes.

The library works only on arrays Rushes has already decoded. Files are never handed to it: Blood's own checks for memory
errors still have known gaps, and the library runs inside the Rushes process.

Invariants:
- Without the setting nothing is loaded and Python does the work. Test: tests/test_native.py::test_off_by_default
- A missing or foreign library falls back to Python, except with ``only``. Test: tests/test_native.py::test_a_library_that_does_not_load
- What the library made has a cache key of its own, so stored and new parts of one film come from one version. Test:
  tests/test_native.py::test_the_mattes_key_names_the_library
- A failed call falls back to Python and is never taken for an answer. Test: tests/test_native.py::test_a_refused_call_is_not_an_answer
"""

from __future__ import annotations

import ctypes
import functools
import hashlib
import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path

import numpy as np

from ..contract import RushesError

__all__ = ["ABI", "MODES", "differences", "guided", "library", "luma_rgb", "made_by", "mode", "pick", "temporal"]

ABI = 2  # rushes_abi() in blood/kernels/abi.blood
MODES = ("off", "auto", "shadow", "only")
log = logging.getLogger(__name__)
differences: dict[str, float] = {}  # shadow: the largest difference seen, by function
_lock = threading.Lock()

_U8 = ctypes.POINTER(ctypes.c_uint8)
_F32 = ctypes.POINTER(ctypes.c_float)
_N = ctypes.c_size_t


def mode() -> str:
    m = os.environ.get("RUSHES_NATIVE", "").strip().lower() or "off"
    if m not in MODES:
        raise RushesError("usage", f"RUSHES_NATIVE is {m!r}", fix=f"use one of: {', '.join(MODES)}")
    return m


@functools.lru_cache(maxsize=4)
def _load(path: str) -> ctypes.CDLL | str:
    """The library at ``path``, or why it cannot be used."""
    if not path:
        return "RUSHES_NATIVE_LIB is not set"
    try:
        lib = ctypes.CDLL(path)
        lib.rushes_abi.restype = ctypes.c_uint32
        found = lib.rushes_abi()
        if found != ABI:
            return f"it has interface {found}, this Rushes needs {ABI}"
        lib.blood_last_trap_code.restype = ctypes.c_int32
        lib.rushes_luma_rgb.argtypes = [_U8, _N, _F32, _N]
        lib.rushes_luma_rgb.restype = ctypes.c_int32
        lib.rushes_temporal.argtypes = [_F32, _N] * 5 + [ctypes.c_uint64, ctypes.c_uint64, ctypes.c_float]
        lib.rushes_temporal.restype = ctypes.c_int32
        lib.rushes_guided.argtypes = [_F32, _N] * 3 + [ctypes.c_uint64] * 3 + [ctypes.c_float]
        lib.rushes_guided.restype = ctypes.c_int32
    except (OSError, AttributeError) as e:
        return str(e)
    return lib


def library() -> ctypes.CDLL | None:
    """The loaded library, or None when Python does the work."""
    m = mode()
    if m == "off":
        return None
    path = os.environ.get("RUSHES_NATIVE_LIB", "")
    got = _load(path)
    if not isinstance(got, str):
        return got
    if m == "only":
        raise RushesError(
            "missing_tool", f"the compiled maths cannot be used: {got}", fix="run blood/build.sh, or set RUSHES_NATIVE=off"
        )
    _say_once(path, got)
    return None


@functools.lru_cache(maxsize=4)
def _content(path: str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def made_by() -> str | None:
    """Names the library whose answers are used, by its content: another compiler version can change the last bits.
    None when Python's answers are used (``off``, ``shadow``, or no library), so those cache keys stay as they were."""
    if mode() in ("off", "shadow") or library() is None:
        return None
    return f"blood-{_content(os.environ['RUSHES_NATIVE_LIB'])}"


@functools.lru_cache(maxsize=16)
def _say_once(what: str, why: str) -> None:
    log.warning("compiled maths not used (%s): %s; Python does the work", what or "no library", why)


def _view(a: np.ndarray, kind) -> tuple:  # noqa: ANN001 - a ctypes pointer type
    return a.ctypes.data_as(kind), a.size


def _done(lib: ctypes.CDLL, name: str, status: int) -> bool:
    """A trap returns 0 as well, so 0 is never an answer."""
    if status == 1:
        return True
    why = f"stopped with code {lib.blood_last_trap_code()}"
    if mode() == "only":
        raise RushesError("internal", f"compiled {name} {why}")
    _say_once(name, why)
    return False


def _f32(a: np.ndarray) -> np.ndarray:
    return np.ascontiguousarray(a, np.float32)


def luma_rgb(rgb: np.ndarray) -> np.ndarray | None:
    """``rushes.picture.alpha._luma_rgb`` of uint8 RGB ``(..., 3)``; None when Python has to do it."""
    lib = library()
    if lib is None or rgb.dtype != np.uint8 or rgb.shape[-1] != 3 or not rgb.size:
        return None
    src = np.ascontiguousarray(rgb)
    out = np.empty(rgb.shape[:-1], np.float32)
    return out if _done(lib, "luma_rgb", lib.rushes_luma_rgb(*_view(src, _U8), *_view(out, _F32))) else None


def temporal(now: np.ndarray, before: np.ndarray, alpha: np.ndarray, last: np.ndarray, strength: float) -> np.ndarray | None:
    """One step of the matte's smoothing over time for a stack of tiles ``(n, h, w)``; ``now`` and ``before`` are their
    brightness with 4 more pixels on every side. None when Python has to do it."""
    lib = library()
    if lib is None or not alpha.size:
        return None
    _, h, w = alpha.shape
    out = np.empty(alpha.shape, np.float32)
    ins = [_f32(x) for x in (now, before, alpha, last)]
    views = [v for x in ins for v in _view(x, _F32)]
    if strength > 0:  # still above 0 as a float32: 0 turns the hold on still pixels off
        strength = max(strength, float(np.finfo(np.float32).tiny))
    return out if _done(lib, "temporal", lib.rushes_temporal(*views, *_view(out, _F32), h, w, strength)) else None


def guided(alpha: np.ndarray, guide: np.ndarray, r: int, eps: float) -> np.ndarray | None:
    """``rushes.picture.alpha.guided_lo`` as one array ``(h, w, 4)``; None when Python has to do it."""
    lib = library()
    if lib is None or not alpha.size or alpha.shape != guide.shape:
        return None
    h, w = alpha.shape
    out = np.empty((h, w, 4), np.float32)
    a, g = _f32(alpha), _f32(guide)
    status = lib.rushes_guided(*_view(a, _F32), *_view(g, _F32), *_view(out, _F32), h, w, r, eps)
    return out if _done(lib, "guided", status) else None


def pick(name: str, compiled: Callable[[], np.ndarray | None], python: Callable[[], np.ndarray]) -> np.ndarray:
    """The answer of the version ``RUSHES_NATIVE`` asks for."""
    m = mode()
    got = None if m == "off" else compiled()
    if got is not None and m != "shadow":
        return got
    want = python()
    if got is not None:
        gap = float(np.max(np.abs(np.asarray(got, np.float64) - want), initial=0.0))
        with _lock:
            differences[name] = max(differences.get(name, 0.0), gap)
    return want
