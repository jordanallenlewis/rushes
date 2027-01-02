"""Compiled parts, written in Blood (``blood/kernels``), with the Python version always kept as the spare.

``RUSHES_NATIVE`` chooses: ``off`` (the default) uses Python only; ``auto`` uses the library where it loads; ``shadow``
runs both, returns Python's answer and notes the largest difference (``differences``); ``only`` fails without the library
(for tests). ``RUSHES_NATIVE_LIB`` is the path of the library that ``blood/build.sh`` makes.

Text and JSON cross as UTF-8 bytes: Python hands over the input and a buffer for the answer (``text``). Functions whose
answers are the same as Python's to the last bit are in ``rushes.native.exact`` and ``rushes.native.edl``.

The library works only on data Rushes has already decoded. Files are never handed to it: Blood's own checks for memory
errors still have known gaps, and the library runs inside the Rushes process.

Invariants:
- Without the setting nothing is loaded and Python does the work. Test: tests/test_native.py::test_off_by_default
- A missing or foreign library falls back to Python, except with ``only``. Test: tests/test_native.py::test_a_library_that_does_not_load
- What the library made has a cache key of its own, so stored and new parts of one film come from one version. Test:
  tests/test_native.py::test_the_mattes_key_names_the_library
- An answer longer than the buffer is asked for again with room for all of it, never cut off. Test:
  tests/test_native_exact.py::test_a_long_answer_is_asked_for_again
- A failed call falls back to Python and is never taken for an answer. Test: tests/test_native.py::test_a_refused_call_is_not_an_answer
"""

from __future__ import annotations

import ctypes
import functools
import hashlib
import itertools
import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

import numpy as np

from ..contract import RushesError

__all__ = [
    "ABI",
    "MODES",
    "band_range_luma",
    "beard",
    "composite_yuv",
    "constants",
    "differences",
    "dither",
    "dropout_hide",
    "enlarge",
    "fills",
    "grow",
    "guide",
    "guided",
    "indices",
    "library",
    "luma_rgb",
    "made_by",
    "median",
    "mix",
    "mode",
    "pick",
    "quarter",
    "range_near",
    "retouch",
    "soften",
    "splice",
    "strand_candidates",
    "strand_drops",
    "strand_evidence",
    "strand_thin",
    "temporal",
    "text",
    "tiles",
    "warp",
    "yuv_codes",
    "yuv_planes",
    "yuv_to_rgb",
]

ABI = 28  # rushes_abi() in blood/kernels/abi.blood
MODES = ("off", "auto", "shadow", "only")
DONE, SMALL, PYTHON, NONE = 1, 2, 3, 4  # what a call returns (blood/kernels/text.blood); 0 is a trap
log = logging.getLogger(__name__)
differences: dict[str, float] = {}  # shadow: the largest difference seen, by function
_lock = threading.Lock()
# Whether this NumPy multiplies and adds in one rounding in np.interp, as its builds for ARM do. Asked of NumPy, not of the processor.
FUSED = bool(np.interp(1 - 2**-30, [0.0, 1.0], [-1.0, 2**-30]) != 0)

