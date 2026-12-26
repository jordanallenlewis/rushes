"""Ideas for thumbnails (rushes.thumbs.ideas): written from what is said, checked word by word, compared blind."""

import random

import pytest

from rushes.thumbs import ideas
from rushes.thumbs.formats import BY_ID, Material

TALK = (
    "This rocket engine burns at 6,000 degrees. And the pipes right beside it are frozen. The fuel is hydrogen at minus 423 "
    "degrees. You never sit down during a test. We are 250 miles from the coast. Check your seals twice. One mistake costs 9 "
    "months of work. My first build took 12 minutes. Now the same build takes 40 seconds. That is 18 times faster. Nobody talks "
    "while it runs."
)


def said(text: str) -> list[dict]:
    return [{"w": word, "t0": round(k * 0.4, 2), "t1": round(k * 0.4 + 0.3, 2)} for k, word in enumerate(text.split())]


def found(text: str, title: str = "Inside the test hall", **more) -> list[dict]:  # noqa: ANN003
    return ideas.written_by_rules(Material(title=title, words=said(text), **more))


def lines(rows: list[dict], kind: str) -> list[str]:
    return [" ".join(row["words"]) for row in rows if row["format"] == kind]


def test_eight_ideas_in_words_from_a_talk():
    rows = found(TALK)
    assert len(rows) >= ideas.LEAST
    assert len({row["format"] for row in rows}) >= 4
    assert "burns at 6,000°" in " | ".join(lines(rows, "number")) and "hydrogen at −423°" in lines(rows, "number")
    assert ["burns", "frozen"] in [row["words"] for row in rows if row["format"] == "contrast"]
    assert ["12 min", "40 sec"] in [row["words"] for row in rows if row["format"] == "contrast"]
    assert "18× faster" in lines(rows, "callout")
    assert all(row["quote"] for row in rows)


def test_a_silent_recording_gives_pictures():
    shots = [{"t": float(k), "kind": "thing", "strength": 0.4, "one_thing": True} for k in range(4)]
    rows = found("", shots=shots)
    assert len(rows) >= ideas.LEAST and {row["format"] for row in rows} == {"cinematic", "object"}
    assert all(row["words"] == [] for row in rows)


def _known(text: str) -> set[str]:
    return {word.strip(".,").lower() for word in text.split()}


def test_nothing_is_invented():
    signs = {"°": "degrees", "×": "times", "$": "dollars"}
    for text in (TALK, "It cost 60 dollars and one afternoon. We saved 4,000 dollars in one year. 30 percent of it was heat."):
        known = _known(text) | {"min", "sec"}
        for row in found(text):
            for word in (part for item in row["words"] for part in item.split()):
                plain = word.strip("$€°×%−").lower()
                assert not plain or plain in known, (row["format"], row["words"])
                for sign, name in signs.items():
                    assert sign not in word or name in known


@pytest.mark.parametrize(
    "text",
    [
        "It was built in 2023 by a small team.",  # a year is no size
        "We went in the other direction.",
        "That is a really big deal.",
        "It has 5 of them.",
        "He finished 2nd in the race.",
    ],
)
def test_scraps_and_years_give_no_words(text):
    assert [row for row in found(text) if row["words"] and row["format"] in ("number", "callout", "statement")] == []


def test_words_never_repeat_the_title():
    rows = found("My build takes 40 seconds. Turn on the cache now.", title="Turn on the cache")
    assert "Turn on the cache" not in lines(rows, "statement") and lines(rows, "number")
    assert ideas.repeats(["turn", "on", "cache"], "Turn on the cache")


def test_every_idea_with_words_makes_sense_alone():
    for row in found(TALK):
        spec = BY_ID[row["format"]]
        count = sum(len(item.split()) for item in row["words"])
        assert spec.words[0] <= count <= max(spec.words[1], 4 if row["format"] == "contrast" else 0), row
        if row["format"] in ("number", "statement"):
            assert ideas.unclear(row["words"]) is None, row


def test_ideas_are_compared_blind():
    rows = found(TALK)
    pictures = [0.5] * len(rows)
    first = [(row["format"], row["words"]) for row in ideas.compare(rows, pictures, seed=1)]
    mixed = list(rows)
    random.Random(5).shuffle(mixed)
    renamed = [{**row, "by": "model", "id": "x"} for row in mixed]
    assert [(row["format"], row["words"]) for row in ideas.compare(renamed, pictures, seed=9)] == first
    assert set(ideas.blind({**rows[0], "by": "model"}, 0.5)) == {"format", "words", "picture", "said", "about"}


def test_the_chosen_ideas_differ_in_layout_words_and_picture():
    rows = ideas.compare(found(TALK), [0.5] * len(found(TALK)))
    chosen = ideas.choose(rows, 3)
    assert len({row["format"] for row in chosen}) == 3
    assert not any(ideas.alike(a, b) for i, a in enumerate(chosen) for b in chosen[:i])
    named = ideas.choose(rows, 3, ("statement", "number", "contrast"))
    assert [row["format"] for row in named] == ["statement", "number", "contrast"]
    shots = [{"t": 1.0, "kind": "thing", "strength": 0.4, "one_thing": True}]
    assert len(ideas.choose(found("", shots=shots), 3)) == 1, "one frame is one choice, near or whole"


