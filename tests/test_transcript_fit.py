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


def _retried(ctx, monkeypatch, retry, tries=transcribe.TRIES):
    """``SAID`` after its hole from 8.6 to 11 s was heard again from 8.1 to 11.5 s, and what the retry heard, in take time."""
    wav = ctx.w("voice16.wav")
    sf.write(wav, np.zeros(16000 * 20), 16000)
    monkeypatch.setattr(fit, "speech_spans", lambda _: [(7.5, 14.5)])
    lengths = []

    def fake(_ctx, clip, context):
        lengths.append(sf.info(clip).duration)
        first = 5.6 if lengths[-1] > 5 else 8.1
        return [w | {"t0": w["t0"] - first, "t1": w["t1"] - first} for w in retry if w["t0"] >= first]

    monkeypatch.setattr(transcribe, "faster_whisper", fake)
    found, _ = transcribe._check_transcript(ctx, wav, SAID, "faster-whisper", False, [], tries)
    assert lengths[0] == pytest.approx(7.4 if any(tries[0]) else 3.4, abs=0.021)
    return " ".join(w["w"] for w in found)


SAID = [
    *(word(7.5, 7.9, "then"), word(7.9, 8.1, "we"), word(8.1, 8.6, "do")),
    *(word(11.0, 11.5, "to"), word(11.5, 11.7, "you."), word(11.7, 13.0, "Yes."), word(13.0, 14.5, "Good.")),
]
LINE = [word(8.4, 8.8, "do"), word(8.8, 9.4, "not"), word(9.4, 10.2, "sell"), word(10.2, 11.0, "it")]
WHOLE = "then we do not sell it to you. Yes. Good."


@pytest.mark.parametrize("tries", [transcribe.TRIES, ((0.0, 0.0),)])
def test_a_retry_never_doubles_the_word_beside_it(ctx_factory, monkeypatch, tries):
    late = [word(7.6, 8.0, "Then"), word(8.1, 8.3, "we"), *LINE, word(11.0, 11.5, "to")]
    assert _retried(ctx_factory(), monkeypatch, late, tries) == WHOLE
    early = [*LINE, word(11.0, 11.3, "to"), word(11.35, 11.5, "you."), word(11.6, 12.9, "yes")]
    assert _retried(ctx_factory(), monkeypatch, early, tries) == WHOLE


def test_a_retry_never_doubles_two_words(ctx_factory, monkeypatch):
    late = [word(8.1, 8.2, "then"), word(8.2, 8.3, "we,"), *LINE, word(11.0, 11.5, "to")]
    assert _retried(ctx_factory(), monkeypatch, late) == WHOLE


def test_a_word_that_was_said_twice_stays_twice(ctx_factory, monkeypatch):
    twice = [word(7.8, 8.0, "we"), word(8.1, 8.3, "we"), *LINE, word(11.0, 11.5, "to")]
    assert _retried(ctx_factory(), monkeypatch, twice) == WHOLE.replace("we", "we we")
    apart = [word(8.1, 8.5, "do"), word(8.8, 9.4, "we"), word(9.4, 11.0, "sell"), word(11.0, 11.5, "to")]
    assert _retried(ctx_factory(), monkeypatch, apart) == "then we do we sell to you. Yes. Good."


def test_a_retry_is_not_refused_for_a_word_it_timed_just_outside(ctx_factory, monkeypatch):
    """It heard the whole line, and "do" a little before the stretch: to refuse it means listening once more."""
    rest = [word(8.8, 9.4, "not"), word(9.4, 10.2, "sell"), word(10.2, 11.0, "it")]
    lead = [word(7.2, 7.5, "then"), word(7.5, 7.8, "we"), word(7.8, 8.05, "Do")]
    assert _retried(ctx_factory(), monkeypatch, [*lead, *rest, word(11.0, 11.5, "to")], transcribe.TRIES[:1]) == WHOLE
    trail = [word(11.55, 11.8, "to"), word(11.8, 12.0, "you."), word(12.0, 12.9, "Yes.")]
    assert _retried(ctx_factory(), monkeypatch, [word(8.1, 8.6, "do"), *rest, *trail], transcribe.TRIES[:1]) == WHOLE


