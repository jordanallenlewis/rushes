"""Damaged source frames: black or banded pictures inside an otherwise continuous shot (#696).

A recording can hold frames its camera never took: fully black ones, or garbled horizontal bands with the person
smeared. `detect` finds them on a small grey copy of every source frame:

- **black**: the frame is near black, the frame before it is not, and the light did not fade down to it;
- **banded**: many rows suddenly differ from the row above over most of the width, at heights where the frame before
  has no such edge, and far more of them than that frame has (so a moving camera's own edges do not count).

Both count only when the same view comes back within `MAX_S`. A picture that does not come back is a cut, a card or a
fade, never damage, and neither is black at the very start or end of a file. A banded picture that stands still for
`CARD_S` is a card between two parts of one shot (a question in an interview): broken frames differ from one to the next.
A screen recording can open a page of full-width rows and close it again, so there only a black flash of at most
`HOLD_S` counts (``camera=False``).

``analysis.json`` ``damaged`` lists the spans of each rush as source frames and Take time. The cut keeps spans longer
than `HOLD_S` out of the edit and shows the last good frame over shorter ones (``rushes.holds``); the light samples,
the activity, the scenes, bokeh's clean plate and the thumbnails leave them out.

Invariants:
- A fade, a cut to another shot and a screen's own pages are never damage. Test: tests/test_damage.py::test_authored_pictures_are_not_damage
- A frame range maps to another rate exactly as ffmpeg's fps filter maps it. Test: tests/test_damage.py::test_on_grid_matches_the_fps_filter
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from fractions import Fraction

import numpy as np
from scipy.ndimage import maximum_filter1d

from .media import source_rate

WIDTH, HEIGHT = 32, 180  # the grey copy: coarse across, fine enough down the picture that a band edge stays one row
MAX_S = 5.0  # the longest stretch that can be damage
HOLD_S = 0.2  # up to this long, the last good frame stands in unnoticed; longer damage leaves the edit
CARD_S, CARD_STEP = 0.5, 0.5  # a picture still for this long (mean codes of change per frame) was put there on purpose
MERGE_S = 0.2  # good frames between two damaged stretches this close are not worth showing
BLACK_MEAN, BLACK_PIXEL, BLACK_SHARE = 12, 32, 0.005  # full range: mean level, and the share of pixels over a level
DROP = 15  # the picture before a black frame is at least this much brighter
EDGE = 14  # full-range codes between two rows that make an edge
MIN_EDGES = 4  # new full-width edges: two bands
# One view: the coarse pictures correlate (brightness and contrast do not count), or most of the picture stayed as it
# was but for one change of level (over a plain backdrop a moving subject is all there is to correlate).
SAME_VIEW = 0.8
STILL_LEVEL, STILL_SHARE = 6, 0.75
CHUNK = 1024


def near(x: Fraction) -> int:
    """Round half up, as ffmpeg's fps filter rounds (non-negative) times."""
    return math.floor(x + Fraction(1, 2))


def on_grid(first: int, end: int, src_fps: float, fps: float) -> tuple[int, int]:
    """The frames ``[a, b)`` at ``fps`` that show the source frames ``[first, end)`` (empty when the rate skips them)."""
    q = source_rate(fps) / source_rate(src_fps)
    return near(first * q), near(end * q)


def _features(frames: np.ndarray, camera: bool) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per frame: mean level, near black, and for a camera the typical step between rows."""
    n, h, w = frames.shape
    mean, black = np.zeros(n, np.float32), np.zeros(n, bool)
    rows = np.empty((n, h - 1 if camera else 0), np.uint8)
    for i in range(0, n, CHUNK):
        f = np.asarray(frames[i : i + CHUNK])
        s = slice(i, i + len(f))
        mean[s] = f.mean(axis=(1, 2))
        dark = mean[s] <= BLACK_MEAN
        if dark.any():
            black[s][dark] = (f[dark] > BLACK_PIXEL).mean(axis=(1, 2)) <= BLACK_SHARE
        if camera:
            step = np.subtract(f[:, 1:], f[:, :-1], dtype=np.int16)
            step = np.abs(step, out=step).astype(np.uint8)
            step.partition(w // 2, axis=2)
            rows[s] = step[:, :, w // 2]
    return mean, black, rows


def _views(frames: np.ndarray) -> np.ndarray:
    """Coarse pictures are needed only if a damaged stretch might have begun."""
    n, h, w = frames.shape
    view = np.empty((n, 96), np.float32)
    ys, xs = np.linspace(0, h, 13, dtype=int), np.linspace(0, w, 9, dtype=int)
    for i in range(0, n, CHUNK):
        f = np.asarray(frames[i : i + CHUNK])
        s = slice(i, i + len(f))
        v = np.add.reduceat(np.add.reduceat(f.astype(np.float32), ys[:-1], axis=1), xs[:-1], axis=2)
        view[s] = (v / np.diff(ys)[:, None] / np.diff(xs)).reshape(len(f), -1)
    return view


def _banded(rows: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Whether each row profile has many edges that its reference profile (or the one shared reference) has not."""
    new = rows.astype(np.int16) > maximum_filter1d(ref, 5, axis=-1).astype(np.int16) + EDGE
    many = (rows > EDGE).sum(axis=-1) >= 1.5 * (ref > EDGE).sum(axis=-1) + MIN_EDGES
    return (new.sum(axis=-1) >= MIN_EDGES) & many


