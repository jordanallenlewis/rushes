"""``qa_alpha/screen``: which frames of a stored matte cannot fail the check for holes, on any computer's processor.

The check measures every frame of every matte. Most of its time goes into a bound (`rushes.picture.alpha_health.dip_bound`)
that clears a frame from its alpha alone. That bound compares counts of pixels, so it answers the same on every
processor. Only the names of the cleared frames travel back: each frame that could fail, and each of the evenly spaced
ones, is measured on the computer the project is on, with its camera picture.

Invariants:
- A frame that could fail is never cleared. Test: tests/test_qa_alpha.py::test_only_frames_that_cannot_fail_are_cleared
- The check says the same wherever its frames were screened. Test: tests/test_qa_alpha.py::test_the_check_is_the_same_with_and_without_a_paired_device
"""

from __future__ import annotations

import collections
import importlib.util
import itertools
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..util import fhash
from .ports import EngineCtx, EngineError, Port

FAMILY = "qa_alpha"
_CODE = ("engines.matte", "engines.qa_alpha", "picture.alpha_health")


@dataclass(frozen=True)
class QaAlphaReq:
    """Frames ``f0 .. f1`` of the stored matte ``alpha``. ``visible``: per frame the crops ``[x, y, w, h]`` that are shown,
    or None for the whole frame."""

    alpha: Path
    f0: int
    f1: int
    visible: list


@dataclass(frozen=True)
class QaAlphaRes:
    clear: list[int]  # frames of the file that need no measurement


SCREEN: Port[QaAlphaReq, QaAlphaRes] = Port(FAMILY, core=False, result=QaAlphaRes)


def shown(crops: Sequence | None, shape: tuple[int, int]) -> np.ndarray | None:
    """The mask of the pixels some consumer shows; None: check the full frame."""
    if crops is None:
        return None
    mask = np.zeros(shape, bool)
    for x, y, width, height in crops:
        mask[y : y + height, x : x + width] = True
    return mask


def _version() -> str:
    specs = [importlib.util.find_spec(f"rushes.{m}") for m in _CODE]
    return fhash([s.origin for s in specs if s is not None and s.origin])[:12]


@SCREEN.engine("qa_alpha/screen", licence="Apache-2.0", backends=("cpu",), params={}, mem_gb=2.0, version=_version())
def screen(req: QaAlphaReq, ctx: EngineCtx) -> QaAlphaRes:
    from ..picture.alpha_health import DIP_FRACTION_LIMIT, dip_bound  # noqa: PLC0415
    from .matte import read_alpha  # noqa: PLC0415

    f0, f1 = int(req.f0), int(req.f1)
    if not 0 <= f0 < f1 or len(req.visible) != f1 - f0:
        raise EngineError("bad_input", "qa_alpha/screen: the frame range and the shown areas do not match")

    def clears(frame: np.ndarray, crops: Sequence | None) -> bool:
        alpha = frame.astype(np.float32) / np.float32(65535)
        return dip_bound(alpha, shown(crops, alpha.shape)) <= DIP_FRACTION_LIMIT

    clear: list[int] = []
    waiting: collections.deque = collections.deque()
    workers = max(1, min(6, ctx.threads // 2))

    def collect(left: int) -> None:
        while len(waiting) > left:
            index, job = waiting.popleft()
            if job.result():
                clear.append(index)

    with ThreadPoolExecutor(workers) as pool:
        frames = itertools.islice(read_alpha(Path(req.alpha), raw=True, threads_=ctx.threads), f0, f1)
        for i, frame in enumerate(frames, f0):
            if ctx.cancelled():
                raise EngineError("failed", "cancelled")
            waiting.append((i, pool.submit(clears, frame, req.visible[i - f0])))
            collect(workers)
        collect(0)
    return QaAlphaRes(clear)


screen.processor = True  # type: ignore[attr-defined]  # a worker runs it beside its GPU's jobs, not in their queue
