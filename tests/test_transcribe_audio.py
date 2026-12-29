"""faster-whisper gets decoded samples, never a path (a path makes it decode through PyAV, whose API moves)."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes.stages import transcribe


class _Ctx:
    """The parts of a stage context the faster-whisper engine reads."""

    caps: dict = {}
    profile = types.SimpleNamespace(section=lambda _name: {})  # engine params read <family>.params from the profile

    def compute_threads(self) -> int:
        return 2

    def p(self, key, default=None):
        return {"transcribe.model": "tiny", "transcribe.language": "en", "hardware.accel": "cpu"}.get(key, default)


def test_faster_whisper_is_given_float32_mono_samples(tmp_path, monkeypatch):
    sr = 16000
    tone = (0.25 * np.sin(2 * np.pi * 220 * np.arange(sr) / sr)).astype(np.float32)
    wav = tmp_path / "voice16.wav"
    sf.write(wav, tone, sr, subtype="PCM_16")
    seen = {}

    class WhisperModel:
        def __init__(self, *a, **k):
            pass

        def transcribe(self, audio, **kw):
            seen["audio"] = audio
            w = types.SimpleNamespace(word=" hello", start=np.float64(0.1), end=np.float64(0.4))  # array input gives numpy times
            return iter([types.SimpleNamespace(words=[w])]), types.SimpleNamespace(language="en")

    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path)
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=WhisperModel))
    # the decoding lives in the asr engine (rushes.engines.asr) that transcribe.faster_whisper runs
    from rushes.engines.asr import ASR, AsrReq
    from rushes.engines.ports import EngineCtx

    eng = ASR.engines()["asr/faster-whisper"]
    result = eng.fn(AsrReq(wav, "tiny", "en"), EngineCtx("cpu", tmp_path, {}, lambda m: None))
    words = result.words
    audio = seen["audio"]
    assert isinstance(audio, np.ndarray) and audio.dtype == np.float32 and audio.ndim == 1
    assert len(audio) == sr and abs(float(np.abs(audio).max()) - 0.25) < 1e-3
    assert words == [{"w": "hello", "t0": 0.1, "t1": 0.4}]
    assert result.language == "en"
    assert all(type(w[k]) is float for w in words for k in ("t0", "t1"))


@pytest.mark.slow
@pytest.mark.skipif(
    os.environ.get("RUSHES_ASR_SMOKE") != "1", reason="downloads the tiny model; the fresh-install CI job sets RUSHES_ASR_SMOKE=1"
)
def test_real_faster_whisper_transcribes_the_sample_take(tmp_path):
    pytest.importorskip("faster_whisper")
    take = Path(__file__).resolve().parents[1] / "examples" / "sample-take" / "take.mp4"
    wav = tmp_path / "voice16.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(take), "-t", "8", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav)],
        check=True,
    )
    from rushes.engines.asr import ASR
    from rushes.engines.ports import BoundEngine

    ctx = _Ctx()
    ctx.state, ctx.stage, ctx.events = {}, "transcribe", types.SimpleNamespace(device=lambda *a, **k: None)
    ctx.work = tmp_path / "work"
    ctx.engines = types.SimpleNamespace(select=lambda port: BoundEngine(ASR.engines()["asr/faster-whisper"], ("cpu",)))
    from rushes.speech_model import fetch_reviewed

    fetch_reviewed(transcribe.faster_whisper_model(ctx))
    words = transcribe.faster_whisper(ctx, wav)
    assert any(w["w"].lower().strip(".,") == "welcome" for w in words)


def test_hub_token_warning_never_reaches_the_user_log(tmp_path, monkeypatch, capfd, caplog):
    """CI2 (#11): huggingface_hub's "unauthenticated requests ... set a HF_TOKEN" warning, raised while
    faster-whisper loads its model, is silenced (logger and warnings alike); other hub errors still show."""
    import logging
    import warnings

    sr = 16000
    wav = tmp_path / "voice16.wav"
    sf.write(wav, np.zeros(sr, np.float32), sr, subtype="PCM_16")
    text = "Warning: You are sending unauthenticated requests to the HF Hub. Please set a HF_TOKEN to enable higher rate limits"

    class WhisperModel:
        def __init__(self, *a, **k):
            hub = logging.getLogger("huggingface_hub.utils._http")  # created lazily, as the hub does on first request
            hub.warning(text)
            warnings.warn(text, UserWarning, stacklevel=1)
            hub.error("a real hub error")

        def transcribe(self, audio, **kw):
            return iter([]), None

    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path)
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=WhisperModel))
    from rushes.engines.asr import ASR, AsrReq
    from rushes.engines.ports import EngineCtx

    eng = ASR.engines()["asr/faster-whisper"]  # the model loads in the asr engine (ADR 0020)
    logging.root.manager.loggerDict.pop("huggingface_hub.utils._http", None)  # not created before the load
    level = logging.getLogger("huggingface_hub").level
    with warnings.catch_warnings(record=True) as got:
        warnings.simplefilter("always")
        caplog.set_level(logging.DEBUG)
        eng.fn(AsrReq(wav, "tiny", "en"), EngineCtx("cpu", tmp_path, {}, lambda m: None))
    out = capfd.readouterr()
    assert "HF_TOKEN" not in out.err + out.out
    assert not [r for r in caplog.records if "HF_TOKEN" in r.getMessage()]
    assert not [w for w in got if "HF_TOKEN" in str(w.message)]
    assert any("a real hub error" in r.getMessage() for r in caplog.records)
    assert logging.getLogger("huggingface_hub").level == level  # restored


def test_hub_token_warning_is_dropped_from_handlers_and_loggers_made_during_the_load(capfd):
    """Re-review: no basicConfig; a hub module logger outside the known list and a handler the hub adds to its own
    logger inside the load are both created lazily, and the HF_TOKEN line still never shows; other lines do."""
    import io

    from rushes.stages.transcribe import _quiet_hub

    text = "You are sending unauthenticated requests to the HF Hub. Please set a HF_TOKEN to enable higher rate limits"
    buf = io.StringIO()
    parent = logging.getLogger("huggingface_hub")
    logging.root.manager.loggerDict.pop("huggingface_hub.hf_api", None)
    handler = logging.StreamHandler(buf)
    handle_before = logging.Logger.handle
    try:
        with _quiet_hub():
            parent.addHandler(handler)  # the hub configures its library logger on first use
            api = logging.getLogger("huggingface_hub.hf_api")
            api.warning(text)
            api.warning("a real hub warning")
    finally:
        parent.removeHandler(handler)
    out = capfd.readouterr()
    assert "HF_TOKEN" not in buf.getvalue() + out.err + out.out
    assert "a real hub warning" in buf.getvalue()
    assert logging.Logger.handle is handle_before  # restored


def test_a_late_dispatch_after_the_quiet_context_closes_still_logs(caplog):
    """A thread already inside the patched ``Logger.handle`` when the last context closes must not raise."""
    import logging

    from rushes.stages import transcribe

    with transcribe._quiet_hub():
        pass
    log = logging.getLogger("rushes.test.late")
    rec = log.makeRecord(log.name, logging.WARNING, __file__, 1, "still shown", None, None)
    with caplog.at_level(logging.WARNING, logger=log.name):
        transcribe._quiet_handle(log, rec)
    assert "still shown" in caplog.text
    assert logging.Logger.handle is transcribe._ORIG_HANDLE


def test_quiet_hub_is_safe_when_stages_overlap():
    """Review (ADR 0020): two stages loading models at once enter and leave in any order; the warning filters are the
    same afterwards (warnings.catch_warnings swaps a process-wide list and would leak one context's filter)."""
    import threading
    import warnings

    from rushes.stages.transcribe import _quiet_hub

    with _quiet_hub():  # the permanent filter is in place from the first load on
        pass
    before = list(warnings.filters)
    a_in, b_in, a_out = threading.Event(), threading.Event(), threading.Event()

    def a():
        with _quiet_hub():
            a_in.set()
            b_in.wait(5)
        a_out.set()

    def b():
        a_in.wait(5)
        with _quiet_hub():
            b_in.set()
            a_out.wait(5)

    ts = [threading.Thread(target=a), threading.Thread(target=b)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert list(warnings.filters) == before


def test_quiet_hub_never_removes_a_filter_the_embedding_app_installed():
    """Review: an app that installed the same HF_TOKEN filter keeps it after a model load."""
    import warnings

    from rushes.stages import transcribe

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r"(?is).*(HF_TOKEN|unauthenticated requests)")
        before = list(warnings.filters)
        with transcribe._quiet_hub():
            assert list(warnings.filters) == before  # nothing scoped: one permanent filter, set at import
        assert list(warnings.filters) == before


def test_a_last_window_too_short_to_align_gets_no_words_instead_of_failing(tmp_path, monkeypatch):
    """A segment that ends a frame before the end of the audio leaves a 1-frame window. faster-whisper 1.2 still
    decodes it, CTranslate2 returns no alignment pairs, and its find_alignment indexed that empty array (IndexError:
    boolean index did not match), failing the whole transcript. The guarded model gives that window no words."""
    sr = 16000
    wav = tmp_path / "voice16.wav"
    sf.write(wav, np.zeros(sr, np.float32), sr, subtype="PCM_16")
    aligned_frames = []

    class WhisperModel:
        def __init__(self, *a, **k):
            pass

        def find_alignment(self, tokenizer, text_tokens, encoder_output, num_frames, median_filter_width=7):
            # what faster-whisper 1.2 does with the zero alignment pairs CTranslate2 returns for a 1-frame window
            alignments = [] if num_frames < 2 else [(0, 0), (1, num_frames // 2)]
            text_indices = np.array([p[0] for p in alignments])
            time_indices = np.array([p[1] for p in alignments])
            jumps = np.pad(np.diff(text_indices), (1, 0), constant_values=1).astype(bool)
            times = time_indices[jumps] / 50
            aligned_frames.append(num_frames)
            return [[{"word": " hello", "start": float(times[0]), "end": float(times[-1])}] for _ in text_tokens]

        def transcribe(self, audio, **kw):
            def segments():
                for frames in (3000, 1):  # a full window, then the 1-frame remainder
                    (found,) = self.find_alignment(None, [[1]], None, frames)
                    yield types.SimpleNamespace(
                        words=[types.SimpleNamespace(word=w["word"], start=w["start"], end=w["end"]) for w in found]
                    )

            return segments(), types.SimpleNamespace(language="en")

    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path)
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=WhisperModel))
    from rushes.engines.asr import ASR, AsrReq
    from rushes.engines.ports import EngineCtx

    with pytest.raises(IndexError):  # the unguarded library path this reproduces
        WhisperModel().find_alignment(None, [[1]], None, 1)
    aligned_frames.clear()
    result = ASR.engines()["asr/faster-whisper"].fn(AsrReq(wav, "tiny", "en"), EngineCtx("cpu", tmp_path, {}, lambda m: None))
    assert result.words == [{"w": "hello", "t0": 0.0, "t1": 30.0}]
    assert aligned_frames == [3000]  # the 1-frame window never reached the library's alignment
