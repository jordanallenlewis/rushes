"""Made clips with captions in scripts whose letters join, hang from a line or fill a square, for `rushes.look.read` (#1049).

Each script is drawn with a font that is on this computer, whole lines at a time, so that letters join and lines run as they
do in that script. A script without a font here has no clips: `font_of` says so.
"""

from __future__ import annotations

import hashlib
import subprocess
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, features

from rushes.cache import file_lock

from . import look_set as S

SHARED = Path("/usr/share/fonts")
VERSION = 1
# per script: files to look for, a line in it, whether the script needs a program that shapes it
SCRIPTS: dict[str, tuple[tuple[str, ...], str, bool]] = {
    "arabic": (
        ("DejaVuSans.ttf", "NotoSansArabic-Regular.ttf", "NotoNaskhArabic-Regular.ttf"),
        "مشى الناس على ضفة النهر|قبل أن تأتي العاصفة|لم يحرك أحد القوارب|كان الماء أعلى من المعتاد|بقيت الأضواء حتى الصباح",
        True,
    ),
    "hebrew": (
        ("DejaVuSans.ttf", "NotoSansHebrew-Regular.ttf", "FreeSans.ttf"),
        "אנשים הלכו לאורך הנהר|לפני שהגיעה הסערה|אף אחד לא הזיז את הסירות|המים היו גבוהים מהרגיל|האורות נשארו עד הבוקר",
        True,
    ),
    "hindi": (
        ("NotoSansDevanagari-Regular.ttf", "Lohit-Devanagari.ttf", "FreeSans.ttf"),
        "लोग नदी के किनारे चले|तूफान आने से पहले|किसी ने नाव नहीं हटाई|पानी सामान्य से ऊपर था|सुबह तक रोशनी जलती रही",
        True,
    ),
    "thai": (
        ("Loma.otf", "NotoSansThai-Regular.ttf"),
        "ผู้คนเดินริมแม่น้ำ|ก่อนที่พายุจะมา|ไม่มีใครย้ายเรือ|น้ำสูงกว่าปกติ|ไฟยังเปิดอยู่จนถึงเช้า",
        True,
    ),
    "chinese": (
        ("NotoSansCJK-Regular.ttc", "wqy-zenhei.ttc", "wqy-microhei.ttc"),
        "人们沿着河岸走|在暴风雨来临之前|没有人移动那些船|水位比平时更高|灯一直亮到早晨",
        False,
    ),
    "korean": (
        ("NotoSansCJK-Regular.ttc", "NanumGothic.ttf", "wqy-zenhei.ttc"),
        "사람들이 강가를 걸었다|폭풍이 오기 전에|아무도 배를 옮기지 않았다|물이 평소보다 높았다|아침까지 불이 켜져 있었다",
        False,
    ),
}


@lru_cache(maxsize=32)
def font_of(script: str) -> tuple[Path | None, str]:
    """(a font for this script, why there is none)."""
    names, says, shaped = SCRIPTS[script]
    if shaped and not features.check("raqm"):
        return None, "Pillow here cannot shape text (no raqm)"
    for name in names:
        for file in sorted(SHARED.rglob(name)):
            f = ImageFont.truetype(str(file), 40)
            none = bytes(f.getmask("\U0010ffff"))
            if all(bytes(f.getmask(c)) != none for c in says if c not in " |"):
                return file, ""
    return None, f"no font with {script} letters on this computer"


@dataclass(frozen=True)
class Spoken:
    """One clip: a line of ``script`` every 2.4 s, or no words at all (``script`` empty)."""

    script: str
    px: int = 44  # size of the font
    ink: str = "#ffffff"
    outline: int = 3
    ground: str = "#404040"  # as in `look_set.Clip`, or "cuts": another busy drawing every 1.6 s
    y: float = 0.86
    size: tuple[int, int] = (1280, 720)
    seconds: float = 12.0
    word: bool = False  # one word at a time
    two: bool = False  # two lines at a time

    @property
    def name(self) -> str:
        return f"{self.script or 'wordless'}-{hashlib.sha256((repr(self) + str(VERSION)).encode()).hexdigest()[:10]}"


def _says(c: Spoken, t: float) -> list[str]:
    """What stands at ``t``."""
    lines = SCRIPTS[c.script][1].split("|")
    if c.word:
        words = " ".join(lines).split() if c.script != "chinese" else [x[a : a + 3] for x in lines for a in (0, 3)]
        return [words[int(t / 0.6) % len(words)]] if t % 0.6 < 0.52 else []
    if not 0.1 <= t % 2.4 < 2.2:
        return []
    k = int(t / 2.4)
    return [lines[k % 5], lines[(k + 2) % 5]] if c.two else [lines[k % 5]]


def _grounds(c: Spoken):
    clip = S.Clip("ground", "pillow", S.FONTS_TUNE[0], ground=c.ground, size=c.size, seconds=c.seconds, seed=c.px)
    if c.ground != "cuts":
        yield from S.grounds(clip)
        return
    for k in range(round(c.seconds / 1.6) + 1):
        yield from S.grounds(replace(clip, ground="busy", seconds=1.6, seed=100 * c.px + k))


def frames(c: Spoken):
    w, h = c.size
    font = ImageFont.truetype(str(font_of(c.script)[0]), c.px) if c.script else None
    layers: dict[tuple[str, ...], Image.Image] = {}
    for n, pic in enumerate(_grounds(c)):
        says = tuple(_says(c, n / S.FPS)) if font else ()
        if not says:
            yield pic
            continue
        if says not in layers:
            layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            for k, line in enumerate(reversed(says)):
                ImageDraw.Draw(layer).text(
                    (w / 2, c.y * h - 1.5 * k * c.px), line, font=font, fill=c.ink, anchor="ms",
                    stroke_width=c.outline, stroke_fill=(10, 10, 10, 255),
                )  # fmt: skip
            layers[says] = layer
        frame = Image.fromarray(np.ascontiguousarray(pic))
        frame.paste(layers[says], (0, 0), layers[says])
        yield np.asarray(frame)


def make(c: Spoken) -> Path:
    out = S.folder() / f"{c.name}.mp4"
    with file_lock(out.with_suffix(".lock")):
        if not out.is_file():
            _encode(c, out)
    return out


def _encode(c: Spoken, out: Path) -> None:
    part = out.with_suffix(".part.mp4")
    w, h = c.size
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(S.FPS), "-i", "-"]
    cmd += ["-vf", "scale=out_color_matrix=bt709", "-colorspace", "bt709", "-c:v", "libx264", "-preset", "veryfast"]
    p = subprocess.Popen([*cmd, "-crf", "20", "-pix_fmt", "yuv420p", str(part)], stdin=subprocess.PIPE)
    assert p.stdin
    for pic in frames(c):
        p.stdin.write(np.ascontiguousarray(pic).tobytes())
    p.stdin.close()
    if p.wait():
        raise RuntimeError(f"{c.name}: ffmpeg could not make it")
    part.replace(out)
