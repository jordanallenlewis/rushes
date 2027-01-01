"""Focus and page batches after measurement. Fit and seam batches can also be compared in isolation."""

from __future__ import annotations

import json
import math

from .. import broll as B
from .. import broll_focus as F
from .. import pages
from ..picture import transitions as T
from . import library, text


def _page(shot, n, rows, values):
    left, top, right, bottom, rest, still, when, mark, *coords = values
    vx, vy, sw, sh, x, y, w, h, s, cy = map(float, coords)
    # Python min and max retain the original operand on a tie (including its int type).
    if w == shot["area"][2]:
        w = shot["area"][2]
    if sw == w:
        sw = w
    elif sw == shot["width"]:
        sw = shot["width"]
    want = (s, 0.5, cy)
    line = shot["line"]["box"] if shot.get("line") else None

    def rel(b):
        return [(b[0] - vx) / sw, (b[1] - vy) / sh, b[2] / sw, b[3] / sh]

    box = rel(line or shot["area"])
    moves = []
    if still:
        moves.append(F._as_move(F.Seg(rest, still, 1.0, s, (0.5, 0.5), want[1:]), exact=True))
    if s > 1:
        moves.append(F._as_move(F.Seg(still, max(n, still + 1), s, s, want[1:], want[1:], "linear"), exact=True))
    settled = F._settled({"t": 0.0, "frame": 0}, box, want, rows, True, still)
    settled["phone_px"] = max(settled["phone_px"], round(F.shown_box(rel(shot["area"]), want)[2] * F.PHONE_W, 1))
    return {
        "focus": {
            "moves": moves,
            "settled": [settled],
            "left_out": [],
            "fill": 1.0,
            "rows": [round(r, 4) for r in rows],
            "speed": pages.SPEED,
            "source": "page",
        },
        "page": {
            "crop": (left, top, right, bottom),
            "view": [vx, vy, sw, sh],
            "end": [x, y, w, h],
            "still": still,
            "mark": [when, mark] if line else None,
            "line": F.shown_box(box, want) if line else None,
        },
    }


_LEFT = (
    "the span ends before this box shows",
    "the move cannot finish at rest before the span ends",
    "the span is too short for any push",
)


def _focus(events, entries, boxes, n, rows, fill, speed):
    moves, settled, omitted = [], [], []
    cur, at = F.IDENTITY, 0

    def hold(until):
        if until > at and cur[0] > 1.0 + 1e-9:
            moves.append(F._as_move(F.Seg(at, until, cur[0], cur[0], cur[1:], cur[1:], "linear")))

    for i, k, start, stop, reason, clear, partial, s, cx, cy in events:
        row = {"t": entries[i]["t"] if i < len(entries) else None, "frame": k}
        if partial >= 0:
            row["partial"] = round(float(partial), 3)
        if reason:
            omitted.append(row | {"reason": _LEFT[reason - 1]})
            continue
        if stop > start:
            want = float(s), float(cx), float(cy)
            hold(start)
            moves.append(F._as_move(F.Seg(start, stop, cur[0], want[0], cur[1:], want[1:])))
            cur, at = want, stop
        if i < len(entries) and boxes[i] is not None:
            settled.append(F._settled(row, boxes[i], cur, rows, clear, stop))
    hold(n)
    result = {"moves": moves, "settled": settled, "left_out": omitted}
    if moves or settled:
        result |= {"fill": fill, "rows": [round(r, 4) for r in rows], "speed": speed}
    return result


