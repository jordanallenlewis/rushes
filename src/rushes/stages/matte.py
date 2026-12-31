"""matte: a soft subject alpha for picture ranges that consume one (DESIGN 10.6, ADR 0009).

Runs the ``matte`` port (``matte.engine``; ``birefnet`` by default, ``mediapipe`` for speed) on the camera rush (the
take's ``cam`` file when it has one, else ``main``), one planned EDL-piece range at a time, **at the output rate**:
each request is the range's frames on the rush conformed to ``out_fps`` from its start
(`rushes.range_cache.piece_range(piece, out_fps, out_fps, offset)`, after the rush's sync offset), the grid render cuts
on, so alpha frame ``i`` is the picture of output
frame ``range.f0 + i`` for any rush rate or VFR source. The planned ranges are the whole pieces bokeh consumes and the
visible cut-out camoverlay spans outside full-face layout beats, with transition margin. Rush positions do not move
when an earlier piece changes, so the range cache serves every untouched range. Writes ``work/matte/<range>.mkv``
(FFV1 gray16le, exactly the range's frames at ``out_fps``, the rush's size) and ``work/matte.json``.

Skipped with a recorded reason, never matted as an empty subject:

- planned ranges outside the rush's coverage: starting before the rush does (a camera started late) or ending beyond
  the delay-aware last-frame hold (the positive picture delay in frames plus ``TAIL_CLONE``);
- ranges where the analyze face track has no face at any sample (screen-only pictures, a camera pointed away). Without
  a face track (analyze skipped or no face engine) every covered planned range is matted.

Off by default (``matte.enabled = false``): then only an empty record is written.

``matte.refine`` (`resolve_refine`), experimental and ``off`` by default (on the benchmark clip it narrows the band
but leaves visible seams and carved holes; docs/stages/matte.md): ``auto`` refines the alpha of a coarse engine
(``COARSE_MATTES``: ``matte/mediapipe``) with `rushes.picture.refine.refine` (``colour``: the soft band re-estimated from the frame's
local subject and background colours) before it is stored and measured, and leaves every other engine's alpha alone
(``off``). The engine's range cache never sees the setting (its alpha is refined after), a refined piece is cached in
the range cache in its own right (``matte-refine``), and the stage key holds the resolved value, dropped when it is
``off``, so a BiRefNet run keys exactly as it did before the setting existed.

Two measurements per piece feed the qa gates (`matte_gates`): ``stability``, the mean share of pixels whose alpha
crosses 0.5 between consecutive frames, counted only over **static** pairs (no scene cut between the two frames and
the analyze activity of the rush second holding the frame at most ``STATIC_ACTIVITY``; with no analyze record every
frame counts as static), and ``area``, the mean share of the frame with alpha >= 0.5 over frames whose nearest face
track sample has a face (every frame without a face track).

For cut-out overlays, ``camoverlay.keep_foreground = "auto"`` samples scoped alphas and matching camera pixels across
the take, caches one stationary attached-foreground mask per rush, unions it into those alphas and clamps its marked
pixels over time. This keeps desk microphones and arms opaque without widening the matte stage's scoped ranges.

A held stretch of the edit (``rushes.holds``: another shot under kept speech) takes the cut-out of the still the picture
shows there. The range the engine is asked for leaves the other shot at a piece's start or end out; a real engine still
reads it as the half second of lead it throws away.

Invariants:
- A frame that shows a held picture has that picture's cut-out. Test: tests/test_held_frames.py::test_a_piece_that_starts_inside_a_card_gets_the_persons_cut_out_and_blur
- Publish overlapping remote piece checks in EDL order. Test: tests/test_matte.py::test_remote_checks_overlap_in_order
- A remote piece holds frame memory only while it is prepared or finished here. Test: tests/test_matte.py::test_a_piece_at_the_worker_lends_its_memory_to_the_next_one
- The earliest waiting piece takes newly freed memory first. Test: tests/test_matte.py::test_freed_memory_goes_to_the_earliest_waiter_even_when_empty
- Skip faceless pieces without writing a matte file. Test: tests/test_matte.py::test_matte_skips_pieces_without_face
- Record no engine when no planned range consumes alpha. Test: tests/test_matte.py::test_matte_with_no_alpha_consumer_selects_no_engine
"""

from __future__ import annotations

import contextlib
import copy
import functools
import hashlib
import importlib.util
import json
import math
import os
import shutil
import threading
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .. import holds
from .. import join_style as J
from ..artifacts import read_artifact, write_artifact
from ..cache import hashes_memo, read_text_shared, rush_hash
from ..engines import BoundEngine, EngineError
from ..engines.lanes import ARRIVED, Outlook
from ..engines.matte import (
    FINISH_PLACE,
    HOLDS_FRAMES,
    INFERENCE_HOOKS,
    MIN_FRAMES,
    TAIL_CLONE,
    MatteReq,
    decode_range,
    frame_budget,
    matte_budget,
    read_alpha,
    release_models,
    write_alpha,
)
from ..engines.ports import FALLBACK_KINDS, ProviderCreationError, device_label
from ..engines.processors import Processors
from ..engines.remote import RemoteEngine, WorkerDisconnected
from ..media import fps_rational, probe, video_stream
from ..picture import dropout
from ..pipeline import Ctx, StageFailed, stage
from ..pipeline import cancelled as run_cancelled
from ..profiles import COARSE_MATTES
from ..range_cache import DEFAULT_MAX_GB, RangeCache, default_root, run_range
from ..timeline import Piece, load_pieces, output_fps, video_tail_clone_frames
from ..util import link_into_place, log, put_in_place, remove_stale_temps

DIR = "matte"
# Mean luma difference per second (analyze activity, 0..1) above which the camera counts as moving. A seated talking
# head measures about 0.005-0.03 on the benchmark clip; a pan or a handheld camera far more.
STATIC_ACTIVITY = 0.04
AUTO_LOW_ACTIVITY = 0.012  # analyze mean-luma motion per second: at or below this is very low motion
AUTO_HIGH_ACTIVITY = 0.08  # at or above this is high motion
AUTO_LOW_FACE_SPEED = 0.015  # normalized frame diagonals per second
AUTO_HIGH_FACE_SPEED = 0.08
FACE_STEP_S = 0.2  # between two samples of the analyze face track
CHECK_EVERY = 5  # the refinement's blockiness is measured on every 5th frame (its area loss on every frame)
REFINE_ALGO = "matte-refine/2"  # bump when picture.refine changes its pixels (range cache key of refined pieces)
FOREGROUND_ALGO = "matte-static-foreground/4"  # /4: recover thick objects merged into the body
FOREGROUND_SAMPLES = 12
FOREGROUND_WIDTH = 640
PIPELINE_AHEAD = 2  # the piece being posted plus at most two upload/infer pieces
PIECE_MEMORY = 8  # a piece in flight takes about this many times its queued frames (`_pipeline_budget`)
PIPELINE_FRAMES = 16  # useful queue depth per concurrent piece; each task's internal plan is capped to its share


def _pipeline_bytes(frames: int, width: int, height: int, overlap: int = 0) -> int:
    """Conservative bytes represented by a queued piece: its RGB frames, including range-cache overlap."""
    queued = max(MIN_FRAMES, min(PIPELINE_FRAMES, frames + 2 * overlap))
    return queued * max(1, width) * max(1, height) * 3