_U8 = ctypes.POINTER(ctypes.c_uint8)
_U16 = ctypes.POINTER(ctypes.c_uint16)
_U32 = ctypes.POINTER(ctypes.c_uint32)
_F32 = ctypes.POINTER(ctypes.c_float)
_F64 = ctypes.POINTER(ctypes.c_double)
_I64 = ctypes.POINTER(ctypes.c_int64)
_N = ctypes.c_size_t
_SAMPLED = (
    "presenter_corners",
    "analysis_role",
    "sync_lags",
    "sfx_arrange",
    "script_attempts",
    "highlight_shots",
    "beat_edits",
    "montage_plan",
    "highlight_reasons",
    "speech_pieces",
)  # bytes and a contiguous float64 array in, bytes out
_TEXT = (
    "example_words",
    "camera_path",
    "camera_runs",
    "render_windows",
    "nle_keys",
    "card_phrases",
    "type_words",
    "card_words",
    "type_layout",
    "face_windows",
    "words_in_pieces",
    "sentences",
    "layout_auto",
    "select_sections",
    "short_windows",
    "trim_candidates",
    "caption_chunks",
    "emphasis_quantities",
    "retake_flags",
    "speech_conflicts",
    "plan_rules",
    "plan_proposal",
    "package_phrase",
    "package_copy",
    "opening",
    "board_beats",
    "transcript",
    "broll_plan",
    "broll_pictures",
    "broll_styles",
    "broll_seams",
)  # bytes in, bytes out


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
        lib.rushes_guide.argtypes = [_F32, _N] * 2 + [ctypes.c_uint64] * 2
        lib.rushes_guide.restype = ctypes.c_int32
        lib.rushes_constants.argtypes = [_F32, _N, _U32, _N, _F32, _N, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_double]
        lib.rushes_constants.restype = ctypes.c_int32
        lib.rushes_fills.argtypes = [_F64, _N, _U8, _N, ctypes.c_uint64]
        lib.rushes_fills.restype = ctypes.c_int32
        lib.rushes_indices.argtypes = [_U32, _N] + [_I64, _N] * 2 + [ctypes.c_uint64] * 4
        lib.rushes_indices.restype = ctypes.c_int32
        tile_args = [_U32, _N] * 2 + [_F32, _N, ctypes.c_uint64, ctypes.c_uint64]
        lib.rushes_gather.argtypes = [_F32, _N] + tile_args
        lib.rushes_gather.restype = ctypes.c_int32
        lib.rushes_tile_light.argtypes = [_U8, _N] + tile_args
        lib.rushes_tile_light.restype = ctypes.c_int32
        lib.rushes_apply.argtypes = [_F32, _N] * 2 + tile_args
        lib.rushes_apply.restype = ctypes.c_int32
        taps = [_U32, _N, _U32, _N, _F32, _N]
        lib.rushes_enlarge.argtypes = [_F32, _N] * 2 + taps * 2 + [_F32, _N, ctypes.c_uint64, ctypes.c_uint64]
        lib.rushes_enlarge.restype = ctypes.c_int32
        lib.rushes_soften.argtypes = [_F32, _N] * 2 + [_U16, _N, ctypes.c_uint64]
        lib.rushes_soften.restype = ctypes.c_int32
        lib.rushes_dropout_hide.argtypes = [_F32, _N, _U8, _N, ctypes.c_uint64, ctypes.c_float]
        lib.rushes_dropout_hide.restype = ctypes.c_int32
        lib.rushes_median.argtypes = [_F32, _N, _U8, _N, _F32, _N] + [ctypes.c_uint64] * 4
        lib.rushes_median.restype = ctypes.c_int32
        lib.rushes_grow.argtypes = [_U8, _N, _U8, _N, ctypes.c_uint64, ctypes.c_double]
        lib.rushes_grow.restype = ctypes.c_int32
        lib.rushes_warp.argtypes = [_F32, _N, _F32, _N, _F64, _N] + [ctypes.c_uint64] * 3 + [ctypes.c_int64] * 2
        lib.rushes_warp.restype = ctypes.c_int32
        lib.rushes_strand_evidence.argtypes = [_F32, _N] * 4 + [_U8, _N, _F64, _N] + [ctypes.c_uint64] * 2
        lib.rushes_strand_evidence.restype = ctypes.c_int32
        region = [_U32, _N, _F64, _N, ctypes.c_uint64, ctypes.c_uint64]
        lib.rushes_strand_candidates.argtypes = [_F32, _N] * 2 + region
        lib.rushes_strand_candidates.restype = ctypes.c_int32
        lib.rushes_strand_drops.argtypes = [_F32, _N] * 4 + region + [ctypes.c_float]
        lib.rushes_strand_drops.restype = ctypes.c_int32
        lib.rushes_strand_thin.argtypes = [_U16, _N, _F32, _N] + [ctypes.c_uint64] * 4 + [ctypes.c_uint32]
        lib.rushes_strand_thin.restype = ctypes.c_int32
        lib.rushes_dither.argtypes = [_F32, _N] * 2 + [ctypes.c_uint64] * 4
        lib.rushes_dither.restype = ctypes.c_int32
        lib.rushes_mix.argtypes = [_F32, _N] * 3
        lib.rushes_mix.restype = ctypes.c_int32
        lib.rushes_beard.argtypes = [_F32, _N, _F64, _N, ctypes.c_uint64, ctypes.c_uint8]
        lib.rushes_beard.restype = ctypes.c_int32
        for call, kind in ((lib.rushes_retouch_u8, _U8), (lib.rushes_retouch_u16, _U16)):
            call.argtypes = [_F32, _N] * 5 + [kind, _N] + [ctypes.c_uint64] * 5 + [ctypes.c_float] * 2
            call.restype = ctypes.c_int32
        for call, kind in ((lib.rushes_splice_u8, _U8), (lib.rushes_splice_u16, _U16)):
            call.argtypes = [kind, _N] * 3 + [_F32, _N] * 2 + [_U8, _N] * 2 + [_F32, _N] + [ctypes.c_uint64] * 8
            call.restype = ctypes.c_int32
        lib.rushes_range_near.argtypes = [_F32, _N] + [_U8, _N] * 2 + [_F32, _N] * 2 + [ctypes.c_uint64] * 3
        lib.rushes_range_near.restype = ctypes.c_int32
        lib.rushes_band_range_luma.argtypes = [_F32, _N] * 4 + [_U8, _N] * 3 + [_F32, _N, _I64, _N] + [ctypes.c_uint64] * 2
        lib.rushes_band_range_luma.restype = ctypes.c_int32
        for call, kind in ((lib.rushes_edge_u8, _U8), (lib.rushes_edge_u16, _U16)):
            call.argtypes = [kind, _N] * 2 + [_F32, _N] * 3 + [_U32, _N, _F32, _N] + [ctypes.c_uint64] * 2
            call.restype = ctypes.c_int32
        for call, kind in ((lib.rushes_composite_yuv_u8, _U8), (lib.rushes_composite_yuv_u16, _U16)):
            call.argtypes = [kind, _N] * 3 + [_F32, _N] * 3 + [kind, _N, _U8, _N, _U32, _N, _F32, _N]
            call.restype = ctypes.c_int32
        for call, kind in ((lib.rushes_yuv_to_rgb_u8, _U8), (lib.rushes_yuv_to_rgb_u16, _U16)):
            call.argtypes = [kind, _N] * 3 + [_F32, _N] * 2 + [ctypes.c_uint64] * 3
            call.restype = ctypes.c_int32
        lib.rushes_yuv_to_rgb_f32.argtypes = [_F32, _N] * 5
        lib.rushes_yuv_to_rgb_f32.restype = ctypes.c_int32
        lib.rushes_yuv_planes.argtypes = [_F32, _N] * 5
        lib.rushes_yuv_planes.restype = ctypes.c_int32
        for call, kind in ((lib.rushes_quarter_u8, _U8), (lib.rushes_quarter_u16, _U16)):
            call.argtypes = [kind, _N, _F32, _N, ctypes.c_uint64]
            call.restype = ctypes.c_int32
        for call, kind in ((lib.rushes_yuv_codes_u8, _U8), (lib.rushes_yuv_codes_u16, _U16)):
            call.argtypes = [_F32, _N, kind, _N] + [ctypes.c_float] * 3
            call.restype = ctypes.c_int32
        f32, f64, i64, size, one = [_F32, _N], [_F64, _N], [_I64, _N], [ctypes.c_uint64], [ctypes.c_uint32]
        audio = {
            "peaks": f64 + size + f32,
            "power": f64 + size + f64,
            "mix": f32 * 3 + [ctypes.c_float] + f32,
            "scale": f32 + f64 + size + [ctypes.c_float] + f32,
            "split": f64 * 3 + f32,
            "blocks": f64 + size + f64,
            "curve": f64 * 2 + size + [ctypes.c_uint32] + f64 + one + f64 * 2,
            "smooth": f64 + [ctypes.c_double] * 2 + size + one + f64 * 2,
            "interpolate": f64 + size + one + f64,
            "breaths": i64 + f64 + size * 2 + one + f64 * 2,
            "ride": f64 * 2 + [_U8, _N] + size + f64 + one + f64,
            "splice": f32 + i64 * 3 + f32 + i64 + f64 + f32,
        }
        for name, args in audio.items():
            call = getattr(lib, f"rushes_audio_{name}")
            call.argtypes, call.restype = args, ctypes.c_int32
        lib.rushes_align_words.argtypes = [_F64, _N] * 2 + [_U32, _N] + [_U8, _N] * 2 + [_U32, _N]
        lib.rushes_align_words.restype = ctypes.c_int32
        lib.rushes_damage_scan.argtypes = [_U8, _N, _U8, _N, _U32, _N, ctypes.c_uint8]
        lib.rushes_damage_scan.restype = ctypes.c_int32
        lib.rushes_proxy_light.argtypes = [_U8, _N, _I64, _N, _U8, _N, _F32, _N, _F64, _N] + [ctypes.c_uint64] * 2
        lib.rushes_proxy_light.restype = ctypes.c_int32
        lib.rushes_tableau.argtypes = [_F64, _N] * 5 + [ctypes.POINTER(ctypes.c_uint64), _N, _I64, _N]
        lib.rushes_tableau.restype = ctypes.c_int32
        lib.rushes_reference_colours.argtypes = [_U8, _N, _I64, _N]
        lib.rushes_reference_colours.restype = ctypes.c_int32
        lib.rushes_thumb_glyphs.argtypes = [_F32, _N, ctypes.c_uint64, _I64, _N, _U8, _N]
        lib.rushes_thumb_glyphs.restype = ctypes.c_int32
        lib.rushes_thumb_pool.argtypes = [_F64, _N, _F64, _N, ctypes.c_uint64, ctypes.c_double, _I64, _N]
        lib.rushes_thumb_pool.restype = ctypes.c_int32
        lib.rushes_thumb_estimates.argtypes = [_F32, _N, ctypes.c_uint64, _I64, _N, _F64, _N, _F32, _N]
        lib.rushes_thumb_estimates.restype = ctypes.c_int32
        for call, count in (
            (lib.rushes_thumb_plate, 6),
            (lib.rushes_thumb_grade, 5),
            (lib.rushes_thumb_light, 10),
            (lib.rushes_thumb_over, 4),
        ):
            call.argtypes = [_F32, _N] * count
            call.restype = ctypes.c_int32
        lib.rushes_thumb_measure.argtypes = [_F32, _N, ctypes.c_uint64, ctypes.c_uint64, _F64, _N]
        lib.rushes_thumb_measure.restype = ctypes.c_int32
        lib.rushes_sfx_tops.argtypes = [_F32, _N, _I64, _N, ctypes.c_uint64, _F64, _N]
        lib.rushes_sfx_tops.restype = ctypes.c_int32
        lib.rushes_bed_duck.argtypes = (
            [_U8, _N] + [_F64, _N] * 2 + [ctypes.c_uint64] * 3 + [ctypes.c_double] * 3 + [ctypes.c_uint32]
        )
        lib.rushes_bed_power.argtypes = [_F32, _N, _F64, _N, ctypes.c_uint64]
        lib.rushes_bed_grains.argtypes = [_F32, _N, _I64, _N] + [_F32, _N] * 2
        lib.rushes_bed_mix.argtypes = [_F32, _N] * 3 + [_I64, _N, _F64, _N, _F32, _N]
        for call in (lib.rushes_bed_duck, lib.rushes_bed_power, lib.rushes_bed_grains, lib.rushes_bed_mix):
            call.restype = ctypes.c_int32
        lib.rushes_frame_pieces.argtypes = [_F64, _N, ctypes.c_double, _F64, _N, _I64, _N]
        lib.rushes_frame_pieces.restype = ctypes.c_int32
        for call in (lib.rushes_to_output, lib.rushes_to_take):
            call.argtypes, call.restype = [_F64, _N, ctypes.c_double, _F64], ctypes.c_int32
        for name in (*_TEXT, *_SAMPLED):
            call = getattr(lib, f"rushes_{name}")
            call.argtypes = [ctypes.c_char_p, _N, _U8, _N, ctypes.POINTER(ctypes.c_uint64)]
            if name in _SAMPLED:
                call.argtypes = [*call.argtypes, _F64, _N]
            call.restype = ctypes.c_int32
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
    if status == DONE:
        return True
    if status == PYTHON:  # it does not do this input: Python answers it, or names the error
        return False
    why = f"stopped with code {lib.blood_last_trap_code()}" if status == 0 else f"returned {status}"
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
    if lib is None or alpha.ndim != 3 or not alpha.size or last.shape != alpha.shape:
        return None
    n, h, w = alpha.shape
    if now.shape != (n, h + 8, w + 8) or before.shape != now.shape:
        return None
    out = np.empty(alpha.shape, np.float32)
    ins = [_f32(x) for x in (now, before, alpha, last)]
    views = [v for x in ins for v in _view(x, _F32)]
    if strength > 0:  # still above 0 as a float32: 0 turns the hold on still pixels off
        strength = max(strength, float(np.finfo(np.float32).tiny))
    return out if _done(lib, "temporal", lib.rushes_temporal(*views, *_view(out, _F32), h, w, strength)) else None


