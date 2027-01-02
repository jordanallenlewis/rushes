"""Shot and beat documents. Audio, frame measurements and checks stay with their callers."""

from __future__ import annotations

import json
import sys
from collections import Counter
from typing import TYPE_CHECKING

import numpy as np

from .. import highlights, native, on_beat
from . import library, text
from .exact import CARRY

if TYPE_CHECKING:
    import random

    from .. import montage
    from ..stages.cut import BeatGrid, HighlightChoice


def _call(name: str, data: list, samples: np.ndarray | None = None) -> list | None:
    try:
        wire = json.dumps(data, allow_nan=False, separators=(",", ":")).encode()
    except (TypeError, ValueError, OverflowError):
        return None
    got = text(name, wire, samples=samples)
    return None if got is None else json.loads(got)


def _pulls(duration: float, target: float, low: float, grid: BeatGrid | None, tries: int) -> list:
    # np.log on a scalar can differ from libm. Only the open part of the curve needs a table.
    if duration <= 5 * target:
        return []
    increments = [low]
    if grid is not None:
        for end in grid.times.tolist():
            short = target - end
            if short <= max(low, 4 * grid.period) or len(increments) >= 128:
                break
            increments.append(short)
    values = {target}
    for _ in range(tries - 1):
        if len(values) * len(increments) > 4096:
            break
        values.update({a + d for a in values for d in increments if duration > 5 * (a + d)})
    # Always include the path where every fit fails. Missing any other lookup declines the entire grid.
    for _ in range(tries - 1):
        target += low
        values.add(target)
    return [(x, highlights.PULL_COST * highlights.pull(duration, x)) for x in sorted(values) if 5 < duration / x < 20]


def _beats(grid: BeatGrid) -> list:
    return list(zip(grid.times.tolist(), grid.down.tolist(), strict=True))


def _search(
    choice: HighlightChoice,
    target: float,
    limits: tuple[float, float],
    include,
    blocked,
    grid: BeatGrid | None = None,
    fps: float = 0.0,
    tries: int = 1,
) -> tuple | None:
    score, picture = choice.score, choice.picture
    if (
        library() is None
        or type(score) is not np.ndarray
        or score.ndim != 1
        or score.dtype != np.float64
        or not score.flags.c_contiguous
        or not len(score)
        or target <= 0
        or len(score) > 1_000_000
        or not 1 <= tries <= 6
    ):
        return None
    n = len(score)
    seen = picture is not None and bool(len(picture["view"]))
    if seen and picture is not None:
        if n > 4096:
            return None
        views = highlights.Views(picture, n)
        score = np.concatenate(
            [
                score,
                highlights.worth_showing(score, picture),
                highlights._per_step(picture["spoiled"], n),
                highlights._per_step(picture["fade"], n),
                *(views.like(i * 0.25, (i + 1) * 0.25) for i in range(n)),
            ]
        )
    sents = sorted(choice.sentences, key=lambda s: float(s["t0"]))
    low = limits[0]
    if grid is not None:
        if (
            not np.isfinite(grid.period)
            or grid.period < 1e-6
            or not np.isfinite(fps)
            or fps <= 0
            or len(grid.times) != len(grid.down)
            or grid.times.dtype != np.float64
            or grid.down.dtype != np.bool_
        ):
            return None
        whole = on_beat.whole_beats(grid.period, *limits, fps)
        if whole is None:
            return None
        low = whole[0]
    data = [
        choice.duration,
        target,
        *limits,
        choice.fps or 0.0,
        CARRY,
        n,
        seen,
        choice.scenes,
        choice.joins,
        [(float(s["t0"]), float(s["t1"])) for s in sents],
        [*choice.include, *include],
        [*choice.blocked, *blocked],
        _pulls(choice.duration, target, low, grid, tries),
    ]
    if grid is not None:
        data.extend([fps, _beats(grid), grid.period, tries, native.FUSED])
    got = _call("highlight_shots" if grid is None else "beat_edits", data, score)
    return None if got is None else (got, sents)


def shots(
    choice: HighlightChoice, target_s: float | None = None, shot_s: tuple[float, float] | None = None, include=(), blocked=()
) -> list[dict] | None:
    target, limits = target_s or choice.target_s, shot_s or choice.shot_s
    result = _search(choice, target, limits, include, blocked)
    if result is None:
        return None
    rows, sents = result
    whole = []
    if choice.duration <= target + limits[0]:
        whole = [0.0, *(t for t in sorted(choice.joins) if 0 < t < choice.duration), choice.duration]
    return [
        {
            "src0": whole[i] if whole else np.float64(a) if na else a,
            "src1": whole[i + 1] if whole else np.float64(b) if nb else b,
            "sids": [int(sents[k]["id"]) for k in ids],
            "score": score,
        }
        for i, (a, b, score, na, nb, ids) in enumerate(rows)
    ]


