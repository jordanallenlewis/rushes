"""Read the look of one finished video: text, colours with their job, frame, camera, rhythm and sound, each with how sure.

``read`` returns numbers and words only. Every value carries ``sure`` (0..1), the times it was seen at and in how many
places; under ``SURE`` it is a question for the person, never a setting (`rushes.look.propose`).

Invariants:
- Nothing but numbers leaves here: no picture, no sound, no file name. Test: tests/test_look_read.py::test_a_reading_holds_no_trace_of_the_video
- Text that stays in one place for most of the video (a clock, a logo's name) is not the look of its captions.
  Test: tests/test_look_read.py::test_a_clock_in_the_footage_is_no_caption
- A video without text says so and guesses no letters. Test: tests/test_look_read.py::test_a_video_without_text_guesses_nothing
- That there are no words is only sure where nothing like them was seen to come, stand and go, in whatever script.
  Test: tests/test_look_scripts.py::test_captions_in_other_scripts_are_never_surely_none
"""

from __future__ import annotations

import collections
import functools
import statistics
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from . import letters as L
from . import passing, picture, shots, sound
from .frames import CLOSE, SIDE, STEP_FPS, Video

SCHEMA = "rushes.look/1"
SURE = 0.7  # under this a value is asked
CLOSER = 14  # phrases looked at closely
SAME = 10  # levels: two looks with no point further apart are one picture
WORDS = 5.0  # good letters that make a row writing by itself
MARK = 0.5  # text in one place for this share of the looks belongs to the footage or is a mark
STEADY = 0.035  # captions stand on one line: their baselines differ by less, share of the height
NEAR = 26.0  # two colours closer than this (CIE76) are one
BOLD_FROM = 0.16  # an upright stroke, share of a capital's height
NARROW = 0.56  # letters no wider than this share of a capital's height: a condensed poster face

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
    bare: list[bool] = field(default_factory=list)  # for each of them: it has the colour of the picture right over or under it
    when: list[float] = field(default_factory=list)  # and when it was looked at
    spots: list[float] = field(default_factory=list)  # where it stands, in heights of a capital
    wide: list[bool] = field(default_factory=list)  # for each of them: wider than a letter can be
    around: list[dict] = field(default_factory=list)
    solid: list[float] = field(default_factory=list)  # the pen of each row, in widths of its letters' edge
    fine: list[float] = field(default_factory=list)  # and the height of its capitals
    edge: list[float] = field(default_factory=list)  # that edge, px
    caps: list[float] = field(default_factory=list)  # heights of its rows, share of the picture's

    @property
    def t0(self) -> float:
        return min(t.t0 for t in self.tracks)

    @property
    def t1(self) -> float:
        return max(t.t1 for t in self.tracks)

    @functools.cached_property
    def rows(self) -> list[L.Row]:
        """Its lines. A word that is hard to see leaves two rows on one line: they are one."""
        out: list[L.Row] = []
        for r in sorted((t.row for t in self.tracks), key=lambda r: r.base):
            o = out[-1] if out else None
            if o and o.light == r.light and abs(o.base - r.base) <= 0.3 * min(o.cap, r.cap) and 0.7 <= o.cap / r.cap <= 1.43:
                both = min(o.x1, r.x1) - max(o.x0, r.x0)
                if both > 0.5 * min(o.x1 - o.x0, r.x1 - r.x0):  # the same words twice, cut out a little differently
                    out[-1] = max(o, r, key=lambda k: (k.x1 - k.x0, L.worth(k)))
                    continue
                new = [c for c in r.letters if not any(abs(c.x - q.x) < 0.3 * r.cap for q in o.letters)]
                out[-1] = L.Row(sorted(o.letters + new, key=lambda c: c.x), r.light)
            else:
                out.append(r)
        return out

    @property
    def plain(self) -> list[L.Row]:
        """Its lines in the size of the longest one: what a caption is made of, without a sign in the picture under it."""
        main = max(self.rows, key=L.worth)
        return [r for r in self.rows if 0.75 <= r.cap / main.cap <= 1.34 and L.worth(r) >= 0.2 * L.worth(main)]

    @property
    def full(self) -> float:
        """A moment at which all of it stands."""
        a, b = max(t.t0 for t in self.tracks), min(t.t1 for t in self.tracks)
        return (a + 2 * b) / 3 if b > a else (self.t0 + 2 * self.t1) / 3


def _near(a: L.Row, b: L.Row) -> bool:
    return abs(a.base - b.base) <= 0.5 * b.cap and 0.7 <= a.cap / b.cap <= 1.43


def _goes_on(a: L.Row, b: L.Row) -> bool:
    """The same words a moment later: letters stay where they were, more may have come."""
    cap = max(a.cap, b.cap)
    if abs(a.base - b.base) > 0.25 * cap or min(a.cap, b.cap) < 0.72 * cap:
        return False
    few, many = sorted((a, b), key=lambda r: len(r.letters))
    at = np.array([c.x + c.w / 2 for c in many.letters])
    hit = sum(1 for c in few.letters if float(np.abs(at - c.x - c.w / 2).min()) <= 0.08 * cap + 0.6)
    return hit >= 0.7 * len(few.letters)


def _counts_on(a: L.Row, b: L.Row) -> bool:
    """A clock a moment later: as many figures, each about where one stood before."""
    if len(a.letters) != len(b.letters) or len(a.letters) > 12 or abs(a.cap - b.cap) > 0.2 * a.cap:
        return False
    return max(abs(x.x + x.w / 2 - y.x - y.w / 2) for x, y in zip(a.letters, b.letters)) <= 0.5 * a.cap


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