def _pipeline_budget(pieces: int, width: int, height: int) -> int:
    """Bytes of queued frames the pieces of a remote matte may hold together: room for ``pieces`` of this frame size
    while the memory they really take is at most half of what is free, never less than one piece's own budget
    (`matte_budget`). A piece takes about `PIECE_MEMORY` times its queued frames: 2.8 GB at 4K, measured with three at
    once, most of it in the decoders, the encoder and the tiles.

    The fixed budget of one matte was also the budget of all of them: a 4K piece alone took 379 of its 384 MiB, so no
    second piece ever started and the remote GPU waited while each piece was finished here (#315). A budget set by
    hand (``RUSHES_MATTE_BUDGET_MB``) stays the limit for all pieces together."""
    base = matte_budget()
    if os.environ.get("RUSHES_MATTE_BUDGET_MB"):
        return base
    from .. import hardware  # noqa: PLC0415

    wanted = pieces * _pipeline_bytes(PIPELINE_FRAMES, width, height)
    return max(base, min(wanted, hardware.mem_headroom_bytes() // (2 * PIECE_MEMORY)))


class _Room:
    """The frame memory a remote matte's pieces share here. A piece holds its bytes while it is prepared and while it is
    finished (`rushes.engines.matte.HOLDS_FRAMES`), not while it is at the worker, so the next piece is prepared, and the
    worker's GPU fed, although only one piece fits in memory at a time (a small or busy computer). The earliest piece goes
    first: the stage waits for it. A piece larger than the whole budget still runs, alone.

    ``there``: the processors of paired computers (`Processors`). A piece is finished here when no other is being finished
    here; else by a free processor there, else here once its memory is free."""

    def __init__(self, budget: Callable[[], int], stopped: Callable[[], bool], there: Processors | None = None):
        self.budget, self.stopped, self.there = budget, stopped, there
        self.used = self.finishing = 0
        self.waiting: list[int] = []
        self.finished = {"here": 0, "worker": 0}
        self.changed = threading.Condition()

    def _fits(self, order: int, weight: int) -> bool:
        return min(self.waiting) == order and (not self.used or self.used + weight <= self.budget())

    def _check_stopped(self) -> None:
        if self.stopped():
            raise KeyboardInterrupt("matte run cancelled while a piece waited for memory")

    def _give(self, weight: int) -> None:
        with self.changed:
            self.used -= weight
            self.changed.notify_all()

    @contextlib.contextmanager
    def held(self, order: int, weight: int) -> Iterator[None]:
        with self.changed:
            self.waiting.append(order)
            try:
                self._check_stopped()
                while not self._fits(order, weight):
                    self.changed.wait(0.2)
                    self._check_stopped()
                self.used += weight
            finally:
                self.waiting.remove(order)
                self.changed.notify_all()
        try:
            yield
        finally:
            self._give(weight)

    @contextlib.contextmanager
    def place(self, order: int, weight: int, frames: int | None = None) -> Iterator[Callable | None]:
        """Where the piece is finished: None (here, its memory held) or a paired computer's processor. ``frames``: its
        length, so a slower computer only takes what it finishes in time."""
        client = None
        size = () if frames is None else (frames,)
        with self.changed:
            self.waiting.append(order)
            try:
                while True:
                    self._check_stopped()
                    if self.finishing and self.there is not None and (client := self.there.take(*size)) is not None:
                        break
                    if self._fits(order, weight):
                        self.used += weight
                        self.finishing += 1
                        break
                    self.changed.wait(0.2)
            finally:
                self.waiting.remove(order)
                self.changed.notify_all()
        if client is None:
            timed = self.there.here(frames) if self.there is not None and frames is not None else None
            made_here = False
            try:
                yield None
                made_here = True
                self.finished["here"] += 1
            finally:
                if timed is not None and self.there is not None:
                    self.there.here_done(timed, done=made_here)
                with self.changed:
                    self.finishing -= 1
                self._give(weight)
            return
        assert self.there is not None
        there = self.there

        ok = False

        def finish(*args: Any) -> Any:
            nonlocal ok
            made = there.finish(client, *args)
            ok = made is not None
            if made is not None:
                self.finished["worker"] += 1
            return made

        try:
            yield finish
        finally:
            there.give(client, done=True) if ok and frames is not None else there.give(client)
            with self.changed:
                self.changed.notify_all()


def _inputs(ctx: Ctx) -> list[Path]:
    paths = [ctx.w(f"{n}.json") for n in ("ingest", "edl", "analysis", "broll", "layout", "moves")]
    if _large_type(ctx.p):  # which sentences: only then is the matte keyed on the words
        paths += [p for n in ("words", "sentences", "trims", "salience") if (p := ctx.w(f"{n}.json")).exists()]
    try:
        ing = json.loads(read_text_shared(ctx.w("ingest.json")))
    except (OSError, ValueError):
        return paths
    return paths + [Path(ing[role]) for role in ("main", "cam") if ing.get(role) and Path(ing[role]).is_file()]


def _role(ing: dict) -> str:
    return "cam" if ing.get("cam") else "main"


# ------------------------------------------------------------------------------------------------- measurements
def _resize_alpha(alpha: np.ndarray, width: int = FOREGROUND_WIDTH) -> np.ndarray:
    """A bounded working copy for the take-wide static-mask solve."""
    if alpha.shape[1] <= width:
        return np.asarray(alpha, np.float32)
    from PIL import Image  # noqa: PLC0415

    height = max(1, round(alpha.shape[0] * width / alpha.shape[1]))
    return np.asarray(Image.fromarray(np.asarray(alpha, np.float32), "F").resize((width, height), Image.Resampling.BILINEAR))


def static_foreground_mask(samples: list[np.ndarray], frames: list[np.ndarray] | None = None) -> np.ndarray:
    """A fixed mask for consistently segmented foreground attached to the presenter.

    Thin arms protrude beyond the body band. A thick object can merge with the sleeve, so look for a
    substantial dropout along an otherwise stationary outline even inside the body band.
    ``frames`` (the camera pixels) must show the object unchanged in the dropout; without them only arms are found.
    """
    if not samples:
        return np.zeros((1, 1), np.float32)
    from scipy.ndimage import binary_dilation, binary_opening, binary_propagation, distance_transform_edt, gaussian_filter, label  # noqa: PLC0415

    stack = np.stack([np.asarray(a, np.float32) for a in samples])
    h, w = stack.shape[1:]
    recurring = np.mean(stack >= 0.15, axis=0) >= 0.60
    confidence = np.quantile(stack, 0.75, axis=0)
    candidate = recurring & (confidence >= 0.55)
    unchanged = None
    if frames and len(frames) == len(samples):
        rgb = np.stack([np.asarray(f, np.float32) / 255.0 for f in frames])
        median = np.median(rgb, axis=0)
        variation = np.quantile(np.max(np.abs(rgb - median), axis=-1), 0.8, axis=0)
        candidate &= variation <= 0.08
        unchanged = np.max(np.abs(rgb - median), axis=-1) <= 0.08

    # Opening each sample removes a thin prop before finding the presenter's thick body. The low recurrence threshold
    # makes the exclusion envelope follow a small sway instead of mistaking its ordinary edge band for an object.
    opened = []
    for alpha in stack:
        body = binary_opening(alpha >= 0.5, iterations=max(1, round(w / 100)))
        opened.append(_largest_component(body))
    body = np.mean(opened, axis=0) >= 0.25
    edge = max(2, round(w / 160))
    body_band = binary_dilation(body, iterations=edge)
    outside = binary_opening(candidate & ~body_band, structure=np.ones((3, 3), bool))
    labels, count = label(outside)
    attached = binary_dilation(body_band, iterations=max(2, edge))
    accepted = np.zeros_like(outside)
    for component in range(1, count + 1):
        region = labels == component
        ys, xs = np.where(region)
        if not len(xs):
            continue
        coords = np.column_stack((xs, ys)).astype(np.float64)
        covariance = np.cov(coords, rowvar=False) if len(coords) > 1 else np.zeros((2, 2))
        eigenvalues = np.linalg.eigvalsh(covariance)
        elongation = math.sqrt(float(eigenvalues[-1]) / max(0.25, float(eigenvalues[0])))
        extent = max(int(np.ptp(xs)) + 1, int(np.ptp(ys)) + 1)
        useful = len(xs) >= max(6, round(h * w * 0.00035)) and extent >= max(8, round(w / 32))
        thick = float(distance_transform_edt(region).max()) >= 1.5
        if useful and thick and elongation >= 3.0 and np.any(region & attached):
            accepted |= region

    # A thin arm may cross the excluded edge band at its attachment.
    solid = accepted | (candidate & binary_dilation(accepted, iterations=edge + 2))

    # A foam cover touching a sleeve survives the body opening. A sway loses only a narrow strip,
    # whereas an intermittent object loses a thick patch against a normally fixed outer contour.
    steady = candidate & (np.mean(stack >= 0.9, axis=0) >= 0.8)
    dropout = np.zeros_like(steady)
    for i, alpha in enumerate(stack):
        gap = steady & (alpha < 0.5)
        if unchanged is not None:
            # The object is still in the picture where the matte lost it. An elbow that moved away shows the room.
            gap &= unchanged[i]
            core = distance_transform_edt(gap) >= max(3, round(w / 100))
            dropout |= binary_propagation(core, mask=gap)
    if dropout.any():
        background = np.mean(stack < 0.1, axis=0) >= 0.8
        outline = steady & binary_dilation(background, iterations=edge + 2)  # across the matte's soft edge
        fixed = binary_propagation(outline & dropout & attached, structure=np.ones((3, 3), bool), mask=outline)
        if fixed.any():
            # Follow the contour into the intact half, limiting the reach into the torso.
            intact = steady & (np.min(stack, axis=0) >= 0.5)
            solid |= (intact | dropout) & (distance_transform_edt(~fixed) <= w / 12)

    # Feather within the selected outline so a concave sleeve corner cannot join the hold.
    feathered = gaussian_filter(solid.astype(np.float32), sigma=max(0.7, w / 640))
    return np.where(solid, np.clip(feathered / 0.95, 0.5, 1.0), 0.0).astype(np.float32)


def _largest_component(mask: np.ndarray) -> np.ndarray:
    from scipy.ndimage import label  # noqa: PLC0415

    labels, count = label(mask)
    if not count:
        return np.zeros_like(mask)
    sizes = np.bincount(labels.ravel())
    return labels == int(np.argmax(sizes[1:]) + 1)


def _detached_fragment_mask(
    previous: np.ndarray | None, alpha: np.ndarray, following: np.ndarray | None, protected: np.ndarray
) -> np.ndarray:
    """Small nearby components to drop, except a held object or a limb attached in an adjacent frame."""
    from scipy.ndimage import binary_dilation, label  # noqa: PLC0415

    on = alpha >= 0.5
    labels, count = label(on)
    if count < 2:
        return np.zeros_like(on)
    sizes = np.bincount(labels.ravel())
    main_label = int(np.argmax(sizes[1:]) + 1)
    main = labels == main_label
    near = binary_dilation(main, iterations=max(2, round(min(alpha.shape) * 0.03)))
    adjacent = []
    for other in (previous, following):
        if other is not None:
            other_on = other >= 0.5
            other_main = _largest_component(other_on)
            adjacent.append((other_main, other_on & ~other_main))
    remove = np.zeros_like(on)
    for component in range(1, count + 1):
        if component == main_label or sizes[component] > 0.03 * sizes[main_label]:
            continue
        region = labels == component
        if not np.any(region & near) or np.any(region & protected):
            continue
        moving = binary_dilation(region, iterations=max(2, round(min(alpha.shape) * 0.015)))
        persistent = any(np.any(region & other_detached) for _other_main, other_detached in adjacent)
        if not persistent and any(np.any(moving & other_main) for other_main, _other_detached in adjacent):
            continue
        remove |= region
    return binary_dilation(remove, iterations=2) & ~main & ~protected


@dataclass(frozen=True)
class _Shown:
    """The rush frames a planned range shows. A held stretch (``rushes.holds``) shows a still of the piece, so its cut-out is
    the still's and the engine is never asked about the other shot (#992)."""

    first: int  # the rush frames asked for: ``[first, end)``
    end: int
    order: tuple[int, ...]  # per frame of the range, its frame in those

    @classmethod
    def of(cls, piece: Piece, rel0: int, rel1: int, raw0: int) -> _Shown | None:
        """For frames ``[rel0, rel1)`` of ``piece``, whose frame ``rel0`` is rush frame ``raw0``; None without a hold."""
        whole = holds.donors(piece.frames, piece.hold) if piece.hold else None
        order = whole[rel0:rel1] if whole else None
        if not order or order == list(range(rel0, rel1)):
            return None
        first = raw0 - rel0 + order[0]
        return cls(first, first + order[-1] + 1 - order[0], tuple(k - order[0] for k in order))

    def flags(self, rush: dict | None, fps: float, offset: float) -> tuple[list[bool], list[bool]]:
        """`_frame_flags` of the frames shown; a still does not move."""
        static, face = _frame_flags(rush, self.first, self.end - self.first, fps, offset)
        still = [i > 0 and k == self.order[i - 1] for i, k in enumerate(self.order)]
        return [s or static[k] for s, k in zip(still, self.order)], [face[k] for k in self.order]


def _spread(path: Path, order: Sequence[int], fps: float) -> None:
    """The alpha at ``path``, of the frames asked for, as the range shows them (`_Shown.order`). Replaced atomically: it may
    be linked to the range cache."""
    from ..engines.face import display_size  # noqa: PLC0415

    tmp = path.with_name(f".{path.stem}.{os.getpid()}.held.mkv")
    try:
        n = write_alpha(tmp, holds.shown(read_alpha(path, raw=True), order), display_size(path), fps, raw=True)
        if n != len(order):
            raise StageFailed(
                f"matte: {path.stem} gave {n} frames with its held picture; the piece has {len(order)}",
                detail="A processed clip no longer matches the length of the original.",
                reportable=True,
            )
        put_in_place(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _alpha_stats_samples(
    path: Path,
    static: list[bool],
    face: list[bool],
    wanted: set[int] | None = None,
    small: _DropoutWindow | None = None,
) -> tuple[dict, list[np.ndarray]]:
    """``stability`` (pixels crossing 0.5 per frame, over consecutive pairs of static frames) and ``area`` (share with
    alpha >= 0.5, over frames with a face) of an alpha file; None where no frame qualifies. Rounded to 5 places.
    ``small`` collects every frame on the grid `_dropouts` measures on."""
    flips: list[float] = []
    areas: list[float] = []
    prev = None
    samples = []
    for i, a in enumerate(read_alpha(path, raw=True)):
        if wanted and i in wanted:
            samples.append(_resize_alpha(a.astype(np.float32) / np.float32(65535)))
        if small is not None:
            small.append(dropout.sample_alpha(a, dropout.grid(*a.shape)))
        on = a >= 32768
        if i < len(face) and face[i]:
            areas.append(float(np.count_nonzero(on)) / on.size)
        if prev is not None and i < len(static) and static[i] and static[i - 1]:
            flips.append(float(np.count_nonzero(on != prev)) / on.size)
        prev = on
    return {
        "stability": round(float(np.mean(flips)), 5) if flips else None,
        "area": round(float(np.mean(areas)), 5) if areas else None,
    }, samples


def alpha_stats(path: Path, static: list[bool], face: list[bool]) -> dict:
    """``stability`` and ``area`` for one alpha file; see ``_alpha_stats_samples``."""
    return _alpha_stats_samples(path, static, face)[0]


class _DropoutWindow:
    """Scan each frame once with up to HISTORY frames of context on either side."""

    def __init__(self, rush: Path, s0: int, fps: float, tail_clone: int, *, repair: bool = True, held: _Shown | None = None):
        self.rush, self.s0, self.fps, self.tail_clone, self.held = rush, s0, fps, tail_clone, held
        self.grids: list[np.ndarray] = []
        self.offset = self.start = 0
        self.measured: dict = {"dropouts": []}
        self.repairs: dict[int, np.ndarray] = {}
        self.repair = repair

    def append(self, grid: np.ndarray) -> None:
        self.grids.append(grid)
        if len(self.grids) == 3 * dropout.HISTORY:
            self._scan(2 * dropout.HISTORY)
            del self.grids[: dropout.HISTORY]
            self.offset += dropout.HISTORY
            self.start = dropout.HISTORY

    def _scan(self, stop: int) -> None:
        repairs: dict[int, np.ndarray] = {}
        result = _dropouts(
            self.grids,
            self.rush,
            self.s0 + self.offset,
            self.fps,
            self.tail_clone,
            repairs if self.repair else None,
            focus=range(self.start, stop),
            shows=[self.held.first + k for k in self.held.order[self.offset :]] if self.held is not None else None,
        )
        for item in result["dropouts"]:
            item["frame"] += self.offset
            self.measured["dropouts"].append(item)
        if missed := result.get("dropouts_unmeasured"):
            self.measured["dropouts_unmeasured"] = self.measured.get("dropouts_unmeasured", 0) + missed
        self.repairs.update((i + self.offset, part) for i, part in repairs.items())

    def finish(self) -> dict:
        self._scan(len(self.grids))
        self.grids.clear()
        return self.measured


def _dropouts(
    alphas: list[np.ndarray],
    rush: Path,
    s0: int,
    fps: float,
    tail_clone: int,
    repairs: dict[int, np.ndarray] | None = None,
    *,
    focus: range | None = None,
    shows: Sequence[int] | None = None,
) -> dict:
    """Record fields for the ``matte_dropout`` gate: the frames of a finished matte (``alphas``, every frame on the
    small grid) on which a part of the subject is gone although the camera shows it. The rush is decoded only around
    frames whose subject shrank and grew back. ``shows``: the rush frame each one shows when that is not ``s0 + k``."""

    source_shape = None

    def pictures(a: int, b: int) -> list[np.ndarray]:
        nonlocal source_shape
        for k in [k for k in kept if k < a]:
            del kept[k]  # suspects come in order: earlier pictures are not asked for again
        start = max([a, *(k + 1 for k in kept)])
        if start >= b:
            decoded = ()
        elif shows is None:
            decoded = decode_range(rush, s0 + start, s0 + b, fps, tail_clone=tail_clone)
        else:
            f0, f1 = shows[start], shows[b - 1] + 1
            decoded = holds.shown(decode_range(rush, f0, f1, fps, tail_clone=tail_clone), [f - f0 for f in shows[start:b]])
        for k, frame in enumerate(decoded, start):
            source_shape = frame.shape[:2]
            kept[k] = dropout.sample(frame, dropout.grid(*source_shape))
        return [kept[k] for k in range(a, b)]

    kept: dict[int, np.ndarray] = {}
    found, unmeasured = dropout.scan(alphas, pictures, repairs, focus=focus)
    for item in found:
        assert source_shape is not None
        item["source_shape"] = list(source_shape)
    out: dict = {"dropouts": found}
    if unmeasured:
        out["dropouts_unmeasured"] = unmeasured
    return out


def _repair_dropouts(path: Path, repairs: dict[int, np.ndarray], fps: float, expected: int) -> None:
    """Raise only reported parts. Replace the FFV1 piece atomically as it may be linked to the range cache."""
    from ..engines.face import display_size  # noqa: PLC0415
    from ..picture.plate import resize  # noqa: PLC0415

    size = display_size(path)

    def frames():  # noqa: ANN202
        for i, alpha in enumerate(read_alpha(path, raw=True)):
            if i in repairs:
                part = np.rint(resize(repairs[i], size) * 65535.0).astype(alpha.dtype)
                np.maximum(alpha, part, out=alpha)
            yield alpha

    tmp = path.with_name(f".{path.stem}.{os.getpid()}.repair.mkv")
    try:
        n = write_alpha(tmp, frames(), size, fps, raw=True)
        if n != expected:
            raise StageFailed(
                f"matte: dropout repair for {path.stem} gave {n} frames; the piece has {expected}",
                detail="A processed clip no longer matches the length of the original.",
                reportable=True,
            )
        put_in_place(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _foreground_sample_plan(work: list[tuple]) -> dict[str, set[int]]:
    """At most ``FOREGROUND_SAMPLES`` evenly spaced alpha frames from ranges the cut-out will actually consume."""
    eligible = [(str(item[1]), int(item[3].frames)) for item in work if item[7] is None and "camoverlay" in item[9]]
    total = sum(n for _key, n in eligible)
    if total <= 0:
        return {}
    targets = set(int(v) for v in np.linspace(0, total - 1, min(FOREGROUND_SAMPLES, total)))
    out: dict[str, set[int]] = {}
    before = 0
    for key, frames in eligible:
        local = {t - before for t in targets if before <= t < before + frames}
        if local:
            out[key] = local
        before += frames
    return out


def _foreground_source_samples(
    rush: Path, work: list[tuple], plan: dict[str, set[int]], fps: float, held: dict[str, _Shown] | None = None
) -> list[np.ndarray]:
    """Camera pixels at the alpha sample positions, used to require that a recovered object is stationary."""
    from PIL import Image  # noqa: PLC0415

    out = []
    for item in work:
        key, s0 = str(item[1]), int(item[5])
        still = (held or {}).get(key)
        for local in sorted(plan.get(key) or []):
            at = s0 + local if still is None else still.first + still.order[local]
            frame = next(decode_range(rush, at, at + 1, fps))
            if frame.shape[1] > FOREGROUND_WIDTH:
                height = max(1, round(frame.shape[0] * FOREGROUND_WIDTH / frame.shape[1]))
                frame = np.asarray(Image.fromarray(frame, "RGB").resize((FOREGROUND_WIDTH, height), Image.Resampling.BILINEAR))
            out.append(frame)
    return out


def _stabilize_foreground(
    src: Path,
    dst: Path,
    mask: np.ndarray,
    size: tuple[int, int],
    fps: float,
    static: list[bool],
    face: list[bool],
    small: _DropoutWindow | None = None,
) -> dict | None:
    """Union a static mask into one scoped alpha and measure the alpha written for its marked pixels."""
    from PIL import Image  # noqa: PLC0415

    w, h = size
    full = np.asarray(Image.fromarray(mask, "F").resize((w, h), Image.Resampling.BILINEAR), np.float32)
    marked = full >= 0.5
    if not np.any(marked):
        return None
    flips: list[float] = []
    areas: list[float] = []
    previous_on = None

    def frames():  # noqa: ANN202
        nonlocal previous_on
        source = iter(read_alpha(src))
        previous = None
        current = next(source, None)
        following = next(source, None)
        i = 0
        while current is not None:
            alpha = current.copy()
            alpha[_detached_fragment_mask(previous, current, following, marked)] = 0.0
            # Raise only: a marked pixel never goes below the matte. Overwriting it with the mask's soft value (a feathered
            # edge, or a hole in the recurring set) printed that value as a constant dip across every frame (#88).
            out = np.maximum(alpha, full)
            out[marked] = 1.0
            on = out >= 0.5
            if i < len(face) and face[i]:
                areas.append(float(on.mean()))
            if previous_on is not None and i < len(static) and static[i] and static[i - 1]:
                flips.append(float(np.count_nonzero(on != previous_on)) / on.size)
            previous_on = on
            yield out
            previous, current = current, following
            following = next(source, None)
            i += 1

    n = write_alpha(dst, frames(), size, fps)
    pixels = int(np.count_nonzero(marked))
    coverage: list[float] = []
    flicker: list[float] = []
    previous_alpha = None
    for alpha in read_alpha(dst):
        if small is not None:
            small.append(dropout.sample(alpha, dropout.grid(*alpha.shape)))
        if pixels:
            coverage.append(float(np.count_nonzero(alpha[marked] >= 0.5)) / pixels)
            if previous_alpha is not None:
                flicker.append(float(np.mean(np.abs(alpha[marked] - previous_alpha[marked]))))
        previous_alpha = alpha
    minimum = min(coverage) if coverage else 0.0
    return {
        "frames": n,
        "stability": round(float(np.mean(flips)), 5) if flips else None,
        "area": round(float(np.mean(areas)), 5) if areas else None,
        "foreground_flicker": round(float(np.mean(flicker)), 7) if flicker else 0.0,
        "foreground_pixels": pixels,
        "foreground_coverage": round(minimum, 7),
        "foreground_dropout": round(1.0 - minimum, 7),
    }


def matte_gates(doc: dict, max_flicker: float, min_area: float, visible: Callable | None = None) -> tuple[dict[str, bool], dict]:
    """qa gates on ``matte.json``: ``matte_stability`` (every measured piece at most ``max_flicker``) and ``matte_empty``
    (every piece with a face covers at least ``min_area`` of the frame), and ``matte_dropout`` (no frame lost a part of
    the subject that the camera still shows) when every piece was checked for it. With a refined piece also
    ``matte_refine_area`` (the refinement lost at most `picture.refine.MAX_AREA_LOSS` of the coarse subject) and
    ``matte_refine_blocks`` (it added no block structure: blockiness at most ``MAX_BLOCKINESS``). No gates when no piece
    was matted."""
    done = {k: p for k, p in (doc.get("pieces") or {}).items() if not p.get("skipped")}
    if not done:
        return {}, {}
    unstable = sorted(k for k, p in done.items() if p.get("stability") is not None and p["stability"] > max_flicker)
    empty = sorted(k for k, p in done.items() if p.get("area") is not None and p["area"] < min_area)
    stab = [p["stability"] for p in done.values() if p.get("stability") is not None]
    info = {
        "matte": {
            "pieces": len(done),
            "skipped": sorted(k for k, p in (doc.get("pieces") or {}).items() if p.get("skipped")),
            "worst_stability": max(stab) if stab else None,
            "max_stability": max_flicker,
            "min_area": min_area,
            "unstable": unstable,
            "empty": empty,
        }
    }
    gates = {"matte_stability": not unstable, "matte_empty": not empty}
    if all("dropouts" in p for p in done.values()):
        lost, outside = [], []
        for key, rec in sorted(done.items()):
            for d in rec["dropouts"]:
                finding = {"piece": key, "frame": d["frame"], "share": d["share"]}
                # Legacy findings without spatial evidence still fail the gate.
                if visible and d.get("runs") and d.get("source_shape"):
                    shape = tuple(d["source_shape"])
                    mask = visible(rec, d["frame"], shape)
                    if mask is not None:
                        grid = dropout.sample(mask, dropout.grid(*shape)).ravel()
                        if not any(grid[a:b].any() for a, b in d["runs"]):
                            outside.append(finding)
                            continue
                lost.append(finding)
        if outside:
            info["matte"]["outside_crop"] = outside[:30]
            info["matte"]["outside_crop_frames"] = len(outside)
        gates["matte_dropout"] = not lost
        info["matte"]["dropouts"] = lost[:30]
        info["matte"]["dropout_frames"] = len(lost)
        info["matte"]["dropout_unmeasured"] = sum(int(p.get("dropouts_unmeasured") or 0) for p in done.values())
    refined = {k: p for k, p in done.items() if p.get("refine")}
    if refined:  # a refinement must not cut the subject away or draw blocks, whatever the blur's band gate says
        from ..picture.refine import MAX_AREA_LOSS, MAX_BLOCKINESS  # noqa: PLC0415

        cut = sorted(k for k, p in refined.items() if float(p.get("refine_area_loss") or 0.0) > MAX_AREA_LOSS)
        blocky = sorted(k for k, p in refined.items() if float(p.get("refine_blockiness") or 1.0) > MAX_BLOCKINESS)
        gates |= {"matte_refine_area": not cut, "matte_refine_blocks": not blocky}
        info["matte"] |= {
            "refine_area_loss_max": MAX_AREA_LOSS,
            "refine_blockiness_max": MAX_BLOCKINESS,
            "refine_area_lost": cut,
            "refine_blocky": blocky,
        }
    return gates, info


# ------------------------------------------------------------------------------------------------- the stage
def _frame_flags(rush: dict | None, s0: int, n: int, fps: float, offset: float) -> tuple[list[bool], list[bool]]:
    """Per frame of a range on the rush at ``fps`` (frames ``s0 .. s0 + n``): (static camera, face present).

    Static: the analyze activity of the rush second holding the frame (``floor(rush time)``) is at most
    ``STATIC_ACTIVITY`` and no scene cut falls since the previous frame. Activity and cuts are used whenever there is
    an analyze record; the face samples only when the record has a face track (``face_engine``), else every frame
    counts as having a face. Without a record every frame is static and has a face."""
    if not rush:
        return [True] * n, [True] * n
    roff = float(rush.get("offset", offset) or 0.0)
    act = {int(round(float(a["t"]) + roff)): float(a["value"]) for a in rush.get("activity") or []}  # rush seconds
    cuts = sorted(float(s["t"]) for s in rush.get("scenes") or [])  # Take time
    rush_t = [(s0 + i) / fps for i in range(n)]
    times = [t - offset for t in rush_t]  # Take time
    faces = (rush.get("faces") or []) if rush.get("face_engine") else []
    if faces:
        ft = np.array([s["t"] for s in faces], float)
        has = np.array([s["box"] is not None for s in faces], bool)
        j = np.clip(np.searchsorted(ft, times), 1, len(ft) - 1) if len(ft) > 1 else np.zeros(n, int)
        if len(ft) > 1:
            j = np.where(np.abs(ft[j - 1] - times) <= np.abs(ft[j] - times), j - 1, j)
        face = [bool(has[q]) for q in j]
    else:
        face = [True] * n
    static = []
    for i, t in enumerate(times):
        moving = act.get(int(np.floor(rush_t[i] + 1e-9)), 0.0) > STATIC_ACTIVITY
        cut = i > 0 and any(times[i - 1] < c <= t for c in cuts)
        static.append(not moving and not cut)
    return static, face


def rush_frames(path: Path, fps: float) -> int:
    """Frames of a rush conformed to ``fps`` from its start: its video's end time (relative to the file's start, as
    ffmpeg's timestamps are) times ``fps``, rounded."""
    info = probe(path)
    vs = video_stream(info) or {}
    fmt = info.get("format") or {}
    start = float(fmt.get("start_time") or 0.0)
    v0 = float(vs.get("start_time") or start)
    dur = vs.get("duration") or fmt.get("duration") or 0.0
    return max(0, round((v0 - start + float(dur)) * fps))


def _coverage(p, raw0: int, n_rush: int, role: str, fps: float, tail_clone: int = TAIL_CLONE) -> str | None:  # noqa: ANN001
    """Why a piece's frames ``raw0 .. raw0 + p.frames`` (rush frames at ``fps``, before clamping) are not all on the
    rush, or None. Up to the delay-aware ``tail_clone`` frames past its end are held on the last frame."""
    if raw0 < 0:
        return f"before the {role} rush starts ({raw0 / fps:+.2f} s on the rush; the take begins earlier than it)"
    if raw0 + p.frames > n_rush + tail_clone:
        return (
            f"outside the {role} rush: needs frames {raw0}-{raw0 + p.frames} at {fps:g} fps, the rush has {n_rush}"
            f" (+{tail_clone} cloned)"
        )
    return None


def _has_face(rush: dict | None, t0: float, t1: float) -> bool | None:
    """Whether any face track sample in [t0, t1) (Take time) has a face; None without a face track."""
    if not rush or not rush.get("face_engine"):
        return None
    inside = [s for s in rush.get("faces") or [] if t0 <= s["t"] < t1]
    if not inside:  # a piece shorter than the sample spacing: the nearest sample decides
        faces = rush.get("faces") or []
        if not faces:
            return False
        inside = [min(faces, key=lambda s: abs(s["t"] - (t0 + t1) / 2))]
    return any(s["box"] is not None for s in inside)


def _still_has_face(rush: dict | None, still: _Shown, fps: float, offset: float) -> bool:
    """Whether the face track has a face next to the few frames a held piece shows, in the same shot: they can lie between two
    samples, and the ones in the piece are the held shot's. Those just before a cut say nothing, so it looks past them."""
    scenes = [float(s["t"]) for s in (rush or {}).get("scenes") or []]
    t0, t1 = still.first / fps - offset, still.end / fps - offset
    slack = 0.5 / fps
    since = max((s for s in scenes if s <= t0 + slack), default=-math.inf)
    until = min((s for s in scenes if s >= t1 - slack), default=math.inf)
    near = [s for s in (rush or {}).get("faces") or [] if since - 1e-6 <= float(s["t"]) <= until - holds.EARLY_S]
    return any(s["box"] is not None for s in near if t0 - FACE_STEP_S - holds.EARLY_S <= float(s["t"]) < t1 + FACE_STEP_S)


def _shows_face(rush: dict | None, piece: Piece, a: int, z: int, fps: float, offset: float) -> bool | None:
    """`_has_face` for frames ``[a, z)`` of a piece of the main picture, by what the render shows there: a held stretch shows
    a still, so the face beside it counts, not the other shot's samples. Every stage that works on such a piece asks this,
    or one of them would leave out a piece that the others made."""
    face = _has_face(rush, piece.src0 + a / fps, piece.src0 + z / fps if z < piece.frames else piece.src1)
    raw0 = round((piece.src0 + offset) * fps) + a
    if face is not False or raw0 < 0 or (still := _Shown.of(piece, a, z, raw0)) is None:
        return face
    return _still_has_face(rush, still, fps, offset)


def resolve_stride(value: str | int, rush: dict | None, t0: float, t1: float) -> int:
    """Resolve ``matte.stride`` for one Take-time range from analyze motion and normalized face-track speed.

    Auto uses stride 1 when either maximum activity is at least `AUTO_HIGH_ACTIVITY` or maximum face-centre speed is
    at least `AUTO_HIGH_FACE_SPEED`; stride 3 when available measures are all at or below the low thresholds; otherwise
    stride 2. Missing analysis therefore takes the safe middle choice. Without OpenCV (the matte extra), which the
    in-between frames need, auto is stride 1: every frame from the engine, never a failed stage.
    """
    if value != "auto":
        return max(1, min(3, int(value)))
    if importlib.util.find_spec("cv2") is None:
        return 1
    activity = [float(a["value"]) for a in (rush or {}).get("activity") or [] if t0 <= float(a["t"]) < t1]
    faces = [s for s in (rush or {}).get("faces") or [] if t0 <= float(s["t"]) < t1 and s.get("box")]
    speeds = []
    for a, b in zip(faces, faces[1:]):
        dt = float(b["t"]) - float(a["t"])
        if dt <= 0:
            continue
        ac = (float(a["box"][0]) + float(a["box"][2]) / 2, float(a["box"][1]) + float(a["box"][3]) / 2)
        bc = (float(b["box"][0]) + float(b["box"][2]) / 2, float(b["box"][1]) + float(b["box"][3]) / 2)
        speeds.append(math.hypot(bc[0] - ac[0], bc[1] - ac[1]) / (math.sqrt(2.0) * dt))
    motion, face_speed = (max(activity) if activity else None), (max(speeds) if speeds else None)
    if (motion is not None and motion >= AUTO_HIGH_ACTIVITY) or (face_speed is not None and face_speed >= AUTO_HIGH_FACE_SPEED):
        return 1
    measured = motion is not None or face_speed is not None
    if measured and (motion is None or motion <= AUTO_LOW_ACTIVITY) and (face_speed is None or face_speed <= AUTO_LOW_FACE_SPEED):
        return 3
    return 2


def _large_type(p: Callable[[str], Any]) -> bool:
    """The spoken words are set as large type (``spokentype``): the shade behind the speaker follows the cut-out."""
    where = str((p("graphics.type") or {}).get("where", "off"))
    return where != "off" and "spokentype" not in (p("stages.skip") or [])


def _scope_ranges(ctx: Ctx, role: str, placed: list, fps: float, rush: dict | None) -> list[dict]:
    """Merged per-piece output ranges needed by every pre-matte-known alpha consumer."""
    skip = set(ctx.p("stages.skip") or [])
    ranges: list[dict] = []
    if "bokeh" not in skip and ctx.p("bokeh.enabled", False):
        if role == "main":
            from ..broll import opaque_frames  # noqa: PLC0415
            from .broll import load_spans  # noqa: PLC0415

            hidden = [opaque_frames(s, fps) for s in load_spans(ctx)]
            for k, (p, _, _) in enumerate(placed):
                covered = any(ab and ab[0] <= p.f0 and p.f1 <= ab[1] for ab in hidden)
                if not covered:
                    ranges.append({"piece": k, "f0": p.f0, "f1": p.f1, "consumer": "bokeh"})
        else:  # a camera rush: bokeh owns only layout's full-frame camera bodies, never the cut-out overlay
            from .bokeh import output_ranges  # noqa: PLC0415

            for a, z in output_ranges(ctx):
                for k, (p, _, _) in enumerate(placed):
                    lo, hi = max(a, p.f0), min(z, p.f1)
                    if lo < hi:
                        ranges.append({"piece": k, "f0": p.f0, "f1": p.f1, "consumer": "bokeh"})
    cutout = (
        "camoverlay" not in skip and ctx.p("camoverlay.enabled", False) and str(ctx.p("camoverlay.style", "rounded")) == "cutout"
    )
    if cutout:
        from .camoverlay import planned_matte_ranges  # noqa: PLC0415

        ranges += planned_matte_ranges(ctx, role, placed, fps)
    if role == "main" and _large_type(ctx.p):
        from .spokentype import matte_ranges  # noqa: PLC0415

        ranges += matte_ranges(ctx, placed)

    grouped: dict[int, list[dict]] = {}
    for item in ranges:
        grouped.setdefault(int(item["piece"]), []).append(item)
    out = []
    for k, items in sorted(grouped.items()):
        merged: list[dict] = []
        for item in sorted(items, key=lambda x: (int(x["f0"]), int(x["f1"]))):
            a, z = int(item["f0"]), int(item["f1"])
            if merged and a <= merged[-1]["f1"]:
                merged[-1]["f1"] = max(merged[-1]["f1"], z)
                merged[-1]["consumers"] = sorted(set(merged[-1]["consumers"]) | {str(item["consumer"])})
            else:
                merged.append({"piece": k, "f0": a, "f1": z, "consumers": [str(item["consumer"])]})
        out += merged
    return out


def matte_asset(
    ctx: Ctx,
    doc: dict | None,
    role: str,
    piece: int,
    f0: int,
    f1: int,
    piece_f0: int,
    piece_frames: int,
) -> tuple[Path | None, int, str | None]:
    """Matte file and its first frame for an output range, asserting scoped consumers never read outside the plan."""
    if not doc or doc.get("role") != role:
        return None, 0, "matte is missing or belongs to another rush"
    for key, rec in (doc.get("pieces") or {}).items():
        rec_piece = int(rec.get("piece", int(str(key).split("-", 1)[0])))
        if rec_piece != piece:
            continue
        out = rec.get("out") or [piece_f0, piece_f0 + int(rec.get("frames", piece_frames))]
        if int(out[0]) <= f0 and f1 <= int(out[1]):
            if rec.get("skipped"):
                return None, 0, str(rec["skipped"])
            if int(rec.get("frames", -1)) != int(out[1]) - int(out[0]):
                return None, 0, f"matte record {key} has stale frame bounds"
            path = ctx.w("matte") / f"{key}.mkv"
            return (path, f0 - int(out[0]), None) if path.is_file() else (None, 0, f"matte file {path.name} is missing")
    if doc.get("scope_version"):
        raise AssertionError(f"matte consumer requested piece {piece:04d} output frames {f0}..{f1} outside the planned ranges")
    return None, 0, "matte.json has no record"


_link = link_into_place


# ------------------------------------------------------------------------------------------------- refine
def resolve_refine(value: str | None, engine_id: str) -> str:
    """``matte.refine`` as it runs: ``off`` (the default, also when unset) and a method named outright are kept;
    ``auto`` is ``colour`` over a coarse engine (``COARSE_MATTES``) and ``off`` over every other."""
    v = str(value or "off")
    if v != "auto":
        return v
    return "colour" if engine_id in COARSE_MATTES else "off"


def _key_values(ctx: Ctx, values: dict) -> dict:
    """The stage key's profile values with ``matte.refine`` resolved for the engine in front; dropped when ``off``."""
    values = {k: v for k, v in values.items() if k != "hardware.remote_busy"}  # policy only
    if values.get("matte.params.edge") == "standard":
        values.pop("matte.params.edge")
    large = _large_type(values.get)
    if not large:  # off, the key is the one from before large type existed
        values.pop("graphics.type", None)
    raw = values.get("matte.refine")
    skip = set(values.get("stages.skip") or [])
    consumer = ("bokeh" not in skip and values.get("bokeh.enabled")) or (
        "camoverlay" not in skip and values.get("camoverlay.enabled") and values.get("camoverlay.style") == "cutout"
    )
    if raw in (None, "off") or not values.get("matte.enabled") or not (consumer or large):
        # off (the default) never selects an engine: key computation stays free and never touches a remote worker
        return {k: v for k, v in values.items() if k != "matte.refine"}
    if raw != "auto":
        return values  # a method named outright runs whatever the engine
    try:
        engine_id = ctx.chosen_engine or ctx.engines.select("matte", probe=True).manifest.id
    except Exception:  # noqa: BLE001 - no engine here: the stage fails at run time; keep the raw value in the key
        return values
    method = resolve_refine(values["matte.refine"], engine_id)
    out = {k: v for k, v in values.items() if k != "matte.refine"}
    return out if method == "off" else out | {"matte.refine": method}


def _uses_engine(ctx: Ctx) -> bool:
    """Whether profile settings name a picture consumer; exact empty plans return before selection at run time."""
    skip = set(ctx.p("stages.skip") or [])
    bokeh = "bokeh" not in skip and bool(ctx.p("bokeh.enabled", False))
    cutout = (
        "camoverlay" not in skip
        and bool(ctx.p("camoverlay.enabled", False))
        and str(ctx.p("camoverlay.style", "rounded")) == "cutout"
    )
    return bokeh or cutout or _large_type(ctx.p)


def _sha(path: Path) -> str:
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _foreground_mask_cached(
    ctx: Ctx,
    cache: RangeCache,
    rhash: str,
    n_rush: int,
    fps: float,
    samples: list[np.ndarray],
    frames: list[np.ndarray],
    engine: str,
    backend: str,
) -> tuple[np.ndarray, dict]:
    """Build or load the one-frame take-wide foreground mask, keyed by the rush and sampled segmentation pixels."""
    digest = hashlib.blake2b(digest_size=16)
    for sample in samples:
        digest.update(np.rint(np.clip(sample, 0, 1) * 65535).astype("<u2").tobytes())
    for frame in frames:
        digest.update(np.asarray(frame, np.uint8).tobytes())
    material = {
        "algo": FOREGROUND_ALGO,
        "mode": str(ctx.p("camoverlay.keep_foreground", "auto")),
        "engine": engine,
        "backend": backend,
        "samples": len(samples),
        "sample_alpha": digest.hexdigest(),
    }
    key = cache.key(rhash, 0, n_rush, FOREGROUND_ALGO, material, engine="matte-static-foreground")
    hit = cache.get(key)
    cached = hit is not None
    if hit is not None:
        mask = next(read_alpha(hit))
    else:
        mask = static_foreground_mask(samples, frames)
        scratch = ctx.w("scratch") / f"foreground-{os.getpid()}.mkv"
        scratch.parent.mkdir(parents=True, exist_ok=True)
        write_alpha(scratch, [mask], (mask.shape[1], mask.shape[0]), fps)
        hit = cache.put(key, scratch, meta={"samples": len(samples), "pixels": int(np.count_nonzero(mask >= 0.5))})
    _link(hit, ctx.w(DIR) / "foreground.mkv")
    rec = {
        "mode": str(ctx.p("camoverlay.keep_foreground", "auto")),
        "algorithm": FOREGROUND_ALGO,
        "file": "foreground.mkv",
        "samples": len(samples),
        "pixels": int(np.count_nonzero(mask >= 0.5)),
        "cache": "hit" if cached else "miss",
    }
    return mask, rec


def _refine_piece(
    ctx: Ctx,
    cache: RangeCache,
    rhash: str,
    rush: Path,
    s0: int,
    s1: int,
    fps: float,
    dst: Path,
    method: str,
    tail_clone: int = TAIL_CLONE,
) -> tuple[bool, dict]:
    """Refine the alpha at ``dst`` (the engine's, frames ``s0 .. s1`` of ``rush`` at ``fps``) in place, from the range
    cache when the same alpha was refined before. Returns ``(hit, checks)``: the harm checks against the coarse alpha
    (`picture.refine.refine_checks`, the worst ``area_loss`` over every frame and the worst ``blockiness`` over every
    ``CHECK_EVERY``-th frame), stored with the cached piece."""
    from ..engines.face import display_size  # noqa: PLC0415
    from ..picture.refine import refine, refine_checks  # noqa: PLC0415

    material = {"algo": REFINE_ALGO, "method": method, "alpha": _sha(dst), "fps": str(fps_rational(fps))}
    key = cache.key(rhash, s0, s1, REFINE_ALGO, material, engine="matte-refine")
    hit = cache.get(key)
    meta = ((cache.record(key) or {}).get("meta") or {}) if hit is not None else {}
    if hit is not None and "area_loss" in meta:
        _link(hit, dst)
        return True, {"area_loss": meta["area_loss"], "blockiness": meta["blockiness"]}
    tmp = ctx.w("scratch") / f"matte-refine-{os.getpid()}-{dst.stem}.mkv"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    worst = {"area_loss": 0.0, "blockiness": 1.0}

    from ..compute import split  # noqa: PLC0415

    # source decode, alpha decode and alpha encode run at once: they split the stage's share, not each take all of it
    dec_t, alpha_t, enc_t = split((2, 1, 1))

    def refined():  # noqa: ANN202
        source = decode_range(rush, s0, s1, fps, threads_=dec_t, tail_clone=tail_clone)
        for i, (f, a) in enumerate(zip(source, read_alpha(dst, threads_=alpha_t))):
            out = refine(f, a, method)
            c = refine_checks(a, out, blocks=i % CHECK_EVERY == 0)
            worst["area_loss"] = max(worst["area_loss"], c["area_loss"])
            worst["blockiness"] = max(worst["blockiness"], c["blockiness"])
            yield out

    n = write_alpha(tmp, refined(), display_size(rush), fps, threads_=enc_t)
    if n != s1 - s0:
        tmp.unlink(missing_ok=True)
        raise StageFailed(
            f"matte: refining piece {dst.stem} gave {n} frames; the piece has {s1 - s0}",
            detail="A processed clip no longer matches the length of the original.",
            reportable=True,
        )
    _link(tmp, dst)
    cache.put(key, tmp, meta=dict(worst))
    return False, worst


@stage(
    "matte",
    version=5,
    reads=[
        "matte",
        "bokeh.enabled",
        "graphics.type",
        "camoverlay",
        *J.reads("layout"),
        "picture.fit",
        "render.width",
        "render.height",
        "stages.skip",
        "plugins.allow",
        "hardware.accel",
        "hardware.remote",
        "hardware.remote_busy",
        "hardware.remote_families",
        "cache.range_max_gb",
    ],
    inputs=_inputs,
    pins=["spokentype", "captions"],
    outputs=["work/matte.json"],
    tool="ffmpeg",
    engine="matte",
    key_values=_key_values,
    uses_engine=_uses_engine,
    needs=[
        "work/ingest.json",
        "work/edl.json",
        "work/analysis.json",
        "work/broll.json",
        "work/layout.json",
        "work/moves.json",
    ],
    writes=["work/matte/**"],
    cpu_cost=4,
)
def matte(ctx: Ctx) -> None:
    """Soft subject alpha per kept piece with a face (matte port), cached per source range."""
    out_dir = ctx.w(DIR)
    if not ctx.p("matte.enabled", False):
        shutil.rmtree(out_dir, ignore_errors=True)
        doc = {"rush": None, "role": None, "engine": None, "reason": "matte.enabled = false", "pieces": {}}
        write_artifact(ctx.w("matte.json"), "matte", doc)
        log("matte: disabled (matte.enabled = false)")
        return
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    edl = read_artifact(ctx.w("edl.json"), "edl")
    role = _role(ing)
    placed = load_pieces(ctx, role)
    rush_path, offset = (placed[0][1], placed[0][2]) if placed else (Path(ing[role]), 0.0)
    stream = video_stream(probe(rush_path))
    if stream is None:
        raise StageFailed(
            f"matte: {rush_path.name} has no video stream",
            fix="check the camera file; re-run ingest",
            detail="Check that the camera recording plays and shows a picture.",
        )
    out_fps = output_fps(edl, ing)
    tail_clone = video_tail_clone_frames(ing, role, out_fps)
    n_rush = rush_frames(rush_path, out_fps)
    analysis = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else None
    rush = ((analysis or {}).get("rushes") or {}).get(role)
    face_track = bool(rush and rush.get("face_engine"))
    if not face_track:
        log("matte: no face track for this rush (analyze skipped or no face engine); matting every covered piece")
    out_dir.mkdir(parents=True, exist_ok=True)
    if stale := remove_stale_temps(out_dir):
        log(f"matte: removed {stale} temporary file(s) an earlier run left in {DIR}/")
    recs: dict[str, dict] = {}
    scopes = _scope_ranges(ctx, role, placed, out_fps, rush)
    if not scopes:
        for old in out_dir.glob("*.mkv"):
            old.unlink(missing_ok=True)
        doc = {
            "rush": rush_path.name,
            "role": role,
            "engine": None,
            "reason": "no planned picture range consumes the matte",
            "face_track": face_track,
            "scope_version": 1,
            "stride": ctx.p("matte.stride", "auto"),
            "pieces": {},
        }
        write_artifact(ctx.w("matte.json"), "matte", doc)
        log("matte: no planned picture range consumes the matte")
        return
    work = []
    held: dict[str, _Shown] = {}
    before = 0
    for ordinal, scope in enumerate(scopes):
        k = int(scope["piece"])
        original = placed[k][0]
        a, z = int(scope["f0"]), int(scope["f1"])
        rel0, rel1 = a - original.f0, z - original.f0
        src0, src1 = original.src0 + rel0 / out_fps, original.src0 + rel1 / out_fps
        p = Piece(original.rush, src0, src1, a / out_fps, z / out_fps, a, z)
        raw0 = round((original.src0 + offset) * out_fps) + rel0
        s0, s1 = max(0, raw0), max(0, raw0) + p.frames
        reason = _coverage(p, raw0, n_rush, role, out_fps, tail_clone)
        key = f"{k:04d}" if (a, z) == (original.f0, original.f1) else f"{k:04d}-{rel0:06d}-{rel1:06d}"
        # the render holds only the main picture
        if role == "main" and raw0 >= 0 and (still := _Shown.of(original, rel0, rel1, raw0)) is not None:
            held[key] = still
        face = _shows_face(rush, original, rel0, rel1, out_fps, offset) if role == "main" else _has_face(rush, p.src0, p.src1)
        if reason is None and face is False:
            reason = f"no face in the face track for {p.src0:.2f}-{p.src1:.2f} s"
        stride = resolve_stride(ctx.p("matte.stride", "auto"), rush, p.src0, p.src1)
        work.append((ordinal, key, k, p, raw0, s0, s1, reason, before, scope["consumers"], stride))
        before += p.frames

    total = before
    runnable = [item for item in work if item[7] is None]
    bound = ctx.engines.select("matte")
    method = resolve_refine(ctx.p("matte.refine", "off"), bound.manifest.id)
    foreground_enabled = (
        str(ctx.p("camoverlay.keep_foreground", "auto")) == "auto"
        and bool(ctx.p("camoverlay.enabled", False))
        and str(ctx.p("camoverlay.style", "rounded")) == "cutout"
        and any("camoverlay" in item[9] for item in runnable)
    )
    cache = rhash = None
    counts: dict[str, int] = {}
    foreground_record: dict | None = None
    if method != "off" or foreground_enabled:
        cap = ctx.p("cache.range_max_gb")
        cache = RangeCache(default_root(), DEFAULT_MAX_GB if cap is None else float(cap))
        rhash = rush_hash(rush_path, hashes_memo(ctx.outdir))
    if method != "off":
        counts = bound.record(ctx).setdefault("refine_cache", {"hits": 0, "misses": 0})
        log(f"matte: refine {method} over {bound.manifest.id} (matte.refine = {ctx.p('matte.refine', 'off')})")
    width, height = int(stream["width"]), int(stream["height"])
    fallback_lock = threading.Lock()

    def asked(item: tuple) -> tuple[int, int]:
        """The rush frames the engine is asked for: the ones the picture shows."""
        still = held.get(item[1])
        return (still.first, still.end) if still is not None else (item[5], item[6])

    def flags(key: str, s0: int, frames: int) -> tuple[list[bool], list[bool]]:
        still = held.get(key)
        return still.flags(rush, out_fps, offset) if still is not None else _frame_flags(rush, s0, frames, out_fps, offset)

    def request(s0: int, s1: int, stride: int) -> MatteReq:
        return MatteReq(rush=rush_path, f0=s0, f1=s1, fps=out_fps, seed_mask=None, stride=stride, tail_clone=tail_clone)

    def warn_fallback(backend: str, why: str = "") -> None:
        if ctx.p("matte.params.edge") == "best":
            ctx.events.notice(
                "warning",
                f"Running the matte locally on {backend}. Best edge may take longer here." + (f" {why}" if why else ""),
            )
            return
        frames = sum(item[3].frames for item in runnable)
        minutes = frames / 0.17 / 60  # observed CPU throughput on a 4K interview
        estimate = f"{math.ceil(minutes)} min" if minutes < 120 else f"{minutes / 60:.1f} hours"
        ctx.events.notice(
            "warning",
            f"Running the matte locally on {backend}. Estimated CPU time for {frames} frames at 0.17 frames/s is {estimate}."
            + (f" The worker was not used: {why}" if why else ""),
        )

    def has_remote_work(active: BoundEngine) -> bool:
        return active.manifest.unit == "range" and any(
            run_range(active, request(*asked(item), item[10]), ctx, cache_only=True) is not None for item in runnable
        )

    def check_dropouts(key: str, s0: int, alphas: _DropoutWindow, rec: dict) -> None:
        measured = alphas.finish()
        repairs = alphas.repairs
        if repairs:
            path = out_dir / f"{key}.mkv"
            frames = rec["frames"]
            _repair_dropouts(path, repairs, out_fps, frames)
            static, face = flags(key, s0, frames)
            alphas = _DropoutWindow(rush_path, s0, out_fps, tail_clone, repair=False, held=held.get(key))
            stats, _ = _alpha_stats_samples(path, static, face, small=alphas)
            rec.update(stats)
            measured = alphas.finish()
        rec.update(measured)
        rec["repaired_dropouts"] = sorted(repairs)  # audit: frames the finished-matte scan repaired

    def report_dropouts(key: str, rec: dict) -> None:
        if indices := rec.get("repaired_dropouts"):
            log(f"matte: piece {key} repaired {len(indices)} dropout frame(s) after the finished-matte scan: {indices}")
            ctx.events.notice("notice", f"matte: piece {key} had a dropout on frame(s) {indices}, put back after the scan")
        for d in rec.get("dropouts", []):
            log(f"matte: piece {key} frame {d['frame']} lost {100 * d['share']:.1f} % of the frame the camera still shows")

    frame_pool = ThreadPoolExecutor(ctx.compute_threads(), thread_name_prefix="rushes-matte")

    def run_all(active: BoundEngine) -> None:
        nonlocal counts, foreground_record
        recs.clear()
        foreground_record = None
        foreground_samples: list[np.ndarray] = []
        sample_plan = _foreground_sample_plan(work) if foreground_enabled else {}
        if method != "off":
            counts = active.record(ctx).setdefault("refine_cache", {"hits": 0, "misses": 0})
        client = getattr(active.engine, "client", None) if active.backend.startswith("remote:") else None
        cancel_remote = getattr(active.engine, "cancel_all", None) or (client.cancel_all if client is not None else None)
        best = ctx.p("matte.params.edge") == "best"
        if best and active.manifest.id != "matte/birefnet":
            raise EngineError("bad_input", "Best edge needs BiRefNet.", fix="You can choose BiRefNet or use Standard.")
        # Best edge needs the model again during finishing. A processor-only job has no model.
        there = Processors.of(ctx, "matte_finish/tiles", rush_path, total) if client is not None and not best else None
        if there is not None and cancel_remote is not None:
            stop_model, stop_there = cancel_remote, there.stop

            def cancel_remote() -> None:
                stop_model()
                stop_there()

        cancel_hooks = None
        if cancel_remote is not None:
            cancel_hooks = ctx._shared.setdefault("cancel_hooks", set())
            cancel_hooks.add(cancel_remote)
        # pieces for each worker (one on its GPU, one arriving), and one prepared here meanwhile
        ahead = PIPELINE_AHEAD * max(1, getattr(active.engine, "lanes", 1)) + (1 if PIPELINE_AHEAD else 0)
        executor = (
            ThreadPoolExecutor(1 + ahead + (there.places if there is not None else 0), thread_name_prefix="rushes-matte-piece")
            if client
            else None
        )
        futures: dict[int, Future] = {}
        active_ranges: set[tuple[int, int]] = set()
        submit_at = 0
        failed = threading.Event()
        in_work = 1 + ahead + (there.places if there is not None else 0)  # a piece finished there holds no memory here
        room = _Room(lambda: _pipeline_budget(1 + ahead, width, height), lambda: failed.is_set() or run_cancelled(ctx), there)
        splits = getattr(getattr(active.engine, "inner", None), "remote_split", None) is not None
        # what each computer still has before it: a slower one takes a piece only while there is enough (`engines.lanes`)
        coming = Outlook({item[0]: item[3].frames for item in runnable})
        unfinished = Outlook({item[0]: item[3].frames for item in runnable})
        if callable(expect := getattr(active.engine, "expect", None)):
            expect(coming.left)
        if there is not None:
            there.board.ahead = unfinished.left
        failure_lock = threading.Lock()
        fallback_errors: list[EngineError] = []
        overlap = math.ceil(active.manifest.overlap_s * out_fps - 1e-9)

        def run_piece(item):  # noqa: ANN001,ANN202
            ordinal, _key, _piece, p, _raw0, s0, s1, _reason, before_piece, _consumers, stride = item
            if failed.is_set() or run_cancelled(ctx):
                raise KeyboardInterrupt("matte run cancelled before the remote call")
            with ctx.events.stage_thread(ctx.stage):
                with ctx.events.piece(
                    piece=ordinal,
                    pieces=len(work),
                    before=before_piece,
                    frames=p.frames,
                    total=total,
                    t_out0=p.out0,
                    fps=out_fps,
                    kind="matte",
                    source=rush_path,
                    src_t0=s0 / out_fps,
                ):
                    limit = (
                        _pipeline_bytes(PIPELINE_FRAMES if best else p.frames, width, height, overlap)
                        if client is not None
                        else matte_budget()
                    )
                    with contextlib.ExitStack() as hooks:
                        if best and client is None:
                            stops = ctx._shared.setdefault("cancel_hooks", set())
                            token = INFERENCE_HOOKS.set((stops, lambda: run_cancelled(ctx)))
                            hooks.callback(INFERENCE_HOOKS.reset, token)
                        if client is not None and not splits:
                            hooks.enter_context(room.held(ordinal, limit))  # it says nothing of when it holds frames
                        elif client is not None:

                            def finish_place() -> contextlib.AbstractContextManager:
                                unfinished.arrived(ordinal, p.frames)
                                return room.place(ordinal, limit, p.frames)

                            hooks.callback(HOLDS_FRAMES.reset, HOLDS_FRAMES.set(functools.partial(room.held, ordinal, limit)))
                            hooks.callback(FINISH_PLACE.reset, FINISH_PLACE.set(finish_place))
                        if client is not None:
                            hooks.callback(ARRIVED.reset, ARRIVED.set(functools.partial(coming.arrived, ordinal)))
                        with frame_budget(limit, frame_pool):
                            try:
                                return active.run(request(*asked(item), stride), ctx)
                            finally:  # one found in the cache reached no computer
                                coming.arrived(ordinal)
                                unfinished.arrived(ordinal)

        def stop_peers(future: Future) -> None:
            if future.cancelled():
                return
            try:
                error = future.exception()
            except BaseException:
                error = True
            if error is not None:
                if isinstance(error, EngineError) and error.kind in FALLBACK_KINDS and error.fallback:
                    with failure_lock:
                        if not fallback_errors:
                            fallback_errors.append(error)
                failed.set()
                if cancel_remote is not None:
                    cancel_remote()

        def fill() -> None:
            nonlocal submit_at
            if executor is None:
                return
            # a finished piece that waits for its turn holds nothing: a slow computer's early piece never stops the others
            while submit_at < len(runnable) and sum(not f.done() for f in futures.values()) < in_work and not failed.is_set():
                item = runnable[submit_at]
                ordinal, span = item[0], asked(item)
                if futures and span in active_ranges:
                    break
                future = executor.submit(run_piece, item)
                future.add_done_callback(stop_peers)
                futures[ordinal] = future
                active_ranges.add(span)
                submit_at += 1

        # One previous scan and the current one. Only the EDL thread emits
        # notices, records and progress, including across skips and fallback.
        scanners = ThreadPoolExecutor(2, thread_name_prefix="rushes-matte-check") if executor else None
        pending: tuple[tuple, dict, Future] | None = None
        scan_failed = False

        def scan(key: str, s0: int, rec: dict) -> list[np.ndarray]:
            static, face = flags(key, s0, rec["frames"])
            pending_mask = foreground_enabled and "camoverlay" in rec["consumers"]
            small = None if pending_mask else _DropoutWindow(rush_path, s0, out_fps, tail_clone, held=held.get(key))
            stats, sampled = _alpha_stats_samples(out_dir / f"{key}.mkv", static, face, sample_plan.get(key), small)
            rec.update(stats)
            if small is not None:
                check_dropouts(key, s0, small, rec)
            return sampled

        def publish(item: tuple, rec: dict, sampled: list[np.ndarray]) -> None:
            ordinal, key, piece, p, _, s0, _, _, before, _, _ = item
            dst = out_dir / f"{key}.mkv"
            foreground_samples.extend(sampled)
            recs[key] = rec
            report_dropouts(key, rec)
            log(f"matte: piece {key} {p.frames} frames, stability {rec['stability']}, area {rec['area']}")
            m = p.frames // 2 / out_fps
            ctx.events.frame(
                rush_path,
                t=s0 / out_fps + m,
                alpha=dst,
                alpha_t=m,
                kind="matte",
                piece=piece,
                t_out=p.out0 + m,
            )
            done = before + p.frames
            ctx.events.progress(piece=ordinal, pieces=len(work), frames=done, fraction=done / max(1, total))

        def drain() -> None:
            nonlocal pending, scan_failed
            if pending is not None:
                previous, record, future = pending
                pending = None
                # A remote peer can disconnect during cancellation. Its fallback
                # must not replace the check error that stopped the pipeline.
                scan_failed = future.exception() is not None
                publish(previous, record, future.result())

        fill()
        pipeline_ok = False
        try:
            for item in work:
                ordinal, key, piece, p, raw0, s0, s1, reason, before, consumers, stride = item
                dst = out_dir / f"{key}.mkv"
                scope = {"piece": piece, "out": [p.f0, p.f1], "consumers": consumers, "stride": stride}
                if reason:
                    drain()
                    dst.unlink(missing_ok=True)
                    recs[key] = {
                        "engine": None,
                        "backend": None,
                        "fps": out_fps,
                        "frames": p.frames,
                        "src": [raw0, raw0 + p.frames],
                    }
                    recs[key] |= {**scope, "stability": None, "area": None, "skipped": reason}
                    log(f"matte: piece {key} skipped ({reason})")
                    done = before + p.frames
                    ctx.events.progress(piece=ordinal, pieces=len(work), frames=done, fraction=done / max(1, total))
                    continue
                if executor is None:
                    res = run_piece(item)
                else:
                    while True:
                        if failed.is_set():
                            drain()
                        try:
                            res = futures[ordinal].result(timeout=0.2)
                            break
                        except TimeoutError:
                            if run_cancelled(ctx):
                                raise KeyboardInterrupt("matte run cancelled") from None
                            fill()
                        except BaseException:
                            drain()
                            raise
                    futures.pop(ordinal)
                    active_ranges.discard(asked(item))
                    fill()
                r0, r1 = asked(item)
                if int(res.frames) != r1 - r0:
                    raise StageFailed(
                        f"matte: piece {key} has {res.frames} alpha frames; the piece shows {r1 - r0}",
                        detail="A processed clip no longer matches the length of the original.",
                        reportable=True,
                    )
                _link(Path(res.alpha), dst)
                if method != "off":
                    assert cache is not None
                    hit, checks = _refine_piece(ctx, cache, rhash or "", rush_path, r0, r1, out_fps, dst, method, tail_clone)
                    counts["hits" if hit else "misses"] += 1
                if key in held:
                    _spread(dst, held[key].order, out_fps)
                rec = {"engine": active.manifest.id, "backend": active.backend, "fps": out_fps, "frames": p.frames}
                rec |= {**scope, "src": [s0, s1]}
                if best:
                    rec["edge"] = "best"
                if method != "off":
                    rec |= {"refine": method, "refine_area_loss": checks["area_loss"]}
                    rec["refine_blockiness"] = checks["blockiness"]
                if scanners is None:
                    publish(item, rec, scan(key, s0, rec))
                else:
                    checked = scanners.submit(scan, key, s0, rec)
                    checked.add_done_callback(stop_peers)
                    drain()
                    pending = (item, rec, checked)
            drain()
            if foreground_enabled:
                assert cache is not None and rhash is not None
                foreground_frames = _foreground_source_samples(rush_path, work, sample_plan, out_fps, held)
                mask, foreground_record = _foreground_mask_cached(
                    ctx,
                    cache,
                    rhash,
                    n_rush,
                    out_fps,
                    foreground_samples,
                    foreground_frames,
                    active.manifest.id,
                    active.backend,
                )
                fg_counts = active.record(ctx).setdefault("foreground_cache", {"hits": 0, "misses": 0})
                fg_counts["hits" if foreground_record["cache"] == "hit" else "misses"] += 1
                by_key = {str(item[1]): item for item in work}
                for key, rec in recs.items():
                    if rec.get("skipped") or "camoverlay" not in rec.get("consumers", []):
                        continue
                    item = by_key[key]
                    p, s0 = item[3], int(item[5])
                    static, face = flags(key, s0, p.frames)
                    src = out_dir / f"{key}.mkv"
                    tmp = ctx.w("scratch") / f"foreground-{os.getpid()}-{key}.mkv"
                    small = _DropoutWindow(rush_path, s0, out_fps, tail_clone, held=held.get(key))
                    result = _stabilize_foreground(src, tmp, mask, (width, height), out_fps, static, face, small)
                    if result is None:
                        _alpha_stats_samples(src, static, face, small=small)
                        check_dropouts(key, s0, small, rec)
                        report_dropouts(key, rec)
                        continue
                    if result.pop("frames") != p.frames:
                        tmp.unlink(missing_ok=True)
                        raise StageFailed(
                            f"matte: foreground clamp for {key} did not preserve {p.frames} frames",
                            detail="A processed clip no longer matches the length of the original.",
                            reportable=True,
                        )
                    _link(tmp, src)
                    rec.update(result)
                    check_dropouts(key, s0, small, rec)
                    report_dropouts(key, rec)
                log(
                    f"matte: static foreground mask from {foreground_record['samples']} samples, "
                    f"{foreground_record['pixels']} marked pixels ({foreground_record['cache']})"
                )
            if there is not None:
                active.record(ctx)["finished"] = {"here": room.finished["here"], "worker": room.finished["worker"]}
            pipeline_ok = True
        finally:
            if scanners is not None:
                scanners.shutdown(wait=True, cancel_futures=True)
            if executor is not None:
                if not pipeline_ok:
                    failed.set()
                    if cancel_remote is not None:
                        cancel_remote()
                    for future in futures.values():
                        future.cancel()
                executor.shutdown(wait=True, cancel_futures=True)
                if not pipeline_ok and cancel_remote is not None:
                    cancel_remote()
                if cancel_remote is not None and cancel_hooks is not None:
                    cancel_hooks.discard(cancel_remote)
            if not pipeline_ok and not scan_failed and fallback_errors and not run_cancelled(ctx):
                raise fallback_errors[0]

    try:
        if bound.backend.startswith("remote:"):
            remote_bound = copy.copy(bound)
            if isinstance(remote_bound, BoundEngine):
                remote_bound.backends = (bound.backend,)
                remote_bound.local = None
                remote_bound.notices = list(bound.notices)
            try:
                engine = remote_bound.engine
                with engine.keep_alive() if isinstance(engine, RemoteEngine) else contextlib.nullcontext():
                    run_all(remote_bound)
            except EngineError as error:
                if error.kind not in FALLBACK_KINDS or not error.fallback:
                    raise
                if (
                    isinstance(error, WorkerDisconnected)
                    and ctx.p("hardware.remote_busy", "wait") != "fallback"
                    and has_remote_work(remote_bound)
                ):
                    stopped = EngineError(
                        "unavailable",
                        "The matte worker is unreachable, but some finished work is saved.",
                        fix="Start the worker and run again to continue from the saved pieces.",
                        stage=ctx.stage,
                    )
                    stopped.fallback = False
                    raise stopped from error
                with fallback_lock:
                    local = bound.local or ctx.engines.select("matte", remote="off")
                    stage_rec = bound.record(ctx)
                    stage_rec.clear()  # completed peers are discarded; the finished record names one backend only
                    dest = f"{local.manifest.id}:{local.backend}"
                    fallback = {"from": f"{bound.manifest.id}:{bound.backend}", "to": dest, "kind": error.kind}
                    if isinstance(error, ProviderCreationError):
                        fallback["error"] = error.message
                    stage_rec["fallbacks"] = [fallback]
                    notice = error.renotice(local.manifest.id, local.backend) if error.renotice is not None else error.notice
                    if notice is not None:
                        stage_rec["notices"] = [{**notice, "to": dest}]
                    log(
                        f"{bound.manifest.id}: {error.kind} on {bound.backend} ({error.message}); "
                        f"re-running every matte piece with {local.manifest.id} on {local.backend}"
                    )
                    ctx.events.set_lane(device_label(local.engine, local.backend))
                    warn_fallback(local.backend, error.message)
                    bound = local
                    run_all(bound)
        else:
            if any(n["kind"] in ("remote_busy", "remote_unused") for n in getattr(bound, "notices", ())):
                ctx.events.set_lane(device_label(bound.engine, bound.backend))  # planned on the worker, computed here
                warn_fallback(bound.backend)
            run_all(bound)
    finally:
        frame_pool.shutdown(wait=True, cancel_futures=True)
        release_models()  # ONNX sessions are big (several GB on CPU): not kept past the stage
    if cache is not None:
        cache.gc()
    for f in out_dir.glob("*.mkv"):
        if f.stem == "foreground" and foreground_record is not None:
            continue
        if f.stem not in recs or recs[f.stem].get("skipped"):
            f.unlink(missing_ok=True)
    doc = {
        "rush": rush_path.name,
        "role": role,
        "engine": bound.manifest.id,
        "version": bound.manifest.version,
        "reason": None,
        "face_track": face_track,
        "scope_version": 1,
        "stride": ctx.p("matte.stride", "auto"),
    }
    if foreground_record is not None:
        doc["foreground"] = foreground_record
    doc["pieces"] = recs
    write_artifact(ctx.w("matte.json"), "matte", doc)
    done = sum(1 for r in recs.values() if not r.get("skipped"))
    log(f"matte: {done}/{len(recs)} piece(s) matted with {bound.manifest.id}")
