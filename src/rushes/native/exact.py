"""Compiled functions whose answers are Python's own, to the last bit: layout, times, clips and words.

Every function here returns None when Python has to do the work: without the library, after a failed call, and for input
the library does not take (a number that is not a float, half a surrogate pair, whatever Python answers with an error).
Automatic layout crosses once for the whole search. The standalone word and time functions wait for the code that
calls them to move (``blood/README.md``).

Invariants:
- No answer differs from Python's, in value or in type. Test: tests/test_native_exact.py::test_words_are_pythons
- So no cache key names this module or the library behind it (``rushes.cache``), which holds only while it is imported as
  ``from .native.exact import name``. Test: tests/test_native_exact.py::test_no_key_names_the_exact_functions
"""

from __future__ import annotations

import ctypes
import itertools
import json
import sys
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, TypeVar

import numpy as np

from . import _F64, _I64, NONE, _done, _lock, _view, differences, library, mode, text

if TYPE_CHECKING:
    from ..layout import Unit
    from ..timeline import Piece

T = TypeVar("T")
CARRY = sys.version_info >= (3, 12)  # from there on ``sum`` carries what each addition of floats loses


def _listed(*inputs: object) -> bool:
    """Whether Python can still read them after the library did, which an iterator does not allow."""
    return all(isinstance(x, (list, tuple)) for x in inputs)


def _floats(values: Sequence[object]) -> np.ndarray | None:
    """The numbers as one array, or None when one is no plain float: Python would answer with its type."""
    return np.array(values, np.float64) if all(type(v) is float for v in values) else None


def frame_pieces(spans: Sequence[tuple[float, float]], fps: float) -> tuple[list[float], list[int]] | None:
    """Per span its end on the output, and per span its first frame and the frame after it, in one list."""
    lib = library()
    if lib is None or not _listed(spans) or type(fps) not in (int, float) or abs(fps) >= 1 << 53:
        return None
    if (flat := _floats([*itertools.chain.from_iterable(spans)])) is None or flat.size != 2 * len(spans):
        return None
    ends, frames = np.empty(len(spans), np.float64), np.empty(2 * len(spans), np.int64)
    status = lib.rushes_frame_pieces(*_view(flat, _F64), fps, *_view(ends, _F64), *_view(frames, _I64))
    return (ends.tolist(), frames.tolist()) if _done(lib, "frame_pieces", status) else None


def _at(name: str, pieces: Sequence[Piece], t: float) -> tuple[float | None] | None:
    lib = library()
    if lib is None or not _listed(pieces) or type(t) is not float:
        return None
    rows = [v for p in pieces for v in (p.src0, p.src1, p.out0, p.out1, p.sound0, p.sound1, float(p.copy))]
    if (flat := _floats(rows)) is None:
        return None
    got = ctypes.c_double()
    status = getattr(lib, f"rushes_{name}")(*_view(flat, _F64), t, ctypes.byref(got))
    if status == NONE:
        return (None,)
    return (got.value,) if _done(lib, name, status) else None


def to_output(pieces: Sequence[Piece], t: float) -> tuple[float | None] | None:
    """The output time in a tuple of its own, since None is an answer too."""
    return _at("to_output", pieces, t)


def to_take(pieces: Sequence[Piece], t: float) -> tuple[float | None] | None:
    """The take time in a tuple of its own, since None is an answer too."""
    return _at("to_take", pieces, t)


def words_in_pieces(words: Sequence[dict], pieces: Sequence[Piece], min_share: float) -> list[list] | None:
    if library() is None or not _listed(words, pieces):
        return None
    try:
        rows = [(p.src0, p.src1, p.out0, p.out1, p.sound0, p.sound1, bool(p.copy), p.word_ends) for p in pieces]
        said = [(float(w["t0"]), float(w["t1"]), w["w"]) for w in words]
        numbers = [v for r in rows for v in (*r[:6], *itertools.chain.from_iterable(r[7]))]
        if not all(type(v) is float for v in numbers) or not all(type(w) is str for _, _, w in said):
            return None
        ask = json.dumps([rows, said, float(min_share), CARRY], ensure_ascii=False, allow_nan=False).encode()
    except (KeyError, TypeError, ValueError, OverflowError):
        return None  # Python names the fault, or answers without the part that is missing
    got = text("words_in_pieces", ask)
    return None if got is None else json.loads(got)


