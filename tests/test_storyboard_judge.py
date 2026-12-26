"""Fresh eyes: two videos compared blind, four readers who find one kind of fault each, and the bar."""

import pytest
from PIL import Image

from rushes.storyboard import board, judge, rounds
from tests.storyboard_look import TEXT, row, shot, spoken
from tests.test_storyboard_propose import answers, story


def laid(st, plan, **more):
    return board.lay_out(st.look, st.units, plan, st.prof, made={"by": "m"}, **more)


@pytest.fixture
def two(tmp_path):
    """A storyboard, and the same without its greeting."""
    st, plan = story(tmp_path, spoken())
    st.settle(plan)
    plan.title, plan.point = "Eleven years under water", "The boat floats again."
    for g in board.group(st.by_n, plan):
        plan.notes[g[0]] = {"title": "The boat", "why": "SECRETREASON of the oak."}
    new = plan.copy()
    new.drop[1] = "a greeting"
    st.settle(new)
    return st, plan, laid(st, plan), laid(st, new)


def votes(monkeypatch, *better):
    return answers(monkeypatch, *[{"difference": "d", "better": b} for b in better])


def test_a_pair_is_judged_blind_and_in_both_orders(two, monkeypatch):
    st, _, old, new = two
    asked = votes(monkeypatch, "2", "1", "2", "1")
    assert judge.blind(rounds.one_by_one, st, old, new) == 1
    assert len(asked) == 4
    first = [r["user"].split("VIDEO 1")[1].split("VIDEO 2")[0] for r in asked]
    assert ["welcome back" in x for x in first] == [True, False, True, False]
    for r in asked:  # nothing says who made it, which is new, why a part is there, or how a part is numbered
        words = r["user"].lower()
        assert "secretreason" not in words and not any(
            w in words for w in (" new ", "newer", "older", "part 1", "left out", "storyboard")
        )
        assert "story editor" not in r["system"]
    assert len({r["user"].split("You are:")[1].split("\n")[0] for r in asked}) == 2


@pytest.mark.parametrize(
    ("better", "won"),
    [
        (("1", "1", "1", "1"), 0),  # whatever is shown first
        (("2", "1", "2", "same"), 1),
        (("2", "1", "same", "same"), 0),
        (("1", "2", "1", "2"), -1),
        ((None, None, None, None), None),
    ],
)
def test_an_answer_that_follows_the_order_decides_nothing(two, monkeypatch, better, won):
    st, _, old, new = two
    answers(monkeypatch, *[b and {"difference": "d", "better": b} for b in better])
    assert judge.blind(rounds.one_by_one, st, old, new) == won


def test_the_same_video_is_not_asked_about(two, monkeypatch):
    st, plan, old, _ = two
    asked = answers(monkeypatch)
    assert judge.blind(rounds.one_by_one, st, old, laid(st, plan)) == 0 and not asked


def test_a_shot_that_is_only_wished_for_wins_nothing(two):
    st, plan, old, _ = two
    plan.notes[1]["seen"] = {"kind": "missing", "say": "the boat on the sea bed", "hold": 3.0}
    assert judge.watched(laid(st, plan)) == judge.watched(old)


def test_a_finding_names_words_that_are_there(two, monkeypatch):
    st, _, old, _ = two
    rows = [
        {"beat": 1, "check": "earns its place", "words": "welcome back to the workshop", "what": "The greeting tells nothing", "matters": True},
        {"beat": 2, "check": "order", "words": "the storm in Bergen", "what": "Nobody knows which storm", "matters": True},
        {"beat": 99, "check": "order", "words": "", "what": "It is a bit slow overall", "matters": True},
    ]  # fmt: skip
    answers(monkeypatch, {"faults": rows})
    got = judge.editor(st, old)
    assert [(f["beat"], f["check"], f["matters"]) for f in got] == [(1, "earns its place", True)]
    assert any("is not there" in r for r in st.refused)


