"""``matte_finish/tiles``: the second half of a remote matte piece, on the paired computer's processor.

A worker's GPU returns a small alpha; lifting it onto the full-size frames, smoothing, feathering and encoding it is
processor work, about a second of it per 4K frame, and it was all done on the computer the project is on while the worker's
processor stood idle. This engine runs that half (`rushes.engines.matte.finish_low`) where it is asked to: the worker
decodes the same frames from the rush, which skin retouch and background blur send there anyway.

The same code runs on both sides, so the alphas agree within the tolerance `rushes.picture.alpha.MattePost` has between
two processors (one 16-bit level) and share their range-cache entry; the rest of the run cannot tell them apart.

Invariants:
- A piece finished by the worker's processor equals one finished here within one 16-bit level. Test: tests/test_matte_finish.py::test_a_piece_finished_there_is_the_piece_finished_here
- Pieces go there only while this computer is finishing another one. Test: tests/test_matte_finish.py::test_the_first_piece_is_finished_here_and_the_next_one_there
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from pathlib import Path

from ..util import fhash
from .matte import TAIL_CLONE, MatteReq, MatteRes, finish_low
from .ports import EngineCtx, Port

FAMILY = "matte_finish"
_PIXELS = ("engines.matte", "engines.matte_finish", "picture.alpha", "picture.dropout", "picture.pockets", "picture.strands")


@dataclass(frozen=True)
class MatteFinishReq:
    """``low``: the low-resolution 16-bit alpha of frames ``f0 .. f1`` of ``rush`` at ``fps``, as `MatteReq` counts them."""

    rush: Path
    low: Path
    f0: int
    f1: int
    fps: float
    work_width: int
    temporal: float
    tail_clone: int = TAIL_CLONE
    temporal_reset: int = 0


FINISH: Port[MatteFinishReq, MatteRes] = Port(FAMILY, core=False, result=MatteRes)


def _version() -> str:
    specs = [importlib.util.find_spec(f"rushes.{m}") for m in _PIXELS]
    return fhash([s.origin for s in specs if s is not None and s.origin])[:12]


@FINISH.engine("matte_finish/tiles", licence="Apache-2.0", backends=("cpu",), params={}, mem_gb=3.0, version=_version())
def finish(req: MatteFinishReq, ctx: EngineCtx) -> MatteRes:
    whole = MatteReq(req.rush, req.f0, req.f1, req.fps, tail_clone=int(req.tail_clone), temporal_reset=int(req.temporal_reset))
    return finish_low(whole, ctx, Path(req.low), int(req.work_width), float(req.temporal))


finish.processor = True  # type: ignore[attr-defined]  # a worker runs it beside its GPU's jobs, not in their queue
