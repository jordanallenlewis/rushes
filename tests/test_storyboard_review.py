"""The storyboard checks itself: one fault, one repair, and only a better one is kept."""

from types import SimpleNamespace

import pytest

from rushes.storyboard import board, review
from tests.storyboard_look import TEXT, row, shot, silent, spoken
from tests.test_storyboard_propose import answers, story


def fault(**more):
    return {"check": "earns its place", "beat": 1, "what": "The greeting says nothing", "fix": "drop", "first": 1, "last": 1,
            "after": 0, "picture": "", "from_word": "", "say": ""} | more  # fmt: skip


def by_label(monkeypatch, look, better, reasons=True):
    """Answers by kind of question: ``look`` for the second look (a list, the last one repeats), ``better`` for comparisons."""
    looks = list(look)

    def reply(req):
        if "second look" in req["label"]:
            return looks.pop(0) if len(looks) > 1 else looks[0]
        if "comparison" in req["label"]:
            return {"difference": "d", "better": better(req["user"])}
        rows = req["schema"]["properties"]["beats"]["items"]["properties"]["beat"]["enum"]
        return {"beats": [{"beat": i, "title": "The boat", "why": "SECRETREASON of the oak."} for i in rows]}

    return answers(monkeypatch, *[reply] * 100)


def new_one(user):
    """A judge that likes the storyboard without the greeting."""
    a = user.split("STORYBOARD A")[1].split("STORYBOARD B")[0]
    return "B" if "welcome back" in a else "A"


@pytest.fixture
def setup(tmp_path):
    st, plan = story(tmp_path, spoken())
    st.settle(plan)
    told = []
    maker = SimpleNamespace(
        tell=lambda k, **d: told.append((k, d)), write=lambda d: d, reader=SimpleNamespace(started=0.0), seconds={}
    )
    document = lambda p, **extra: board.lay_out(st.look, st.units, p, st.prof, **extra)  # noqa: E731
    return st, plan, maker, document, told


def test_a_better_board_is_kept_and_told(setup, monkeypatch):
    st, plan, maker, document, told = setup
    by_label(monkeypatch, [fault(), fault(fix="none")], new_one)
    doc = review.improve(st, plan, document, maker)
    assert "welcome back" not in doc["beats"][0]["heard"]["text"]
    assert [r["kept"] for r in doc["review"] if r["by"] == "model"] == [True]
    assert any(k == "improved" and d["fault"]["what"] == "The greeting says nothing" for k, d in told)


@pytest.mark.parametrize("judge", [lambda u: "same", lambda u: "A", lambda u: {"A": "B", "B": "A"}[new_one(u)]])
def test_a_worse_board_is_not_kept(setup, monkeypatch, judge):
    st, plan, maker, document, _ = setup
    by_label(monkeypatch, [fault(), fault(fix="none")], judge)
    doc = review.improve(st, plan, document, maker)
    assert "welcome back" in doc["beats"][0]["heard"]["text"]
    assert not any(r["kept"] for r in doc["review"] if r["by"] == "model")


def test_the_second_look_does_not_see_the_reasons(setup, monkeypatch):
    st, plan, maker, document, _ = setup
    asked = by_label(monkeypatch, [fault(), fault(fix="none")], new_one)
    doc = review.improve(st, plan, document, maker)
    assert any("SECRETREASON" in b["why"] for b in doc["beats"]) or st.refused
    for req in asked:
        if "second look" in req["label"] or "comparison" in req["label"]:
            assert "SECRETREASON" not in req["user"] and all(t.split(" ,")[0].split(" .")[0] in req["user"] for t in TEXT)


def test_it_stops_when_nothing_gets_better(setup, monkeypatch):
    st, plan, maker, document, _ = setup
    asked = by_label(monkeypatch, [fault(beat=1, first=99, last=99)], new_one)
    review.improve(st, plan, document, maker)
    looks = [r for r in asked if "second look" in r["label"]]
    assert len(looks) == review.MISSES
    # a point whose repair did not help is not raised again right away
    assert "earns its place" not in looks[1]["schema"]["properties"]["check"]["enum"]


