"""The speaker moved to one side while large type stands beside them (#1047): the last step of the base picture, after
the camera moves and the fit, before every overlay.

A `Framing` is one shot of a scene: the part of the frame it shows, which may reach past the picture's edge (the shade
of the ``spokentype`` clip covers that). The clip's cut-out is warped by the same numbers (`rushes.bigtype.place`).

Invariants:
- The filter shows the same rectangle on every frame as `place.between` and `place.glide` say. Test: tests/test_aside.py::test_the_filter_follows_the_plan
- Without a framing the graph is unchanged. Test: tests/test_aside.py::test_no_framing_no_filter
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Framing:
    """Output frames ``[f0, f1)`` of the scene ``[scene0, scene1)`` show the picture from ``(x, y)`` on, ``1/s`` of it."""

    f0: int
    f1: int
    scene0: int
    scene1: int
    lead: int
    tail: int
    x: float
    y: float
    s: float


def _share(g: Framing, at: int) -> str:
    """How far the framing has gone over, as `place.glide` counts it, for ``in`` starting at output frame ``at``."""
    parts = []
    if g.lead > 0:
        parts.append(f"(0.5-0.5*cos(PI*clip((in+{at - g.scene0 + 1})/{g.lead + 1},0,1)))")
    if g.tail > 0:
        parts.append(f"(0.5-0.5*cos(PI*clip(({g.scene1 - at}-in)/{g.tail + 1},0,1)))")
    return f"min({parts[0]},{parts[1]})" if len(parts) == 2 else parts[0] if parts else "1"


def framing_filter(rows: list[Framing], at: int, frames: int) -> str:
    """The ``perspective`` filter for the window ``[at, at + frames)``, or ``""`` when no framing touches it."""
    mine = [g for g in rows if g.f0 < at + frames and at < g.f1]
    if not mine:
        return ""

    def corner(right: bool, down: bool, axis: str) -> str:
        size, far = ("W", right) if axis == "x" else ("H", down)
        out = size if far else "0"
        for g in reversed(mine):
            u, start = _share(g, at), g.x if axis == "x" else g.y
            v = f"{size}*({start:.8f}*({u})" + (f"+1+({1 / g.s - 1:.8f})*({u})" if far else "") + ")"
            out = f"if(between(in,{g.f0 - at},{g.f1 - 1 - at}),{v},{out})"
        return out

    corners = [(False, False), (True, False), (False, True), (True, True)]
    opts = ":".join(f"{axis}{k}='{corner(r, d, axis)}'" for k, (r, d) in enumerate(corners) for axis in ("x", "y"))
    on = "+".join(f"between(n,{max(0, g.f0 - at)},{g.f1 - 1 - at})" for g in mine)
    return f"perspective={opts}:interpolation=cubic:sense=source:eval=frame:enable='{on}'"