def test_the_stranger_gets_only_the_beginning(tmp_path, monkeypatch):
    st, plan = story(tmp_path, spoken(TEXT * 3), **{"retakes.enabled": False})
    st.settle(plan)
    doc = laid(st, plan)
    asked = answers(
        monkeypatch, {"about": "a boat", "stays": False, "why": "The greeting tells me nothing", "words": "Hello and welcome"}
    )
    faults, about = judge.stranger(st, doc)
    assert about == "a boat" and [(f["check"], f["beat"], f["what"]) for f in faults] == [
        ("opening", 1, "The greeting tells me nothing")
    ]
    assert len(asked[0]["user"]) < len(judge.watched(doc)) and "..." in asked[0]["user"]


def test_a_statement_nobody_made_is_found_where_it_stands(two, monkeypatch):
    st, _, old, _ = two
    row = {
        "where": "title",
        "beat": 3,
        "words": "Eleven years",
        "what": "It was ten years",
        "true_is": "ten years",
        "matters": True,
    }
    answers(monkeypatch, {"faults": [row, row | {"where": "reason", "words": "of the oak"}, row | {"where": "words", "beat": 0}]})
    got = judge.facts(st, old)
    assert [(f["where"], f["beat"], f["check"], f["true_is"]) for f in got] == [
        ("title", 0, "promise", "ten years"),
        ("reason", 3, "truth", "ten years"),
    ]


def test_the_picture_reader_sees_the_stills(tmp_path, monkeypatch):
    look = spoken(extra=[row("boat.mp4", "footage", shots=[shot(0, 6, None)], duration=6.0)])
    for r, colour in zip(look["files"], ("red", "blue")):
        still = tmp_path / "stills" / f"{colour}.jpg"
        still.parent.mkdir(exist_ok=True)
        Image.new("RGB", (64, 36), colour).save(still)
        r["shots"][0]["still"] = str(still)
    st, plan = story(tmp_path, look)
    st.settle(plan)
    n = len(board.group(st.by_n, plan))
    finding = {"beat": 2, "what": "A face while the boat is described", "better": "P2", "matters": True}
    asked = answers(monkeypatch, {"faults": [finding]})
    got = judge.pictures(st, laid(st, plan))
    assert len(asked[0]["cfg"]["images"]) == n and [(f["beat"], f["better"]) for f in got] == [(2, "P2")]


def test_without_eyes_a_clip_is_found_by_its_name_and_nothing_is_called_good(tmp_path, monkeypatch):
    look = spoken(extra=[row("the boat floats.mp4", "footage", shots=[shot(0, 6, None)], duration=6.0)])
    st, plan = story(tmp_path, look)
    st.settle(plan)
    beat = len(board.group(st.by_n, plan))

    def reply(req):
        if req["label"].endswith("by name"):
            assert "the boat floats" in req["user"] and not req["cfg"].get("images")
            return {"faults": [{"beat": beat, "better": "P2", "what": "It floats, and nobody sees it"}]}
        return {"faults": []} if "stranger" not in req["label"] else {"about": "", "stays": True, "why": "", "words": ""}

    answers(monkeypatch, *[reply] * 9)
    seen = judge.look(rounds.one_by_one, st, plan, laid(st, plan), sees=False, small=False)
    assert [(f["beat"], f["better"]) for f in seen.open] == [(beat, "P2")]
    assert "pictures" not in seen.answered
    plan.notes.setdefault(board.group(st.by_n, plan)[-1][0], {})["seen"] = {
        "kind": "clip",
        "file": "the boat floats.mp4",
        "from": 0.0,
        "hold": 2.0,
    }
    assert judge.named(st, laid(st, plan)) == []  # it is seen there already
    beat = 1
    assert [f["beat"] for f in judge.named(st, laid(st, plan))] == [1]  # and may come back over another part


def test_a_reader_who_did_not_answer_leaves_the_bar_open(two, monkeypatch):
    st, plan, old, _ = two

    def reply(req):
        return {
            "storyboard editor": {"faults": []},
            "storyboard stranger": {"about": "a boat", "stays": True, "why": "", "words": ""},
        }.get(req["label"])

    answers(monkeypatch, *[reply] * 5)
    seen = judge.look(rounds.one_by_one, st, plan, old, sees=False, small=False)
    state = {r["check"]: r["state"] for r in judge.bar(seen)}
    assert seen.answered == {"stranger", "editor"} and not judge.good_enough(seen)
    assert state["truth"] == state["pictures"] == "open" and state["order"] == state["opening"] == "met"
    assert set(state) == set(judge.BAR) and all(r["say"].endswith(".") for r in judge.bar(None))


