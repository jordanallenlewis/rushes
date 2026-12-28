"""A set of made videos with known words, for one question: when the reader says it is sure, is it right? (#1049)

Two programs draw the words: Pillow, and libass through ffmpeg. The grounds are flat colours, soft and busy drawings and real
public-domain footage (`tests/fixtures/real`); some copies are soft. ``TUNE`` is what the reader was made with, ``HELD``,
``THIRD`` and ``FOURTH`` found the mistakes it then still made. ``FRESH`` only judges it; so do ``held-scenes`` and
``fresh-sounds``.

    uv run python -m tests.look_set            # all of them, as tables: how often right, how often sure, how often right when sure
    uv run python -m tests.look_set strangers  # the scores of clips that have nothing to do with each other
    uv run python -m tests.look_set held -v    # one half, with every reading that is wrong and said to be sure
"""

from __future__ import annotations

import hashlib
import itertools
import multiprocessing
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from rushes.cache import file_lock

REPO = Path(__file__).parents[1]
OURS = REPO / "src/rushes/data/fonts"
SYSTEM = Path("/usr/share/fonts/truetype")
REAL = REPO / "tests/fixtures/real"
FPS = 25
VERSION = 8
SURE = 0.7


@dataclass(frozen=True)
class Font:
    file: Path
    family: str
    heavy: bool = False  # which weight of the family: what libass is asked for
    serif: bool = False
    bold: bool = False
    narrow: bool = False


FONTS_TUNE = [
    Font(OURS / "inter/Inter-400.ttf", "Inter"),
    Font(OURS / "inter/Inter-700.ttf", "Inter", heavy=True, bold=True),
    Font(OURS / "instrument-serif/InstrumentSerif-Regular.ttf", "Instrument Serif", serif=True),
    Font(OURS / "Anton-Regular.ttf", "Anton", bold=True, narrow=True),
    Font(SYSTEM / "dejavu/DejaVuSans-Bold.ttf", "DejaVu Sans", heavy=True, bold=True),
    Font(SYSTEM / "dejavu/DejaVuSerif.ttf", "DejaVu Serif", serif=True),
]
FONTS_HELD = [
    Font(SYSTEM / "liberation/LiberationSans-Regular.ttf", "Liberation Sans"),
    Font(SYSTEM / "liberation/LiberationSans-Bold.ttf", "Liberation Sans", heavy=True, bold=True),
    Font(SYSTEM / "liberation/LiberationSerif-Regular.ttf", "Liberation Serif", serif=True),
    Font(SYSTEM / "crosextra/Carlito-Bold.ttf", "Carlito", heavy=True, bold=True),
    Font(SYSTEM / "crosextra/Caladea-Bold.ttf", "Caladea", heavy=True, serif=True, bold=True),
    Font(SYSTEM / "freefont/FreeSansBold.ttf", "FreeSans", heavy=True, bold=True),
    Font(SYSTEM / "freefont/FreeSerif.ttf", "FreeSerif", serif=True),
]
SAYS_TUNE = (
    "the river was higher than usual|and nobody had moved the boats|before the storm came down|across the northern valley|"
    "some houses kept their lights|until the morning after that|people walked along the bank|looking for what was left"
).split("|")
SAYS_HELD = (
    "We tried it on 3 old phones|and only one of them failed.|That was not the plan, was it?|Here is what we changed next|"
    "a quiet fix nobody asked for|which took about two weeks|You can do the same at home|with a screwdriver and tape"
).split("|")


@dataclass(frozen=True)
class Clip:
    name: str
    maker: str  # pillow or libass
    font: Font
    says: int = 0  # which texts
    cap: float = 0.05  # height of a capital, share of the picture's height
    ink: str = "#ffffff"
    accent: str = ""
    upper: bool = False
    y: float = 0.86
    outline: float = 0.0  # share of a capital
    box: float = 0.0
    entrance: str = "none"
    size: tuple[int, int] = (1280, 720)
    ground: str = "#808080"  # a colour, soft, busy, or a file of the real footage
    seed: int = 0
    soft: float = 1.0  # a soft copy: shrunk to this share and packed hard, and by pillow enlarged again
    seconds: float = 9.6
    style: str = (
        ""  # left (flush left), two (two lines), word (one at a time), build (word by word), shadow, plate (a box in colour)
    )
    plate: str = ""
    large: Font | None = None  # large type: the font of the longest word, twice as high; blocks left and right by turns


def rgb(h: str) -> tuple[int, int, int]:
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


# ------------------------------------------------------------------------------------------------ what lies behind the words
@lru_cache(maxsize=4)
def _real(name: str, w: int, h: int) -> np.ndarray:
    vf = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=area,crop={w}:{h},fps={FPS},format=rgb24"
    cmd = ["ffmpeg", "-v", "error", "-i", str(REAL / name), "-t", "1.2", "-an", "-vf", vf, "-f", "rawvideo", "-"]
    got = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(got, np.uint8).reshape(-1, h, w, 3)


