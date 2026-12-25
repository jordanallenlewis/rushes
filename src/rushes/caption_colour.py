"""Whether a coloured caption word can be told from the picture under it, and where a data clip leaves room (#998).

A gold word on a yellow bar is a yellow patch with a thin dark line round it: the outline that carries white text does
not carry a word in the colour of its ground. Brightness does not say so (gold on light blue is no brighter, and easy to
read), so the measure is the distance between the two colours in Oklab, where equal steps look equally large.

``close_share`` measures one caption box: the word-sized window with the most pixels in (nearly) the word's own colour.
The highlight visits every word, so the worst window counts. Only ground from which the plain text colour stands out
clearly better counts (``CLEARLY``): on cream, wheat or sand white is not even twice as far away as gold, and a
caption without its highlight would gain little. The captions stage writes a caption with such a window in
the plain text colour, and the qa gate ``caption_legibility`` measures the same thing on what was burned.

``drawn_part`` finds what a data clip draws (bars, areas, coloured curves) on its flat ground, so that captions can keep
clear of it (``broll_text.lift_for_text``). Footage and a map that fills the frame have no flat ground: None.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from .captions_place import Box

CLOSE = 0.11  # Oklab distance: nearer than this a word melts into its ground (gold on yellow 0.03, on orange 0.106)
CLOSE_VIVID = 0.14  # on a vivid ground already nearer than this: every orange of a chart (skin and sand are no such ground)
CLEARLY = 1.8  # the plain colour must lie this many times further away: on sand white does by 1.6, on orange by 2.1
VIVID = 0.13  # Oklab chroma of a vivid ground
CLOSE_SHARE = 0.35  # share of a word's window in that colour from which the word cannot be read
WORD_EMS = 2.0  # a short word's width in font sizes
GROUND_STEP = 16  # colours are sorted into cells this wide (of 256) to find the ground
GROUND_REACH = 10  # and a pixel this near the ground's colour in every channel is ground (coding noise)
GROUND_SHARE = 0.35  # a drawn picture leaves at least this much of the frame to its flat ground
PANEL_SHARE = 0.5  # a row whose two ends have one colour, on this much of it, lies on a panel of that colour
PANEL_SPILL = 0.1  # share of a row just outside a panel that may still have its colour
DRAWN = 0.08  # Oklab distance from the ground from which something is drawn there
COLOURED = 0.05  # a hue this far from the ground's counts also in a thin line (a curve); gray lines are a grid
DRAWN_WIDTH = 640  # clips are read at this width: a curve is still a pixel or two wide


def rgb_of(hexs: str) -> tuple[int, int, int]:
    h = hexs.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def oklab(rgb) -> np.ndarray:  # noqa: ANN001
    """Oklab (lightness 0..1, two hue axes) of colours 0..255, channels last."""
    v = (np.clip(np.asarray(rgb, dtype=np.float64), 0, 255) / 255) ** 2.2
    lms = v @ np.array([[0.41222, 0.2119, 0.0883], [0.53633, 0.6807, 0.28172], [0.05145, 0.1074, 0.62998]])
    return np.cbrt(lms) @ np.array([[0.21045, 1.978, 0.0259], [0.79362, -2.42859, 0.78277], [-0.00407, 0.45059, -0.80868]])


def close_share(
    reg: np.ndarray, colour: str, em: float, opacity: float = 0.0, backdrop: str = "#101010", text: str = "#FFFFFF"
) -> float:
    """The largest share of a word-sized window of ``reg`` (RGB, the picture under a caption box) in nearly ``colour``,
    where the plain ``text`` colour reads clearly better, under a backdrop of ``opacity``. ``em``: the font size in
    pixels of ``reg``."""
    if reg.size == 0:
        return 0.0
    under = reg.astype(np.float64) * (1 - opacity) + np.array(rgb_of(backdrop)) * opacity
    lab = oklab(under)
    limit = np.where(np.linalg.norm(lab[..., 1:], axis=2) >= VIVID, CLOSE_VIVID, CLOSE)
    away, plain = (np.linalg.norm(lab - oklab(rgb_of(c)), axis=2) for c in (colour, text))
    near = (away < limit) & (plain > CLEARLY * away)
    h, w = near.shape
    wh, ww = min(h, max(1, round(em))), min(w, max(1, round(WORD_EMS * em)))
    c = np.pad(near.astype(np.int64).cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)))
    sums = c[wh:, ww:] - c[:-wh, ww:] - c[wh:, :-ww] + c[:-wh, :-ww]
    return round(float(sums.max()) / (wh * ww), 4)


def opened(mask: np.ndarray) -> np.ndarray:
    """``mask`` without lines and specks thinner than three pixels."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    return ndi.binary_opening(mask, structure=np.ones((3, 3), bool))


def _row_grounds(f: np.ndarray, ground: np.ndarray) -> np.ndarray:
    """The ground colour of every row (h, 1, 3): the frame's, or that of a panel that runs from edge to edge there."""
    n = max(1, f.shape[1] // 100)
    left, right = np.median(f[:, :n], axis=1), np.median(f[:, -n:], axis=1)
    flat = (np.abs(f - left[:, None]).max(axis=2) <= GROUND_REACH).mean(axis=1) >= PANEL_SHARE
    panel = flat & (np.abs(left - right).max(axis=1) <= GROUND_REACH)
    # a panel ends in a straight line; an area under a curve goes on in part of the next rows, and is data
    edges = np.flatnonzero(np.diff(np.concatenate([[0], panel.astype(np.int8), [0]])))
    for a, b in zip(edges[::2], edges[1::2]):
        for inside, row in ((a, a - 3), (b - 1, b + 2)):  # past the soft edge of a coded picture
            if (
                0 <= row < len(f)
                and (np.abs(f[row] - left[inside]).max(axis=1) <= GROUND_REACH).mean() > PANEL_SPILL
                and (np.abs(left[inside] - ground).max() > GROUND_REACH)
            ):
                panel[a:b] = False
    return np.where(panel[:, None], left, ground)[:, None]


def drawn_part(frames: Sequence[np.ndarray]) -> np.ndarray | None:
    """Where a clip (its sampled RGB ``frames``, one size) draws something on a flat ground, in any of them; None when
    there is no such ground. A flat panel from edge to edge (a footer, a lower third) is ground too, not drawing: it is
    where captions read best. A grid's thin gray lines and small type are not counted (``rushes.broll_text`` reads type)."""
    if not len(frames):
        return None
    out = None
    for f in frames:
        px = f.reshape(-1, 3)
        cell = (px // GROUND_STEP).astype(np.int64) @ np.array([256, 16, 1])
        ground = np.median(px[cell == np.argmax(np.bincount(cell))], axis=0)
        if (np.abs(px - ground).max(axis=1) <= GROUND_REACH).mean() < GROUND_SHARE:
            return None
        away = oklab(f) - oklab(_row_grounds(f, ground))
        far = np.linalg.norm(away, axis=2) > DRAWN
        drawn = opened(far) | (far & (np.linalg.norm(away[..., 1:], axis=2) > COLOURED))
        out = drawn if out is None else out | drawn
    return out


def covered(mask: np.ndarray, box: Box) -> float:
    """Share of a normalised ``box`` over the drawn part."""
    h, w = mask.shape
    x0, y0 = int(box[0] * w), int(box[1] * h)
    x1, y1 = max(x0 + 1, int(np.ceil((box[0] + box[2]) * w))), max(y0 + 1, int(np.ceil((box[1] + box[3]) * h)))
    return float(mask[y0:y1, x0:x1].mean()) if mask[y0:y1, x0:x1].size else 0.0
