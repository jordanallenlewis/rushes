"""Run the bundled sample adapters with local doubles for the optional engines."""

import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
import soundfile as sf

from rushes import model_choices, models, sample_audio
from rushes import sample_picture as sample
from rushes.engines import audiotag, depth, face, matte, matte_birefnet
from rushes.stages import skin


def choice(job, variant=""):
    return next(m for m in model_choices.catalogue() if m.job == job and m.variant == variant)


@pytest.fixture
def frames(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "model_path", lambda mid: tmp_path / mid)
    monkeypatch.setattr(sample.spec, "example_source", lambda: tmp_path / "bundled")
    rgb = np.zeros((360, 640, 3), dtype=np.uint8)
    reads = []

    def decode(source, start, stop, fps, threads, *, tail_clone):
        assert source == tmp_path / "bundled" / "take.mp4"
        assert (start, threads, tail_clone) == (0, 1, 0)
        reads.append((stop, fps))
        return iter([rgb] * stop)

    monkeypatch.setattr(matte, "decode_range", decode)
    return reads


def test_detect_even_without_a_person(frames, tmp_path, monkeypatch):
    load = MagicMock()
    infer = MagicMock(return_value=[])
    monkeypatch.setattr(face, "_yunet_session", load)
    monkeypatch.setattr(face, "yunet_detect", infer)
    run, label, seconds = sample.prepare(choice("face"), "cpu", 1, tmp_path)
    load.assert_called_once_with(str(tmp_path / "yunet"), "cpu")
    assert seconds == 4 / 5 and "4 frames at 640 × 360 and 5 frames per second" in label
    assert not frames and not infer.called
    for _ in range(4):
        run()
    assert frames == [(4, 5)] * 4 and infer.call_count == 16 and load.call_count == 1
    infer.return_value = [([10, 12, 40, 30, np.nan], {})]
    with pytest.raises(ValueError, match="invalid face"):
        run()
    monkeypatch.setattr(matte, "decode_range", lambda *a, **k: iter(()))
    with pytest.raises(ValueError, match="all the frames"):
        run()


def test_landmarks_require_a_supported_runtime_and_check_returned_points(frames, tmp_path, monkeypatch):
    tracker = MagicMock()
    tracker.detect.return_value = None
    monkeypatch.setattr(skin, "_Landmarker", lambda path: tracker)
    monkeypatch.setattr(sample, "mediapipe_available", lambda: False)
    with pytest.raises(ValueError, match="MediaPipe"):
        sample.prepare(choice("landmarks"), "cpu", 1, tmp_path)
    monkeypatch.setattr(sample, "mediapipe_available", lambda: True)
    run, _, _ = sample.prepare(choice("landmarks"), "cpu", 1, tmp_path)
    run()
    assert [call.args[1] for call in tracker.detect.call_args_list] == [0, 200, 400, 600]
    tracker.detect.return_value = np.zeros((477, 2))
    with pytest.raises(ValueError, match="face positions"):
        run()


@pytest.mark.parametrize("job,variant", [("face", ""), ("matte", "multiclass"), ("thumbnail", "selfie")])
def test_mediapipe_checks_a_real_result_for_each_frame(job, variant, frames, tmp_path, monkeypatch):
    monkeypatch.setattr(sample, "mediapipe_available", lambda: True)
    vision = MagicMock()
    monkeypatch.setitem(sys.modules, "mediapipe", MagicMock())
    monkeypatch.setitem(sys.modules, "mediapipe.tasks.python", SimpleNamespace(BaseOptions=dict, vision=vision))
    infer = vision.FaceDetector.create_from_options.return_value.detect
    infer.return_value.detections = []
    if variant:
        infer = vision.ImageSegmenter.create_from_options.return_value.segment
        mask = MagicMock()
        infer.return_value.confidence_masks = [mask]
        mask.numpy_view.return_value = np.zeros((360, 640, 1))
    model = next(m for m in model_choices.catalogue() if m.job == job and m.variant == variant and m.module == "mediapipe")
    run, _, _ = sample.prepare(model, "cpu", 1, tmp_path)
    run()
    assert infer.call_count == frames[0][0]
    if variant:
        mask.numpy_view.return_value = np.full((360, 640), np.inf)
        with pytest.raises(ValueError, match="invalid result"):
            run()


