"""What a B-roll clip shows where a caption would go: a busy picture, or somebody's face (#433).

Captions that find no room low in a clip go to its top (``rushes.broll_text``). The text reader says where the clip has
text it can read; this looks for the rest. `Clips.closed` gives the reason why a caption cannot go to a place at the
top, or "": the picture there is busy (a headline in letters nobody could read, a crowd), a face is there, or nothing
here can tell whether one is. One flat colour holds no face, so a chart needs no face finder. `Clips.faces` are the
faces of the whole clip: captions raised just above a clip's own text keep off them too.

Boxes are normalised ``(x, y, w, h)`` of the frame; times are output seconds.
"""

from __future__ import annotations

import functools
import json
import math
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from .caption_colour import GROUND_REACH, GROUND_SHARE, GROUND_STEP, opened
from .caption_faces import COVERED, FEATURES, HEAD
from .caption_scrim import CLIP_FPS, LUMA, SCRIM_BUSY, _decode, busy_share, crop
from .captions_place import EPS, FACE_PAD, Box, intersection
from .contract import RushesError
from .util import log

if TYPE_CHECKING:
    from .pipeline import Ctx

LOOK_WIDTH = 320  # clips are looked at this wide, as the captions' other picture measures are
TOP_KEPT = 0.4  # of every picture this share is kept in colour, from the top
MOST_LOOKS = 1200  # a clip over five minutes is looked at less often than ``CLIP_FPS``, to hold it in memory
LOW_FROM = 0.3  # and from here down it is kept in gray: a long clip has thousands of pictures
INSET = 0.006  # a raised place is looked at this much smaller (share of the height): the text it clears is soft-edged
FACE_WIDTH = 640  # and this wide for faces
ON_PLAIN = (
    0.02  # on a ground of one colour this share of strong edges is a letter or a sign: a single huge one is no "busy" picture
)
LINE_FILLED = 0.8  # share of a row or column of a place that a straight line across it fills
LINE_ROWS = 2  # and how many pixels wide it is at most
FLAT_ODD = 0.002  # at most this share of a flat place has another colour (lines thinner than three pixels aside)


def on_features(box: Box, face: Box) -> bool:
    """Whether a caption ``box`` lies over a ``face``, as the check ``captions_clear_of_faces`` counts it: from the
    forehead to the mouth, right under the mouth is normal."""
    features = (face[0], face[1], face[2], FEATURES * face[3])
    return intersection(box, features) >= COVERED * max(min(box[2] * box[3], features[2] * features[3]), EPS)


def on_head(box: Box, face: Box) -> bool:
    """Whether a caption ``box`` touches the whole head of a ``face`` or the room around it."""
    x, y, w, h = face
    above = max(FACE_PAD, HEAD * h)
    return intersection(box, (x - FACE_PAD, y - above, w + 2 * FACE_PAD, h + above + FACE_PAD)) > EPS


def drawn_on_plain(reg: np.ndarray, busy: float) -> bool:
    """Whether ``reg`` (RGB) has a ground of one colour and something is drawn on it: ``busy`` is its share of strong edges.
    Thin straight lines right across it (a divider, a progress bar, a grid) do not count; thin letters do."""
    near = near_ground(reg)
    if busy <= ON_PLAIN or float(near.mean()) < GROUND_SHARE:
        return False
    off = ~near
    return float((off & ~_lines(off) & ~_lines(off.T).T).mean()) > ON_PLAIN


def _lines(off: np.ndarray) -> np.ndarray:
    """The rows of the mask ``off`` that are a thin line: filled for the most part, at most ``LINE_ROWS`` side by side."""
    full = off.mean(axis=1) >= LINE_FILLED
    edges = np.flatnonzero(np.diff(np.concatenate([[0], full.astype(np.int8), [0]])))
    for a, b in zip(edges[::2], edges[1::2]):
        if b - a > LINE_ROWS:
            full[a:b] = False
    return np.broadcast_to(full[:, None], off.shape)


