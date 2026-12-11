"""Caption cues split at punctuation and phrase boundaries, never on a dangling function word."""

import re

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes.stages.captions import DANGLING, Reading, bare, chunk_words, split_lines

RULES = Reading()


def mk(text, start=0.0, step=0.3):
    return [[round(start + i * step, 3), round(start + i * step + 0.25, 3), w] for i, w in enumerate(text.split())]


def texts(chunks):
    return [" ".join(w[2] for w in c) for c in chunks]


def test_a_verb_and_its_particle_stay_in_one_cue():
    ws = mk("Last spring was the season of finding out, right? We kept going.")
    out = texts(chunk_words(ws, 32, 1))
    assert not any(t.endswith(("finding", "of")) for t in out)
    assert not any(t.startswith("out") for t in out)


def test_two_lines_keep_a_short_sentence_in_one_cue():
    ws = mk("Last spring was the season of finding out, right?")
    assert texts(chunk_words(ws, 32, 2)) == ["Last spring was the season of finding out, right?"]


def test_punctuation_is_preferred_over_a_phrase_boundary():
    ws = mk("We kept the old lamp burning in the window, because the road was long and dark tonight")
    out = texts(chunk_words(ws, 32, 2))
    assert out[0].endswith("window,")


def test_semicolon_beats_comma():
    ws = mk("When the rain stopped, they walked home; the streets were quiet and the lamps were lit again")
    out = texts(chunk_words(ws, 32, 2))
    assert any(t.endswith("home;") for t in out)


def test_long_unpunctuated_run_splits_off_the_function_word():
    ws = mk("the little boat drifted slowly across the quiet harbour and into the open sea beyond the old lighthouse")
    for t in texts(chunk_words(ws, 32, 2))[:-1]:
        assert bare(t.split()[-1]) not in DANGLING


def test_second_row_break_avoids_function_word_and_prefers_comma():
    ws = mk("We walked along the river, and then we turned back")
    rows = split_lines(ws, 32, 2)
    assert len(rows) == 2
    assert rows[0][-1][2] == "river,"


def test_rows_respect_max_chars_and_two_lines():
    ws = mk("It was a bright cold day in April and the clocks were striking thirteen when he slipped through the doors")
    for c in chunk_words(ws, 32, 2):
        rows = split_lines(c, 32, 2)
        assert len(rows) <= 2
        assert all(len(" ".join(w[2] for w in r)) <= 32 for r in rows)


def test_timing_is_untouched_words_keep_their_times():
    ws = mk("We kept the old lamp burning in the window, because the road was long and dark tonight")
    flat = [w for c in chunk_words(ws, 32, 2) for w in c]
    assert flat == ws


def test_a_split_at_an_edit_cut_survives_trimming_the_cut():
    """The pause at a cut is the editor's: trimming it by a frame (below the breath length) must not move the split
    of a run that spans the cut elsewhere in the run (review-pack caption ids stay put)."""
    fps = 24000 / 1001
    rules = Reading(fps=fps)
    ws = [[0.0, 0.5, "so."]] + [
        [0.5 + i * 0.5, 1.0 + i * 0.5, w] for i, w in enumerate("works works works this really works".split())
    ]
    ws += [[3.688, 4.188, "so"], [4.188, 4.688, "absolutely."]]
    cut = round((ws[6][1] + ws[7][0]) / 2, 3)
    d = 1 / fps
    moved = [w if i < 7 else [round(w[0] - d, 3), round(w[1] - d, 3), w[2]] for i, w in enumerate(ws)]
    a = chunk_words(ws, 32, 1, rules=rules, cuts=[cut], runtime=5.038)
    b = chunk_words(moved, 32, 1, rules=rules, cuts=[cut - d], runtime=5.038 - d)
    assert texts(a) == texts(b)


WORDS = st.sampled_from(
    "the a of to and was were is in on at with but or so that out up off finding walked river harbour lamp window road "
    "quiet slowly bright morning garden story engine paper window mountain".split()
)
PUNCT = st.sampled_from(["", "", "", "", ",", ",", ";", ":", ".", "?"])


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(st.tuples(WORDS, PUNCT), min_size=1, max_size=45), st.sampled_from([1, 2]))
def test_property_no_dangling_end_full_cover_two_lines(items, lines):
    toks = [w + p for w, p in items]
    toks[-1] = toks[-1].rstrip(",;:") + "."
    ws = mk(" ".join(toks), step=0.25)
    chunks = chunk_words(ws, 32, lines)
    assert [w for c in chunks for w in c] == ws
    for c in chunks[:-1]:
        last = c[-1][2]
        if len(c) > 1 and bare(last) in DANGLING:
            assert re.search(r"[.?!,;:]$", last), texts([c])  # a punctuated break may end on any word
    for c in chunks:
        rows = split_lines(c, 32, lines)
        assert len(rows) <= lines + 1  # the documented forced-merge wrap, never more
