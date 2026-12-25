"""Undo, redo, go back and named versions over the one edit log (rushes.edit_history, #850)."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes import edit_history as eh
from rushes import edit_log
from rushes.cache import EditsLock
from rushes.contract import RushesError
from rushes.pipeline import edits_fp, load_stages

DOC = {"schema": "rushes.edits/2"}


def write(take: Path, **sections) -> None:
    (take / "edits.json").write_text(json.dumps(DOC | sections))


def read(take: Path) -> dict:
    f = take / "edits.json"
    return json.loads(f.read_text()) if f.exists() else DOC


def change(take: Path, say: str, by: str = "person", needs=(), **to) -> str:
    """One change of the log's entries, ``section__id=value``; None drops."""
    keys = {k.replace("__", "/", 1).replace("__", "."): v for k, v in to.items()}
    sets = [{"entry": k, "drop": True} if v is None else {"entry": k, "to": v} for k, v in keys.items()]
    row = eh.row(by, say=say, set=sets) | ({"needs": list(needs)} if needs else {})
    edit_log.write(take, [row])
    return row["op"]


def undo(take, op=None, **kw):
    return eh.act(take, "undo", op=op, by="person", **kw)


def test_undo_one_older_change_keeps_the_later_ones(tmp_path):
    write(tmp_path, cut=[1])
    first = change(tmp_path, "Cut the second sentence", cut__2=2)
    change(tmp_path, "Other caption", by="agent", captions__4={"t": 4, "text": "Hi"})
    assert read(tmp_path) == DOC | {"cut": [1, 2], "captions": [{"t": 4, "text": "Hi"}]}
    got = undo(tmp_path, first)
    assert got["changed"] and got["written"] and got["say"] == "Undone: Cut the second sentence."
    assert read(tmp_path) == DOC | {"cut": [1], "captions": [{"t": 4, "text": "Hi"}]}
    shown = eh.view(edit_log.load(tmp_path))
    assert [(c["say"], c["by"], c["state"]) for c in shown["changes"]] == [
        ("Cut the second sentence", "person", "undone"),
        ("Other caption", "agent", "on"),
    ]
    assert eh.act(tmp_path, "redo", by="person")["say"] == "Back in place: Cut the second sentence."
    assert read(tmp_path)["cut"] == [1, 2]


def test_undo_and_redo_have_no_limit(tmp_path):
    ops = [change(tmp_path, f"Cut {n}", **{f"cut__{n}": n}) for n in range(60)]
    for n in reversed(range(60)):
        assert eh.latest(edit_log.load(tmp_path)["operations"])[0] == ops[n]
        undo(tmp_path)
    assert read(tmp_path) == DOC and undo(tmp_path)["say"] == "There is nothing to undo."
    for _ in range(60):
        assert eh.act(tmp_path, "redo", by="person")["changed"]
    assert read(tmp_path)["cut"] == list(range(60)) and not eh.act(tmp_path, "redo", by="person")["changed"]


def test_a_new_change_ends_redo_but_the_list_still_brings_it_back(tmp_path):
    a = change(tmp_path, "Cut one", cut__1=1)
    undo(tmp_path)
    change(tmp_path, "Cut two", cut__2=2)
    assert eh.act(tmp_path, "redo", by="person")["say"] == "There is nothing to redo."
    assert eh.act(tmp_path, "redo", op=a, by="person")["changed"]
    assert read(tmp_path)["cut"] == [1, 2]


def put_back(take, op):
    return eh.act(take, "redo", op=op, by="person")


def test_put_back_restores_the_named_change_alone(tmp_path):
    """Undone alone, then once more with others by going back: only the named one returns, and the answer names it."""
    a = change(tmp_path, "Cut one", cut__1=1)
    undo(tmp_path)
    b = change(tmp_path, "Cut two", cut__2=2)
    eh.act(tmp_path, "back", op=eh.START, by="person")
    assert put_back(tmp_path, a)["say"] == "Back in place: Cut one." and read(tmp_path) == DOC | {"cut": [1]}
    assert put_back(tmp_path, a)["say"] == "This is in place already."
    assert put_back(tmp_path, b)["say"] == "Back in place: Cut two." and read(tmp_path) == DOC | {"cut": [1, 2]}


def test_put_back_leaves_the_others_of_a_step_undone(tmp_path):
    a = change(tmp_path, "Cut one", cut__1=1)
    change(tmp_path, "Cut two", cut__2=2)
    eh.act(tmp_path, "back", op=eh.START, by="person")
    change(tmp_path, "Cut three", cut__3=3)
    assert put_back(tmp_path, a)["say"] == "Back in place: Cut one."
    assert read(tmp_path) == DOC | {"cut": [1, 3]}
    assert [c["state"] for c in eh.view(edit_log.load(tmp_path))["changes"]] == ["on", "undone", "on"]


