"""Several ways to tell it: other points, openings and orders, and the best one told anew."""

import threading

import pytest

from rushes.storyboard import board, ideas, review, rounds
from tests.storyboard_look import spoken
from tests.test_storyboard_propose import answers, story

LONG = [
    "Hello and welcome back to the workshop .",  # 1
    "This boat was under water for eleven years .",  # 2
    "It took us two summers to get it out .",  # 3
    "What did we find inside ?",  # 4
    "The cabin still held a letter from the baker .",  # 5
    "The hull is oak , except for the keel .",  # 6
    "Every plank was numbered by my sister .",  # 7
    "Nobody in the harbour believed us .",  # 8
    "The crane broke in the middle of the lift .",  # 9
    "And it floats .",  # 10
]


@pytest.fixture
def boat(tmp_path):
    st, plan = story(tmp_path, spoken(LONG), **{"retakes.enabled": False})
    assert [u["n"] for u in st.units] == list(range(1, 11))
    st.settle(plan)
    plan.point = "The boat floats again."
    return st, plan


def run(*spans):
    return [{"first": a, "last": b} for a, b in spans]


def idea(point, way, *spans):
    return {"point": point, "way": way, "runs": run(*spans)}


LETTER = idea("The cabin held a letter from the baker.", "the letter first", (7, 9), (2, 6), (10, 10))
CRANE = idea("The crane broke in the middle of the lift.", "from the trouble on", (9, 9), (6, 8), (2, 5), (10, 10))
SISTER = idea("My sister numbered every plank.", "one person all the way", (8, 8), (4, 7), (3, 3), (10, 10))


def test_ideas_differ_in_point_opening_and_order(boat, monkeypatch):
    st, plan = boat
    answers(monkeypatch, {"ideas": [LETTER, CRANE, SISTER]})
    got = [p for p, _ in ideas.different(st, plan)]
    assert len(got) == 3
    every = [plan, *got]
    assert all(ideas.alike(st, a, b) == [] for k, a in enumerate(every) for b in every[k + 1 :])


def test_a_block_that_moves_is_another_order_however_long_the_video_is():
    row = list(range(60))
    assert ideas._kept([*row[20:40], *row[:20], *row[40:]], row) < 0.85 < ideas._kept([1, 0, *row[2:]], row)


def test_what_is_the_same_again_is_asked_for_once_more(boat, monkeypatch):
    st, plan = boat
    again = idea("The boat floats again.", "as it was", (1, 10))
    asked = answers(monkeypatch, {"ideas": [LETTER, again]}, {"ideas": [CRANE, SISTER]})
    assert len(ideas.different(st, plan)) == 3 and len(asked) == 2
    assert "the same point and opening and order as one that is there" in asked[1]["user"] and LETTER["point"] in asked[1]["user"]


def test_an_order_keeps_sentences_whole_and_questions_first(boat, tmp_path):
    st, plan = boat
    new, wrong = ideas.arrange(st, run((5, 9), (2, 4), (10, 10)), plan)
    assert new is None and any("answers the question in part 4" in w for w in wrong)
    halves = [
        "This boat was under water for eleven long years , and nobody in the harbour thought that it would ever float again .",
        *LONG[2:],
    ]
    st, plan = story(tmp_path, spoken(halves), **{"retakes.enabled": False})
    st.settle(plan)
    one = [u["n"] for u in st.units if u["sentence"] == st.units[0]["sentence"]]
    assert len(one) == 2
    new, _ = ideas.arrange(st, run((7, 9), (one[1], one[1]), (one[0], one[0]), (3, 6), (10, 10)), plan)
    row = ideas.told_order(st, new)
    assert row.index(one[1]) == row.index(one[0]) + 1


def test_an_opening_that_leans_on_something_is_refused(boat):
    st, plan = boat
    new, wrong = ideas.arrange(st, run((3, 9), (2, 2), (10, 10)), plan)
    assert new is None and "part 3 cannot open the video" in wrong[0]


def test_an_order_that_leaves_too_little_is_refused(boat):
    st, plan = boat
    new, wrong = ideas.arrange(st, run((2, 3), (10, 10)), plan)
    assert new is None and "have to stay" in wrong[-1]


def test_loud_moments_and_exceptions_come_back(boat, tmp_path):
    st, plan = boat
    st.by_n[9]["loud"] = True
    new, _ = ideas.arrange(st, run((7, 8), (2, 6), (10, 10)), plan)
    row = ideas.told_order(st, new)
    assert row.index(9) == row.index(8) + 1
    said = ["The hull is all oak from the front to the very end of it , except for the keel , which is not original .", *LONG[1:]]
    st, plan = story(tmp_path, spoken(said), **{"retakes.enabled": False})
    st.settle(plan)
    one = [u["n"] for u in st.units if u["sentence"] == st.units[0]["sentence"]]
    new, _ = ideas.arrange(st, run((one[0], one[0]), (one[-1] + 1, st.units[-1]["n"])), plan)
    assert set(one) <= set(ideas.told_order(st, new))


def test_a_short_opening_may_play_once_more_in_its_place(boat):
    st, plan = boat
    new, wrong = ideas.arrange(st, run((9, 9), (2, 10)), plan)
    assert not wrong
    row = [n for g in board.group(st.by_n, new) for n in g]
    assert st.by_n[row[0]]["again"] == 9 and 9 in row and new.opening == 9