def _one_sign(rs: list[L.Row]) -> bool:
    """Whether rows that start in one place start with the same letters, or the figures of a clock. Captions set flush left all
    start in one place too, each with other words."""
    n = max(L.LEAST, int(np.percentile([len(r.letters) for r in rs], 10)))
    heads = [L.Row(r.letters[:n], r.light) for r in rs]
    # the last one that stood is not the first: over a video a sign stays and a caption does not
    some = [heads[k] for k in (len(heads) // 5, len(heads) // 2, 4 * len(heads) // 5)]
    return min(sum(_goes_on(a, b) or _counts_on(a, b) for b in heads) for a in some) >= 0.7 * len(heads)


def without_clock(looks: list[tuple[float, list[L.Row]]], side: int) -> tuple[list[tuple[float, list[L.Row]]], int]:
    """The looks without a row that is there all the time (a camera's clock), also where captions stand on one line with it."""
    starts: dict[tuple[int, int], list[L.Row]] = collections.defaultdict(list)
    for _, rows in looks:
        for r in rows:
            starts[round(r.x0 / side / 0.03), round(r.base / side / 0.03)].append(r)
    always = [rs for rs in starts.values() if len(rs) >= 0.85 * len(looks) >= 0.85 * 6 * STEP_FPS and _one_sign(rs)]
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
        first = max(near, key=lambda k: len(k.seen))
        # the same letters in the same place, not lines that only start and end alike
        same = [k for k in near if _goes_on(first.row, k.row) or _counts_on(first.row, k.row)]
        long = sum(len(k.seen) for k in same) >= MARK * looks
        if looks >= 6 * STEP_FPS and long:
            marks.append(same)
    gone = {id(k) for near in marks for k in near}
    return [k for k in tracks if id(k) not in gone], len(marks)


def _ink(k: Track) -> Rgb:
    return mean_colour([c.rgb for c in k.row.letters])


def _under(a: L.Row, b: L.Row) -> bool:
    off = abs(a.base - b.base)
    return 0.6 * min(a.cap, b.cap) <= off <= 2.6 * max(a.cap, b.cap) and min(a.x1, b.x1) > max(a.x0, b.x0)


def _next(a: L.Row, b: L.Row) -> bool:
    """Two pieces of one line."""
    return _near(a, b) and a.light == b.light and max(a.x0, b.x0) - min(a.x1, b.x1) <= 2.5 * a.cap


def _blocks(tracks: list[Track]) -> list[list[Track]]:
    """Rows close over each other that come and go at one time, two and more."""
    left, out = list(tracks), []
    while left:
        block, more = [left.pop()], True
        while more:
            more = [
                k
                for k in left
                for o in block
                if abs(k.t0 - o.t0) <= 0.45 and abs(k.t1 - o.t1) <= 0.45 and (_under(k.row, o.row) or _next(k.row, o.row))
            ][:1]
            block += more
            left = [k for k in left if not any(k is o for o in more)]
        if len(block) > 1:
            out.append(block)
    return out


def written(tracks: list[Track]) -> list[Track]:
    """The tracks that are writing. A busy picture is full of rows of three or four shapes; a line of words is worth many of
    those, and a short word beside it ("of", "to") has its colour. Where there are only short rows, they are words if they
    follow each other on one line in one colour, as captions of one word at a time do."""
    worth = {id(k): L.worth(k.row) for k in tracks}
    strong = [k for k in tracks if worth[id(k)] >= WORDS]
    for block in _blocks([k for k in tracks if worth[id(k)] >= 1 and L.share(k.row) >= 0.75]):
        if sum(worth[id(k)] for k in block) >= 1.2 * WORDS:  # short lines that come and go together, as large words do
            strong += [k for k in block if not any(k is o for o in strong)]
    if strong:
        most = float(np.percentile([worth[id(k)] for k in strong], 75))
        strong = [k for k in strong if worth[id(k)] >= min(0.25 * most, 1.0 if L.share(k.row) >= 0.75 else WORDS)]
        inks = {id(k): _ink(k) for k in strong}

        def beside(k: Track) -> bool:
            for o in strong:
                cap = max(k.row.cap, o.row.cap)
                if (
                    min(k.t1, o.t1) - max(k.t0, o.t0) >= 0.5 * (k.t1 - k.t0)
                    and 0.3 <= k.row.cap / o.row.cap <= 3.4
                    and min(k.row.x1, o.row.x1) > max(k.row.x0, o.row.x0)
                    and 0.6 * cap <= abs(k.row.base - o.row.base) <= 2.6 * cap
                    and k.row.light == o.row.light
                    and apart(_ink(k), inks[id(o)]) <= NEAR
                ):
                    return True
            return False

        return [k for k in tracks if id(k) in inks or (worth[id(k)] >= 1 and L.share(k.row) >= 0.75 and beside(k))]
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
    lengths = len({round(2 * (k.row.x1 - k.row.x0) / k.row.cap) for k in best})  # one shape that comes back is no word
    return best if lengths >= 3 and turns >= 3 and turns >= 0.6 * (len(best) - 1) else []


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


def _rgb(a: np.ndarray) -> Rgb:
    return float(a[0]), float(a[1]), float(a[2])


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
    rings = []
    for d in steps:
        ring = part[inrow & (far >= d - 0.6) & (far < d + 0.6)]
        if len(ring) > 8:
            rings.append(_rgb(np.median(ring, axis=0)))
    under = []  # what lies right behind each letter, clear of an edge round it
    close = (far >= 0.13 * cap) & (far <= 0.32 * cap)
    for c in r.letters:
        ya, yb = max(0, round(r.base - 1.15 * cap) - y0), max(0, round(r.base + 0.15 * cap) - y0)
        xa, xb = max(0, round(c.x - 0.1 * cap) - x0), max(0, round(c.x + c.w + 0.1 * cap) - x0)
        spot = part[ya:yb, xa:xb][close[ya:yb, xa:xb]]
        if len(spot) > 6:
            under.append((_rgb(np.median(spot, axis=0)), (c.x + c.w / 2) / cap, float(spot.std(axis=0).max())))
    away = inrow & (far >= 0.3 * cap)
    out = np.zeros(on.shape, bool)
    out[: max(1, round(0.75 * cap))] = True
    out[-max(1, round(0.6 * cap)) :] = True
    return {
        "rings": rings,
        "under": under,
        "ink": mean_colour([c.rgb for c in r.letters]),
        "step": float(1.0 / cap),
        "away": float(np.median(gray[away])) if away.sum() > 30 else None,
        "even": float(gray[away].std()) if away.sum() > 30 else None,
        "out": float(np.median(gray[out])),
        "behind": mean_colour([tuple(v) for v in part[away][::7]]) if away.sum() > 30 else None,
        "beyond": _rgb(np.median(part[out], axis=0)),
        "dim": min(
            (float(np.percentile(v, 25)) for d in steps if len(v := gray[inrow & (far >= d - 0.6) & (far < d + 0.6)]) > 8),
            default=255.0,
        ),
        "light": r.light,
    }


def _luma(c: Rgb) -> float:
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def outline_of(ps: list[dict]) -> tuple[float, float, int, Rgb | None]:
    """(the outline's width as a share of a capital, how sure, how many rows could tell, its colour)."""
    widths, hues, fades = [], [], []
    for p in ps:
        rings, back, ink = p["rings"], p["behind"], p["ink"]
        if back is None or len(rings) < 4:
            continue
        shown = []
        for c in rings:
            far = apart(c, back)
            tint = float(np.linalg.norm(lab(c)[1:] - lab(back)[1:]))
            # a shadow makes the picture a little darker; an edge has a colour of its own
            own = tint > 25 or abs(_luma(back) - _luma(c)) > max(30.0, 0.4 * _luma(back))
            shown.append(far if own and far > 16 and not _faded(c, ink, back) else 0.0)
        near = shown[: max(2, len(shown) // 2)]
        if max(near) > 0:
            at = int(np.argmax(near))
            end = next((k for k in range(at, len(rings)) if apart(rings[k], rings[at]) > 0.5 * near[at]), len(rings))
            widths.append((end + 1.0) * p["step"])
            hues.append(rings[at])
            high, low = (
                next((k for k in range(at, len(rings)) if apart(rings[k], back) < q * near[at]), len(rings)) for q in (0.75, 0.25)
            )
            fades.append(low - high > 3)  # an edge ends within its own softness, a shadow or a glow fades away
        elif not p["light"] or _luma(back) >= 62:  # over a dark picture a dark outline does not show
            widths.append(0.0)
    if not widths:
        return 0.0, 0.3, 0, None
    has = [v for v in widths if v > 0]
    sure = max(len(has), len(widths) - len(has)) / len(widths) * min(1.0, (len(widths) + 2) / 5)
    if len(has) * 2 <= len(widths):
        return 0.0, sure, len(widths), None
    hue = mean_colour(hues)
    if float(np.median([apart(h, hue) for h in hues])) > 10 or float(np.median(has)) > 0.3 or np.mean(fades) > 0.5:
        sure = min(sure, 0.4)  # another colour each time, wider than any edge, or no clear end: a shadow or a glow
    return round(min(0.4, float(np.median(has))), 3), sure, len(widths), hue


def pill_of(ps: list[dict]) -> tuple[Rgb, int] | None:
    """The colour of a box that lies behind one word at a time, and in how many rows: behind most letters is the picture, behind a
    few one even colour, the same in each phrase and in another place each time. A patch of the picture stays where it is."""
    all_ = [(u, k) for k, p in enumerate(ps) for u in p["under"]]
    even = [(c, x, k) for (c, x, rough), k in all_ if rough <= 14]
    if len(even) < 8 or len(ps) < 3:
        return None
    for g in clusters([c for c, _, _ in even])[:4]:
        mean = mean_colour([even[i][0] for i in g])
        rows = {even[i][2] for i in g}
        if not 0.03 * len(all_) <= len(g) <= 0.5 * len(all_) or len(rows) < max(3, 0.4 * len(ps)):
            continue
        loose = float(np.median([apart(even[i][0], mean) for i in g]))
        strange = float(np.mean([apart(mean, ps[k]["beyond"]) > 25 for k in rows]))
        whole = max(sum(even[i][2] == k for i in g) / max(1, len(ps[k]["under"])) for k in rows)
        # letters of other rows at the same place: is the colour there too?
        there = [apart(c, mean) <= 14 for i in g for (c, x, _), k in all_ if k != even[i][2] and abs(x - even[i][1]) <= 0.5]
        stays = float(np.mean(there)) if there else 1.0
        if max(mean) >= 40 and loose <= 7 and strange >= 0.8 and whole < 0.9 and stays <= 0.4:
            return mean, len(rows)
    return None


def _coloured(c: Rgb) -> bool:
    """Not black, nor black that the picture shines through."""
    return max(c) >= 110 or (max(c) >= 60 and max(c) - min(c) >= 40)


def plate_of(ps: list[dict]) -> tuple[Rgb, float] | None:
    """The colour of a box that is not dark, and how sure: behind the words it is even, the same each time, and another colour
    than over and under them."""
    told = [p for p in ps if p["behind"] is not None]
    boxed = [p["behind"] for p in told if apart(p["behind"], p["beyond"]) > 20 and p["even"] < 16 and _coloured(p["behind"])]
    if len(boxed) < 2 or len(boxed) < 0.6 * len(told):
        return None
    mine = clusters(boxed)[0]
    share = len(mine) / len(told)
    return (mean_colour([boxed[i] for i in mine]), share * min(1.0, (len(mine) + 2) / 5)) if share >= 0.6 else None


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
    sure = share * min(1.0, (len(seen) + 2) / 5)
    if len(has) * 2 <= len(seen):
        return 0.0, sure, len(seen)
    box = float(np.median(has))  # a faint one could as well be a darker part of the picture
    return round(box, 2), sure * min(1.0, 0.4 + 0.6 * max(0.0, box - 0.2) / 0.3), len(seen)


# ------------------------------------------------------------------------------------------------ how text comes in
def entrance_of(v: Video, p: Phrase, size: tuple[int, int]) -> str | None:
    """none, fade, pop, rise or words; None when it cannot be seen (a cut, or the words were there before)."""
    start = p.t0 - 1.6 / STEP_FPS
    if start < 0:
        return None
    y0, y1 = band_of(p.rows, size[1])
    fps = min(30.0, v.fps)
    pics = v.frames(start, min(p.t1, p.t0 + 2.2), fps if v.fps > 30 else None, size, (y0, y1))
    if len(pics) < 8:
        return None
    rows = [L.moved(r, y0) for r in p.rows]
    # in the strongest (weakest) channel, so that a word does not seem to leave when it takes the second colour
    levels = {q: (pics.max(axis=3) if q else pics.min(axis=3)).reshape(len(pics), -1) for q in {r.light for r in rows}}
    marks = [(q, c) for q, r in enumerate(rows) for c in r.letters]
    here = np.array([_stands(levels[rows[q].light], c, rows[q], pics.shape[1:3]) for q, c in marks])  # letters x frames
    sign = np.array([1.0 if rows[q].light else -1.0 for q, _ in marks])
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
    spread = (np.percentile(on, 88) - np.percentile(on, 12)) / fps
    if spread >= 0.22 and n >= 6 and float(np.corrcoef(np.argsort(np.argsort(on, kind="stable")), np.arange(n))[0, 1]) > 0.75:
        return "words"
    whole = np.median(here, axis=0)
    first = int(np.argmax(whole > 0.12))
    last = int(np.argmax(whole > 0.85))
    if last - first <= 1 and not _elsewhere(pics, max(0, first - round(0.32 * fps)), last, rows, min(size)):
        return "none"
    return _elsewhere(pics, max(0, first - round(0.25 * fps)), last, rows, min(size)) or "fade"


def band_of(rows: list[L.Row], height: int) -> tuple[int, int]:
    """The lines of the picture round a phrase, with room for what it comes from."""
    cap = max(r.cap for r in rows)
    y0 = max(0, int(min(r.base - r.cap for r in rows) - 1.6 * cap)) // 2 * 2
    return y0, min(height, max(y0 + 16, int(max(r.base for r in rows) + 2.4 * cap)) // 2 * 2)


def _stands(level: np.ndarray, c: L.Letter, r: L.Row, size: tuple[int, int]) -> np.ndarray:
    """How far the middle of a letter's strokes stands out from its rim, in each picture."""
    pad = max(2, round(0.16 * r.cap))
    m = np.pad(c.mask, pad).astype(np.uint8)
    deep = cv2.distanceTransform(m, cv2.DIST_L2, 3)
    away = cv2.distanceTransform(1 - m, cv2.DIST_L2, 3)
    got = []
    for spot in (deep >= 0.6 * float(deep.max()), (away > 0.35 * pad) & (away <= pad)):
        ys, xs = np.nonzero(spot)
        ys, xs = ys + c.y - pad, xs + c.x - pad
        there = (ys >= 0) & (ys < size[0]) & (xs >= 0) & (xs < size[1])
        if not there.any():
            return np.zeros(len(level))
        got.append(np.median(level[:, ys[there] * size[1] + xs[there]], axis=1))
    return got[0] - got[1]


def _onset(row: np.ndarray) -> int:
    """The frame from which a letter stays."""
    low = np.nonzero(row < 0.5)[0]
    return int(low[-1]) + 1 if len(low) else 0


def _elsewhere(pics: np.ndarray, a: int, b: int, rows: list[L.Row], side: int) -> str | None:
    """While it comes in: is the text smaller (pop) or lower (rise) than where it ends?"""
    r = max(rows, key=lambda r: len(r.letters))
    votes = []
    for f in range(a, min(b + 1, len(pics))):
        for q in L.rows(pics[f], side=side):
            over = min(q.x1, r.x1) - max(q.x0, r.x0)
            if over < 0.5 * (q.x1 - q.x0) or abs(q.base - r.base) > 1.6 * r.cap or not 0.35 <= q.cap / r.cap <= 1.3:
                continue
            wide = (q.x1 - q.x0) / max(1, r.x1 - r.x0)
            same = len(q.letters) >= 0.6 * len(r.letters)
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


def read(path: str | Path, stop: Callable[[], bool] | None = None, *, _check: bool = False) -> dict:
    """The reading of one video: ``{schema, seconds, size, phrases, values}``. ``stop`` is asked at every picture; when it says
    so, the reading ends with `frames.Stopped`."""
    v = Video.open(Path(path), stop)
    size = v.scaled(SIDE)
    looks: list[tuple[float, list[L.Row]]] = []
    pics: list[tuple[float, np.ndarray]] = []
    sharp: list[float] = []
    # the threads end with the reading, also with one that is stopped
    with ThreadPoolExecutor(3) as pool:
        moving = pool.submit(shots.read, v)
        for a, b in v.windows():
            for k, (pic, rows) in enumerate(_rows_in(v.each(a, b, STEP_FPS, size), pool)):
                looks.append((a + k / STEP_FPS, rows))
                if k % round(STEP_FPS) == 0:
                    pics.append((a + k / STEP_FPS, picture.small(pic)))
                    if (edge := picture.soft(pic)) is not None:
                        sharp.append(edge)
        if not pics:
            from ..contract import RushesError  # noqa: PLC0415

            raise RushesError("usage", "no picture of this video can be read", fix="save it as an MP4 and try again")
        before = looks
        looks, clocks = without_clock(looks, min(size))
        tracks, marks = without_marks(tracks_of(looks), len(looks), min(size))
        found = phrases_of(written(tracks))
        out: dict[str, dict] = {}
        _frame(out, v, pics, _check=_check)
        _text(out, v, found, size, len(looks), pool)
        if not found:
            every = tracks_of(before)
            _nothing(out, tracks, sharp, v, [k.row for k in every if not any(k is o for o in tracks)])
            if out["text.kind"]["sure"] >= SURE and (at := passing.seen(v, size)):
                _put(out, "text.kind", "none", 0.55, at, "something comes and goes in one place and could be words")
        _moves(out, v, moving.result())
    if out["frame.split"]["value"] and not out["rhythm.cuts_per_min"]["changes"]:
        # a wall or a horizon that never moves looks the same: only a line that stays through a change is surely a frame
        out["frame.split"]["sure"] = min(0.6, out["frame.split"]["sure"])
    _soften(out)
    if v.hdr:  # its brightness is coded in another way, so its colours are not what a viewer sees
        for name in out:
            if name.startswith("colour.") or name in ("text.plate", "text.edge_colour"):
                out[name]["sure"] = min(0.5, out[name]["sure"])
    if v.fps < 5:
        for name in ("colour.job", "text.entrance"):
            if name in out:
                out[name]["sure"] = min(0.5, out[name]["sure"])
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


def _rows_in(pics: Iterator[np.ndarray], pool: ThreadPoolExecutor) -> Iterator[tuple[np.ndarray, list[L.Row]]]:
    """Each picture with its rows of letters, in order, a few at a time. A picture like the one before has the same rows."""
    waiting: collections.deque[tuple[np.ndarray, Future]] = collections.deque()
    for pic in pics:
        if waiting and float(cv2.norm(pic, waiting[-1][0], cv2.NORM_INF)) <= SAME:
            waiting.append((pic, waiting[-1][1]))
        else:
            waiting.append((pic, pool.submit(L.rows, pic)))
        if len(waiting) > 6:
            pic, rows = waiting.popleft()
            yield pic, rows.result()
    while waiting:
        pic, rows = waiting.popleft()
        yield pic, rows.result()


def _on_one_line(tracks: list[Track]) -> list[float]:
    """The times at which rows that were not taken for writing follow each other on one line, in one colour and of one height, each
    as wide as itself: letters that join make poor rows, and captions that change with the picture leave no other trace."""
    rows = [(k, k.row, _ink(k)) for k in tracks if L.worth(k.row) >= 0.3 and k.t1 - k.t0 >= 0.4]
    for _, r, ink in rows:
        on = sorted(
            (
                (k.t0, k.t1, L.worth(o), (round(o.x0 / r.cap), round(o.x1 / r.cap)))
                for k, o, c in rows
                if abs(o.base - r.base) <= 0.3 * r.cap
                and 0.62 <= o.cap / r.cap <= 1.6
                and max(abs(a - b) for a, b in zip(c, ink)) <= 24
                and min(o.x1, r.x1) > max(o.x0, r.x0)
            ),
            key=lambda x: x[1],
        )
        for lasts, need, least in ((0.4, 3, 0.8), (1.2, 2, 0.8), (1.6, 2, 0.3)):  # poor rows have to stand longer
            end, places, times = -1.0, [], []
            for t0, t1, worth, place in on:
                if t1 - t0 >= lasts and t0 >= end and worth >= least:
                    end = t1
                    places.append(place)
                    times.append((t0 + t1) / 2)
            if len(places) >= need and len(set(places)) >= need:
                return times
    return []


def _nothing(out: dict, tracks: list[Track], sharp: list[float], v: Video, left_out: list[L.Row] | None = None) -> None:
    """No words were found: how sure that is depends on whether words could have been seen."""
    sure, seen = out["text.kind"]["sure"], "no text was found"
    if sharp:
        edge = float(np.percentile(sharp, 10)) * SIDE / min(SIDE, *v.size)
        if edge > 1.0:
            sure *= max(0.2, 1 - 0.9 * (edge - 1.0))
            seen = "the picture is too soft to be sure"
    if any(len(r.letters) >= 12 and L.worth(r) >= WORDS for r in left_out or []):
        sure, seen = min(sure, 0.6), "a long line stands there all the time and was taken for a sign"
    # rows of a few letters that come and go on one line: perhaps words the reader could not make out
    some = [k for k in tracks if L.worth(k.row) >= 1.5 and k.t1 - k.t0 < 5]
    near = ([o for o in some if abs(o.row.base - k.row.base) <= 0.3 * k.row.cap] for k in some)
    turns = max(({round(o.row.x0 / o.row.cap): (o.t0 + o.t1) / 2 for o in on} for on in near), key=len, default={})
    if at := sorted(turns.values()) if len(turns) >= 3 else _on_one_line(tracks):
        sure, seen = min(sure, 0.55), "something on one line could be words"
    _put(out, "text.kind", "none", sure, at, seen)


# how thick strokes have to be, in widths of their own edge, to be half and fully sure of a value
NEEDS = {
    "text.bold": (1.2, 2.2), "text.serif": (1.2, 2.2), "text.big.serif": (1.2, 2.2), "text.narrow": (1.2, 2.4), "text.outline": (2.0, 3.4),
    "colour.ink": (1.5, 2.5), "colour.accent": (1.5, 2.5), "colour.job": (1.0, 2.0), "text.entrance": (1.2, 2.4),
}  # fmt: skip


def _soften(out: dict) -> None:
    """Lower how sure a value is where the letters are too small or too soft for it."""
    if "text.solid" not in out:
        return
    solid = out["text.solid"]["value"]
    blur = min(1.0, max(0.3, 1 - (out["text.edge"]["value"] - 2.4) / 3))  # a sharp letter's edge is 2 px wide in any size
    for name, (half, full) in NEEDS.items():
        if name in out:
            out[name]["sure"] = round(
                out[name]["sure"] * blur * min(1.0, max(0.2, 0.5 + 0.5 * (solid - half) / (full - half))), 2
            )


def _colours_of(pics: list[np.ndarray], *, check: bool = False) -> list[Rgb | None]:
    """Keep area resampling in OpenCV. A finished edit is always scored through Python."""
    if any(p.dtype != np.uint8 or p.ndim != 3 or p.shape[2] != 3 for p in pics):
        return [picture.flat_colour(p) for p in pics]
    previews = np.empty((len(pics), 54, 96, 3), np.uint8)
    for p, dst in zip(pics, previews, strict=True):
        cv2.resize(p, (96, 54), dst=dst, interpolation=cv2.INTER_AREA)

    def python() -> list[Rgb | None]:
        return [picture._flat(pic) for pic in previews]

    if check:
        return python()
    from ..native.exact import pick
    from ..native.reference import colours

    return pick("reference_colours", lambda: colours(previews), python, strict=True)


def _frame(out: dict, v: Video, looks: list[tuple[float, np.ndarray]], *, _check: bool = False) -> None:
    w, h = v.size
    pics = [p for _, p in looks]
    _put(out, "frame.shape", round(w / h, 3), 1.0, [], f"{w} x {h}")
    frame = picture.frame_of(pics)
    sure = _enough(len(pics), 5) if frame["told"] else 0.5
    dark = max(frame["colour"]) < 32
    across, down = frame["across"], frame["down"]
    seen = "in every picture" if across or down else ""
    _put(out, "frame.bars", max(across, down) if dark else 0.0, sure, [0.0] if dark and seen else [], seen if dark else "")
    if across or down:
        where = "all round" if across and down else "at top and bottom" if across else "at the sides"
        _put(out, "frame.where", where, sure, [0.0], seen)
        if not dark:
            _put(out, "frame.border", hexed(frame["colour"]), sure, [0.0], seen)
    how, share = picture.split_of(pics, frame)
    _put(
        out,
        "frame.split",
        how,
        (0.5 + 0.4 * share if how else 0.9) * _enough(len(pics), 5),
        [0.0] if how else [],
        "in most pictures" if how else "",
    )
    flats = [(t, c) for (t, _), c in zip(looks, _colours_of(pics, check=_check), strict=True)]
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
    if picture.looked(v):
        parts = picture.parts_of([(t, "filmed" if c is None else "drawn") for t, c in flats], v.seconds)
        _put(
            out,
            "order.parts",
            parts,
            _enough(len(flats), 8),
            [p["from"] for p in parts],
            f"{len(parts)} part{'s' if len(parts) > 1 else ''}",
        )
    if drawn:
        groups = clusters([c for _, c in drawn])
        mine = [drawn[i] for i in groups[0]]
        sure = len(mine) / len(drawn) * _enough(len(mine), 3)
        _put(
            out,
            "colour.paper",
            hexed(mean_colour([c for _, c in mine])),
            sure,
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
    bases = [p.plain[-1].base / height for p in found]
    y = max(bases, key=lambda b: sum(abs(b - o) <= STEADY / 2 for o in bases))
    steady = [p for p, b in zip(found, bases) if abs(b - y) <= STEADY]
    ratios = [max(r.cap for r in p.rows) / min(r.cap for r in p.rows) for p in found]
    mixed = sum(k >= 1.45 for k in ratios) / n
    share = len(steady) / n
    large = share < 0.55 or (mixed >= 0.5 and share < 0.8)  # words in the picture under a caption mix sizes too
    enough = _enough(n)
    clear = max(1 - share, mixed) if large else share * (1 - 0.4 * mixed)
    _put(out, "text.kind", "large" if large else "captions", (0.2 + 0.8 * clear) * enough, times, f"{n} phrases")
    use = found if large else [Phrase([k for k in p.tracks if any(_near(k.row, r) for r in p.plain)] or p.tracks) for p in steady]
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
            y0, y1 = (round(y * up) for y in band_of(p.rows, size[1]))
            pic = pic[y0:y1]
            gray = cv2.cvtColor(pic, cv2.COLOR_RGB2GRAY)
            top = max(r.cap for r in p.rows)
            for r in L.rows(pic, side=min(close)):
                own = [c for c in r.letters if any(o.x0 - o.cap <= c.x / up <= o.x1 + o.cap for o in p.rows)]
                if len(own) < L.LEAST:
                    continue
                r = L.Row(own, r.light) if len(own) < len(r.letters) else r
                if not any(
                    r.light == o.light
                    and abs((r.base + y0) / up - o.base) <= 0.3 * o.cap
                    and 0.75 <= r.cap / up / o.cap <= 1.3
                    and min(r.x1 / up, o.x1) > max(r.x0 / up, o.x0)
                    for o in p.rows
                ):
                    continue
                big = r.cap / up >= 0.8 * top and len(p.rows) > 1 and top >= 1.45 * min(o.cap for o in p.rows)
                p.caps.append(L.height(pic, r) / close[1])
                p.colours += [(c.rgb, big) for c in r.letters]
                p.when += [t] * len(r.letters)
                p.spots += [(c.x + c.w / 2) / r.cap for c in r.letters]
                p.wide += [c.w > 1.5 * r.cap for c in r.letters]
                p.bare += [
                    any(apart(c.rgb, _rgb(g)) <= NEAR for g in near) for c, near in zip(r.letters, L.grounds(pic, r.letters))
                ]
                p.around.append({**_around(pic, r), "t": t})
                pen, tall = L.solid(pic, r)
                p.solid.append(pen)
                p.edge.append(r.cap / max(0.1, tall))
                p.fine.append(tall)
                if t == p.full and (s := L.shape(gray, r)):
                    p.shapes.append((r, s))
    _face(out, picked, large)
    solid = float(np.percentile([s for p in picked for s in p.solid] or [0.0], 30))
    edge = float(np.median([e for p in picked for e in p.edge] or [2.0]))
    out["text.edge"] = {"value": round(edge, 1), "sure": 1.0, "at": [], "seen": "px"}
    out["text.solid"] = {"value": round(solid, 2), "sure": 1.0, "at": [], "seen": "strokes against the softness of their edges"}
    _colours(out, picked, use, large, size)
    fine = float(np.median([f for p in picked for f in p.fine] or [0.0]))
    _place(out, use, size, large, y, fine)
    if (
        not out.get("text.upper", {"value": True})["value"]
        and out["text.upper"]["sure"] <= 0.6
        and max(small_share(picked), default=0.0) < 0.12
    ):
        out["text.size"]["sure"] = min(0.6, out["text.size"]["sure"])
    some = picked[:: max(1, len(picked) // 8)][:8]
    came = [(p.full, e) for p, e in zip(some, pool.map(lambda p: entrance_of(v, p, size), some)) if e]
    if came:
        how, agree = _most([e for _, e in came])
        _put(
            out,
            "text.entrance",
            how,
            agree * _enough(len(came)),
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
    small = [sum(0.5 < v / r.cap < 0.9 for v in r.rises) / len(r.rises) for _, r, _, _ in rows if len(r.letters) >= 5]
    if small:
        upper = [s < 0.12 for s in small]
        is_upper, agree = _most(upper)
        # capitals stand on their line. In some scripts nearly all small letters have one height too, but some reach below it
        below = [c.y + c.h - r.base > 0.14 * r.cap for _, r, _, _ in rows for c in r.letters]
        if is_upper and sum(below) >= 0.05 * len(below):
            is_upper, agree = False, 0.6  # and how high its capitals are is a guess as well
        _put(
            out,
            "text.upper",
            is_upper,
            agree * _enough(len(small), 3),
            [x[0] for x in rows],
            f"{round(agree * len(small))} of {len(small)} lines",
        )


def small_share(picked: list[Phrase]) -> list[float]:
    """For each line the share of letters lower than its capitals."""
    return [
        sum(0.5 < v / r.cap < 0.9 for v in r.rises) / len(r.rises) for p in picked for r, _ in p.shapes if len(r.letters) >= 5
    ]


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
    bare = [b for p in picked for b in p.bare]
    spots = [x for p in picked for x in p.spots]
    wide = [w for p in picked for w in p.wide]
    when = [t for p in picked for t in p.when]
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
        mean = mean_colour([all_[i][0] for i in g])
        if apart(mean, ink) <= NEAR or (back is not None and _faded(mean, ink, back)):
            continue  # a shade of the ink, or ink on its way in
        loose = float(np.median([apart(all_[i][0], mean) for i in g]))
        there = [
            apart(u[0], mean) <= 16
            for i in g
            for q, p in enumerate(picked)
            if q != all_[i][2]
            for a in p.around
            for u in a["under"]
            if abs(u[1] - spots[i]) <= 0.5
        ]
        here = float(np.mean(there)) if there else 0.0
        if here >= 0.4 or (here >= 0.1 and loose > 2):  # words are one even colour, a patch of the picture is not
            continue  # the picture has this colour at this place, also behind other words
        if sum(bare[i] for i in g) > 0.35 * len(g) or loose > 9:
            continue  # pieces of the picture that were taken for letters
        where = {all_[i][2] for i in g}
        if len(g) >= 0.04 * len(all_) and len(where) >= max(2, 0.25 * len(picked)):
            second = (g, where)
            break
    if second:
        g, where = second
        accent = mean_colour([all_[i][0] for i in g])
        on_big = sum(all_[i][1] for i in g) / len(g)
        moves = sum(_runs_along(p, accent, ink) for p in use) / len(use)
        went, clear = _goes([(all_[i][2], when[i], spots[i]) for i in g], [sorted(set(p.when)) for p in picked])
        went = went or moves >= 0.4
        clear = 1.0 if (large and on_big > 0.6) or moves >= 0.4 else clear
        job = "word" if large and on_big > 0.6 else "spoken" if went else "word"
        if not large and sum(wide[i] for i in g) >= 0.25 * len(g):
            job = "pill" if went else "marker"
        sure = min(1.0, 0.45 + len(where) / len(picked)) * _enough(len(where), 3)
        if max(accent) < 50 and _luma(ink) > 150 and job in ("spoken", "word"):
            sure = min(sure, 0.5)  # black pieces beside light letters: rather a hard shadow than a word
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
            sure * clear,
            [picked[k].full for k in sorted(where)],
            "",
        )
    else:
        stray = 1 - share
        _put(out, "colour.accent", "", (1 - 1.5 * stray) * _enough(len(picked), 3), at, "every word has one colour")
        _put(out, "colour.job", "none", (1 - 1.5 * stray) * _enough(len(picked), 3), at, "")
    around = [a for p in picked for a in p.around]
    pill = pill_of(around)
    if pill:
        sure = min(1.0, 0.4 + pill[1] / len(around)) * _enough(len(picked), 3)
        rows = [
            (k, a["t"], x)
            for k, p in enumerate(picked)
            for a in p.around
            for c, x, rough in a["under"]
            if rough <= 14 and apart(c, pill[0]) <= 10
        ]
        went, clear = _goes(rows, [sorted({a["t"] for a in p.around}) for p in picked])
        read_ = out["colour.accent"]["value"] and out["colour.accent"]["sure"] >= SURE
        if went or (not read_ and _elsewhere_too(rows)):  # what never moves could be the picture
            _put(out, "colour.accent", hexed(pill[0]), sure, at, "behind single words")
            _put(out, "colour.job", "pill" if went else "marker", sure * clear, at, "")
    width, sure, told, hue = outline_of(around)
    box, sure_box, told_box = box_of(around)
    dim = [a["dim"] < a["away"] - max(10.0, 0.12 * a["away"]) for a in around if a["away"] is not None and a["light"]]
    if not width and dim and sum(dim) >= 0.4 * len(dim):
        sure = min(sure, 0.5)  # darker beside the letters, but no edge: a shadow, perhaps
    plate = plate_of(around)
    if plate:
        box, sure_box, told_box = 1.0, plate[1], len(around)
        _put(out, "text.plate", hexed(plate[0]), plate[1], at, "")
    if box:
        width, sure = 0.0, min(sure, 0.65)  # a box hides whether the letters have an outline too
    few = _enough(len(picked), 3)
    sure, sure_box = sure * few, sure_box * few
    if width and hue:
        _put(out, "text.edge_colour", hexed(hue), sure, at, "")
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


def _goes(spots: list[tuple[int, float, float]], times: list[list[float]]) -> tuple[bool, float]:
    """(whether a colour goes on to another word while its phrase stands, how clearly it does or does not). ``spots``: phrase,
    time and place of what has the colour; ``times``: when each phrase was looked at."""
    went = stayed = 0
    for k, looked in enumerate(times):
        mine = [[x for q, t, x in spots if q == k and t == at] for at in looked]
        if len(looked) < 2 or not any(mine):
            continue
        a, b = mine[0], mine[-1]
        if a and b and abs(statistics.median(a) - statistics.median(b)) < 1.0:
            stayed += 1
        else:
            went += 1
    n = went + stayed
    if n < 2:
        return went > 0, 0.6
    share = max(went, stayed) / n
    return went >= stayed, 1.0 if share >= 0.75 else 0.6


def _elsewhere_too(spots: list[tuple[int, float, float]]) -> bool:
    """Whether a colour that stays while its phrase stands is in another place in other phrases."""
    by: dict[int, list[float]] = collections.defaultdict(list)
    for k, _, x in spots:
        by[k].append(x)
    mids = [statistics.median(v) for v in by.values()]
    return len(mids) >= 3 and float(np.std(mids)) >= 1.5


def _runs_along(p: Phrase, accent: Rgb, ink: Rgb) -> bool:
    """Whether the accent goes from word to word while the phrase stands."""
    spots = []
    for k in p.tracks:
        for _, r in k.seen:
            mine = [c.x + c.w / 2 for c in r.letters if apart(c.rgb, accent) < apart(c.rgb, ink)]
            if 0 < len(mine) < 0.8 * len(r.letters):
                spots.append((r.base, statistics.median(mine)))
    return len({round(x / max(1.0, 1.5 * p.rows[0].cap)) for _, x in spots}) >= 2


def _place(out: dict, use: list[Phrase], size: tuple[int, int], large: bool, y: float, fine: float) -> None:
    w, h = size
    n, at = len(use), [p.full for p in use]
    enough = _enough(n)
    caps = [min(p.caps) for p in use if p.caps] or [min(r.cap for r in p.rows) / h for p in use]
    spread = float(np.std(caps) / np.mean(caps))
    _put(
        out,
        "text.size",
        round(float(np.median(caps)), 4),
        max(0.3, 1 - 3 * spread) * enough * min(1.0, max(0.3, (fine - 3) / 7)),
        at,
        f"{round(100 * float(np.median(caps)), 1)} % of the height",
    )
    tops = [max(r.cap for r in p.rows) / min(r.cap for r in p.rows) for p in use]
    if large:
        _put(out, "text.ratio", round(float(np.median(tops)), 2), enough * 0.9, at, "")
    mids = [(min(r.x0 for r in p.rows) + max(r.x1 for r in p.rows)) / 2 / w for p in use]
    sides = ["left" if m < 0.42 else "right" if m > 0.58 else "middle" for m in mids]
    side, agree = _most(sides)
    x0, x1 = (
        np.array([f(p) for p in use]) / w for f in (lambda p: min(r.x0 for r in p.rows), lambda p: max(r.x1 for r in p.rows))
    )
    if (
        n >= 3
        and not large
        and float(np.std(x0)) < 0.012
        and float(np.std(x1)) > 0.02
        and float(np.std(x0)) < 0.35 * float(np.std(x1))
        and x0.mean() < 0.3
    ):
        side, agree = "left", 1.0  # every line starts in one place, however far it reaches
    _put(
        out,
        "text.side",
        side if agree >= 0.75 else "both",
        agree * enough if agree >= 0.75 else (0.8 if large else 0.5) * enough,  # captions that change sides are rare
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
        long = [max(p.rows, key=lambda r: len(r.letters)) for p in use]
        chars = [len(r.letters) + r.words - 1 for r in long]
        # letters that touch or break up are counted wrong. Even where the length of the line agreed, only 93 of 100 counts were
        # right on clips that were new to the reader (docs/design/look-copy.md): it is never sure, and the setting stays as it was
        steps = [[b.x - a.x for a, b in zip(r.letters, r.letters[1:]) if b.x - a.x - a.w <= r.space] for r in long]
        agree = float(
            np.mean(
                [
                    bool(q) and abs((r.x1 - r.x0) / max(1.0, float(np.mean(q))) / c - 1) <= 0.12
                    for r, q, c in zip(long, steps, chars)
                ]
            )
        )
        _put(out, "text.chars", int(np.percentile(chars, 85 if n >= 10 else 100)), 0.65 * agree * enough, at, "")
        one = [sum(r.words for r in p.rows) == 1 and p.t1 - p.t0 < 1.2 for p in use]
        single, agree = _most(one)
        _put(out, "text.single", single, agree * enough, at, "")


def _moves(out: dict, v: Video, got: shots.Shots) -> None:
    looked = max(0.1, got.seconds)
    whole = _enough(int(looked), 15)
    n = len(got.changes)
    seen = f"{n + 1} shot{'s' if n else ''}"
    _put(out, "rhythm.cuts_per_min", round(n * 60 / looked, 3), whole, got.changes, seen)
    _put(out, "rhythm.mean_piece_s", round(looked / (n + 1), 3), whole, got.changes, seen)
    # a step of the camera is only seen where both sides of a cut could be matched, a slow move where the shot could be followed
    camera = whole * min(1.0, 0.35 + 0.75 * got.followed) * (1 - min(0.5, got.unclear / (len(got.cuts) + 1)))
    _put(
        out,
        "rhythm.zooms_per_min",
        round(len(got.steps) * 60 / looked, 3),
        camera,
        [t for t, _ in got.steps],
        f"{len(got.steps)} steps closer or back",
    )
    if len(got.steps) >= 2:
        close = float(np.median([max(s, 1 / s) for _, s in got.steps]))
        _put(
            out,
            "camera.step",
            round(close, 2),
            camera * _enough(len(got.steps)),
            [t for t, _ in got.steps],
            f"{len(got.steps)} steps",
        )
    pushes = len(got.pushes)
    _put(
        out,
        "rhythm.pushes_per_min",
        round(pushes * 60 / looked, 1),
        camera,
        [a for a, _, _ in got.pushes],
        f"{pushes} slow moves in or out",
    )
    how = collections.Counter(h for _, _, h in got.soft)
    kind = how.most_common(1)[0][0] if len(got.soft) >= 0.3 * max(1, n) and how else "cut"
    share = len(got.soft) / n if n else 0.0
    clear = max(share, 1 - share) if kind == "cut" else share * how[kind] / len(got.soft)
    at = [a for a, _, h in got.soft if h == kind] if kind != "cut" else got.cuts
    told = (
        f"{how[kind]} of {n} changes"
        if kind != "cut"
        else f"{len(got.cuts)} of {n} changes are hard cuts"
        if n
        else "the picture never changes"
    )
    _put(out, "change.kind", kind, clear * _enough(n, 2) if n else 0.3, at, told)
    if kind != "cut":
        lasts = float(np.median([b - a for a, b, h in got.soft if h == kind]))
        _put(out, "change.seconds", round(lasts, 2), out["change.kind"]["sure"], at, "")
    out["rhythm.cuts_per_min"]["changes"] = [round(t, 2) for t in got.changes]
