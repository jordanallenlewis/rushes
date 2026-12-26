"""Where the type stands and how the picture makes room for it (#1047).

`frame_for` moves the speaker to one side, looking into the free one: a `View` is the part of the picture the frame
shows. It may reach past the picture's edge, because the free side is dark there. `falloff` is the light falling off
behind the speaker; a cut-out keeps the speaker in it. `free_spot` finds the block's place: a map of what is in the
way over every frame of the words, and the calmest place that is clear of it.

Everything is a share of the frame (x, y in 0..1) unless a name says pixels.

Invariants:
- The face stays whole in the frame and outside the dark. Test: tests/test_bigtype_place.py::test_the_face_stays_whole_and_lit
- The free side is the one the speaker looks towards. Test: tests/test_bigtype_place.py::test_the_speaker_looks_into_the_words
- A place that touches a face or a hand is never taken. Test: tests/test_bigtype_place.py::test_no_place_over_a_person
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from ..render.camera import ease

FACE_H = 0.31  # the face's share of the frame's height (of a tall frame's width x 9/16) the framing aims for
MAX_ZOOM = 1.45
FACE_X = 0.73  # where the face stands (from the free side) in a wide frame
FACE_Y_TALL = 0.60  # and how far down it stands in a tall one, the words above
PAST = 0.26  # at most this share of a wide frame lies past the picture's edge
LOOKS = 0.09  # |yaw| from here on the speaker looks to a side
MAP_W = 160  # the map of what is in the way


def fall(u: np.ndarray) -> np.ndarray:
    """0..1 on a long, soft slope: light, not an edge."""
    u = np.clip(u, 0.0, 1.0)
    return u * u * (3 - 2 * u)


@dataclass(frozen=True)
class View:
    """The frame shows the picture from ``(x, y)`` on, ``1/s`` of it wide and high."""

    x: float = 0.0
    y: float = 0.0
    s: float = 1.0

    def box(self, b: Sequence[float]) -> tuple[float, float, float, float]:
        return (b[0] - self.x) * self.s, (b[1] - self.y) * self.s, b[2] * self.s, b[3] * self.s


WHOLE = View()


def between(a: View, b: View, u: float) -> View:
    """The view a share ``u`` of the way from ``a`` to ``b``: the shown rectangle changes evenly."""
    wide = (1 - u) / a.s + u / b.s
    return View((1 - u) * a.x + u * b.x, (1 - u) * a.y + u * b.y, 1 / wide)


def side_for(face: Sequence[float], yaw: float | None, wanted: str = "auto") -> int:
    """The free side: -1 left, +1 right. Where the speaker looks; facing the camera, the roomier one."""
    if wanted in ("left", "right"):
        return -1 if wanted == "left" else 1
    if yaw is not None and abs(yaw) >= LOOKS:
        return 1 if yaw > 0 else -1
    return -1 if face[0] + face[2] / 2 >= 0.5 else 1


def frame_for(face: Sequence[float], side: int, tall: bool, aspect: float, max_zoom: float = MAX_ZOOM) -> View:
    """The view that stands ``face`` (its box over the words) at the side, or below the words in a tall frame."""
    cx, cy = face[0] + face[2] / 2, face[1] + face[3] / 2
    aim = FACE_H if not tall else 0.24
    s = min(max_zoom, max(1.0, aim / max(face[3], 1e-3)))
    if tall:
        x = min(max(0.0, 1 - 1 / s), max(0.0, cx - 0.5 / s))
        return View(x, min(cy - FACE_Y_TALL / s, 1 - 1 / s), s)  # a low face has its room above: nothing black below it
    at = FACE_X if side < 0 else 1 - FACE_X
    x = min(max(cx - at / s, -PAST / s), 1 - (1 - PAST) / s)  # not half the frame past the picture's edge: that is a panel
    top = face[1] - 0.45 * face[3]  # the hair
    y = min(max(0.0, cy - 0.40 / s), max(0.0, top)) if top > 0 else 0.0
    return View(x, min(y, 1 - 1 / s), s)


def falloff(w: int, h: int, face: Sequence[float] | None, side: int, tall: bool, view: View, soft: bool) -> np.ndarray:
    """The slope of light beside a speaker and the picture's own border, together (`slope`, `border`)."""
    if face is None:
        return np.zeros((h, w), np.float32)
    return both(slope(w, h, face, side, tall, view, soft), border(w, h, face, view))