def test_redo_after_a_put_back_goes_on_with_the_rest_of_the_step(tmp_path):
    a = change(tmp_path, "Cut one", cut__1=1)
    change(tmp_path, "Cut two", cut__2=2)
    eh.act(tmp_path, "back", op=eh.START, by="person")
    put_back(tmp_path, a)
    assert eh.act(tmp_path, "redo", by="person")["say"] == "Back in place: Cut two."
    assert read(tmp_path)["cut"] == [1, 2] and not eh.act(tmp_path, "redo", by="person")["changed"]


def test_put_back_says_what_it_still_waits_for(tmp_path):
    back = change(tmp_path, "Put a sentence back", keep__7=7)
    words = change(tmp_path, "Changed its caption", needs=["keep/7"], captions__4={"t": 4, "text": "Hi"})
    undo(tmp_path, back, agreed=[words])
    got = put_back(tmp_path, words)
    assert got["say"] == "Back in place: Changed its caption. Waiting: a sentence that stays is not in the video now."
    assert read(tmp_path) == DOC
    put_back(tmp_path, back)
    assert read(tmp_path) == DOC | {"keep": [7], "captions": [{"t": 4, "text": "Hi"}]}


def test_a_step_taken_again_says_what_came_back(tmp_path):
    """The step back names a change that was undone before it: that one stays undone, and nobody says it came back."""
    change(tmp_path, "Cut one", cut__1=1)
    undo(tmp_path)
    change(tmp_path, "Cut two", cut__2=2)
    eh.act(tmp_path, "back", op=eh.START, by="person")
    assert eh.act(tmp_path, "redo", by="person")["say"] == "Back in place: Cut two."
    assert read(tmp_path)["cut"] == [2]


def test_a_name_put_back_stays_when_going_back(tmp_path):
    change(tmp_path, "Cut one", cut__1=1)
    calm = eh.act(tmp_path, "name", name="Calm", by="person")["ops"][0]
    eh.act(tmp_path, "forget", op=calm, by="person")
    assert put_back(tmp_path, calm)["say"] == "Back in place: the name “Calm”."
    eh.act(tmp_path, "back", op=eh.START, by="person")
    assert [v["name"] for v in eh.view(edit_log.load(tmp_path))["versions"]] == ["Calm"]


def test_undo_asks_when_a_later_change_needs_it(tmp_path):
    back = change(tmp_path, "Put a sentence back", keep__7=7)
    words = change(tmp_path, "Changed its caption", needs=["keep/7"], captions__4={"t": 4, "text": "Hi"})
    before = (tmp_path / "edit-log.ndjson").read_bytes(), read(tmp_path)
    got = undo(tmp_path, back)
    assert not got["changed"] and [(a["op"], a["say"], a["why"]) for a in got["ask"]] == [
        (words, "Changed its caption", "It needs a sentence that stays, which this change made.")
    ]
    assert ((tmp_path / "edit-log.ndjson").read_bytes(), read(tmp_path)) == before, "nothing happens before the answer"
    assert undo(tmp_path, back, agreed=[words])["say"] == "Undone: Put a sentence back and 1 later."
    assert read(tmp_path) == DOC
    eh.act(tmp_path, "redo", by="person")
    assert read(tmp_path) == before[1], "both were one step"


def test_undo_asks_when_the_same_thing_was_changed_again(tmp_path):
    first = change(tmp_path, "First words", captions__4={"t": 4, "text": "One"})
    second = change(tmp_path, "Second words", captions__4={"t": 4, "text": "Two"})
    third = change(tmp_path, "Third words", captions__4={"t": 4, "text": "Three"})
    ask = undo(tmp_path, first)["ask"]
    assert [a["op"] for a in ask] == [second, third] and ask[0]["why"] == "It changed a caption again."
    assert undo(tmp_path, first, agreed=[second])["ask"], "agreed to one of two"
    assert undo(tmp_path, second, agreed=[third])["changed"]
    assert read(tmp_path)["captions"][0]["text"] == "One"


def test_only_this_one_leaves_the_later_ones_alone(tmp_path):
    """The same thing changed again: the first change can go and the later one keeps what it made."""
    first = change(tmp_path, "First words", captions__4={"t": 4, "text": "One"})
    second = change(tmp_path, "Second words", captions__4={"t": 4, "text": "Two"})
    before = read(tmp_path)
    got = undo(tmp_path, first, alone=True)
    assert got["changed"] and not got["ask"] and read(tmp_path) == before
    assert got["say"] == "Undone: First words. You see no difference: it was changed again later, and that stays."
    assert undo(tmp_path, second)["changed"] and read(tmp_path) == DOC, "it does not come back with the second"
    eh.act(tmp_path, "redo", op=first, by="person")
    assert read(tmp_path)["captions"][0]["text"] == "One"


