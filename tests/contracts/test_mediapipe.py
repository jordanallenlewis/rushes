"""Capture MediaPipe task creation without installing MediaPipe or fetching weights."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from rushes import compute, contracts, models, sync_probe
from rushes.engines import face, matte_mediapipe
from rushes.engines.matte import MatteReq
from rushes.engines.ports import EngineCtx
from rushes.stages import skin
from rushes.thumbs import assemble, compositor, pick


@pytest.fixture
def vision(monkeypatch):
    tasks = MagicMock()
    tasks.RunningMode.VIDEO = "VIDEO"
    for task in ("FaceDetector", "FaceLandmarker", "ImageSegmenter"):
        setattr(tasks, task + "Options", dict)
    python = SimpleNamespace(BaseOptions=dict, vision=tasks)
    monkeypatch.setitem(sys.modules, "mediapipe", MagicMock())
    monkeypatch.setitem(sys.modules, "mediapipe.tasks.python", python)
    monkeypatch.setitem(sys.modules, "mediapipe.tasks.python.core.base_options", python)
    for module in (face, matte_mediapipe, pick, assemble, compositor):
        monkeypatch.setattr(module, "mediapipe_available", lambda: True)
    monkeypatch.setattr(models, "model_path", Path)
    return tasks


def check_options(task, key, **params):
    task.create_from_options.assert_called_once()
    (got,) = task.create_from_options.call_args.args
    want = contracts.invocation("mediapipe")[key]
    expected = {k: params[v[1:]] if isinstance(v, str) and v.startswith("$") else v for k, v in want.items()}
    assert got == expected
    for option in expected:
        mutated = got.copy()
        del mutated[option]
        assert contracts.kwarg_mismatches(mutated, expected) == [f"{option}: missing (contract: {expected[option]!r})"]


def test_face_detector(vision, tmp_path, monkeypatch):
    monkeypatch.setattr(face, "_write_rows", lambda *a, **kw: None)
    params = {"min_score": 0.61, "nms": 0.32}
    ctx = EngineCtx("cpu", tmp_path, params, log=lambda s: None)
    face.mediapipe.fn(face.FaceReq(Path("clip"), 25, 640), ctx)
    check_options(vision.FaceDetector, "detector", **params)


@pytest.mark.parametrize("model", ["selfie", "multiclass"])
def test_matte_segmenter(vision, tmp_path, monkeypatch, model):
    monkeypatch.setattr(matte_mediapipe, "run_matte", lambda *a, **kw: None)
    ctx = EngineCtx("cpu", tmp_path, {"mediapipe_model": model}, log=lambda s: None)
    matte_mediapipe.mediapipe_matte.fn(MatteReq(Path("clip"), 0, 1, 25), ctx)
    check_options(vision.ImageSegmenter, "segmenter", model={"model_asset_path": matte_mediapipe.MODELS[model]})


@pytest.mark.parametrize("count", [1, 3])
def test_matte_segmenter_count(vision, tmp_path, monkeypatch, count):
    monkeypatch.setattr(compute, "available_cores", lambda: 9)
    monkeypatch.setattr(matte_mediapipe, "run_matte", lambda req, ctx, model, **kw: model.parallel)
    ctx = EngineCtx("cpu", tmp_path, {}, log=lambda s: None, threads=3 * count)
    assert matte_mediapipe.mediapipe_matte.fn(MatteReq(Path("clip"), 0, 1, 25), ctx) == count
    assert vision.ImageSegmenter.create_from_options.call_count == count


def test_bare_skin_segmenter(vision, monkeypatch):
    monkeypatch.setattr(matte_mediapipe, "unavailable_reason", lambda: "")
    monkeypatch.setattr(matte_mediapipe, "_model", lambda name: Path(name))
    assert matte_mediapipe.bare_skin([]) == []
    check_options(vision.ImageSegmenter, "segmenter", model={"model_asset_path": "multiclass"})


def test_skin_tasks(vision):
    skin._Segmenter(Path("segmenter"))
    check_options(vision.ImageSegmenter, "segmenter", model={"model_asset_path": "segmenter"})
    skin._Landmarker(Path("landmarker"))
    check_options(vision.FaceLandmarker, "skin", model={"model_asset_path": "landmarker"})


def test_sync_landmarker(vision):
    sync_probe._jaw_open(np.empty((0, 2, 2, 3), np.uint8), Path("sync"))
    check_options(vision.FaceLandmarker, "sync", model={"model_asset_path": "sync"})


def test_expression_landmarker(vision):
    pick._landmarker_measure()
    check_options(vision.FaceLandmarker, "expression")


@pytest.mark.parametrize("detect", [assemble.detect_landmarks, compositor._face_zone])
def test_thumbnail_landmarker(vision, detect):
    detector = vision.FaceLandmarker.create_from_options.return_value.__enter__.return_value
    detector.detect.return_value.face_landmarks = []
    detect(np.zeros((2, 2, 3), np.uint8))
    check_options(vision.FaceLandmarker, "thumbnail")
