"""Local transcript repairs and the distinction between captions and audible speech."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from rushes import transcript_fit as fit
from rushes.stages import cut, qa, transcribe
from rushes.storyboard import pins


def word(a, b, text="word"):
    return {"w": text, "t0": a, "t1": b}


@pytest.mark.parametrize(
    ("bad", "speech", "reason"),
    [
        ([], [(6, 8)], "after the last word"),
        ([word(12, 12.5)], [(6, 8)], "no matching words"),
        ([word(5, 8)], [(5, 8)], "unusually long"),
        ([word(6, 6.02), word(6.02, 6.04), word(6.04, 6.06)], [(6, 6.8)], "squeezed"),
    ],
)
def test_one_local_retry_preserves_surrounding_transcript(bad, speech, reason):
    first = word(0, 0.5)
    words = [first, *bad]
    assert reason in fit.problems(words, speech)[0].reason
    calls = []

    def decode(a, b):
        calls.append((a, b))
        start, end = speech[0]
        return [word(start + i * (end - start) / 4, start + (i + 1) * (end - start) / 4) for i in range(4)]

    fixed, issues = fit.repair(words, speech, 18, decode)
    assert not issues and len(calls) == 1
    assert 0.5 < calls[0][0] < calls[0][1] < 12
    assert fixed[0] is first
    if len(bad) == 1 and bad[0]["t0"] == 12:
        assert fixed[-1] is bad[0]


def test_bad_retry_is_bounded_and_cannot_replace_a_better_transcript():
    calls = []
    words = [word(0, 0.3)]

    def decode(a, b):
        calls.append((a, b))
        return [word(a, b)]

    result, issues = fit.repair(words, [(5, 200)], 200, decode)
    assert result is words and issues
    assert len(calls) == fit.MAX_RETRIES
    assert all(b - a <= fit.WINDOW_S + 1e-6 for a, b in calls)


def test_a_long_recording_has_one_retry_for_every_minute():
    speech = [(300.0 * k + 5, 300.0 * k + 8) for k in range(12)]  # an hour with twelve lines missed
    calls = []
    said = [word(300.0 * k, 300.0 * k + 0.5) for k in range(12)]
    fit.repair(said, speech, 3600, lambda a, b: calls.append((a, b)) or [])
    assert len(calls) == 12


def test_a_missed_line_is_worth_an_uh_but_a_better_time_is_not():
    lines = [word(9.4, 9.9, "we"), word(9.9, 10.8, "measured"), word(10.8, 11.8, "it")]
    said = [word(5, 6, "then"), word(8.9, 9.2, "uh,"), word(12, 12.5, "again")]
    again = [said[0], *lines, said[2]]
    inside = lambda a, b: [w for w in again if a <= w["t0"] and w["t1"] <= b]  # noqa: E731
    found, issues = fit.repair(said, [(5, 6.1), (8.9, 12.5)], 20, inside)
    assert not issues and [w["w"] for w in found] == ["then", "we", "measured", "it", "again"]
    slow = [word(5, 6, "then"), word(6.1, 6.3, "uh,"), word(6.5, 9, "slowly")]
    new = [word(5, 6, "then"), word(6.5, 7.5, "slowly")]
    assert fit.repair(slow, [(5, 7.6)], 20, lambda a, b: new)[0] is slow


@pytest.mark.parametrize("helpful", [1, 2])
def test_a_missed_line_is_heard_with_the_sound_around_it_then_on_its_own(ctx_factory, monkeypatch, helpful):
    ctx = ctx_factory()
    wav = ctx.w("voice16.wav")
    sf.write(wav, np.zeros(16000 * 14), 16000)
    monkeypatch.setattr(fit, "speech_spans", lambda _: [(1, 1.3), (9, 10.5)])
    asked, lengths = [], []

    def fake(_ctx, clip, context):
        asked.append(context)
        lengths.append(sf.info(clip).duration)
        if len(asked) < helpful:
            return []
        lead = 2.5 if len(asked) == 1 else 0.0  # what it hears before the stretch is not asked for
        before = [word(0.2, 0.6, "before")] if lead else []
        return [*before, word(lead + 0.4, lead + 1.1, "hello"), word(lead + 1.1, lead + 1.9, "world")]

    monkeypatch.setattr(transcribe, "faster_whisper", fake)
    found, gaps = transcribe._check_transcript(ctx, wav, [word(1, 1.3)], "faster-whisper", False, [], transcribe.TRIES)
    assert not gaps and [w["w"] for w in found] == ["word", "hello", "world"] and found[1]["t0"] == pytest.approx(9)
    assert asked == [transcribe.STYLE_PROMPTS["en"]] * helpful  # never the prompt that asks for every "uh"
    assert helpful == 1 or lengths[0] == pytest.approx(lengths[1] + 4, abs=0.01)


def test_silence_and_isolated_short_words_do_not_trigger_a_retry():
    words = [word(0.2, 0.22, "I"), word(10, 10.5)]
    assert fit.repair(words, [(0, 0.3), (10, 10.5)], 20, lambda *_: pytest.fail("retried")) == (words, [])


@pytest.mark.parametrize("helpful", [False, True])
def test_retry_uses_short_audio_and_reports_unresolved_speech(ctx_factory, monkeypatch, helpful):
    ctx = ctx_factory()
    wav = ctx.w("voice16.wav")
    sf.write(wav, np.zeros(16000 * 14), 16000)
    monkeypatch.setattr(fit, "speech_spans", lambda _: [(1, 1.3), (9, 10.5)])
    notices = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message: notices.append(message))
    calls = []

    def fake(_ctx, clip, **kwargs):
        calls.append(clip)
        assert sf.info(clip).duration < 3
        return [word(0.4, 1.1, "hello"), word(1.1, 1.9, "world")] if helpful else []

    monkeypatch.setattr(transcribe, "faster_whisper", fake)
    original = [word(1, 1.3)]
    result, gaps = transcribe._check_transcript(ctx, wav, original, "faster-whisper", False, [])
    assert bool(gaps) != helpful
    assert len(calls) == 1 and not calls[0].exists()
    if helpful:
        assert result[1]["t0"] == pytest.approx(9) and not notices
    else:
        assert result is original and "9.00" in notices[0] and "speech" in notices[0]


@pytest.mark.parametrize(("last", "trimmed", "passes"), [(2, [], True), (3, [], False), (2, [1], False)])
def test_pause_gate_uses_only_audible_fillers(ctx_factory, last, trimmed, passes):
    ctx = ctx_factory(**{"render.width": 640, "render.height": 360})
    r = qa.QARun(ctx, {"max_pause": 1.2}, ctx.w("master.mp4"), {})
    r._arts["work/edl.json"] = {
        "pieces": [{"src0": 0, "src1": 4, "out0": 0, "out1": 4}],
        "caption_dropped_words": [1],
        "trimmed_words": trimmed,
    }
    r._arts["work/words.json"] = [word(0, 0.5, "We"), word(1, 1.4, "Uh,"), word(last, last + 0.3, "go")]
    r._arts["work/words_out.json"] = [[0, 0.5, "We"], [last, last + 0.3, "go"]]
    r._arts["work/captions.json"] = {"mode": "off"}
    qa.edit_gates(r)
    assert r.gates["pauses"] is passes
    assert [w[2] for w in r.words_out] == ["We", "go"]
    assert qa.sfx_speech_check([{"span": [1.1, 1.2]}], r.speech_words)[0] == bool(trimmed)


def test_seed_precedes_every_model_load(tmp_path, monkeypatch):
    from rushes.engines import asr
    from rushes.engines.ports import EngineCtx

    events = []

    class Model:
        def __init__(self, *args, **kwargs):
            events.append("load")

        def transcribe(self, *args, **kwargs):
            return [], SimpleNamespace(language="en")

    monkeypatch.setitem(sys.modules, "ctranslate2", SimpleNamespace(set_random_seed=events.append))
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model))
    wav = tmp_path / "voice.wav"
    sf.write(wav, np.zeros(16000), 16000)
    for _ in range(2):
        asr.faster_whisper(asr.AsrReq(wav), EngineCtx("cpu", tmp_path, {}, lambda _: None))
    assert events == [42, "load", 42, "load"]


def test_missing_speech_stops_only_a_cut_that_would_lose_it():
    words = [word(0, 1), word(8, 9)]
    gaps = [{"t0": 2, "t1": 7, "speech_s": 4}]
    first = {"src0": 0, "src1": 2, "out0": 0, "out1": 2}
    last = {"src0": 7, "src1": 9, "out0": 2, "out1": 4}
    cut.check_missing_speech(gaps, [{"src0": 0, "src1": 9}], words)
    cut.check_missing_speech(gaps, [first], words)  # the following sentence was itself removed
    cut.check_missing_speech([{**gaps[0], "speech_s": 1}], [first, last], words)
    with pytest.raises(transcribe.StageFailed, match="2.00–7.00"):
        cut.check_missing_speech(gaps, [first, last], words)
    with pytest.raises(transcribe.StageFailed, match="2.00–7.00"):
        cut.check_missing_speech(gaps, [first], words[:1])


@pytest.mark.parametrize(("by", "seen"), [("person", True), ("profile", False), (None, False)])
def test_only_somebody_can_leave_out_speech_nobody_understood(ctx_factory, monkeypatch, by, seen):
    ctx = ctx_factory()
    if by:
        pins.run_folder(ctx).mkdir(parents=True, exist_ok=True)
        (pins.run_folder(ctx) / pins.FILE).write_text("{}")
    monkeypatch.setattr(pins, "read_artifact", lambda path, name: {"by": by})
    assert pins.approved_by_somebody(ctx) is seen


def test_retry_cannot_drop_reliable_negation():
    words = [word(0, 0.3, "Do"), word(0.3, 0.6, "not"), word(0.6, 3, "go")]
    result, issues = fit.repair(words, [(0, 3)], 3, lambda *_: [word(0, 1.5, "go"), word(1.5, 3, "now")])
    assert result == words and issues
