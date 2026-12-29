"""The offline check exercises the same speech decode and word alignment as an edit."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from rushes import align, model_choices, models, sample_audio, speech_model
from rushes.engines import asr

from .conftest import has_ffmpeg
from .test_align import fake_emitter


def _choice(job):
    return next(m for m in model_choices.catalogue() if m.job == job)


@pytest.fixture
def recording(tmp_path, monkeypatch):
    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    sample = tmp_path / "bundled"
    sample.mkdir()
    monkeypatch.setattr(sample_audio.spec, "example_source", lambda: sample)
    # A longer recording at a different rate makes the cut and resampling observable.
    sf.write(sample / "take.mp4", 0.1 * np.sin(np.arange(11000 * 12) / 10), 11000, format="WAV")
    monkeypatch.setattr(models, "fetch", lambda *a, **k: pytest.fail("no downloads"))
    return sample


@pytest.mark.parametrize("backend", ["cpu", "cuda"])
def test_speech_decodes_every_pass_with_one_offline_load(tmp_path, monkeypatch, recording, backend):
    (recording / "transcript.json").write_text("Never read this file.")
    choice = _choice("speech")
    loads, calls = [], []

    class Model:
        def __init__(self, path, **kw):
            loads.append((path, kw))

        def transcribe(self, samples, **kw):
            assert samples.shape == (160000,) and samples.dtype == np.float32 and samples.any()
            calls.append(kw)
            word = SimpleNamespace(word=" Welcome", start=0.9, end=1.28)
            return iter([SimpleNamespace(words=[word])]), SimpleNamespace(language="en")

    monkeypatch.setattr(speech_model, "verified_path", lambda model: tmp_path / model)
    monkeypatch.setitem(sys.modules, "ctranslate2", SimpleNamespace(set_random_seed=lambda seed: None))
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model, BatchedInferencePipeline=lambda m: m))
    monkeypatch.setattr(asr, "speech_clips", lambda samples: [{"start": 0.0, "end": 10.0}])
    listen, label, seconds = sample_audio.prepare(choice, backend, 1, tmp_path)
    assert seconds == 10 and "10 seconds" in label
    assert not calls and len(loads) == 1
    for _ in range(4):
        listen()
    assert len(calls) == 4 and len(loads) == 1
    path, settings = loads[0]
    assert path == str(tmp_path / choice.model)
    assert settings == dict(
        local_files_only=True,
        device=backend,
        compute_type="int8" if backend == "cpu" else "float16",
        cpu_threads=1,
        revision=choice.revision,
    )
    for opts in calls:
        assert opts["word_timestamps"] and not opts["initial_prompt"] and not opts["hotwords"]
        assert opts.get("batch_size") == (asr.BATCH_SIZE if backend == "cuda" else None)
    monkeypatch.setattr(asr, "decode", lambda *a: asr.AsrRes([]))
    with pytest.raises(ValueError):
        listen()


def test_timing_uses_supplied_words_and_new_emissions_each_pass(tmp_path, monkeypatch, recording):
    words = [
        {"w": "Welcome", "t0": 0.75, "t1": 1.25},
        {"w": "back", "t0": 1.6, "t1": 1.8},
        {"w": "outside", "t0": 10.1, "t1": 10.5},
    ]
    (recording / "transcript.json").write_text(json.dumps({"words": words}))
    batches = []

    def load(path, *, threads):
        assert path == tmp_path / align.MODEL_ID and threads == 1
        planted = fake_emitter([("Welcome", 0.9), ("back", 1.7)], 500)

        def emit(samples):
            batches.append(samples.shape)
            return planted(samples)

        return emit

    real = align.align_words

    def check(samples, supplied, emit, rate):
        assert supplied == words[:2] and rate == 16000
        return real(samples, supplied, emit, rate)

    monkeypatch.setattr(models, "model_path", lambda model: tmp_path / model)
    monkeypatch.setattr(align, "onnx_emitter", load)
    monkeypatch.setattr(align, "align_words", check)
    time_words, label, seconds = sample_audio.prepare(_choice("align"), "cpu", 1, tmp_path)
    assert not batches and "supplied words" in label and seconds == 10
    for _ in range(4):
        time_words()
    assert batches == [(160000,)] * 4
    monkeypatch.setattr(align, "align_words", lambda *a: (words[:2], 0))
    with pytest.raises(ValueError, match="could not time"):
        time_words()


@pytest.mark.parametrize(
    "words",
    [
        [],
        [{"w": "", "t0": 1, "t1": 2}],
        [{"w": "missing"}],
        [{"w": "backwards", "t0": 1, "t1": 0.8}],
        [{"w": "negative", "t0": -1, "t1": 2}],
        [{"w": "outside", "t0": 9, "t1": 11}],
        [{"w": "nonfinite", "t0": float("nan"), "t1": 2}],
        [{"w": "late", "t0": 1, "t1": 2}, {"w": "early", "t0": 0.8, "t1": 1}],
    ],
)
def test_bad_words_fail_the_pass(words):
    with pytest.raises(ValueError):
        sample_audio._check(words)


def test_stale_model_and_unsupported_device_fail_before_decoding(tmp_path, monkeypatch):
    monkeypatch.setattr(sample_audio, "clip", lambda *a: pytest.fail("no sample"))
    with pytest.raises(ValueError):
        sample_audio.prepare(replace(_choice("speech"), revision="old"), "cpu", 1, tmp_path)
    with pytest.raises(ValueError):
        sample_audio.prepare(_choice("align"), "cuda", 1, tmp_path)


def test_a_short_track_does_not_get_a_ten_second_score(tmp_path, recording):
    sf.write(recording / "take.mp4", np.zeros(8000), 8000, format="WAV")
    with pytest.raises(ValueError, match="incomplete"):
        sample_audio.clip(tmp_path)


def test_detection_uses_mono_samples_without_decoding_words(tmp_path):
    from rushes.engines.ports import EngineCtx

    wav = tmp_path / "probe.wav"
    sf.write(wav, np.ones((16000, 2)) * 0.25, 16000)

    def detect(*, audio):
        assert audio.shape == (16000,) and audio.dtype == np.float32
        return "es", np.float32(0.94), []

    ctx = EngineCtx("cpu", tmp_path, {}, lambda _: None, threads=1)
    req = asr.AsrReq(wav, "small", "auto", detect_only=True)
    result = asr.decode(SimpleNamespace(detect_language=detect), req, ctx, "cpu", "int8")
    assert result.words == [] and result.language == "es" and result.confidence == pytest.approx(0.94)
