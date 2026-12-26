"""What is drawn over a line of a script (#904)."""

from rushes.idea import draw
from rushes.scenes import doc as D


def test_a_drawing_says_only_what_the_line_says():
    words = draw.timed("On one trip she visits about 100 flowers.")
    doc = draw.document(words, {"kind": "auto"})
    assert [s["do"] for s in doc["steps"]] == ["show", "count"]
    assert not D.problems(doc, words)
    for s in doc["steps"]:
        for k in ("number", "label"):
            assert s.get(k) is None or isinstance(s[k], list)  # it points at words, it writes none
    assert draw.document(words, {"kind": "words"}) is None
    assert draw.document(draw.timed("It takes patience, and a lot of friends."), {"kind": "auto"}) is None


def test_a_pictogram_comes_on_its_word():
    words = draw.timed("Rain runs from the roof into a barrel, and the garden drinks it.")
    show = [{"icon": "plant", "at": "garden"}, {"icon": "house", "at": "the roof"}]
    doc = draw.document(words, {"kind": "drawn", "show": show})
    assert [(s["do"], doc["objects"][s["of"]]["icon"], s["word"]) for s in doc["steps"]] == [
        ("show", "house", 3),
        ("beside", "plant", 10),
    ]


def test_she_is_no_label():
    doc = draw.document(draw.timed("Then she goes home."), {"kind": "drawn", "show": [{"icon": "butterfly", "at": "she"}]})
    assert "label" not in doc["steps"][0]


def test_what_does_not_fit_is_not_drawn():
    words = draw.timed("A lighthouse kept ships safe for years.")
    picture = {"kind": "drawn", "show": [{"icon": "lighthouse", "at": "A lighthouse"}]}
    tried = []

    def fits(ok):
        def look(s):
            tried.append(s.doc)
            return ok(s.doc)

        return look

    bare = draw.scene(words, 0, len(words) - 1, 5.0, picture, fits(lambda d: "label" not in d["steps"][0]))
    assert "label" in tried[0]["steps"][0] and "label" not in bare.doc["steps"][0]
    assert bare.t0 == words[0].t0 and bare.t1 == 5.0  # over the whole line
    assert draw.scene(words, 0, len(words) - 1, 5.0, picture, fits(lambda d: False)) is None


def test_wrong_wishes_are_said_in_words():
    ask = lambda *show: draw.wrong("The bees come home.", {"kind": "drawn", "show": [{"icon": i, "at": a} for i, a in show]})  # noqa: E731
    assert "no pictogram 'honeybee'" in ask(("honeybee", "bees"))[0]
    assert "is not said" in ask(("house", "work"))[0]
    assert ask(("house", "home")) == []
    assert "one of the two" in draw.wrong("Home.", {"kind": "drawn"})[0]
    assert draw.wrong("Home.", {"kind": "drawn", "scene": {"objects": {}, "steps": []}})


def test_names_are_found_by_whole_words():
    assert "beer-bottle" not in draw.names("bee")
    assert "bicycle" in draw.names("bicycle") and draw.names("flowers") == draw.names("flower") != []
    assert len(draw.names()) > 600


def test_a_bee_that_leaves_is_no_leaf():
    from rushes.scenes import say

    icons = lambda text: [getattr(x, "icon", "") for x in say.found(draw.timed(text))]  # noqa: E731
    assert "leaf" not in icons("A honey bee leaves the hive when the sun comes up.")
    assert "leaf" in icons("In autumn the leaves turn red.")
