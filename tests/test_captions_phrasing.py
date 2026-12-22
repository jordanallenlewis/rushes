"""Caption cues split at punctuation and phrase boundaries, never on a dangling function word."""

import re

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from rushes.stages.captions import (
    DANGLING,
    Reading,
    bare,
    chunk_words,
    cue_sentence_breaks,
    remove_pause_commas,
    settle_capitals,
    split_lines,
)
from rushes.trims import broken_words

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
    assert any(t.endswith("window,") for t in out)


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
@example([("the", "")] * 7 + [("mountain", "")], 1)
def test_property_no_dangling_end_full_cover_two_lines(items, lines):
    toks = [w + p for w, p in items]
    toks[-1] = toks[-1].rstrip(",;:") + "."
    ws = mk(" ".join(toks), step=0.25)
    chunks = chunk_words(ws, 32, lines)
    assert [w for c in chunks for w in c] == ws
    for c in chunks[:-1]:
        last = c[-1][2]
        # a cue of nothing but such words ("the the the ...") has no better place to break
        if len(c) > 1 and bare(last) in DANGLING and any(bare(w[2]) not in DANGLING for w in c):
            assert re.search(r"[.?!,;:]$", last), texts([c])  # a punctuated break may end on any word
    for c in chunks:
        rows = split_lines(c, 32, lines)
        assert len(rows) <= lines + 1  # the documented forced-merge wrap, never more


# ------------------------------------------------------------------------------------------------ sentence boundaries
def timed(pairs):
    """Words from (t0, t1, text) triples."""
    return [[t0, t1, w] for t0, t1, w in pairs]


def test_a_short_cue_never_merges_with_the_next_sentence():
    """A cue a little short of its reading time ("... has seen.") stays apart from the next sentence: the merge that
    rescues it may join the cue before it, or none (the cue reads slightly fast), never across the full stop."""
    times = [
        (19.2231, 19.3431), (19.4031, 19.4831), (19.5431, 19.9031), (19.9831, 20.0231), (20.1031, 20.2031),
        (20.4231, 20.6031), (20.6831, 21.1231), (21.1831, 21.6031), (21.6431, 21.6831), (21.6831, 22.3631),
        (22.4231, 22.4831), (22.5431, 22.8031), (22.8831, 22.9631), (23.0431, 23.2231), (23.3431, 23.4231),
        (23.5031, 23.7031), (23.8831, 24.0031), (24.1031, 24.3631), (24.3631, 24.9631), (25.1231, 25.3431),
        (25.5031, 25.7431), (25.8831, 26.0231), (26.1231, 26.4031), (26.4631, 26.9031), (27.0231, 27.3831), (27.4631, 27.5231),
    ]  # fmt: skip
    text = (
        "when you compare it to other groundwater records, oh, that the valley has seen. The past dry eras were only "
        "about 10 degrees Fahrenheit colder and"
    )
    ws = timed([(a, b, w) for (a, b), w in zip(times, text.split(), strict=True)])
    out = texts(chunk_words(ws, 32, 2, Reading(fps=30000 / 1001)))
    assert not [t for t in out if re.search(r"[.?!] \S", t)], out


def test_a_capitalised_opener_starts_a_cue_without_a_full_stop():
    """The recogniser dropped the full stop ("clear results And people"): the capitalised opener starts a cue."""
    ws = mk("the towns are seeing clear results And people are being moved very directly by the new rules.", step=0.3)
    out = texts(chunk_words(ws, 32, 2))
    assert any(t.startswith("And people") for t in out), out
    assert not any(re.search(r"\S And\b", t) for t in out), out


def test_a_name_or_I_mid_sentence_is_not_a_sentence_start():
    ws = mk("so then I told Maria the garden was ready for the long summer.", step=0.3)
    assert not any(t.startswith(("I ", "Maria ")) for t in texts(chunk_words(ws, 32, 2)))


def test_a_transcript_sentence_start_starts_a_cue():
    """A sentence the transcript ends on a long pause (no punctuation; the cut shortened the pause) still ends a cue."""
    ws = mk("these are really large changes for the planet and we are seeing the effects of those", step=0.3)
    k = [w[2] for w in ws].index("planet") + 1
    out = texts(chunk_words(ws, 32, 2, starts=[k]))
    assert out[0].endswith("planet"), out
    assert out[1].startswith("and we are"), out


def test_a_run_splits_at_a_clause_boundary_before_a_breath():
    """No punctuation: the split goes before the conjunction ("thicker | and so we have"), not at the breath after
    "so we've", which would leave the clause's opening words at the end of a cue."""
    ws = mk("about ten metres thicker and so we've already lost two metres of it in the last century", step=0.25)
    i = [w[2] for w in ws].index("already")
    ws = [w if k < i else [round(w[0] + 0.38, 3), round(w[1] + 0.38, 3), w[2]] for k, w in enumerate(ws)]
    out = texts(chunk_words(ws, 32, 2))
    assert out[0] == "about ten metres thicker", out