def both(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """One shade seen through another: what light the first leaves, the second takes its share of. The darker of the two
    alone would show a line where one takes over from the other."""
    return 1 - (1 - a) * (1 - b)


def slope(w: int, h: int, face: Sequence[float], side: int, tall: bool, view: View, soft: bool) -> np.ndarray:
    """How dark each pixel becomes, 0..1 (times the style's darkness), before the cut-out is taken out of it. ``face``
    is where it stands in the frame. ``soft``: there is a cut-out, so the dark may start right behind the head."""
    x = (np.arange(w, dtype=np.float32) + 0.5) / w
    y = (np.arange(h, dtype=np.float32) + 0.5) / h
    fx, fy, fw, fh = face
    if tall:
        # behind the head the slope may start as low as the mouth; without a cut-out it ends above the hair
        edge = fy + (0.75 if soft else -0.25) * fh
        top = -view.y * view.s  # where the picture begins: all dark by then, or its border shows
        ramp = fall((edge - y) / float(np.clip(edge - top, 0.08, 0.3)))
        out = np.repeat(ramp[:, None], w, axis=1)
    else:
        edge = fx + fw * (0.72 if soft else -0.05) if side < 0 else fx + fw * (0.28 if soft else 1.05)
        far = (edge - x) if side < 0 else (x - edge)
        # the light reaches a little further at shoulder height: a straight edge reads as a panel
        bend = 0.07 * np.sin(np.clip(y, 0, 1) * math.pi * 0.9 + 0.25)
        out = fall((far[None, :] + 0.035 - bend[:, None]) / 0.36)
    return out.astype(np.float32)


def border(w: int, h: int, face: Sequence[float], view: View) -> np.ndarray:
    """Past the picture's edge there is nothing to show: dark before it is reached, but never on the face."""
    x = (np.arange(w, dtype=np.float32) + 0.5) / w
    y = (np.arange(h, dtype=np.float32) + 0.5) / h
    fx, fy, fw, fh = face
    out = np.zeros((h, w), np.float32)
    px, py = view.x + x / view.s, view.y + y / view.s
    x0, x1, y0, y1 = view.x + fx / view.s, view.x + (fx + fw) / view.s, view.y + fy / view.s, view.y + (fy + fh) / view.s
    for past, room, axis in ((px, x0, 1), (1 - px, 1 - x1, 1), (py, y0, 0), (1 - py, 1 - y1, 0)):
        if float(past.min()) < -1e-4:
            gone = fall(1 - past / min(0.2, max(0.01, room)))
            out = np.maximum(out, gone[None, :] if axis else gone[:, None])
    return out.astype(np.float32)


def wash(w: int, h: int, box: Sequence[float], tall: bool) -> np.ndarray:
    """For footage without one framed speaker, 0..1: shade falling in from the side of the frame the block stands at
    (from above or below for one in the middle), full behind the words."""
    cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
    x = (np.arange(w, dtype=np.float32) + 0.5) / w
    y = (np.arange(h, dtype=np.float32) + 0.5) / h
    if not tall and abs(cx - 0.5) > 0.08:
        u = fall((x - box[0] + 0.30) / 0.32) if cx > 0.5 else fall((box[0] + box[2] + 0.30 - x) / 0.32)
        return np.repeat(u[None, :], h, axis=0).astype(np.float32)
    u = fall((box[1] + box[3] + 0.36 - y) / 0.38) if cy < 0.55 else fall((y - box[1] + 0.36) / 0.38)
    return np.repeat(u[:, None], w, axis=1).astype(np.float32)


@dataclass(frozen=True)
class Spot:
    box: tuple[float, float, float, float]
    clear: float  # the largest share of the block a person covers on any frame


def free_spot(
    people: np.ndarray, busy: np.ndarray, size: tuple[float, float], area: Sequence[float], want: tuple[float, float]
) -> Spot | None:
    """The best place for a block of ``size`` inside ``area``. ``people`` (map, 0..1): how much of each cell somebody's
    face, body or hand takes at any time of the words. ``busy``: how restless the picture is there. ``want``: the
    point the block would like its centre at. None when every place touches somebody."""
    mh, mw = people.shape
    bw, bh = min(size[0], area[2]), min(size[1], area[3])
    nw, nh = max(1, math.ceil(bw * mw)), max(1, math.ceil(bh * mh))
    if nw > mw or nh > mh:
        return None
    pi = cv2.integral(people.astype(np.float32), sdepth=cv2.CV_64F)
    bi = cv2.integral(busy.astype(np.float32), sdepth=cv2.CV_64F)
    r0, r1 = max(0, round(area[1] * mh)), max(0, min(mh - nh, round((area[1] + area[3]) * mh) - nh))
    c0, c1 = max(0, round(area[0] * mw)), max(0, min(mw - nw, round((area[0] + area[2]) * mw) - nw))
    if r1 < r0 or c1 < c0:
        return None

    def mean(i: np.ndarray) -> np.ndarray:
        a, b = i[r0 : r1 + 1], i[r0 + nh : r1 + nh + 1]
        cut = b[:, c0 + nw : c1 + nw + 1] - a[:, c0 + nw : c1 + nw + 1] - b[:, c0 : c1 + 1] + a[:, c0 : c1 + 1]
        return cut / (nw * nh)

    cover = mean(pi)
    y, x = np.mgrid[r0 : r1 + 1, c0 : c1 + 1].astype(np.float64)
    cost = mean(bi) + 1.2 * np.abs(x / mw + bw / 2 - want[0]) + 0.8 * np.abs(y / mh + bh / 2 - want[1]) + 20 * cover
    cost[cover > 0.012] = math.inf
    k = np.unravel_index(int(np.argmin(cost)), cost.shape)
    if not math.isfinite(cost[k]):
        return None
    return Spot((float(x[k]) / mw, float(y[k]) / mh, bw, bh), max(0.0, float(cover[k])))


def glide(f: int, f0: int, f1: int, lead: int, tail: int) -> float:
    """How far the framing has gone over at output frame ``f`` of a scene on ``[f0, f1)``: eased in over ``lead``
    frames and back over ``tail`` (0: at a cut, at once)."""
    if not f0 <= f < f1:
        return 0.0
    into = 1.0 if lead <= 0 else ease("ease-in-out", (f - f0 + 1) / (lead + 1))
    back = 1.0 if tail <= 0 else ease("ease-in-out", (f1 - f) / (tail + 1))
    return min(into, back)
