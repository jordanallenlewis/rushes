"""What travels, drawn in the scene's own material and seen from the side, its front to the right: used where a made
picture is not to be had, or where nobody can tell which way it points."""

from __future__ import annotations

import math
import re

import cv2
import numpy as np

from .. import sea
from .cut import Cutout
from .letters import fibres
from .look import Look, rgb

SIZE = 1000  # pixels across; the drawings below are 1000 units wide, y down
FLIES = re.compile(r"^(airplane|paper-plane|bird|butterfly|balloon|parachute|drone|cloud|hurricane|wind$|rocket|bee)")
AIRCRAFT = re.compile(r"^airplane")
Shape = tuple[list[tuple[float, float]], int]  # an outline and which of the look's sheets it is cut from
MAIN, RED, WARM, LIGHT, GLASS, DARK = range(6)


def floats(icon: str) -> bool:
    return icon in sea.SHIPS


def flies(icon: str) -> bool:
    return bool(FLIES.match(icon))


def has_front(icon: str) -> bool:
    """Whether it can point the wrong way."""
    return floats(icon) or icon in sea.ROAD or bool(re.match(r"^(airplane|paper-plane|bird|rocket)", icon))


def _box(x0: float, y0: float, x1: float, y1: float, r: float = 0.0) -> list[tuple[float, float]]:
    if r <= 0:
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    out = []
    for cx, cy, a in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
        out += [(cx + r * math.cos(math.radians(a + b)), cy + r * math.sin(math.radians(a + b))) for b in range(0, 91, 15)]
    return out


def _disc(x: float, y: float, r: float) -> list[tuple[float, float]]:
    return [(x + r * math.cos(a), y + r * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 48, endpoint=False)]


def _wheels(xs: list[float], y: float, r: float) -> list[Shape]:
    return [s for x in xs for s in _wheel(x, y, r)]


def _wheel(x: float, y: float, r: float) -> list[Shape]:
    """With a few holes in it, so that one sees it turn."""
    holes: list[Shape] = [
        (_disc(x + 0.33 * r * math.cos(a), y + 0.33 * r * math.sin(a), 0.115 * r), DARK) for a in np.arange(5) * 0.4 * math.pi
    ]
    return [(_disc(x, y, r), DARK), (_disc(x, y, 0.58 * r), LIGHT), *holes]


def _ship() -> list[Shape]:
    out: list[Shape] = [
        (_box(62, 60, 166, 290), LIGHT),
        (_box(42, 38, 184, 74, 6), DARK),
        (_box(76, 98, 154, 128, 6), GLASS),
        (_box(92, 0, 134, 42), RED),
    ]
    order = (MAIN, RED, WARM, LIGHT, GLASS, RED, MAIN)
    for r in range(3):
        for c in range(7):
            if r < 2 or 0 < c < 6:
                x, y = 200 + c * 92, 206 - r * 60
                out.append((_box(x, y, x + 86, y + 56), order[(3 * c + 2 * r) % 7]))
    out += [(_box(884, 150, 896, 270), DARK), ([(6, 262), (994, 262), (916, 412), (54, 412)], MAIN)]
    return [*out, ([(17, 293), (978, 293), (964, 318), (26, 318)], LIGHT), ([(41, 366), (940, 366), (916, 414), (54, 414)], RED)]


def _sail() -> list[Shape]:
    return [
        (_box(488, 0, 504, 760), DARK), ([(520, 30), (520, 690), (900, 690), (760, 380)], LIGHT), ([(470, 90), (470, 690), (150, 690)], RED),
        ([(60, 750), (960, 750), (850, 900), (190, 900)], MAIN), ([(85, 782), (936, 782), (918, 808), (104, 808)], LIGHT),
    ]  # fmt: skip


