"""Looking a data picture over before it is drawn (#1098): the rules of every scene, and the ones numbers need.

The values are measured from the finished score, node by node, and held against the file, which is read again for it: a
bar's height, a figure's letters. What the drawing meant does not count, only what is there.

Invariants:
- Each bar stands over its own row. Test: tests/test_numbers_check.py::test_bars_stand_over_their_own_rows
- A bar or a figure that is not the file's value is found. Test: tests/test_numbers_check.py::test_a_wrong_value_is_found
- A picture without its source on every frame is found. Test: tests/test_numbers_check.py::test_the_source_is_on_every_frame
"""

from __future__ import annotations

import math
from fractions import Fraction

import numpy as np

from .. import check as C
from .. import play
from .. import shapes as S
from .base import TEXT_CONTRAST, contrast
from .doc import Series
from .series import bar_positions

LATE = C.LATE
REST_S = 1.2  # nothing changes any more for at least this long
WORD_S = 0.22  # and longer for every word that came last
ALIVE = "ink"  # a shade towards the ink runs through bars that stand (`series.Bars.wave`)
SEEN = 8.0  # units of the page: less is a speck
OFF = 0.75  # units of the page a mark may be beside its value


def rest(words: int) -> float:
    """How long the finished picture stands, in seconds, when ``words`` words came last."""
    return REST_S + WORD_S * min(words, 8)


def problems(score: dict, s: Series, again: Series, text_px: float = 30.0) -> list[str]:
    """What is wrong with ``score``, in words. ``again``: the rows of the file, read once more."""
    play.ready(score)
    try:
        found = values(score, s, again)
    finally:
        for n in score["nodes"]:
            n.pop("_formed", None)
    if not _values_there(score, score["frames"] - 1):
        found.append("there is no value on the last frame")
    elif not _values_there(score, 0):
        found.append("the first values cannot be seen beside the largest one. Begin with a later row (from)")
    found += C.frames(score, text_px)
    found += _texts(score, text_px)
    found += _covered(score)
    nodes = [n for n in score["nodes"] if not n.get("_alive")]
    starts = sorted({float(v) for n in nodes for v in C._starts(n)} | {float(v) for n in nodes for v in _mixed(n)})  # noqa: SLF001
    for fact in score["facts"]:
        if not any(fact["f"] <= v <= fact["f"] + LATE for v in starts):
            found.append(f"nothing changes within {LATE} frames of its word ({fact['do']})")
    if missing := [f for f in range(score["frames"]) if not _there(score, f)]:
        found.append(f"the source is not shown on frame {missing[0]}")
    return list(dict.fromkeys(found))[:8]


def _mixed(node: dict) -> list[float]:
    tracks = [t for role, t in node.get("mix", ()) if role != ALIVE] + ([node["lon"]] if "lon" in node else [])
    return [a[0] for t in tracks for a, b in zip(t, t[1:]) if a[1] != b[1]]


def _values_there(score: dict, f: int) -> bool:
    """Whether a bar, a dot, a line or a figure that stands for a value can be seen on frame ``f``: an axis alone is no
    picture of numbers."""
    stands = {d["node"] for d in score["_drawn"]}
    for n, op, box in C.boxes(score, f):
        if (n["id"] in stands or n.get("_pen")) and max(box[2] - box[0], box[3] - box[1]) >= SEEN:
            if n["kind"] != "globe" or (op["spots"][:, 2] > SEEN / 2).any():
                return True
    return False


def last_change(score: dict) -> float:
    """The frame from which on nothing new comes (the slow push of the page and what keeps it alive apart)."""
    ends = [0.0]
    for n in score["nodes"]:
        if n.get("_alive"):
            continue
        tracks = [n[k] for k in ("x", "y", "s", "u", "a", "b", "value", "lon", "lat") if k in n]
        tracks += [t for role, t in n.get("mix", ()) if role != ALIVE] + ([n["cover"][1][:-1]] if "cover" in n else [])
        ends += [b[0] for t in tracks for a, b in zip(t, t[1:]) if a[1] != b[1]]
        ends += [g["at"] + g["dur"] + max(g.get("wait") or [0]) for g in n.get("forms", ())[1:]]
    return max(ends)


def _there(score: dict, f: int) -> bool:
    n = next((n for n in score["nodes"] if n["id"] == score["_source"]), None)
    return n is not None and n["on"][0] <= f < n["on"][1] and "cover" not in n and n["_text"].startswith("Source: ")