def guided(alpha: np.ndarray, guide: np.ndarray, r: int, eps: float) -> np.ndarray | None:
    """``rushes.picture.alpha.guided_lo`` as one array ``(h, w, 4)``; None when Python has to do it."""
    lib = library()
    if lib is None or not alpha.size or alpha.shape != guide.shape or guide.dtype != np.float32 or not np.isfinite(alpha).all():
        return None
    h, w = alpha.shape
    out = np.empty((h, w, 4), np.float32)
    a, g = _f32(alpha), _f32(guide)
    status = lib.rushes_guided(*_view(a, _F32), *_view(g, _F32), *_view(out, _F32), h, w, r, eps)
    return out if _done(lib, "guided", status) else None


Taps = tuple[np.ndarray, np.ndarray, np.ndarray]  # per tile and line: first neighbour, second, how far between them


def guide(src: np.ndarray, shape: tuple[int, int]) -> np.ndarray | None:
    """The frame's brightness at the matte's working size."""
    lib = library()
    if lib is None or src.ndim != 2 or not src.size or min(shape) < 1:
        return None
    if src.shape[0] % shape[0] == 0 and src.shape[1] % shape[1] == 0:
        return None  # integer ratios use block means
    out = np.empty(shape, np.float32)
    status = lib.rushes_guide(*_view(_f32(src), _F32), *_view(out, _F32), src.shape[1], shape[1])
    return out if _done(lib, "guide", status) else None


