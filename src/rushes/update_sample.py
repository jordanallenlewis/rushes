"""Offline acceptance tests for a staged model or program. Only the installer calls this bounded subprocess."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np


def check(eid: str, root: Path, first: str) -> None:
    path = root / first
    if eid.startswith("speech/"):
        from faster_whisper import WhisperModel

        model = WhisperModel(str(root), device="cpu", compute_type="int8", local_files_only=True, cpu_threads=2)
        segments, _ = model.transcribe(str(root / "check.wav"), language="en", beam_size=1)
        if "long silences" in " ".join(s.text for s in segments).lower():
            return
    elif eid == "tool/deepfilternet3":
        import subprocess

        import soundfile as sf

        from . import closed

        sound = np.sin(2 * np.pi * 220 * np.arange(48000) / 48000) * 0.25
        sf.write("example.wav", sound, 48000)
        with closed.closed_command([str(path), "-o", "out", "example.wav"]) as command:
            subprocess.run(command.command, check=True, env=closed.page_env(), timeout=60)
        result, rate = sf.read("out/example.wav")
        if rate == 48000 and len(result) >= 47000 and np.isfinite(result).all() and np.ptp(result) > 0:
            return
    elif path.suffix == ".onnx":
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        session = ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
        data = {}
        for port in session.get_inputs():
            defaults = {2: [1, 16000], 3: [1, 128, 128], 4: [1, 3, 224, 224], 5: [1, 8, 3, 224, 224]}[len(port.shape)]
            shape = [n if isinstance(n, int) else size for n, size in zip(port.shape, defaults, strict=True)]
            if np.prod(shape) > 32_000_000 or port.type != "tensor(float)":
                raise ValueError("Unsupported sample")
            data[port.name] = np.linspace(0, 1, int(np.prod(shape)), dtype=np.float32).reshape(shape)
        results = session.run(None, data)
        if results and all(a.size and np.isfinite(a).all() for a in results) and any(np.ptp(a) > 0 for a in results):
            return
    elif path.suffix in (".tflite", ".task"):
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        from rushes.mediapipe_runtime import model_option

        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.zeros((192, 192, 3), np.uint8))
        base = BaseOptions(**model_option(path), delegate=BaseOptions.Delegate.CPU)
        if "selfie" in eid:
            with vision.ImageSegmenter.create_from_options(vision.ImageSegmenterOptions(base_options=base)) as model:
                masks = model.segment(image).confidence_masks
                if masks and all(np.isfinite(m.numpy_view()).all() for m in masks):
                    return
        elif "landmarker" in eid:
            with vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(base_options=base)) as model:
                if model.detect(image).face_landmarks == []:
                    return
        else:
            with vision.FaceDetector.create_from_options(vision.FaceDetectorOptions(base_options=base)) as model:
                if model.detect(image).detections == []:
                    return
    raise ValueError("The example did not produce the expected result")


if __name__ == "__main__":
    check(sys.argv[1], Path(sys.argv[2]), sys.argv[3])
