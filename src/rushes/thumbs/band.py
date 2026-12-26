"""The headline-band thumbnail style (``thumbnails.style = "band"``): one full-bleed real frame, one solid band, one line.

An editorial look that suits commentary, news, reviews, tips lists and recurring series, where the subject's own
imagery is stronger than a presenter cut-out. Everything here is deterministic:

- **Frame:** one real frame, cover-cropped to the canvas (the crop keeps any detected face inside it) with a light
  grade (contrast and saturation). No cut-out, no generated pixels.
- **Band:** one black band at ``BAND_OPACITY`` across the full width, ``BAND_HEIGHT`` of the canvas height, in the upper
  or lower third. ``position = "auto"`` takes the side whose band covers no face box and the least visual detail
  (gradient energy, a cheap saliency).
- **Text:** one line of 2-6 words, upper case, in the bundled condensed heavy display face (Anton, OFL), sized to fill
  ``TEXT_WIDTH`` of the band width, never taller than ``CAP_SHARE`` of the band. No stroke, glow, shadow or extrusion.
- **Accent:** at most two words in one accent colour, the frame's dominant saturated hue (or a fixed ``#RRGGBB``),
  lifted towards white until it reaches ``MIN_CONTRAST`` against the darkest-case band behind it. The rest is white.

`headline_words` turns a creative brief's lines (or a series text with ``*accent*`` words) into the line and its
accent words. `render_band` returns the image, a JSON-ready brief and the metrics its gates read: ``one_line``,
``accent_words <= 2``, ``band_clear_of_faces``, ``text_contrast >= 7`` and ``legible_at_168`` (an OCR round trip at
168x94 when an OCR engine is installed, else the glyph height there).
"""

from __future__ import annotations

import colorsys
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from ..phrases import FUNCTION_WORDS, half_phrase, shorten
from .own import ANTON, balanced, capitals, font_for, plain_letters, whole
from .promise import says_nothing

FONT = ANTON
BAND_OPACITY = 0.85
BAND_HEIGHT = 0.245  # of the canvas height (the style's 22-27 %)
BAND_INSET = 0.07  # of the canvas height between the band and the top or bottom edge
TEXT_WIDTH = 0.92  # of the canvas width the line fills
CAP_SHARE = 0.66  # the tallest the letters may be, of the band height
MAX_WORDS = 6
MAX_ACCENT = 2
MIN_CONTRAST = 7.0
FEED_SIZE = (168, 94)
MIN_GLYPH_PX_168 = 9.0  # cap height at 168 px wide when no OCR engine can check it
DEFAULT_ACCENT = (255, 204, 0)
FACE_SHARE = 0.34  # face box height over picture height for a presenter frame
FACE_Y = 0.36  # where the face centre sits, from the top of the picture
MIN_CROP = 0.55  # the tightest crop, of the frame height (a crop never enlarges a frame more than ~1.8x)
GRADE_CONTRAST = 1.08
GRADE_SATURATION = 1.12
WHITE = (255, 255, 255)
_WORD = re.compile(r"[^\s]+")


@dataclass
class BandResult:
    image: Image.Image
    brief: dict[str, Any]
    metrics: dict[str, Any]
    gates: dict[str, bool] = field(default_factory=dict)


_SIGNS = frozenset("%°+-'/&?!.,:€$£¥")


def _clean(word: str) -> str:
    """A word that Rushes sets, in capitals: the letters and digits of every alphabet, and the signs a headline needs."""
    word = unicodedata.normalize("NFC", word).replace("’", "'")
    return capitals("".join(c for c in word if c.isalnum() or c in _SIGNS or unicodedata.category(c)[0] == "M"))


def fit_words(words: list[str], accent: set[int], max_words: int) -> tuple[list[str], set[int]]:
    """At most ``max_words`` of a line as a complete phrase around its accent words (`rushes.phrases.shorten`), else no
    words: a line cut in the middle ("WE BUILT OUR") says nothing."""
    if len(words) <= max_words:
        return words, accent
    found = shorten(words, max_words, accent)
    if found is None:
        return [], set()
    start, end = found
    return [*words[start : end - 1], words[end - 1].rstrip(":,;.")], {i - start for i in accent if start <= i < end}


