"""Half see-through patches: a gap between an arm and the body that the matte is only half sure about (#1020).

When the arm moves, the small gap beside it opens or closes within a few frames. The model then answers "about half" for
the whole patch, on the frames it looks at itself too, and the background shines through the person for a moment. No
real thing looks like that: each point of the patch shows either the subject or the room. `plan` decides which, only by
**the model's own sure answers for the same picture**, before or after the doubt:

1. An answer counts when it lasts longer than `BLIP` frames. A shorter one is what a dropout looks like
   (`rushes.picture.dropout`), so it says nothing, also at the first and last frame.
2. **At the same place** (`_answers`): while the picture there stands still, it shows one thing. At least `ENOUGH` of the
   answer's frames show the picture of the frame in doubt, with no change on the way. The room is only ever answered like
   this, including the soft rim of a lasting clear opening (`_rim_answers`). Over an area the picture must be
   off by less than `TINT` too: a dark sleeve in front of a dark chair is not the chair (`_tinted`).
3. **Along with the arm** (`_followed`): light and folds move with a sleeve, so its picture is also looked for a little way
   off, on the last sure frames before the doubt and the first ones after it. That can only answer "subject", between two
   lasting answers of which one is the subject, and not where the picture could be the room that was seen there. Over an
   area it has to be off by less than `TINT` as well: a shadow on the wall can come near the colour of the sleeve.
   And a sleeve comes and goes bit by bit: a gap that is all sleeve at once is another room (`LAST_BIT`). Where
   nobody saw the room, something in the colour of the room around the subject is no answer (`_like_the_room`).
4. A model that leans clearly the other way over the doubt is not overruled.
5. **A doubt is decided once and as a whole**: every frame of it and all of the patch, or nothing. So a patch does not come
   and go within a doubt. A place that is still doubted where an outline opened beside it is the same doubt (`_goes_on`).
6. **Nothing else is going on.** While a short sure answer lies at the same place within `REACH` frames of the doubt, or the
   subject gets smaller and larger again elsewhere, `rushes.picture.dropout` may put a part back there. A settled patch
   beside that would hide or change what it does, so the doubt is left alone.

**On doubt nothing is done.** The patch stays as the model made it, to the last bit, and the final check reports it: a
visible fault with a warning is better than a hole, or a filled gap, that nobody is told about. So these are left half
see-through: a doubt of more than eight frames (`AHEAD` less a lasting answer, more only at the end of the recording), one
with no lasting answer beside it, something in front of a gap that the model never gets sure of, a sleeve that moves on
under the doubt for two frames or more while the gap is shut, an arm that turns or moves fast, at times one that is smeared
by its movement, one that shows a side nobody saw or moves on by more than its own width (its first place was room before
and is room after), a sleeve that moves and is somewhere within about 30 of 255 steps of the room behind it, and a room that
moves (a moving camera, a screen).

What nothing here can tell: a model that is surely wrong for longer than `BLIP` frames; a sleeve that is within about 1 of
255 steps of the room it covers (a little more in a noisy or strongly compressed picture, or where only a strip a few pixels
wide of it shows); and, within a doubt, a shadow or a thing that has nearly the colours of the sleeve and lies in only a
part of the gap, or for one frame in one that is almost shut, or that has a pattern so fine that it evens out to the
sleeve's colour. That part is filled.

Only a patch that is thick on at least one frame, well inside the subject's outline and closed off by it is judged.
Hair, soft outlines and the thin soft rim of a real opening are left to the model. Works on the small grid of
`rushes.picture.dropout`.

Invariants:
- A noisy opening stays open even when the model leans towards the sleeve across part or all of one frame's gap. Test: tests/test_matte_pockets.py::test_the_doubt_moves_with_the_opening
- A thick strip with clear room on one or both sides can be part of a widening gap. Test: tests/test_matte_pockets.py::test_a_widening_gap_keeps_the_newly_visible_room
- Clear room on both sides of a narrow strip does not split a moving patch in time. Test: tests/test_matte_pockets.py::test_a_strip_that_narrows_between_blended_frames_stays_open
- A narrow sliver is judged only as part of a thicker patch on another frame. Test: tests/test_matte_pockets.py::test_the_first_sliver_belongs_to_the_same_gap
- A gap that opens or closes over a few frames beside a plain or shaded sleeve, with the room seen clearly on one side of the doubt and the sleeve on the other, has no half see-through patch at any stride. Test: tests/test_matte_pockets.py::test_an_opening_or_closing_gap_is_never_half_see_through
- A sleeve a few steps brighter than the dark room behind it is no hole without a report. Test: tests/test_matte_pockets.py::test_a_dark_sleeve_over_a_dark_room_is_no_silent_hole
- A room that comes near the colour of the sleeve within a doubt is not filled without a report. Test: tests/test_matte_pockets.py::test_a_gap_whose_room_looks_like_the_sleeve_for_a_moment_is_not_filled_in_silence
- A gap that opens and shuts within a doubt is not filled without a report. Test: tests/test_matte_pockets.py::test_a_gap_that_opens_and_shuts_in_doubt_is_not_filled_in_silence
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

__all__ = ["AHEAD", "POCKET_VERSION", "Plan", "enclosed", "half_open", "plan"]

POCKET_VERSION = 11  # cache boundary: bump when a settled pixel can change
SURE = 0.9  # at or above this the matte says subject (the limit of the final check), below CLEAR_ALPHA room
THICK = 2  # px on the measuring grid: half the minimum width of a patch
RIM = 6  # px on the measuring grid: how far the soft rim of a thick patch belongs to it
GRAIN = 0.03  # the distance camera noise alone puts between two pictures of the same thing, at most
ALIKE = 0.05  # the room agrees on one change of exposure when it is off by no more than this
CUT_SHARE = 0.5  # more of the picture, or of the subject's place, than this differs between two frames: another shot
BLIP = 2 * REACH - 1  # frames: the longest run `rushes.picture.dropout` can close, one part after the other
ENOUGH = REACH + 1  # frames of a lasting answer that show the picture of the frame in doubt
LEANS = 0.75  # no patch is opened above this mean alpha over the doubt, and none filled below 1 - this
AHEAD = 8 + BLIP  # at stride three, blending can stretch five uncertain frames to eight
REST = 0.15  # a thin rest without an answer, up to this share of the patch, follows the pixels around it
SPOT = 0.02  # ... unless more than this of the patch lies in a solid part of it: something else
FAR = 80  # px on the measuring grid: how far an arm is followed between a sure frame and one in doubt
LAST_BIT = 0.45  # share of a gap that a moving arm covers from one frame to the next, at most, when it shuts it
ANCHORS = 2  # sure frames next to the doubt, on each side, in which the arm is looked for
OFF = 0.1  # ... with no more than this share of what is around it left out
MOVES = 3  # parts that move in different ways (an upper and a lower arm), at most
WARP = 2  # px on the measuring grid: a turning arm is this far from a plain shift, at most
SHARE = 0.15  # of the pixels looked for, at least this many are found together in one shift, or it is chance
POINTS = 250  # pixels that are looked for, at most
BLUR = 6  # px on the measuring grid: half the width of the strip that a moving edge is smeared over, at most
BESIDE = 3  # px on the measuring grid: a picture of the room that moved this little is still the room
AREAS = 1, 4, 12  # px at 320 wide: half the width of the areas looked at
ENOUGH_PIXELS = 9  # ... with at least this many pixels of the room in them
EDGE = 4 / 255  # ... in which a single pixel counts for no more than this: a line that is off is an edge
USUAL = 3.0  # ... and by less than this many times what most sure pictures of the room are off themselves
CLOSE = 8  # sure frames nearest to the doubt whose pictures are averaged for it: over more the light drifts
TINT = 1.2 / 255  # a room answer holds for a picture that is off by less than this over an area: a sleeve is not a chair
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


def enclosed(alpha: np.ndarray) -> np.ndarray:
    """Soft pixels inside the outline belong to the pocket check, even if it leaves them alone."""
    labels, outside = soft_components(alpha, max(1.0, 0.015 * min(alpha.shape)))
    return (labels != 0) & ~outside[labels] & (alpha >= CLEAR_ALPHA)


def _squares(mask: np.ndarray) -> np.ndarray:
    """Bottom right corners of 2 by 2 squares in ``mask``."""
    out = np.zeros_like(mask)
    out[1:, 1:] = mask[1:, 1:] & mask[:-1, 1:] & mask[1:, :-1] & mask[:-1, :-1]
    return out


def _thick(patch: np.ndarray, r: int) -> bool:
    """At an even width the centre of a thick patch falls between pixels."""
    core = _erode(patch, max(1, r - 1))
    return bool((_squares(core) if r > 1 else core).any())


def half_open(alpha: np.ndarray) -> np.ndarray | None:
    """The pixels of half see-through patches enclosed by the subject, with their soft rim; None without one.

    ``alpha``: 0..1 on the measuring grid. Most frames end at the first erosion."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    r = max(1, round(THICK * alpha.shape[1] / WIDTH))
    half = (alpha >= CLEAR_ALPHA) & (alpha < SURE)
    # Keep the first and last sliver of a moving gap, but not the soft corners of an already clear opening.
    # Only once the whole run is known can `_decide` check that the patch gets thick.
    core = _squares(half & _erode(alpha >= CLEAR_ALPHA, max(1, r - 1)))
    # With clear room on both sides, erosion leaves just one column of a three-pixel strip.
    core |= _squares(_squares(half))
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


