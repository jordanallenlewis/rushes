"""Words on a thumbnail say what the video says (rushes.thumbs.meaning)."""

import time

import pytest

from rushes.thumbs import ideas
from rushes.thumbs.formats import Material

from .test_thumbs_ideas import found, said


def words_of(text: str) -> list[str]:
    return [" ".join(row["words"]).lower() for row in found(text) if row["words"]]


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("I did not save 4,000 dollars on this boat.", "not"),
        ("Nobody dies before 40 years at sea.", "nobody"),
        ("It is not 5 times faster.", "not"),
        ("The build isn't 5 times faster.", "isn't"),
        ("Less than 1 percent of sharks attack.", "less than"),
        ("Not more than 20 percent survive the winter.", "not more than"),
        ("The hall was minus forty degrees.", "minus"),
        ("We barely lost 5 percent.", "barely"),
        ("We almost lost 9 months of work.", "almost"),
        ("I failed to save 4,000 dollars.", "failed"),
        ("I wanted to save 4,000 dollars.", "wanted"),
        ("You could save 4,000 dollars.", "could"),
        ("The cable holds up to 40 tons.", "up to"),
        ("You should only eat raw chicken.", "only"),
        ("You can only trust the bank.", "only"),
        ("We only sell your data.", "only"),
        ("One in 5 banks fail.", None),
        ("One in 5 dentists agree.", None),
        ("Only 1 in 100 patients died.", None),
        ("We sold 3 of the 5 boats.", None),
        ("It costs 4 point 5 million dollars.", None),
        ("It costs between 5 and 10 dollars.", None),
        ("It costs 5 to 10 dollars.", None),
        ("Did it cost 60 dollars?", None),
        ("If you quit your job, you lose the insurance.", None),
        ("You lose the insurance if you quit.", None),
        ("People say that sharks kill 100 people a day.", None),
        ("I never said that 5 people died.", None),
        ("I thought the engine was broken.", None),
        ("Nobody talks while it runs.", None),
        ("There is zero proof that waves sink 100 boats.", None),
        ("The boat cost 500 dollars, sorry, I mean 50 dollars.", None),
        ("According to my uncle, storms kill 300 people a day.", None),
        ("We were going to buy 3 banks.", "going to"),
        ("All but 3 tests passed.", None),
        ("Everyone but John survived.", "everyone but"),
        ("Guns are safe but only in a locker.", None),
        ("We lost 90 customers, no wait, 19.", None),
        ("Drugs are safe, said nobody ever.", None),
        ("I quit taking 10 pills a day.", "quit"),
        ("We used to pay 900 dollars.", "used to"),
        ("We prevented 300 deaths.", "prevented"),
        ("Twenty five people died.", "twenty five"),
        ("It took 2 and a half hours.", None),
        ("We made 2 million dollars in debt.", "in debt"),
        ("We cut costs by 40 percent.", "cut"),
        ("Drink bleach and you will die.", None),
        ("Eat raw chicken and you get sick.", None),
    ],
)
def test_no_line_says_the_opposite(text, kept):
    """Every line keeps the word that turns or limits the sentence; where that cannot be, there is no line."""
    assert [line for line in words_of(text) if kept is None or kept not in line] == []


def test_a_denied_number_goes_and_the_right_one_stays():
    rows = " | ".join(words_of("Not 200 people, but 20 people came."))
    assert "200" not in rows and "20 people" in rows


@pytest.mark.parametrize(
    "text",
    [
        "It is a myth: vaccines cause autism.",
        "Sharks kill 100 people a day? No.",
        "Sharks kill 100 people every day. That is wrong.",
        "Vaccines cause autism. That's not true.",
        "Here is a common myth. Sharks kill 100 people every day.",
        "The rocket burns water. No, it does not.",
        "Sharks kill 300 people a day. That is simply not the case.",
        "Sugar is healthy. Yeah, right.",
        "Batteries last 10 years. As if.",
        "Coffee kills 300 people a day. Except it does not.",
        "The earth is flat. That's what my uncle told me.",
    ],
)
def test_what_is_called_false_is_no_idea(text):
    assert words_of(text) == []


def test_a_number_that_is_corrected_goes():
    assert not [line for line in words_of("We sold 300 cars. Actually, it was 30 cars.") if "300" in line]


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("I saved 4,000 dollars in one year.", "saved $4,000"),
        ("The rain never stops.", "rain never stops"),
        ("It cost 60 dollars and one afternoon.", "cost $60"),
        ("You only turn on the cache.", "turn on the cache"),
        ("Check your bank account tonight.", "check your bank account"),
        ("The fuel is hydrogen at minus 423 degrees.", "hydrogen at −423°"),
        ("You work for 6 hours and you never sit down.", "never sit down"),
        ("One mistake here costs 9 months of work.", "one mistake here costs 9 months"),
        ("So ice grows on the pipes while the flame could melt steel.", "ice grows on pipes"),
    ],
)
def test_plain_sentences_still_give_ideas(text, line):
    assert line in words_of(text)


def test_a_model_may_not_turn_a_sentence_round():
    material = Material(title="At sea", words=said("I did not save 4,000 dollars on this boat. The rain never stops here."))
    turned = {"format": "callout", "words": "save 4,000", "quote": "I did not save 4,000 dollars on this boat."}
    cut = {"format": "statement", "words": "The rain stops here", "quote": "The rain never stops here."}
    good = {"format": "statement", "words": "The rain never stops", "quote": "The rain never stops here."}
    assert "something else" in ideas.idea_errors(turned, material)[0]
    assert "something else" in ideas.idea_errors(cut, material)[0]
    assert ideas.idea_errors(good, material) == []


def test_a_talk_full_of_times_stays_fast_and_short():
    text = " ".join(f"The build took {k % 60 + 2} minutes on machine {k}." for k in range(400))
    material = Material(title="Builds", words=said(text))
    began = time.monotonic()
    rows, _ = ideas.write({"thumbnails": {"creative": {"provider": "none"}}}, material)
    ranked = ideas.numbered(ideas.shortlist(ideas.compare(rows, [0.5] * len(rows))))
    assert time.monotonic() - began < 10
    assert ideas.LEAST <= len(ranked) <= ideas.MOST + 20 and all(len(row["id"]) <= 3 for row in ranked)