def headline_words(
    lines: list[dict[str, Any]] | None, series_text: str = "", fallback: str = "", max_words: int = MAX_WORDS
) -> tuple[list[str], set[int]]:
    """The band's words (upper case, at most ``max_words``) and the indexes of its accent words (at most ``MAX_ACCENT``).
    A longer line gives a complete phrase out of it (`fit_words`) or no words. A text from the profile keeps every word
    and every sign.

    ``series_text`` wins when set; its accent words are wrapped in asterisks (``"THIS WEEK IN *RUSHES*"``). Otherwise
    the creative lines are joined in order and the emphasized line's words are the accent; a headline longer than
    ``max_words`` keeps only the emphasized line. Numbers are preferred as accents when the emphasized line is long."""
    if series_text.strip():
        words, accent = [], set()
        for raw in _WORD.findall(series_text):
            marked = raw.startswith("*") or raw.endswith("*")
            word = capitals(raw.strip("*"))
            if not word:
                continue
            if marked:
                accent.add(len(words))
            words.append(word)
        return words, accent
    rows = [line for line in lines or [] if str(line.get("text") or "").strip()]
    if not rows:
        return fit_words([word for word in map(_clean, _WORD.findall(fallback)) if word], set(), max_words)
    emphasized = [index for index, line in enumerate(rows) if line.get("emphasis")] or [0]
    total = sum(len(_WORD.findall(str(line["text"]))) for line in rows)
    if total > max_words:
        rows = [rows[emphasized[0]]]
        emphasized = [0]
    words: list[str] = []
    accent_candidates: list[int] = []
    for index, line in enumerate(rows):
        for raw in _WORD.findall(str(line["text"])):
            word = _clean(raw)
            if not word:
                continue
            if index in emphasized:
                accent_candidates.append(len(words))
            words.append(word)
    words, kept = fit_words(words, set(accent_candidates), max_words)
    accent_candidates = sorted(kept)
    if len(accent_candidates) > MAX_ACCENT:
        numeric = [index for index in accent_candidates if any(ch.isdigit() for ch in words[index])]
        if numeric:
            start = numeric[0]
            accent_candidates = [index for index in accent_candidates if start <= index < start + MAX_ACCENT]
        else:
            accent_candidates = accent_candidates[:MAX_ACCENT]
    if len(accent_candidates) == len(words) and len(words) > 1:
        accent_candidates = accent_candidates[: max(1, min(MAX_ACCENT, len(words) - 1))]
    return words, set(accent_candidates)


_CONNECTORS = {"A", "AN", "AND", "THE", "OF", "TO", "IN", "ON", "FOR", "AT", "BY", "OR", "IS", "WITH", "FROM"}
_WEAK = _CONNECTORS | {"SINCE", "AGO", "THAN", "PER", "OVER", "UNDER", "AFTER", "BEFORE", "ABOUT", "INTO", "ARE", "WAS"}


def _auto_accent(words: list[str]) -> set[int]:
    """A number and the word after it (``2 DEGREES``), else the last one or two content words."""
    for index, word in enumerate(words):
        if any(ch.isdigit() for ch in word):
            following = index + 1 < len(words) and words[index + 1].rstrip(":,;.") not in _WEAK and len(words) > 2
            return {index, index + 1} if following else {index}
    content = [index for index, word in enumerate(words) if word not in _CONNECTORS]
    if len(content) <= 1:
        return set(content[:1]) if len(words) > 1 else set()
    tail = content[-2:] if content[-1] - content[-2] == 1 and len(words) > 2 else content[-1:]
    return set(tail)


_SPLIT_CONTRACTION = {"RE", "S", "LL", "VE", "D", "M", "T", "NT"}
# words that cannot end a headline: articles, demonstratives, pronouns, conjunctions, prepositions that need an object
_DANGLING = {
    "a",
    "an",
    "the",
    "that",
    "this",
    "these",
    "those",
    "and",
    "or",
    "but",
    "so",
    "of",
    "to",
    "for",
    "with",
    "we",
    "you",
    "they",
    "he",
    "she",
    "it",
    "i",
    "there",
    "is",
    "are",
    "was",
    "were",
    "be",
    "if",
    "because",
}


def _usable_headline(words: list[str]) -> bool:
    """A headline from an edit's own text needs a content word, no repeated word and no split contraction ("WE RE")."""
    bare = [re.sub(r"[\W_]", "", word.upper()) for word in words]
    bare = [word for word in bare if word]
    if any(word in _SPLIT_CONTRACTION or word.startswith("'") for word in bare):
        return False
    if len(set(bare)) < len(bare) or half_phrase(words):
        return False
    # "ARE TIED THAT": a headline that ends on a word that needs a continuation reads as a fragment (#115)
    return any(word.lower() not in FUNCTION_WORDS for word in bare) and bare[-1].lower() not in _DANGLING


