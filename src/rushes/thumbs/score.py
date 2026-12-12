"""The thumbnail scorecard (ADR 0010): one rendered candidate and its word boxes in, deterministic numbers out.

``scorecard(png, words, spec) -> dict``:

- ``ocr_320`` / ``ocr_168``: share of the headline's words an OCR engine (RapidOCR, the ``ocr`` extra; else pytesseract
  with the tesseract binary) reads back from the candidate at both browse-tile and phone-suggestion sizes, enlarged only
  after shrinking (``ocr_engine`` says which read it). An empty headline scores 0 and fails ``text_missing``; without any
  OCR engine both score 0 and fail ``ocr_unavailable`` with the install hint in ``ocr_fix``. Neither ever passes.
- ``contrast_min``: the worst WCAG contrast of a word's colour against the pixels **behind its glyphs**: the word box
  minus the glyphs and their anti-aliasing band, taken at the ``BEHIND_PCT`` percentile nearest the text's luminance
  (a light patch behind white letters fails even on a dark frame). A word's glyphs come from its ``mask`` (a boolean
  array of the box, from the render engine's mask pass) or, without one, from the pixels near its ``color``.
- ``words``: the headline's word count (pass: at most ``spec["max_words"]``).
- ``face_h``: face height / frame height from ``spec["face_box"]`` (``[x, y, w, h]`` px), None for a text layout
  (pass: inside ``spec["face_range"]``).
- ``head_margin``: conservative full-head bounds from the face box and the chin's distance from the lower edge. A
  cropped crown/side or chin within 6 % of the edge fails before a candidate can be selected.
- ``corner_clear``: no word box reaches into the bottom-right corner where platforms print the duration.
- ``greyscale_ok``: every word still reaches ``GREY_MIN`` contrast in the greyscale picture (a colour-only contrast
  fails).
- ``clutter``: edge density at 320 px (share of pixels with a strong gradient; pass: at most ``CLUTTER_MAX``).
- ``pass`` (all of the above) and ``score`` (for ranking: readability first, then contrast and face share, minus
  clutter, plus one for a pass); ``fails`` lists what failed.
"""

from __future__ import annotations

import functools
import logging
import re
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

FEED_W = 320  # feed tile width (320x180): every word must read at this size
PHONE_W = 168  # the craft guide's literal one-second test (168x94)
OCR_ZOOM = 4  # the feed tile is enlarged this much (bicubic) before OCR: the detail a viewer has, at a size OCR reads
CORNER = (0.78, 0.80)  # bottom-right duration stamp: x >= 78 % of the width and y >= 80 % of the height
BEHIND_PCT = 80  # percentile of the behind-glyph luminances nearest the text that counts (ignores 20 % outliers)
GREY_MIN = 3.0  # WCAG large-text minimum, checked on the greyscale picture
CLUTTER_GRAD = 48.0  # a gradient magnitude (0..255 luma per px at 320 px) that counts as an edge
CLUTTER_MAX = 0.18  # at most this share of edge pixels at feed size
GLYPH_TOL = 60  # without a mask: a pixel within this sum of RGB differences of the word colour is a glyph pixel


# ------------------------------------------------------------------------------------------------- colour maths
def rel_lum(rgb: np.ndarray) -> np.ndarray:
    """WCAG relative luminance of sRGB values (..., 3) in 0..255."""
    c = np.asarray(rgb, np.float64) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return lin @ np.array([0.2126, 0.7152, 0.0722])


def wcag(l1: float, l2: float) -> float:
    a, b = max(l1, l2), min(l1, l2)
    return (a + 0.05) / (b + 0.05)


def _dilate(m: np.ndarray, r: int) -> np.ndarray:
    from scipy.ndimage import binary_dilation  # noqa: PLC0415

    return binary_dilation(m, iterations=r) if r > 0 and m.any() else m


# ------------------------------------------------------------------------------------------------- per word
def _box(word: dict, w: int, h: int) -> tuple[int, int, int, int]:
    x0, y0, x1, y1 = (int(round(v)) for v in word["box"])
    return max(0, x0), max(0, y0), min(w, x1), min(h, y1)