def pictures(jobs: list, fps: float, out: tuple, band: tuple | None, cfg: dict) -> list | None:
    """Page areas and focus tracks for every span in this edit, in placement order."""
    if library() is None:
        return None
    rows = F.usable_rows(band)
    fill = float(cfg.get("focus_fill") or F.FOCUS_FILL)
    speed = float(cfg.get("focus_speed") or F.FOCUS_SPEED)
    limit = float(cfg.get("focus_max_scale") or F.FOCUS_MAX_SCALE)
    data = []
    tracks = []
    try:
        for shot, entries, sp, count, src, crop, fit in jobs:
            n = int(sp["f1"]) - int(sp["f0"])
            vals = [n, bool(shot)]
            if shot:
                if (rows[1] - rows[0]) * out[1] < 1:
                    return None
                vals.extend([shot["width"], shot["height"], out[1] / out[0], *shot["area"], bool(shot.get("line"))])
            vals.append(bool(entries))
            boxes = []
            if entries:
                for e in entries:
                    b = e["box"]
                    boxes.append(F.to_frame(b, src, crop, fit, out) if b and b[2] > 0 and b[3] > 0 else None)
                vals.extend(
                    [
                        int(sp.get("clip_f0") or 0),
                        max(1, min(int(count), int(sp.get("clip_f1") or count))),
                        float(sp.get("speed") or 1.0),
                        sp.get("overrun") == "loop",
                        *F.content_box(src, crop, fit, out),
                        [[e["t"], *(b or [0] * 4)] for e, b in zip(entries, boxes)],
                    ]
                )
            tracks.append(boxes)
            data.append(vals)
        ask = json.dumps([fps, *rows, fill, limit, speed, data], allow_nan=False, separators=(",", ":")).encode()
    except (TypeError, KeyError, ValueError, ZeroDivisionError, OverflowError):
        return None
    if (raw := text("broll_pictures", ask, room=len(ask) * 2 + 256)) is None:
        return None
    results = []
    for job, boxes, vals, decisions in zip(jobs, tracks, data, json.loads(raw)[1:], strict=True):
        shot, entries, *_ = job
        page = _page(shot, vals[0], rows, decisions[1]) if shot else None
        events = decisions[2 if shot else 1 :]
        focus = _focus(events, entries, boxes, vals[0], rows, fill, speed) if entries else None
        results.append((page, focus))
    return results


def seams(pairs: list) -> list | None:
    """All observed region pairs. Keep Python's compensated colour distance as an input."""
    doc = [
        [False]
        if a is None or b is None
        else [
            True,
            a.w,
            a.h,
            b.w,
            b.h,
            a.clarity,
            b.clarity,
            1.0 - math.dist(a.colour, b.colour) / T.RGB_SPAN,
            a.source == b.source == "focus",
            float(minimum),
        ]
        for a, b, minimum in pairs
    ]
    if (got := text("broll_seams", json.dumps(doc, allow_nan=False).encode())) is None:
        return None
    return [T.Seam(a, b, float(s)) if s else None for (a, b, _), s in zip(pairs, json.loads(got)[1:], strict=True)]


def styles(jobs: list, fps: float, out: tuple, cfg: dict, fit: str) -> list | None:
    """Fit, still push, entry frames and fade lengths after measuring bars and motion."""
    data = []
    mode = ("auto", "cover", "blur", "contain").index(cfg["fit"])
    for bars, mot, n, src, screen, seconds, styles, joins in jobs:
        data.append(
            [
                fps,
                n,
                *src,
                *out,
                *B.content_box(bars),
                any(v > 0 for v in bars.values()),
                mode,
                fit == "crop",
                mot,
                cfg["static_motion"],
                cfg["push_in"],
                ("flat", "tilt", "fan").index(screen),
                *seconds,
                *(style in ("cut", "none") for style in styles),
                *joins,
            ]
        )
    if (got := text("broll_styles", json.dumps(data, allow_nan=False).encode())) is None:
        return None
    result = []
    for row, job, inputs in zip(json.loads(got)[1:], jobs, data, strict=True):
        still, how, cropped, axis, count, push, share, fade, fin, fout = row
        pic = {
            "bars": job[0],
            "motion": job[1],
            "still": still,
            "fit": (None, "cover", "blur")[how],
            "box": [round(v, 4) for v in inputs[6:10]] if cropped else None,
            "push": [1.0, float(push)] if push > 1.001 else None,
        }
        result.append(
            (
                pic,
                ("x" if axis == 1 else "y", round(float(share), 4)) if axis else None,
                count,
                float(fade),
                float(fin),
                float(fout),
            )
        )
    return result