def near_ground(reg: np.ndarray) -> np.ndarray:
    """The pixels of ``reg`` in its most usual colour."""
    px = reg.reshape(-1, 3)
    cell = (px // GROUND_STEP).astype(np.int64) @ np.array([256, 16, 1])
    ground = np.median(px[cell == np.argmax(np.bincount(cell))], axis=0)
    return np.abs(reg - ground).max(axis=2) <= GROUND_REACH


def flat(reg: np.ndarray) -> bool:
    """Whether ``reg`` (RGB) is one colour, but for thin lines."""
    return float(opened(~near_ground(reg)).mean()) <= FLAT_ODD


class Clips:
    """The rendered clips of the B-roll ``spans``, each read once and only when asked."""

    def __init__(self, ctx: Ctx | None, spans: Sequence[dict]) -> None:
        self.ctx, self.spans = ctx, spans
        self.faces = functools.cache(self._faces)
        self._pictures = functools.cache(self._read)

    def _read(self, k: int) -> dict[int, tuple[np.ndarray, np.ndarray]]:
        """The pictures of clip ``k``, each as its upper part in colour and its lower part in gray."""

        def both(f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            low = f[round(LOW_FROM * len(f)) :] @ LUMA
            return f[: math.ceil(TOP_KEPT * len(f))].copy(), low.astype(np.uint8)

        s = self.spans[k]
        n = math.ceil((float(s["out1"]) - float(s["out0"])) * CLIP_FPS) + 1
        try:
            return _decode(Path(str(s["clip"])), CLIP_FPS, LOOK_WIDTH, set(range(0, n, math.ceil(n / MOST_LOOKS))), "rgb24", both)
        except (RushesError, OSError, ValueError, subprocess.SubprocessError) as e:
            log(f"captions: {Path(str(s['clip'])).name} could not be read ({e})")
            return {}

    def _faces(self, k: int) -> list[Box] | None:
        """Every face in any frame looked at (``CLIP_FPS``), or None when no face finder can run here."""
        from .engines.face import FaceReq  # noqa: PLC0415

        clip = Path(str(self.spans[k]["clip"]))
        if self.ctx is None:
            return None
        try:
            found = self.ctx.engines.select("face").run(FaceReq(rush=clip, fps=CLIP_FPS, width=FACE_WIDTH), self.ctx)
            rows = [json.loads(x) for x in Path(found.path).read_text("utf-8").splitlines() if x.strip()]
        except Exception as e:  # noqa: BLE001 - an optional engine: without it the captions stay low
            log(f"captions: {clip.name} was not searched for faces ({e})")
            return None
        return [(float(x), float(y), float(w), float(h)) for r in rows for x, y, w, h, *_ in r.get("boxes") or []]

    def _shown(self, k: int, t0: float, t1: float) -> list[tuple[np.ndarray, np.ndarray]]:
        """The pictures of clip ``k`` from ``t0`` to ``t1``: at least the nearest one."""
        got, start = self._pictures(k), float(self.spans[k]["out0"])
        a, b = math.floor((t0 - start) * CLIP_FPS), math.ceil((t1 - start) * CLIP_FPS)
        return [f for i, f in got.items() if a <= i <= b] or ([got[min(got, key=lambda i: abs(i - a))]] if got else [])

    def drawn_on(self, k: int, t0: float, t1: float, box: Box) -> bool:
        """Whether clip ``k`` shows something at ``box``, in its lower part, on a ground of one colour: large letters or a
        figure that nobody could read, or that came and went between two readings."""
        if box[1] < LOW_FROM:
            return False
        share = 1 - LOW_FROM
        part = (box[0], (box[1] - LOW_FROM + INSET) / share, box[2], max(0.0, box[3] - 2 * INSET) / share)
        regs = [crop(low, part) for _, low in self._shown(k, t0, t1)]
        return any(drawn_on_plain(np.repeat(g[..., None], 3, axis=2), busy_share(g)) for g in regs)

    def closed(self, k: int, t0: float, t1: float, box: Box) -> str:
        """Why a caption shown from ``t0`` to ``t1`` cannot go to ``box`` at the top of clip ``k``; "" when it can."""
        shown = self._shown(k, t0, t1)
        if not shown:
            return "the clip could not be read"
        parts = [crop(f, (box[0], box[1] / TOP_KEPT, box[2], box[3] / TOP_KEPT)) for f, _ in shown]
        if any((busy := busy_share(p @ LUMA)) > SCRIM_BUSY or drawn_on_plain(p, busy) for p in parts):
            return "the picture is busy at the top"
        faces = self.faces(k)
        if faces is None:
            return "" if all(map(flat, parts)) else "without a face finder nobody knows whether a face is at the top"
        return "a face is at the top" if any(on_head(box, f) for f in faces) else ""
