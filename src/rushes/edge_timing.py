"""The extra work of Best edge, measured on this computer while making the video.

Invariants:
- Compare only complete local passes with matching settings. Test: tests/test_setup_downloads.py::test_edge_speed_compares_only_completed_local_runs_with_matching_settings
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from .engines import lanes

if TYPE_CHECKING:
    from .engines import EngineCtx
    from .engines.matte import MatteReq


def record(ctx: EngineCtx, req: MatteReq, width: int, height: int, frames: int, wall: float, extra: float | None) -> None:
    """Time the whole pass per frame, including decode and encode. Benchmarks and stills do not count."""
    from .engines.matte import OVERLAP_S  # noqa: PLC0415
    from .engines.matte_birefnet import BEST_EDGE_VERSION, MODELS, PARAMS  # noqa: PLC0415

    model = ctx.params.get("model")
    # run_range pads the end by half a second. Only that padding can be missing at the end of a recording.
    pad = math.ceil(OVERLAP_S * req.fps - 1e-9)
    requested = req.f1 - req.f0
    if (
        ctx.take is None
        or ctx.backend.startswith("remote:")
        or ctx.infer_lock is not None
        or model not in MODELS
        or frames <= max(1, req.temporal_reset)
        or not requested - pad <= frames <= requested
        or ctx.cancelled()
    ):
        return
    base = f"matte-edge/{BEST_EDGE_VERSION}:{model}:{ctx.backend}"
    settings = (ctx.params.get(k, spec["default"]) for k, spec in PARAMS.items() if k not in ("model", "edge"))
    key = f"{base}:{width}x{height}:{req.stride}:{ctx.threads}:" + ":".join(map(str, settings))
    best = ctx.params.get("edge") == "best"
    elapsed = wall / frames
    lanes.learn(lanes.HERE, key + (":best" if best else ":standard"), elapsed)
    if best and extra:
        lanes.learn(lanes.HERE, base + ":extra", extra / frames)
    other = lanes.known(lanes.HERE, key + (":standard" if best else ":best"))
    if other and elapsed > 0:
        lanes.learn(lanes.HERE, base + ":ratio", elapsed / other if best else other / elapsed)


def advice(option: dict, cards: dict) -> dict:
    """Only a local BiRefNet option that already fits the selected device reaches here."""
    from .engines.matte_birefnet import AUTO_HR_VRAM_GB, AUTO_PORTRAIT_VRAM_GB, BEST_EDGE_VERSION  # noqa: PLC0415

    model, backend = option["variant"], option["backend"]
    total = (cards.get(backend, {}).get("total") or 0) / (1 << 30)
    needed = AUTO_HR_VRAM_GB if model == "hr-matting" else AUTO_PORTRAIT_VRAM_GB
    base = f"matte-edge/{BEST_EDGE_VERSION}:{model}:{backend}"
    return {
        "suggest": backend != "cpu" and not option["busy"] and total >= needed,
        "ratio": lanes.known(lanes.HERE, base + ":ratio"),
        "extra": lanes.known(lanes.HERE, base + ":extra"),
    }
