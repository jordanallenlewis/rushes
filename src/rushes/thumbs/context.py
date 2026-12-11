"""Readable screen context for thumbnails: remove chrome, then find one useful UI region.

The screen is evidence, not a wallpaper.  ``salient_crop`` finds browser/OS edge bands, searches only the remaining
content for a 16:9 crop at 2--3x zoom, and favours edges, text and cursor-like highlights.  Tesseract supplies text
boxes when both its executable and the optional ``pytesseract`` package are present; otherwise the same geometry uses
an edge-density heuristic.  Nothing in this module fetches a model or reaches the network.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter
from scipy import ndimage as ndi

from .. import screen as _screen
from ..screen import GRID, SYSTEM_READOUT, chrome_bounds, chrome_present


def tesseract_available() -> bool:
    """Compatibility seam for thumbnail tests and optional OCR discovery."""
    return _screen.tesseract_available()


def ocr_boxes(img: Image.Image) -> tuple[list[dict[str, Any]], str]:
    """Tesseract words as pixel boxes, or an empty heuristic result when the optional OCR stack is unavailable."""
    return _screen.ocr_boxes(img, tesseract_available)


def _proxy(img: Image.Image) -> tuple[np.ndarray, float]:
    return _screen.proxy(img)


def _edge_map(gray: np.ndarray) -> np.ndarray:
    return _screen.edge_map(gray)


def _integral(a: np.ndarray) -> np.ndarray:
    return _screen.integral(a)


def _window(ii: np.ndarray, x: int, y: int, w: int, h: int) -> float:
    return _screen.window_sum(ii, x, y, w, h)


def _contains(box: list[int], crop: list[int]) -> bool:
    return _screen.contains(box, crop)


def grade_screen(img: Image.Image, variant: int = 0) -> tuple[Image.Image, dict[str, Any]]:
    """A restrained deterministic lift/stretch that makes a cropped UI read at feed size without changing its content."""
    a = np.asarray(img.convert("RGB"), np.float32)
    before = a @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    lo, hi = (float(v) for v in np.percentile(before, (10, 90)))
    variant = max(0, min(2, int(variant)))
    contrast = float(np.clip((78.0 + 10.0 * variant) / max(hi - lo, 1.0), 1.0, 1.28 + 0.16 * variant))
    mid = float(np.median(before))
    lifted = np.clip((a - mid) * contrast + mid, 0, 255)
    mean = float((lifted @ np.array([0.2126, 0.7152, 0.0722], np.float32)).mean())
    gain = float(np.clip((112.0 + 4.0 * variant) / max(mean, 1.0), 1.0, 1.22 + 0.06 * variant))
    lifted = np.clip(lifted * gain, 0, 255)
    after = lifted @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    alo, ahi = (float(v) for v in np.percentile(after, (10, 90)))
    info = {
        "mean_before": round(float(before.mean()), 2),
        "mean_after": round(float(after.mean()), 2),
        "range_before": round(hi - lo, 2),
        "range_after": round(ahi - alo, 2),
        "contrast_gain": round(contrast, 3),
        "brightness_gain": round(gain, 3),
        "variant": variant,
        "bright": bool(float(after.mean()) >= 92.0),
        "high_contrast": bool(ahi - alo >= 58.0),
    }
    return Image.fromarray(np.rint(lifted).astype(np.uint8), "RGB"), info


def salient_crop(
    img: Image.Image,
    zoom: float = 2.4,
    aspect: float = 16 / 9,
    *,
    grade_variant: int = 0,
    focus_max_x: float | None = None,
) -> tuple[Image.Image, dict[str, Any]]:
    """Crop the most readable non-chrome UI region and return the crop plus deterministic evidence."""
    zoom = float(np.clip(zoom, 2.0, 3.0))
    boxes, ocr_engine = ocr_boxes(img)
    chrome = chrome_bounds(img, boxes)
    cx, cy, cw, ch = chrome["content"]
    target_w = min(cw, max(8, round(img.width / zoom)))
    target_h = max(8, round(target_w / aspect))
    if target_h > ch:
        target_h = ch
        target_w = min(cw, max(8, round(target_h * aspect)))
    gray = np.asarray(img.convert("L"), np.float32)
    edge = _edge_map(gray)
    # UI density: stable local edge energy; useful OCR and tiny high-contrast cursor-like islands get extra weight.
    density = ndi.uniform_filter(np.clip(edge, 0, 160), size=(max(3, img.height // 90), max(3, img.width // 160)))
    sal = density + 0.25 * ndi.uniform_filter(np.abs(gray - ndi.uniform_filter(gray, 11)), size=5)
    forbidden = []
    for word in boxes:
        x, y, w, h = word["box"]
        if y >= cy and y + h <= cy + ch:
            if SYSTEM_READOUT.search(str(word.get("text") or "")):
                forbidden.append(word)
                sal[max(cy, y - 8) : min(cy + ch, y + h + 8), max(cx, x - 12) : min(cx + cw, x + w + 12)] -= 180
            else:
                sal[max(cy, y - 3) : min(cy + ch, y + h + 3), max(cx, x - 3) : min(cx + cw, x + w + 3)] += 55
    # A small bright/dark island often is the pointer; it is useful but cannot outweigh readable UI.
    local = np.abs(gray - ndi.uniform_filter(gray, size=15))
    sal += 0.18 * np.clip(local - 45, 0, 120)
    ii = _integral(sal)
    xs = np.linspace(cx, max(cx, cx + cw - target_w), GRID[0]).round().astype(int)
    ys = np.linspace(cy, max(cy, cy + ch - target_h), GRID[1]).round().astype(int)
    best: tuple[float, int, int] | None = None
    for y in sorted(set(ys)):
        for x in sorted(set(xs)):
            score = _window(ii, x, y, target_w, target_h) / max(1, target_w * target_h)
            inside = sum(_contains(w["box"], [x, y, target_w, target_h]) for w in boxes if w not in forbidden)
            blocked = sum(_contains(w["box"], [x, y, target_w, target_h]) for w in forbidden)
            score += min(inside, 12) * 1.8
            score -= blocked * 60.0
            if best is None or score > best[0]:
                best = (score, x, y)
    assert best is not None
    _, x, y = best
    region = [x, y, target_w, target_h]
    crop = img.crop((x, y, x + target_w, y + target_h)).convert("RGB")
    crop_boxes = []
    for word in boxes:
        if _contains(word["box"], region):
            bx, by, bw, bh = word["box"]
            crop_boxes.append({**word, "box": [bx - x, by - y, bw, bh]})
    bad, reasons = chrome_present(crop, crop_boxes)
    focus_boxes = [b for b in crop_boxes if focus_max_x is None or (b["box"][0] + b["box"][2] / 2) / target_w <= focus_max_x]
    if focus_boxes:
        focus_word = max(focus_boxes, key=lambda b: (b["box"][2] * b["box"][3], b["confidence"]))
        bx, by, bw, bh = focus_word["box"]
        focus = [round((bx + bw / 2) / target_w, 4), round((by + bh / 2) / target_h, 4)]
    else:
        sub = sal[y : y + target_h, x : x + target_w].copy()
        if focus_max_x is not None:
            sub[:, max(1, round(focus_max_x * target_w)) :] = sub.min()
        fy, fx = np.unravel_index(int(np.argmax(ndi.gaussian_filter(sub, max(2, target_h / 36)))), sub.shape)
        focus = [round(fx / target_w, 4), round(fy / target_h, 4)]
    crop, grade = grade_screen(crop, grade_variant)
    info = {
        "zoom": round(img.width / target_w, 3),
        "region": region,
        "focus": focus,
        "score": round(best[0], 3),
        "ocr_engine": ocr_engine,
        "ocr_words": len(crop_boxes),
        "chrome": chrome,
        "chrome_present": bad,
        "chrome_reasons": reasons,
        "system_readouts": [w["text"] for w in crop_boxes if SYSTEM_READOUT.search(str(w.get("text") or ""))],
        "grade": grade,
    }
    return crop, info


def screen_backdrop(img: Image.Image, *, stat: bool = False) -> tuple[Image.Image, dict[str, Any]]:
    """Keep a zoomed UI crop recognizable behind the presenter while making headline contrast predictable."""
    radius = max(1.2, img.width / (150 if stat else 190))
    dim = 0.48 if stat else 0.56
    softened = img.convert("RGB").filter(ImageFilter.GaussianBlur(radius=radius))
    softened = ImageEnhance.Brightness(softened).enhance(dim)
    return softened, {"blur_px": round(radius, 2), "brightness": dim, "kind": "stat" if stat else "screen-grid"}


def camera_backdrop(img: Image.Image, *, variant: int = 0) -> tuple[Image.Image, dict[str, Any]]:
    """The presenter's own room behind the cut-out on a camera-only take (no screen to show): blurred hard and dimmed,
    so the face and the words carry the frame and the headline's contrast stays predictable."""
    radius = max(2.0, img.width / (40 if variant % 2 else 56))
    dim = 0.5 if variant % 2 else 0.42
    softened = img.convert("RGB").filter(ImageFilter.GaussianBlur(radius=radius))
    softened = ImageEnhance.Brightness(softened).enhance(dim)
    return softened, {"blur_px": round(radius, 2), "brightness": dim, "kind": "camera-room"}


