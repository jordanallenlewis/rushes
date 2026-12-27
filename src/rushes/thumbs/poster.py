"""The poster thumbnail style (``thumbnails.style = "poster"``): one real frame, full bleed, and one to three big words.

Where the band style (`rushes.thumbs.band`) frames its line on a solid band, the poster puts the words straight on the
picture, so the footage is the thumbnail. Everything here is deterministic and never generates or reshapes a pixel of
the subject:

- **Frame:** one real frame, cover-cropped to the canvas (a face stays inside the crop). ``crop = "detail"`` crops in
  on the busiest part of the frame instead (the highest blurred gradient energy: sparks, a tool, a menu), at most
  ``DETAIL_ZOOM`` of the frame, for a close-up or a screenshot crop.
- **Look:** ``bold`` = heavy type, white with accent words, over a soft dark gradient from the edge it sits at;
  ``outline`` = the accent words as hollow letters in a bright accent stroke with a glow (the rest solid white), over a
  darker gradient; ``thin`` = a dark, quiet grade (the frame dimmed, a vignette) and light, widely spaced type with a
  thin rule above it.
- **Words:** at most ``max_words`` (default 3), upper case, on one line, or two balanced lines when that makes the
  letters clearly bigger. A longer line gives a complete phrase out of it, around its accent words, or no words. They
  sit at the bottom or the top; when a face fills both, or with ``position = "side"``, stacked in the free space
  beside it.
- **Font:** the bundled Anton (heavy) or Inter, a font file, or an installed family looked up with fontconfig
  (``fc-match``); empty = the brand font when one is set, else the look's own (Anton, or Inter for thin).
- **Number:** an optional badge in the left corner away from the words (a step number, an episode), in the accent
  colour.

`render_poster` returns the image, a JSON-ready brief and its gates: ``clear_of_faces`` (no word over a face),
``text_contrast`` (WCAG contrast of the text against the brightest picture behind it, at least ``MIN_CONTRAST``) and
``legible_at_168`` (OCR at 168x94 when an OCR engine is installed, else the glyph height there).

Invariants:
- Words that cannot sit above or below a face go beside it, never over it. Test: tests/test_thumbs_poster.py::test_a_face_that_fills_the_height_gets_its_words_beside_it
- A long headline is shortened to a complete phrase or left out. Test: tests/test_thumbs_poster.py::test_a_long_headline_is_never_cut_mid_phrase
"""

from __future__ import annotations

import itertools
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from .band import (
    FEED_SIZE,
    MIN_GLYPH_PX_168,
    BandResult,
    _ocr_reads,
    _overlaps,
    contrast_ratio,
    cover_crop,
    dominant_accent,
    fit_words,
    lift_for_contrast,
    parse_hex,
    picture_alone,
)
from .manner import CORNERS, EDGE, PAD, Manner, face_crop, readable, side_of, toned

FONTS = Path(__file__).parents[1] / "data" / "fonts"
BUNDLED = {"anton": FONTS / "Anton-Regular.ttf", "inter": FONTS / "Inter-700.woff2", "inter-regular": FONTS / "Inter-400.woff2",
           "instrument-serif": FONTS / "instrument-serif" / "InstrumentSerif-Regular.ttf", "abril-fatface": FONTS / "AbrilFatface-Regular.ttf"}  # fmt: skip
LOOKS = ("bold", "outline", "thin")
DEFAULT_ACCENT = {"bold": (255, 204, 0), "outline": (255, 120, 20), "thin": (170, 200, 255)}
TEXT_WIDTH = {"bold": 0.9, "outline": 0.9, "thin": 0.86}  # of the canvas width the longest line may fill
# the tallest a line's letters may be, of the canvas height (thin: still over a 9 px glyph on a 168 px tile)
TEXT_HEIGHT = {"bold": 0.34, "outline": 0.34, "thin": 0.12}
TRACKING = {"bold": 0.0, "outline": 0.02, "thin": 0.2}  # extra space between letters, of the font size
SHADE = {"bold": 0.72, "outline": 0.8, "thin": 0.55}  # how far the picture behind the words is darkened
EDGE_INSET = 0.07  # of the canvas height between the text block and the top or bottom edge
DETAIL_ZOOM = 0.6  # crop = detail: the crop's height, of the frame's
MIN_CONTRAST = 4.5
WHITE = (255, 255, 255)
_WORD = re.compile(r"[^\s]+")