@pytest.mark.parametrize("job,count,seconds", [("thumbnail", 1, None), ("matte", 2, 2 / 30)])
def test_mask_required_for_each_frame(job, count, seconds, frames, tmp_path, monkeypatch):
    infer = MagicMock(return_value=np.zeros((4, 4)))
    session = MagicMock()
    monkeypatch.setattr(matte_birefnet, "_session", session)
    monkeypatch.setattr(matte_birefnet, "birefnet_infer", lambda sess, size: (infer, 4))
    run, label, duration = sample.prepare(choice(job, "general-lite"), "cpu", 1, tmp_path)
    session.assert_called_once_with(str(tmp_path / "birefnet-general-lite"), "cpu", 1, "fp32")
    assert f"{count} frame" in label and duration == seconds
    run()
    assert frames == [(count, 30)] and infer.call_count == count
    for invalid in (np.zeros((0, 0)), np.zeros((4, 5)), np.full((4, 4), np.nan), np.full((4, 4), 1.01)):
        infer.return_value = invalid
        with pytest.raises(ValueError, match="invalid result"):
            run()


def test_different_precision_cannot_supply_a_speed_result(frames, tmp_path, monkeypatch):
    monkeypatch.setattr(matte_birefnet, "_session", lambda *args: object())
    monkeypatch.setattr(matte_birefnet, "birefnet_infer", lambda sess, size: (lambda rgb: np.zeros((4, 4)), 4))
    run, _, _ = sample.prepare(choice("matte", "portrait"), "cuda", 1, tmp_path)
    with pytest.raises(ValueError, match="precision"):
        run()


def test_depth_rejects_a_skipped_or_incomplete_window(frames, tmp_path, monkeypatch):
    session = MagicMock()
    monkeypatch.setattr(depth, "_session", session)
    engine = MagicMock()
    monkeypatch.setattr(depth, "vda_small", engine)
    run, label, seconds = sample.prepare(choice("depth"), "cpu", 1, tmp_path)
    session.assert_called_once()
    assert "32 frames at 504 × 280" in label and seconds == 32 / 30
    engine.run.return_value = depth.DepthRes(None, 32)
    with pytest.raises(ValueError, match="distance maps"):
        run()
    req, ctx = engine.run.call_args.args
    assert req == depth.DepthReq(tmp_path / "bundled" / "take.mp4", 0, 32, 30, tail_clone=0)
    assert ctx.scratch == tmp_path
    engine.run.return_value = depth.DepthRes(tmp_path / "out.mkv", 32)
    maps = [np.zeros((280, 504), np.float32)] * 32
    monkeypatch.setattr(depth, "read_depth", lambda path, threads_: iter(maps))
    run()
    maps.pop()
    with pytest.raises(ValueError, match="distance maps"):
        run()


def test_sound_uses_a_whole_window(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "model_path", lambda mid: tmp_path)
    (tmp_path / "config.json").write_text('{"id2label":{"0":"Voice","1":"Bird"}}')
    sound = tmp_path / "sample.wav"
    sf.write(sound, np.full(audiotag.WINDOW, 0.25), audiotag.SR)
    clip = MagicMock(return_value=sound)
    monkeypatch.setattr(sample_audio, "clip", clip)
    session = MagicMock()
    session.get_inputs.return_value = [SimpleNamespace(name="waveform")]
    session.run.return_value = [np.array([[0.9, 0.1]])]
    load = MagicMock(return_value=session)
    monkeypatch.setattr(sample.hardware, "ort_session", load)
    run, label, seconds = sample.prepare(choice("audiotag"), "cpu", 1, tmp_path)
    load.assert_called_once_with(tmp_path / "model.onnx", ["cpu"], threads=1)
    assert seconds == 10 and "16,000" in label and not session.run.called
    run()
    clip.assert_called_once_with(tmp_path, 16000)
    batch = session.run.call_args.args[1]["waveform"]
    assert batch.shape == (1, 160000) and batch.dtype == np.float32 and np.all(batch == 0.25)
    session.run.return_value = [np.array([[0.9, np.nan]])]
    with pytest.raises(ValueError, match="invalid result"):
        run()
    sf.write(sound, np.zeros(100), audiotag.SR)
    with pytest.raises(ValueError, match="sample sound"):
        run()


def test_changed_choice_is_rejected_before_loading(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "model_path", lambda mid: pytest.fail("unexpected load"))
    with pytest.raises(ValueError, match="changed"):
        sample.prepare(replace(choice("face"), revision="old"), "cpu", 1, tmp_path)
