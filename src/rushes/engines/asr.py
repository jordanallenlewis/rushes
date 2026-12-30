"""The ``asr`` port: speech in, word-timed words out (ADR 0020, clean-install finding 10).

``AsrReq(audio, model, language, prompt)`` -> ``AsrRes(words, language)``: ``audio`` is the 16 kHz mono voice the
transcribe stage made, ``words`` are ``{"w", "t0", "t1"}`` in seconds of that audio with optional ``_space`` (a leading
space was present in the token stream) and ``_probability`` (word confidence for camera sign matching), and ``language``
is the detected language (empty when unknown). Behind the normal engine selection, so a remote worker that offers CUDA takes it first
(``remote:cuda``) and a busy or missing worker falls back to this machine under ``hardware.remote_busy``, exactly like
matting.

Engines (``asr.engine``, default ``auto``):

- ``asr/faster-whisper`` (MIT; Whisper weights MIT): CTranslate2 on CUDA (float16) or CPU (int8). The model size is
  ``transcribe.model`` and travels in the request, so a worker runs the model the profile names. CUDA counts only when
  CTranslate2 can also load the CUDA libraries it was built against (CTranslate2 4.x: cuBLAS 12 and cuDNN 9), from the
  NVIDIA pip wheels (``nvidia-cublas-cu12``, ``nvidia-cudnn-cu12`` or ``-cu13``) or the system: a driver alone passes
  CTranslate2's device count and then fails the first transcription, so a worker without them offers CPU only.

whisper.cpp and sidecar transcripts are not engines: they stay local programs of the transcribe stage.

Invariants:
- Feed faster-whisper a one-dimensional float32 waveform. Test: tests/test_transcribe_audio.py::test_faster_whisper_is_given_float32_mono_samples
- Weights that cannot be fetched are named in plain words, and no other device is tried. Test: tests/test_speech_model.py::test_the_recogniser_names_the_missing_model
- Skip alignment for a one-frame remainder without losing earlier words. Test: tests/test_transcribe_audio.py::test_a_last_window_too_short_to_align_gets_no_words_instead_of_failing
"""

from __future__ import annotations

import contextlib
import ctypes
import dataclasses
import functools
import importlib.util
import math
import os
import sys
import types
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

from .asr_model import ENGLISH_ONLY, model_for, profile_model  # noqa: F401 - re-exported (public names of this engine)
from .ports import EngineCtx, EngineError, Port


@dataclass(frozen=True)
class AsrReq:
    audio: Path
    model: str = field(default="small", metadata={"wire_name": True})  # faster-whisper also takes a folder: not from the wire
    language: str = "en"  # "auto": detect
    prompt: str | None = None  # initial prompt: conditions the first 30 s window only (faster-whisper 1.2.1, see below)
    # text that conditions EVERY window (faster-whisper ``hotwords``): the verbatim primer and the vocabulary pack.
    # Optional on the wire: a worker on an older build ignores it and transcribes as before.
    hotwords: str | None = field(default=None, metadata={"wire_optional": True})
    # "on": decode in batches (BatchedInferencePipeline); "auto": only on CUDA; "off": one window after another
    batched: str = field(default="off", metadata={"wire_optional": True})
    # on every thread of the caller's share: the storyboard, which somebody waits for. It never changes what is heard.
    detect_only: bool = field(default=False, metadata={"wire_optional": True})
    all_threads: bool = field(default=False, metadata={"wire_optional": True})


# Windows of silence longer than this (s) are checked for hallucinated words and skipped (faster-whisper; it needs
# word_timestamps, which are always on here). Inventions in long pauses otherwise reach the cut and the captions.
HALLUCINATION_SILENCE_S = 2.0


@dataclass(frozen=True)
class AsrRes:
    words: list
    language: str = ""
    decode: str = field(default="", metadata={"wire_optional": True})  # "sequential" or "batched: N clips"
    version: str = field(default="", metadata={"wire_optional": True})
    confidence: float | None = field(default=None, metadata={"wire_optional": True})


BATCH_SIZE = 8  # upstream's default batch
CLIP_MAX_S = 29.5  # a clip is one Whisper window: upstream pads or trims every clip to 30 s and never splits one
SPEECH_PAD_MS = 400  # speech segments are widened by this much, so a short "uh" at a segment edge stays in


