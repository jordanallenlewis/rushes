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

Two shots of the same speaker look alike, and so does one shot in which the speaker moved: there none of this tells a
transition from speech. What tells it is how the frame is made (`_made_of_both`): one share of both pictures in many
places, pieces of both, a piece that comes from the other edge of a picture, a bar across, or all of it paler than both.
A body that moves makes none of these. What it cannot tell: a cross-fade or a wipe between two moments of one camera
position, where only the speaker differs and moves on meanwhile, a small speaker before a plain wall, a picture that slides off a still one, blinds, blurred
zooms, and effects between two moving cameras.

A cut is no fault: the frame looks like the pictures on its own side of it. A moving camera is none either, because then
nothing around the frame is steady.

`head_fault` checks a cut-out, before and after it is put into the thumbnail: the whole head, in one part, not cut straight.

Invariants:
- The first picture checked is the one the thumbnail uses. Test: tests/test_thumbs_clean.py::test_one_broken_frame_is_checked_at_the_exact_seek
- A made glitch with black blocks and a cross-fade are refused from the first frame to the last. Test: tests/test_thumbs_clean.py::test_a_made_glitch_is_refused_all_the_way_through
- A cut, a moving camera and a dark scene pass. Test: tests/test_thumbs_clean.py::test_clean_frames_pass_also_right_beside_a_cut
- A broken picture that stands still for a while is no scene, also at the start and the end. Test: tests/test_thumbs_clean.py::test_a_broken_picture_that_stands_still_is_refused
- Empty rows and a grid of wrong blocks are refused, in one shot and between two. Test: tests/test_thumbs_clean.py::test_wrong_blocks_that_stand_in_a_shot_for_a_moment_are_refused
- Somebody who walks past is no effect, and a short dark shot is no broken one. Test: tests/test_thumbs_clean.py::test_somebody_who_walks_past_and_a_short_dark_shot_are_clean
- A slide, a wipe, a bar, a flash and a cross-fade between two shots of the same speaker are refused. Test: tests/test_thumbs_clean.py::test_an_effect_between_two_shots_of_the_same_speaker_is_refused
- A speaker who moves in front of a still camera is clean. Test: tests/test_thumbs_clean.py::test_a_speaker_who_moves_before_a_still_camera_is_clean
- A graphic that stands, less light and somebody who passes are clean. Test: tests/test_thumbs_clean.py::test_a_graphic_that_stands_less_light_and_somebody_who_passes_are_clean
- A camera that moves a little and light that changes are clean. Test: tests/test_thumbs_clean.py::test_a_small_move_of_the_camera_and_changing_light_are_clean
- A cut to another picture and back is clean, with all its straight lines. Test: tests/test_thumbs_clean.py::test_a_cut_away_and_back_is_clean
- A head that misses a part is refused. Test: tests/test_thumbs_clean.py::test_a_cut_out_needs_the_whole_head_with_a_clean_edge
- A straight cut across the crown matters even above the face box. Test: tests/test_thumbs_clean.py::test_a_straight_cut_above_the_face_loses_the_crown
- A few stray hairs cannot hide a straight cut. Test: tests/test_thumbs_clean.py::test_stray_hairs_do_not_hide_a_straight_cut
- A straight cut on both sides of a wide tuft is still visible after placement. Test: tests/test_thumbs_clean.py::test_a_tuft_cannot_hide_a_missing_crown
"""

from __future__ import annotations

import itertools
import subprocess
from collections.abc import Callable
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
# between two shots that look alike (`_made_of_both`)
STANDS, STANDS_SHARE = 0.35, 0.5  # of a block's detail that changes at most in 0.16 s, and in how many: a still camera
NEAR, NOT_NEAR = 2, 0.8  # pixels a small movement goes, and what a cross-fade leaves of what such a movement leaves
LOOKS = (3, 6, 9, 15)  # pictures away on each side at which the frame is held against both
DETAIL = 8.0  # grey levels: how far the detail of a block differs when the two pictures show different things there
ONE_SHARE = 0.35  # what a cross-fade may leave unexplained in a block, of the distance to the nearer picture
SEEN = 1.5  # grey levels of the weaker picture in a block: less cannot be seen
FADED = (0.1, 0.25)  # of the picture, and of the blocks that differ: blocks that all hold one share of both
PIECES = (0.3, 0.85, 0.013)  # of the picture that differs, of that explained by the one or the other, and by each at least
SIDES = 0.1  # of the picture on each side of a straight line: blocks of the one here and of the other there
SLID, SLID_MORE = 0.35, 0.2  # how well a part that slid in fits at least, and how much better than what lies there
STAND_BLOCKS = 0.5  # of the blocks of that part, that stay where they are in a picture that stands
SLID_BLOCKS = 0.4  # of its blocks, and of the others, that fit one by one: a speaker who moves spoils only some
PALER, DIMMER = 0.88, 0.7  # contrast left of both pictures in a flash, and in a dip: a lamp or a cloud dims as well
STAYS = 3.0  # grey levels between two pictures with the same light and contrast
PALER_SHARE = 0.2  # of the blocks, that lost the same contrast
BAR, BAR_FLAT, BAR_OVER = 0.03, 3.0, 8.0  # of the width: a bar; grey levels along it, and along the pictures under it
BESIDE_BAR = 0.4  # of the blocks that show something: they are of the pictures the bar parts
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
    sample = f"select='gte(t-start_t,selected_n*{step:g}-0.000001)'"
    picture = f"{sample},scale={width}:{height}:flags=area:in_range=auto:out_range=full,format=gray"
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, start):.3f}", "-t", f"{seconds:.3f}", "-i", str(src)]
    raw = subprocess.run(
        [*cmd, "-an", "-vf", picture, "-fps_mode", "passthrough", "-f", "rawvideo", "-"], capture_output=True
    ).stdout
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


def _detail(frame: np.ndarray) -> np.ndarray:
    """Every block without its own brightness, one row each: a lamp or the camera's exposure changes no detail."""
    cells = _cells(cv2.GaussianBlur(frame.astype(np.float32), (0, 0), 0.7)).reshape(-1, 100)
    return cells - cells.mean(axis=1, keepdims=True)