def _rim_answers(
    raw: np.ndarray, lasting: tuple[np.ndarray, np.ndarray], place: np.ndarray, i: int, n: int
) -> tuple[np.ndarray, np.ndarray]:
    """The room and subject sides of a soft edge in the sure frames before or after a doubt.

    When a gap first opens, one column of its rim can be a quarter of the patch. Count it only within two pixels
    of both lasting clear room in the patch and solid subject. It must stay on the same side of half alpha and
    `_answers` still checks the picture at the pixel itself."""
    from scipy.ndimage import maximum_filter  # noqa: PLC0415

    room, subject = lasting
    edge = place & maximum_filter(room & place, size=(1, 5, 5)) & maximum_filter(subject, size=(1, 5, 5))
    edge[i : i + n] = False
    return _lasting(edge & (raw < 0.5)), _lasting(edge & (raw > 0.5))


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

    # Empty borders cannot join two components. Keep all time slices, including empty ones.
    union = np.zeros(alphas[i].shape, bool)
    for patch in patches:
        if patch is not None:
            union |= patch
    rows, cols = np.flatnonzero(union.any(1)), np.flatnonzero(union.any(0))
    if not rows.size:
        return
    y, x = int(rows[0]), int(cols[0])
    box = np.s_[y : rows[-1] + 1, x : cols[-1] + 1]
    empty = np.zeros_like(union[box])
    stack = np.stack([empty if p is None else p[box] for p in patches])
    labels, _ = ndi.label(stack)  # a patch and the ones it touches from frame to frame are one doubt
    taken = np.stack([p.where[box] | p.left[box] for p in plans])
    old = np.unique(labels[taken & stack])
    first, end = _shot(alphas, rgbs, i)
    for k, bounds in enumerate(ndi.find_objects(labels), 1):
        if bounds is None or bounds[0].start > 0:
            continue  # it begins later, and is judged there
        last = bounds[0].stop - 1
        doubt = labels[: last + 1, bounds[1], bounds[2]] == k
        place = slice(y + bounds[1].start, y + bounds[1].stop), slice(x + bounds[2].start, x + bounds[2].stop)
        answers = None
        # known to its end, within the shot, and not the rest of a doubt that was judged
        if k not in old and i + last < end and (last < len(stack) - 1 or ended):
            open_ends = first > 0, end < len(alphas) or not ended
            answers = _decide(alphas[first:end], rgbs[first:end], i - first, doubt, place, open_ends)
        for t in range(last + 1):
            here = (plans[t].alpha[place], plans[t].where[place], plans[t].left[place])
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
    r = max(1, round(THICK * w / WIDTH))
    if not any(_thick(patch, r) for patch in doubt):
        return None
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
    place = np.zeros(raw.shape[1:], bool)
    place[inner] = doubt.any(axis=0)
    if _goes_on(raw[max(0, i - 1) : i + len(doubt) + 1], place, 0 if i == 0 else 1, doubt, inner, px):
        return None
    around = slice(max(0, i - REACH), i + len(doubt) + REACH)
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
    if (lasting[0] & place).any():
        room_rim, subject_rim = _rim_answers(raw, lasting, place, i, len(doubt))
        says_room |= room_rim
        says_subject |= subject_rim
        lasting = lasting[0] | room_rim, lasting[1] | subject_rim
    lean = float(np.mean(raw[i : i + len(doubt)][(slice(None), *inner)][doubt]))
    sides = _sides(says_room, says_subject, lasting, i, len(doubt))
    # surely room on one side of the doubt, surely subject on the other
    passing = place & sides[0].any(axis=0) & sides[1].any(axis=0)
    shut, still_open = [False] * len(doubt), []
    out = []
    moving = not np.all(doubt == doubt[0])
    for t, patch in enumerate(doubt):
        here = np.zeros(raw.shape[1:], bool)
        here[inner] = patch
        blurred = solid = np.zeros(here.shape, bool)
        room, subject, other, tinted = _answers(alphas, rgbs, i + t, box, here, says_room, says_subject, lasting, moving)
        if (left := here & ~room & ~subject).any():
            moved, blurred, solid = _followed(alphas, rgbs, i + t, box, left, room, sides, (i - 1, i + len(doubt)))
            subject |= moved
            shut[t] = bool(moved[passing].any() and not _erode(room & passing, 1).any())
        still_open.append(np.count_nonzero(room & passing) / max(1, np.count_nonzero(passing)))
        rest = here & ~room & ~subject
        # Along the line where the sleeve meets the room the averaged pictures show both: that strip is no part of its own. A
        # strip of the same width along the outline of the patch is: the edge of something that comes in.
        seam = rest & ~tinted & ((_near(room, size) & _near(subject, size)) | blurred)
        area = np.count_nonzero(here)
        if (
            (room.any() and lean > LEANS)
            or (subject.any() and lean < 1 - LEANS)
            or np.count_nonzero(rest & ~seam) > REST * area
            or np.count_nonzero(_erode(rest & ~seam, 1)) > SPOT * area
            or _erode(other & ~subject & ~seam, 1).any()  # something moves in front of the room, however small it is yet
        ):
            return None
        if moving and room.any() and not subject.any() and not solid.any():
            edge = ~here & (raw[i + t] >= SURE)
            out.append(ndi.gaussian_filter(edge.astype(np.float32), 0.35, mode="nearest")[inner])
            continue
        # One answer per area, not per pixel: a noisy pixel, and the thin rest, follow the ones around them.
        nearest = ndi.distance_transform_edt(~(room | subject), return_distances=False, return_indices=True)
        on = np.where(here, subject[tuple(nearest)] | (rest & solid), raw[i + t] >= 0.5)
        for _ in range(2):
            on = np.where(here, ndi.median_filter(on.astype(np.uint8), size=size, mode="nearest") > 0, on)
        out.append(ndi.gaussian_filter(on.astype(np.float32), 0.35 * px, mode="nearest")[inner])
    # A sleeve comes over the gap, or leaves it, bit by bit. Where all of it looks like the sleeve at once, the room has changed:
    # a shadow, a chair that turns. One such frame is the last bit of a gap, if little of it was open on the frame beside it.
    if any(shut):
        t, closes = shut.index(True), bool(np.count_nonzero(sides[1][0] & passing) * 2 > np.count_nonzero(passing))
        beside = [1.0, *still_open, 1.0][t if closes else t + 2]
        if sum(shut) > 1 or beside > LAST_BIT:
            return None
    return out