def constants(src: np.ndarray, boxes: np.ndarray, near: float) -> np.ndarray | None:
    """Per rectangle of alpha or guided maps, the fill value or NaN for a tile that needs work."""
    lib = library()
    if lib is None or src.dtype != np.float32 or src.ndim < 2 or src.shape[2:] not in ((), (4,)) or not src.size:
        return None
    if boxes.ndim != 2 or boxes.shape[1] != 4 or not boxes.size:
        return None
    out = np.empty(len(boxes), np.float32)
    views = *_view(_f32(src), _F32), *_view(np.ascontiguousarray(boxes, np.uint32), _U32), *_view(out, _F32)
    status = lib.rushes_constants(*views, src.shape[1], 1 if src.ndim == 2 else 4, near)
    return out if _done(lib, "constants", status) else None


def fills(values: np.ndarray) -> np.ndarray | None:
    """Which tiles and all their neighbours share a constant value."""
    lib = library()
    if lib is None or values.ndim != 2 or not values.size:
        return None
    out = np.empty(values.shape, bool)
    status = lib.rushes_fills(*_view(np.ascontiguousarray(values, np.float64), _F64), *_view(out, _U8), values.shape[1])
    return out if _done(lib, "fills", status) else None


def indices(keys: list[tuple[int, int]], shape: tuple[int, int], tile: int, halo: int) -> tuple[np.ndarray, np.ndarray] | None:
    """Rows and columns for each tile, with its halo clamped to the frame."""
    lib = library()
    if lib is None or not keys or not 0 <= halo <= tile:
        return None
    xy = np.fromiter(itertools.chain.from_iterable(keys), np.uint32, 2 * len(keys))
    rows = np.empty((len(keys), tile + 2 * halo), np.int64)
    cols = np.empty_like(rows)
    status = lib.rushes_indices(*_view(xy, _U32), *_view(rows, _I64), *_view(cols, _I64), *shape, tile, halo)
    return (rows, cols) if _done(lib, "indices", status) else None


def tiles(src: np.ndarray, ry: np.ndarray, cx: np.ndarray, light: np.ndarray | None = None) -> np.ndarray | None:
    """Gather alpha, compute RGB brightness or apply full-size maps at MattePost._idx's clamped tile indices."""
    lib = library()
    if lib is None or not src.size or ry.ndim != 2 or ry.shape != cx.shape or not ry.size:
        return None
    n, side = ry.shape
    shape = n, side, side
    if light is not None:
        if src.ndim != 3 or src.shape[2] != 4 or light.shape != shape or src.dtype != np.float32 or light.dtype != np.float32:
            return None
        name, call = "apply", lib.rushes_apply
        views = *_view(_f32(src), _F32), *_view(_f32(light), _F32)
    elif src.ndim == 2 and src.dtype == np.float32:
        name, call = "gather", lib.rushes_gather
        views = _view(_f32(src), _F32)
    elif src.ndim == 3 and src.shape[2] == 3 and src.dtype == np.uint8:
        name, call = "tile_light", lib.rushes_tile_light
        views = _view(np.ascontiguousarray(src), _U8)
    else:
        return None
    out = np.empty(shape, np.float32)
    rows, cols = (np.ascontiguousarray(i, np.uint32) for i in (ry, cx))
    status = call(*views, *_view(rows, _U32), *_view(cols, _U32), *_view(out, _F32), src.shape[1], side)
    return out if _done(lib, name, status) else None


def enlarge(maps: np.ndarray, light: np.ndarray, rows: Taps, cols: Taps) -> np.ndarray | None:
    """The guided matte of a stack of square tiles from ``guided``'s maps and the tiles' brightness ``(n, t, t)``. None
    when Python has to do it."""
    lib = library()
    if lib is None or not light.size or light.shape[1] != light.shape[2]:
        return None
    out = np.empty(light.shape, np.float32)
    ins = [_view(x, _F32) for x in (_f32(maps), _f32(light))]
    for first, second, part in (rows, cols):
        ins += [_view(np.ascontiguousarray(x, np.uint32), _U32) for x in (first, second)] + [_view(_f32(part), _F32)]
    status = lib.rushes_enlarge(*(v for pair in ins for v in pair), *_view(out, _F32), maps.shape[1], light.shape[1])
    return out if _done(lib, "enlarge", status) else None


def soften(tiles: np.ndarray, weights: np.ndarray, side: int) -> np.ndarray | None:
    """Blur a stack of tiles ``(n, side + 2 r, side + 2 r)`` with ``weights`` (``2 r + 1`` of them) both ways, as the
    16-bit matte ``(n, side, side)``. None when Python has to do it."""
    lib = library()
    if lib is None or not tiles.size:
        return None
    out = np.empty((len(tiles), side, side), np.uint16)
    status = lib.rushes_soften(*_view(_f32(tiles), _F32), *_view(_f32(weights), _F32), *_view(out, _U16), side)
    return out if _done(lib, "soften", status) else None