# ------------------------------------------------------------------------------------------------- B-roll behind
BROLL_SAMPLES = 6  # frames sampled across each B-roll span the edit shows
BROLL_SCORE_W = 480


def _grab_rgb(src: str, t: float, w: int | None) -> np.ndarray | None:
    import io  # noqa: PLC0415
    import subprocess  # noqa: PLC0415

    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, t):.3f}", "-i", src, "-frames:v", "1"]
    cmd += (["-vf", f"scale='min({w},iw)':-2"] if w else []) + ["-f", "image2pipe", "-c:v", "png", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    return np.asarray(Image.open(io.BytesIO(raw)).convert("RGB")) if raw else None


def broll_frames(broll: dict | None, ingest: dict | None = None, samples: int = BROLL_SAMPLES) -> list[dict]:
    """The most colourful, detailed frame of each B-roll insert the edit shows (``work/broll.json`` spans: the insert's
    file and the clip frames ``clip_f0..clip_f1`` actually on screen), best first:
    ``{insert, file, t, colourfulness, detail, luma, score}``. A missing insert file is skipped."""
    from pathlib import Path  # noqa: PLC0415

    from .score import background_stats  # noqa: PLC0415

    broll = broll or {}
    inserts = broll.get("inserts") or {}
    meta = (ingest or {}).get("broll") or {}
    best: dict[str, dict] = {}
    for span in broll.get("spans") or []:
        name = str(span.get("insert") or "")
        f = str((inserts.get(name) or {}).get("file") or (meta.get(name) or {}).get("file") or "")
        if not f or not Path(f).is_file():
            continue
        fps = float((meta.get(name) or {}).get("fps") or broll.get("fps") or 30.0)
        f0 = float(span.get("clip_f0") or 0)
        f1 = float(span.get("clip_f1") or f0 + 1)
        for k in range(max(1, samples)):
            t = (f0 + (f1 - 1 - f0) * (k + 0.5) / max(1, samples)) / fps
            rgb = _grab_rgb(f, t, BROLL_SCORE_W)
            if rgb is None:
                continue
            st = background_stats(rgb)
            score = st["colourfulness"] * float(np.log1p(st["detail"])) * min(1.0, st["luma"] / 60.0)
            row = {"insert": name, "file": f, "t": round(t, 3), **st, "score": round(score, 3)}
            if name not in best or row["score"] > best[name]["score"]:
                best[name] = row
    return sorted(best.values(), key=lambda r: -r["score"])


def broll_words(broll: dict | None, insert: str) -> str:
    """What a B-roll insert shows, in words: its name, its trigger phrases and the phrases its spans matched."""
    broll = broll or {}
    ins = (broll.get("inserts") or {}).get(insert) or {}
    said = [str(s.get("phrase") or "") for s in broll.get("spans") or [] if s.get("insert") == insert]
    return " ".join([insert.replace("-", " ").replace("_", " "), *[str(p) for p in ins.get("phrases") or []], *said])


def broll_at(broll: dict | None, ingest: dict | None, out_t: float | None, slack: float = 3.0) -> dict | None:
    """The B-roll frame the edit shows at (or within ``slack`` s of) output time ``out_t``: the span nearest that time,
    at the matching clip frame (clamped into the span). None when no span is that close or its file is missing."""
    from pathlib import Path  # noqa: PLC0415

    from .score import background_stats  # noqa: PLC0415

    if out_t is None:
        return None
    broll = broll or {}
    best = None
    for span in broll.get("spans") or []:
        o0, o1 = float(span.get("out0") or 0.0), float(span.get("out1") or 0.0)
        gap = max(0.0, o0 - out_t, out_t - o1)
        if gap <= slack and (best is None or gap < best[0]):
            best = (gap, span)
    if best is None:
        return None
    span = best[1]
    name = str(span.get("insert") or "")
    meta = ((ingest or {}).get("broll") or {}).get(name) or {}
    f = str(((broll.get("inserts") or {}).get(name) or {}).get("file") or meta.get("file") or "")
    if not f or not Path(f).is_file():
        return None
    o0, o1 = float(span.get("out0") or 0.0), float(span.get("out1") or 0.0)
    frac = min(1.0, max(0.0, (out_t - o0) / max(1e-6, o1 - o0)))
    c0 = float(span.get("clip_f0") or 0)
    c1 = float(span.get("clip_f1") or c0 + 1)
    t = (c0 + frac * max(0.0, c1 - 1 - c0)) / float(meta.get("fps") or broll.get("fps") or 30.0)
    rgb = _grab_rgb(f, t, BROLL_SCORE_W)
    st = background_stats(rgb) if rgb is not None else {}
    return {"insert": name, "file": f, "t": round(t, 3), **st, "score": None, "at_beat": round(out_t, 3)}


BROLL_MAX_ZOOM = 1.6  # crop at most this far into a B-roll frame to leave its burned-in text out


def text_free_crop(
    size: tuple[int, int], boxes: list[list[float]], aspect: float, max_zoom: float = BROLL_MAX_ZOOM, pad: float = 8.0
) -> tuple[int, int, int, int] | None:
    """The largest ``aspect`` crop of a ``size`` picture that leaves out every text box (padded ``pad`` px), at most
    ``max_zoom`` in; among equal sizes the one nearest the centre. None when no such crop exists."""
    sw, sh = size
    b = np.array([[x0 - pad, y0 - pad, x1 + pad, y1 + pad] for x0, y0, x1, y1 in boxes], np.float32).reshape(-1, 4)
    full_h = min(float(sh), sw / aspect)
    for k in range(41):
        h = full_h / (1.0 + (max_zoom - 1.0) * k / 40)
        w = h * aspect
        xs = np.linspace(0, sw - w, max(2, int((sw - w) // 8) + 2))
        ys = np.linspace(0, sh - h, max(2, int((sh - h) // 8) + 2))
        X, Y = np.meshgrid(xs, ys)
        X, Y = X.ravel(), Y.ravel()
        hit = np.zeros(X.shape, bool)
        for x0, y0, x1, y1 in b:
            hit |= (X < x1) & (X + w > x0) & (Y < y1) & (Y + h > y0)
        ok = ~hit
        if ok.any():
            d = (X + w / 2 - sw / 2) ** 2 + (Y + h / 2 - sh / 2) ** 2
            j = int(np.argmin(np.where(ok, d, np.inf)))
            return round(X[j]), round(Y[j]), round(X[j] + w), round(Y[j] + h)
    return None


def broll_backdrop(row: dict, size: tuple[int, int], text_side: str) -> tuple[Image.Image, dict[str, Any]]:
    """The chosen B-roll frame at full resolution, cover-fitted to ``size``, lightly softened (the subject and words
    stay the sharpest thing) and darkened toward ``text_side`` ("left"/"right") so the headline keeps its contrast.
    Burned-in text (a timestamp, a legend) is cropped out when a crop at most ``BROLL_MAX_ZOOM`` in can leave it out;
    ``info["text_left"]`` lists what OCR still reads in the result (the ``background_no_text`` gate), None without
    an OCR engine."""
    from .score import text_boxes  # noqa: PLC0415

    rgb = _grab_rgb(str(row["file"]), float(row["t"]), None)
    if rgb is None:
        raise ValueError(f"no frame at {row['t']} s in {row['file']}")
    img = Image.fromarray(rgb)
    W, H = size
    found = text_boxes(img)
    crop = None
    if found:
        crop = text_free_crop(img.size, [t["box"] for t in found], W / H)
        if crop is not None:
            img = img.crop(crop)
    left = None
    if found is not None:
        left = [t["text"] for t in (text_boxes(img) or [])] if found else []
    s = max(W / img.width, H / img.height)
    img = img.resize((max(W, round(img.width * s)), max(H, round(img.height * s))), Image.LANCZOS)
    ox, oy = (img.width - W) // 2, (img.height - H) // 2
    img = img.crop((ox, oy, ox + W, oy + H)).filter(ImageFilter.GaussianBlur(radius=max(1.0, W / 960)))
    x = np.linspace(0.0, 1.0, W, dtype=np.float32)
    ramp = x if text_side == "left" else 1.0 - x  # 0 at the text edge, 1 at the subject edge
    gain = 0.42 + 0.48 * np.clip(ramp * 1.6, 0.0, 1.0)
    arr = np.asarray(img, np.float32) * gain[None, :, None]
    out = Image.fromarray(np.clip(np.rint(arr), 0, 255).astype(np.uint8))
    info = {"kind": "broll", "insert": row["insert"], "t": row["t"], "text_side": text_side}
    info |= {"text_found": None if found is None else [t["text"] for t in found], "text_left": left, "crop": crop}
    info |= {k: row.get(k) for k in ("colourfulness", "detail", "luma", "score", "at_beat")}
    return out, info
