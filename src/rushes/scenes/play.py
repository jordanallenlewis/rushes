"""One moment of a score (#1048): keyframes in, things to paint out. ``ui/src/lib/scenePlayer.ts`` is the same few
formulas in TypeScript; a test holds both to the same numbers.

A score (built by `build`) is plain JSON::

    {"w", "h", "fps", "frames", "palette": {role: "#rrggbb"}, "shapes": {id: shape},
     "camera": {"x", "y", "z"}, "nodes": [node, ...]}

Every changing value is a track, ``[[frame, value, ease], ...]``: it rests at the first value before it, goes over from
one key to the next with the later key's ease, and stays at the last. A node lives on frames ``on = [f0, f1)`` and is one of

- ``shape``: a shape at ``x, y`` with size ``s``;
- ``many``: copies of a shape, moved from one formation to the next (`formation`); small ones are one flat colour unless
  ``crisp``;
- ``turn``: an outline on its way to another (``pairs`` from `shapes.pairs`, ``u`` 0..1), filled and lined;
- ``line``: a line that draws itself from ``a`` to ``b`` (shares of its length), with an arrow head if ``head``;
- ``number``: a running number in the letters of ``digits``.

``mix`` blends all colours of a node towards another role; ``clip`` is a window [left, top, right, bottom] of the frame,
``cover`` one that rides along with a text: its left and right edge, and how far it goes up and down, in the text's size.

Invariants:
- A value between two keys never leaves them, except with the "back" ease. Test: tests/test_scenes_play.py::test_a_track_stays_between_its_keys
- The storyboard's player works out the same places. Test: tests/test_scenes_play.py::test_the_player_in_the_browser_agrees
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np

Track = Sequence[Sequence[Any]]
PALE = 0.80  # how far a copy that steps back goes towards the paper
FINE = (150.0, 60.0)  # between these sizes a copy's lines and light parts go over to one colour: small ones stay clear


def plain(size: Any) -> Any:
    """How far a copy of this size is one flat colour."""
    return np.clip((FINE[0] - size) / (FINE[0] - FINE[1]), 0.0, 1.0)


def ease(name: str, u: Any) -> Any:
    u = np.clip(u, 0.0, 1.0)
    if name == "out":  # arrives fast, settles
        return 1 - (1 - u) ** 4
    if name == "in":
        return u**3
    if name == "io":
        return np.where(u < 0.5, 8 * u**4, 1 - 8 * (1 - u) ** 4)
    if name == "back":  # a little past the mark and back
        return 1 + 2.2 * (u - 1) ** 3 + 1.2 * (u - 1) ** 2
    if name == "hold":
        return np.where(u < 1, 0.0, 1.0)
    return u


def value(track: Track, f: float) -> float:
    if f <= track[0][0]:
        return float(track[0][1])
    for a, b in zip(track, track[1:]):
        if f < b[0]:
            return float(a[1] + (b[1] - a[1]) * ease(b[2], (f - a[0]) / (b[0] - a[0])))
    return float(track[-1][1])


def formation(node: dict, f: float) -> np.ndarray:
    """``[x, y, size, stepped back 0..1]`` of every copy. Each formation starts at frame ``at``, a copy ``wait`` frames
    later, and takes ``dur``; ``swing`` bends the way there (a share of its length)."""
    forms = node["forms"]
    p = forms[0]["_p"].copy()
    for k in range(1, len(forms)):
        g = forms[k]
        if f <= g["at"]:
            break
        u = ease(g["ease"], (f - g["at"] - g["_w"]) / g["dur"])[:, None]
        q = g["_p"]
        if g.get("swing"):
            way = q[:, :2] - p[:, :2]
            bend = g["swing"] * 4 * u * (1 - u)
            p[:, :2] += bend * np.stack([-way[:, 1], way[:, 0]], 1)
        p += (q - p) * u
    if live := node.get("live"):  # a slow swell runs through what stands on the stage
        p[:, 2] *= 1 + live * np.sin(f * node["beat"] - p[:, 0] / 260 - p[:, 1] / 520)
    return p


def ready(score: dict) -> dict:
    """The score with its formations as arrays (kept beside the lists)."""
    for n in score["nodes"]:
        for g in n.get("forms", ()):
            if "_p" not in g:
                g["_p"] = np.asarray(g["p"], float).reshape(-1, 4)
                g["_w"] = np.asarray(g.get("wait") or [0.0] * len(g["_p"]), float)
    return score


def digits(node: dict, v: float) -> str:
    """The number as it reads now."""
    fmt = node["format"]
    s = f"{v:,.{fmt['decimals']}f}"
    if not fmt["group"]:
        s = s.replace(",", "")
    if s.startswith("-"):  # a true minus, and none before a zero
        s = "\u2212" + s[1:] if s.strip("-0.,") else s[1:]
    elif fmt.get("sign") and s.strip("0.,"):
        s = "+" + s
    return fmt["before"] + s + fmt["after"]


def set_line(text: str, letters: dict[str, list], tracking: float) -> list[tuple[str, float]]:
    """Each letter's shape and left edge, em 1. Figures stand on one width so a running number does not shiver."""
    out, x = [], 0.0
    for ch in text:
        shape, wide, lead = letters[ch]
        out.append((shape, x + lead))
        x += wide + tracking
    return [*out, ("", x - tracking)]