def test_words_the_retry_heard_later_than_they_stood_move_with_those_after_them(monkeypatch):
    """The last words of the stretch stood in the hole they were stretched over; the retry says when they really came."""
    said = [
        word(4.0, 4.5, "before"),
        word(5.0, 9.0, "That"),
        word(9.5, 9.7, "is"),
        word(11.7, 12.1, "the"),
        word(12.1, 14.0, "idea."),
    ]
    new = [word(5.0, 7.5, "sold"), word(7.5, 9.4, "here.")]
    trail = [word(11.5, 11.8, "That"), word(11.8, 12.0, "is"), word(12.0, 12.2, "the"), word(12.2, 13.9, "idea.")]
    monkeypatch.setattr(fit, "windows", lambda *_: [(5.0, 11.2)])
    result, issues = fit.repair(
        said, [(4.0, 9.4), (11.5, 14.0)], 30, lambda a, b: fit.with_edges(said, new, a, b, said[:1], trail)
    )
    assert " ".join(w["w"] for w in result) == "before sold here. That is the idea."
    assert result[3]["t0"] == 11.5 and all(x["t1"] <= y["t0"] for x, y in zip(result, result[1:]))
    # what the retry heard out there is not what stood there: the old words stay
    trail[2] = word(12.0, 12.2, "a")
    kept, _ = fit.repair(said, [(4.0, 9.4), (11.5, 14.0)], 30, lambda a, b: fit.with_edges(said, new, a, b, said[:1], trail))
    assert "the idea." in " ".join(w["w"] for w in kept)


def test_a_word_that_belongs_before_the_stretch_is_not_taken_into_it():
    row = lambda *ws: [word(a, a + 0.2, w) for a, w in ws]  # noqa: E731
    words = row((7.0, "we"), (8.0, "we"), (12.0, "end"))
    lead, new = row((6.9, "we")), row((8.1, "we"), (9.0, "sell"))
    assert fit.with_edges(words, new, 8.0, 10.0, lead, []) == new
    assert fit.with_edges(words, new[1:], 8.0, 10.0, [], []) == new[1:]
    assert [w["w"] for w in fit.with_edges(row((5.0, "oh"), (8.0, "we")), new[1:], 8.0, 10.0, row((7.7, "we")), [])] == [
        "we",
        "sell",
    ]


def test_a_retry_makes_up_no_words_where_nobody_speaks(ctx_factory, monkeypatch):
    ctx = ctx_factory()
    wav = ctx.w("voice16.wav")
    sf.write(wav, np.zeros(16000 * 14), 16000)
    monkeypatch.setattr(fit, "speech_spans", lambda _: [(1, 1.3), (9, 10.5)])
    lines = [word(0.0, 0.2, "Thanks."), word(0.4, 1.5, "hello")]
    monkeypatch.setattr(transcribe, "faster_whisper", lambda _ctx, clip, context: [dict(w) for w in lines])
    found, _ = transcribe._check_transcript(
        ctx, wav, [word(1, 1.3)], "faster-whisper", False, [], ((0.0, 0.0),), voice=[(1, 1.3), (9.7, 10.5)]
    )
    assert [w["w"] for w in found] == ["word", "hello"]


def test_only_missing_words_are_listened_to_twice(ctx_factory, monkeypatch):
    """A word with an impossible time is heard again once; the try with the sound around it is for missing speech."""
    ctx = ctx_factory()
    wav = ctx.w("voice16.wav")
    sf.write(wav, np.zeros(16000 * 14), 16000)
    monkeypatch.setattr(fit, "speech_spans", lambda _: [(1, 4)])
    asked = []
    monkeypatch.setattr(transcribe, "faster_whisper", lambda _ctx, clip, context: asked.append(clip) or [])
    transcribe._check_transcript(ctx, wav, [word(1, 4)], "faster-whisper", False, [], transcribe.TRIES)
    assert len(asked) == 1


def test_a_word_stretched_over_missing_ones_is_heard_again_with_them():
    asked = []
    words = [word(1, 1.5, "say"), word(4, 8, "that"), word(12, 12.4, "is"), word(30, 33, "far")]
    fit.repair(words, [(1, 3.5), (4, 11), (30, 33)], 40, lambda a, b: asked.append((a, b)) or [], timing=False)
    assert len(asked) == 1 and asked[0][0] <= 1.5 and 11 <= asked[0][1] < 20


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
    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path)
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
