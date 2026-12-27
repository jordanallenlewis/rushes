"""Example thumbnails that nothing in `thumb_sets` draws: frames of real public-domain footage with words set by libass, the
program that sets captions. The reader's limits were chosen on other pictures; what is on these is written down here."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

from rushes.look.letters import FONTS

REAL = Path(__file__).parent / "fixtures" / "real"
W, H = 1280, 720
# file, second: another picture each, and no words in it
FRAMES = (("rocket-stand.webm", 0.2), ("spacewalk-600.webm", 0.3), ("engine.mp4", 0.5), ("spacewalk-1800.webm", 0.6))
LINES = (("BEFORE", "THE STORM"), ("SEVEN", "MISTAKES"), ("MY FIRST", "WINTER"), ("REPAIR", "IT YOURSELF"))
# of a set: the ASS style (colours are BGR), where the block stands, how its lines are written, and what a reader has to say
SETS = {
    "headline": {
        "font": "Inter", "size": 150, "bold": -1, "ink": "00FFFFFF", "edge": "00000000", "outline": 9, "box": 1, "align": 7, "at": (60, 50),
        "want": {"place": "top-left", "case": "upper", "behind": "stroke", "letters": "bold", "ink": (255, 255, 255)},
    },
    "label": {
        "font": "Inter", "size": 130, "bold": -1, "ink": "00FFFFFF", "edge": "001E1EC8", "outline": 14, "box": 3, "align": 3, "at": (1210, 660),
        "want": {"place": "bottom-right", "case": "as_written", "behind": "box", "letters": "bold", "ink": (255, 255, 255), "plate": (200, 30, 30)},
    },
    "poster": {
        "font": "Anton", "size": 210, "bold": 0, "ink": "0000D7FF", "edge": "00000000", "outline": 10, "box": 1, "align": 1, "at": (70, 680),
        "want": {"place": "bottom-left", "case": "upper", "behind": "stroke", "letters": "narrow", "ink": (255, 215, 0)},
    },
    "book": {  # serifs, and nothing round the letters: the picture is dimmed instead
        "font": "Instrument Serif", "size": 170, "bold": 0, "ink": "00FFFFFF", "edge": "00000000", "outline": 0, "box": 1, "align": 9, "at": (1220, 40), "dim": 0.3,
        "want": {"place": "top-right", "case": "as_written", "behind": "shade", "letters": "serif", "ink": (255, 255, 255)},
    },
}  # fmt: skip


def frame(i: int) -> np.ndarray:
    """A frame of the footage without any words."""
    name, at = FRAMES[i % len(FRAMES)]
    return _run(["-ss", str(at), "-i", str(REAL / name)], "")


def _run(source: list[str], more: str) -> np.ndarray:
    chain = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1{more}"
    cmd = ["ffmpeg", "-v", "error", *source, "-vf", chain, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    return np.frombuffer(subprocess.run(cmd, check=True, capture_output=True).stdout, np.uint8).reshape(H, W, 3)


def example(name: str, i: int, folder: Path) -> np.ndarray:
    s = SETS[name]
    lines = LINES[i % len(LINES)]
    if s["want"]["case"] == "as_written":
        lines = tuple(line.capitalize() for line in lines)
    style = f"Style: T,{s['font']},{s['size']},&H{s['ink']},&H{s['ink']},&H{s['edge']},&H{s['edge']},{s['bold']},0,0,0,100,100,0,0,{s['box']},{s['outline']},0,{s['align']},0,0,0,1"
    x, y = s["at"]
    block = r"\N".join(lines)
    text = (
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
        "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"{style}\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.00,0:00:09.00,T,,0,0,0,,{{\\pos({x},{y})}}{block}\n"
    )
    (folder / "words.ass").write_text(text, encoding="utf-8")
    file, at = FRAMES[i % len(FRAMES)]
    dim = f",colorchannelmixer=rr={s['dim']}:gg={s['dim']}:bb={s['dim']}" if "dim" in s else ""
    fonts = folder / "fonts"
    if not fonts.is_dir():  # only files libass can load by name
        fonts.mkdir()
        for f in (
            FONTS / "Anton-Regular.ttf",
            FONTS / "inter" / "Inter-700.ttf",
            FONTS / "instrument-serif" / "InstrumentSerif-Regular.ttf",
        ):
            (fonts / f.name).write_bytes(f.read_bytes())
    # run in the folder: a path in a filter needs signs of its own on every system
    chain = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,setpts=PTS-STARTPTS{dim},ass=words.ass:fontsdir=fonts"
    cmd = ["ffmpeg", "-v", "error", "-ss", str(at), "-i", str(REAL / file), "-vf", chain, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]  # fmt: skip
    out = subprocess.run(cmd, check=True, capture_output=True, cwd=folder).stdout
    return np.frombuffer(out, np.uint8).reshape(H, W, 3)


def jpeg(rgb: np.ndarray, width: int = 0, quality: int = 85) -> bytes:
    """As a person has it: a JPEG, scaled to ``width``."""
    im = Image.fromarray(rgb)
    if width:
        im = im.resize((width, round(im.height * width / im.width)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    return buf.getvalue()
