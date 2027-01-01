"""Subject dropouts: a part of the subject that leaves the matte for a few frames while the camera still shows it.

A matting network judges each picture alone. It can reject a motion-blurred hand on the very frames where the hand
moves fastest, then find it again. Inferring every frame does not help: those frames are the ones it gets wrong. The
evidence the network does not use is the rest of the shot. `find_dropout` reads it for one frame:

1. The subject is smaller than both shortly before and shortly after (at most `REACH` frames away): something left and
   came back. Nothing else is computed when that is not so, which is nearly every frame.
2. Between where that part was before and where it is after, the camera picture is *not the background*: it differs from
   the background seen at the same pixels on nearby frames (`_background`, a temporal median). A hand that really went
   away shows the background there, and nothing is reported. Where both neighbours have the subject and the picture did
   not change, the subject is still there too.
3. What is found hangs on the subject and is neither much smaller nor much larger than the loss.

The comparison with the background needs a still camera. On a moving one only the unchanged-picture test is left, and
the result says so (``measured`` False).

`recovered` puts the part back in the stream of low-resolution alphas of the matte pipeline; `scan` measures finished
mattes for the ``matte_dropout`` gate. Both work on one small grid (`sample`): RGB uint8 pictures, float 0..1 alphas.

Invariants:
- Ignore enclosed soft patches while measuring and restoring a missing part. Test: tests/test_matte_dropout.py::test_a_large_doubted_patch_does_not_hide_a_lost_hand
- Avoid decoding camera frames when the matte shows no suspected loss. Test: tests/test_matte_dropout.py::test_the_same_motion_with_a_correct_matte_is_clean_and_decodes_nothing
- A hand that actually disappears from the picture must not count as a matte dropout. Test: tests/test_matte_dropout.py::test_a_hand_that_really_goes_away_for_two_frames_is_not_a_dropout
"""

from __future__ import annotations

import itertools
import warnings
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from .. import native

if TYPE_CHECKING:
    from . import pockets

__all__ = ["DROPOUT_VERSION", "HISTORY", "REACH", "Dropout", "find_dropout", "grid", "recovered", "sample", "scan", "suspects"]

DROPOUT_VERSION = 3  # cache boundary: bump when a recovered pixel can change
REACH = 4  # the part must be there at most this many frames before and after; also the look-ahead of `recovered`
HISTORY = 24  # earlier frames kept to know the background
WIDTH = 640  # the measuring grid's width
MIN_LOSS = 0.0025  # smallest loss looked at, as a share of the frame ...
MIN_LOSS_SUBJECT = 0.005  # ... and of the subject
MIN_PART = 0.0005  # smallest connected piece of a part, as a share of the frame
MIN_GAIN = 0.5  # a find must explain at least this share of the loss
MAX_GAIN = 2.5  # a find larger than this many times the loss is something else (a light switched on, a passer-by)
BACKGROUND_ALPHA = 0.05  # at or below this the matte calls a pixel background
DIFF_LOW, DIFF_HIGH = 0.05, 0.12  # colour distance from the background (0..1): belongs to the part / starts a part
STILL_DIFF = 0.04  # a smaller colour change than this is the same picture
MOVING_SHARE = 0.10  # more of the visible background than this differs from itself: the camera moves
MIN_STRONG = 0.25  # share of a region that must be clearly different from the background
SAMPLES = 16  # pictures the background median is taken over, at most


@dataclass(frozen=True)
class Dropout:
    """``alpha``: the part that is missing (0 elsewhere), or None. ``share``: its area as a share of the frame.
    ``loss``: how much smaller the subject is than before and after. ``measured``: False on a moving camera."""

    alpha: np.ndarray | None
    share: float
    loss: float
    measured: bool = True
    missing: np.ndarray | None = None


def grid(height: int, width: int) -> tuple[int, int]:
    """(h, w) of the measuring grid for a picture: at most `WIDTH` wide."""
    w = min(WIDTH, width)
    return max(1, round(height * w / width)), w


