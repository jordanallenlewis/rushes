"""Read the look of one finished video: text, colours with their job, frame, camera, rhythm and sound, each with how sure.

``read`` returns numbers and words only. Every value carries ``sure`` (0..1), the times it was seen at and in how many
places; under ``SURE`` it is a question for the person, never a setting (`rushes.look.propose`).

Invariants:
- Nothing but numbers leaves here: no picture, no sound, no file name. Test: tests/test_look_read.py::test_a_reading_holds_no_trace_of_the_video
- Text that stays in one place for most of the video (a clock, a logo's name) is not the look of its captions.
  Test: tests/test_look_read.py::test_a_clock_in_the_footage_is_no_caption
- A video without text says so and guesses no letters. Test: tests/test_look_read.py::test_a_video_without_text_guesses_nothing
"""

from __future__ import annotations

import collections
import statistics
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .. import style_reference as rhythm
from . import letters as L
from . import sound
from .frames import CLOSE, SIDE, STEP_FPS, Video

SCHEMA = "rushes.look/1"
SURE = 0.7  # under this a value is asked
CLOSER = 14  # phrases looked at closely
WORDS = 5.0  # good letters that make a row writing by itself
MARK = 0.5  # text in one place for this share of the looks belongs to the footage or is a mark
STEADY = 0.035  # captions stand on one line: their baselines differ by less, share of the height
NEAR = 26.0  # two colours closer than this (CIE76) are one
BOLD_FROM = 0.16  # an upright stroke, share of a capital's height
NARROW = 0.56  # letters no wider than this share of a capital's height: a condensed poster face
DRAWN = 0.62  # this much of a picture in one flat colour: drawn, not filmed

Rgb = tuple[float, float, float]