def _goes_on(raw: np.ndarray, place: np.ndarray, first: int, doubt: np.ndarray, inner: tuple[slice, ...], px: int) -> bool:
    """Whether the model still doubts the ``place`` where no patch was found: beside it an outline opened, so it is no patch any
    more, but it is the same doubt. ``raw``: the mattes from the frame before the doubt, ``first`` its place in them."""
    for k, alpha in enumerate(raw):
        rest = place & (alpha >= CLEAR_ALPHA) & (alpha < SURE)
        if 0 <= k - first < len(doubt):
            rest[inner] &= ~doubt[k - first]
        if np.count_nonzero(_erode(rest, px)) > SPOT * np.count_nonzero(place):
            return True
    return False


def _answers(
    alphas: Sequence[np.ndarray],
    rgbs: Sequence[np.ndarray],
    i: int,
    box: Box,
    here: np.ndarray,
    says_room: np.ndarray,
    says_subject: np.ndarray,
    lasting: tuple[np.ndarray, np.ndarray],
    moving: bool,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """``(room, subject, other, tinted)``: the pixels ``here`` for which the model has a lasting sure answer, given for the
    picture that frame ``i`` still shows there; those that showed the room before and look different now; and those that look
    like the room at each pixel but not over an area."""
    size = 2 * max(1, round(alphas[i].shape[1] / 320)) + 1

    def picture(k: int) -> np.ndarray:
        if moving:
            return rgbs[k][box].astype(np.float32) / np.float32(255)
        return _picture(rgbs[k], box)

    current = picture(i)
    noisy = moving and np.median(_distance(current, _smooth(current, 3))) > GRAIN
    if noisy:
        # Average the same pixels in each picture, leaving the sleeve's soft rim out of the room.
        core = here & (alphas[i][box] <= LEANS)
        # A high alpha across most of the patch or in a solid part of it is more than a thin rim.
        if np.count_nonzero(core) * 2 < np.count_nonzero(here) or _erode(here & ~core, 1).any():
            core = here
        weight = _smooth(core.astype(np.float32), size)[core, None]

    def compare(rgb: np.ndarray) -> np.ndarray:
        if not noisy:
            return rgb
        averaged = rgb.copy()
        averaged[core] = _smooth(rgb * core[..., None], size)[core] / weight
        return averaged  # _tinted measures the camera noise itself on the original pixels

    now = compare(current)
    votes = np.zeros((2, *here.shape), np.int16)  # room / subject, on the better side
    against = np.zeros(here.shape, bool)  # some sure answer "subject" for this picture, however short
    unlike = np.zeros((2, *here.shape), bool)  # the picture is not quite the one the answer was given for
    other = np.zeros(here.shape, bool)
    tinted = np.zeros((2, *here.shape), bool)
    for side, frames in enumerate((range(i - 1, -1, -1), range(i + 1, len(alphas)))):
        steady = here.copy()
        shown: tuple[list, list] = [], []  # the last few pictures of the sure room / subject, and where they show it
        count = np.zeros_like(votes)
        was = np.zeros((2, *now.shape), np.float32)  # the pictures the answers were given for, summed up
        times = np.zeros_like(votes)
        for k in frames:
            before_room = here & says_room[k] & (side == 0)
            if not steady.any() and not before_room.any():
                if side:
                    break
                continue
            original = picture(k)
            then = compare(original)
            gain = _exposure(alphas, rgbs, k, i)
            apart = _unlike(now, then, size)
            if np.any(gain != 1):  # the camera's exposure, or only the light of the room around: whichever fits here
                lit = then * gain
                fits = _unlike(now, lit, size)
                then = np.where((fits < apart)[..., None], lit, then)
                original = np.where((fits < apart)[..., None], original * gain, original) if noisy else then
                apart = np.minimum(apart, fits)
            steady &= apart < STILL_DIFF
            against |= steady & says_subject[k]
            for n, mine in enumerate((before_room | (steady & says_room[k]), steady & says_subject[k])):
                count[n] += steady & lasting[n][k]
                was[n] += np.where(mine[..., None], then, 0)
                times[n] += mine
            for n in range(2):
                if len(shown[n]) < CLOSE and (clear := steady & lasting[n][k]).any():
                    shown[n].append((original, clear))
        votes = np.maximum(votes, count)
        for n in range(2):
            tinted[n] |= _tinted(current, shown[n], here & (count[n] >= ENOUGH), here, size // 2)
        # Over some frames camera noise is averaged out, so the soft edge of something that comes slowly, or that has nearly
        # the colour of the room it uncovers, shows.
        for n in range(2):
            off = np.where(times[n][..., None] > 0, now - was[n] / np.maximum(times[n], 1)[..., None], 0)
            limit = np.where(times[n] >= ENOUGH, CREEP, STILL_DIFF)
            far = np.max(np.abs(_smooth(off, size + 2)), axis=-1) > limit
            if moving:
                far &= np.max(np.abs(off), axis=-1) > limit
            unlike[n] |= far
            if side == 0 and n == 0:
                other = far
    room = here & (votes[0] >= ENOUGH) & ~against & ~unlike[0] & ~tinted[0]
    subject = here & (votes[1] >= ENOUGH) & (votes[0] == 0) & ~unlike[1] & ~tinted[1]
    return room, subject, here & other, here & tinted[0]


def _tinted(
    now: np.ndarray, shown: Sequence[tuple[np.ndarray, np.ndarray]], where: np.ndarray, here: np.ndarray, px: int
) -> np.ndarray:
    """The pixels ``where`` around which the picture is, on average over an area, off by more than `TINT` from the pictures
    ``shown`` of the sure room (each with the pixels on which it shows that): too little to see at one pixel, but a dark
    sleeve in front of a dark chair looks like that.

    Those pictures say themselves how far the chair is from the chair: a compressed recording is off by a little, block by
    block. What most of them say counts, so one with a shadow on it hides nothing. The error evens out over a larger area,
    so several sizes are looked at."""
    out = np.zeros(where.shape, bool)
    if not where.any():
        return out
    times = np.sum([clear for _, clear in shown], axis=0)
    stack = np.sort([np.where(clear[..., None], picture, np.inf) for picture, clear in shown], axis=0)  # the unknown go last
    low, high = (np.maximum(k, 0)[None, ..., None] for k in ((times - 1) // 2, times // 2))
    usual = np.where(times[..., None] > 0, (np.take_along_axis(stack, low, 0) + np.take_along_axis(stack, high, 0))[0] / 2, 0)
    whole = ~_near(~_near(where, px), px)  # noise makes it full of small holes
    # Without the edge of what covers or uncovers it. The outline of the patch stands still: a narrow strip there counts.
    solid = where & (times > 1) & ~_near(here & ~whole, 4 * px)
    if not solid.any():
        return out

    def off(picture: np.ndarray, clear: np.ndarray, size: int) -> tuple[np.ndarray, np.ndarray]:
        share = _smooth(clear.astype(np.float32), size)
        mean = _smooth(np.where(clear[..., None], picture - usual, 0), size) / np.maximum(share, 1e-6)[..., None]
        return np.max(np.abs(mean), axis=-1), share * size * size >= ENOUGH_PIXELS

    for area in AREAS:
        size = 2 * area * px + 1
        far, enough = off(now, solid, size)
        each = [off(picture, solid & clear, size) for picture, clear in shown]
        own = np.median([np.where(known, one, 0.0) for one, known in each], axis=0)
        out |= solid & enough & (far > np.maximum(TINT, USUAL * own))
    return out


def _off(diff: np.ndarray, where: np.ndarray, px: int) -> np.ndarray:
    """The pixels ``where`` around which ``diff`` is more than `TINT` on average: a shadow on the wall, or a chair back that turns
    into view, can come near the colour of the sleeve, but only the sleeve itself is that colour all over."""
    out = np.zeros(where.shape, bool)
    for area in AREAS[1:]:
        size = 2 * area * px + 1
        share = _smooth(where.astype(np.float32), size)
        mean = _smooth(np.where(where[..., None], np.clip(diff, -EDGE, EDGE), 0), size) / np.maximum(share, 1e-6)[..., None]
        out |= where & (np.max(np.abs(mean), axis=-1) > TINT) & (share * size * size >= ENOUGH_PIXELS)
    return out


def _sides(
    says_room: np.ndarray, says_subject: np.ndarray, lasting: tuple[np.ndarray, np.ndarray], i: int, n: int
) -> tuple[np.ndarray, np.ndarray]:
    """``(subject, room)``, each ``(2, h, w)``: what the model's first sure answer before and after the ``n`` frames from
    ``i`` on is at each place, if it is one that lasts."""
    out = np.zeros((2, 2, *says_room.shape[1:]), bool)
    for side, frames in enumerate((range(i - 1, -1, -1), range(i + n, len(says_room)))):
        todo = np.ones(says_room.shape[1:], bool)
        for k in frames:
            out[0, side] |= todo & lasting[1][k]
            out[1, side] |= todo & lasting[0][k]
            todo &= ~(says_room[k] | says_subject[k])
            if not todo.any():
                break
    return out[0], out[1]


def _followed(
    alphas: Sequence[np.ndarray],
    rgbs: Sequence[np.ndarray],
    i: int,
    box: Box,
    left: np.ndarray,
    open_now: np.ndarray,
    sides: tuple[np.ndarray, np.ndarray],
    beside: tuple[int, int],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The pixels ``left`` of frame ``i`` that show a part of the subject which has moved: the same picture, shifted, is surely
    the subject on a frame just before or after the doubt (``beside``: the last one before it, the first one after it). With
    them the narrow strips where its moving edge is smeared, and the pixels that surely do not show the room that was seen there:
    a thin rest is no room where it looks like something else.

    Only where the doubt lies between two lasting answers and at least one of them is the subject: a place that was room
    before and is room after is passed by something, and nobody said what. And only where the picture is clearly not the
    room that was seen there, nor that room moved a little (a shaking camera)."""
    from scipy.ndimage import maximum_filter, minimum_filter  # noqa: PLC0415

    subject, room = sides
    known = left & (subject | room).all(axis=0) & subject.any(axis=0)
    found = np.zeros(left.shape, bool)
    h, w = rgbs[i].shape[:2]
    scale = w / WIDTH
    px = max(1, round(w / 320))
    if not known.any():
        return found, found, found
    now = _picture(rgbs[i], box)
    pictures = [_picture(rgbs[k], box) for k in beside]
    behind = np.where(room[0][..., None], *pictures)  # where one of the sides is the room, that picture
    edge = known & (room[0] ^ room[1])
    mixed, share = _mixed(now, np.where(room[0][..., None], *pictures[::-1]), behind)
    smeared = edge & mixed
    solid = edge & (_distance(now, behind) > DIFF_LOW) & ~(mixed & (share < 0.5))
    thin = max(1, round(BLUR * scale))

    def strips() -> np.ndarray:  # something wide is not a smeared edge
        return smeared & ~found & ~_near(_erode(smeared & ~found, thin), thin)

    def off(diff: np.ndarray, part: np.ndarray) -> np.ndarray:  # not along the moving edge: it is smeared a little further
        return _off(diff, part & ~_near(strips() | open_now, 2 * px), px)

    near = max(1, round(BESIDE * scale))
    for side, seen in enumerate(room):  # the room as it was seen there, wherever it was
        if seen.any():
            then = pictures[side]
            low = minimum_filter(np.where(seen[..., None], then, 9.0), (2 * near + 1, 2 * near + 1, 1))
            high = maximum_filter(np.where(seen[..., None], then, -9.0), (2 * near + 1, 2 * near + 1, 1))
            known &= ~np.all((now > low - STILL_DIFF) & (now < high + STILL_DIFF), axis=-1)
    if not _erode(known, 1).any():
        return found, strips(), solid
    reach, warp = max(4, round(FAR * scale)), max(1, round(WARP * scale))
    pad = reach + warp + 1
    wide: Box = (slice(max(0, box[0].start - pad), box[0].stop + pad), slice(max(0, box[1].start - pad), box[1].stop + pad))
    corner = box[0].start - wide[0].start, box[1].start - wide[1].start
    beside_like = _like_the_room(now, rgbs[i][wide], alphas[i][wide] < CLEAR_ALPHA)
    for k in (k for step in range(ANCHORS) for k in (beside[0] - step, beside[1] + step) if 0 <= k < len(rgbs)):
        then, sure = _picture(rgbs[k], wide), _erode(alphas[k][wide] >= SURE, 1)
        for _ in range(MOVES):
            todo = known & ~found & ~strips()
            if not _erode(todo, 1).any():
                return found, strips(), solid
            shift = _shift(now, then, sure, todo, corner, reach)
            if shift is None:
                break
            fitting = np.zeros(left.shape, bool)
            apart = np.full(left.shape, np.inf, np.float32)
            diff = np.zeros(now.shape, np.float32)  # to the shifted picture that fits best
            for dy, dx in sorted(np.ndindex(2 * warp + 1, 2 * warp + 1), key=lambda d: (d[0] - warp) ** 2 + (d[1] - warp) ** 2):
                rows = np.arange(left.shape[0]) + corner[0] + shift[0] + dy - warp
                cols = np.arange(left.shape[1]) + corner[1] + shift[1] + dx - warp
                inside = (rows >= 0) & (rows < sure.shape[0]), (cols >= 0) & (cols < sure.shape[1])
                at = np.clip(rows, 0, sure.shape[0] - 1)[:, None], np.clip(cols, 0, sure.shape[1] - 1)
                there = then[at]
                if (dy, dx) == (warp, warp):
                    smeared |= edge & sure[at] & _mixed(now, there, behind)[0]
                fits = _unlike(now, there, 2 * px + 1) < STILL_DIFF
                fits &= sure[at] & inside[0][:, None] & inside[1]
                far = np.max(np.abs(_smooth(now - there, 2 * px + 1)), axis=-1)
                better = fits & (far < apart)
                apart, diff = np.where(better, far, apart), np.where(better[..., None], now - there, diff)
                fitting |= fits
                if not _erode(todo & ~fitting & ~smeared, 1).any() and not off(diff, todo & fitting).any():
                    break
            new = todo & fitting
            new &= ~off(diff, new)
            if (alone := new & ~edge).any():
                new &= ~(_strange(alone, fitting, near) | (alone & beside_like))
            if not _erode(new, 1).any():
                break
            found |= new
    return found, strips(), solid


def _strange(alone: np.ndarray, fitting: np.ndarray, near: int) -> np.ndarray:
    """The pieces of ``alone`` (nobody ever saw a room there) around which the shifted picture does not fit: a sleeve moves with
    what is on it, but a chair that shows for a moment only looks like the dark shirt some way off."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    out = np.zeros(alone.shape, bool)
    labels, count = ndi.label(alone)
    for k in range(1, count + 1):
        one = labels == k
        ring = _near(one, 2 * near) & ~alone
        off = ring & ~fitting  # one side of the ring is enough: the edge of a gap between two dark things
        if np.count_nonzero(off) > OFF * np.count_nonzero(ring) or np.count_nonzero(_erode(off, 1)) > 4:
            out |= one
    return out


def _like_the_room(now: np.ndarray, around: np.ndarray, clear: np.ndarray) -> np.ndarray:
    """The pixels of ``now`` that have the colour of some of the room around the subject: where nobody saw what is behind it, such
    a colour can be a gap as well as the sleeve."""
    colours = around[clear]
    out = np.zeros(now.shape[:2], np.int16)
    if not len(colours):
        return out > 0
    colours = colours[np.linspace(0, len(colours) - 1, min(len(colours), 200)).astype(np.intp)] / np.float32(255)
    for colour in colours:
        out += np.max(np.abs(now - colour), axis=-1) < DIFF_LOW
    return out > 0.02 * len(colours)


def _mixed(now: np.ndarray, sleeve: np.ndarray, behind: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Where the picture is a mix of ``sleeve`` and ``behind``, as where a moving edge is smeared, and the sleeve's share."""
    way = sleeve - behind
    share = np.clip(np.sum((now - behind) * way, axis=-1) / np.maximum(np.sum(way * way, axis=-1), 1e-6), 0.0, 1.0)
    off = np.max(np.abs(now - behind - share[..., None] * way), axis=-1)
    return (off < DIFF_LOW) & (np.max(np.abs(way), axis=-1) > DIFF_HIGH), share


def _shift(
    now: np.ndarray, then: np.ndarray, sure: np.ndarray, todo: np.ndarray, corner: tuple[int, int], reach: int
) -> tuple[int, int] | None:
    """Where in ``then``, relative to its own place, most of ``todo`` is found on ``sure`` pixels: the shift (y, x) with the
    smallest difference; of equal ones the shortest. None when no shift explains `SHARE` of it."""
    ys, xs = np.nonzero(todo)
    pick = np.linspace(0, len(ys) - 1, min(len(ys), POINTS)).astype(np.intp)
    ys, xs = ys[pick], xs[pick]
    want = now[ys, xs]
    ys, xs = ys + corner[0], xs + corner[1]
    h, w = sure.shape

    def cost(dy: np.ndarray, dx: np.ndarray) -> np.ndarray:  # one shift per row
        y, x = ys + dy[:, None], xs + dx[:, None]
        inside = (y >= 0) & (y < h) & (x >= 0) & (x < w)
        y, x = np.clip(y, 0, h - 1), np.clip(x, 0, w - 1)
        off = np.max(np.abs(then[y, x] - want), axis=-1)
        off = np.where(inside & sure[y, x], np.minimum(off, DIFF_HIGH), DIFF_HIGH)
        return off.mean(axis=1) + 1e-3 * DIFF_HIGH * np.hypot(dy, dx) / reach

    best = 0, 0
    lowest = np.inf
    for step, span in ((2, reach), (1, 1)):
        ay, ax = (np.arange(-span, span + 1, step) + b for b in best)
        for dy in ay:
            row = cost(np.full(len(ax), dy), ax)
            if row.min() < lowest:
                lowest, best = float(row.min()), (int(dy), int(ax[int(np.argmin(row))]))
    return best if lowest < (1 - SHARE) * DIFF_HIGH else None
