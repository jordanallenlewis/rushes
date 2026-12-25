"""Feed-size thumbnail scorer (``rushes.thumb-score/1``): how a rendered candidate reads at 168 px and 320 px wide.

Deterministic and model-free. Every rendered candidate gets five measurements and one rule per measurement:

- headline readability at each feed width: glyph height in tile pixels, the luminance contrast between the glyphs and
  the pixels right around them (WCAG ratio, measured on the downscaled tile so blur and busy plates count), and, when an
  OCR engine is installed, the share of headline words read back from the tile;
- subject contrast: the median CIELAB distance across the subject's outline between the subject side and the
  background side (local means, so a busy plate is compared where it touches the subject);
- face share: the share of the frame height the face covers;
- saliency on focus: the share of spectral-residual saliency (Hou & Zhang 2007, no model) that falls on the designed elements,
  the face and the focal panel (the object itself when there is no face) plus the headline, so a busy plate, stray
  bright patches or a subject that melts into the background pull it down;
- headline word count.

``total`` (0..1) folds the measurements into one number for ranking: each one counts as its value over 1.5 times its
limit, capped at 1, so a candidate gains nothing from beating a limit by more than half again.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2  # type: ignore[import-not-found]
import numpy as np
from PIL import Image

from .compositor import render_brief
from .creative import allows_fifth_word
from .own import plain_letters

SCHEME = "rushes.thumb-score/1"
FEED_WIDTHS = (168, 320)
OCR_MIN_RECALL = 0.5  # share of headline words the OCR round trip must read back from a feed-size tile
OCR_UPSCALE = 4  # the tile is enlarged (no detail added) so the OCR engine sees the tile's own pixels, not a crumb
HEADROOM = 1.5  # a measurement counts fully toward ``total`` at 1.5 times its limit
LIMITS: dict[str, Any] = {
    "ocr": "auto",
    "min_text_px_168": 7.0,
    "min_text_px_320": 12.0,
    "min_text_contrast": 3.0,
    "min_subject_contrast": 20.0,
    "min_face_share": 0.3,
    "max_face_share": 1.0,
    "min_saliency_share": 0.35,
    "max_words": 3,
}

OcrRead = Callable[[Image.Image], list[str] | None]


@dataclass(frozen=True)
class Layout:
    """Where things are on the canvas: float masks (0..1) at canvas size, or None when the candidate has none."""

    headline: str
    text_px_at_320: float | None
    text: np.ndarray | None = None
    subject: np.ndarray | None = None
    face: np.ndarray | None = None
    panel: np.ndarray | None = None


def layout_from_render(brief: Mapping[str, Any], result: Any, *, face_present: bool = True) -> Layout:
    """The layout of a ``render_brief`` result. ``face_present=False`` for a subject that is an object, not a person:
    its grade ellipse is then not a face, and saliency is measured on the object instead."""
    masks = dict(getattr(result, "masks", None) or {})
    headline = " ".join(str(line.get("text") or "") for line in brief["headline"]["lines"]).strip()
    return Layout(
        headline=headline,
        text_px_at_320=float(result.metrics["min_text_height_px_at_320"]),
        text=masks.get("text"),
        subject=masks.get("subject"),
        face=masks.get("face") if face_present else None,
        panel=masks.get("panel"),
    )


def limits_from(settings: Mapping[str, Any] | None) -> dict[str, Any]:
    """``thumbnails.score`` over the built-in limits."""
    return {**LIMITS, **dict(settings or {})}


def headline_words(headline: str) -> int:
    return len([word for word in headline.split() if re.search(r"\w", word)])


def _tile(rgb: np.ndarray, width: int) -> np.ndarray:
    height = max(1, round(rgb.shape[0] * width / rgb.shape[1]))
    return cv2.resize(rgb, (width, height), interpolation=cv2.INTER_AREA)


def _mask_tile(mask: np.ndarray | None, shape: tuple[int, int]) -> np.ndarray | None:
    if mask is None:
        return None
    return cv2.resize(np.asarray(mask, np.float32), (shape[1], shape[0]), interpolation=cv2.INTER_AREA)


def _luminance(rgb: np.ndarray) -> np.ndarray:
    value = rgb.astype(np.float32) / 255
    linear = np.where(value <= 0.04045, value / 12.92, ((value + 0.055) / 1.055) ** 2.4)
    return linear @ np.array([0.2126, 0.7152, 0.0722], np.float32)


def text_contrast(tile: np.ndarray, text: np.ndarray | None) -> float | None:
    """WCAG contrast ratio between the glyphs and a two-pixel ring around them, on the feed-size tile."""
    if text is None:
        return None
    core = text > 0.6
    if core.sum() < 3:
        core = text > 0.3
    covered = (text > 0.05).astype(np.uint8)
    ring = cv2.dilate(covered, np.ones((3, 3), np.uint8), iterations=2).astype(bool) & ~covered.astype(bool)
    if core.sum() < 3 or ring.sum() < 3:
        return None
    luminance = _luminance(tile)
    inner, outer = float(np.median(luminance[core])), float(np.median(luminance[ring]))
    return (max(inner, outer) + 0.05) / (min(inner, outer) + 0.05)


def subject_contrast(tile: np.ndarray, subject: np.ndarray | None) -> float | None:
    """Median CIELAB delta E across the subject outline between local subject and local background means."""
    if subject is None or (subject > 0.5).sum() < 16:
        return None
    width = tile.shape[1]
    band = max(2, round(width * 0.02))
    kernel = np.ones((2 * band + 1, 2 * band + 1), np.uint8)
    inside = (subject > 0.5).astype(np.uint8)
    inner = (inside & (1 - cv2.erode(inside, kernel))).astype(np.float32)
    outer = (cv2.dilate(inside, kernel) & (subject <= 0.05)).astype(np.float32)
    if inner.sum() < 4 or outer.sum() < 4:
        return None
    lab = cv2.cvtColor(tile.astype(np.float32) / 255, cv2.COLOR_RGB2LAB)
    sigma = 2.0 * band
    weight_in, weight_out = cv2.GaussianBlur(inner, (0, 0), sigma), cv2.GaussianBlur(outer, (0, 0), sigma)
    mean_in = cv2.GaussianBlur(lab * inner[..., None], (0, 0), sigma) / np.maximum(weight_in, 1e-6)[..., None]
    mean_out = cv2.GaussianBlur(lab * outer[..., None], (0, 0), sigma) / np.maximum(weight_out, 1e-6)[..., None]
    edge = ((inner + outer) > 0) & (weight_in > 0.05) & (weight_out > 0.05)
    if edge.sum() < 4:
        return None
    return float(np.median(np.linalg.norm(mean_in - mean_out, axis=2)[edge]))


def face_share(face: np.ndarray | None) -> float | None:
    """Share of the frame height the face covers (visible rows only)."""
    if face is None:
        return None
    rows = (face > 0.5).any(axis=1)
    return float(rows.mean()) if rows.any() else None


SALIENCY_SIDE = 64  # the spectral residual is taken on a 64 x 64 thumbnail of the tile (Hou & Zhang 2007)


def spectral_residual(tile: np.ndarray) -> np.ndarray:
    """Spectral-residual saliency (Hou & Zhang, CVPR 2007) of an RGB tile, in [0, 1] at the tile's size.

    The log-amplitude spectrum of a 64 x 64 grey copy minus its 3 x 3 local average is the "residual"; transformed back
    with the original phase, blurred, squared and scaled to its peak it marks what stands out (the same steps, in the
    same order, as opencv-contrib's ``StaticSaliencySpectralResidual``). Core OpenCV and numpy
    only, so it is the same on every OpenCV build (opencv-contrib's ``cv2.saliency`` is not always the ``cv2`` that
    imports: rapidocr pulls opencv-python-headless, mediapipe opencv-contrib-python, and both install ``cv2``)."""
    grey = cv2.cvtColor(tile, cv2.COLOR_RGB2GRAY) if tile.ndim == 3 else tile
    small = cv2.resize(grey, (SALIENCY_SIDE, SALIENCY_SIDE), interpolation=cv2.INTER_LINEAR_EXACT).astype(np.float64)
    spectrum = np.fft.fft2(small)
    log_amplitude = np.log(np.maximum(np.abs(spectrum), 1e-300))
    residual = log_amplitude - cv2.blur(log_amplitude, (3, 3))
    back = np.abs(np.fft.ifft2(np.exp(residual) * np.exp(1j * np.angle(spectrum))))
    energy = cv2.GaussianBlur(back, (5, 5), 8) ** 2
    peak = float(energy.max())
    energy = (energy / peak if peak > 0 else energy).astype(np.float32)
    return cv2.resize(energy, (tile.shape[1], tile.shape[0]), interpolation=cv2.INTER_LINEAR)


def saliency_share(tile: np.ndarray, focus: np.ndarray | None) -> float | None:
    """Share of the tile's spectral-residual saliency mass that lies on ``focus``."""
    if focus is None:
        return None
    region = focus > 0.5
    if not region.any() or region.all():
        return None
    saliency = spectral_residual(tile).astype(np.float64)
    total = float(saliency.sum())
    if total <= 0:
        return None
    return float(saliency[region].sum() / total)


def _words(text: str) -> set[str]:
    """The words in plain capitals: a text reader often misses an accent."""
    return {plain for word in re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text)) if (plain := plain_letters(word))}


