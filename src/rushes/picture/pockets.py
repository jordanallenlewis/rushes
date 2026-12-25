"""Half see-through patches: a gap between an arm and the body that the matte is only half sure about (#1020).

When the arm moves, the small gap beside it opens or closes within a few frames. The model then answers "about half" for
the whole patch, on the frames it looks at itself too, and the background shines through the person for a moment. No
real thing looks like that: each point of the patch shows either the subject or the room. `settle` decides which:

1. The same picture has the same answer. Where a neighbouring frame of the same shot shows the same colours at the same
   place and its matte is sure there, that answer is taken; where none is, what was decided for the frame before. A patch
   so keeps its answer until the picture there changes or the model is sure of it.
2. Else the colours decide: what the room looked like at this place on nearby frames of the shot, against the solid
   subject right beside the patch and the subject seen at this place.
3. Else the answer of the frame before stays, and without one the patch is subject. A hole through the person needs more
   than a guess: only where the model leans to room (`LEANS_TO_ROOM`) and the patch looks like the room next to it, on the
   other side of the arm, is it a gap. A print on a shirt in the colour of the wall stays a print.

Only a patch that is thick, well inside the subject's outline and closed off by it is judged. Hair, soft outlines and the
thin soft rim of a real opening are left to the model. Works on the small grid of `rushes.picture.dropout`.

Invariants:
- A gap that opens over a few frames has no half see-through patch at any stride. Test: tests/test_matte_pockets.py::test_an_opening_gap_is_never_half_see_through
- A gap that shows the room stays open. Test: tests/test_matte_pockets.py::test_a_gap_that_shows_the_room_stays_open
- A clean matte passes through untouched. Test: tests/test_matte_pockets.py::test_a_clean_matte_is_left_alone
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from .alpha_health import CLEAR_ALPHA, _silhouette, soft_components
from .dropout import (
    BACKGROUND_ALPHA,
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

POCKET_VERSION = 1  # cache boundary: bump when a settled pixel can change
SURE = 0.9  # at or above this the matte says subject (the limit of the final check), below CLEAR_ALPHA room
THICK = 2  # px on the measuring grid: a patch holds a diamond of this radius, a soft rim or contour does not
FEW = 0.02  # share of a patch left undecided by the same picture that is not worth a look at the colours
LEANS_TO_ROOM = 0.4  # a patch of at most this mean alpha may be a gap on the word of the room next to it
CUT_SHARE = 0.5  # more of the picture, or of the subject's place, than this differs between two frames: another shot
ROOM_SAMPLES = 8  # pictures the room's colour at the patch is taken over, at most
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

    def cut(k: int) -> bool:  # between frames k - 1 and k
        a, b = (rgbs[j][::8, ::8].astype(np.float32) / 255.0 for j in (k - 1, k))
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


def _gap(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """`_distance`, infinite where either picture is unknown."""
    return np.nan_to_num(_distance(a, b), nan=np.inf)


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

    box = around(12 * px)
    here, a = patch[box], alpha[box]
    now = _picture(rgbs[i], box)
    subject = np.zeros(here.shape, bool)
    done = ~here
    seen_subject = np.full(here.shape, np.inf, np.float32)

    # 1. the same picture with a sure answer of the model: the frame before, the one after, and so on outwards
    for step in range(1, REACH + 1):
        for k in (i - step, i + step):
            if not 0 <= k < len(alphas):
                continue
            other = alphas[k][box]
            change = _distance(now, _picture(rgbs[k], box))
            own = ours[k]
            sure = np.ones(here.shape, bool) if own is None else ~own[box]
            is_subject = (other >= SURE) & sure
            seen_subject = np.where(is_subject, np.minimum(seen_subject, change), seen_subject)
            take = ~done & (is_subject | ((other < CLEAR_ALPHA) & sure)) & (change < STILL_DIFF)
            subject[take] = is_subject[take]
            done |= take

    if i > 0:  # ... then what was decided for the frame before
        still = _distance(now, _picture(rgbs[i - 1], box)) < STILL_DIFF
        take = ~done & still
        subject[take] = (alphas[i - 1][box] >= 0.5)[take]
        done |= take
    todo = ~done
    before = alphas[i - 1][box] if i > 0 else np.ones(here.shape, np.float32)
    subject[todo] = (before >= 0.5)[todo]
    if np.count_nonzero(todo) > FEW * np.count_nonzero(here):  # a few noisy pixels follow the ones around them, below
        # 2. the colours of the room at this place, and of the subject beside the patch and at this place
        near = sorted((k for k in range(len(alphas)) if k != i), key=lambda k: (abs(k - i), k))
        if len(near) > ROOM_SAMPLES:
            near = [near[round(j)] for j in np.linspace(0, len(near) - 1, ROOM_SAMPLES)]
        room = np.full_like(now, np.nan)
        if near and _camera_still(alphas, rgbs, i, near, box):
            room = _room([_picture(rgbs[k], box) for k in near], [alphas[k][box] for k in near])
        seen = np.isfinite(room[..., 0])
        known = ndi.binary_dilation(seen, iterations=4 * px) if seen.any() else seen
        to_room = np.where(known, _gap(now, _nearest(room, seen)), np.inf)
        solid = ndi.binary_erosion(a >= SURE, iterations=px)
        to_subject = np.minimum(seen_subject, _gap(now, _nearest(now, solid)))
        apart = np.abs(np.where(known, to_room, 0.0) - np.where(np.isfinite(to_subject), to_subject, 1.0))
        clear = known & (apart >= DIFF_LOW / 2)
        # 3. no colour to go by: the frame before, else the subject
        rest = before >= CLEAR_ALPHA
        labels, count = ndi.label(here)
        mean = np.asarray(ndi.mean(a, labels, np.arange(count + 1)))[labels]
        leans = todo & ~known & (mean <= LEANS_TO_ROOM)
        if leans.any():
            wide = around(40 * px)
            clear_now = ndi.binary_erosion(alphas[i][wide] < CLEAR_ALPHA, iterations=px)
            inner = tuple(slice(b.start - v.start, b.stop - v.start) for b, v in zip(box, wide))
            around_it = _picture(rgbs[i], wide)
            rows, cols = np.ogrid[wide]
            to_near_room = np.full(here.shape, np.inf, np.float32)
            for side in (cols < xs.min(), cols > xs.max(), rows < ys.min(), rows > ys.max()):  # a wall here, a chair there
                to_near_room = np.minimum(to_near_room, _gap(now, _nearest(around_it, clear_now & side)[inner]))
            rest &= ~(leans & (to_near_room < DIFF_LOW) & (to_near_room < to_subject))
        subject[todo] = np.where(clear, to_subject < to_room, rest)[todo]

    # One answer per area, not per pixel: a noisy pixel follows the ones around it.
    on = np.where(here, subject, a >= 0.5)
    for _ in range(2):
        on = np.where(here, ndi.median_filter(on.astype(np.uint8), size=2 * px + 1, mode="nearest") > 0, on)
    settled = ndi.gaussian_filter(on.astype(np.float32), 0.35 * px, mode="nearest")
    out = alpha.copy()
    out[box] = np.where(here, settled, a)
    return out, patch
