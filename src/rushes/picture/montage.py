"""Montage wall (rushes#299): a grid of supplied pictures that multiplies and can resolve into a mark.

A first slice, pure and deterministic (numpy and OpenCV on frames, no file access); no stage uses it yet.

- ``plan(sources, ...)``: the wall's steps. Step ``k`` is a ``2**k x 2**k`` grid (1, 4, 16, 64 cells ...), up to
  ``max_tiles`` tiles; each step starts on the next beat when a beat grid is given, else every ``step_s``. Cells that
  touch a protected box (a one-line caption or lower third, the speaker's face) stay empty. Which supplied picture
  fills which cell is a seeded shuffle, so a seed always gives the same wall. With a ``mask`` (a logo as a greyscale
  array, light = the mark) the last step's tiles move onto the cells of the mark, the other cells fade out over
  ``fade_frames`` and the mark holds stationary for ``hold_s`` (1.0-1.5 s).
- ``frame(plan, pictures, k)``: output frame ``k``; every tile is its picture fitted to the cell (the cells share the
  frame's aspect, so a picture of the frame's aspect shows whole).
- ``gates(plan, supplied)``: no tile over a protected box, and every picture the wall shows is one of the supplied
  inputs.

Invariants:
- One seed always gives the same tile layout. Test: tests/test_montage.py::test_layout_is_deterministic_for_a_seed
- The resolved mark's cell coverage matches the mask within 2 %. Test: tests/test_montage.py::test_mark_coverage_matches_the_mask
- The final hold has zero picture change. Test: tests/test_montage.py::test_final_hold_is_still
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import cv2  # type: ignore[import-not-found]
import numpy as np

MIN_HOLD_S, MAX_HOLD_S = 1.0, 1.5  # the mark's stationary hold
MARK_LEVEL = 0.5  # a cell belongs to the mark when this share of it is mark
COVERAGE_TOLERANCE = 0.02  # the resolved mark's cell coverage within this of the mask's


@dataclass(frozen=True)
class Tile:
    """Picture ``src`` (an index into the supplied pictures) in grid cell ``(col, row)`` of a ``cols x rows`` grid."""

    src: int
    col: int
    row: int


@dataclass
class Step:
    """One wall: a ``cols x rows`` grid from frame ``f0`` with its tiles."""

    f0: int
    cols: int
    rows: int
    tiles: list[Tile]


@dataclass
class Plan:
    size: tuple[int, int]  # output width, height
    fps: float
    steps: list[Step]
    sources: list[str]
    protect: list[tuple[float, float, float, float]] = field(default_factory=list)  # normalised x, y, w, h
    mark: list[Tile] = field(default_factory=list)  # the tiles kept on the mark (last step's grid)
    mark_f0: int = -1  # the fade to the mark starts here (-1 = no mark)
    fade_frames: int = 0
    hold_f0: int = -1  # the mark holds still from here
    frames: int = 0

    def as_dict(self) -> dict:
        return {
            "size": list(self.size),
            "fps": self.fps,
            "sources": self.sources,
            "protect": [list(b) for b in self.protect],
            "steps": [
                {"f0": s.f0, "cols": s.cols, "rows": s.rows, "tiles": [[t.src, t.col, t.row] for t in s.tiles]}
                for s in self.steps
            ],
            "mark": [[t.src, t.col, t.row] for t in self.mark],
            "mark_f0": self.mark_f0,
            "fade_frames": self.fade_frames,
            "hold_f0": self.hold_f0,
            "frames": self.frames,
        }


def _cell_box(col: int, row: int, cols: int, rows: int) -> tuple[float, float, float, float]:
    return (col / cols, row / rows, 1 / cols, 1 / rows)


def _overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def free_cells(cols: int, rows: int, protect: list) -> list[tuple[int, int]]:
    """The cells of a ``cols x rows`` grid, row by row, that touch no protected box."""
    return [
        (c, r)
        for r in range(rows)
        for c in range(cols)
        if not any(_overlaps(_cell_box(c, r, cols, rows), tuple(b)) for b in protect)
    ]


def step_starts(n: int, fps: float, beats: list[float] | None, step_s: float) -> list[int]:
    """The first frame of each of ``n`` steps: on successive beats (seconds from the montage's start, the first at 0
    or after it) when a beat grid is given, else every ``step_s``. Each step lasts at least one frame."""
    times = sorted(t for t in (beats or []) if t >= 0)
    if len(times) < n:
        last = times[-1] if times else -step_s
        times += [last + step_s * (k + 1) for k in range(n - len(times))]
    out: list[int] = []
    for t in times[:n]:
        f = round(t * fps)
        out.append(max(f, out[-1] + 1) if out else f)
    return out


def mark_cells(mask: np.ndarray, cols: int, rows: int) -> list[tuple[int, int]]:
    """The cells of a ``cols x rows`` grid (row by row) at least ``MARK_LEVEL`` covered by ``mask`` (greyscale or
    boolean, any size, light = the mark), the mask stretched to the frame."""
    m = mask.astype(np.float32)
    if m.ndim == 3:
        m = m.mean(axis=2)
    if m.max() > 1.0:
        m = m / 255.0
    share = cv2.resize(m, (cols, rows), interpolation=cv2.INTER_AREA)
    return [(c, r) for r in range(rows) for c in range(cols) if share[r, c] >= MARK_LEVEL]


def coverage(cells: list[tuple[int, int]], cols: int, rows: int) -> float:
    return len(cells) / float(cols * rows)


def plan(
    sources: list[str],
    size: tuple[int, int],
    fps: float,
    max_tiles: int = 64,
    seed: int = 0,
    beats: list[float] | None = None,
    step_s: float = 0.6,
    protect: list | None = None,
    mask: np.ndarray | None = None,
    mark_grid: int = 0,
    fade_frames: int = 12,
    hold_s: float = 1.2,
) -> Plan:
    """The montage plan for the supplied pictures ``sources`` (paths or ids, shown in this order of indices).

    Steps grow 1, 4, 16 ... cells while the grid's cell count is at most ``max_tiles``; each step's free cells are
    filled with a seeded shuffle of the sources (repeating when there are fewer sources than cells). A ``mask``
    resolves the wall on a ``mark_grid`` columns wide grid (default: the last step's), its rows keeping square-ish
    cells for the frame's aspect."""
    if not sources:
        raise ValueError("montage: no pictures supplied")
    if not MIN_HOLD_S <= hold_s <= MAX_HOLD_S:
        raise ValueError(f"montage: the mark holds {MIN_HOLD_S:g}-{MAX_HOLD_S:g} s, not {hold_s:g}")
    protect = [tuple(float(v) for v in b) for b in (protect or [])]
    rng = np.random.default_rng(int(seed))
    grids = []
    k = 0
    while (2**k) ** 2 <= max(1, int(max_tiles)):
        grids.append((2**k, 2**k))
        k += 1
    starts = step_starts(len(grids), fps, beats, step_s)
    steps = []
    for (cols, rows), f0 in zip(grids, starts, strict=True):
        cells = free_cells(cols, rows, protect)
        order = rng.permutation(max(len(cells), len(sources)))[: len(cells)] % len(sources)
        steps.append(Step(f0, cols, rows, [Tile(int(s), c, r) for s, (c, r) in zip(order, cells, strict=True)]))
    last = steps[-1]
    end = last.f0 + max(1, round(step_s * fps))
    p = Plan(tuple(size), float(fps), steps, list(sources), protect, frames=end)
    if mask is None:
        return p
    W, H = size
    cols = int(mark_grid) or last.cols
    rows = max(1, round(cols * H / W))  # square-ish cells: the mark keeps its shape
    free = set(free_cells(cols, rows, protect))
    on = [c for c in mark_cells(mask, cols, rows) if c in free]
    order = rng.permutation(max(len(on), len(sources)))[: len(on)] % len(sources)
    p.mark = [Tile(int(s), c, r) for s, (c, r) in zip(order, on, strict=True)]
    p.mark_f0, p.fade_frames = end, max(1, int(fade_frames))
    p.hold_f0 = end + p.fade_frames
    p.frames = p.hold_f0 + round(hold_s * fps)
    p.steps.append(Step(end, cols, rows, p.mark))  # the mark's grid: what fades out are its other cells
    return p


def _fit(img: np.ndarray, w: int, h: int) -> np.ndarray:
    """``img`` (RGB) scaled to cover a ``w x h`` cell, centre-cropped (a picture of the cell's aspect shows whole)."""
    ih, iw = img.shape[:2]
    s = max(w / iw, h / ih)
    sw, sh = max(w, math.ceil(iw * s)), max(h, math.ceil(ih * s))
    r = cv2.resize(img, (sw, sh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    x, y = (sw - w) // 2, (sh - h) // 2
    return r[y : y + h, x : x + w]


def _draw(out: np.ndarray, tiles: list[Tile], cols: int, rows: int, pictures: list[np.ndarray], alpha=None) -> None:  # noqa: ANN001
    H, W = out.shape[:2]
    for t in tiles:
        x0, x1 = round(t.col * W / cols), round((t.col + 1) * W / cols)
        y0, y1 = round(t.row * H / rows), round((t.row + 1) * H / rows)
        if x1 <= x0 or y1 <= y0:
            continue
        cell = _fit(pictures[t.src], x1 - x0, y1 - y0)
        a = 1.0 if alpha is None else float(alpha(t))
        if a >= 1.0:
            out[y0:y1, x0:x1] = cell
        elif a > 0.0:
            bg = out[y0:y1, x0:x1].astype(np.float32)
            out[y0:y1, x0:x1] = np.clip(np.rint(bg + (cell.astype(np.float32) - bg) * a), 0, 255).astype(np.uint8)


def frame(p: Plan, pictures: list[np.ndarray], k: int, background: tuple[int, int, int] = (0, 0, 0)) -> np.ndarray:
    """Output frame ``k`` (RGB uint8) of plan ``p``; ``pictures``: the supplied pictures as RGB arrays, by index."""
    W, H = p.size
    out = np.empty((H, W, 3), np.uint8)
    out[:] = background
    if p.mark_f0 >= 0 and k >= p.mark_f0:
        # the wall's last grid fades away cell by cell; the mark's tiles are drawn at full strength throughout
        prev = p.steps[-2]
        u = min(1.0, (k - p.mark_f0) / p.fade_frames)
        if u < 1.0:
            _draw(out, prev.tiles, prev.cols, prev.rows, pictures, alpha=lambda _t: 1.0 - u)
        mk = p.steps[-1]
        _draw(out, mk.tiles, mk.cols, mk.rows, pictures)
        return out
    step = next((s for s in reversed(p.steps) if s.f0 <= k), p.steps[0])
    _draw(out, step.tiles, step.cols, step.rows, pictures)
    return out


def gates(p: Plan, supplied: list[str]) -> tuple[dict, dict]:
    """``montage_clear_of_read``: no tile of any step over a protected box; ``montage_inputs_only``: every picture
    the wall shows is one of ``supplied`` (the run's or the user's inputs)."""
    over = [
        {"f0": s.f0, "cell": [t.col, t.row], "grid": [s.cols, s.rows]}
        for s in p.steps
        for t in s.tiles
        if any(_overlaps(_cell_box(t.col, t.row, s.cols, s.rows), b) for b in p.protect)
    ]
    shown = sorted({p.sources[t.src] for s in p.steps for t in s.tiles})
    known = set(supplied)
    outside = [s for s in shown if s not in known]
    gates_ = {"montage_clear_of_read": not over, "montage_inputs_only": not outside}
    info = {"montage_sources": shown, "montage_over_read": over[:10], "montage_outside_inputs": outside}
    return gates_, info
