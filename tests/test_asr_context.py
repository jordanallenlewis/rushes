"""ASR context and flags (DESIGN P0.8: OSS-01, 02, 10, 11): the primer and the vocabulary reach every recogniser window,
hallucinations in long pauses are checked, and whisper-cli carries its prompt and uses the stage's CPU share."""

from __future__ import annotations

import inspect
import json
import sys
import types

import numpy as np
import pytest
import soundfile as sf

from rushes.engines.asr import ASR, HALLUCINATION_SILENCE_S, AsrReq
from rushes.engines.ports import EngineCtx
from rushes.engines.remote import encode_value
from rushes.stages import transcribe as tr

PRIMER = tr.VERBATIM_PROMPTS["en"]


def _capture(monkeypatch, tmp_path):
    wav = tmp_path / "voice16.wav"
    sf.write(wav, np.zeros(1600, np.float32), 16000, subtype="PCM_16")
    seen: dict = {}

    class WhisperModel:
        def __init__(self, *a, **k):
            pass

        def transcribe(self, audio, **kw):
            seen.update(kw)
            return iter([]), types.SimpleNamespace(language="en")

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=WhisperModel))
    run = ASR.engines()["asr/faster-whisper"].fn
    return wav, seen, lambda req: run(req, EngineCtx("cpu", tmp_path, {}, lambda m: None))


def test_context_goes_to_every_window_as_hotwords(monkeypatch, tmp_path):
    """faster-whisper 1.2.1 with condition_on_previous_text off resets the prompt after each 30 s window, so the
    initial prompt alone primes only the first; hotwords are in every window's prompt."""
    wav, seen, run = _capture(monkeypatch, tmp_path)
    ctx_text = tr.asr_context(PRIMER, ["Siobhan Nguyen", "GISTEMP"])
    run(AsrReq(wav, "tiny", "en", PRIMER, ctx_text))
    assert seen["hotwords"] == ctx_text and seen["initial_prompt"] is None  # the primer is in the hotwords already
    assert seen["hallucination_silence_threshold"] == HALLUCINATION_SILENCE_S == 2.0
    assert seen["word_timestamps"] is True and seen["vad_filter"] is False and seen["condition_on_previous_text"] is False


def test_without_context_the_old_request_is_unchanged(monkeypatch, tmp_path):
    wav, seen, run = _capture(monkeypatch, tmp_path)
    run(AsrReq(wav, "tiny", "en", PRIMER))
    assert seen["initial_prompt"] == PRIMER and seen["hotwords"] is None


def test_the_installed_faster_whisper_takes_these_arguments():
    fw = pytest.importorskip("faster_whisper")
    params = inspect.signature(fw.WhisperModel.transcribe).parameters
    assert {"hotwords", "hallucination_silence_threshold", "initial_prompt", "condition_on_previous_text"} <= set(params)
    # the upstream behaviour this relies on: hotwords are added to the prompt of every window (get_prompt)
    src = inspect.getsource(fw.WhisperModel.get_prompt)
    assert "hotwords" in src and "previous_tokens" in src


def test_hotwords_are_optional_on_the_wire(tmp_path):
    """A worker on an older build ignores the field instead of refusing the job."""
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"x")
    doc = encode_value(AsrReq(wav, "tiny", "en", "p", "p, X."), {})
    assert doc["fields"]["hotwords"] == "p, X." and doc["optional"] == ["hotwords"]


def test_vocabulary_pack_dedupes_caps_and_keeps_order(ctx_factory):
    vocab = ["Siobhan Nguyen", "GISTEMP", "  gistemp ", "Ollama"]
    ctx = ctx_factory(**{"transcribe.vocabulary": vocab, "lint.proper": {"rushes": "Rushes", "ollama": "Ollama"}})
    assert tr.asr_vocabulary(ctx) == (["Siobhan Nguyen", "GISTEMP", "Ollama", "Rushes"], 0)
    many = ctx_factory(**{"transcribe.vocabulary": [f"Term{i}" for i in range(tr.VOCAB_MAX + 5)]})
    terms, dropped = tr.asr_vocabulary(many)
    assert len(terms) == tr.VOCAB_MAX and dropped == 5 and terms[0] == "Term0"
    assert tr.asr_vocabulary(ctx_factory()) == ([], 0)


def test_context_text():
    assert tr.asr_context(None, []) is None
    assert tr.asr_context(PRIMER, []) == PRIMER
    assert tr.asr_context(None, ["A", "B c"]) == "A, B c."
    assert tr.asr_context(PRIMER, ["A"]) == PRIMER + " A."


def test_whisper_cli_carries_the_context_and_uses_the_stage_share(ctx_factory, monkeypatch, tmp_path):
    model = tmp_path / "ggml-small.bin"
    model.write_bytes(b"x")
    monkeypatch.setenv("RUSHES_WHISPER_BIN", "/bin/true")
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", str(model))
    ctx = ctx_factory(**{"transcribe.language": "en"})
    calls = []

    def fake_run(argv, **_k):
        calls.append([str(a) for a in argv])
        ctx.w("whisper.json").parent.mkdir(parents=True, exist_ok=True)
        ctx.w("whisper.json").write_text(json.dumps({"transcription": []}))

    monkeypatch.setattr(tr, "run", fake_run)
    from rushes import compute

    with compute.share(3):
        tr.whisper_cpp(ctx, tmp_path / "v.wav", PRIMER, context=tr.asr_context(PRIMER, ["GISTEMP"]))
    argv = calls[0]
    assert argv[argv.index("--prompt") + 1] == PRIMER + " GISTEMP." and "--carry-initial-prompt" in argv
    assert argv[argv.index("-t") + 1] == "3"
    with compute.share(16):
        tr.whisper_cpp(ctx, tmp_path / "v.wav")
    assert calls[-1][calls[-1].index("-t") + 1] == str(tr.WHISPER_CPP_THREADS_MAX)  # ggml spin-waits when oversubscribed
    calls.pop()
    assert "-mc" not in argv  # whisper.cpp v1.9.6: a zero text context drops the carried prompt as well
    tr.whisper_cpp(ctx, tmp_path / "v.wav")
    assert "--prompt" not in calls[1] and "--carry-initial-prompt" not in calls[1]
