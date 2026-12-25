"""Text inside B-roll under the captions: find it, and lift the captions clear of it (#194).

A B-roll clip often carries its own text in the bottom of the frame, where the caption band sits: an animated map's
year counter and timeline, a chart's axis values and title, a legend. A caption there hides exactly what the viewer
needs to read the picture, and a scrim behind the caption (``rushes.caption_scrim``) keeps the caption legible but
still covers the clip's text.

So the captions stage reads the text in the lower part of each B-roll clip (OCR of a few frames, ``span_text``; all of the
frame where a caption reaches higher) and,
for every B-roll span whose text meets the captions' columns, raises the baseline of every cue over that span just
enough to clear it (``lift_for_text``). One baseline per span, so the captions do not jump while the clip plays; never
higher than ``MAX_LIFT`` above the default and never into an overlay. When there is text there too, the cues go to the
top of the frame if that is clear (``TOP_BASELINE``, #433), and stay at the bottom when nothing is. Without an OCR engine nothing moves and
``captions.json`` says so (``placement.text_probe``).

Boxes are normalised ``(x, y, w, h)`` of the frame; times are output seconds.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from .captions_place import EPS, SEAM_S, Box, cue_box, intersection, together

TEXT_REGION = 0.6  # only text whose bottom lies below this share of the frame height can meet the caption band
TEXT_MARGIN = 0.012  # clearance kept between the caption box and the clip's text (share of the frame height)
MAX_LIFT = 0.2  # a cue moves up at most this share of the frame height; past that the clip's text is the frame
TOP_BASELINE = 0.16  # the top slot: the baseline of a cue that finds no clear room low in the frame
TOP_MARGIN = 0.05  # its box keeps this share of the frame height clear above it
OCR_WIDTH = 1280  # frames are read at this width (axis labels are ~10 px high at 1280)
SAMPLE_S = 1.0  # a span is read every this many seconds (a counter or an axis moves), at least at its start and end
MAX_SAMPLES = 6  # and at most this many frames per span
_WORD = re.compile(r"\w\w|\d")  # a real token: two word characters or a digit (not OCR speckle such as "=" or "i")
MIN_CONFIDENCE = 50.0  # OCR confidence (0..100) a token needs: map textures and curves read as words at 20-40
SURE_CONFIDENCE = 75.0  # a token with no other token on its row needs this much
TEXT_H = (0.008, 0.06)  # a token's height as a share of the frame: smaller is speckle, taller is a shape, not type
TALL_H = 0.25  # unless it reads clearly (``SURE_CONFIDENCE``): a headline this tall is type (``tall``)
READ_FROM = TEXT_REGION + 0.12  # a box that reaches above this may meet text over that part, or a row its edge cut in half


def sample_offsets(duration: float) -> list[float]:
    """Seconds into a span of ``duration`` to read: every ``SAMPLE_S`` from just inside the start to just inside the
    end, at most ``MAX_SAMPLES``, evenly spread."""
    if duration <= 0:
        return []
    edge = min(0.2, duration / 4)
    n = max(2, min(MAX_SAMPLES, math.ceil((duration - 2 * edge) / SAMPLE_S) + 1))
    return [round(edge + k * (duration - 2 * edge) / (n - 1), 3) for k in range(n)]


def text_in_frame(img, ocr: Callable, region: float = TEXT_REGION, tall: bool = False) -> list[Box]:  # noqa: ANN001
    """Normalised boxes of the text tokens in the lower part of ``img`` (a PIL image; below ``region`` of its height),
    read by ``ocr(img) -> (boxes, engine)`` (``rushes.screen.ocr_boxes``: pixel boxes ``[x, y, w, h]`` with their
    ``text``). ``tall``: also type up to ``TALL_H`` high that reads clearly."""
    W, H = img.size
    top = int(H * max(0.0, min(1.0, region)))
    boxes, _engine = ocr(img.crop((0, top, W, H)))
    cand = []
    for b in boxes:
        x, y, w, h = (float(v) for v in b["box"])
        conf = float(b.get("confidence", 100.0))
        if not _WORD.search(str(b.get("text", ""))) or conf < MIN_CONFIDENCE or h / H < TEXT_H[0]:
            continue
        if h / H > TEXT_H[1] and not (tall and h / H <= TALL_H and conf >= SURE_CONFIDENCE):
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
    spans: Sequence[dict],
    read: Callable[[Path, list[float]], list],
    ocr: Callable,
    region: float = TEXT_REGION,
    tall: bool = False,
) -> dict[int, list[Box]]:
    """``{span index: text boxes}`` for every B-roll span with a rendered ``clip``: the union of the text found in its
    sampled frames (``sample_offsets``; ``read(clip, seconds) -> [PIL images]``) below ``region`` of the frame
    (``tall``: ``text_in_frame``)."""
    out: dict[int, list[Box]] = {}
    for k, s in enumerate(spans):
        clip = Path(str(s.get("clip") or ""))
        if not s.get("clip") or not clip.is_file():
            continue
        found: list[Box] = []
        for img in read(clip, sample_offsets(float(s["out1"]) - float(s["out0"]))):
            found += text_in_frame(img, ocr, region, tall)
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
    """Raise, in place, the baseline of the cues (``placed``: ``captions_place.place_cues`` records with ``t0``,
    ``t1``, ``baseline``, ``box``, ``cx`` and their ``lines``) over every B-roll span whose ``text`` meets them: one
    baseline per span, the highest the span's cues need to keep ``TEXT_MARGIN`` above the text in their columns. A cue
    over two spans takes the higher one, or a higher one still that clears the text of both. ``text`` covers the lower part
    of the frame; where a box reaches higher than that (``READ_FROM``), all the clip's text counts (``whole(k)``, read only
    then). A lift over ``MAX_LIFT``, or into an ``overlays(t0, t1)`` box, is not made: the span's cues go to the top of the
    frame together when they are clear of all the clip's text and of the overlays there, and lie within the B-roll. Else the
    cue keeps its place and carries a ``warning``. ``slot`` (``bottom``, ``lifted``, ``top``) and ``slot_why`` say what was chosen. Every cue over a span gets ``text_overlap`` (share of its box
    over the clip's text, after the lift). Returns the number of cues lifted."""
    default = float(cfg["position"])
    over = lambda p, s: together(float(p["t0"]), float(p["t1"]), float(s["out0"]), float(s["out1"]))  # noqa: E731
    text, all_of = dict(text), {}

    def everything(k: int) -> list[Box]:
        if k not in all_of:
            all_of[k] = [*text[k], *(whole(k) if whole is not None else [])]
        return all_of[k]

    def raised(cues: list[dict], ks: list[int], base: float | None = None) -> float | None:
        """The baseline at which ``cues`` clear the text of the spans ``ks`` (from ``base`` up), None when they do."""
        x0, x1 = min(p["box"][0] for p in cues), max(p["box"][0] + p["box"][2] for p in cues)
        # Every pass clears the text at or under the band where it now sits: a lift over a chart's axis can land the
        # band on its legend or data labels, so it rises again until none meets it (or past MAX_LIFT: the warning).
        while True:
            band_top = min(p["box"][1] + (0.0 if base is None else base - float(p["baseline"])) for p in cues)
            if whole is not None and band_top - TEXT_MARGIN < READ_FROM:
                text.update({k: everything(k) for k in ks})
            cols = [t for k in ks for t in text[k] if t[0] < x1 and x0 < t[0] + t[2]]
            hits = [t for t in cols if t[1] + t[3] > band_top - TEXT_MARGIN]
            if not hits:
                return base
            top = min(t[1] for t in hits)
            # the baseline whose box bottom sits TEXT_MARGIN above the text, for the tallest box among the span's cues
            nb = min(top - TEXT_MARGIN - (p["box"][1] + p["box"][3] - float(p["baseline"])) for p in cues)
            if base is not None and nb >= base - EPS:
                return base
            base = nb
            if default - base > MAX_LIFT + EPS:
                return base

    need: dict[int, float] = {}
    for k in list(text):
        cues = [p for p in placed if over(p, spans[k])]
        if cues and (base := raised(cues, [k])) is not None:
            need[k] = base
    clear = lambda p, box: not any(intersection(box, o) > EPS for o in overlays(float(p["t0"]), float(p["t1"])))  # noqa: E731
    fits = lambda p, base: (  # noqa: E731
        default - base <= MAX_LIFT + EPS and clear(p, cue_box(p, base, cfg, W, H, float(p.get("cx", 0.5))))
    )
    on_text = lambda p: [k for k in text if over(p, spans[k])]  # noqa: E731

    def within(p: dict, ks: list[int]) -> bool:  # the clips ``ks``, one after the other, cover the whole cue
        at = float(p["t0"])
        for a, b in sorted((float(spans[k]["out0"]), float(spans[k]["out1"])) for k in ks):
            at = max(at, b) if a <= at + SEAM_S else at
        return at >= float(p["t1"]) - SEAM_S

    def top_clear(p: dict, k: int) -> bool:
        box = _top_box(p, cfg, W, H, top_margin)[1]
        return clear(p, box) and text_overlap(_grown(box), everything(k)) == 0

    tops: dict[int, dict[int, tuple[float, Box]]] = {}  # span -> its cues' boxes at the top, where that is clear for all of them
    for k, base in need.items():
        cues = [(i, p) for i, p in enumerate(placed) if over(p, spans[k])]
        if whole is None or all(fits(p, base) for _, p in cues):
            continue
        # a cue that runs on over the speaker keeps out of the top: a face may be there. One that also shows over another
        # clip (the next one, or both in a crossfade) goes along when the top is clear there too
        cues = [(i, p) for i, p in cues if within(p, on := on_text(p)) and all(top_clear(p, j) for j in on if j != k)]
        boxes = {i: _top_box(p, cfg, W, H, top_margin) for i, p in cues}
        if boxes and all(top_clear(p, k) for _, p in cues):
            tops[k] = boxes
    lifted = 0
    for i, p in enumerate(placed):
        ks = on_text(p)
        if not ks:
            continue
        p["slot"], p["slot_why"] = "bottom", "no text of the clip under it"
        base = min([need[k] for k in ks if k in need], default=float(p["baseline"]))
        if len(ks) > 1 and base < float(p["baseline"]) - EPS and fits(p, base):  # clear of the one clip, maybe not of the other
            base = min(base, raised([p], ks, base) or base)
        top = next((tops[k][i] for k in ks if i in tops.get(k, {})), None)
        if top is not None:
            p["baseline"], p["box"], p["lifted"] = top[0], top[1], "broll_text"
            p["slot"], p["slot_why"] = "top", "the clip has text at the bottom and above it"
            lifted += 1
        elif base < float(p["baseline"]) - EPS:
            t0, t1 = float(p["t0"]), float(p["t1"])
            if not fits(p, base):
                p["slot_why"] = "no clear room: the clip has text there and above it"
                p["warning"] = (
                    f"text inside the B-roll under the caption at {t0:.2f}-{t1:.2f} s: no clear baseline within "
                    f"{MAX_LIFT:.0%} of the frame above it, the caption stays"
                )
            else:
                box = cue_box(p, base, cfg, W, H, float(p.get("cx", 0.5)))
                p["baseline"], p["box"], p["lifted"] = round(base, 4), box, "broll_text"
                p["slot"], p["slot_why"] = "lifted", "just above the clip's own text"
                lifted += 1
        p["text_overlap"] = round(max(text_overlap(p["box"], text.get(k, [])) for k in ks), 4)
    return lifted


def _top_box(cue: dict, cfg: dict, W: int, H: int, margin: float) -> tuple[float, Box]:
    """The baseline and box of ``cue`` at the top: ``TOP_BASELINE``, or lower when its rows need the room."""
    cx = float(cue.get("cx", 0.5))
    height = 0.5 - cue_box(cue, 0.5, cfg, W, H, cx)[1]  # from the baseline up to the top of the box
    base = round(max(TOP_BASELINE, margin + height), 4)
    return base, cue_box(cue, base, cfg, W, H, cx)


def _grown(box: Box) -> Box:
    return (box[0], box[1] - TEXT_MARGIN, box[2], box[3] + 2 * TEXT_MARGIN)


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