def sample(a: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """``a`` (H, W[, C]) picked at the centres of a ``shape`` grid: cheap, and on the same points in every frame."""
    (H, W), (h, w) = a.shape[:2], shape
    if 0 < h <= H and 0 < w <= W and H % h == W % w == 0:
        dy, dx = H // h, W // w
        part = a[dy // 2 :: dy, dx // 2 :: dx]
        if a.ndim == 3 and a.shape[2] == 3 and dx > 1:
            # NumPy copies strided single channels much faster than strided three-byte records.
            return np.stack([part[..., c] for c in range(3)], axis=-1)
        return part.copy()  # the history must not keep the full camera frame alive
    rows = ((np.arange(h) + 0.5) * H / h).astype(np.intp)
    cols = ((np.arange(w) + 0.5) * W / w).astype(np.intp)
    return a[rows[:, None], cols]


def sample_alpha(alpha: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """Sample a stored uint16 alpha before expanding just the grid to float32."""
    small = alpha if alpha.shape == shape else sample(alpha, shape)
    return np.divide(small, np.float32(65535), dtype=np.float32)


def _area(alpha: np.ndarray) -> float:
    return float(np.count_nonzero(alpha >= 0.5)) / alpha.size


def _loss(areas: Sequence[float], i: int) -> float:
    """How much smaller the subject is at ``i`` than both before and after; 0 when that is too little to look at."""
    before, after = areas[max(0, i - REACH) : i], areas[i + 1 : i + 1 + REACH]
    if not before or not after:
        return 0.0
    whole = min(max(before), max(after))
    loss = whole - areas[i]
    return loss if loss >= max(MIN_LOSS, MIN_LOSS_SUBJECT * whole) else 0.0


def suspects(areas: Sequence[float]) -> list[int]:
    """The frames whose subject is smaller than shortly before and shortly after."""
    return [i for i in range(len(areas)) if _loss(areas, i) > 0.0]


Box = tuple[slice, slice]


def _picture(rgb: np.ndarray, box: Box) -> np.ndarray:
    """The box of a picture as float 0..1, averaged over 3x3 (camera noise is not a change)."""
    from scipy.ndimage import uniform_filter  # noqa: PLC0415

    return uniform_filter(np.asarray(rgb[box], np.float32) / np.float32(255), size=(3, 3, 1), mode="nearest")


def _hide(alpha: np.ndarray) -> np.ndarray:
    """Pixels to exclude from the background, including the subject's soft edge."""
    from scipy.ndimage import binary_dilation  # noqa: PLC0415

    return native.pick(
        "dropout_hide",
        lambda: native.dropout_hide(alpha, BACKGROUND_ALPHA),
        lambda: binary_dilation(alpha > BACKGROUND_ALPHA, iterations=2),
    )


def _background(pictures: Iterable[np.ndarray], alphas: Iterable[np.ndarray]) -> np.ndarray:
    """Per pixel the median colour over the pictures on which it was background; NaN where it never was.

    The matte of a frame that lost a hand calls the hand background too. The median outvotes those few frames."""
    stack, hide = [], []
    for picture, alpha in zip(pictures, alphas):
        stack.append(picture)
        hide.append(_hide(alpha))
    seen, hidden = np.stack(stack), np.stack(hide)

    def python() -> np.ndarray:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # a pixel that never was background is NaN, as wanted
            return np.nanmedian(np.where(hidden[..., None], np.float32(np.nan), seen), axis=0)

    return native.pick("median", lambda: native.median(seen, hidden), python)


def _distance(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.max(np.abs(a - b), axis=-1)


def _camera_still(alphas: Sequence[np.ndarray], rgbs: Sequence[np.ndarray], i: int, near: list[int], box: Box) -> bool:
    """Whether the background outside ``box`` looks as it does on the nearby frames."""
    step = 4
    coarse = (slice(None, None, step), slice(None, None, step))
    room = _background((_picture(rgbs[k], coarse) for k in near), (alphas[k][coarse] for k in near))
    known = np.isfinite(room[..., 0]) & (alphas[i][coarse] <= BACKGROUND_ALPHA)
    known[box[0].start // step : box[0].stop // step + 1, box[1].start // step : box[1].stop // step + 1] = False
    if not known.any():
        return False
    changed = _distance(_picture(rgbs[i], coarse), room) > DIFF_LOW
    return float(np.count_nonzero(changed & known)) / np.count_nonzero(known) <= MOVING_SHARE


def _attached_part(on: np.ndarray, evidence: np.ndarray, strong: np.ndarray, px: int, min_pixels: float) -> np.ndarray:
    """The solid regions of ``evidence`` outside the subject ``on`` that touch it and are mostly ``strong``."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    region = ndi.binary_closing(evidence | on, iterations=px) & ~on
    region = ndi.binary_opening(region, iterations=px)  # a swaying outline differs in a thin line; a lost part is solid
    labels, count = ndi.label(region)
    keep = np.zeros_like(on)
    attached = ndi.binary_dilation(on, iterations=2 * px)
    for k in range(1, count + 1):
        one = labels == k
        size = np.count_nonzero(one)
        if size >= min_pixels and np.any(one & attached) and np.count_nonzero(one & strong) >= MIN_STRONG * size:
            keep |= one
    return keep


def find_dropout(alphas: Sequence[np.ndarray], rgbs: Sequence[np.ndarray], i: int) -> Dropout | None:
    """What frame ``i``'s matte lost although the camera still shows it, or None when nothing left and returned."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    from . import pockets  # noqa: PLC0415

    lo, hi = max(0, i - REACH), min(len(alphas), i + REACH + 1)
    patch = pockets.enclosed(alphas[i])
    outside = ~patch
    areas = {k: np.count_nonzero((alphas[k] >= 0.5) & outside) / outside.size for k in range(lo, hi)}
    loss = _loss([areas[k] for k in range(lo, hi)], i - lo)
    if loss <= 0.0:
        return None
    nothing = Dropout(None, 0.0, loss)
    h, w = alphas[i].shape
    px = max(1, round(w / 320))
    on = (alphas[i] >= 0.5) | patch
    # The nearest whole mattes on both sides bound where the part can be now.
    whole = areas[i] + 0.5 * loss
    p = next(k for k in range(i - 1, lo - 1, -1) if areas[k] >= whole)
    n = next(k for k in range(i + 1, hi) if areas[k] >= whole)
    before, after = alphas[p] >= 0.5, alphas[n] >= 0.5
    gone = ndi.binary_opening((before | after) & ~on, iterations=px)
    if not gone.any():
        return nothing
    ys, xs = np.nonzero(gone)
    pad = max(8 * px, round(0.25 * max(np.ptp(ys), np.ptp(xs))))
    box = (
        slice(max(0, int(ys.min()) - pad), min(h, int(ys.max()) + pad + 1)),
        slice(max(0, int(xs.min()) - pad), min(w, int(xs.max()) + pad + 1)),
    )
    near = sorted((k for k in range(len(alphas)) if k != i), key=lambda k: (abs(k - i), k))
    if len(near) > SAMPLES:  # the closest frames may share the drop: spread the samples over the whole window
        near = [near[round(j)] for j in np.linspace(0, len(near) - 1, SAMPLES)]

    on = on[box]
    now = _picture(rgbs[i], box)
    unchanged = np.minimum(_distance(now, _picture(rgbs[p], box)), _distance(now, _picture(rgbs[n], box))) < STILL_DIFF
    held = before[box] & after[box] & unchanged
    room = _background((_picture(rgbs[k], box) for k in near), (alphas[k][box] for k in near))
    distance = np.nan_to_num(_distance(now, room), nan=0.0)
    keep = _attached_part(on, held | (distance > DIFF_LOW), held | (distance > DIFF_HIGH), px, MIN_PART * h * w)
    if not keep.any():
        return nothing
    still = _camera_still(alphas, rgbs, i, near, box)
    if not still:
        distance = np.zeros_like(distance)
        keep = _attached_part(on, held, held, px, MIN_PART * h * w)
    share = float(np.count_nonzero(keep)) / (h * w)
    if not MIN_GAIN * loss <= share <= MAX_GAIN * loss:
        return Dropout(None, 0.0, loss, measured=still)

    # The old matte's soft edge lies between the part and the subject: raise it too, or a thin dark seam would stay.
    margin = 4 * px
    union = np.pad(keep | on, margin, mode="edge")
    union = ndi.binary_closing(union, iterations=2 * px)[margin:-margin, margin:-margin]
    core = ndi.binary_erosion(union, iterations=2 * px, border_value=1)
    # Motion blur mixes the part with the background in proportion to its cover, and so does the distance.
    full = max(DIFF_HIGH, 0.7 * float(np.percentile(distance[keep], 75)))
    soft = np.clip((distance - 0.5 * DIFF_LOW) / (full - 0.5 * DIFF_LOW), 0.0, 1.0)
    soft = np.where(core | held, 1.0, soft)
    out = np.zeros((h, w), np.float32)
    out[box] = np.where(union & ndi.binary_dilation(keep, iterations=3 * px), soft, 0.0)
    out[patch] = 0  # the soft seam can reach past the recovered part
    missing = np.zeros((h, w), bool)
    missing[box] = keep  # The measured loss excludes the soft seam added for recovery.
    return Dropout(out, share, loss, measured=still, missing=missing)


def recovered(
    items: Iterable[tuple],
    note: Callable[[int, Dropout], None] | None = None,
    settled: Callable[[int], None] | None = None,
    undecided: Callable[[int], None] | None = None,
) -> Iterator[tuple]:
    """The pipeline's ``(alpha uint16 low-res, frame RGB, ...)`` items with every dropout put back and every half
    see-through patch made subject or room where the frames around it say which (`rushes.picture.pockets`), in order.

    A frame is passed on at once unless its subject just shrank or such a patch begins. Then up to `REACH` later frames,
    or `pockets.AHEAD` for a patch, are read first, so at most that many full-size frames and one more wait here; of
    earlier ones only the small grid is kept. ``note(frame, dropout)`` is told about each frame a part was put back in,
    ``settled(frame)`` about each one in which a patch got an answer. A patch without one is left as it is and reported to ``undecided``."""
    from . import pockets  # noqa: PLC0415 - it reads this module's measurements
    from .plate import resize  # noqa: PLC0415

    source = iter(items)
    past: deque[tuple[np.ndarray, np.ndarray]] = deque(maxlen=HISTORY)
    said: deque[np.ndarray] = deque(maxlen=HISTORY)  # the model's own mattes, with nothing put back: evidence for `pockets`
    recent: deque[float] = deque(maxlen=REACH)
    waiting: deque[tuple[tuple, np.ndarray, np.ndarray]] = deque()
    patches: deque[np.ndarray | None] = deque()  # of the waiting frames, as far as they were asked for
    plans: list[pockets.Plan] = []  # ... and what happens to them; none without a doubt
    before: pockets.Plan | None = None
    shape: tuple[int, int] | None = None
    index, ended = 0, False

    def pull() -> bool:
        nonlocal shape, ended
        item = None if ended else next(source, None)
        if item is None:
            ended = True
            return False
        low = item[0]
        shape = shape or grid(*low.shape)
        waiting.append((item, sample_alpha(low, shape), sample(item[1], shape)))
        return True

    while waiting or pull():
        item, alpha, rgb = waiting[0]
        raw = alpha
        if not patches:
            patches.append(pockets.half_open(alpha))
        patch = patches[0]
        planned = plans[0] if plans else pockets.Plan.empty(alpha.shape) if patch is not None else None
        if patch is not None and planned is not None:
            _carry_on(patch, planned, before)
            if np.any(patch & ~planned.where & ~planned.left):  # a doubt begins
                while len(waiting) <= pockets.AHEAD and pull():
                    pass
                later = [a for _, a, _ in itertools.islice(waiting, len(patches), None)]
                patches.extend(pockets.half_open(a) for a in later)
                plans = plans or [planned]
                plans += [pockets.Plan.empty(alpha.shape) for _ in range(len(waiting) - len(plans))]
                pockets.plan(
                    [*said, *(a for _, a, _ in waiting)],
                    [*(r for _, r in past), *(r for _, _, r in waiting)],
                    patches,
                    len(said),
                    plans,
                    ended,
                )
                planned = plans[0]
        if undecided is not None and planned is not None and planned.left.any():
            undecided(index)
        area = _area(alpha)
        # Only reject losses below the absolute floor before lookahead. As in suspects(), find_dropout
        # applies the subject-relative limit to the smaller of the two peaks via _loss.
        if recent and max(recent) - area >= MIN_LOSS:
            while len(waiting) <= REACH and pull():
                pass
            # A pocket may have read farther ahead. Only the usual neighbours count as evidence of a lost part.
            after = list(itertools.islice(waiting, 1, REACH + 1))
            found = find_dropout(
                [a for a, _ in past] + [alpha] + [a for _, a, _ in after],
                [r for _, r in past] + [rgb] + [r for _, _, r in after],
                len(past),
            )
            if found is not None and found.alpha is not None:
                low = item[0]
                part = np.rint(resize(found.alpha, (low.shape[1], low.shape[0])) * 65535.0).astype(low.dtype)
                item = (np.maximum(low, part), *item[1:])
                alpha = np.maximum(alpha, found.alpha)
                area = _area(alpha)
                if note is not None:
                    note(index, found)
        if planned is not None and planned.where.any():
            low = item[0]
            size = (low.shape[1], low.shape[0])
            share = np.clip(2.0 * resize(planned.where.astype(np.float32), size), 0.0, 1.0)
            mixed = low + share * (resize(np.where(planned.where, planned.alpha, alpha), size) * 65535.0 - low)
            item = (np.rint(np.clip(mixed, 0.0, 65535.0)).astype(low.dtype), *item[1:])
            if settled is not None:
                settled(index)
        waiting.popleft()
        patches.popleft()
        plans = plans[1:]
        before = planned
        past.append((alpha, rgb))
        said.append(raw)
        recent.append(area)
        index += 1
        yield item
        del item  # the consumer's frame: nothing here keeps it


def _carry_on(patch: np.ndarray, planned: pockets.Plan, before: pockets.Plan | None) -> None:
    """A patch that touches one that was judged, on this frame or the one before, is the rest of that doubt: left alone."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    labels, _ = ndi.label(patch)
    known = planned.where | planned.left
    if before is not None:
        known = known | before.where | before.left
    rest = np.isin(labels, np.unique(labels[known & patch])) & patch & ~planned.where
    planned.left |= rest


def scan(
    alphas: Sequence[np.ndarray],
    pictures: Callable[[int, int], Sequence[np.ndarray]],
    repairs: dict[int, np.ndarray] | None = None,
    *,
    focus: range | None = None,
) -> tuple[list[dict], int]:
    """Dropouts left in a finished matte: ``([{"frame", "share", "runs"}], frames that could not be judged)``.

    Frames outside ``focus`` supply context only. ``pictures(a, b)`` gives the camera pictures of frames
    ``[a, b)`` on the same grid and is only asked around frames whose subject shrank and grew back.
    If supplied, ``repairs`` collects the reconstructed alpha for each reported frame on the same grid."""
    found: list[dict] = []
    unmeasured = 0
    for i in suspects([_area(a) for a in alphas]):
        if focus is not None and i not in focus:
            continue
        a, b = max(0, i - HISTORY), min(len(alphas), i + HISTORY + 1)
        got = find_dropout(alphas[a:b], pictures(a, b), i - a)
        if got is None:
            continue
        if got.alpha is not None and got.share >= MIN_LOSS:
            if repairs is not None:
                repairs[i] = got.alpha
            assert got.missing is not None
            edges = np.flatnonzero(np.diff(got.missing.ravel(), prepend=False, append=False))
            found.append({"frame": i, "share": round(got.share, 5), "runs": edges.reshape(-1, 2).tolist()})
        elif not got.measured:
            unmeasured += 1
    return found, unmeasured