SENT = st.lists(
    st.sampled_from("the river was quiet and we walked home slowly but the road ran on".split()), min_size=2, max_size=12
)
OPENER = st.sampled_from(["And", "The", "We", "But", "So", "This"])


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(st.tuples(OPENER, SENT, st.booleans()), min_size=1, max_size=6), st.sampled_from([1, 2]))
def test_property_no_cue_crosses_a_sentence(sents, lines):
    """Sentences (some without their full stop, the opener capitalised) never share a cue when words are spaced
    enough to show each cue apart."""
    toks = []
    for opener, body, stop in sents:
        body = list(body)
        if stop:
            body[-1] += "."
        toks += [opener, *body]
    toks[-1] = toks[-1].rstrip(".") + "."
    ws = mk(" ".join(toks), step=0.45)  # past the forced-merge room (gap + flash frames), so every split can show
    chunks = chunk_words(ws, 32, lines)
    assert [w for c in chunks for w in c] == ws
    assert cue_sentence_breaks(chunks) == [], texts(chunks)


def test_a_phrase_said_in_one_go_is_not_split_for_being_long():
    """'with our fossil fuel emissions' has no pause and no list: it stays one caption, however early its last word."""
    ws = mk("We changed the climate with our fossil fuel emissions.", step=0.42)
    assert not any(t.replace("\n", " ").endswith("our fossil") for t in texts(chunk_words(ws, 32, 2, Reading(fps=30.0))))


def joined(ow):
    return " ".join(w[2] for w in ow)


@pytest.mark.parametrize(
    ("said", "want"),
    [
        ("it drives the, changes in, aerosols we see.", "it drives the changes in aerosols we see."),
        ("We have, lots of, weather, monitoring.", "We have lots of weather monitoring."),
        # punctuation the sentence needs stays
        ("We have, of course, more data.", "We have, of course, more data."),
        ("When it rains, the road floods.", "When it rains, the road floods."),
        ("If you can, do it.", "If you can, do it."),
        ("To log in, press the key.", "To log in, press the key."),
        ("We saw lots of, rain, snow and wind.", "We saw lots of rain, snow and wind."),
        ("That is what we have, and it works.", "That is what we have, and it works."),
        ("Yes it is, Maria.", "Yes it is, Maria."),
        ("The place we live in, the valley, floods.", "The place we live in, the valley, floods."),
    ],
)
def test_a_pause_is_not_a_comma(said, want):
    """#693: the recogniser writes a comma where the speaker only paused."""
    ow = mk(said, step=0.7)
    remove_pause_commas(ow)
    assert joined(ow) == want


def test_words_said_with_pauses_gain_no_commas():
    ws = mk("we have lots of weather monitoring that all other records lack", step=0.9)
    remove_pause_commas(ws)
    assert "," not in " ".join(texts(chunk_words(ws, 32, 2)))


@pytest.mark.parametrize(
    ("said", "want"),
    [
        ("it is in All the Other data.", "it is in all the other data."),
        ("the effects of That are large.", "the effects of that are large."),
        ("large effects, That is clear.", "large effects, that is clear."),
        ("old records show it and new Records do too.", "old records show it and new records do too."),
        # names, the pronoun, and a sentence that lost its full stop keep their capital
        ("a new day in New York and I know it.", "a new day in New York and I know it."),
        ("we love earth but Earth and Earth win.", "we love earth but Earth and Earth win."),
        ("it may rain in May here.", "it may rain in May here."),
        ("we saw grace in the Grace data.", "we saw grace in the Grace data."),
        ("It ended. All is well.", "It ended. All is well."),
        ("the towns see clear results And people are moved.", "the towns see clear results And people are moved."),
    ],
)
def test_capitals_follow_the_sentence(said, want):
    ow = mk(said)
    settle_capitals(ow, names=["Grace"])
    assert joined(ow) == want


def test_capitals_mean_nothing_in_a_title_case_transcript():
    ow = mk("This Is All In Title Case")
    settle_capitals(ow)
    assert joined(ow) == "This Is All In Title Case"


@pytest.mark.parametrize(
    ("said", "left"),
    [
        ("2 degrees Fahrenheit a fi- It's the fifth of an ice age", "2 degrees Fahrenheit It's the fifth of an ice age"),
        ("about a fi- a fifth of it", "about a fifth of it"),
        ("about a fi- fifth of it", "about a fifth of it"),
        ("pre- and present day", "pre- and present day"),
        ("short- and long-term", "short- and long-term"),
        ("a well- known thing", "a well- known thing"),
        ("a fi- and then we spoke at length of a fifth", "a fi- and then we spoke at length of a fifth"),
    ],
)
def test_a_word_broken_off_and_said_again_is_shown_once(said, left):
    """#693: "a fi-" and then "the fifth" in the next cue read as one word split across two cues."""
    ws = [{"w": w, "t0": i * 0.3, "t1": i * 0.3 + 0.2} for i, w in enumerate(said.split())]
    drop = broken_words(ws)
    assert " ".join(w["w"] for i, w in enumerate(ws) if i not in drop) == left


@settings(max_examples=100, deadline=None)
@given(st.lists(st.sampled_from(["fahrenheit", "long-term", "2,000", "a", "fifth,", "of", "ages."]), min_size=1, max_size=30))
def test_property_a_cue_never_cuts_inside_a_word(tokens):
    ws = mk(" ".join(tokens))
    for width in (6, 32):
        assert " ".join(texts(chunk_words(ws, width, 2))).split() == tokens
