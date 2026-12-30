"""Run the real speech or word timing engine on the first ten seconds of the bundled recording.

Invariants:
- Every speech pass decodes the recording without reading any transcript or fetching weights. Test: tests/test_sample_audio.py::test_speech_decodes_every_pass_with_one_offline_load
- Timing starts from the supplied words and must align them to the sound. Test: tests/test_sample_audio.py::test_timing_uses_supplied_words_and_new_emissions_each_pass
- A skipped pass or unusable word times give no score. Test: tests/test_sample_audio.py::test_bad_words_fail_the_pass
"""

from __future__ import annotations

import wave
from collections.abc import Callable
from pathlib import Path

from . import model_choices, models, speech_model
from .serve import spec
from .util import run

SECONDS = 10
RATE = 16000


def clip(scratch: Path, rate: int = RATE) -> Path:
    """Extract a fixed-length mono PCM clip. A short or missing track cannot stand in for the workload."""
    wav = scratch / "sample.wav"
    source = spec.example_source() / "take.mp4"
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-y",
            "-threads",
            "1",
            "-i",
            source,
            "-t",
            SECONDS,
            "-vn",
            "-ar",
            rate,
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            wav,
        ],
        capture_output=True,
    )
    with wave.open(str(wav), "rb") as audio:
        if audio.getnchannels() != 1 or audio.getframerate() != rate or audio.getnframes() != rate * SECONDS:
            raise ValueError("The sample recording is incomplete.")
    return wav


def _check(words: list[dict]) -> None:
    """Require actual text and ordered times within the fixed recording, without repairing engine output."""
    if not words:
        raise ValueError("The model returned no words.")
    previous = 0.0
    for word in words:
        text, start, end = word.get("w"), word.get("t0"), word.get("t1")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("The model returned an empty word.")
        if type(start) not in (int, float) or type(end) not in (int, float) or not previous <= start < end <= SECONDS:
            raise ValueError("The model returned unusable word times.")
        previous = end


def _speech(m: model_choices.Model, backend: str, threads: int, wav: Path) -> Callable[[], None]:
    from ctranslate2 import set_random_seed  # noqa: PLC0415
    from faster_whisper import WhisperModel  # noqa: PLC0415

    from .engines import asr  # noqa: PLC0415
    from .engines.ports import EngineCtx  # noqa: PLC0415

    folder = speech_model.verified_path(m.model)
    precision = "int8" if backend == "cpu" else "float16"
    set_random_seed(42)
    model = asr._aligned_model_class(WhisperModel)(
        str(folder), device=backend, compute_type=precision, cpu_threads=threads, local_files_only=True, revision=m.revision
    )
    req = asr.AsrReq(wav, m.model, language="en", batched="auto", all_threads=True)
    ctx = EngineCtx(backend, wav.parent, {}, lambda _: None, threads=threads)

    def listen() -> None:
        result = asr.decode(model, req, ctx, backend, precision)
        if backend == "cuda" and not result.decode.startswith("batched:"):
            raise ValueError("The speech model skipped the requested decoding mode.")
        _check(result.words)

    return listen


def _timing(m: model_choices.Model, threads: int, wav: Path) -> Callable[[], None]:
    import soundfile as sf  # noqa: PLC0415

    from . import align  # noqa: PLC0415
    from .stages.transcribe import read_sidecar  # noqa: PLC0415

    samples, rate = sf.read(str(wav), dtype="float32")
    supplied = read_sidecar(spec.example_source() / "transcript.json")
    words = [word for word in supplied if word["t1"] <= SECONDS]
    _check(words)
    emit = align.onnx_emitter(models.model_path(m.model), threads=threads)

    def time_words() -> None:
        result, count = align.align_words(samples, words, emit, rate)
        _check(result)
        if not count or count != sum(word.get("aligned") is True for word in result):
            raise ValueError("The model could not time the supplied words.")
        if [w["w"] for w in result] != [w["w"] for w in words]:
            raise ValueError("The timing result changed the supplied words.")

    return time_words


def prepare(m: model_choices.Model, backend: str, threads: int, scratch: Path) -> tuple[Callable[[], None], str, float | None]:
    """Load once in the offline sample process. Each call of the returned function performs a fresh pass."""
    if m not in model_choices.catalogue() or threads < 1:
        raise ValueError("The model or its settings have changed.")
    if m.job == "speech" and backend in {"cpu", "cuda"}:
        return _speech(m, backend, threads, clip(scratch)), "10 seconds of English speech", SECONDS
    if m.job == "align" and backend == "cpu":
        return _timing(m, threads, clip(scratch)), "10 seconds of English speech with supplied words", SECONDS
    raise ValueError("This model cannot run this sample on the selected device.")
