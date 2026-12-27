"""Whether a frame may become a thumbnail: one clean picture, and nobody on it with closed eyes (#1073).

One frame alone does not tell a cross-fade from a picture with soft colours, so `picture_fault` holds it against the second
before and the second after it, small and grey:

- **Two pictures at once:** the frame is a mix of an earlier and a later picture: a cross-fade, or a fade from or to black.
- **An effect:** the picture stands before and after, and this frame looks like neither: a glitch or a whipped camera.
- **Blurred:** no part of it is in focus, or the same view is far sharper within half a second.

A cut, a moving camera, another light and a dark scene are no faults. `closed_eyes` reads what the picker measured on a face. A face that
nobody could measure passes: the stage says that on the thumbnail.

Invariants:
- No frame of a fade, a glitch or a focus pull passes. Test: tests/test_thumbs_guard.py::test_blended_faded_glitched_and_blurred_frames_are_refused
- A cut, a moving camera, a zoom, a lamp that is dimmed and a dark scene pass. Test: tests/test_thumbs_guard.py::test_clean_frames_pass
- Real footage passes, but for its cross-fade. Test: tests/test_thumbs_guard.py::test_real_footage_is_clean_but_for_its_cross_fade
"""

from __future__ import annotations

import functools
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from ..util import log

FPS = 25
AROUND = 24  # frames on each side: most of a second, so the middle of a slow fade shows too
WIDTH, HEIGHT = 480, 270
SMALL_W, SMALL_H = 160, 90
REACH = (1, 2, 3, 5, 8, 12, 18, 24)  # how far apart the two pictures of a mix are looked for
MIX_CHANGE = 10.0  # grey levels (rms) between them: less is no other picture, only noise or a cloud
# What a mix leaves unexplained, squared: of the distance to the nearer picture (fades 0.06 and less, clean footage 0.11 and
# more) and of the change between the two (fades 0.017 and less, clean footage 0.029 and more).
MIX_LEFT, MIX_LEFT_OF_CHANGE = 0.09, 0.022
CLOSER = (0.045, 0.011)  # after the pictures were shifted onto the frame, which makes clean ones more like a mix (0.076, 0.019)
# The same for coarse pictures, where moving flames or leaves hardly show, when most of the picture changes: slow fades of
# moving footage 0.45 and 0.030, clean footage 0.61 and 0.046, or 0.32 and 0.074.
COARSE_LEFT, COARSE_LEFT_OF_CHANGE, COARSE_CHANGED = 0.5, 0.035, 0.4
FADED = 0.5  # of the contrast of the other picture: with less it is no other light but a fade from or to one colour
AS_LIT = 0.85  # a frame may be this much darker or brighter than both pictures beside it
MIX_SHARE = (0.1, 0.9)  # of the later picture in the mix
SAME_VIEW, SAME_SHOT, OTHER_VIEW = (
    0.95,
    0.9,
    0.7,
)  # correlation of two coarse pictures; the second: of one shot, two seconds apart
STAND = 6  # frames: a picture that stays this long belongs to a shot, however short
HALF_S = 12  # frames
IN_FOCUS = 30.0  # `_detail` under which nothing is in focus: the sharpest tile of blurred clips 14, of clean ones 760 and more
FEW_TILES = 6  # of 144: a logo
SOFT_EDGE = 3.0  # grey levels from one pixel to the next: an even sky under 1, the edges of a blurred picture 5 and more
PLAIN = 4.0  # grey levels: a plain picture has nothing that could be in focus, and the picker judges how much it shows
SOFTER = 0.35  # of the sharpest look at the same view within half a second
CLOSED_BLINK = 0.35  # eyeBlink of the landmarker, as the portrait search has it
CLOSED_EYES = 0.75  # of the take's open eyes (`pick.EAR_REJECT`)

MIXED = "two pictures at once (a fade)"
EFFECT = "the middle of an effect between two pictures"
BLURRED = "blurred"
EYES_CLOSED = "closed eyes"


def closed_eyes(record: dict | None) -> bool:
    """Whether the eyes in a picked frame's record were measured and are closed."""
    record = record or {}
    blink, opened = (record.get("expression") or {}).get("blink"), record.get("eye_open")
    return (
        bool(record.get("eyes_closed"))
        or (blink is not None and float(blink) > CLOSED_BLINK)
        or (opened is not None and float(opened) < CLOSED_EYES)
    )