def test_ideas_are_asked_for_side_by_side(boat):
    st, _ = boat
    both = threading.Barrier(2, timeout=5)  # passes only when two questions are open at once
    assert rounds.together(2)(st, [lambda s: both.wait() >= 0, lambda s: both.wait() >= 0]) == [True, True]


def test_what_forks_noted_is_joined_in_their_order(boat):
    st, _ = boat
    st.refuse("before")
    rounds.together(3)(st, [lambda s, k=k: s.refuse(f"job {k}") for k in range(3)])
    assert st.refused == ["before", "job 0", "job 1", "job 2"]


def test_blocks_for_a_model_that_reads_little(boat, monkeypatch):
    st, plan = boat
    asked = answers(monkeypatch, lambda r: {"order": [k + 1 for k in (1, 0, *range(2, r["user"].count('. "')))]})
    got = ideas.in_blocks(st, plan, {"what": "The crane broke in the middle of the lift."})
    assert got is None or got[0].point == "The crane broke in the middle of the lift."
    assert asked[0]["user"].count('. "') <= ideas.BLOCKS and "Everything that was recorded" not in asked[0]["user"]


@pytest.mark.parametrize(
    ("way", "spans", "same"),
    [
        ("opening", ((9, 9), (2, 8), (10, 10)), set()),
        ("order", ((2, 3), (7, 9), (4, 6), (10, 10)), {"opening"}),
        ("point", ((7, 9), (2, 6), (10, 10)), set()),
    ],
)
def test_a_large_repair_makes_the_opening_the_order_or_the_point_anew(boat, monkeypatch, way, spans, same):
    st, plan = boat
    plan.drop[1] = "a greeting"
    st.settle(plan)
    point = "Every plank was numbered by my sister." if way == "point" else plan.point
    fault = {"beat": 1, "words": "under water", "what": "It is slow to begin"}
    asked = answers(monkeypatch, {"change": "It begins on the trouble", "point": point, "runs": run(*spans)})
    new, change = ideas.rework(st, plan, way, [fault], ["mend: not kept"])
    assert change == "It begins on the trouble" and new.point == point
    assert "opening" in ideas.alike(st, plan, new) if same else "opening" not in ideas.alike(st, plan, new)
    assert ideas.told_order(st, new) != ideas.told_order(st, plan)
    assert (
        "It is slow to begin" in asked[0]["user"] and "mend: not kept" in asked[0]["user"] and ideas.WAYS[way] in asked[0]["user"]
    )


def test_a_repair_keeps_what_did_not_change(boat):
    st, plan = boat
    groups = board.group(st.by_n, plan)
    for g in groups:
        plan.notes[g[0]] = {"title": f"Beat {g[0]}", "why": "It is good."}
    order = [*groups[-2], *(n for g in groups[:-2] for n in g), *groups[-1]]
    new = plan.copy()
    new.order, new.notes = order, {}
    ideas.keep_notes(st, plan, st.settle(new))
    assert {n["title"] for n in new.notes.values()} == {f"Beat {g[0]}" for g in groups}


WHY = ["Hello and welcome back .", "Why is the last peg always down ?", "That is because my gran hung a stone on it .", *LONG[5:]]


def test_an_opening_question_plays_again_before_its_answer(tmp_path):
    """Heard at 0:00 and answered a minute later, "that is because" explained something else."""
    st, plan = story(tmp_path, spoken(WHY), **{"retakes.enabled": False})
    st.settle(plan)
    new, wrong = ideas.arrange(st, run((2, 2), (4, 7), (3, 3), (8, 8)), plan)
    assert not wrong
    row = [n for g in board.group(st.by_n, new) for n in g]
    assert st.by_n[row[0]].get("again") == 2 and row[row.index(3) - 1] == 2


def test_a_line_that_leans_on_a_line_elsewhere_is_a_fault(tmp_path):
    st, plan = story(tmp_path, spoken(WHY), **{"retakes.enabled": False})
    st.settle(plan)
    leaning = lambda: [f for f in review.faults(st, plan) if "leans on" in f["what"]]  # noqa: E731
    assert not leaning()
    plan.order, plan.starts = [1, 2, 4, 5, 6, 3, 7, 8], set(range(1, 9))
    assert [(f["check"], f["beat"]) for f in leaning()] == [("order", 6)]
    plan.drop[2] = "left out"  # what it leaned on is gone: that is for the readers to say
    assert not leaning()


def test_lines_that_play_twice_keep_their_own_copies(boat):
    st, _ = boat
    a, b = st.again([1, 2]), st.again([2, 3])
    assert st.again([1, 2]) == a and st.again([2, 3]) == b and not set(a) & set(b)
    assert all(st.by_n[x[-1]]["last"] for x in (a, b))


def test_a_repair_may_go_below_what_an_idea_has_to_keep(boat, monkeypatch):
    st, plan = boat
    plan.drop |= dict.fromkeys((1, 3, 6), "a detour")
    st.settle(plan)
    fewer = {"change": "Straight to the letter", "point": plan.point, "runs": run((2, 2), (4, 5), (7, 8), (10, 10))}
    assert ideas.arrange(st, fewer["runs"], plan)[0] is None  # an idea keeps most of what there is
    answers(monkeypatch, fewer, fewer)
    got = ideas.rework(st, plan, "mend", [], [])
    assert got is not None and ideas.told_order(st, got[0]) == [2, 4, 5, 7, 8, 10]
    answers(monkeypatch, *[fewer | {"runs": run((2, 2))}] * 2)
    assert ideas.rework(st, plan, "mend", [], []) is None  # but not nearly everything at once
