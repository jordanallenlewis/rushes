"""The ``audiotag`` port: an audio file in, sound-class scores out (``rushes style audio``).

``AudiotagReq(audio)`` -> ``AudiotagRes(classes)``: ``{label: score}``, the ``TOP`` best of the model's classes,
scores in 0..1. ``rushes.audio.library.from_classes`` turns them into a kind and a mood.

Engines (``audiotag.engine``, default ``auto``):

- ``audiotag/ced-base``: CED-Base (Apache-2.0 weights, the authors' ONNX export on Hugging Face,
  ``rushes models fetch ced-base-onnx``), AudioSet's 527 classes. The graph takes a 16 kHz mono waveform and returns
  sigmoid scores; a file is scored in 10 s windows (a tail under 1 s dropped) and the windows are averaged. ONNX Runtime
  on CPU or a GPU provider. Without onnxruntime or the model it is unavailable and the import tags by DSP alone.

Invariants:
- Report ONNX failures as engine errors so import can use DSP. Test: tests/test_audiotag.py::test_runtime_failure_falls_back_to_dsp
- Exclude sub-second tails from the average after a full window. Test: tests/test_audiotag.py::test_scores_average_the_windows_and_drop_a_short_tail
- Pad short audio to at least one second after resampling. Test: tests/test_audiotag.py::test_mono16k_resamples_and_pads
"""

from __future__ import annotations

import functools
import importlib.util
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .ports import EngineCtx, EngineError, Port

__all__ = ["AUDIOTAG", "AudiotagReq", "AudiotagRes", "ced_base", "scores"]

MODEL = "ced-base-onnx"
_SHA = "1cb33c4300b6"
SR = 16000
WINDOW = 10 * SR  # CED's training length; it accepts any length, and windows keep memory flat on long tracks
MIN_LEN = SR  # shorter files are zero-padded to one second
TOP = 12


@dataclass(frozen=True)
class AudiotagReq:
    audio: Path


@dataclass(frozen=True)
class AudiotagRes:
    classes: dict[str, float] = field(default_factory=dict)


AUDIOTAG: Port[AudiotagReq, AudiotagRes] = Port("audiotag", result=AudiotagRes)


def _model() -> Path:
    from ..models import model_path  # noqa: PLC0415

    try:
        return model_path(MODEL)
    except Exception as e:  # noqa: BLE001 - missing_tool and registry problems alike
        raise EngineError("unavailable", f"model {MODEL} is not downloaded", fix=f"rushes models fetch {MODEL}") from e


def _ort_present() -> bool:
    return importlib.util.find_spec("onnxruntime") is not None


@functools.lru_cache(maxsize=1)
def _session(folder: str, backend: str):  # noqa: ANN202
    """(ONNX session, labels by class index) for the model folder."""
    from ..hardware import ort_session  # noqa: PLC0415

    labels = json.loads((Path(folder) / "config.json").read_text(encoding="utf-8"))["id2label"]
    return ort_session(Path(folder) / "model.onnx", [backend]), [labels[str(i)] for i in range(len(labels))]


def mono16k(path: Path) -> np.ndarray:
    """The file as a 16 kHz mono float32 waveform, at least ``MIN_LEN`` samples."""
    import soundfile as sf  # noqa: PLC0415
    from scipy.signal import resample_poly  # noqa: PLC0415

    y, sr = sf.read(str(path), dtype="float32", always_2d=True)
    x = y.mean(1)
    if sr != SR:
        g = np.gcd(int(sr), SR)
        x = resample_poly(x, SR // g, int(sr) // g)
    x = np.asarray(x, np.float32)
    return np.pad(x, (0, max(0, MIN_LEN - len(x))))


def scores(x: np.ndarray, run, labels: list[str]) -> dict[str, float]:  # noqa: ANN001
    """The ``TOP`` labels by mean window score. ``run(batch [1, n]) -> [1, classes]``. Several classes may share a
    label (the export shortens "Inside, small room" to "Inside"): the label keeps its best score."""
    wins = [x[i : i + WINDOW] for i in range(0, len(x), WINDOW)]
    wins = [w for w in wins if len(w) >= MIN_LEN] or wins[:1]  # CED takes any length; a sub-second tail is dropped
    mean = np.mean([np.asarray(run(w[None, :]), np.float64).reshape(-1) for w in wins], 0)
    best: dict[str, float] = {}
    for i in np.argsort(-mean, kind="stable"):
        if labels[i] not in best:
            best[labels[i]] = round(float(mean[i]), 4)
        if len(best) == TOP:
            break
    return best


@AUDIOTAG.engine(
    "audiotag/ced-base",
    licence="Apache-2.0",
    backends=("cuda", "rocm", "coreml", "directml", "cpu"),
    params={},
    weights=(f"{MODEL}:{_SHA}",),
    mem_gb=1.0,
)
def ced_base(req: AudiotagReq, ctx: EngineCtx) -> AudiotagRes:
    if not _ort_present():
        raise EngineError("unavailable", "onnxruntime is not installed", fix="pip install 'rushes[audiotag]'")
    try:
        x = mono16k(Path(req.audio))
    except Exception as e:  # noqa: BLE001 - soundfile raises several types for unreadable files
        raise EngineError("bad_input", f"cannot read {Path(req.audio).name}: {e}") from e
    model = _model()
    try:
        sess, labels = _session(str(model), ctx.backend)
        name = sess.get_inputs()[0].name
        return AudiotagRes(scores(x, lambda b: sess.run(None, {name: b.astype(np.float32)})[0], labels))
    except (MemoryError, EngineError):
        raise
    except Exception as e:
        raise EngineError("unavailable", f"CED on {ctx.backend}: {e}") from e


@ced_base.prober
def _runs_on(backend: str) -> bool:
    """A GPU only when the installed onnxruntime has it: a shared computer offers these as its devices. The CPU always,
    so that a missing onnxruntime is a clear error when the engine runs."""
    from ..hardware import ort_backend_available  # noqa: PLC0415

    return backend == "cpu" or ort_backend_available(backend)