def ocr_recall(tile: np.ndarray, headline: str, read: OcrRead, text: np.ndarray | None = None) -> float | None:
    """Share of the headline's words an OCR engine reads back from the feed-size tile (None without an engine).

    With a ``text`` mask only the headline's own box (plus a margin) is read, so the face and plate cannot confuse the
    engine; the box is still the tile's pixels, enlarged without adding detail."""
    wanted = _words(headline)
    if not wanted or plain_letters(headline) is None:  # another alphabet: the engine reads Latin letters
        return None
    if text is not None and (text > 0.05).any():
        ys, xs = np.where(text > 0.05)
        pad = 4
        tile = tile[
            max(0, ys.min() - pad) : min(tile.shape[0], ys.max() + 1 + pad),
            max(0, xs.min() - pad) : min(tile.shape[1], xs.max() + 1 + pad),
        ]
    enlarged = cv2.resize(tile, (tile.shape[1] * OCR_UPSCALE, tile.shape[0] * OCR_UPSCALE), interpolation=cv2.INTER_CUBIC)
    found = read(Image.fromarray(enlarged))
    if found is None:
        return None
    return len(wanted & _words(" ".join(found))) / len(wanted)


def tesseract_read(image: Image.Image) -> list[str] | None:
    """Words Tesseract reads from a headline crop, or None when the optional OCR stack is not installed.

    Stylised type (gradients, glow, extrusion) trips any single Tesseract setting, so the crop is read three ways (grey
    as one block, grey as sparse text, Otsu-binarised dark-on-white with a margin as sparse text) and the words of all
    three readings count. Tesseract cannot produce a headline word it did not see, so the union stays a read-back."""
    from rushes.screen import tesseract_available  # noqa: PLC0415 - optional OCR stack, loaded only when scoring

    if not tesseract_available():
        return None
    grey = np.asarray(image.convert("L"))
    binary = cv2.threshold(grey, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
    if binary.mean() < 128:
        binary = 255 - binary
    binary = cv2.copyMakeBorder(binary, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255)
    try:
        from rushes.screen import one_thread_tesseract  # noqa: PLC0415

        pytesseract = one_thread_tesseract()
        words: list[str] = []
        for picture, psm in ((grey, 6), (grey, 11), (binary, 11)):
            words += pytesseract.image_to_string(Image.fromarray(picture), config=f"--psm {psm}").split()
        return words
    except Exception:  # noqa: BLE001 - a broken binary or language pack degrades to glyph height and contrast
        return None


def _part(value: float | None, limit: float) -> float | None:
    if value is None:
        return None
    return float(np.clip(value / (limit * HEADROOM), 0, 1)) if limit > 0 else 1.0


EXPRESSION_LIMIT = 0.6  # the expression term counts fully at 1.5 times this (a clear smile with open eyes)


def expression_value(frame: Mapping[str, Any] | None) -> float | None:
    """The expression term from the picker's landmark scores (0..1): 60 % smile, 40 % open eyes, less 0.3 for a mouth
    open mid-word. None when the frame's face was not measured (a scene, a faceless take)."""
    frame = frame or {}
    row = frame.get("expression") or {}
    smile, eye_open = row.get("smile"), frame.get("eye_open")
    if smile is None and eye_open is None:
        return None
    eyes = 1.0 if eye_open is None else float(np.clip(eye_open, 0.0, 1.0))
    value = 0.6 * float(smile or 0.0) + 0.4 * eyes - (0.3 if row.get("mouth_open") else 0.0)
    return float(np.clip(value, 0.0, 1.0))


def score(
    image: Image.Image | np.ndarray,
    layout: Layout,
    limits: Mapping[str, Any] | None = None,
    *,
    expression: float | None = None,
    wordless: bool = False,
) -> dict[str, Any]:
    """Measure one rendered candidate at feed sizes; see the module docstring for what each number means. ``wordless``: a
    picture that has no words by choice: nothing about words is measured, or counted against it.
    ``expression`` (``expression_value`` of the source frame) adds the expression term when the face was measured."""
    lim = limits_from(limits)
    rgb = np.asarray(image.convert("RGB") if isinstance(image, Image.Image) else image, np.uint8)
    read: OcrRead | None = tesseract_read if str(lim["ocr"]) == "auto" else None
    metrics: dict[str, Any] = {"ocr_engine": "none"}
    readable: dict[int, bool] = {}
    parts: list[float | None] = []
    for width in FEED_WIDTHS:
        tile = _tile(rgb, width)
        px = None if layout.text_px_at_320 is None else layout.text_px_at_320 * width / 320
        text_tile = _mask_tile(layout.text, tile.shape[:2])
        contrast = text_contrast(tile, text_tile)
        recall = ocr_recall(tile, layout.headline, read, text_tile) if read is not None else None
        if recall is not None:
            metrics["ocr_engine"] = "tesseract"
        metrics[f"text_px_{width}"] = None if px is None else round(px, 2)
        metrics[f"text_contrast_{width}"] = None if contrast is None else round(contrast, 2)
        metrics[f"ocr_recall_{width}"] = None if recall is None else round(recall, 3)
        min_px = float(lim[f"min_text_px_{width}"])
        readable[width] = (
            px is not None
            and px >= min_px
            and contrast is not None
            and contrast >= float(lim["min_text_contrast"])
            and (recall is None or recall >= OCR_MIN_RECALL)
        )
        parts += [_part(px, min_px), _part(contrast, float(lim["min_text_contrast"])), _part(recall, OCR_MIN_RECALL)]
    feed = _tile(rgb, 320)
    shape = feed.shape[:2]
    face = _mask_tile(layout.face, shape)
    subject = _mask_tile(layout.subject, shape)
    panel = _mask_tile(layout.panel, shape)
    text = _mask_tile(layout.text, shape)
    focus_parts = [mask for mask in (face, panel) if mask is not None and (mask > 0.5).any()]
    if not focus_parts and subject is not None:
        focus_parts = [subject]
    if focus_parts and text is not None:
        # the glyphs and their stroke: two tile pixels around the glyph mask
        focus_parts.append(cv2.dilate((text > 0.05).astype(np.float32), np.ones((5, 5), np.uint8)))
    focus = np.maximum.reduce(focus_parts) if focus_parts else None
    metrics["subject_contrast"] = _round(subject_contrast(feed, subject if subject is not None else face))
    metrics["face_share"] = _round(face_share(face))
    metrics["saliency_share"] = _round(saliency_share(feed, focus))
    metrics["headline_words"] = headline_words(layout.headline)
    max_words = int(lim["max_words"])
    if max_words == 4 and allows_fifth_word(layout.headline):
        max_words = 5
    gates = {
        "readable_at_168": readable[168],
        "readable_at_320": readable[320],
        "subject_contrast": _at_least(metrics["subject_contrast"], lim["min_subject_contrast"]),
        "saliency_on_focus": _at_least(metrics["saliency_share"], lim["min_saliency_share"]),
        "headline_words": 0 < metrics["headline_words"] <= max_words,
    }
    if metrics["face_share"] is not None:
        gates["face_share"] = float(lim["min_face_share"]) <= metrics["face_share"] <= float(lim["max_face_share"])
    parts += [
        _part(metrics["subject_contrast"], float(lim["min_subject_contrast"])),
        _part(metrics["face_share"], float(lim["min_face_share"])),
        _part(metrics["saliency_share"], float(lim["min_saliency_share"])),
        min(1.0, max_words / metrics["headline_words"]) if metrics["headline_words"] else None if wordless else 0.0,
    ]
    if wordless:
        gates.update(readable_at_168=True, readable_at_320=True, headline_words=True)
    metrics["expression"] = _round(expression)
    parts.append(_part(expression, EXPRESSION_LIMIT))
    counted = [part for part in parts if part is not None]
    total = float(np.mean(counted)) if counted else 0.0
    return {"scheme": SCHEME, "metrics": metrics, "gates": gates, "total": round(total, 4)}


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


def _at_least(value: float | None, limit: Any) -> bool:
    return value is not None and value >= float(limit)


def rank(scores: list[Mapping[str, Any]]) -> list[int]:
    """1-based rank of each score by ``total`` (ties keep candidate order)."""
    order = sorted(range(len(scores)), key=lambda index: (-float(scores[index]["total"]), index))
    ranks = [0] * len(scores)
    for position, index in enumerate(order, 1):
        ranks[index] = position
    return ranks


def score_targets(root: Path | str, limits: Mapping[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Render and score a reference set (``docs/assets/thumbs-target``): ``{name: score}`` for every target in its
    ``targets.json``."""
    base = Path(root)
    out: dict[str, dict[str, Any]] = {}
    for name, target in sorted(json.loads((base / "targets.json").read_text(encoding="utf-8"))["targets"].items()):
        brief = json.loads((base / name / "brief.json").read_text(encoding="utf-8"))
        result = render_brief(brief, base_dir=base / name)
        out[name] = score(result.image, layout_from_render(brief, result, face_present=bool(target["face"])), limits)
    return out


STUDY_SCHEME = "rushes.thumb-study/1"
# What a study of outlier thumbnails (videos that far outperformed their channel) has in common, as five parts 0..1:
STUDY_LAYOUTS = {"before_after": 1.0, "scene": 1.0, "subject": 0.5}  # before/after or scene first; a face on a plate less
STUDY_TOP = 0.42  # words count as "near the top" when their centre is in this top share of the frame
STUDY_COLOURFUL = 0.35  # share of the tile in clear colour (HSV saturation and value >= 0.35) that counts in full
STUDY_DARK = 0.25  # share of the tile near black (value < 0.18) above which the colour part falls
STUDY_SUBJECT = 0.10  # area share of the largest salient region that counts in full


def _stray_text(rgb: np.ndarray, text: np.ndarray | None) -> int | None:
    """Words an OCR engine reads outside the thumbnail's own type (a logo, a sign, generated lettering); None
    without Tesseract."""
    from rushes.screen import tesseract_available  # noqa: PLC0415 - optional OCR stack

    if not tesseract_available():
        return None
    image = rgb.copy()
    if text is not None and (text > 0.05).any():
        covered = cv2.dilate((text > 0.05).astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
        image[covered] = np.median(image.reshape(-1, 3), axis=0).astype(np.uint8)
    try:
        from rushes.screen import one_thread_tesseract  # noqa: PLC0415

        pytesseract = one_thread_tesseract()
        data = pytesseract.image_to_data(Image.fromarray(image), config="--psm 11", output_type=pytesseract.Output.DICT)
    except Exception:  # noqa: BLE001 - a broken OCR install means no reading, not a failed score
        return None
    return sum(
        1
        for word, confidence in zip(data["text"], data["conf"], strict=False)
        if len(re.sub(r"[^A-Za-z0-9]", "", str(word))) >= 3 and float(confidence) >= 70
    )


def _largest_salient(tile: np.ndarray) -> float:
    saliency = cv2.GaussianBlur(np.nan_to_num(spectral_residual(tile)), (0, 0), 4)
    salient = (saliency > 2.5 * float(saliency.mean())).astype(np.uint8)
    count, _labels, stats, _centres = cv2.connectedComponentsWithStats(salient, connectivity=8)
    if count <= 1:
        return 0.0
    return float(stats[1:, cv2.CC_STAT_AREA].max()) / salient.size


def study(
    image: Image.Image | np.ndarray,
    *,
    layout: str,
    words: str,
    text: np.ndarray | None = None,
    subject: np.ndarray | None = None,
    stray_text: Callable[[np.ndarray, np.ndarray | None], int | None] = _stray_text,
) -> dict[str, Any]:
    """Score a thumbnail on what outlier thumbnails share: a before/after or scene first; no words, or a few near
    the top; no logo or stray lettering; colour rather than black; one large readable subject. ``total`` is the mean
    of the parts that could be measured (``no_logo`` needs Tesseract)."""
    rgb = np.asarray(image.convert("RGB") if isinstance(image, Image.Image) else image, np.uint8)
    height = rgb.shape[0]
    count = headline_words(words)
    near_top = None
    if count and text is not None and (text > 0.05).any():
        near_top = float(np.nonzero((text > 0.05).any(axis=1))[0].mean()) / height <= STUDY_TOP
    if count == 0:
        words_part = 1.0
    elif count <= 3:
        words_part = 1.0 if near_top in (True, None) else 0.7
    else:
        words_part = 0.4 if count == 4 else 0.0
    tile = _tile(rgb, 320)
    hsv = cv2.cvtColor(tile, cv2.COLOR_RGB2HSV).astype(np.float32) / np.array([180, 255, 255], np.float32)
    colourful = float(((hsv[..., 1] >= 0.35) & (hsv[..., 2] >= 0.35)).mean())
    dark = float((hsv[..., 2] < 0.18).mean())
    colour_part = float(np.clip(colourful / STUDY_COLOURFUL, 0, 1) * (1 - np.clip((dark - STUDY_DARK) / 0.35, 0, 1)))
    largest = _largest_salient(tile)
    if subject is not None:
        largest = max(largest, float((_mask_tile(subject, tile.shape[:2]) > 0.5).mean()))
    stray = stray_text(rgb, text)
    parts: dict[str, float | None] = {
        "layout": STUDY_LAYOUTS.get(layout, 0.5),
        "words": words_part,
        "no_logo": None if stray is None else (1.0 if stray == 0 else 0.0),
        "colour": round(colour_part, 4),
        "one_subject": round(float(np.clip(largest / STUDY_SUBJECT, 0, 1)), 4),
    }
    counted = [value for value in parts.values() if value is not None]
    return {
        "scheme": STUDY_SCHEME,
        "metrics": {
            "words": count,
            "words_near_top": near_top,
            "stray_words": stray,
            "colourful_share": round(colourful, 4),
            "dark_share": round(dark, 4),
            "largest_subject_share": round(largest, 4),
        },
        "parts": parts,
        "total": round(float(np.mean(counted)), 4),
    }
