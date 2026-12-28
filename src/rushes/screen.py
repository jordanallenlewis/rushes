"""Deterministic screen analysis shared by screen reframing and thumbnail context.

The functions in this module operate on sampled :class:`PIL.Image.Image` frames.  OCR is optional; full-width/height
separators and edge texture provide the offline fallback.  Coordinates are pixels unless a function explicitly says
they are normalised.
"""

from __future__ import annotations

import functools
import os
import re
import shutil
from collections.abc import Callable, Sequence
from math import ceil
from typing import Any

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

CHROME_TOP_MAX = 0.20
CHROME_BOTTOM_MAX = 0.14
CHROME_SIDE_MAX = 0.12
MIN_CONTENT_SHARE = 0.55
SCAN_W = 640
INITIAL_PICK_W = 960
GRID = (17, 11)
SIDES = ("left", "top", "right", "bottom")
READABILITY_MARGIN = 1.15
MAX_ZOOM_EVALUATIONS = 6
CHROME_WORD = re.compile(
    r"(?:https?://|www\.|localhost|new\s+tab|address|bookmarks?|extensions?|file|edit|view|history|window|help|downloads?)",
    re.I,
)
BROWSER_WORD = re.compile(
    r"(?:https?://|www\.|localhost|new\s+tab|\baddress\b|\bbookmarks?\b|\bextensions?\b|\bhistory\b|\bdownloads?\b)", re.I
)
MENU_WORD = re.compile(r"^\W*(?:file|edit|view|window|help)\W*$", re.I)  # any desktop program's own menu bar has these
CLOCK = re.compile(r"^(?:[01]?\d|2[0-3]):[0-5]\d(?:\s*[ap]m)?$", re.I)
SYSTEM_READOUT = re.compile(
    r"(?:\b(?:cpu|gpu|ram|memory|mem|disk|swap|uptime|load)\b|\b\d+(?:\.\d+)?\s*(?:gb|mb|mhz|ghz)\b)", re.I
)


def main_role(ingest: dict, layout: str, source: str) -> str:
    """A separate camera file assigns the main input to the screen. ``layout = "pip"`` without one falls back to a
    single picture, and one recording often mixes full-frame camera and screen: its pieces are then measured
    (``screen_evidence``) unless ``screen.source`` says which it is."""
    return "screen" if ingest.get("cam") else source