def _covered(score: dict) -> list[str]:
    """No single dot lies on a text once everything is there."""
    rows = C.boxes(score, score["frames"] - 1)
    texts = [(n.get("_text") or "the number", r) for n, _, r in rows if n["kind"] == "number" or "_text" in n]
    found = []
    for k, (n, _, r) in enumerate(rows):  # what is painted later hides what is under it
        if n["kind"] == "globe":
            found += [f"{m['_text']!r} lies under the globe" for m, _, q in rows[:k] if "_text" in m and C._hits(q, r) > 0]
    for n, op, _ in rows:
        if n.get("_loose") or n["kind"] == "globe":
            for x, y, size, *_ in op["at"] if "at" in op else op["spots"]:
                found += [f"a dot lies on {t!r}" for t, r in texts if size > 0 and S.gap(r, (x, y)) < size / 2]
    return found


def _texts(score: dict, text_px: float) -> list[str]:
    """The source counts as text here: it is large enough and stands above the captions, as everything else."""
    found = []
    pal, area = score["palette"], score["area"]
    grounds = {
        "paper",
        *(("shade",) if "shade" in pal else ()),
        *(("land", "sea") if any(n["kind"] == "globe" or n.get("shape") == "land" for n in score["nodes"]) else ()),
    }
    for n in score["nodes"]:
        if n["kind"] == "number" or "_text" in n:
            role, name = n.get("_role", "ink"), n.get("_text") or "the number"
            if n["s"][-1][1] < text_px:
                found.append(f"{name!r} is {n['s'][-1][1]:.0f} px, smaller than {text_px:.0f}")
            if (least := min(contrast(pal[role], pal[g]) for g in grounds)) < min(TEXT_CONTRAST, C.CONTRAST):
                found.append(f"the contrast of {name!r} is {least:.1f}, less than {C.CONTRAST}")
            if n["y"][-1][1] > area[3] + 1:
                found.append(f"{name!r} runs into the captions")
    return found


# ------------------------------------------------------------------------------------------------- the file's values
def values(score: dict, s: Series, again: Series) -> list[str]:
    """Every node that stands for a cell, measured and held against the file."""
    nodes = {n["id"]: n for n in score["nodes"]}
    found = []
    last = score["frames"] - 1
    if missing := _left_out(score, again):
        found.append(missing)
    centres = []
    for d in score["_drawn"]:
        if d["how"] == "bar":
            if not centres:
                _, centres = bar_positions(again, score["area"][0], score["area"][2])
            n = nodes[d["node"]]
            xs = n["pairs"][0][1][::2]
            centre = (min(xs) + max(xs)) / 2 * play.value(n["s"], last) + play.value(n["x"], last)
            k = _place(again, d["row"])
            if abs(centre - centres[k]) > OFF:
                found.append(f"the bar for {again.names[k]} stands over another row")
        want = again.table.number(d["row"], d["column"])
        shown = _MEASURE[d["how"]](score, nodes[d["node"]], d, want, last, again)
        if shown is not None:
            name = again.table.text(d["row"], again.x)
            found.append(f"{name} is drawn as {shown}, the file says {again.table.text(d['row'], d['column'])!r}")
    return found


def _left_out(score: dict, s: Series) -> str:
    """Every value of the rows is drawn, or it is said which one is not."""
    hows = {d["how"] for d in score["_drawn"]}
    if not hows & {"bar", "line", "point"}:
        return ""
    there = {(r, d["column"]) for d in score["_drawn"] if d["how"] in ("bar", "line", "point") for r in d.get("rows", [d["row"]])}
    gone = [(k, c) for c in s.y for k in range(len(s.rows)) if s.value(k, c) is not None and (s.rows[k], c) not in there]
    return f"{s.names[gone[0][0]]} is not drawn" if gone else ""


def _place(s: Series, row: int) -> int:
    """Which of the rows that are drawn a row of the file is."""
    if s.places is None:
        s.places = {r: k for k, r in enumerate(s.rows)}
    return s.places[row]


def _most(s: Series) -> float:
    if s.most_value is None:
        s.most_value = max(s.value(k) or 0.0 for k in range(len(s.rows)))
    return s.most_value


def _formed(n: dict, f: float) -> np.ndarray:
    """The dots on a frame, worked out once for all of them."""
    kept = n.setdefault("_formed", {})
    if f not in kept:
        kept[f] = play.formation(n, f)
    return kept[f]


