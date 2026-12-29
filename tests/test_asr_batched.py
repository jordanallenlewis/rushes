"""faster-whisper batched decoding (#517): our own padded speech clips as clip_timestamps, so a long take runs batched
(upstream 1.2.1 raises without clips or VAD) and keeps the short fillers that its own unpadded VAD path drops."""

from __future__ import annotations

import os
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes.engines import asr
from rushes.engines.asr import ASR, AsrReq
from rushes.engines.ports import EngineCtx


def _fake(monkeypatch, tmp_path):
    wav = tmp_path / "voice16.wav"
    sf.write(wav, np.zeros(16000, np.float32), 16000, subtype="PCM_16")
    seen: dict = {}

    class WhisperModel:
        def __init__(self, *a, **k):
            pass

        def transcribe(self, audio, **kw):
            seen["sequential"] = kw
            return iter([]), types.SimpleNamespace(language="en")

    class BatchedInferencePipeline:
        def __init__(self, model):
            pass

        def transcribe(self, audio, **kw):
            seen["batched"] = kw
            w = types.SimpleNamespace(word=" uh", start=1.0, end=1.2)
            return iter([types.SimpleNamespace(words=[w])]), types.SimpleNamespace(language="en")

    fw = types.SimpleNamespace(WhisperModel=WhisperModel, BatchedInferencePipeline=BatchedInferencePipeline)
    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path)
    monkeypatch.setitem(sys.modules, "faster_whisper", fw)
    monkeypatch.setattr(asr, "speech_clips", lambda samples: [{"start": 0.0, "end": 1.5}])

    def run(req, backend="cpu"):
        return ASR.engines()["asr/faster-whisper"].fn(req, EngineCtx(backend, tmp_path, {}, lambda m: None))

    return wav, seen, run


@pytest.mark.parametrize(("batched", "backend", "want"), [("on", "cpu", True), ("auto", "cpu", False), ("off", "cpu", False)])
def test_batched_only_when_asked_or_on_cuda(monkeypatch, tmp_path, batched, backend, want):
    wav, seen, run = _fake(monkeypatch, tmp_path)
    res = run(AsrReq(wav, "tiny", "en", "p", "p, X.", batched), backend)
    if want:
        kw = seen["batched"]
        assert kw["clip_timestamps"] == [{"start": 0.0, "end": 1.5}] and kw["vad_filter"] is False
        assert kw["hotwords"] == "p, X." and kw["batch_size"] == asr.BATCH_SIZE and kw["word_timestamps"] is True
        assert res.decode == "batched: 1 clips" and res.words == [{"w": "uh", "t0": 1.0, "t1": 1.2}]
    else:
        assert "batched" not in seen and res.decode == "sequential"
        assert seen["sequential"]["hallucination_silence_threshold"] == asr.HALLUCINATION_SILENCE_S


def test_speech_clips_are_padded_and_merged_under_one_window(monkeypatch):
    sr = 16000
    got = {}

    def fake_vad(audio, opts, sampling_rate):
        got["opts"] = opts
        secs = [(0.5, 10.0), (11.0, 25.0), (26.0, 31.0), (40.0, 45.0)]
        return [{"start": int(a * sr), "end": int(b * sr)} for a, b in secs]

    monkeypatch.setitem(
        sys.modules, "faster_whisper.vad", types.SimpleNamespace(VadOptions=lambda **k: k, get_speech_timestamps=fake_vad)
    )
    clips = asr.speech_clips(np.zeros(sr, np.float32))
    assert clips == [{"start": 0.5, "end": 25.0}, {"start": 26.0, "end": 45.0}]
    assert all(c["end"] - c["start"] <= asr.CLIP_MAX_S for c in clips)
    assert got["opts"]["speech_pad_ms"] == asr.SPEECH_PAD_MS and got["opts"]["max_speech_duration_s"] == asr.CLIP_MAX_S