def card_texts(cues: list[dict[str, Any]], kind: str) -> list[str]:
    """The text of the edit's own cards of one ``kind``: a stat card's number and its line, a title card's title."""
    texts: list[str] = []
    for cue in cues:
        if str(cue.get("kind") or str(cue.get("template") or "").split("/")[0]) != kind:
            continue
        params = cue.get("params") or {}
        text = " ".join(
            str(params.get(key) or "").strip() for key in ("title", "subtitle") if kind == "stat-card" or key == "title"
        )
        texts.append(text.strip())
    return texts


def fallback_headlines(cues: list[dict[str, Any]], title: str, max_words: int = MAX_WORDS) -> list[tuple[list[str], set[int]]]:
    """Deterministic headlines when no creative model answers (both styles), most specific first: the edit's own stat
    cards (the number and its line), then its title card, then the video title. Lower thirds and end cards (labels and
    credits) are never used. Each is a complete phrase of at most ``max_words`` words with ``_auto_accent`` accents; a text
    that has none is left out. With no text left: one entry without words (the picture stands alone)."""
    texts = [*card_texts(cues, "stat-card"), *card_texts(cues, "title-card"), title]
    out: list[tuple[list[str], set[int]]] = []
    seen: set[str] = set()
    for position, text in enumerate(texts):
        words = [word for word in (_clean(raw) for raw in _WORD.findall(text)) if word.strip(":,;.")]
        original = len(words)
        words, _ = fit_words(words, _auto_accent(words) if any(c.isdigit() for c in text) else set(), max_words)
        while len(words) > 1 and words[-1].rstrip(":,;.") in _CONNECTORS:
            words.pop()
        if words:
            words[-1] = words[-1].rstrip(":,;.")
        key = " ".join(words)
        if len(words) < original and says_nothing(key):
            continue
        if position < len(texts) - 1 and not _usable_headline(words):  # the title is the last resort
            continue
        if words and key not in seen:
            seen.add(key)
            out.append((words, _auto_accent(words)))
    return out or [([], set())]


def _luminance(rgb: np.ndarray) -> np.ndarray:
    c = np.asarray(rgb, np.float64) / 255.0
    linear = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return linear @ np.array([0.2126, 0.7152, 0.0722])


def contrast_ratio(a: tuple[int, int, int] | np.ndarray, b: tuple[int, int, int] | np.ndarray) -> float:
    """WCAG contrast ratio of two sRGB colours."""
    la, lb = float(_luminance(np.asarray(a))), float(_luminance(np.asarray(b)))
    high, low = max(la, lb), min(la, lb)
    return (high + 0.05) / (low + 0.05)


def dominant_accent(rgb: np.ndarray) -> tuple[int, int, int] | None:
    """The frame's dominant saturated hue as a vivid colour (full saturation and value), or None when the frame has
    almost no saturated colour (a grey or black-and-white frame)."""
    small = cv2.resize(np.asarray(rgb, np.uint8), (160, 90), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV).reshape(-1, 3).astype(np.float32)
    hue, sat, val = hsv[:, 0] * 2.0, hsv[:, 1] / 255.0, hsv[:, 2] / 255.0
    weight = np.where((sat > 0.35) & (val > 0.25), sat * val, 0.0)
    if weight.sum() < 0.03 * len(weight):
        return None
    bins = np.histogram(hue, bins=24, range=(0, 360), weights=weight)[0]
    bins = bins + 0.5 * (np.roll(bins, 1) + np.roll(bins, -1))
    peak = (int(np.argmax(bins)) + 0.5) * 15.0
    r, g, b = colorsys.hsv_to_rgb(peak / 360.0, 0.9, 1.0)
    return round(r * 255), round(g * 255), round(b * 255)


def lift_for_contrast(
    colour: tuple[int, int, int], background: tuple[int, int, int], minimum: float = MIN_CONTRAST
) -> tuple[int, int, int]:
    """``colour`` mixed towards white just enough to reach ``minimum`` contrast against ``background``."""
    base = np.asarray(colour, np.float64)
    for step in range(0, 101):
        mixed = base + (255.0 - base) * step / 100.0
        rounded = tuple(int(round(value)) for value in mixed)
        if contrast_ratio(rounded, background) >= minimum:
            return rounded  # type: ignore[return-value]
    return WHITE