def test_a_small_model_reads_a_few_beats_at_a_time(tmp_path, monkeypatch):
    st, plan = story(tmp_path, spoken(TEXT * 4), **{"retakes.enabled": False})
    st.settle(plan)
    doc = laid(st, plan)
    asked = answers(
        monkeypatch,
        *[lambda r: {"faults": []} if "stranger" not in r["label"] else {"about": "", "stays": True, "why": "", "words": ""}]
        * 40,
    )
    seen = judge.look(rounds.one_by_one, st, plan, doc, sees=False, small=True)
    assert next(r["state"] for r in judge.bar(seen) if r["check"] == "one point") == "open"  # and it is told so
    editors = [r for r in asked if r["label"].endswith("editor")]
    assert len(doc["beats"]) > judge.WINDOW and len(editors) > 1
    asks = [r["schema"]["properties"]["faults"]["items"]["properties"]["check"]["enum"] for r in editors]
    assert "beats 1 to 6 of" in editors[0]["user"] and "it goes on after them" in editors[0]["user"]
    assert "ending" not in asks[0] and "ending" in asks[-1] and not any("one point" in a for a in asks)
    assert all(
        r["user"].count("  heard: ") <= judge.WINDOW and r["schema"]["properties"]["faults"]["maxItems"] == 1 for r in editors
    )


def test_a_quote_is_found_as_people_write_it():
    assert judge._in("don't stop", "We don’t stop here.") and judge._in("古い船", "これは古い船です。")
    assert not judge._in("the storm in Bergen", "This boat was under water.") and not judge._in("", "Anything")


def test_a_fault_of_the_whole_needs_no_words_and_a_lost_one_is_no_praise(two, monkeypatch):
    st, plan, old, _ = two
    whole = {"beat": 0, "check": "one point", "words": "", "what": "It never comes to its point at all", "matters": True}
    answers(monkeypatch, {"faults": [whole]})
    assert [(f["beat"], f["what"]) for f in judge.editor(st, old)] == [(0, "It never comes to its point at all")]
    lost = {"beat": 1, "check": "order", "words": "words nobody says there", "what": "It comes out of nowhere", "matters": True}

    def reply(req):
        if "stranger" in req["label"]:
            return {"about": "a boat", "stays": True, "why": "", "words": ""}
        return {"faults": [lost] if "editor" in req["label"] else []}

    answers(monkeypatch, *[reply] * 9)
    seen = judge.look(rounds.one_by_one, st, plan, old, sees=False, small=False)
    assert not seen.open and not judge.good_enough(seen)
    assert next(r["state"] for r in judge.bar(seen) if r["check"] == "order") == "open"


def test_every_finding_of_every_reader_counts(two, monkeypatch):
    """Each of the four finds something that matters, and each shows on the bar as weak, with the reason."""
    st, plan, old, _ = two
    lines = {
        "stranger": ({"about": "?", "stays": False, "why": "The greeting tells me nothing", "words": "Hello"}, "opening"),
        "editor": ({"faults": [{"beat": 2, "check": "order", "words": "two summers", "what": "Out of what did they get it", "matters": True}]}, "order"),
        "facts": ({"faults": [{"where": "point", "beat": 0, "words": "floats again", "what": "Nobody says again", "true_is": "It floats", "matters": True}]}, "truth"),
        "picture check": ({"faults": [{"beat": 1, "what": "The picture is black", "better": "none", "matters": True}]}, "pictures"),
    }  # fmt: skip
    monkeypatch.setattr(judge, "_still", lambda story, seen: "a.jpg")
    monkeypatch.setattr(judge, "_jpeg", lambda path: "x")
    beat = next(k for k, b in enumerate(old["beats"], 1) if "two summers" in b["heard"]["text"])
    lines["editor"][0]["faults"][0]["beat"] = beat
    asked = answers(monkeypatch, *[lambda r: lines[r["label"].removeprefix("storyboard ")][0]] * 4)
    seen = judge.look(rounds.one_by_one, st, plan, old, sees=True, small=False)
    assert {f["lens"] for f in seen.open if f["by"] == "model"} == {"stranger", "editor", "facts", "pictures"}
    state = {r["check"]: r for r in judge.bar(seen)}
    for _, check in lines.values():
        assert state[check]["state"] == "weak" and state[check]["why"]
    assert "Parts left out" not in asked[1]["user"]


