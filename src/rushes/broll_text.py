"""Text inside B-roll under the captions: find it, and lift the captions clear of it (#194).

A B-roll clip often carries its own text in the bottom of the frame, where the caption band sits: an animated map's
year counter and timeline, a chart's axis values and title, a legend. A caption there hides exactly what the viewer
needs to read the picture, and a scrim behind the caption (``rushes.caption_scrim``) keeps the caption legible but
still covers the clip's text.

So the captions stage reads the text in the lower part of each B-roll clip (OCR of a few frames, ``span_text``) and,
for every B-roll span whose text meets the captions' columns, raises the baseline of every cue over that span just
enough to clear it (``lift_for_text``). One baseline per span, so the captions do not jump while the clip plays; never
higher than ``MAX_LIFT`` above the default and never into an overlay. When no such place is clear the cues go to the top
of the frame, if that is clear (``TOP_BASELINE``, #433) of the clip's text, large headlines included, of a busy picture
and of faces (``rushes.broll_room``), and stay at the bottom when nothing is. Without an OCR engine nothing moves and
``captions.json`` says so (``placement.text_probe``).

Boxes are normalised ``(x, y, w, h)`` of the frame; times are output seconds.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
from PIL import Image

from .broll_room import Clips, on_features
from .caption_colour import covered
from .captions_place import EPS, LINE_H, Box, cue_box, intersection

TEXT_REGION = 0.6  # only text whose bottom lies below this share of the frame height can meet the caption band
TEXT_MARGIN = 0.012  # clearance kept between the caption box and the clip's text (share of the frame height)
MAX_LIFT = 0.2  # a cue moves up at most this share of the frame height; past that the clip's text is the frame
TOP_BASELINE = 0.16  # the top slot: the baseline of a cue that finds no clear room low in the frame
EDGE_ROOM = 0.01  # a raised box keeps this share of the frame height clear of the top edge
TOP_THIRD = 0.34  # and ends above this share: lower it would be in the middle of the picture
TOP_MARGIN = 0.05  # its box keeps this share of the frame height clear above it
LIFT_STEP = 0.005  # a clear place over a drawing is looked for in steps of this share of the frame height
DRAWN_MAX = 0.02  # a caption box may cover this share of drawn picture: a tip of a bar, a coded edge
LIFTED = ("broll_text", "broll_data")  # why a cue was moved: the clip's own text, or what a data clip draws
SPAN_SLACK = 0.05  # a cue that starts or ends this many seconds outside a span still lies within it (frame rounding)
OCR_WIDTH = 1280  # frames are read at this width (axis labels are ~10 px high at 1280)
SAMPLE_S = 1.0  # a span is read every this many seconds (a counter or an axis moves), at least at its start and end
MAX_SAMPLES = 6  # and at most this many frames per span
_WORD = re.compile(r"\w\w|\d")  # a real token: two word characters or a digit (not OCR speckle such as "=" or "i")
MIN_CONFIDENCE = 50.0  # OCR confidence (0..100) a token needs: map textures and curves read as words at 20-40
SURE_CONFIDENCE = 75.0  # a token with no other token on its row needs this much
TEXT_H = (0.008, 0.06)  # a token's height as a share of the frame: smaller is speckle, taller is a shape or a headline
HEADLINE_H = 0.35  # type up to this tall is read for the captions (`text_in_frame`, ``tallest``)
HEADROOM = 0.12  # headlines are looked for this much higher than ``region``: one that is cut in half cannot be read
COARSE = 3  # headlines are read at a third of the size as well: the reader misses some of them when they are large
# a tall token alone on its row is a figure ("7", "2.4", "+3") or more than two letters: a pole reads as "tf", "1" or "0"
_HEADLINE = re.compile(r"\w\W*\w\W*\w|\d\W*\d|[2-9]")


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


def text_in_frame(
    img, ocr: Callable, region: float = TEXT_REGION, tallest: float = TEXT_H[1], coarse: Callable | None = None
) -> list[Box]:  # noqa: ANN001
    """Normalised boxes of the text tokens in the lower part of ``img`` (a PIL image; below ``region`` of its height),
    read by ``ocr(img) -> (boxes, engine)`` (``rushes.screen.ocr_boxes``: pixel boxes ``[x, y, w, h]`` with their
    ``text``). ``tallest``: the tallest type that counts (``HEADLINE_H``: headlines too, which must read clearly;
    ``coarse`` reads the smaller picture they are looked for in, or ``ocr``)."""
    W, H = img.size
    top = int(H * max(0.0, min(1.0, region - (HEADROOM if tallest > TEXT_H[1] else 0.0))))
    part = img.crop((0, top, W, H))
    boxes, _engine = ocr(part)
    if tallest > TEXT_H[1]:
        small = part.resize((max(1, part.width // COARSE), max(1, part.height // COARSE)), Image.Resampling.LANCZOS)
        sx, sy = part.width / small.width, part.height / small.height
        # small type can read as one tall box down there: where the full picture has a clear line of it, that holds
        lines = [
            tuple(b["box"])
            for b in boxes
            if float(b.get("confidence", 100.0)) >= SURE_CONFIDENCE and _WORD.search(str(b["text"]))
        ]
        for b in (coarse or ocr)(small)[0]:
            x, y, w, h = b["box"]
            box = (x * sx, y * sy, w * sx, h * sy)
            if box[3] > TEXT_H[1] * H and not any(intersection(box, s) > 0 for s in lines if s[3] < box[3] / 2):
                boxes = [*boxes, b | {"box": list(box)}]
    cand = []
    for b in boxes:
        x, y, w, h = (float(v) for v in b["box"])
        conf = float(b.get("confidence", 100.0))
        word, tall = str(b.get("text", "")), h / H > TEXT_H[1]
        least = SURE_CONFIDENCE if tall else MIN_CONFIDENCE
        if not _WORD.search(word) or conf < least or not TEXT_H[0] <= h / H <= tallest or y + top + h < region * H:
            continue
        alone = conf >= SURE_CONFIDENCE and (not tall or bool(_HEADLINE.search(word)))
        cand.append(((round(x / W, 4), round((y + top) / H, 4), round(w / W, 4), round(h / H, 4)), alone))
    # type comes in rows (axis values, a timeline, a legend); one token alone on its row must read clearly, since a
    # texture (a cloud, a coastline) sometimes reads as a short word at middling confidence
    row = lambda a, b: a[1] < b[1] + b[3] and b[1] < a[1] + a[3]  # noqa: E731
    beside = lambda a, b: row(a, b) and intersection(a, b) <= EPS  # noqa: E731  (not the same token read twice)
    return [bx for bx, alone in cand if alone or any(beside(bx, o) for o, _ in cand)]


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
    tallest: float = TEXT_H[1],
    coarse: Callable | None = None,
) -> dict[int, list[Box]]:
    """``{span index: text boxes}`` for every B-roll span with a rendered ``clip``: the union of the text found in its
    sampled frames (``sample_offsets``; ``read(clip, seconds) -> [PIL images]``) below ``region`` of the frame, up to
    ``tallest`` high (`text_in_frame`)."""
    out: dict[int, list[Box]] = {}
    for k, s in enumerate(spans):
        clip = Path(str(s.get("clip") or ""))
        if not s.get("clip") or not clip.is_file():
            continue
        found: list[Box] = []
        for img in read(clip, sample_offsets(float(s["out1"]) - float(s["out0"]))):
            found += text_in_frame(img, ocr, region, tallest, coarse)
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
    drawn: Callable[[int], np.ndarray | None] | None = None,
    clips: Clips | None = None,
) -> int:
    """Choose, in place, the first clear slot for the cues (``placed``: ``captions_place.place_cues`` records with
    ``t0``, ``t1``, ``baseline``, ``box``, ``cx`` and their ``lines``) over every B-roll span whose ``text`` meets them:

    1. ``bottom``: where they are, when no text of the clip is under them;
    2. ``lifted``: one baseline per span, the highest the span's cues need to keep ``TEXT_MARGIN`` above the text in
       their columns, at most ``MAX_LIFT`` up, inside the frame, clear of every ``overlays(t0, t1)`` box, of a
       headline nobody could read on a plain ground (``clips.drawn_on``) and of the faces in the clip (``clips.faces``,
       where a face finder runs). A cue over two spans takes a place clear of the
       text of both;
    3. ``top``: the span's cues together at the top of the frame, clear of the clip's text there (``whole(k)``: all of it,
       read only now), of the overlays, of a busy picture and of faces (``clips.closed``: also where nobody can tell).
       Only the cues that lie within the span: over the speaker a face may be there.

    Over a data clip (``drawn(k)``: the mask of ``caption_colour.drawn_part``, None for any other clip) a slot must be
    clear of what the clip draws too (#998); when none is, the first one clear of its text is taken, as for any clip.

    With no slot clear of text the cue keeps its place and carries a ``warning``. ``slot`` and ``slot_why`` say what was
    chosen and why, ``lifted`` what it made room for (``LIFTED``). Every cue over a span gets ``text_overlap`` (share of
    its box over the clip's text, where it ends up). Returns the number of cues moved."""
    default = float(cfg["position"])
    times = lambda p: (float(p["t0"]), float(p["t1"]))  # noqa: E731
    over = lambda p, s: float(p["t0"]) < float(s["out1"]) and float(s["out0"]) < float(p["t1"])  # noqa: E731

    def clear(p: dict, box: Box) -> bool:
        return not any(intersection(box, o) > EPS for o in overlays(float(p["t0"]), float(p["t1"])))

    def at(p: dict, base: float) -> Box:
        return cue_box(p, base, cfg, W, H, float(p.get("cx", 0.5)))

    def off_faces(p: dict, box: Box) -> bool:
        return clips is None or not any(on_features(box, f) for k in text if over(p, spans[k]) for f in clips.faces(k) or [])

    def free_ground(p: dict, box: Box) -> bool:  # a chart's drawing is looked for with ``drawn``
        ks = [k for k in text if over(p, spans[k]) and (drawn is None or drawn(k) is None)]
        return clips is None or not any(clips.drawn_on(k, *times(p), box) for k in ks)

    def room(p: dict, base: float) -> bool:
        above = 0.5 - at(p, 0.5)[1]  # from the baseline to the top of the box: ``cue_box`` cuts a box at the frame's edge
        if default - base > MAX_LIFT + EPS or base - above < EDGE_ROOM:
            return False
        box = at(p, base)
        return clear(p, box) and free_ground(p, box) and off_faces(p, box)

    def within(p: dict, s: dict) -> bool:  # over the speaker a face may be up there
        return float(s["out0"]) - SPAN_SLACK <= float(p["t0"]) and float(p["t1"]) <= float(s["out1"]) + SPAN_SLACK

    def fits(i: int, base: float, box: Box) -> bool:  # the top slot
        return base < default - EPS and box[1] + box[3] <= TOP_THIRD and clear(placed[i], box)

    def closed(k: int, slots: dict[int, tuple[float, Box]]) -> str:  # why the cues cannot go to their places at the top
        if any(covers_text(bx, whole_text[k]) for _, bx in slots.values()):
            return "the clip has text at the top too"
        if clips is None:
            return ""
        return next((why for i, (_, bx) in slots.items() if (why := clips.closed(k, *times(placed[i]), bx))), "")

    need: dict[int, float] = {}  # span -> the lifted baseline its text asks for
    free_of_drawing: dict[int, float] = {}  # span -> the lifted baseline clear of its drawing as well
    on_text: set[int] = set()  # spans with text under their cues
    tops: dict[int, dict[int, tuple[float, Box]]] = {}  # span -> its cues' places at the top, when all of them are clear
    whole_text: dict[int, list[Box]] = {}
    not_top: dict[int, str] = {}  # span -> why its cues cannot go to the top
    for k, boxes in text.items():
        cues = [(i, p) for i, p in enumerate(placed) if over(p, spans[k])]
        if not cues:
            continue
        base = _lift_over([p for _, p in cues], boxes, default)
        if base is not None:
            need[k] = base
            on_text.add(k)
        lifts = base is None or all(room(p, base) for _, p in cues)
        mask = drawn(k) if drawn is not None else None
        on_drawing = mask is not None and any(
            covered(mask, p["box"] if base is None else at(p, base)) > DRAWN_MAX for _, p in cues
        )
        if lifts and not on_drawing:
            continue
        inside = [(i, p) for i, p in cues if within(p, spans[k])]
        if on_drawing and mask is not None and inside:
            free = _free_lift(inside, boxes, mask, at, room, default if base is None else base, default)
            if free is not None:
                free_of_drawing[k] = free
                continue
        if whole is None:
            continue
        top = {i: _top_slot(p, cfg, W, H, top_margin) for i, p in inside}
        if not top or not all(fits(i, *slot) for i, slot in top.items()):
            continue
        if lifts and mask is not None and any(covered(mask, bx) > DRAWN_MAX for _, bx in top.values()):
            continue  # the drawing is there too: a place clear of the text was found already
        whole_text[k] = whole(k)
        if why := closed(k, top):
            not_top[k] = why
        else:
            tops[k] = top
    moved = 0
    for i, p in enumerate(placed):
        ks = [k for k in text if over(p, spans[k])]
        if not ks:
            continue
        p["slot"], p["slot_why"] = "bottom", "nothing of the clip to keep clear of"
        top = next((tops[k][i] for k in ks if i in tops.get(k, {})), None)
        for_text = any(k in on_text for k in ks)
        kind = "the text of the clip" if for_text else "what the clip draws"
        # A place found for one clip may lie on the next one's text: a cue over both needs one that is clear in each.
        own = {free_of_drawing[k] for k in ks if k in free_of_drawing and within(p, spans[k])}
        own |= {need[k] for k in ks if k in need}
        all_text = [t for k in ks for t in text[k]]
        if len(ks) > 1 and for_text and (both := _free_lift([(i, p)], all_text, None, at, room, default, default)) is not None:
            own.add(both)
        fit = lambda b: b < default - EPS and room(p, b) and text_overlap(at(p, b), all_text) == 0  # noqa: E731,B023
        drawings = [m for k in ks if drawn is not None and (m := drawn(k)) is not None]
        off = lambda b: all(covered(m, at(p, b)) <= DRAWN_MAX for m in drawings)  # noqa: E731,B023
        lifts = sorted((b for b in own if fit(b)), key=lambda b: (not off(b), -b))
        if top is None and for_text and not lifts and len(ks) > 1 and whole is not None and _over_all(p, [spans[k] for k in ks]):
            slot = _top_slot(p, cfg, W, H, top_margin)  # over clips side by side: clear in every one of them
            if fits(i, *slot):
                for k in ks:
                    if k not in whole_text:
                        whole_text[k] = whole(k)
                    if why := closed(k, {i: slot}):
                        not_top[k] = why
                        break
                else:
                    top = slot
        why_low = next((f": {not_top[k]}" for k in ks if k in not_top), "")
        if top is not None:
            p["baseline"], p["box"], p["lifted"] = *top, LIFTED[not for_text]
            p["slot"], p["slot_why"] = "top", f"{kind} is under the usual place, with no clear room just above it"
            moved += 1
        elif lifts:
            p["baseline"], p["box"], p["lifted"] = round(lifts[0], 4), at(p, lifts[0]), LIFTED[not for_text]
            p["slot"], p["slot_why"] = "lifted", f"just clear of {kind}"
            moved += 1
        elif text_overlap(p["box"], all_text) > 0:  # its own box, not that of another cue over the clip
            t0, t1 = float(p["t0"]), float(p["t1"])
            p["slot_why"] = "the clip has text here and no other place is clear" + why_low
            p["warning"] = (
                f"text inside the B-roll under the caption at {t0:.2f}-{t1:.2f} s: no clear baseline within "
                f"{MAX_LIFT:.0%} of the frame above it, nor at the top{why_low}, the caption stays"
            )
        elif not off(float(p["baseline"])):
            p["slot_why"] = "the clip draws here and no other place is clear" + why_low
        seen = lambda k: whole_text.get(k, []) if top is not None else text.get(k, [])  # noqa: E731,B023
        p["text_overlap"] = round(max(text_overlap(p["box"], seen(k)) for k in ks), 4)
    return moved


def _over_all(p: dict, spans: Sequence[dict]) -> bool:
    """Whether the B-roll ``spans`` show for the whole cue, one after the other, with the speaker nowhere between."""
    at = float(p["t0"]) + SPAN_SLACK
    for s in sorted(spans, key=lambda s: float(s["out0"])):
        if float(s["out0"]) <= at + EPS:
            at = max(at, float(s["out1"]) + SPAN_SLACK)
    return at >= float(p["t1"])


def _free_lift(
    cues: list[tuple[int, dict]],
    text: Sequence[Box],
    mask: np.ndarray | None,
    at: Callable[[dict, float], Box],
    room: Callable[[dict, float], bool],
    start: float,
    default: float,
) -> float | None:
    """The lowest baseline above ``start``, at most ``MAX_LIFT`` over the ``default``, where every cue is clear of the
    drawn ``mask`` (None: nothing is drawn), of the clip's ``text`` and of the overlays."""
    for n in range(1, math.floor((start - default + MAX_LIFT) / LIFT_STEP + EPS) + 1):
        base = round(start - n * LIFT_STEP, 4)
        boxes = [at(p, base) for _, p in cues]
        if all((mask is None or covered(mask, bx) <= DRAWN_MAX) and not covers_text(bx, text) for bx in boxes) and all(
            room(p, base) for _, p in cues
        ):
            return base
    return None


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
    from .caption_scrim import CLIP_FPS, _decode  # noqa: PLC0415

    def read(clip: Path, seconds: list[float]) -> list:
        want = {int(round(t * CLIP_FPS)) for t in seconds}
        frames = _decode(clip, CLIP_FPS, width, want)
        return [Image.fromarray(np.asarray(frames[i])) for i in sorted(frames)]

    return read
