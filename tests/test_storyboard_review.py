"""The storyboard checks itself: one fault, one repair, and only a better one is kept."""

from types import SimpleNamespace

import pytest

from rushes.storyboard import board, promise, review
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


def test_a_title_that_does_not_fit_gets_another_title(setup, monkeypatch):
    st, plan, maker, document, _ = setup
    plan.title = "The harbour on a yesterday"
    assert any(f["check"] == "promise" for f in review.faults(st, plan))
    names = {"titles": ["This boat was under water for eleven", "This boat was under water for eleven years", "Eleven years under water"], "best": 1}  # fmt: skip
    base = by_label(monkeypatch, [fault(fix="none")], new_one)
    ask = st.ask
    monkeypatch.setattr(st, "ask", lambda label, *a, **k: names if label == "title" else ask(label, *a, **k))
    doc = review.improve(st, plan, document, maker)
    assert base and doc["title"] == "Eleven years under water"
    assert not any(f["check"] == "promise" and not f["kept"] for f in doc["review"])


def test_the_video_does_not_end_earlier_where_the_voice_runs_on(setup):
    st, plan, *_ = setup
    n = [k for k in plan.order if k not in plan.drop and st.by_n[k]["last"]][-2]
    assert review.repair(st, plan, fault(fix="end_on", first=n))[0] is not None
    st.by_n[n]["no_end"] = True
    assert review.repair(st, plan, fault(fix="end_on", first=n)) == (None, board.NO_END)


def test_a_better_title_is_a_repair(setup):
    st, plan, *_ = setup
    plan.title = "The boat"
    new, _ = review.repair(st, plan, fault(fix="retitle", say="Eleven years under water"))
    assert new.title == "Eleven years under water" and new.alternative_titles == ["The boat"]
    for bad in ("The boat", "And nobody thought it would", "Raised in Bergen"):
        assert review.repair(st, plan, fault(fix="retitle", say=bad))[0] is None


def test_the_same_fault_is_noted_once(setup, monkeypatch):
    st, plan, maker, document, _ = setup
    looks = [fault(first=99, last=99, check=c) for c in ("order", "truth", "order", "ending")]
    by_label(monkeypatch, looks, new_one)
    doc = review.improve(st, plan, document, maker)
    seen = [(f["check"], f["what"]) for f in doc["review"]]
    assert len(seen) == len(set(seen)) and "greeting says nothing" not in board.show(doc)


def test_review_cannot_open_on_an_answer(tmp_path):
    st, plan = story(tmp_path, spoken(["Welcome to the park .", "What stood here ?", "The tallest tower stood here ."]))
    plan.fixed, plan.starts = True, set(plan.order)
    assert review.repair(st, plan, fault(fix="open_on", first=3))[0] is None


def test_review_opens_on_a_later_line(setup):
    st, plan, *_ = setup
    new, _ = review.repair(st, plan, fault(fix="open_on", first=5))
    first = board.group(st.by_n, new)[0]
    assert new is not None and st.by_n[first[0]]["text"] == st.by_n[5]["text"] and new.opening == 5


def test_a_line_said_twice_and_then_cut_has_moved(setup):
    st, plan, *_ = setup
    plan.promise = "The harbour, yesterday"
    new, _ = review.repair(st, plan, fault(fix="open_on", first=5))
    if not st.by_n[new.order[0]].get("again"):
        promise.open_with(st, new, {"first": 5, "units": [5], "how": "again", "cost": 0.0})
        st.settle(new)
    cut, _ = review.repair(st, new, fault(fix="drop", first=5, last=5))
    assert cut.order[0] == 5 and 5 not in cut.drop and cut.order.count(5) == 1


def test_only_a_line_with_more_of_the_promise_takes_over_the_opening(setup):
    st, plan, *_ = setup
    plan.promise = "This boat was under water for eleven years"
    assert 2 in review.better_openings(st, plan) and 4 not in review.better_openings(st, plan)
    assert review.repair(st, plan, fault(fix="open_on", first=4))[0] is None


def test_a_card_nobody_asked_for_is_a_fault(setup):
    st, plan, *_ = setup
    plan.notes.setdefault(1, {})["cards"] = [{"kind": "callout", "text": "11 years", "sub": ""}]
    assert any(f["check"] == "joins and cards" and "nobody asked" in f["what"] for f in review.faults(st, plan))
    new, _ = review.repair(st, plan, fault(fix="remove_text"))
    assert not any(f["check"] == "joins and cards" for f in review.faults(st, new))
    st.cards = {"callout"}
    assert not any(f["check"] == "joins and cards" for f in review.faults(st, plan))


def test_a_picture_that_comes_back_joins_its_recording_and_never_follows_the_ending(tmp_path):
    look = silent()
    look["files"][0]["shots"] = [shot(k * 3.0, k * 3.0 + 3, None) for k in range(4)]
    st, plan = story(tmp_path, look)
    a = [n for n, u in st.by_n.items() if u["file"] == look["files"][0]["name"]]
    other = next(n for n, u in st.by_n.items() if u["file"] != look["files"][0]["name"])
    plan.drop, plan.order = {a[1]: "x"}, [a[0], a[2], other, a[3], a[1]]
    new, _ = review.repair(st, plan, fault(fix="restore", first=a[1], last=a[1]))
    assert [n for n in new.order if n not in new.drop] == [a[0], a[1], a[2], other, a[3]]
    plan.order, plan.drop = [a[0], a[2], a[1], other], {a[1]: "x"}
    new, _ = review.repair(st, plan, fault(fix="end_on", first=a[0], last=a[0]))
    assert [n for n in new.order if n not in new.drop] == [a[2], other, a[0]]  # moved there, nothing lost


def test_a_long_view_gets_a_slow_move(tmp_path):
    st, plan = story(tmp_path, spoken(TEXT * 3), **{"retakes.enabled": False})
    st.settle(plan)
    long = lambda: [f for f in review.faults(st, plan) if f["what"].startswith("the same picture for")]  # noqa: E731
    assert long()
    st.prof.values["moves.enabled"] = False
    review.vary(st, plan)
    assert long()  # the style keeps the camera still
    st.prof.values["moves.enabled"] = True
    review.vary(st, plan)
    assert not long() and 0 < sum(bool(n.get("push")) for n in plan.notes.values()) < len(board.group(st.by_n, plan))


def test_a_part_that_is_brought_back_may_be_named_from_nought(tmp_path):
    st, plan = story(tmp_path, spoken(), **{"retakes.enabled": False})
    st.settle(plan)
    plan.drop[2] = "x"
    new, did = review.repair(st, plan, fault(fix="restore", first=0, last=2))
    assert new is not None and 2 not in new.drop and did.startswith("brought back")