def test_the_facts_are_held_against_what_was_recorded_and_not_only_what_plays(two, monkeypatch):
    st, _, _, new = two  # the greeting is not in the new one
    asked = answers(monkeypatch, *[{"faults": []}] * 3)
    judge.facts(st, new)
    assert "welcome back" in asked[0]["user"] and "SECRETREASON" in asked[0]["user"]
    judge.facts(st, new, range(0, 1))  # a small model gets the parts around these beats, and what the title is about
    assert "What was recorded around these beats" in asked[1]["user"] and "eleven years" in asked[1]["user"]


def test_a_stranger_who_leaves_counts_also_when_the_quote_is_wrong(tmp_path, monkeypatch):
    st, plan = story(tmp_path, spoken())
    st.settle(plan)
    doc = board.lay_out(st.look, st.units, plan, st.prof)
    leaves = {"about": "?", "stays": False, "why": "The greeting tells me nothing"}
    answers(
        monkeypatch,
        leaves | {"words": "something nobody said"},
        leaves | {"words": " ".join(doc["beats"][1]["heard"]["text"].split()[:4])},
    )
    (wrong,), _ = judge.stranger(st, doc)
    (right,), _ = judge.stranger(st, doc)
    assert (wrong["beat"], wrong["words"], wrong["matters"]) == (1, "", True)
    assert right["beat"] == 2 and right["words"]


def test_nobody_guesses_what_is_on_a_slide(tmp_path, monkeypatch):
    """The first slide is often only a title: by its number the wrong one was shown for "this is the plan"."""
    slides = [row(f"Slide{k}.png", "still", shots=[shot(0, 0, None)], duration=0.0) for k in (1, 2)]
    st, plan = story(tmp_path, spoken(extra=slides))
    st.settle(plan)
    doc = laid(st, plan)
    asked = answers(monkeypatch, {"faults": [{"beat": 2, "better": "ask", "what": "Here is the plan, and nobody sees it"}]})
    (one,) = judge.named(st, doc)
    assert (one["beat"], one["better"], one["tried"], one["matters"]) == (2, "none", True, True)
    better = asked[0]["schema"]["properties"]["faults"]["items"]["properties"]["better"]["enum"]
    assert better == ["ask"] and "Slide1.png, Slide2.png" in asked[0]["user"]


@pytest.mark.parametrize(
    ("name", "nothing"),
    [("Slide3.png", True), ("IMG_0552.mp4", True), ("20260613_123002.mp4", True), ("Screenshot 2026-04-18 at 11.31.20.png", True),
     ("P1040233.MP4", True), ("IMG-20240101-WA0003.jpg", True), ("Chat Image 2024-01-01 at 10.11.12.jpeg", True), ("chat-2024-01-01-101112.jpeg", True), ("Bildschirmfoto 2024-01-01 um 10.11.12.png", True), ("Screenshot from 2024-01-01.png", True), ("Presentation1.png", True), ("Diapositive4.png", True), ("Capture.PNG", True), ("MAH01234.MP4", True), ("presentation of the boat.png", False), ("A003_02.mp4", True), ("Folie 4.jpg", True), ("machines.jpg", False), ("last one, sunset.mp4", False),
     ("clip_02 sticks.mp4", False), ("the boat floats.mp4", False), ("桥.jpg", False), ("map.png", False)],
)  # fmt: skip
def test_a_name_that_says_nothing(name, nothing):
    assert board.says_nothing(name) is nothing
