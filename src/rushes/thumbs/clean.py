"""Whether a frame is a clean picture: no transition, no effect between two scenes, no broken blocks, no cut head (#1073).

One frame alone does not tell: black blocks may be a dark room. So a frame is held against the second before it and the
second after it, small and grey (`frame_fault`):

- **Two pictures at once:** the frame is a blend of what comes before and after (a cross-fade, a fade), or some of its
  blocks show the one and some the other (a wipe, blocks that froze).
- **An effect between two scenes:** the picture is steady before and after, and this frame looks like neither.
- **Broken:** black blocks or full-width edges that neither side has; the same on the face alone.

A broken picture can stand still for a second or two, and a cross-fade can take five: then the second around the frame
looks like a scene. Where a frame gives reason for doubt (`_doubtful`), it is held against the scenes further away as well
(`_far_fault`).

A cut is no fault: the frame looks like the pictures on its own side of it. A moving camera is none either, because then
nothing around the frame is steady.

`head_fault` checks a cut-out, before and after it is put into the thumbnail: the whole head, in one part, not cut straight.

Invariants:
- A made glitch with black blocks and a cross-fade are refused from the first frame to the last. Test: tests/test_thumbs_clean.py::test_a_made_glitch_is_refused_all_the_way_through
- A cut, a moving camera and a dark scene pass. Test: tests/test_thumbs_clean.py::test_clean_frames_pass_also_right_beside_a_cut
- A broken picture that stands still for a while is no scene, also at the start and the end. Test: tests/test_thumbs_clean.py::test_a_broken_picture_that_stands_still_is_refused
- Empty rows and a grid of wrong blocks are refused, in one shot and between two. Test: tests/test_thumbs_clean.py::test_wrong_blocks_that_stand_in_a_shot_for_a_moment_are_refused
- Somebody who walks past is no effect, and a short dark shot is no broken one. Test: tests/test_thumbs_clean.py::test_somebody_who_walks_past_and_a_short_dark_shot_are_clean
- A cut to another picture and back is clean, with all its straight lines. Test: tests/test_thumbs_clean.py::test_a_cut_away_and_back_is_clean
- A head that misses a part is refused. Test: tests/test_thumbs_clean.py::test_a_cut_out_needs_the_whole_head_with_a_clean_edge
"""

from __future__ import annotations

import itertools
import subprocess
from pathlib import Path

import cv2
import numpy as np

from .. import damage

AROUND_S = 1.2  # how far on each side a frame is compared: longer than most transitions
STEP_S = 0.08  # between two compared pictures: two frames at 25 fps
HOLD_S = 0.24  # a picture that stays this long belongs to a scene
WIDTH, HEIGHT = 160, 180  # as tall as `rushes.damage` reads its frames
BLEND = (0.12, 0.88)  # the share of the later picture in a blend
BLEND_LEFT = 0.45  # what a blend may leave unexplained, of the distance to the nearer of the two pictures
APART = 12.0  # mean grey levels between two pictures, or two blocks, that show different things
SAME = 5.0  # and between two that show the same
MIXED, EXPLAINED = 0.15, 0.75  # of the blocks that changed: from each side, and from both together
FAR_S, FAR_STEP_S = 4.0, 0.16  # the second look: how far, and between two pictures
DRIFT = 3.0  # mean grey levels between a second before and a second after, from which a picture may be slowly fading
LINE_STEP, LINES = 14.0, 200  # grey levels across a new straight edge, and how long all of them are, across and down
GRIDS, ON_GRID = (8.0, 16 / 3, 32 / 3), 0.8  # pixels between the lines of a codec's grid, and the share of edges on it
BLACK_EDGE = 60  # pixels of straight edges around black blocks
RETURNS = (0.32, 0.64, 0.96, 1.6, 2.4)  # seconds away at which the pictures around a broken one are looked at
STILL = 0.5  # of the blocks beside empty rows that must be the picture of a neighbour
FULL = 0.7  # of the blocks of a neighbour that have a picture where this one is empty
HOLE = 0.15  # of the picture: empty rows
EMPTY = 0.6  # grey levels within a block without any picture: even a plain wall has more grain
CUT_OUT, CUT_RUN = 25.0, 15  # grey levels between a black block and what is beside it, and rows or columns of such an edge
BLACK, FLAT = 14.0, 3.0  # a block this dark without any grain
BLOCKS = 0.08  # of the picture: black blocks that neither side has
FACE_COVER, CROWN_COVER = 0.93, 0.75  # how much of the face and of the hair above it a cut-out holds
STRAIGHT = 0.6  # of the face height: a natural outline is never straight for so long