def _drawn(c: Clip, w: int, h: int) -> np.ndarray:
    """One still, wider than the frame: soft shapes, or a crowd of small hard ones."""
    import cv2

    g = np.random.default_rng(c.seed)
    low = 30 + 110 * (c.seed % 2)
    pic = cv2.resize(g.integers(low, low + 80, (6, 9, 3)).astype(np.uint8), (w, h), interpolation=cv2.INTER_CUBIC)
    if c.ground == "busy":
        for _ in range(900):
            x, y, r = int(g.integers(0, w)), int(g.integers(0, h)), int(g.integers(3, h // 22))
            shade = tuple(int(v) for v in g.integers(20, 235, 3))
            if g.random() < 0.5:
                cv2.rectangle(pic, (x, y), (x + r, y + int(g.integers(3, h // 12))), shade, -1)
            else:
                cv2.line(pic, (x, y), (x + 3 * r - h // 12, y + 2 * r), shade, int(g.integers(1, 6)), cv2.LINE_AA)
        pic = cv2.GaussianBlur(pic, (0, 0), 1.2)
    return pic


def grounds(c: Clip):
    """The frames without words."""
    w, h = c.size
    n = round(c.seconds * FPS)
    if c.ground.startswith("#"):
        one = np.full((h, w, 3), rgb(c.ground), np.uint8)
        yield from (one for _ in range(n))
    elif c.ground in ("soft", "busy"):
        big = _drawn(c, w + 80, h + 80)
        for f in range(n):
            dx, dy = int(40 + 38 * np.sin(f / FPS * 0.9)), int(40 + 30 * np.cos(f / FPS * 0.7))
            yield big[dy : dy + h, dx : dx + w]
    else:
        real = _real(c.ground, w, h)
        for f in range(n):  # there and back again, so that it never jumps
            k = f % (2 * len(real) - 2)
            yield real[k if k < len(real) else 2 * len(real) - 2 - k]


# ------------------------------------------------------------------------------------------------ the words
@lru_cache(maxsize=256)
def _px(file: Path, cap: float) -> int:
    f = ImageFont.truetype(str(file), 1000)
    top, bottom = f.getbbox("H", anchor="ls")[1], f.getbbox("H", anchor="ls")[3]
    return max(6, round(cap * 1000 / (bottom - top)))


@lru_cache(maxsize=64)
def _cell(file: Path) -> tuple[float, float]:
    """How far a font reaches over and under its baseline, per em, in the table libass reads (Pillow reads another)."""
    b = file.read_bytes()
    tables = {
        b[k : k + 4]: struct.unpack(">I", b[k + 8 : k + 12])[0] for k in range(12, 12 + 16 * struct.unpack(">H", b[4:6])[0], 16)
    }
    em = struct.unpack(">H", b[tables[b"head"] + 18 : tables[b"head"] + 20])[0]
    up, down = struct.unpack(">HH", b[tables[b"OS/2"] + 74 : tables[b"OS/2"] + 78])
    return up / em, down / em


def phrases(c: Clip) -> list[tuple[float, float, list[str]]]:
    """(from, to, words) of each caption, as wide as fits the picture."""
    said = (SAYS_TUNE, SAYS_HELD, SAYS_FRESH)[c.says][:]
    random.Random(c.seed).shuffle(said)
    f = ImageFont.truetype(str(c.font.file), _px(c.font.file, c.cap * c.size[1]))
    out = []
    for k in range(int(c.seconds / 2.4)):
        words = (said[k % len(said)].upper() if c.upper else said[k % len(said)]).split()
        while f.getlength(" ".join(words)) > 0.88 * c.size[0]:
            words.pop()
        a, b = 2.4 * k + 0.12, 2.4 * k + 2.24
        if c.style == "word":
            each = (b - a) / len(words)
            out += [(a + q * each, a + (q + 1) * each - 0.02, [t]) for q, t in enumerate(words)]
        elif c.style == "two":  # two full lines
            more = (said[(k + 3) % len(said)].upper() if c.upper else said[(k + 3) % len(said)]).split()
            while f.getlength(" ".join(more)) > 0.88 * c.size[0]:
                more.pop()
            out.append((a, b, [*words, "\n", *more]))
        else:
            out.append((a, b, words))
    return out


def lines(c: Clip, words: list[str], font: ImageFont.FreeTypeFont) -> list[tuple[list[str], float, float]]:
    """(words, left edge, baseline) of each line."""
    w, h = c.size
    k = words.index("\n") if "\n" in words else len(words)
    rows = [x for x in (words[:k], words[k + 1 :]) if x]
    step = 1.9 * c.cap * h
    at = [0.07 * w if c.style == "left" else (w - font.getlength(" ".join(x))) / 2 for x in rows]
    return [(x, at[q], c.y * h - step * (len(rows) - 1 - q)) for q, x in enumerate(rows)]


def block(c: Clip, k: int, words: list[str]) -> list[tuple[str, Font, float, str, float, float]]:
    """A block of large type: (text, font, capital's height in px, colour, middle, baseline) of each line."""
    w, h = c.size
    assert c.large
    big = max(range(len(words)), key=lambda j: len(words[j]))
    cap, cx, y = c.cap * h, w * (0.3 if k % 2 else 0.68), h * (0.22 + 0.1 * (k % 4))
    out = []
    for ln in (words[:big], [words[big]], words[big + 1 :]):
        if ln:
            is_big = ln == [words[big]]
            y += (2.0 if is_big else 1.0) * cap * 1.05
            out.append(
                (
                    " ".join(ln),
                    c.large if is_big else c.font,
                    cap * (2.0 if is_big else 1.0),
                    c.accent if is_big and c.accent else c.ink,
                    cx,
                    y,
                )
            )
            y += 0.6 * cap
    return out


def _spoken(p: tuple[float, float, list[str]], t: float) -> int:
    n = sum(x != "\n" for x in p[2])
    return min(n - 1, int((t - p[0]) / (0.8 * (p[1] - p[0]) / n)))


def _pillow(c: Clip):
    """The frames with words drawn by Pillow."""
    w, h = c.size
    px = _px(c.font.file, c.cap * h)
    font, cap = ImageFont.truetype(str(c.font.file), px), c.cap * h
    all_ = phrases(c)

    # Phrase and highlight only advance. Keep one full-sized layer, even for long clips.
    @lru_cache(maxsize=1)
    def layer(k: int, said: int) -> np.ndarray:
        words = all_[k][2]
        if c.large:
            im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            for t, f, tall, colour, cx, y in block(c, k, words):
                of = ImageFont.truetype(str(f.file), _px(f.file, tall))
                ImageDraw.Draw(im).text((cx, y), t, font=of, fill=(*rgb(colour), 255), anchor="ms")
            return np.asarray(im)
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        q = 0
        for row, left, base in lines(c, words, font):
            if c.style == "shadow":  # soft, a little lower and to the right
                dark = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                ImageDraw.Draw(dark).text(
                    (left + 0.1 * cap, base + 0.1 * cap), " ".join(row), font=font, fill=(0, 0, 0, 200), anchor="ls"
                )
                im.alpha_composite(dark.filter(ImageFilter.GaussianBlur(0.06 * cap)))
            d = ImageDraw.Draw(im)
            if c.box:
                wide = font.getlength(" ".join(row))
                around = (left - 0.6 * cap, base - 1.7 * cap, left + wide + 0.6 * cap, base + 0.7 * cap)
                d.rectangle(around, fill=(*rgb(c.plate or "#000000"), round(255 * c.box)))
            x = left
            for t in row:
                colour = c.accent if c.accent and q == said else c.ink
                edge = {"stroke_width": round(c.outline * cap), "stroke_fill": (10, 10, 10, 255)} if c.outline else {}
                if c.style != "build" or q <= said:
                    d.text((x, base), t, font=font, fill=(*rgb(colour), 255), anchor="ls", **edge)
                x += font.getlength(t + " ")
                q += 1
        return np.asarray(im)

    for f, pic in enumerate(grounds(c)):
        t = f / FPS
        k = next((k for k, p in enumerate(all_) if p[0] <= t < p[1]), None)
        if k is None:
            yield pic
            continue
        said = _spoken(all_[k], t) if (c.accent and not c.large) or c.style == "build" else 0
        lay, u = layer(k, said), 1.0 if c.entrance == "none" else min(1.0, (t - all_[k][0] + 1 / FPS) / 0.28)
        if u < 1 and c.entrance == "rise":
            lay = np.roll(lay, round(0.9 * cap * (1 - u)), axis=0)
        if u < 1 and c.entrance == "pop":
            s, cx, cy = 0.6 + 0.4 * u, w / 2, c.y * h
            back = (1 / s, 0, cx - cx / s, 0, 1 / s, cy - cy / s)
            lay = np.asarray(Image.fromarray(lay).transform((w, h), Image.Transform.AFFINE, back, Image.Resampling.BILINEAR))
            u = 1.0
        a0, a1 = (0, h) if c.large else (max(0, int(c.y * h - 6 * cap)), min(h, int(c.y * h + 3 * cap)))
        out = pic.copy()
        # Only blend the rows containing ink, inside the original clipping window.
        visible = np.flatnonzero(lay[a0:a1, :, 3].any(axis=1))
        if not visible.size:
            yield out
            continue
        a0, a1 = a0 + visible[0], a0 + visible[-1] + 1
        alpha = lay[a0:a1, :, 3:].astype(np.float32) / 255 * u
        out[a0:a1] = (out[a0:a1] * (1 - alpha) + lay[a0:a1, :, :3] * alpha + 0.5).astype(np.uint8)
        yield out


def _ass(c: Clip) -> str:
    """The words as a subtitle file, for libass."""
    w, h = c.size
    cap = c.cap * h
    # libass counts a font's whole cell where Pillow counts its em
    up, down = _cell(c.font.file)
    size = _px(c.font.file, cap) * (up + down)

    def col(x: str, a: float = 1.0) -> str:
        r, g, b = rgb(x)
        return f"&H{round(255 * (1 - a)):02X}{b:02X}{g:02X}{r:02X}"

    def at(t: float) -> str:
        return f"0:00:{t:05.2f}"

    below = down / (up + down) * size  # from the baseline to the bottom of the cell
    edge = (3, 0.45 * cap, c.plate or "#000000", c.box) if c.box else (1, c.outline * cap, "#0a0a0a", 1.0)
    drop, where = 0.12 * cap if c.style == "shadow" else 0.0, 1 if c.style == "left" else 2
    style = f"Style: D,{c.font.family},{size:.2f},{col(c.ink)},{col(c.ink)},{col(edge[2], edge[3])},{col('#000000', 0.8 if drop else 0)},{-1 if c.font.heavy else 0},0,0,0,100,100,0,0,{edge[0]},{edge[1]:.2f},{drop:.2f},{where},0,0,0,1"  # fmt: skip
    x, y = 0.07 * w if c.style == "left" else w / 2, c.y * h + below
    way = {
        "none": rf"\pos({x},{y:.1f})", "fade": rf"\pos({x},{y:.1f})\fad(280,0)", "rise": rf"\move({x},{y + 0.9 * cap:.1f},{x},{y:.1f},0,280)\fad(280,0)",
        "pop": rf"\pos({x},{y:.1f})\fscx60\fscy60\t(0,280,\fscx100\fscy100)",
    }[c.entrance]  # fmt: skip
    rows = []
    for k, (a, b, words) in enumerate(phrases(c)):
        if c.large:
            for t, f, tall, colour, cx, base in block(c, k, words):
                over, under = _cell(f.file)
                cell = _px(f.file, tall) * (over + under)
                how = rf"\pos({cx:.1f},{base + under / (over + under) * cell:.1f})" + (
                    r"\fad(280,0)" if c.entrance == "fade" else ""
                )
                look = rf"\fn{f.family}\b{int(f.heavy)}\fs{cell:.2f}\1c{col(colour)[:2] + col(colour)[4:]}&"
                rows.append(f"Dialogue: 0,{at(a)},{at(b)},D,,0,0,0,,{{{how}{look}}}{t}")
            continue
        if not c.accent and c.style != "build":
            text = " ".join(words).replace(" \n ", r"\N")
            rows.append(f"Dialogue: 0,{at(a)},{at(b)},D,,0,0,0,,{{{way}}}{text}")
            continue
        only = [t for t in words if t != "\n"]
        each = 0.8 * (b - a) / len(only)
        for n in range(len(only)):
            q, r = 0, ""
            for t in words:
                if t == "\n":
                    r = r.rstrip() + r"\N"
                    continue
                tint = col(c.accent if c.accent and q == n else c.ink)
                gone = "FF" if c.style == "build" and q > n else "00"
                r += f"{{\\1c{tint[:2] + tint[4:]}&\\alpha&H{gone}&}}{t} "
                q += 1
            how = way if n == 0 or c.entrance == "none" else rf"\pos({x},{y:.1f})"
            end = b if n == len(only) - 1 else a + (n + 1) * each
            rows.append(f"Dialogue: 0,{at(a + n * each)},{at(end)},D,,0,0,0,,{{{how}}}{r.strip()}")
    head = f"[Script Info]\nScriptType: v4.00+\nPlayResX: {w}\nPlayResY: {h}\nScaledBorderAndShadow: yes\nWrapStyle: 2\n\n[V4+ Styles]\n"
    fields = "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
    events = "\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    return head + fields + style + events + "\n".join(rows) + "\n"


def make(c: Clip, folder: Path) -> Path:
    """The clip as a file; made once per folder."""
    said = repr(sorted((k, str(v)) for k, v in asdict(c).items())) + str(VERSION)
    out = folder / f"{c.name}-{hashlib.sha256(said.encode()).hexdigest()[:10]}.mp4"
    with file_lock(out.with_suffix(".lock")):
        if not out.is_file():
            _encode(c, out)
    return out


def _encode(c: Clip, out: Path) -> None:
    folder = out.parent
    w, h = c.size
    vf, sub = [], out.with_suffix(".ass")
    if c.maker == "libass":
        sub.write_text(_ass(c), encoding="utf-8")
        from rushes.render.compose import ass_filter

        fonts = folder / "fonts"  # libass takes one folder: it holds every font of the set
        fonts.mkdir(exist_ok=True)
        for f in (c.font, c.large):
            if f and not (there := fonts / f.file.name).exists():
                part = there.with_suffix(f".{os.getpid()}")
                shutil.copy(f.file, part)
                part.replace(there)
        vf.append(ass_filter(sub, str(fonts)))
    if c.soft < 1:
        vf += [f"scale={round(w * c.soft / 2) * 2}:{round(h * c.soft / 2) * 2}"]
        if c.maker == "pillow":  # a blurry copy; the other stays a small one
            vf += [f"scale={w}:{h}:flags=bilinear"]
    vf += ["scale=out_color_matrix=bt709"]
    part = out.with_suffix(f".{os.getpid()}.part.mp4")
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-"]
    cmd += ["-vf", ",".join(vf), "-colorspace", "bt709", "-c:v", "libx264", "-preset", "veryfast", "-threads", "2"]
    cmd += ["-crf", "32" if c.soft < 1 else "20", "-pix_fmt", "yuv420p", str(part)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert p.stdin
    for pic in _pillow(c) if c.maker == "pillow" else grounds(c):
        p.stdin.write(np.ascontiguousarray(pic).tobytes())
    p.stdin.close()
    if p.wait():
        raise RuntimeError(f"{c.name}: ffmpeg could not make it")
    part.replace(out)
    sub.unlink(missing_ok=True)


# ------------------------------------------------------------------------------------------------ the two halves
WIDE, UPRIGHT = (1280, 720), (720, 1280)


def _here(fonts: list[Font]) -> list[Font]:
    """Those this computer has. Where it has none of them (Windows, macOS), the ones that come with Rushes."""
    return [f for f in fonts if f.file.is_file()] or [f for f in FONTS_TUNE if f.file.is_file()]


def _half(name: str, seed: int, fonts: list[Font], inks: list[str], accents: list[str], flats: list[str], real: list[str], says: int) -> list[Clip]:  # fmt: skip
    """24 clips by each program: every ground, then colours, edges, sizes and entrances dealt out by a fixed shuffle."""
    g, out = random.Random(seed), []
    places = [*flats, "soft", "soft", "busy", "busy", *real]
    for maker in ("pillow", "libass"):
        there = _here(fonts)
        for k in range(24):
            font, size = there[k % len(there)], UPRIGHT if k % 3 == 2 else WIDE
            edge = ("outline", "bare", "box", "outline")[k % 4]
            cap = g.choice((0.034, 0.042, 0.05, 0.062)) * (0.62 if size == UPRIGHT else 1.0)
            ground = places[(k * 5 + (3 if maker == "libass" else 0)) % len(places)]
            ink = g.choice(inks)
            # words nobody could read are no test: without an edge, ink and ground are far apart
            if edge == "bare" and ground.startswith("#") and _far(ink, ground) < 110:
                edge = "outline"
            while _near(accent := g.choice(accents), ink):
                pass
            if edge != "box" and not ground.startswith("#"):
                edge = "outline" if edge == "bare" and ground != "soft" else edge
            dark = sum(rgb(ink)) < 300
            out.append(Clip(
                name=f"{name}-{maker}-{k:02d}", maker=maker, font=font, says=says, cap=cap, ink=ink if not (dark and edge != "bare") else "#ffffff",
                accent=accent if k % 2 else "", upper=k % 5 == 1, y=g.choice((0.14, 0.5, 0.7, 0.86, 0.9)),
                outline=g.choice((0.08, 0.12)) if edge == "outline" else 0.0, box=g.choice((0.6, 0.8, 1.0)) if edge == "box" else 0.0,
                entrance=("none", "none", "fade", "pop", "rise")[g.randrange(5)], size=size, ground=ground, seed=seed * 100 + k,
                soft=1.0 if k % 6 != 4 else (0.5, 0.33)[k // 6 % 2],
            ))  # fmt: skip
    return out


def _near(a: str, b: str) -> bool:
    """Two colours a viewer could take for one: no test for a second colour."""
    from rushes.look.read import apart

    return apart(rgb(a), rgb(b)) < 40


def _far(a: str, b: str) -> float:
    return abs(sum(w * (x - y) for w, x, y in zip((0.299, 0.587, 0.114), rgb(a), rgb(b))))


TUNE = _half(
    "tune", 1, FONTS_TUNE, ["#ffffff", "#ffffff", "#fff3d6", "#ffe14a", "#101010"], ["#ffd400", "#39ff14", "#ff5a5a", "#7ce0ff"],
    ["#101418", "#3c4650", "#808080", "#a0a0a0", "#c8c8c8", "#6a8caf", "#efe9dc"], ["rocket-stand.webm", "spacewalk-600.webm", "engine.mp4"], 0,
)  # fmt: skip
HELD = _half(
    "held", 2, FONTS_HELD, ["#ffffff", "#ffffff", "#f2f2f2", "#a8ff9e", "#1a2340"], ["#ff9a1f", "#00e5a8", "#ff4fd8", "#ffee00"],
    ["#20242c", "#5b5b5b", "#707070", "#969696", "#b4b0a8", "#cfa27a", "#88b088", "#f4f4f4"], ["rocket-frost.webm", "spacewalk-1800.webm", "spacewalk-1200.webm", "weld-90.webm"], 1,
)  # fmt: skip


def _large(name: str, seed: int, fonts: list[Font], bigs: list[Font], says: int) -> list[Clip]:
    g, out = random.Random(seed), []
    there, big = _here(fonts), _here(bigs)
    looks = [
        ("#ffffff", "#ffb020", "#15181f"),
        ("#181818", "#c02a1c", "#ece6d8"),
        ("#f3e6c8", "", "#22301f"),
        ("#ffffff", "#7ce0ff", "soft-dark"),
    ]
    for maker in ("pillow", "libass"):
        for k in range(6):
            ink, accent, ground = looks[(k + (maker == "libass")) % 4]
            out.append(Clip(
                name=f"{name}-large-{maker}-{k}", maker=maker, font=there[k % len(there)], large=big[k % len(big)], says=says, cap=g.choice((0.045, 0.055)), ink=ink,
                accent=accent, ground="soft" if ground == "soft-dark" else ground, entrance=("none", "fade")[k % 2], seed=2 * (seed * 50 + k),
            ))  # fmt: skip
    return out


STYLES = ("left", "two", "word", "build", "shadow", "plate")


def _styles(
    name: str, seed: int, fonts: list[Font], inks: list[str], accents: list[str], places: list[str], says: int
) -> list[Clip]:
    """Other ways to set a caption, each by both programs on two grounds."""
    g, out = random.Random(seed), []
    there = _here(fonts)
    for maker in ("pillow", "libass"):
        for k, style in enumerate(STYLES * 2):
            plate = (
                ("#ffe14a", "#ffffff", "#d8263c", "#2456d6")[(k // 6 + 2 * (maker == "libass") + seed) % 4]
                if style == "plate"
                else ""
            )
            ink = ("#101010" if plate in ("#ffe14a", "#ffffff") else "#ffffff") if plate else g.choice(inks)
            out.append(Clip(
                name=f"{name}-{style}-{maker}-{k // 6}", maker=maker, font=there[(k + k // 6 + (maker == "libass")) % len(there)], says=says, cap=g.choice((0.045, 0.052)),
                ink=ink, accent=g.choice(accents) if style in ("left", "two") and k >= 6 else "", y=g.choice((0.7, 0.82, 0.88)), style=style, plate=plate,
                box=1.0 if plate else 0.0, outline=0.0 if style in ("shadow", "plate") else 0.1, ground=places[(k + 5 * (maker == "libass")) % len(places)], seed=seed * 300 + k,
            ))  # fmt: skip
    return out


FONTS_THIRD = [
    Font(SYSTEM / "dejavu/DejaVuSans.ttf", "DejaVu Sans"),
    Font(SYSTEM / "dejavu/DejaVuSerif-Bold.ttf", "DejaVu Serif", heavy=True, serif=True, bold=True),
    Font(SYSTEM / "liberation/LiberationSerif-Bold.ttf", "Liberation Serif", heavy=True, serif=True, bold=True),
    Font(SYSTEM / "crosextra/Carlito-Regular.ttf", "Carlito"),
    Font(SYSTEM / "crosextra/Caladea-Regular.ttf", "Caladea", serif=True),
    Font(OURS / "inter/Inter-700.ttf", "Inter", heavy=True, bold=True),
    Font(OURS / "Anton-Regular.ttf", "Anton", bold=True, narrow=True),
]
TUNE += _styles(
    "tune",
    1,
    FONTS_TUNE,
    ["#ffffff", "#fff3d6"],
    ["#ffd400", "#39ff14"],
    ["#506070", "soft", "#a0a0a0", "rocket-stand.webm", "#2c3a30"],
    0,
)
TUNE += _large("tune", 1, FONTS_TUNE[:3], [FONTS_TUNE[3], FONTS_TUNE[2], FONTS_TUNE[4]], 0)
THIRD = _half(
    "third", 3, FONTS_THIRD, ["#ffffff", "#ffffff", "#fdf6e3", "#ffd9ec", "#222222"], ["#ff7a00", "#00d1ff", "#b6ff00", "#ff3b6b"],
    ["#0d0d0d", "#2f3e2f", "#4d4d6b", "#7a7a7a", "#8f8f8f", "#adadad", "#d9c7a8", "#dfe9f2"], ["engine.mp4", "rocket-stand.webm", "weld-90.webm", "spacewalk-120.webm"], 1,
) + _large("third", 3, FONTS_THIRD[:5], [FONTS_THIRD[6], FONTS_THIRD[1], FONTS_THIRD[5]], 1)  # fmt: skip
FONTS_FOURTH = [
    Font(SYSTEM / "freefont/FreeSans.ttf", "FreeSans"),
    Font(OURS / "Anton-Regular.ttf", "Anton", bold=True, narrow=True),
    Font(SYSTEM / "freefont/FreeSerifBold.ttf", "FreeSerif", heavy=True, serif=True, bold=True),
    Font(SYSTEM / "liberation/LiberationSans-Bold.ttf", "Liberation Sans", heavy=True, bold=True),
    Font(OURS / "instrument-serif/InstrumentSerif-Regular.ttf", "Instrument Serif", serif=True),
    Font(SYSTEM / "dejavu/DejaVuSans-Bold.ttf", "DejaVu Sans", heavy=True, bold=True),
    Font(SYSTEM / "liberation/LiberationSerif-Regular.ttf", "Liberation Serif", serif=True),
]
FOURTH = _half(
    "fourth", 4, FONTS_FOURTH, ["#ffffff", "#ffffff", "#f7fbff", "#c9f7ff", "#2b1d14"], ["#ffc400", "#ff5fa2", "#4dff88", "#ff6a3d"],
    ["#1b1b2b", "#403a34", "#5c6f5c", "#767676", "#8a7f9a", "#a4a4a4", "#c4d0c0", "#f0e4e4"], ["spacewalk-1800.webm", "engine.mp4", "rocket-frost.webm", "spacewalk-600.webm"], 1,
) + _large("fourth", 4, FONTS_FOURTH[:5], [FONTS_FOURTH[1], FONTS_FOURTH[4], FONTS_FOURTH[5]], 1)  # fmt: skip


FONTS_FRESH = [
    Font(SYSTEM / "jetbrains-mono/JetBrainsMono-Regular.ttf", "JetBrains Mono"),
    Font(SYSTEM / "dejavu/DejaVuSansMono-Bold.ttf", "DejaVu Sans Mono", heavy=True, bold=True),
    Font(SYSTEM / "crosextra/Carlito-Bold.ttf", "Carlito", heavy=True, bold=True),
    Font(SYSTEM / "crosextra/Caladea-Bold.ttf", "Caladea", heavy=True, serif=True, bold=True),
    Font(OURS / "Anton-Regular.ttf", "Anton", bold=True, narrow=True),
    Font(SYSTEM / "dejavu/DejaVuSans.ttf", "DejaVu Sans"),
    Font(OURS / "instrument-serif/InstrumentSerif-Regular.ttf", "Instrument Serif", serif=True),
]
SAYS_FRESH = (
    "My bike has a flat tyre|and the pump is at work|You can patch it by hand|if the glue is not too old|"
    "First find the tiny hole|under water it shows itself|Dry it, rub it, wait a minute|then ride home before 8"
).split("|")
# New to the reader when it was read: its table is the one in docs/design/look-copy.md. Its texts, two of its fonts,
# its highlight colours, flat grounds and drawings are new; its footage is the same few files, for there is no other here.
FRESH = _half(
    "fresh", 7, FONTS_FRESH, ["#ffffff", "#ffffff", "#ffeedd", "#d6fff6", "#1c2b12"], ["#ffbe0b", "#fb5607", "#06d6a0", "#8ecae6"],
    ["#12100e", "#1d3a3a", "#5a4a5a", "#66707c", "#808878", "#988ca0", "#bcaea0", "#e4dccc"], ["spacewalk-600.webm", "weld-90.webm", "engine.mp4", "rocket-frost.webm"], 2,
) + _large("fresh", 7, FONTS_FRESH[:5], [FONTS_FRESH[4], FONTS_FRESH[3], FONTS_FRESH[5]], 2) + _styles(
    "fresh", 7, FONTS_FRESH, ["#ffffff", "#ffeedd"], ["#ffbe0b", "#fb5607"], ["#66707c", "soft", "#988ca0", "weld-90.webm", "#1d3a3a"], 2,
)  # fmt: skip


# ------------------------------------------------------------------------------------------------ right or wrong
def judge(c: Clip, v: dict) -> dict[str, tuple[bool, float, object, object]]:
    """For each reading: (right, how sure, what was read, what it is)."""
    from rushes.look import read as R

    out: dict[str, tuple[bool, float, object, object]] = {}

    def is_(name: str, ok, truth) -> None:
        if name in v:
            out[name] = (bool(ok(v[name]["value"])), v[name]["sure"], v[name]["value"], truth)

    def colour(truth: str):
        return lambda x: bool(x) == bool(truth) and (not truth or R.apart(R.rgb_of(x), R.rgb_of(truth)) < 14)

    # nothing here ever changes but the words, and words are no change of the picture
    is_("rhythm.cuts_per_min", lambda x: x == 0, 0)
    is_("rhythm.zooms_per_min", lambda x: x == 0, 0)
    is_("frame.bars", lambda x: x == 0, 0)
    is_("frame.split", lambda x: x == "", "")
    kind = "large" if c.large else "captions"
    is_("text.kind", lambda x: x == kind, kind)
    if v["text.kind"]["value"] == "none":
        return out
    f = c.font
    is_("text.serif", lambda x: x == f.serif, f.serif)
    is_("text.bold", lambda x: x == f.bold, f.bold)
    is_("text.narrow", lambda x: x == f.narrow, f.narrow)
    is_("text.upper", lambda x: x == c.upper, c.upper)
    is_("text.size", lambda x: abs(x / c.cap - 1) <= 0.15, c.cap)
    if c.large:
        g = c.large
        is_("text.big.serif", lambda x: x == g.serif, g.serif)
        is_("text.big.narrow", lambda x: x == g.narrow, g.narrow)
        is_("text.side", lambda x: x == "both", "both")
        is_("colour.ink", colour(c.ink), c.ink)
        is_("colour.accent", colour(c.accent), c.accent)
        is_("text.entrance", lambda x: x == c.entrance, c.entrance)
        return out
    is_("text.y", lambda x: abs(x - c.y) <= 0.02, c.y)
    where = "left" if c.style == "left" else "middle"
    is_("text.side", lambda x: x == where, where)
    rows = 2 if c.style == "two" else 1
    is_("text.lines", lambda x: x == rows, rows)
    is_("text.single", lambda x: x == (c.style == "word"), c.style == "word")
    if c.style != "word":
        longest = max(len(t) for _, _, words in phrases(c) for t in " ".join(words).split(" \n "))
        is_("text.chars", lambda x: abs(x - longest) <= 5, longest)
    comes = "words" if c.style == "build" else c.entrance
    is_("text.entrance", lambda x: x == comes, comes)
    # a shadow is neither an outline nor nothing: with one, the edge has to be asked
    is_("text.outline", lambda x: c.style != "shadow" and bool(x) == bool(c.outline), c.style or c.outline)
    is_("text.plate", colour(c.plate), c.plate)
    is_("text.box", lambda x: abs(x - c.box) <= 0.2, c.box)
    is_("colour.ink", colour(c.ink), c.ink)
    is_("colour.accent", colour(c.accent), c.accent)
    is_("colour.job", lambda x: x == ("spoken" if c.accent else "none"), "spoken" if c.accent else "none")
    if c.ground.startswith("#") and not c.box:
        is_("colour.ground", colour(c.ground), c.ground)
    return out


def folder() -> Path:
    return Path(os.environ.get("RUSHES_LOOK_SET") or Path(tempfile.gettempdir()) / "rushes-look-set")


def _measure(c):
    import cv2

    from rushes.look import read as R

    from . import look_scenes as Q
    from . import look_sounds as W

    cv2.setNumThreads(1)
    if isinstance(c, W.Sound):
        return c, W.judge(c), None
    if isinstance(c, Q.Scene):
        return c, Q.judge(c, R.read(Q.make(c))["values"]), None
    doc = R.read(make(c, folder()))
    return c, judge(c, doc["values"]), doc


def _one(c):
    clip, result, _ = _measure(c)
    return clip, result


def measure(clips: list, workers: int = 4, *, readings: dict | None = None) -> list[tuple]:
    from concurrent.futures import ProcessPoolExecutor

    # fresh workers: a copy of a process that has used cv2's threads can wait for them for ever
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        rows = list(pool.map(_measure, clips))
    if readings is not None:
        readings.update((c.name, doc) for c, _, doc in rows if doc is not None)
    return [(c, result) for c, result, _ in rows]


def table(got: list[tuple[Clip, dict]]) -> dict[str, tuple[int, int, int, int]]:
    """Per reading: (clips, right, sure, right among the sure ones)."""
    out: dict[str, tuple[int, int, int, int]] = {}
    for name in dict.fromkeys(k for _, r in got for k in r):
        rows = [r[name] for _, r in got if name in r]
        sure = [x for x in rows if x[1] >= SURE]
        out[name] = (len(rows), sum(x[0] for x in rows), len(sure), sum(x[0] for x in sure))
    return out


def text(t: dict[str, tuple[int, int, int, int]]) -> str:
    rows = ["| Reading | Clips | Right | Said to be sure | Right when sure |", "|---|---|---|---|---|"]
    rows += [
        f"| {k} | {n} | {100 * r / n:.0f} % | {100 * s / n:.0f} % | {f'{100 * q / s:.0f} %' if s else '-'} |"
        for k, (n, r, s, q) in t.items()
    ]
    return "\n".join(rows)


def _reading(c: Clip) -> tuple[str, dict]:
    from rushes.look import read as R

    return c.name, R.read(make(c, folder()))


def strangers(clips: list[Clip], workers: int = 4) -> str:
    """How the readings of clips that have nothing to do with each other score against each other, and against themselves."""
    from concurrent.futures import ProcessPoolExecutor

    from rushes.look import match

    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        got = dict(pool.map(_reading, clips))
    own = [match.compare(d, d)["score"] for d in got.values()]
    all_ = [match.compare(got[a], got[b])["score"] for a, b in itertools.combinations(got, 2)]
    told = sorted(x for x in all_ if x is not None)
    n = len(told)
    return (
        f"{len(got)} clips: against themselves at least {min(x for x in own if x is not None)}; {n} pairs: {told[n // 2]} in the middle, "
        f"{100 * sum(x < 40 for x in told) / n:.0f} % under 40, the highest {told[-1]}; {len(all_) - n} pairs without a score"
    )


def main(argv: list[str]) -> None:
    if "strangers" in argv:
        print(strangers([c for c in FRESH if not c.large and c.soft == 1][::2]))
        return
    from . import look_scenes as Q
    from . import look_sounds as W

    halves = {
        "tune": TUNE,
        "held": HELD,
        "third": THIRD,
        "fourth": FOURTH,
        "fresh": FRESH,
        "scenes": Q.TUNE,
        "held-scenes": Q.JUDGE,
        "sounds": W.TUNE,
        "fresh-sounds": W.FRESH,
    }
    some = [a for a in argv if a not in halves and not a.startswith("-")]  # only clips whose names hold one of these
    for name in [a for a in argv if a in halves] or list(halves):
        got = measure([c for c in halves[name] if not some or any(a in c.name for a in some)])
        print(f"\n{name}: {len(got)} clips\n{text(table(got))}")
        if "-v" in argv:
            for c, r in got:
                bad = [f"{k}={x[2]!r} ({x[3]!r}, {round(100 * x[1])} %)" for k, x in r.items() if not x[0] and x[1] >= SURE]
                if bad:
                    of = f" {c.font.file.stem} {c.ground} soft={c.soft}" if isinstance(c, Clip) else ""
                    print(f"  {c.name}{of}: {'; '.join(bad)}")


if __name__ == "__main__":
    main(sys.argv[1:])