def speech_clips(audio, sample_rate: int = 16000) -> list[dict]:
    """``clip_timestamps`` (seconds) for the batched pipeline: padded speech segments (faster-whisper's own Silero
    VAD) merged in order into clips of at most ``CLIP_MAX_S``.

    faster-whisper 1.2.1's ``BatchedInferencePipeline.transcribe`` raises "No clip timestamps found" for audio of one
    chunk or more with ``vad_filter=False`` and no ``clip_timestamps``, and its own VAD path (``vad_filter=True``) cuts
    at 160 ms silences without padding, which loses the short fillers the trims need. Passing our own clips avoids
    both."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps  # noqa: PLC0415

    opts = VadOptions(min_silence_duration_ms=500, speech_pad_ms=SPEECH_PAD_MS, max_speech_duration_s=CLIP_MAX_S)
    clips: list[dict] = []
    for sp in get_speech_timestamps(audio, opts, sampling_rate=sample_rate):
        if clips and (sp["end"] - clips[-1]["start"]) / sample_rate <= CLIP_MAX_S:
            clips[-1]["end"] = sp["end"]
        else:
            clips.append({"start": sp["start"], "end": sp["end"]})
    return [{"start": c["start"] / sample_rate, "end": c["end"] / sample_rate} for c in clips]


ASR: Port[AsrReq, AsrRes] = Port("asr", result=AsrRes)

# Hugging Face commits of the faster-whisper model names Rushes uses, so a run downloads (or finds in the cache) the
# weights it was tested with, not whatever the repository's main branch holds that day. faster-whisper 1.2.1 maps the
# name to its repo (utils._MODELS; large-v3-turbo now redirects to dropbox-dash/faster-whisper-large-v3-turbo). Checked
# 2026-12-18 against the Hub API; a name not listed (a distil-* model, a repo id or a local folder) is not pinned.
MODEL_REVISIONS = {
    "tiny": "d90ca5fe260221311c53c58e660288d3deb8d356",
    "tiny.en": "0d3d19a32d3338f10357c0889762bd8d64bbdeba",
    "base": "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
    "base.en": "3d3d5dee26484f91867d81cb899cfcf72b96be6c",
    "small": "536b0662742c02347bc0e980a01041f333bce120",
    "small.en": "d1d751a5f8271d482d14ca55d9e2deeebbae577f",
    "medium": "08e178d48790749d25932bbc082711ddcfdfbc4f",
    "medium.en": "a29b04bd15381511a9af671baec01072039215e3",
    "large-v3": "edaa852ec7e145841d8ffdb056a99866b5f0a478",
    "large-v3-turbo": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
    "turbo": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
}


def cuda_devices() -> int:
    try:
        import ctranslate2  # noqa: PLC0415

        return int(ctranslate2.get_cuda_device_count())
    except Exception:  # noqa: BLE001 - no CUDA runtime: none
        return 0


# The CUDA libraries CTranslate2 4.x (built for CUDA 12 and cuDNN 9) loads by name on first use, not at import: a
# machine with only a driver counts devices and then fails the first transcription. cuDNN 9 keeps its file names across
# its CUDA 12 and CUDA 13 builds, so the cu13 wheel onnxruntime-gpu brings serves CTranslate2 as well.
CT2_CUDA_LIBS: dict[str, tuple[str, ...]] = {
    "win32": ("cublas64_12.dll", "cublasLt64_12.dll", "cudnn_ops64_9.dll", "cudnn_cnn64_9.dll"),
    "linux": ("libcublas.so.12", "libcublasLt.so.12", "libcudnn_ops.so.9", "libcudnn_cnn.so.9"),
}
CT2_CUDA_FIX = 'pip install "nvidia-cublas-cu12" "nvidia-cudnn-cu12" (or keep the cu13 cuDNN of onnxruntime-gpu)'
_platform = sys.platform


def _ct2_major() -> int:
    from importlib.metadata import version  # noqa: PLC0415

    try:
        return int(version("ctranslate2").split(".")[0])
    except Exception:  # noqa: BLE001 - not installed or an odd version string
        return 0


def _nvidia_roots() -> list[Path]:
    """The ``nvidia`` namespace folders of this environment (where the NVIDIA pip wheels put their libraries)."""
    spec = importlib.util.find_spec("nvidia")
    return [Path(p) for p in (spec.submodule_search_locations or ())] if spec else []


def _add_dll_dir(d: str) -> None:
    os.add_dll_directory(d)  # type: ignore[attr-defined]  # Windows only; called only there


def _load_library(name: str) -> None:
    if _platform == "win32" and not os.path.isabs(name):
        ctypes.CDLL(name, winmode=0)  # the search CTranslate2's own load uses (PATH included), for a system CUDA
    else:
        ctypes.CDLL(name, mode=getattr(ctypes, "RTLD_GLOBAL", 0))


@functools.cache
def cuda_libs_missing() -> tuple[str, ...]:
    """The CUDA libraries CTranslate2 needs that this process cannot load (empty: all there, or a CTranslate2 build
    this list does not describe). Each is loaded by full path from the NVIDIA wheels first, so CTranslate2's own
    by-name loads find it already in the process; on Windows every NVIDIA wheel folder also goes on the DLL search
    path and PATH, for the libraries those load later (cuDNN's engine libraries, the cu13 cuBLASLt it links). Cached: the answer holds for the process."""
    names = CT2_CUDA_LIBS.get("win32" if _platform == "win32" else "linux", ())
    if _ct2_major() != 4 or not names:
        return ()
    found: dict[str, Path] = {}
    for root in _nvidia_roots():
        for name in names:
            if name not in found:
                hit = next(iter(sorted(root.rglob(name))), None)
                if hit is not None:
                    found[name] = hit
    if _platform == "win32":  # every NVIDIA wheel folder: cuDNN's own dependencies (cu13 cuBLASLt) live in another
        dirs = sorted({str(p.parent) for root in _nvidia_roots() for p in root.rglob("*.dll")})
        for d in dirs:
            try:
                _add_dll_dir(d)
            except OSError:
                pass
        path = os.environ.get("PATH", "").split(os.pathsep)
        os.environ["PATH"] = os.pathsep.join([d for d in dirs if d not in path] + path)
    missing = []
    for name in names:
        try:
            _load_library(str(found[name]) if name in found else name)
        except OSError:
            missing.append(name)
    if missing:
        print(
            f"asr/faster-whisper: a CUDA device is present but CTranslate2 cannot load {', '.join(missing)}; "
            f"transcribing on the CPU here. Fix: {CT2_CUDA_FIX}",
            file=sys.stderr,
        )
    return tuple(missing)


_KEPT: ContextVar[dict | None] = ContextVar("asr_kept", default=None)


@contextlib.contextmanager
def kept_loaded() -> Iterator[None]:
    """Requests made inside share one loaded model on the CPU: a sound is listened to in several requests, and loading the
    model again takes as long as hearing ten seconds. A graphics card is handed back after every request, as before."""
    if _KEPT.get() is not None:
        yield
        return
    models: dict = {}
    token = _KEPT.set(models)
    try:
        yield
    finally:
        _KEPT.reset(token)
        for model in models.values():
            release_model(model)


@ASR.engine("asr/faster-whisper", licence="MIT", backends=("cuda", "cpu"), params={}, mem_gb=2.0)
def faster_whisper(req: AsrReq, ctx: EngineCtx) -> AsrRes:
    try:
        from faster_whisper import WhisperModel  # noqa: PLC0415
    except ImportError as e:
        raise EngineError("unavailable", 'faster-whisper is not installed: pip install "rushes[asr]"') from e
    import soundfile as sf  # noqa: PLC0415

    device, ctype = ("cuda", "float16") if ctx.backend == "cuda" else ("cpu", "int8")
    pin = MODEL_REVISIONS.get(req.model)
    ctx.log(f"faster-whisper {req.model}{f'@{pin[:8]}' if pin else ' (unpinned)'} on {device}/{ctype}")
    from ..stages.transcribe import _quiet_hub  # noqa: PLC0415  (no HF_TOKEN nag while the model loads)

    # Seed before CT2 creates its worker threads. Keep Whisper's temperature fallback for difficult windows.
    with contextlib.suppress(ImportError):
        from ctranslate2 import set_random_seed  # noqa: PLC0415

        set_random_seed(42)
    threads = {"cpu_threads": ctx.threads} if req.all_threads and device == "cpu" else {}
    loaded = _KEPT.get() if device == "cpu" else None
    which = (req.model, *threads.values())
    model = loaded.get(which) if loaded is not None else None
    if model is None:
        try:
            with _quiet_hub():
                model = _aligned_model_class(WhisperModel)(
                    req.model,
                    device=device,
                    compute_type=ctype,
                    download_root=os.environ.get("RUSHES_MODELS"),
                    revision=MODEL_REVISIONS.get(req.model),
                    **threads,
                )
        except Exception as e:
            from ..speech_model import unavailable  # noqa: PLC0415

            if (failed := unavailable(e, req.model)) is None:
                raise
            raise failed from e
    if loaded is not None:
        loaded[which] = model
    try:
        # Decode here and hand over samples: given a path, faster-whisper decodes through PyAV, whose keyword API
        # changed under it (av 19 dropped metadata_errors) and broke clean installs.
        audio, _sr = sf.read(str(req.audio), dtype="float32", always_2d=True)
        # With condition_on_previous_text off, faster-whisper 1.2.1 moves prompt_reset_since past every window, so
        # initial_prompt reaches only the first 30 s; hotwords go into every window's prompt (WhisperModel.get_prompt).
        # vad_filter stays off: VAD drops the short sounds (uh, um) the trims need.
        samples = audio.mean(axis=1)
        if req.language != "en" and getattr(getattr(model, "model", None), "is_multilingual", True) is False:
            raise EngineError("unavailable", "Choose a multilingual speech model for this recording.")
        if req.detect_only and hasattr(model, "detect_language"):
            language, probability, _ = model.detect_language(audio=samples)
            return AsrRes([], language, confidence=float(probability))
        opts = {  # the invocation contract (components/registry.yaml, tests/contracts/test_faster_whisper.py)
            "language": None if req.language == "auto" else req.language,
            "word_timestamps": True,
            "vad_filter": False,
            "condition_on_previous_text": False,
            "initial_prompt": None if req.hotwords else req.prompt,  # with hotwords the primer is already in them
            "hotwords": req.hotwords,
        }
        batched = req.batched == "on" or (req.batched == "auto" and device == "cuda")
        clips = speech_clips(samples) if batched else []
        if not clips:  # the batched pipeline has no hallucination_silence_threshold (upstream sets it to None)
            opts["hallucination_silence_threshold"] = HALLUCINATION_SILENCE_S
        if ctx.diagnostics is not None:  # what ran: never the prompt's or the hotwords' text
            flags = {k: v for k, v in opts.items() if k not in ("initial_prompt", "hotwords")} | {
                "initial_prompt": bool(opts["initial_prompt"]),
                "hotwords": bool(opts["hotwords"]),
            }
            ctx.diagnostics({"ran": {"component": "faster-whisper", "model": req.model, "device": device,
                                     "compute_type": ctype, "flags": flags}})  # fmt: skip
        if clips:
            from faster_whisper import BatchedInferencePipeline  # noqa: PLC0415

            decode = f"batched: {len(clips)} clips"
            ctx.log(f"faster-whisper {decode} of at most {CLIP_MAX_S:g} s, batch {BATCH_SIZE}")
            segs, info = BatchedInferencePipeline(model).transcribe(samples, clip_timestamps=clips, batch_size=BATCH_SIZE, **opts)
        else:
            decode = "sequential"
            segs, info = model.transcribe(samples, **opts)
        words = []
        for s in segs:
            segment = [w for w in s.words or [] if w.word.strip()]
            marked = any(w.word[0].isspace() for w in segment)
            for i, w in enumerate(segment):
                word = {"w": w.word.strip(), "t0": round(float(w.start), 3), "t1": round(float(w.end), 3)}
                if getattr(w, "probability", None) is not None:
                    word["_probability"] = float(w.probability)
                # Carry the tokenizer's boundary through the worker. A new segment starts afresh.
                if req.language not in ("en", "auto") and words:
                    prefix = w.word[: len(w.word) - len(w.word.lstrip())]
                    if prefix or marked and i:
                        word["sep"] = prefix
                elif marked and words:
                    word["_space"] = i == 0 or w.word[0].isspace()
                words.append(word)
        language = str(getattr(info, "language", "") or "").split("-")[0].lower()
        version = getattr(sys.modules["faster_whisper"], "__version__", "")
        return AsrRes(words, language, decode, version=version, confidence=getattr(info, "language_probability", None))
    finally:
        if loaded is None:
            release_model(model)


def release_model(model: object) -> None:
    """Free a WhisperModel's device memory now, not whenever the collector gets to it: drop its CTranslate2 model (which
    frees on deletion; a remote worker must hand the GPU straight back to the next engine) and collect."""
    import gc  # noqa: PLC0415

    with contextlib.suppress(Exception):
        inner = getattr(model, "model", None)
        if inner is not None and hasattr(inner, "unload_model"):
            inner.unload_model()  # CTranslate2: frees the weights even if a stray reference keeps the wrapper alive
        model.model = None  # type: ignore[attr-defined]
    del model
    gc.collect()


# Whisper's encoder halves the mel frames, so a window under 2 frames has no encoder frame to align a token to.
MIN_ALIGN_FRAMES = 2
# What is left of a recording after its last whole segment is one more window, often under a second of a cut-off word.
# The recogniser can go round in circles there ("The, the, the, ..."), up to 448 tokens in 25 more guesses: 48 s on four
# cores for 0.9 s of sound. A window under SHORT_WINDOW_S may hold as much text as anybody can say in it, and is guessed at
# three times in all, not 26 times.
SHORT_WINDOW_S = 10.0
TOKENS_AT_LEAST, TOKENS_PER_S = 24, 12
MEL_FRAMES_PER_S = 100


@functools.cache
def _aligned_model_class(base: type) -> type:
    """``base`` (faster-whisper's ``WhisperModel``) with word alignment guarded against a window too short to align.

    When a segment ends a frame or two before the end of the audio, faster-whisper decodes the remainder as one more
    window (``num_frames`` 1). The model can still emit a token there, CTranslate2's ``align`` returns no alignment
    pairs for it, and faster-whisper 1.2 indexes that empty array (``IndexError: boolean index did not match``),
    failing the whole transcript. Such a window holds no word that could be timed, so it gets no words. A short window
    also gets no more text than fits in it, and fewer guesses (``SHORT_WINDOW_S``)."""

    class AlignedWhisperModel(base):
        window_s = float("inf")  # how much of the window being heard is sound

        def encode(self, features, *args, **kwargs):
            sound = (features != 0).any(axis=tuple(range(features.ndim - 1)))  # the rest is filled up with zeros
            self.window_s = (len(sound) - int(sound[::-1].argmax())) / MEL_FRAMES_PER_S if sound.any() else 0.0
            return super().encode(features, *args, **kwargs)

        def generate_with_fallback(self, encoder_output, prompt, tokenizer, options):
            # tokens in a second of speech: counted for English only, other scripts need several for one letter
            if self.window_s >= SHORT_WINDOW_S or options.max_new_tokens is not None or tokenizer.language_code != "en":
                return super().generate_with_fallback(encoder_output, prompt, tokenizer, options)
            fits = TOKENS_AT_LEAST + math.ceil(TOKENS_PER_S * self.window_s)
            guesses = list(options.temperatures[::2])
            while guesses:
                few = dataclasses.replace(options, max_new_tokens=fits, best_of=1, temperatures=guesses)
                got = super().generate_with_fallback(encoder_output, prompt, tokenizer, few)
                if len(got[0].sequences_ids[0]) < fits:
                    return got
                guesses = [t for t in guesses if t > got[2]]
            # every guess ran on without an end: there is no such text, and the window counts as one without speech
            return types.SimpleNamespace(no_speech_prob=1.0, sequences_ids=[[]], scores=[0.0]), -math.inf, 0.0, 0.0

        def find_alignment(self, tokenizer, text_tokens, encoder_output, num_frames, *args, **kwargs):
            if isinstance(num_frames, (list, tuple)):  # the batched pipeline: one frame count per clip in the batch
                # the batch shares one encoder output, so no item can be left out; a clip that short holds no word
                num_frames = [max(int(n), MIN_ALIGN_FRAMES) for n in num_frames]
            elif num_frames < MIN_ALIGN_FRAMES:
                return [[] for _ in text_tokens]
            return super().find_alignment(tokenizer, text_tokens, encoder_output, num_frames, *args, **kwargs)

    return AlignedWhisperModel


@faster_whisper.prober
def _probe(backend: str) -> bool:
    if backend == "cuda" and os.getenv("RUSHES_DESKTOP") == "cpu":
        return False
    if importlib.util.find_spec("faster_whisper") is None:
        return False
    return backend == "cpu" or (backend == "cuda" and cuda_devices() > 0 and not cuda_libs_missing())