TWO_PICTURES = "two pictures at once: the middle of a transition"
EFFECT = "the middle of an effect between two scenes"
BLACK_BLOCKS = "large black blocks"
BROKEN = "broken into strips"
BLOCKS_WRONG = "blocks that do not belong to the picture"
FACE_BROKEN = "the face is cut into pieces"
HEAD_MISSING = "a part of the head is missing"
HEAD_AT_EDGE = "the edge of the picture cuts through the head"
HEAD_STRAIGHT = "the head is cut off in a straight line"


def _read(src: Path | str, start: float, seconds: float, step: float = STEP_S, times: int = 4) -> np.ndarray:
    """Grey pictures (N, ``times`` * HEIGHT, ``times`` * WIDTH), one every ``step`` from ``start`` on: the first is the frame
    at ``start``."""
    width, height = times * WIDTH, times * HEIGHT
    picture = f"fps={1 / step:g},scale={width}:{height}:flags=area:in_range=auto:out_range=full,format=gray"
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, start):.3f}", "-t", f"{seconds:.3f}", "-i", str(src)]
    raw = subprocess.run([*cmd, "-an", "-vf", picture, "-f", "rawvideo", "-"], capture_output=True).stdout
    return np.frombuffer(raw[: len(raw) // (width * height) * width * height], np.uint8).reshape(-1, height, width)


def _small(frames: np.ndarray, face: list[float] | None = None) -> np.ndarray:
    """The pictures, or the ``face`` ([x, y, w, h] in shares) in them, at the size they are compared at."""
    if face:
        x, y, w, h = (max(0.0, face[0]), max(0.0, face[1]), face[2], face[3])
        rows, cols = frames.shape[1:]
        frames = frames[:, int(y * rows) : max(int(y * rows) + 1, int((y + h) * rows)), int(x * cols) : int((x + w) * cols) + 1]
    made = [cv2.resize(frame, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA) for frame in frames]
    return np.stack(made) if made else np.zeros((0, HEIGHT, WIDTH), np.uint8)


def _views(frames: np.ndarray) -> np.ndarray:
    return damage._features(_narrow(frames))[3]


def _narrow(frames: np.ndarray) -> np.ndarray:
    return np.stack([cv2.resize(f, (damage.WIDTH, HEIGHT), interpolation=cv2.INTER_AREA) for f in frames])


def _held(view: np.ndarray, views: np.ndarray) -> int:
    """How many of ``views`` in a row, from the nearest, show the same as ``view``."""
    if not len(views):
        return 0
    same = damage._same_view(views, view)
    return len(views) if same.all() else int(np.argmin(same))


def _steady(views: np.ndarray, need: int) -> int | None:
    """Where the nearest scene starts: the first of ``need`` pictures in a row that all show the same."""
    for i in range(len(views) - need):
        if damage._same_view(views[i + 1 : i + 1 + need], views[i]).all():
            return i
    return None


def _cells(frame: np.ndarray) -> np.ndarray:
    """The picture as 18 x 16 blocks of 10 x 10 pixels."""
    return frame.astype(np.float32).reshape(HEIGHT // 10, 10, WIDTH // 10, 10).swapaxes(1, 2)


def _black(frame: np.ndarray) -> float:
    cells = _cells(frame)
    return float(((cells.mean(axis=(2, 3)) < BLACK) & (cells.std(axis=(2, 3)) < FLAT)).mean())


def _is_mix(frame: np.ndarray, a: np.ndarray, b: np.ndarray) -> bool:
    """Whether ``frame`` is a blend of two different pictures, or shows blocks of both."""
    f, a, b = (cv2.GaussianBlur(x.astype(np.float32), (0, 0), 2) for x in (frame, a, b))
    delta = b - a
    size = float((delta**2).mean())
    if size**0.5 < APART:
        return False
    share = float(((f - a) * delta).mean() / size)
    left = float((((f - a) - share * delta) ** 2).mean()) ** 0.5
    nearer = min(float(((f - a) ** 2).mean()), float(((f - b) ** 2).mean())) ** 0.5
    if BLEND[0] < share < BLEND[1] and left < BLEND_LEFT * nearer:
        return True
    to_a, to_b, moved = (np.abs(_cells(x)).mean(axis=(2, 3)) for x in (f - a, f - b, delta))
    changed = moved > APART
    if changed.mean() < 0.2:
        return False
    old, new = changed & (to_a < SAME) & (to_b > APART), changed & (to_b < SAME) & (to_a > APART)
    # a fast camera makes blocks match by chance, but never most of them
    return bool(min(old.sum(), new.sum()) >= MIXED * changed.sum() and (old | new).sum() >= EXPLAINED * changed.sum())


def _strips(frame: np.ndarray, refs: list[np.ndarray]) -> bool:
    """Whether the frame has many full-width edges that none of ``refs`` has."""
    rows = damage._features(_narrow(np.stack([frame, *refs])))[2]
    return bool(refs) and all(bool(damage._banded(rows[:1], ref)[0]) for ref in rows[1:])


def fault(frame: np.ndarray, before: np.ndarray, after: np.ndarray) -> str | None:
    """What is wrong with ``frame``, given the pictures before and after it, nearest first; None when it is a clean one."""
    need = round(HOLD_S / STEP_S)
    views = [_views(side) if len(side) else np.zeros((0, 96), np.float32) for side in (before, after)]
    view = _views(frame[None])[0]
    held = [_held(view, side) for side in views]
    scenes = [_steady(side, need) for side in views]
    # in one and the same shot something may pass: then the picture has parts of both sides as well
    passing = len(before) > 0 and len(after) > 0 and bool(damage._same_view(views[0][-1:], views[1][-1])[0])
    for reach in () if passing else (need, 2 * need, 3 * need, 5 * need):
        i, j = min(reach, len(before)) - 1, min(reach, len(after)) - 1
        if i < 0 or j < 0 or damage._same_view(views[1][j : j + 1], views[0][i])[0]:
            continue
        if _is_mix(frame, before[i], after[j]):
            return TWO_PICTURES
    own = [side[min(count, len(side)) - 1] for side, count in zip((before, after), held, strict=True) if count >= need]
    refs = own or [side[at] for side, at in zip((before, after), scenes, strict=True) if at is not None]
    refs = refs or [side[-1] for side in (before, after) if len(side)]
    if refs and _black(frame) >= max(_black(ref) for ref in refs) + BLOCKS:
        return BLACK_BLOCKS
    if _strips(frame, refs):
        return BROKEN
    if not own and None not in scenes:
        near = [side[at] for side, at in zip(views, scenes, strict=True)]
        ends = [side[-1] for side in views]
        if not any(damage._same_view(one[None], other)[0] for one, other in (near, ends)):  # else it passed through one shot
            return EFFECT
    return None


def _runs(marks: np.ndarray, length: int = CUT_RUN) -> np.ndarray:
    """Only the marks that stand in a column of at least ``length``."""
    run = np.ones((length, 1), np.uint8)
    return cv2.morphologyEx(marks.astype(np.uint8), cv2.MORPH_OPEN, run, borderType=cv2.BORDER_CONSTANT, borderValue=0)


def _hard_black(frame: np.ndarray) -> bool:
    """Whether black in the frame ends in long straight edges, as missing blocks do and a dark room does not. A bar along
    the whole picture is no block."""
    long = 0
    for picture in (frame.astype(np.float32), frame.astype(np.float32).T):
        step = picture[:, 2:] - picture[:, :-2]
        edge = ((picture[:, :-2] < BLACK) & (step > CUT_OUT)) | ((picture[:, 2:] < BLACK) & (step < -CUT_OUT))
        long += int(_runs(edge & (edge.mean(axis=0) < 0.95)).any(axis=1).sum())
    return long >= BLACK_EDGE


def _empty_rows(frame: np.ndarray) -> np.ndarray:
    """The rows of blocks in one colour from one side to the other, at least three together: what a decoder leaves where
    data is missing."""
    cells = _cells(frame)
    plain = (cells.std(axis=(2, 3)) < EMPTY).all(axis=1) & (np.ptp(cells.mean(axis=(2, 3)), axis=1) < 2 * EMPTY)
    return cv2.morphologyEx(plain.astype(np.uint8)[:, None], cv2.MORPH_OPEN, np.ones((3, 1), np.uint8))[:, 0].astype(bool)


def _full(frame: np.ndarray, rows: np.ndarray) -> bool:
    """Whether there is a picture nearly everywhere in these ``rows``, and no plain background."""
    return float((_cells(frame)[rows].std(axis=(2, 3)) > 2 * EMPTY).mean()) >= FULL


def _grid_blocks(frame: np.ndarray, refs: list[np.ndarray]) -> bool:
    """Whether the frame is full of straight edges that none of ``refs`` has, and nearly all of them lie on the grid in
    which a codec stores its blocks. The lines of a house or a page lie anywhere."""
    found: list[tuple[np.ndarray, np.ndarray]] = []
    # the compared picture is narrower than the real one: the same block is about 8 pixels wide and 16 tall in it
    for turn, length in ((np.asarray, CUT_RUN), (np.transpose, CUT_RUN // 2)):
        step, *old = (np.abs(np.diff(turn(x).astype(np.float32), axis=1)) for x in (frame, *refs))
        known = np.logical_or.reduce([step < 0, *(cv2.dilate(x, np.ones((5, 5), np.uint8)) > LINE_STEP / 2 for x in old)])
        lines = _runs((step > LINE_STEP) & ~known, length).sum(axis=0)
        found.append((np.arange(1, len(lines) + 1), lines))
    if min(int(lines.sum()) for _at, lines in found) < LINES:
        return False
    fits = [
        [lines[np.abs(at / pitch - np.round(at / pitch)) * pitch < 0.8].sum() >= ON_GRID * lines.sum() for at, lines in found]
        for pitch in GRIDS
    ]
    # without the pictures beside it the scene's own lines count as well: then one direction is reason enough for doubt
    return any(all(both) if refs else any(both) for both in fits)


def _doubtful(frame: np.ndarray, before: np.ndarray, after: np.ndarray) -> bool:
    """Whether a frame that looks clean beside the second around it needs a look further away: it has black blocks,
    empty rows or a grid of its own, or the picture changes evenly through it."""
    if _black(frame) >= BLOCKS and _hard_black(frame):
        return True
    if _empty_rows(frame).mean() >= HOLE or _grid_blocks(frame, []):
        return True
    reach = min(len(before), len(after)) - 1
    if reach < 0:
        return False
    f, a, b = (cv2.GaussianBlur(x.astype(np.float32), (0, 0), 2) for x in (frame, before[reach], after[reach]))
    size = float(((b - a) ** 2).mean()) ** 0.5
    return size > DRIFT and float(((f - (a + b) / 2) ** 2).mean()) ** 0.5 < BLEND_LEFT * size / 2


def _apart(one: np.ndarray, other: np.ndarray) -> np.ndarray:
    """How far each block of two pictures is apart, in mean grey levels."""
    return np.abs(_cells(one) - _cells(other)).mean(axis=(2, 3))


def _wrong_blocks(frame: np.ndarray, before: np.ndarray, after: np.ndarray) -> bool:
    """Whether a frame has blocks that the pictures on both sides do not have: a grid of them, or empty rows in what is
    otherwise the picture beside it."""
    steps = [round(reach / FAR_STEP_S) - 1 for reach in RETURNS]
    near = [[side[i] for i in steps if i < len(side)] for side in (before, after)]
    empty = _empty_rows(frame)
    for refs in itertools.product(*near):
        if min((_apart(frame, ref) > APART).mean() for ref in refs) < BLOCKS:
            continue  # the same broken picture still
        hole = empty
        if (
            hole.mean() >= HOLE
            and all(_full(ref, hole) for ref in refs)
            and any((_apart(frame, ref)[~hole] < APART).mean() >= STILL for ref in refs if not hole.all())
        ):
            return True
        if _grid_blocks(frame, list(refs)):
            return True
    return False


def _far_fault(frame: np.ndarray, before: np.ndarray, after: np.ndarray) -> str | None:
    """`fault` of a doubtful frame beside the scenes further away: the first one on each side that shows something else."""
    view, views = (
        _views(frame[None])[0],
        [_views(side) if len(side) else np.zeros((0, 96), np.float32) for side in (before, after)],
    )
    same = False
    if len(before) and len(after):
        if _wrong_blocks(frame, before, after):
            return BLOCKS_WRONG
        same = bool(damage._same_view(views[0][-1:], views[1][-1])[0])  # what differs only passes through the shot
        for reach in () if same else (1.6, 2.4, FAR_S):  # a slow fade: each picture looks like the ones beside it
            if _is_mix(frame, *(side[min(round(reach / FAR_STEP_S), len(side)) - 1] for side in (before, after))):
                return TWO_PICTURES
    need, whole = round(HOLD_S / FAR_STEP_S) + 1, round(FAR_S / FAR_STEP_S) - 1
    refs = []
    for side, seen in zip((before, after), views, strict=True):
        gone = _held(view, seen)
        at = _steady(seen[gone:], need) if gone < len(seen) else None
        if at is not None:
            refs.append(side[gone + at])
        elif len(side) >= whole:  # a long shot
            return None
    if not refs:
        return None
    if len(refs) == 2 and not same and _is_mix(frame, *refs):
        return TWO_PICTURES
    if _black(frame) >= max(map(_black, refs)) + BLOCKS and _hard_black(frame):
        return BLACK_BLOCKS
    return None  # strips alone tell nothing here: a page or a horizon has them as well


def frame_fault(src: Path | str, t: float, face: list[float] | None = None) -> str | None:
    """Why the frame at rush time ``t`` makes no thumbnail; None when it is a clean picture, or cannot be judged (a still
    file). ``face``: the box ``[x, y, w, h]`` of a face in shares of the picture, which is then checked alone as well."""
    frames = _read(src, t, AROUND_S + STEP_S)
    if not len(frames):
        return None
    start = max(0.0, t - AROUND_S)
    before = _read(src, start, t - start - STEP_S / 2)[::-1] if t - start > STEP_S else frames[:0]
    small, back, on = _small(frames[:1])[0], _small(before), _small(frames[1:])
    if why := fault(small, back, on):
        return why
    if _doubtful(small, back, on):
        start = max(0.0, t - FAR_S)
        far = _read(src, start, t - start - FAR_STEP_S / 2, FAR_STEP_S, 1)[::-1] if t - start > FAR_STEP_S else frames[:0]
        if why := _far_fault(small, far, _read(src, t, FAR_S + FAR_STEP_S, FAR_STEP_S, 1)[1:]):
            return why
    if face and min(face[2:]) > 0.02:
        beside = [_small(side[:1], face)[0] for side in (before, frames[1:]) if len(side)]
        if _strips(_small(frames[:1], face)[0], beside):
            return FACE_BROKEN
    return None


def head_fault(alpha: np.ndarray, face: list[float] | tuple[float, ...]) -> str | None:
    """What is wrong with the head of a cut-out (``alpha`` 0 to 1, ``face`` as ``[x, y, w, h]`` in its pixels); None when it
    is whole and its outline is a natural one."""
    x, y, w, h = (float(v) for v in face[:4])
    if w < 8 or h < 8:
        return None
    if x < 0 or y < 0 or x + w > alpha.shape[1] or y + h > alpha.shape[0]:
        return HEAD_AT_EDGE
    # the head at one size, 120 pixels from forehead to chin, with room around it
    scale = 120 / h
    x0, y0, x1, y1 = x - 0.4 * w, y - 0.5 * h, x + 1.4 * w, y + 1.05 * h
    matrix = np.float32([[scale, 0, -x0 * scale], [0, scale, -y0 * scale]])
    size = (round((x1 - x0) * scale), round((y1 - y0) * scale))
    small = cv2.resize(alpha.astype(np.float32), None, fx=min(1.0, scale), fy=min(1.0, scale), interpolation=cv2.INTER_AREA)
    left = scale / min(1.0, scale)
    matrix[:, :2] = np.eye(2, dtype=np.float32) * left
    head = cv2.warpAffine(small, matrix, size, flags=cv2.INTER_LINEAR)
    rows, cols = np.mgrid[0 : head.shape[0], 0 : head.shape[1]]
    middle, chin, wide = (x + w / 2 - x0) * scale, (y + h - y0) * scale, w * scale
    oval = ((cols - middle) / (0.42 * wide)) ** 2 + ((rows - (chin - 60)) / 54) ** 2 <= 1
    if float(head[oval].mean()) < FACE_COVER or float((head[oval] > 0.5).mean()) < FACE_COVER:
        return HEAD_MISSING
    crown = head[round(chin - 126) : round(chin - 112), round(middle - 0.2 * wide) : round(middle + 0.2 * wide)]
    if crown.size and float(crown.mean()) < CROWN_COVER:
        return HEAD_MISSING
    solid = (head > 0.5).astype(np.uint8)
    _count, parts = cv2.connectedComponents(solid)
    main = parts[round(chin - 60), round(middle)]
    if main == 0 or solid.sum() > 1.1 * (parts == main).sum():
        return HEAD_MISSING
    # an outline that stays in one column, where the picture itself does not end (wide hair may reach past its edge)
    ends = [max(0.0, -x0 * scale), min(float(head.shape[1]), (alpha.shape[1] - x0) * scale) - 1]
    part = parts == main
    side = [np.where(part.any(axis=1), part.argmax(axis=1), -1)]
    side.append(np.where(part.any(axis=1), part.shape[1] - 1 - part[:, ::-1].argmax(axis=1), -1))
    run = round(STRAIGHT * 120)
    for edge in side:
        for top in range(0, round(chin) - run):
            line = edge[top : top + run]
            if line.min() > ends[0] + 2 and line.max() < ends[1] - 2 and np.ptp(line) <= 1:
                return HEAD_STRAIGHT
    return None