@pytest.mark.slow
@pytest.mark.skipif(
    os.environ.get("RUSHES_ASR_SMOKE") != "1", reason="downloads the tiny model; the fresh-install CI job sets RUSHES_ASR_SMOKE=1"
)
def test_a_five_minute_take_runs_batched_with_the_real_library(tmp_path):
    """The upstream error this avoids: BatchedInferencePipeline without clips or VAD on audio of 30 s or more."""
    fw = pytest.importorskip("faster_whisper")
    take = Path(__file__).resolve().parents[1] / "examples" / "sample-take" / "take.mp4"
    wav = tmp_path / "voice16.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-stream_loop", "-1", "-i", str(take), "-t", "300", "-vn", "-ar", "16000", "-ac", "1",
         "-c:a", "pcm_s16le", str(wav)],
        check=True,
    )  # fmt: skip
    samples, _ = sf.read(wav, dtype="float32")
    from rushes.speech_model import fetch_reviewed

    folder = fetch_reviewed("tiny")
    model = fw.WhisperModel(str(folder), device="cpu", compute_type="int8", local_files_only=True)
    with pytest.raises(RuntimeError, match="No clip timestamps"):
        fw.BatchedInferencePipeline(model).transcribe(samples, vad_filter=False)
    res = ASR.engines()["asr/faster-whisper"].fn(
        AsrReq(wav, "tiny", "en", batched="on"), EngineCtx("cpu", tmp_path, {}, lambda m: None)
    )
    assert res.decode.startswith("batched") and len(res.words) > 100 and res.words[-1]["t1"] > 240


def test_alignment_guard_takes_the_batched_frame_list():
    """The batched pipeline passes one frame count per clip; the short-window guard must not compare a list to an int."""
    seen = {}

    class Base:
        def find_alignment(self, tokenizer, text_tokens, encoder_output, num_frames, *a, **k):
            seen["num_frames"] = num_frames
            return [["w"] for _ in text_tokens]

    model = asr._aligned_model_class(Base)()
    assert model.find_alignment(None, [[1], [2]], None, [1500, 1]) == [["w"], ["w"]]
    assert seen["num_frames"] == [1500, asr.MIN_ALIGN_FRAMES]
    assert model.find_alignment(None, [[1]], None, 1) == [[]]


def test_a_short_rest_of_a_recording_gets_no_more_text_than_fits_in_it():
    """0.9 s of a cut-off word cost 48 s of guessing, up to 448 tokens each. A guess that runs on is not taken; a whole
    window, and another language, whose letters can need several tokens each, are decoded as before."""
    import dataclasses

    @dataclasses.dataclass
    class Options:
        max_new_tokens: int | None = None
        best_of: int = 5
        temperatures: tuple = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)

    asked, lengths = [], []

    class Base:
        def encode(self, features):
            return features.shape

        def generate_with_fallback(self, encoder_output, prompt, tokenizer, options):
            asked.append((options.max_new_tokens, options.best_of, len(options.temperatures)))
            n = min(lengths.pop(0) if lengths else 5, options.max_new_tokens or 448)
            return types.SimpleNamespace(no_speech_prob=0.0, sequences_ids=[[1] * n]), -0.5, options.temperatures[0], 1.0

    model = asr._aligned_model_class(Base)()
    english, hindi = types.SimpleNamespace(language_code="en"), types.SimpleNamespace(language_code="hi")

    def ask(frames, tokenizer=english, options=None):
        features = np.zeros((80, 3000), "float32")
        features[3:, :frames] = 0.5
        assert model.encode(features) == (80, 3000)
        asked.clear()
        return model.generate_with_fallback(None, [], tokenizer, options or Options())

    for frames, limit in ((0, 24), (90, 35), (999, 144)):
        assert len(ask(frames)[0].sequences_ids[0]) == 5 and asked == [(limit, 1, 3)]
    for frames, tokenizer in ((1000, english), (3000, english), (90, hindi)):
        ask(frames, tokenizer)
        assert asked == [(None, 5, 6)]
    ask(90, options=Options(max_new_tokens=5))
    assert asked == [(5, 5, 6)]
    lengths[:] = [448, 9]
    got = ask(90)
    assert len(got[0].sequences_ids[0]) == 9 and got[2] == 0.4 and len(asked) == 2
    lengths[:] = [448, 448, 448]
    result, logprob, _, _ = ask(90)
    assert result.no_speech_prob == 1.0 and logprob < -1.0 and len(asked) == 3  # upstream leaves such a window out


def test_empty_vad_retries_sequentially(monkeypatch, tmp_path):
    wav, seen, run = _fake(monkeypatch, tmp_path)
    monkeypatch.setattr(asr, "speech_clips", lambda samples: [])
    res = run(AsrReq(wav, "tiny", "auto", batched="on"))
    assert res.decode == "sequential" and res.language == "en"
    assert seen["sequential"]["hallucination_silence_threshold"] == asr.HALLUCINATION_SILENCE_S
