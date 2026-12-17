"""Text inside B-roll under the captions: find it, and lift the captions clear of it (#194).

A B-roll clip often carries its own text in the bottom of the frame, where the caption band sits: an animated map's
year counter and timeline, a chart's axis values and title, a legend. A caption there hides exactly what the viewer
needs to read the picture, and a scrim behind the caption (``rushes.caption_scrim``) keeps the caption legible but
still covers the clip's text.

So the captions stage reads the text in the lower part of each B-roll clip (OCR of a few frames, ``span_text``) and,
for every B-roll span whose text meets the captions' columns, raises the baseline of every cue over that span just
enough to clear it (``lift_for_text``). One baseline per span, so the captions do not jump while the clip plays; never
higher than ``MAX_LIFT`` above the default and never into an overlay. Without an OCR engine nothing moves and
``captions.json`` says so (``placement.text_probe``).

Boxes are normalised ``(x, y, w, h)`` of the frame; times are output seconds.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from .captions_place import EPS, Box, cue_box, intersection

TEXT_REGION = 0.6  # only text whose bottom lies below this share of the frame height can meet the caption band
TEXT_MARGIN = 0.012  # clearance kept between the caption box and the clip's text (share of the frame height)
MAX_LIFT = 0.2  # a cue moves up at most this share of the frame height; past that the clip's text is the frame
OCR_WIDTH = 1280  # frames are read at this width (axis labels are ~10 px high at 1280)
SAMPLE_S = 1.0  # a span is read every this many seconds (a counter or an axis moves), at least at its start and end
MAX_SAMPLES = 6  # and at most this many frames per span
_WORD = re.compile(r"\w\w|\d")  # a real token: two word characters or a digit (not OCR speckle such as "=" or "i")
MIN_CONFIDENCE = 50.0  # OCR confidence (0..100) a token needs: map textures and curves read as words at 20-40
SURE_CONFIDENCE = 75.0  # a token with no other token on its row needs this much
TEXT_H = (0.008, 0.06)  # a token's height as a share of the frame: smaller is speckle, taller is a shape, not type


def sample_offsets(duration: float) -> list[float]:
    """Seconds into a span of ``duration`` to read: every ``SAMPLE_S`` from just inside the start to just inside the
    end, at most ``MAX_SAMPLES``, evenly spread."""
    if duration <= 0:
        return []
    edge = min(0.2, duration / 4)
    n = max(2, min(MAX_SAMPLES, math.ceil((duration - 2 * edge) / SAMPLE_S) + 1))
    return [round(edge + k * (duration - 2 * edge) / (n - 1), 3) for k in range(n)]


def text_in_frame(img, ocr: Callable) -> list[Box]:  # noqa: ANN001
    """Normalised boxes of the text tokens in the lower part of ``img`` (a PIL image), read by ``ocr(img) -> (boxes,
    engine)`` (``rushes.screen.ocr_boxes``: pixel boxes ``[x, y, w, h]`` with their ``text``)."""
    W, H = img.size
    top = int(H * TEXT_REGION)
    boxes, _engine = ocr(img.crop((0, top, W, H)))
    cand = []
    for b in boxes:
        x, y, w, h = (float(v) for v in b["box"])
        conf = float(b.get("confidence", 100.0))
        if not _WORD.search(str(b.get("text", ""))) or conf < MIN_CONFIDENCE or not TEXT_H[0] <= h / H <= TEXT_H[1]:
            continue
        cand.append(((round(x / W, 4), round((y + top) / H, 4), round(w / W, 4), round(h / H, 4)), conf))
    # type comes in rows (axis values, a timeline, a legend); one token alone on its row must read clearly, since a
    # texture (a cloud, a coastline) sometimes reads as a short word at middling confidence
    row = lambda a, b: a[1] < b[1] + b[3] and b[1] < a[1] + a[3]  # noqa: E731
    return [bx for bx, conf in cand if conf >= SURE_CONFIDENCE or any(o is not bx and row(bx, o) for o, _ in cand)]


def span_text(spans: Sequence[dict], read: Callable[[Path, list[float]], list], ocr: Callable) -> dict[int, list[Box]]:
    """``{span index: text boxes}`` for every B-roll span with a rendered ``clip``: the union of the text found in its
    sampled frames (``sample_offsets``; ``read(clip, seconds) -> [PIL images]``)."""
    out: dict[int, list[Box]] = {}
    for k, s in enumerate(spans):
        clip = Path(str(s.get("clip") or ""))
        if not s.get("clip") or not clip.is_file():
            continue
        found: list[Box] = []
        for img in read(clip, sample_offsets(float(s["out1"]) - float(s["out0"]))):
            found += text_in_frame(img, ocr)
        out[k] = found
    return out


def text_overlap(box: Box, text: Sequence[Box]) -> float:
    """Share of the caption ``box`` covered by the clip's ``text`` boxes."""
    return sum(intersection(box, t) for t in text) / max(box[2] * box[3], EPS)


