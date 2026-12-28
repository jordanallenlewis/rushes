"""Match sustained lighting changes on the whole recording.

Samples and stretches use take seconds. The renderer maps them to the original
file's CFR frames before slicing windows, even for a piece-local mezzanine.

Invariants:
- A view from a walking or handheld camera is no setup: sun and shade passing by are never matched. Test: tests/test_exposure_match.py::test_a_handheld_walk_keeps_its_light
- A brighter correction never pushes skin or sky that still has detail to white. Test: tests/test_exposure_match.py::test_a_match_stops_where_highlights_would_clip
- A part that is an evenly dimmed copy of the same view is lifted all the way back, and no brighter than that view already is. Test: tests/test_exposure_match.py::test_an_evenly_dimmed_part_comes_all_the_way_back
- A change in the subject's light alone does not scale the room's colour.
  Test: tests/test_exposure_match.py::test_strong_colours_when_only_the_persons_light_changes
- The colour of a wall in brighter light does not count as a tint on a face.
  Test: tests/test_exposure_match.py::test_a_coloured_wall_puts_no_tint_on_a_face
"""

from __future__ import annotations

import functools
import math
import tempfile
from bisect import bisect_left
from collections.abc import Callable, Iterable
from itertools import groupby

import numpy as np

from .exposure import _crop, _luma, apply_lut, clip_table, filter_for, headroom
from .holds import split
from .media import fps_rational
from .timeline import Piece
from .util import any_of

# Video-range codes. Chroma is relative to neutral, headroom is in stops.
FIELDS = ("subject", "background", "u", "v", "clipped", "face", "surround", "headroom")
# Percentiles of each pixel's brightest channel, in video-range codes: how the light is spread over the whole frame.
SPREAD = (5, 20, 35, 50, 65, 80, 90, 98)
TOLERANCE = np.array([12, 13, 6, 6])
IDENTITY = (0.0, 1.0, 0, 0, 1.0)
DIMMED = 1.15  # a smaller even gain is no fade; the curve handles it
EVEN = 0.08  # how far the subject, the room and the spread may differ from one common gain
COLOUR_AT = 150  # 8-bit video code: colour changes as much as the light does here, in the upper half of a lit face
SAME = float(
    TOLERANCE[0]
)  # codes: what the planner calls the same light; a person who moves shifts the darkest share by this much
# Median likeness of neighbouring samples in one view. A tripod holds over 0.995 whatever the light does; a camera walking
# with its subject stays near 0.97 even while the view as a whole looks the same.
STILL_VIEW = 0.99
JUMP_S = 0.6  # the shortest exposure jump the median over five samples lets through


def sample(rgb: np.ndarray, box: list | None) -> list[float]:
    y = _luma(rgb)
    return _measure(rgb, y, box)