def _bar(score: dict, n: dict, d: dict, want: float | None, last: int, s: Series) -> str | None:
    ring = np.asarray(n["pairs"][0][1], float).reshape(-1, 2)
    y = ring[:, 1] * play.value(n["s"], last) + play.value(n["y"], last)
    ax, u = score["_scale"], play.value(n["u"], last)
    far = y[int(np.argmax(np.abs(y - ax["zero"])))]
    got = (ax["zero"] - far) / ax["one"] * u
    return None if want is not None and abs(got - want) * ax["one"] <= OFF else f"{got:.{s.decimals() + 1}f}"


def _text(score: dict, n: dict, d: dict, want: float | None, last: int, s: Series) -> str | None:
    fmt = {**d["format"]}
    return None if want is not None and n["_text"] == play.digits({"format": fmt}, want) else repr(n["_text"])


def _average(s: Series, rows: list[int]) -> float:
    have = [v for r in rows if (v := s.table.number(r, s.y[0])) is not None]
    return float(sum(Fraction(repr(v)) for v in have) / len(have))


def _level(score: dict, n: dict, d: dict, want: float | None, last: int, s: Series) -> str | None:
    """A level line lies on the average of its rows."""
    y, ax = play.way(n, last)[:, 1], score["_scale"]
    got = (ax["zero"] - y) / ax["one"]
    mean = _average(s, d["rows"])
    return None if np.abs(got - mean).max() * ax["one"] <= OFF else f"an average of {got[0]:.{s.decimals() + 1}f}"


def _mean(score: dict, n: dict, d: dict, want: float | None, last: int, s: Series) -> str | None:
    return None if n["_text"] == play.digits({"format": d["format"]}, _average(s, d["rows"])) else f"an average of {n['_text']}"


def _dot(score: dict, n: dict, d: dict, want: float | None, last: int, s: Series) -> str | None:
    x, y, size, _ = _formed(n, last)[d["copy"]]
    ax = score["_scale"]
    if size <= 0 or want is None:
        return "no dot"
    left = ax["x0"] + (s.at[_place(s, d["row"])] - ax["first"]) / (ax["last"] - ax["first"]) * (ax["x1"] - ax["x0"])
    if abs(x - left) > OFF:
        return "a dot in another place"
    got = (ax["zero"] - y) / ax["one"]
    return None if abs(got - want) * ax["one"] <= OFF else f"{got:.{s.decimals() + 1}f}"


def _line(score: dict, n: dict, d: dict, want: float | None, last: int, s: Series) -> str | None:
    """A line goes through the value of every row of its stretch, in their order, and through no gap."""
    points, ax = play.way(n, last), score["_scale"]
    first = _place(s, d["rows"][0])
    have = list(range(first, first + len(d["rows"])))
    if any(s.value(k, d["column"]) is None for k in have):
        return "a line through a gap"
    if len(points) != len(have) or play.value(n["b"], last) < 1:
        return f"a line of {len(points)} points"
    for (x, y), k in zip(points, have):
        left = ax["x0"] + (s.at[k] - ax["first"]) / (ax["last"] - ax["first"]) * (ax["x1"] - ax["x0"])
        if abs(x - left) > OFF or abs((ax["zero"] - y) - (s.value(k, d["column"]) or 0.0) * ax["one"]) > OFF:
            return f"a line that is wrong at {s.names[k]}"
    return None


def _point(score: dict, n: dict, d: dict, want: float | None, last: int, s: Series) -> str | None:
    """A value between two gaps."""
    x, y, ax = play.value(n["x"], last), play.value(n["y"], last), score["_scale"]
    left = ax["x0"] + (s.at[_place(s, d["row"])] - ax["first"]) / (ax["last"] - ax["first"]) * (ax["x1"] - ax["x0"])
    if want is None or abs(x - left) > OFF or abs((ax["zero"] - y) - want * ax["one"]) > OFF:
        return "a point in another place"
    return None


