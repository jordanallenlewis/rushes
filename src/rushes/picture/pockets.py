"""Half see-through patches: a gap between an arm and the body that the matte is only half sure about (#1020).

When the arm moves, the small gap beside it opens or closes within a few frames. The model then answers "about half" for
the whole patch, on the frames it looks at itself too, and the background shines through the person for a moment. No
real thing looks like that: each point of the patch shows either the subject or the room. `settle` decides which:

1. The same picture has the same answer. Where the model is sure on a neighbouring frame of the same shot, and the picture
   there has not changed on the way, that answer is taken. A place that is open stays open while the picture there is like all the ones since it opened,
   and the model is not sure of the subject.
2. Else a place may only open where the picture shows the room that was seen there on nearby frames of the shot, to within
   `ROOM_DIFF`, and is less like the subject beside the patch and at this place; not where the model rather sees subject
   (`MAY_BE_ROOM`). Where nobody saw the room, it opens with what looks the same beside it, or, where the model leans to
   room (`LEANS_TO_ROOM`), when it looks like the room on the other side of the arm.
3. A patch gets one answer where nothing in the picture parts it. If more of it than `STRANGE` looks like neither the room
   nor the subject, something else lies there, a hand or a print, and nothing new opens; a solid part that was open stays.

The rule behind these: no hole in the subject on doubt. A gap that stays filled is the smaller harm. What colour cannot
tell is a print or a hand in nearly the colour of the wall that was seen at that place (within about 10 codes of 255); a
hole there shows nearly that same colour.

Only a patch that is thick, well inside the subject's outline and closed off by it is judged. Hair, soft outlines and the
thin soft rim of a real opening are left to the model. Works on the small grid of `rushes.picture.dropout`.

Invariants:
- A gap that opens over a few frames has no half see-through patch at any stride. Test: tests/test_matte_pockets.py::test_an_opening_gap_is_never_half_see_through
- A gap that shows the room stays open. Test: tests/test_matte_pockets.py::test_a_gap_that_shows_the_room_stays_open
- A hand or a print that comes in front of a place where the room was seen is no hole. Test: tests/test_matte_pockets.py::test_a_hand_in_front_of_a_sleeve_is_no_hole
- A gap opens as one, however long the model doubts it. Test: tests/test_matte_pockets.py::test_a_gap_that_is_doubted_for_long_opens_as_one
- A clean matte passes through untouched. Test: tests/test_matte_pockets.py::test_a_clean_matte_is_left_alone
"""

from __future__ import annotations

import functools
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .alpha_health import CLEAR_ALPHA, _silhouette, soft_components
from .dropout import (
    BACKGROUND_ALPHA,
    DIFF_HIGH,
    DIFF_LOW,
    REACH,
    STILL_DIFF,
    WIDTH,
    Box,
    _camera_still,
    _distance,
    _picture,
)

__all__ = ["POCKET_VERSION", "half_open", "settle"]

POCKET_VERSION = 2  # cache boundary: bump when a settled pixel can change
SURE = 0.9  # at or above this the matte says subject (the limit of the final check), below CLEAR_ALPHA room
THICK = 2  # px on the measuring grid: a patch holds a diamond of this radius, a soft rim or contour does not
FEW = 0.02  # share of a patch left undecided by the same picture that is not worth a look at the colours
ROOM_DIFF = 0.03  # a place that shows the room is at most this far from the room's own colour there
ALIKE = 0.05  # ... and two places of one thing are this far apart
GRAIN = 0.03  # the distance camera noise alone puts between two pictures of the same thing, at most
STRANGE = 0.2  # a patch with a larger share that looks like neither room nor subject is something else: nothing new opens
MAY_BE_ROOM = 0.75  # above this mean alpha the model takes the patch for subject: colours alone open nothing
LEANS_TO_ROOM = 0.4  # a patch of at most this mean alpha may be a gap on the word of the room next to it
CUT_SHARE = 0.5  # more of the picture, or of the subject's place, than this differs between two frames: another shot
ROOM_SAMPLES = 8  # pictures the room's colour at the patch is taken over, at most
LOOKS_BACK = (1, 2, 4, 8, 16, 24)  # frames back at which an open place is compared with what it showed then
RIM = 6  # px on the measuring grid: how far the soft rim of a thick patch belongs to it