def _subject(y: np.ndarray, box: list) -> tuple[float, float, float]:
    h, w = y.shape
    area, _ = _crop(y, box)
    x, top, bw, bh = box
    region = y[max(0, round(top * h)) : round((top + bh) * h), max(0, round(x * w)) : round((x + bw) * w)]
    face = region if region.size else area
    if not area.size:
        area = face = y[:, : max(1, w // 5)]
    f, s = (16 + 219 * float(np.percentile(a, 65)) / 255 for a in (face, area))
    return 0.8 * f + 0.2 * s, f, s


def _measure(rgb: np.ndarray, y: np.ndarray, box: list | None) -> list[float]:
    w = y.shape[1]
    # Side strips keep head movement out of the background measurement.
    sides = np.r_[: max(1, w // 5), w - max(1, w // 5) : w]
    bg = y[:, sides]
    b = 16 + 219 * float(np.percentile(bg, 65)) / 255
    subject, f, s = _subject(y, box) if box else (b, b, b)
    # Grey world on the fixed background, excluding black and blown highlights.
    valid = (bg > 15) & (bg < 245)
    u, v = (
        float(np.median((rgb[:, sides, channel] - bg)[valid])) * factor if valid.any() else 0
        for channel, factor in ((2, 0.473), (0, 0.558))
    )
    spread = 16 + 219 * np.percentile(rgb.max(axis=2), SPREAD) / 255
    light = (subject, b, u, v, float((y >= 253).mean()), f, s, headroom(rgb, y, box, _table()), *spread)
    return [round(float(value), 3) for value in light]


def _structure(y: np.ndarray) -> np.ndarray:
    """Unit-length, zero-mean thumbnail of the outer edges of the frame."""
    for axis, size in enumerate((10, 16)):
        edges = np.linspace(0, y.shape[axis], size + 1, dtype=int)
        if y.shape[axis] < size:
            return np.zeros(80)
        y = np.add.reduceat(y, edges[:-1], axis=axis) / np.diff(edges).reshape((-1, 1) if axis == 0 else (1, -1))
    sides = np.concatenate((y[:, :4], y[:, -4:]), axis=1).ravel()
    # Hands and shoulders often enter the lower edge.
    weights = np.repeat([1.0] * 6 + [0.25] * 4, 8)
    sides -= np.average(sides, weights=weights)
    sides *= weights
    # A blank wall or a fade to black cannot establish a camera position.
    return sides / np.linalg.norm(sides) if sides.std() >= 4 else np.zeros_like(sides)


def _setups(features: np.ndarray, fps: float) -> list[int]:
    """Require two continuous seconds near a fixed view. Never chain adjacent similarities through a pan."""
    ids = [0] * len(features)
    anchors = []
    i = 0
    while i < len(features):
        j = i + 1
        while j < len(features) and features[i] @ features[j] >= 0.89:
            j += 1
        if j - i < max(3, math.ceil(2 * fps)):
            i += 1
            continue
        centre = np.median(features[i:j], axis=0)
        centre /= np.linalg.norm(centre)
        scores = [anchor @ centre for anchor in anchors]
        if scores and max(scores) >= 0.89:
            setup = scores.index(max(scores)) + 1
        else:
            anchors.append(centre)
            setup = len(anchors)
        ids[i:j] = [setup] * (j - i)
        i = j
    # Extend established views through partial occlusion (e.g. a raised arm).
    # Require strong agreement in the remaining 80% of the background.
    for order in (range(1, len(ids)), range(len(ids) - 2, -1, -1)):
        for i in order:
            adjacent = ids[i - order.step]
            if ids[i] or not adjacent:
                continue
            anchor = anchors[adjacent - 1]
            view = features[i]
            score = anchor @ view
            if score < 0.5:
                continue
            keep = np.argsort(abs(view - anchor))[:64]
            a, b = anchor[keep], view[keep]
            a -= a.mean()
            b -= b.mean()
            if score >= 0.88 or a @ b > 0.96 * np.linalg.norm(a) * np.linalg.norm(b):
                ids[i] = adjacent
    return _still(features, ids)


def _still(features: np.ndarray, ids: list[int]) -> list[int]:
    """Drop the setups whose picture keeps moving (handheld, walking): their light belongs to the place."""
    alike = np.einsum("ij,ij->i", features[1:], features[:-1])
    views = np.array(ids)
    same = views[1:] == views[:-1]
    names = {0: 0}
    for setup in range(1, max(ids, default=0) + 1):
        near = alike[same & (views[1:] == setup)]
        if near.size and np.median(near) >= STILL_VIEW:
            names[setup] = len(names)
    return [names.get(setup, 0) for setup in ids]


def samples(frames: Iterable[np.ndarray], faces: list[dict], fps: float, offset: float) -> list[list[float]]:
    """Append a take-local setup number (zero for uncertain or moving views)."""
    boxes = {round((r["t"] + offset) * fps): r["box"] for r in faces if r.get("box")}
    features, out = [], []
    # Only missing detections need a second look. Bound RAM even for long gaps
    # and one-shot proxy iterators, retaining just the luma plane for those frames.
    with tempfile.SpooledTemporaryFile(max_size=8 << 20) as missing:
        for i, frame in enumerate(frames):
            y = _luma(frame)
            features.append(_structure(y))
            out.append([round(i / fps - offset, 5), *_measure(frame, y, boxes.get(i))])
            if boxes and i not in boxes:
                np.save(missing, y)
        ids = _setups(np.asarray(features), fps)
        known: dict[int, list[int]] = {}
        for i, setup in enumerate(ids):
            if setup and i in boxes:
                known.setdefault(setup, []).append(i)
        missing.seek(0)
        for i, setup in enumerate(ids):
            out[i].append(setup)
            if boxes and i not in boxes:
                y = np.load(missing)
                if found := known.get(setup):
                    k = bisect_left(found, i)
                    nearest = min(found[max(0, k - 1) : k + 1], key=lambda j: abs(i - j))
                    subject, face, surround = _subject(y, boxes[nearest])
                    out[i][1], out[i][6], out[i][7] = round(subject, 3), round(face, 3), round(surround, 3)
    return out


def _reference(values: np.ndarray, weights: np.ndarray) -> tuple[np.ndarray, str]:
    """Densest neighbourhood by seconds, with a veto for substantially more clipping."""
    # Bin similar samples first so the search depends on looks, not frame pairs.
    bins, inverse = np.unique(np.rint(values[:, :4] / TOLERANCE * 2), axis=0, return_inverse=True)
    duration = np.bincount(inverse.ravel(), weights)
    clip = np.bincount(inverse.ravel(), weights * values[:, 4]) / duration
    candidates = []
    for i, centre in enumerate(bins):
        near = np.max(abs(bins - centre), axis=1) <= 2
        seconds = duration[near].sum()
        candidates.append((seconds, i, float(np.average(clip[near], weights=duration[near]))))
    best = max(candidates)
    reason = "most recorded seconds"
    alternatives = [c for c in candidates if c[2] + 0.05 < best[2] and c[0] >= min(1, weights.sum() * 0.1)]
    if alternatives:
        best = max(alternatives)
        reason = "less clipping than the dominant look"
    near = (np.max(abs(bins - bins[best[1]]), axis=1) <= 2)[inverse.ravel()]
    return np.median(values[near], axis=0), reason


def _knots(data: np.ndarray, times: np.ndarray) -> list[int]:
    """Simplify the denoised light trace to plateaus and ramps (Douglas-Peucker)."""
    result = {0, len(data) - 1}
    stack = [(0, len(data) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a <= 1:
            continue
        q = (times[a + 1 : b] - times[a]) / (times[b] - times[a])
        predicted = data[a] + q[:, None] * (data[b] - data[a])
        errors = np.max(abs(data[a + 1 : b] - predicted) / TOLERANCE, axis=1)
        k = int(errors.argmax())
        if errors[k] > 0.75:
            mid = a + 1 + k
            result.add(mid)
            stack.extend([(a, mid), (mid, b)])
    return sorted(result)


def _correction(row: np.ndarray, ref: np.ndarray, strength: float, limit: float) -> tuple:
    if not strength:
        return IDENTITY
    y = row[0]
    dy, db = ref[:2] - row[:2]
    # Fit subject gain, then tilt the curve slightly if the background moved
    # differently. A delayed background must not undo the subject correction.
    gamma = 1 + strength * float(np.clip((db - dy) / 260, -0.10, 0.10)) if limit else 1.0
    target = y + dy * strength
    lo, hi = (-limit, limit) if 16 < y < 235 else (0.0, 0.0)
    for _ in range(14):
        stops = (lo + hi) / 2
        if _level(y, (stops, gamma, 0, 0)) < target:
            lo = stops
        else:
            hi = stops
    # The colour of a wall grows with its light. Only what is left without that is another tone of the light (a lamp, a
    # grade): the rest is no tint, and laid over the picture it would turn a face blue-green beside a blue or green wall.
    grown = float(np.clip((ref[1] - 16) / max(1.0, row[1] - 16), 0.5, 2.0))
    du, dv = ref[2:4] - row[2:4] * grown
    return (
        math.copysign(min(limit, round(abs(stops), 2)), stops),
        round(gamma * 200) / 200,
        round(float(np.clip(du * strength * 0.65, -5, 5))),
        round(float(np.clip(dv * strength * 0.65, -5, 5))),
        1.0,
    )


def _undim(row: np.ndarray, ref: np.ndarray, strength: float, limit: float) -> tuple | None:
    """The gain that turns an evenly dimmed picture back into ``ref``, or None when the light itself differs.

    A fade made in a finishing program is one factor with a slight bend, because it works on the light and not on the
    codes. The subject is matched exactly; the room and the whole spread must then agree."""
    now, want = (np.r_[r[:2], r[len(FIELDS) : len(FIELDS) + len(SPREAD)]] - 16 for r in (row, ref))
    # Black stays black under any gain, and white in the reference says only "at least this bright".
    white = want >= 232 - 16
    known = (now > 12) & (want > 12) & ~white
    if not known[0] or known.sum() < 3:
        return None
    x, y = np.log(now[known] / 219), np.log(want[known] / 219)
    bend = float(np.clip(np.polyfit(x, y, 1)[0], 0.9, 1.1)) if np.ptp(x) > 0.5 else 1.0
    gain = math.exp(y[0] - bend * x[0])
    if not DIMMED <= gain <= 2**limit:
        return None
    lifted = 219 * gain * (np.maximum(now, 0) / 219) ** bend
    slack = np.maximum(EVEN * want, SAME)
    if np.any(abs(lifted - want)[known] > slack[known]) or np.any((want - lifted)[white] > slack[white]):
        return None
    gain, bend = 1 + (gain - 1) * strength, 1 + (bend - 1) * strength
    # The same gain brings the colour back. A tint of this part alone can be told only where nothing in the reference is
    # blown out: the tint is measured without such areas, and in the faded part they look like any other wall.
    tint = np.zeros(2) if want.max() >= 219 * 245 / 255 else ref[2:4] - row[2:4] * gain  # 245: ``_measure``
    u, v = (round(float(np.clip(d * strength * 0.65, -5, 5))) for d in tint)
    return (0.0, round(bend * 200) / 200, u, v, round(gain * 200) / 200)


def _full(params: tuple) -> tuple:
    """The five curve parameters. Older plans omit even gain. Rendering appends a room gain limit."""
    return (*params, 1.0) if len(params) == 4 else tuple(params[:5])


def _colour(params: tuple) -> float:
    """By how much colour grows with the light. A picture whose light alone changes looks paler or stronger in colour."""
    stops, _, _, _, even = _full(params)
    if even != 1:
        return even * 2**stops
    gain = (_level(COLOUR_AT, params) - 16) / (COLOUR_AT - 16)
    if len(params) < 6:  # older plans and the worst case for highlight protection
        return gain
    room = params[5]
    return min(gain, max(1.0, room)) if gain > 1 else max(gain, min(1.0, room))


def _level(y: float, params: tuple) -> float:
    stops, gamma, _, _, even = _full(params)
    if 16 < y < 235 and even != 1:
        return min(235.0, 16 + 219 * even * 2**stops * ((y - 16) / 219) ** gamma)
    if not 16 < y < 235 or (stops == 0 and gamma == 1):
        return y
    x = ((y - 16) / 219) ** gamma
    gain = 2**stops
    # Match both value and slope at the knee. White stays fixed.
    headroom = 1 - 0.38 * gain
    level = gain * x if x <= 0.38 else 1 - headroom * ((1 - x) / 0.62) ** (0.62 * gain / headroom)
    return min(234.0, y + max(5.0, (y - 32) * 2), 16 + 219 * level)


@functools.cache
def _table() -> np.ndarray:
    curve = lambda codes, stops: np.array([_level(float(c), (stops, 1, 0, 0)) for c in codes])  # noqa: E731
    return clip_table(curve, 1.0, lambda stops: _colour((stops, 1, 0, 0)))


def _within(params: tuple, room: float) -> tuple:
    """``params`` with its lift held to ``room`` stops."""
    stops, gamma, u, v, even = params
    return params if stops <= max(0.0, room) else (max(0.0, math.floor(room * 100 + 1e-6) / 100), max(1.0, gamma), u, v, even)


def _stats(row: np.ndarray, params: tuple = IDENTITY) -> dict:
    levels = dict(zip(FIELDS, row[: len(FIELDS)], strict=True))
    for key in ("subject", "face", "surround", "background"):
        levels[key] = _level(levels[key], params)
    levels["u"] = levels["u"] * _colour(params) + params[2]
    levels["v"] = levels["v"] * _colour(params) + params[3]
    return {key: round(float(value), 3) for key, value in levels.items()}


def _interpolate(start: tuple, end: tuple, q: float, room: tuple | None = None) -> tuple:
    # Quantize below ~1 midtone code, so a long ramp needs a bounded number of LUTs.
    start, end = _full(start), _full(end)
    q = min(1.0, max(0.0, q))
    values = [a + (b - a) * q for a, b in zip(start, end, strict=True)]
    bound = max(abs(start[0]), abs(end[0]))
    params = (
        math.copysign(min(bound, round(abs(float(values[0])), 2)), values[0]),
        round(float(values[1]) * 200) / 200,
        round(values[2]),
        round(values[3]),
        round(float(values[4]) * 200) / 200,
    )
    if not room or params == IDENTITY:
        return params
    return (*params, round((room[0] + (room[1] - room[0]) * q) * 200) / 200)


def _boundary(previous: float, t: float, upper: float, scenes: list[float], fps: float, offset: float) -> float:
    """Snap a proxy step to a refined source frame without crossing adjacent samples."""
    k = bisect_left(scenes, t - 0.3)
    if k < len(scenes) and previous < scenes[k] <= t + 0.1:
        boundary = round((scenes[k] + offset) * fps) / fps - offset
        if previous < boundary < upper:
            return boundary
    return t


def outdated(rows: list[list[float]]) -> bool:
    """Whether the light was measured by an older Rushes, in rows this planner cannot read."""
    return bool(rows) and len(rows[0]) != len(FIELDS) + len(SPREAD) + 2


def plan_match(
    rows: list[list[float]],
    mode: str,
    strength: float,
    limit: float,
    offset: float,
    fps: float = 30,
    scenes: Iterable[dict] = (),
) -> dict:
    """Plan each setup across all its visits on the recording's sample grid."""
    if not rows or outdated(rows):
        return {}
    times = np.array([row[0] for row in rows])
    period = float(np.median(np.diff(times))) if len(rows) > 1 else 1 / fps
    edges = np.append(times, times[-1] + period)
    scene_times = sorted(s["t"] for s in scenes)
    for i in range(1, len(rows)):
        if rows[i][-1] != rows[i - 1][-1]:
            edges[i] = _boundary(edges[i - 1], edges[i], edges[i + 1], scene_times, fps, offset)
    weights = np.diff(edges)
    runs: dict[int, list] = {}
    a = 0
    for setup, group in groupby(rows, key=lambda row: int(row[-1])):
        b = a + sum(1 for _ in group)
        runs.setdefault(setup, []).append((a, b))
        a = b

    spans, setups = {}, []
    for setup, visits in runs.items():
        local, seconds, ranges = [], [], []
        for a, b in visits:
            ranges.append((len(local), len(local) + b - a, edges[b]))
            local.append([edges[a], *rows[a][1:]])
            local.extend(rows[a + 1 : b])
            seconds.extend(weights[a:b])
        reference, results = _plan_setup(local, seconds, ranges, setup, mode, strength, limit, fps, offset, scene_times)
        if setup:
            setups.append(reference)
        for (a, _), intervals in zip(visits, results, strict=True):
            spans[a] = intervals

    stretches = [span for a in sorted(spans) for span in spans[a]]
    return dict(
        matched=any(s["start"] != IDENTITY or s["end"] != IDENTITY for s in stretches),
        setups=setups,
        reference=setups[0]["reference"] if len(setups) == 1 else {},
        reference_reason=setups[0]["reference_reason"] if len(setups) == 1 else "per setup",
        stretches=stretches,
        match_samples=len(rows),
        offset=offset,
        parameters=["stops", "gamma", "u", "v", "even_gain"],
        max_match_stops=limit,
    )


def _plan_setup(
    points: list,
    weights: list,
    indices: list,
    setup: int,
    mode: str,
    strength: float,
    limit: float,
    fps: float,
    offset: float,
    scenes: list,
) -> tuple:
    raw = np.array(points)[:, 1:-1]
    # A short median rejects flashes and pose jitter. Never smooth across a
    # sustained step: a symmetric median keeps its original sample boundary.
    padded = np.pad(raw, ((2, 2), (0, 0)), mode="reflect")
    smooth = np.median(np.lib.stride_tricks.sliding_window_view(padded, 5, axis=0), axis=2)
    duration = np.array(weights)
    times = duration.cumsum()
    ref, reason = _reference(smooth, duration) if setup else (None, "")
    trace = smooth[:, :4]
    # A turn of the head, a fade or a passing hand can shift a percentile
    # briefly. Require sustained evidence before fitting any ramps.
    sustained = False
    if ref is not None:
        delta = abs(trace - ref[:4]) / TOLERANCE
        # Face-only changes need longer support than changes in the room.
        for signal, seconds in ((delta[:, 0], 3), (delta[:, 1:].max(axis=1), 2)):
            runs = np.flatnonzero(np.diff(np.r_[False, signal > 1, False])).reshape(-1, 2)
            if any(duration[a:b].sum() >= seconds - 1e-6 for a, b in runs):
                sustained = True
                break
        # The camera's own exposure can jump for a moment: the subject and the room move together and come back
        # within one visit (a fade leaves the visit, and a shadow or a hand moves only one of them).
        shift = (trace[:, :2] - ref[:2]) / TOLERANCE[:2]
        joint = np.where(shift[:, 0] * shift[:, 1] > 0, abs(shift).min(axis=1), 0) > 2
        for a, b in np.flatnonzero(np.diff(np.r_[False, joint, False])).reshape(-1, 2):
            if duration[a:b].sum() >= JUMP_S - 1e-6 and any(lo < a and b < hi for lo, hi, _ in indices):
                sustained = True
    knots = _knots(trace, times) if sustained else [0]
    # Refine abrupt changes within a visit as well as changes of setup.
    visit_starts = {lo for lo, _, _ in indices}
    for a, b in zip(knots, knots[1:]):
        if b in visit_starts or b != a + 1 or np.max(abs(trace[b] - trace[a]) / TOLERANCE) <= 1:
            continue
        t = points[b][0]
        upper = points[b + 1][0] if b + 1 < len(points) and b + 1 not in visit_starts else t + 1e-8
        points[b] = [_boundary(points[a][0], t, upper, scenes, fps, offset), *points[b][1:]]
    # Group small variations into one held correction. Only sustained
    # differences beyond the dead band can switch auto into matching.
    groups = [[0]]
    for i in knots[1:]:
        if np.max(abs(trace[i] - trace[groups[-1][0]]) / TOLERANCE) > 1:
            groups.append([])
        groups[-1].append(i)
    room = smooth[:, len(FIELDS) - 1]
    corrections = []
    for group in groups:
        row = np.median(smooth[group[0] : group[-1] + 1], axis=0)
        match = False
        if ref is not None and len(groups) > 1 and mode != "off":
            # A small face-only excursion at one knot can otherwise tilt minutes of steady light.
            delta = abs(row[:4] - ref[:4]) / TOLERANCE
            match = delta[0] > 1 or np.max(delta[1:]) > 0.55
        correction = _correction(row, ref, strength, limit) if match else IDENTITY
        # A faded part gets its exact opposite. The curve would leave the walls grey, or stop at them and the face dark.
        undone = _undim(row, ref, strength, limit) if match else None
        corrections.append(undone or _within(correction, float(room[group[0] : group[-1] + 1].min())))
    # A ramp passes through light of its own: hold back both of its ends until every sample on it keeps its highlights.
    for k, (left, right) in enumerate(zip(groups, groups[1:])):
        a, b = left[-1], right[0]
        q = (times[a + 1 : b] - times[a]) / (times[b] - times[a])
        lift = corrections[k][0] + q * (corrections[k + 1][0] - corrections[k][0])
        over = lift > room[a + 1 : b]
        if over.any():
            share = float(np.min(room[a + 1 : b][over] / lift[over]))
            for j in (k, k + 1):
                corrections[j] = _within(corrections[j], corrections[j][0] * share)
    params = {k: correction for group, correction in zip(groups, corrections, strict=True) for k in group}
    results = []

    def at(i: int) -> tuple:
        if not sustained:
            return IDENTITY
        j = bisect_left(knots, i)
        b = knots[j]
        if b == i:
            return params[b]
        a = knots[j - 1]
        return _interpolate(params[a], params[b], (times[i] - times[a]) / (times[b] - times[a]))

    def room_gain(i: int) -> float:
        # Use the same background tolerance as the match decision, then estimate the light ratio with display gamma.
        bg = smooth[i, 1]
        if ref is None or abs(ref[1] - bg) <= 0.55 * TOLERANCE[1]:
            return 1.0
        return float(((ref[1] - 16) / max(1.0, bg - 16)) ** 2.4)

    for lo, hi, stop in indices:
        stretches = []
        boundaries = [lo, *knots[bisect_left(knots, lo + 1) : bisect_left(knots, hi)], hi]
        for a, b in zip(boundaries, boundaries[1:]):
            last = a if b == a + 1 else min(b, hi - 1)
            start, end = at(a), at(last)
            gains = (room_gain(a), room_gain(last))
            t0 = points[a][0]
            t1 = stop if b == hi else points[b][0]
            before = np.median(raw[a:b], axis=0)
            corrected = [_stats(raw[i], _interpolate(start, end, (points[i][0] - t0) / (t1 - t0), gains)) for i in range(a, b)]
            stretches.append(
                dict(
                    setup=setup,
                    src0=t0,
                    src1=t1,
                    start=start,
                    end=end,
                    room_gain=gains,
                    before=_stats(before),
                    after={key: round(float(np.median([s[key] for s in corrected])), 3) for key in FIELDS},
                )
            )
        results.append(stretches)
    reference = dict(setup=setup, reference=_stats(ref), reference_reason=reason, sustained=sustained) if ref is not None else {}
    return reference, results


def report_static(result: dict, record: dict) -> None:
    """Report the legacy auto curve on the same proxy scale as the match and off modes."""
    if not record.get("applied"):
        return
    for span in result.get("stretches", []):
        span["take_gain"] = record["gain"]
        for key in ("subject", "face", "surround", "background"):
            span["after"][key] = round(float(apply_lut(np.asarray(span["before"][key]), record)), 3)


def grade(plan: dict, role: str) -> str | dict:
    record = ((plan.get("exposure") or {}).get("roles") or {}).get(role) or {}
    return record if record.get("matched") else filter_for(record)


def _lut(params: tuple) -> str:
    stops, gamma, u, v, even = _full(params)
    gain = 2**stops
    x = f"pow((val-minval)/(maxval-minval),{gamma})"
    # lutyuv supplies the actual format's black and white (including 10-bit).
    # Protect superwhites and cap deep shadow lift at five 8-bit codes.
    # Round chroma to the nearest code: cut off, every pale colour comes out a little greener.
    if even != 1:
        # One gain for light and colour, so nothing shifts in hue; the range ends where the camera's did.
        even *= gain
        y = f"if(between(val,minval+1,maxval-1),min(maxval,floor(minval+(maxval-minval)*{even}*{x}+0.5)),val)"
        u, v = (f"clip(8*minval+(val-8*minval)*{even}+({d})*minval/16+0.5,minval,maxval)" for d in (u, v))
        return f"lutyuv=y='{y}':u='{u}':v='{v}'"
    headroom = 1 - 0.38 * gain
    shoulder = f"1-{headroom}*pow((1-{x})/0.62,{0.62 * gain / headroom})"
    curve = f"minval+(maxval-minval)*if(lte({x},0.38),{gain}*{x},{shoulder})"
    cap = "val+max(5*minval/16,2*(val-2*minval))"
    y = f"if(between(val,minval+1,maxval-1),min(maxval-1,min({cap},floor({curve}+0.5))),val)"

    colour = round(_colour(params), 4)

    def chroma(delta: int) -> str:
        moved = f"8*minval+(val-8*minval)*{colour}+({delta})*minval/16+0.5"
        return f"if(between(val,minval,maxval),clip({moved},minval,maxval),val)"

    return f"lutyuv=y='{y}':u='{chroma(u)}':v='{chroma(v)}'"


def _lookup(record: dict) -> Callable[[float], tuple]:
    spans = sorted(record["stretches"], key=lambda s: s["src0"])
    starts = [s["src0"] for s in spans]

    def lookup(seconds: float) -> tuple:
        t = seconds - record["offset"]
        k = bisect_left(starts, t + 1e-8) - 1
        if k < 0 or (k + 1 < len(spans) and starts[k + 1] - t < t - spans[k]["src1"]):
            k += 1
        s = spans[k]
        return _interpolate(s["start"], s["end"], (t - s["src0"]) / (s["src1"] - s["src0"]), s.get("room_gain"))

    return lookup


def _source_runs(piece: Piece, role: str, offset: float, fps: float) -> list[tuple[int, int, int, bool]]:
    start = max(0, round((piece.src0 + offset) * fps))
    return split(start, piece.frames, piece.held(role))


def cut_steps(record: dict, rows: list[list[float]], pieces: list[Piece], fps: float, role: str) -> list[dict]:
    """Measure both sides of final joins using the source frames shown by the renderer."""
    if len(pieces) < 2 or not rows or not record.get("stretches"):
        return []
    f = float(fps_rational(fps))
    offset = record["offset"]
    grid = [row[0] for row in rows]
    lookup = _lookup(record) if record["matched"] else None
    # A zero stop limit can suppress the entire correction, leaving only the static lift.
    sustained = {s["setup"] for s in record["setups"] if s.get("sustained")}
    limit = record["max_match_stops"]

    def edge(piece: Piece, opening: bool) -> tuple:
        runs = _source_runs(piece, role, offset, f)
        _, start, count, held = runs[0 if opening else -1]
        frame = start if opening or held else start + count - 1
        t = frame / f - offset
        # Median of up to three proxy samples within the visible run and setup.
        # A freeze has just one source frame, even when it lasts several seconds.
        lo = bisect_left(grid, start / f - offset - 1e-8)
        hi = bisect_left(grid, (start + count) / f - offset - 1e-8)
        if held or lo >= hi:
            i = max(0, bisect_left(grid, t + 1e-8) - 1)
            window = [rows[i]]
        elif opening:
            window = rows[lo : min(hi, lo + 3)]
        else:
            window = rows[max(lo, hi - 3) : hi][::-1]
        setup = window[0][-1]
        y = float(np.median([row[1] for row in window if row[-1] == setup]))
        params = lookup(frame / f) if lookup else IDENTITY
        graded = _level(y, params) if lookup else float(apply_lut(np.asarray(y), record))
        capped = abs(params[0]) >= limit and (
            limit > 0 or (setup in sustained and record.get("mode") != "off" and record.get("strength", 1) > 0)
        )
        return setup, y, graded, capped

    cuts = []
    for prev, piece in zip(pieces, pieces[1:]):
        a, left, graded_left, capped_left = edge(prev, False)
        b, right, graded_right, capped_right = edge(piece, True)
        cut = dict(t=piece.out0, setups=[a, b], same_setup=bool(a and a == b))
        if cut["same_setup"]:
            cut.update(
                levels=[left, right],
                before=round(abs(left - right), 2),
                after=round(abs(graded_left - graded_right), 2),
                capped=capped_left or capped_right,
            )
        cuts.append(cut)
    return cuts


def timeline(plan: dict, role: str, pieces: list, fps: float, origin: int = 0) -> list[tuple]:
    """Run-length encode on the edit grid once. Holds use the repeated source frame."""
    record = grade(plan, role)
    if not isinstance(record, dict):
        return []
    lookup = _lookup(record)
    f = float(fps_rational(fps))
    spans = []
    for p in pieces:
        for k, a, n, held in _source_runs(p, role, record["offset"], f):
            for j in range(n):
                frame = p.f0 - origin + k + j
                _append(spans, frame, lookup((a + (0 if held else j)) / f))
    return spans


def _append(spans: list, frame: int, params: tuple) -> None:
    if params == IDENTITY:
        return
    if spans and spans[-1][1] == frame and spans[-1][2] == params:
        spans[-1] = (spans[-1][0], frame + 1, params)
    else:
        spans.append((frame, frame + 1, params))


def filters(spans: list[tuple], at: int, frames: int) -> str:
    """Filter suffix for a local frame counter, including the leading comma."""
    enabled: dict[tuple, list[str]] = {}
    for a, b, params in spans:
        lo, hi = max(0, a - at), min(frames, b - at)
        if hi <= lo:
            continue
        if lo == 0 and hi == frames:
            return "," + _lut(params)
        enabled.setdefault(params, []).append(f"between(n,{lo},{hi - 1})")
    return "".join(f",{_lut(params)}:enable='{any_of(ranges)}'" for params, ranges in enabled.items())


def source_filter(exposure: str | dict, at: float, frames: int = 1, fps: float = 1) -> str:
    """Camera clips and stills seek in file time, independently of the edit."""
    if isinstance(exposure, str):
        return exposure
    lookup = _lookup(exposure)
    spans = []
    for i in range(frames):
        _append(spans, i, lookup(at + i / fps))
    return filters(spans, 0, frames).lstrip(",")
