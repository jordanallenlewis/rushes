"""Join timed speech without assuming that every language separates words with spaces."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from .languages import base

STOP = re.compile(r"""[.!?…。！？؟۔।॥]["'”’»›)\]}>」』】〕〉》）]*$""")
CJK = re.compile(r"[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff01-\uff65\U00020000-\U000323af]")
CLOSING = ".,;:!?%…。、！？：；，、؟،؛۔।॥”»›)]}」』】》）"
OPENING = "¿¡“«‹([{「『【《（"


def separator(left: str, right: str, language: str = "") -> str:
    """Fallback for hand-timed tokens that carry no tokenizer boundaries."""
    if not left or not right or left[-1].isspace() or right[0].isspace():
        return ""
    if right[0] in CLOSING or left[-1] in OPENING or unicodedata.category(right[0]).startswith("M"):
        return ""
    if left[-1] in "'’\u200d\u200c" or right[0] in "'’\u200d\u200c" or unicodedata.combining(left[-1]) == 9:
        return ""
    if CJK.match(left[-1]) or CJK.match(right[0]):
        return ""
    if base(language) in ("ja", "zh") and not (left[-1].isascii() and right[0].isascii()):
        return ""
    return " "


def join(words: Iterable[dict], language: str = "") -> str:
    parts: list[str] = []
    for word in words:
        text = word["w"]
        if parts:
            parts.append(word.get("sep", separator(parts[-1], text, language)))
        parts.append(text)
    return "".join(parts)


def timed(words: list[dict], language: str) -> list[dict]:
    """Retain the original onsets, including multiple pieces of one written word."""
    out: list[dict] = []
    for src in words:
        word = src.copy()
        raw = word["w"]
        word["w"] = raw.strip()
        boundary = word.pop("_space", None)
        if not word["w"]:
            continue
        if out:
            space = raw[: len(raw) - len(raw.lstrip())]
            sep = word.get("sep", space or ("" if boundary is False else separator(out[-1]["w"], word["w"], language)))
            if sep != " " and (not sep or sep.isspace()):
                word["sep"] = sep
        out.append(word)
    return out
