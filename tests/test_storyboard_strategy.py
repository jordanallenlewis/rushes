"""Deciding what the video is before its parts: every level on one recording, and answers that are ordinary edits (#849)."""

import copy
import json
import os
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import edit_log
from rushes.contract import RushesError
from rushes.storyboard import approve, board, edits, strategy

from .storyboard_look import profile, silent, spoken

DATA = json.loads((Path(__file__).parent / "data/storyboard-edits.json").read_text(encoding="utf-8"))
WALK = [
    "Good morning from the harbour , the weather is fine today .",
    "This is the old slipway , and nobody has used it since the war .",
    "The hull was eleven years under water and it is still made of oak .",
    "My brother painted the deck in two colours last summer .",
    "The oldest crane in the country stands right behind the slipway .",
    "We had soup and bread on the quay with the whole crew .",
    "What did we find below the deck ?",
    "A brass lamp lay there with the name of the captain on it .",
    "The harbour gave us forty days to move the boat away .",
    "A gull sat on the mast all morning and watched the ropes .",
    "Fog came over the quay before lunch and everybody went inside .",
    "The kettle whistled in the shed until somebody took it off .",
    "Salt water ate the paint along the whole keel .",
    "Children from the village school drew pictures of the mast .",
    "The paint shop lent us its ladder for the afternoon .",
    "Tomorrow the boat goes back into the water .",
]


class Person:
    """Somebody in front of one storyboard: answers, changes by hand, undoes."""

    def __init__(self, doc, words, prof=None):
        self.doc, self.words, self.prof, self.ops = doc, words, prof, []

    @property
    def history(self):
        return {"start": {}, "operations": self.ops}

    @property
    def entries(self):
        return edit_log.add_up(**self.history)["entries"]

    def rows(self):
        return {r["id"]: r for r in strategy.decisions(self.doc, self.words, self.history, self.prof)}

    def ask(self, level):
        return strategy.view(self.doc, self.words, self.history, self.prof)["ask"][level]

    def write(self, changes, say="x"):
        op = {"schema": edit_log.SCHEMA, "op": f"op{len(self.ops)}", "by": "person", "at": "2026-01-01T10:00:00Z", "say": say,
              "set": changes}  # fmt: skip
        edits.check(self.doc, self.words, op)
        self.ops = [*self.ops, op]
        edits.check_result(self.doc, self.words, self.entries)
        return op["op"]

    def hand(self, entry, to, say="x"):
        return self.write([{"entry": entry, "to": to}], say)

    def option(self, what, key):
        return next(o for o in self.rows()[what]["options"] if o["id"].startswith(key))

    def answer(self, what, key):
        return self.write(self.option(what, key)["set"])

    def undo(self, op):
        self.ops = [*self.ops, {"schema": edit_log.SCHEMA, "op": f"op{len(self.ops)}", "by": "person",
                                "at": "2026-01-01T10:00:00Z", "undo": op}]  # fmt: skip

    def parts(self):
        return approve.parts_of(self.doc, self.entries, self.words)

    def shown(self):
        return [r["id"] for r in edits.resolve(self.doc, self.words, self.entries)["parts"] if r["keep"]]


def sketch(look, **values):
    """The rules sketch: no model anywhere."""
    from rushes.storyboard import propose

    board.number_shots(look)
    prof = profile(**values)
    units = board.units_of(look, prof)
    plan = propose.rules_plan(look, units, prof)
    doc = board.lay_out(look, units, plan, prof)
    return Person(doc, edits.words_of(doc, {r["name"]: r["words"] for r in look["files"]}), prof)


TALE = sketch(spoken(WALK))


def proposed():
    """A storyboard a model wrote, with other titles and openings."""
    doc = copy.deepcopy(DATA["board"])
    doc["beats"] = [{**b, "units": [k + 1]} for k, b in enumerate(doc["beats"])]
    doc |= {"alternative_titles": ["One dry night", "What the water hid"], "opening": 1, "questions": [], "openings": [
        {"first": 1, "heard": "x", "how": "as it is", "why": "A number nobody expects."},
        {"first": 3, "heard": "y", "how": "move", "why": "The night everything changed."}]}  # fmt: skip
    return Person(doc, DATA["words"])


A, B, C, D = (b["id"] for b in DATA["board"]["beats"])


