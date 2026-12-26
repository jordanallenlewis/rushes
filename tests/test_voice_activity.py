"""A loud, steady background between the sentences is not voice (``rushes.voice_activity``)."""

from __future__ import annotations

import sys

import numpy as np
import pytest

from rushes import edges, voice_activity
from rushes.voice_activity import speech_spans, spoken, without_background

HOP = edges.HOP


def envelope(between: float) -> np.ndarray:
    """6 s of level: two sentences (1..2.5 s and 4..5 s, about -20 dB), ``between`` dB around them, a few real gaps."""
    env = np.full(round(6 / HOP), between, float)
    for a, b in SPEECH:
        env[round(a / HOP) : round(b / HOP)] = -20.0
    env[: round(0.4 / HOP)] = -60.0  # a short true silence sets the quiet level
    return env


SPEECH = [(1.0, 2.5), (4.0, 5.0)]


def test_quiet_pauses_change_nothing():
    env = envelope(-60.0)
    assert without_background(env, SPEECH) is env


def test_breaths_in_a_quiet_room_change_nothing():
    env = envelope(-60.0)
    env[round(2.7 / HOP) : round(3.1 / HOP)] = -40.0  # 0.4 s of 3.2 s between the sentences
    assert without_background(env, SPEECH) is env


def test_a_background_with_dips_is_not_voice():
    """A cabin on a compressed feed: loud for less than half of the time between the sentences, silent in the dips."""
    env = envelope(-60.0)
    env[round(2.7 / HOP) : round(3.9 / HOP)] = -30.0
    clean = without_background(env, SPEECH)
    assert clean is not env
    assert (clean[round(2.7 / HOP) : round(3.8 / HOP)] <= edges.speech_relative_floor(env)).all()


def test_steady_background_is_not_voice():
    env = envelope(-28.0)
    floor = edges.speech_relative_floor(env)
    voiced = env > floor + edges.VOICED_DB
    assert voiced[round(3.2 / HOP)]  # by level alone the background reads as voice: the reported case
    clean = without_background(env, SPEECH)
    assert not (clean[round(2.6 / HOP) : round(3.8 / HOP)] > floor + edges.VOICED_DB).any()
    assert (clean[round(1.0 / HOP) : round(2.5 / HOP)] == -20.0).all()  # the words are left as they are


def test_a_word_that_is_cut_off_is_still_voice_at_the_edge():
    env = envelope(-28.0)
    end = round(4.5 / HOP)  # the edit ends inside the second sentence
    clean = without_background(env[:end], [(1.0, 2.5), (4.0, 4.5)])
    assert clean[-1] == -20.0


def test_without_a_detector_the_level_decides(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "faster_whisper.vad", None)
    assert speech_spans(tmp_path / "voice.wav") is None
    env = envelope(-28.0)
    assert without_background(env, None) is env and without_background(env, []) is env
    monkeypatch.setattr(voice_activity, "envelope_file", lambda path, hop: env)
    assert voice_activity.voice_envelope(tmp_path / "voice.wav") is env


def test_a_few_words_beside_a_long_roar_leave_a_quiet_start():
    """Four short words a few dB over a loudspeaker's hiss, then a roar: most of the take is one even level once the roar
    is taken out, which is not somebody talking throughout."""
    rng = np.random.default_rng(3)
    env = -34.0 + rng.uniform(-2, 2, round(60 / HOP))
    words = [(3.0, 4.8), (10.0, 11.3), (15.0, 16.3), (20.0, 21.6), (53.0, 54.2)]
    for a, b in words:
        env[round(a / HOP) : round(b / HOP)] = -29.0
    env[round(30 / HOP) : round(50 / HOP)] = -2.0
    clean = without_background(env, words)
    floor = edges.speech_relative_floor(clean)
    thr = floor + edges.VOICED_DB
    assert not (clean[:280] > thr).any() and not (clean[round(31 / HOP) : round(49 / HOP)] > thr).any()
    assert all((clean[round(a / HOP) : round(b / HOP)] > thr).all() for a, b in words)
    sents = [{"id": k, "w0": k, "w1": k} for k in range(len(words))]
    said = [{"w": "ten.", "t0": a, "t1": b} for a, b in words]
    assert edges.edge_fragments(said, sents, clean, 60.0, floor) == {"start": None, "end": None}


def test_a_short_roar_in_a_long_recording_is_not_the_voice(monkeypatch):
    env = np.full(round(60 / HOP), -65.0)
    env[round(14 / HOP) : round(17 / HOP)] = -12.0
    monkeypatch.setattr(voice_activity, "envelope_file", lambda *_: env)
    words = [{"w": "Jump!", "t0": 15.0, "t1": 15.5}]
    sents = [{"id": 0, "w0": 0, "w1": 0}]
    assert voice_activity.voice_of(None, words, sents, [], "en").nobody == {0}
    env[:] = -65.0
    assert voice_activity.voice_of(None, words, sents, [], "en").words == words


def test_a_voice_under_one_word_keeps_the_sentence():
    text = "So, uh, we use the, uh, data, and, uh, it's basically, uh, the same."
    words = [{"i": i, "w": w, "t0": 20 + 0.3 * i, "t1": 20.02 + 0.3 * i} for i, w in enumerate(text.split())]
    sents, loud = [{"id": 7, "w0": 0, "w1": len(words) - 1}], [(15.0, 30.0)]
    assert voice_activity.made_up(words, sents, [], loud, "en") == ({7}, {})
    out, doubted = voice_activity.made_up(words, sents, words[4:5], loud, "en")
    assert out == set() and doubted == {7: voice_activity.FROM_THE_HINT}
    assert voice_activity.made_up(words, sents, [], [], "en")[0] == set()  # nothing loud there


@pytest.mark.parametrize(
    ("text", "voice", "stays"),
    [
        ("Look at that. | We measured it.", (5.0, 9.0), "We measured it."),  # a line over an engine
        ("We measured it. | Thank you.", (0.0, 3.0), "We measured it."),
        ("The | key thing is this.", (4.0, 9.0), "The key thing is this."),  # after a pause the first word comes too early
        ("It is moving | all | the time.", None, "It is moving all the time."),
        ("one two three | four five", (5.0, 9.0), "four five"),  # no full stops: a long run is made up
        ("We measured it. | you", (0.0, 3.0), "We measured it."),
        ("Look at that.", (20.0, 22.0), ""),
    ],
)
def test_only_lines_nobody_said_are_left_out(text, voice, stays):
    words, at = [], 0.5
    for part in text.split(" | "):
        for w in part.split():
            words.append({"w": w, "t0": at, "t1": at + 0.3})
            at += 0.4
        at += 3.0
    spans = [voice] if voice else [(0.0, 1.8), (9.0, 14.0)]
    assert " ".join(w["w"] for w in spoken(words, spans)) == stays
    assert spoken(words, None) == words


def test_a_line_too_quiet_for_the_detector_stays_when_the_aligner_found_it():
    words = [
        {"w": w, "t0": k * 0.4, "t1": k * 0.4 + 0.3, "aligned": k != 1} for k, w in enumerate("There are other places.".split())
    ]
    assert spoken(words, [(20.0, 22.0)]) == words
    assert spoken([w | {"aligned": False} for w in words], [(20.0, 22.0)]) == []