def _spot(score: dict, n: dict, d: dict, want: float | None, last: int, s: Series) -> str | None:
    """A dot lies where its row says, as large as its value says, from its year on and no longer than it should."""
    from .places import LARGEST, PLAIN, east_of, equal_earth  # noqa: PLC0415

    x, y, size, _ = _formed(n, d["frame"])[d["copy"]]
    lat, lon = want, s.table.number(d["row"], s.lon)
    if lat is None or lon is None:
        return "a place it does not name"
    m = score["_scale"]
    px, py = equal_earth(east_of(lon, m["middle"]), lat)
    if math.hypot(x - (px * m["one"] + m["dx"]), y - (py * m["one"] + m["dy"])) > OFF:
        return "a dot in another place"
    wide = PLAIN
    if s.y:
        most = _most(s)
        wide = LARGEST * math.sqrt((s.table.number(d["row"], s.y[0]) or 0.0) / most)
    if d["gone"] > d["frame"] and not (d["back"] and d["gone"] < d["frame"] + 2 * score["fps"]) and abs(size - wide) > OFF:
        return f"a dot {size:.1f} wide, not {wide:.1f}"
    for f in range(0, int(d["come"]) - 2, 7) if d["come"] > 3 else ():
        if _formed(n, f)[d["copy"]][2] > 0.5:
            return "a dot that is there before its time"
    *_, end, back = _formed(n, last)[d["copy"]]
    left = back < 0.3 if d["fades"] else end > 0.5 * wide
    if d["back"]:  # it was pointed out, and stands there again
        return None if abs(end - wide) <= OFF and back < 0.05 else "a dot that is pointed out and cannot be seen"
    if math.isfinite(d["gone"]) and d["gone"] + score["fps"] < last and left:
        return "a dot that does not go"
    return None


def _ball(score: dict, n: dict, d: dict, want: float | None, last: int, s: Series) -> str | None:
    """A place on the globe is the one of its row, and reaches as far as the row says."""
    from .places import LARGEST, PLAIN  # noqa: PLC0415

    k, spots = d["copy"], n["spots"]
    if (spots["lat"][k], spots["lon"][k]) != (want, s.table.number(d["row"], s.lon)):
        return "a dot in another place"
    if s.reach and spots["reach"][k] != s.table.number(d["row"], s.reach):
        return f"a reach of {spots['reach'][k]:g} km"
    wide = PLAIN
    if s.y:
        wide = LARGEST * math.sqrt((s.table.number(d["row"], s.y[0]) or 0.0) / _most(s))
    return None if abs(spots["size"][k] - 0.8 * wide) <= OFF else f"a dot {spots['size'][k]:.1f} wide"


def _highest(s: Series) -> list[float]:
    """The highest value up to each row, from the file."""
    out: list[float] = []
    for k in range(len(s.rows)):
        out.append(max([*out[-1:], s.value(k) or 0.0]))
    return out


def _stairs(score: dict, n: dict, d: dict, want: float | None, last: int, s: Series) -> str | None:
    """The line stands on the highest value so far at every row."""
    points, ax = play.way(n, last), score["_scale"]
    if play.value(n["b"], last) < 1:
        return "stairs that do not end"
    for a, high in zip(s.at, _highest(s)):
        x = ax["x0"] + (a - ax["first"]) / (ax["last"] - ax["first"]) * (ax["x1"] - ax["x0"])
        there = points[np.abs(points[:, 0] - x) < OFF, 1]
        y = ax["zero"] - high * ax["one"]  # rows that lie close share a stretch of the line
        if not len(there) or not there.min() - OFF <= y <= there.max() + OFF:
            return "another step of the stairs"
    return None


def _reading(score: dict, n: dict, d: dict, want: float | None, last: int, s: Series) -> str | None:
    """A moving readout may only hold the value of its indicated row."""
    if len(n["value"]) != len(d["rows"]) or n["format"] != d["format"]:
        return "a different set of readings"
    for (_, value, mode), row in zip(n["value"], d["rows"]):
        if mode != "hold" or value != s.table.number(row, d["column"]):
            return "a reading outside the table"
    return None


def _counter(score: dict, n: dict, d: dict, want: float | None, last: int, s: Series) -> str | None:
    """The counter stands on every value that was the highest, in their order, and on nothing else on any frame."""
    high = _highest(s)
    steps = [v for k, v in enumerate(high) if k == 0 or v > high[k - 1]]
    seen = [play.value(n["value"], f) for f in range(int(n["on"][0]), last + 1)]
    shown = [v for k, v in enumerate(seen) if k == 0 or v != seen[k - 1]]
    if shown[-1] != steps[-1] or not set(shown) <= set(steps) or shown != sorted(shown):
        return f"a counter that ends on {shown[-1]:g}"
    return None


_MEASURE = {
    "bar": _bar,
    "text": _text,
    "dot": _dot,
    "stairs": _stairs,
    "counter": _counter,
    "reading": _reading,
    "level": _level,
    "mean": _mean,
    "line": _line,
    "point": _point,
    "spot": _spot,
    "ball": _ball,
}
