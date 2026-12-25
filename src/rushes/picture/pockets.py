"""Half see-through patches: a gap between an arm and the body that the matte is only half sure about (#1020).

When the arm moves, the small gap beside it opens or closes within a few frames. The model then answers "about half" for
the whole patch, on the frames it looks at itself too, and the background shines through the person for a moment. No
real thing looks like that: each point of the patch shows either the subject or the room. `settle` decides which, from
one kind of evidence only: **the model's own sure answer for the same picture**. While the picture at a place stands
still, it shows one thing, so what the model surely says there on enough frames before or after holds for the doubt too.

1. An answer counts when it lasts. A sure answer of up to `BLIP` frames with doubt or the opposite on both sides is what
   a dropout looks like (`rushes.picture.dropout`), so it says nothing; neither does a part that was put back.
2. The answers must agree: at least `ENOUGH` frames on one side of the doubt, or `AROUND` in all when they lie on both
   sides. A single frame never decides. One-sided evidence does not overrule a model that leans clearly the other way.
3. The picture has not changed from those frames to this one, frame by frame, nor since the patch was settled.
4. A patch gets its answer as a whole, or none: where a solid part of it has no answer, all of it is left alone.

**On doubt nothing is done.** The patch stays as the model made it, to the last bit, and the final check reports it: a
visible fault with a warning is better than a hole, or a filled gap, that nobody is told about. So a gap or a hand that the
model doubts all along, that moves, or behind which the picture moves (a moving camera, a screen), is left half
see-through. A patch that was settled and then loses its evidence is left alone for the rest of the doubt, so it does not
come and go. What nothing here can tell is a model that is surely wrong for as long as an answer has to last.

Only a patch that is thick, well inside the subject's outline and closed off by it is judged. Hair, soft outlines and the
thin soft rim of a real opening are left to the model. Works on the small grid of `rushes.picture.dropout`.

Invariants:
- A gap that opens over a few frames has no half see-through patch at any stride. Test: tests/test_matte_pockets.py::test_an_opening_gap_is_never_half_see_through
- A gap that shows the room stays open. Test: tests/test_matte_pockets.py::test_a_gap_that_shows_the_room_stays_open
- No frame gets worse than without settling. Test: tests/test_matte_never_worse.py::test_settling_is_never_worse_than_leaving_it
- Few wrong answers make no hole and hide no fault. Test: tests/test_matte_never_worse.py::test_one_wrong_answer_never_makes_a_hole_and_keeps_the_report
- A clean matte passes through untouched. Test: tests/test_matte_pockets.py::test_a_clean_matte_is_left_alone
"""

from __future__ import annotations

import functools
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .alpha_health import CLEAR_ALPHA, _silhouette, soft_components
from .dropout import DIFF_HIGH, DIFF_LOW, REACH, STILL_DIFF, WIDTH, Box, _distance, _picture

__all__ = ["AHEAD", "POCKET_VERSION", "PUT_BACK", "Settled", "half_open", "settle"]

POCKET_VERSION = 3  # cache boundary: bump when a settled pixel can change
SURE = 0.9  # at or above this the matte says subject (the limit of the final check), below CLEAR_ALPHA room
THICK = 2  # px on the measuring grid: a patch holds a diamond of this radius, a soft rim or contour does not
RIM = 6  # px on the measuring grid: how far the soft rim of a thick patch belongs to it
GRAIN = 0.03  # the distance camera noise alone puts between two pictures of the same thing, at most
ALIKE = 0.05  # the room agrees on one change of exposure when it is off by no more than this
CUT_SHARE = 0.5  # more of the picture, or of the subject's place, than this differs between two frames: another shot
BLIP = 2 * REACH - 1  # frames: the longest run `rushes.picture.dropout` can close, one part after the other
ENOUGH = REACH + 1  # frames that must agree on one side of the doubt
AROUND = 3  # ... or in all, when they lie on both sides of it
LEANS = 0.75  # one side alone opens no patch above this mean alpha and fills none below 1 - this
AHEAD = 5 + BLIP  # later frames read for a patch: a gap that opens over five frames, then an answer that lasts
OVERLAP = 0.1  # a patch that shares more than this with one of the frame before is the same patch
REST = 0.15  # a thin rest without an answer, up to this share of the patch, follows the pixels around it
SPOT = 0.02  # ... unless more than this of the patch lies in a solid part of it: something else
CREEP = 0.02  # a place that is this far from its picture over all the frames before shows something else
SETTLED, LEFT, PUT_BACK = 1, 2, 4  # marks on the pixels of a finished frame: decided here, left alone, a dropout put back


