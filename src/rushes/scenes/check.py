"""Looking a score over before it is drawn (#1048): rules on every frame. A scene that breaks one is left out.

`problems` says what is wrong in plain words:

- a change that does not start within ``LATE`` frames of its word, or a label's word that is seen before it is said;
- text under the size limit, outside the frame's margin, over other text, or with too little contrast;
- a thing that is suddenly there, or suddenly gone, instead of growing, being uncovered or taking over from another;
- an empty stage when the scene opens or ends;
- a movement too fast for the shutter's moments to blend into one another.

Invariants:
- Each rule finds the fault it is for. Test: tests/test_scenes_check.py::test_each_rule_finds_its_fault
- What the rules plan passes. Test: tests/test_scenes_check.py::test_planned_scenes_pass
"""

from __future__ import annotations

import math
from collections.abc import Iterator

import numpy as np

from . import draw, play, sea
from . import shapes as S

LATE = 3  # frames a change may start after its word
MARGIN = 0.02  # of the frame: text stays this far from the edge
CONTRAST = 4.5
SUDDEN = 0.05  # a thing may cover this much of the frame's width on its first or last frame
DRAWN = 0.01  # of the frame: less than this drawn is an empty stage
STEP = 14.0  # output pixels (3840 on the long side) between two moments of the fastest thing
Rect = tuple[float, float, float, float]


def boxes(score: dict, f: float) -> list[tuple[dict, dict, Rect]]:
    """What can be seen at ``f``: node, moment and box (left, top, right, bottom), back to front."""
    nodes = {n["id"]: n for n in score["nodes"]}
    out = []
    for op in play.moment(score, f, f):
        if (r := _box(score, op)) is None:
            continue
        if "clip" in op:
            c = op["clip"]
            r = (max(r[0], c[0]), max(r[1], c[1]), min(r[2], c[2]), min(r[3], c[3]))
        if not _is_text(nodes[op["id"]]):  # a picture may run off the frame, a text must be found there
            r = (max(r[0], 0.0), max(r[1], 0.0), min(r[2], score["w"]), min(r[3], score["h"]))
        if r[2] - r[0] > 0.5 and r[3] - r[1] > 0.5:
            out.append((nodes[op["id"]], op, r))
    return out


def _box(score: dict, op: dict) -> Rect | None:
    kind = op["kind"]
    if kind == "many":
        at = op["at"][op["at"][:, 2] > 0.5]
        if not len(at):
            return None
        b = np.array(play.bounds(score, op["shape"]))
        lo, hi = at[:, :2] + at[:, 2:3] * b[:2], at[:, :2] + at[:, 2:3] * b[2:]
        return (*lo.min(0).tolist(), *hi.max(0).tolist())  # type: ignore[return-value]
    if kind == "line":
        p = op["points"]
        half = 0.5 * op["width"]  # a level line has a height too
        return None if len(p) < 2 else (*(p.min(0) - half).tolist(), *(p.max(0) + half).tolist())  # type: ignore[return-value]
    x, y, s = op["x"], op["y"], op["s"]
    if kind == "globe":
        return x - s, y - s, x + s, y + s
    if kind == "turn":
        p = np.concatenate([r for r, _ in play.rings(op["pairs"], op["u"])]) * s + (x, y)
        return (*p.min(0).tolist(), *p.max(0).tolist())  # type: ignore[return-value]
    if kind == "number":
        real = [(at, play.bounds(score, g)) for g, at in op["line"][:-1] if g]  # the ink, not the room round it
        left, right = min(at + b[0] for at, b in real), max(at + b[2] for at, b in real)
        return x + left * s, y + min(b[1] for _, b in real) * s, x + right * s, y + max(b[3] for _, b in real) * s
    a, b, c, d = play.bounds(score, op["shape"])
    return x + a * s, y + b * s, x + c * s, y + d * s


def contrast(a: str, b: str) -> float:
    def light(c: str) -> float:
        v = draw.rgb(c) / 255
        v = np.where(v <= 0.03928, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)
        return float(v @ [0.2126, 0.7152, 0.0722])

    x, y = sorted((light(a), light(b)))
    return (y + 0.05) / (x + 0.05)


def _is_text(node: dict) -> bool:
    return node["kind"] == "number" or "_text" in node