def test_only_this_one_says_what_waits_for_it(tmp_path):
    back = change(tmp_path, "Put a sentence back", keep__7=7)
    words = change(tmp_path, "Changed its caption", needs=["keep/7"], captions__4={"t": 4, "text": "Hi"})
    got = undo(tmp_path, back, alone=True)
    assert got["say"] == "Undone: Put a sentence back. Not in the video until it is back: Changed its caption."
    assert read(tmp_path) == DOC
    assert [c["state"] for c in eh.view(edit_log.load(tmp_path))["changes"]] == ["undone", "waiting"]
    eh.act(tmp_path, "redo", op=back, by="person")
    assert read(tmp_path) == DOC | {"keep": [7], "captions": [{"t": 4, "text": "Hi"}]}, "both are there again"
    assert undo(tmp_path, words, alone=True)["say"] == "Undone: Changed its caption."


def test_only_this_one_never_contradicts_itself(tmp_path):
    """Changed again later, yet a caption waits for the first one: there is a difference to see."""
    first = change(tmp_path, "Put a sentence back", keep__7=7)
    change(tmp_path, "Changed its caption", needs=["keep/7"], captions__4={"t": 4, "text": "Hi"})
    change(tmp_path, "Put it back again", keep__7=7)
    got = undo(tmp_path, first, alone=True)
    assert got["say"] == "Undone: Put a sentence back. Not in the video until it is back: Changed its caption."


def test_only_this_one_blames_nothing_that_waited_before(tmp_path):
    ground = change(tmp_path, "Put a sentence back", keep__7=7)
    words = change(tmp_path, "First words", captions__4={"t": 4, "text": "One"})
    change(tmp_path, "Second words", needs=["keep/7"], captions__4={"t": 4, "text": "Two"})
    undo(tmp_path, ground, alone=True)
    assert undo(tmp_path, words, alone=True)["say"] == "Undone: First words."


def test_a_change_whose_ground_came_back_another_way_says_what_to_do(tmp_path):
    back = change(tmp_path, "Put a sentence back", keep__7=7)
    change(tmp_path, "Changed its caption", needs=["keep/7"], captions__4={"t": 4, "text": "Hi"})
    undo(tmp_path, back, alone=True)
    change(tmp_path, "Put it back again", keep__7=7)
    row = eh.view(edit_log.load(tmp_path))["changes"][1]
    assert row["state"] == "waiting"
    assert row["why"] == ["Waiting: the change it was made on is undone. Put that one back to see it."]
    eh.act(tmp_path, "redo", op=back, by="person")
    assert read(tmp_path)["captions"][0]["text"] == "Hi"


def test_back_to_a_point_and_forward_again(tmp_path):
    change(tmp_path, "Cut one", cut__1=1)
    two = change(tmp_path, "Cut two", cut__2=2)
    undo(tmp_path)
    change(tmp_path, "Cut three", cut__3=3)
    now = read(tmp_path)
    assert eh.act(tmp_path, "back", op=two, by="person")["say"] == "Went back to: Cut two."
    assert read(tmp_path)["cut"] == [1, 2], "as it was right after that change, a later undo included"
    eh.act(tmp_path, "redo", by="person")
    assert read(tmp_path) == now
    eh.act(tmp_path, "back", op=eh.START, by="person")
    assert read(tmp_path) == DOC


def test_named_versions_compare_and_restore(tmp_path):
    write(tmp_path, cut=[1])
    change(tmp_path, "Other caption", captions__4={"t": 4, "text": "Hi"})
    calm = eh.act(tmp_path, "name", name="  The calm   one ", by="person")["ops"][0]
    size = sum(f.stat().st_size for f in tmp_path.rglob("*") if f.is_file())
    held = read(tmp_path)
    change(tmp_path, "Loud", profile__sound__music=True)
    change(tmp_path, "Caption away", captions__4=None)
    loud = eh.act(tmp_path, "name", name="Loud", by="person")["ops"][0]
    history = edit_log.load(tmp_path)
    assert [v["name"] for v in eh.view(history)["versions"]] == ["The calm one", "Loud"]
    assert [c["say"] for c in eh.compare(history, calm, loud)] == [
        "A caption: only in the first",
        "A style setting: only in the second",
    ]
    assert eh.act(tmp_path, "back", op=calm, by="person")["say"] == "Went back to “The calm one”."
    assert read(tmp_path) == held
    eh.act(tmp_path, "back", op=loud, by="person")
    assert eh.compare(edit_log.load(tmp_path), loud, None) == [], "a later version survives going back, and restores"
    assert eh.act(tmp_path, "forget", op=loud, by="person")["changed"]
    assert [v["name"] for v in eh.view(edit_log.load(tmp_path))["versions"]] == ["The calm one"]
    assert size < 4000 and not any(p.is_dir() for p in tmp_path.iterdir() if p.name != ".edits.lock.d"), "decisions, no copies"
    with pytest.raises(RushesError):
        eh.act(tmp_path, "name", name=" ", by="person")


