"""Things that come, stand still in one place and go again, found without knowing letters: words in any script do that.

`rushes.look.letters` finds letters by their shape, and shapes that join, hang from a line or fill a square can escape it. So
before "no words" is said as sure, the pictures are checked point by point: which points jump, stand still and
jump again together, in one colour, as thin strokes side by side? Whether that is writing is for the person to say.

Invariants:
- Captions in a script the reader does not know are noticed. Test: tests/test_look_scripts.py::test_captions_in_other_scripts_are_never_surely_none
- A column of words counts just like a line. Test: tests/test_look_scripts.py::test_vertical_captions_in_a_wide_video
- A picture that moves, melts or is cut to another one is none of this. Test: tests/test_look_scripts.py::test_a_video_without_words_is_asked_no_more_than_before
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

import cv2
import numpy as np

from .frames import SIDE, STEP_FPS, Video


@dataclass(frozen=True)
class Levels:
    jump: int  # a point changes by more when a stroke comes over it or leaves it
    still: int  # and by at most this while it stands
    steep: int  # from one point to the next at the edge of a stroke
    alike: int  # one colour
    other: int  # a point that is off by more from look to look is part of a change of the whole picture


SHARP = Levels(48, 18, 40, 40, 30)
FAINT = Levels(20, 8, 12, 20, 8)  # soft copies and pale words, where nothing else in the picture stirs
CALM = 0.002  # a picture that stirs less from look to look, share of its points
CUT = 0.5  # with more of the picture changed than this, all of it is another one
LONGEST = 150  # looks a thing stands at most
POINTS = 60  # of a thing at least, in a look of 540 lines
OVERLAP = 1  # looks: one thing may still be going when the next is there
EDGES = 5  # along a line of a thing at least: two letters have as many
LINE = 12, 4  # with as many edges, for as many looks, one thing alone is as good as a line of words


@dataclass(frozen=True)
class Thing:
    """Strokes that came and went together; places in shares of the shorter side, times in looks."""

    came: int
    went: int
    top: float
    foot: float
    x0: float
    x1: float
    inks: tuple[tuple[int, int, int], ...]  # of its strokes, and of the edge round them
    points: int
    edges: int  # along one line of it
    vertical: bool = False  # for a column, places are measured with the axes exchanged

    def like(self, o: Thing, anywhere: bool = False) -> bool:
        """On one line with ``o`` (or ``anywhere``), of its height and colour."""
        return (
            self.vertical == o.vertical
            and (anywhere or (abs(self.foot - o.foot) <= 0.02 and min(self.x1, o.x1) > max(self.x0, o.x0)))
            and 0.5 <= (self.foot - self.top) / (o.foot - o.top) <= 2
            and any(max(abs(p - q) for p, q in zip(a, b)) <= 36 for a in self.inks for b in o.inks)
        )


def _far(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """How far each point is off, in the channel that differs most."""
    x, y, z = cv2.split(cv2.absdiff(a, b))
    return cv2.max(cv2.max(x, y), z)


def _over(a: np.ndarray, level: int) -> np.ndarray:
    """255 where ``a`` is higher, else 0."""
    return cv2.compare(a, level, cv2.CMP_GT)  # type: ignore[call-overload]


def _share(on: np.ndarray) -> float:
    return cv2.countNonZero(on) / on.size


def things(pics: Iterable[np.ndarray], lv: Levels = SHARP) -> list[Thing]:
    """All of them in pictures ``1 / STEP_FPS`` s apart. Only four pictures are held at a time."""
    out: list[Thing] = []
    held: list[np.ndarray] = []  # the two before, this one and the next
    changed = [0.0]  # share of each picture that is not as in the one before
    state: list[np.ndarray] = []
    at = 0

    def step(nxt: np.ndarray) -> None:
        nonlocal at
        at += 1
        pic, before = held[-1], held[-2]
        ref, since, came = state  # what each point showed when it last changed, when that was, and whether it jumped then
        off = _far(pic, ref)
        moved = _over(off, lv.still)
        changed.append(_share(_over(_far(nxt, pic), lv.other)))
        if not cv2.countNonZero(moved):
            return
        gone = cv2.bitwise_or(_over(off, lv.jump), _over(_far(nxt, ref), lv.jump))
        went = (moved & came & gone) > 0
        went &= since <= at - 2
        out.extend(_together(went, since, at, before, changed, lv))
        jumped = _over(_far(pic, before), lv.jump)
        if len(held) > 2:  # words that fade in take two looks
            jumped |= _over(_far(pic, held[-3]), lv.jump)
        cv2.copyTo(jumped, moved, came)
        cv2.copyTo(pic, moved, ref)
        since[moved > 0] = at

    for pic in pics:
        if len(held) == 1:
            changed.append(_share(_over(_far(pic, held[0]), lv.other)))
        elif held:
            step(pic)
        else:
            state = [
                pic.copy(),
                np.zeros(pic.shape[:2], np.int32),
                np.full(pic.shape[:2], 255, np.uint8),
            ]  # what is there at the start has come
        held = [*held[-2:], pic]
    if len(held) > 1:
        step(held[-1])
        ref, since, came = state  # and what came and is there at the end goes with it; the ground was always there
        last = cv2.bitwise_and(came, cv2.bitwise_not(_over(_far(held[-1], ref), lv.still))) > 0
        changed.append(0.0)
        out.extend(_together(last & (since > 0) & (since <= at - 2), since, at, held[-1], changed, lv))
    return out


def _together(went: np.ndarray, since: np.ndarray, at: int, pic: np.ndarray, changed: list[float], lv: Levels) -> Iterable[Thing]:
    """The points that go now, by when they came; ``pic`` is the last picture they were in."""
    side = min(went.shape)
    least = POINTS * (side / SIDE) ** 2
    if max(changed[at : at + 2]) >= CUT or np.count_nonzero(went) < least:
        return
    first = max(0, at - LONGEST)
    count = np.bincount(np.clip(since[went], first - 1, at) - first + 1, minlength=at - first + 2)[1:]
    while count.max() >= least:
        k = int(count.argmax())
        t = first + k
        count[max(0, k - 1) : k + 2] = 0
        if max(changed[max(1, t - 1) : t + 2]) >= CUT:
            continue
        mine = went & (np.abs(since - t) <= 1)
        # letters and words of one line stand close: they are one thing
        whole = cv2.morphologyEx(mine.view(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        if not cv2.countNonZero(whole):
            continue
        kernel = np.ones((max(3, round(0.012 * side)), max(3, round(0.05 * side))), np.uint8)
        # Group along each axis before testing the strokes. Both directions share the same changes over time.
        for vertical in (False, True):
            lines = cv2.dilate(whole.T if vertical else whole, kernel)
            n, names, stats, _ = cv2.connectedComponentsWithStats(lines, connectivity=8)
            mask, image = (mine.T, pic.swapaxes(0, 1)) if vertical else (mine, pic)
            for i in range(1, n):
                x, y, w, h, area = stats[i].tolist()
                if area < least or w < 0.6 * h:
                    continue
                here = slice(y, y + h), slice(x, x + w)
                if got := _strokes(mask[here] & (names[here] == i), image[here], side, least, lv):
                    (x0, y0, x1, y1), *rest = got
                    yield Thing(
                        t, at, (y + y0) / side, (y + y1) / side, (x + x0) / side, (x + x1) / side, *rest, vertical=vertical
                    )


def _strokes(m: np.ndarray, pic: np.ndarray, side: int, least: float, lv: Levels) -> tuple | None:
    """``(place, colours, points, edges)`` of points that are thin strokes side by side in one or two colours, or None."""
    m = cv2.morphologyEx(m.view(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8)) > 0
    ys, xs = np.nonzero(m)
    if len(ys) < least:
        return None
    (y0, y1), (x0, x1) = (np.percentile(k, ends).astype(int).tolist() for k, ends in ((ys, (2, 98)), (xs, (1, 99))))
    tall, wide = y1 - y0 + 1, x1 - x0 + 1
    if not 0.012 * side <= tall <= 0.25 * side or wide < 0.6 * tall or len(ys) < 0.14 * tall * wide:
        return None
    m, pic = m[y0 : y1 + 1, x0 : x1 + 1], pic[y0 : y1 + 1, x0 : x1 + 1]
    level = pic.max(axis=2).astype(np.int16)
    steep = np.abs(np.diff(level, axis=1)) > lv.steep
    edges = _along(steep[:, 1:] & ~steep[:, :-1])
    if edges < EDGES:
        return None
    seen = pic[m].astype(np.int16)
    if not len(seen):
        return None
    inks, left = [], seen
    while len(left) >= 0.25 * len(seen) and len(inks) < 2:
        bins = (left // 24) @ np.array([121, 11, 1])
        ink = np.median(left[bins == np.bincount(bins).argmax()], axis=0)
        left = left[np.abs(left - ink).max(axis=1) > lv.alike]
        like = np.abs(pic - ink).max(axis=2) <= lv.alike
        both = np.count_nonzero(like & m)
        if both < 0.25 * len(seen) or both < 0.35 * np.count_nonzero(like):
            continue  # one of many colours, or one that is also there before and after
        deep = cv2.distanceTransform(cv2.copyMakeBorder(like.view(np.uint8), 1, 1, 1, 1, cv2.BORDER_CONSTANT), cv2.DIST_L2, 3)
        if 2 * np.percentile(deep[deep > 0], 90) <= 0.45 * tall + 0.006 * side:  # strokes, not a patch
            inks.append(tuple(ink.astype(int).tolist()))
    return ((x0, y0, x1, y1), tuple(inks), len(ys), edges) if inks else None


def _along(on: np.ndarray) -> int:
    """How many points are set along a line, in the fuller lines."""
    return int(np.percentile(np.count_nonzero(on, axis=1), 70)) if on.size else 0


def in_turns(found: list[Thing], anywhere: bool = False) -> list[Thing]:
    """The longest row of different things that follow each other in one place, in one colour. The same shape again and again
    is a lamp that blinks, and counts once. With ``anywhere`` they may each stand in another place."""
    best: list[Thing] = []
    for a in found:
        mine: list[Thing] = []
        for o in sorted((o for o in found if o.like(a, anywhere)), key=lambda o: o.went):
            if not mine or (o.came >= mine[-1].went - OVERLAP and o.came >= mine[-1].came + 2):
                mine.append(o)
        kinds = {(round(o.x0 / 0.015), round(o.x1 / 0.015), round(6 * o.points / a.points)) for o in mine}
        if len(kinds) == 1:
            mine = mine[:1]
        best = max(best, mine, key=len)
    return best


def seen(v: Video, size: tuple[int, int], first: tuple[list[float], bool] | None = None) -> list[float]:
    """The times (s) at which something like words came and went: two and more in turn in one place, or one that is a whole line
    by itself. Reuse the first scan when the reader has already made it."""

    def windows():
        return ((a, v.each(a, b, STEP_FPS, size)) for a, b in v.windows())

    row, faint = first or scan(windows())
    if faint:
        row, _ = scan(windows(), FAINT)
    return row


def scan(windows: Iterable[tuple[float, Iterable[np.ndarray]]], lv: Levels = SHARP) -> tuple[list[float], bool]:
    """(Times of possible words, whether to try faint strokes) across the given stretches of pictures."""
    stirs: list[float] = []
    changed = False

    def watched(pics: Iterable[np.ndarray]) -> Iterable[np.ndarray]:
        nonlocal changed
        old = None
        for pic in pics:
            if old is not None and lv == SHARP:
                diff = _far(pic, old)
                changed = changed or bool(cv2.countNonZero(diff))
                stirs.append(_share(_over(diff, 10)))
            old = pic
            yield pic

    found: list[Thing] = []
    starts = []
    for k, (a, pics) in enumerate(windows):
        off = k * 10_000  # one line of time for all pieces, each far from the next
        starts.append(a)
        found += [replace(t, came=t.came + off, went=t.went + off) for t in things(watched(pics), lv)]
    row = in_turns(found)
    if len(row) < 2:  # single words that look for their place
        row = in_turns(found, anywhere=True)
        row = row if len(row) >= 3 else []
    if not row:
        row = [t for t in found if t.edges >= LINE[0] and t.went - t.came >= LINE[1]][:1]
    times = [starts[t.came // 10_000] + (t.came + t.went) % 20_000 / 2 / STEP_FPS for t in row]
    return times, not row and changed and float(np.median(stirs)) <= CALM