def _hits(a: Rect, b: Rect) -> float:
    """How much of the smaller box the other covers."""
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    return w * h / max(1e-6, min((r[2] - r[0]) * (r[3] - r[1]) for r in (a, b)))


def _runs_through(points: np.ndarray, r: Rect) -> bool:
    a = (
        np.repeat(points[:-1], 8, 0)
        + np.repeat(np.diff(points, axis=0), 8, 0) * np.tile(np.arange(8) / 8, len(points) - 1)[:, None]
    )
    return bool(((a[:, 0] > r[0]) & (a[:, 0] < r[2]) & (a[:, 1] > r[1]) & (a[:, 1] < r[3])).any())


def _starts(node: dict) -> Iterator[float]:
    """The frames on which something about a node begins to change."""
    yield node["on"][0]
    for g in [*node.get("forms", ())[1:], *node.get("moves", ())]:
        yield g["at"]
    for k in ("x", "y", "s", "u", "a", "b", "value"):
        for p, q in zip(node.get(k, ()), node.get(k, ())[1:]):
            if p[1] != q[1]:
                yield p[0]


def problems(score: dict, doc: dict, on: list[int], text_px: float = 30.0) -> list[str]:
    """What is wrong with ``score``. ``on``: the frame each word starts at; ``text_px``: the smallest text allowed in a
    1920 (upright: 1080) wide frame."""
    play.ready(score)
    found: list[str] = []
    nodes = score["nodes"]
    begin = sorted({float(v) for n in nodes for v in _starts(n)})
    for step, fact in zip(doc["steps"], score["facts"]):
        f = on[step["word"]]
        if not any(f <= v <= f + LATE for v in begin):
            found.append(f"nothing changes within {LATE} frames of word {step['word'] + 1} ({step['do']})")
        if fact["f"] < f:
            found.append(f"word {step['word'] + 1} is shown before it is said")
        for text, said in zip((step.get("label") or {}).get("words", []), (step.get("label") or {}).get("on", [])):
            early = [n for n in nodes if n["on"][0] >= f and "_text" in n and text in n["_text"].split() and n["on"][0] < f + 1]
            for n in early:
                k = n["_text"].split().index(text)
                left = n["_ends"][k - 1] if k else 0.0
                if on[said] > f and play.value(n["cover"][1], on[said] - 1) > left + 0.3:
                    found.append(f"the label's word {text!r} is seen before it is said")
    pal = score["palette"]
    if (c := contrast(pal["ink"], pal["paper"])) < CONTRAST:
        found.append(f"the text's contrast is {c:.1f}, less than {CONTRAST}")
    found += [f"a ship is over land on frame {f}" for f in aground(score)[:1]]
    found += [f"the stage is empty on frame {f}" for f in empty(score)]
    found += frames(score, text_px)
    return list(dict.fromkeys(found))[:8]


def empty(score: dict) -> list[int]:
    """Which of the first and the last frame show next to nothing: a cut there would look like a fault of the edit."""
    last = score["frames"] - 1
    painter = draw.Painter(score, 320, round(320 * score["h"] / score["w"]))
    paper = draw.rgb(score["palette"]["paper"])
    return [f for f in (0, last) if (np.abs(painter.frame(f) - paper).max(2) > 24).mean() < DRAWN]


def aground(score: dict) -> list[int]:
    """The frames on which a ship's middle is not on the water (in a harbour apart)."""
    view, out = score.get("map"), []
    for n in score["nodes"] if view else ():
        for f in range(int(n["_afloat"]), min(int(n["on"][1]), score["frames"])) if "_afloat" in n else ():
            at = play.formation(n, f)
            lon, lat = S.from_map(view, score["w"], score["h"], *at[int(np.argmax(at[:, 2])), :2])
            harbour = any(math.hypot((lon - a + 540) % 360 - 180, lat - b) <= sea.HARBOUR for a, b in view["ports"])
            if not harbour and not any(sea.wet(lon + dx, lat + dy) for dx in (-0.5, 0, 0.5) for dy in (-0.5, 0, 0.5)):
                out.append(f)
    return out


def smallest(score: dict) -> float:
    """The size of the smallest text of the drawing (a source line apart), in the score's units."""
    return min((n["s"][-1][1] for n in score["nodes"] if _is_text(n) and "Source:" not in n.get("_text", "")), default=99.0)


