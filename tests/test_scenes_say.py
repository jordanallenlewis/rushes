import pytest

from rushes.scenes import say
from tests.scene_words import timed


def amounts(text):
    return [x for x in say.found(timed(text)) if isinstance(x, say.Amount)]


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("It makes ten thousand acorns a year.", 10_000),
        ("It takes a hundred and fifty thousand dollars.", 150_000),
        ("We drove 1,250 miles.", 1250),
        ("It holds twenty four eggs.", 24),
        ("There were two and a half billion people.", 2.5e9),
        ("We walked three and a half miles.", 3.5),
    ],
)
def test_numbers_as_said(text, value):
    (got,) = amounts(text)
    assert got.size == value


@pytest.mark.parametrize(
    "text", ["It is not a hundred miles.", "It is between twenty and thirty miles.", "It took 5 to 10 days."]
)
def test_what_is_not_a_number(text):
    assert amounts(text) == []


def test_a_verb_is_not_a_thing():
    assert [x.icon for x in say.found(timed("The heart pumps it round.")) if isinstance(x, say.Thing)] == ["heart"]


@pytest.mark.parametrize(
    ("text", "value"),
    [("It was .5% then.", 0.5), ("It cost $.75 then.", 0.75), ("It was -.5% then.", 0.5), ("It was 0.5% then.", 0.5)],
)
def test_a_figure_that_begins_with_its_point_is_a_part_of_one(text, value):
    words = timed(text)
    assert next(a for i in range(len(words)) if (a := say.amount(words, i))).value == value


@pytest.mark.parametrize(
    "text",
    [
        "In 2018 - solar was seventeen percent.", "In 2018 it was \u2013 seventeen percent.", "It gives - and this is new - about seventeen beans.",
        "The negative trend stopped at seventeen percent.", "It got seventeen percent negative reviews.", "It was seventeen percent after years under zero.",
        "It was ...17% then.", "It was ..17% then.", "At that point seventeen people left.", "At some point seventeen ships left.", "At one point seventeen ships left.", "A tree with negative roots makes seventeen acorns.",
    ],
)  # fmt: skip
def test_a_dash_or_a_negative_trend_changes_no_number(text):
    words = timed(text)
    got = next(a for i in range(len(words)) if (a := say.amount(words, i)) and a.value not in (1, 2018))
    assert (got.value, got.below) == (17.0, False)


def test_point_five_is_not_five():
    for text in (
        "It was point five percent.",
        "It is about point five percent.",
        "It was two point five percent.",
        "It was up point five percent.",
        "It weighs three point two five tons.",
        "It costs two point seven five million dollars.",
        "It weighs zero point zero five tons.",
        "It gives three point one four kilos.",
    ):
        words = timed(text)
        assert not any(say.amount(words, i) for i in range(len(words))), text


def test_a_label_is_the_speakers_noun_phrase():
    words = timed("It makes up only two percent of your weight.")
    a = next(x for x in say.found(words) if isinstance(x, say.Amount))
    assert [w.text for w in words[a.label[0] : a.label[1] + 1]] == ["of", "your", "weight."]
    words = timed("The coffee tree stands where three adults sleep.")
    tree, bed = (
        [x for x in say.found(words) if isinstance(x, say.Thing)][0],
        next(t for i in range(len(words)) if (t := say.thing(words, i)) and t.icon == "bed"),
    )
    assert say.phrase(words, tree) == (1, 2) and say.phrase(words, bed) is None


def test_a_counted_thing_keeps_both_its_words():
    (a,) = amounts("About a hundred lightning bolts strike every second.")
    assert a.label and a.label[1] - a.label[0] == 1
    for text in ("One in five people reads on a screen.", "One cow drinks a lot.", "Forty percent of the team leaves early."):
        assert all(
            x.label is None or text.split()[x.label[1]] in ("people", "cow", "team") for x in amounts(text)
        )  # a verb is no label


@pytest.mark.parametrize(
    ("text", "below"),
    [
        ("It fell to minus five percent.", True), ("It was negative 12 degrees.", True), ("It is -12% now.", True), ("It was \u221212% then.", True),
        ("It was 5 degrees below zero.", True), ("It was five degrees below freezing.", True), ("We lost -$40 there.", True), ("It was minus about 5 percent.", True),
        ("It was twenty degrees Celsius below zero.", True), ("It was 5 percent, below zero was last year.", False), ("It fell below 5 percent.", False), ("He was negative, 12 people left.", False), ("It has 24 eggs.", False),
    ],
)  # fmt: skip
def test_a_number_below_zero_is_said_to_be_one(text, below):
    words = timed(text)
    got = next(a for i in range(len(words)) if (a := say.amount(words, i)))
    assert got.below == below
