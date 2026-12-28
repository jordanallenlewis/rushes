"""Inter faces shared by libass, Pillow, Cinetic and the HTML templates."""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

INTER_DIR = Path(__file__).resolve().parent / "data" / "fonts" / "inter"
REGULAR = INTER_DIR / "Inter-400.ttf"
MEDIUM = INTER_DIR / "Inter-500.ttf"  # card titles: Cinetic takes regular or medium text faces only
BOLD = INTER_DIR / "Inter-700.ttf"

# The other faces that come with Rushes, by family: a profile names one of them without a font folder of its own.
_FONTS = INTER_DIR.parent
BUNDLED = {
    "instrument serif": _FONTS / "instrument-serif" / "InstrumentSerif-Regular.ttf",
    "anton": _FONTS / "Anton-Regular.ttf",
    "abril fatface": _FONTS / "AbrilFatface-Regular.ttf",
}


@lru_cache(maxsize=128)
def cell(path: Path) -> float:
    """The height of a font's cell per em, as libass counts it: a caption of ``Fontsize`` 100 has letters 100 / cell px an em.

    libass reads the font's Windows ascent and descent, Pillow another table; for a few faces (Anton) they differ by 15 %.
    Test: tests/test_look_propose.py::test_the_size_that_is_set_is_the_size_that_is_drawn"""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
            start = struct.unpack(">I", head[12:16])[0] if head[:4] == b"ttcf" else 0  # the first font of a collection
            f.seek(start)
            count = struct.unpack(">4xH6x", f.read(12))[0]
            rows = [struct.unpack(">4s4xI4x", f.read(16)) for _ in range(count)]
            at = {tag: offset for tag, offset in rows}
            f.seek(at[b"head"] + 18)
            em = struct.unpack(">H", f.read(2))[0]
            f.seek(at[b"OS/2"] + 74)
            up, down = struct.unpack(">HH", f.read(4))
        if em and up + down:
            return (up + down) / em
    except (KeyError, struct.error):
        pass
    return max(1, sum(ImageFont.truetype(str(path), 1000).getmetrics())) / 1000


@lru_cache(maxsize=128)
def _probe(path: Path) -> ImageFont.FreeTypeFont:
    """OSError for a font that is no use for text of any size: Apple Color Emoji holds pictures of 32, 40 and some other
    sizes, and opens at no other one."""
    return ImageFont.truetype(str(path), 33)


@lru_cache(maxsize=4096)
def supports(path: Path, char: str) -> bool:
    """Pillow exposes no cmap. Compare the raster with the font's missing-character glyph."""
    if path in (REGULAR, MEDIUM, BOLD) and " " <= char <= "~":
        return True
    font = _probe(path)
    return bytes(font.getmask(char)) != bytes(font.getmask("\U0010ffff"))


# The fonts libass turns to on Windows for a character Inter lacks, plain and bold (it names them with ``-v verbose``):
# a caption is drawn with these, so it is measured with them too. Their file names do not say "bold".
WINDOWS_FALLBACK = (
    ("arial.ttf", "arialbd.ttf"),  # Armenian, Arabic, Hebrew
    ("seguisb.ttf", "seguisb.ttf"),  # Georgian
    ("YuGothB.ttc", "YuGothB.ttc"),  # Japanese, and the Chinese characters it has
    ("msyh.ttc", "msyhbd.ttc"),  # Chinese
    ("malgun.ttf", "malgunbd.ttf"),  # Korean
    ("Nirmala.ttc", "Nirmala.ttc"),  # Hindi and other Indic scripts
    ("Nirmala.ttf", "NirmalaB.ttf"),
    ("LeelawUI.ttf", "LeelaUIb.ttf"),  # Thai
)


@lru_cache(maxsize=128)
def _candidates(char: str, bold: bool) -> tuple[Path, ...]:
    # Reuse the provider's ordered list across words. Check coverage of the entire run below.
    files = []
    if shutil.which("fc-match"):
        pattern = f"Inter:{'bold' if bold else 'regular'}:charset={ord(char):x}"
        try:
            result = subprocess.run(
                ["fc-match", "-s", "-f", "%{file}\\n", pattern],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                encoding="utf-8",
                errors="replace",
            )
        except (OSError, subprocess.SubprocessError):
            pass
        else:
            files.extend(map(Path, result.stdout.splitlines()))
    # DirectWrite and CoreText do not require fontconfig.
    if sys.platform == "win32":
        roots = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"]
        files.extend(roots[0] / pair[bold] for pair in WINDOWS_FALLBACK if (roots[0] / pair[bold]).is_file())
    elif sys.platform == "darwin":
        roots = [Path("/System/Library/Fonts"), Path("/Library/Fonts")]
    else:
        roots = []
    for root in roots:
        files.extend(sorted(root.rglob("*"), key=lambda p: (("bold" in p.stem.lower()) != bold, p)))
    return tuple(files)


@lru_cache(maxsize=256)
def covering_font(path: Path, text: str) -> Path:
    """One file for the whole line, including any Latin text in it, for shapers that take a single face.
    When no font has every character (an emoji in a title), the one that misses the fewest: a card never stops a run."""
    chars = "".join(sorted(set(text)))
    missing = next((c for c in chars if not supports(path, c)), None)
    if missing is None:
        return path
    best, fewest = path, sum(not supports(path, c) for c in chars)
    for candidate in _candidates(missing, path == BOLD):
        if candidate.suffix.lower() not in {".ttf", ".ttc", ".otf"}:
            continue
        try:
            lacks = sum(not supports(candidate, c) for c in chars)
        except OSError:
            continue
        if lacks == 0:
            return candidate
        if lacks < fewest:
            best, fewest = candidate, lacks
    return best