def _car() -> list[Shape]:
    body = [
        (16, 176),
        (70, 158),
        (210, 30),
        (250, 14),
        (560, 14),
        (610, 32),
        (740, 150),
        (940, 184),
        (984, 214),
        (988, 300),
        (8, 300),
    ]
    return [
        (body, RED), ([(236, 48), (384, 48), (384, 150), (136, 150)], GLASS), ([(410, 48), (558, 48), (666, 150), (410, 150)], GLASS),
        (_box(930, 200, 982, 232, 6), LIGHT), (_box(12, 196, 46, 236, 6), WARM), (_box(430, 178, 486, 190, 4), DARK), *_wheels([212, 782], 298, 84),
    ]  # fmt: skip


def _truck() -> list[Shape]:
    return [
        (_box(8, 20, 690, 350, 8), LIGHT), (_box(8, 150, 690, 214), RED), (_box(8, 340, 960, 376), DARK),
        ([(712, 90), (880, 90), (930, 220), (988, 240), (988, 372), (712, 372)], MAIN), ([(760, 118), (862, 118), (900, 214), (760, 214)], GLASS),
        (_box(954, 270, 988, 300, 4), LIGHT), *_wheels([130, 270, 850], 378, 62),
    ]  # fmt: skip


def _bus() -> list[Shape]:
    panes: list[Shape] = [(_box(60 + 146 * i, 60, 180 + 146 * i, 160, 8), GLASS) for i in range(5)]
    return [
        (_box(8, 16, 990, 330, 34), WARM), (_box(8, 196, 990, 226), LIGHT), *panes, (_box(800, 60, 966, 180, 8), GLASS),
        (_box(950, 250, 986, 280, 4), LIGHT), *_wheels([210, 790], 330, 68),
    ]  # fmt: skip


def _train() -> list[Shape]:
    nose = [(520, 20), (800, 20), (890, 60), (986, 190), (992, 270), (520, 270)]
    panes: list[Shape] = [(_box(36 + 110 * i, 66, 116 + 110 * i, 140, 8), GLASS) for i in range(4)]
    more: list[Shape] = [(_box(540 + 110 * i, 66, 620 + 110 * i, 140, 8), GLASS) for i in range(2)]
    wheels = [s for x in (90, 200, 380, 600, 720, 860) for s in _wheels([x], 282, 34)]
    return [
        (_box(6, 20, 496, 270, 12), MAIN), (nose, MAIN), (_box(6, 176, 496, 204), LIGHT), ([(520, 176), (974, 176), (988, 204), (520, 204)], LIGHT),
        (_box(494, 60, 524, 262), DARK), *panes, *more, ([(780, 60), (858, 60), (930, 156), (780, 156)], GLASS), *wheels,
    ]  # fmt: skip


def _plane() -> list[Shape]:
    body = [(30, 168), (150, 150), (760, 142), (880, 158), (960, 196), (990, 226), (960, 252), (860, 274), (300, 282), (120, 236)]
    panes: list[Shape] = [(_disc(300 + 58 * i, 190, 13), GLASS) for i in range(9)]
    return [
        ([(40, 172), (6, 20), (76, 16), (206, 156)], RED), ([(350, 176), (430, 120), (520, 120), (560, 160)], WARM), (body, LIGHT),
        ([(110, 234), (300, 282), (860, 274), (930, 262), (700, 300), (330, 306)], RED), *panes, ([(862, 170), (914, 184), (930, 206), (862, 206)], GLASS),
        ([(60, 200), (4, 178), (20, 214), (150, 226)], MAIN), ([(620, 232), (470, 236), (300, 372), (372, 376)], MAIN), (_box(470, 286, 596, 336, 24), WARM),
    ]  # fmt: skip


def _shapes(icon: str) -> list[Shape] | None:
    if icon == "sailboat":
        return _sail()
    if floats(icon):
        return _ship()
    if AIRCRAFT.match(icon):
        return _plane()
    if re.match(r"^(train|tram)", icon):
        return _train()
    if icon == "bus":
        return _bus()
    if re.match(r"^(truck|van$)", icon):
        return _truck()
    return _car() if icon in ("car", "car-profile", "taxi", "jeep") else None


