"""``matte/mediapipe``: the MediaPipe selfie segmenters (Apache-2.0), plus the Rushes temporal alpha filter.

Fast on CPU; good enough for a small corner **Cam overlay**, softer than BiRefNet at hair. ``mediapipe_model``:
``multiclass`` (default; 256 px, hair is its own class, so person = 1 - background) or ``selfie`` (the small
single-class segmenter). Frames go in at ``INFER_WIDTH`` px wide; the confidence mask comes back at that size and
`rushes.engines.matte.run_matte` lifts it onto the full-resolution luma. Needs the ``matte`` extra (mediapipe) and its
model (``rushes models fetch mediapipe-selfie-multiclass`` / ``mediapipe-selfie-segmenter``).

Invariants:
- Map confidence at or below 0.12 to zero and at or above 0.88 to one. Test: tests/test_matte.py::test_mediapipe_confidence_floor_is_removed
- Repeating a selfie segmentation request on CPU produces identical alpha frames. Test: tests/test_matte.py::test_mediapipe_selfie_variant
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import numpy as np

from ..mediapipe_runtime import mediapipe_available, model_option
from .matte import MATTE, OVERLAP_S, TEMPORAL, MatteReq, MatteRes, Model, low_size, run_matte
from .ports import EngineCtx, EngineError

MODELS = {"multiclass": "mediapipe-selfie-multiclass", "selfie": "mediapipe-selfie-segmenter"}
_SHA = {"multiclass": "c6748b1253a9", "selfie": "191ac9529ae5"}
INFER_WIDTH = 640  # frames are downscaled to this before the segmenter (it works at 256 px internally)
SEGMENTERS = 3  # compatibility floor; run-time sizing uses the host CPU budget
# Confidence levels: the multiclass segmenter leaves about 0.08 "person" on plain background everywhere (measured on
# the benchmark clip) and about 0.98 inside the subject, so its confidence is stretched from [LO, HI] to [0, 1];
# otherwise every composite keeps 8 % of the old background.
LEVEL_LO, LEVEL_HI = 0.12, 0.88


def levels(p: np.ndarray) -> np.ndarray:
    """Segmenter confidence -> alpha: [LEVEL_LO, LEVEL_HI] stretched to [0, 1], clipped."""
    return np.clip((np.asarray(p, np.float32) - LEVEL_LO) / (LEVEL_HI - LEVEL_LO), 0.0, 1.0)


PARAMS = {
    "mediapipe_model": {
        "type": "string",
        "enum": list(MODELS),
        "default": "multiclass",
        "description": "matte/mediapipe segmenter: multiclass (hair is its own class; person = 1 - background) or "
        "selfie (smaller, single class).",
    },
    **TEMPORAL,
}


def _model(name: str) -> Path:
    from ..models import model_path  # noqa: PLC0415

    mid = MODELS[name]
    try:
        return model_path(mid)
    except Exception as e:  # noqa: BLE001 - missing_tool and registry problems alike
        raise EngineError("unavailable", f"model {mid} is not downloaded", fix=f"rushes models fetch {mid}") from e


BARE_SKIN, FACE_SKIN = 2, 3  # the multiclass segmenter's classes for hands, arms and neck, and for the face


def bare_skin(frames: Iterable[np.ndarray]) -> list[np.ndarray] | None:
    """Where RGB frames show hands, arms or a neck: a mask per frame, at most ``INFER_WIDTH`` wide. None where the
    segmenter or its model is not installed."""
    got = skin(frames)
    return None if got is None else [hands for hands, _ in got]


def skin(frames: Iterable[np.ndarray], workers: int = 1) -> list[tuple[np.ndarray, np.ndarray]] | None:
    """`bare_skin` and, beside it, where the skin of a face is: a face too small or too turned for a face finder is
    still seen here. ``workers``: how many frames at a time."""
    if unavailable_reason():
        return None
    import mediapipe as mp  # noqa: PLC0415 - optional extra
    from mediapipe.tasks.python import BaseOptions, vision  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    opts = vision.ImageSegmenterOptions(
        base_options=BaseOptions(**model_option(_model("multiclass"))), output_confidence_masks=True, output_category_mask=False
    )
    import queue  # noqa: PLC0415
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415
    from contextlib import ExitStack  # noqa: PLC0415

    with ExitStack() as stack:
        free: queue.Queue = queue.Queue()
        for _ in range(max(1, workers)):
            free.put(stack.enter_context(vision.ImageSegmenter.create_from_options(opts)))

        def one(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            size = low_size((rgb.shape[1], rgb.shape[0]), INFER_WIDTH)
            small = np.asarray(Image.fromarray(rgb).resize(size, Image.BILINEAR))
            seg = free.get()
            try:
                found = seg.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(small))).confidence_masks
                hands, face = (
                    np.asarray(found[k].numpy_view(), np.float32).reshape(small.shape[:2]) > 0.5 for k in (BARE_SKIN, FACE_SKIN)
                )
            finally:
                free.put(seg)
            return hands, face

        with ThreadPoolExecutor(max(1, workers)) as pool:
            return list(pool.map(one, frames))


def unavailable_reason(model: str = "multiclass") -> str:
    """Why ``matte/mediapipe`` with ``model`` cannot run here (with the fix), or ""."""
    if not mediapipe_available():
        return "matte/mediapipe needs mediapipe<0.10.34: install the matte extra (pip install 'rushes[matte]')"
    try:
        _model(model)
    except EngineError as e:
        return f"matte/mediapipe needs its model: {e.fix}"
    return ""


@MATTE.engine(
    "matte/mediapipe",
    licence="Apache-2.0",
    backends=("cpu",),
    params=PARAMS,
    unit="range",
    overlap_s=OVERLAP_S,
    weights=tuple(f"{MODELS[k]}:{v}" for k, v in _SHA.items()),
    mem_gb=1.0,  # measured peak 0.5 GB at 1080p
)
def mediapipe_matte(req: MatteReq, ctx: EngineCtx) -> MatteRes:
    if not mediapipe_available():
        raise EngineError("unavailable", "requires mediapipe<0.10.34")
    import mediapipe as mp  # noqa: PLC0415 - optional extra
    from mediapipe.tasks.python import BaseOptions, vision  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    name = str(ctx.params.get("mediapipe_model") or "multiclass")
    if name not in MODELS:
        raise EngineError("bad_input", f"matte/mediapipe: unknown mediapipe_model {name!r}; one of {', '.join(MODELS)}")
    opts = vision.ImageSegmenterOptions(
        base_options=BaseOptions(**model_option(_model(name))),
        output_confidence_masks=True,
        output_category_mask=False,
    )
    # The segmenter runs one frame at a time on one core (about 70 ms a frame at 640 px on the benchmark box): a few
    # instances, each used by one thread at a time, keep a 4K piece at speed. IMAGE mode keeps no state between frames,
    # so which instance segments a frame never changes its result.
    import queue  # noqa: PLC0415
    from contextlib import ExitStack  # noqa: PLC0415
    from dataclasses import replace  # noqa: PLC0415

    with ExitStack() as stack:
        from ..compute import split, thread_count  # noqa: PLC0415

        parallel, pipeline_threads = split((1, 2), total=thread_count(ctx.threads))
        free: queue.Queue = queue.Queue()
        for _ in range(parallel):
            free.put(stack.enter_context(vision.ImageSegmenter.create_from_options(opts)))

        def infer(rgb: np.ndarray) -> np.ndarray:
            H, W = rgb.shape[:2]
            w = min(W, INFER_WIDTH)
            small = rgb if w == W else np.asarray(Image.fromarray(rgb).resize((w, max(2, round(H * w / W))), Image.BILINEAR))
            seg = free.get()
            try:
                res = seg.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(small)))
                first = np.asarray(res.confidence_masks[0].numpy_view(), np.float32).reshape(small.shape[:2])
            finally:
                free.put(seg)
            # multiclass: 0 background, 1 hair, 2 body skin, 3 face skin, 4 clothes, 5 others -> person = 1 - background
            return levels(1.0 - first if name == "multiclass" else first)

        model = Model(run=infer, parallel=parallel)
        pipeline_ctx = replace(ctx, threads=pipeline_threads)
        return run_matte(req, pipeline_ctx, model, work_width=INFER_WIDTH, in_size=lambda w, h: low_size((w, h), INFER_WIDTH))


@mediapipe_matte.prober
def _probe(backend: str) -> bool:
    return backend == "cpu" and mediapipe_available()


@mediapipe_matte.models
def _required_models(params: dict, backend: str) -> tuple[str, ...]:
    return (MODELS[str(params.get("mediapipe_model") or "multiclass")],)
