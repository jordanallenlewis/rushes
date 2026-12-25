"""Text inside B-roll under the captions: find it, and lift the captions clear of it (#194).

A B-roll clip often carries its own text in the bottom of the frame, where the caption band sits: an animated map's
year counter and timeline, a chart's axis values and title, a legend. A caption there hides exactly what the viewer
needs to read the picture, and a scrim behind the caption (``rushes.caption_scrim``) keeps the caption legible but
still covers the clip's text.

So the captions stage reads the text in the lower part of each B-roll clip (OCR of a few frames, ``span_text``) and,
for every B-roll span whose text meets the captions' columns, raises the baseline of every cue over that span just
enough to clear it (``lift_for_text``). One baseline per span, so the captions do not jump while the clip plays; never
higher than ``MAX_LIFT`` above the default and never into an overlay. When no such place is clear the cues go to the top
of the frame, if that is clear (``TOP_BASELINE``, #433), and stay at the bottom when nothing is. Without an OCR engine
nothing moves and ``captions.json`` says so (``placement.text_probe``).

Boxes are normalised ``(x, y, w, h)`` of the frame; times are output seconds.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from .captions_place import EPS, LINE_H, Box, cue_box, intersection

TEXT_REGION = 0.6  # only text whose bottom lies below this share of the frame height can meet the caption band
TEXT_MARGIN = 0.012  # clearance kept between the caption box and the clip's text (share of the frame height)
MAX_LIFT = 0.2  # a cue moves up at most this share of the frame height; past that the clip's text is the frame
TOP_BASELINE = 0.16  # the top slot: the baseline of a cue that finds no clear room low in the frame
TOP_THIRD = 0.34  # and ends above this share: lower it would be in the middle of the picture
TOP_MARGIN = 0.05  # its box keeps this share of the frame height clear above it
SPAN_SLACK = 0.05  # a cue that starts or ends this many seconds outside a span still lies within it (frame rounding)
OCR_WIDTH = 1280  # frames are read at this width (axis labels are ~10 px high at 1280)
SAMPLE_S = 1.0  # a span is read every this many seconds (a counter or an axis moves), at least at its start and end
MAX_SAMPLES = 6  # and at most this many frames per span
_WORD = re.compile(r"\w\w|\d")  # a real token: two word characters or a digit (not OCR speckle such as "=" or "i")
MIN_CONFIDENCE = 50.0  # OCR confidence (0..100) a token needs: map textures and curves read as words at 20-40
SURE_CONFIDENCE = 75.0  # a token with no other token on its row needs this much
TEXT_H = (0.008, 0.06)  # a token's height as a share of the frame: smaller is speckle, taller is a shape, not type


def lowest_unread(cfg: dict) -> float:
    """The share of the frame height above which no cue of the ``[captions]`` keys ``cfg`` can land when it is lifted:
    text is read from there down. ``TEXT_REGION``, or higher for large type, several rows or a high caption line (an
    upright video), so that a lifted cue never lands on text that nothing looked for (#433)."""
    rows = max(1, int(cfg.get("lines", 1))) + 1  # a forced merge may take one row more
    size = float(cfg.get("size", 0.05))
    top = float(cfg.get("position", 0.915)) - MAX_LIFT - size * (1 + (rows - 1) * LINE_H) - size * 0.5 - TEXT_MARGIN
    return round(max(0.0, min(TEXT_REGION, top)), 4)


def sample_offsets(duration: float) -> list[float]:
    """Seconds into a span of ``duration`` to read: every ``SAMPLE_S`` from just inside the start to just inside the
    end, at most ``MAX_SAMPLES``, evenly spread."""
    if duration <= 0:
        return []
    edge = min(0.2, duration / 4)
    n = max(2, min(MAX_SAMPLES, math.ceil((duration - 2 * edge) / SAMPLE_S) + 1))
    return [round(edge + k * (duration - 2 * edge) / (n - 1), 3) for k in range(n)]


def text_in_frame(img, ocr: Callable, region: float = TEXT_REGION) -> list[Box]:  # noqa: ANN001
    """Normalised boxes of the text tokens in the lower part of ``img`` (a PIL image; below ``region`` of its height),
    read by ``ocr(img) -> (boxes, engine)`` (``rushes.screen.ocr_boxes``: pixel boxes ``[x, y, w, h]`` with their
    ``text``)."""
    W, H = img.size
    top = int(H * max(0.0, min(1.0, region)))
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


def text_rows(boxes: Sequence[dict]) -> list[str]:
    """The lines of text in one frame's OCR tokens (pixel ``box``, ``text``, ``confidence``): the tokens that read
    clearly (``SURE_CONFIDENCE``), side by side on a row, left to right."""
    rows: list[list[dict]] = []
    for b in sorted((b for b in boxes if float(b.get("confidence", 100.0)) >= SURE_CONFIDENCE), key=lambda b: b["box"][1]):
        mid = b["box"][1] + b["box"][3] / 2
        row = next((r for r in rows if r[0]["box"][1] <= mid < r[0]["box"][1] + r[0]["box"][3]), None)
        if row is None:
            rows.append([b])
        else:
            row.append(b)
    return [" ".join(str(b["text"]) for b in sorted(r, key=lambda b: b["box"][0])) for r in rows]


def span_text(
    spans: Sequence[dict], read: Callable[[Path, list[float]], list], ocr: Callable, region: float = TEXT_REGION
) -> dict[int, list[Box]]:
    """``{span index: text boxes}`` for every B-roll span with a rendered ``clip``: the union of the text found in its
    sampled frames (``sample_offsets``; ``read(clip, seconds) -> [PIL images]``) below ``region`` of the frame."""
    out: dict[int, list[Box]] = {}
    for k, s in enumerate(spans):
        clip = Path(str(s.get("clip") or ""))
        if not s.get("clip") or not clip.is_file():
            continue
        found: list[Box] = []
        for img in read(clip, sample_offsets(float(s["out1"]) - float(s["out0"]))):
            found += text_in_frame(img, ocr, region)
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
    whole: Callable[[int], list[Box]] | None = None,
    top_margin: float = TOP_MARGIN,
) -> int:
    """Choose, in place, the first clear slot for the cues (``placed``: ``captions_place.place_cues`` records with
    ``t0``, ``t1``, ``baseline``, ``box``, ``cx`` and their ``lines``) over every B-roll span whose ``text`` meets them:

    1. ``bottom``: where they are, when no text of the clip is under them;
    2. ``lifted``: one baseline per span, the highest the span's cues need to keep ``TEXT_MARGIN`` above the text in
       their columns, at most ``MAX_LIFT`` up and clear of every ``overlays(t0, t1)`` box. A cue over two spans takes the
       higher one;
    3. ``top``: the span's cues together at the top of the frame, clear of the clip's text there (``whole(k)``: all of it,
       read only now) and of the overlays. Only the cues that lie within the span: over the speaker a face may be there.

    With no clear slot the cue keeps its place and carries a ``warning``. ``slot`` and ``slot_why`` say what was chosen
    and why. Every cue over a span gets ``text_overlap`` (share of its box over the clip's text, where it ends up).
    Returns the number of cues moved."""
    default = float(cfg["position"])
    over = lambda p, s: float(p["t0"]) < float(s["out1"]) and float(s["out0"]) < float(p["t1"])  # noqa: E731
    need: dict[int, float] = {}
    for k, boxes in text.items():
        cues = [p for p in placed if over(p, spans[k])]
        if (base := _lift_over(cues, boxes, default)) is not None:
            need[k] = base

    def clear(p: dict, box: Box) -> bool:
        return not any(intersection(box, o) > EPS for o in overlays(float(p["t0"]), float(p["t1"])))

    def at(p: dict, base: float) -> Box:
        return cue_box(p, base, cfg, W, H, float(p.get("cx", 0.5)))

    def room(p: dict, base: float) -> bool:
        return default - base <= MAX_LIFT + EPS and clear(p, at(p, base))

    tops: dict[int, dict[int, tuple[float, Box]]] = {}  # span -> its cues' places at the top, when all of them are clear
    whole_text: dict[int, list[Box]] = {}
    for k, base in need.items():
        cues = [(i, p) for i, p in enumerate(placed) if over(p, spans[k])]
        if whole is None or all(room(p, base) for _, p in cues):
            continue
        t0, t1 = float(spans[k]["out0"]) - SPAN_SLACK, float(spans[k]["out1"]) + SPAN_SLACK
        boxes = {i: _top_slot(p, cfg, W, H, top_margin) for i, p in cues if t0 <= float(p["t0"]) and float(p["t1"]) <= t1}
        if not boxes or not all(bx[1] + bx[3] <= TOP_THIRD and clear(placed[i], bx) for i, (_, bx) in boxes.items()):
            continue
        whole_text[k] = whole(k)
        if not any(covers_text(bx, whole_text[k]) for _, bx in boxes.values()):
            tops[k] = boxes
    lifted = 0
    for i, p in enumerate(placed):
        ks = [k for k in text if over(p, spans[k])]
        if not ks:
            continue
        p["slot"], p["slot_why"] = "bottom", "no text of the clip under it"
        base = min([need[k] for k in ks if k in need], default=float(p["baseline"]))
        top = next((tops[k][i] for k in ks if i in tops.get(k, {})), None)
        if top is not None:
            p["baseline"], p["box"], p["lifted"] = *top, "broll_text"
            p["slot"], p["slot_why"] = "top", "the clip has text under the usual place and no clear room just above it"
            lifted += 1
        elif base < float(p["baseline"]) - EPS and room(p, base):
            p["baseline"], p["box"], p["lifted"] = round(base, 4), at(p, base), "broll_text"
            p["slot"], p["slot_why"] = "lifted", "just above the text of the clip"
            lifted += 1
        elif base < float(p["baseline"]) - EPS:
            t0, t1 = float(p["t0"]), float(p["t1"])
            p["slot_why"] = "the clip has text here and no other place is clear"
            p["warning"] = (
                f"text inside the B-roll under the caption at {t0:.2f}-{t1:.2f} s: no clear baseline within "
                f"{MAX_LIFT:.0%} of the frame above it, nor at the top, the caption stays"
            )
        seen = lambda k: whole_text.get(k, []) if top is not None else text.get(k, [])  # noqa: E731,B023
        p["text_overlap"] = round(max(text_overlap(p["box"], seen(k)) for k in ks), 4)
    return lifted