def _read(src: Path | str, start: float, frames: int) -> np.ndarray:
    """``frames`` grey pictures from ``start`` on; the first is the one that ``-ss start`` gives the thumbnail."""
    command = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, start):.3f}", "-t", f"{frames / FPS + 0.1:.3f}"]
    command += ["-i", str(src), "-map", "0:v:0", "-an", "-vf", f"fps={FPS},scale={WIDTH}:{HEIGHT}:flags=area,format=gray"]
    raw = subprocess.run([*command, "-frames:v", str(frames), "-f", "rawvideo", "-"], capture_output=True).stdout
    count = len(raw) // (WIDTH * HEIGHT)
    return np.frombuffer(raw[: count * WIDTH * HEIGHT], np.uint8).reshape(count, HEIGHT, WIDTH)


def _moved(image: np.ndarray, onto: np.ndarray) -> tuple[np.ndarray, int, int]:
    """``image`` shifted to where ``onto`` shows it, and how far: a moving camera moves on during a fade."""
    window = cv2.createHanningWindow((SMALL_W, SMALL_H), cv2.CV_32F)
    (dx, dy), _response = cv2.phaseCorrelate(image, onto, window)
    if abs(dx) > SMALL_W / 3 or abs(dy) > SMALL_H / 3:
        return image, 0, 0
    shift = np.array([[1, 0, dx], [0, 1, dy]], np.float32)
    return cv2.warpAffine(image, shift, (SMALL_W, SMALL_H)), int(np.ceil(abs(dx))), int(np.ceil(abs(dy)))


def _only_light(frame: np.ndarray, before: np.ndarray, after: np.ndarray) -> bool:
    """Whether all three show one view and only its light changes: a lamp or a cloud. In a dip to white or black, or under
    another picture that comes and goes, the frame itself is no longer like the two beside it."""
    levels = [(float(f.std()), float(f.mean())) for f in (before, after)]
    if min(levels)[0] < FADED * max(levels)[0]:
        return False
    for now, two in zip((float(frame.std()), float(frame.mean())), zip(*levels, strict=True), strict=True):
        if not AS_LIT * min(two) <= now <= max(two) / AS_LIT:
            return False
    now, one, other = (_view(f) for f in (frame, before, after))
    return float(one @ other) > SAME_SHOT and min(float(now @ one), float(now @ other)) > SAME_VIEW


def _is_mix(x: np.ndarray, a: np.ndarray, b: np.ndarray, limits: tuple[float, float] = (MIX_LEFT, MIX_LEFT_OF_CHANGE)) -> bool:
    change = b - a
    size = float((change**2).mean())
    if size < MIX_CHANGE**2:
        return False
    share = float(((x - a) * change).mean()) / size
    left = float(((x - a - share * change) ** 2).mean())
    nearer = min(float(((x - a) ** 2).mean()), float(((x - b) ** 2).mean()))
    return MIX_SHARE[0] < share < MIX_SHARE[1] and left < min(limits[0] * nearer, limits[1] * size)


def _mixed(frame: np.ndarray, before: np.ndarray, after: np.ndarray) -> bool:
    def small(image: np.ndarray) -> np.ndarray:
        reduced = cv2.resize(image, (SMALL_W, SMALL_H), interpolation=cv2.INTER_AREA).astype(np.float32)
        return cv2.GaussianBlur(reduced, (0, 0), 1.5)

    if not len(before) or not len(after) or _only_light(frame, before[-1], after[-1]):
        return False
    x = small(frame)
    for k in REACH:
        a, b = small(before[min(k, len(before)) - 1]), small(after[min(k, len(after)) - 1])
        if _is_mix(x, a, b):
            return True
        unmoved = a, b
        (a, ax, ay), (b, bx, by) = _moved(a, x), _moved(b, x)
        dx, dy = max(ax, bx), max(ay, by)
        if (dx > 1 or dy > 1) and _is_mix(*(v[dy : SMALL_H - dy, dx : SMALL_W - dx] for v in (x, a, b)), CLOSER):
            return True
        coarse = [cv2.resize(v, (16, 9), interpolation=cv2.INTER_AREA) for v in (x, *unmoved)]
        changed = float((np.abs(coarse[2] - coarse[1]) > MIX_CHANGE).mean())
        if changed >= COARSE_CHANGED and _is_mix(*coarse, (COARSE_LEFT, COARSE_LEFT_OF_CHANGE)):
            return True
    return False


