import pytest

from rushes.scenes import doc, plan
from tests.scene_words import PLAIN, TEXTS, timed


def test_plain_talk_gets_no_scene():
    assert plan.choose(timed(PLAIN)) == []
    assert plan.choose([]) == []


@pytest.mark.parametrize("name", TEXTS)
def test_a_planned_scene_is_sound(name):
    words = timed(TEXTS[name])
    got = plan.choose(words)
    assert got
    for s in got:
        assert doc.problems(s.doc, words[s.i0 : s.i1 + 1]) == []
        assert s.t0 < s.t1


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