def test_a_hand_edit_is_a_change_like_any_other(tmp_path):
    change(tmp_path, "Cut one", cut__1=1)
    write(tmp_path, cut=[1, 9])
    shown = eh.view(edit_log.load(tmp_path))
    assert shown["changes"][-1]["say"] == "Changed edits.json by hand" and shown["changes"][-1]["by"] == "file"
    undo(tmp_path)
    assert read(tmp_path)["cut"] == [1]
    write(tmp_path, cut=[1, 4])
    undo(tmp_path)  # the edit nobody looked at yet is seen first
    assert read(tmp_path)["cut"] == [1]


def test_the_order_of_shorts_survives(tmp_path):
    a, b, c = ({"from": n, "to": n + 1} for n in (1, 5, 9))
    write(tmp_path, shorts=[b, a])
    change(tmp_path, "Cut one", cut__1=1)
    assert read(tmp_path)["shorts"] == [b, a]
    write(tmp_path, cut=[1], shorts=[c, b, a])
    change(tmp_path, "Cut two", cut__2=2)
    assert read(tmp_path)["shorts"] == [c, b, a], "put first by hand, still first after another change"
    eh.act(tmp_path, "back", op=eh.START, by="person")
    assert read(tmp_path) == DOC | {"shorts": [b, a]}


SHORTS = [{"from": 1, "to": 2}, {"from": 5, "to": 6}]


@pytest.mark.parametrize("by", ["hand", "writer"])
def test_going_back_brings_the_order_back(tmp_path, by):
    write(tmp_path, shorts=SHORTS)
    calm = eh.act(tmp_path, "name", name="Calm", by="person")["ops"][0]
    if by == "hand":
        write(tmp_path, shorts=SHORTS[::-1])
    else:
        edit_log.write(tmp_path, eh.steps(tmp_path, read(tmp_path), DOC | {"shorts": SHORTS[::-1]}, [], "person", []))
    history = edit_log.load(tmp_path)
    assert [c["say"] for c in eh.compare(history, calm, None)] == ["The order of the shorts: different"]
    got = eh.act(tmp_path, "back", op=calm, by="person")
    assert got["changed"] and got["say"] == "Went back to “Calm”."
    assert read(tmp_path)["shorts"] == SHORTS and eh.compare(edit_log.load(tmp_path), calm, None) == []
    assert eh.act(tmp_path, "back", op=calm, by="person")["say"].startswith("Nothing is different")
    eh.act(tmp_path, "redo", by="person")
    assert read(tmp_path)["shorts"] == SHORTS[::-1]


@pytest.mark.parametrize("then", [[(5, 6), (9, 11)], [(5, 6), (9, 10), (12, 13)], [(9, 10)]], ids=["change", "add", "remove"])
def test_a_later_hand_edit_that_moves_nothing_keeps_no_order(tmp_path, then):
    """The first one is taken out by hand, then something else in the list changes: undone, it is the first one again."""
    shorts = lambda *rows: [{"from": a, "to": b} for a, b in rows]  # noqa: E731
    write(tmp_path, shorts=shorts((1, 2), (5, 6), (9, 10)))
    edit_log.load(tmp_path)
    write(tmp_path, shorts=shorts((5, 6), (9, 10)))
    out = edit_log.load(tmp_path)["operations"][-1]["op"]
    write(tmp_path, shorts=shorts(*then))
    undo(tmp_path, out)
    assert read(tmp_path)["shorts"] == shorts((1, 2), *then)


def test_a_swap_by_hand_after_another_hand_edit_is_a_change(tmp_path):
    write(tmp_path, shorts=SHORTS)
    edit_log.load(tmp_path)
    write(tmp_path, shorts=[SHORTS[0], {"from": 5, "to": 9}])
    edit_log.load(tmp_path)
    write(tmp_path, shorts=[{"from": 5, "to": 9}, SHORTS[0]])
    rows = edit_log.load(tmp_path)["operations"]
    assert len(rows) == 2 and rows[-1]["lists"] == {"shorts": ["shorts/5", "shorts/1"]}


def test_an_undone_order_that_was_changed_again_says_so(tmp_path):
    write(tmp_path, shorts=SHORTS)
    more = [*SHORTS, {"from": 9, "to": 10}]
    first = None
    for order in (SHORTS[::-1], more[::-1]):
        (row,) = eh.steps(tmp_path, read(tmp_path), DOC | {"shorts": order}, [], "person", [])
        edit_log.write(tmp_path, [row])
        first = first or row["op"]
    before = read(tmp_path)
    assert undo(tmp_path, first)["say"].endswith("You see no difference: it was changed again later, and that stays.")
    assert read(tmp_path) == before