def resolve_font(name: str, base: Path | None = None, look: str = "bold") -> tuple[Path, str | None]:
    """The font file for ``name`` and a notice when it fell back: a bundled name (`BUNDLED`), a font
    file (relative to ``base``), or an installed family (``fc-match``). Empty = the look's own."""
    default = BUNDLED["inter-regular"] if look == "thin" else BUNDLED["anton"]
    name = (name or "").strip()
    if not name:
        return default, None
    if name.lower().replace(" ", "-") in BUNDLED:
        return BUNDLED[name.lower().replace(" ", "-")], None
    path = Path(name).expanduser()
    if not path.is_absolute() and base is not None:
        path = base / path
    if path.suffix.lower() in (".ttf", ".otf", ".woff2", ".woff", ".ttc"):
        return (path, None) if path.exists() else (default, f"font file not found: {name}; used {default.name}")
    if shutil.which("fc-match"):
        try:
            out = subprocess.run(
                ["fc-match", "-f", "%{file}|%{family}", name],
                capture_output=True,
                text=True,
                timeout=10,
                encoding="utf-8",
                errors="replace",
            )
            file, _, family = out.stdout.partition("|")
            wanted = name.lower().split(":")[0]
            if file and Path(file).exists() and any(wanted == f.strip().lower() for f in family.split(",")):
                return Path(file), None
        except (OSError, subprocess.SubprocessError):
            pass
    return default, f"font {name!r} is not installed; used {default.name}"


def trim_words(words: list[str], accent: set[int], max_words: int) -> tuple[list[str], set[int]]:
    """At most ``max_words``, as a complete phrase around the accent words, or no words (`band.fit_words`)."""
    return fit_words(words, accent, max_words)


def side_room(width: int, faces: list[list[float]]) -> tuple[str, float, float]:
    """The wider free space beside the faces, hair and ears included: ``(left or right, x0, x1)`` in canvas pixels."""
    pad = 0.035 * width
    if not faces:
        return "left", pad, width * 0.5
    left = min(b[0] - 0.12 * b[2] for b in faces) - pad / 2
    right = max(b[0] + 1.12 * b[2] for b in faces) + pad / 2
    return ("left", pad, max(pad, left)) if left > width - right else ("right", min(width - pad, right), width - pad)


def side_crop(crop: tuple[int, int, int, int], frame_w: int, faces: list[list[float]]) -> tuple[int, int, int, int]:
    """``crop`` moved sideways inside the frame so the faces stand to one side and the words get the room."""
    x0, y0, w, h = crop
    if not faces:
        return crop
    left, right = min(b[0] - 0.2 * b[2] for b in faces), max(b[0] + 1.2 * b[2] for b in faces)
    options = [float(np.clip(x, 0, frame_w - w)) for x in (left, right - w)]
    room = lambda x: max(left - x, x + w - right)  # noqa: E731
    return round(max(options, key=room)), y0, w, h


def _reach(words: list[str], font_path: Path, letters: float) -> float:
    """How tall a line may be when its capitals are ``letters`` tall: small letters may reach below the line."""
    font = ImageFont.truetype(str(font_path), 400)
    (_, top, bottom), (_, high, low) = _line_size(font, " ".join(words), 0.0), _line_size(font, "H", 0.0)
    return letters * max(1.0, (bottom - top) / (low - high))