def glyphs_and_behind(arr: np.ndarray, word: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(text colour RGB, glyph pixels (N, 3), pixels behind the glyphs (M, 3)) of one word in an RGB array."""
    H, W = arr.shape[:2]
    x0, y0, x1, y1 = _box(word, W, H)
    if x1 <= x0 or y1 <= y0:
        z = np.zeros((0, 3))
        return np.zeros(3), z, z
    bh = y1 - y0
    pad = max(2, int(round(0.1 * bh)))
    X0, Y0, X1, Y1 = max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad)
    region = arr[Y0:Y1, X0:X1].astype(np.float64)
    glyph = np.zeros(region.shape[:2], bool)
    mask = word.get("mask")
    if mask is not None:
        m = np.asarray(mask, bool)
        mh, mw = min(m.shape[0], y1 - y0), min(m.shape[1], x1 - x0)
        glyph[y0 - Y0 : y0 - Y0 + mh, x0 - X0 : x0 - X0 + mw] = m[:mh, :mw]
    else:
        c = word.get("color")
        col = np.asarray((255, 255, 255) if c is None else c, np.float64)
        inner = np.zeros_like(glyph)
        inner[y0 - Y0 : y1 - Y0, x0 - X0 : x1 - X0] = True
        glyph = inner & (np.abs(region - col).sum(-1) <= GLYPH_TOL)
    band = _dilate(glyph, max(2, int(round(0.06 * bh))))
    behind = region[~band]
    core = region[glyph]
    if word.get("color") is not None:
        color = np.asarray(word["color"], np.float64)
    elif len(core):
        color = np.median(core, axis=0)
    else:
        color = np.zeros(3)
    return color, core, behind


def word_contrast(arr: np.ndarray, word: dict, grey: bool = False) -> float | None:
    """WCAG contrast of a word against the pixels behind its glyphs (None when the word has no pixels)."""
    color, core, behind = glyphs_and_behind(arr, word)
    if not len(core) or not len(behind):
        return None
    if grey:
        to_l = lambda px: rel_lum(np.repeat((px @ np.array([0.299, 0.587, 0.114]))[..., None], 3, -1))  # noqa: E731
        lt = float(to_l(np.median(core, axis=0)[None])[0])
    else:
        to_l = rel_lum  # noqa: E731
        lt = float(rel_lum(color[None])[0])
    lb = to_l(behind)
    # the behind luminance nearest the text, ignoring the outlying (100 - BEHIND_PCT) %
    near = float(np.percentile(lb, BEHIND_PCT)) if lt >= float(np.median(lb)) else float(np.percentile(lb, 100 - BEHIND_PCT))
    return wcag(lt, near)


# ------------------------------------------------------------------------------------------------- OCR
def norm_words(text: str) -> list[str]:
    return [w for w in (re.sub(r"[^\w]", "", t).lower() for t in text.split()) if w]


OCR_FIX = "install the ocr extra (uv sync --extra ocr, or pip install 'rushes[ocr]'): RapidOCR, or pytesseract plus the tesseract binary"


class _Rapid:
    name = "rapidocr"

    def __init__(self) -> None:
        from rapidocr import RapidOCR  # noqa: PLC0415

        self.eng = RapidOCR()
        logging.getLogger("RapidOCR").setLevel(logging.ERROR)  # it logs every model load and every empty detection

    def __call__(self, img: Image.Image) -> set[str]:
        res = self.eng(np.ascontiguousarray(np.asarray(img.convert("RGB"))[..., ::-1]))  # RapidOCR takes BGR arrays
        return {t for line in (getattr(res, "txts", None) or []) for t in norm_words(line)}


class _Tesseract:
    name = "tesseract"

    def __call__(self, img: Image.Image) -> set[str]:
        import pytesseract  # noqa: PLC0415

        return set(norm_words(pytesseract.image_to_string(img.convert("RGB"), config="--psm 11")))


def _tesseract_ok() -> bool:
    from ..screen import tesseract_available  # noqa: PLC0415

    return tesseract_available()


@functools.cache
def _ocr_engine() -> Any:
    """RapidOCR (the ``ocr`` extra), else pytesseract with the tesseract binary, else None (the gates then fail with
    ``OCR_FIX``; they never pass on a guess)."""
    try:
        return _Rapid()
    except ImportError:
        pass
    return _Tesseract() if _tesseract_ok() else None


def text_boxes(img: Image.Image) -> list[dict] | None:
    """Burned-in text in a picture (a timestamp, a legend, a title): ``[{text, box: [x0, y0, x1, y1], score}]`` in
    pixels, or None without an OCR engine. RapidOCR boxes are used as read; Tesseract's sparse-text mode guesses words
    in any texture, so only its confident reads of 2+ letters or digits count."""
    eng = _ocr_engine()
    if eng is None:
        return None
    rgb = np.ascontiguousarray(np.asarray(img.convert("RGB")))
    out = []
    if isinstance(eng, _Rapid):
        res = eng.eng(rgb[..., ::-1])
        boxes = getattr(res, "boxes", None)
        for txt, sc, box in zip(
            getattr(res, "txts", None) or [], getattr(res, "scores", None) or [], [] if boxes is None else boxes
        ):
            b = np.asarray(box, np.float32).reshape(-1, 2)
            if float(sc) >= 0.6 and len(re.sub(r"\W", "", str(txt))) >= 2:
                out.append(
                    {
                        "text": str(txt),
                        "box": [float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 0].max()), float(b[:, 1].max())],
                        "score": round(float(sc), 3),
                    }
                )
        return out
    import pytesseract  # noqa: PLC0415

    d = pytesseract.image_to_data(Image.fromarray(rgb), output_type=pytesseract.Output.DICT, config="--psm 11")
    for i, raw in enumerate(d.get("text") or []):
        txt = str(raw).strip()
        try:
            conf = float(d["conf"][i])
        except (KeyError, IndexError, TypeError, ValueError):
            conf = -1.0
        if conf >= 80 and len(re.sub(r"\W", "", txt)) >= 2:
            x, y, w, h = (float(d[k][i]) for k in ("left", "top", "width", "height"))
            out.append({"text": txt, "box": [x, y, x + w, y + h], "score": round(conf / 100, 3)})
    return out


def _read(eng: Any, img: Image.Image) -> set[str]:
    return eng(img)


def ocr_feed(im: Image.Image, words: list[dict], want: list[str], width: int = FEED_W) -> tuple[set[str] | None, str]:
    """Tokens read from the 320 px tile, or None without an OCR engine. The tile is enlarged ``OCR_ZOOM`` (4x,
    bicubic) before OCR: it adds no detail a viewer would not have, it only brings 3-10 px glyphs to the size the OCR
    model was trained on, so a word that is unreadable in the feed stays unreadable. The text block alone is read first (a busy
    picture elsewhere confuses OCR more than it confuses a viewer), then inverted, then the whole tile; reading stops
    once every wanted word is found."""
    eng = _ocr_engine()
    if eng is None:
        return None, "unavailable"
    W, H = im.size
    k = width / W
    tile = im.convert("RGB").resize((width, max(1, round(H * k))), Image.LANCZOS)
    reads = []
    if words:
        x0 = max(0, int(min(w["box"][0] for w in words) * k) - 4)
        y0 = max(0, int(min(w["box"][1] for w in words) * k) - 4)
        x1 = min(tile.width, int(max(w["box"][2] for w in words) * k) + 5)
        y1 = min(tile.height, int(max(w["box"][3] for w in words) * k) + 5)
        if x1 > x0 and y1 > y0:
            crop = tile.crop((x0, y0, x1, y1))
            crop = crop.resize((crop.width * OCR_ZOOM, crop.height * OCR_ZOOM), Image.BICUBIC).convert("L")
            reads += [crop, Image.fromarray(255 - np.asarray(crop))]
    reads.append(tile.resize((tile.width * OCR_ZOOM, tile.height * OCR_ZOOM), Image.BICUBIC))
    got: set[str] = set()
    for img in reads:
        got |= _read(eng, img)
        if all(_found(w, got) for w in want):
            break
    return got, str(getattr(eng, "name", "rapidocr"))


UNIT = re.compile(r"(\d[\d.,]*)(f|c|k|x|pc|km|kg|mi)")  # a number with a short unit suffix (10°F -> "10f")


def _found(word: str, got: set[str]) -> bool:
    """``word`` was read. A number with a short unit (``10°F``) counts when its number is read: the degree sign and
    a small unit letter are the first glyphs OCR drops at feed size, while the number is what the viewer reads."""
    if word in got or (len(word) >= 3 and any(word in g for g in got)):
        return True
    unit = UNIT.fullmatch(word)
    return bool(unit) and unit.group(1) in got


def perceptual_hash(im: Image.Image | Path) -> tuple[str, str]:
    """64-bit pHash and its engine; ImageHash when installed, a compatible DCT implementation otherwise."""
    image = Image.open(im).convert("RGB") if isinstance(im, Path) else im.convert("RGB")
    try:
        import imagehash  # noqa: PLC0415

        return str(imagehash.phash(image, hash_size=8)), "imagehash"
    except ImportError:
        from scipy.fft import dctn  # noqa: PLC0415

        a = np.asarray(image.convert("L").resize((32, 32), Image.Resampling.LANCZOS), np.float32)
        low = dctn(a, type=2, norm="ortho")[:8, :8]
        bits = low > np.median(low[1:])
        return f"{int(''.join('1' if v else '0' for v in bits.flat), 2):016x}", "scipy-dct"


def hash_distance(a: str, b: str) -> int:
    """Hamming distance between equal-size hexadecimal image hashes."""
    return (int(a, 16) ^ int(b, 16)).bit_count()


def layout_signature(face_box: list[float] | None, text_box: dict, width: int, height: int) -> dict:
    """Normalised face/text geometry used alongside pHash to reject template-shaped near duplicates."""
    face = None
    if face_box:
        x, y, w, h = (float(v) for v in face_box)
        face = [round((x + w / 2) / width, 4), round((y + h / 2) / height, 4), round(w / width, 4), round(h / height, 4)]
    tx, ty, tw, th = (float(text_box.get(k, 0.0)) for k in ("x", "y", "w", "h"))
    text = [round(tx + tw / 2, 4), round(ty + th / 2, 4), round(tw, 4), round(th, 4)]
    return {"face": face, "text": text}


def layout_distance(a: dict, b: dict) -> float:
    """Weighted distance of face/text boxes; zero is the same composition even when pixels differ."""
    if a.get("face") is None or b.get("face") is None:
        face = 0.0 if a.get("face") is b.get("face") else 1.0
    else:
        face = sum(abs(float(x) - float(y)) for x, y in zip(a["face"], b["face"]))
    text = sum(abs(float(x) - float(y)) for x, y in zip(a.get("text") or [], b.get("text") or []))
    return round(0.65 * face + 0.35 * text, 4)


def head_margin(face_box: list[float] | None, width: int, height: int, *, shoulder_crop: bool = False) -> dict | None:
    """Conservative full-head/chin margin gate inferred from a detector's forehead-to-chin face box."""
    if not face_box:
        return None
    x, y, w, h = (float(v) for v in face_box)
    # Face detectors sit inside hair/ears. Expand enough to cover a typical full head, while the detected bottom is
    # the chin proxy. A declared shoulder crop relaxes only the chin margin; it never permits a clipped face/head.
    hx0, hy0, hx1 = x - 0.16 * w, y - 0.26 * h, x + 1.16 * w
    top = hy0 / height
    left, right = hx0 / width, (width - hx1) / width
    chin = (height - (y + h)) / height
    minimum_chin = 0.02 if shoulder_crop else 0.06
    ok = top >= 0.015 and left >= 0.01 and right >= 0.01 and chin >= minimum_chin
    return {
        "pass": bool(ok),
        "top": round(top, 4),
        "left": round(left, 4),
        "right": round(right, 4),
        "chin": round(chin, 4),
        "minimum_chin": minimum_chin,
        "shoulder_crop": bool(shoulder_crop),
    }


# ------------------------------------------------------------------------------------------------- the card
def clutter(im: Image.Image) -> float:
    W, H = im.size
    g = np.asarray(im.convert("L").resize((FEED_W, max(1, round(H * FEED_W / W))), Image.LANCZOS), np.float64)
    gx = np.abs(np.diff(g, axis=1))[:-1, :]
    gy = np.abs(np.diff(g, axis=0))[:, :-1]
    return float((np.hypot(gx, gy) >= CLUTTER_GRAD).mean())


# ------------------------------------------------------------------------------------------------- picture quality
_LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)


