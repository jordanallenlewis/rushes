"""What people say into a recorder and what recognisers write of it: one word, only a filler, two people at once, words
without a length."""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes.artifacts import read_artifact
from rushes.stages.cut import build_edl
from rushes.stages.transcribe import in_order

from .test_edges import _cut_ctx


@pytest.mark.parametrize(
    "spec",
    [
        [("One", 0.0, 0.0), ("day", 0.9, 1.3), ("later.", 1.3, 1.9)],  # a first word the recogniser gave no time of its own
        [("Absolutely", 0.0, 1.8), ("yes", 0.54, 0.6), ("so.", 3.04, 3.3)],  # somebody says yes during a long word
    ],
)
def test_the_first_and_the_longer_word_play_whole(tmp_path, spec):
    words = in_order([{"w": w, "t0": a, "t1": b} for w, a, b in spec])
    ctx = _cut_ctx(tmp_path, [(w["w"], w["t0"], w["t1"]) for w in words], [(a, max(b, a + 0.05)) for _, a, b in spec], 5.0)
    pieces = build_edl(ctx)["pieces"]
    for _, a, b in spec:
        assert any(p["src0"] <= a + 0.04 and b <= p["src1"] + 0.04 for p in pieces), (a, b, pieces)


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(data=st.data())
def test_words_that_overlap_or_have_no_length_are_kept_whole(tmp_path_factory, data):
    """Two people at once, or a recogniser that gives a word no time of its own: every kept word plays in one piece."""
    n = data.draw(st.integers(1, 12))
    t, spec = 0.0, []
    for k in range(n):
        t = max(0.0, t + data.draw(st.sampled_from([0.0, 0.1, 0.3, 0.9, 2.5])))
        long = data.draw(st.sampled_from([0.0, 0.02, 0.2, 0.5, 1.8]))
        spec.append((f"word{k}" + data.draw(st.sampled_from(["", "", "."])), round(t, 2), round(t + long, 2)))
        t += long * data.draw(st.sampled_from([1.0, 1.0, 0.3]))  # sometimes the next word starts inside this one
    end = max(b for _, _, b in spec) + 1.5
    tmp: Path = tmp_path_factory.mktemp("words")
    voiced = [(a, max(b, a + 0.05)) for _, a, b in spec]
    spec = [(w["w"], w["t0"], w["t1"]) for w in in_order([{"w": w, "t0": a, "t1": b} for w, a, b in spec])]
    edl = build_edl(_cut_ctx(tmp, spec, voiced, end))  # the cut refuses an edit that plays part of a word
    assert not edl["reject"]


def test_a_removed_filler_right_before_the_first_word_does_not_come_back(tmp_path):
    """The trim ends a few milliseconds inside the first word; the beat before that word then reached back over it."""
    from rushes import edges

    ctx = _cut_ctx(tmp_path, [("Uh,", 1.0, 1.27), ("hello.", 1.27, 1.9)], [(0.6, 1.9)], 5.0)
    words = read_artifact(ctx.w("words.json"), "words")
    sents = read_artifact(ctx.w("sentences.json"), "sentences")
    from rushes.voice_activity import voice_envelope

    env = voice_envelope(ctx.w("voice.wav"))
    pieces = [{"src0": 1.3, "src1": 2.0, "sids": [0]}]
    edges.fit_edges(
        pieces, words, {0}, sents, env, edges.speech_relative_floor(env), duration=5.0, scene_starts=[], lead_in=0.25,
        tail=0.7, post_roll=0.45, forbidden=[(0.97, 1.3)],
    )  # fmt: skip
    assert pieces[0]["src0"] == pytest.approx(1.27)