def dropout_hide(alpha: np.ndarray, limit: float) -> np.ndarray | None:
    """The subject and its two-pixel margin for the dropout background."""
    lib = library()
    if lib is None or alpha.ndim != 2 or alpha.dtype != np.float32 or not alpha.size:
        return None
    out = np.empty(alpha.shape, bool)
    status = lib.rushes_dropout_hide(*_view(_f32(alpha), _F32), *_view(out, _U8), alpha.shape[1], limit)
    return out if _done(lib, "dropout_hide", status) else None


def median(pictures: np.ndarray, hide: np.ndarray, rows: slice | None = None) -> np.ndarray | None:
    """Per value the median over the pictures ``(n, h, w, c)`` that ``hide`` ``(n, h, w)`` leaves in, for some ``rows`` or
    all; NaN where none is left. None when Python has to do it."""
    lib = library()
    if lib is None or pictures.dtype != np.float32 or hide.dtype != bool or not pictures.size:
        return None
    if pictures.ndim != 4 or hide.shape != pictures.shape[:3] or not (pictures.flags.c_contiguous and hide.flags.c_contiguous):
        return None  # a copy for every band of rows would cost more than it saves
    n, h, w, c = pictures.shape
    first, last, step = (rows or slice(None)).indices(h)
    if step != 1 or last <= first or np.isnan(pictures[:, first:last]).any():
        return None  # NaNs require a separate count per channel
    out = np.empty((last - first, w, c), np.float32)
    status = lib.rushes_median(*_view(pictures, _F32), *_view(hide, _U8), *_view(out, _F32), n, w, c, first)
    return out if _done(lib, "median", status) else None


def grow(on: np.ndarray, r: float) -> np.ndarray | None:
    """Where a mark of ``on`` (bool, ``(h, w)``) is at most ``r`` pixels away. None when Python has to do it."""
    lib = library()
    if lib is None or on.dtype != bool or on.ndim != 2 or not on.size:
        return None
    src = np.ascontiguousarray(on)
    out = np.empty(on.shape, bool)
    return out if _done(lib, "grow", lib.rushes_grow(*_view(src, _U8), *_view(out, _U8), on.shape[1], r)) else None


def warp(prev: np.ndarray, affine: np.ndarray, corner: tuple[int, int], box: tuple[int, int, int, int]) -> np.ndarray | None:
    """The layer ``prev`` ``(h, w, c)`` with its first pixel at ``corner`` (x, y), read bilinearly where ``affine``
    ``(3, 2)`` takes every pixel of ``box``; 0 outside. None when Python has to do it."""
    lib = library()
    if lib is None or prev.dtype != np.float32 or prev.ndim != 3 or not prev.size or affine.shape != (3, 2):
        return None
    x0, y0, x1, y1 = (int(v) for v in box)
    if x1 <= x0 or y1 <= y0:
        return None
    src = np.ascontiguousarray(prev)
    move = np.array([*affine[:, 0], *affine[:, 1], *corner], np.float64)
    out = np.empty((y1 - y0, x1 - x0, prev.shape[2]), np.float32)
    sizes = prev.shape[1], x1 - x0, prev.shape[2], x0, y0
    return out if _done(lib, "warp", lib.rushes_warp(*_view(src, _F32), *_view(out, _F32), *_view(move, _F64), *sizes)) else None


def _strand_inputs(alpha: np.ndarray, rgb: np.ndarray) -> bool:
    return (
        alpha.ndim == 2
        and rgb.ndim == 3
        and alpha.dtype == rgb.dtype == np.float32
        and rgb.shape[:2] == alpha.shape
        and bool(rgb.size)
        and bool(np.isfinite(rgb).all())
    )


def strand_candidates(
    alpha: np.ndarray, limits: tuple[float, float, float, float, float], reach: int
) -> tuple[np.ndarray, np.ndarray] | None:
    """Distance ramp and the region that needs colour evidence, with its margin."""
    lib = library()
    if lib is None or alpha.ndim != 2 or alpha.dtype != np.float32 or not alpha.size:
        return None
    ramp, bounds = np.empty(alpha.shape, np.float32), np.empty(4, np.uint32)
    views = *_view(_f32(alpha), _F32), *_view(ramp, _F32), *_view(bounds, _U32)
    status = lib.rushes_strand_candidates(*views, *_view(np.array(limits, np.float64), _F64), alpha.shape[1], reach)
    return (ramp, bounds) if _done(lib, "strand_candidates", status) else None


