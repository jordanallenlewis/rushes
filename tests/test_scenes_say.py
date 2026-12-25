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
