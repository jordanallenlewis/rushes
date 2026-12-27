"""Looking a made scene over before it is painted: rules on every frame, in plain words."""

from __future__ import annotations

import numpy as np

from .cut import Cutout
from .direct import GONE_S, UNIT, Item, Set, box_of, seen

LATE = 3  # frames a change may start after its word
EDGE = 20.0  # words stay this far from the frame's edge


def outline(c: Cutout, many: int = 60) -> np.ndarray:
    """Points round a cut-out, from the middle of its foot, its height 1."""
    a = c.rgba[..., 3]
    h, w = a.shape
    rows = np.unique(np.linspace(0, h - 1, many).astype(int))
    pts = []
    for y in rows:
        xs = np.flatnonzero(a[y] > (127 if a.dtype == np.uint8 else 0.5))
        if len(xs):
            pts += [(x, y) for x in np.linspace(xs[0], xs[-1], 12)]
    p = np.array(pts, float)
    return (p - (w / 2, h)) / h


def reach(c: Cutout) -> float:
    """From a cut-out's middle to its furthest point, its height 1."""
    return float(np.hypot(*(outline(c) + (0, 0.5)).T).max())


def problems(scene: Set, art: dict[str, Cutout], on: list[int], text_px: float = 30.0, floor: float = 918.0) -> list[str]:
    """What is wrong with a scene; ``floor``, on the stage: the captions' strip begins there, ``text_px``: the smallest capital allowed."""
    found: list[str] = []
    t = np.arange(0, 2 * scene.frames) / 2
    cam = np.array([scene.camera(f) for f in t]).T
    win = scene.window
    still = (np.abs(np.gradient(cam[0])) < 0.6) & (np.abs(np.gradient(cam[1])) < 0.001)
    shown = []
    for w in scene.words:
        box = box_of(w, cam)
        there = (t >= w.f) & (t < w.until + GONE_S * scene.fps)
        shown.append((w, box, there))
        if w.size < 0.7 * text_px:
            found.append(f"{w.text!r} is smaller than {text_px:.0f} px")
        l, u, r, d = box
        rest = there & still & (t > w.f + 6)
        if (rest & ((l < win.x + EDGE) | (r > win.x + win.w - EDGE) | (u < win.y + EDGE * 0.6))).any():
            found.append(f"{w.text!r} runs out of the frame")
        if (rest & (d > floor)).any():
            found.append(f"{w.text!r} runs into the captions")
    for i, (w, (l, u, r, d), there) in enumerate(shown):
        for v, (a, b, c, e), other in shown[i + 1 :]:
            if (there & other & (l < c) & (a < r) & (u < e) & (b < d)).any():
                found.append(f"{w.text!r} lies over {v.text!r}")
    round_ = {n: outline(c) for n, c in art.items()}
    for th in scene.things:
        poses = [th.pose(f) for f in t]
        p = round_[th.art]
        mid = 0.40 if isinstance(th.pose, Item) else 0.5 if th.kind == "wheel" else 0.0  # it turns round its middle
        for w, (l, u, r, d), there in shown:
            for k in np.flatnonzero(there):
                if (q := poses[k]) is None:
                    continue
                x, y, z = seen(q.x, q.y, cam[:, k])
                reach = 1.1 * q.h * z * max(1.0, float(np.abs(p[:, 0]).max()) * 2)
                if x + reach < l[k] or x - reach > r[k] or y < u[k] - reach or y - 1.6 * reach > d[k]:
                    continue
                e = (p + (0, 0.5 if mid else 0)) * (q.sx, q.sy) * q.h * z
                c, s = np.cos(np.radians(q.turn)), np.sin(np.radians(q.turn))
                px = x + e[:, 0] * c - e[:, 1] * s
                py = y + e[:, 0] * s + e[:, 1] * c - mid * q.h * z
                if q.under is not None:
                    py = np.where(py > seen(0, q.under, cam[:, k])[1], 1e6, py)
                if ((px > l[k]) & (px < r[k]) & (py > u[k]) & (py < d[k])).any():
                    found.append(f"{th.art.split('#')[0].split(':')[0]} passes {w.text!r} on frame {int(t[k])}")
                    break
    for x in scene.facts:
        f = on[x["word"]]
        starts = (
            [m.f0 for m in scene.moves] + [w.f for w in scene.words] + [v for th in scene.things for v in (th.f, _first(th.pose))]
        )
        if x["do"] != "count" and not any(f - 16 <= v <= f + LATE for v in starts):
            found.append(f"nothing changes within {LATE} frames of word {x['word'] + 1} ({x['do']})")
    pairs = [(w, v) for w, v in zip(scene.words, scene.words[1:]) if w.role == "number" and v.unit]
    found += [f"{v.text!r} comes {v.f - w.f:.0f} frames after its number" for w, v in pairs if v.f - w.f > UNIT + 2]
    return list(dict.fromkeys(found))[:8]


def _first(pose: object) -> float:
    return pose.ways[0].f if isinstance(pose, Item) and pose.ways else -1e9