def lift_for_text(
    placed: list[dict],
    spans: Sequence[dict],
    text: dict[int, list[Box]],
    overlays: Callable[[float, float], list[Box]],
    cfg: dict,
    W: int,
    H: int,
) -> int:
    """Raise, in place, the baseline of the cues (``placed``: ``captions_place.place_cues`` records with ``t0``,
    ``t1``, ``baseline``, ``box``, ``cx`` and their ``lines``) over every B-roll span whose ``text`` meets them: one
    baseline per span, the highest the span's cues need to keep ``TEXT_MARGIN`` above the text in their columns. A cue
    over two spans takes the higher one. A lift over ``MAX_LIFT``, or into an ``overlays(t0, t1)`` box, is not made:
    the cue keeps its place and carries a ``warning``. Every cue over a span gets ``text_overlap`` (share of its box
    over the clip's text, after the lift). Returns the number of cues lifted."""
    default = float(cfg["position"])
    over = lambda p, s: float(p["t0"]) < float(s["out1"]) and float(s["out0"]) < float(p["t1"])  # noqa: E731
    need: dict[int, float] = {}
    for k, boxes in text.items():
        cues = [p for p in placed if over(p, spans[k])]
        if not cues or not boxes:
            continue
        x0, x1 = min(p["box"][0] for p in cues), max(p["box"][0] + p["box"][2] for p in cues)
        band_top = min(p["box"][1] for p in cues)
        hits = [t for t in boxes if t[0] < x1 and x0 < t[0] + t[2] and t[1] + t[3] > band_top - TEXT_MARGIN]
        if not hits:
            continue
        top = min(t[1] for t in hits)
        # the baseline whose box bottom sits TEXT_MARGIN above the text, for the tallest box among the span's cues
        need[k] = min(top - TEXT_MARGIN - (p["box"][1] + p["box"][3] - float(p["baseline"])) for p in cues)
    lifted = 0
    for p in placed:
        ks = [k for k in text if over(p, spans[k])]
        if not ks:
            continue
        base = min([need[k] for k in ks if k in need], default=float(p["baseline"]))
        if base < float(p["baseline"]) - EPS:
            box = cue_box(p, base, cfg, W, H, float(p.get("cx", 0.5)))
            t0, t1 = float(p["t0"]), float(p["t1"])
            if default - base > MAX_LIFT + EPS or any(intersection(box, o) > EPS for o in overlays(t0, t1)):
                p["warning"] = (
                    f"text inside the B-roll under the caption at {t0:.2f}-{t1:.2f} s: no clear baseline within "
                    f"{MAX_LIFT:.0%} of the frame above it, the caption stays"
                )
            else:
                p["baseline"], p["box"], p["lifted"] = round(base, 4), box, "broll_text"
                lifted += 1
        p["text_overlap"] = round(max(text_overlap(p["box"], text.get(k, [])) for k in ks), 4)
    return lifted


def frame_reader(width: int = OCR_WIDTH) -> Callable[[Path, list[float]], list]:
    """``read(clip, seconds) -> [PIL images]``: the clip's frames nearest those seconds, at ``width``, in gray."""
    from PIL import Image  # noqa: PLC0415

    from .caption_scrim import CLIP_FPS, _decode  # noqa: PLC0415

    def read(clip: Path, seconds: list[float]) -> list:
        want = {int(round(t * CLIP_FPS)) for t in seconds}
        frames = _decode(clip, CLIP_FPS, width, want)
        return [Image.fromarray(np.asarray(frames[i])) for i in sorted(frames)]

    return read