def test_who_is_asked_what():
    p = sketch(spoken(WALK))
    asked = p.ask("hands-on")
    assert asked[0] == "point" and {"opening", "out", "length", "look"} <= set(asked) and p.ask("hands-off") == []
    assert p.ask("guided") == ["point"]  # nobody but the maker knows it
    known = proposed()
    assert known.ask("guided") == [] and known.ask("hands-on")[:3] == ["point", "title", "opening"]
    known.doc["questions"] = [{"beat": 0, "ask": f"Who is {n}?"} for n in ("she", "he")] + [
        {"beat": 2, "ask": "Do you have this shot?"}
    ]
    known.doc["point"] = ""
    assert len(known.ask("guided")) == 2 and known.ask("guided")[0] == "point"  # and never the missing shot
    known.answer("point", "all")
    assert len(known.ask("guided")) == 1
    known.answer(known.ask("guided")[0], "leave")
    assert known.ask("guided") == [] and len([k for k in known.ask("hands-on") if k.startswith("ask-")]) == 1


@pytest.mark.parametrize("make", [lambda: sketch(spoken(WALK)), lambda: sketch(spoken()), lambda: sketch(silent()), proposed])
def test_every_question_has_real_options_and_says_what_depends_on_it(make):
    p = make()
    for r in p.rows().values():
        assert 2 <= len(r["options"]) <= 3 and r["ask"].endswith("?") and r["depends"], r["id"]
        assert sum(o["recommended"] for o in r["options"]) == 1 and len({o["label"] for o in r["options"]}) == len(r["options"])
        assert all(o["why"] and "beat" not in o["label"] + o["why"] for o in r["options"])
        for o in r["options"]:
            assert o["show"] is None or o["show"]["t1"] > o["show"]["t0"]


@pytest.mark.parametrize("make", [lambda: sketch(spoken(WALK)), lambda: sketch(silent()), proposed])
def test_handing_back_changes_nothing_by_itself(make):
    p = make()
    was = [(x["id"], x["rev"]) for x in p.parts()]
    got = strategy.view(p.doc, p.words, p.history, p.prof)
    p.write(got["rest"])
    assert [(x["id"], x["rev"]) for x in p.parts()] == was and "brief" not in p.entries
    assert p.ask("hands-on") == [] and {r["state"] for r in p.rows().values()} <= {"handed", "known"}
    assert all(r["by"] == "rushes" for r in p.rows().values())


def test_hands_off_writes_down_what_was_decided_and_why():
    for p in (sketch(spoken(WALK)), sketch(silent()), proposed()):
        rows = strategy.record(p.doc, p.words, {})
        assert len(rows) >= 2 and all(r["choice"] and r["why"] and r["by"] == "rushes" for r in rows), rows
        assert rows[0]["choice"] in strategy.told(p.doc)[0] and "DECIDED FOR YOU" in board.show(p.doc)


def test_the_approval_keeps_who_decided_what():
    p = proposed()
    p.hand("title", "My own title")
    p.answer("opening", f"part:{C}")
    rows = {r["id"]: r for r in strategy.record(p.doc, p.words, p.entries)}
    assert (rows["title"]["choice"], rows["title"]["by"]) == ("My own title", "person")
    assert (rows["opening"]["choice"], rows["opening"]["by"]) == ("The water goes down", "person")
    assert rows["look"]["by"] == "rushes" and rows["look"]["why"]


def test_each_level_on_one_recording_and_back_again_loses_nothing():
    p = sketch(spoken(WALK))
    hull = next(b["id"] for b in p.doc["beats"] if "The hull was" in b["heard"]["text"])
    p.answer("point", f"part:{hull}")
    assert p.rows()["opening"]["options"][-1]["recommended"] or p.option("opening", f"part:{hull}")["recommended"]
    p.answer("opening", f"part:{hull}")
    assert p.shown()[0] == hull
    answered = p.entries
    left = p.ask("hands-on")
    assert p.ask("hands-off") == [] and p.ask("guided") == []  # the level changes who is asked, and no decision
    assert p.entries == answered and p.ask("hands-on") == left and "opening" not in left
    p.write(strategy.view(p.doc, p.words, p.history, p.prof)["rest"])
    assert p.shown()[0] == hull and p.rows()["opening"]["state"] == "decided" and p.rows()["length"]["state"] == "handed"
    p.answer("length", "short")  # "Let me decide this", after it was handed over
    assert p.rows()["length"]["state"] == "decided" and p.shown()[0] == hull and len(p.shown()) < len(p.doc["beats"])


def test_the_title_changes_only_what_shows_it():
    p = proposed()
    was = [x["rev"] for x in p.parts()]
    pick = p.option("title", "title:" + strategy.rev_of("One dry night"))
    assert pick["touches"] == []
    whole = approve.whole(p.doc, p.entries)
    p.write(pick["set"])
    assert [x["rev"] for x in p.parts()] == was and approve.whole(p.doc, p.entries)["title"] == "One dry night"
    now = approve.whole(p.doc, p.entries)
    assert {k for k, v in now.items() if v != whole[k]} == {"title", "asked"}
    assert {k for k, v in now["asked"].items() if v != whole["asked"][k]} == {"title"}
    p = proposed()
    p.doc["beats"][0]["cards"] = [{"kind": "title-card", "text": "x"}]
    assert [t["id"] for t in p.option("title", "title:" + strategy.rev_of("One dry night"))["touches"]] == [A]