def frames(score: dict, text_px: float) -> list[str]:
    """The rules on every frame that hold for any score: text, speed, and nothing suddenly there or gone."""
    found: list[str] = []
    w, h = score["w"], score["h"]
    edge = (MARGIN * w, MARGIN * h, w * (1 - MARGIN), h * (1 - MARGIN))
    big = 3840 / max(w, h)
    rows = [boxes(score, f) for f in range(score["frames"])]
    for f, row in enumerate(rows):
        texts = [(n, op, r) for n, op, r in row if _is_text(n)]
        cx, cy, z = play.camera(score, f)
        for n, op, r in texts:
            name = n.get("_text") or "the number"
            if op["s"] < text_px and "Source:" not in name:
                found.append(f"{name!r} is {op['s']:.0f} px, smaller than {text_px:.0f}")
            r = tuple(  # as the camera sees it
                (v - c - m) * z + m for v, c, m in zip(r, (cx, cy) * 2, (w / 2, h / 2) * 2)
            )
            if r[0] < edge[0] - 1 or r[1] < edge[1] - 1 or r[2] > edge[2] + 1 or r[3] > edge[3] + 1:
                found.append(f"{name!r} runs out of the frame")
            if r[3] > score["area"][3] + 0.03 * h and "Source:" not in name:
                found.append(f"{name!r} runs into the captions")
        for k, (n, _, a) in enumerate(texts):
            for m, _, b in texts[k + 1 :]:
                if _hits(a, b) > 0.04:
                    found.append(f"{n.get('_text') or 'the number'!r} lies over {m.get('_text') or 'the number'!r} on frame {f}")
        far = play.speed(score, f) * draw.SHUTTER * big
        if far / draw.moments(score, f, big) > STEP:
            found.append(f"something moves too fast to blur on frame {f}")
        if len(found) > 40:
            break
    # where the stage is at rest, before the next change and at the end, no picture stands on a text
    steps = sorted({x["f"] for x in score["facts"]})
    for f, after in zip([*steps[1:], score["frames"]], steps):
        if f - after < 0.8 * score["fps"]:
            continue
        for n, op, _ in rows[f - 1]:
            said = [v for at, v in n.get("_says", ()) if at < f]
            drawn = int((op["at"][:, 2] > 0.5).sum()) if said else 0
            if said and drawn not in (1, said[-1]):
                found.append(f"{drawn} copies of {n['shape']} are drawn for the number {said[-1]} on frame {f - 1}")
        spots = [(op["x"], op["y"]) for m, op, _ in rows[f - 1] if m.get("shape") == "spot"]
        for n, _, a in [x for x in rows[f - 1] if _is_text(x[0])]:
            if at := n.get("_place"):
                if any(math.dist(q, at) > 1 and S.gap(a, q) < S.gap(a, at) for q in spots):
                    found.append(f"{n['_text']!r} is nearer to another place than to its own on frame {f - 1}")
            for m, op, b in rows[f - 1]:
                if m["kind"] == "line" and _runs_through(op["points"], a):
                    found.append(f"a line ({m['id']}) runs through {n.get('_text') or 'the number'!r} on frame {f - 1}")
                loose = m.get("shape") == "dot" or m.get("_loose")  # dots here and there: a box round all of them says nothing
                if m["kind"] in ("many", "turn") and not loose and _hits(a, b) > 0.04:
                    found.append(f"a picture ({m['id']}) stands on {n.get('_text') or 'the number'!r} on frame {f - 1}")
    # what is suddenly there or gone
    seen = [{n["id"]: r for n, _, r in row} for row in rows]
    last = score["frames"]
    for n in score["nodes"]:
        a, b = int(n["on"][0]), int(n["on"][1])
        name = n.get("_text") or n["id"]
        for f, step, word in ((a, -1, "there"), (b - 1, 1, "gone")):
            if not 0 < f < last - 1 or b <= a or n["id"] not in seen[f]:
                continue
            r = seen[f][n["id"]]
            if min(r[2] - r[0], r[3] - r[1]) <= SUDDEN * w:
                continue
            if not any(_hits(r, q) > 0.6 for i, q in seen[f + step].items() if i != n["id"]):
                found.append(f"{name!r} is suddenly {word} on frame {f}")
    return found