def _erode(mask: np.ndarray, r: int) -> np.ndarray:
    """``mask`` eroded by a diamond of radius ``r``. Runs on every frame, so through OpenCV when it is there."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    try:
        import cv2  # type: ignore[import-not-found]  # noqa: PLC0415
    except ImportError:
        return ndi.binary_erosion(mask, iterations=r)
    cross = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    return cv2.erode(mask.astype(np.uint8), cross, iterations=r, borderType=cv2.BORDER_CONSTANT, borderValue=0) > 0


def _near(mask: np.ndarray, r: int) -> np.ndarray:
    return ~_erode(~np.pad(mask, r), r)[r:-r, r:-r]


def half_open(alpha: np.ndarray) -> np.ndarray | None:
    """The pixels of thick half see-through patches enclosed by the subject, with their soft rim; None without one.

    ``alpha``: 0..1 on the measuring grid. Most frames end at the first erosion."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    r = max(1, round(THICK * alpha.shape[1] / WIDTH))
    half = (alpha >= CLEAR_ALPHA) & (alpha < SURE)
    core = _erode(half, r)
    if not core.any():
        return None
    margin = max(1.0, 0.015 * min(alpha.shape))  # the outline's own soft edge, as the final check leaves it out
    filled, interior = _silhouette(alpha > 0.5, margin)
    core &= interior
    if not core.any():
        return None
    labels, outside = soft_components(alpha, margin)
    outside[labels[~filled & (alpha < 0.5)]] = True  # reaches the room around the subject: an outline, not a patch
    core &= ~outside[labels]
    if not core.any():
        return None
    near = ndi.binary_dilation(core, iterations=r + max(1, round(RIM * alpha.shape[1] / WIDTH)))
    patch = half & near & np.isin(labels, np.unique(labels[core]))
    # A patch lies in a solid subject. A matte that is faint all over is another fault, and nothing in it says which way.
    return patch if np.count_nonzero(patch) < np.count_nonzero(alpha >= SURE) else None