def parse_hex(value: str) -> tuple[int, int, int] | None:
    match = re.fullmatch(r"#?([0-9a-fA-F]{6})", value.strip())
    if not match:
        return None
    raw = match.group(1)
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def cover_crop(width: int, height: int, canvas: tuple[int, int], faces: list[list[float]]) -> tuple[int, int, int, int]:
    """The largest canvas-aspect box inside a ``width`` x ``height`` frame, centred on the faces (pixel boxes
    ``[x, y, w, h]``) when there are any, else on the frame."""
    aspect = canvas[0] / canvas[1]
    crop_w, crop_h = (width, round(width / aspect)) if width / height <= aspect else (round(height * aspect), height)
    crop_w, crop_h = min(crop_w, width), min(crop_h, height)
    if faces:
        # a medium close-up: the face about 1/FACE_SHARE of the picture height, never closer than MIN_CROP of the frame
        tallest = max(box[3] for box in faces)
        want_h = min(crop_h, max(crop_h * MIN_CROP, tallest / FACE_SHARE))
        crop_w, crop_h = round(want_h * aspect), round(want_h)
        cx = float(np.mean([box[0] + box[2] / 2 for box in faces]))
        # the face sits on the upper third line so a bottom band stays clear of it
        cy = float(np.mean([box[1] + box[3] / 2 for box in faces])) + crop_h * (0.5 - FACE_Y)
    else:
        cx, cy = width / 2, height / 2
    x0 = int(np.clip(round(cx - crop_w / 2), 0, width - crop_w))
    y0 = int(np.clip(round(cy - crop_h / 2), 0, height - crop_h))
    return x0, y0, crop_w, crop_h


def band_rect(canvas: tuple[int, int], position: str) -> tuple[int, int, int, int]:
    """``(x0, y0, x1, y1)`` of the band at ``position`` (top or bottom)."""
    width, height = canvas
    band_h = round(height * BAND_HEIGHT)
    inset = round(height * BAND_INSET)
    y0 = inset if position == "top" else height - inset - band_h
    return 0, y0, width, y0 + band_h


def _overlaps(rect: tuple[int, int, int, int], box: list[float]) -> bool:
    x0, y0, x1, y1 = rect
    return box[0] < x1 and box[0] + box[2] > x0 and box[1] < y1 and box[1] + box[3] > y0


