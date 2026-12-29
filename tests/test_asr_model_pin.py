"""faster-whisper model choice and pin (DESIGN P0.8, OSS-22): English takes load the .en model; every model name the
built-in profiles can load is pinned to a Hugging Face commit."""

from __future__ import annotations

import inspect
import sys
import tomllib
import types
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes.engines import asr
from rushes.engines.asr import ASR, MODEL_REVISIONS, AsrReq, model_for
from rushes.engines.ports import EngineCtx, EngineError

PROFILES = Path(asr.__file__).resolve().parents[1] / "data" / "profiles"


@pytest.mark.parametrize(
    ("model", "language", "english_only", "want"),
    [
        ("small", "en", True, "small.en"),
        ("small", "en-US", True, "small.en"),
        ("medium", "en", True, "medium.en"),
        ("small", "en", False, "small"),
        ("small", "de", True, "small"),
        ("small", "auto", True, "small"),  # detection needs the multilingual model
        ("large-v3-turbo", "en", True, "large-v3-turbo"),  # no English-only turbo
        ("small.en", "en", True, "small.en"),
        ("distil-large-v3", "en", True, "distil-large-v3"),
    ],
)
def test_model_for(model, language, english_only, want):
    assert model_for(model, language, english_only) == want


def _preset_models() -> set[str]:
    names = set()
    for f in PROFILES.rglob("*.toml"):
        m = tomllib.loads(f.read_text()).get("transcribe", {}).get("model")
        if m:
            names |= {m, model_for(m, "en")}
    return names


def test_every_built_in_model_is_pinned():
    names = _preset_models()
    assert {"small", "small.en", "large-v3-turbo", "medium.en"} <= names
    assert names <= set(MODEL_REVISIONS), names - set(MODEL_REVISIONS)
    assert all(len(v) == 40 and int(v, 16) >= 0 for v in MODEL_REVISIONS.values())


def test_pinned_names_are_ones_faster_whisper_knows():
    fw_utils = pytest.importorskip("faster_whisper.utils")
    assert set(MODEL_REVISIONS) <= set(fw_utils._MODELS)


@pytest.mark.parametrize(("name", "pinned"), [("small.en", True), ("distil-large-v3", False)])
def test_the_engine_loads_the_pinned_revision(monkeypatch, tmp_path, name, pinned):
    wav = tmp_path / "v.wav"
    sf.write(wav, np.zeros(1600, np.float32), 16000, subtype="PCM_16")
    seen: dict = {}

    class WhisperModel:  # strict: an argument faster-whisper does not take fails here (and below, on the real one)
        def __init__(self, model_size_or_path, device="auto", compute_type="default", local_files_only=False, revision=None):
            assert local_files_only
            seen.update(model=model_size_or_path, device=device, compute_type=compute_type, revision=revision)

        def transcribe(self, audio, **kw):
            seen["transcribe"] = kw
            return iter([]), types.SimpleNamespace(language="en")

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=WhisperModel))
    engine = ASR.engines()["asr/faster-whisper"]
    req, ctx = AsrReq(wav, name, "en"), EngineCtx("cpu", tmp_path, {}, lambda m: None)
    if not pinned:
        with pytest.raises(EngineError, match="transcript"):
            engine.fn(req, ctx)
        assert not seen
        return
    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path / model / MODEL_REVISIONS[model])
    engine.fn(req, ctx)
    assert seen["model"] == str(tmp_path / name / MODEL_REVISIONS[name])
    assert seen["revision"] == MODEL_REVISIONS[name]


def test_the_stage_asks_for_the_english_model(ctx_factory):
    from rushes.stages.transcribe import faster_whisper_model

    assert faster_whisper_model(ctx_factory(**{"transcribe.model": "small", "transcribe.language": "en"})) == "small.en"
    off = {"transcribe.model": "small", "transcribe.language": "en", "transcribe.english_only": False}
    assert faster_whisper_model(ctx_factory(**off)) == "small"


def test_the_engine_passes_only_arguments_the_installed_faster_whisper_takes(monkeypatch, tmp_path):
    """faster-whisper 1.1 has no ``revision`` (WhisperModel's ``**model_kwargs`` hands it to CTranslate2, which fails),
    so the floor is 1.2. Checked against the installed library's real signatures, so the lowest-direct CI job (the
    declared floor) and the locked one both prove every argument exists."""
    real = pytest.importorskip("faster_whisper").WhisperModel
    wav = tmp_path / "v.wav"
    sf.write(wav, np.zeros(1600, np.float32), 16000, subtype="PCM_16")
    calls: dict = {}

    class Recorder:
        def __init__(self, *a, **kw):
            calls["init"] = kw

        def transcribe(self, audio, **kw):
            calls["transcribe"] = kw
            return iter([]), types.SimpleNamespace(language="en")

    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path)
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Recorder))
    ASR.engines()["asr/faster-whisper"].fn(AsrReq(wav, "small.en", "en"), EngineCtx("cpu", tmp_path, {}, lambda m: None))
    for method, kw in (("__init__", calls["init"]), ("transcribe", calls["transcribe"])):
        named = {n for n, p in inspect.signature(getattr(real, method)).parameters.items() if p.kind is not p.VAR_KEYWORD}
        assert set(kw) <= named, (method, set(kw) - named)


def test_the_plan_names_the_model_the_transcription_loads(ctx_factory, monkeypatch):
    """`rushes doctor` (stage_plan) and the run's preflight plan show small.en, the model faster-whisper loads."""
    import types

    from rushes.engines import ports
    from rushes.engines.asr import faster_whisper as engine
    from rushes.hardware import stage_plan
    from rushes.pipeline import _plan_model

    monkeypatch.setattr(engine, "_probe", lambda backend: backend == "cpu")
    ctx = ctx_factory(**{"transcribe.model": "small", "transcribe.language": "en", "transcribe.engine": "faster-whisper"})
    plan = stage_plan(ctx.profile, {"onnxruntime_providers": [], "cpu_count": 2})
    assert plan["asr"]["engine"] == "asr/faster-whisper" and plan["asr"]["model"] == "small.en"
    monkeypatch.setattr(ports, "required_models", lambda engine, params, backend: ())
    bound = types.SimpleNamespace(
        manifest=types.SimpleNamespace(id="asr/faster-whisper"), engine=None, params=lambda ctx, backend, record=True: {}
    )
    assert _plan_model(ctx, bound, "cpu")[0] == "small.en"


@pytest.mark.parametrize("model", ["small.en", "ggml-small.en-q5_1.bin"])
def test_english_only_model_cannot_detect(model):
    from rushes.pipeline import StageFailed

    with pytest.raises(StageFailed, match="only understands English"):
        model_for(model, "auto")
