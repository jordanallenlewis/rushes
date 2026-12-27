"""Match sustained lighting changes on the whole recording.

Samples and stretches use take seconds. The renderer maps them to the original
file's CFR frames before slicing windows, even for a piece-local mezzanine.

Invariants:
- A view from a walking or handheld camera is no setup: sun and shade passing by are never matched. Test: tests/test_exposure_match.py::test_a_handheld_walk_keeps_its_light
- A brighter correction never pushes skin or sky that still has detail to white, except a window that is white in the reference. Test: tests/test_exposure_match.py::test_a_match_stops_where_highlights_would_clip
- A part that is an evenly dimmed copy of the same view is lifted all the way back, and no brighter than that view already is. Test: tests/test_exposure_match.py::test_an_evenly_dimmed_part_comes_all_the_way_back
- Nothing near white stops one plain gain that fits the whole picture; only a wall that is that bright itself brings nothing down for another person. Test: tests/test_light_match.py::test_a_white_shirt_before_a_light_wall_comes_all_the_way_back
- A reflection cannot switch the correction inside a stretch of steady light. Test: tests/test_light_match.py::test_a_brief_reflection_never_changes_the_light
- Check for detail on the person at least every two seconds of steady light. Test: tests/test_light_match.py::test_a_print_visible_for_only_two_seconds_keeps_both_shades
- Pictures left out by time cannot veto a correction. Test: tests/test_light_match.py::test_a_print_left_out_does_not_stop_the_match
- A cut includes the source frames selected by the proxy filter. Test: tests/test_light_match.py::test_a_cut_checks_the_source_frame_shown_by_the_proxy
- A small movement with one clear match is no change of the light on the face. Test: tests/test_light_match.py::test_a_moving_feature_on_the_face_does_not_stop_the_match
- A small highlight cannot hide matching skin or clothes. Test: tests/test_light_match.py::test_a_highlight_cannot_hide_a_steady_face_or_shirt
- A change in the room cannot clip a face or shirt or pull apart two that match. Test: tests/test_light_match.py::test_the_room_cannot_lift_a_face_or_shirt_that_already_matches
- No case of a review comes out worse than before windows and people were told apart, by the rule of the test; where a measure is unsure, the old way counts. Test: tests/test_light_against_main.py::test_no_case_is_worse_than_before
- Light over the end of the range takes its colour with it; below that every colour is kept to the code. Test: tests/test_light_match.py::test_near_white_loses_its_colour_softly_and_the_middle_keeps_it
- White is what reaches the end in all three colours, and it comes down only where the reference shows one level for all of it. Test: tests/test_light_match.py::test_a_window_that_is_white_in_every_part_stays_white_and_the_blown_wall_is_named
- A corrected frame keeps the tags of the frame it was. Test: tests/test_light_callers.py::test_a_corrected_frame_keeps_everything_else_it_carries
- The room's light and tint come from the same places in every part: never from a window, nor from a place that is blown out in one of them. Test: tests/test_light_match.py::test_the_tint_of_the_room_is_measured_beside_the_window
- The room says what the light did: another person in it is never matched to the one before. Test: tests/test_light_match.py::test_another_person_in_the_same_room_changes_nothing
- How bright skin or a shirt is never decides which part leads, and a short part never overrules a much longer one. Test: tests/test_light_match.py::test_a_short_part_never_changes_a_much_longer_one
- Two colours are compared as a screen shows them, never past the end of red, green or blue. Test: tests/test_light_match.py::test_a_matched_window_of_any_colour_is_no_step
- A reflection cannot hide a window with one colour at its limit. Test: tests/test_light_match.py::test_a_reflection_cannot_hide_a_change_in_window_tint
- A second bright area cannot hide a change in a window. Test: tests/test_light_match.py::test_a_larger_bright_area_cannot_hide_a_window_change
- Measure each pane separately even when a larger window has dividers. Test: tests/test_light_match.py::test_a_divided_window_cannot_hide_a_smaller_window_change
- Wall colours are compared at the same coordinates outside every window. Test: tests/test_light_match.py::test_shade_and_a_board_cannot_hide_wall_tint
- Without a common wall the light stays as recorded. Test: tests/test_light_match.py::test_without_a_common_wall_the_light_stays_and_the_step_is_named
- The brightness and tint of a colour come from one place in the picture. Test: tests/test_light_match.py::test_a_whiteboard_cannot_hide_a_change_in_the_colour_of_the_wall
- A difference of the light that stays above ``STEP`` is named, with its time; a fade and another person are none. Test: tests/test_light_match.py::test_a_step_that_stays_is_named_with_its_time
"""

from __future__ import annotations

import base64
import functools
import math
import tempfile
import zlib
from bisect import bisect_left
from collections.abc import Callable, Iterable
from itertools import groupby

import numpy as np
from scipy.ndimage import label, uniform_filter

from .damage import on_grid
from .exposure import _crop, _luma, apply_lut, clip_table, filter_for, headroom
from .holds import split
from .media import fps_rational
from .timeline import Piece
from .util import any_of

# Video-range codes. Chroma is relative to neutral, headroom is in stops.
FIELDS = ("subject", "background", "u", "v", "clipped", "face", "surround", "headroom")
# Percentiles of each pixel's brightest channel, in video-range codes: how the light is spread over the whole frame.
SPREAD = (5, 20, 35, 50, 65, 80, 90, 98)
PLACES = (
    "window window_u window_v room beside walls_low walls_high window_high strips lost pane pane_u pane_v wall strip_u strip_v"
).split()
LEVELS = len(FIELDS) + len(SPREAD)
FIXED = LEVELS + len(PLACES)
COLOURS = (("wall", "u", "v"), ("window", "window_u", "window_v"), ("pane", "pane_u", "pane_v"))
WINDOWS = [LEVELS + PLACES.index(key) for keys in COLOURS[1:] for key in keys]
TOLERANCE = np.array([12, 13, 6, 6])
# What may stay between two matched parts without a word, in video-range codes: what the planner calls the same light,
# and for the person, who moves, what QA allows at a cut (qa.max_subject_step).
STEP = {"subject": 18.0, "background": 13.0, "window": 13.0, "tint": 6.0}
WINDOW_LIMITS = [STEP["window"], STEP["tint"], STEP["tint"]]
MOVING = 24  # codes from one end of a stretch to the other ...
BLACK = 56  # ... that starts or ends under this level: a fade
DIM_FACE = 40  # video-range codes above black
NEARLY_BLOWN = 0.88  # of the range: from here on one of the three colours of a wall may have reached the end already
OTHERS = 2  # of the eight levels of the spread that another person may change
SOFT = 0.1  # of the range: how far below its white point a lifted picture starts to bend into white
WHITE = 1.05  # the light that becomes white in a lifted picture
IDENTITY = (0.0, 1.0, 0, 0, 1.0, WHITE)
BLOWN = 245  # 8-bit luma: what is measured there says nothing about the room
TOP = 252  # 8-bit code: a place is white when every channel reaches it. A cream wall and a pale blue board are bright, not white.
SPECKS = 0.0005  # of the picture: less than this is noise
NEARLY = 0.8  # of the range: a window that reaches this with the gain of the room was as white as the other one
OUTSHINES = 1.2  # a window is this much brighter than the room, also where it is not blown out
# How many 8-bit codes of U and V make blue and red reach the end of the range alone, per share of the range: 224 / 1.8556 and
# 224 / 1.5748. Light over the end takes that much colour with it, as in the camera: a window that is white in the reference
# comes back white, a sky or a mint window that is not keeps the colour it has there.
OUTRUN = (120.7, 142.2)
OWN = 3  # times as fast where the colour is blue or red itself: that one passed the end before the light did
NEAR_WHITE = 0.95  # of the range: from here to white a tint for the room fades out, or it would tint what is white
TWO_SURFACES = 0.04  # of the range: noise and a wall that is not evenly lit take a measured colour this far outside of it
ALIKE = 0.35  # of the logarithm of light: two factors this close are one
COOL = (1, -1)  # the side of grey on which U (blue) and V (green and cyan) are cool
BLOCKS = 6  # stretches of one graph that are corrected by themselves; more of them share one, with what lies between
LOST = 253  # brightest channel (8 bit): a place that reaches this holds no detail. Never how bright a face or a shirt is: light
# skin and a white shirt are bright in a good exposure too.
TOO_HIGH = 0.06  # added to the clipped share where skin is lost: just enough for ``_reference`` to look for a better one
SKIN_LOST = 0.25  # of the face without detail: the exposure was too high, whatever the rest says
NIGHT = 24  # video-range code: a picture darker than this is black, and no backdrop
SMALL = 0.55  # of a tolerance: a difference of the room that is matched once there is anything to match
STEADY = np.array([1.0, 0.55, 1.0, 1.0, 1.0, 1.0])  # of the tolerances: how far one held correction reaches along a ramp
SHORTER = 2  # a look with less clipping is followed unless another one lasts more than this many times as long
UNSURE = 1.8  # the same where only windows differ
ALONE = 0.5  # the room moved less than this share of what the person's change would do to it: the light of the room is the same
PLAIN = -1  # in place of a setup number: a backdrop without structure, which cannot tell one camera position from another
FAINT = 1.0  # 8-bit codes: a backdrop with less structure than ``CLEAR`` founds no view, but above this it can belong to one
CLEAR = 4.0
DIMMED = 1.14  # a smaller even gain is no fade; the curve handles it ...
FAINTER = 1.055  # ... and this much less downwards, where the curve leaves more behind
EVEN = 0.08  # how far the subject, the room and the spread may differ from one common gain
SAME = float(
    TOLERANCE[0]
)  # codes: what the planner calls the same light; a person who moves shifts the darkest share by this much
# Median likeness of neighbouring samples in one view. A tripod holds over 0.995 whatever the light does; a camera walking
# with its subject stays near 0.97 even while the view as a whole looks the same.
STILL_VIEW = 0.99
SLIGHT = 0.2  # stops: a match smaller than this gives way to a lift of the whole take
JUMP_S = 0.6  # the shortest exposure jump the median over five samples lets through


def sample(rgb: np.ndarray, box: list | None) -> list[float]:
    y = _luma(rgb)
    return _measure(rgb, y, box)