def test_an_answer_says_what_it_touches_and_touches_nothing_else():
    p = sketch(spoken(WALK))
    for what in p.ask("hands-on"):
        for o in p.rows()[what]["options"]:
            q = Person(p.doc, p.words, p.prof)
            was = {r["id"]: r for r in edits.resolve(q.doc, q.words, {})["parts"]}
            q.write(o["set"])
            new = {r["id"]: r for r in edits.resolve(q.doc, q.words, q.entries)["parts"]}
            same = ("keep", "t0", "t1", "rank", "camera")
            assert {k for k in was if [was[k].get(f) for f in same] != [new[k].get(f) for f in same]} == {
                t["id"] for t in o["touches"]
            }


def test_another_answer_takes_back_the_first():
    p = proposed()
    p.hand(f"beats/{B}/end", {"t1": 9.5})
    p.answer("opening", f"part:{C}")
    assert p.shown() == [C, A, B, D]
    p.answer("title", "title:" + strategy.rev_of("What the water hid"))
    second = p.answer("opening", f"part:{A}")
    assert p.shown() == [A, B, C, D] and p.entries["title"] == "What the water hid" and p.entries[f"beats/{B}/end"] == {"t1": 9.5}
    p.undo(second)
    assert p.shown() == [C, A, B, D] and p.rows()["opening"]["chosen"] == "The water goes down"
    p.answer("opening", f"part:{A}")
    assert [o["id"] for o in p.rows()["opening"]["options"]] == [f"part:{A}", f"part:{C}"]  # the same, however often it changed
    p.answer("opening", f"part:{C}")
    back = strategy.handed(p.rows()["opening"])
    p.write(back)
    assert p.shown() == [A, B, C, D] and p.rows()["opening"]["state"] == "handed"


@settings(max_examples=40, deadline=None)
@given(st.lists(st.tuples(st.integers(0, 7), st.integers(0, 3)), max_size=8), st.booleans())
def test_any_answers_can_all_be_taken_back(picks, hand):
    p = Person(TALE.doc, TALE.words, TALE.prof)
    end = f"beats/{p.doc['beats'][2]['id']}/end"
    if hand:
        p.hand(end, {"t1": edits.r3(p.doc["beats"][2]["at"]["t1"] - 1)})
    was = edits.resolve(p.doc, p.words, p.entries)
    for i, k in picks:
        rows = list(p.rows().values())
        row = rows[i % len(rows)]
        rest = strategy.rest(p.doc, p.words, p.history, p.prof)
        p.write(rest if k == 3 and rest else row["options"][k % len(row["options"])]["set"])
    for what in p.rows():  # and then every question handed back: only what a person did by hand is left
        p.write(
            strategy.handed(
                {**(row := p.rows()[what]), "options": [{**o, "recommended": o is row["options"][0]} for o in row["options"]]}
            )
        )
    assert edits.resolve(p.doc, p.words, p.entries) == was
    assert {k for k in p.entries if not k.startswith("strategy/")} == ({end} if hand else set())


def test_changes_by_hand_stay():
    p = sketch(spoken(WALK))
    gone = p.option("length", "short")
    k = gone["touches"][0]["id"]
    p.write(gone["set"])
    p.hand(f"beats/{k}/keep", {"keep": True}, "Brought it back")
    again = p.option("length", "short")
    assert k not in {t["id"] for t in again["touches"]}
    p.answer("length", "as-is")
    assert set(p.shown()) == {b["id"] for b in p.doc["beats"]}
    p.answer("length", "short")
    assert k in p.shown()  # what a person changed there is not taken out again
    q = proposed()
    q.hand(f"order/{C}", {"rank": 30.0})
    pick = q.option("opening", f"part:{C}")
    assert pick["keeps"] == ["the place of “The water goes down”"] and not pick["touches"]


def test_a_change_that_does_not_fit_a_new_storyboard_is_named():
    p = proposed()
    p.hand(f"beats/{B}/end", {"t1": 9.5}, "Shortened “Tied to the wall”")
    p.answer("opening", f"part:{C}")
    p.doc = {**p.doc, "beats": [b for b in p.doc["beats"] if b["id"] != B]}
    got = strategy.view(p.doc, p.words, p.history)
    assert got["unfit"] == ["Shortened “Tied to the wall”"] and p.shown()[0] == C


