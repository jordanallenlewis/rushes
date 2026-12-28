"""Finished videos with known properties, made in the test itself: what `rushes.look` reads from one is then a number.

Drawn with Pillow, not with any part of Rushes, so that a mistake in how Rushes draws text cannot hide in the measure.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).parents[1] / "src" / "rushes" / "data" / "fonts"
SANS, SANS_BOLD = FONTS / "inter/Inter-400.ttf", FONTS / "inter/Inter-700.ttf"
SERIF, ITALIC = FONTS / "instrument-serif/InstrumentSerif-Regular.ttf", FONTS / "instrument-serif/InstrumentSerif-Italic.ttf"
POSTER = FONTS / "Anton-Regular.ttf"
SAID = (
    "The river was higher than usual|and nobody had moved the boats|before the storm came down|across the northern valley|"
    "some houses kept their lights|until the morning after that|people walked along the bank|looking for what was left"
).split("|")
FPS = 30


@dataclass
class Look:
    font: Path = SANS_BOLD
    cap: float = 0.05  # height of a capital, share of the frame height
    ink: str = "#ffffff"
    accent: str = ""  # colour of the word being said, or of the large word
    upper: bool = False
    y: float = 0.88  # baseline of the last line
    outline: float = 0.0  # share of the capital's height
    box: float = 0.0  # opacity of a black box
    entrance: str = "none"  # none, fade, pop, rise, words
    large: Path | None = None  # large type: the font of the word that matters
    size: tuple[int, int] = (1280, 720)
    ground: str = "footage"  # footage, or a colour: a flat ground
    shot_s: float = 6.0
    music_db: float | None = None  # level of a chord under the voice, dB under it
    hits: bool = False  # a hit on every change of the picture
    bars: float = 0.0  # black at top and bottom, each a share of the height
    fade_s: float = 0.25
    stamp: bool = False  # a camera's clock in the corner
    seconds: float = 20.0


def rgb(h: str) -> tuple[int, int, int]:
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def _footage(w: int, h: int, seed: int) -> np.ndarray:
    """A soft picture, wider than the frame: it drifts, as a hand-held camera does."""
    import cv2

    g = np.random.default_rng(seed)
    low = 25 + 75 * (seed // 7 % 2)  # a dark and a bright place by turns
    small = g.integers(low, low + 75, (6, 9, 3)).astype(np.uint8)
    big = cv2.resize(small, (w + 80, h + 80), interpolation=cv2.INTER_CUBIC).astype(np.int16)
    grain = cv2.resize(g.integers(-9, 9, ((h + 80) // 3, (w + 80) // 3)).astype(np.int16), (w + 80, h + 80))
    for _ in range(9):  # things in the picture, larger than any letter
        x, y = int(g.integers(0, w)), int(g.integers(0, h))
        cv2.circle(big, (x, y), int(g.integers(h // 7, h // 4)), tuple(int(v) for v in g.integers(low, low + 85, 3)), -1)
    return np.clip(big + grain[..., None], 0, 255).astype(np.uint8)


def _px(font: Path, cap: float) -> int:
    f = ImageFont.truetype(str(font), 1000)
    top, bottom = f.getbbox("H")[1], f.getbbox("H")[3]
    return max(6, round(cap * 1000 / (bottom - top)))


def _words(look: Look, i: int) -> list[str]:
    s = SAID[i % len(SAID)]
    return (s.upper() if look.upper else s).split()


def _layout(look: Look, i: int) -> list[tuple[str, float, float, ImageFont.FreeTypeFont, str]]:
    """(word, x, baseline, font, colour) of a phrase."""
    w, h = look.size
    words = _words(look, i)
    small = ImageFont.truetype(str(look.font), _px(look.font, look.cap * h))
    if look.large is None:
        gap = small.getlength(" ")
        wide = sum(small.getlength(t) for t in words) + gap * (len(words) - 1)
        x, out = (w - wide) / 2, []
        for t in words:
            out.append((t, x, look.y * h, small, look.ink))
            x += small.getlength(t) + gap
        return out
    big = ImageFont.truetype(str(look.large), _px(look.large, 2.1 * look.cap * h))
    k = max(range(len(words)), key=lambda j: len(words[j]))
    lines = [x for x in (words[:k], [words[k]], words[k + 1 :]) if x]
    cx = w * (0.3 if i % 2 else 0.68)
    y, out = h * (0.24 + 0.09 * (i % 4)), []
    for ln in lines:
        f = big if ln == [words[k]] else small
        colour = look.accent or look.ink if f is big else look.ink
        y += (2.1 if f is big else 1.0) * look.cap * h * 1.05
        gap = f.getlength(" ")
        x = cx - (sum(f.getlength(t) for t in ln) + gap * (len(ln) - 1)) / 2
        for t in ln:
            out.append((t, x, y, f, colour))
            x += f.getlength(t) + gap
        y += 0.55 * look.cap * h
    return out


def _text(look: Look, rows: list, t: float, length: float) -> Image.Image:
    """The phrase ``t`` seconds after it came in, on a clear picture."""
    w, h = look.size
    each = min(0.32, 0.7 * length / len(rows))
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    u = 1.0 if look.entrance in ("none", "words") else min(1.0, (t * FPS + 1) / (look.fade_s * FPS))
    up = look.cap * h * 0.9 * (1 - u) if look.entrance == "rise" else 0.0
    d = ImageDraw.Draw(layer)
    if look.box:
        x0, x1 = rows[0][1], rows[-1][1] + rows[-1][3].getlength(rows[-1][0])
        cap = look.cap * h
        d.rectangle(
            (x0 - cap * 0.6, look.y * h - cap * 1.7, x1 + cap * 0.6, look.y * h + cap * 0.7),
            fill=(0, 0, 0, round(255 * look.box)),
        )
    for k, (word, x, y, f, colour) in enumerate(rows):
        a = 1.0
        if look.entrance == "words":
            a = min(1.0, max(0.0, (t - k * each) * FPS + 1) / 5)
            if a <= 0:
                continue
        if look.accent and look.large is None and k * each <= t < (k + 1) * each:
            colour = look.accent
        stroke = round(look.outline * look.cap * h)
        one = Image.new("RGBA", (w, h), (0, 0, 0, 0)) if a < 1 else layer
        ImageDraw.Draw(one).text(
            (x, y + up), word, font=f, fill=(*rgb(colour), 255), anchor="ls", stroke_width=stroke, stroke_fill=(8, 8, 8, 255)
        )
        if a < 1:
            one.putalpha(one.getchannel("A").point(lambda v, a=a: int(v * a)))
            layer.alpha_composite(one)
    if look.entrance in ("fade", "rise") and u < 1:
        layer.putalpha(layer.getchannel("A").point(lambda v: int(v * u)))
    if look.entrance == "pop" and u < 1:
        s, cx, cy = 0.6 + 0.4 * u, w / 2, look.y * h
        layer = layer.transform(
            (w, h), Image.Transform.AFFINE, (1 / s, 0, cx - cx / s, 0, 1 / s, cy - cy / s), Image.Resampling.BILINEAR
        )
    return layer


def sound(look: Look, changes: list[float]) -> np.ndarray:
    """Syllables with pauses, a chord under them, a hit on the changes: 48 kHz, one channel."""
    sr, n = 48000, round(look.seconds * 48000)
    t, g = np.arange(n) / sr, np.random.default_rng(3)
    voice = sum(np.sin(2 * np.pi * 120 * k * t + k) / k for k in range(1, 18)) * 0.12
    beat = np.clip(np.sin(2 * np.pi * 4 * t), 0, 1) ** 0.5
    said = ((t % 2.5) > 0.15) & ((t % 2.5) < 1.75)
    out = voice * beat * said + g.normal(0, 10 ** (-66 / 20), n)
    level = float(np.sqrt(np.mean((voice * beat)[said] ** 2)))
    if look.music_db is not None:
        chord = sum(np.sin(2 * np.pi * f * t) for f in (220.0, 277.2, 329.6, 440.0))
        out += chord / np.sqrt(np.mean(chord**2)) * level * 10 ** (-look.music_db / 20)
    if look.hits:
        for c in changes:
            a = round(c * sr)
            m = min(n - a, round(0.25 * sr))
            out[a : a + m] += g.normal(0, 0.35, m) * np.exp(-np.arange(m) / (0.05 * sr))
    return np.clip(out, -0.98, 0.98).astype(np.float32)


def make(path: Path, look: Look) -> Path:
    import soundfile as sf

    w, h = look.size
    n = round(look.seconds * FPS)
    changes = [k * look.shot_s for k in range(1, int(look.seconds / look.shot_s) + 1) if k * look.shot_s < look.seconds - 0.2]
    wav = path.with_suffix(".wav")
    sf.write(wav, sound(look, changes), 48000)
    shots = [_footage(w, h, 7 * k + 1) for k in range(len(changes) + 1)] if look.ground == "footage" else []
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-"]
    cmd += [
        "-i",
        str(wav),
        "-vf",
        "scale=out_color_matrix=bt709",
        "-colorspace",
        "bt709",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    stampf = ImageFont.truetype(str(SANS), round(h * 0.045))
    layouts = [_layout(look, i) for i in range(int(look.seconds / 2.5) + 1)]
    previous = None
    for f in range(n):
        t = f / FPS
        if look.ground == "footage":
            k = int(t / look.shot_s)
            dx, dy = int(40 + 38 * np.sin(t * 0.9)), int(40 + 30 * np.cos(t * 0.7))
            pic = shots[min(k, len(shots) - 1)][dy : dy + h, dx : dx + w]
        else:
            pic = np.full((h, w, 3), rgb(look.ground), np.uint8)
        frame = Image.fromarray(pic.copy())
        i, at = int(t / 2.5), t % 2.5
        if 0.1 <= at < 2.3:
            age = round(at - 0.1, 4)
            # Once the entrance is over, only a change of highlighted word changes the layer.
            rows = layouts[i]
            each = min(0.32, 0.7 * 2.2 / max(1, len(rows)))
            active = next((k for k in range(len(rows)) if k * each <= age < (k + 1) * each), None)
            moving = look.entrance == "words" or (look.entrance != "none" and age < look.fade_s)
            key = (i, age if moving else None, active if look.accent and not look.large else None)
            if key != previous:
                layer = _text(look, rows, age, 2.2)
                box = layer.getbbox()
                if box:
                    layer = layer.crop(box)
                previous = key
            if box:
                frame.paste(layer, box, layer)
        d = ImageDraw.Draw(frame)
        if look.stamp:
            d.text((round(w * 0.03), round(h * 0.03)), f"00:{int(t):02d}:{f % 30:02d}", font=stampf, fill=(235, 235, 235))
        if look.bars:
            d.rectangle((0, 0, w, round(h * look.bars)), fill=0)
            d.rectangle((0, h - round(h * look.bars), w, h), fill=0)
        p.stdin.write(frame.tobytes())
    p.stdin.close()
    assert p.wait() == 0
    wav.unlink()
    return path


# five videos in unlike looks (#1049: "five references in unlike looks")
FIVE = {
    "editorial": Look(font=SERIF, large=ITALIC, cap=0.056, ink="#f3e6c8", accent="", entrance="words", ground="#15120f", music_db=22),
    "loud": Look(font=POSTER, cap=0.085, ink="#ffffff", accent="#ffd400", upper=True, y=0.72, outline=0.1, entrance="pop", shot_s=2.0, music_db=14, hits=True),
    "quiet": Look(font=SANS, cap=0.034, ink="#e9e9e9", y=0.92, entrance="fade", shot_s=10.0),
    "boxed": Look(font=SANS_BOLD, cap=0.045, ink="#7ce0ff", accent="#ff5a5a", y=0.14, box=0.75, entrance="none", shot_s=4.0),
    "poster": Look(font=SANS, large=POSTER, cap=0.05, ink="#101010", accent="#d1261b", entrance="none", ground="#efe9dc", hits=False, music_db=18),
}  # fmt: skip