def _subject(y: np.ndarray, box: list) -> tuple[float, float, float]:
    w = y.shape[1]
    area, _ = _crop(y, box)
    region = _part(y, box, False)
    face = region if region.size else area
    if not area.size:
        area = face = y[:, : max(1, w // 5)]
    f, s = (16 + 219 * float(np.percentile(a, 65)) / 255 for a in (face, area))
    return 0.8 * f + 0.2 * s, f, s


def _measure(rgb: np.ndarray, y: np.ndarray, box: list | None) -> list[float]:
    sides = _side(y.shape[1])
    bg = y[:, sides]
    b = 16 + 219 * float(np.percentile(bg, 65)) / 255
    subject, f, s = _subject(y, box) if box else (b, b, b)
    # Grey world on the fixed background, excluding black and blown highlights.
    valid = (bg > 15) & (bg < 245)
    u, v = (
        float(np.median((rgb[:, sides, channel] - bg)[valid])) * factor if valid.any() else 0
        for channel, factor in ((2, 0.473), (0, 0.558))
    )
    spread = 16 + 219 * np.percentile(_peak(rgb), SPREAD) / 255
    light = (subject, b, u, v, float((y >= 253).mean()), f, s, headroom(rgb, y, box, _table()), *spread)
    return [round(float(value), 3) for value in light]


def _peak(rgb: np.ndarray) -> np.ndarray:
    return np.maximum(np.maximum(rgb[..., 0], rgb[..., 1]), rgb[..., 2])


def _side(width: int) -> np.ndarray:
    """The columns of the side strips, as in ``_measure``."""
    strip = max(1, width // 5)
    return np.r_[:strip, width - strip : width]


class _Places:
    """Where the windows of one setup are, from all of its samples. The camera stands still, so a place is a place."""

    def __init__(self, shape: tuple[int, int]) -> None:
        self.blown, self.white, self.saturated, self.black = np.zeros((4, *shape), int)
        self.seen, self.above, self.person, self.body = np.zeros((4, *shape), int)
        self.side = np.zeros(shape, bool)
        self.side[:, _side(shape[1])] = True
        self.boxes = 0

    def add(self, rgb: np.ndarray, box: list | None) -> None:
        y = _luma(rgb)
        if box is not None:
            self.boxes += 1
            self.person[_person(y.shape, box)] += 1
            self.body[_person(y.shape, box, whole=True)] += 1
        blown, black = y >= BLOWN, y <= 15
        side = self.side
        if max(blown[side].mean(), black[side].mean()) > 0.9:
            return  # a flash or a fade to black says nothing about places
        self.black += black
        room = y[side & ~blown]
        self.blown += blown
        self.white += np.minimum(np.minimum(rgb[..., 0], rgb[..., 1]), rgb[..., 2]) >= TOP
        self.saturated += _peak(rgb) >= LOST
        self.seen += ~blown
        if room.size:
            self.above += ~blown & (y >= OUTSHINES * np.median(room))

    def windows(self) -> tuple:
        """Three observations rule out flashes. Exclude a window from the wall in every light."""
        lost = self.blown >= 3
        bright = (self.seen > 0) & (self.above > 0.9 * (self.seen + self.blown))  # a window that is never blown out
        nobody = self.person * 4 <= self.boxes  # a white shirt is no window
        window = (self.white >= 3) & nobody & (self.above * 2 >= self.seen)
        # A shirt goes on beside and under the part that tells the exposure; its brightness is no window's.
        changes = lost & (self.seen >= 3)
        saturated = self.saturated >= 3
        changes |= saturated & (self.seen - self.saturated >= 3)
        changes &= self.body * 4 <= self.boxes
        regions, _ = label(changes)
        sizes = np.bincount(regions.ravel())[1:]
        panes = [np.flatnonzero(regions == i + 1) for i in np.argsort(-sizes) if sizes[i] > SPECKS * changes.size]
        without = lost | bright | saturated | (self.black >= 3)
        return changes, window, self.side & ~without, window | ((bright | saturated) & nobody), panes


def _person(shape: tuple[int, int], box: list, whole: bool = False) -> tuple[slice, slice]:
    """The face and the clothes under it, in rows and columns: narrow, so a window beside the head stays one, or the
    ``whole`` body from the head down to the edge of the picture."""
    h, w = shape
    x, top, bw, bh = (float(v) for v in box)
    if whole:
        return slice(max(0, round(top * h)), h), slice(max(0, round((x - bw) * w)), max(0, round((x + 2 * bw) * w)))
    rows = slice(max(0, round(top * h)), max(0, round((top + 2.35 * bh) * h)))
    return rows, slice(max(0, round((x - 0.35 * bw) * w)), max(0, round((x + 1.35 * bw) * w)))


def _beside(row: list, rgb: np.ndarray, masks: tuple, box: list | None) -> None:
    """Re-measure the same wall and window coordinates in every light."""
    y = _luma(rgb)
    lost, window, walls, outside, panes = masks
    extra = [0.0] * len(PLACES)
    extra[3] = row[1 + FIELDS.index("headroom")]
    extra[8:10] = [row[2], row[1 + FIELDS.index("clipped")]]
    extra[-2:] = row[3:5]
    if walls.any():
        low, mid, high = 16 + 219 * np.percentile(y[walls], (20, 65, 90)) / 255
        level = round(float(mid), 3)
        if box is None and row[1] == row[2]:  # nobody was found: the room stands for the subject too
            row[1] = row[1 + FIELDS.index("face")] = row[1 + FIELDS.index("surround")] = level
        row[2] = level
        extra[4:7] = [1.0, low, high]
        extra[-3], u, v = _yuv(np.median(rgb[walls], axis=0)).tolist()
    else:
        row[2] = u = v = 0.0
    row[3:5] = [round(u, 3), round(v, 3)]
    for i, pane in enumerate(panes):
        start = (0, 10)[i] if i < 2 else len(extra)
        extra[start : start + 3] = _yuv(np.median(rgb.reshape(-1, 3)[pane], axis=0)).tolist()
    if lost.any():  # also where the window is darker than the room for a while: evening, or a blind
        least, most = (16 + 219 * np.percentile(y[lost], (2, 98)) / 255).tolist()
        extra[7] = most if most - least <= STEP["window"] and (y >= BLOWN).mean() <= SPECKS else 0.0
    row[1 + LEVELS : -2] = [round(v, 3) for v in extra]
    if not window.any():
        return
    peak = _peak(rgb)
    gone = peak >= LOST
    peak[window] = 255  # headroom needs only the brightest channel and the original luma
    row[1 + LEVELS + PLACES.index("room")] = headroom(peak[..., None], y, box, _table())
    over, skin = (gone & ~outside).sum() > 0.05 * (~outside).sum(), False
    if box is not None:
        face = _part(gone, box, False)
        skin = bool(face.size and face.mean() > SKIN_LOST)
    # What is white in every part is so in this one too, whatever else is lost: it must not speak for another part.
    row[1 + LEVELS + PLACES.index("lost")] = round(
        float(((y >= 253) & ~(window & ~lost if over or skin else window)).mean()) + TOO_HIGH * skin, 3
    )


def _structure(y: np.ndarray) -> tuple[np.ndarray, float]:
    """Unit-length, zero-mean thumbnail of the outer edges of the frame, and how strong it was in 8-bit codes."""
    for axis, size in enumerate((10, 16)):
        edges = np.linspace(0, y.shape[axis], size + 1, dtype=int)
        if y.shape[axis] < size:
            return np.zeros(80), 0.0
        y = np.add.reduceat(y, edges[:-1], axis=axis) / np.diff(edges).reshape((-1, 1) if axis == 0 else (1, -1))
    sides = np.concatenate((y[:, :4], y[:, -4:]), axis=1).ravel()
    # Hands and shoulders often enter the lower edge.
    weights = np.repeat([1.0] * 6 + [0.25] * 4, 8)
    sides -= np.average(sides, weights=weights)
    sides *= weights
    strong = float(sides.std())
    return (sides / np.linalg.norm(sides) if strong >= FAINT else np.zeros_like(sides)), strong


def _setups(views: np.ndarray, strong: np.ndarray, fps: float) -> list[int]:
    """Require two continuous seconds near a fixed view. Never chain adjacent similarities through a pan."""
    # A blank wall or a fade to black cannot establish a camera position.
    features = np.where(strong[:, None] >= CLEAR, views, 0.0)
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
    # The same wall in less light has less contrast. It is told by its picture, two seconds of it.
    if anchors:
        scores = views @ np.array(anchors).T
        near = np.where((np.array(ids) == 0) & (scores.max(axis=1) >= 0.89), np.argmax(scores, axis=1) + 1, 0)
        for a, b in _runs(near):
            if near[a] and b - a >= max(3, math.ceil(2 * fps)):
                ids[a:b] = [int(near[a])] * (b - a)
    return _still(views, ids)


def _runs(values: np.ndarray) -> list[tuple[int, int]]:
    """Where the same value stands, from and to."""
    edges = [0, *(np.flatnonzero(np.diff(values)) + 1).tolist(), len(values)] if len(values) else []
    return list(zip(edges, edges[1:]))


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


def _smooth(raw: np.ndarray) -> np.ndarray:
    padded = np.pad(raw, ((2, 2), (0, 0)), mode="reflect")
    return np.median(np.lib.stride_tricks.sliding_window_view(padded, 5, axis=0), axis=2)


def _window_columns(width: int) -> list[int]:
    """The first two panes have fixed slots in saved analyses. Any further panes follow the fixed fields."""
    return [*WINDOWS, *range(FIXED, width)]


def _frames(rows: list, fps: float) -> Iterable[int]:
    """Spread five pictures over each steady light, more if they would be over two seconds apart."""
    spacing = max(1, int(2 * fps))
    values = _smooth(np.array([r[1:-2] for r in rows]))
    columns = _window_columns(values.shape[1])
    limits = WINDOW_LIMITS * (len(columns) // 3)
    trace = np.column_stack((_light(values), values[:, columns])) / [*TOLERANCE, 13, 13, *limits]
    a = 0
    for b in range(1, len(rows) + 1):
        if b == len(rows) or np.max(abs(trace[b] - trace[a])) > SMALL:
            n = min(b - a, max(5, math.ceil((b - a) / spacing)))
            yield from (a + (2 * i + 1) * (b - a) // (2 * n) for i in range(n))
            a = b


def samples(frames: Iterable[np.ndarray], faces: list[dict], fps: float, offset: float) -> list[list]:
    """Numeric light readings, a few lossless proxy pictures and a take-local setup number."""
    boxes = {round((r["t"] + offset) * fps): r["box"] for r in faces if r.get("box")}
    features, strengths, out = [], [], []
    with tempfile.SpooledTemporaryFile(max_size=32 << 20) as small:
        for i, frame in enumerate(frames):
            y = _luma(frame)
            feature, strong = _structure(y)
            features.append(feature)
            strengths.append(strong)
            out.append([round(i / fps - offset, 5), *_measure(frame, y, boxes.get(i)), *[0.0] * len(PLACES)])
            small.write(frame.tobytes())
        if not out:
            return []
        shape = frame.shape

        def picture(i: int) -> np.ndarray:
            small.seek(i * math.prod(shape))
            return np.frombuffer(small.read(math.prod(shape)), np.uint8).reshape(shape)

        ids = _setups(np.asarray(features), np.asarray(strengths), fps)
        if boxes:
            ids = [
                PLAIN if not k and strong < CLEAR and max(row[1:3]) > NIGHT else k for k, strong, row in zip(ids, strengths, out)
            ]
            known: dict[int, list[int]] = {}
            for i, setup in enumerate(ids):
                if setup and i in boxes:
                    known.setdefault(setup, []).append(i)
            for i, setup in enumerate(ids):
                if i not in boxes and (found := known.get(setup)):
                    k = bisect_left(found, i)
                    nearest = min(found[max(0, k - 1) : k + 1], key=lambda j: abs(i - j))
                    boxes[i] = boxes[nearest]
                    subject, face, surround = _subject(_luma(picture(i)), boxes[i])
                    out[i][1], out[i][6], out[i][7] = round(subject, 3), round(face, 3), round(surround, 3)
        for i, setup in enumerate(ids):
            out[i].extend((None, setup))
        for setup in sorted(set(ids) - {0, PLAIN}):
            visits = [i for i, k in enumerate(ids) if k == setup]
            places = _Places(shape[:2])
            for i in visits:
                places.add(picture(i), boxes.get(i))
            windows = places.windows()
            for i in visits:
                _beside(out[i], picture(i), windows, boxes.get(i))
            walls = np.packbits(windows[2][:, _side(shape[1])]).tobytes()
            for j in _frames([out[i] for i in visits], fps):
                i = visits[j]
                data = picture(i).tobytes() + walls
                out[i][-2] = [shape[:2], boxes.get(i), base64.b64encode(zlib.compress(data, 1)).decode()]
    return out


def _reference(values: np.ndarray, weights: np.ndarray) -> tuple[np.ndarray, str]:
    """Densest neighbourhood by seconds, with a veto for substantially more clipping by a look that lasts long enough:
    a short part never changes a much longer one."""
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

    if values.shape[1] == LEVELS:  # The original curve chose its reference before excluding windows.
        better_light = [c for c in candidates if c[2] + 0.05 < best[2] and c[0] >= min(1, weights.sum() * 0.1)]
        if better_light:
            best = max(better_light)
        near = (np.max(abs(bins - bins[best[1]]), axis=1) <= 2)[inverse.ravel()]
        return np.median(values[near], axis=0), reason

    def steady(i: int) -> bool:
        """A light on its way only passes through this look; nothing can be matched to that."""
        own = values[(np.max(abs(bins - bins[i]), axis=1) <= 2)[inverse.ravel()]][:, :2]
        part = max(1, len(own) // 4)
        return bool(np.max(abs(np.median(own[-part:], axis=0) - np.median(own[:part], axis=0)) / TOLERANCE[:2]) <= 0.8)

    lost = np.bincount(inverse.ravel(), weights * values[:, LEVELS + PLACES.index("lost")]) / duration
    lost = [float(np.average(lost[near], weights=duration[near])) for near in (np.max(abs(bins - b), axis=1) <= 2 for b in bins)]
    least = min(1, weights.sum() * 0.1)

    def better(seconds: float, i: int, clipped: float) -> bool:
        """What is lost beside the windows says that the exposure was too high. A window that is white in one part and not in
        the other does not: that part may as well be the good one, so the other one must last clearly longer than half of it."""
        real = lost[i] + 0.05 < lost[best[1]] and seconds >= best[0] / SHORTER - 1e-6
        return (real or (clipped + 0.05 < best[2] and seconds > best[0] / UNSURE)) and seconds >= least

    alternatives = [c for c in candidates if better(*c) and steady(c[1])]
    if alternatives:
        best = max(alternatives)
        reason = "less clipping than the dominant look"
    # Closer than what counts as one look above, or the middle between two looks or a moment of a fade would lead, which
    # nobody held: the one that was held for the most seconds, noise and all, and of two alike the brighter.
    # Two shorter parts that are a little alike do not add up against a longer one.
    around = np.flatnonzero((np.max(abs(bins - bins[best[1]]), axis=1) <= 2) | (reason == "most recorded seconds"))
    levels = {int(k): np.median(values[inverse.ravel() == k][:, :4], axis=0) for k in around}
    held = {
        k: round(
            float(sum(duration[i] * np.clip((0.6 - np.max(abs(at - own) / TOLERANCE)) / 0.35, 0, 1) for i, at in levels.items())),
            3,
        )
        for k, own in levels.items()
    }
    centre = max(held, key=lambda k: (held[k], k))
    near = np.max(abs(values[:, :4] - levels[centre]) / TOLERANCE, axis=1) <= 0.5
    return np.median(values[near], axis=0), reason


def _knots(data: np.ndarray, times: np.ndarray, tolerance: np.ndarray = TOLERANCE) -> list[int]:
    """Simplify the denoised light trace to plateaus and ramps (Douglas-Peucker)."""
    result = {0, len(data) - 1}
    stack = [(0, len(data) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a <= 1:
            continue
        q = (times[a + 1 : b] - times[a]) / (times[b] - times[a])
        predicted = data[a] + q[:, None] * (data[b] - data[a])
        errors = np.max(abs(data[a + 1 : b] - predicted) / tolerance, axis=1)
        k = int(errors.argmax())
        if errors[k] > 0.75:
            mid = a + 1 + k
            result.add(mid)
            stack.extend([(a, mid), (mid, b)])
    return sorted(result)


def _sharp(trace: np.ndarray, duration: np.ndarray, tolerance: np.ndarray, seconds: float = 1) -> list[int]:
    """Samples at which the light jumps and stays, also by a step so small that a straight line across it would pass."""
    out: list[int] = []
    side = max(2, round(seconds / float(np.median(duration))))
    for i in range(side, len(trace) - side + 1):
        step = np.median(trace[i : i + side], axis=0) - np.median(trace[i - side : i], axis=0)
        size = abs(step) / tolerance
        k = int(size.argmax())
        near = trace[i, k] - trace[i - 1, k]
        if size[k] > 1 and near * step[k] > 0 and abs(near) >= 0.7 * abs(step[k]):
            out.append(i)
    return out


def _light(rows: np.ndarray) -> np.ndarray:
    """What tells a change of the light: the person, the room, its tint, and the whole side strips. A dark wall can move by
    less than the limit while a bright picture on it or a window moves by more."""
    strips = np.where(rows[..., LEVELS + PLACES.index("beside")] > 0.5, rows[..., LEVELS + PLACES.index("strips")], rows[..., 1])
    wall = rows[..., LEVELS + PLACES.index("wall")]
    return np.concatenate((rows[..., :4], strips[..., None], wall[..., None]), axis=-1)


def _correction(row: np.ndarray, ref: np.ndarray, strength: float, limit: float) -> tuple:
    if not strength:
        return IDENTITY
    y = row[0]
    dy, db, du, dv = ref[:4] - row[:4]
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
    return (
        math.copysign(min(limit, round(abs(stops), 2)), stops),
        round(gamma * 200) / 200,
        *_tint((du, dv), strength),
        1.0,
        WHITE,
    )


def _comparable(row: np.ndarray, ref: np.ndarray) -> bool:
    """Whether both rooms were measured beside the windows, on the same places."""
    return len(row) > LEVELS and bool(min(row[LEVELS + 4], ref[LEVELS + 4]) > 0.5)


def _tint(delta: Iterable[float], strength: float) -> tuple[int, int]:
    """The shift of the two colour channels: held back, because one shift is not the same for dark and bright, never over 5."""
    u, v = (round(float(np.clip(d * strength * 0.65, -5, 5))) for d in delta)
    return u, v


def _person_alone(row: np.ndarray, ref: np.ndarray) -> bool:
    """Whether the person is brighter or darker than in ``ref`` and the room is not: another person, or a lamp on them.
    A change of exposure moves both by one factor, so the room says what the light did, and the person does not."""
    y, b = max(1.0, row[0] - 16), max(1.0, row[1] - 16)
    strips = ref[LEVELS + PLACES.index("strips")] - row[LEVELS + PLACES.index("strips")] if _comparable(row, ref) else 0
    if max(row[1], ref[1]) > 16 + 219 * NEARLY_BLOWN or (abs(strips) > TOLERANCE[1] and strips * (ref[0] - row[0]) > 0):
        return False  # a room that is blown out hides its change, and a wall that is blown out in one part shows it
    if abs(ref[0] - row[0]) <= SAME or abs(ref[1] - row[1]) > TOLERANCE[1]:
        return False
    expected = min(219.0, b * max(1.0, ref[0] - 16) / y) - b
    if abs(expected) < TOLERANCE[1] / 2:  # a room this dark cannot tell; the clothes can
        return not _clothes_too(row, ref)
    return (ref[1] - row[1]) / expected < ALONE


def _person_same(row: np.ndarray, ref: np.ndarray) -> bool:
    k = FIELDS.index("face")
    return bool(np.max(abs(ref[k : k + 2] - row[k : k + 2])) <= SAME)


def _someone_else(row: np.ndarray, ref: np.ndarray) -> bool:
    """Whether face and clothes say that this is another person, in whatever light: they did not change by one factor, and
    they did change."""
    return not _person_same(row, ref) and not _clothes_too(row, ref)


def _who(row: np.ndarray, ref: np.ndarray) -> str | None:
    """Why the person differs where the room does not: "other" (someone else) or "light" (on the person alone)."""
    return None if not _person_alone(row, ref) else "other" if _someone_else(row, ref) else "light"


def _corrected(row: np.ndarray, params: tuple) -> np.ndarray:
    """The levels of ``row`` after a correction."""
    row = np.array(row, float)
    for k in (0, 1, FIELDS.index("face"), FIELDS.index("surround")):
        row[k] = _level(float(row[k]), params)
    return row


def _person_apart(row: np.ndarray, ref: np.ndarray) -> bool:
    """Whether the person is not where the change of the room would put them."""
    return abs(16 + (row[0] - 16) * max(1.0, ref[1] - 16) / max(1.0, row[1] - 16) - ref[0]) > SAME


def _person_blown(row: np.ndarray) -> bool:
    k = FIELDS.index("face")
    return bool(max(row[k : k + 2]) >= 16 + 219 * BLOWN / 255)


def _clothes_too(row: np.ndarray, ref: np.ndarray) -> bool:
    """Whether face and clothes differ by one factor: light does that, another person rarely."""
    k = FIELDS.index("face")
    face, clothes = (_factor(row[i], ref[i]) for i in (k, k + 1))
    return _one_factor(face, clothes)


def _factor(now: float, want: float) -> tuple[float, bool]:
    """How far the light changed, as a logarithm, and whether that is only the least it did: one side is blown out."""
    # In light, not in codes: there one exposure is one factor for dark and bright alike.
    a, b = (math.log(max(y - 16, 1.0) / 219 + 0.099) / 0.45 for y in (now, want))
    return b - a, max(now, want) >= 16 + 219 * BLOWN / 255


def _one_factor(a: tuple[float, bool], b: tuple[float, bool]) -> bool:
    if a[1] == b[1]:
        return abs(a[0] - b[0]) < ALIKE
    least, whole = (a[0], b[0]) if a[1] else (b[0], a[0])
    return abs(least) < ALIKE or (least * whole > 0 and abs(least) < abs(whole) + ALIKE)


def _wall_follows(after: dict, ref: dict) -> bool:
    """Whether a plain wall changed by the factor of the person before it: light does that. Another wall leaves the person
    as they were, and another person leaves the wall."""
    wall, *person = (_factor(after[k], ref[k]) for k in ("background", "face", "surround"))
    if all(p[1] for p in (wall, *person)):
        return False
    least = 0.5 * abs(wall[0])
    return all(_one_factor(wall, p) and (p[1] or p[0] * wall[0] > 0 and abs(p[0]) >= least) for p in person)


def _windows(row: np.ndarray, ref: np.ndarray) -> tuple[float, float] | None:
    """The window's level in this part and in the reference, or None without one that is white in the reference."""
    if len(row) <= LEVELS or not row[LEVELS] or ref[LEVELS] < 16 + 219 * BLOWN / 255:
        return None
    return float(row[LEVELS]), float(ref[LEVELS])


def _window_follows(row: np.ndarray, ref: np.ndarray, params: tuple) -> bool:
    """Whether the window needs this correction as well: then the whole picture was exposed differently."""
    windows = _windows(row, ref)
    return windows is not None and windows[0] < 16 + 219 * BLOWN / 255 and _level(windows[0], params) >= 16 + 219 * NEARLY


def _soft(z: np.ndarray, white: float) -> np.ndarray:
    """Light (0..1 is the range) into the range: straight up to ``SOFT`` below ``white``, then level into 1."""
    knee = white - SOFT
    q = np.clip((z - knee) / SOFT, 0, 1)
    slope = SOFT / (1 - knee)
    bent = knee + (1 - knee) * (slope * q * (1 - q) ** 2 + q * q * (3 - 2 * q))
    return np.where(z <= knee, z, bent)


def _even(x: np.ndarray, gain: float, bend: float, white: float) -> np.ndarray:
    """One gain on the light. Up: softly into white. Down: what was white comes to ``white``, which is 1 (it stays white)
    unless the reference shows how bright all of it is."""
    z = gain * x**bend
    if gain >= 1:
        return _soft(z, white)
    q = np.clip((x - 1 + SOFT) / SOFT, 0, 1)
    return z + (max(gain, min(1.0, white)) - gain) * q**4


def _undim(
    row: np.ndarray, ref: np.ndarray, strength: float, limit: float, by_room: bool = False, legacy: bool = False
) -> tuple | None:
    """Fit a single gain and bend to the recorded levels. For a different person fit only the room."""
    sides = by_room and _comparable(row, ref)  # nobody sits at the walls, so they need no allowance
    walls = slice(LEVELS + PLACES.index("walls_low"), LEVELS + PLACES.index("walls_high") + 1)
    rest = walls if sides else slice(len(FIELDS), LEVELS)
    now, want = (np.r_[r[1 if by_room else 0], r[1], r[rest]] - 16 for r in (row, ref))
    may = OTHERS if by_room and not sides else 0
    # Black stays black under any gain, and white in the reference says only "at least this bright".
    white = want >= 232 - 16
    known = (now > 12) & (want > 12) & ~white
    if not legacy and now[0] > want[0]:
        known &= now < 222 - 16  # the same the other way round, and noise near white is cut off already
    if not known[0] or known.sum() < 3:
        return None
    x, y = np.log(now[known] / 219), np.log(want[known] / 219)
    # With a blown wall the remaining midtones can all be dark. Fit the bend with the brighter wall pixels too.
    if not legacy and now[0] > want[0] and _comparable(row, ref) and np.ptp(x) <= 0.5:
        high = LEVELS + PLACES.index("walls_high")
        x, y = (np.append(z, math.log((r[high] - 16) / 219)) for z, r in ((x, row), (y, ref)))
    wide = np.ptp(x) > 0.5
    bend = float(np.clip(np.polyfit(x, y, 1)[0], 0.9, 1.1)) if wide and not by_room else 1.0
    share = np.maximum(now, 0) / 219
    gain = math.exp(math.log(want[0] / 219) - bend * math.log(now[0] / 219))
    # A few codes of a dark face are a large factor, and a blown out shirt says only "at least this bright": where the picture
    # does not follow the person, its brightest level says it better, if one gain then fits all of it.
    dim = now[0] < DIM_FACE and now[1] > now[0]
    blown = not by_room and (_person_blown(row) or _person_blown(ref))
    if by_room and now[1] > 219 * NEARLY_BLOWN:
        return None  # one colour of this wall may be cut off already, so its level says too little to bring all else down by
    k = 1 + int(np.where(known[1:], now[1:], 0.0).argmax())
    slack = np.maximum(EVEN * want, SAME)

    def fits(lifted: np.ndarray) -> bool:
        off = (abs(lifted - want) > slack) & known
        return bool(off.sum() <= may and not off[-2:].any())  # never the brightest: a lamp that did not follow

    if legacy:
        light = 219 * gain * share**bend
        if not 1.15 <= gain <= 2**limit or not fits(light) or np.any((want - light)[white] > slack[white]):
            return None
        gain = 1 + (gain - 1) * strength
        tint = (0, 0) if want.max() >= 219 * BLOWN / 255 else _tint(ref[2:4] - row[2:4] * gain, strength)
        return (0.0, round((1 + (bend - 1) * strength) * 200) / 200, *tint, round(gain * 200) / 200, WHITE)
    if known[1] and (dim or blown):
        whole = float(want[k] / 219 / (now[k] / 219) ** bend)
        off = [219 * float(abs(g * share**bend - want / 219)[known].mean()) for g in (gain, whole)]
        # Under a cast the brightest colour is another one in each part, so the levels of the picture do not compare.
        cast = np.max(abs(ref[2:4] - row[2:4])) > TOLERANCE[2]
        surely = not cast and off[0] > off[1] + 2 and max(whole, 1 / whole) >= DIMMED and fits(219 * whole * share**bend)
        gain = whole if blown or surely else gain
    if max(gain, FAINTER / gain) < DIMMED or limit <= 0:
        return None
    if gain < 1 and not wide and not by_room:
        return None  # levels this close to each other do not tell what becomes of the brighter ones
    light = gain * share**bend
    if not fits(219 * light):
        return None
    top = WHITE
    if gain < 1:
        # White says only "at least this bright". It comes down where the reference shows all of it at one level; a wall
        # and a window that are both blown out, or white in the reference, leave it where it is.
        high = ref[LEVELS + PLACES.index("window_high")] if len(row) > LEVELS and row[LEVELS] >= 16 + 219 * BLOWN / 255 else 0
        top = min(1.0, (high - 16) / 219) if high else 1.0
        if not fits(219 * _even(share, gain, bend, top)):
            return None
    elif not _windows(row, ref) and np.any((want - 219 * light)[white] > slack[white]):
        return None
    gain = min(max(gain, 2**-limit), 2**limit)
    gain, bend, top = 1 + (gain - 1) * strength, 1 + (bend - 1) * strength, WHITE + (top - WHITE) * strength
    # The same gain brings the colour back. Measured on the whole side strips, a tint of this part alone can be told only
    # where nothing in the reference is blown out: such areas look like any other wall in the faded part.
    told = _comparable(row, ref) or want.max() < 219 * BLOWN / 255
    tint = (0, 0)
    if told:
        wall = LEVELS + PLACES.index("wall") if len(row) > LEVELS else 1
        lifted = (_level(row[wall], (0, bend, 0, 0, gain, top)), *(row[2:4] * gain))
        shown = _as_shown(lifted, (ref[wall], *ref[2:4]))
        tint = _tint(ref[2:4] - shown[1:], strength)
    return (0.0, round(bend * 200) / 200, *tint, round(gain * 200) / 200, round(top * 100) / 100)


def _left(row: np.ndarray, ref: np.ndarray, params: tuple) -> float:
    """What a correction leaves between the two: the person, the whole side strips and the spread, in codes on average."""
    ks = [0, LEVELS + PLACES.index("strips"), *range(len(FIELDS), LEVELS)]
    pairs = [(_level(float(row[k]), params), float(ref[k])) for k in ks if row[k] < 232]
    # White in the reference says only "at least this bright".
    return sum(max(0.0, b - a) if b >= 232 else abs(a - b) for a, b in pairs) / max(1, len(pairs))


def _full(params: tuple) -> tuple:
    """Older records have no white point (five parameters) and no even gain either (four)."""
    return (*params, *IDENTITY[len(params) :])


def _level(y: float, params: tuple) -> float:
    stops, gamma, _, _, even, white = _full(params)
    if 16 < y < 235 and even != 1:
        return 16 + 219 * float(_even(np.asarray((y - 16) / 219), even * 2**stops, gamma, white))
    if y >= 235 and even * 2**stops < 1 and even != 1:
        return 16 + 219 * max(even * 2**stops, min(1.0, white))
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
    return clip_table(lambda codes, stops: np.array([_level(float(c), (stops, 1, 0, 0)) for c in codes]), 1.0)


def _within(params: tuple, room: float) -> tuple:
    """``params`` with its lift held to ``room`` stops."""
    stops, gamma, *rest = params
    return params if stops <= max(0.0, room) else (max(0.0, math.floor(room * 100 + 1e-6) / 100), max(1.0, gamma), *rest)


def _outrun(params: tuple) -> float:
    """The tint of a correction as a share of the range (``OUTRUN``): what white must not get."""
    return round(max(abs(d) / k for d, k in zip(params[2:4], OUTRUN, strict=True)), 5)


def _rgb(level: float, u: float, v: float) -> tuple[float, float, float]:
    """Red, green and blue of a colour, 0..1 where a screen can show them."""
    y = (level - 16) / 219
    red, blue = y + v * 1.5748 / 224, y + u * 1.8556 / 224
    return red, (y - 0.2126 * red - 0.0722 * blue) / 0.7152, blue


def _as_shown(after: tuple, ref: tuple) -> tuple:
    """Clip to the display range, allowing for small rounding errors in the reference."""
    low, high = min(0.0, *_rgb(*ref)), max(1.0, *_rgb(*ref))
    if max(-low, high - 1) > TWO_SURFACES:
        return after
    red, green, blue = (min(high, max(low, c)) for c in _rgb(*after))
    y = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    return 16 + 219 * y, (blue - y) * 224 / 1.8556, (red - y) * 224 / 1.5748


def _unpack(saved: list) -> tuple:
    (h, w), box, encoded = saved
    data = np.frombuffer(zlib.decompress(base64.b64decode(encoded)), np.uint8)
    rgb = data[: h * w * 3].reshape(h, w, 3)
    walls = np.unpackbits(data[h * w * 3 :], count=h * len(_side(w))).reshape(h, -1).astype(bool)
    return rgb, box, walls


def _yuv(rgb: np.ndarray) -> np.ndarray:
    y = _luma(rgb)
    return np.stack(
        [16 + 219 * y / 255, (rgb[..., 2] - y) * 224 / (255 * 1.8556), (rgb[..., 0] - y) * 224 / (255 * 1.5748)], axis=-1
    )


@functools.lru_cache(maxsize=64)
def _levels(params: tuple) -> np.ndarray:
    return np.floor(np.array([_level(y, params) for y in range(236)]) + 0.5)


def _preview(yuv: np.ndarray, params: tuple, limited: bool = False) -> np.ndarray:
    """The 8-bit lutyuv, pseudocolor and lut2 operations in rendering order."""
    stops, _, u, v, even, white = params
    y, uv = yuv[..., 0], yuv[..., 1:]
    out = _levels(params)[y.astype(int)]
    if even != 1:
        uv = np.floor(128 + uv * (even * 2**stops) + 0.5) - 128
    uv = np.clip(uv + [u, v], -112, 112)
    mask = _mask_params(params)
    z = (y - 16) / 219
    if mask[4] > 1:
        z = mask[4] * z ** mask[1]
    q = np.clip((z - NEAR_WHITE) / (1 - NEAR_WHITE), 0, 1)
    lost = z - _soft(z, white) if mask[4] > 1 else 0
    over = 255 * np.clip(lost + _outrun(params) * q * q * (3 - 2 * q), 0, 1)
    over = np.floor(over.astype(np.float32))[..., None]
    less = np.array(OUTRUN) / 255
    uv = np.floor(np.clip(0, uv - over * np.round(OWN * less, 4), uv + over * np.round(less, 4)))
    if limited:
        uv = np.minimum(uv, np.floor(np.maximum(0, TOP / 255 - (out - 16) / 219)[..., None] * OUTRUN))
    return np.concatenate([out[..., None], uv], axis=-1)


def _show(yuv: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(255 * np.stack(_rgb(*np.moveaxis(yuv, -1, 0)), axis=-1)), 0, 255).astype(np.int16)


def _part(rgb: np.ndarray, box: list, shirt: bool) -> np.ndarray:
    x, top, w, h = box
    rows, cols = rgb.shape[:2]
    a, b = (1.5, 2.35) if shirt else (0, 1)
    return rgb[max(0, round((top + a * h) * rows)) : round((top + b * h) * rows), max(0, round(x * cols)) : round((x + w) * cols)]


def _align_face(old: np.ndarray, want: np.ndarray) -> np.ndarray:
    """Match local detail so that broader shading on a cheek does not mask a small movement."""
    radius = max(1, round(min(old.shape[:2]) / 10))

    def detail(rgb: np.ndarray) -> np.ndarray:
        y = _luma(rgb)
        return y - uniform_filter(y, size=2 * radius + 1, mode="nearest")

    padded = np.pad(want, ((radius, radius), (radius, radius), (0, 0)), mode="edge")
    patches = np.lib.stride_tricks.sliding_window_view(detail(padded), old.shape[:2])
    face = detail(old)
    axes = (-2, -1)
    contrast = np.maximum(FAINT, face.std()) * np.maximum(FAINT, patches.std(axis=axes))
    correlation = ((face - face.mean()) * (patches - patches.mean(axis=axes, keepdims=True))).mean(axis=axes) / contrast
    second, best = np.sort(correlation.ravel())[-2:]
    if best < 0.9 or best - second <= max(0.01, 1 - best):
        return want
    y, x = np.unravel_index(correlation.argmax(), correlation.shape)
    return padded[y : y + len(old), x : x + old.shape[1]]


def _check(pictures: list, target: tuple, params: tuple, other: bool, shifts: dict, limited: bool = False) -> str | None:
    """Try a whole stretch. Any loss on the person vetoes the correction, even in just one picture."""
    shifts.clear()
    ref, face, walls = target
    sides = _side(ref.shape[1])
    for rgb, box, _ in pictures:
        if params != IDENTITY:
            video = np.rint(_yuv(rgb)).astype(float)
            after = _show(_preview(video, params, limited))
        else:
            after = rgb
        if walls.any():
            diff = _yuv(after[:, sides][walls]) - _yuv(ref[:, sides][walls])
            tint = diff[:, 1:]
            if np.any(((tint > STEP["tint"]).mean(0) > 0.25) & ((tint < -STEP["tint"]).mean(0) > 0.25)):
                return "wall"
            for k, tolerance in enumerate((STEP["background"], STEP["tint"], STEP["tint"])):
                over = abs(diff[:, k]) > tolerance
                if over.mean() >= 0.1:
                    if k == 0:
                        shifts["room"] = round(float(np.median(diff[over, k])), 1)
                    else:
                        shifts["room_tint"] = np.median(diff[over, 1:], axis=0).astype(float).round(1).tolist()
        if not box or params == IDENTITY:
            continue
        region = _person(rgb.shape[:2], box)
        before, now = _show(video[region]), after[region]
        lost = ((before < 255) & (now == 255)).any(axis=2)
        for axis in (0, 1):
            gap = abs(np.diff(before, axis=axis)).max(axis=-1)
            left = abs(np.diff(now, axis=axis)).max(axis=-1)
            lost[: gap.shape[0], : gap.shape[1]] |= ((gap > 0) & (left == 0)) | ((gap > 2) & (left <= 1))
        if lost.any():
            return "skin" if lost[: round(box[3] * len(rgb))].any() else "shirt"
        for name in ("skin", "shirt"):
            shirt = name == "shirt"
            old, new = (_part(image, box, shirt) for image in (rgb, after))
            want = _part(ref, face, shirt)
            if not old.size or not want.size:
                continue
            want = want[np.arange(old.shape[0]) * want.shape[0] // old.shape[0]][
                :, np.arange(old.shape[1]) * want.shape[1] // old.shape[1]
            ].astype(int)
            if not other:
                tint = np.median((_yuv(new) - _yuv(want)).reshape(-1, 3), axis=0)[1:]
                if abs(tint).max() > STEP["tint"]:
                    shifts[name + "_tint"] = tint.astype(float).round(1).tolist()
            dist = np.linalg.norm(old - want, axis=-1)
            away = np.linalg.norm(new - want, axis=-1) > dist
            if not shirt and not other and away.any():
                aligned = _align_face(old, want)
                if np.any(np.linalg.norm(new - aligned, axis=-1) > np.linalg.norm(old - aligned, axis=-1)):
                    return name
            elif np.any((dist <= 9) & away):
                return name
    return None


def _fallback(rows: np.ndarray, weights: np.ndarray, group: list[int], strength: float, limit: float) -> tuple:
    """Fit the previous matcher’s curve to its own side strips, reference and highlight limit."""
    original = rows[:, :LEVELS].copy()
    original[:, 1] = rows[:, LEVELS + PLACES.index("strips")]
    original[:, 2:4] = rows[:, FIXED - 2 : FIXED]
    ref, _ = _reference(original, weights)
    part = original[group[0] : group[-1] + 1]
    row = np.median(part, axis=0)
    delta = abs(row[:4] - ref[:4]) / TOLERANCE
    if delta[0] <= 1 and max(delta[1:]) <= SMALL:
        return IDENTITY
    return _undim(row, ref, strength, limit, legacy=True) or _within(
        _correction(row, ref, strength, limit), float(part[:, 7].min())
    )


def _pane_keys(i: int) -> tuple[str, str, str]:
    return f"pane{i}", f"pane{i}_u", f"pane{i}_v"


def _stats(row: np.ndarray, params: tuple = IDENTITY, limit_colour: bool = False) -> dict:
    levels = dict(zip(FIELDS, row[: len(FIELDS)], strict=True))
    levels["wall"] = row[LEVELS + PLACES.index("wall")] or levels["background"]
    for key in ("subject", "face", "surround", "background"):
        levels[key] = _level(levels[key], params)
    windows = row[_window_columns(len(row))].reshape(-1, 3)
    for i, colour in enumerate(((levels["wall"], *row[2:4]), *windows)):
        if colour[0]:
            keys = COLOURS[i] if i < len(COLOURS) else _pane_keys(i)
            levels.update(
                zip(keys, colour if params == IDENTITY else _preview(np.rint(colour), params, limit_colour), strict=True)
            )
    return {key: round(float(value), 3) for key, value in levels.items()}


def _interpolate(start: tuple, end: tuple, q: float) -> tuple:
    # Quantize below ~1 midtone code, so a long ramp needs a bounded number of LUTs.
    start, end = _full(start), _full(end)
    values = [a + (b - a) * min(1.0, max(0.0, q)) for a, b in zip(start, end, strict=True)]
    bound = max(abs(start[0]), abs(end[0]))
    return (
        math.copysign(min(bound, round(abs(float(values[0])), 2)), values[0]),
        round(float(values[1]) * 200) / 200,
        round(values[2]),
        round(values[3]),
        round(float(values[4]) * 200) / 200,
        round(float(values[5]) * 100) / 100,
    )


def _boundary(previous: float, t: float, upper: float, scenes: list[float], fps: float, offset: float) -> float:
    """Snap a proxy step to a refined source frame without crossing adjacent samples."""
    k = bisect_left(scenes, t - 0.3)
    if k < len(scenes) and previous < scenes[k] <= t + 0.1:
        boundary = round((scenes[k] + offset) * fps) / fps - offset
        if previous < boundary < upper:
            return boundary
    return t


def _size(params: tuple) -> float:
    """How much a correction changes the light, in stops."""
    return abs(params[0]) + abs(math.log2(params[4]))


def outdated(rows: list[list]) -> bool:
    """Whether the light was measured by an older Rushes, in rows this planner cannot read."""
    extra = len(rows[0]) - FIXED - 3 if rows else 0
    return extra < 0 or extra % 3 != 0


def plan_match(
    rows: list[list],
    mode: str,
    strength: float,
    limit: float,
    offset: float,
    fps: float = 30,
    scenes: Iterable[dict] = (),
    left_out: Iterable[Iterable[float]] = (),
    proxy_fps: float | None = None,
) -> dict:
    """Plan each setup across all its visits on the recording's sample grid. ``left_out``: stretches (seconds) a person
    took out of the video. They are no measure for the rest, and what differs in them is not named."""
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

    out = [(float(a), float(b)) for a, b in left_out]
    stays = np.ones(len(rows), bool)
    if out:
        # Map the cut through the same two fps filters as the pictures, before snapping any edges to scene cuts.
        rate = float(fps_rational(fps))
        proxy = proxy_fps or 1 / period
        sample_rate = min(proxy, 5)
        ticks = np.rint((times + offset) * sample_rate)
        for a, b in out:
            first, end = on_grid(round((a + offset) * rate), round((b + offset) * rate), fps, proxy)
            lo, hi = on_grid(first, end, proxy, sample_rate)
            stays &= (ticks < lo) | (ticks >= hi)
    spans, setups = {}, []
    for setup, visits in runs.items():
        local, seconds, ranges = [], [], []
        for a, b in visits:
            ranges.append((len(local), len(local) + b - a, edges[b]))
            local.append([edges[a], *rows[a][1:]])
            local.extend(rows[a + 1 : b])
            seconds.extend(weights[a:b])
        how = mode if setup != PLAIN else "off"  # not surely the same place: compared, never matched
        kept = np.concatenate([stays[a:b] for a, b in visits])
        reference, results = _plan_setup(local, seconds, ranges, setup, how, strength, limit, fps, offset, scene_times, kept)
        if setup:
            setups.append(reference)
        for (a, _), intervals in zip(visits, results, strict=True):
            spans[a] = intervals

    stretches = [span for a in sorted(spans) for span in spans[a]]
    steps = _steps(stretches, setups, out) if mode != "off" and strength >= 1 and limit > 0 else []
    setups = [view for view in setups if view["setup"] != PLAIN]
    for named in (*stretches, *steps):
        named.pop("shifts", None)
        named["setup"] = max(0, named["setup"])
    return dict(
        matched=any(s["start"] != IDENTITY or s["end"] != IDENTITY for s in stretches),
        slight=all(_size(s[end]) < SLIGHT and s[end][2:4] == (0, 0) for s in stretches for end in ("start", "end")),
        setups=setups,
        reference=setups[0]["reference"] if len(setups) == 1 else {},
        reference_reason=setups[0]["reference_reason"] if len(setups) == 1 else "per setup",
        stretches=stretches,
        match_samples=len(rows),
        offset=offset,
        steps=steps,
        parameters=["stops", "gamma", "u", "v", "even_gain", "white"],
        max_match_stops=limit,
    )


def _fades(levels: list[np.ndarray], seconds: list[float]) -> list[bool]:
    """Which of these neighbouring stretches (person, room and window per sample) belong to a fade from or to black: it is not
    always one straight line, so what goes on changing beside such a stretch belongs to it."""
    ends = [(x[0, :2].max(), x[-1, :2].max()) for x in levels]
    # The last bit of one can be too short to change. A part that stays dark for longer is no fade.
    out = [min(e) < BLACK and (abs(e[0] - e[1]) > MOVING or t < 1) for e, t in zip(ends, seconds, strict=True)]
    dark = [max(e) < BLACK and not fade for e, fade in zip(ends, out, strict=True)]
    out = [fade and not (seconds[k] < 1 and any(dark[max(0, k - 1) : k + 2])) for k, fade in enumerate(out)]
    for k in range(1, len(out)):  # out of black: brighter and brighter
        out[k] |= out[k - 1] and ends[k - 1][0] <= ends[k - 1][1] < ends[k][1] - TOLERANCE[0]
    for k in range(len(out) - 2, -1, -1):  # into black
        out[k] |= out[k + 1] and ends[k][0] - TOLERANCE[0] > ends[k + 1][0] >= ends[k + 1][1]
    # Where it meets another light at a cut it is a step after all, with everything that leads up to it.
    every, at = np.concatenate(levels), np.cumsum([len(x) for x in levels])
    change = abs(np.diff(every, axis=0)).max(axis=1)  # change[i]: from sample i to the next
    for k in range(1, len(levels)):
        if out[k - 1] == out[k]:
            continue
        i = at[k - 1]
        near = np.sort(change[max(0, i - 3) : i + 2])  # a cut is one change alone, a sample or so beside the end of the line
        if near.size > 2 and near[-1] > 2 * near[-2] + TOLERANCE[1]:
            for j in range(k - 1, -1, -1) if out[k - 1] else range(k, len(out)):
                if not out[j]:
                    break
                out[j] = False
    return [bool(x) for x in out]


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
    stays: np.ndarray,
) -> tuple:
    raw = np.array([p[1:-2] for p in points])
    smooth = _smooth(raw)
    duration = np.array(weights)
    times = duration.cumsum()
    ref, reason = _reference(smooth, duration) if setup else (None, "")
    if ref is not None and stays.any() and not stays.all():
        # Another look only: a small cut must not change the light of the whole video by a hair.
        rest, why = _reference(smooth[stays], duration[stays])
        if np.max(abs(rest[:4] - ref[:4]) / TOLERANCE) > 1:
            ref, reason = rest, why
    trace, tolerance = _light(smooth), np.r_[TOLERANCE, TOLERANCE[1], STEP["background"]]
    # A turn of the head, a fade or a passing hand can shift a percentile
    # briefly. Require sustained evidence before fitting any ramps.
    sustained = False
    if ref is not None:
        delta = abs(trace - _light(ref)) / tolerance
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
        # Two parts a little off to either side of the reference are far from each other.
        sustained = sustained or bool(_sharp(trace[:, 1:], duration, tolerance[1:], 2))
    outside = False  # the window alone changes: nothing to match, but to name
    pane_edges = []
    if ref is not None and smooth[:, LEVELS].any():
        columns = _window_columns(len(ref))
        window = smooth[:, columns]
        limits = np.tile(WINDOW_LIMITS, len(columns) // 3)
        over = np.max(abs(window - ref[columns]) / limits, axis=1) > 1
        outside = any(over[a] and duration[a:b].sum() >= 2 - 1e-6 for a, b in _runs(over))
        if outside:
            pane_edges = _sharp(window, duration, limits * SMALL)
            trace, tolerance = np.concatenate((trace, window), axis=1), np.r_[tolerance, limits]
    knots, sharp = [0], []
    if sustained or outside:
        # A window can mark a warning boundary, but only the room and person can switch the correction.
        small = tolerance[:6].copy()
        small[1:] *= SMALL
        sharp = _sharp(trace[:, :6], duration, small)
        edges = sorted({0, *sharp, *pane_edges, len(trace)})
        for a, b in zip(edges, edges[1:]):
            knots += [a + k for k in _knots(trace[a:b], times[a:b], tolerance)]
        knots = sorted(set(knots))
    # Refine abrupt changes within a visit as well as changes of setup.
    visit_starts = {lo for lo, _, _ in indices}
    for a, b in zip(knots, knots[1:]):
        if b in visit_starts or b != a + 1 or np.max(abs(trace[b] - trace[a]) / tolerance) <= 1:
            continue
        t = points[b][0]
        upper = points[b + 1][0] if b + 1 < len(points) and b + 1 not in visit_starts else t + 1e-8
        points[b] = [_boundary(points[a][0], t, upper, scenes, fps, offset), *points[b][1:]]
    # Group small variations into one held correction. Only sustained
    # differences beyond the dead band can switch auto into matching.
    groups = [[0]]
    for i in knots[1:]:
        if np.max(abs(trace[i] - trace[groups[-1][0]])[:6] / (tolerance[:6] * STEADY)) > 1 or i in sharp:
            groups.append([])
        groups[-1].append(i)
    room = smooth[:, FIELDS.index("headroom")]
    if ref is not None and ref[LEVELS] >= 16 + 219 * BLOWN / 255:
        room = smooth[:, LEVELS + PLACES.index("room")]  # a window that is white in the reference may turn white here
    corrections = []
    limited = set()
    protected, shifts = {}, {}
    pictures = {i: p[-2] for i, p in enumerate(points) if p[-2] and stays[i] and sustained and mode != "off"}
    if pictures and ref is not None:
        near = min(pictures, key=lambda i: np.max(abs(smooth[i, :4] - ref[:4]) / TOLERANCE))
        target = _unpack(pictures[near])
    for group in groups:
        row = np.median(smooth[group[0] : group[-1] + 1], axis=0)
        match = False
        toward, undone = ref, None
        most = float(room[group[0] : group[-1] + 1].min())
        if ref is not None and len(groups) > 1 and mode != "off":
            # A small face-only excursion at one knot can otherwise tilt minutes of steady light.
            delta = abs(_light(row) - _light(ref)) / tolerance[:6]
            match = delta[0] > 1 or np.max(delta[1:]) > SMALL
        if match and not row[LEVELS + PLACES.index("wall")]:
            protected.update(dict.fromkeys(group, "wall"))
            match = False
        if match and ref is not None:
            # A faded part gets its exact opposite. The curve would leave the walls grey, or stop at them and the face dark.
            undone = _undim(row, ref, strength, limit)
            curve = _within(_correction(row, ref, strength, limit), most)
            if undone and _left(row, ref, undone) > _left(row, ref, curve) + 1:
                undone = curve
            if not undone and _person_apart(row, ref):  # the room alone says what the light did
                other = _someone_else(row, ref)
                opposite = (ref[0] - row[0]) * (ref[1] - row[1]) < 0
                undone = _undim(row, ref, strength, limit, by_room=True)
                if undone and not other:
                    # Perhaps the same person, with a lamp of their own: then the room must not take them further away,
                    # unless they look the same by chance, which the window can tell. (Where the two went opposite ways it
                    # is somebody else: no light does that to one person.)
                    away = not opposite and abs(_level(float(row[0]), undone) - ref[0]) > abs(row[0] - ref[0])
                    same = _person_same(row, ref)
                    # Too bright, one colour of a wall reaches the end before the others: its level says too little then.
                    near = ref[1] > 16 + 219 * NEARLY_BLOWN
                    if undone[4] < 1 or near or (away or same) and not (same and _window_follows(row, ref, undone)):
                        undone = None
                if other or _person_alone(row, ref):  # nothing but a tint can be told from this
                    toward = np.r_[row[:2], ref[2:]]
                    match = np.max(delta[2:4]) > SMALL
                elif opposite:
                    toward = np.r_[row[0], ref[1:]]  # following the person would take the room further away
        correction = _correction(row, toward, strength, limit) if match and toward is not None else IDENTITY
        before, correction = correction[0], undone or _within(correction, most)
        if ref is not None and not undone and correction[0] < before:
            away = abs(_level(row[0], correction) - ref[0]) > abs(row[0] - ref[0])
            if away and _left(row, ref, correction) > _left(row, ref, IDENTITY):
                correction = IDENTITY
        if ref is not None and mode != "off" and sustained:
            saved = (pictures[i] for i in range(group[0], group[-1] + 1) if i in pictures)
            frames = [_unpack(picture) for picture, _ in groupby(saved)]
            if not frames and correction != IDENTITY and (len(group) > 1 or not pictures):
                protected.update(dict.fromkeys(group, "samples"))
                correction = IDENTITY
            other = _person_apart(row, ref) and _someone_else(row, ref)
            if frames and target[1] and correction != IDENTITY:
                shirt = _part(target[0], target[1], True)
                if shirt.size:
                    other |= all(
                        np.all((_part(f, box, True).astype(int) - shirt.mean()) * np.sign(ref[1] - row[1]) > STEP["subject"])
                        for f, box, _ in frames
                        if box
                    )
                # If the reference lost a channel, plan the colour limit before testing the actual result.
                if correction[4] > 1 and not _person_apart(row, ref):
                    region = _person(target[0].shape[:2], target[1])
                    clipped = _peak(target[0][region]) >= LOST
                    if clipped.any():
                        y = _luma(target[0][region])[clipped]
                        current = _luma(frames[0][0][region])[clipped]
                        stops, bend, u, v, gain, white = correction
                        share = min(1.0, float(np.median(y / np.maximum(1, 255 * _even(current / 255, gain, bend, white)))))
                        if share > 0.9:
                            correction = _interpolate(
                                (stops, max(0.9, bend + math.log2(share)), u, v, gain * share, white), correction, 0.0
                            )
                            limited.update(group)
            differences = {}
            if frames and (part := _check(frames, target, correction, other, differences, group[0] in limited)):
                limited.difference_update(group)
                correction = IDENTITY if part == "wall" else _fallback(smooth, duration, group, strength, limit)
                if _check(frames, target, correction, other, differences):
                    correction = IDENTITY
                    _check(frames, target, correction, other, differences)
                protected.update(dict.fromkeys(group, part))
            if frames:
                shifts.update(dict.fromkeys(group, differences))
        corrections.append(correction)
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

    for lo, hi, stop in indices:
        stretches = []
        boundaries = [lo, *knots[bisect_left(knots, lo + 1) : bisect_left(knots, hi)], hi]
        for a, b in zip(boundaries, boundaries[1:]):
            start, end = at(a), at(min(b, hi - 1))
            t0 = points[a][0]
            t1 = stop if b == hi else points[b][0]
            if b == a + 1:
                end = start
            before = np.median(raw[a:b], axis=0)
            limit_colour = a in limited
            corrected = (
                [_stats(before, start, limit_colour)]
                if start == end
                else [
                    _stats(raw[i], _interpolate(start, end, (points[i][0] - t0) / (t1 - t0)), limit_colour) for i in range(a, b)
                ]
            )
            stretches.append(
                dict(
                    setup=setup,
                    src0=t0,
                    src1=t1,
                    start=start,
                    end=end,
                    before=_stats(before),
                    after={key: round(float(np.median([s[key] for s in corrected if key in s])), 3) for key in corrected[0]},
                )
            )
            if a in shifts:
                stretches[-1]["shifts"] = shifts[a]
            if limit_colour:
                stretches[-1]["limit_colour"] = True
            if a in protected:
                stretches[-1]["protected"] = protected[a]
            elif ref is not None and (who := _who(before, ref) or _who(_corrected(before, start), ref)):
                stretches[-1]["person"] = who
            elif ref is not None and _person_apart(before, ref) and _someone_else(before, ref):
                stretches[-1]["person"] = "other"
        parts = [raw[a:b][:, [0, 1, LEVELS]] for a, b in zip(boundaries, boundaries[1:])]
        for stretch, moving in zip(stretches, _fades(parts, [s["src1"] - s["src0"] for s in stretches]), strict=True):
            stretch["moving"] = moving
        results.append(stretches)
    reference = (
        dict(setup=setup, reference=_stats(ref), reference_reason=reason, sustained=sustained, window_changes=outside)
        if ref is not None
        else {}
    )
    return reference, results


def _shown(span: dict, left_out: list[tuple[float, float]]) -> float:
    """Seconds of ``span`` that nobody took out."""
    rest = [(span["src0"], span["src1"])]
    for a, b in left_out:
        rest = [(x, y) for x0, x1 in rest for x, y in ((x0, min(x1, a)), (max(x0, b), x1)) if y > x]
    return sum(b - a for a, b in rest)


def _differs(after: dict, ref: dict, person: str | None = None) -> dict:
    """``person``: "other" where someone else sits in the same light, which is no difference to speak of.
    Colours are compared as a screen shows them."""
    out: dict = {}
    after = dict(after)
    colours = list(COLOURS)
    while f"pane{len(colours)}" in after:
        colours.append(_pane_keys(len(colours)))
    for level, u, v in colours:
        if level in after and level in ref:
            after[level], after[u], after[v] = _as_shown(*((look[level], look[u], look[v]) for look in (after, ref)))
        if u in ref and u in after:
            tint = [round(after[k] - ref[k], 1) for k in (u, v)]
            key = "room_tint" if level == "wall" else "window_tint"
            if max(map(abs, tint)) > max(map(abs, out.get(key, [STEP["tint"]]))):
                out[key] = tint
        if level != "wall" and level in after and level in ref:
            shift = after[level] - ref[level]
            if abs(shift) > abs(out.get("window", STEP["window"])):
                out["window"] = round(shift, 1)
    for what, key in (("person", "subject"), ("room", "background")):
        if key not in ref or key not in after or (what, person) == ("person", "other"):
            continue
        shift = after[key] - ref[key]
        if what == "room" and "wall" in ref and "wall" in after:
            wall = after["wall"] - ref["wall"]
            if ref["wall"] == ref[key] or abs(wall) > abs(shift):
                shift = wall
        if abs(shift) > STEP[key]:
            out[what] = round(shift, 1)
    return out


def _steps(stretches: list[dict], setups: list[dict], left_out: list[tuple[float, float]]) -> list[dict]:
    """Name the shorter side of a visible step, and any stretch protected by the picture check."""
    out: list[dict] = []
    for view in (r for r in setups if r["sustained"] or r["window_changes"]):
        plain = view["setup"] == PLAIN
        spans = [s for s in stretches if s["setup"] == view["setup"]]
        spans = [s for s in spans if _shown(s, left_out) >= min(JUMP_S, s["src1"] - s["src0"]) - 1e-6]
        # A fade from or to black is meant.
        differs = [{} if s["moving"] else _differs(s["after"], view["reference"], s.get("person")) for s in spans]
        for span, d in zip(spans, differs, strict=True):
            if not span["moving"] and "shifts" in span:
                d.pop("room_tint", None)
                d.update(span["shifts"])
        if plain:  # another backdrop, or another person, is no step
            keep = ("person", "room")
            ref = view["reference"]
            light = [
                "person" in d or ("room" in d and _wall_follows(s["after"], ref)) for s, d in zip(spans, differs, strict=True)
            ]
            differs = [{k: d[k] for k in keep if k in d} if told else {} for told, d in zip(light, differs, strict=True)]
        length = [s["src1"] - s["src0"] for s in spans]
        apart = [t for t, d in zip(length, differs, strict=True) if d]
        looks = [s["after"] for s, d in zip(spans, differs, strict=True) if d and s["src1"] - s["src0"] >= JUMP_S]
        one = all(not _differs(look, looks[0], "other") for look in looks[1:])  # several lights have no other side
        if one and not any(s.get("protected") for s in spans) and 2 * sum(apart) > sum(length) > sum(apart):
            other = differs[max((t, i) for i, (t, d) in enumerate(zip(length, differs, strict=True)) if d)[1]]
            turned = {k: [-x for x in v] if isinstance(v, list) else -v for k, v in other.items()}
            differs = [{} if d else turned for d in differs]
        named: list[dict] = []
        for span, what in zip(spans, differs, strict=True):
            last = named[-1] if named else None
            if (
                not (what or span.get("protected") and not span["moving"]) or span["src1"] <= 0
            ):  # a camera that ran before the recording
                continue
            if (
                last
                and abs(last["src1"] - span["src0"]) < 1e-3
                and (set(last["differs"]) & set(what) or span.get("protected") and last.get("protected") == span["protected"])
            ):
                last["src1"] = float(span["src1"])
                last["differs"] = max(
                    last["differs"], what, key=lambda d: max((np.max(np.abs(x)) for x in d.values()), default=0)
                )
            else:
                named.append(
                    dict(setup=view["setup"], src0=max(0.0, float(span["src0"])), src1=float(span["src1"]), differs=what)
                    | ({"plain": True} if plain else {})
                )
            if "protected" in span:
                named[-1]["protected"] = span["protected"]
                if span["start"] != IDENTITY:
                    named[-1]["fallback"] = True
        out += [s for s in named if s["src1"] - s["src0"] >= JUMP_S - 1e-6]
    return sorted(out, key=lambda s: s["src0"])


def _toward(blue: float, red: float) -> str:
    if red > 0:
        return "more purple" if blue > 0 else "warmer"
    return "bluer" if blue > 0 else "greener"


def step_text(step: dict) -> str:
    """One step that stays, in plain words: when, and what is different."""
    differs, said = step["differs"], []
    for what, name in (
        ("person", "person"),
        ("skin", "face"),
        ("shirt", "shirt"),
        ("room", "room"),
        ("window", "window (or the brightest area)"),
    ):
        words = []
        if what in differs:
            words.append("brighter" if differs[what] > 0 else "darker")
        if tint := differs.get(f"{what}_tint"):
            words.append(_toward(*tint))
        if words:
            said.append(f"the {name} is {' and '.join(words)}")
    listed = " and ".join([", ".join(said[:-1]), said[-1]] if len(said) > 1 else said)
    when = f"From {clock(step['src0'])} to {clock(step['src1'])} of the recording {listed} than in the rest"
    if step.get("protected") == "samples":
        return f"From {clock(step['src0'])} to {clock(step['src1'])} Rushes left the light unchanged because it had no pictures to check"
    if step.get("protected") == "wall":
        return f"From {clock(step['src0'])} to {clock(step['src1'])} Rushes left the room light unchanged because it could not find the same wall in both parts"
    if step.get("protected"):
        part = "face" if step["protected"] == "skin" else "shirt"
        action = "used a different correction" if step.get("fallback") else "left the light unchanged"
        when = f"{when}, so" if listed else f"From {clock(step['src0'])} to {clock(step['src1'])}"
        return f"{when} Rushes {action} to protect the {part}"
    return when + (
        ". The light was not matched, because a plain backdrop does not show whether this is the same place"
        if step.get("plain")
        else ". Matching the light cannot even this out"
    )


def clock(seconds: float, digits: int = 1) -> str:
    """Recording time as a person reads it and ``leave_out.stretch`` takes it back: 1:05 or 1:05.4."""
    whole, rest = divmod(round(max(0.0, seconds) * 10**digits), 10**digits)
    return f"{whole // 60}:{whole % 60:02d}" + (f".{rest:0{digits}d}".rstrip("0") if rest else "")


def clock_span(a: float, b: float, fps: float) -> str:
    """``a``..``b`` for ``leave_out.stretch``, outwards to whole frames: no frame of it stays."""
    f = float(fps_rational(fps))
    return f"{clock(math.floor(a * f + 1e-3) / f, 3)}-{clock(math.ceil(b * f - 1e-3) / f, 3)}"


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


def _curves(params: tuple) -> tuple[str, str, str]:
    """Brightness, U and V of one correction, in the words of lutyuv."""
    stops, gamma, u, v, even, white = _full(params)
    gain = 2**stops
    x = f"pow((val-minval)/(maxval-minval),{gamma})"
    # lutyuv supplies the actual format's black and white (including 10-bit).
    # Protect superwhites and cap deep shadow lift at five 8-bit codes.
    if even != 1:
        # One gain for light and colour, so nothing shifts in hue; ``_soft`` in ffmpeg's words.
        even *= gain
        u, v = (f"clip(floor(8*minval+(val-8*minval)*{even}+({d})*minval/16+0.5),minval,maxval)" for d in (u, v))
        if even < 1:
            top = max(even, min(1.0, white))
            x = "min(1,(val-minval)/(maxval-minval))"
            level = f"{even}*pow({x},{gamma})+{top - even}*pow(max(0,({x}-{1 - SOFT})/{SOFT}),4)"
            return f"if(gt(val,minval),floor(minval+(maxval-minval)*({level})+0.5),val)", u, v
        knee = round(white - SOFT, 4)
        slope = SOFT / (1 - knee)
        q = f"st(1,min(1,(ld(0)-{knee})/{SOFT}))"
        bent = f"{knee}+{1 - knee}*({slope}*{q}*pow(1-ld(1),2)+ld(1)*ld(1)*(3-2*ld(1)))"
        level = f"st(0,{even}*{x});if(lte(ld(0),{knee}),ld(0),{bent})"
        y = f"if(between(val,minval+1,maxval-1),min(maxval,floor(minval+(maxval-minval)*({level})+0.5)),val)"
        return y, u, v
    headroom = 1 - 0.38 * gain
    shoulder = f"1-{headroom}*pow((1-{x})/0.62,{0.62 * gain / headroom})"
    curve = f"minval+(maxval-minval)*if(lte({x},0.38),{gain}*{x},{shoulder})"
    cap = "val+max(5*minval/16,2*(val-2*minval))"
    y = f"if(between(val,minval+1,maxval-1),min(maxval-1,min({cap},floor({curve}+0.5))),val)"

    def chroma(delta: int) -> str:
        return f"if(between(val,minval,maxval),clip(val+({delta})*minval/16,minval,maxval),val)"

    return y, chroma(u), chroma(v)


def _lut(params: tuple) -> str:
    y, u, v = _curves(params)
    return f"lutyuv=y='{y}':u='{u}':v='{v}'"


# What a frame of them keeps; another one takes the nearest. Deeper ones would need a table of many megabytes.
TABLE_FORMATS = "|".join(f"yuv{sub}p{deep}" for deep in ("", "10le") for sub in ("420", "422", "444", "440"))


def _mask(params: tuple) -> str:
    """Light above white as a pseudocolor mask, at the frame’s own depth."""
    stops, gamma, _, _, even, white = _full(params)
    gain, tint = even * 2**stops, _outrun(params)
    up = even != 1 and gain > 1
    if not up and not tint:
        return ""
    # pseudocolor knows no white of the format, but its lowest code of luma is the 16 of 8 bits.
    unit = "(ymin/16)"
    x = f"clip((val/{unit}-16)/219,0,1)"
    light = f"st(0,{f'{gain}*pow({x},{gamma})' if up else x})"
    knee = round(white - SOFT, 4)
    bent = f"{knee}+{1 - knee}*({SOFT / (1 - knee)}*ld(1)*pow(1-ld(1),2)+ld(1)*ld(1)*(3-2*ld(1)))"
    lost = f"st(1,clip((ld(0)-{knee})/{SOFT},0,1));st(2,max(0,ld(0)-if(lte(ld(0),{knee}),ld(0),{bent})))" if up else "st(2,0)"
    near = f"st(1,clip((ld(0)-{NEAR_WHITE})/{1 - NEAR_WHITE:.4f},0,1))"
    return f"{light};{lost};{near};255*{unit}*min(1,ld(2)+{tint}*ld(1)*ld(1)*(3-2*ld(1)))"


def _pale(plane: int) -> str:
    """A colour plane ``x`` brought towards grey by the light ``y`` that went over the end, in the words of lut2: grey, held
    between the colour less that light and the colour plus it."""
    less = OUTRUN[plane] / 255
    grey = "192*bdx-1408"  # 128 of 8 bits and 512 of 10: a power for each of a million entries takes longer than the rest
    return f"clip({grey},x-{OWN * less:.4f}*y,x+{less:.4f}*y)"


def _mask_params(params: tuple) -> tuple:
    stops, gamma, u, v, even, white = _full(params[:6])
    even = math.ceil(even * 2**stops * 50 - 1e-6) / 50 if even != 1 and even * 2**stops > 1 else even
    return (0.0, round(gamma * 50) / 50, u, v, even, white)


def _filter(name: str, table: dict[tuple, str]) -> str:
    """The corrections ``table``, each with the ``enable`` option of its frames: brightness and colour by one table, and
    the colour near white by another one of brightness and colour together. Every frame stays the frame it was, with all of
    its tags: whatever scales it afterwards reads the matrix and the range from them."""
    limited = [enable.removeprefix(":enable='").removesuffix("'") for p, enable in table.items() if len(p) > 6]
    tables = "".join(f",{_lut(params[:6])}{enable}" for params, enable in table.items())
    # A ramp has a correction for every step of its light. The colour near white follows it in coarser steps, always the same
    # ones, or a render that starts elsewhere would show a seam.
    masks: dict[str, list[str]] = {}
    for params, enable in table.items():
        if mask := _mask(_mask_params(params)):
            masks.setdefault(mask, []).append(enable.removeprefix(":enable='").removesuffix("'"))
    if not masks:
        return tables
    whole, light, done, over = (f"[{name}{x}]" for x in ("w", "l", "d", "o"))
    when = lambda ranges: f":enable='{any_of(ranges)}'" if all(ranges) else ""  # noqa: E731
    shown = when([x for ranges in masks.values() for x in ranges])
    chain = ",".join(f"pseudocolor=c0=0:c1='{mask}':c2='{mask}':i=0{when(ranges)}" for mask, ranges in masks.items())
    out = f",format={TABLE_FORMATS},split{whole}{light};{light}{chain}{over};{whole}{tables[1:]}{done}"
    out += f";{done}{over}lut2=c0=x:c1='{_pale(0)}':c2='{_pale(1)}'{shown}"
    if limited:
        full, level, room = (f"[{name}{x}]" for x in ("full", "level", "room"))
        unit = "(ymin/16)"
        headroom = f"max(0,{TOP / 255}-(val/{unit}-16)/219)"
        blue, red = (f"floor({unit}*(128+{k}*{headroom}))" for k in OUTRUN)
        out += f",split{full}{level};{level}pseudocolor=c0=0:c1='{blue}':c2='{red}':i=0{room}"
        out += f";{full}{room}lut2=c0=x:c1='min(x,y)':c2='min(x,y)'{when(limited)}"
    return out


def _lookup(record: dict) -> Callable[[float], tuple]:
    spans = sorted(record["stretches"], key=lambda s: s["src0"])
    starts = [s["src0"] for s in spans]

    def lookup(seconds: float) -> tuple:
        t = seconds - record["offset"]
        k = bisect_left(starts, t + 1e-8) - 1
        if k < 0 or (k + 1 < len(spans) and starts[k + 1] - t < t - spans[k]["src1"]):
            k += 1
        s = spans[k]
        params = _interpolate(s["start"], s["end"], (t - s["src0"]) / (s["src1"] - s["src0"]))
        return (*params, True) if s.get("limit_colour") else params

    return lookup


def _source_runs(piece: Piece, role: str, offset: float, fps: float) -> list[tuple[int, int, int, bool]]:
    start = max(0, round((piece.src0 + offset) * fps))
    return split(start, piece.frames, piece.hold if role == "main" else ())


def cut_steps(record: dict, rows: list[list], pieces: list[Piece], fps: float, role: str) -> list[dict]:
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
        params = lookup(frame / f)[:6] if lookup else IDENTITY
        graded = _level(y, params) if lookup else float(apply_lut(np.asarray(y), record))
        capped = (abs(params[0]) >= limit or abs(math.log2(params[4])) >= limit - 0.005) and (
            limit > 0 or (setup in sustained and record.get("mode") != "off" and record.get("strength", 1) > 0)
        )
        look = np.median([row[1 : 1 + len(FIELDS)] for row in window if row[-1] == setup], axis=0)
        return setup, y, graded, capped, _corrected(look, params)

    cuts = []
    for prev, piece in zip(pieces, pieces[1:]):
        a, left, graded_left, capped_left, look_left = edge(prev, False)
        b, right, graded_right, capped_right, look_right = edge(piece, True)
        a, b = max(0, a), max(0, b)
        cut: dict = dict(t=piece.out0, setups=[a, b], same_setup=bool(a and a == b))
        if cut["same_setup"]:
            cut.update(
                levels=[left, right],
                before=round(abs(left - right), 2),
                after=round(abs(graded_left - graded_right), 2),
                capped=capped_left or capped_right,
            )
            if who := _who(look_left, look_right):  # the room did not change: no light to match
                cut["person"] = who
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


def _blocks(spans: list[tuple[int, int]], frames: int) -> list[tuple[int, int]]:
    """``spans`` as at most ``BLOCKS`` stretches: the smallest gaps between them are filled."""
    out: list[tuple[int, int]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    while len(out) > BLOCKS:
        k = min(range(1, len(out)), key=lambda i: out[i][0] - out[i - 1][1])
        out[k - 1 : k + 1] = [(out[k - 1][0], out[k][1])]
    return out


def filters(spans: list[tuple], at: int, frames: int, name: str = "light", fps: float | None = None) -> str:
    """Filter suffix for a local frame counter, including the leading comma.
    ``name`` keeps the labels of two corrections in one graph apart. ``fps``: the rate of a graph whose frame N has the
    time N / fps; then only the frames that are corrected go through the filters, and the rest costs nothing (over
    ``BLOCKS`` separate stretches, the shortest gaps go through them as well)."""
    local = [(max(0, a - at), min(frames, b - at), params) for a, b, params in spans if a - at < frames and b > at]
    if not local:
        return ""
    if fps:
        blocks = _blocks([(a, b) for a, b, _ in local], frames)
        if blocks != [(0, frames)]:
            return _only(local, blocks, frames, name, fps)
    enabled: dict[tuple, list[str]] = {}
    for lo, hi, params in local:
        if lo == 0 and hi == frames:
            enabled = {params: []}
            break
        enabled.setdefault(params, []).append(f"between(n,{lo},{hi - 1})")

    def when(ranges: list[str]) -> str:
        return f":enable='{any_of(ranges)}'" if ranges else ""

    return _filter(name, {params: when(ranges) for params, ranges in enabled.items()})


def _only(local: list[tuple], blocks: list[tuple[int, int]], frames: int, name: str, fps: float) -> str:
    """``filters`` for ``blocks`` of the frames, the others pass beside them."""
    edges = sorted({0, frames, *(x for block in blocks for x in block)})
    parts = list(zip(edges, edges[1:]))
    n = len(parts)
    out = f",split={n}" + "".join(f"[{name}s{k}]" for k in range(n))
    for k, (a, b) in enumerate(parts):
        trim = f"trim=start_frame={a}" + (f":end_frame={b}" if b < frames else "")  # a frame too many is not lost here
        chain = filters(local, a, b - a, f"{name}{k}") if (a, b) in blocks else ""
        out += f";[{name}s{k}]{trim},setpts=PTS-STARTPTS{chain}[{name}p{k}]"
    r = fps_rational(fps)
    out += ";" + "".join(f"[{name}p{k}]" for k in range(n))
    # setpts drops the rate (FFmpeg 7.1), and a graph without one is played out at 25: fps says it again
    return out + f"concat=n={n}:v=1:a=0,settb=1/{r.numerator},setpts=N*{r.denominator},fps={r.numerator}/{r.denominator}"


def source_filter(exposure: str | dict, at: float, frames: int = 1, fps: float = 1) -> str:
    """Camera clips and stills seek in file time, independently of the edit."""
    if isinstance(exposure, str):
        return exposure
    lookup = _lookup(exposure)
    spans = []
    for i in range(frames):
        _append(spans, i, lookup(at + i / fps))
    return filters(spans, 0, frames).lstrip(",")