def test_what_somebody_said_or_a_profile_asks_is_not_asked():
    p = sketch(spoken(WALK))
    p.hand("brief", "The boat of my father.")
    assert "point" not in p.ask("hands-on") and p.rows()["point"]["chosen"] == "The boat of my father." and p.ask("guided") == []
    p = proposed()
    p.hand("title", "My own title")
    assert "title" not in p.ask("hands-on") and p.rows()["title"]["chosen"] == "My own title"
    look = silent()
    total = sketch(look).doc["seconds"]
    if total >= strategy.SHORT_S:
        q = sketch(look, **{"cut.target_s": total})
        q.prof.source["cut.target_s"] = "mine.toml"
        assert "length" not in q.ask("hands-on")


def test_an_answer_in_own_words():
    p = sketch(silent())
    row = p.rows()["point"]
    assert row["unknown"] and "film" in row["ask"] and row["free"] == "brief"
    p.write([{"entry": "brief", "to": "We moved the boat."}, {"entry": "strategy/point", "to": {"choice": "own", "by": "person",
             "words": "We moved the boat."}}])  # fmt: skip
    assert p.rows()["point"]["chosen"] == "We moved the boat." and p.rows()["point"]["state"] == "decided"
    p.write(strategy.handed(p.rows()["point"]))
    assert "brief" not in p.entries  # what Rushes picks is never the maker's word


def test_the_camera_is_a_decision_the_full_edit_follows():
    p = proposed()
    assert next(x for x in p.parts() if x["id"] == D)["camera"]
    p.answer("look", "still")
    assert {(x["camera"] or {}).get("kind") for x in p.parts() if x["seen"]["kind"] == "speaker"} == {"still"}
    p = sketch(spoken(WALK))
    p.answer("look", "closer")
    assert [(x["camera"] or {}).get("kind") for x in p.parts()].count("push-in") == 1
    assert "look" not in {r["id"] for r in strategy.decisions(p.doc, p.words, p.history, profile(**{"moves.style": "off"}))}


def test_refused():
    p = proposed()
    for entry, to in (("strategy/x", {"choice": "", "by": "person"}), ("strategy/x", {"choice": "a", "by": "model"}),
                      (f"beats/{A}/camera", {"camera": "spin"})):  # fmt: skip
        with pytest.raises(RushesError):
            edit_log.add_up({}, [{"schema": edit_log.SCHEMA, "op": "a", "by": "person", "at": "2026-01-01T10:00:00Z",
                                  "set": [{"entry": entry, "to": to}]}])  # fmt: skip
    with pytest.raises(RushesError):
        p.hand("brief", "x" * 3000)


# ---------------------------------------------------------------- the same answers for the browser tests of the page
TALK = Path(__file__).parent / "data/storyboard-strategy.json"


def talk() -> dict:
    """A storyboard and, after each answer of one conversation, what the server says to it: what the stand-in server of
    ui/tests/e2e/strategy.spec.ts answers."""
    p = proposed()
    who = "Who tied the boat to the wall?"
    p.doc |= {"questions": [{"beat": 0, "ask": who}], "made": {"by": "model"}}
    cases = []

    def keep(name):
        cases.append({"name": name, "entries": p.entries, "strategy": strategy.view(p.doc, p.words, p.history)})

    keep("nothing decided")
    ask = f"strategy/ask-{strategy.rev_of(who)}"
    own = [
        {"entry": "brief", "to": f"{who} My grandfather."},
        {"entry": ask, "to": {"choice": "own", "by": "person", "words": "My grandfather.", "entries": ["brief"]}},
    ]
    keep_ops = p.ops
    p.write(own)
    keep("answered in own words")
    p.ops = keep_ops
    p.write(strategy.handed(p.rows()["point"]))
    keep("point handed back")
    p.write(strategy.handed(p.rows()[ask.removeprefix("strategy/")]))
    keep("question handed back")
    p.answer("title", "title:" + strategy.rev_of("One dry night"))
    keep("title")
    p.answer("opening", f"part:{C}")
    keep("opening")
    p.write(strategy.view(p.doc, p.words, p.history)["rest"])
    keep("the rest")
    before = p.ops
    p.answer("sound", "none" if any(o["id"] == "none" for o in p.rows()["sound"]["options"]) else "mood:")
    keep("the sound")
    p.ops = before
    p.answer("opening", f"part:{A}")
    keep("the first opening again")
    return {"board": p.doc, "cases": cases}


def test_what_the_browser_tests_answer_is_what_the_server_says():
    got = json.dumps(talk(), indent=1, ensure_ascii=False) + "\n"
    if os.environ.get("RUSHES_UPDATE_GOLDEN") == "1":
        TALK.write_text(got, encoding="utf-8")
    assert TALK.read_text(encoding="utf-8") == got, "run this test once with RUSHES_UPDATE_GOLDEN=1 and look at the difference"
