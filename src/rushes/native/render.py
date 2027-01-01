"""Window boundaries and sampled camera positions. Python owns all paths and format writers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import library
from .exact import _listed, _positions, _seconds

if TYPE_CHECKING:
    from ..nle import Clip
    from ..render.camera import Seg
    from ..render.compose import WindowSources


def nle_keys(cut: list[Clip], segs: list[Seg], off: int, step: int) -> list | None:
    """Keys for each source clip. Sort coincident keys the same way as the writer's reference path."""
    from ..render.camera import EASES

    if library() is None or not _listed(cut, segs) or type(off) is not int or type(step) is not int:
        return None
    pieces = [i for i, c in enumerate(cut) if "piece" in c.meta]
    clips = [(cut[i].start, cut[i].end) for i in pieces]
    if EASES != ("linear", "ease-in-out", "ease-in", "ease-out", "hold"):
        return None
    if any(not _listed(g.c0, g.c1) or len(g.c0) != 2 or len(g.c1) != 2 for g in segs):
        return None
    try:
        moves = [(g.f0, g.f1, *map(_seconds, (g.s0, g.s1, *g.c0, *g.c1)), EASES.index(g.ease)) for g in segs]
        rows = _positions("nle_keys", [step, off, clips, moves])
        if rows is None:
            return None
        result = [list(c.keyframes) for c in cut]
        for i, f, s, x, y in rows:
            if type(i) is not int or not 0 <= i < len(clips) or type(f) is not int or not 0 <= f < cut[pieces[i]].frames:
                return None
            result[pieces[i]].append((f, s, x, y))
        return [sorted(keys) for keys in result]
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def render_windows(
    runtime: float, fps: float, overlays: list[dict], intro: tuple[int, int] | None, edges: list[int], limit: int
) -> list | None:
    """Keep ids and their ordering here. Only the last positive interval of a duplicate id participates."""
    from ..render.windows import Window, overlay_frames

    if library() is None or not _listed(overlays, edges) or type(limit) is not int:
        return None
    try:
        n = round(runtime * fps)
        spans = {}
        for o in overlays:
            a, b = overlay_frames(o, fps, n)
            if b > a:
                spans[str(o["id"])] = (int(o.get("z", 0) or 0), a, b)
        ids = sorted(spans, key=lambda name: (spans[name][0], name))
        rows = _positions("render_windows", [n, *(intro or (0, 0)), limit, [spans[name][1:] for name in ids], sorted(set(edges))])
        if rows is None:
            return None
        result = []
        for a, b, *layers in rows:
            if not 0 <= a < b <= n or any(type(i) is not int or not 0 <= i < len(ids) for i in layers):
                return None
            result.append(Window(a / fps, b / fps, a, b, tuple(ids[i] for i in layers)))
        return result
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, ZeroDivisionError):
        return None


def camera_runs(sources: WindowSources, spans: list[tuple[int, int]]) -> dict | None:
    """Resolve intersecting curves once for all base runs. Python formats the floating-point expressions."""
    from ..render.camera import _selected_filter

    if library() is None or not _listed(sources.base, sources.moves, spans):
        return None
    try:
        runs = [(at, at + r.frames) for at, r in sources.base]
        moves = sorted((g for g in sources.moves if not (g.s0 == g.s1 == 1.0)), key=lambda g: g.f0)
        rows = _positions("camera_runs", [runs, [(g.f0, g.f1) for g in moves], spans])
        if rows is None:
            return None
        filters = {}
        for at, frames, *choices in rows:
            if len(choices) % 3 or any(type(i) is not int or not 0 <= i < len(moves) for i in choices[::3]):
                return None
            parts = [(moves[i], a, b) for i, a, b in zip(choices[::3], choices[1::3], choices[2::3])]
            filters[at, frames] = _selected_filter(parts, at, frames) if parts else ""
        return filters
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None
