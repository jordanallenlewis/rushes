"""Where a video changes its picture and how: hard cuts, soft changes, steps of the camera within a scene, slow pushes.

One pass over small grey pictures at the video's own rate, all of a video of up to 8 minutes and 8 pieces of a minute of a
longer one. Every number is a time or a scale; no picture is kept.

Invariants:
- A step closer is found however small the change of the picture is: at a jump the two sides are matched and their scale is
  read. Test: tests/test_look_shots.py::test_a_step_closer_is_found_at_any_size
- A dissolve and a dip to black are one change each, and a caption that comes is none. Test: tests/test_look_shots.py::test_soft_changes_are_told_from_hard_ones
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .. import style_reference as rhythm
from .frames import LONG, SHOTS_S, Video

AREA = rhythm.ZOOM_PROXY[0] * rhythm.ZOOM_PROXY[1]  # points of a small picture, in the shape of the video
RATE = 30.0  # pictures a second at most
CUT = rhythm.SCDET_THRESHOLD  # share of the grey range that changes at once: another picture
JUMP = 0.5  # less than that, but at one picture only: perhaps the camera steps closer, or two dark pictures meet
STEP_S = 1.0  # the camera is followed in steps of this length
PUSH = 1.045  # a slow move this much in or out over a shot is a push
STILL = 0.6  # grey levels: nothing moves


@dataclass
class Shots:
    seconds: float = 0.0  # how much was looked at
    cuts: list[float] = field(default_factory=list)  # hard changes, camera steps among them
    steps: list[tuple[float, float]] = field(default_factory=list)  # (time, scale)
    soft: list[tuple[float, float, str]] = field(default_factory=list)  # (from, to, dissolve | dip)
    pushes: list[tuple[float, float, float]] = field(default_factory=list)  # (from, to, scale)
    unclear: int = 0  # cuts between two pictures of the same colours that could not be matched: perhaps a step of the camera
    followed: float = 1.0  # share of the time the camera could be followed

    @property
    def changes(self) -> list[float]:
        return sorted([*self.cuts, *((a + b) / 2 for a, b, _ in self.soft)])


def read(v: Video) -> Shots:
    out, told, steps = Shots(), 0, 0
    fps = min(RATE, v.fps)
    wide = min(LONG, max(1 / LONG, v.size[0] / v.size[1]))
    size = round((AREA * wide) ** 0.5 / 2) * 2, round((AREA / wide) ** 0.5 / 2) * 2
    for t0, t1 in v.windows(SHOTS_S):
        pics = list(v.each(t0, t1, fps if v.fps > RATE else None, size, gray=True))
        if len(pics) < 3:
            continue
        a = _live(np.stack(pics))
        del pics
        out.seconds += len(a) / fps
        move = _moved(a)
        soft = _soft(a, move, fps)
        cuts = _cuts(a, move, soft)
        out.cuts += [t0 + i / fps for i, _ in cuts]
        out.steps += [(t0 + i / fps, float(s)) for i, s in cuts if s and rhythm.is_zoom(s)]
        out.unclear += sum(s is None and _alike(a[max(0, i - 1)], a[min(len(a) - 1, i + 1)]) for i, s in cuts)
        out.soft += [(t0 + i / fps, t0 + j / fps, how) for i, j, how in soft]
        edges = [(0, 0), *sorted([(i, i) for i, _ in cuts] + [(i, j) for i, j, _ in soft]), (len(a) - 1, len(a) - 1)]
        for (_, x), (y, _) in zip(edges, edges[1:]):
            v.go_on()
            some, n, k = _pushes(a, x, y, fps)
            out.pushes += [(t0 + i / fps, t0 + j / fps, s) for i, j, s in some]
            told, steps = told + n, steps + k
    out.followed = told / steps if steps else 1.0
    return out


def _live(a: np.ndarray) -> np.ndarray:
    """The part of the picture that ever changes: bars and a frame round it would thin out every difference."""
    some = a[:: max(1, len(a) // 60)]
    wide = some.max(axis=0).astype(np.int16) - some.min(axis=0) > 12
    rows, cols = np.nonzero(wide.mean(axis=1) > 0.04)[0], np.nonzero(wide.mean(axis=0) > 0.04)[0]
    if not len(rows) or not len(cols):
        return a
    (y0, y1), (x0, x1) = (rows[0], rows[-1] + 1), (cols[0], cols[-1] + 1)
    small = (y1 - y0) * (x1 - x0) < 0.85 * a[0].size and y1 - y0 >= 40 and x1 - x0 >= 40
    return np.ascontiguousarray(a[:, y0:y1, x0:x1]) if small else a


def _moved(a: np.ndarray) -> np.ndarray:
    """How much each picture differs from the one before, percent of the grey range."""
    return np.array([0.0, *(cv2.norm(p, q, cv2.NORM_L1) / p.size / 2.55 for p, q in zip(a, a[1:]))])


def _cuts(a: np.ndarray, move: np.ndarray, soft: list[tuple[int, int, str]]) -> list[tuple[int, float | None]]:
    """(the first picture of a new shot, how much closer it is where both show one scene)."""
    out: list[tuple[int, float | None]] = []
    n = len(a)
    for i in range(1, n):
        if any(x <= i <= y for x, y, _ in soft):
            continue
        alone = min(move[i], abs(move[i] - move[i - 1]))
        near = np.concatenate([move[max(1, i - 4) : i], move[i + 1 : i + 5]])
        if alone >= CUT:
            out.append((i, _scale(a, i)))
        elif move[i] >= JUMP and len(near) and move[i] >= 2.6 * max(0.15, float(near.max())):
            s = _scale(a, i)
            if rhythm.is_zoom(s) or (s is None and _unlike(a[max(0, i - 2)], a[min(n - 1, i + 2)])):
                out.append((i, s))
    kept: list[tuple[int, float | None]] = []
    for i, s in out:
        if not kept or i - kept[-1][0] >= rhythm.MIN_SHOT_S * RATE * 0.8:
            kept.append((i, s))
    return kept


def _scale(a: np.ndarray, i: int) -> float | None:
    return rhythm.zoom_scale(a[max(0, i - 1)], a[min(len(a) - 1, i + 1)])


def _alike(p: np.ndarray, q: np.ndarray) -> bool:
    """The same greys in about the same amounts, wherever they are."""
    x, y = (np.cumsum(np.bincount(m.ravel(), minlength=256)) / m.size for m in (p, q))
    return float(np.abs(x - y).mean()) < 0.045


def _unlike(p: np.ndarray, q: np.ndarray) -> bool:
    """Two pictures of different things, not one with new words on it: most parts of them do not match."""
    x, y = (cv2.resize(cv2.GaussianBlur(m, (0, 0), 2), (32, 18), interpolation=cv2.INTER_AREA).astype(np.float32) for m in (p, q))
    spread = max(2.0, float(x.std()), float(y.std()))
    if min(float(x.std()), float(y.std())) < 0.5:
        return float((np.abs(x - y) > max(5.0, 0.35 * spread)).mean()) > 0.5
    return float((np.abs(x - y) > max(5.0, 0.35 * spread)).mean()) > 0.5 and float(np.corrcoef(x.ravel(), y.ravel())[0, 1]) < 0.7


def _soft(a: np.ndarray, move: np.ndarray, fps: float) -> list[tuple[int, int, str]]:
    """Dissolves: halfway the picture is the mean of both sides. Dips: between two pictures there is a moment of one colour."""
    n = len(a)
    small = np.stack([cv2.resize(p, (64, 36), interpolation=cv2.INTER_AREA) for p in a]).astype(np.float32)
    flat = small.reshape(n, -1)
    mean, dev = flat.mean(axis=1), flat.std(axis=1)
    out: list[tuple[int, int, str]] = []
    bare = (dev < 5) & ((mean < 24) | (mean > 238))
    i = 1
    while i < n:
        if not bare[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and bare[j + 1]:
            j += 1
        reach = round(0.9 * fps)
        x, y = i, j
        while x > 0 and i - x < reach and dev[x - 1] > 1.02 * dev[x]:
            x -= 1
        while y + 1 < n and y - j < reach and dev[y + 1] > 1.02 * dev[y]:
            y += 1
        # it goes there and comes back over some pictures; a black card between two cuts does not
        if j - i < 1.2 * fps and dev[x] > 8 and dev[y] > 8 and i - x >= 3 and y - j >= 3:
            out.append((x, y, "dip"))
        i = max(j, y) + 1
    best: list[tuple[float, int, int]] = []
    for w in sorted({max(6, round(s * fps)) for s in (0.25, 0.4, 0.6, 0.9, 1.3)}):
        for i in range(0, n - w, 2):
            far = float(np.abs(flat[i + w] - flat[i]).mean())
            if far < 9 or min(dev[i], dev[i + w]) < 8 or float(move[i + 1 : i + w + 1].max()) >= min(CUT, 0.75 * far / 2.55):
                continue
            off = max(
                float(np.abs(flat[i + round(k * w)] - ((1 - k) * flat[i] + k * flat[i + w])).mean()) for k in (0.3, 0.5, 0.7)
            )
            if off <= 0.2 * far:
                best.append((far - 2 * off + 0.02 * w, i, i + w))
    for _, i, j in sorted(best, reverse=True):
        if any(i <= y + 3 and j >= x - 3 for x, y, _ in out):
            continue
        s = rhythm.zoom_scale(a[i], a[j])
        if s is None and _unlike(a[i], a[j]):
            out.append((i, j, "dissolve"))
    return sorted(out)


def _pushes(a: np.ndarray, i: int, j: int, fps: float) -> tuple[list[tuple[int, int, float]], int, int]:
    """(slow moves in or out within one shot, steps the camera could be followed over, all steps)."""
    step = max(1, round(STEP_S * fps))
    at = list(range(i + round(0.1 * fps), j - round(0.1 * fps), step))
    if len(at) < 2:
        return [], 0, 0
    logs: list[float] = []
    told = 0
    for x, y in zip(at, at[1:]):
        if float(np.abs(a[x].astype(np.int16) - a[y]).mean()) < STILL:
            s: float | None = 1.0
        else:
            s = rhythm.zoom_scale(a[x], a[y])
        told += s is not None
        logs.append(0.0 if s is None else float(np.log(min(2.0, max(0.5, s)))))
    out = []
    start, total, rest = 0, 0.0, 0
    for k, d in enumerate([*logs, 0.0, 0.0, 0.0]):
        if abs(d) >= 0.003 and (total == 0 or (d > 0) == (total > 0)):
            start, total, rest = (k if total == 0 else start), total + d, 0
        else:
            rest += 1
            if total and (rest >= 2 or abs(d) >= 0.003):
                if abs(total) >= np.log(PUSH):
                    out.append((at[start], at[min(len(at) - 1, k - rest + 2)], round(float(np.exp(total)), 3)))
                start, total, rest = k, (d if abs(d) >= 0.003 else 0.0), 0
    return out, told, len(logs)