def test_a_word_on_the_screen_that_is_said_is_a_detail():
    screen = {"t": 2.0, "kind": "screen", "strength": 0.3, "lines": [('{ "cache": true }', 0.98, [0.1, 0.7, 0.2, 0.05])]}
    rows = found("You only turn on the cache. Then wait.", shots=[screen])
    detail = next(row for row in rows if row["format"] == "detail")
    assert detail["words"] == ["turn", "on", "the", "cache"] and detail["box"] == [0.1, 0.7, 0.2, 0.05]
    other = {**screen, "lines": [("settings page", 0.98, [0.1, 0.7, 0.2, 0.05])]}
    assert not [row for row in found("You only turn on the cache. Then wait.", shots=[other]) if row["format"] == "detail"]


class _Answer:
    def __init__(self, data):  # noqa: ANN001
        self.data, self.attempts, self.tier, self.model = data, [{"tier": "local", "ok": data is not None}], "local", "m"


def test_a_model_adds_ideas_and_code_checks_every_word():
    asked = []

    def ask(job, system, user, schema, *, check, **_kw):  # noqa: ANN001, ANN003, ANN202
        asked.append(user)
        reply = {
            "schema": ideas.SCHEMA_ID,
            "ideas": [
                {"format": "statement", "words": "Pipes are frozen", "quote": "And the pipes right beside it are frozen."},
                {"format": "statement", "words": "Pipes are exploding", "quote": "And the pipes right beside it are frozen."},
                {"format": "number", "words": "7,000° inside", "quote": "This rocket engine burns at 6,000 degrees."},
                {"format": "contrast", "words": "minutes / seconds", "quote": "Now the same build takes 40 seconds."},
                {"format": "statement", "words": "Nobody talks", "quote": "Nobody ever said this."},
            ],
        }
        assert check(reply) == []
        return _Answer(reply)

    material = Material(title="Inside the test hall", words=said(TALK))
    rows, attempts = ideas.written_by_model({}, material, ask=ask)
    assert [row["words"] for row in rows] == [["Pipes", "are", "frozen"], ["minutes", "seconds"]]
    assert all(row["by"] == "model" for row in rows) and attempts and "RUSHES_DATA_" in asked[0]


def test_no_model_is_asked_when_it_is_off_or_nothing_is_said():
    def ask(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise AssertionError("asked")

    material = Material(title="T", words=said(TALK))
    assert ideas.written_by_model({"thumbnails": {"creative": {"provider": "none"}}}, material, ask=ask) == ([], [])
    assert ideas.written_by_model({}, Material(title="T"), ask=ask) == ([], [])


def test_another_alphabet_and_no_marks_do_no_harm():
    for text in ("Лёд тает при нуле градусов и вода течёт", "氷が溶ける", "um so yeah", "… — ?", "one two three four five"):
        for row in found(text):
            assert row["words"] is not None


@pytest.mark.parametrize("text", ["So nobody talks while it runs.", "You never sleep unless the engine stops."])
def test_a_denial_is_never_cut_from_its_condition(text):
    """ "Nobody talks" alone says something else than "nobody talks while it runs"."""
    assert not [idea for idea in found(text) if idea["words"]]


def test_eight_ideas_also_when_little_is_said():
    shots = [{"t": 11.2, "kind": "thing", "strength": 0.4}, {"t": 23.4, "kind": "thing", "strength": 0.1, "one_thing": True}]
    people = [{"t": t} for t in (2.4, 13.2, 16.0, 18.6)]
    material = Material(title="Inside", words=said("The hall is 90 meters long. It opened again."), shots=shots, people=people)
    rows, _attempts = ideas.write({"thumbnails": {"creative": {"provider": "none"}}}, material)
    assert len(rows) >= ideas.LEAST and rows[0]["words"], "a line that says something is not lost among the pictures"
    pictures = [(row["format"], row.get("shot"), row.get("person")) for row in rows if not row["words"]]
    assert len(set(pictures)) == len(pictures), "each picture is one idea per layout"


def test_the_speaker_without_words_gives_way_to_another_picture():
    speaks = {**_plain("number", ["10°", "colder"]), "value": 1.0, "speaker": True}
    face = {**_plain("cinematic", []), "person": 1, "value": 0.9, "speaker": True}
    place = {**_plain("cinematic", []), "shot": 0, "value": 0.7}
    assert ideas.choose([speaks, face, place], 2) == [speaks, place]


def _plain(kind: str, words: list[str]) -> dict:
    return {"format": kind, "words": words, "quote": ""}


def test_eight_ideas_that_can_be_drawn():
    """What cannot be drawn or shown is left out first, and other pictures take its place."""
    shots = [{"t": float(t), "kind": "thing", "strength": 0.4} for t in range(8)]
    material = Material(title="Inside", words=said("The hall is 90 meters long. Check your seals twice."), shots=shots)
    rows, _ = ideas.write(
        {"thumbnails": {"creative": {"provider": "none"}}}, material, can=lambda idea: idea["format"] != "object"
    )
    assert len(rows) >= ideas.LEAST and all(row["format"] != "object" for row in rows)


def test_a_whole_sentence_keeps_its_article():
    assert "an ice age is only 10° colder" in lines(found("An ice age is only 10 degrees colder than today."), "number")
    assert "hydrogen at −423°" in lines(found("The fuel is hydrogen at minus 423 degrees."), "number")


def test_a_figure_alone_is_no_idea():
    """ "40%" or "$900" without a word beside it: of what?"""
    for text in ("We missed our goal by 40 percent.", "They were there with 900 dollars."):
        assert not [row for row in found(text) if len(row["words"]) == 1], text
