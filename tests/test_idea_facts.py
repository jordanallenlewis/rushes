"""Numbers and names nobody told (#904): found by their value, not by their spelling."""

import pytest

from rushes.idea.facts import names, numbers, unsourced


@pytest.mark.parametrize(
    ("said", "idea"),
    [
        ("200 flowers", "two hundred flowers"), ("Two hundred flowers bloom.", "200 flowers"), ("25 trees", "twenty-five trees"),
        ("One hundred and fifty boats.", "150 boats"), ("150 boats", "one hundred and fifty boats"), ("1,000 bees", "a thousand bees"),
        ("3 million people", "3,000,000 people"), ("It was 2.5 m.", "2,5 m"), ("Nineteen hundred men", "1900 men"),
        ("The two of them, for three reasons.", "friends"), ("One day it rains.", "rain"), ("In March, on Monday, I walk.", "a walk"),
        ("Twice as many.", "it is twice the size"), ("Rain falls. Then the sun comes.", "weather"), ("Anna’s bike is red.", "Anna rides"),
        ("They ask: Why?", "questions"),
    ],
)  # fmt: skip
def test_the_same_number_in_another_form(said, idea):
    assert unsourced(said, idea) is None


@pytest.mark.parametrize(
    ("said", "idea", "found"),
    [
        ("It was 25 m.", "2.5 m", "25"), ("It was 2.5 m.", "25 m", "2.5"), ("Dozens of eggs.", "eggs", "Dozens"), ("Hundreds of hens.", "hens", "Hundreds"),
        ("Half of all people sleep.", "sleep", "Half"), ("Twice as many.", "many", "Twice"), ("It grew by a third.", "growth", "third"),
        ("Three litres fall.", "rain", "Three"), ("He met “Bob” there.", "a meeting", "Bob"), ("So says Élodie.", "talk", "Élodie"),
        ("Forty days of rain.", "rain", "Forty"), ("A roof in Lisbon.", "roofs", "Lisbon"),
    ],
)  # fmt: skip
def test_another_number_is_found(said, idea, found):
    assert found in unsourced(said, idea)


def test_other_languages_have_capitals_everywhere():
    assert unsourced("Der Regen fällt auf das Dach.", "Regen", "de") is None
    assert "40" in unsourced("Das sind 40 Liter.", "Regen", "de")


def test_a_number_is_read_once():
    assert numbers("one hundred and fifty thousand and two hundred") == {
        150200.0: "one hundred and fifty thousand and two hundred"
    }
    assert names("Then Anna met Bob. Clara left.") == ["Anna", "Bob"]