def _view(frame: np.ndarray) -> np.ndarray:
    """The picture so coarse that a hand-held camera does not change it, as a vector of length 1 (0 when it is even)."""
    coarse = cv2.resize(frame, (16, 9), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    coarse -= coarse.mean()
    return coarse / max(1.0, float(np.linalg.norm(coarse)))


def _standing(views: np.ndarray) -> np.ndarray:
    """The ``views`` that show the same picture a quarter of a second further on."""
    return views[:-STAND][np.einsum("ij,ij->i", views[:-STAND], views[STAND:]) > SAME_VIEW]


def _held(alike: np.ndarray) -> int:
    """How many pictures in a row, from the nearest on, show the frame's own view."""
    return int(np.argmin(np.append(alike > SAME_VIEW, False)))


def _detail(frame: np.ndarray) -> np.ndarray:
    """The detail in each of 16 x 9 tiles: the mean squared Laplacian."""
    return cv2.resize(cv2.Laplacian(frame, cv2.CV_32F) ** 2, (16, 9), interpolation=cv2.INTER_AREA)


def sharpness(frame: np.ndarray) -> tuple[float, float]:
    """The detail of the few sharpest tiles and of the sharpest one, relative to the light, which changes the detail of a
    picture without making it soft."""
    tiles = _detail(frame) / max(1.0, float(frame.var()))
    return float(np.percentile(tiles, 97)), float(tiles.max())


def _soft(frame: np.ndarray) -> bool:
    """Whether nothing is in focus. A moon in an even sky is sharp in a few tiles only; a logo at the edge of a blurred picture
    is so too, but there the rest of the picture has soft edges."""
    tiles = _detail(frame)
    most = float(tiles.max())
    if most < IN_FOCUS:
        return float(frame.std()) > PLAIN
    sharp = (tiles >= IN_FOCUS).astype(np.uint8)
    if sharp.sum() > FEW_TILES or sharp[2:7, 3:13].any():  # detail, or a small subject before a soft background
        return False
    beside = cv2.dilate(sharp, np.ones((3, 3), np.uint8))
    rest = cv2.resize(beside, (WIDTH, HEIGHT), interpolation=cv2.INTER_NEAREST) == 0
    even = cv2.GaussianBlur(frame, (0, 0), 2).astype(np.float32)  # without grain
    slope = np.hypot(cv2.Sobel(even, cv2.CV_32F, 1, 0) / 8, cv2.Sobel(even, cv2.CV_32F, 0, 1) / 8)
    return bool(rest.any()) and float(np.percentile(slope[rest], 99)) > SOFT_EDGE


def fault(frame: np.ndarray, before: np.ndarray, after: np.ndarray) -> str | None:
    """What is wrong with ``frame`` beside the pictures ``before`` and ``after`` it, nearest first; None for a clean one."""
    if _mixed(frame, before, after):
        return MIXED
    view = _view(frame)
    sides = [
        np.stack([_view(f) for f in side]) if len(side) else np.zeros((0, view.size), np.float32) for side in (before, after)
    ]
    alike = [side @ view for side in sides]
    around = [_standing(side) for side in sides]
    if sum(_held(side) for side in alike) + 1 < STAND and all(len(side) for side in around):
        if max(float((side @ view).max()) for side in around) < OTHER_VIEW:
            return EFFECT
    if _soft(frame):
        return BLURRED
    some, most = sharpness(frame)
    for side, same in zip((before, after), alike, strict=True):
        for other, close in zip(side[1:HALF_S:2], same[1:HALF_S:2], strict=True):
            if close > SAME_VIEW and not _soft(other):
                there = sharpness(other)
                if some < SOFTER * there[0] and most < SOFTER * there[1]:
                    return BLURRED
    return None


def picture_fault(src: Path | str, t: float) -> str | None:
    """Why the frame at ``t`` seconds of ``src`` makes no thumbnail; None when it is clean, or a still nobody can compare."""
    try:
        now = Path(src).stat()
    except OSError:
        return None  # grabbing it says so
    return _picture_fault(str(src), round(float(t), 3), now.st_mtime_ns, now.st_size)


@functools.lru_cache(maxsize=512)
def _picture_fault(src: str, t: float, _changed: int, _size: int) -> str | None:
    ahead = _read(src, t, AROUND + 1)
    if not len(ahead):
        return None  # past the decodable end
    span = min(t, AROUND / FPS)
    before = _read(src, t - span, round(span * FPS))[::-1] if span * FPS >= 1 else ahead[:0]
    return fault(ahead[0], before, ahead[1:])


def clean_rows(rows: list[dict], src: Path | str, wanted: int, workers: int = 1) -> list[dict]:
    """The picker's ``rows`` that may become a thumbnail, in their order: the first ``wanted`` clean ones; the rest are not
    looked at. A frame that a person chose (``manual``) always stays."""

    def look(row: dict) -> str | None:
        if row.get("manual"):
            return None
        return EYES_CLOSED if closed_eyes(row) else picture_fault(src, float(row["t"]))

    kept: list[dict] = []
    with ThreadPoolExecutor(max(1, workers)) as pool:
        for start in range(0, len(rows), max(1, workers)):
            if len(kept) >= wanted:
                break
            part = rows[start : start + max(1, workers)]
            for row, why in zip(part, pool.map(look, part), strict=True):
                if why:
                    log(f"INFO: thumbnails: the frame at {float(row['t']):.2f} s is not used: {why}")
                else:
                    kept.append(row)
    return kept[:wanted]