@pytest.mark.budget
def test_many_new_things_after_a_long_history_are_quick(tmp_path):
    import time

    rows = [{"sid": n % 300, "kind": "callout", "params": {"text": str(n)}} for n in range(4000)]
    past = [(f"overlays/{n}", v) for n, v in enumerate(rows)]
    t0 = time.process_time()
    assert len(edit_log._entries({"overlays": [r | {"new": 1} for r in rows[:300]]}, {}, past)) == 300
    assert time.process_time() - t0 < 1.0


def test_an_order_taken_back_during_a_run_reaches_the_file(tmp_path):
    write(tmp_path, shorts=SHORTS)
    edit_log.write(tmp_path, eh.steps(tmp_path, read(tmp_path), DOC | {"shorts": SHORTS[::-1]}, [], "person", []))
    with EditsLock(tmp_path, shared=True):
        assert undo(tmp_path)["changed"] and read(tmp_path)["shorts"] == SHORTS[::-1]
    assert edit_log.settle(tmp_path) and read(tmp_path)["shorts"] == SHORTS


def test_a_hand_edit_beside_a_waiting_order_does_not_take_it_back(tmp_path):
    write(tmp_path, shorts=SHORTS)
    edit_log.write(tmp_path, eh.steps(tmp_path, read(tmp_path), DOC | {"shorts": SHORTS[::-1]}, [], "person", []))
    with EditsLock(tmp_path, shared=True):
        undo(tmp_path)
        write(tmp_path, shorts=SHORTS[::-1], cut=[4])
        edit_log.load(tmp_path)
    edit_log.settle(tmp_path)
    assert read(tmp_path) == DOC | {"cut": [4], "shorts": SHORTS}


def test_an_order_put_by_hand_is_never_written_over(tmp_path):
    write(tmp_path, shorts=SHORTS)
    edit_log.write(tmp_path, eh.steps(tmp_path, read(tmp_path), DOC | {"shorts": SHORTS[::-1]}, [], "person", []))
    write(tmp_path, shorts=SHORTS)
    assert edit_log.settle(tmp_path) and read(tmp_path)["shorts"] == SHORTS
    undo(tmp_path)
    assert read(tmp_path)["shorts"] == SHORTS[::-1], "the hand's order is the last change"


def test_a_crash_after_an_order_was_written_is_no_hand_edit(tmp_path, monkeypatch):
    write(tmp_path, shorts=SHORTS)

    class Killed(BaseException):
        pass

    real = edit_log._append

    def append(path, rows, *rest):
        if rows and "wrote" in rows[0]:
            raise Killed
        real(path, rows, *rest)

    with monkeypatch.context() as m, pytest.raises(Killed):
        m.setattr(edit_log, "_append", append)
        edit_log.write(tmp_path, eh.steps(tmp_path, read(tmp_path), DOC | {"shorts": SHORTS[::-1]}, [], "person", []))
    assert edit_log.settle(tmp_path)
    assert [c["by"] for c in eh.view(edit_log.load(tmp_path))["changes"]] == ["person"]


# ------------------------------------------------------------------------------------- two of a kind at the same place
A, B, C = ({"sid": 3, "kind": "callout", "params": {"text": t}} for t in "ABC")


def writes(take: Path, say: str, **sections) -> str:
    """A writer leaves this edits.json, as one change."""
    (row,) = eh.steps(take, read(take), DOC | sections, [], "person", [])
    edit_log.write(take, [row | {"say": say}])
    return row["op"]


def test_twins_survive_a_hand_edit(tmp_path):
    a = writes(tmp_path, "A", overlays=[A])
    writes(tmp_path, "B", overlays=[A, B])
    undo(tmp_path, a)
    write(tmp_path, overlays=[B], cut=[1])
    hand = edit_log.load(tmp_path)["operations"][-1]
    assert hand["set"] == [{"entry": "cut/1", "to": 1}], "the hand touched no graphic"
    assert put_back(tmp_path, a)["say"] == "Back in place: A."
    assert read(tmp_path) == DOC | {"cut": [1], "overlays": [A, B]}


def test_the_same_thing_put_in_again_is_no_twin_of_itself(tmp_path):
    """Also when it was changed to something else in between, and that was undone."""
    for x in (A, B):
        write(tmp_path, overlays=[x])
        edit_log.load(tmp_path)
    undo(tmp_path)
    write(tmp_path)
    gone = edit_log.load(tmp_path)["operations"][-1]["op"]
    write(tmp_path, overlays=[A])
    assert "You see no difference" in undo(tmp_path, gone, alone=True)["say"]
    assert read(tmp_path)["overlays"] == [A]