# the same ones from above, their front to the right: on a map they lie on the ground and turn with their way
def _ship_above() -> list[Shape]:
    order = (MAIN, RED, WARM, LIGHT, GLASS, RED, MAIN)
    out: list[Shape] = [
        ([(6, 24), (30, 4), (800, 4), (920, 60), (994, 140), (920, 220), (800, 276), (30, 276), (6, 256)], MAIN),
        ([(24, 36), (40, 20), (792, 20), (902, 72), (966, 140), (902, 208), (792, 260), (40, 260), (24, 244)], LIGHT),
    ]
    for c in range(7):
        for r in range(4):
            if c < 6 or r in (1, 2):
                x, y = 200 + c * 92, 32 + r * 55
                out.append((_box(x, y, x + 86, y + 51), order[(3 * c + 2 * r) % 7]))
    out += [(_box(56, 14, 172, 266, 8), LIGHT), (_box(146, 26, 168, 254, 4), GLASS), (_box(74, 104, 122, 176, 6), RED)]
    return [*out, (_box(86, 118, 110, 162, 4), DARK), (_disc(896, 140, 16), DARK)]


def _sail_above() -> list[Shape]:
    hull = [(10, 60), (120, 14), (560, 8), (820, 70), (994, 160), (820, 250), (560, 312), (120, 306), (10, 260)]
    deck = [(50, 82), (140, 44), (550, 40), (790, 92), (930, 160), (790, 228), (550, 280), (140, 276), (50, 238)]
    return [
        (hull, MAIN), (deck, LIGHT), (_box(120, 112, 300, 208, 20), GLASS), ([(560, 160), (70, 236), (110, 330), (330, 300)], LIGHT),
        ([(970, 160), (520, 176), (610, 300)], RED), (_disc(560, 160, 17), DARK), ([(70, 228), (560, 152), (562, 168), (72, 244)], DARK),
    ]  # fmt: skip


def _road_above(long: float, colour: int, cab: float, cargo: int | None) -> list[Shape]:
    """What drives: a body ``long`` units by 1000, the roof from its tail to ``cab``, and ``cargo`` for a box behind."""
    w = 1000 / long
    out: list[Shape] = [(_box(4, 6, 996, w - 6, min(70.0, 0.2 * w)), colour)]
    if cargo is not None:
        out.append((_box(8, 0, 700, w, 8), cargo))
        out.append((_box(8, 0.38 * w, 700, 0.62 * w), RED))
        return [*out, (_box(900, 0.12 * w, 950, 0.88 * w, 10), GLASS)]
    tail = 0.17 * 1000 if long < 3 else 30
    out += [(_box(cab, 0.12 * w, cab + min(110, 0.24 * w), 0.88 * w, 16), GLASS)]
    if long < 3:
        out += [
            (_box(tail - 46, 0.16 * w, tail + 26, 0.84 * w, 14), GLASS),
            (_box(tail + 40, 0.10 * w, cab - 14, 0.90 * w, 34), LIGHT),
        ]
    else:
        out += [(_box(60 + 220 * i, 0.26 * w, 200 + 220 * i, 0.74 * w, 12), LIGHT) for i in range(4)]
    return [*out, (_box(960, 0.10 * w, 992, 0.26 * w, 6), WARM), (_box(960, 0.74 * w, 992, 0.90 * w, 6), WARM)]


def _plane_above() -> list[Shape]:
    half: list[Shape] = [
        ([(610, 455), (400, 455), (240, 20), (345, 8)], LIGHT), ([(290, 130), (380, 115), (345, 8), (240, 20)], RED), ([(130, 450), (40, 450), (4, 300), (60, 296)], RED), (_box(400, 262, 520, 306, 18), WARM),
    ]  # fmt: skip
    other: list[Shape] = [([(x, 1000 - y) for x, y in p], sheet) for p, sheet in half]
    body = [
        (20, 484),
        (120, 456),
        (780, 446),
        (900, 458),
        (966, 482),
        (994, 500),
        (966, 518),
        (900, 542),
        (780, 554),
        (120, 544),
        (20, 516),
    ]
    nose = [(884, 470), (928, 482), (936, 500), (928, 518), (884, 530)]
    return [*half, *other, (body, LIGHT), (_box(60, 492, 860, 508), RED), (nose, GLASS)]


