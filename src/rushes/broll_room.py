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

from .caption_colour import GROUND_REACH, opened
from .caption_faces import COVERED, FEATURES, HEAD
from .caption_scrim import CLIP_FPS, LUMA, SCRIM_BUSY, _decode, busy_share, crop
from .captions_place import EPS, FACE_PAD, Box, intersection
from .contract import RushesError
from .util import log

if TYPE_CHECKING:
    from .pipeline import Ctx

LOOK_WIDTH = 320  # clips are looked at this wide, as the captions' other picture measures are
TOP_KEPT = 0.4  # of every picture only this share is kept, from the top: a long clip has thousands
FACE_WIDTH = 640  # and this wide for faces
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


def flat(reg: np.ndarray) -> bool:
    """Whether ``reg`` (RGB) is one colour, but for thin lines."""
    off = np.abs(reg.astype(np.int16) - np.median(reg.reshape(-1, 3), axis=0)).max(axis=2) > GROUND_REACH
    return float(opened(off).mean()) <= FLAT_ODD


class Clips:
    """The rendered clips of the B-roll ``spans``, each read once and only when asked."""

    def __init__(self, ctx: Ctx | None, spans: Sequence[dict]) -> None:
        self.ctx, self.spans = ctx, spans
        self.faces = functools.cache(self._faces)
        self._pictures = functools.cache(self._read)

    def _read(self, k: int) -> dict[int, np.ndarray]:
        s = self.spans[k]
        top = lambda f: f[: math.ceil(TOP_KEPT * len(f))].copy()  # noqa: E731
        n = math.ceil((float(s["out1"]) - float(s["out0"])) * CLIP_FPS) + 1
        try:
            return _decode(Path(str(s["clip"])), CLIP_FPS, LOOK_WIDTH, set(range(n)), "rgb24", top)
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

    def closed(self, k: int, t0: float, t1: float, box: Box) -> str:
        """Why a caption shown from ``t0`` to ``t1`` cannot go to ``box`` at the top of clip ``k``; "" when it can."""
        got, start = self._pictures(k), float(self.spans[k]["out0"])
        if not got:
            return "the clip could not be read"
        a, b = math.floor((t0 - start) * CLIP_FPS), math.ceil((t1 - start) * CLIP_FPS)
        shown = [f for i, f in got.items() if a <= i <= b] or [got[min(got, key=lambda i: abs(i - a))]]
        parts = [crop(f, (box[0], box[1] / TOP_KEPT, box[2], box[3] / TOP_KEPT)) for f in shown]
        if any(busy_share(p @ LUMA) > SCRIM_BUSY for p in parts):
            return "the picture is busy at the top"
        faces = self.faces(k)
        if faces is None:
            return "" if all(map(flat, parts)) else "without a face finder nobody knows whether a face is at the top"
        return "a face is at the top" if any(on_head(box, f) for f in faces) else ""