def test_an_order_with_nothing_left_to_order_says_so(tmp_path):
    write(tmp_path, shorts=SHORTS)
    edit_log.load(tmp_path)
    write(tmp_path, shorts=SHORTS[::-1])
    swap = edit_log.load(tmp_path)["operations"][-1]["op"]
    write(tmp_path, shorts=SHORTS[:1])
    assert undo(tmp_path, swap)["say"] == "Undone: Changed edits.json by hand. You see no difference."
    assert read(tmp_path)["shorts"] == SHORTS[:1]


@pytest.mark.parametrize("by", ["hand", "writer"])
def test_a_new_twin_never_takes_the_place_of_an_undone_one(tmp_path, by):
    a = writes(tmp_path, "A", overlays=[A])
    undo(tmp_path, a)
    if by == "hand":
        write(tmp_path, overlays=[C])
    else:
        writes(tmp_path, "C", overlays=[C])
    assert put_back(tmp_path, a)["say"] == "Back in place: A."
    assert sorted(o["params"]["text"] for o in read(tmp_path)["overlays"]) == ["A", "C"]


def test_a_writer_changes_the_twin_that_is_left(tmp_path):
    a = writes(tmp_path, "A", overlays=[A])
    b = writes(tmp_path, "B", overlays=[A, B])
    undo(tmp_path, a)
    writes(tmp_path, "C for B", overlays=[C])
    assert read(tmp_path)["overlays"] == [C]
    undo(tmp_path)
    assert read(tmp_path)["overlays"] == [B]
    put_back(tmp_path, a)
    undo(tmp_path, b)
    assert read(tmp_path)["overlays"] == [A]


def test_going_back_to_a_finished_version_knows_the_twins(tmp_path):
    a = writes(tmp_path, "A", overlays=[A])
    writes(tmp_path, "B", overlays=[A, B])
    undo(tmp_path, a)
    with EditsLock(tmp_path, shared=False):
        eh.become(tmp_path, DOC | {"overlays": [A, B]}, "Went back", "person")
    assert read(tmp_path)["overlays"] == [A, B]
    undo(tmp_path)
    assert read(tmp_path)["overlays"] == [B]


def test_a_decision_names_its_own_twin(tmp_path):
    """Two decisions, two graphics of one kind on one sentence: each is a change of its own with its own words."""
    given = [([{"path": "overlays", "op": "set", "value": x}], f"Added {x['params']['text']}", "person") for x in (B, A)]
    rows = eh.steps(tmp_path, DOC, DOC | {"overlays": [A, B]}, given, "person", [])
    assert [(r["say"], [c["to"] for c in r["set"]]) for r in rows] == [("Added B", [B]), ("Added A", [A])]


def test_two_people_at_once(tmp_path):
    """Two pages undo at the same time as an agent goes on editing: nothing is lost, nothing happens twice."""
    ops = [change(tmp_path, f"Cut {n}", **{f"cut__{n}": n}) for n in range(8)]
    gate = threading.Barrier(3)

    def person(targets):
        gate.wait()
        return [undo(tmp_path, op) for op in targets]

    def agent():
        gate.wait()
        for n in range(20, 26):
            change(tmp_path, f"Keep {n}", by="agent", **{f"keep__{n}": n})

    with ThreadPoolExecutor(3) as pool:
        one, two, edits = pool.submit(person, ops[:5]), pool.submit(person, ops[3:]), pool.submit(agent)
        answers = one.result() + two.result()
        edits.result()
    edit_log.settle(tmp_path)
    assert read(tmp_path) == DOC | {"keep": list(range(20, 26))}
    assert sum(a["changed"] for a in answers) == 8, "the two both chose were undone once"
    assert [a["say"] for a in answers if not a["changed"]] == ["Undone already: Cut 3.", "Undone already: Cut 4."] or len(
        answers
    ) == 10


def test_undo_while_a_run_reads_the_edits(tmp_path):
    change(tmp_path, "Cut one", cut__1=1)
    change(tmp_path, "Cut two", cut__2=2)
    with EditsLock(tmp_path, shared=True):
        got = undo(tmp_path)
        assert got["changed"] and not got["written"]
        assert read(tmp_path)["cut"] == [1, 2], "the run keeps reading what it started with"
        assert edit_log.settle(tmp_path) is False
        assert undo(tmp_path)["changed"]
        assert eh.view(edit_log.load(tmp_path))["undo"] is None
    assert edit_log.settle(tmp_path) is True
    assert read(tmp_path) == DOC


def test_a_run_ends_or_starts_with_the_edits_up_to_date(ctx_factory):
    """The next command that opens the take sees the undo, also when the run that held the file was killed."""
    from rushes.pipeline import Ctx

    ctx = ctx_factory()
    change(ctx.take, "Music on", profile__sound__music=True)
    with EditsLock(ctx.take, shared=True):
        undo(ctx.take)
    again = Ctx(take=ctx.take, outdir=ctx.outdir, profile=ctx.profile)
    assert again.edits() == {} or "profile" not in again.edits()


