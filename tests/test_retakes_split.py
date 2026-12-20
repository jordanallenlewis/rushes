"""Retake and editor flags do not depend on how the recogniser splits sentences (the 12-18 wheel smoke regression)."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from rushes.stages.retakes import flag_sentences

FILLER = {"um", "uh", "so", "and", "well"}
EDITOR = [r"\blet me (say|start|do) (that|this) (again|over)\b"]


def _flags(texts):
    f = flag_sentences([{"id": i, "text": t} for i, t in enumerate(texts)], FILLER, EDITOR, 3)
    return [f[i] for i in range(len(texts))]


# the sample take as faster-whisper heard it after #518 sent the primer and vocabulary to every window
SPLIT = [
    "Um, long silences are tightened so the pacing feels natural instead of Rushed.",
    "Oops.",
    "Let me say that again.",
    "Long silences are tightened so the pacing stays natural.",
]
JOINED = [SPLIT[0][4:].capitalize(), "Oops. Let me say that again.", SPLIT[3]]


def test_a_short_aside_before_editor_talk_goes_with_it():
    assert _flags(SPLIT)[1] == ["editor"] and "editor" in _flags(SPLIT)[2]


def test_a_leading_filler_and_an_aside_in_between_do_not_hide_the_restart():
    split, joined = _flags(SPLIT), _flags(JOINED)
    assert split[0] == ["retake"] and joined[0] == ["retake"]
    assert split[3] == [] and joined[2] == []


def test_an_aside_already_flagged_keeps_its_own_flag_and_a_long_sentence_is_not_an_aside():
    f = _flags(["Um.", "Let me say that again."])
    assert f[0] == ["filler"]
    f = _flags(["We ship on Friday.", "Let me say that again."])
    assert f[0] == []


@given(st.lists(st.sampled_from(["um", "uh", "so"]), max_size=3), st.booleans())
def test_restarts_survive_leading_fillers_and_a_split_aside(lead, split):
    first = " ".join([*lead, "the first thing you need is that."]).capitalize()
    aside = ["Oops.", "Let me say that again."] if split else ["Oops. Let me say that again."]
    f = _flags([first, *aside, "The first thing you need is a plan."])
    assert f[0] == ["retake"] and f[-1] == []


def test_shared_opening_counts_leading_filler():
    assert _flags(["And we can go.", "And we can stay."]) == [["retake"], []]
    assert _flags(["And we can go.", "We can go now."]) == [[], []]