def attempts(
    choice: HighlightChoice, grid: BeatGrid, keep, blocked, fps: float, tries: int
) -> tuple[on_beat.Fit | None, int] | None:
    result = _search(choice, choice.target_s, choice.shot_s, keep, blocked, grid, fps, tries)
    if result is None:
        return None
    count, answer = result[0]
    if answer is None:
        return None, count
    skipped, start, used = answer
    frames = [start]
    pieces = []
    at = [0]
    for j, f, a, _ in used:
        pieces.append({"src0": a / fps, "src1": (a + f - frames[-1]) / fps})
        at.append(j)
        frames.append(f)
    return on_beat.Fit(pieces, at, frames, skipped, [x[3] != y[3] for x, y in zip(used, used[1:])]), count


def nudge(spans, part, times, down, *, fps: float, reach_s: float, blocked=(), ends=()) -> on_beat.Nudged | None:
    if (
        library() is None
        or sys.implementation.name != "cpython"
        or sys.maxsize < 2**63 - 1
        or len(spans) != len(part)
        or len(times) != len(down)
    ):
        return None
    counts = Counter(part)
    beats = list(zip(np.asarray(times).tolist(), np.asarray(down).tolist()))
    result = _call("board_beats", [fps, beats, reach_s, spans, blocked, ends, [0 if k is None else counts[k] for k in part]])
    if result is None:
        return None
    start, rows, last = result
    moved, at, frames, kept = [], [0], [start], []
    for (a, b), (d, later, length, pos, j) in zip(spans, rows, strict=True):
        if d:
            a -= (d - later) / fps
            b = a + (length + d) / fps
        moved.append((a, b))
        if j is None:
            kept.append(pos)
        else:
            at.append(j)
            frames.append(pos)
    return on_beat.Nudged(moved, at, frames, kept, last)


def layout(
    pool: list[tuple[str, float]],
    rng: random.Random,
    max_tiles: int,
    fps: float,
    bpm: float | None,
    beat0: float,
    protect: list[montage.Box],
    tilt_frames: int,
    alpha: np.ndarray | None,
    aspect: float,
) -> tuple | None:
    from .. import montage

    if library() is None or not pool or not 0 <= max_tiles < 65536:
        return None
    sides = montage.sides(max_tiles)
    last = sides[-1]
    cells = sum(s * s for s in sides)
    if cells * (len(pool) + len(protect)) > 8_000_000:
        return None
    beat = 60.0 / float(bpm) if bpm and bpm > 0 else 0.0
    lead = float(beat0) % beat if beat and beat0 else 0.0
    files: dict[str, int] = {}
    keys: dict[tuple[str, float], int] = {}
    ids = [(files.setdefault(q[0], len(files)), keys.setdefault(q, len(keys))) for q in pool]
    # Keep the original generator untouched for shadow and fallback.
    copy = type(rng)(0)
    copy.setstate(rng.getstate())
    n = len(pool) * cells
    samples = np.fromiter((copy.random() for _ in range(n)), dtype=np.float64, count=n)
    total = -1.0
    if alpha is not None:
        share, total = montage._ink(alpha, last, aspect, protect)
        samples = np.concatenate([share.ravel(), samples])
    result = _call("montage_plan", [max_tiles, fps, beat, lead, tilt_frames, total, protect, ids], samples)
    if result is None:
        return None
    rows, marked = result
    steps = []
    for side, start, length, items in rows:
        tiles = []
        for i, k, *bounds in items:
            c, r = i % side, i // side
            box = tuple(bounds) if bounds else (c / side, r / side, 1 / side, 1 / side)
            tiles.append(montage.Tile((c, r), box, *pool[k]))
        steps.append(montage.Step(side, start, length, tiles))
    if marked is None:
        return steps, None, None
    mark = [(i % last, i // last) for i in marked]
    return steps, mark, montage._coverage(share, total, mark)


def reasons(choice: HighlightChoice, pieces: list[dict], named: list[list[float]] | None = None) -> list[str] | None:
    if library() is None or choice.picture is not None or choice.duration <= choice.target_s + choice.shot_s[0]:
        return None
    keys = list(highlights.WEIGHTS)
    n = max((len(v) for v in choice.signals.values()), default=1)
    fields = [(i, highlights.WEIGHTS[k]) for i, k in enumerate(keys) if k in choice.signals]
    arrays = [choice.signals[keys[i]] for i, _ in fields]
    if any(a.ndim != 1 or len(a) != n or a.dtype != np.float64 for a in arrays) or n > 1_000_000:
        return None
    far = (
        highlights.even_spacing(choice.duration, choice.target_s, choice.shot_s) / 2
        if highlights.pull(choice.duration, choice.target_s)
        else 1e30
    )
    data = [n, CARRY, far, [(p["src0"], p["src1"]) for p in pieces], [*choice.include, *(named or [])], fields]
    got = _call("highlight_reasons", data, np.concatenate(arrays) if arrays else np.empty(0))
    if got is None:
        return None
    words = [
        *(highlights.SAYS[k] for k in keys),
        "asked for by name",
        "shows a part of the recording no other shot is near",
        "picture and sound together above the usual",
        "the best of what was left to fill the length",
    ]
    return ["; ".join(words[i] for i in row) for row in got]
