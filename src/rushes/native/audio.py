"""Typed buffers for complete passes over decoded audio. Files, filters and measurements stay in Python.

Invariants:
- A shadow difference includes every bit of every sample. Test: tests/test_native_audio.py::test_pcm_switch
- No cache key names this module. Import with ``from ..native.audio import name``.
  Test: tests/test_native_audio.py::test_pcm_cache
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

import numpy as np

from .. import native
from . import _F32, _F64, _I64, _U8, _done, _view, library
from . import pick as _pick

T = TypeVar("T", np.ndarray, tuple[np.ndarray, ...])
_EMPTY = np.empty(0, np.float64)
_SILENCE = np.empty(0, np.float32)
_CURVES = {"expander": 1, "leveler": 2, "split": 3}


def pick(name: str, compiled: Callable[[], T | None], python: Callable[[], T]) -> T:
    return _pick("audio_" + name, compiled, python, strict=True, exact=True)


def _pcm(x: np.ndarray) -> bool:
    return type(x) is np.ndarray and x.dtype in (np.float32, np.float64) and x.ndim == 1 and x.size <= 2**32


def _step(n: int) -> bool:
    return type(n) is int and 0 < n <= 1_000_000


def _double(x: np.ndarray) -> tuple:
    return _view(np.require(x, np.float64, ["C", "A"]), _F64)


def _single(x: np.ndarray) -> tuple:
    return _view(np.require(x, np.float32, ["C", "A"]), _F32)


def peaks(up: np.ndarray, step: int) -> np.ndarray | None:
    lib = library()
    if lib is None or not _pcm(up) or type(step) is not int or not 0 < step <= 4_000_000:
        return None
    out = np.empty(-(-len(up) // step), np.float32)
    status = lib.rushes_audio_peaks(*_double(up), step, *_view(out, _F32))
    return out if _done(lib, "audio_peaks", status) else None


def power(x: np.ndarray) -> np.ndarray | None:
    lib = library()
    if lib is None or x.dtype not in (np.float32, np.float64) or x.ndim not in (1, 2) or x.shape[1:] not in ((), (1,), (2,)):
        return None
    out = np.empty(len(x) + 1, np.float64)
    status = lib.rushes_audio_power(*_double(x), 1 if x.ndim == 1 else x.shape[1], *_view(out, _F64))
    return out if _done(lib, "audio_power", status) else None


def mix(voice: np.ndarray, fx: np.ndarray | None, bed: np.ndarray | None, centre: float) -> np.ndarray | None:
    lib = library()
    if lib is None or not _pcm(voice) or (fx is not None and (fx.shape != voice.shape or not _pcm(fx))):
        return None
    if bed is not None and (bed.shape != (len(voice), 2) or bed.dtype != np.float32):
        return None
    if fx is not None and (voice.dtype != np.float32 or fx.dtype != np.float32):
        voice, fx = voice + fx, None  # the sum rounds once, after addition
    out = np.empty((len(voice), 2), np.float32)
    status = lib.rushes_audio_mix(
        *_single(voice),
        *_single(_SILENCE if fx is None else fx),
        *_single(_SILENCE if bed is None else bed),
        centre,
        *_view(out, _F32),
    )
    return out if _done(lib, "audio_mix", status) else None


def scale(x: np.ndarray, gain: np.ndarray | None, factor: float) -> np.ndarray | None:
    lib = library()
    if lib is None or x.dtype != np.float32 or x.ndim not in (1, 2) or x.shape[1:] not in ((), (1,), (2,)):
        return None
    if gain is not None and (not _pcm(gain) or gain.dtype != np.float64 or len(gain) != len(x)):
        return None
    out = np.empty(x.shape, np.float32)
    status = lib.rushes_audio_scale(
        *_single(x), *_double(_EMPTY if gain is None else gain), 1 if x.ndim == 1 else x.shape[1], factor, *_view(out, _F32)
    )
    return out if _done(lib, "audio_scale", status) else None


def split(x: np.ndarray, band: np.ndarray, gain: np.ndarray) -> np.ndarray | None:
    lib = library()
    if lib is None or not all(_pcm(a) for a in (x, band, gain)) or gain.dtype != np.float64:
        return None
    out = np.empty(len(x), np.float32)
    status = lib.rushes_audio_split(*_double(x), *_double(band), *_double(gain), *_view(out, _F32))
    return out if _done(lib, "audio_split", status) else None


def blocks(level: np.ndarray, step: int) -> np.ndarray | None:
    lib = library()
    if lib is None or not _pcm(level) or level.dtype != np.float64 or not _step(step):
        return None
    out = np.empty(-(-len(level) // step), np.float64)
    status = lib.rushes_audio_blocks(*_double(level), step, *_view(out, _F64))
    return out if _done(lib, "audio_blocks", status) else None


def _coefficients(dt: float, attack: float, release: float) -> tuple[float, float]:
    return np.exp(-dt / max(attack, 1e-6)), np.exp(-dt / max(release, 1e-6))


def curve(
    kind: str, level: np.ndarray, step: int, dt: float, attack: float, release: float, params: tuple, broad: np.ndarray = _EMPTY
) -> tuple[np.ndarray, np.ndarray] | None:
    """Block decisions for the report and the interpolated dB curve for NumPy's power function."""
    lib = library()
    if (
        lib is None
        or not _step(step)
        or kind not in _CURVES
        or not all(_pcm(x) and x.dtype == np.float64 for x in (level, broad))
    ):
        return None
    if any(type(v) not in (int, float, np.float64) or abs(v) >= 2**53 for v in params):
        return None
    p = np.array([*_coefficients(dt, attack, release), *params], np.float64)
    g = np.empty(-(-len(level) // step), np.float64)
    out = np.empty(len(level), np.float64)
    status = lib.rushes_audio_curve(
        *_double(level), *_double(broad), step, _CURVES[kind], *_view(p, _F64), native.FUSED, *_view(g, _F64), *_view(out, _F64)
    )
    return (g, out) if _done(lib, "audio_curve", status) else None


def smooth(req: np.ndarray, dt: float, attack: float, release: float, n: int = 0, step: int = 1) -> np.ndarray | None:
    """Without a sample count, clamp to the limiter request and stop before the next SciPy filter."""
    lib = library()
    if lib is None or not _pcm(req) or not _step(step) or (n and -(-n // step) != req.size) or not 0 <= n <= 2**32:
        return None
    g, out = np.empty(len(req)), np.empty(n)
    status = lib.rushes_audio_smooth(
        *_double(req), *_coefficients(dt, attack, release), step, native.FUSED, *_view(g, _F64), *_view(out, _F64)
    )
    return (out if n else g) if _done(lib, "audio_smooth", status) else None


def interpolate(g: np.ndarray, n: int, step: int) -> np.ndarray | None:
    lib = library()
    if lib is None or not _pcm(g) or not _step(step) or not 0 < n <= 2**32 or -(-n // step) != len(g):
        return None
    out = np.empty(n)
    status = lib.rushes_audio_interpolate(*_double(g), step, native.FUSED, *_view(out, _F64))
    return out if _done(lib, "audio_interpolate", status) else None


def breath_curve(events: list[tuple], cuts: list[float], fade: int, n: int, step: int) -> tuple[np.ndarray, np.ndarray] | None:
    lib = library()
    if lib is None or not _step(step) or not _step(fade) or not 0 < n <= 2**32:
        return None
    if any(len(row) != 4 or any(not isinstance(v, (int, np.integer)) or not 0 <= v <= n for v in row) for row in events):
        return None
    bounds = np.asarray(events, np.int64)
    g, out = np.empty(-(-n // step)), np.empty(n)
    status = lib.rushes_audio_breaths(
        *_view(bounds, _I64), *_double(np.asarray(cuts)), fade, step, native.FUSED, *_view(g, _F64), *_view(out, _F64)
    )
    return (g, out) if _done(lib, "audio_breaths", status) else None


def ride(
    target: np.ndarray,
    times: np.ndarray,
    active: np.ndarray,
    sr: int,
    dt: float,
    attack: float,
    release: float,
    slope: float,
    cap: float,
) -> np.ndarray | None:
    lib = library()
    if lib is None or not _step(sr) or not _pcm(target) or not _pcm(times) or active.ndim != 1 or active.dtype != bool:
        return None
    p = np.array([*_coefficients(dt, attack, release), slope * dt, slope, cap], np.float64)
    out = np.empty(len(active))
    status = lib.rushes_audio_ride(
        *_double(target),
        *_double(times),
        *_view(np.ascontiguousarray(active), _U8),
        sr,
        *_view(p, _F64),
        native.FUSED,
        *_view(out, _F64),
    )
    return out if _done(lib, "audio_ride", status) else None


def splice_samples(
    x: np.ndarray,
    sr: int,
    bd: list[tuple[int, int]],
    offs: np.ndarray,
    pauses: list[tuple],
    fades: list[tuple],
    rt: np.ndarray | None,
    crosses: list[tuple],
) -> np.ndarray | None:
    """Pass the complete join plan. Every distinct handle length needs just one NumPy window."""
    from ..edges import click_spans  # noqa: PLC0415

    lib = library()
    if lib is None or not _pcm(x) or x.dtype != np.float32 or len(offs) != len(bd) + 1 or not 0 <= offs[-1] <= 2**32:
        return None
    if offs.dtype.kind != "i" or offs[0] != 0 or any(a < 0 or b < a or b > len(x) for a, b in bd):
        return None
    pieces = [(a, b - a, offs[i + 1] - offs[i]) for i, (a, b) in enumerate(bd)]
    if any(length < count for _, count, length in pieces):
        return None
    clicks = []
    last = 0
    for i, start, end in pauses:
        if not 0 <= i < len(bd):
            return None
        a, b = bd[i]
        offset = offs[i] + start
        if offset < last or end > pieces[i][2] or start < 0 or end < start:
            return None
        pause = x[a + start : min(a + end, b)]
        if len(pause) < end - start:
            pause = np.pad(pause, (0, end - start - len(pause)))
        clicks.extend((offset + left, offset + right, n) for left, right, n in click_spans(pause, sr))
        last = offs[i] + end
    joins = []
    windows = []
    positions = {}
    size = 0
    for j, b0, a1, hj in crosses:
        if not 0 < hj <= min(j, offs[-1] - j, b0, a1, len(x) - b0, len(x) - a1):
            return None
        if hj not in positions:
            th = (np.arange(2 * hj) + 0.5) / (2 * hj) * (np.pi / 2)
            positions[hj] = size
            windows.extend([np.cos(th), np.sin(th)])
            size += 4 * hj
        joins.append((j - hj, b0 - hj, a1 - hj, 2 * hj, positions[hj]))
    if any(start < 0 or length < 0 or start > int(offs[-1]) - length for start, length, _, _ in fades):
        return None
    out = np.empty(int(offs[-1]), np.float32)
    status = lib.rushes_audio_splice(
        *_single(x),
        *_view(np.asarray(pieces, np.int64), _I64),
        *_view(np.asarray(clicks, np.int64), _I64),
        *_view(np.asarray(fades, np.int64), _I64),
        *_single(_SILENCE if rt is None else rt),
        *_view(np.asarray(joins, np.int64), _I64),
        *_double(np.concatenate(windows) if windows else _EMPTY),
        *_view(out, _F32),
    )
    return out if _done(lib, "audio_splice", status) else None