def _train_above() -> list[Shape]:
    out: list[Shape] = [
        (_box(4, 4, 484, 126, 10), MAIN),
        ([(516, 4), (880, 4), (970, 34), (994, 65), (970, 96), (880, 126), (516, 126)], MAIN),
    ]
    out += [(_box(480, 26, 520, 104), DARK), (_box(20, 52, 470, 78), LIGHT), (_box(530, 52, 850, 78), LIGHT)]
    out += [(_box(60 + 200 * i, 30, 150 + 200 * i, 100, 8), GLASS) for i in range(2)]
    return [*out, (_box(600, 30, 690, 100, 8), GLASS), ([(884, 24), (936, 42), (948, 65), (936, 88), (884, 106)], GLASS)]


def above(icon: str, look: Look) -> Cutout | None:
    """The vehicle from above, its front to the right; None for what has no such picture."""
    if not can_draw(icon):
        return None
    if icon == "sailboat":
        got = _sail_above()
    elif floats(icon):
        got = _ship_above()
    elif AIRCRAFT.match(icon):
        got = _plane_above()
    elif re.match(r"^(train|tram)", icon):
        got = _train_above()
    elif icon == "bus":
        got = _road_above(3.6, WARM, 880.0, None)
    elif re.match(r"^(truck|van$)", icon):
        got = _road_above(3.2, MAIN, 720.0, LIGHT)
    else:
        got = _road_above(2.2, RED, 640.0, None)
    return _paint(got, look)[0]


