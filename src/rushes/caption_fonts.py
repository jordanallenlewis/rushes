"""Select a verified caption face once for measurement, the Studio player and libass.

Only the selected pack is offered. Fonts and their licence travel together through the
same pinned downloader as model weights. Never ask a system font to guess a Han region.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import ImageFont

from . import fonts, languages, models
from .cache import read_text_shared
from .contract import RushesError
from .speech_text import CJK
from .util import log

if TYPE_CHECKING:
    import pysubs2

    from .pipeline import Ctx

FAMILIES = {
    "noto-hi": "Noto Sans Devanagari",
    "noto-ar": "Noto Sans Arabic",
    "noto-ko": "Noto Sans KR",
    "noto-ja": "Noto Sans JP",
    "noto-zh-hans": "Noto Sans SC",
    "noto-zh-hant": "Noto Sans TC",
}


def pack_for(tag: str, text: str) -> str:
    """A tag selects the regional form of shared Han characters. An unlabelled file can still need a font."""
    if re.search(r"[\u0600-\u06ff\u0750-\u077f\u0870-\u08ff\ufb50-\ufdff\ufe70-\ufefc]", text):
        return "noto-ar"
    if re.search(r"[\u0900-\u097f\ua8e0-\ua8ff]", text):
        return "noto-hi"
    if re.search(r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]", text):
        return "noto-ko"
    if CJK.search(text):
        code, *regions = tag.lower().split("-")
        if code in {"ja", "ko"}:
            return f"noto-{code}"
        if re.search(r"[\u3040-\u30ff]", text):
            return "noto-ja"
        if "hans" not in regions and set(regions) & {"tw", "hk", "mo", "hant"}:
            return "noto-zh-hant"
        return "noto-zh-hans"
    return ""


def installed(pack: str) -> Path | None:
    if pack in FAMILIES:
        try:
            return models.model_path(pack)
        except RushesError:
            pass
    return None


def inputs(ctx: Ctx) -> list[Path]:
    """An external-only result expires as soon as the pack it needs is available."""
    try:
        text = read_text_shared(ctx.w("words.json"))
    except OSError:
        return []
    text += "".join(str(edit.get("text", "")) for edit in ctx.edits().get("captions") or [])
    pack = pack_for(languages.confirmed(ctx), text)
    if folder := installed(pack):
        return sorted(p for p in folder.iterdir() if p.suffix in {".otf", ".ttf"})
    return []


def covers(face: Path, letters: set[str], pack: str) -> bool:
    """Test the actual face and shaping stack. A join must differ from a forced break."""
    try:
        if not all(fonts.supports(face, ch) for ch in letters):
            return False
        if pack in {"noto-hi", "noto-ar"}:
            font = ImageFont.truetype(str(face), 48)
            parts = ("क्", "ष") if pack == "noto-hi" else ("ل", "ا")
            if font.layout_engine != ImageFont.Layout.RAQM:
                return False
            return bytes(font.getmask("".join(parts))) != bytes(font.getmask("\u200c".join(parts)))
        return True
    except (OSError, ValueError):
        return False


def prepare(ctx: Ctx, cfg: dict, chunks: list[list[list]], tag: str) -> dict:
    """Resolve the face before layout, or keep just the plain tracks with a visible remedy."""
    from .captions_place import font_file

    c, brand = cfg["captions"], cfg["brand"]
    text = "".join(w[2] for chunk in chunks for w in chunk)
    if not text or not c.get("burn", True) or text.isascii():
        return cfg
    pack = pack_for(tag, text)
    if not pack and languages.base(tag) == "en":
        return cfg
    letters = {ch for ch in text if not ch.isspace() and unicodedata.category(ch) != "Cf"}
    bold = bool(c.get("bold"))
    family = str(brand.get("font") or c.get("font") or "Inter")
    if not pack:
        face = font_file(family, bold, str(brand.get("font_dir") or ""))
        if face and covers(Path(face), letters, ""):
            return cfg
        if covers(fonts.BOLD if bold else fonts.REGULAR, letters, ""):
            return cfg | {"brand": brand | {"font": "Inter", "font_dir": ""}}
    fallback = "Rushes cannot draw these letters together. Use the separate subtitle files."
    folder = installed(pack)
    if pack:
        if folder is None:
            if models.degraded(ctx, [pack], "Captions need a font. Use the separate subtitle files or download the font"):
                folder = installed(pack)
        if folder:
            family = FAMILIES[pack]
            face = font_file(family, bold, str(folder))
            if face and covers(Path(face), letters, pack):
                return cfg | {"brand": brand | {"font": family, "font_dir": str(folder)}, "pack": pack}
            if pack.startswith("noto-zh-"):
                fallback += " Check the Simplified or Traditional Chinese choice."
    if not (c.get("srt", True) or c.get("vtt", True)):
        raise RushesError("missing_tool", "The caption font is missing or cannot draw these letters.", fix="Enable captions.srt.")
    if not pack or folder:
        log(f"WARNING: {fallback}")
        ctx.events.notice("warning", fallback)
    return cfg | {"external": True}


def finish(subs: pysubs2.SSAFile, cfg: dict) -> None:
    """Keep render decisions with the ASS file, including when it is reused from cache."""
    if cfg.get("external"):
        subs.events.clear()
        subs.info["RushesExternal"] = "yes"
    elif pack := cfg.get("pack"):
        subs.info["RushesFont"] = pack
        if pack == "noto-ar":
            for style in subs.styles.values():
                style.encoding = -1  # libass auto bidi. Encoding 178 leaves a final stop on the wrong side.


def header(path: Path) -> tuple[str, bool]:
    """Only our two script info fields, never a path supplied by the subtitle."""
    if not path.is_file():
        return "", False
    with path.open("rb") as f:
        info = f.read(2048).decode("utf-8", "ignore").split("[V4+ Styles]", 1)[0].splitlines()
    pack = next((line.removeprefix("RushesFont: ") for line in info if line.startswith("RushesFont: ")), "")
    return pack if pack in FAMILIES else "", "RushesExternal: yes" in info
