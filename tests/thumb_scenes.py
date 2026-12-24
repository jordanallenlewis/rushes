"""Drawn pictures for the thumbnail tests: different subjects, light and detail. No footage and no real screen."""

import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS = Path(__file__).parents[1] / "src" / "rushes" / "data" / "fonts"
W, H = 960, 540


def _grain(image: Image.Image, amount: float = 4, seed: int = 0) -> Image.Image:
    noise = np.random.default_rng(seed).normal(0, amount, (H, W, 1))
    return Image.fromarray(np.clip(np.asarray(image, np.float32) + noise, 0, 255).astype(np.uint8))


def _sky(top: tuple, low: tuple) -> Image.Image:
    t = np.linspace(0, 1, H)[:, None, None]
    return Image.fromarray(np.repeat(np.array(top) * (1 - t) + np.array(low) * t, W, 1).astype(np.uint8))


def boat() -> Image.Image:
    image = _sky((120, 180, 220), (20, 90, 130))
    draw = ImageDraw.Draw(image)
    rng = np.random.default_rng(1)
    for _ in range(500):
        y, x = rng.uniform(290, H), rng.uniform(0, W)
        draw.line([x, y, x + (y - 270) / 4, y], fill=(60 + int(rng.integers(0, 90)), 140, 175), width=1 + int((y - 270) / 90))
    draw.polygon([(310, 350), (650, 350), (590, 420), (365, 420)], fill=(150, 45, 35))
    draw.polygon([(470, 85), (470, 335), (635, 335)], fill=(250, 245, 230))
    draw.polygon([(455, 120), (455, 335), (345, 335)], fill=(240, 180, 60))
    return _grain(image)


def machine() -> Image.Image:
    image = Image.new("RGB", (W, H), (48, 54, 62))
    draw = ImageDraw.Draw(image)
    for cx, cy, r, colour in ((380, 280, 165, (200, 140, 40)), (630, 200, 110, (120, 150, 170)), (665, 425, 85, (170, 70, 50))):
        for k in range(16):
            a = k * np.pi / 8
            draw.ellipse(
                [cx + np.cos(a) * r - 14, cy + np.sin(a) * r - 14, cx + np.cos(a) * r + 14, cy + np.sin(a) * r + 14], colour
            )
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=colour)
        draw.ellipse([cx - r * 0.7, cy - r * 0.7, cx + r * 0.7, cy + r * 0.7], fill=tuple(v // 2 for v in colour))
        draw.ellipse([cx - r * 0.25, cy - r * 0.25, cx + r * 0.25, cy + r * 0.25], fill=colour)
    return _grain(image, 5, 1)


def mountains() -> Image.Image:
    image = _sky((40, 70, 150), (250, 160, 80))
    draw = ImageDraw.Draw(image)
    rng = np.random.default_rng(4)
    draw.ellipse([620, 160, 720, 260], fill=(255, 235, 180))
    for j, colour in enumerate(((150, 100, 130), (80, 60, 95), (30, 35, 50))):
        xs = np.arange(0, W + 40, 40)
        ys = 270 + j * 75 + rng.uniform(-45, 45, len(xs))
        draw.polygon([(0, H), *zip(xs.tolist(), ys.tolist(), strict=True), (W, H)], fill=colour)
    return _grain(image, 5, 2)


def person() -> Image.Image:
    image = _sky((70, 90, 120), (40, 50, 70))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle([155, 350, 485, 640], 70, fill=(190, 60, 50))
    draw.ellipse([225, 70, 415, 235], fill=(60, 38, 28))
    draw.ellipse([240, 105, 400, 320], fill=(228, 175, 145))
    for x in (287, 353):
        draw.ellipse([x - 15, 195, x + 15, 212], fill=(250, 250, 250))
        draw.ellipse([x - 7, 196, x + 7, 211], fill=(40, 60, 80))
    draw.chord([288, 250, 352, 290], 0, 180, fill=(170, 50, 50))
    return _grain(image, 5, 3)


PERSON_FACE = [240, 105, 160, 215]  # x, y, w, h in `person`


def faint(image: Image.Image, how: str) -> Image.Image:
    """The same picture with one serious fault: dark, blurred or in fog; ``dim``: too little light, but still usable."""
    if how == "dark":
        return _grain(Image.fromarray((np.asarray(image) * 0.16).astype(np.uint8)), 2, 5)
    if how == "dim":
        return _grain(Image.fromarray((np.asarray(image) * 0.4).astype(np.uint8)), 2, 5)
    if how == "blurred":
        return image.filter(ImageFilter.GaussianBlur(9))
    return Image.blend(image.filter(ImageFilter.GaussianBlur(3)), Image.new("RGB", image.size, (200, 205, 210)), 0.6)


def desktop(heading: str = "3 tests failed", private: str = "", at: int = 150) -> tuple[Image.Image, list]:
    """A 1920 x 1080 screen full of small text with one large line, and its text lines as a reader returns them."""
    rng = np.random.default_rng(7)
    image = Image.new("RGB", (1920, 1080), (18, 20, 28))
    draw = ImageDraw.Draw(image)
    lines = []

    def write(x: int, y: int, text: str, size: int, colour: tuple) -> None:
        font = ImageFont.truetype(str(FONTS / "Inter-700.woff2"), size)
        draw.text((x, y), text, font=font, fill=colour)
        lines.append((text, 0.98, tuple(float(v) for v in draw.textbbox((x, y), text, font=font))))

    words = "row table value next file step index count name order".split()
    for y in range(40, 1040, 34):
        if at - 30 <= y <= at + 70:
            continue
        for x in (60, 1000):
            write(x, y, " ".join(rng.choice(words, 9)), 16, (170, 180, 190))
    write(1050, at, heading, 60, (250, 90, 80))
    if private:
        write(1000, at + 85, private, 22, (240, 240, 240))
    return image, lines


def film(path: Path, pictures: list[Image.Image], seconds: int = 4) -> None:
    """One still shot of ``seconds`` per picture, at 10 frames a second."""
    size = pictures[0].size
    raw = b"".join(np.asarray(p.resize(size), np.uint8).tobytes() for p in pictures)
    command = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}"]
    command += ["-r", f"1/{seconds}", "-i", "-", "-vf", "fps=10", "-crf", "12", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    subprocess.run([*command, str(path)], input=raw, check=True)