def _erode(mask: np.ndarray, r: int) -> np.ndarray:
    """``mask`` eroded by a diamond of radius ``r``. Runs on every frame, so through OpenCV when it is there."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    try:
        import cv2  # type: ignore[import-not-found]  # noqa: PLC0415
    except ImportError:
        return ndi.binary_erosion(mask, iterations=r)
    cross = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    return cv2.erode(mask.astype(np.uint8), cross, iterations=r, borderType=cv2.BORDER_CONSTANT, borderValue=0) > 0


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


def _nearest(values: np.ndarray, known: np.ndarray) -> np.ndarray:
    """``values`` (h, w, c) with each pixel that is not ``known`` taken from the nearest known one; NaN without any."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    if not known.any():
        return np.full_like(values, np.nan)
    index = ndi.distance_transform_edt(~known, return_distances=False, return_indices=True)
    return values[tuple(index)]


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


def _room(pictures: Sequence[np.ndarray], alphas: Sequence[np.ndarray]) -> np.ndarray:
    """`rushes.picture.dropout._background`, sorted instead of masked: a patch can last a whole piece."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    stack = np.stack(pictures)
    for x, alpha in zip(stack, alphas):
        x[ndi.binary_dilation(alpha > BACKGROUND_ALPHA, iterations=2)] = np.nan
    stack.sort(axis=0)  # NaN goes last
    seen = np.isfinite(stack[..., 0]).sum(axis=0)
    middle = np.maximum(seen - 1, 0)
    lo, hi = (np.take_along_axis(stack, k[None, ..., None], axis=0)[0] for k in (middle // 2, (middle + 1) // 2))
    return (lo + hi) / 2.0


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
    here = minimum_filter(np.where(known, np.max(np.abs(_smooth(diff, 3)), axis=-1), np.inf), 3, mode="nearest")
    own = np.where(plain < DIFF_HIGH, np.where(here < ALIKE, 0.0, here), plain)
    return np.where(known, np.maximum(apart, own), np.inf)


def _most(mask: np.ndarray, within: np.ndarray, size: int) -> np.ndarray:
    """``mask`` by the majority of the pixels ``within`` around each one: a noisy pixel follows its neighbours."""
    share = _smooth((mask & within).astype(np.float32), size)
    return within & (share > 0.5 * _smooth(within.astype(np.float32), size))


@dataclass(frozen=True)
class _Looks:
    """What the pixels of one patch look like; every array holds the patch's pixels only."""

    room: np.ndarray  # like the room seen there
    clear: np.ndarray  # of those: the model is sure of the same picture on a frame nearby
    kept: np.ndarray  # of those: open in the frame before, and the picture there has not changed
    subject: np.ndarray  # like the subject
    blind: np.ndarray  # nobody saw the room there
    colour: np.ndarray  # (n, 3)
    to_subject: np.ndarray  # how far the colour is from the subject's
    at: np.ndarray  # (n, 2): where they lie


def _open(p: _Looks) -> np.ndarray:
    """The pixels of a patch that are room."""
    room = p.room
    if not room.any():
        return room
    like = np.max(np.abs(p.colour - np.median(p.colour[room], axis=0)), axis=-1)
    if np.count_nonzero(room) > STRANGE * room.size:  # ... or as the light on it goes on falling off
        places = np.column_stack([np.ones(len(p.at)), p.at])
        slope = np.linalg.lstsq(places[room], p.colour[room], rcond=None)[0]
        like = np.minimum(like, np.max(np.abs(p.colour - places @ slope), axis=-1))
    firm = np.count_nonzero(p.clear | p.kept)
    room = room | (p.blind & (like < ALIKE) & (like + DIFF_LOW / 2 < p.to_subject))  # the same thing beside it
    strange = np.count_nonzero(~room & ~p.subject)
    if strange <= STRANGE * room.size:
        return room
    # Something lies there that is neither: a hand, a print. No hole through it; what was open stays open.
    return p.kept | p.clear if firm > strange else p.kept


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