def _seconds(x: object) -> float:
    """A time as the library takes it. A whole number goes on being compared the same way as long as a float holds it."""
    if type(x) is float or (type(x) is int and abs(x) < 1 << 53):
        return float(x)
    raise TypeError


def sentences(words: Sequence[dict], gap: float, end_t: float | None, language: str) -> list[dict] | None:
    """``language`` is a base language ("en"). The rows are made from ``words``, so numbers keep the type they came with.
    No step asks for it yet: the call takes longer than ``stages.transcribe.sentences_from_words``."""
    if library() is None or not _listed(words):
        return None
    english, end = language == "en", None if language != "en" or end_t is None else end_t
    try:
        said = []
        for w, after in zip(words, [*words[1:], None]):
            breaks = not english and bool(w.get("cue") or (after and after.get("file") != w.get("file")))
            sep = None if english or "sep" not in w else w["sep"]
            if type(w["w"]) is not str or (sep is None and not english and "sep" in w) or type(sep) not in (str, type(None)):
                return None
            said.append((w["w"], _seconds(w["t0"]), _seconds(w["t1"]), breaks, sep))
        if end is not None:
            end = _seconds(end)
            if any(type(w["i"]) is not int or w["i"] != k for k, w in enumerate(words)):
                return None  # Python looks the last sentence's words up by their own numbers
        ask = json.dumps([said, _seconds(gap), end, language], ensure_ascii=False, allow_nan=False).encode()
        if (got := text("sentences", ask)) is None:
            return None
        return [
            {"id": n, "w0": words[a]["i"], "w1": words[b]["i"], "t0": words[a]["t0"], "t1": words[b]["t1"], "text": line}
            for n, (a, b, line) in enumerate(json.loads(got))
        ]
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None  # Python names the fault


_LAYOUT_KEYS = ("min_s", "max_s", "min_screen_s", "max_screen_s", "target_gap_s", "spread", "share", "share_band")


def layout_auto(
    units: Sequence[Unit], fps: float, c: dict, total: int, buckets: int = 1000
) -> tuple[list[tuple[int, int, str]], list[bool], bool] | None:
    """One automatic layout, surviving pins and whether any pins had to be ignored."""
    if library() is None or not _listed(units) or type(total) is not int:
        return None
    try:
        rows = []
        for u in units:
            if type(u.f0) is not int or type(u.f1) is not int or type(u.cue_int) is not int or type(u.pinned) is not bool:
                return None
            rows.append((u.f0, u.f1, u.cue_int, u.forbidden is not None, u.pinned))
        settings = [_seconds(c[k]) for k in _LAYOUT_KEYS]
        # NumPy 1.x can narrow the scalar hold cost before subtracting it from the float32 column.
        single = np.result_type(np.empty(0, np.float32), np.float64(1.0)) == np.float32
        ask = json.dumps([_seconds(fps), total, buckets, single, settings, rows], allow_nan=False, separators=(",", ":")).encode()
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
    if (got := text("layout_auto", ask)) is None:
        return None
    segments, pins, ignored = json.loads(got)
    return [(i, j, ("face", "screen")[kind]) for i, j, kind in segments], pins, ignored


def pick(name: str, compiled: Callable[[], T | None], python: Callable[[], T]) -> T:
    """The answer of the version ``RUSHES_NATIVE`` asks for. ``shadow`` notes 1 in ``differences`` for an answer that was
    not Python's, and 0 when there was none."""
    m = mode()
    got = None if m == "off" else compiled()
    if got is not None and m != "shadow":
        return got
    want = python()
    if got is not None:
        with _lock:
            differences[name] = max(differences.get(name, 0.0), float(repr(got) != repr(want)))
    return want