def _stack(
    words: list[str], font_path: Path, room: tuple[float, float], look: str, letters: float = 0.0
) -> tuple[list[list[int]], Any]:
    """Word indexes per line and the font for a column: the line breaks that give the biggest letters. ``letters``: the
    tallest a capital may be, share of the height (0 = the look's own)."""
    letters = _reach(words, font_path, letters)
    best: tuple[list[list[int]], Any] | None = None
    for breaks in itertools.product((False, True), repeat=len(words) - 1):
        rows: list[list[int]] = [[0]]
        for i, split in enumerate(breaks, 1):
            rows.append([i]) if split else rows[-1].append(i)
        texts = [" ".join(words[i] for i in row) for row in rows]
        tallest = min(room[1] * (letters or TEXT_HEIGHT[look]), room[1] * 0.8 / (1.15 * len(rows)))
        font = _fit(font_path, texts, room[0], tallest, TRACKING[look])
        if best is None or font.size > best[1].size:
            best = rows, font
    assert best is not None
    return best


def detail_crop(frame: np.ndarray, canvas: tuple[int, int], faces: list[list[float]]) -> tuple[int, int, int, int]:
    """A canvas-aspect crop ``DETAIL_ZOOM`` of the frame high, centred on its busiest region (blurred gradient energy),
    kept inside the frame; with a face, the face-led cover crop instead."""
    height, width = frame.shape[:2]
    if faces:
        return cover_crop(width, height, canvas, faces)
    aspect = canvas[0] / canvas[1]
    full_h = min(height, width / aspect)
    # an upright canvas on a wide frame (or the other way round) is a close-up already: zooming in more loses the subject
    zoom = max(DETAIL_ZOOM, min(1.0, DETAIL_ZOOM * max(height / full_h, width / (full_h * aspect))))
    crop_h = round(full_h * zoom)
    crop_w = min(width, round(crop_h * aspect))
    gray = cv2.cvtColor(np.asarray(frame, np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32)
    energy = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    energy = cv2.GaussianBlur(energy, (0, 0), max(4.0, crop_h / 6))
    cy, cx = np.unravel_index(int(np.argmax(energy)), energy.shape)
    x0 = int(np.clip(round(cx - crop_w / 2), 0, width - crop_w))
    y0 = int(np.clip(round(cy - crop_h / 2), 0, height - crop_h))
    return x0, y0, crop_w, crop_h


def _line_size(font: ImageFont.FreeTypeFont, text: str, tracking: float) -> tuple[float, int, int]:
    """Width (with tracking), top and bottom of a line's ink."""
    left, top, right, bottom = font.getbbox(text)
    extra = tracking * font.size * max(0, len(text) - 1)
    return right - left + extra, top, bottom


def _fit(font_path: Path, lines: list[str], width: float, height: float, tracking: float) -> ImageFont.FreeTypeFont:
    """The largest font whose every line fits ``width`` and whose letters are at most ``height`` tall."""
    low, high = 4, 1200
    while low < high:
        size = (low + high + 1) // 2
        font = ImageFont.truetype(str(font_path), size)
        fits = True
        for text in lines:
            w, top, bottom = _line_size(font, text, tracking)
            if w > width or bottom - top > height:
                fits = False
                break
        if fits:
            low = size
        else:
            high = size - 1
    return ImageFont.truetype(str(font_path), low)


def _layout(
    words: list[str], font_path: Path, canvas: tuple[int, int], look: str, letters: float = 0.0
) -> tuple[list[list[int]], ImageFont.FreeTypeFont]:
    """Word indexes per line (one line, or two balanced ones when that makes the letters clearly bigger) and the font."""
    width, height = canvas
    one = [list(range(len(words)))]
    letters = _reach(words, font_path, letters)
    tallest = letters or TEXT_HEIGHT[look]
    font = _fit(font_path, [" ".join(words)], width * TEXT_WIDTH[look], height * tallest, TRACKING[look])
    if len(words) < 2:
        return one, font
    best = min(range(1, len(words)), key=lambda k: abs(len(" ".join(words[:k])) - len(" ".join(words[k:]))))
    two = [list(range(best)), list(range(best, len(words)))]
    texts = [" ".join(words[i] for i in row) for row in two]
    # thin type is small enough for two full lines, and so is a size that was asked for, up to two fifths of the height
    per_line = min(tallest, 0.2) if letters else tallest * (1.0 if look == "thin" else 0.62)
    font2 = _fit(font_path, texts, width * TEXT_WIDTH[look], height * per_line, TRACKING[look])
    return (two, font2) if font2.size > font.size * 1.15 else (one, font)


def _draw_word(draw: ImageDraw.ImageDraw, xy: tuple[float, float], word: str, font, fill, tracking: float, **kw) -> float:  # noqa: ANN001
    """Draw ``word`` letter by letter when it is tracked; returns its advance."""
    if not tracking:
        draw.text(xy, word, font=font, fill=fill, **kw)
        return font.getlength(word)
    x, y = xy
    for ch in word:
        draw.text((x, y), ch, font=font, fill=fill, **kw)
        x += font.getlength(ch) + tracking * font.size
    return x - xy[0] - tracking * font.size


def words_reach(
    words: list[str], font_path: Path, canvas: tuple[int, int], look: str, max_words: int, letters: float = 0.0
) -> float:
    """How far a block of ``words`` at the top or bottom edge reaches into the canvas, half its fade included."""
    words, _accent = trim_words([word.upper() for word in words], set(), max(1, max_words))
    if not words:
        return 0.0
    rows, font = _layout(words, font_path, canvas, look, letters)
    sizes = [_line_size(font, " ".join(words[i] for i in row), TRACKING[look]) for row in rows]
    block = sum(b - t for _w, t, b in sizes) + round(font.size * 0.12) * (len(rows) - 1)
    rule = round(font.size * 0.5) if look == "thin" else 0
    return min(0.6, EDGE_INSET * 1.5 + (block + rule) / canvas[1])


POSTER_GATES = ("clear_of_faces", "clear_of_burned_in_text", "text_contrast", "legible_at_168")
MIN_SHRINK = 0.55  # smaller than this, the words go beside the face instead
MIN_SIDE_ROOM = 0.2  # of the canvas width a column of words beside a face needs


def side_room_fits(frame: np.ndarray, canvas: tuple[int, int], faces: list[list[float]], canvas_faces: list[list[float]]) -> bool:
    """Whether a face leaves a column for the words, once the crop has moved it to one side."""
    x0, _y0, crop_w, _h = side_crop(cover_crop(frame.shape[1], frame.shape[0], canvas, faces), frame.shape[1], faces)
    moved = [[(b[0] - x0) * canvas[0] / crop_w, 0.0, b[2] * canvas[0] / crop_w, 0.0] for b in faces]
    _side, a, b = side_room(canvas[0], moved or canvas_faces)
    return b - a >= MIN_SIDE_ROOM * canvas[0]


def render_poster(
    frame: np.ndarray,
    canvas: tuple[int, int],
    words: list[str],
    accent_index: set[int],
    *,
    faces: list[list[float]] | None = None,
    look: str = "bold",
    position: str = "auto",
    accent: str = "auto",
    font: Path | None = None,
    number: str = "",
    crop: str = "frame",
    max_words: int = 3,
    ocr: bool = True,
    box: tuple[int, int, int, int] | None = None,
    text_boxes: list[tuple[float, float, float, float]] | None = None,
    manner: Manner = Manner(),  # noqa: B008 - it cannot be changed
) -> BandResult:
    """Render one poster thumbnail from a real ``frame`` (HxWx3 uint8). ``faces``: face boxes ``[x, y, w, h]`` in frame
    pixels. ``position``: where the words sit: auto, top, bottom, side (beside the faces), left or right (that half), or a corner such as top-left. ``box``: the part of the
    frame to show, when the frame was chosen for it. ``text_boxes``: text burned into the footage, in frame pixels: the
    words stay off it. ``accent``: auto (the frame's hue) or ``#RRGGBB``. ``manner``: colour, size and edge of the words
    and the light of the picture (`rushes.thumbs.manner`)."""
    frame = np.asarray(frame, np.uint8)
    if frame.ndim != 3 or frame.shape[2] != 3:
        raise ValueError("frame must be an HxWx3 uint8 array")
    look = look if look in LOOKS else "bold"
    words, accent_index = trim_words(
        [w.upper() for w in words] if manner.case == "upper" else words, set(accent_index), max(1, int(max_words))
    )
    font_path = font or resolve_font("", look=look)[0]
    width, height = canvas
    faces = [list(map(float, box[:4])) for box in faces or []]
    x0, y0, crop_w, crop_h = (detail_crop if crop == "detail" else lambda f, c, fa: cover_crop(f.shape[1], f.shape[0], c, fa))(
        frame, canvas, faces
    )
    if crop == "face" and faces:
        x0, y0, crop_w, crop_h = face_crop(
            (frame.shape[1], frame.shape[0]), canvas, max(faces, key=lambda b: b[3]), position if words else "auto"
        )
    if box is not None:
        x0, y0, crop_w, crop_h = box
    corner = position if position in CORNERS else ""
    position = side_of(position)
    if position == "side":
        x0, y0, crop_w, crop_h = side_crop((x0, y0, crop_w, crop_h), frame.shape[1], faces)
    image = Image.fromarray(frame[y0 : y0 + crop_h, x0 : x0 + crop_w]).resize((width, height), Image.Resampling.LANCZOS)
    if look == "thin":  # dark and quiet: dimmed, a little desaturated, a vignette
        image = ImageEnhance.Brightness(ImageEnhance.Color(image).enhance(0.8)).enhance(0.62)
        yy, xx = np.mgrid[0:height, 0:width]
        r = np.hypot((xx - width / 2) / (width / 2), (yy - height / 2) / (height / 2))
        vignette = np.clip(1.0 - 0.45 * np.clip(r - 0.35, 0, None) ** 1.5, 0.35, 1.0)
        image = Image.fromarray((np.asarray(image, np.float32) * vignette[..., None]).astype(np.uint8))
    else:
        image = ImageEnhance.Color(ImageEnhance.Contrast(image).enhance(1.1)).enhance(1.15)
    image = Image.fromarray(toned(np.asarray(image, np.uint8), manner))
    scale = width / crop_w
    canvas_faces = [[(b[0] - x0) * scale, (b[1] - y0) * scale, b[2] * scale, b[3] * scale] for b in faces]
    canvas_text = [[(b[0] - x0) * scale, (b[1] - y0) * scale, b[2] * scale, b[3] * scale] for b in text_boxes or []]

    if not words:
        return picture_alone(image, canvas, [x0, y0, crop_w, crop_h], "rushes.thumb-poster/1", POSTER_GATES)

    left_right, room0, room1 = side_room(width, canvas_faces)
    if position in ("left", "right"):
        left_right = position
        room0, room1 = (0.035 * width, 0.48 * width) if position == "left" else (0.52 * width, 0.965 * width)
    beside = position in ("side", "left", "right") and room1 - room0 >= MIN_SIDE_ROOM * width
    badge_room = height * 0.3 if beside and number else 0.0  # the badge sits above the column
    column = (room0, room1) if beside else (0.0, float(width))
    rows, fnt = (
        _stack(words, font_path, (room1 - room0, height - badge_room), look, manner.letters)
        if beside
        else _layout(words, font_path, canvas, look, manner.letters)
    )
    tracking = TRACKING[look]
    leading = 0.12 + (1.4 * PAD if manner.behind == "box" else EDGE if manner.behind == "stroke" else 0.0)
    gap = round(fnt.size * leading)
    sizes = [_line_size(fnt, " ".join(words[i] for i in row), tracking) for row in rows]
    block_h = sum(b - t for _w, t, b in sizes) + gap * (len(rows) - 1)
    inset = round(height * EDGE_INSET)
    rule_room = round(fnt.size * 0.5) if look == "thin" else 0
    spots = {"bottom": height - inset - block_h, "top": inset + rule_room}
    gray = cv2.cvtColor(np.asarray(image, np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32)
    energy = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    costs: dict[str, float] = {}
    for side, top in {} if beside else spots.items():
        rect = (0, int(top), width, int(top + block_h))
        costs[side] = round(
            100.0 * sum(_overlaps(rect, b) for b in canvas_faces)
            + 20.0 * any(_overlaps(rect, b) for b in canvas_text)
            + float(energy[rect[1] : rect[3]].mean()) / max(float(energy.mean()), 1e-6),
            4,
        )
    if box is not None and canvas_faces and not beside:  # a picture chosen for its portrait: the words fit its free edge
        spare = {
            "top": min(b[1] - 0.1 * b[3] for b in canvas_faces) - inset - rule_room,
            "bottom": height - inset - max(b[1] + 1.05 * b[3] for b in canvas_faces),
        }
        freer = max(spare, key=lambda k: (spare[k], k == "bottom"))
        if position not in spare or spare[position] < block_h:
            position = position if position in spare and spare[position] >= 0.8 * spare[freer] else freer
            shrink = spare[position] / block_h
            if MIN_SHRINK <= shrink < 1:
                fnt = ImageFont.truetype(str(font_path), int(fnt.size * shrink))
                gap = int(fnt.size * leading)
                sizes = [_line_size(fnt, " ".join(words[i] for i in row), tracking) for row in rows]
                block_h = sum(b - t for _w, t, b in sizes) + gap * (len(rows) - 1)
                spots = {"bottom": height - inset - block_h, "top": inset + rule_room}
    if beside:
        side, block_top = left_right, badge_room + (height - badge_room - block_h) / 2
        if corner:
            block_top = inset + rule_room if corner.startswith("top") else height - inset - block_h
    else:
        side = position if position in spots else min(costs, key=lambda s: (costs[s], s != "bottom"))
        if position == "auto" and costs[side] >= 100.0 and side_room_fits(frame, canvas, faces, canvas_faces):
            return render_poster(
                frame, canvas, words, accent_index, faces=faces, look=look, position="side", accent=accent, font=font,
                number=number, crop=crop, max_words=max_words, ocr=ocr, box=box, text_boxes=text_boxes, manner=manner,
            )  # fmt: skip
        block_top = spots[side]
    across = column
    if corner and beside:  # the words keep to the outer edge: the rest of their half is free
        reach = max(w for w, _t, _b in sizes) + (2 * PAD * fnt.size if manner.behind == "box" else 0.0)
        across = (
            (column[0], min(column[1], column[0] + reach)) if side == "left" else (max(column[0], column[1] - reach), column[1])
        )
    block = (int(across[0]), int(block_top), int(across[1]), int(block_top + block_h))

    # the shade behind the words: full from the edge they sit at to the far side of the words, then a soft fade
    pixels = np.asarray(image, np.float32)
    ys = np.arange(height, dtype=np.float32)
    fade = inset * 2.2
    if beside:  # full from the edge to the inner side of the words, gone before the face
        xs = np.arange(width, dtype=np.float32)
        reach = max(across[1] - across[0], 1.0)
        soft = 0.7 * reach if corner else 0.25 * reach
        shade = np.clip(((across[1] + soft) - xs if side == "left" else xs - (across[0] - soft)) / soft, 0, 1)
        shade = shade * shade * (3 - 2 * shade)
    elif side == "bottom":
        shade = np.clip((ys - (block_top - fade)) / fade, 0, 1)
    else:
        shade = np.clip(((block_top + block_h + fade) - ys) / fade, 0, 1)
    depth = SHADE[look] * ((shade**1.5)[None, :, None] if beside else (shade**1.5)[:, None, None])
    if corner and beside:  # and past them towards the middle, so that the rest of the picture keeps its light
        away = 0.45 * height
        down = np.clip(((block[3] + away) - ys if corner.startswith("top") else ys - (block[1] - away)) / away, 0, 1)
        depth = depth * (down * down * (3 - 2 * down))[:, None, None]
    if manner.behind == "shade":  # dark words stand on light
        pixels = pixels + (255.0 - pixels) * depth if manner.dark_words else pixels * (1.0 - depth)
    out = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8))
    under = np.asarray(out, np.uint8)[block[1] : block[3], block[0] : block[2]].reshape(-1, 3)
    order = np.argsort(under.astype(np.float32) @ np.array([0.2126, 0.7152, 0.0722]))
    bright = order[: max(1, len(under) // 20)] if manner.dark_words else order[int(len(under) * 0.95) :]
    worst = tuple(int(v) for v in under[bright].mean(0).round()) if len(bright) else (0, 0, 0)

    picked = parse_hex(accent) if accent != "auto" else dominant_accent(frame)
    ink = manner.ink
    if manner.behind == "box":  # the accent is the box, and every word has the one colour
        worst = accent_rgb = picked or DEFAULT_ACCENT[look]
        ink = readable(ink, worst, MIN_CONTRAST)
    elif manner.behind == "stroke":
        worst = manner.edge
    if manner.behind != "box":
        lift = readable if manner.dark_words else lift_for_contrast
        accent_rgb = lift(picked or DEFAULT_ACCENT[look], worst, MIN_CONTRAST)
        ink = ink if ink == WHITE else readable(ink, worst, MIN_CONTRAST)

    layer = Image.new("RGBA", canvas, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    stroke = max(3, round(fnt.size * 0.06))
    y = block_top
    space = fnt.getlength(" ") + tracking * fnt.size
    for row, (line_w, top, bottom) in zip(rows, sizes):
        x = (column[0] + column[1] - line_w) / 2
        if corner and beside:  # lined up on the outer edge
            x = column[0] if side == "left" else column[1] - line_w
        if manner.behind == "box":
            pad = PAD * fnt.size
            draw.rectangle([x - pad, y - pad, x + line_w + pad, y + bottom - top + pad], fill=(*accent_rgb, 255))
        for i in row:
            colour = accent_rgb if i in accent_index and manner.behind != "box" else ink
            if look == "outline" and manner.behind != "box" and (i in accent_index or not accent_index):
                ring = Image.new("RGBA", canvas, (0, 0, 0, 0))
                ImageDraw.Draw(ring).text(
                    (x, y - top), words[i], font=fnt, fill=(0, 0, 0, 0), stroke_width=stroke, stroke_fill=(*accent_rgb, 255)
                )
                glow = ring.filter(ImageFilter.GaussianBlur(stroke * 2.5))
                layer = Image.alpha_composite(Image.alpha_composite(Image.alpha_composite(layer, glow), glow), ring)
                draw = ImageDraw.Draw(layer)
                advance = fnt.getlength(words[i])
            else:
                edge = {"stroke_width": max(2, round(EDGE * fnt.size)), "stroke_fill": (*worst, 255)}
                if manner.behind == "stroke":  # all the edges first, so that none lies on a letter
                    _draw_word(draw, (x, y - top), words[i], fnt, (*worst, 255), tracking, **edge)
                advance = _draw_word(draw, (x, y - top), words[i], fnt, (*colour, 255), tracking)
            x += advance + space
        y += bottom - top + gap
    if look == "thin":  # a thin rule over the words
        rule_w = max(s[0] for s in sizes) * 0.35
        ry = block_top - rule_room * 0.6
        draw.line(
            [(sum(column) / 2 - rule_w / 2, ry), (sum(column) / 2 + rule_w / 2, ry)],
            fill=(*accent_rgb, 230),
            width=max(2, height // 360),
        )
    shadow = layer.filter(ImageFilter.GaussianBlur(max(2, fnt.size // 24)))
    shadow_alpha = np.asarray(shadow, np.uint8)[..., 3].astype(np.float32) * (0.55 if look != "thin" else 0.3)
    dark = Image.fromarray(np.dstack([np.zeros((height, width, 3), np.uint8), shadow_alpha.astype(np.uint8)]), "RGBA")
    composed = Image.alpha_composite(Image.alpha_composite(out.convert("RGBA"), dark), layer)
    if number:
        badge_d = round(height * 0.26)
        bx = round(height * 0.06)  # in the corner away from the words
        by = bx if side == "bottom" or (beside and not corner.startswith("top")) else height - bx - badge_d
        bx = width - bx - badge_d if beside and side == "right" else bx
        bd = ImageDraw.Draw(composed)
        bd.ellipse(
            [bx, by, bx + badge_d, by + badge_d],
            fill=(*accent_rgb, 255),
            outline=(255, 255, 255, 255),
            width=max(3, badge_d // 28),
        )
        nfont = _fit(BUNDLED["anton"], [number], badge_d * 0.62, badge_d * 0.56, 0.0)
        left, top, right, bottom = nfont.getbbox(number)
        bd.text(
            (bx + (badge_d - (right - left)) / 2 - left, by + (badge_d - (bottom - top)) / 2 - top),
            number,
            font=nfont,
            fill=(16, 16, 16, 255),
        )
    result = composed.convert("RGB")

    ink_h = max(b - t for _w, t, b in sizes)
    longest = max(w for w, _t, _b in sizes)
    middle = sum(column) / 2
    if corner and beside:
        middle = column[0] + longest / 2 if side == "left" else column[1] - longest / 2
    inked = (int(middle - longest / 2), block[1], int(middle + longest / 2), block[3])
    cap_168 = ink_h * FEED_SIZE[0] / width
    reads = _ocr_reads(result, [w.upper() for w in words]) if ocr else None
    text_rgb = [accent_rgb if i in accent_index and manner.behind != "box" else ink for i in range(len(words))]
    contrast = min(contrast_ratio(c, worst) for c in text_rgb)
    metrics: dict[str, Any] = {
        "look": look,
        "position": side,
        "corner": corner if beside else "",
        "text_color": "#{:02x}{:02x}{:02x}".format(*ink),
        "behind": manner.behind,
        "position_costs": costs,
        "lines": len(rows),
        "words": len(words),
        "accent_words": len(accent_index),
        "accent": "#{:02x}{:02x}{:02x}".format(*accent_rgb),
        "font": font_path.name,
        "font_size": fnt.size,
        "text_contrast": round(float(contrast), 3),
        "glyph_height_px_at_168": round(float(cap_168), 2),
        "ocr_at_168": reads,
        "faces_under_text": sum(_overlaps(block, b) for b in canvas_faces),
        "burned_in_under_text": sum(_overlaps(inked, b) for b in canvas_text),
        "crop": [x0, y0, crop_w, crop_h],
        "number": number or None,
    }
    gates = {
        "clear_of_faces": metrics["faces_under_text"] == 0,
        "clear_of_burned_in_text": metrics["burned_in_under_text"] == 0,
        "text_contrast": contrast >= MIN_CONTRAST,
        "legible_at_168": bool(reads) if reads is not None else cap_168 >= MIN_GLYPH_PX_168,
    }
    brief = {
        "schema": "rushes.thumb-poster/1",
        "canvas": {"width": width, "height": height},
        "frame_crop": [x0, y0, crop_w, crop_h],
        "look": look,
        "text": {
            "words": words,
            "accent_words": sorted(accent_index),
            "accent": metrics["accent"],
            "font": font_path.name,
            "size": fnt.size,
            "position": side,
            "lines": [[words[i] for i in row] for row in rows],
        },
        "number": number or None,
    }
    return BandResult(result, brief, metrics, gates)