# ------------------------------------------------------------------------------------------------ text over time
@dataclass
class Track:
    """One row of text for as long as it stays."""

    seen: list[tuple[float, L.Row]]

    @property
    def t0(self) -> float:
        return self.seen[0][0]

    @property
    def t1(self) -> float:
        return self.seen[-1][0]

    @property
    def row(self) -> L.Row:
        most = max(len(r.letters) for _, r in self.seen)
        full = [r for _, r in self.seen if len(r.letters) >= 0.85 * most]
        return full[len(full) // 2]


@dataclass
class Phrase:
    tracks: list[Track]
    shapes: list[tuple[L.Row, L.Shape]] = field(default_factory=list)
    colours: list[tuple[Rgb, bool]] = field(default_factory=list)  # each letter's colour, and whether its row is a large one
    around: list[dict] = field(default_factory=list)
    solid: list[float] = field(default_factory=list)  # the pen of each row, in widths of its letters' edge
    caps: list[float] = field(default_factory=list)  # heights of its rows, share of the picture's

    @property
    def t0(self) -> float:
        return min(t.t0 for t in self.tracks)

    @property
    def t1(self) -> float:
        return max(t.t1 for t in self.tracks)

    @property
    def rows(self) -> list[L.Row]:
        return sorted((t.row for t in self.tracks), key=lambda r: r.base)

    @property
    def full(self) -> float:
        """A moment at which all of it stands."""
        a, b = max(t.t0 for t in self.tracks), min(t.t1 for t in self.tracks)
        return (a + 2 * b) / 3 if b > a else (self.t0 + 2 * self.t1) / 3


def _goes_on(a: L.Row, b: L.Row) -> bool:
    """The same words a moment later: letters stay where they were, more may have come."""
    cap = max(a.cap, b.cap)
    if abs(a.base - b.base) > 0.25 * cap or min(a.cap, b.cap) < 0.72 * cap:
        return False
    few, many = sorted((a, b), key=lambda r: len(r.letters))
    at = np.array([c.x + c.w / 2 for c in many.letters])
    hit = sum(1 for c in few.letters if float(np.abs(at - c.x - c.w / 2).min()) <= 0.08 * cap + 0.6)
    return hit >= 0.7 * len(few.letters)


def tracks_of(looks: list[tuple[float, list[L.Row]]]) -> list[Track]:
    done: list[Track] = []
    live: list[Track] = []
    for t, rows in looks:
        going = []
        for r in rows:
            old = next((k for k in live if k not in going and t - k.t1 <= 2.2 / STEP_FPS and _goes_on(k.seen[-1][1], r)), None)
            if old:
                old.seen.append((t, r))
                going.append(old)
            else:
                going.append(Track([(t, r)]))
        done += [k for k in live if k not in going and t - k.t1 > 2.2 / STEP_FPS]
        live = going + [k for k in live if k not in going and t - k.t1 <= 2.2 / STEP_FPS]
    return [k for k in done + live if len(k.seen) >= 2]


def without_clock(looks: list[tuple[float, list[L.Row]]], side: int) -> tuple[list[tuple[float, list[L.Row]]], int]:
    """The looks without a row that is there all the time (a camera's clock), also where captions stand on one line with it."""
    starts: dict[tuple[int, int], list[L.Row]] = collections.defaultdict(list)
    for _, rows in looks:
        for r in rows:
            starts[round(r.x0 / side / 0.03), round(r.base / side / 0.03)].append(r)
    always = [rs for rs in starts.values() if len(rs) >= 0.85 * len(looks) >= 0.85 * 6 * STEP_FPS]
    for rs in always:
        x0, end = min(r.x0 for r in rs) - 2, float(np.percentile([r.x1 for r in rs], 10)) + 2
        base, cap = float(np.median([r.base for r in rs])), float(np.median([r.cap for r in rs]))
        out = []
        for t, rows in looks:
            left = []
            for r in rows:
                if abs(r.base - base) > 0.5 * cap:
                    left.append(r)
                elif len(own := [c for c in r.letters if not x0 <= c.x + c.w / 2 <= end]) >= L.LEAST:
                    left.append(L.Row(own, r.light))
            out.append((t, left))
        looks = out
    return looks, len(always)


def without_marks(tracks: list[Track], looks: int, side: int) -> tuple[list[Track], int]:
    """The tracks without text that never moves away, and how many places such text has."""
    cells: dict[tuple[int, int], list[Track]] = collections.defaultdict(list)
    for k in tracks:
        r = k.row
        cells[round(r.x0 / side / 0.03), round(r.base / side / 0.03)].append(k)
    marks = []
    for near in cells.values():
        long = sum(len(k.seen) for k in near) >= MARK * looks
        # captions set flush left start in one place too, but their lines are of many lengths
        ends = [k.row.x1 for k in near]
        if long and looks >= 6 * STEP_FPS and max(ends) - min(ends) <= 0.08 * side:
            marks.append(near)
    gone = {id(k) for near in marks for k in near}
    return [k for k in tracks if id(k) not in gone], len(marks)


def _ink(k: Track) -> Rgb:
    return mean_colour([c.rgb for c in k.row.letters])


def written(tracks: list[Track]) -> list[Track]:
    """The tracks that are writing. A busy picture is full of rows of three or four shapes; a line of words is worth many of
    those, and a short word beside it ("of", "to") has its colour. Where there are only short rows, they are words if they
    follow each other on one line in one colour, as captions of one word at a time do."""
    worth = {id(k): L.worth(k.row) for k in tracks}
    strong = [k for k in tracks if worth[id(k)] >= WORDS]
    if strong:
        most = float(np.percentile([worth[id(k)] for k in strong], 75))
        strong = [k for k in strong if worth[id(k)] >= 0.25 * most]
        inks = {id(k): _ink(k) for k in strong}

        def beside(k: Track) -> bool:
            for o in strong:
                cap = max(k.row.cap, o.row.cap)
                if (
                    min(k.t1, o.t1) - max(k.t0, o.t0) >= 0.5 * (k.t1 - k.t0)
                    and 0.25 <= k.row.cap / o.row.cap <= 4
                    and 0.6 * cap <= abs(k.row.base - o.row.base) <= 2.6 * cap
                    and k.row.light == o.row.light
                    and apart(_ink(k), inks[id(o)]) <= NEAR
                ):
                    return True
            return False

        return [k for k in tracks if id(k) in inks or (worth[id(k)] >= 1 and beside(k))]
    some = [k for k in tracks if worth[id(k)] >= 1.2 and k.t1 - k.t0 < 2]
    best: list[Track] = []
    for k in some:
        ink = _ink(k)
        like = [
            o
            for o in some
            if abs(o.row.base - k.row.base) <= 0.3 * k.row.cap
            and 0.8 <= o.row.cap / k.row.cap <= 1.25
            and apart(_ink(o), ink) <= NEAR
        ]
        best = max(best, like, key=len)
    apart_in_time = sorted(best, key=lambda k: k.t0)
    turns = sum(1 for a, b in zip(apart_in_time, apart_in_time[1:]) if b.t0 >= a.t1 - 0.01)
    return best if turns >= 3 and turns >= 0.6 * (len(best) - 1) else []


def phrases_of(tracks: list[Track]) -> list[Phrase]:
    out: list[Phrase] = []
    for k in sorted(tracks, key=lambda k: k.t0):
        for p in reversed(out):
            both = min(p.t1, k.t1) - max(p.t0, k.t0)
            cap = max(k.row.cap, *(o.row.cap for o in p.tracks))
            close = min(abs(k.row.base - o.row.base) for o in p.tracks) <= 3.2 * cap
            if both >= 0.5 * min(k.t1 - k.t0, p.t1 - p.t0) and both > 0 and close:
                p.tracks.append(k)
                break
        else:
            out.append(Phrase([k]))
    return out


# ------------------------------------------------------------------------------------------------ colours
def lab(c: Rgb) -> np.ndarray:
    one = np.float32([[c]]) / 255
    return cv2.cvtColor(one, cv2.COLOR_RGB2LAB)[0, 0]


def apart(a: Rgb, b: Rgb) -> float:
    return float(np.linalg.norm(lab(a) - lab(b)))


def hexed(c: Rgb) -> str:
    return "#" + "".join(f"{round(min(255.0, max(0.0, v))):02x}" for v in c)


def rgb_of(h: str) -> Rgb:
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def clusters(cs: list[Rgb]) -> list[list[int]]:
    """Colours that a viewer takes for one, the most common first (indices into ``cs``)."""
    groups: list[tuple[np.ndarray, list[int]]] = []
    ls = [lab(c) for c in cs]
    for i, c in enumerate(ls):
        near = min(groups, key=lambda g: float(np.linalg.norm(g[0] - c)), default=None)
        if near is not None and np.linalg.norm(near[0] - c) <= NEAR:
            near[1].append(i)
        else:
            groups.append((c, [i]))
    return sorted((g[1] for g in groups), key=len, reverse=True)


def mean_colour(cs: list[Rgb]) -> Rgb:
    a = np.median(np.array(cs), axis=0)
    return float(a[0]), float(a[1]), float(a[2])


def _faded(c: Rgb, ink: Rgb, ground: Rgb) -> bool:
    """Ink on its way in or out, or mixed with the ground at an edge: it lies between the two."""
    a, b, p = lab(ink), lab(ground), lab(c)
    way = a - b
    k = float(np.dot(p - b, way) / max(1e-6, float(np.dot(way, way))))
    return -0.05 <= k <= 1.0 and float(np.linalg.norm(b + k * way - p)) <= 14


def _around(rgb: np.ndarray, r: L.Row) -> dict:
    """What lies round the letters: right at them, a little away, and well above and below the row."""
    h, w = rgb.shape[:2]
    cap = r.cap
    y0, y1 = max(0, round(r.base - 2.9 * cap)), min(h, round(r.base + 2.0 * cap))
    x0, x1 = max(0, round(r.x0 - 1.2 * cap)), min(w, round(r.x1 + 1.2 * cap))
    part = rgb[y0:y1, x0:x1]
    on = np.zeros(part.shape[:2], np.uint8)
    for c in r.letters:
        a, b = max(0, y0 - c.y), max(0, x0 - c.x)  # a letter far larger than its row reaches out of this part
        m = c.mask[a : max(a, y1 - c.y), b : max(b, x1 - c.x)]
        y, x = max(0, c.y - y0), max(0, c.x - x0)
        on[y : y + m.shape[0], x : x + m.shape[1]] |= m.astype(np.uint8)
    far = cv2.distanceTransform(1 - on, cv2.DIST_L2, 5)
    gray = cv2.cvtColor(part, cv2.COLOR_RGB2GRAY).astype(np.float32)
    inrow = np.zeros(on.shape, bool)
    inrow[
        max(0, round(r.base - 1.35 * cap) - y0) : round(r.base + 0.32 * cap) - y0,
        round(r.x0 - 0.3 * cap) - x0 : round(r.x1 + 0.3 * cap) - x0,
    ] = True
    steps = np.arange(1.5, max(4.0, 0.5 * cap), 1.0)
    line = [float(np.median(v)) if len(v := gray[inrow & (far >= d - 0.6) & (far < d + 0.6)]) > 8 else np.nan for d in steps]
    away = inrow & (far >= 0.3 * cap)
    out = np.zeros(on.shape, bool)
    out[: max(1, round(0.75 * cap))] = True
    out[-max(1, round(0.6 * cap)) :] = True
    return {
        "line": line,
        "step": float(1.0 / cap),
        "away": float(np.median(gray[away])) if away.sum() > 30 else None,
        "even": float(gray[away].std()) if away.sum() > 30 else None,
        "out": float(np.median(gray[out])),
        "behind": mean_colour([tuple(v) for v in part[away][::7]]) if away.sum() > 30 else None,
        "light": r.light,
    }


def outline_of(ps: list[dict]) -> tuple[float, float, int]:
    """(the outline's width as a share of a capital, how sure, how many rows could tell)."""
    widths = []
    for p in ps:
        ln, away = p["line"], p["away"]
        if away is None or not p["light"] or away < 62 or len(ln) < 4:
            continue  # over a dark picture a dark outline does not show
        near = np.nanmin(ln[: max(2, len(ln) // 2)])
        if not away - near > max(30.0, 0.4 * away):
            widths.append(0.0)
            continue
        half = (away + near) / 2
        low = int(np.nanargmin(ln))
        end = next((k for k in range(low, len(ln)) if ln[k] > half), len(ln))
        widths.append((end + 1.0) * p["step"])
    if not widths:
        return 0.0, 0.3, 0
    has = [v for v in widths if v > 0]
    share = max(len(has), len(widths) - len(has)) / len(widths)
    value = float(np.median(has)) if len(has) * 2 > len(widths) else 0.0
    return round(min(0.4, value), 3), share * min(1.0, (len(widths) + 2) / 5), len(widths)


def box_of(ps: list[dict]) -> tuple[float, float, int]:
    """(the opacity of a dark box behind the text, how sure, how many rows could tell)."""
    seen = []
    for p in ps:
        if p["away"] is None or not p["light"] or p["out"] < 45:
            continue
        flat = p["even"] < 0.35 * p["out"] and p["away"] < 0.8 * p["out"]
        seen.append(min(1.0, 1 - p["away"] / p["out"]) if flat else 0.0)
    if not seen:
        return 0.0, 0.3, 0
    has = [v for v in seen if v > 0.2]
    share = max(len(has), len(seen) - len(has)) / len(seen)
    return round(float(np.median(has)), 2) if len(has) * 2 > len(seen) else 0.0, share * min(1.0, (len(seen) + 2) / 5), len(seen)


# ------------------------------------------------------------------------------------------------ how text comes in
def entrance_of(v: Video, p: Phrase, size: tuple[int, int]) -> str | None:
    """none, fade, pop, rise or words; None when it cannot be seen (a cut, or the words were there before)."""
    rows = p.rows
    start = p.t0 - 1.6 / STEP_FPS
    if start < 0:
        return None
    pics = v.frames(start, min(p.t1, p.t0 + 2.2), None, size)
    if len(pics) < 8:
        return None
    # in the strongest (weakest) channel, so that a word does not seem to leave when it takes the second colour
    levels = {q: [(f.max(axis=2) if q else f.min(axis=2)).astype(np.float32) for f in pics] for q in {r.light for r in rows}}
    marks = [(q, c, *_core_and_ring(c, r, size)) for q, r in enumerate(rows) for c in r.letters]
    here = np.array(
        [[_stands(g, c, core, ring) for g in levels[rows[q].light]] for q, c, core, ring in marks]
    )  # letters x frames
    sign = np.array([1.0 if rows[q].light else -1.0 for q, *_ in marks])
    here *= sign[:, None]
    end = np.median(here[:, -max(3, len(pics) // 6) :], axis=1)
    ok = end > 25
    if ok.sum() < 3:
        return None
    here = here[ok] / end[ok][:, None]
    order = np.argsort([marks[i][0] * 1e5 + marks[i][1].x for i in np.nonzero(ok)[0]])
    here = np.clip(here[order], 0, 1.3)
    if float(np.median(here[:, 0])) > 0.6:
        return None
    on = np.array([_onset(row) for row in here])
    n = len(on)
    spread = (np.percentile(on, 88) - np.percentile(on, 12)) / v.fps
    if spread >= 0.22 and n >= 6 and float(np.corrcoef(np.argsort(np.argsort(on, kind="stable")), np.arange(n))[0, 1]) > 0.75:
        return "words"
    whole = np.median(here, axis=0)
    first = int(np.argmax(whole > 0.12))
    last = int(np.argmax(whole > 0.85))
    if last - first <= 1 and not _elsewhere(pics, max(0, first - 3), last, rows, v.fps):
        return "none"
    return _elsewhere(pics, max(0, first - round(0.25 * v.fps)), last, rows, v.fps) or "fade"


def _core_and_ring(c: L.Letter, r: L.Row, size: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    pad = max(2, round(0.16 * r.cap))
    m = np.pad(c.mask, pad).astype(np.uint8)
    deep = cv2.distanceTransform(m, cv2.DIST_L2, 3)
    away = cv2.distanceTransform(1 - m, cv2.DIST_L2, 3)
    return deep >= 0.6 * deep.max(), (away > 0.35 * pad) & (away <= pad)


def _stands(g: np.ndarray, c: L.Letter, core: np.ndarray, ring: np.ndarray) -> float:
    pad = (core.shape[0] - c.h) // 2
    y, x = c.y - pad, c.x - pad
    a, b = max(0, -y), max(0, -x)
    part = g[max(0, y) : y + core.shape[0], max(0, x) : x + core.shape[1]]
    k, m = core[a : a + part.shape[0], b : b + part.shape[1]], ring[a : a + part.shape[0], b : b + part.shape[1]]
    return float(np.median(part[k])) - float(np.median(part[m])) if k.any() and m.any() else 0.0


def _onset(row: np.ndarray) -> int:
    """The frame from which a letter stays."""
    low = np.nonzero(row < 0.5)[0]
    return int(low[-1]) + 1 if len(low) else 0


def _elsewhere(pics: np.ndarray, a: int, b: int, rows: list[L.Row], fps: float) -> str | None:
    """While it comes in: is the text smaller (pop) or lower (rise) than where it ends?"""
    r = max(rows, key=lambda r: len(r.letters))
    votes = []
    for f in range(a, min(b + 1, len(pics))):
        for q in L.rows(pics[f]):
            over = min(q.x1, r.x1) - max(q.x0, r.x0)
            if over < 0.5 * (q.x1 - q.x0) or abs(q.base - r.base) > 1.6 * r.cap or not 0.35 <= q.cap / r.cap <= 1.3:
                continue
            wide = (q.x1 - q.x0) / max(1, r.x1 - r.x0)
            same = len(q.letters) >= 0.75 * len(r.letters)
            if (
                same
                and q.cap < 0.92 * r.cap
                and abs(wide - q.cap / r.cap) < 0.08
                and abs((q.x0 + q.x1) - (r.x0 + r.x1)) < 0.12 * (r.x1 - r.x0)
            ):
                votes.append("pop")
            elif q.base - r.base > 0.1 * r.cap and wide > 0.75:
                votes.append("rise")
    return max(set(votes), key=votes.count) if votes else None


# ------------------------------------------------------------------------------------------------ frame and pictures
def bars_of(pics: list[np.ndarray]) -> tuple[float, float]:
    """Black at the top and bottom, and at the sides, in every look: shares of the height and width, per edge."""
    top = np.max([p.max(axis=2) for p in pics], axis=0)

    def edge(lines: np.ndarray) -> int:
        dark = np.percentile(lines, 98, axis=1) < 26
        return int(np.argmin(dark)) if not dark.all() else 0

    h, w = top.shape
    across, down = min(edge(top), edge(top[::-1])) / h, min(edge(top.T), edge(top.T[::-1])) / w
    return tuple(round(v, 3) if v >= 0.02 else 0.0 for v in (across, down))  # type: ignore[return-value]


def flat_colour(pic: np.ndarray) -> Rgb | None:
    """The one colour most of a drawn picture is in; None for a filmed one."""
    small = cv2.resize(pic, (96, 54), interpolation=cv2.INTER_AREA).reshape(-1, 3)
    keys = (small // 12).astype(np.int32)
    code = keys[:, 0] * 10000 + keys[:, 1] * 100 + keys[:, 2]
    top = np.bincount(code).argmax()
    colour = np.median(small[code == top], axis=0)
    near = np.abs(small.astype(np.int16) - colour).max(axis=1) <= 9
    if near.mean() < DRAWN or colour.max() < 6:
        return None
    return float(colour[0]), float(colour[1]), float(colour[2])


def pushes_of(v: Video, changes: list[float]) -> int:
    """Shots the camera slowly goes in or out of."""
    edges = [0.0, *changes, v.seconds]
    shots = [(a, b) for a, b in zip(edges, edges[1:]) if b - a >= 1.5]
    n = 0
    for a, b in shots[:: max(1, len(shots) // 12)]:
        x, y = (
            v.still(a + 0.3, (480, round(480 * v.size[1] / v.size[0] / 2) * 2)),
            v.still(b - 0.4, (480, round(480 * v.size[1] / v.size[0] / 2) * 2)),
        )
        if x is None or y is None:
            continue
        s = rhythm.zoom_scale(cv2.cvtColor(x, cv2.COLOR_RGB2GRAY), cv2.cvtColor(y, cv2.COLOR_RGB2GRAY))
        n += s is not None and 1.025 <= max(s, 1 / s) <= 1.8
    return round(n * max(1, len(shots) // 12))


# ------------------------------------------------------------------------------------------------ all of it
def _most(vals: list[Any]) -> tuple[Any, float]:
    top, n = collections.Counter(vals).most_common(1)[0]
    return top, n / len(vals)


def _enough(n: int, full: int = 4) -> float:
    return min(1.0, (n + 1) / (full + 1))


def _put(out: dict, name: str, value: Any, sure: float, at: list[float] | None = None, seen: str = "") -> None:
    out[name] = {
        "value": value,
        "sure": round(max(0.0, min(1.0, sure)), 2),
        "at": [round(t, 1) for t in (at or [])[:3]],
        "seen": seen,
    }


def read(path: str | Path) -> dict:
    """The reading of one video: ``{schema, seconds, size, phrases, values}``."""
    v = Video.open(Path(path))
    size = v.scaled(SIDE)
    side = min(size)
    looks: list[tuple[float, list[L.Row]]] = []
    pics: list[np.ndarray] = []
    flats: list[tuple[float, Rgb | None]] = []
    pool = ThreadPoolExecutor(4)
    more: dict[str, dict] = {}
    moving = pool.submit(_moves, more, v)
    for a, b in v.windows():
        got = v.frames(a, b, STEP_FPS, size)
        for k, (pic, rows) in enumerate(zip(got, pool.map(L.rows, got))):
            t = a + k / STEP_FPS
            looks.append((t, rows))
            if k % round(STEP_FPS) == 0:
                pics.append(pic)
                flats.append((t, flat_colour(pic)))
    if not pics:
        from ..contract import RushesError  # noqa: PLC0415

        raise RushesError("usage", "no picture of this video can be read", fix="save it as an MP4 and try again")
    looks, clocks = without_clock(looks, side)
    tracks, marks = without_marks(tracks_of(looks), len(looks), side)
    found = phrases_of(written(tracks))
    out: dict[str, dict] = {}
    _frame(out, v, pics, flats)
    _text(out, v, found, size, len(looks), pool)
    moving.result()
    out |= more
    pool.shutdown()
    _soften(out)
    for name, (value, sure, seen) in sound.read(v, out).items():
        _put(out, name, value, sure, [], seen)
    return {
        "schema": SCHEMA,
        "seconds": round(v.seconds, 1),
        "size": list(v.size),
        "phrases": len(found),
        "marks": marks + clocks,
        "values": out,
    }


# how thick strokes have to be, in widths of their own edge, to be half and fully sure of a value
NEEDS = {
    "text.serif": (1.2, 2.2), "text.big.serif": (1.2, 2.2), "text.narrow": (0.8, 1.6), "text.outline": (1.4, 2.6),
    "colour.ink": (1.5, 2.5), "colour.accent": (1.5, 2.5), "colour.job": (1.0, 2.0), "text.entrance": (0.8, 1.8),
}  # fmt: skip


def _soften(out: dict) -> None:
    """Lower how sure a value is where the letters are too small or too soft for it."""
    if "text.solid" not in out:
        return
    solid = out["text.solid"]["value"]
    for name, (half, full) in NEEDS.items():
        if name in out:
            out[name]["sure"] = round(out[name]["sure"] * min(1.0, max(0.2, 0.5 + 0.5 * (solid - half) / (full - half))), 2)


def _frame(out: dict, v: Video, pics: list[np.ndarray], flats: list[tuple[float, Rgb | None]]) -> None:
    w, h = v.size
    _put(out, "frame.shape", round(w / h, 3), 1.0, [], f"{w} x {h}")
    across, down = bars_of(pics)
    dark = [c for _, c in flats if c is not None and max(c) < 40]
    if len(dark) > 0.3 * len(flats):  # on a dark drawn ground nobody can tell a bar
        across = down = 0.0
    _put(
        out,
        "frame.bars",
        across or down,
        _enough(len(pics), 5),
        [0.0] if across or down else [],
        "in every picture" if across or down else "",
    )
    drawn = [(t, c) for t, c in flats if c is not None]
    share = len(drawn) / len(flats)
    _put(
        out,
        "picture.drawn",
        round(share, 2),
        _enough(len(flats), 8),
        [t for t, _ in drawn],
        f"{round(100 * share)} % of the video",
    )
    if drawn:
        groups = clusters([c for _, c in drawn])
        mine = [drawn[i] for i in groups[0]]
        _put(
            out,
            "colour.paper",
            hexed(mean_colour([c for _, c in mine])),
            len(mine) / len(drawn) * _enough(len(mine), 3),
            [t for t, _ in mine],
            f"behind {len(mine)} of {len(drawn)} drawn pictures",
        )


def _text(out: dict, v: Video, found: list[Phrase], size: tuple[int, int], looks: int, pool: ThreadPoolExecutor) -> None:
    n = len(found)
    if not n:
        _put(out, "text.kind", "none", _enough(looks, 40), [], "no text was found")
        return
    height, times = size[1], [p.full for p in found]
    cover = sum(p.t1 - p.t0 + 1 / STEP_FPS for p in found) / max(1e-6, looks / STEP_FPS)
    # captions stand on one line; large type looks for its place
    bases = [p.rows[-1].base / height for p in found]
    y = max(bases, key=lambda b: sum(abs(b - o) <= STEADY / 2 for o in bases))
    steady = [p for p, b in zip(found, bases) if abs(b - y) <= STEADY]
    ratios = [max(r.cap for r in p.rows) / min(r.cap for r in p.rows) for p in found]
    mixed = sum(k >= 1.45 for k in ratios) / n
    share = len(steady) / n
    large = share < 0.55 or mixed >= 0.5
    enough = _enough(n)
    clear = max(1 - share, mixed) if large else share * (1 - mixed)
    _put(out, "text.kind", "large" if large else "captions", (0.45 + 0.55 * clear) * enough, times, f"{n} phrases")
    use = found if large else steady
    m = len(use)
    _put(out, "text.cover", round(min(1.0, cover), 2), enough, times, f"{round(100 * min(1.0, cover))} % of the video")

    close = v.scaled(CLOSE)
    up = close[1] / size[1]
    picked = [use[i] for i in sorted({round(k * (m - 1) / max(1, min(CLOSER, m) - 1)) for k in range(min(CLOSER, m))})]
    for p in picked:
        for t in (p.full, (p.t0 + 2 * p.full) / 3) if p.t1 - p.t0 > 0.7 else (p.full,):
            pic = v.still(t, close)
            if pic is None:
                continue
            gray = cv2.cvtColor(pic, cv2.COLOR_RGB2GRAY)
            top = max(r.cap for r in p.rows)
            for r in L.rows(pic):
                own = [c for c in r.letters if any(o.x0 - o.cap <= c.x / up <= o.x1 + o.cap for o in p.rows)]
                if len(own) < L.LEAST:
                    continue
                r = L.Row(own, r.light) if len(own) < len(r.letters) else r
                if not any(
                    r.light == o.light
                    and abs(r.base / up - o.base) <= 0.3 * o.cap
                    and 0.75 <= r.cap / up / o.cap <= 1.3
                    and min(r.x1 / up, o.x1) > max(r.x0 / up, o.x0)
                    for o in p.rows
                ):
                    continue
                big = r.cap / up >= 0.8 * top and len(p.rows) > 1 and top >= 1.45 * min(o.cap for o in p.rows)
                p.caps.append(r.cap / close[1])
                p.colours += [(c.rgb, big) for c in r.letters]
                p.around.append(_around(pic, r))
                p.solid.append(L.solid(pic, r))
                if t == p.full and (s := L.shape(gray, r)):
                    p.shapes.append((r, s))
    _face(out, picked, large)
    solid = float(np.median([s for p in picked for s in p.solid] or [0.0]))
    out["text.solid"] = {"value": round(solid, 2), "sure": 1.0, "at": [], "seen": "strokes against the softness of their edges"}
    _colours(out, picked, use, large, size)
    _place(out, use, size, large, y)
    some = picked[:: max(1, len(picked) // 8)][:8]
    came = [(p.full, e) for p, e in zip(some, pool.map(lambda p: entrance_of(v, p, size), some)) if e]
    if came:
        how, agree = _most([e for _, e in came])
        _put(
            out,
            "text.entrance",
            how,
            agree * _enough(len(came), 3),
            [t for t, e in came if e == how],
            f"{round(agree * len(came))} of {len(came)} phrases",
        )
    else:
        _put(out, "text.entrance", "none", 0.2, [], "never seen coming in")


def _face(out: dict, picked: list[Phrase], large: bool) -> None:
    rows = [(p.full, r, s, r.cap >= 0.8 * max(o.cap for o in p.rows)) for p in picked for r, s in p.shapes]
    if not rows:
        _put(out, "text.serif", False, 0.2, [], "the letters are too small to tell")
        return
    split = _split([r.cap for _, r, _, _ in rows]) if large else None
    for name, mine in (
        ("text", [x for x in rows if split is None or x[1].cap < split]),
        ("text.big", [x for x in rows if split and x[1].cap >= split]),
    ):
        if not mine:
            continue
        s = L.mean([x[2] for x in mine])
        assert s is not None
        k, at, seen = _enough(len(mine), 3), [x[0] for x in mine], f"{len(mine)} lines"
        lone = [x[2].serif > 0 for x in mine]
        serif = s.serif > 0
        margin = min(1.0, abs(s.serif) / 0.1)
        _put(out, f"{name}.serif", serif, (0.5 + 0.5 * margin) * (lone.count(serif) / len(lone)) * k, at, seen)
        _put(out, f"{name}.bold", s.pen >= BOLD_FROM, (0.55 + 0.45 * min(1.0, abs(s.pen - BOLD_FROM) / 0.03)) * k, at, seen)
        _put(out, f"{name}.pen", round(s.pen, 3), k, at, seen)
        _put(out, f"{name}.italic", s.slant >= 6, (0.95 if s.slant >= 8 or s.slant <= 3 else 0.6) * k, at, seen)
        _put(
            out,
            f"{name}.narrow",
            s.wide <= NARROW and s.pen >= BOLD_FROM,
            (0.6 + 0.4 * min(1.0, abs(s.wide - NARROW) / 0.06)) * k,
            at,
            seen,
        )
    # small letters are lower than capitals; a line in capitals has one height
    small = [sum(0.5 < v / r.cap < 0.87 for v in r.rises) / len(r.rises) for _, r, _, _ in rows if len(r.letters) >= 5]
    if small:
        upper = [s < 0.12 for s in small]
        is_upper, agree = _most(upper)
        _put(
            out,
            "text.upper",
            is_upper,
            agree * _enough(len(small), 3),
            [x[0] for x in rows],
            f"{round(agree * len(small))} of {len(small)} lines",
        )


def _split(caps: list[float]) -> float | None:
    """The height between running words and the large ones, when there are both."""
    s = sorted(caps)
    gaps = [(b / a, (a * b) ** 0.5) for a, b in zip(s, s[1:])]
    best = max(gaps, default=(1.0, 0.0))
    return best[1] if best[0] >= 1.22 or s[-1] >= 1.6 * s[0] else None


def _colours(out: dict, picked: list[Phrase], use: list[Phrase], large: bool, size: tuple[int, int]) -> None:
    all_ = [(c, big, k) for k, p in enumerate(picked) for c, big in p.colours]
    if not all_:
        _put(out, "colour.ink", "#ffffff", 0.2, [], "the letters are too small to tell")
        return
    groups = clusters([c for c, _, _ in all_])
    if large and any(not big for _, big, _ in all_):  # the running words say what the ink is, however long the large word
        groups.sort(key=lambda g: -sum(not all_[i][1] for i in g))
    at = [p.full for p in picked]
    ink = mean_colour([all_[i][0] for i in groups[0]])
    share = len(groups[0]) / len(all_)
    _put(
        out,
        "colour.ink",
        hexed(ink),
        min(1.0, share + 0.35) * _enough(len(picked), 3),
        at,
        f"{round(100 * share)} % of the letters",
    )
    second = None
    behind = [a["behind"] for p in picked for a in p.around if a["behind"] is not None]
    back = mean_colour([behind[i] for i in clusters(behind)[0]]) if behind else None
    for g in groups[1:]:
        if back is not None and _faded(mean_colour([all_[i][0] for i in g]), ink, back):
            continue
        where = {all_[i][2] for i in g}
        if len(g) >= 0.04 * len(all_) and len(where) >= max(2, 0.25 * len(picked)):
            second = (g, where)
            break
    if second:
        g, where = second
        accent = mean_colour([all_[i][0] for i in g])
        on_big = sum(all_[i][1] for i in g) / len(g)
        moves = sum(_runs_along(p, accent, ink) for p in use) / len(use)
        job = "word" if large and on_big > 0.6 else "spoken" if moves >= 0.4 else "word"
        sure = min(1.0, 0.45 + len(where) / len(picked)) * _enough(len(where), 3)
        _put(
            out,
            "colour.accent",
            hexed(accent),
            sure,
            [picked[k].full for k in sorted(where)],
            f"{len(where)} of {len(picked)} phrases",
        )
        _put(
            out,
            "colour.job",
            job,
            sure * (1.0 if job == "spoken" or moves < 0.15 else 0.6),
            [picked[k].full for k in sorted(where)],
            "",
        )
    else:
        stray = 1 - share
        _put(out, "colour.accent", "", (1 - 1.5 * stray) * _enough(len(picked), 3), at, "every word has one colour")
        _put(out, "colour.job", "none", (1 - 1.5 * stray) * _enough(len(picked), 3), at, "")
    around = [a for p in picked for a in p.around]
    width, sure, told = outline_of(around)
    box, sure_box, told_box = box_of(around)
    if box:
        width, sure = 0.0, min(sure, 0.65)  # a box hides whether the letters have an outline too
    _put(out, "text.outline", width, sure, at, f"{told} lines could tell")
    _put(out, "text.box", box, sure_box, at, f"{told_box} lines could tell")
    if behind:
        g = clusters(behind)[0]
        _put(
            out,
            "colour.ground",
            hexed(mean_colour([behind[i] for i in g])),
            len(g) / len(behind) * _enough(len(behind), 3),
            at,
            f"behind {len(g)} of {len(behind)} lines",
        )


def _runs_along(p: Phrase, accent: Rgb, ink: Rgb) -> bool:
    """Whether the accent goes from word to word while the phrase stands."""
    spots = []
    for k in p.tracks:
        for _, r in k.seen:
            mine = [c.x + c.w / 2 for c in r.letters if apart(c.rgb, accent) < apart(c.rgb, ink)]
            if 0 < len(mine) < 0.8 * len(r.letters):
                spots.append((r.base, statistics.median(mine)))
    return len({round(x / max(1.0, 1.5 * p.rows[0].cap)) for _, x in spots}) >= 2


def _place(out: dict, use: list[Phrase], size: tuple[int, int], large: bool, y: float) -> None:
    w, h = size
    n, at = len(use), [p.full for p in use]
    enough = _enough(n)
    caps = [min(p.caps) for p in use if p.caps] or [min(r.cap for r in p.rows) / h for p in use]
    spread = float(np.std(caps) / np.mean(caps))
    _put(
        out,
        "text.size",
        round(float(np.median(caps)), 4),
        max(0.3, 1 - 2 * spread) * enough,
        at,
        f"{round(100 * float(np.median(caps)), 1)} % of the height",
    )
    tops = [max(r.cap for r in p.rows) / min(r.cap for r in p.rows) for p in use]
    if large:
        _put(out, "text.ratio", round(float(np.median(tops)), 2), enough * 0.9, at, "")
    mids = [(min(r.x0 for r in p.rows) + max(r.x1 for r in p.rows)) / 2 / w for p in use]
    sides = ["left" if m < 0.42 else "right" if m > 0.58 else "middle" for m in mids]
    side, agree = _most(sides)
    _put(
        out,
        "text.side",
        side if agree >= 0.75 else "both",
        max(agree, 1 - agree) * enough if agree >= 0.75 else 0.8 * enough,
        at,
        "",
    )
    if not large:
        off = [abs(p.rows[-1].base / h - y) for p in use]
        _put(
            out,
            "text.y",
            round(float(np.median([p.rows[-1].base / h for p in use])), 3),
            (1 - 4 * float(np.mean(off))) * enough,
            at,
            f"{n} phrases",
        )
        lines, agree = _most([len(p.rows) for p in use])
        _put(out, "text.lines", lines, agree * enough, at, "")
        chars = [max(len(r.letters) + r.words - 1 for r in p.rows) for p in use]
        _put(out, "text.chars", int(np.percentile(chars, 85)), 0.85 * enough, at, "")
        one = [sum(r.words for r in p.rows) == 1 and p.t1 - p.t0 < 1.2 for p in use]
        single, agree = _most(one)
        _put(out, "text.single", single, agree * enough, at, "")


def _moves(out: dict, v: Video) -> None:
    changes = [t for t in rhythm.shot_changes(v.path) if 0 < t < v.seconds]
    m = {**rhythm.rhythm(changes, v.seconds), "zooms_per_min": round(rhythm.zooms(v.path, changes) * 60 / v.seconds, 3)}
    whole = _enough(int(v.seconds), 15)
    seen = f"{len(changes) + 1} shot{'s' if changes else ''}"
    for name in ("cuts_per_min", "mean_piece_s", "zooms_per_min"):
        _put(out, f"rhythm.{name}", m[name] or 0.0, whole, changes, seen)
    pushes = pushes_of(v, changes)
    _put(out, "rhythm.pushes_per_min", round(pushes * 60 / v.seconds, 1), 0.8 * whole, [], f"{pushes} slow moves in or out")
    out["rhythm.cuts_per_min"]["changes"] = [round(t, 2) for t in changes]