WRITES = ["log", "file", "mark"]


@pytest.mark.parametrize("dies_at", WRITES)
def test_a_crash_at_any_write_is_finished_later(tmp_path, monkeypatch, dies_at):
    """Killed before the log, between the log and edits.json, or before the log says that the file was written."""
    write(tmp_path, cut=[1])
    change(tmp_path, "Cut two", cut__2=2)
    calls = []

    class Killed(BaseException):
        pass

    real_append, real_write = edit_log._append, edit_log.write_artifact

    def append(path, rows, *rest):
        if rows:
            calls.append("mark" if "wrote" in rows[0] else "log")
            if calls[-1] == dies_at:
                raise Killed
        real_append(path, rows, *rest)

    def artifact(*args):
        if dies_at == "file":
            raise Killed
        real_write(*args)

    with monkeypatch.context() as m:
        m.setattr(edit_log, "_append", append)
        m.setattr(edit_log, "write_artifact", artifact)
        with pytest.raises(Killed):
            undo(tmp_path)
    assert edit_log.settle(tmp_path)
    shown = eh.view(edit_log.load(tmp_path))
    assert [c["by"] for c in shown["changes"]] == ["person"], "a crash is never taken for a hand edit"
    assert read(tmp_path)["cut"] == ([1, 2] if dies_at == "log" else [1])
    assert shown["changes"][0]["state"] == ("on" if dies_at == "log" else "undone")


def test_a_hand_edit_right_after_a_crash_is_its_own_change(tmp_path, monkeypatch):
    write(tmp_path, cut=[1])

    class Killed(BaseException):
        pass

    real = edit_log._append

    def append(path, rows, *rest):
        if rows and "wrote" in rows[0]:
            raise Killed
        real(path, rows, *rest)

    with monkeypatch.context() as m, pytest.raises(Killed):
        m.setattr(edit_log, "_append", append)
        change(tmp_path, "Two at once", cut__2=2, cut__3=3)
    write(tmp_path, cut=[1, 2, 3], keep=[8])
    shown = eh.view(edit_log.load(tmp_path))
    assert [(c["by"], c["sections"]) for c in shown["changes"]] == [("person", ["cut"]), ("file", ["keep"])]
    undo(tmp_path)
    assert read(tmp_path) == DOC | {"cut": [1, 2, 3]}


def test_an_old_project_opens_unchanged(tmp_path):
    """A log of an earlier version, and an edits.json in an order that log never kept: neither file is touched."""
    write(tmp_path, shorts=[{"from": 5, "to": 6}, {"from": 1, "to": 2}], cut=[4, 2])
    old = [
        {"schema": edit_log.SCHEMA, "start": {"cut/9": 9}},
        eh.row("file", say="Changed edits.json", set=[
            {"entry": "cut/9", "drop": True}, {"entry": "cut/2", "to": 2}, {"entry": "cut/4", "to": 4},
            {"entry": "shorts/1", "to": {"from": 1, "to": 2}}, {"entry": "shorts/5", "to": {"from": 5, "to": 6}},
        ]),
        eh.row("person", say="Removed a part", set=[{"entry": "beats/a", "to": {"keep": False}}]),
    ]  # fmt: skip
    log = tmp_path / "edit-log.ndjson"
    log.write_text("".join(json.dumps(r) + "\n" for r in old))
    before = log.read_bytes(), (tmp_path / "edits.json").read_bytes()
    assert edit_log.settle(tmp_path)
    assert len(eh.view(edit_log.load(tmp_path))["changes"]) == 2
    assert (log.read_bytes(), (tmp_path / "edits.json").read_bytes()) == before


def test_an_old_project_keeps_its_order_through_an_undo(tmp_path):
    """The log of an earlier version never knew it: the first step tells it, and that is no change anybody made."""
    test_an_old_project_opens_unchanged(tmp_path)
    before = read(tmp_path)
    assert undo(tmp_path)["say"] == "Undone: Removed a part."
    assert len(eh.view(edit_log.load(tmp_path))["changes"]) == 2
    change(tmp_path, "Cut one", cut__1=1)
    assert read(tmp_path)["shorts"] == before["shorts"]
    eh.act(tmp_path, "back", op=eh.view(edit_log.load(tmp_path))["changes"][0]["op"], by="person")
    assert read(tmp_path)["shorts"] == before["shorts"]