def _shot(alphas: Sequence[np.ndarray], rgbs: Sequence[np.ndarray], i: int) -> tuple[int, int]:
    """The frames ``[first, end)`` around ``i`` with no picture cut between them: a sure answer of another shot, a title
    card too, says nothing about this one. Two dark pictures can be alike all over; then the subject is somewhere else."""

    h, w = (n // 8 * 8 for n in rgbs[i].shape[:2])

    @functools.cache
    def small(k: int) -> np.ndarray:  # the mean of 16 pixels in every block of 8 by 8: the noise of a dark room is no cut
        total = np.zeros((h // 8, w // 8, 3), np.uint16)
        for y in range(0, 8, 2):
            for x in range(0, 8, 2):
                total += rgbs[k][y:h:8, x:w:8]
        return total / np.float32(16 * 255)

    def cut(k: int) -> bool:  # between frames k - 1 and k
        a, b = small(k - 1), small(k)
        if float(np.mean(_distance(a, b) > DIFF_LOW)) > CUT_SHARE:
            return True
        one, two = (alphas[j][::4, ::4] >= 0.5 for j in (k - 1, k))
        return bool(np.count_nonzero(one ^ two) > CUT_SHARE * max(1, np.count_nonzero(one | two)))

    first, end = i, i + 1
    while first > 0 and not cut(first):
        first -= 1
    while end < len(rgbs) and not cut(end):
        end += 1
    return first, end


def _smooth(x: np.ndarray, size: int) -> np.ndarray:
    from scipy.ndimage import uniform_filter  # noqa: PLC0415

    return uniform_filter(x, size=(size, size, *(1,) * (x.ndim - 2)), mode="nearest")


def _unlike(a: np.ndarray, b: np.ndarray, size: int) -> np.ndarray:
    """How far two pictures are apart at each pixel (0..1), infinite where either is unknown: the difference that is left
    when camera noise is averaged out, or what remains of the plain distance once `GRAIN` is taken off (a hand with light
    and shade can be as bright as a wall on average). Of the windows that hold a pixel the best one counts, so an edge in
    the picture stays where it is; a pixel whose own colour is clearly another one is judged by that."""
    from scipy.ndimage import minimum_filter  # noqa: PLC0415

    diff = a - b
    known = np.isfinite(diff[..., 0])
    diff[~known] = 0.0
    even = np.max(np.abs(_smooth(diff, size)), axis=-1)
    plain = np.max(np.abs(diff), axis=-1)
    apart = minimum_filter(np.where(known, np.maximum(even, _smooth(plain, size) - GRAIN), np.inf), size, mode="nearest")
    return np.where(known, np.where(plain < DIFF_HIGH, apart, np.maximum(apart, plain)), np.inf)


def _exposure(alphas: Sequence[np.ndarray], rgbs: Sequence[np.ndarray], k: int, i: int) -> np.ndarray:
    """What frame ``k`` is multiplied with to look as bright as frame ``i``, by the room both show around the subject. 1 where
    the room does not agree: a window that darkens or a screen that changes is not the camera."""
    both = (alphas[k][::8, ::8] < CLEAR_ALPHA) & (alphas[i][::8, ::8] < CLEAR_ALPHA)
    if np.count_nonzero(both) < 100:
        return np.ones(3, np.float32)
    then, now = (rgbs[j][::8, ::8][both].astype(np.float32) + 1.0 for j in (k, i))
    gain = np.clip(np.median(now / then, axis=0), 0.5, 2.0).astype(np.float32)
    agree = np.max(np.abs(now - then * gain), axis=-1) <= ALIKE * 255
    return gain if np.count_nonzero(agree) >= 0.9 * len(agree) else np.ones(3, np.float32)


@dataclass(frozen=True)
class Settled:
    """``alpha``: the frame's matte. ``where``: the pixels that were decided. ``marks``: `SETTLED` or `LEFT` on the pixels of
    every patch."""

    alpha: np.ndarray
    where: np.ndarray
    marks: np.ndarray


def _lasting(sure: np.ndarray, begun: bool, ended: bool) -> np.ndarray:
    """``sure`` (n, h, w) without the runs a dropout could be: at most `BLIP` frames long and over before the shot is, on both
    sides. ``begun`` / ``ended``: the first / last frame is the shot's own; else nobody knows how the run goes on there."""
    n = len(sure)
    back = np.zeros(sure.shape, np.int16)  # the length of the run up to here ...
    on = np.zeros(sure.shape, np.int16)  # ... and from here
    for k in range(n):
        back[k] = np.where(sure[k], (back[k - 1] if k else 0) + 1, 0)
    for k in reversed(range(n)):
        on[k] = np.where(sure[k], (on[k + 1] if k < n - 1 else 0) + 1, 0)
    at = np.arange(n).reshape(-1, 1, 1)
    keep = back + on - 1 > BLIP
    if begun:
        keep |= back == at + 1
    if ended:
        keep |= on == n - at
    return sure & keep


def _agree(before: np.ndarray, after: np.ndarray, one_side: bool | np.ndarray) -> np.ndarray:
    """Where enough frames give the same answer."""
    around = (before > 0) & (after > 0) & (before + after >= AROUND)
    return around | (one_side & (np.maximum(before, after) >= ENOUGH))


def settle(
    alphas: Sequence[np.ndarray],
    rgbs: Sequence[np.ndarray],
    i: int,
    marks: Sequence[np.ndarray | None] = (),
    known: tuple[bool, bool] = (True, True),
) -> Settled | None:
    """Frame ``i``'s matte with every half see-through patch the shot has an answer for made subject or room, and the others as
    they were. None when the frame has no such patch.

    ``alphas`` / ``rgbs``: the mattes (0..1; the frames before ``i`` finished) and pictures on the grid. ``marks``: for the
    frames before ``i``, what was done to them (`Settled.marks`, `PUT_BACK`): only the model's own answers are evidence, and a
    settled patch keeps its answer. ``known``: whether the first and the last frame are the recording's own ends."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    alpha = alphas[i]
    patch = half_open(alpha)
    if patch is None:
        return None
    h, w = alpha.shape
    px = max(1, round(w / 320))
    ys, xs = np.nonzero(patch)
    pad = 8 * px
    box: Box = (
        slice(max(0, int(ys.min()) - pad), min(h, int(ys.max()) + pad + 1)),
        slice(max(0, int(xs.min()) - pad), min(w, int(xs.max()) + pad + 1)),
    )
    here, a = patch[box], alpha[box]
    labels, count = ndi.label(here)
    sizes = np.bincount(labels.ravel(), minlength=count + 1)
    last = marks[i - 1] if 0 < i <= len(marks) else None
    last = np.zeros(here.shape, np.uint8) if last is None else last[box]

    def share(mask: np.ndarray) -> np.ndarray:
        return np.bincount(labels[mask], minlength=count + 1) / np.maximum(sizes, 1)

    was_settled, left = (share((last & bit) > 0) > OVERLAP for bit in (SETTLED, LEFT))
    out_marks = np.zeros((h, w), np.uint8)
    decided = np.zeros(count + 1, bool)
    out, where = alpha, np.zeros((h, w), bool)
    if not left[1:].all():
        room, subject, other = _answers(alphas, rgbs, i, marks, known, box, here, labels, count)
        rest = here & ~room & ~subject
        # Along the line where a decided sleeve meets the decided room the averaged pictures show both: that strip is no part
        # of its own. A strip of the same width along the outline of the patch is: the edge of something that comes in.
        seam = rest & _near(room, 2 * px + 1) & _near(subject, 2 * px + 1)
        limit = np.where(was_settled, 1.5, 1.0)  # a share right at a limit does not make the patch come and go
        solid = share(_erode(rest & ~seam, 1)) > SPOT * limit
        comes = share(_erode(other & ~subject, 1)) > 0  # something moves in front of the room, however small it is yet
        decided = ~solid & ~comes & (share(rest & ~seam) <= REST * limit) & ~left
        decided[0] = False
        ours = decided[labels]
        if ours.any():
            # One answer per area, not per pixel: a noisy pixel, and the thin rest, follow the ones around them.
            size = 2 * px + 1
            nearest = ndi.distance_transform_edt(~(room | subject), return_distances=False, return_indices=True)
            on = np.where(ours, subject[tuple(nearest)], a >= 0.5)
            for _ in range(2):
                on = np.where(ours, ndi.median_filter(on.astype(np.uint8), size=size, mode="nearest") > 0, on)
            soft = ndi.gaussian_filter(on.astype(np.float32), 0.35 * px, mode="nearest")
            out = alpha.copy()
            out[box] = np.where(ours, soft, a)
            where[box] = ours
    left |= was_settled & ~decided  # it had an answer and lost it: nothing more for this doubt, or it would come and go
    left[0] = False
    out_marks[box] = np.where(decided[labels], SETTLED, np.where(left[labels], LEFT, 0))
    return Settled(out, where, out_marks)


def _answers(
    alphas: Sequence[np.ndarray],
    rgbs: Sequence[np.ndarray],
    i: int,
    marks: Sequence[np.ndarray | None],
    known: tuple[bool, bool],
    box: Box,
    here: np.ndarray,
    labels: np.ndarray,
    count: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(room, subject, other)``: the pixels of the box the model has a lasting sure answer for, given for the picture that
    frame ``i`` still shows there; and those that showed the room once and look different now."""

    first, end = _shot(alphas, rgbs, i)
    begun, ended = known[0] or first > 0, known[1] or end < len(alphas)
    size = 2 * max(1, round(alphas[i].shape[1] / 320)) + 1
    now = _picture(rgbs[i], box)
    nothing = np.zeros(here.shape, np.uint8)
    done = [m[box] if k < i and k < len(marks) and (m := marks[k]) is not None else nothing for k in range(first, end)]
    seen = np.stack([alphas[k][box] for k in range(first, end)])
    mark = np.stack(done)
    settled = (mark & SETTLED) > 0
    free = (mark & (SETTLED | PUT_BACK)) == 0
    says_room = (free & (seen < CLEAR_ALPHA)) | (settled & (seen < 0.5))
    says_subject = (free & (seen >= SURE)) | (settled & (seen >= 0.5))
    lasting = [_lasting(says, begun, ended) for says in (says_room, says_subject)]

    votes = np.zeros((2, 2, *here.shape), np.int16)  # room / subject, before / after
    against = np.zeros(here.shape, bool)  # some sure answer "subject" for this picture, however short
    was = np.zeros((2, *now.shape), np.float32)  # the pictures before this frame the answers were given for, summed up
    times = np.zeros((2, *here.shape), np.int16)
    for side, frames in enumerate((range(i - 1, first - 1, -1), range(i + 1, end))):
        steady = here.copy()
        for k in frames:
            j = k - first
            watch = here & (settled[j] | says_room[j]) & (side == 0)
            if not steady.any() and not watch.any():
                if side:
                    break
                continue
            then, gain = _picture(rgbs[k], box), _exposure(alphas, rgbs, k, i)
            apart = _unlike(now, then, size)
            if np.any(gain != 1):  # the camera's exposure, or only the light of the room around: whichever fits here
                lit = then * gain
                other = _unlike(now, lit, size)
                then = np.where((other < apart)[..., None], lit, then)
                apart = np.minimum(apart, other)
            steady &= apart < STILL_DIFF
            against |= steady & says_subject[j]
            for vote, answer in zip(votes, lasting):
                vote[side] += steady & answer[j]
            if side:
                continue
            for n, mine in enumerate((says_room[j], says_subject[j] & (steady | settled[j]))):
                if settled[j].any():
                    mine = _erode(mine, size - 1)  # at the edge of what was settled the averaged picture shows both sides
                was[n] += np.where(mine[..., None], then, 0)
                times[n] += mine
    # Over some frames camera noise is averaged out, so the soft edge of something that comes in slowly shows.
    others = []
    for total, n in zip(was, times):
        off = np.where(n[..., None] > 0, now - total / np.maximum(n, 1)[..., None], 0)
        others.append(np.max(np.abs(_smooth(off, size + 2)), axis=-1) > np.where(n >= ENOUGH, CREEP, STILL_DIFF))
    other_room, other_subject = others

    # What the model leans to in this doubt, by the frames around this one: a single answer does not turn it.
    means = np.stack([
        np.bincount(labels.ravel(), seen[k - first].ravel(), count + 1) / np.maximum(np.bincount(labels.ravel(), None, count + 1), 1)
        for k in range(max(first, i - REACH), min(end, i + REACH + 1))
        if k == i or not settled[k - first].any()
    ])  # fmt: skip
    doubt = (means >= 2 * CLEAR_ALPHA) & (means < SURE)
    most, least = (np.where(doubt, means, fill) for fill in (0.0, 1.0))
    not_subject = (most.max(axis=0) <= LEANS)[labels]
    not_room = (least.min(axis=0) >= 1 - LEANS)[labels]
    kept = settled[i - 1 - first] if i > first else np.zeros(here.shape, bool)
    (room_before, room_after), (subject_before, subject_after) = votes
    room = _agree(room_before, room_after, not_subject | kept) & ~against & ~other_room
    subject = _agree(subject_before, subject_after, not_room | kept) & (room_before + room_after == 0)
    subject &= ~other_subject
    return here & room, here & subject, here & other_room
