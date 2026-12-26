"""Model text without the prompt's scaffolding, and without names nobody said (rushes.copytext)."""

import pytest

from rushes.copytext import Said, clean, grounded_tag, only_in_what_is_out, titles_of, unsaid_names

TALK = "Today we fix the garden pump. In plain English the pump sucks air. The curiosity is where the leak hides."


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("Plain: Priming the garden pump", "Priming the garden pump"),
        ("Curiosity: the leak behind the pump", "The leak behind the pump"),
        ("Search - garden pump loses pressure", "Garden pump loses pressure"),
        ("**Contrarian:** You do not need a new pump", "You do not need a new pump"),
        ("[Result] A dry cellar after one hour", "A dry cellar after one hour"),
        ("A dry cellar after one hour (result)", "A dry cellar after one hour"),
        ('1. "Garden pump repair in an hour"', "Garden pump repair in an hour"),
        ("Title 2: Curiosity – Where the leak hides", "Where the leak hides"),
        ("Plain: iPhone in the garden", "iPhone in the garden"),
        ("- “Where the leak hides”", "Where the leak hides"),
        # real titles
        ("Plain English: how a pump works", "Plain English: how a pump works"),
        ("Garden pump: three quick checks", "Garden pump: three quick checks"),
        ("3 ways to find a leak", "3 ways to find a leak"),
        ("2.5 bar is enough for a garden", "2.5 bar is enough for a garden"),
        ("Search engines explained", "Search engines explained"),
        ('"Dry run" and "prime" explained', '"Dry run" and "prime" explained'),
    ],
)
def test_labels_go_and_said_words_stay(raw, want):
    assert clean(raw, "title", TALK) == want


def test_a_label_word_that_was_said_or_is_the_topic_stays():
    title = "Search: how it works"
    assert clean(title, "title", TALK) == "How it works"
    assert clean(title, "title", "Search how it works, that is today's question.") == title  # said (or typed) like this
    rover = "Curiosity landed. Curiosity drives. We love Curiosity."
    assert clean("Curiosity: a rover's long drive", "title", rover) == "Curiosity: a rover's long drive"
    # filed under that angle, or one of several labelled titles: a label, whatever the topic is
    assert titles_of([{"angle": "curiosity", "title": "Curiosity: a long drive"}], rover) == ["A long drive"]
    assert titles_of(["Curiosity: a long drive", "Plain: a rover on Mars"], rover) == ["A long drive", "A rover on Mars"]


@pytest.mark.parametrize(
    ("kind", "raw", "want"),
    [
        ("lead", "Description: We fix the pump.", "We fix the pump."),
        ("lead", "Description lead: “We fix the pump.”", "We fix the pump."),
        ("chapter", "Chapter 2: The leak", "The leak"),
        ("chapter", "2. The leak", "The leak"),
        ("topic", "Topic: garden pump repair", "Garden pump repair"),
        ("tag", "#gardening", "gardening"),
        ("tag", "Tags: garden pump", "garden pump"),
        ("tag", "search", "search"),
    ],
)
def test_other_fields_lose_their_labels_too(kind, raw, want):
    assert clean(raw, kind, TALK) == want


def test_names_nobody_said_are_found():
    said = Said("We walked past the Town Hall in Brazil. It was warm.", "Harbour Media")
    assert unsaid_names("Walking past the town hall in Ottawa", said) == ["Ottawa"]
    assert unsaid_names("Ottawa's town hall on foot", said) == ["Ottawa's"]
    assert unsaid_names("Ottawa on foot", said, ["Ottawa"]) == ["Ottawa"]  # opens the sentence: the model listed it
    assert unsaid_names("A Brazilian town hall by Harbour Media", said) == []  # an ending more, and the user's words
    assert unsaid_names("Visiting the Town Hall", said) == []
    assert not grounded_tag("ottawa", said) and not grounded_tag("travel tips", said)
    assert not grounded_tag("ottawa town hall", said, ["Ottawa"])
    assert grounded_tag("town hall walk", said)


def test_a_language_with_capital_nouns_keeps_its_titles():
    said = Said(
        "Heute zeigt der Gärtner die Pumpe im Garten und das Wasser im Keller mit einem Schlauch. Danach prüft er den "
        "Druck an der Leitung, öffnet langsam das Ventil und hört auf jedes Geräusch. Wenn die Pumpe Luft zieht, sucht "
        "er das Leck am Anschluss, dichtet es mit Hanf ab und wartet auf den Druck im Kessel."
    )
    assert unsaid_names("Wie die Pumpe den Rasen rettet", said) == []
    assert unsaid_names("Wie die Pumpe Hamburg rettet", said, ["Hamburg"]) == ["Hamburg"]


def test_a_title_of_a_line_that_is_out_is_found():
    plays, out = ["The weather station sends rain data home."], ["We use the data today.", "Call the station master."]
    assert only_in_what_is_out("Use the data", plays, out)  # word for word, though "data" plays
    assert only_in_what_is_out("A master of rain", plays, out)  # "master" is said nowhere else
    assert not only_in_what_is_out("Rain data", plays, [*out, "Rain data is late."])  # what plays says it too
    assert not only_in_what_is_out("Intro", plays, out) and not only_in_what_is_out("", plays, out)
