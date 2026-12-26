"""Half see-through patches: a gap between an arm and the body that the matte is only half sure about (#1020).

When the arm moves, the small gap beside it opens or closes within a few frames. The model then answers "about half" for
the whole patch, on the frames it looks at itself too, and the background shines through the person for a moment. No
real thing looks like that: each point of the patch shows either the subject or the room. `plan` decides which, from
one kind of evidence only: **the model's own sure answer for the same picture**. While the picture at a place stands
still, it shows one thing, so what the model surely says there before or after the doubt holds for the doubt too.

1. An answer counts when it lasts longer than `BLIP` frames. A shorter one is what a dropout looks like
   (`rushes.picture.dropout`), so it says nothing, also at the first and last frame.
2. At least `ENOUGH` of its frames show the same picture as the frame in doubt, with no change on the way. A model that
   leans clearly the other way over the doubt is not overruled.
3. **A doubt is decided once and as a whole**: every frame of it and all of the patch, or nothing. So a patch does not come
   and go within a doubt.
4. **Nothing else is going on.** While a short sure answer lies at the same place within `REACH` frames of the doubt, or the
   subject gets smaller and larger again elsewhere, `rushes.picture.dropout` may put a part back there. A settled patch
   beside that would hide or change what it does, so the doubt is left alone.

**On doubt nothing is done.** The patch stays as the model made it, to the last bit, and the final check reports it: a
visible fault with a warning is better than a hole, or a filled gap, that nobody is told about. So a patch that is doubted
for more than seven frames (`AHEAD` less a lasting answer; more only at the end of the recording), that moves, or behind which the picture moves (a moving camera, a screen), is left half
see-through. What nothing here can tell is a model that is surely wrong for longer than `BLIP` frames, and the moment at
which a sleeve covers or uncovers a room of its own colour, to within about 5 of 255 steps.

Only a patch that is thick, well inside the subject's outline and closed off by it is judged. Hair, soft outlines and the
thin soft rim of a real opening are left to the model. Works on the small grid of `rushes.picture.dropout`.

Invariants:
- A gap that opens over a few frames has no half see-through patch at any stride. Test: tests/test_matte_pockets.py::test_an_opening_gap_is_never_half_see_through
- A gap that shows the room stays open. Test: tests/test_matte_pockets.py::test_a_gap_that_shows_the_room_stays_open
- No frame gets worse than without settling, the stage's own repair included. Test: tests/test_matte_never_worse.py::test_settling_is_never_worse_than_leaving_it
- Few wrong answers make no hole and hide no fault. Test: tests/test_matte_never_worse.py::test_few_wrong_answers_never_make_a_hole_and_keep_the_report
- A clean matte passes through untouched. Test: tests/test_matte_pockets.py::test_a_clean_matte_is_left_alone
"""

from __future__ import annotations

import functools
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .alpha_health import CLEAR_ALPHA, _silhouette, soft_components
from .dropout import DIFF_HIGH, DIFF_LOW, REACH, STILL_DIFF, WIDTH, Box, _distance, _picture, suspects

__all__ = ["AHEAD", "POCKET_VERSION", "Plan", "half_open", "plan"]

POCKET_VERSION = 3  # cache boundary: bump when a settled pixel can change
SURE = 0.9  # at or above this the matte says subject (the limit of the final check), below CLEAR_ALPHA room
THICK = 2  # px on the measuring grid: a patch holds a diamond of this radius, a soft rim or contour does not
RIM = 6  # px on the measuring grid: how far the soft rim of a thick patch belongs to it
GRAIN = 0.03  # the distance camera noise alone puts between two pictures of the same thing, at most
ALIKE = 0.05  # the room agrees on one change of exposure when it is off by no more than this
CUT_SHARE = 0.5  # more of the picture, or of the subject's place, than this differs between two frames: another shot
BLIP = 2 * REACH - 1  # frames: the longest run `rushes.picture.dropout` can close, one part after the other
ENOUGH = REACH + 1  # frames of a lasting answer that show the picture of the frame in doubt
LEANS = 0.75  # no patch is opened above this mean alpha over the doubt, and none filled below 1 - this
AHEAD = 7 + BLIP  # later frames read where a doubt begins: up to seven of doubt, then an answer that lasts
REST = 0.15  # a thin rest without an answer, up to this share of the patch, follows the pixels around it
SPOT = 0.02  # ... unless more than this of the patch lies in a solid part of it: something else
CREEP = 0.02  # a place that is this far from its averaged picture on the frames with an answer shows something else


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
    """How far two pictures are apart at each pixel (0..1): the difference that is left when camera noise is averaged out, or
    what remains of the plain distance once `GRAIN` is taken off (a hand with light and shade can be as bright as a wall on
    average). Of the windows that hold a pixel the best one counts, so an edge in the picture stays where it is; a pixel
    whose own colour is clearly another one is judged by that."""
    from scipy.ndimage import minimum_filter  # noqa: PLC0415

    diff = a - b
    even = np.max(np.abs(_smooth(diff, size)), axis=-1)
    plain = np.max(np.abs(diff), axis=-1)
    apart = minimum_filter(np.maximum(even, _smooth(plain, size) - GRAIN), size, mode="nearest")
    return np.where(plain < DIFF_HIGH, apart, np.maximum(apart, plain))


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