def strand_drops(
    alpha: np.ndarray,
    rgb: np.ndarray,
    ramp: np.ndarray,
    limits: tuple[float, float, float, float, float],
    reach: int,
    threshold: float,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Drop factors at the working size and the bounds of all hits."""
    lib = library()
    if lib is None or not _strand_inputs(alpha, rgb) or ramp.shape != alpha.shape:
        return None
    drop, bounds = np.empty(alpha.shape, np.float32), np.empty(4, np.uint32)
    views = *_view(_f32(alpha), _F32), *_view(_f32(rgb), _F32), *_view(_f32(ramp), _F32), *_view(drop, _F32), *_view(bounds, _U32)
    status = lib.rushes_strand_drops(*views, *_view(np.array(limits, np.float64), _F64), alpha.shape[1], reach, threshold)
    return (drop, bounds) if _done(lib, "strand_drops", status) else None


def strand_evidence(
    alpha: np.ndarray, rgb: np.ndarray, limits: tuple[float, float, float, float, float], reach: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """``picture.strands._evidence`` for a matte that has a subject. ``limits``: core, background, gap, fade, tolerance.
    None when Python has to do it."""
    lib = library()
    if lib is None or not _strand_inputs(alpha, rgb):
        return None
    a, c = np.ascontiguousarray(alpha), np.ascontiguousarray(rgb)
    ramp, support, known = np.empty(a.shape, np.float32), np.empty(a.shape, np.float32), np.empty(a.shape, bool)
    views = *_view(a, _F32), *_view(c, _F32), *_view(ramp, _F32), *_view(support, _F32), *_view(known, _U8)
    status = lib.rushes_strand_evidence(*views, *_view(np.array(limits, np.float64), _F64), a.shape[1], reach)
    return (ramp, support, known) if _done(lib, "strand_evidence", status) else None


def strand_thin(matte: np.ndarray, part: np.ndarray, corner: tuple[int, int], low: int) -> np.ndarray | None:
    """A copy of the 16-bit ``matte``, times ``part`` from ``corner`` (y, x) on wherever it is below ``low``. None when
    Python has to do it."""
    lib = library()
    if lib is None or matte.dtype != np.uint16 or part.dtype != np.float32 or not part.size:
        return None
    out, p = np.array(matte, order="C"), np.ascontiguousarray(part)
    sizes = matte.shape[1], part.shape[1], int(corner[1]), int(corner[0]), low
    return out if _done(lib, "strand_thin", lib.rushes_strand_thin(*_view(out, _U16), *_view(p, _F32), *sizes)) else None


_CODES = {np.dtype(np.uint8): ("u8", _U8), np.dtype(np.uint16): ("u16", _U16)}  # how a stored picture is handed over
Box = tuple[int, int, int, int]  # x0, y0, x1, y1


def dither(x: np.ndarray, corner: tuple[int, int]) -> np.ndarray | None:
    """``picture.skin.dither_round`` of a float32 picture whose first pixel is at ``corner`` (y, x). None when Python has
    to do it."""
    lib = library()
    if lib is None or x.dtype != np.float32 or x.ndim not in (2, 3) or not x.size or min(corner) < 0:
        return None
    src, out = np.ascontiguousarray(x), np.empty(x.shape, np.float32)
    sizes = x.shape[1], x.size // (x.shape[0] * x.shape[1]), int(corner[1]), int(corner[0])
    return out if _done(lib, "dither", lib.rushes_dither(*_view(src, _F32), *_view(out, _F32), *sizes)) else None


def retouch(
    frame: np.ndarray,
    roi: np.ndarray,
    weights: tuple[np.ndarray, np.ndarray],
    deltas: np.ndarray,
    box: Box,
    gain: float,
    full: float,
) -> tuple[np.ndarray, np.ndarray] | None:
    """``picture.skin.retouch_layer_render``: a copy of ``frame`` with the retouched ``box``, and the change alone. None
    when Python has to do it."""
    lib = library()
    code = _CODES.get(frame.dtype)
    x0, y0, x1, y1 = (int(v) for v in box)
    h, w = y1 - y0, x1 - x0
    if lib is None or code is None or frame.ndim != 3 or min(x0, y0) < 0 or min(h, w) < 1:
        return None
    ins = roi, *weights, deltas
    shapes = (h, w, 3), (h, w, 1), (h, w, 1), (h, w, 6)
    if any(a.dtype != np.float32 or a.shape != s for a, s in zip(ins, shapes, strict=True)) or frame.shape[2] != 3:
        return None
    out, layer = np.array(frame, order="C"), np.empty((h, w, 3), np.float32)
    views = [v for a in (*ins, layer) for v in _view(_f32(a), _F32)]
    call = getattr(lib, f"rushes_retouch_{code[0]}")
    status = call(*views, *_view(out, code[1]), x0, y0, x1, y1, frame.shape[1], gain, full)
    return (out, layer) if _done(lib, "retouch", status) else None


def splice(
    yuv: list[np.ndarray],
    layer: np.ndarray,
    mask: np.ndarray,
    boxes: tuple[Box, Box],
    numbers: tuple[float, ...],
    step: tuple[int, int],
) -> tuple[np.ndarray, ...] | None:
    """``stages.skin.splice``: copies of the three planes with ``layer`` taken in, and where the brightness and the colour
    of ``boxes`` had to stay. ``numbers``: the picture's largest value, the three weights of brightness, the divisors of
    the two colours, the steps of brightness and colour, and the planes' largest value. ``step``: the pixels of
    brightness for each one of colour, across and down. None when Python has to do it."""
    lib = library()
    if len(yuv) != 3 or any(p.ndim != 2 for p in yuv):
        return None
    code = _CODES.get(yuv[0].dtype)
    (x0, y0, x1, y1), (cx0, cy0, cx1, cy1) = boxes
    h, w, ch, cw = y1 - y0, x1 - x0, cy1 - cy0, cx1 - cx0
    if lib is None or code is None or min(x0, y0) < 0 or min(h, w, ch, cw) < 1 or layer.shape != (h, w, 3):
        return None
    if any(p.dtype != yuv[0].dtype for p in yuv) or yuv[1].shape != yuv[2].shape or layer.dtype != np.float32:
        return None
    if mask.dtype != np.float32 or mask.ndim != 3 or mask.shape[:2] != yuv[0].shape:
        return None
    out = [np.array(p, order="C") for p in yuv]
    keep, keep_c = np.empty((h, w), bool), np.empty((ch, cw), bool)
    views = [v for p in out for v in _view(p, code[1])] + [v for a in (layer, mask) for v in _view(_f32(a), _F32)]
    views += [v for k in (keep, keep_c) for v in _view(k, _U8)] + [*_view(np.array(numbers, np.float32), _F32)]
    sizes = x0, y0, x1, y1, yuv[0].shape[1], yuv[1].shape[1], *step
    status = getattr(lib, f"rushes_splice_{code[0]}")(*views, *(int(v) for v in sizes))
    return (*out, keep, keep_c) if _done(lib, "splice", status) else None


def mix(x: np.ndarray, m: np.ndarray) -> np.ndarray | None:
    """``x @ m.T`` for float32 ``x`` ``(..., 3)`` and one or three rows of ``m``. None when Python has to do it."""
    lib = library()
    if lib is None or x.dtype != np.float32 or not x.ndim or x.shape[-1] != 3 or not x.size or m.shape not in ((1, 3), (3, 3)):
        return None
    src, out = np.ascontiguousarray(x), np.empty((*x.shape[:-1], len(m)), np.float32)
    status = lib.rushes_mix(*_view(src, _F32), *_view(_f32(m), _F32), *_view(out, _F32))
    return out if _done(lib, "mix", status) else None


def beard(shape: tuple[int, int], face: tuple[float, ...], wide: bool) -> np.ndarray | None:
    """``picture.skin._beard`` from the eyes' middle (x, y), the direction across them and their distance, and the
    direction and distance to the mouth. None when Python has to do it."""
    lib = library()
    if lib is None or min(shape) < 1 or not np.isfinite(face).all():
        return None
    out = np.empty(shape, np.float32)
    status = lib.rushes_beard(*_view(out, _F32), *_view(np.array(face, np.float64), _F64), shape[1], wide)
    return out if _done(lib, "beard", status) else None


def range_near(y: np.ndarray, mask: np.ndarray, band: np.ndarray, k: int, reach: int) -> tuple[np.ndarray, np.ndarray] | None:
    """Per ``band`` sample the smallest and largest ``y`` (float32) where ``mask`` is set, among the blocks of ``k`` x
    ``k`` pixels up to ``reach`` blocks away; infinities where there is none. None when Python has to do it."""
    lib = library()
    if lib is None or y.dtype != np.float32 or mask.dtype != bool or band.dtype != bool or y.ndim != 2 or not y.size:
        return None
    if not y.shape == mask.shape == band.shape:
        return None
    v, m, b = (np.ascontiguousarray(x) for x in (y, mask, band))
    low, high = np.empty((2, np.count_nonzero(b)), np.float32)
    views = *_view(v, _F32), *_view(m, _U8), *_view(b, _U8), *_view(low, _F32), *_view(high, _F32)
    return (low, high) if _done(lib, "range_near", lib.rushes_range_near(*views, y.shape[1], k, reach)) else None


def band_range_luma(
    pictures: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray],
    masks: tuple[np.ndarray, np.ndarray, np.ndarray],
    limits: tuple[float, float, float, float],
    reach: int,
) -> np.ndarray | None:
    """Counts of bad, band and clipped pixels in the luma maps of output, alpha, blur and source."""
    lib = library()
    a = pictures[1]
    if lib is None or a.ndim != 2 or not a.size or any(x.shape != a.shape for x in (*pictures, *masks)):
        return None
    counts = np.empty(3, np.int64)
    views = [v for x in pictures for v in _view(_f32(x), _F32)]
    views += [v for x in masks for v in _view(np.ascontiguousarray(x, bool), _U8)]
    status = lib.rushes_band_range_luma(
        *views, *_view(np.array(limits, np.float32), _F32), *_view(counts, _I64), a.shape[1], reach
    )
    return counts if _done(lib, "band_range_luma", status) else None


Planes = tuple[np.ndarray, np.ndarray, np.ndarray]


def quarter(plane: np.ndarray) -> np.ndarray | None:
    """Exact area means of whole 4 by 4 blocks of stored codes."""
    lib = library()
    code = _CODES.get(plane.dtype)
    if lib is None or code is None or plane.ndim != 2 or not plane.size or any(n % 4 for n in plane.shape):
        return None
    out = np.empty((plane.shape[0] // 4, plane.shape[1] // 4), np.float32)
    call = getattr(lib, f"rushes_quarter_{code[0]}")
    status = call(*_view(np.ascontiguousarray(plane), code[1]), *_view(out, _F32), out.shape[1])
    return out if _done(lib, "quarter", status) else None


def yuv_to_rgb(planes: Planes, numbers: tuple[float, ...], sx: int, sy: int) -> np.ndarray | None:
    """Stored or resized planes to RGB. The shifts are the log2 chroma steps, as in picture.yuv.Layout."""
    lib = library()
    y, u, v = planes
    proxy = y.dtype == np.float32 and sx == sy == 0
    code = ("f32", _F32) if proxy else _CODES.get(y.dtype)
    if lib is None or code is None or y.ndim != 2 or not y.size or (sx, sy) not in ((0, 0), (1, 0), (1, 1)):
        return None
    h, w = y.shape
    if u.dtype != y.dtype or v.dtype != y.dtype or u.shape != v.shape or u.shape != ((h + sy) >> sy, (w + sx) >> sx):
        return None
    out = np.empty((h, w, 3), np.float32)
    views = [v for p in planes for v in _view(np.ascontiguousarray(p), code[1])]
    call = getattr(lib, f"rushes_yuv_to_rgb_{code[0]}")
    steps = () if proxy else (w, sx, sy)
    status = call(*views, *_view(out, _F32), *_view(np.array(numbers, np.float32), _F32), *steps)
    return out if _done(lib, "yuv_to_rgb", status) else None


def yuv_planes(rgb: np.ndarray, matrix: tuple[float, ...]) -> Planes | None:
    """Float32 brightness and colour before the resize."""
    lib = library()
    if lib is None or rgb.ndim != 3 or rgb.shape[-1] != 3 or not rgb.size:
        return None
    y, u, v = (np.empty(rgb.shape[:2], np.float32) for _ in range(3))
    views = [v for a in (_f32(rgb), y, u, v, np.array(matrix, np.float32)) for v in _view(a, _F32)]
    return (y, u, v) if _done(lib, "yuv_planes", lib.rushes_yuv_planes(*views)) else None


def yuv_codes(plane: np.ndarray, dtype: np.dtype, off: float, span: float, full: int) -> np.ndarray | None:
    """One resized plane to stored codes, with ties rounded to even."""
    lib = library()
    code = _CODES.get(dtype)
    if lib is None or code is None or plane.ndim != 2 or not plane.size or plane.dtype != np.float32:
        return None
    out = np.empty(plane.shape, dtype)
    call = getattr(lib, f"rushes_yuv_codes_{code[0]}")
    status = call(*_view(_f32(plane), _F32), *_view(out, code[1]), off, span, full)
    return out if _done(lib, "yuv_codes", status) else None


def composite_yuv(
    base: Planes,
    new: Planes,
    old: Planes,
    alpha: np.ndarray,
    chroma: np.ndarray,
    foreground: tuple[np.ndarray, np.ndarray],
    keep: np.ndarray | None,
    step: tuple[int, int],
    limits: tuple[tuple[float, ...], tuple[float, ...]],
) -> tuple[np.ndarray, ...] | None:
    """Blend three planes and mark clips in a single full-size mask. A refused call discards all four arrays."""
    lib = library()
    code = _CODES.get(base[0].dtype)
    if lib is None or code is None or alpha.ndim != 2 or not alpha.size:
        return None
    h, w = alpha.shape
    sx, sy = step
    if step not in ((1, 1), (2, 1), (2, 2)):
        return None
    if chroma.shape != (-(-h // sy), -(-w // sx)) or (keep is not None and keep.shape != alpha.shape):
        return None
    call = getattr(lib, f"rushes_composite_yuv_{code[0]}")
    kept = keep_c = None if keep is None else np.asarray(keep, bool)
    if kept is not None and sx == 2:
        # Both chroma planes share the same cells. At an odd edge the missing samples repeat the last one.
        keep_c = kept[::sy, ::sx].copy()
        keep_c[:, : w // 2] |= kept[::sy, 1::2]
        if sy == 2:
            keep_c[: h // 2] |= kept[1::2, ::2]
            keep_c[: h // 2, : w // 2] |= kept[1::2, 1::2]
    clipped = np.zeros(alpha.shape, bool)
    empty = np.empty(0, np.float32)
    out = []
    for i, planes in enumerate(zip(base, new, old, strict=True)):
        a = alpha if i == 0 else chroma
        if any(x.shape != a.shape or x.dtype != base[0].dtype for x in planes):
            return None
        bounds = limits[0 if i == 0 else 1]
        dst = np.empty(a.shape, base[0].dtype)
        np.clip(planes[1], bounds[0], bounds[1], out=dst)
        shape = np.array([w, h, 1 if i == 0 else sx, 1 if i == 0 else sy, i == 0], np.uint32)
        local = foreground if i == 0 else (empty, empty)
        views = [v for x in planes for v in _view(np.ascontiguousarray(x), code[1])]
        views += [v for x in (a, *local) for v in _view(_f32(x), _F32)]
        status = call(
            *views,
            *_view(dst, code[1]),
            *_view(clipped, _U8),
            *_view(shape, _U32),
            *_view(np.array(bounds, np.float32), _F32),
        )
        if not _done(lib, "composite_yuv", status):
            return None
        if kept is not None:
            np.copyto(dst, planes[0], where=kept if i == 0 else keep_c)
        out.append(dst)
    return *out, clipped


T = TypeVar("T", np.ndarray, tuple[np.ndarray, ...])


def _gap(got: np.ndarray, want: np.ndarray) -> float:
    if got.shape != want.shape:
        return float("inf")
    with np.errstate(invalid="ignore"):
        off = np.abs(np.asarray(got, np.float64) - np.asarray(want, np.float64))
    same = (got == want) | (np.isnan(got) & np.isnan(want))
    gap = float(np.max(off, where=~same, initial=0.0))
    return float("inf") if np.isnan(gap) else gap


def text(name: str, data: bytes, room: int = 0, *, samples: np.ndarray | None = None) -> bytes | None:
    """The answer of the text function ``name`` to ``data``, both UTF-8 (JSON where it has structure). ``room`` is the
    first buffer's length, by default a little more than ``data``. None when Python has to do it."""
    lib = library()
    if lib is None:
        return None
    call, need, status = getattr(lib, f"rushes_{name}"), ctypes.c_uint64(0), SMALL
    if (name in _SAMPLED) != (samples is not None):
        return None
    extra = () if samples is None else _view(np.ascontiguousarray(samples, np.float64), _F64)
    room = room or len(data) + 256
    for _ in range(2):  # the second time with the length the first one asked for
        out = np.empty(room, np.uint8)
        status = call(data, len(data), *_view(out, _U8), ctypes.byref(need), *extra)
        if status != SMALL or need.value <= room:
            break
        room = need.value
    if not _done(lib, name, status):
        return None
    return out[: need.value].tobytes()


def pick(name: str, compiled: Callable[[], T | None], python: Callable[[], T], *, strict: bool = False, exact: bool = False) -> T:
    """The answer of the version ``RUSHES_NATIVE`` asks for: one array, or several.
    With ``strict``, ``only`` refuses even inputs that the compiled version explicitly leaves to Python.
    With ``exact``, shadow records one for any difference in dtype, shape or bits, including signed zeros."""
    m = mode()
    got = None if m == "off" else compiled()
    if got is not None and m != "shadow":
        return got
    if strict and m == "only":
        raise RushesError("internal", f"compiled {name} cannot handle this input")
    want = python()
    if got is not None:
        if exact:
            pairs = zip(got, want, strict=True) if isinstance(got, tuple) else [(got, want)]
            gap = float(
                any(
                    a.dtype != b.dtype
                    or a.shape != b.shape
                    or not np.array_equal(a.ravel().view(np.uint8), b.ravel().view(np.uint8))
                    for a, b in pairs
                )
            )
        else:
            gap = max(map(_gap, got, want)) if isinstance(got, tuple) else _gap(got, want)
        with _lock:
            differences[name] = max(differences.get(name, 0.0), gap)
    return want
