"""The smoke test's screen: a terminal with a directory listing in real UI text (#730).

Rendered here with the bundled Inter face; the file names and the prompt are made up for this fixture. A listing of
short names in columns is what the edge text estimator (``rushes.screen._edge_text_heights``) reads as lines of text:
each name is one component, unlike a line of prose, whose words join into one component too wide to count."""

from __future__ import annotations

import statistics
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from rushes import fonts

NAMES = (
    "README.md LICENSE notes.txt build.sh config.toml index.html styles.css main.py tests.py setup.cfg "
    "Makefile intro.md budget.csv report.pdf todo.txt agenda.md slides.odp photo.jpg draft.md data.json "
    "server.py client.py schema.sql query.sql deploy.sh compose.yml backup.tar theme.css poster.png logo.svg"
).split()
BACKGROUND = (22, 26, 32)
FONT_PX = 6  # a 6 px face on the 180 px smoke frame: glyphs about 6 px tall (3.3 % of the frame), well over the 1.2 % gate
EDGE_SPREAD_PX = 2  # the Sobel edges add about a pixel above and below each glyph, so the estimate reads glyph + 2 px
PROMPT = "~/project $ ls"


def screen_page(size: tuple[int, int], index: int = 0, font_px: int = FONT_PX) -> tuple[Image.Image, float, tuple[int, int]]:
    """Page ``index`` of the listing: ``(picture, median glyph height in px, cursor position after the prompt)``.

    The margins keep the text off the outer strips of the frame: a busy edge strip reads as OS chrome, and an aligned
    column of text inside the outer 12 % of the width as a sidebar border the screen stage crops off."""
    w, h = size
    mx, my, cols = round(w * 0.13), round(h * 0.12), 4
    im = Image.new("RGB", size, BACKGROUND)
    draw = ImageDraw.Draw(im)
    font = ImageFont.truetype(str(fonts.REGULAR), font_px)
    line = round(font_px * 1.9)
    draw.text((mx, my), PROMPT, font=font, fill=(140, 200, 140))
    cursor = (mx + round(draw.textlength(PROMPT + " ", font=font)), my)
    inks: list[int] = []
    y, i = my + line, index * 7
    while y + line <= h - my:
        for c in range(cols):
            name = NAMES[i % len(NAMES)]
            i += 1
            draw.text((mx + c * ((w - 2 * mx) // cols), y), name, font=font, fill=(215, 220, 228))
            box = font.getbbox(name)
            inks.append(box[3] - box[1])
        y += line
    return im, float(statistics.median(inks)), cursor


def write_pages(folder: Path, size: tuple[int, int], count: int) -> tuple[str, float, tuple[int, int]]:
    """``count`` pages as ``page%03d.png`` in ``folder``: ``(ffmpeg image2 pattern, glyph height px, cursor)``."""
    folder.mkdir(parents=True, exist_ok=True)
    glyph, cursor = 0.0, (0, 0)
    for n in range(count):
        im, glyph, cursor = screen_page(size, n)
        im.save(folder / f"page{n:03d}.png")
    return str(folder / "page%03d.png"), glyph, cursor