@dataclass
class Plan:
    """What happens to one frame: ``alpha`` holds the answer on the pixels ``where``; ``left`` are the ones of patches that
    are left as they are."""

    alpha: np.ndarray
    where: np.ndarray
    left: np.ndarray

    @classmethod
    def empty(cls, shape: tuple[int, ...]) -> Plan:
        return cls(np.zeros(shape, np.float32), np.zeros(shape, bool), np.zeros(shape, bool))


def _lasting(sure: np.ndarray) -> np.ndarray:
    """``sure`` (n, h, w) without the runs of at most `BLIP` frames."""
    back = np.zeros(sure.shape, np.int16)  # the length of the run up to here ...
    on = np.zeros(sure.shape, np.int16)  # ... and from here
    n = len(sure)
    for k in range(n):
        back[k] = np.where(sure[k], (back[k - 1] if k else 0) + 1, 0)
    for k in reversed(range(n)):
        on[k] = np.where(sure[k], (on[k + 1] if k < n - 1 else 0) + 1, 0)
    return sure & (back + on - 1 > BLIP)


def plan(
    alphas: Sequence[np.ndarray],
    rgbs: Sequence[np.ndarray],
    patches: Sequence[np.ndarray | None],
    i: int,
    plans: list[Plan],
    ended: bool = True,
) -> None:
    """Decide every doubt that begins on frame ``i``, on all its frames, and note it in ``plans`` (one per frame from ``i`` on).

    ``alphas`` / ``rgbs``: the model's own mattes (0..1) and the pictures on the grid. ``patches``: `half_open` of the frames
    from ``i`` on. ``ended``: no frame follows the last one."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    shape = alphas[i].shape
    stack = np.stack([np.zeros(shape, bool) if p is None else p for p in patches])
    labels, _ = ndi.label(stack)  # a patch and the ones it touches from frame to frame are one doubt
    taken = np.stack([p.where | p.left for p in plans])
    old = np.unique(labels[taken & stack])
    first, end = _shot(alphas, rgbs, i)
    for k, bounds in enumerate(ndi.find_objects(labels), 1):
        if bounds is None or bounds[0].start > 0:
            continue  # it begins later, and is judged there
        last = bounds[0].stop - 1
        doubt = labels[: last + 1, bounds[1], bounds[2]] == k
        answers = None
        # known to its end, within the shot, and not the rest of a doubt that was judged
        if k not in old and i + last < end and (last < len(stack) - 1 or ended):
            open_ends = first > 0, end < len(alphas) or not ended
            answers = _decide(alphas[first:end], rgbs[first:end], i - first, doubt, bounds[1:], open_ends)
        for t in range(last + 1):
            here = (plans[t].alpha[bounds[1:]], plans[t].where[bounds[1:]], plans[t].left[bounds[1:]])
            if answers is None:
                here[2][doubt[t]] = True
            else:
                here[0][doubt[t]] = answers[t][doubt[t]]
                here[1][doubt[t]] = True


def _decide(
    alphas: Sequence[np.ndarray],
    rgbs: Sequence[np.ndarray],
    i: int,
    doubt: np.ndarray,
    bounds: tuple[slice, ...],
    open_ends: tuple[bool, bool],
) -> list[np.ndarray] | None:
    """The answer for each frame of a doubt that begins on frame ``i``, in the box ``bounds``; None when one is missing.
    ``open_ends``: whether the recording goes on before the first and after the last frame."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    h, w = alphas[i].shape
    px = max(1, round(w / 320))
    size, pad = 2 * px + 1, 8 * px
    box: Box = (
        slice(max(0, bounds[0].start - pad), min(h, bounds[0].stop + pad)),
        slice(max(0, bounds[1].start - pad), min(w, bounds[1].stop + pad)),
    )
    inner = tuple(slice(b.start - v.start, b.stop - v.start) for b, v in zip(bounds, box))
    raw = np.stack([a[box] for a in alphas])
    says_room, says_subject = raw < CLEAR_ALPHA, raw >= SURE
    lasting = _lasting(says_room), _lasting(says_subject)
    if not (lasting[0] | lasting[1]).any():
        return None
    around = slice(max(0, i - REACH), i + len(doubt) + REACH)
    place = np.zeros(raw.shape[1:], bool)
    place[inner] = doubt.any(axis=0)
    for says, lasts in zip((says_room, says_subject), lasting):
        short = says & ~lasts
        for on_end, frames in zip(open_ends, (short, short[::-1])):
            if not on_end:  # nothing is put back on the first and the last frames of the recording
                frames &= ~np.logical_and.accumulate(frames, axis=0)
        if any(np.count_nonzero(_erode(frame, 1)) > SPOT * np.count_nonzero(place) for frame in short[around] & place):
            return None  # a solid part of the place, not the wavering edge of a longer answer
    outside = []  # as far as a loss that `recovered` or the stage's last look finds beside the doubt can reach
    for a in alphas[max(0, i - 2 * REACH) : i + len(doubt) + 2 * REACH]:
        b = a >= 0.5
        outside.append((np.count_nonzero(b) - np.count_nonzero(b[box] & place)) / a.size)
    if suspects(outside):
        return None
    lean = float(np.mean(raw[i : i + len(doubt)][(slice(None), *inner)][doubt]))
    out = []
    for t, patch in enumerate(doubt):
        here = np.zeros(raw.shape[1:], bool)
        here[inner] = patch
        room, subject, other = _answers(alphas, rgbs, i + t, box, here, says_room, says_subject, lasting)
        rest = here & ~room & ~subject
        # Along the line where the sleeve meets the room the averaged pictures show both: that strip is no part of its own. A
        # strip of the same width along the outline of the patch is: the edge of something that comes in.
        seam = rest & _near(room, size) & _near(subject, size)
        area = np.count_nonzero(here)
        if (
            (room.any() and lean > LEANS)
            or (subject.any() and lean < 1 - LEANS)
            or np.count_nonzero(rest & ~seam) > REST * area
            or np.count_nonzero(_erode(rest & ~seam, 1)) > SPOT * area
            or _erode(other & ~subject, 1).any()  # something moves in front of the room, however small it is yet
        ):
            return None
        # One answer per area, not per pixel: a noisy pixel, and the thin rest, follow the ones around them.
        nearest = ndi.distance_transform_edt(~(room | subject), return_distances=False, return_indices=True)
        on = np.where(here, subject[tuple(nearest)], raw[i + t] >= 0.5)
        for _ in range(2):
            on = np.where(here, ndi.median_filter(on.astype(np.uint8), size=size, mode="nearest") > 0, on)
        out.append(ndi.gaussian_filter(on.astype(np.float32), 0.35 * px, mode="nearest")[inner])
    return out