def screen_evidence(first: Image.Image, second: Image.Image) -> dict:
    """Compare two nearby native frames. Scaling before this test erases single-pixel steps.

    Sample scanlines in both directions. A hard step has quiet neighbours on both sides.
    Count it only if both levels recur exactly, so frozen featureless blocks contribute
    no edge evidence. A player can have moving video everywhere except its transport bar.
    """
    a, b = (np.asarray(im.convert("L")) for im in (first, second))
    if a.shape != b.shape or min(a.shape) < 16:
        return {}
    same = a == b
    still = float(same.mean())

    def scan(pixels: np.ndarray, fixed: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        # Keep adjacent pixels along each sampled line, even on a 4K source.
        step = max(1, len(pixels) // 480)
        delta = np.abs(np.diff(pixels[::step].astype(np.int16)))
        left, middle, right = delta[:, :-2], delta[:, 1:-1], delta[:, 2:]
        flat = (left == 0) & (middle == 0) & (right == 0)
        hard = (left <= 5) & (middle >= 24) & (right <= 5)
        stable = hard & fixed[::step, 1:-2] & fixed[::step, 2:-1]
        return flat, stable, fixed[::step, 1:-2]

    horizontal, x_edges, _ = scan(a, same)
    vertical, y_edges, fixed = scan(a.T, same.T)
    uniform = float(min(horizontal.mean(), vertical.mean()))
    density = float((x_edges.mean() + y_edges.mean()) / 2)
    # In the vertical scans, look for both edges of a long horizontal progress
    # track and an exactly still, flat control strip around it.
    start = int(0.85 * vertical.shape[1])
    support = y_edges[:, start:].mean(axis=0)
    rail = float(np.partition(support, -2)[-2])
    strip = float((vertical[:, start:] & fixed[:, start:]).mean())
    # Each path needs all its cues. Scores are ratios to the limiting threshold.
    desktop = min(still / 0.65, uniform / 0.40, density / 0.0008)
    # A dark, nearly empty app has few edges, but it is far stiller and flatter than any camera picture.
    sparse = min(still / 0.90, uniform / 0.70, density / 0.0004)
    player = min(rail / 0.55, strip / 0.25)
    score = max(desktop, sparse, player)
    if score < 1 and still >= 0.90 and uniform >= 0.90 and sum(ln["glyphs"] for ln in text_lines(first)) >= MIN_PAGE_GLYPHS:
        score = 1.0  # a page with little on it, or a 4K one: too few hard edges, but flat, still and with lines of text
    return {
        "still": still,
        "uniform": uniform,
        "stable_edges": density,
        "rail": rail,
        "strip": strip,
        "score": score,
        "screen": score >= 1,
    }


@functools.cache
def tesseract_available() -> bool:
    if not shutil.which("tesseract"):
        return False
    try:
        import pytesseract  # noqa: F401, PLC0415
    except ImportError:
        return False
    return True


def one_thread_tesseract() -> Any:
    """``pytesseract`` whose child processes use one thread. Tesseract's own threads read the same words from a frame
    for three to five times the processor time, and wait for each other when the processor is shared."""
    import pytesseract  # noqa: PLC0415

    pytesseract.pytesseract.environ = {**os.environ, "OMP_THREAD_LIMIT": "1"}  # only for the programs it starts
    return pytesseract


def ocr_boxes(img: Image.Image, available: Callable[[], bool] = tesseract_available) -> tuple[list[dict[str, Any]], str]:
    """Tesseract words as pixel boxes, or an empty heuristic result without the optional OCR stack."""
    if not available():
        return [], "heuristic"
    try:
        pytesseract = one_thread_tesseract()
        d = pytesseract.image_to_data(img.convert("RGB"), output_type=pytesseract.Output.DICT, config="--psm 11")
    except Exception:  # noqa: BLE001 - a missing language pack/broken binary degrades to geometry
        return [], "heuristic"
    out = []
    for i, raw in enumerate(d.get("text") or []):
        text = " ".join(str(raw).split())
        try:
            conf = float(d["conf"][i])
        except (KeyError, IndexError, TypeError, ValueError):
            conf = -1.0
        if not text or conf < 20:
            continue
        out.append(
            {
                "text": text,
                "box": [int(d["left"][i]), int(d["top"][i]), int(d["width"][i]), int(d["height"][i])],
                "confidence": round(conf, 1),
            }
        )
    return out, "tesseract"


def proxy(img: Image.Image) -> tuple[np.ndarray, float]:
    w, h = img.size
    scale = min(1.0, SCAN_W / max(1, w))
    size = (max(2, round(w * scale)), max(2, round(h * scale)))
    return np.asarray(img.convert("L").resize(size, Image.Resampling.BOX), np.float32), scale


def edge_map(gray: np.ndarray) -> np.ndarray:
    gx = ndi.sobel(gray, axis=1, mode="reflect")
    gy = ndi.sobel(gray, axis=0, mode="reflect")
    return np.hypot(gx, gy)


def _band_boundary(gray: np.ndarray, top: bool) -> tuple[int, float]:
    """Likely horizontal content boundary and its score, or the image edge and zero."""
    h, _w = gray.shape
    limit = max(2, round(h * (CHROME_TOP_MAX if top else CHROME_BOTTOM_MAX)))
    if top:
        lo, hi = max(2, round(0.025 * h)), limit
        rows = range(lo, hi)
    else:
        lo, hi = h - limit, min(h - 2, round(0.985 * h))
        rows = range(lo, hi)
    if hi <= lo:
        return (0 if top else h), 0.0
    step = np.mean(np.abs(np.diff(gray, axis=0)), axis=1)
    edge = edge_map(gray)
    best: tuple[float, int] | None = None
    for y in rows:
        a, b = (0, y) if top else (y, h)
        band = edge[a:b]
        if band.size == 0:
            continue
        texture = float((band > 45).mean())
        line = float(step[min(y, len(step) - 1)])
        score = line * (0.35 + min(texture, 0.20) * 4.0)
        if best is None or score > best[0]:
            best = (score, y)
    # A test pattern or page content has plenty of ordinary row edges; an actual chrome separator is much stronger.
    # OCR below can still establish a band when its visual separator is subtle.
    if best is None or best[0] < 24.0:
        return (0 if top else h), 0.0
    return best[1], best[0]


def _side_boundary(gray: np.ndarray, left: bool) -> tuple[int, float]:
    """Likely vertical taskbar/window border and score, or the image edge and zero."""
    h, w = gray.shape
    limit = max(2, round(w * CHROME_SIDE_MAX))
    if left:
        lo, hi, cols = max(2, round(0.01 * w)), limit, range(max(2, round(0.01 * w)), limit)
    else:
        lo, hi, cols = w - limit, min(w - 2, round(0.99 * w)), range(w - limit, min(w - 2, round(0.99 * w)))
    if hi <= lo:
        return (0 if left else w), 0.0
    core_y = slice(round(h * 0.20), max(round(h * 0.80), round(h * 0.20) + 1))
    step = np.mean(np.abs(np.diff(gray[core_y], axis=1)), axis=0)
    edge = edge_map(gray)
    best: tuple[float, int] | None = None
    for x in cols:
        a, b = (0, x) if left else (x, w)
        band = edge[core_y, a:b]
        if band.size == 0:
            continue
        texture = float((band > 45).mean())
        if texture < 0.012:
            continue
        line = float(step[min(x, len(step) - 1)])
        score = line * (0.25 + min(texture, 0.24) * 3.5)
        if best is None or score > best[0]:
            best = (score, x)
    # Side taskbars are uncommon; demand stronger evidence than a top browser separator.
    if best is None or best[0] < 8.0:
        return (0 if left else w), 0.0
    return best[1], best[0]


def chrome_bounds(img: Image.Image, boxes: list[dict] | None = None) -> dict[str, Any]:
    """Content rectangle and evidence for browser/window chrome and OS taskbars."""
    gray, scale = proxy(img)
    h, w = gray.shape
    (top, top_score), (bottom, bottom_score) = _band_boundary(gray, True), _band_boundary(gray, False)
    (left, left_score), (right, right_score) = _side_boundary(gray, True), _side_boundary(gray, False)
    words = boxes or []
    ocr_hits = []
    named = set()
    top_names = _top_names(words, img.height, top / scale if top_score else 0.0)
    for word in words:
        x, y, bw, bh = word["box"]
        text = str(word.get("text") or "")
        edge_y = y + bh / 2
        edge_x = x + bw / 2
        hit_top = any(word is name for name in top_names)
        hit_bottom = edge_y >= img.height * (1 - CHROME_BOTTOM_MAX) and bool(CLOCK.match(text.strip()))
        hit_left = edge_x <= img.width * CHROME_SIDE_MAX and bool(CLOCK.match(text.strip()))
        hit_right = edge_x >= img.width * (1 - CHROME_SIDE_MAX) and bool(CLOCK.match(text.strip()))
        if hit_top or hit_bottom or hit_left or hit_right:
            ocr_hits.append(text)
            named |= {n for n, hit in zip(SIDES, (hit_left, hit_top, hit_right, hit_bottom)) if hit}
            if hit_top:
                top = max(top, round((y + bh + 4) * scale))
                top_score = max(top_score, 20.0)
            if hit_bottom:
                bottom = min(bottom, round((y - 4) * scale))
                bottom_score = max(bottom_score, 20.0)
            if hit_left:
                left = max(left, round((x + bw + 4) * scale))
                left_score = max(left_score, 20.0)
            if hit_right:
                right = min(right, round((x - 4) * scale))
                right_score = max(right_score, 20.0)
    if bottom - top < MIN_CONTENT_SHARE * h:
        top, bottom, top_score, bottom_score = 0, h, 0.0, 0.0
    if right - left < MIN_CONTENT_SHARE * w:
        left, right, left_score, right_score = 0, w, 0.0, 0.0
    # A band that carries the recorded program's own words is its menu, toolbar or status line, not a browser's.
    if "top" not in named and _own_band(words, (0, 0, img.width, max(top / scale, img.height / 10))):
        top, top_score = 0, 0.0
    if "bottom" not in named and _own_band(words, (0, min(bottom / scale, img.height * 0.9), img.width, img.height)):
        bottom, bottom_score = h, 0.0
    if "left" not in named and _own_band(words, (0, 0, max(left / scale, img.width / 14), img.height)):
        left, left_score = 0, 0.0
    if "right" not in named and _own_band(words, (min(right / scale, img.width * 13 / 14), 0, img.width, img.height)):
        right, right_score = w, 0.0
    rect = [round(left / scale), round(top / scale), round((right - left) / scale), round((bottom - top) / scale)]
    return {
        "content": rect,
        "top_px": rect[1],
        "bottom_px": max(0, img.height - rect[1] - rect[3]),
        "left_px": rect[0],
        "right_px": max(0, img.width - rect[0] - rect[2]),
        "scores": {
            "top": round(top_score, 3),
            "bottom": round(bottom_score, 3),
            "left": round(left_score, 3),
            "right": round(right_score, 3),
        },
        "ocr_hits": ocr_hits,
        "named": sorted(named),
    }


def median_chrome_bounds(frames: Sequence[Image.Image], boxes: Sequence[list[dict]] | None = None) -> dict[str, Any]:
    """One stable content rectangle for a screen rush from per-frame detections (median, with majority support)."""
    if not frames:
        return {"content": [0, 0, 0, 0], "samples": 0, "detected": False, "bands": {}}
    rows = [chrome_bounds(frame, boxes[i] if boxes and i < len(boxes) else None) for i, frame in enumerate(frames)]
    fw, fh = frames[0].size
    sides = {
        "left": [r["left_px"] for r in rows],
        "top": [r["top_px"] for r in rows],
        "right": [r["right_px"] for r in rows],
        "bottom": [r["bottom_px"] for r in rows],
    }
    # A band must recur in at least half the samples. This rejects ordinary page separators and scene edges.
    cutoffs = {"left": fw * 0.008, "right": fw * 0.008, "top": fh * 0.012, "bottom": fh * 0.012}
    med: dict[str, int] = {}
    support: dict[str, int] = {}
    for name, values in sides.items():
        present = [int(v) for v in values if v >= cutoffs[name]]
        support[name] = len(present)
        med[name] = int(round(float(np.median(present)))) if 2 * len(present) >= len(frames) and present else 0
    left, top, right, bottom = med["left"], med["top"], med["right"], med["bottom"]
    if fw - left - right < MIN_CONTENT_SHARE * fw:
        left = right = 0
    if fh - top - bottom < MIN_CONTENT_SHARE * fh:
        top = bottom = 0
    return {
        "content": [left, top, fw - left - right, fh - top - bottom],
        "samples": len(frames),
        "detected": any((left, top, right, bottom)),
        "bands": {name: {"px": med[name], "support": support[name]} for name in sides},
        "ocr_hits": sorted({hit for row in rows for hit in row["ocr_hits"]}),
        "named": [n for n in SIDES if 2 * sum(n in row["named"] for row in rows) >= len(frames) and med[n]],
    }


def integral(a: np.ndarray) -> np.ndarray:
    return np.pad(a.cumsum(0).cumsum(1), ((1, 0), (1, 0)))


def window_sum(ii: np.ndarray, x: int, y: int, w: int, h: int) -> float:
    return float(ii[y + h, x + w] - ii[y, x + w] - ii[y + h, x] + ii[y, x])


def contains(box: Sequence[int | float], crop: Sequence[int | float]) -> bool:
    x, y, w, h = box
    cx, cy, cw, ch = crop
    return x + w / 2 >= cx and x + w / 2 <= cx + cw and y + h / 2 >= cy and y + h / 2 <= cy + ch


def chrome_present(
    img: Image.Image, boxes: list[dict] | None = None, *, reject_system_readouts: bool = True
) -> tuple[bool, list[str]]:
    """Whether a proposed crop still contains recognisable OS/browser chrome."""
    boxes = boxes if boxes is not None else ocr_boxes(img)[0]
    reasons = []
    top = [(word["box"], str(word.get("text") or "").strip()) for word in boxes]
    top = [(box, text) for box, text in top if box[1] + box[3] / 2 < img.height * 0.20]
    system_bar = _system_bar(boxes, img.height * 0.20)
    reasons += [f"browser text: {t}" for _box, t in top if CHROME_WORD.search(t) and (system_bar or not _program_word(t))]
    for word in boxes:
        x, y, w, h = word["box"]
        text = str(word.get("text") or "").strip()
        if y + h / 2 > img.height * 0.86 and CLOCK.match(text):
            reasons.append(f"OS clock: {text}")
        if (x + w / 2 < img.width * 0.12 or x + w / 2 > img.width * 0.88) and CLOCK.match(text):
            reasons.append(f"OS side clock: {text}")
        if reject_system_readouts and SYSTEM_READOUT.search(text):
            reasons.append(f"system readout: {text}")
    gray, _ = proxy(img)
    edge = edge_map(gray)
    gh, gw = max(2, gray.shape[0] // 10), max(2, gray.shape[1] // 14)
    bands = (
        ("top UI strip", edge[:gh], (0, 0, img.width, img.height * gh / gray.shape[0])),
        ("bottom UI strip", edge[-gh:], (0, img.height * (1 - gh / gray.shape[0]), img.width, img.height)),
        ("left UI strip", edge[:, :gw], (0, 0, img.width * gw / gray.shape[1], img.height)),
        ("right UI strip", edge[:, -gw:], (img.width * (1 - gw / gray.shape[1]), 0, img.width, img.height)),
    )
    for name, band, area in bands:
        axis = 1 if name.startswith(("top", "bottom")) else 0
        busy = band.size and float((band > 55).mean()) > 0.28 and float(np.std(band.mean(axis))) > 10
        if busy and len(_app_words(boxes, area, menus=not system_bar)) < APP_STRIP_WORDS:
            reasons.append(name)
    return bool(reasons), reasons


def _system_bar(boxes: Sequence[dict], below: float) -> bool:
    """Whether the bar in the top ``below`` pixels is the system's or a browser's. "File Edit View Help" alone is the
    recorded program's own menu bar: the system's comes with a clock or browser words."""
    top = [str(b.get("text") or "").strip() for b in boxes if b["box"][1] + b["box"][3] / 2 < below]
    return any(CLOCK.match(t) or (CHROME_WORD.search(t) and not _program_word(t)) for t in top)


def _top_names(words: Sequence[dict], height: int, separator: float) -> list[dict]:
    """The words that name a browser or system bar at the top. An address, a browser menu or a clock names it; the menu
    names every program has ("File", "Edit") count only beside one of those, on the first line. The bar is one block:
    a word below its ``separator`` line, or far under the last one that counted, belongs to the page."""
    rows = sorted((w for w in words if w["box"][1] + w["box"][3] / 2 <= height * CHROME_TOP_MAX), key=lambda w: w["box"][1])
    if not _system_bar(rows, height * CHROME_TOP_MAX):
        return []
    named, end = [], 0.0
    limit = separator if any(_names_bar(w, height) and w["box"][1] < separator for w in rows) else height * CHROME_TOP_MAX
    for w in rows:
        if _names_bar(w, height) and w["box"][1] < limit and w["box"][1] <= end + height * 0.06:
            named.append(w)
            end = max(end, w["box"][1] + w["box"][3])
    return named


def _names_bar(word: dict, height: int) -> bool:
    text = str(word.get("text") or "").strip()
    first_line = word["box"][1] + word["box"][3] / 2 <= height * 0.05
    return bool(BROWSER_WORD.search(text)) or (first_line and bool(MENU_WORD.match(text) or CLOCK.match(text)))


def _own_band(boxes: list[dict], area: tuple[float, float, float, float]) -> bool:
    return len(_app_words(boxes, area, menus=True)) >= APP_STRIP_WORDS


def _program_word(text: str) -> bool:
    """A menu name every desktop program uses, or a longer label that only contains one ("Viewport", "UVEditing")."""
    return bool(MENU_WORD.match(text)) or not BROWSER_WORD.search(text)


APP_STRIP_WORDS = 2  # app words that make a busy edge strip the app's own navigation, not OS chrome


def _app_words(boxes: list[dict], area: tuple[float, float, float, float], *, menus: bool = False) -> list[str]:
    """Words centred in ``area`` (x0, y0, x1, y1 in pixels) that are not chrome: a nav label or tab name, as opposed
    to a clock, a browser or menu word, or a system readout. A busy strip with app words in it is the recorded app's
    own side nav or tab bar; a dock or taskbar strip carries icons, a clock and OS words (#475). ``menus`` counts the
    menu names too (the program's own menu bar)."""
    x0, y0, x1, y1 = area
    out = []
    for word in boxes:
        x, y, w, h = word["box"]
        text = str(word.get("text") or "").strip()
        if not (x0 <= x + w / 2 <= x1 and y0 <= y + h / 2 <= y1) or sum(c.isalpha() for c in text) < 3:
            continue
        chrome = CHROME_WORD.search(text) and not (menus and _program_word(text))
        if not (chrome or CLOCK.match(text) or SYSTEM_READOUT.search(text)):
            out.append(text)
    return out


MIN_FILL = 0.02  # a screen crop with less than this share of non-flat pixels is empty canvas: never planned (#468)
FLAT_STEP = 6.0  # a pixel whose 3x3 neighbourhood spans more than this (luma 0..255) is not flat


def content_fill(frame: Image.Image, region: Sequence[int | float]) -> float:
    """The share of ``region`` (``[x, y, w, h]`` in ``frame`` pixels, clamped to the frame) that holds content: pixels
    whose 3x3 neighbourhood is not flat (luma range over ``FLAT_STEP``). 0.0 for an empty or blank region."""
    gray = np.asarray(frame.convert("L"), np.float32)
    x, y, w, h = (round(float(v)) for v in region)
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(gray.shape[1], x + w), min(gray.shape[0], y + h)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    sub = gray[max(0, y0 - 1) : y1 + 1, max(0, x0 - 1) : x1 + 1]
    spread = ndi.maximum_filter(sub, size=3) - ndi.minimum_filter(sub, size=3)
    inner = spread[y0 - max(0, y0 - 1) :, x0 - max(0, x0 - 1) :][: y1 - y0, : x1 - x0]
    return round(float((inner > FLAT_STEP).mean()), 6)


SNAP_SHARE = 0.08  # a screen view's edges move at most this share of its size to reach an empty gutter (#484)


def _non_flat(frame: Image.Image) -> np.ndarray:
    gray = np.asarray(frame.convert("L"), np.float32)
    return (ndi.maximum_filter(gray, size=3) - ndi.minimum_filter(gray, size=3)) > FLAT_STEP


def cut_text(frame: Image.Image, region: Sequence[int | float], mask: np.ndarray | None = None) -> float:
    """The share of the four edge lines of ``region`` that run through content (non-flat pixels, as ``content_fill``
    counts them): 0.0 when every edge lies in an empty gutter, so the crop cuts through no text."""
    m = _non_flat(frame) if mask is None else mask
    x, y, w, h = (round(float(v)) for v in region)
    x, y = max(0, x), max(0, y)
    w, h = min(m.shape[1] - x, w), min(m.shape[0] - y, h)
    if w < 1 or h < 1:
        return 0.0
    hit = int(m[y, x : x + w].sum() + m[y + h - 1, x : x + w].sum() + m[y : y + h, x].sum() + m[y : y + h, x + w - 1].sum())
    return round(hit / (2 * (w + h)), 6)


def snap_view(frame: Image.Image, region: Sequence[int | float], bounds: Sequence[int | float] | None = None) -> list[int]:
    """Move a crop ``[x, y, w, h]`` (same size) by at most ``SNAP_SHARE`` of its size so its edges lie in empty gutters
    instead of cutting through text (#484): per axis the position whose two edge lines cross the fewest non-flat
    pixels, the nearest one on a tie; kept inside ``bounds`` (default the frame). A crop already clean is kept exactly."""
    m = _non_flat(frame)
    x, y, w, h = (round(float(v)) for v in region)
    bx, by, bw, bh = (round(float(v)) for v in (bounds or (0, 0, m.shape[1], m.shape[0])))
    lo_x, hi_x = max(bx, x - round(SNAP_SHARE * w)), min(bx + bw - w, x + round(SNAP_SHARE * w))
    lo_y, hi_y = max(by, y - round(SNAP_SHARE * h)), min(by + bh - h, y + round(SNAP_SHARE * h))
    if w < 2 or h < 2 or cut_text(frame, [x, y, w, h], m) == 0.0:
        return [x, y, w, h]
    cols, rows = np.cumsum(np.pad(m, ((1, 0), (0, 0))), axis=0), np.cumsum(np.pad(m, ((0, 0), (1, 0))), axis=1)

    def col(c: int, top: int) -> int:  # non-flat pixels of column c over rows top..top+h-1
        return int(cols[top + h, c] - cols[top, c])

    def row(r: int, left: int) -> int:
        return int(rows[r, left + w] - rows[r, left])

    for _ in range(2):  # x with the current y, then y with that x, once more each so the two settle together
        if lo_x <= hi_x:
            x = min(range(lo_x, hi_x + 1), key=lambda nx: (col(nx, y) + col(nx + w - 1, y), abs(nx - round(float(region[0])))))
        if lo_y <= hi_y:
            y = min(range(lo_y, hi_y + 1), key=lambda ny: (row(ny, x) + row(ny + h - 1, x), abs(ny - round(float(region[1])))))
    return [int(x), int(y), w, h]


def _fit_window(content: Sequence[int], zoom: float, aspect: float, frame_size: tuple[int, int] | None = None) -> tuple[int, int]:
    _cx, _cy, cw, ch = (int(v) for v in content)
    fw = frame_size[0] if frame_size else cw
    target_w = min(cw, max(8, round(fw / max(1.0, zoom))))
    target_h = max(8, round(target_w / aspect))
    if target_h > ch:
        target_h = ch
        target_w = min(cw, max(8, round(target_h * aspect)))
    return target_w, target_h


def _detail_coverage(edge: np.ndarray) -> np.ndarray:
    """Broad non-empty areas from the edge map, excluding isolated faint grid dots."""
    strong = edge > 32.0
    labels, count = ndi.label(strong)
    for label, sl in enumerate(ndi.find_objects(labels, count), 1):
        if sl is None:
            continue
        h, w = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
        component = labels[sl] == label
        if h <= 4 and w <= 4 and int(component.sum()) <= 8:
            strong[sl][component] = False
    radius = max(3, round(min(edge.shape) / 90))
    return ndi.maximum_filter(strong, size=2 * radius + 1).astype(np.float32)


def _cut_words(boxes: Sequence[dict], crop: Sequence[int]) -> int:
    x, y, w, h = crop
    right, bottom = x + w, y + h
    cuts = 0
    for word in boxes:
        bx, by, bw, bh = (float(v) for v in word["box"])
        if bx < right and bx + bw > x and by < bottom and by + bh > y:
            cuts += int(bx < x < bx + bw or bx < right < bx + bw or by < y < by + bh or by < bottom < by + bh)
    return cuts


def _border_cut_share(
    edge: np.ndarray, crop: Sequence[int], maps: tuple[np.ndarray, np.ndarray] | None = None, n_labels: int | None = None
) -> float:
    """Share of a crop's inner border occupied by strong edges or detail continuing outside it."""
    x, y, w, h = (int(v) for v in crop)
    depth = max(2, round(min(w, h) * 0.008))
    if maps is None:
        strong = edge > 40.0
        labels, _count = ndi.label(ndi.binary_dilation(strong, iterations=1))
    else:
        strong, labels = maps
    cut = np.zeros((h, w), bool)
    cut[:depth] |= strong[y : y + depth, x : x + w]
    cut[-depth:] |= strong[y + h - depth : y + h, x : x + w]
    cut[:, :depth] |= strong[y : y + h, x : x + depth]
    cut[:, -depth:] |= strong[y : y + h, x + w - depth : x + w]

    sides = (
        (labels[y : y + depth, x : x + w], labels[max(0, y - depth) : y, x : x + w], (slice(0, depth), slice(None))),
        (
            labels[y + h - depth : y + h, x : x + w],
            labels[y + h : min(edge.shape[0], y + h + depth), x : x + w],
            (slice(h - depth, h), slice(None)),
        ),
        (labels[y : y + h, x : x + depth], labels[y : y + h, max(0, x - depth) : x], (slice(None), slice(0, depth))),
        (
            labels[y : y + h, x + w - depth : x + w],
            labels[y : y + h, x + w : min(edge.shape[1], x + w + depth)],
            (slice(None), slice(w - depth, w)),
        ),
    )
    count = int(labels.max(initial=0)) + 1 if n_labels is None else n_labels
    for inside, outside, dst in sides:
        # by label number, not np.unique / np.isin: this runs for thousands of candidate crops per sample
        there, crossing = np.zeros(count, bool), np.zeros(count, bool)
        there[outside.ravel()] = True
        crossing[inside.ravel()] = True
        crossing &= there
        crossing[0] = False
        if crossing.any():
            cut[dst] |= crossing[inside]
    border_pixels = max(1, 2 * depth * (w + h) - 4 * depth * depth)
    if min(w, h) > 2 * depth:  # nothing is marked inside the border
        middle = cut[depth:-depth]
        marked = (cut[:depth], cut[-depth:], middle[:, :depth], middle[:, -depth:])
        return float(sum(int(np.count_nonzero(m)) for m in marked) / border_pixels)
    return float(cut.sum() / border_pixels)


def _nested_safe_window(
    crop: list[int],
    first: Sequence[int],
    boxes: Sequence[dict],
    edge: np.ndarray,
    gray: np.ndarray,
    score_at: Callable[[int, int], float],
    border_at: Callable[[Sequence[int]], float],
    overlay_at: Callable[[Sequence[int]], float],
) -> tuple[list[int], float]:
    """Shift a tighter crop by at most 8% of the first pick, preferring intact words and object borders."""
    x, y, w, h = crop
    fx, fy, fw, fh = (int(v) for v in first)
    x_limit, y_limit = max(2, round(fw * 0.08)), max(2, round(fh * 0.08))
    xmin, xmax = max(0, fx - x_limit), min(edge.shape[1] - w, fx + fw - w + x_limit)
    ymin, ymax = max(0, fy - y_limit), min(edge.shape[0] - h, fy + fh - h + y_limit)
    x_candidates = {x + round(x_limit * step / 4) for step in range(-4, 5)}
    y_candidates = {y + round(y_limit * step / 4) for step in range(-4, 5)}
    x_candidates.update(np.linspace(xmin, xmax, GRID[0]).round().astype(int))
    y_candidates.update(np.linspace(ymin, ymax, GRID[1]).round().astype(int))
    margin = max(2, round(min(w, h) * 0.006))
    for word in boxes:
        bx, by, bw, bh = (int(v) for v in word["box"])
        if by < y + h and by + bh > y:
            x_candidates.update((bx - margin, bx + bw + margin, bx - margin - w, bx + bw + margin - w))
        if bx < x + w and bx + bw > x:
            y_candidates.update((by - margin, by + bh + margin, by - margin - h, by + bh + margin - h))
    candidates = []
    col_strength = np.mean(edge > 40.0, axis=0)
    row_strength = np.mean(edge > 40.0, axis=1)
    for values, candidates_set, lo, hi, offset in (
        (col_strength, x_candidates, xmin, xmax, 0),
        (col_strength, x_candidates, xmin + w, xmax + w, -w),
        (row_strength, y_candidates, ymin, ymax, 0),
        (row_strength, y_candidates, ymin + h, ymax + h, -h),
    ):
        lo, hi = max(0, lo), min(len(values) - 1, hi)
        if hi >= lo:
            peaks = sorted(range(lo, hi + 1), key=lambda pos: float(values[pos]), reverse=True)
            chosen: list[int] = []
            for peak in peaks:
                if values[peak] < 0.18 or any(abs(peak - other) < 6 for other in chosen):
                    continue
                candidates_set.add(peak + offset)
                chosen.append(peak)
                if len(chosen) == 12:
                    break
    spots = sorted(  # once each: clamping puts many candidates on the same spot
        {(min(xmax, max(xmin, nx)), min(ymax, max(ymin, ny))) for nx in x_candidates for ny in y_candidates}
    )
    # the order below is by cut words, then by what lies under the overlay: only the spots that tie there need a score
    cheap = [(_cut_words(boxes, [nx, ny, w, h]), round(overlay_at([nx, ny, w, h]), 6)) for nx, ny in spots]
    fewest = min(cheap)
    for (nx, ny), (cuts, overlay) in zip(spots, cheap, strict=True):
        if (cuts, overlay) != fewest:
            continue
        boundary_alignment = max(
            float(col_strength[nx]),
            float(col_strength[min(edge.shape[1] - 1, nx + w)]),
            float(row_strength[ny]),
            float(row_strength[min(edge.shape[0] - 1, ny + h)]),
        )
        candidates.append(
            (
                cuts,
                overlay,
                -score_at(nx, ny),
                round(border_at([nx, ny, w, h]), 6),
                -round(boundary_alignment, 6),
                abs(nx - x) + abs(ny - y),
                nx,
                ny,
            )
        )
    _cuts, _overlay, neg_score, _border, _alignment, _shift, x, y = min(candidates)
    # When a long panel edge is available, finish on it instead of a few pixels inside the panel. The border metric
    # still accounts for the line itself; this snap distinguishes an intact outline from cutting the card body.
    snap_x = []
    for nx in range(xmin, xmax + 1):
        strengths = (
            float(np.mean(edge[y : y + h, nx] > 40.0)),
            float(np.mean(edge[y : y + h, min(edge.shape[1] - 1, nx + w)] > 40.0)),
        )
        region = [nx, y, w, h]
        if max(strengths) >= 0.35 and _cut_words(boxes, region) <= _cuts and overlay_at(region) <= _overlay + 1e-6:
            band = max(2, round(w * 0.012))
            left = gray[y : y + h, max(0, nx - band) : max(1, nx - 1)]
            right = gray[y : y + h, min(gray.shape[1] - 1, nx + 1) : min(gray.shape[1], nx + band)]
            left_mean, right_mean = (float(left.mean()), float(right.mean())) if left.size and right.size else (0.0, 0.0)
            contrast = abs(left_mean - right_mean)
            panel_boundary = contrast - 0.5 * min(left_mean, right_mean)
            snap_x.append((-panel_boundary, -max(strengths), abs(nx - x), nx))
    if snap_x:
        x = min(snap_x)[3]
        neg_score = -score_at(x, y)
    return [x, y, w, h], -neg_score


def select_salient_region(
    frame: Image.Image,
    content: Sequence[int],
    zoom: float,
    *,
    boxes: list[dict] | None = None,
    terms: Sequence[str] = (),
    changed: np.ndarray | None = None,
    overlay_box: Sequence[float] | None = None,
    aspect: float | None = None,
) -> dict[str, Any]:
    """Choose a readable crop from edges, changed pixels, cursor-like detail and transcript-matching OCR words.

    ``overlay_box`` is normalised in the output crop. A candidate loses the salience that would land under it.
    """
    rgb = frame.convert("RGB")
    gray = np.asarray(rgb.convert("L"), np.float32)
    boxes = boxes or []
    aspect = float(aspect or frame.width / max(1, frame.height))
    cx, cy, cw, ch = (int(v) for v in content)
    tw, th = _fit_window(content, float(zoom), aspect, frame.size)
    edge = edge_map(gray)
    density = ndi.uniform_filter(np.clip(edge, 0, 160), size=(max(3, frame.height // 90), max(3, frame.width // 160)))
    sal = density + 0.25 * ndi.uniform_filter(np.abs(gray - ndi.uniform_filter(gray, 11)), size=5)
    if changed is not None and changed.shape == gray.shape:
        sal += 150.0 * ndi.gaussian_filter(np.clip(changed.astype(np.float32), 0, 1), max(2, frame.height / 180))
    local = np.abs(gray - ndi.uniform_filter(gray, size=15))
    sal += 0.18 * np.clip(local - 45, 0, 120)  # a small high-contrast island is often the pointer
    wanted = {re.sub(r"\W+", "", str(t)).casefold() for t in terms if len(str(t)) >= 3}
    wanted.discard("")
    forbidden = []
    for word in boxes:
        x, y, w, h = (int(v) for v in word["box"])
        if y < cy or y + h > cy + ch or x < cx or x + w > cx + cw:
            continue
        text = str(word.get("text") or "")
        if SYSTEM_READOUT.search(text):
            forbidden.append(word)
            sal[max(cy, y - 8) : min(cy + ch, y + h + 8), max(cx, x - 12) : min(cx + cw, x + w + 12)] -= 180
            continue
        token = re.sub(r"\W+", "", text).casefold()
        lift = 125 if token in wanted else 55
        sal[max(cy, y - 3) : min(cy + ch, y + h + 3), max(cx, x - 3) : min(cx + cw, x + w + 3)] += lift
    ii = integral(sal)
    xs = np.linspace(cx, max(cx, cx + cw - tw), GRID[0]).round().astype(int)
    ys = np.linspace(cy, max(cy, cy + ch - th), GRID[1]).round().astype(int)

    best: tuple[float, int, int] | None = None
    for y in sorted(set(ys)):
        for x in sorted(set(xs)):
            score = window_sum(ii, x, y, tw, th) / max(1, tw * th)
            inside = [w for w in boxes if w not in forbidden and contains(w["box"], [x, y, tw, th])]
            score += min(len(inside), 12) * 1.8
            score -= sum(contains(w["box"], [x, y, tw, th]) for w in forbidden) * 60.0
            matched = sum(re.sub(r"\W+", "", str(w.get("text") or "")).casefold() in wanted for w in inside)
            score += matched * 18.0
            if overlay_box:
                ox, oy, ow, oh = (float(v) for v in overlay_box)
                sx, sy, sw, sh = x + ox * tw, y + oy * th, ow * tw, oh * th
                covered = window_sum(ii, round(sx), round(sy), max(1, round(sw)), max(1, round(sh))) / max(1, sw * sh)
                score -= max(0.0, covered) * 0.65
                score -= 25.0 * sum(contains(w["box"], [sx, sy, sw, sh]) for w in inside)
            key = (score, -y, -x)
            if best is None or key > (best[0], -best[2], -best[1]):
                best = (score, x, y)
    assert best is not None
    score, x, y = best
    region = [x, y, tw, th]
    text_heights = sorted(float(w["box"][3]) for w in boxes if contains(w["box"], region) and w not in forbidden)
    line_px = text_heights[len(text_heights) // 2] if text_heights else None
    return {
        "region": region,
        "centre": [round((x + tw / 2) / frame.width, 6), round((y + th / 2) / frame.height, 6)],
        "zoom": round(frame.width / tw, 6),
        "score": round(float(score), 3),
        "ocr_words": sum(contains(w["box"], region) for w in boxes),
        "line_px": None if line_px is None else round(line_px, 3),
    }


def _region_scorer(
    frame: Image.Image,
    boxes: Sequence[dict],
    terms: Sequence[str],
    changed: np.ndarray | None,
    overlay_box: Sequence[float] | None,
    *,
    nested: bool,
) -> tuple[np.ndarray, Callable[[Sequence[int]], float], Callable[[Sequence[int]], float], Callable[[Sequence[int]], float]]:
    """Build the main salience score, adding emptiness and cut-object costs only for nested crops."""
    gray = np.asarray(frame.convert("L"), np.float32)
    edge = edge_map(gray)
    density = ndi.uniform_filter(np.clip(edge, 0, 160), size=(max(3, frame.height // 90), max(3, frame.width // 160)))
    sal = density + 0.25 * ndi.uniform_filter(np.abs(gray - ndi.uniform_filter(gray, 11)), size=5)
    if changed is not None and changed.shape == gray.shape:
        sal += 150.0 * ndi.gaussian_filter(np.clip(changed.astype(np.float32), 0, 1), max(2, frame.height / 180))
    local = np.abs(gray - ndi.uniform_filter(gray, size=15))
    sal += 0.18 * np.clip(local - 45, 0, 120)
    wanted = {re.sub(r"\W+", "", str(t)).casefold() for t in terms if len(str(t)) >= 3}
    wanted.discard("")
    forbidden = []
    for word in boxes:
        x, y, w, h = (int(v) for v in word["box"])
        text = str(word.get("text") or "")
        if SYSTEM_READOUT.search(text):
            forbidden.append(word)
            sal[max(0, y - 8) : min(frame.height, y + h + 8), max(0, x - 12) : min(frame.width, x + w + 12)] -= 180
            continue
        token = re.sub(r"\W+", "", text).casefold()
        lift = 125 if token in wanted else 55
        sal[max(0, y - 3) : min(frame.height, y + h + 3), max(0, x - 3) : min(frame.width, x + w + 3)] += lift
    ii = integral(sal)
    detail_ii = integral(_detail_coverage(edge)) if nested else None
    border_maps = (edge > 40.0, np.empty((0, 0), np.int32))
    if nested:
        # Broad edge coverage joins the internal marks of a card/avatar into one object. If that component has pixels
        # immediately inside and outside a crop edge, the crop is cutting the object even when the exact border falls
        # through its low-texture fill rather than a strong outline pixel.
        components = ndi.binary_fill_holes(ndi.binary_closing(_detail_coverage(edge) > 0, iterations=2))
        border_maps = (border_maps[0], ndi.label(components)[0])

    n_labels = int(border_maps[1].max(initial=0)) + 1
    shares: dict[tuple[int, ...], float] = {}  # the score and the crop's own border check ask for the same crops

    def border_share(region: Sequence[int]) -> float:
        key = tuple(int(v) for v in region)
        if key not in shares:
            shares[key] = _border_cut_share(edge, key, border_maps, n_labels) if nested else _border_cut_share(edge, key)
        return shares[key]

    def overlay_detail_share(region: Sequence[int]) -> float:
        if not overlay_box or detail_ii is None:
            return 0.0
        x, y, w, h = (int(v) for v in region)
        ox, oy, ow, oh = (float(v) for v in overlay_box)
        sx, sy, sw, sh = x + ox * w, y + oy * h, ow * w, oh * h
        return float(window_sum(detail_ii, round(sx), round(sy), max(1, round(sw)), max(1, round(sh))) / max(1, sw * sh))

    def score(region: Sequence[int]) -> float:
        x, y, w, h = (int(v) for v in region)
        value = window_sum(ii, x, y, w, h) / max(1, w * h)
        inside = [word for word in boxes if word not in forbidden and contains(word["box"], region)]
        value += min(len(inside), 12) * 1.8
        value -= sum(contains(word["box"], region) for word in forbidden) * 60.0
        matched = sum(re.sub(r"\W+", "", str(word.get("text") or "")).casefold() in wanted for word in inside)
        value += matched * 18.0
        if nested and detail_ii is not None:
            detail_share = window_sum(detail_ii, x, y, w, h) / max(1, w * h)
            value -= 24.0 * (1.0 - detail_share)
            value -= 80.0 * border_share(region)
        if overlay_box:
            ox, oy, ow, oh = (float(v) for v in overlay_box)
            sx, sy, sw, sh = x + ox * w, y + oy * h, ow * w, oh * h
            covered = window_sum(ii, round(sx), round(sy), max(1, round(sw)), max(1, round(sh))) / max(1, sw * sh)
            value -= max(0.0, covered) * 0.65
            value -= 25.0 * sum(contains(word["box"], [sx, sy, sw, sh]) for word in inside)
            if nested and detail_ii is not None:
                value -= 45.0 * overlay_detail_share(region)
        return float(value)

    return edge, score, border_share, overlay_detail_share


def _select_nested_region(
    frame: Image.Image,
    first: Sequence[int],
    zoom: float,
    *,
    boxes: list[dict],
    terms: Sequence[str],
    changed: np.ndarray | None,
    overlay_box: Sequence[float] | None,
    aspect: float,
) -> dict[str, Any]:
    """Select a tighter crop inside the first pick, with only the final shift allowed 8% beyond it."""
    fx, fy, fw, fh = (int(v) for v in first)
    tw = min(fw, max(8, int(np.ceil(frame.width / max(1.0, zoom)))))
    th = max(8, round(tw / aspect))
    if th > fh:
        th = fh
        tw = min(fw, max(8, int(np.ceil(th * aspect))))
    xs = np.linspace(fx, max(fx, fx + fw - tw), GRID[0]).round().astype(int)
    ys = np.linspace(fy, max(fy, fy + fh - th), GRID[1]).round().astype(int)
    edge, score_region, border_share, overlay_share = _region_scorer(frame, boxes, terms, changed, overlay_box, nested=True)

    def nested_score(region: Sequence[int]) -> float:
        x, y, w, h = (int(v) for v in region)
        displacement = abs((x + w / 2) - (fx + fw / 2)) / max(1, fw) + abs((y + h / 2) - (fy + fh / 2)) / max(1, fh)
        return score_region(region) - 20.0 * displacement

    best: tuple[float, int, int] | None = None
    for y in sorted(set(ys)):
        for x in sorted(set(xs)):
            value = nested_score([x, y, tw, th])
            key = (value, -y, -x)
            if best is None or key > (best[0], -best[2], -best[1]):
                best = (value, x, y)
    assert best is not None
    _value, x, y = best
    region, value = _nested_safe_window(
        [x, y, tw, th],
        first,
        boxes,
        edge,
        np.asarray(frame.convert("L"), np.float32),
        lambda nx, ny: nested_score([nx, ny, tw, th]),
        border_share,
        overlay_share,
    )
    x, y, tw, th = region
    text_heights = sorted(float(word["box"][3]) for word in boxes if contains(word["box"], region))
    line_px = text_heights[len(text_heights) // 2] if text_heights else None
    return {
        "region": region,
        "centre": [round((x + tw / 2) / frame.width, 6), round((y + th / 2) / frame.height, 6)],
        "zoom": round(frame.width / tw, 6),
        "score": round(value, 3),
        "ocr_words": sum(contains(word["box"], region) for word in boxes),
        "line_px": None if line_px is None else round(line_px, 3),
    }


def _rendered_crop(
    frame: Image.Image, region: Sequence[int], output_size: tuple[int, int], boxes: Sequence[dict]
) -> tuple[Image.Image, list[dict]]:
    x, y, w, h = (int(v) for v in region)
    ow, oh = output_size
    # estimated_text_height proxies a rendered frame to SCAN_W for edge components. Resize directly to that
    # effective output scale instead of materialising (and immediately shrinking) a 4K intermediate.
    output_scale = min(1.0, SCAN_W / max(1, ow))
    rw, rh = max(2, round(ow * output_scale)), max(2, round(oh * output_scale))
    image = frame.crop((x, y, x + w, y + h)).resize((rw, rh), Image.Resampling.LANCZOS)
    scaled = []
    for word in boxes:
        bx, by, bw, bh = (float(v) for v in word["box"])
        if not contains(word["box"], region):
            continue
        scaled.append({**word, "box": [(bx - x) * rw / w, (by - y) * rh / h, bw * rw / w, bh * rh / h]})
    return image, scaled


def _content_text_height(crop: Image.Image, boxes: list[dict]) -> tuple[float | None, str]:
    """Use recognised words when necessary, but prefer unrecognised content detail over large toolbar OCR."""
    measured, method = estimated_text_height(crop, boxes)
    if not boxes:
        return measured, method
    pixels = np.asarray(crop.convert("RGB")).copy()
    fill = np.median(pixels.reshape(-1, 3), axis=0).round().astype(np.uint8)
    for word in boxes:
        x, y, w, h = (round(float(v)) for v in word["box"])
        x0, y0 = max(0, x - 2), max(0, y - 2)
        x1, y1 = min(crop.width, x + w + 2), min(crop.height, y + h + 2)
        pixels[y0:y1, x0:x1] = fill
    content_heights = _edge_text_heights(Image.fromarray(pixels))
    # Body copy is normally among the smaller repeated components; the median can instead describe card outlines,
    # chart marks or toolbar labels. A lower quartile still needs repeated evidence but plans for the text users read.
    if len(content_heights) >= 8:
        return float(np.percentile(content_heights, 25)), "edge"
    return measured, method


def select_readable_region(
    frame: Image.Image,
    content: Sequence[int],
    zoom: float,
    max_zoom: float,
    *,
    output_size: tuple[int, int],
    boxes: list[dict] | None = None,
    minimum_text_share: float = 0.012,
    initial_overlay_box: Sequence[float] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Pick exactly as the original selector does, then tighten only within that first region when needed."""
    boxes = boxes or []
    target = minimum_text_share * READABILITY_MARGIN
    current = min(float(max_zoom), max(1.0, float(zoom)))
    result: dict[str, Any] | None = None
    first: list[int] | None = None
    terms = kwargs.get("terms", ())
    changed = kwargs.get("changed")
    overlay_box = kwargs.get("overlay_box")
    aspect = float(kwargs.get("aspect") or frame.width / max(1, frame.height))
    for evaluation in range(MAX_ZOOM_EVALUATIONS):
        if evaluation == 0:
            pick_scale = min(1.0, INITIAL_PICK_W / frame.width)
            if pick_scale < 1.0:
                pick_size = (INITIAL_PICK_W, max(2, round(frame.height * pick_scale)))
                pick_frame = frame.resize(pick_size, Image.Resampling.BOX)
                pick_content = [round(float(value) * pick_scale) for value in content]
                pick_boxes = [{**word, "box": [float(value) * pick_scale for value in word["box"]]} for word in boxes]
                pick_changed = None
                if changed is not None:
                    pick_changed = (
                        np.asarray(
                            Image.fromarray(np.clip(changed * 255.0, 0, 255).astype(np.uint8)).resize(
                                pick_size, Image.Resampling.BOX
                            ),
                            np.float32,
                        )
                        / 255.0
                    )
            else:
                pick_frame, pick_content, pick_boxes, pick_changed = frame, content, boxes, changed
            result = select_salient_region(
                pick_frame,
                pick_content,
                current,
                boxes=pick_boxes,
                terms=terms,
                changed=pick_changed,
                overlay_box=initial_overlay_box if initial_overlay_box is not None else overlay_box,
                aspect=aspect,
            )
            if pick_scale < 1.0:
                x, y, w, h = [round(float(value) / pick_scale) for value in result["region"]]
                result["region"] = [x, y, w, h]
                result["centre"] = [
                    round((x + w / 2) / frame.width, 6),
                    round((y + h / 2) / frame.height, 6),
                ]
                result["zoom"] = round(frame.width / w, 6)
                if result["line_px"] is not None:
                    result["line_px"] = round(float(result["line_px"]) / pick_scale, 3)
            first = list(result["region"])
        else:
            assert first is not None
            result = _select_nested_region(
                frame,
                first,
                current,
                boxes=boxes,
                terms=terms,
                changed=changed,
                overlay_box=overlay_box,
                aspect=aspect,
            )
        crop, crop_boxes = _rendered_crop(frame, result["region"], output_size, boxes)
        share, method = _content_text_height(crop, crop_boxes)
        result.update(
            {
                "text_height_share": None if share is None else round(float(share), 6),
                "text_height_method": method,
                "readability_target": round(target, 6),
                "zoom_evaluations": evaluation + 1,
            }
        )
        if share is None or share >= target or current >= max_zoom - 1e-9:
            break
        needed = current * target / max(1e-9, share)
        step = max(0.05, (float(max_zoom) - float(zoom)) / (MAX_ZOOM_EVALUATIONS - 1))
        current = min(float(max_zoom), max(current + step, needed))
    assert result is not None
    result["first_region"] = first
    result["readability_limited"] = bool(
        result["text_height_share"] is not None and result["text_height_share"] < target and current >= float(max_zoom) - 1e-9
    )
    result["warning"] = (
        f"screen text remains below the {target:.4f} readability target at max zoom {float(max_zoom):.2f}x"
        if result["readability_limited"]
        else None
    )
    return result


# ---------------------------------------------------------------------------- when a screen goes closer

SMALL_LETTERS = 0.0052  # small letters (an x) under this share of the picture's height, 5.6 px at 1080p, are too small
CLEAR_LETTERS = 0.0075  # the size a close-up brings them to: about 8 px at 1080p, a 15 px font
MIN_CLOSE = 1.25  # a close-up under this is a nudge, not a new view: the whole screen stays instead
SMALL_SHARE = 0.75  # with nobody working on one spot, this share of all the text must be small
EMPTY_FILL = 0.001  # a strip with less than this share of non-flat pixels holds nothing at all
INK_STEP = 36.0  # a pixel this far (luma 0..255) from its panel's own colour is ink
PAGE_SPREAD = 1.2  # text being worked on is at most this much smaller than the page's smaller text
MIN_LINE_GLYPHS = 4
MIN_PAGE_GLYPHS = 24  # a flat, still picture with this much text on it is a screen
MIN_WORK_GLYPHS = 12  # less changed text than this (a clock, a counter) is not what somebody is working on


def _mid(values: list[int]) -> int:
    return sorted(values)[len(values) // 2]


def text_lines(frame: Image.Image) -> list[dict[str, Any]]:
    """The lines of text on a full-size screen frame, without OCR: ``{box: [x, y, w, h], letter, glyphs}`` in pixels,
    ``letter`` the height of its small letters. A line is at least ``MIN_LINE_GLYPHS`` separate marks of a similar
    height side by side, which icons, pictures and window borders are not. Headline text (over 6 % of the height) is
    left out: it is never the small text this looks for."""
    gray = np.asarray(frame.convert("L"), np.float32)
    h, w = gray.shape
    side = max(16, round(h / 20))  # a panel's own colour is the middle value of a block this big
    padded = np.pad(gray, ((0, -h % side), (0, -w % side)), mode="edge")
    rows, cols = padded.shape[0] // side, padded.shape[1] // side
    blocks = padded.reshape(rows, side, cols, side)[:, ::2, :, ::2].transpose(0, 2, 1, 3).reshape(rows, cols, -1)
    back = np.repeat(np.repeat(np.median(blocks, axis=2), side, axis=0), side, axis=1)
    step = np.abs(padded - back)[:h, :w]
    labels, _n = ndi.label(step > INK_STEP, structure=np.ones((3, 3), bool))
    marks = []
    for sl in ndi.find_objects(labels):
        y0, y1, x0, x1 = sl[0].start, sl[0].stop, sl[1].start, sl[1].stop
        if 4 <= y1 - y0 <= h * 0.06 and x1 - x0 <= 6 * (y1 - y0):
            solid = np.flatnonzero(step[sl].max(axis=1) >= 0.5 * step[sl].max())  # without the soft rim of its edges
            marks.append((x0, y0 + int(solid[0]), x1, y0 + int(solid[-1]) + 1))
    lines: list[list[tuple[int, int, int, int]]] = []
    growing: list[list[tuple[int, int, int, int]]] = []
    for mark in sorted(marks):
        tall = mark[3] - mark[1]
        growing = [ln for ln in growing if mark[0] - ln[-1][2] <= 3 * _mid([q[3] - q[1] for q in ln])]
        for ln in growing:
            last, height = ln[-1], _mid([q[3] - q[1] for q in ln])
            level = min(mark[3], last[3]) - max(mark[1], last[1]) >= 0.5 * min(tall, last[3] - last[1])
            if level and mark[0] - last[2] <= 1.6 * height and 0.4 * height <= tall <= 2.2 * height:
                ln.append(mark)
                break
        else:
            lines.append([mark])
            growing.append(lines[-1])
    out = []
    for ln in lines:
        if len(ln) < MIN_LINE_GLYPHS:
            continue
        x0, y0 = ln[0][0], min(q[1] for q in ln)
        x1, y1 = max(q[2] for q in ln), max(q[3] for q in ln)
        letter = float(np.percentile([q[3] - q[1] for q in ln], 30))
        out.append({"box": [x0, y0, x1 - x0, y1 - y0], "letter": letter, "glyphs": len(ln)})
    return out


def working_text(
    lines: Sequence[dict[str, Any]],
    size: tuple[int, int],
    *,
    changed: np.ndarray | None = None,
    spoken: Sequence[Sequence[float]] = (),
) -> dict[str, Any]:
    """How big the text is that the viewer has to read now, from ``text_lines`` of a ``size`` frame: ``{letter_share,
    lines, located}``. The text somebody works on is what changed since the last sample (``changed``, a 0..1 map of
    the picture at any scale) and what is being said (``spoken``, normalised boxes of words read on the screen).
    ``lines`` are the ones that count: when nothing says where the work is, or the whole page is new, that is all the
    text, and the share is one that three quarters of it stay under. ``letter_share`` is None without text."""
    w, h = size
    located = []
    page_is_new = changed is not None and float(np.mean(changed >= 0.5)) >= 0.25
    for line in lines:
        x, y, lw, lh = line["box"]
        hit = any(sx < (x + lw) / w and sx + sw > x / w and sy < (y + lh) / h and sy + sh > y / h for sx, sy, sw, sh in spoken)
        if not hit and changed is not None and not page_is_new:
            kx, ky = changed.shape[1] / w, changed.shape[0] / h
            part = changed[int(y * ky) : max(int(y * ky) + 1, ceil((y + lh) * ky)), int(x * kx) : ceil((x + lw) * kx)]
            hit = int((part >= 0.5).sum()) >= max(3, 0.03 * part.size)
        if hit:
            located.append(line)
    if sum(line["glyphs"] for line in located) < MIN_WORK_GLYPHS:
        located = []
    chosen = located or list(lines)
    letters = [line["letter"] for line in chosen for _ in range(line["glyphs"])]
    if not letters:
        return {"letter_share": None, "lines": [], "located": False}
    share = float(np.percentile(letters, 50 if located else 100 * SMALL_SHARE)) / h
    if located:  # a program sets its text in similar sizes: marks far smaller than the rest of the page are no text
        page = [line["letter"] for line in lines for _ in range(line["glyphs"])]
        share = max(share, float(np.percentile(page, 25)) / h / PAGE_SPREAD)
    return {"letter_share": round(share, 6), "lines": chosen, "located": bool(located)}


def text_subject(lines: Sequence[dict[str, Any]], size: tuple[int, int], zoom: float) -> list[float] | None:
    """The normalised box a close-up of ``zoom`` is about: the lines in the window of its size that holds the most
    text, the upper left one on a tie. None without a line that fits."""
    w, h = size
    ww, wh = 0.92 * w / max(1.0, zoom), 0.92 * h / max(1.0, zoom)  # a little air around the text
    if not lines:
        return None
    x, y, lw, lh = (np.array([ln["box"][i] for ln in lines], np.float64) for i in range(4))
    glyphs = np.array([ln["glyphs"] for ln in lines])
    best: tuple[int, np.ndarray] | None = None
    for top in np.unique(y):
        rows = (y >= top) & (y + lh <= top + wh)
        for left in np.unique(x[rows]):
            inside = rows & (x >= left) & (x + lw <= left + ww)
            count = int(glyphs[inside].sum())
            if count and (best is None or count > best[0]):
                best = count, inside
    if best is None:
        return None
    k = best[1]
    x0, y0, x1, y1 = x[k].min(), y[k].min(), (x + lw)[k].max(), (y + lh)[k].max()
    return [round(float(v), 6) for v in (x0 / w, y0 / h, (x1 - x0) / w, (y1 - y0) / h)]


def shows(zoom: float, centre: Sequence[float], box: Sequence[float] | None) -> bool:
    """Whether the view of ``zoom`` around ``centre`` holds the whole normalised ``box`` (None: nothing to hold)."""
    if box is None:
        return True
    half = 0.5 / max(1.0, zoom) + 1e-6
    return all(centre[i] - half <= box[i] and box[i] + box[i + 2] <= centre[i] + half for i in (0, 1))


def aim(zoom: float, centre: Sequence[float], box: Sequence[float] | None) -> list[float]:
    """``centre`` moved as little as needed for the view of ``zoom`` to hold ``box``; unchanged when it cannot fit."""
    size = 1.0 / max(1.0, zoom)
    if box is None or box[2] > size or box[3] > size:
        return [float(v) for v in centre]
    out = []
    for i in (0, 1):
        spare = min(0.1 * size, (size - box[i + 2]) / 2)  # not flush with the edge
        lo, hi = box[i] + box[i + 2] + spare - size / 2, box[i] - spare + size / 2
        out.append(min(1 - size / 2, max(size / 2, min(hi, max(lo, float(centre[i]))))))
    return out


def calm_views(targets: Sequence[dict[str, Any]], *, min_hold_s: float = 4.0) -> list[dict[str, Any]]:
    """The views of one uninterrupted stretch of screen, from its samples in time order.

    A target is ``{t0, t1, zoom, centre, close, subject}``: the time it stands for, the view it would like, whether
    that is a close-up, and the box it is about. A close-up is kept while it still shows its subject large enough; a
    view close to one used before becomes exactly that one; a view held for under ``min_hold_s`` gives way to its
    neighbour, so no view is a flash. Returns the targets with their final ``zoom``, ``centre``, ``close``."""
    rows = [dict(t) for t in targets]
    used: list[dict[str, Any]] = []
    held: dict[str, Any] | None = None
    for row in rows:
        if row["close"]:
            for view in ([held] if held and held["close"] else []) + used:
                near = max(abs(a - b) for a, b in zip(view["centre"], row["centre"])) <= 0.15 / view["zoom"]
                keeps = view is held and (row.get("subject") is not None or near)
                if (
                    (keeps or near)
                    and view["zoom"] >= 0.8 * row["zoom"]
                    and shows(view["zoom"], view["centre"], row.get("subject"))
                ):
                    row.update(zoom=view["zoom"], centre=list(view["centre"]))
                    break
            else:
                used.append(row)
        held = row

    def view_of(row: dict[str, Any]) -> tuple:
        return (row["zoom"], *row["centre"], row["close"])

    while True:
        runs: list[list[int]] = []
        for i, row in enumerate(rows):
            if runs and view_of(rows[runs[-1][0]]) == view_of(row):
                runs[-1].append(i)
            else:
                runs.append([i])
        length = [rows[r[-1]]["t1"] - rows[r[0]]["t0"] for r in runs]
        if len(runs) < 2 or min(length) >= min_hold_s - 1e-6:
            return rows
        k = length.index(min(length))
        source = rows[runs[k - 1 if k else 1][0]]
        for i in runs[k]:
            rows[i].update(zoom=source["zoom"], centre=list(source["centre"]), close=source["close"], reason=source.get("reason"))


def crop_window(
    frames: Sequence[Image.Image], detected: dict[str, Any], choice: bool | str, aspect: float
) -> tuple[list[int] | None, str]:
    """Whether browser bars and taskbars are left out of the picture, decided once for the whole recording, and why:
    ``(window, reason)``, the window ``[x, y, w, h]`` in frame pixels at the output shape, None for the whole screen.

    ``choice`` is ``screen.crop_chrome``. ``True`` always leaves out what was found. ``"auto"`` does so only when the
    bars are named (an address, a browser menu, a clock) and nothing else is lost: a crop keeps the picture's shape,
    so leaving out a bar at the top also takes a strip off the sides, and that strip has to be empty."""
    if choice is False or not frames:
        return None, "the browser and window bars stay: screen.crop_chrome is off"
    if not detected.get("detected"):
        return None, "no browser bar or taskbar was found"
    fw, fh = frames[0].size
    x, y, w, h = (int(v) for v in detected["content"])
    if choice is not True:  # only the bars that have a name count
        cut = {n: b["px"] if n in detected.get("named", ()) else 0 for n, b in (detected.get("bands") or {}).items()}
        if not any(cut.values()):
            return None, "the whole screen stays: nothing names the bars at its edges as a browser's or the system's"
        x, y, w, h = cut["left"], cut["top"], fw - cut["left"] - cut["right"], fh - cut["top"] - cut["bottom"]
    ww, wh = _fit_window([x, y, w, h], 1.0, aspect, (fw, fh))
    spots = sorted({x, x + (w - ww) // 2, x + w - ww}), sorted({y, y + (h - wh) // 2, y + h - wh})

    rim = max(2, round(fh * 0.01))  # a bar's own border line, just past where it was found to end, is no content
    sy, sh = y + (rim if y > 0 else 0), h - (rim if y > 0 else 0) - (rim if y + h < fh else 0)

    def lost(px: int, py: int) -> float:
        strips = (
            [x, sy, px - x, sh],
            [px + ww, sy, x + w - px - ww, sh],
            [px, y, ww, py - y],
            [px, py + wh, ww, y + h - py - wh],
        )
        return max((content_fill(f, s) for f in frames for s in strips if s[2] > 0 and s[3] > 0), default=0.0)

    if all(content_fill(f, [x, y, w, h]) < MIN_FILL for f in frames):
        return None, "the whole screen stays: without the bars found at its edges it would be empty"
    middle = (x + (w - ww) // 2, y + (h - wh) // 2)
    share, px, py = min((lost(a, b), a, b) for a in spots[0] for b in spots[1])
    if choice is True:
        px, py = middle if lost(*middle) <= share + 1e-9 else (px, py)
        return [px, py, ww, wh], "the bars are left out, once for the whole recording: screen.crop_chrome asks for it"
    if share >= EMPTY_FILL:
        return None, "the whole screen stays: leaving out the bars would also cut content off its sides"
    px, py = middle if lost(*middle) < EMPTY_FILL else (px, py)
    return [px, py, ww, wh], "browser or system bars are left out, once for the whole recording; nothing else is lost"


TEXT_LINE_MAX_H = 0.055  # an edge component taller than this share of the frame is not a line of text
TEXT_LINE_MAX_W = 0.20  # ... nor one wider than this share
TEXT_JOIN = (2, 3)  # px (proxy, rows x columns): the closing that joins a line's glyph edges into one component


def _edge_text_heights(img: Image.Image) -> list[float]:
    """Heights (share of frame height) of the edge components shaped like a line of text.

    Straight edge runs longer than a text line can be (a column or panel boundary, a table rule, a box outline) are
    taken out before glyphs are joined: a component holding one is never a text line, and text set against it (a
    label in a bordered cell, a timecode in its box) would otherwise join it and go unmeasured, leaving the estimate
    to a few faint fragments whose median a re-encode of the same picture moves across the gate."""
    gray, _scale = proxy(img)
    H, W = gray.shape
    edge = edge_map(gray)
    strong = edge > max(45.0, float(np.percentile(edge, 82)))
    run_v, run_h = max(3, int(H * TEXT_LINE_MAX_H) + 1), max(3, int(W * TEXT_LINE_MAX_W) + 1)
    rules = np.zeros_like(strong)
    for run, bridge in (((run_v, 1), (TEXT_JOIN[0], 1)), ((1, run_h), (1, TEXT_JOIN[1]))):
        # A rule's edge breaks where another rule crosses it (no gradient along the crossing). Bridge only the gaps
        # the glyph join below bridges anyway, so no run is made that the join would not have made.
        rules |= ndi.binary_opening(ndi.binary_closing(strong, np.ones(bridge, bool)), np.ones(run, bool))
    joined = ndi.binary_closing(strong & ~rules, structure=np.ones(TEXT_JOIN, bool))
    labels, n = ndi.label(joined)
    hs = []
    for sl in ndi.find_objects(labels, n):
        if sl is None:
            continue
        h, w = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
        if 2 <= h <= H * TEXT_LINE_MAX_H and 1 <= w <= W * TEXT_LINE_MAX_W and w / h <= 12:
            hs.append(h / H)
    return hs


def estimated_text_height(img: Image.Image, boxes: list[dict] | None = None) -> tuple[float | None, str]:
    """Median rendered text height as a share of frame height, using OCR or an edge-component fallback."""
    boxes = boxes if boxes is not None else ocr_boxes(img)[0]
    heights = sorted(float(b["box"][3]) / img.height for b in boxes if 2 <= float(b["box"][3]) <= img.height * 0.12)
    if heights:
        return heights[len(heights) // 2], "ocr"
    hs = _edge_text_heights(img)
    return (float(np.median(hs)), "edge") if len(hs) >= 8 else (None, "unmeasured")


def frame_gates(
    frames: Sequence[Image.Image], box_sets: Sequence[list[dict]] | None = None, minimum_text_share: float = 0.012
) -> tuple[dict[str, bool], dict[str, Any]]:
    """The two screen QA gates and their evidence for already-rendered master frames."""
    heights, methods, chrome, chrome_indices = [], [], [], []
    uncertain = False
    for i, frame in enumerate(frames):
        boxes = box_sets[i] if box_sets is not None and i < len(box_sets) else ocr_boxes(frame)[0]
        h, method = estimated_text_height(frame, boxes)
        if h is not None:
            heights.append(h)
        elif boxes or frame.getcolors(1) is None:
            uncertain = True
        methods.append(method)
        bad, reasons = chrome_present(frame, boxes, reject_system_readouts=False)
        if bad:
            chrome.append(reasons)
            chrome_indices.append(i)
    estimate = float(np.median(heights)) if heights else None
    gates = {"no_os_chrome": bool(frames) and not chrome}
    # Only a flat picture with no OCR boxes is known to have no text.
    if estimate is not None or not frames or uncertain:
        gates["screen_readable"] = not uncertain and estimate is not None and estimate >= minimum_text_share
    info = {
        "samples": len(frames),
        "text_height_share": None if estimate is None else round(estimate, 5),
        "minimum_text_height_share": minimum_text_share,
        "methods": methods,
        "chrome_hits": chrome,
        "chrome_indices": chrome_indices,
    }
    return gates, info