def _luma(rgb: np.ndarray) -> np.ndarray:
    return np.asarray(rgb, np.float32)[..., :3] @ _LUMA


def lap_var(rgb: np.ndarray) -> float:
    """Variance of the 4-neighbour Laplacian of the luma (focus; a soft or upscaled picture scores low)."""
    g = _luma(rgb)
    if g.shape[0] < 3 or g.shape[1] < 3:
        return 0.0
    lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return float(lap.var())


def edge_halo(rgb: np.ndarray, alpha: np.ndarray) -> dict | None:
    """The light ring along a cut-out's edge on the finished thumbnail: for each pixel in a thin ring just inside the
    matte boundary (``0.8 %`` of the height), its luma minus the brighter of the subject further inside (2--4 %) and the
    background just outside (0.4--2 %), both local averages. A clean edge sits at or under both; a halo (wall spill, a
    soft light matte ramp, a rim light) stands above both. ``p90`` (luma levels) is the gate value, ``share`` the share
    of ring pixels more than 10 levels above. None when there is no edge to measure."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    H = rgb.shape[0]
    ring, i0, i1, o0, o1 = 0.008 * H, 0.02 * H, 0.04 * H, 0.004 * H, 0.02 * H
    sub = np.asarray(alpha, np.float32) > 0.5
    if not sub.any() or sub.all():
        return None
    L = _luma(rgb)
    din = ndi.distance_transform_edt(sub)
    dout = ndi.distance_transform_edt(~sub)
    inside = np.zeros_like(sub)
    b = int(i1) + 2
    inside[b:-b, b:-b] = True  # the canvas border is not an edge of the subject

    def local(m: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        w = ndi.gaussian_filter(m.astype(np.float32), i1)
        return ndi.gaussian_filter(L * m, i1) / np.maximum(w, 1e-6), w > 1e-3

    li, ok_i = local(sub & (din >= i0) & (din <= i1))
    lo, ok_o = local(~sub & (dout >= o0) & (dout <= o1))
    sel = sub & (din <= ring) & inside & ok_i & ok_o
    if not sel.any():
        return None
    ex = (L - np.maximum(li, lo))[sel]
    return {"p90": round(float(np.percentile(ex, 90)), 2), "share": round(float((ex > 10).mean()), 4), "ring_px": int(sel.sum())}


def face_detail(thumb: np.ndarray, face_box: list[float], source: np.ndarray, source_face: list[float]) -> dict | None:
    """How much of the source face's detail the thumbnail keeps. ``face_box`` / ``source_face``: ``[x, y, w, h]`` px on
    the thumbnail and on the full-resolution source frame. The source face crop is resampled (Lanczos) to the
    thumbnail's face size; ``ratio`` = thumbnail face focus / that reference (a face upscaled, smoothed or softened by
    processing falls well under 1). ``scale`` = thumbnail face height / source face height (over 1 is an enlargement)."""
    x, y, w, h = (float(v) for v in face_box)
    sx, sy, sw, sh = (float(v) for v in source_face)
    th, tw = thumb.shape[:2]
    x0, y0, x1, y1 = max(0, round(x)), max(0, round(y)), min(tw, round(x + w)), min(th, round(y + h))
    if x1 - x0 < 16 or y1 - y0 < 16 or sw < 8 or sh < 8:
        return None
    crop = np.asarray(thumb)[y0:y1, x0:x1, :3]
    # the same face region on the source, clipped exactly like the thumbnail crop
    fx0 = sx + (x0 - x) / w * sw
    fy0 = sy + (y0 - y) / h * sh
    fx1 = sx + (x1 - x) / w * sw
    fy1 = sy + (y1 - y) / h * sh
    ref = Image.fromarray(np.asarray(source)[..., :3].astype(np.uint8)).crop((round(fx0), round(fy0), round(fx1), round(fy1)))
    ref = np.asarray(ref.resize((x1 - x0, y1 - y0), Image.LANCZOS))
    want = lap_var(ref)
    got = lap_var(crop)
    return {
        "sharpness": round(got, 3),
        "source_sharpness": round(want, 3),
        "ratio": round(got / want, 4) if want > 1e-6 else None,
        "scale": round(h / sh, 4),
    }


def background_stats(bg: np.ndarray, alpha: np.ndarray | None = None) -> dict:
    """Is the picture behind the subject filled: mean luma (0..255), detail (mean luma gradient at 320 px wide) and
    colourfulness (Hasler--Suesstrunk) of the background, outside the subject where ``alpha`` is given."""
    im = Image.fromarray(np.asarray(bg)[..., :3].astype(np.uint8))
    W, H = im.size
    size = (FEED_W, max(2, round(H * FEED_W / W)))
    small = np.asarray(im.resize(size, Image.BOX), np.float32)
    keep = np.ones(small.shape[:2], bool)
    if alpha is not None:
        a = Image.fromarray(np.clip(np.asarray(alpha, np.float32) * 255, 0, 255).astype(np.uint8)).resize(size, Image.BOX)
        keep = np.asarray(a) < 13
    if not keep.any():
        keep[:] = True
    g = small @ _LUMA
    gy, gx = np.gradient(g)
    rg = small[..., 0] - small[..., 1]
    yb = 0.5 * (small[..., 0] + small[..., 1]) - small[..., 2]
    rg, yb = rg[keep], yb[keep]
    colour = float(np.hypot(rg.std(), yb.std()) + 0.3 * np.hypot(rg.mean(), yb.mean()))
    return {
        "luma": round(float(g[keep].mean()), 2),
        "detail": round(float(np.hypot(gx, gy)[keep].mean()), 3),
        "colourfulness": round(colour, 2),
    }


def plain(v: Any) -> Any:
    """``v`` with numpy scalars and arrays turned into Python bool/int/float/list (JSON-safe), recursively."""
    if isinstance(v, dict):
        return {str(k): plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    if isinstance(v, np.ndarray):
        return plain(v.tolist())
    if isinstance(v, np.generic):
        return v.item()
    return v


def scorecard(png: Path, words: list[dict], spec: dict) -> dict:
    """Score one candidate. ``words``: ``{text, box: [x0, y0, x1, y1] px, color?: RGB, mask?: bool array}`` per word
    of the headline as rendered; ``spec``: ``text``, ``max_words``, ``min_contrast``, ``face_range``, ``face_box``."""
    im = Image.open(png).convert("RGB")
    W, H = im.size
    arr = np.asarray(im)
    text = str(spec.get("text") or "")
    want = norm_words(text)
    min_c = float(spec.get("min_contrast", 4.5))
    lo, hi = (float(v) for v in spec.get("face_range", (0.40, 0.68)))
    max_words = int(spec.get("max_words", 4))

    def readability(width: int) -> tuple[float, str]:
        if not want:  # no headline: nothing can be read, so nothing passes (never a vacuous 1.0)
            return 0.0, "none (no text)"
        got, engine = ocr_feed(im, words, want, width)
        if got is None:  # no OCR engine: fail with the fix, never guess from glyph heights
            return 0.0, engine
        return sum(_found(w, got) for w in want) / len(want), engine

    ocr, engine = readability(FEED_W)
    ocr_168, engine_168 = readability(PHONE_W)
    cons = [c for c in (word_contrast(arr, w) for w in words) if c is not None]
    greys = [c for c in (word_contrast(arr, w, grey=True) for w in words) if c is not None]
    cx, cy = CORNER[0] * W, CORNER[1] * H
    corner_clear = not any(w["box"][2] > cx and w["box"][3] > cy for w in words)
    fb = spec.get("face_box")
    face_h = round(float(fb[3]) / H, 4) if fb else None
    margin = head_margin(fb, W, H, shoulder_crop=bool(spec.get("shoulder_crop")))
    clut = clutter(im)
    card: dict[str, Any] = {
        "ocr_320": round(ocr, 3),
        "ocr_168": round(ocr_168, 3),
        "ocr_engine": engine,
        "ocr_engine_168": engine_168,
        "contrast_min": round(min(cons), 2) if cons else (None if not want else 0.0),
        "words": len(text.split()),
        "face_h": face_h,
        "head_margin": margin,
        "corner_clear": bool(corner_clear),
        "greyscale_ok": bool(min(greys) >= GREY_MIN) if greys else not want,
        "clutter": round(clut, 4),
    }
    fails = []
    if not want:
        fails.append("text_missing")
    if engine == "unavailable":
        fails.append("ocr_unavailable")
        card["ocr_fix"] = OCR_FIX
    if card["ocr_320"] < 1:
        fails.append("ocr_320")
    if card["ocr_168"] < 1:
        fails.append("ocr_168")
    if want and (card["contrast_min"] or 0.0) < min_c:
        fails.append("contrast_min")
    if card["words"] > max_words:
        fails.append("words")
    if spec.get("require_face") and face_h is None:
        fails.append("face_present")
    elif face_h is not None and not lo <= face_h <= hi:
        fails.append("face_h")
    if margin is not None and not margin["pass"]:
        fails.append("head_margin")
    if not corner_clear:
        fails.append("corner_clear")
    if not card["greyscale_ok"]:
        fails.append("greyscale_ok")
    if clut > CLUTTER_MAX:
        fails.append("clutter")
    ok = not fails
    face_term = 0.5 if face_h is None else (1.0 if lo <= face_h <= hi else 0.0)
    contrast_term = min(card["contrast_min"] or 0.0, 12.0) / 12.0
    card["pass"] = ok
    card["fails"] = fails
    card["score"] = round(card["ocr_320"] + card["ocr_168"] + contrast_term + face_term - 4.0 * clut + (1.0 if ok else 0.0), 3)
    return plain(card)