def settle(
    alphas: Sequence[np.ndarray], rgbs: Sequence[np.ndarray], i: int, decided: Sequence[np.ndarray | None] = ()
) -> tuple[np.ndarray, np.ndarray] | None:
    """``(alpha, where)`` for frame ``i``: its matte with every half see-through patch made subject or room, and the pixels
    that were decided. None when the frame has no such patch.

    ``alphas`` / ``rgbs``: the shot's mattes (0..1; the frames before ``i`` already settled) and pictures on the grid.
    ``decided``: for the frames before ``i``, the pixels this function decided; the model's own answers go before them."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    alpha = alphas[i]
    patch = half_open(alpha)
    if patch is None:
        return None
    first, end = _shot(alphas, rgbs, i)
    ours = [decided[k] if k < min(i, len(decided)) else None for k in range(first, end)]
    alphas, rgbs, i = alphas[first:end], rgbs[first:end], i - first
    h, w = alpha.shape
    px = max(1, round(w / 320))
    ys, xs = np.nonzero(patch)

    def around(pad: int) -> Box:
        return (
            slice(max(0, int(ys.min()) - pad), min(h, int(ys.max()) + pad + 1)),
            slice(max(0, int(xs.min()) - pad), min(w, int(xs.max()) + pad + 1)),
        )

    def beside(area: Box, mask: np.ndarray) -> np.ndarray:
        """How far each pixel of the box is from the nearest colour of ``mask`` (in ``area``) on the side it is alike most."""
        inner = tuple(slice(b.start - v.start, b.stop - v.start) for b, v in zip(box, area))
        picture = _picture(rgbs[i], area)
        rows, cols = np.ogrid[area]
        far = np.full(here.shape, np.inf, np.float32)
        for side in (cols < xs.min(), cols > xs.max(), rows < ys.min(), rows > ys.max()):
            far = np.minimum(far, _unlike(now, _nearest(picture, mask & side)[inner], size))
        return far

    @functools.cache
    def seen_at(k: int) -> np.ndarray:
        """The box in frame ``k``, in the light of this frame."""
        return _picture(rgbs[k], box) * _exposure(alphas, rgbs, k, i)

    box, size = around(12 * px), 2 * px + 1
    here, a = patch[box], alpha[box]
    now = _picture(rgbs[i], box)
    labels, count = ndi.label(here)
    mean = np.asarray(ndi.mean(a, labels, np.arange(count + 1)))[labels]

    # 1. the same picture with a sure answer of the model: the frame before, the one after, and so on outwards
    clear, subject, done = np.zeros(here.shape, bool), np.zeros(here.shape, bool), ~here
    to_subject = np.full(here.shape, np.inf, np.float32)
    other_then = np.zeros(here.shape, bool)
    steady = {-1: here, 1: here}  # going back and going on: where the picture has not changed on the way
    for k, way in ((i + step * way, way) for step in range(1, REACH + 1) for way in (-1, 1)):
        if not 0 <= k < len(alphas):
            continue
        other, own = alphas[k][box], ours[k]
        change = _unlike(now, seen_at(k), size)
        sure = np.ones(here.shape, bool) if own is None else ~own[box]
        is_subject, is_room = (other >= SURE) & sure, (other < CLEAR_ALPHA) & sure
        to_subject = np.where(is_subject, np.minimum(to_subject, change), to_subject)
        same = change < STILL_DIFF
        steady[way] = steady[way] & same
        clear |= ~done & steady[way] & is_room  # a print in the colour of the wall that came in between is not the wall
        subject |= ~done & same & is_subject
        done |= clear | subject
        other_then |= is_room & ~same
    clear &= ~other_then  # at the soft edge of a hand one frame is like the next, but not like the room before it
    done = ~here | clear | subject
    kept = blind = np.zeros(here.shape, bool)
    if i > 0 and not (done & ~clear).all():  # ... then what was an opening in the subject in the frame before
        kept = since = here & ~subject
        for back in LOOKS_BACK:  # like all the frames since it opened: from one to the next a slow hand changes little
            k = i - back
            if k < 0 or not since.any():
                break
            own, last = ours[k], alphas[k]
            ruled = np.zeros(here.shape, bool) if own is None else own[box]
            was_open = ruled & (last[box] < 0.5)
            if np.any(since & ~ruled & (last[box] < CLEAR_ALPHA)):
                was_open |= ~ruled & (last[box] < CLEAR_ALPHA) & _silhouette(last >= 0.5, 1.0)[0][box]
            since = since & was_open
            kept = (kept & since if back == 1 else kept) & (~since | (_unlike(now, seen_at(k), size) < STILL_DIFF))
        done |= kept

    room, todo = clear | kept, ~done
    if np.count_nonzero(todo) > FEW * np.count_nonzero(here):  # a few noisy pixels follow the ones around them, below
        # 2. the colours of the room at this place, and of the subject beside the patch and at this place
        near = sorted((k for k in range(len(alphas)) if k != i), key=lambda k: (abs(k - i), k))
        if len(near) > ROOM_SAMPLES:
            near = [near[round(j)] for j in np.linspace(0, len(near) - 1, ROOM_SAMPLES)]
        behind = np.full_like(now, np.nan)
        if near and _camera_still(alphas, rgbs, i, near, box):
            behind = _room([seen_at(k) for k in near], [alphas[k][box] for k in near])
        seen = np.isfinite(behind[..., 0])
        known = ndi.binary_dilation(seen, iterations=4 * px) if seen.any() else seen
        to_room = np.where(known, _unlike(now, _nearest(behind, seen), size), np.inf)
        solid = ndi.binary_erosion(a >= SURE, iterations=px)
        to_subject = np.minimum(to_subject, beside(box, solid))  # a sleeve on this side, a shirt on that one
        may_open = mean <= MAY_BE_ROOM
        # 3. nobody saw the room there, and the model leans to it: the room right beside the patch
        blind = todo & may_open & ~known
        leans = blind & (mean <= LEANS_TO_ROOM)
        if leans.any():
            wide = around(40 * px)
            clear_now = ndi.binary_erosion(alphas[i][wide] < CLEAR_ALPHA, iterations=px)
            to_room = np.where(leans, np.minimum(to_room, beside(wide, clear_now)), to_room)
        room |= todo & may_open & (to_room < ROOM_DIFF) & (to_room + DIFF_LOW / 2 < to_subject)
        subject |= todo & ~room & (to_subject < DIFF_HIGH)

    # what stays open beside something strange is solid: along the soft edge of a hand a thin rim looks open
    solid_clear, solid_kept = (ndi.binary_opening(part, iterations=2 * px) for part in (clear, kept))
    room, subject = _most(room, here, size) | kept, _most(subject, here, size) & ~kept
    at = np.moveaxis(np.indices(here.shape), 0, -1)
    looks = (room, solid_clear & room, solid_kept, subject, blind, now, to_subject, at)
    on = a >= 0.5
    for k in range(1, count + 1):
        one = labels == k
        on[one] = ~_open(_Looks(*(x[one] for x in looks)))
    kept &= ~on

    # One answer per area, not per pixel: a noisy pixel follows the ones around it.
    for _ in range(2):
        on = np.where(here, ndi.median_filter(on.astype(np.uint8), size=size, mode="nearest") > 0, on)
    on &= ~kept  # smooth already: a second time would wear its corners off frame by frame
    settled = ndi.gaussian_filter(on.astype(np.float32), 0.35 * px, mode="nearest")
    out = alpha.copy()
    out[box] = np.where(here, settled, a)
    return out, patch