def card(picture: Cutout, look: Look) -> Cutout:
    """Something without a front that can be told, or with no picture from above: on a round card."""
    got = _paint([(_disc(500, 500, 494), LIGHT), (_disc(500, 500, 452), GLASS), (_disc(500, 500, 440), LIGHT)], look)[
        0
    ].rgba.copy()
    h, w = got.shape[:2]
    a, b = picture.rgba.shape[:2]
    s = 0.62 * w / math.hypot(a, b) * 1.18
    src = cv2.resize(picture.rgba, None, fx=s, fy=s, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    y, x = (h - src.shape[0]) // 2, (w - src.shape[1]) // 2
    part = got[y : y + src.shape[0], x : x + src.shape[1]]
    part[:] = part * (1 - src[..., 3:]) + src
    return Cutout(got)


def can_draw(icon: str) -> bool:
    return _shapes(icon) is not None


def column(look: Look, w: float, h: float, sheet: int, k: float, money: float = 0.0) -> Cutout:
    """A column of a chart, ``w`` by ``h`` units at ``k`` pixels each: a stack of paper with its side in the shade; when it
    stands for ``money``, bundles of notes so many units high, each with its band."""
    wide, high = max(8, round(w * k)), max(4, round(h * k))
    side, one = min(0.12 * w, 24.0) * k, (money or 27.0) * k
    rng = np.random.default_rng(80 + sheet)
    grain = fibres(high, wide, rng, max(0.6, 0.5 * k))
    yy, xx = np.mgrid[0:high, 0:wide].astype(np.float32)
    turned = np.clip(xx - (wide - side) + 0.5, 0, 1)
    up = (high - yy) / one  # sheets from the ground
    light = 1 + 0.055 * grain + 0.035 * np.sin(np.floor(up) * 2.4)  # no two sheets are quite the same
    seam = np.clip(1 - np.abs(up - np.round(up)) * one / max(1.0, 0.9 * k), 0, 1) * (np.round(up) > 0)
    light = light * (1 - 0.26 * seam) * (1 - 0.30 * turned)
    light = light + 0.22 * np.clip(1 - yy / (2.6 * k), 0, 1) + 0.12 * np.clip(1 - xx / (2.0 * k), 0, 1)
    base = np.broadcast_to(rgb(look.sheets[sheet]), (high, wide, 3)).copy()
    if money:
        front, row = wide - side, np.maximum(0, np.ceil(up) - 1)
        each = front / max(1, round(front / (6.0 * one)))
        at = xx / each
        part = at - np.floor(at) + 0.030 * np.sin(np.floor(at) * 2.1 + row * 2.9)  # laid by hand
        notes = 0.72 * rgb(look.sheets[sheet]) + 0.28 * rgb(look.sheets[3])
        shade = 1 + 0.10 * np.sin(np.floor(at) * 2.1 + row * 1.3)  # no two bundles are quite the same
        base = notes * shade[..., None]
        many = max(3, round(one / (4.5 * k)))
        lines = (up - np.floor(up)) * many  # the single notes of a bundle
        light = light * (1 - 0.16 * np.clip(1 - np.abs(lines - np.round(lines)) * one / many / max(1.0, 0.7 * k), 0, 1))
        end = np.minimum(np.abs(at - np.round(at)), 1.0) * each
        light = light * (1 - 0.38 * np.clip(1 - end / max(1.0, 1.6 * k), 0, 1))
        band = np.clip(0.10 * each - np.abs(part - 0.5) * each + 0.5, 0, 1)[..., None]
        light = light * (1 - 0.30 * np.clip(1 - (up - np.floor(up)) * one / max(1.0, 2.2 * k), 0, 1))  # one lies on the other
        base = base * (1 - band) + 0.97 * rgb(look.sheets[3]) * band
    colour = base * light[..., None]
    if look.pen:
        line = np.sin(2 * math.pi * (xx + 0.6 * yy) / (7.5 * k) + 0.5 * grain)
        dark = 0.25 + 0.45 * xx / wide + 0.5 * turned
        colour = colour * (1 - np.clip((line - 1 + 1.4 * dark) * 1.4 * max(1.0, k), 0, 1) * 0.42)[..., None]
        edge = np.minimum(np.minimum(xx, wide - 1 - xx), np.minimum(yy, high - 1 - yy))
        e = np.clip(2.2 * k - edge, 0, 1)[..., None] * 0.9
        colour = colour * (1 - e) + rgb(look.line) * e
    return Cutout(np.concatenate([np.clip(colour, 0, 1), np.ones((high, wide, 1))], -1).astype(np.float32))


def rolls(icon: str) -> bool:
    """Whether it can be drawn with wheels that turn."""
    return can_draw(icon) and icon in sea.ROAD


def long(icon: str) -> float:
    """How long it is against the others, less apart than in life."""
    metres = 11.0 if re.match(r"^(bus|train|tram)", icon) else 8.0 if icon == "truck" else 5.0 if icon == "van" else 4.4
    return math.sqrt(metres / 11.0)


def apart(icon: str, look: Look) -> tuple[Cutout, Cutout, list[tuple[float, float, float]]]:
    """Its body, one wheel, and where the wheels are: from its left, from its foot, and how large, in its heights."""
    shapes = _shapes(icon) or []
    n = len(_wheel(0, 0, 1))
    first = next(
        i
        for i, (p, sheet) in enumerate(shapes)
        if sheet == DARK and len(p) == 48 and i + n <= len(shapes) and len(shapes[i + 1][0]) == 48
    )
    body, wheels = shapes[:first], shapes[first:]
    whole, at = _paint(shapes, look)
    without, _ = _paint(body, look, at)
    one, _ = _paint(_wheel(500.0, 500.0, 200.0), look)
    h, places = whole.shape[1], []
    for p, _ in wheels[::n]:
        (x0, y0), (x1, y1) = np.min(p, 0), np.max(p, 0)
        places.append((((x0 + x1) / 2 + PAD - at[0]) / h, 1 - ((y0 + y1) / 2 + PAD - at[1]) / h, (y1 - y0 + 6) / h))
    return without, one, places


def draw(icon: str, look: Look) -> Cutout:
    """The vehicle as a cut-out; only for what `can_draw`."""
    return _paint(_shapes(icon) or [], look)[0]


PAD = 24


def _paint(
    shapes: list[Shape], look: Look, frame: tuple[int, int, int, int] | None = None
) -> tuple[Cutout, tuple[int, int, int, int]]:
    """The sheets one over the other, cut to what they cover or to ``frame``; and that frame: left, top, right, bottom."""
    pts = np.vstack([np.array(p) for p, _ in shapes])
    pad, w, h = PAD, SIZE + 48, math.ceil(pts[:, 1].max()) + 48
    if frame is not None:
        h = max(h, frame[3])
    colour, alpha = np.zeros((h, w, 3), np.float32), np.zeros((h, w), np.float32)
    for i, (p, sheet) in enumerate(shapes):
        m = np.zeros((h, w), np.uint8)
        cv2.fillPoly(m, [np.int32((np.array(p) + pad) * 16)], 255, cv2.LINE_AA, 4)
        a = m.astype(np.float32) / 255
        rng = np.random.default_rng(60 + i)
        grain = fibres(h, w, rng, 0.8)
        own = rgb(look.sheets[sheet])[None, None] * (1 + 0.05 * grain[..., None])
        if look.pen:
            colour, own = _pen(look, colour, own, a, grain)
        else:
            drop = (
                cv2.GaussianBlur(cv2.copyMakeBorder(a, 6, 0, 5, 0, cv2.BORDER_CONSTANT)[:h, :w], (0, 0), 6.0)
                * 0.40
                * (1 - a)
                * alpha
            )
            colour = colour * (1 - drop[..., None]) + rgb(look.shadow) * drop[..., None]
            soft = cv2.GaussianBlur(a, (0, 0), 1.6)
            lit = np.clip((cv2.Sobel(soft, cv2.CV_32F, 1, 0) + 1.5 * cv2.Sobel(soft, cv2.CV_32F, 0, 1)) * 0.8, -0.35, 0.5)
            own = own + 0.30 * lit[..., None]
        colour = colour * (1 - a[..., None]) + own * a[..., None]
        alpha = np.maximum(alpha, a)
    ys, xs = np.nonzero(alpha > 0.01)
    x0, y0, x1, y1 = frame or (int(xs.min()) - 3, int(ys.min()) - 3, int(xs.max()) + 4, int(ys.max()) + 4)
    rgba = np.concatenate([np.clip(colour, 0, 1) * alpha[..., None], alpha[..., None]], -1)[y0:y1, x0:x1]
    return Cutout(rgba.astype(np.float32)), (x0, y0, x1, y1)


def _pen(look: Look, under: np.ndarray, own: np.ndarray, a: np.ndarray, grain: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """One sheet as a pen draws it: a contour, and hatching that closes towards its foot and its left."""
    h, w = a.shape
    ys, xs = np.nonzero(a > 0.5)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    v, u = (yy - ys.min()) / max(1, np.ptp(ys)), (xx - xs.min()) / max(1, np.ptp(xs))
    own = own * (1.10 - 0.22 * v)[..., None]
    dark = np.clip(1.25 * v - 0.35 + 0.35 * (0.4 - u), 0, 0.95)
    for turn, more in ((0.6, 0.0), (-0.8, 0.45)):  # the second set only where it is darkest
        line = np.sin(2 * math.pi * (xx + turn * yy) / 9.0 + 0.5 * grain)
        own = own * (1 - np.clip((line - 1 + 1.5 * np.clip(dark - more, 0, 1)) * 2.2, 0, 1) * 0.55)[..., None]
    inner = cv2.erode(a, np.ones((3, 3), np.uint8), iterations=2)
    edge = np.clip(a - inner, 0, 1)[..., None] * 0.92
    return under, own * (1 - edge) + rgb(look.line) * edge
