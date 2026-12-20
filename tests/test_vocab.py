"""#693: a name the run already knows (its title, its cards, text in its pictures) is spelled that way in the captions."""

import pytest

from rushes.vocab import correct, names_in, shown_names


def mk(text, step=0.3):
    return [[round(i * step, 3), round(i * step + 0.25, 3), w] for i, w in enumerate(text.split())]


def fixed(text, listed=(), found=()):
    ow = mk(text)
    correct(ow, list(range(len(ow))), listed, found)
    return " ".join(w[2] for w in ow)


@pytest.mark.parametrize(
    ("said", "listed", "found", "want"),
    [
        ("data from ice sat, and more.", [], ["ICESat"], "data from ICESat, and more."),
        ("the Ice Sat's laser", [], ["ICESat"], "the ICESat's laser"),
        ("the air's product", ["AIRS"], [], "the AIRS product"),
        ("an El Nino and a La Nina's end", [], ["El Niño", "La Niña"], "an El Niño and a La Niña's end"),
        ("we asked Nasa about it", [], ["NASA"], "we asked NASA about it"),
        # a guess never rewrites an ordinary phrase
        ("the air's warmth", [], ["AIRS"], "the air's warmth"),
        ("salt and grace", [], ["SALT", "GRACE"], "salt and grace"),
        ("Salt is cheap. Salt melts ice.", [], ["SALT"], "Salt is cheap. Salt melts ice."),
        ("the sea level is up", [], ["Sea Level"], "the sea level is up"),
        ("it helps us and who", ["US", "WHO", "IT"], [], "it helps us and who"),
        ("mark the spot", ["Mark"], [], "mark the spot"),
    ],
)
def test_names_are_spelled_as_shown(said, listed, found, want):
    assert fixed(said, listed, found) == want


def test_only_the_same_letters_are_corrected():
    assert fixed("the voyages of an ice cat", ["Voyager", "ICESat"]) == "the voyages of an ice cat"
    assert fixed("on the ice, sat down", [], ["ICESat"]) == "on the ice, sat down"  # punctuation between the words
    ow = [[0.0, 0.2, "ice"], [1.2, 1.4, "sat"]]
    assert correct(ow, [0, 1], ["ICESat"]) == set() and len(ow) == 2  # a pause between the words


def test_a_joined_name_covers_the_time_of_its_words():
    ow, src = mk("from ice sat data"), [4, 5, 6, 7]
    assert correct(ow, src, [], ["ICESat"]) == {6}
    assert ow[1] == [0.3, 0.85, "ICESat"] and src == [4, 5, 7]


def test_names_in_shown_text():
    assert names_in("How ICESat and the AIRS sensor track El Niño") == ["ICESat", "AIRS", "El Niño"]
    assert names_in("GLOBAL SEA LEVEL RISE") == []
    assert names_in("Global Sea Level Rise") == []
    assert names_in("Warming since 1880") == []
    cards = [{"title": "AIRS", "subtitle": "a sensor"}, None]
    assert shown_names("What ICESat saw", cards, {"x": {"title": "+2°F"}}) == ["ICESat", "AIRS"]