def _answers(
    alphas: Sequence[np.ndarray],
    rgbs: Sequence[np.ndarray],
    i: int,
    box: Box,
    here: np.ndarray,
    says_room: np.ndarray,
    says_subject: np.ndarray,
    lasting: tuple[np.ndarray, np.ndarray],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(room, subject, other)``: the pixels ``here`` for which the model has a lasting sure answer, given for the picture
    that frame ``i`` still shows there; and those that showed the room before and look different now."""
    size = 2 * max(1, round(alphas[i].shape[1] / 320)) + 1
    now = _picture(rgbs[i], box)
    votes = np.zeros((2, *here.shape), np.int16)  # room / subject, on the better side
    against = np.zeros(here.shape, bool)  # some sure answer "subject" for this picture, however short
    unlike = np.zeros((2, *here.shape), bool)  # the picture is not quite the one the answer was given for
    other = np.zeros(here.shape, bool)
    for side, frames in enumerate((range(i - 1, -1, -1), range(i + 1, len(alphas)))):
        steady = here.copy()
        count = np.zeros_like(votes)
        was = np.zeros((2, *now.shape), np.float32)  # the pictures the answers were given for, summed up
        times = np.zeros_like(votes)
        for k in frames:
            before_room = here & says_room[k] & (side == 0)
            if not steady.any() and not before_room.any():
                if side:
                    break
                continue
            then, gain = _picture(rgbs[k], box), _exposure(alphas, rgbs, k, i)
            apart = _unlike(now, then, size)
            if np.any(gain != 1):  # the camera's exposure, or only the light of the room around: whichever fits here
                lit = then * gain
                fits = _unlike(now, lit, size)
                then = np.where((fits < apart)[..., None], lit, then)
                apart = np.minimum(apart, fits)
            steady &= apart < STILL_DIFF
            against |= steady & says_subject[k]
            for n, mine in enumerate((before_room | (steady & says_room[k]), steady & says_subject[k])):
                count[n] += steady & lasting[n][k]
                was[n] += np.where(mine[..., None], then, 0)
                times[n] += mine
        votes = np.maximum(votes, count)
        # Over some frames camera noise is averaged out, so the soft edge of something that comes slowly, or that has nearly
        # the colour of the room it uncovers, shows.
        for n in range(2):
            off = np.where(times[n][..., None] > 0, now - was[n] / np.maximum(times[n], 1)[..., None], 0)
            limit = np.where(times[n] >= ENOUGH, CREEP, STILL_DIFF)
            far = np.max(np.abs(_smooth(off, size + 2)), axis=-1) > limit
            unlike[n] |= far
            if side == 0 and n == 0:
                other = far
    room = here & (votes[0] >= ENOUGH) & ~against & ~unlike[0]
    subject = here & (votes[1] >= ENOUGH) & (votes[0] == 0) & ~unlike[1]
    return room, subject, here & other