def _same_view(views: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Whether each coarse picture shows the view of ``ref``."""
    a, b = views - views.mean(axis=1, keepdims=True), ref - ref.mean()
    alike = a @ b >= SAME_VIEW * np.maximum(np.linalg.norm(a, axis=1) * np.linalg.norm(b), 1e-3)
    change = views - ref
    still = np.abs(change - np.median(change, axis=1, keepdims=True)) <= STILL_LEVEL
    return alike | (still.mean(axis=1) >= STILL_SHARE)


def _card(frames: np.ndarray, black: np.ndarray, fps: float) -> bool:
    """Whether a picture that is not black stands still for `CARD_S` in ``frames``."""
    need = max(2, round(CARD_S * fps))
    if len(frames) <= need:
        return False
    f = np.asarray(frames).astype(np.int16)
    still = (np.abs(np.diff(f, axis=0)).mean(axis=(1, 2)) <= CARD_STEP) & ~black[1:]
    return bool((np.convolve(still, np.ones(need, int), "valid") == need).any())


def detect(frames: np.ndarray, fps: float, camera: bool = True) -> list[dict]:
    """Damaged stretches of ``frames`` (N, H, W; full-range grey): ``frame``, ``frames`` and ``kinds`` of each."""
    n = len(frames)
    if n < 3:
        return []
    mean, black, rows = _features(frames, camera)
    onset = black.copy()
    onset[0] = False
    onset[1:] &= ~black[:-1]
    if camera:
        for i in range(1, n, CHUNK):
            j = min(n, i + CHUNK)
            onset[i:j] |= _banded(rows[i:j], rows[i - 1 : j - 1])
    if not onset.any():
        return []
    view = _views(frames)
    longest = max(1, round((MAX_S if camera else HOLD_S) * fps))
    found: list[dict] = []
    at = 0
    for c in np.flatnonzero(onset):
        ref = c - 1
        if c < at or black[ref]:
            continue
        if black[c]:
            earlier = mean[max(0, ref - round(fps / 2))]
            if mean[ref] < mean[c] + DROP or mean[ref] < earlier / 2:  # a fade to black
                continue
        # The same view has to come back; the first frame that shows it again is good.
        after = slice(c + 1, min(n, c + 1 + longest))
        good = ~black[after] & _same_view(view[after], view[ref])
        if camera:
            good &= ~_banded(rows[after], rows[ref])
        back = np.flatnonzero(good)
        if not len(back):
            continue
        at = int(c + 1 + back[0])
        if _card(frames[c:at], black[c:at], fps):
            continue
        kinds = {"black"} if black[c:at].any() else set()
        if camera and _banded(rows[c:at], rows[ref]).any():
            kinds.add("banded")
        if found and c - (found[-1]["frame"] + found[-1]["frames"]) <= MERGE_S * fps:
            found[-1]["frames"] = at - found[-1]["frame"]
            found[-1]["kinds"] = sorted(kinds | set(found[-1]["kinds"]))
        else:
            found.append({"frame": int(c), "frames": at - int(c), "kinds": sorted(kinds)})
    return found


def frame_ranges(rush: dict | None, fps: float) -> list[tuple[int, int]]:
    """A rush's damaged spans (``analysis.json``) as frame ranges of the rush read at ``fps``."""
    ranges = [on_grid(s["frame"], s["frame"] + s["frames"], s["fps"], fps) for s in (rush or {}).get("damaged") or []]
    return [(a, b) for a, b in ranges if b > a]


def piece_offsets(ranges: Iterable[tuple[int, int]], first: int, frames: int) -> list[list[int]]:
    """Damaged ``[k0, k1)`` offsets inside a piece of ``frames`` frames read from frame ``first`` of the rush."""
    clipped = ((max(0, a - first), min(frames, b - first)) for a, b in ranges)
    return [[a, b] for a, b in clipped if b > a]


def take_spans(rush: dict | None, pad: float = 0.0) -> list[tuple[float, float]]:
    """A rush's damaged spans in Take time, widened by ``pad`` seconds on both sides."""
    return [(float(s["t0"]) - pad, float(s["t1"]) + pad) for s in (rush or {}).get("damaged") or []]


def hits(spans: Sequence[tuple[float, float]], t0: float, t1: float) -> bool:
    return any(a < t1 and t0 < b for a, b in spans)
