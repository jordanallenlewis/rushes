"""A single word between two cuts: an answer stays, a leftover of a removed sentence goes (issue #939). Made-up words only."""

from __future__ import annotations

import json

import pytest

from rushes import single_words
from rushes.review_pack import pack as review_pack
from rushes.stages.cut import build_edl
from rushes.why_cut import CUT

from .test_edges import _cut_ctx, words_of

E = {"max_pause": 0.9}


def _sents(*texts, gap=2.0, joins=None):
    """Sentences of 0.3 s words, ``gap`` seconds between them (``joins``: index -> the gap after that sentence)."""
    spec, sents, t = [], [], 1.0
    for k, text in enumerate(texts):
        w0 = len(spec)
        for w in text.split():
            spec.append((w, round(t, 3), round(t + 0.3, 3)))
            t += 0.4
        sents.append(dict(id=k, w0=w0, w1=len(spec) - 1, t0=spec[w0][1], t1=spec[-1][2], text=text))
        t += (joins or {}).get(k, gap) - 0.1
    return words_of(spec), sents


def _gone(texts, cut, lang="en", **kw):
    words, sents = _sents(*texts, **kw)
    return set(single_words.leftovers(words, sents, set(cut), E, lang))


KEPT = "The engine runs well."


# ------------------------------------------------------------------------------------------------ what goes
@pytest.mark.parametrize(
    ("texts", "why"),
    [
        ((KEPT, "We went back to the", "store.", "Now it rains."), "the end of a removed sentence"),
        ((KEPT, "Then it hit the ground.", "Ground.", "Now it rains."), "the last word of the removed sentence again"),
        ((KEPT, "This is the wrong one.", "The.", "Now it rains."), "a word that says nothing alone"),
    ],
)
def test_the_rest_of_a_removed_sentence_goes(texts, why):
    assert _gone(texts, {1}) == {2}, why


def test_the_first_try_of_a_removed_sentence_goes():
    assert _gone((KEPT, "Tonight.", "Tonight we will uh.", "Now it rains."), {2}) == {1}


@pytest.mark.parametrize(
    ("lang", "texts"),
    [
        ("de", ("Der Motor läuft gut.", "Wir gingen zurück in die", "stadt.", "Jetzt regnet es.")),
        ("de", ("Der Motor läuft gut.", "Das war der falsche Satz.", "Und.", "Jetzt regnet es.")),
        ("fr", ("Le moteur tourne bien.", "Nous sommes allés dans la", "ville.", "Il pleut.")),
        ("es", ("El motor va bien.", "Esta es la frase mala.", "El.", "Ahora llueve.")),
        ("pl", ("Silnik działa dobrze.", "Wtedy poszliśmy prosto do tego", "sklepu.", "Teraz pada.")),
    ],
)
def test_leftovers_in_other_languages(lang, texts):
    assert _gone(texts, {1}, lang) == {2}


# ------------------------------------------------------------------------------------------------ what stays
@pytest.mark.parametrize("word", ["Yes.", "Exactly.", "No!", "Why?", "Rocket.", "Never.", "Slowly."])
def test_an_answer_or_a_beat_of_its_own_stays(word):
    assert _gone((KEPT, "This is the wrong one.", word, "Now it rains."), {1}) == set()


@pytest.mark.parametrize(
    ("lang", "word"),
    [("de", "Genau."), ("de", "Ja."), ("fr", "Oui."), ("es", "Sí."), ("it", "Esatto."), ("pl", "Tak."), ("ja", "はい.")],
)
def test_an_answer_in_another_language_stays(lang, word):
    assert _gone((KEPT, "Something else that was removed.", word, KEPT), {1}, lang) == set()


def test_the_second_voice_answers_an_unfinished_question():
    """Two people: the question trails off and is cut, the answer is the guest's own word."""
    assert _gone((KEPT, "So how did you even", "Slowly.", KEPT), {1}) == set()
    assert _gone((KEPT, "So did you ever", "yes.", KEPT), {1}) == set()


def test_an_echo_of_a_question_is_an_answer():
    assert _gone((KEPT, "Did you go home?", "Home.", KEPT), {1}) == set()


def test_a_word_between_two_long_pauses_with_nothing_removed_stays():
    assert _gone((KEPT, "And.", "Now it rains."), set()) == set()


def test_a_word_that_runs_on_into_a_kept_sentence_is_no_piece_of_its_own():
    assert _gone((KEPT, "This is the wrong one.", "The.", "Now it rains."), {1}, joins={2: 0.3}) == set()


