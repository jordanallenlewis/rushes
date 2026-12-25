"""The recogniser's own hint, written back over a noise nobody speaks in (``rushes.primers``)."""

from __future__ import annotations

import pytest

from rushes.primers import STYLE_PROMPTS, VERBATIM_PROMPTS, primers, written_back


def _sentences(*texts, length=0.4):
    out, t = [], 0.0
    for text in texts:
        row = []
        for w in text.split():
            row.append({"w": w, "t0": t, "t1": t + length})
            t += 0.5
        out.append(row)
    return out


@pytest.mark.parametrize("table", [VERBATIM_PROMPTS, STYLE_PROMPTS], ids=["verbatim", "clean"])
def test_every_hint_is_known_when_it_comes_back(table):
    for lang, text in table.items():
        assert written_back(_sentences(text), lang) == {0}, lang
        assert written_back(_sentences(text), "auto") == set() and primers("auto") == []


def test_a_sentence_with_words_of_its_own_is_not_the_hint():
    rows = _sentences("we use the data. " * 3, "we use the data for the valve.", "we use the data. " * 4)
    assert written_back(rows, "en") == {2}  # neighbours of real words count alone
    assert written_back(_sentences("Hello, and welcome. Today we're here, and I'll show you the new engine."), "en") == set()


@pytest.mark.parametrize("length", [0.4, 0.02])
def test_a_few_words_prove_nothing(length):
    for text in ("We use the data.", "Hello, and welcome.", "I'll show you what we do.", "Today we're here."):
        assert written_back(_sentences(text, length=length), "en") == set(), text
    assert written_back(_sentences("Hello, and welcome.", "Today we're here.", length=length), "en") == set()


def test_each_sign_is_needed():
    again = lambda n, **k: written_back(_sentences(*["We use the data."] * n, **k), "en")  # noqa: E731
    assert again(3) == set() and again(4) == {0, 1, 2, 3}  # people say a thing three times
    twice = ("I'll show you what we do,", "and I'll show you what we do.")  # heard over an engine
    assert written_back(_sentences(*twice), "en") == set()  # with real lengths it may be real
    assert written_back(_sentences(*twice, length=0.0), "en") == {0, 1}
    assert written_back(_sentences(*["We use the data."] * 2, length=0.0), "en") == set()  # no long run in it


def test_hesitations_do_not_count():
    assert written_back(_sentences("Uh, um, uh, um, uh, um, uh, um, uh, um."), "en") == set()
    assert written_back([], "en") == set() and written_back([[]], "en") == set()


def test_words_of_the_hint_in_another_order_are_not_the_hint():
    mixed = "Show me what you do today and we welcome you here, hello, I'll show what we do."
    assert written_back(_sentences(mixed, length=0.0), "en") == set()
    assert written_back(_sentences("I'll show you what we do, today, show, hello.", length=0.0), "en") == set()


@pytest.mark.parametrize(
    ("lang", "line"),
    [
        ("fr", "Nous sommes ici."),
        ("de", "Heute sind wir hier."),
        ("en", "Today we're here."),
        ("en", "I'll show you what we do."),
    ],
)
def test_a_greeting_said_again_and_again_is_a_chant(lang, line):
    assert written_back(_sentences(*[line] * 6), lang) == set()


def test_pieces_out_of_order_with_no_length_are_no_proof():
    assert written_back(_sentences("I'll show you what we do.", "Today we're here.", length=0.02), "en") == set()


def test_a_hint_that_breaks_off_in_the_middle_is_still_the_hint():
    """The recogniser stops anywhere: what it began again and did not finish is no word of a person's."""
    again = "we use the, uh, data, " * 4
    for rest in ("we", "we use", "we use the"):
        assert written_back(_sentences(again + rest), "en") == {0}, rest
    for rest in ("we do", "hello", "use", "we use a", "the valve"):  # anything else may be said by somebody
        assert written_back(_sentences(again + rest), "en") == set(), rest
    assert written_back(_sentences("we use the, uh, data, " * 3 + "we use"), "en") == set()  # still four times
    assert written_back(_sentences(*["We use the data."] * 4, "We use"), "en") == {0, 1, 2, 3}  # two words alone are anybody's
