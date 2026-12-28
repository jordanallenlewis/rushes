"""Checks on the uncropped source picture and the head that survives composition."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Iterable

import cv2
import numpy as np


def blinked(m: dict) -> bool:
    """Even a take with no open-eye baseline can have a measurable blink or heavy squint."""
    return bool(
        (m.get("blink") or 0) > 0.35
        or (m.get("squint") or 0) > 0.75
        or (m.get("ear") is not None and m["ear"] < 0.15)
        or (m.get("eye_open") is not None and m["eye_open"] < 0.75)
    )


def sample(rgb: np.ndarray) -> np.ndarray:
    """Small enough to keep adjacent views during a batched decode, before any crop or grade."""
    return cv2.resize(rgb, (160, 90), interpolation=cv2.INTER_AREA)


def _block(mask: np.ndarray) -> bool:
    """A large patch with straight boundaries. Leave ordinary letterbox bars and dark scenery alone."""
    if mask.mean() < 0.07:
        return False
    rows, cols = (np.abs(np.diff(m.astype(np.int8), axis=0)).mean(axis=1) for m in (mask, mask.T))
    if rows.max() > 0.2 and cols.max() > 0.25:
        return True
    for edges in (rows, cols):
        seams = np.flatnonzero(edges > 0.65)
        if len(seams) >= 3 or any(0.2 * len(edges) < seam < 0.8 * len(edges) for seam in seams):
            return True
    return False


def broken(view: np.ndarray, face: list[float] | None = None) -> bool:
    """Black tiles, a surviving sliver of picture or a bar through a face (normalised x, y, w, h)."""
    black = cv2.inRange(view, (0, 0, 0), (13, 13, 13)) > 0
    if black.mean() > 0.8 or _block(black):
        return True
    if face:
        x, y, w, h = face[:4]
        height, width = black.shape
        core = black[
            max(0, round((y + h * 0.15) * height)) : round((y + h * 0.85) * height),
            max(0, round((x + w * 0.1) * width)) : round((x + w * 0.9) * width),
        ]
        if core.size and any((m.mean(axis=1) > 0.85).mean() > 0.06 for m in (core, core.T)):
            return True
    return False


def dissolve(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> bool:
    """Look for the same blend across the picture, even when moving edges hide it."""
    delta = c - a
    energy = float((delta**2).mean())
    if energy <= 100:
        return False
    change = b - a
    projection = (change * delta).mean(axis=2)
    mix = float(projection.mean()) / energy
    if 0.12 < mix < 0.88 and ((change - mix * delta) ** 2).mean() < 0.06 * energy:
        return True
    # Moving edges dominate the squared error. Give each visibly changing pixel one vote.
    power = (delta**2).mean(axis=2)
    moving = power > 8**2
    if moving.mean() < 0.25:
        return False
    mix = np.median(projection[moving] / power[moving])
    if not 0.2 < mix < 0.8:
        return False
    residual = ((change - mix * delta) ** 2).mean(axis=2)
    matches = moving & (residual < 0.06 * power + 4)
    if matches.mean() < max(0.1, 0.2 * moving.mean()):
        return False
    # A pan across a smooth gradient changes every pixel by the same colour.
    shifts = delta[matches]
    varied = ((shifts - np.median(shifts, axis=0)) ** 2).mean(axis=1) > 4**2
    if varied.mean() > 1 / 3:
        return True
    # A flat background can outvote the overlapping subjects. Unlike a gradient it has one colour.
    colours = b[matches]
    flat = ((colours - np.median(colours, axis=0)) ** 2).mean(axis=1) < 4**2
    return bool(flat.mean() > 0.5 and varied.sum() > 0.1 * matches.size)


def transition(left: np.ndarray, middle: np.ndarray, right: np.ndarray) -> bool:
    a, b, c = (v.astype(np.float32) for v in (left, middle, right))
    if dissolve(a, b, c):
        return True
    # A frozen block follows just one neighbour while the rest moves on. A locked camera, static
    # background or still slide matches both. Smooth over codec noise before looking for straight seams.
    before, after = (cv2.blur(np.abs(b - v).mean(axis=2), (3, 3)) for v in (a, c))
    if _block((before > 22) & (after > 22)):  # a short corruption surrounded by good pictures
        return True
    return any(
        _block((same < 3) & (other > 14)) and (same > 14).mean() > 0.12 for same, other in ((before, after), (after, before))
    )


def probes(candidates: Iterable[float], known: Iterable[float] = ()) -> set[float]:
    """Fill gaps around isolated samples in the same decode. These neighbours never become candidates."""
    requested = set(candidates)
    times = sorted(requested.union(known))
    extra = set()
    for t in requested:
        i, j = bisect_right(times, t - 0.1) - 1, bisect_left(times, t + 0.1)
        if i < 0 or t - times[i] > 0.5:
            extra.add(round(t - 0.2, 3))
        if j == len(times) or times[j] - t > 0.5:
            extra.add(round(t + 0.2, 3))
    return extra


def transitions(views: dict[float, np.ndarray]) -> set[float]:
    """Use the nearest views at least a tenth of a second away, even during single-frame refinement."""
    times = sorted(views)
    bad = set()
    for t in times:
        i, j = bisect_right(times, t - 0.1) - 1, bisect_left(times, t + 0.1)
        if i >= 0 and j < len(times) and times[j] - times[i] <= 2 and transition(views[times[i]], views[t], views[times[j]]):
            bad.add(t)
    return bad


def whole_crop(crop: list, faces: list) -> bool:
    """A crop may leave a bystander out entirely. It must not slice through a visible head."""
    x, y, w, h = crop
    for a, b, fw, fh in faces:
        if fh < h * 0.1 or a >= x + w or b >= y + h or a + fw <= x or b + fh <= y:
            continue
        if a <= x or b <= y or a + fw >= x + w or b + fh >= y + h or (y > 0 and b - y < 0.1 * fh):
            return False
    return True


def whole_head(masks: dict[str, np.ndarray]) -> bool:
    """Check the actual placed matte against the expected face oval, including gaps through its interior."""
    alpha, face = masks["subject"], masks["face"]
    oval = face > 0.5
    x, y, w, h = cv2.boundingRect(oval.astype(np.uint8))
    if not w or not h or not whole_crop([0, 0, *alpha.shape[::-1]], [[x, y, w, h]]):
        return False
    head = alpha[: y + h, max(0, x - w // 4) : x + w + w // 4] > 0.5
    if head[0].any() or (x <= w // 4 and head[:, 0].any()) or (x + 1.25 * w >= alpha.shape[1] and head[:, -1].any()):
        return False
    # A straight cut across most of the crown is still visible after the person is moved down.
    top = np.argmax(head.any(axis=1))
    if head[top].sum() > 0.75 * w or (alpha[oval] > 0.5).mean() < 0.8:
        return False
    # A thin missing stripe can pass an area-only check. The eyes, nose and mouth must form one solid piece.
    core = alpha[y + h // 5 : y + 4 * h // 5, x + w // 5 : x + 4 * w // 5] > 0.5
    return bool(core.size and all(np.min(core.mean(axis=k)) > 0.85 for k in (0, 1)))