def test_a_sentence_of_several_words_is_never_touched():
    assert _gone((KEPT, "We went back to the", "old store.", KEPT), {1}) == set()


def test_the_last_words_of_a_video_are_never_all_removed():
    assert _gone(("We went back to the", "store."), {0}) == set()


# ------------------------------------------------------------------------------------------------ the whole cut
SPEC = [
    ("The", 1.0, 1.2), ("engine", 1.3, 1.7), ("runs", 1.8, 2.0), ("well.", 2.1, 2.5),
    ("We", 4.0, 4.2), ("went", 4.3, 4.6), ("to", 4.7, 4.8), ("the", 4.9, 5.1),
    ("store.", 7.0, 7.3),
    ("Now", 9.5, 9.7), ("it", 9.8, 9.9), ("rains.", 10.0, 10.5),
]  # fmt: skip


def _cut(tmp_path, spec=SPEC, edits=None, duration=12.0, **settings):
    ctx = _cut_ctx(tmp_path, spec, [(a, b) for _w, a, b in spec], duration, edits=edits)
    ctx.profile.values.update(settings)
    return ctx, build_edl(ctx)


def test_the_reason_is_written_and_the_person_can_put_the_word_back(tmp_path):
    ctx, edl = _cut(tmp_path, edits={"cut": [1]})
    assert edl["kept_sentences"] == [0, 3] and 2 in edl["cut_sentences"]
    (said,) = [w for w in edl["warnings"] if "'store.'" in w]
    assert "keep: [2]" in said and "—" not in said
    words, sents = (json.loads(ctx.w(f"{n}.json").read_text())[n] for n in ("words", "sentences"))
    pack = review_pack(edl, words=words, sentences=sents, edits_cut={1})
    (row,) = [r for r in pack["removed"] if r["sid"] == 2]
    assert row["reasons"] == [edl["cut_reasons"]["2"]] and row["reasons"][0] == CUT["leftover_end"]
    _, back = _cut(tmp_path, edits={"cut": [1], "keep": [2]})
    assert back["kept_sentences"] == [0, 2, 3] and "cut_reasons" not in back


def test_with_a_script_the_script_decides(tmp_path):
    ctx = _cut_ctx(tmp_path, SPEC, [(a, b) for _w, a, b in SPEC], 12.0, edits={"cut": [1]})
    words, sents = (json.loads(ctx.w(f"{n}.json").read_text())[n] for n in ("words", "sentences"))
    assert single_words.leftovers(words, sents, {1}, E, "en")
    assert not single_words.reasons(words, sents, {1}, set(), E, "en", script=True)


# ------------------------------------------------------------------------------------------------ cut.min_piece
YES = [
    ("Is", 1.0, 1.2), ("it", 1.3, 1.4), ("done?", 1.5, 2.0), ("Yes.", 4.0, 4.25), ("We", 6.5, 6.7), ("start", 6.8, 7.1), ("now.", 7.2, 7.6),
]  # fmt: skip


@pytest.mark.parametrize("limit", [0.45, 0.55, 0.8, 0.9])
def test_a_short_answer_holds_the_shortest_piece(tmp_path, limit):
    """The issue's own example: one short word, farther than cut.max_pause from the others, and cut.min_piece = 1.0."""
    _, edl = _cut(tmp_path, YES, duration=9.0, **{"cut.max_pause": limit, "cut.key_pause": limit, "cut.min_piece": 1.0})
    assert edl["kept_sentences"] == [0, 1, 2]
    p = next(p for p in edl["pieces"] if p["sids"] == [1])
    assert p["src1"] - p["src0"] >= 1.0 - 1 / 30
    a, b, c = edl["pieces"]
    assert (a["src1"] - 2.0) + (4.0 - b["src0"]) <= limit + 2 / 30  # and no pause is longer for it
    assert (b["src1"] - 4.25) + (6.5 - c["src0"]) <= limit + 2 / 30


def test_no_removed_speech_comes_back_because_a_piece_grew(tmp_path):
    spec = [
        ("Is", 1.0, 1.2),
        ("it", 1.3, 1.4),
        ("done?", 1.5, 2.0),
        ("Bad", 2.6, 3.0),
        ("line.", 3.1, 3.7),
        ("Yes.", 4.0, 4.25),
        *YES[4:],
    ]
    _, edl = _cut(
        tmp_path, spec, edits={"cut": [1]}, duration=9.0, **{"cut.max_pause": 0.45, "cut.key_pause": 0.45, "cut.min_piece": 3.0}
    )
    assert not any(p["src0"] < 3.7 and p["src1"] > 2.6 for p in edl["pieces"])
    assert not edl["reject"]