def _rms(cells: np.ndarray) -> np.ndarray:
    return np.sqrt((cells**2).mean(axis=1))


def _found_near(frame: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """How far each block of the frame is from the most similar place in ``ref`` at most `NEAR` pixels away."""
    f, there = (cv2.GaussianBlur(x.astype(np.float32), (0, 0), 0.7) for x in (frame, ref))
    best = np.full(HEIGHT * WIDTH // 100, np.inf, np.float32)
    for y, x in itertools.product(np.arange(-NEAR, NEAR + 0.1, 0.5), repeat=2):  # between two pixels as well
        by = np.array([[1, 0, x], [0, 1, y]], np.float32)
        moved = cv2.warpAffine(there, by, (WIDTH, HEIGHT), borderMode=cv2.BORDER_REPLICATE)
        best = np.minimum(best, _cells(f - moved).std(axis=(2, 3)).ravel())
    return best


def _one_share(f: np.ndarray, a: np.ndarray, b: np.ndarray, other: np.ndarray, near: Callable[[], np.ndarray]) -> bool:
    """Whether many of the blocks that differ (``other``) hold the same share of both pictures: a cross-fade. What moves is
    at another place in the frame, and holds no share of what was there before and after; when it moved a little only, it
    is found close by in one of them (``near``: `_found_near`)."""
    moved, now = (b - a)[other], (f - a)[other]
    size = _rms(moved)
    shares = (now * moved).mean(axis=1) / size**2
    order = np.argsort(shares)
    weight = np.cumsum(size[order])
    share = float(shares[order][np.searchsorted(weight, weight[-1] / 2)])
    if not 0.05 < share < 0.95:
        return False
    left = _rms(now - share * moved)
    less = min(share, 1 - share) * size  # what the frame holds of the picture it has less of
    fits = (left < np.maximum(ONE_SHARE * less, 1.5)) & (less > SEEN)

    def many() -> bool:
        return bool(fits.sum() >= FADED[0] * len(f) and fits.mean() >= FADED[1])

    if not many():
        return False
    fits &= left < NOT_NEAR * near()[other]
    return many()


def _pieces(f: np.ndarray, a: np.ndarray, b: np.ndarray, other: np.ndarray) -> bool:
    """Whether the frame is put together from blocks of both pictures: nearly all of it, or on two sides of a line."""
    size, to_a, to_b = _rms(b - a), _rms(f - a), _rms(f - b)
    old, new = other & (to_a < 0.4 * size) & (to_b > 0.6 * size), other & (to_b < 0.4 * size) & (to_a > 0.6 * size)
    if other.mean() < PIECES[0]:
        return False  # somebody moves
    if (old | new).sum() >= PIECES[1] * other.sum() and min(old.mean(), new.mean()) >= PIECES[2]:
        return True
    grids = [x.reshape(HEIGHT // 10, WIDTH // 10) for x in (old, new)]
    for axis in (0, 1):
        one, two = (np.cumsum(grid.sum(axis=axis)) for grid in grids)
        for here, there in ((one, two), (two, one)):
            right = np.minimum(here, there[-1] - there)
            wrong = there + here[-1] - here
            if ((right >= SIDES * len(f)) & (wrong <= 0.1 * (here + there[-1] - there))).any():
                return True
    return False


def _alike(one: np.ndarray, other: np.ndarray) -> float:
    """How well two parts of pictures without their coarse light fit, 0 to 1; 0 where there is nothing to see."""
    x, y = one.ravel(), other.ravel()
    a, b = float(x @ x), float(y @ y)
    return float(x @ y) / (a * b) ** 0.5 if min(a, b) > 16 * x.size else 0.0


def _there(frame: np.ndarray, ref: np.ndarray, at: int) -> float:
    """How well the frame from row ``at`` on fits the same place in ``ref``, also when all of the frame lies a small movement
    away from ``ref``: then the rows before fit there as well."""
    found, size = [0.0], len(ref)
    for by in range(-8, 9, 2):
        start, end = max(0, -by), min(size, size - by)
        if by == 0 or _alike(frame[start:at], ref[start + by : at + by]) >= 0.6:
            found.append(_alike(frame[at:end], ref[at + by : end + by]))
    return max(found)


def _blocks_alike(one: np.ndarray, other: np.ndarray) -> float:
    """The share of the blocks with some detail in which two parts of pictures show the same."""
    rows, cols = (n // 10 for n in one.shape)
    cut = [x[: 10 * rows, : 10 * cols].reshape(rows, 10, cols, 10).swapaxes(1, 2).reshape(-1, 100) for x in (one, other)]
    a, b = (x - x.mean(axis=1, keepdims=True) for x in cut)
    size, theirs = _rms(a), _rms(b)
    seen = np.maximum(size, theirs) > 5
    if seen.sum() < 3:
        return 0.0
    return float(((a * b).mean(axis=1)[seen] > 0.75 * size[seen] * theirs[seen]).mean())


def _slid(frame: np.ndarray, a: np.ndarray, b: np.ndarray, sides: list[np.ndarray]) -> bool:
    """Whether the picture ``b`` comes in from any side, and pushes ``a`` out or covers it: then the part of the frame at one
    edge is what lies at the other edge of ``b``. A camera that turns and somebody who walks show something else there.
    Stripes look like that as well, but stay where they are in the next pictures on one of the ``sides``."""
    beside = [side[:2] for side in sides if len(side) > 1]
    fine = [x.astype(np.float32) for x in (frame, a, b, *itertools.chain(*beside))]
    fine = [x - cv2.GaussianBlur(x, (0, 0), 10) for x in fine]
    for turned in (fine, [x.T for x in fine], [x[::-1] for x in fine], [x.T[::-1] for x in fine]):
        f, old, new, *near = map(np.ascontiguousarray, turned)
        for by in range(10, len(f) - 9):
            at = len(f) - by
            comes = _alike(f[at:], new[:by])
            if comes < SLID:
                continue
            fits, rest = max(((_alike(f[:at], x), i) for i, x in enumerate((old[by:], old[:at]))))
            if fits < SLID or comes - SLID_MORE < max(_there(f, x, at) for x in (old, new)):
                continue
            # a pole that passes lies at the one edge and then at the other: what is the same all along does not count
            came, lay = (x - x.mean(axis=1, keepdims=True) for x in (f[at:], new[:by]))
            if min(_blocks_alike(came, lay), _blocks_alike(f[:at], (old[by:], old[:at])[rest])) < SLID_BLOCKS:
                continue
            stays = [_blocks_alike(f[at:], x[at:]) >= STAND_BLOCKS for x in near]
            if not any(all(stays[i : i + 2]) for i in range(0, len(stays), 2)):
                return True
    return False


def _paler(frame: np.ndarray, a: np.ndarray, b: np.ndarray, sides: list[np.ndarray]) -> bool:
    """Whether the frame has less contrast than both pictures, and is one of them all the same: a flash, or a dip to black
    or white. Only one side needs to show the same: the other one may be the next shot. Light alone makes a picture
    brighter with more contrast, never with less. A lamp that went out, haze and a plain card are the same in the next
    pictures on one of the ``sides``."""
    light = np.array([frame.mean(), frame.std()])
    if any(len(side) > 1 and all(np.abs(light - [x.mean(), x.std()]).max() < STAYS for x in side[:2]) for side in sides):
        return False
    f, known = _detail(frame), False
    now = _rms(f)
    for ref in (a, b):
        known_as = _detail(ref)
        was = _rms(known_as)
        there = was > 6
        if there.sum() < 20:
            return False
        limit = PALER if frame.mean() > ref.mean() + 2 else DIMMER
        left = now[there] / was[there]
        if np.median(left) >= limit:
            return False
        same = (f * known_as).mean(axis=1)[there] > 0.9 * was[there] * now[there]
        usual = float(np.median(left[same])) if same.sum() >= 10 else 1.0
        known |= usual < limit and np.mean(same & (np.abs(left - usual) < 0.12 * max(usual, 0.3))) >= PALER_SHARE
        known |= bool(np.mean(left < 0.3) >= 0.9)  # hardly anything is left
    return bool(known)


def _bars(frame: np.ndarray, refs: list[np.ndarray]) -> list[tuple[int, int]]:
    """The bars in one colour that go from edge to edge where ``refs`` have a picture: first and last column, or row."""
    found = []
    for turn in (np.asarray, np.transpose):
        f, *old = (turn(x).astype(np.float32) for x in (frame, *refs))
        flat = np.logical_and.reduce([f.std(axis=0) < BAR_FLAT, *(x.std(axis=0) > BAR_OVER for x in old)])
        for x in old:  # it covers what was there: a plain wall that somebody's hand crossed is the same wall
            flat &= np.median(np.abs(f - x), axis=0) > BAR_OVER
        level, start = f.mean(axis=0), None
        for i in range(len(flat) + 1):
            goes_on = i < len(flat) and flat[i] and (start is None or abs(level[i] - level[i - 1]) < BAR_FLAT)
            if start is not None and not goes_on:
                if i - start >= BAR * len(flat):
                    found.append((start, i))
                start = None
            if start is None and i < len(flat) and flat[i]:
                start = i
        found.append((-1, -1))  # what follows goes the other way
    return found


def _bar(frame: np.ndarray, refs: list[np.ndarray], sides: list[np.ndarray]) -> bool:
    """Whether a bar goes across the picture between ``refs``. A page has such margins too, but nothing of ``refs`` beside
    them; and a title or a panel stands where it is in the next pictures on one of the ``sides``."""
    bars = _bars(frame, refs)
    if len(bars) == 2:
        return False
    f = _detail(frame)
    size, theirs = _rms(f), np.zeros(len(f), bool)
    for ref in map(_detail, refs):
        theirs |= _rms(f - ref) < 0.5 * np.maximum(size, _rms(ref))
    if not (size > DETAIL).any() or theirs[size > DETAIL].mean() < BESIDE_BAR:
        return False

    def as_it_was(x: np.ndarray) -> bool:
        others = _bars(x, refs)
        return len(others) == len(bars) and all(
            abs(p - q) <= 1 for one, two in zip(bars, others, strict=True) for p, q in zip(one, two, strict=True)
        )

    return not any(len(side) > 1 and as_it_was(side[0]) and as_it_was(side[1]) for side in sides)


def _stands(picture: np.ndarray, next_to_it: np.ndarray) -> bool:
    """Whether the camera stands still there: most of what can be seen stays where it is. A speaker may move."""
    one, other = _detail(picture), _detail(next_to_it)
    size = np.maximum(_rms(one), _rms(other))
    seen = size > DETAIL
    return not seen.any() or float((_rms(one - other)[seen] < STANDS * size[seen]).mean()) >= STANDS_SHARE


def _made_of_both(frame: np.ndarray, before: np.ndarray, after: np.ndarray, reach: int) -> str | None:
    """What transition the frame is a part of, also when the pictures ``reach`` steps before and after it look alike."""
    i, j = min(reach, len(before)) - 1, min(reach, len(after)) - 1
    if min(i, j) < 2:
        return None
    a, b = before[i], after[j]
    if _paler(frame, a, b, [before, after]):
        return EFFECT
    if not (_stands(a, before[i - 2]) and _stands(b, after[j - 2])):
        return None  # a moving camera shows other things all the time
    f, one, two = (_detail(x) for x in (frame, a, b))
    along = (one * two).mean(axis=1) / np.maximum((one * one).mean(axis=1), 1)
    other = _rms(two - along[:, None] * one) > DETAIL
    if other.sum() >= 15:
        other &= _found_near(b, a) > DETAIL / 2  # a little drift makes other blocks, too
    if other.sum() >= 15:

        def near() -> np.ndarray:
            return np.minimum(_found_near(frame, a), _found_near(frame, b))

        if _one_share(f, one, two, other, near) or _pieces(f, one, two, other):
            return TWO_PICTURES
    # a pole or a coat that passes in one shot is no wipe: the pictures on both sides are the same
    between = other.mean() >= PIECES[0]
    return EFFECT if (between and _bar(frame, [a, b], [before, after])) or _slid(frame, a, b, [before, after]) else None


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
    for reach in LOOKS:
        if why := _made_of_both(frame, before, after, reach):
            return why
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
        for reach in (1.6, 2.4, FAR_S):  # a slow fade: each picture looks like the ones beside it
            steps = round(reach / FAR_STEP_S)
            if not same and _is_mix(frame, *(side[min(steps, len(side)) - 1] for side in (before, after))):
                return TWO_PICTURES
            if why := _made_of_both(frame, before, after, steps):
                return why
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
    part = parts == main
    outline = part.argmax(axis=0)
    top = outline[round(middle - 0.3 * wide) : round(middle + 0.3 * wide)]
    # Look for the line across the full face width. A tuft can cover most of the middle.
    across = outline[round(middle - 0.5 * wide) : round(middle + 0.5 * wide)]
    heights = np.bincount(across, minlength=head.shape[0] + 1)
    heights[0] = 0  # row zero may be the edge of the sample
    aligned = heights[:-1] + heights[1:]
    for row in np.flatnonzero(aligned > 0.5 * top.size):
        # A tuft stands clear of the line. A rounded crown rises through the row just above it.
        tuft = np.count_nonzero((top > 0) & (top < row - 1))
        flat = np.count_nonzero((top == row) | (top == row + 1))
        beyond = aligned[row] - flat
        if flat and aligned[row] >= 0.8 * (top.size - tuft + beyond):
            return HEAD_STRAIGHT
    # an outline that stays in one column, where the picture itself does not end (wide hair may reach past its edge)
    ends = [max(0.0, -x0 * scale), min(float(head.shape[1]), (alpha.shape[1] - x0) * scale) - 1]
    side = [np.where(part.any(axis=1), part.argmax(axis=1), -1)]
    side.append(np.where(part.any(axis=1), part.shape[1] - 1 - part[:, ::-1].argmax(axis=1), -1))
    run = round(STRAIGHT * 120)
    for edge in side:
        for top in range(0, round(chin) - run):
            line = edge[top : top + run]
            if line.min() > ends[0] + 2 and line.max() < ends[1] - 2 and np.ptp(line) <= 1:
                return HEAD_STRAIGHT
    return None