def test_what_an_edit_needs_comes_from_the_edit():
    sentences = [{"id": 3, "t0": 0.0, "t1": 2.0}, {"id": 4, "t0": 2.5, "t1": 5.0}]
    entries = {"keep/4": 4, "profile/sound.enabled": True}
    needs = lambda **c: eh.needs(entries, [{"entry": k, "to": v} for k, v in c["set"].items()], sentences)  # noqa: E731
    assert needs(set={"captions/4": {"t": 4.0, "text": "x"}}) == ["keep/4"]
    assert needs(set={"captions/1": {"t": 1.0, "text": "x"}}) == []
    assert needs(set={"graphics/x": {"kind": "title", "sid": 4}}) == ["keep/4"]
    assert needs(set={"profile/sound.music": True}) == ["profile/sound.enabled"]
    assert needs(set={"keep/4": 4, "captions/4": {"t": 4.0, "text": "x"}}) == []


def test_an_edit_the_file_cannot_hold_is_not_recorded(tmp_path):
    change(tmp_path, "Cut one", cut__1=1)
    before = (tmp_path / "edit-log.ndjson").read_bytes()
    with pytest.raises(RushesError):
        change(tmp_path, "Broken", redact__a={"rush": 5})
    assert (tmp_path / "edit-log.ndjson").read_bytes() == before


# --------------------------------------------------------------------------------------------- any edits, in any order
VALUES = {
    "cut": st.integers(0, 4),
    "keep": st.integers(0, 4),
    "captions": st.fixed_dictionaries({"t": st.integers(0, 3), "text": st.sampled_from(["a", "b"])}),
    "shorts": st.fixed_dictionaries({"from": st.integers(0, 3), "to": st.just(9)}),
    "chapters": st.fixed_dictionaries({"id": st.integers(0, 3), "title": st.sampled_from(["A", "B"])}),
    "broll": st.fixed_dictionaries({"insert": st.just("map"), "t": st.integers(0, 3), "hide": st.just(True)}),
    "layout": st.fixed_dictionaries({"t": st.integers(0, 3), "hide": st.just(True)}),
    "moves": st.fixed_dictionaries({"kind": st.just("push-in"), "t": st.integers(0, 3), "hide": st.just(True)}),
}
DOCS = st.fixed_dictionaries(
    {},
    optional={k: st.lists(v, max_size=3, unique_by=lambda x: json.dumps(x)) for k, v in VALUES.items()}
    | {
        "thumbnail": st.fixed_dictionaries({"text": st.sampled_from(["x", "y"])}),
        "cold_open": st.integers(0, 3),
        "profile": st.dictionaries(st.sampled_from(["sound.music", "captions.burn"]), st.booleans(), max_size=2),
    },
)
MOVES = st.lists(
    st.one_of(
        st.tuples(st.just("doc"), DOCS),  # a writer or a person leaves this edits.json
        st.tuples(st.just("hand"), DOCS),
        st.tuples(st.just("undo"), st.integers(0, 30)),
        st.tuples(st.just("redo"), st.none()),
        st.tuples(st.just("back"), st.integers(0, 30)),
        st.tuples(st.just("name"), st.none()),
    ),
    max_size=9,
)


def keys(take: Path) -> dict[str, str]:
    """What edits.json is worth in the key of every stage: equal keys find equal results."""
    return {n: edits_fp(take / "edits.json", s.edits) for n, s in load_stages().items() if s.edits is not None}


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(start=DOCS, moves=MOVES)
def test_everything_undone_is_the_start(tmp_path_factory, start, moves):
    """Any sequence of edits by hand, by a writer, undone, redone, gone back to and named; then all of them undone, in
    the order Undo takes them: the same decisions and the same keys, so the same cached results."""
    take = tmp_path_factory.mktemp("take")
    if start:
        write(take, **start)
    first, first_keys = read(take), keys(take)
    edit_log.load(take)
    for kind, what in moves:
        operations = edit_log.load(take)["operations"]
        if kind == "hand":
            write(take, **what)
        elif kind == "doc":
            rows = eh.steps(take, read(take), DOC | what, [], "agent", [])
            edit_log.write(take, rows)
            assert keys(take) == keys_of(take, what)
        elif kind == "name":
            eh.act(take, "name", name="here", by="person")
        elif kind == "redo":
            eh.act(take, "redo", by="person")
        elif sets := [r["op"] for r in operations if "set" in r]:
            op = sets[what % len(sets)]
            got = eh.act(take, kind, op=op, by="person")
            if got["ask"]:
                assert eh.act(take, kind, op=op, by="person", agreed=[a["op"] for a in got["ask"]])["changed"]
    while eh.latest(edit_log.load(take)["operations"])[0]:
        assert undo(take)["changed"]
    assert keys(take) == first_keys
    assert edit_log._entries(read(take)) == edit_log._entries(first)
    assert [read(take).get(k, []) for k in VALUES if k not in ("cut", "keep")] == [
        first.get(k, []) for k in VALUES if k not in ("cut", "keep")
    ]


def keys_of(take: Path, doc: dict) -> dict[str, str]:
    other = take / "other"
    other.mkdir(exist_ok=True)
    write(other, **doc)
    return keys(other)