def moment(score: dict, f: float, still: float | None = None) -> list[dict]:
    """What is painted at frame ``f`` (a fraction is a moment inside it), back to front. ``still``: the frame a running
    number is read at, so its figures stay sharp inside one frame."""
    out: list[dict] = []
    for n in score["nodes"]:
        if not n["on"][0] <= f < n["on"][1]:
            continue
        op: dict[str, Any] = {"id": n["id"], "kind": n["kind"], "mix": [(role, value(t, f)) for role, t in n.get("mix", ())]}
        if n.get("clip"):
            op["clip"] = [value(t, f) for t in n["clip"]]
        if n.get("cover"):
            x, y, s = (value(n[k], f) for k in "xys")
            left, right, up, down = n["cover"]
            op["clip"] = [x + value(left, f) * s, y + up * s, x + value(right, f) * s, y + down * s]
        kind = n["kind"]
        if kind == "many":
            op |= {"shape": n["shape"], "at": formation(n, f), "crisp": n.get("crisp", False)}
        elif kind == "line":
            op |= {"points": cut(way(n, f), value(n["a"], f), value(n["b"], f)), "width": n["width"], "colour": n["colour"]}
            op["head"] = value(n["head"], f) if n.get("head") else 0.0
        else:
            op |= {"x": value(n["x"], f), "y": value(n["y"], f), "s": value(n["s"], f)}
            if kind == "shape":
                op["shape"] = n["shape"]
            elif kind == "turn":
                op |= {"pairs": n["pairs"], "u": value(n["u"], f), "width": n["width"], "fill": n["fill"], "line": n["line"]}
            else:
                op["line"] = set_line(digits(n, value(n["value"], f if still is None else still)), n["letters"], n["tracking"])
                op["align"] = n["align"]
        out.append(op)
    return out


def way(node: dict, f: float) -> np.ndarray:
    """The points of a line, which may have gone over to other places (``moves``)."""
    p = np.asarray(node["points"], float).reshape(-1, 2)
    for m in node.get("moves", ()):
        if f > m["at"]:
            p = p + (np.asarray(m["p"], float).reshape(-1, 2) - p) * float(ease("out", (f - m["at"]) / m["dur"]))
    return p


def rings(pairs: Sequence[Sequence[Sequence[float]]], u: float) -> list[tuple[np.ndarray, float]]:
    """The outlines a share ``u`` of the way over, each with how much of the line's width it has: a part that shrinks to
    a point leaves no dot."""
    out = []
    for a, b in pairs:
        p = (np.asarray(a, float) * (1 - u) + np.asarray(b, float) * u).reshape(-1, 2)
        size = float(np.ptp(p, axis=0).max())
        out.append((p, 1.0 if size > 1.5 else min(1.0, size / 0.15)))
    return out


def cut(points: np.ndarray, a: float, b: float) -> np.ndarray:
    """The part of a line between the shares ``a`` and ``b`` of its length."""
    p = points
    if b <= a:
        return np.zeros((0, 2))
    d = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
    lo, hi = a * d[-1], b * d[-1]
    keep = p[(d > lo) & (d < hi)]
    ends = [np.array([np.interp(v, d, p[:, 0]), np.interp(v, d, p[:, 1])]) for v in (lo, hi)]
    return np.vstack([ends[0][None], keep, ends[1][None]])


def camera(score: dict, f: float) -> tuple[float, float, float]:
    c = score["camera"]
    return value(c["x"], f), value(c["y"], f), value(c["z"], f)


def speed(score: dict, f: float) -> float:
    """How far the fastest thing goes during frame ``f``, in the score's units."""
    a, b = (moment(score, x, f) for x in (f, f + 0.999))
    far = 0.0
    there = {op["id"]: op for op in b}
    for p in a:
        q = there.get(p["id"])
        if q is None:
            continue
        if "clip" in p and "clip" in q:
            far = max(far, *(abs(y - x) if abs(x) < 5000 and abs(y) < 5000 else 0.0 for x, y in zip(p["clip"], q["clip"])))
        if p["kind"] == "many":
            d = np.abs(q["at"] - p["at"])
            big = np.maximum(p["at"][:, 2], q["at"][:, 2]) > 0
            if big.any():
                far = max(far, float((np.hypot(d[:, 0], d[:, 1]) + d[:, 2] / 2)[big].max()))
        elif p["kind"] == "line":
            if len(p["points"]) and len(q["points"]):
                far = max(far, *(math.hypot(*(q["points"][k] - p["points"][k])) for k in (0, -1)))
        else:
            far = max(far, math.hypot(q["x"] - p["x"], q["y"] - p["y"]) + abs(q["s"] - p["s"]) * reach(score, p))
            if p["kind"] == "turn":
                far = max(far, abs(q["u"] - p["u"]) * p["s"] * 0.5)
    ca, cb = camera(score, f), camera(score, f + 0.999)
    return far + math.hypot(cb[0] - ca[0], cb[1] - ca[1]) + abs(cb[2] - ca[2]) * score["w"] / 2


def reach(score: dict, op: dict) -> float:
    """How far a shape's outline is from its anchor, per unit of size."""
    if op["kind"] == "number":
        return max(1.0, op["line"][-1][1])
    if op["kind"] == "turn":
        return 0.5
    x0, y0, x1, y1 = bounds(score, op["shape"])
    return max(abs(x0), abs(x1), abs(y0), abs(y1))


def bounds(score: dict, shape: str) -> tuple[float, float, float, float]:
    memo = score.setdefault("_bounds", {})
    if shape not in memo:
        pts = [np.asarray(p, float).reshape(-1, 2) for _, polys in score["shapes"][shape] for p in polys]
        q = np.concatenate(pts) if pts else np.zeros((1, 2))
        memo[shape] = (*q.min(0).tolist(), *q.max(0).tolist())
    return memo[shape]
