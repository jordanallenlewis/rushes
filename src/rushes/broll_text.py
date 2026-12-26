"""Text inside B-roll under the captions: find it, and lift the captions clear of it (#194).

A B-roll clip often carries its own text in the bottom of the frame, where the caption band sits: an animated map's
year counter and timeline, a chart's axis values and title, a legend. A caption there hides exactly what the viewer
needs to read the picture, and a scrim behind the caption (``rushes.caption_scrim``) keeps the caption legible but
still covers the clip's text.

So the captions stage reads the text in the lower part of each B-roll clip (OCR of a few frames, ``span_text``) and,
for every B-roll span whose text meets the captions' columns, raises the baseline of every cue over that span just
enough to clear it (``lift_for_text``). One baseline per span, so the captions do not jump while the clip plays; never
higher than ``MAX_LIFT`` above the default and never into an overlay or large spoken words. When something else of the
clip is under the cues there (a headline, a drawing, a face), they go to the first place, higher up or at the top of the frame
(``TOP_BASELINE``, #433), where the clip surely shows nothing (``rushes.broll_room``); with no such place they stay on
that baseline, or at the bottom, and carry a warning. Without an OCR engine nothing moves and
``captions.json`` says so (``placement.text_probe``).

Boxes are normalised ``(x, y, w, h)`` of the frame; times are output seconds.
"""

from __future__ import annotations

import functools
import math
import re
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
from PIL import Image