def test_at_most_two_questions(setup, monkeypatch):
    st, plan, maker, document, _ = setup
    ask = [fault(check=c, fix="ask", say=q) for c, q in (("order", "Which summer was it?"), ("truth", "Is the keel new?"),
                                                         ("ending", "Is there a better ending?"))]  # fmt: skip
    by_label(monkeypatch, ask, new_one)
    doc = review.improve(st, plan, document, maker)
    assert [q["ask"] for q in doc["questions"]] == ["Which summer was it?", "Is the keel new?"]


def test_code_finds_a_leaning_opening_a_repeat_and_a_broken_ending(tmp_path):
    st, plan = story(tmp_path, spoken(["They told us it would never work again .", *TEXT[1:3], TEXT[1], "And then the pump"]),
                     **{"retakes.enabled": False})  # fmt: skip
    plan.drop.clear()
    st.settle(plan)
    st.units[-1]["last"] = False
    found = {f["check"] for f in review.faults(st, plan)}
    assert {"opening", "repeats", "ending"} <= found


@pytest.mark.parametrize(
    "bad",
    [
        fault(first=1, last=99, what="all of it"),
        fault(fix="restore"),
        fault(fix="open_on", first=77),
        fault(fix="move", beat=1, after=0),
        fault(fix="picture", picture="P42"),
        fault(fix="split", first=1),
        fault(fix="remove_text"),
    ],
)
def test_a_repair_that_cannot_be_done_says_why(setup, bad):
    st, plan, *_ = setup
    before = plan.copy()
    new, why = review.repair(st, plan, bad)
    assert new is None and why and plan == before


def test_moving_and_joining(setup):
    st, plan, *_ = setup
    groups = board.group(st.by_n, plan)
    new, _ = review.repair(st, plan, fault(fix="move", beat=len(groups), after=0))
    assert board.group(st.by_n, new) == [groups[-1], *groups[:-1]]


def test_a_sentence_torn_apart_is_a_fault(tmp_path):
    st, plan = story(tmp_path)
    parts = [u["n"] for u in st.units if u["sentence"] == st.units[0]["sentence"]]
    st.units[1]["sentence"] = st.units[0]["sentence"]
    assert len(parts) == 1 and not any("torn" in f["what"] for f in review.faults(st, st.settle(plan)))
    plan.order = [1, 3, 2, *plan.order[3:]]
    plan.starts = set(plan.order)
    assert any("torn" in f["what"] and f["check"] == "order" for f in review.faults(st, plan))


def test_somebody_who_speaks_is_seen_now_and_then(tmp_path):
    st, plan = story(tmp_path, spoken(TEXT * 3), **{"retakes.enabled": False})
    st.settle(plan)
    for g in board.group(st.by_n, plan):
        plan.notes[g[0]] = {"seen": {"kind": "clip", "file": "a.mp4", "from": 0.0}}
    assert any("nobody is seen" in f["what"] for f in review.faults(st, plan))
    plan.notes.clear()
    assert not any("nobody is seen" in f["what"] for f in review.faults(st, plan))


def test_the_same_picture_twice_is_a_repeat(tmp_path):
    look = silent()
    look["files"].append(row("long.mp4", "footage", shots=[shot(0, 60, None)]))
    st, plan = story(tmp_path, look)
    long = [u["n"] for u in st.units if u["file"] == "long.mp4"]
    plan.drop = {n: "x" for n in long[1:]}
    assert not any(f["check"] == "repeats" for f in review.faults(st, st.settle(plan)))
    new, _ = review.repair(st, plan, fault(fix="restore", first=long[1], last=long[1]))
    assert review.weight(st, new) > review.weight(st, plan) + 1.0  # so it is never kept, whatever a model prefers