def _lift_over(cues: list[dict], boxes: Sequence[Box], default: float) -> float | None:
    """The one baseline that keeps every cue ``TEXT_MARGIN`` above the text ``boxes`` in the cues' columns, None when no
    text is under them. It may lie over ``MAX_LIFT`` up: then there is no such place.

    Every pass clears the text at or under the band where it now sits: a lift over a chart's axis can land the band on
    its legend or data labels, so it rises again until none meets it."""
    if not cues or not boxes:
        return None
    x0, x1 = min(p["box"][0] for p in cues), max(p["box"][0] + p["box"][2] for p in cues)
    cols = [t for t in boxes if t[0] < x1 and x0 < t[0] + t[2]]
    base: float | None = None
    while base is None or default - base <= MAX_LIFT + EPS:
        band_top = min(p["box"][1] + (0.0 if base is None else base - float(p["baseline"])) for p in cues)
        hits = [t for t in cols if t[1] + t[3] > band_top - TEXT_MARGIN]
        if not hits:
            break
        top = min(t[1] for t in hits)
        # the baseline whose box bottom sits TEXT_MARGIN above the text, for the tallest box among the span's cues
        nb = min(top - TEXT_MARGIN - (p["box"][1] + p["box"][3] - float(p["baseline"])) for p in cues)
        if base is not None and nb >= base - EPS:
            break
        base = nb
    return base