from .broll_room import Clips, on_features
from .caption_colour import covered
from .captions_place import EPS, LINE_H, SEAM_S, Box, cue_box, intersection, together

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
    twice = lambda a, b: tallest > TEXT_H[1] and intersection(a, b) > EPS  # noqa: E731  (one token, two readings)
    return [bx for bx, alone in cand if alone or any(o is not bx and row(bx, o) and not twice(bx, o) for o, _ in cand)]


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
    usual_text: dict[int, list[Box]] | None = None,
) -> int:
    """Choose, in place, a slot for the cues (``placed``: ``captions_place.place_cues`` records with ``t0``, ``t1``,
    ``baseline``, ``box``, ``cx`` and their ``lines``) over every B-roll span.

    The *usual* place comes first: where they are, or one baseline per span just above the text ``usual_text`` in their
    columns (small type in the lower part of the clip, ``text`` when not given). When text is under a cue there, all
    of them go above all the ``text`` in their columns, if nothing else is known to be there; else each cue by itself. At most ``MAX_LIFT`` up, and clear of every
    ``overlays(t0, t1)`` box and of the spoken words that stand there as large type meanwhile (a cue's ``large``: their
    boxes). A cue over two spans takes the higher place, or a higher one still that is clear of the text of both; times
    less than ``SEAM_S`` apart are no time together
    (``captions_place.together``). Never raised onto text: then they stay where they are. When something is known to be under a cue
    there (any ``text``, headlines included; what a data clip draws, ``drawn(k)``: the mask of
    ``caption_colour.drawn_part``, None for any other clip; for raised cues a figure
    on a plain ground or a face too, ``clips``), the span's
    cues go together to the first place that is surely clear: ``lifted`` (at most ``MAX_LIFT`` up), else ``top``
    (``whole(k)``: all the text of the clip, read only now). Surely clear means that the clip shows nothing at all there
    and that nobody's face can be there (``clips.closed``). Only cues that lie within the clips move there: over the
    speaker a face may be up there. When only the other clip of a cue over two is in the way, that cue looks for a place of
    its own and the rest of the span goes on without it.

    With no such place, or any doubt, the cues take the usual place, so a choice never covers text that the usual place
    keeps clear; what lies under them is in ``warning`` (not for a mere drawing under a cue that stays: that is the
    ground of most charts). ``slot`` and ``slot_why`` say what was chosen and why, ``lifted`` what it made room for
    (``LIFTED``). Every cue over a span gets ``text_overlap`` (share of its box over the clip's text, where it ends up).
    Returns the number of cues moved."""
    default = float(cfg["position"])
    times = lambda p: (float(p["t0"]), float(p["t1"]))  # noqa: E731
    over = lambda p, s: together(*times(p), float(s["out0"]), float(s["out1"]))  # noqa: E731
    shown = [[k for k in text if over(p, spans[k])] for p in placed]  # the clips under every cue

    def at(p: dict, base: float) -> Box:
        return cue_box(p, base, cfg, W, H, float(p.get("cx", 0.5)))

    def on_large(p: dict, base: float) -> bool:  # with the room all text gets: letters reach out of their box
        return covers_text(at(p, base), p.get("large") or ())

    def blocked(p: dict, base: float) -> bool:  # by an overlay, large type or the edge of the frame (``cue_box`` cuts there)
        above = 0.5 - at(p, 0.5)[1]
        on_card = any(intersection(at(p, base), o) > EPS for o in overlays(*times(p)))
        return base - above < EDGE_ROOM or on_card or on_large(p, base)

    def lifts(boxes: dict[int, list[Box]]) -> dict[int, float]:  # span -> the baseline its text asks for
        got = {k: _lift_over([p for p, ks in zip(placed, shown) if k in ks], boxes.get(k, []), default) for k in text}
        return {k: base for k, base in got.items() if base is not None}

    def on_drawing(ks: list[int], box: Box) -> bool:
        masks = [m for k in ks if drawn is not None and (m := drawn(k)) is not None]
        return any(covered(m, box) > DRAWN_MAX for m in masks)

    need, on_text = lifts(text if usual_text is None else usual_text), lifts(text)
    read = [[t for k in ks for t in text[k]] for ks in shown]  # all the text read under every cue

    def lies_on(i: int, box: Box, raised: bool) -> str:
        """What is known to be under cue ``i`` at ``box``: "text", what else, or ""."""
        p, ks = placed[i], shown[i]
        if text_overlap(box, read[i]) > 0:
            return "text"
        if on_drawing(ks, box):
            return "drawing"
        if clips is None or not raised:
            return ""
        if any(clips.drawn_on(k, *times(p), box) for k in ks if drawn is None or drawn(k) is None):
            return "a figure"  # a chart's drawing was looked for with ``drawn``
        return "a face" if any(on_features(box, f) for k in ks for f in clips.faces(k) or []) else ""

    def fits(i: int, base: float) -> bool:
        return base < float(placed[i]["baseline"]) - EPS and default - base <= MAX_LIFT + EPS and not blocked(placed[i], base)

    def free(i: int, base: float) -> bool:  # nothing is known to be there
        return fits(i, base) and not lies_on(i, at(placed[i], base), True)

    def low(i: int) -> float:
        """Just above the small text, else where cue ``i`` is."""
        base = min((need[k] for k in shown[i] if k in need), default=float(placed[i]["baseline"]))
        return base if fits(i, base) and text_overlap(at(placed[i], base), read[i]) == 0 else float(placed[i]["baseline"])

    lows = [low(i) for i in range(len(placed))]
    on_it = [text_overlap(at(p, b), read[i]) > 0 for i, (p, b) in enumerate(zip(placed, lows))]
    over_span = {k: [i for i, ks in enumerate(shown) if k in ks] for k in text}
    # above all the text of the clip, for all its cues, when one of them would lie on text and it is free for each
    shared = {
        k: base for k, base in on_text.items() if any(on_it[i] for i in over_span[k]) and all(free(i, base) for i in over_span[k])
    }

    def usual_base(i: int) -> float:
        base = min((shared[k] for k in shown[i] if k in shared), default=None)
        if base is not None and base < lows[i] - EPS and free(i, base):
            return base
        if not on_it[i]:
            return lows[i]
        higher = min((on_text[k] for k in shown[i] if k in on_text), default=lows[i]), _lift_over([placed[i]], read[i], default)
        return next((b for b in higher if b is not None and free(i, b)), lows[i])

    usual: list[tuple[float, Box]] = []  # where every cue goes unless a better place is surely clear
    for i, p in enumerate(placed):
        base = usual_base(i)
        usual.append((round(base, 4), at(p, base)) if base < float(p["baseline"]) - EPS else (float(p["baseline"]), p["box"]))

    @functools.cache
    def under(i: int) -> str:
        """What is known to be under cue ``i`` at its usual place."""
        return lies_on(i, usual[i][1], usual[i][0] < float(placed[i]["baseline"]) - EPS)

    def closed(i: int, base: float, known: Callable[[int], list[Box]]) -> str:
        """Why a place above the usual one is not surely clear for cue ``i``, in words for the top; "" when it is."""
        p, ks, box = placed[i], shown[i], at(placed[i], base)
        if on_large(p, base):
            return "large spoken words stand there for a part of the time"
        if base >= float(p["baseline"]) - EPS or blocked(p, base):
            return "there is no room at the top"
        if any(covers_text(box, known(k)) for k in ks):
            return "the clip has text at the top too"
        if why := next((why for k in ks if clips is not None and (why := clips.closed(k, *times(p), box))), ""):
            return why
        return "the clip draws at the top too" if on_drawing(ks, box) else ""

    whole_text = functools.cache(lambda k: whole(k) if whole is not None else [])
    moves: dict[int, tuple[float, str]] = {}  # cue -> a surely clear place and its slot
    not_top: dict[int, str] = {}  # cue -> why it cannot go to the top
    within = lambda p, s: _over_all(p, [s])  # noqa: E731
    groups = [[i for i, ks in enumerate(shown) if k in ks and within(placed[i], spans[k])] for k in text]
    single = set(range(len(placed))).difference(*groups)
    groups += [[i] for i in sorted(single) if len(shown[i]) > 1 and _over_all(placed[i], [spans[k] for k in shown[i]])]

    def settle(group: list[int]) -> bool:
        """Send the cues of ``group`` together to the first surely clear place; False when there is none."""
        if not any(map(under, group)):
            return True
        steps = (round(default - n * LIFT_STEP, 4) for n in range(1, math.floor(MAX_LIFT / LIFT_STEP + EPS) + 1))
        low = next((b for b in steps if not any(closed(i, b, lambda k: text[k]) for i in group)), None)
        if low is not None:
            moves.update({i: (low, "lifted") for i in group})
            return True
        if whole is None:
            return False
        tops = {i: _top_slot(placed[i], cfg, W, H, top_margin) for i in group}
        tall = any(at(placed[i], b)[1] + at(placed[i], b)[3] > TOP_THIRD for i, b in tops.items())
        why = "there is no room at the top" if tall else next((x for i in group if (x := closed(i, tops[i], whole_text))), "")
        if why:
            not_top.update(dict.fromkeys(group, why))
        else:
            moves.update({i: (tops[i], "top") for i in group})
        return not why

    for group in groups:
        if settle(group):
            continue
        alone = [i for i in group if len(shown[i]) == 1]
        if len(group) > 1 and len(alone) < len(group):  # the other clip of some may be in the way: the rest without them
            settle(alone)
            for i in group:
                if i not in alone and i not in moves:
                    settle([i])
    moved = 0
    for i, (p, ks) in enumerate(zip(placed, shown)):
        if not ks:
            continue
        for_text, trouble = any(k in on_text for k in ks), under(i)
        kind = "the text of the clip" if for_text else "what the clip draws"
        base, slot = moves.get(i, (usual[i][0], "lifted" if usual[i][0] < float(p["baseline"]) - EPS else "bottom"))
        p["slot"] = slot
        if slot == "bottom":
            p["slot_why"] = "no text of the clip was found here"
        elif slot == "lifted":
            p["slot_why"] = f"just clear of {kind}"
        else:
            p["slot_why"] = f"{kind} is under the usual place, with no clear room just above it"
        if slot != "bottom":
            p["baseline"], p["box"] = (base, at(p, base)) if i in moves else usual[i]
            p["lifted"] = LIFTED[not for_text]
            moved += 1
        if i not in moves and trouble:
            also = f": {not_top[i]}" if i in not_top else ""
            what = {"text": "has text", "drawing": "draws"}.get(trouble, "shows " + trouble)
            p["slot_why"] = f"the clip {what} here and no other place is clear{also}"
            if trouble != "drawing":
                shows = "text inside the B-roll" if trouble == "text" else f"{trouble} in the B-roll"
                p["warning"] = (
                    f"{shows} under the caption at {times(p)[0]:.2f}-{times(p)[1]:.2f} s: no clear baseline "
                    f"within {MAX_LIFT:.0%} of the frame above it, nor at the top{also}, the caption "
                    + ("stays" if slot == "bottom" else f"is just above small text, where the clip {what}")
                )
        seen = whole_text if slot == "top" else lambda k: text[k]
        p["text_overlap"] = round(max(text_overlap(p["box"], seen(k)) for k in ks), 4)
    return moved


def _over_all(p: dict, spans: Sequence[dict]) -> bool:
    """Whether the B-roll ``spans`` show for the whole cue, one after the other, with the speaker nowhere between: nor
    through a fade."""
    fade = lambda s, side: float(s.get(side, s.get("fade") or 0.0) or 0.0)  # noqa: E731
    at = float(p["t0"]) + SEAM_S
    for s in sorted(spans, key=lambda s: float(s["out0"])):
        if float(s["out0"]) + fade(s, "fade_in") <= at + EPS:
            at = max(at, float(s["out1"]) - fade(s, "fade_out") + SEAM_S)
    return at >= float(p["t1"])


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


def _top_slot(cue: dict, cfg: dict, W: int, H: int, margin: float) -> float:
    """The baseline of ``cue`` at the top: ``TOP_BASELINE``, or lower when its rows need the room."""
    above = 0.5 - cue_box(cue, 0.5, cfg, W, H, float(cue.get("cx", 0.5)))[1]  # from the baseline up to the top of the box
    return round(max(TOP_BASELINE, margin + above), 4)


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
