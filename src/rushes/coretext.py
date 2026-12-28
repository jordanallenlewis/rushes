"""How wide macOS draws text that a font lacks.

libass, which draws the captions, asks CoreText which font has a character that Inter lacks. That font is often one face
of a collection, and Pillow cannot open some of them (PingFang), so CoreText measures the text too, shaped and all.

Invariants:
- A caption is measured with the font it is drawn with. Test: tests/test_default_font.py::test_a_mac_measures_other_scripts_as_it_draws_them
- No answer from CoreText is never an error: Pillow measures then. Test: tests/test_default_font.py::test_without_an_answer_from_the_mac_the_old_way_measures
"""

from __future__ import annotations

import ctypes
import struct
import sys
from ctypes import util
from functools import lru_cache

_P, _LONG, _DOUBLE, _U32 = ctypes.c_void_p, ctypes.c_long, ctypes.c_double, ctypes.c_uint32
_UTF8 = 0x08000100
_BOLD = 2  # kCTFontBoldTrait
_EM = 1000.0


class _Range(ctypes.Structure):
    _fields_ = [("location", _LONG), ("length", _LONG)]  # noqa: RUF012


class _Lib:
    def __init__(self) -> None:
        cf, ct = (ctypes.CDLL(util.find_library(name)) for name in ("CoreFoundation", "CoreText"))

        def of(lib: ctypes.CDLL, name: str, result: object, *args: object) -> ctypes._CFuncPtr:
            f = getattr(lib, name)
            f.restype, f.argtypes = result, args
            return f

        self.release = of(cf, "CFRelease", None, _P)
        self.string = of(cf, "CFStringCreateWithCString", _P, _P, ctypes.c_char_p, _U32)
        self.length = of(cf, "CFStringGetLength", _LONG, _P)
        self.table_bytes = of(cf, "CFDataGetBytePtr", _P, _P)
        self.table_length = of(cf, "CFDataGetLength", _LONG, _P)
        self.dictionary = of(cf, "CFDictionaryCreate", _P, _P, ctypes.POINTER(_P), ctypes.POINTER(_P), _LONG, _P, _P)
        self.attributed = of(cf, "CFAttributedStringCreate", _P, _P, _P, _P)
        self.named = of(ct, "CTFontCreateWithName", _P, _P, _DOUBLE, _P)
        self.font_for = of(ct, "CTFontCreateForString", _P, _P, _P, _Range)
        self.with_traits = of(ct, "CTFontCreateCopyWithSymbolicTraits", _P, _P, _DOUBLE, _P, _U32, _U32)
        self.table = of(ct, "CTFontCopyTable", _P, _P, _U32, _U32)
        self.line = of(ct, "CTLineCreateWithAttributedString", _P, _P)
        self.line_width = of(ct, "CTLineGetTypographicBounds", _DOUBLE, _P, _P, _P, _P)
        self.font_key = _P.in_dll(ct, "kCTFontAttributeName")
        # the addresses of the structures themselves, not what is in them
        self.keys = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryKeyCallBacks"))
        self.values = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryValueCallBacks"))


@lru_cache(maxsize=1)
def _lib() -> _Lib | None:
    if sys.platform != "darwin":
        return None
    try:
        return _Lib()
    except (OSError, AttributeError, ValueError, TypeError):
        return None


@lru_cache(maxsize=4096)
def width(text: str, bold: bool, family: str = "Inter") -> float | None:
    """The width of ``text``, whose characters ``family`` lacks, at an ASS font size of 1. None: not a Mac, or it gives no
    answer."""
    lib = _lib()
    if lib is None or not text.strip():
        return None
    mine: list[int] = []

    def keep(ref: int | None) -> int:
        if not ref:
            raise LookupError
        mine.append(ref)
        return ref

    try:
        first = keep(lib.string(None, text.strip()[0].encode(), _UTF8))
        base = keep(lib.named(keep(lib.string(None, family.encode(), _UTF8)), _EM, None))
        font = keep(lib.font_for(base, first, _Range(0, lib.length(first))))
        if bold and (heavier := lib.with_traits(font, _EM, None, _BOLD, _BOLD)):
            font = keep(heavier)
        cell = _cell(lib, font, keep)
        if cell is None:
            return None
        attributes = keep(lib.dictionary(None, ctypes.byref(lib.font_key), ctypes.byref(_P(font)), 1, lib.keys, lib.values))
        whole = keep(lib.string(None, text.encode(), _UTF8))
        line = keep(lib.line(keep(lib.attributed(None, whole, attributes))))
        return lib.line_width(line, None, None, None) / _EM / cell
    except (LookupError, ValueError, ctypes.ArgumentError):
        return None
    finally:
        for ref in reversed(mine):
            lib.release(ref)


def _cell(lib: _Lib, font: int, keep) -> float | None:  # noqa: ANN001
    """As ``fonts.cell``: the Windows ascent and descent per em, or those of the ``hhea`` table where there are none."""

    def table(tag: bytes) -> bytes:
        data = keep(lib.table(font, int.from_bytes(tag, "big"), 0))
        return ctypes.string_at(lib.table_bytes(data), lib.table_length(data))

    try:
        em = struct.unpack_from(">H", table(b"head"), 18)[0]
        try:
            up, down = struct.unpack_from(">HH", table(b"OS/2"), 74)
        except (LookupError, struct.error):
            up = down = 0
        if not up + down:
            up, down = struct.unpack_from(">hh", table(b"hhea"), 4)
            down = -down
    except (LookupError, struct.error):
        return None
    return (up + down) / em if em and up + down > 0 else None
