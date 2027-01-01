import pytest

from rushes.scenes import doc, plan
from rushes.scenes.say import Word
from tests.scene_words import PLAIN, TEXTS, timed


def test_plain_talk_gets_no_scene():
    assert plan.choose(timed(PLAIN)) == []
    assert plan.choose([]) == []


def test_word_forms_are_shared_only_within_one_selection(monkeypatch):
    from unittest.mock import Mock

    from rushes.scenes import say

    words = timed(" ".join([TEXTS["coffee"]] * 3))
    expected = plan.choose(words)
    readers = []
    for name in ("_bare", "_single", "_ends", "_stops"):
        read = Mock(wraps=getattr(say, name))
        monkeypatch.setattr(say, name, read)
        readers.append(read)
    for _ in range(2):
        assert plan.choose(words) == expected
        for read in readers:
            seen = [c.args[0] for c in read.call_args_list]
            assert seen and len(seen) == len(set(seen))
            read.reset_mock()
    assert say.single(word="cherries") == "cherry"
    assert say.single(word="cherries") == "cherry"
    assert say._single.call_count == 2


@pytest.mark.parametrize("name", TEXTS)
def test_a_planned_scene_is_sound(name):
    words = timed(TEXTS[name])
    got = plan.choose(words)
    assert got
    for s in got:
        assert doc.problems(s.doc, words[s.i0 : s.i1 + 1]) == []
        assert s.t0 < s.t1


@pytest.mark.parametrize("slower", (1.0, 1.15, 1.3))
def test_a_chart_is_found_at_an_ordinary_pace(slower):
    said = "In 2010, solar made four percent of the town's power. In 2018 it was seventeen percent. By 2025 it hit sixty two percent."
    words = [Word(w.t0 * slower, w.t1 * slower, w.text) for w in timed(said)]
    (s,) = plan.choose(words)
    assert [x["do"] for x in s.doc["steps"]] == ["bar"] * 3


def test_a_number_stays_with_what_it_is_said_of():
    words = timed("The rest jump from cloud to cloud, and each bolt is five times hotter than the sun.")
    got = plan.scene_for(words)
    assert got is None or not any(s["do"] == "number" for s in got[0]["steps"])


def test_planned_scenes_keep_clear_and_apart():
    words = timed(" ".join(TEXTS.values()))
    first = plan.choose(words, most=5, apart=1.0)
    assert len(first) > 1 and all(b.t0 - a.t1 >= 1.0 for a, b in zip(first, first[1:]))
    taken = (first[0].t0, first[0].t1)
    assert all(s.t1 <= taken[0] or s.t0 >= taken[1] for s in plan.choose(words, most=5, apart=1.0, busy=[taken]))


def test_a_value_below_zero_is_no_column():
    text = "In 2010, solar was {}. In 2018 it was {}. By 2025 it hit sixty two percent."
    assert [x["do"] for x in plan.choose(timed(text.format("four percent", "nine percent")))[0].doc["steps"]] == ["bar"] * 3
    for a, b in (
        ("minus four percent", "nine percent"),
        ("four percent", "-9%"),
        ("four percent", "negative nine percent"),
        ("four percent", "$-9"),
        ("four percent", "minus one in ten"),
        ("four percent", "point five percent"),
        ("four percent", "two point five percent"),
    ):
        assert not any(x["do"] == "bar" for s in plan.choose(timed(text.format(a, b))) for x in s.doc["steps"])