def choose_position(
    image: np.ndarray, faces: list[list[float]], position: str = "auto", text: list[list[float]] | None = None
) -> tuple[str, dict[str, float]]:
    """``top`` or ``bottom``: a fixed ``position`` is kept; ``auto`` takes the side that covers no face box (canvas
    pixels), no ``text`` burned into the footage and, between free sides, the one over less detail (mean gradient magnitude under the band). Ties go to
    the bottom, where the eye expects a caption."""
    height, width = image.shape[:2]
    gray = cv2.cvtColor(np.asarray(image, np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32)
    gray = cv2.GaussianBlur(gray, (0, 0), max(1.0, width / 640))
    energy = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    costs: dict[str, float] = {}
    for side in ("bottom", "top"):
        rect = band_rect((width, height), side)
        detail = float(energy[rect[1] : rect[3]].mean() / max(float(energy.mean()), 1e-6))
        faces_hit = sum(_overlaps(rect, box) for box in faces)
        text_hit = any(_overlaps(rect, box) for box in text or [])
        costs[side] = round(faces_hit * 100.0 + text_hit * 20.0 + detail, 4)
    if position in ("top", "bottom"):
        return position, costs
    return min(costs, key=lambda side: (costs[side], side != "bottom")), costs


def _fit_font(lines: list[str], width: int, height: float, path: Path) -> tuple[ImageFont.FreeTypeFont, int]:
    """The largest font whose every line is at most ``TEXT_WIDTH`` of ``width`` and whose ink is at most ``height`` tall."""
    low, high = 4, max(8, round(height / CAP_SHARE) * 2)
    while low < high:
        size = (low + high + 1) // 2
        font = ImageFont.truetype(str(path), size)
        boxes = [font.getbbox(text) for text in lines]
        if all(right - left <= width * TEXT_WIDTH and bottom - top <= height for left, top, right, bottom in boxes):
            low = size
        else:
            high = size - 1
    return ImageFont.truetype(str(path), low), low


TWO_LINES = 0.42  # of the band's height: the letters of each of two lines
CLEARLY_BIGGER = 1.15  # two lines are worth it when the letters grow by this much


def _rows(
    words: list[str], width: int, band_h: int, path: Path, two: bool
) -> tuple[list[list[int]], ImageFont.FreeTypeFont, int]:
    """The word indexes of each line, and the font: one line, or ``two`` for a person's long words."""
    one = [list(range(len(words)))]
    font, size = _fit_font([" ".join(words)], width, band_h * CAP_SHARE, path)
    if two and len(words) > 1:
        rows = balanced(words, 2)
        font2, size2 = _fit_font([" ".join(words[i] for i in row) for row in rows], width, band_h * TWO_LINES, path)
        if size2 > size * CLEARLY_BIGGER:
            return rows, font2, size2
    return one, font, size


def _ocr_reads(image: Image.Image, words: list[str]) -> bool | None:
    """Whether OCR at feed size reads at least 80 % of the headline's letters; None when no OCR engine is installed."""
    from .assemble import _ocr_rows  # noqa: PLC0415 - the one OCR wrapper; optional engine

    wanted = plain_letters(" ".join(words))
    if wanted is None:  # a text reader knows only the Latin letters: the size of the letters decides
        return None
    rows = _ocr_rows(image.resize((FEED_SIZE[0] * 3, FEED_SIZE[1] * 3), Image.Resampling.LANCZOS))
    if rows is None:
        return None
    seen = plain_letters(" ".join(text for text, _score, _area in rows)) or ""
    if not wanted:
        return True
    from difflib import SequenceMatcher  # noqa: PLC0415

    matched = sum(block.size for block in SequenceMatcher(None, wanted, seen, autojunk=False).get_matching_blocks())
    return matched >= 0.8 * len(wanted)


BAND_GATES = (
    "one_line",
    "accent_words_max_2",
    "band_clear_of_faces",
    "clear_of_burned_in_text",
    "text_contrast_7",
    "legible_at_168",
)


def picture_alone(
    image: Image.Image, canvas: tuple[int, int], crop: list[int], schema: str, gates: tuple[str, ...]
) -> BandResult:
    """The graded picture with no words on it: for a headline that has no complete phrase, or nowhere to go but the face."""
    brief = {
        "schema": schema,
        "canvas": {"width": canvas[0], "height": canvas[1]},
        "frame_crop": crop,
        "text": {"words": [], "accent_words": [], "position": "none"},
    }
    return BandResult(image, brief, {"position": "none", "words": 0, "crop": crop}, dict.fromkeys(gates, True))


def render_band(
    frame: np.ndarray,
    canvas: tuple[int, int],
    words: list[str],
    accent_index: set[int],
    *,
    faces: list[list[float]] | None = None,
    position: str = "auto",
    accent: str = "auto",
    ocr: bool = True,
    box: tuple[int, int, int, int] | None = None,
    text_boxes: list[tuple[float, float, float, float]] | None = None,
    exact: bool = False,
) -> BandResult:
    """Render one band thumbnail from a real ``frame`` (HxWx3 uint8). ``faces``: face boxes ``[x, y, w, h]`` in frame
    pixels. ``position``: auto, top or bottom. ``accent``: auto (the frame's hue) or ``#RRGGBB``.
    ``box``: the part of the frame to show, when the frame was chosen for it. ``text_boxes``: text burned into the
    footage, in frame pixels: the band stays off it. ``exact``: words a person typed, on two lines when they are long."""
    frame = np.asarray(frame, np.uint8)
    if frame.ndim != 3 or frame.shape[2] != 3:
        raise ValueError("frame must be an HxWx3 uint8 array")
    width, height = canvas
    faces = [list(map(float, box[:4])) for box in faces or []]
    x0, y0, crop_w, crop_h = box or cover_crop(frame.shape[1], frame.shape[0], canvas, faces)
    image = Image.fromarray(frame[y0 : y0 + crop_h, x0 : x0 + crop_w]).resize((width, height), Image.Resampling.LANCZOS)
    image = ImageEnhance.Contrast(image).enhance(GRADE_CONTRAST)
    image = ImageEnhance.Color(image).enhance(GRADE_SATURATION)
    scale = width / crop_w
    canvas_faces = [[(box[0] - x0) * scale, (box[1] - y0) * scale, box[2] * scale, box[3] * scale] for box in faces]
    canvas_text = [[(b[0] - x0) * scale, (b[1] - y0) * scale, b[2] * scale, b[3] * scale] for b in text_boxes or []]
    if not words:
        return picture_alone(image, canvas, [x0, y0, crop_w, crop_h], "rushes.thumb-band/1", BAND_GATES)
    pixels = np.asarray(image, np.uint8).copy()
    side, costs = choose_position(pixels, canvas_faces, position, canvas_text)
    rect = band_rect(canvas, side)
    under = pixels[rect[1] : rect[3]].astype(np.float32)
    pixels[rect[1] : rect[3]] = np.rint(under * (1 - BAND_OPACITY)).astype(np.uint8)
    band_pixels = pixels[rect[1] : rect[3]].reshape(-1, 3)
    # the darkest-case background for the text is the band's brightest pixels (the frame shows through 15 %)
    bright = np.argsort(_luminance(band_pixels))[int(len(band_pixels) * 0.98) :]
    worst_background = tuple(int(v) for v in band_pixels[bright].mean(0).round())

    picked = parse_hex(accent) if accent != "auto" else dominant_accent(frame)
    accent_source = "profile" if accent != "auto" and picked else ("frame" if picked else "default")
    accent_rgb = lift_for_contrast(picked or DEFAULT_ACCENT, worst_background)

    band_h = rect[3] - rect[1]
    font_path = font_for(" ".join(words), FONT)
    rows, font, size = _rows(words, width, band_h, font_path, exact)
    out = Image.fromarray(pixels)
    draw = ImageDraw.Draw(out)
    space = font.getlength(" ")
    texts = [" ".join(words[i] for i in row) for row in rows]
    boxes = [font.getbbox(text) for text in texts]
    line_w = max(right - left for left, _top, right, _bottom in boxes)
    ink_h = max(bottom - top for _left, top, _right, bottom in boxes)
    gap = band_h * (1 - 2 * TWO_LINES) / 3 if len(rows) > 1 else 0
    top_y = rect[1] + (band_h - sum(b - t for _l, t, _r, b in boxes) - gap * (len(rows) - 1)) / 2
    for row, text, (left, top, right, bottom) in zip(rows, texts, boxes, strict=True):
        x, y = (width - (right - left)) / 2 - left, top_y - top
        if whole(text):
            draw.text((x, y), text, font=font, fill=WHITE)
        else:
            for index in row:
                draw.text((x, y), words[index], font=font, fill=accent_rgb if index in accent_index else WHITE)
                x += font.getlength(words[index]) + space
        top_y += bottom - top + gap

    cap_168 = ink_h * FEED_SIZE[0] / width
    reads = _ocr_reads(out, words) if ocr else None
    contrast = contrast_ratio(WHITE, worst_background)
    if accent_index:
        contrast = min(contrast, contrast_ratio(accent_rgb, worst_background))
    metrics: dict[str, Any] = {
        "band_position": side,
        "band_costs": costs,
        "band_rect": list(rect),
        "band_height_fraction": round(band_h / height, 4),
        "text_width_fraction": round(line_w / width, 4),
        "font_size": size,
        "lines": len(rows),
        "words": len(words),
        "accent_words": len(accent_index),
        "accent": "#{:02x}{:02x}{:02x}".format(*accent_rgb),
        "accent_source": accent_source,
        "text_contrast": round(float(contrast), 3),
        "glyph_height_px_at_168": round(float(cap_168), 2),
        "ocr_at_168": reads,
        "faces_under_band": sum(_overlaps(rect, box) for box in canvas_faces),
        "burned_in_under_text": sum(_overlaps(rect, b) for b in canvas_text),
        "crop": [x0, y0, crop_w, crop_h],
    }
    gates = {
        "one_line": len(rows) == 1 or exact,
        "accent_words_max_2": len(accent_index) <= MAX_ACCENT,
        "band_clear_of_faces": metrics["faces_under_band"] == 0,
        "clear_of_burned_in_text": metrics["burned_in_under_text"] == 0,
        "text_contrast_7": contrast >= MIN_CONTRAST,
        "legible_at_168": bool(reads) if reads is not None else cap_168 >= MIN_GLYPH_PX_168,
    }
    brief = {
        "schema": "rushes.thumb-band/1",
        "canvas": {"width": width, "height": height},
        "frame_crop": [x0, y0, crop_w, crop_h],
        "grade": {"contrast": GRADE_CONTRAST, "saturation": GRADE_SATURATION},
        "band": {"position": side, "rect": list(rect), "opacity": BAND_OPACITY},
        "text": {
            "words": words,
            "accent_words": sorted(accent_index),
            "accent": metrics["accent"],
            "font": font_path.name,
            "size": size,
        },
    }
    return BandResult(out, brief, metrics, gates)
