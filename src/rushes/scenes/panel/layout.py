"""Page and camera rectangles on the output frame grid.

Invariants:
- Crops follow the smoothed face without crossing a cut. Test: tests/test_paper_panel.py::test_follow_through_cuts
- Paper and camera meet throughout the push. Test: tests/test_paper_panel.py::test_push
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence

import numpy as np

from ...holds import donors
from ...timeline import Piece

PUSH = (0, 0.008, 0.024, 0.047, 0.086, 0.14, 0.23, 0.34, 0.49, 0.65, 0.76, 0.84, 0.91, 0.94, 0.97, 0.98, 0.99, 1)
IN, OUT = 0.68, 0.64
Face = tuple[float, float, float, float]
Box = tuple[int, int, int, int]


def curve(u: float) -> float:
    t = max(0.0, min(1.0, u)) * (len(PUSH) - 1)
    i = min(len(PUSH) - 2, int(t))
    return PUSH[i] + (t - i) * (PUSH[i + 1] - PUSH[i])


def span(start: float, end: float, fps: float, total: float) -> tuple[int, int]:
    return max(0, math.ceil((start - IN) * fps)), min(round(total * fps), math.ceil((end + OUT) * fps))


def follow(track: dict, pieces: Sequence[Piece], fps: float, f0: int, f1: int) -> list[Face]:
    """Interpolate inside one shot of one piece. No track means a centred crop."""
    default: Face = (0.5, 0.4, 0.0, 0.0)
    faces = [default] * (f1 - f0)
    cuts = [s["t"] for s in track.get("scenes", [])]
    samples = [s for s in track.get("faces", []) if s.get("box")]
    times = [s["t"] for s in samples]
    for p in pieces:
        a, b = max(f0, p.f0), min(f1, p.f1)
        if b <= a:
            continue
        order = donors(p.frames, p.hold)
        start = round(p.src0 * fps) / fps
        edges = [start, *(x for x in cuts if start < x < start + p.frames / fps), start + p.frames / fps]
        for lo, hi in zip(edges, edges[1:]):
            i, j = bisect.bisect_left(times, lo), bisect.bisect_left(times, hi)
            if i == j:
                continue
            ts = times[i:j]
            boxes = np.array([s["box"][:4] for s in samples[i:j]], float)
            boxes[:, :2] += boxes[:, 2:] / 2
            frames = [f for f in range(a, b) if lo <= start + order[f - p.f0] / fps < hi]
            t = [start + order[f - p.f0] / fps for f in frames]
            for f, xywh in zip(frames, zip(*(np.interp(t, ts, col) for col in boxes.T))):
                faces[f - f0] = tuple(map(float, xywh))
    return faces


def crop(src: tuple[int, int], width: int, height: int, face: Face, centre: float = 0.0) -> Box:
    sw, sh = src
    fx, fy, fw, fh = face
    scale = min(sw / width, sh / height)
    if centre:
        centred = (1 - centre * abs(2 * fx - 1)) * sw / width
        fit = max(fw * sw / width, fh * sh / height, 1 / min(width, height))
        scale = min(scale, max(fit, centred))
    w, h = round(width * scale), round(height * scale)
    if fw * sw > w or fh * sh > h:
        raise ValueError("the camera frame is too narrow for the face")
    x = max(0, min(sw - w, round(fx * sw - w / 2)))
    above = max(0.39 * h, 0.5 * fh * sh)
    y = max(0, min(sh - h, round(fy * sh - above)))
    return x, y, w, h


def timeline(
    size: tuple[int, int], source: tuple[int, int], faces: Sequence[Face], page: dict, fps: float, first: int, last: int
) -> dict:
    w, h = size
    side = page.get("side", "auto")
    if side == "auto":
        side = "left" if np.median([face[0] for face in faces]) >= 0.5 else "right"
    mode = page.get("layout", "panel")
    tall = h > w
    axis = h if tall else w
    length = axis if mode in ("chapter", "full") else round(axis * page.get("share", 2 / 3))
    if tall and length < h:
        need = max(face[3] for face in faces) * source[1] * w / source[0]
        length = min(length, h - math.ceil(need * 1.15))
        if length < h / 2:
            raise ValueError("there is too little room above the face for the page")
    wide, high = (w, length) if tall else (length, h)
    frames = []
    left = side == "left"
    changes = page.get("changes", [])
    for f, face in enumerate(faces):
        amount = min(curve(1 + (f - first) / (IN * fps)), curve(1 + (last - f) / (OUT * fps)))
        full, stage = 0.0, 0.0
        for at, kind in changes:
            if at > f:
                break
            u = curve((f - at) / ((0.8 if kind == "screen" or stage else IN) * fps))
            full += (float(kind == "full") - full) * u
            stage += (float(kind == "screen") - stage) * u
        if mode == "screen":
            stage = min(curve(1 + (f - first) / (0.8 * fps)), curve(1 + (last - f) / (0.8 * fps)))
        elif f > last:
            stage *= curve(1 + (last - f) / (OUT * fps))
        if mode == "chapter":
            y = round(h * (1 - curve(f / (0.35 * fps))))
            frames.append({"paper": (0, y, w, h), "camera": (0, 0, w, h), "crop": crop(source, w, h, face), "chapter": True})
            continue
        edge = round(length * amount)
        shift = round(full * (axis - length) * amount)
        if tall:
            sheet = (0, edge - high + shift // 2 - round(high * stage), w, high)
            camera = (0, edge + shift, w, h - edge)
        else:
            sheet = (edge - wide + shift // 2 if left else w - edge - shift // 2, -round(h * stage), wide, h)
            camera = (edge + shift if left else -shift, 0, w - edge, h)
        if mode == "full":
            if tall:
                camera = (0, edge, w, max(h - edge, h // 2))
            else:
                remaining = max(w - edge, round(w * max(0.34, face[2])))
                camera = (edge if left else w - edge - remaining, 0, remaining, h)
        if mode == "screen":
            camera = (0, 0, w, h)
        row: dict = {"paper": sheet}
        if stage > 0 or mode == "screen":
            margin = round(w * 0.024)
            if tall:
                sw = w - 2 * margin
                sh = round(sw * 9 / 16)
                sx, top = margin, round(h * 0.07)
                cw = round(0.66 * w)
                y = top + sh + 2 * margin
                card = ((w - cw) // 2, y, cw, h - y - top)
            else:
                sw = round(w * 0.70)
                sh = round(h * 0.70)
                sx, top = (margin if left else w - margin - sw), (h - sh) // 2
                cw = w - 3 * margin - sw
                card = (w - margin - cw if left else margin, top, cw, sh)
            camera = tuple(round(a + (b - a) * stage) for a, b in zip(camera, card))
            sy = round(top + (1 - stage) * h)
            gap = round(margin * stage)
            if tall:
                sy = min(sy, camera[1] - sh - gap)
            elif left:
                sx = min(sx, camera[0] - sw - gap)
            else:
                sx = max(sx, camera[0] + camera[2] + gap)
            row["screen"] = (sx, sy, sw, sh)
            row["stage"] = stage
            if mode == "screen":
                row["paper"] = (0, -high, wide, high)
        row.update(camera=camera, crop=crop(source, *camera[2:], face, stage if mode == "screen" else amount))
        frames.append(row)
    return {"side": side, "source": source, "size": size, "frames": frames, "layout": mode}
