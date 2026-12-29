"""Fixed trials for picture models and sound recognition, run in the offline trial process.

Load once. Each pass decodes the bundled take and checks the output of the chosen model.
The take shows no person, so we call detectors and segmenters directly, even on an empty scene.

Invariants:
- Process every frame on every pass. Test: tests/test_sample_picture.py::test_detect_even_without_a_person
- A missing or invalid mask blocks a result. Test: tests/test_sample_picture.py::test_mask_required_for_each_frame
- Sound recognition scores the whole ten-second window. Test: tests/test_sample_picture.py::test_sound_uses_a_whole_window
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import numpy as np

from . import hardware, model_choices, models
from .engines import EngineCtx, audiotag, depth, face, matte, matte_birefnet, matte_mediapipe
from .mediapipe_runtime import mediapipe_available, model_option
from .serve import spec

Trial = tuple[Callable[[], None], str, float | None]
CheckFrame = Callable[[np.ndarray, int], None]
SIZE = (640, 360)


def _probabilities(values: np.ndarray, shape: tuple[int, ...]) -> None:
    if values.shape != shape or not np.all((values >= 0) & (values <= 1)):
        raise ValueError("The model returned an invalid result.")


def _box(box: list[float]) -> None:
    if len(box) != 5 or not np.isfinite(box).all() or min(box[2:4]) <= 0 or not 0 <= box[4] <= 1:
        raise ValueError("The model returned an invalid face.")


def _mediapipe(m: model_choices.Model, path: Path, backend: str) -> CheckFrame:
    if backend != "cpu" or not mediapipe_available():
        raise ValueError("MediaPipe cannot run here.")
    if m.job == "landmarks":
        from .stages.skin import _Landmarker

        tracker = _Landmarker(path)

        def landmarks(rgb: np.ndarray, ms: int) -> None:
            points = tracker.detect(rgb, ms)
            if points is not None and (points.shape != (478, 2) or not np.isfinite(points).all()):
                raise ValueError("The model returned invalid face positions.")

        return landmarks

    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision

    base = BaseOptions(**model_option(path))

    def image(rgb: np.ndarray):
        return mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))

    if m.engine == "face/mediapipe":
        detector = vision.FaceDetector.create_from_options(
            vision.FaceDetectorOptions(base_options=base, min_detection_confidence=0.6, min_suppression_threshold=0.3)
        )

        def detect(rgb: np.ndarray, ms: int) -> None:
            for d in detector.detect(image(rgb)).detections:
                b = d.bounding_box
                _box([b.origin_x, b.origin_y, b.width, b.height, d.categories[0].score])

        return detect

    if m.engine != "matte/mediapipe" or m.variant not in matte_mediapipe.MODELS:
        raise ValueError("This model has no sample test.")
    segmenter = vision.ImageSegmenter.create_from_options(
        vision.ImageSegmenterOptions(base_options=base, output_confidence_masks=True, output_category_mask=False)
    )

    def segment(rgb: np.ndarray, ms: int) -> None:
        result = segmenter.segment(image(rgb))
        first = np.asarray(result.confidence_masks[0].numpy_view(), np.float32).squeeze()
        _probabilities(first, rgb.shape[:2])
        alpha = matte_mediapipe.levels(1.0 - first if m.variant == "multiclass" else first)
        _probabilities(alpha, rgb.shape[:2])

    return segment


def _frame_check(m: model_choices.Model, path: Path, backend: str, threads: int) -> CheckFrame:
    if m.module == "mediapipe":
        return _mediapipe(m, path, backend)
    if m.engine == "face/yunet" and backend == "cpu":
        detector = face._yunet_session(str(path), backend)

        def detect(rgb: np.ndarray, ms: int) -> None:
            for box, _ in face.yunet_detect(detector, rgb, 0.6, 0.3):
                _box(box)

        return detect
    if m.engine == "matte/birefnet":
        precision = "fp16" if backend == "cuda" else "fp32"
        session = matte_birefnet._session(str(path), backend, threads, precision)
        infer, side = matte_birefnet.birefnet_infer(session, matte_birefnet.INPUT_SIZE[m.variant])

        def segment(rgb: np.ndarray, ms: int) -> None:
            _probabilities(infer(rgb), (side, side))
            # Conversion or the first inference can fall back to another precision.
            if precision == "fp16" and not (
                isinstance(session, matte_birefnet._GuardedFp16Session) and session._fp16 is not None
            ):
                raise ValueError("The model could not run at the selected precision.")

        return segment
    raise ValueError("This model cannot run here.")


def _label(count: int, size: tuple[int, int], fps: int) -> str:
    frames = "1 frame" if count == 1 else f"{count} frames"
    return f"Rushes tested {frames} at {size[0]} × {size[1]} and {fps} frames per second."


def _depth(path: Path, backend: str, threads: int, scratch: Path) -> Trial:
    from .compute import thread_count

    req = depth.DepthReq(spec.example_source() / "take.mp4", 0, depth.WINDOW, 30, tail_clone=0)
    ctx = EngineCtx(backend, scratch, {"vda_short_side": 280}, lambda _: None, threads=threads)
    size = depth.model_size(SIZE, 280)
    depth._session(str(path), backend, thread_count(threads))

    def run() -> None:
        result = depth.vda_small.run(req, ctx)
        if result.depth is None or result.frames != depth.WINDOW:
            raise ValueError("The model did not return all the distance maps.")
        count = 0
        for frame in depth.read_depth(result.depth, threads_=threads):
            _probabilities(frame, size[::-1])
            count += 1
        if count != depth.WINDOW:
            raise ValueError("The distance maps could not all be read.")

    return run, _label(depth.WINDOW, size, 30), depth.WINDOW / 30


def _sounds(path: Path, backend: str, threads: int, scratch: Path) -> Trial:
    from .sample_audio import clip

    names = json.loads((path / "config.json").read_text(encoding="utf-8"))["id2label"]
    labels = [names[str(i)] for i in range(len(names))]
    session = hardware.ort_session(path / "model.onnx", [backend], threads=threads)
    name = session.get_inputs()[0].name

    def scores(batch: np.ndarray) -> np.ndarray:
        values = session.run(None, {name: batch})[0]
        _probabilities(values, (1, len(labels)))
        return values

    def run() -> None:
        samples = audiotag.mono16k(clip(scratch, audiotag.SR))
        if samples.shape != (audiotag.WINDOW,) or not np.isfinite(samples).all():
            raise ValueError("The sample sound could not be read.")
        classes = audiotag.scores(samples, scores, labels)
        if not classes or not all(classes):
            raise ValueError("The model did not return any sound names.")

    return run, "Rushes tested 10 seconds of sound at 16,000 samples per second.", 10.0


def prepare(m: model_choices.Model, backend: str, threads: int, scratch: Path) -> Trial:
    """Return a repeatable pass, its workload and the duration to scale to one minute (None for a still)."""
    if m not in model_choices.catalogue() or threads < 1:
        raise ValueError("The model or its settings have changed.")
    path = models.model_path(m.model)
    if m.engine == "audiotag/ced-base":
        return _sounds(path, backend, threads, scratch)
    if m.engine == "depth/vda-small":
        return _depth(path, backend, threads, scratch)

    check = _frame_check(m, path, backend, threads)
    count, fps = {"face": (4, 5), "landmarks": (4, 5), "matte": (2, 30), "thumbnail": (1, 30)}[m.job]
    source = spec.example_source() / "take.mp4"

    def run() -> None:
        seen = 0
        for rgb in matte.decode_range(source, 0, count, fps, threads, tail_clone=0):
            if rgb.shape != (*SIZE[::-1], 3):
                raise ValueError("The sample picture has the wrong size.")
            check(rgb, round(1000 * seen / fps))
            seen += 1
        if seen != count:
            raise ValueError("The sample did not contain all the frames.")

    return run, _label(count, SIZE, fps), None if m.job == "thumbnail" else count / fps