def _top_slot(cue: dict, cfg: dict, W: int, H: int, margin: float) -> tuple[float, Box]:
    """The baseline and box of ``cue`` at the top: ``TOP_BASELINE``, or lower when its rows need the room."""
    cx = float(cue.get("cx", 0.5))
    above = 0.5 - cue_box(cue, 0.5, cfg, W, H, cx)[1]  # from the baseline up to the top of the box
    base = round(max(TOP_BASELINE, margin + above), 4)
    return base, cue_box(cue, base, cfg, W, H, cx)


def covers_text(card: Box, text: Sequence[Box]) -> bool:
    """Whether a floating card (the presenter inset over a B-roll span, #694) would cover any of the clip's ``text``
    (a legend, a label), each box grown by ``TEXT_MARGIN`` on every side."""
    pad = TEXT_MARGIN
    return any(intersection(card, (t[0] - pad, t[1] - pad, t[2] + 2 * pad, t[3] + 2 * pad)) > EPS for t in text)


def card_blocks(spans: Sequence[dict], text: dict[int, list[Box]], t0: float, t1: float) -> list[tuple[float, float, Box]]:
    """``(out0, out1, box)`` of every piece of text inside the B-roll spans that overlap ``[t0, t1)``, each box grown by
    ``TEXT_MARGIN`` on every side: what a floating card (a footage credit, a lower third) must keep clear of while
    that span shows."""
    pad = TEXT_MARGIN
    return [
        (float(spans[k]["out0"]), float(spans[k]["out1"]), (b[0] - pad, b[1] - pad, b[2] + 2 * pad, b[3] + 2 * pad))
        for k, boxes in text.items()
        if float(spans[k]["out0"]) < t1 and t0 < float(spans[k]["out1"])
        for b in boxes
    ]


def clear_window(t0: float, t1: float, busy: Sequence[tuple[float, float]], min_s: float) -> tuple[float, float] | None:
    """The longest stretch of ``[t0, t1]`` (at least ``min_s``) outside every ``busy`` ``(start, end)`` interval: where a
    card can show while no text-carrying B-roll is on screen. None when there is none."""
    free, at = [], t0
    for a, b in sorted(busy):
        if a > at:
            free.append((at, min(a, t1)))
        at = max(at, b)
        if at >= t1:
            break
    if at < t1:
        free.append((at, t1))
    free = [(a, b) for a, b in free if b - a >= min_s - EPS]
    return max(free, key=lambda w: w[1] - w[0]) if free else None


def frame_reader(width: int = OCR_WIDTH) -> Callable[[Path, list[float]], list]:
    """``read(clip, seconds) -> [PIL images]``: the clip's frames nearest those seconds, at ``width``, in gray."""
    from PIL import Image  # noqa: PLC0415

    from .caption_scrim import CLIP_FPS, _decode  # noqa: PLC0415

    def read(clip: Path, seconds: list[float]) -> list:
        want = {int(round(t * CLIP_FPS)) for t in seconds}
        frames = _decode(clip, CLIP_FPS, width, want)
        return [Image.fromarray(np.asarray(frames[i])) for i in sorted(frames)]

    return read
