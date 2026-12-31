"""The first proposal: rules, then a model whose every word is checked."""

import json
import re

import pytest

from rushes.llm import TierAnswer
from rushes.pipeline import Ctx
from rushes.storyboard import board, propose, review
from rushes.storyboard.propose import Story, insert_wishes, mend, rules_plan, sentence_case, unsupported
from tests.storyboard_look import TEXT, profile, row, shot, silent, spoken


def answers(monkeypatch, *replies):
    """``ask_tiers`` answers with ``replies`` in turn (a dict, or a callable of the request); -> the requests."""
    asked, left = [], list(replies)

    def ask(cfg, system, user, schema, check=None, *, label="", **kw):
        asked.append({"cfg": cfg, "system": system, "user": user, "schema": schema, "label": label})
        reply = left.pop(0) if left else None
        data = reply(asked[-1]) if callable(reply) else reply
        why = "" if data is not None else "no model answers"
        return TierAnswer(data, "local" if data is not None else None, why, model="m", provider="p")

    monkeypatch.setattr(propose, "ask_tiers", ask)
    return asked


def by_kind(monkeypatch, **replies):
    """The same by kind of question: ``promise``, ``opening``, ``story``, ``title``, ``order`` ...; no reply: no answer.
    Untold, the promise is line 2 and the opening is the first one offered."""
    plain = {
        "promise": {"finds": [{"part": 2, "what": "The boat was under water for eleven years."}], "best": 1},
        "opening": lambda r: {
            "openings": [],
            "best": r["schema"]["properties"]["best"]["enum"][0],
            "best_start": r["schema"]["properties"]["best"]["enum"][0],
        },
        "opening again": lambda r: {
            "difference": "d",
            "better": "1" if '1: "Hello' not in r["user"] and '1: "Sorry' not in r["user"] else "2",
        },
        "title": {"titles": ["Eleven years under water"], "best": 1},
    }

    def reply(req):
        said = (plain | replies).get(req["label"].removeprefix("storyboard "))
        return said(req) if callable(said) else said

    return answers(monkeypatch, *[reply] * 40)


def open_on(st, first):
    """An answer to the comparison of openings: the one that begins with the words of part ``first``."""

    def reply(req):
        words = st.by_n[first]["text"].split()[1:4]
        code = next(c for c, t in re.findall(r'^([A-H]) \(.*?\): "(.*)"$', req["user"], re.M) if " ".join(words) in t[:30])
        letters = req["schema"]["properties"]["best"]["enum"]
        return {
            "openings": [{"opening": c, "why": "Eleven years is a long time."} for c in letters],
            "best": code,
            "best_start": letters[0],
        }

    return reply


ABOUT = "The boat we raised in the harbour of Bergen, and how it floats again."


def story(tmp_path, look=None, about="", **values):
    look = look or spoken()
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "o", profile=profile(**values))
    if about:  # as ``--set style.notes=...`` does
        ctx.profile.values["style.notes"], ctx.profile.source["style.notes"] = about, "--set"
    board.number_shots(look)
    units = board.units_of(look, ctx.profile)
    return Story(ctx, look, units, lambda *a, **k: None), rules_plan(look, units, ctx.profile, about)


def understood(**more):
    return {"about": "a boat", "point": "The boat floats again.", "title": "Back in the harbour", "opening": 2, "ending": 8, "cut": [],
            "ideas": [{"first": 2, "title": "Eleven years"}]} | more  # fmt: skip


def last(st):
    return st.units[-1]["n"]


def test_no_model_keeps_the_rules_sketch(tmp_path, monkeypatch):
    answers(monkeypatch)
    st, plan = story(tmp_path)
    assert st.understand(plan) is plan and st.why_not
    doc = board.lay_out(st.look, st.units, plan, st.prof)
    assert doc["beats"] and not any(b["why"] for b in doc["beats"])
    assert board.RULES_NOTE.split(".")[0] in " ".join(board.show(doc).split())


def test_the_story_opens_where_the_model_says(tmp_path, monkeypatch):
    st, plan = story(tmp_path)
    by_kind(monkeypatch, story=understood(ending=last(st)), opening=open_on(st, 2))
    new = st.understand(plan)
    assert new.point == "The boat floats again." and 1 in new.drop and new.by == "model"
    assert board.group(st.by_n, new)[0][0] == 2


def test_an_unknown_part_changes_nothing_and_is_reported(tmp_path, monkeypatch):
    st, plan = story(tmp_path)
    by_kind(monkeypatch, story=understood(ending=last(st), cut=[{"first": 5, "last": 3, "why": "?"}]))
    new = st.understand(plan)
    assert new.drop == plan.drop and any("no such parts" in r for r in st.refused)


def test_most_of_the_video_cannot_be_cut(tmp_path, monkeypatch):
    st, plan = story(tmp_path)
    by_kind(monkeypatch, story=understood(ending=last(st), cut=[{"first": 2, "last": last(st), "why": "dull"}]))
    assert st.understand(plan).drop == plan.drop and any("too little" in r for r in st.refused)


def test_a_text_with_an_invented_fact_is_refused(tmp_path, monkeypatch):
    source = " ".join(TEXT)
    assert unsupported("Raised after 11 years", source) is None
    assert unsupported("Raised after 12 years", source)
    assert unsupported("The harbour of Bergen", source)
    st, plan = story(tmp_path)
    by_kind(monkeypatch, story=understood(point="It sank near Bergen.", ending=last(st)))
    assert "Bergen" not in st.understand(plan).point and any("Bergen" in r for r in st.refused)


def test_a_title_in_capitals_is_no_name():
    assert sentence_case("Eleven Years Under Water", " ".join(TEXT)) == "Eleven years under water"
    assert sentence_case("The boat from Bergen", " ".join(TEXT)) == "The boat from Bergen"


def test_an_exception_stays_with_its_sentence(tmp_path):
    st, plan = story(
        tmp_path, spoken(["All of the old hull is made from solid oak , except for the keel , which is not original at all ."])
    )
    assert len(st.units) >= 2
    plan.drop = {st.units[-1]["n"]: "a detail"}
    assert mend(plan, st.units) and not plan.drop


def test_at_most_three_shots_are_asked_for(tmp_path):
    st, plan = story(tmp_path, spoken(TEXT * 2), **{"retakes.enabled": False})
    groups = board.group(st.by_n, st.settle(plan))
    got = [st.set_picture(plan, g, "missing", "", "an old photo of the boat", {}, st.source()) for g in groups]
    assert got == [True] * propose.NEEDS_MOST + [False] * (len(groups) - propose.NEEDS_MOST)


def test_another_picture_comes_in_on_its_word(tmp_path):
    look = spoken(extra=[row("harbour.mp4", "footage", shots=[shot(0, 5, None)], duration=5.0)])
    st, plan = story(tmp_path, look)
    st.settle(plan)
    part = next(g for g in board.group(st.by_n, plan) if any("harbour" in st.by_n[n]["text"] for n in g))
    code = next(iter(st.options()))
    assert st.set_picture(plan, part, code, "put it back", "", st.options(), st.source())
    seen = plan.notes[part[0]]["seen"]
    assert seen["file"] == "harbour.mp4" and seen["start"]["word"] == "put" and seen["hold"] <= 5.0
    assert not st.set_picture(plan, part, "P99", "", "", st.options(), st.source())


def test_the_profiles_own_clip_wins(tmp_path):
    look = spoken(extra=[row("harbour.mp4", "footage", shots=[shot(0, 5, None)], duration=5.0)])
    inserts = {"harbour": {"file": "harbour*", "phrases": ["the harbour"], "max_s": 2.0}}
    st, plan = story(tmp_path, look, **{"broll.inserts": inserts})
    wishes = insert_wishes(look, st.units, st.prof)
    assert [w["file"] for rows in wishes.values() for w in rows] == ["harbour.mp4"]
    plan = st.apply_house(st.settle(plan))
    assert any("your taste" in (n.get("seen") or {}).get("why", "") for n in plan.notes.values())


def test_the_notes_of_a_taste_stay_beside_a_brief(tmp_path, monkeypatch):
    st, _ = story(tmp_path)
    st.prof.values["style.notes"] = "End on the face."
    st.prof.source["style.notes"] = str(tmp_path / "mine.toml")
    st.maker_words = "A talk about sea level."
    assert "End on the face" in st.brief() and "A talk about sea level." in st.brief()
    st.prof.source["style.notes"] = "--set"  # words for this run say what is in it: they are not repeated as the taste
    st.maker_words = "End on the face."
    assert st.brief().count("End on the face") == 1


def test_pictures_need_consent(tmp_path, monkeypatch):
    from PIL import Image

    look = spoken()
    still = tmp_path / "stills" / "1.jpg"
    still.parent.mkdir()
    Image.new("RGB", (64, 36), "red").save(still)
    look["files"][0]["shots"][0]["still"] = str(still)
    st, _ = story(tmp_path, look)
    asked = answers(monkeypatch, {"pictures": [{"n": 1, "shows": "A man beside a boat", "text": ""}]})
    st.describe()
    assert not asked and "shows" not in look["files"][0]["shots"][0]
    st.prof.values["llm.frames"] = True
    st.describe()
    assert asked[0]["cfg"]["images"] and look["files"][0]["shots"][0]["shows"] == "A man beside a boat"
    assert json.loads(still.with_suffix(".shows.json").read_text())["shows"] == "A man beside a boat"


@pytest.fixture
def maker(tmp_path, monkeypatch):
    look = spoken()
    told = []
    m = propose.Maker(tmp_path, profile(), tmp_path / "run", lambda kind, **d: told.append((kind, d)), 1)

    def read(on_words=None):
        m.reader.rows = look["files"]
        on_words()
        m.reader.seconds["read"] = 1.0
        return {"files": look["files"], "seconds": {}}

    monkeypatch.setattr("rushes.storyboard.read.give_roles", lambda rows: None)
    monkeypatch.setattr(propose, "library", lambda ctx: [])
    m.reader.read = read
    return m, told


def test_the_storyboard_knows_the_style_its_edge_notes_are_of(maker, monkeypatch):
    from rushes.storyboard.read import edges_tag

    answers(monkeypatch)
    assert maker[0].make()["made"]["edges"] == edges_tag(maker[0].prof)


def test_an_order_from_the_model_opens_and_ends_where_the_sound_allows_it(tmp_path):
    look = spoken()
    last = len(look["files"][0]["words"]) - 1
    look["files"][0]["edges"] = {"starts": {"0": "runs_on"}, "ends": {str(last): "runs_on"}}
    st, _ = story(tmp_path, look)
    row = [u["n"] for u in st.units if not u["flag"]]
    plan = st.settle(board.Plan(order=list(row)))
    assert plan.drop == {row[0]: board.NO_START, row[-1]: board.NO_END}
    # nor does it cut everything after a place that is no ending
    st.by_n[row[-3]]["no_end"] = True
    plan = board.Plan(order=list(row))
    st._close(plan, row[-3], 100.0, 1.0)
    assert plan.drop == {}
    del st.by_n[row[-3]]["no_end"]
    st._close(plan, row[-3], 100.0, 1.0)
    assert plan.drop.keys() == set(row[-2:])


def test_the_sketch_comes_first_and_is_on_disk(maker, monkeypatch):
    m, told = maker
    answers(monkeypatch)
    doc = m.make()
    assert [k for k, _ in told] == ["sketch", "sketch", "done"]
    assert json.loads((m.dir / "proposal.json").read_text())["beats"] == doc["beats"] and doc["made"]["by"] == "rules"
    assert not (m.run_dir / "work" / "sentences.json").exists()  # the light words never pass for the run's own


def test_the_disclosure_check_reads_this_take(maker, monkeypatch):
    m, _ = maker
    (m.run_dir / "work").mkdir(parents=True)
    (m.run_dir / "work" / "scan.json").write_text("{}")
    answers(monkeypatch)
    m.make()
    assert "eleven years" in (m.dir / "work" / "sentences.json").read_text() and m.ctx.w("scan.json").is_file()


def test_a_name_is_written_as_the_sign_in_the_picture_has_it(tmp_path, monkeypatch):
    look = spoken(["Now we are standing at Molly's , where it all began .", "It smells like it always did ."])
    look["files"][0]["shots"][0]["text"] = "MALLYS"
    st, plan = story(tmp_path, look)
    by_kind(monkeypatch, story=understood(point="It all began here.", ending=last(st)))
    new = st.understand(plan)
    assert new.spelling == {"Molly's": "Mallys"}
    assert "at Mallys, where" in board.lay_out(look, st.units, new, st.prof)["beats"][0]["heard"]["text"]


def test_what_nobody_filmed_is_asked_for_by_name(tmp_path, monkeypatch):
    st, plan = story(tmp_path)
    st.settle(plan)
    wish = {"thing": "the boat", "beat": 1, "from_word": "boat", "film": "an old photo of the boat under water"}
    answers(monkeypatch, {"wishes": [wish, wish | {"beat": 2, "film": "a photo of the wreck in Bergen"}]})
    new = st.wishes(plan)
    got = [n["seen"] for n in new.notes.values() if n.get("seen")]
    assert [s["say"] for s in got] == ["an old photo of the boat under water"] and got[0]["start"]["word"] == "boat"
    assert any("Bergen" in r for r in st.refused)


def test_telling_the_line_again_is_no_reason():
    assert propose.retells("He says the boat was under water.") and propose.retells("The speaker names the year.")
    assert propose.retells("Eleven years, and it still floats.") is None


def test_without_speech_the_order_is_the_story(tmp_path, monkeypatch):
    st, plan = story(tmp_path, silent(), about=ABOUT)
    good = [u["n"] for u in st.units if not u["flag"]]
    answers(monkeypatch, understood(point="It floats.", opening=good[-1], ending=good[0],
                                    ideas=[{"first": n, "title": "The boat"} for n in reversed(good)]))  # fmt: skip
    new = st.understand(plan)
    assert [g[0] for g in board.group(st.by_n, new)] == good[::-1]


def test_one_shot_in_many_pieces_is_not_a_story(tmp_path, monkeypatch):
    look = silent()
    look["files"].append(row("long.mp4", "footage", shots=[shot(0, 60, None)]))
    st, plan = story(tmp_path, look, about=ABOUT)
    long = [u["n"] for u in st.units if u["file"] == "long.mp4"]
    answers(monkeypatch, understood(point="It floats.", opening=long[0], ending=long[-1],
                                    ideas=[{"first": n, "title": "The boat"} for n in long]))  # fmt: skip
    new = st.understand(plan)
    assert len(long) == 4 and sum(n not in new.drop for n in long) == 2


def test_a_reason_names_no_part_by_number():
    assert propose.no_numbers("same smoke as part 6") == "same smoke as another part"


def test_a_reason_is_said_plainly():
    assert propose.plainly("Shows that the crew never gave the boat up.") == "The crew never gave the boat up."
    assert propose.plainly("Shows the boat.") == "Shows the boat."


def test_counting_is_not_claiming():
    source = " ".join(TEXT)
    assert unsupported("The three of them", source) is None and unsupported("Raised after three years", source)


# ------------------------------------------------------------------------------------------------- without a word spoken
def described():
    look = silent()
    look["files"][0]["name"] = "rocket_test.mp4"
    look["files"][0]["shots"][0] |= {"shows": "A bright orange stream falls from a dark pipe", "name": "Orange stream",
                                     "text": "BAY 3", "guess": "molten metal poured in a foundry"}  # fmt: skip
    look["files"][1]["shots"][0] |= {"shows": "Two men looking down", "name": "Two men", "text": "", "guess": "workers"}
    return look


def ordered(*ids):
    return {"guess": "I think this is about a rocket test", "ideas": [{"first": n} for n in ids]}


def test_a_profile_never_says_what_a_take_is_about(tmp_path, monkeypatch):
    style = {"description": "Welding: vertical, fast cuts", "style.notes": "Loud music, a crane in every film"}
    st, plan = story(tmp_path, described(), **style)
    assert plan.waiting and not st.maker_words and "crane" not in st.source() and "says nothing about what" in st.brief()
    by_kind(monkeypatch, order=ordered(4, 1))
    doc = board.lay_out(st.look, st.units, st.understand(plan), st.prof)
    assert "welding" not in board.show(doc).lower() and "crane" not in board.show(doc)


def test_silent_footage_waits_for_one_answer(tmp_path, monkeypatch):
    st, plan = story(tmp_path, described())
    asked = by_kind(
        monkeypatch,
        order=ordered(4, 1),
        views={
            "views": [
                {"view": 1, "why": "Two people, before anything moves."},
                {"view": 2, "why": "Molten metal runs into the foundry."},
            ]
        },
    )
    new = st.pictures(st.wishes(st.understand(st.settle(plan))))
    doc = board.lay_out(st.look, st.units, new, st.prof)
    assert len(asked) == 2 and doc["waiting"] and [b["title"] for b in doc["beats"]] == ["Two men", "Orange stream"]
    assert [q["ask"] for q in doc["questions"]] == [
        "What did you film here, and what is it for? My guess, only from the pictures: a rocket test."
    ]
    page = " ".join(board.show(doc).split())
    assert "waits for your answer" in page and "What did you film here" in page
    assert "molten" not in page.lower() and any("only a guess" in r for r in st.refused)
    assert [b["why"] for b in doc["beats"]] == ["Two people, before anything moves.", ""] and '"BAY 3" can be read' in page
    assert doc["beats"][1]["seen"]["shows"].startswith("A bright orange stream") and not doc["title"] and not doc["point"]


def test_silent_footage_waits_without_a_model_too(tmp_path, monkeypatch):
    st, plan = story(tmp_path, silent())
    answers(monkeypatch)
    doc = board.lay_out(st.look, st.units, st.understand(plan), st.prof)
    assert doc["waiting"] and "guess" not in doc["questions"][0]["ask"] and doc["questions"][0]["ask"].count("?") == 1
    assert all("picture" in b["seen"]["shows"] for b in doc["beats"])


def test_the_makers_answer_carries_the_story(tmp_path, monkeypatch):
    st, plan = story(tmp_path, described(), about=ABOUT)
    good = [u["n"] for u in st.units if not u["flag"]]
    asked = by_kind(monkeypatch, story=understood(point="The boat from Bergen floats again.", title="The boat of Bergen", opening=good[0],
                                                  ending=good[-1], ideas=[{"first": n, "title": "The boat"} for n in good]))  # fmt: skip
    new = st.understand(plan)
    doc = board.lay_out(st.look, st.units, new, st.prof)
    assert not doc["waiting"] and doc["title"] == "The boat of Bergen" and "Bergen" in doc["point"] and ABOUT in asked[0]["user"]
    assert unsupported("The harbour of Oslo", st.source()) and not unsupported("The harbour of Bergen", st.source())
    assert st.unconfirmed("Metal in the foundry") and not st.unconfirmed("The boat floats")


def test_the_makers_steps_give_the_order(tmp_path, monkeypatch):
    st, plan = story(tmp_path, described(), about=ABOUT)
    good = [u["n"] for u in st.units if not u["flag"]]
    ideas = [{"first": n, "step": 2 - k, "title": "The boat"} for k, n in enumerate(good[:2])]
    steps = ["The boat we raised", "It floats in Bergen"]
    by_kind(monkeypatch, story=understood(point="It floats.", steps=steps, ending=good[0], ideas=ideas))
    new = st.understand(plan)
    row = [g[0] for g in board.group(st.by_n, new)]
    assert row == [good[1], good[0]] and [new.notes[n]["step"] for n in row] == steps
    assert "belongs to: The boat we raised" in st.beat_line(1, [row[0]], new)


def test_a_shot_that_slipped_into_another_step_stays_with_its_recording(tmp_path):
    look = described()
    look["files"][0]["shots"] = [shot(k * 3.0, k * 3.0 + 3, None) for k in range(5)]
    st, _ = story(tmp_path, look, about=ABOUT)
    a = [u["n"] for u in st.units if u["file"] == "rocket_test.mp4"]
    b = next(u["n"] for u in st.units if u["file"] == "b.mp4")
    ideas = [{"first": n, "step": 1} for n in a[:-1]] + [{"first": b, "step": 2}, {"first": a[-1], "step": 6}]
    st._one_step_a_file(ideas, 2)
    assert [i["step"] for i in ideas] == [1] * (len(a) - 1) + [2, 1]


def test_the_brief_in_the_edit_log_is_the_makers_answer(tmp_path):
    from rushes import edit_log

    op = {"schema": edit_log.SCHEMA, "op": "a" * 32, "by": "person", "at": "2026-01-01T10:00:00Z", "say": "Said what it is",
          "set": [{"entry": "brief", "to": "The boat of Bergen"}]}  # fmt: skip
    assert propose.maker_words(profile(), tmp_path) == "" and not (tmp_path / edit_log.LOG).exists()
    edit_log.append(tmp_path, op)
    assert propose.maker_words(profile(), tmp_path) == "The boat of Bergen"


def test_stills_of_silent_footage_keep_the_guess_apart(tmp_path, monkeypatch):
    from PIL import Image

    look = silent()
    still = tmp_path / "stills" / "1.jpg"
    still.parent.mkdir()
    Image.new("RGB", (64, 36), "red").save(still)
    look["files"][0]["shots"][0]["still"] = str(still)
    st, _ = story(tmp_path, look, **{"llm.frames": True})
    row = {"n": 1, "shows": "A red wall", "name": "Red wall", "text": "", "guess": "a barn in Bergen", "other": "a ship"}
    answers(monkeypatch, {"pictures": [row]})
    st.describe()
    assert look["files"][0]["shots"][0]["guess"] == "a barn in Bergen" and "Bergen" not in st.source()
    assert still.with_suffix(".view.json").is_file() and not still.with_suffix(".shows.json").exists()


def test_a_misheard_word_is_written_right_and_told(tmp_path, monkeypatch):
    st, plan = story(tmp_path, spoken([TEXT[0], "We have worn the hull with an oven for two days .", TEXT[3]]))
    pairs = [("worn", "warmed"), ("two", "ten"), ("days", "weeks"), ("oak", "oaken"), ("not", "now")]
    rows = [{"heard": a, "write": b} for a, b in pairs]
    by_kind(monkeypatch, words={"misheard": rows}, story=understood(ending=last(st)))
    new = st.understand(plan)
    assert new.spelling == {"worn": "warmed", "oak": "oaken"}
    page = " ".join(board.show(board.lay_out(st.look, st.units, new, st.prof)).split())
    assert "We have warmed the hull" in page and 'Heard wrong and written right: "oak" as "oaken", "worn" as "warmed".' in page


CARDS = {
    "graphics.enabled": True, "graphics.callouts": {"eleven years": {"title": "11 years"}},
    "graphics.title_card": {"template": "t", "title": "The boat"}, "graphics.end_card": {"template": "t", "title": "Bye"},
}  # fmt: skip


@pytest.mark.parametrize(
    "notes, kinds",
    [
        ("", []),
        ("Calm. No title card and never an end card, no text on the screen.", []),
        ("Calm, with a title card.", ["title-card"]),
        ("Number cards please, and an end card.", ["callout", "end-card"]),
    ],
)
def test_no_card_unless_the_person_asks(tmp_path, monkeypatch, notes, kinds):
    st, plan = story(tmp_path, **CARDS, **{"style.notes": notes})
    row = {
        "beat": 1,
        "title": "The boat",
        "why": "",
        "picture": "filmed",
        "from_word": "",
        "words_on_screen": "",
        "move_in": False,
    }
    asked = by_kind(monkeypatch, story=understood(ending=last(st)), beats={"beats": [row]})
    new = st.apply_house(st.pictures(st.understand(plan)))
    doc = propose.house_style(board.lay_out(st.look, st.units, new, st.prof), st.prof, st.cards)
    assert sorted(c["kind"] for b in doc["beats"] for c in b["cards"]) == kinds
    assert ("words_on_screen" in json.dumps(asked[-1]["schema"])) == ("callout" in kinds)


@pytest.mark.parametrize(("style", "push"), [("off", False), ("subtle", True)])
def test_a_taste_without_camera_moves_gets_none_in_the_storyboard(tmp_path, monkeypatch, style, push):
    st, plan = story(tmp_path, **{"moves.style": style})
    row = {
        "beat": 1,
        "title": "The boat",
        "why": "",
        "picture": "filmed",
        "from_word": "",
        "words_on_screen": "",
        "move_in": True,
    }
    by_kind(monkeypatch, story=understood(ending=last(st)), beats={"beats": [row]})
    new = st.pictures(st.understand(plan))
    assert any(n.get("push") for n in new.notes.values()) == push


def test_an_answer_that_slipped_goes_to_its_own_beat(tmp_path):
    st, plan = story(tmp_path)
    groups = board.group(st.by_n, st.settle(plan))
    begins = [" ".join(st.by_n[g[0]]["text"].split()[:3]) for g in groups]
    rows = [{"beat": max(1, i), "starts": b, "title": b} for i, b in enumerate(begins)]
    got = st.on_their_beat(rows, groups, list(range(1, len(groups) + 1)))
    assert {r["beat"]: r["title"] for r in got} == dict(enumerate(begins, 1))
    assert st.on_their_beat([{"beat": 2, "title": "x"}], groups, [1, 2])[0]["beat"] == 2


def test_split_only_describes_requested_beats(tmp_path, monkeypatch):
    st, plan = story(tmp_path)
    groups = board.group(st.by_n, st.settle(plan))
    asked = []
    monkeypatch.setattr(st, "beat_line", lambda i, g, p: f"detail-{i}")
    monkeypatch.setattr(st, "ask", lambda task, user, *a, **kw: asked.append(user))
    st.no_room = False
    st._pictures(plan, groups, [(1, groups[0])], "model")
    assert "detail-1" in asked[0] and "detail-2" not in asked[0]


# ---------------------------------------------------------------------------------------- a loud moment nobody talks over
def with_loud(kept, rest=()):
    look = spoken()
    talk = look["files"][0]
    if kept[0] < 1.0:  # the action comes first: the words after it
        for w in talk["words"]:
            w["t0"], w["t1"] = w["t0"] + kept[1] + 0.5, w["t1"] + kept[1] + 0.5
    talk["duration"] = max(talk["words"][-1]["t1"], kept[1], *(r[1] for r in rest)) + 0.5
    talk["shots"] = [shot(0.0, talk["duration"], 0.0)]
    talk["loud"] = [{"kept": list(kept), "rest": list(rest)}]
    return look


def test_a_model_cannot_drop_the_loud_moment(tmp_path, monkeypatch):
    end = spoken()["files"][0]["words"][-1]["t1"]
    st, plan = story(tmp_path, with_loud((end + 0.6, end + 8.6), [(end + 8.6, end + 30.0, "the rest of the loud moment")]))
    loud, rest = (u["n"] for u in st.units if u.get("loud"))
    assert "much louder than the voice" in st.parts_text(st.units)
    by_kind(monkeypatch, story=understood(cut=[{"first": 1, "last": rest, "why": "nobody speaks"}], ending=2))
    new = st.understand(plan)
    kept = [n for g in board.group(st.by_n, new) for n in g]
    assert kept[-1] == loud and rest in new.drop and [loud] in board.group(st.by_n, new)
    for fix in ("drop", "end_on"):
        fault = {"fix": fix, "first": loud if fix == "drop" else 2, "last": loud, "what": "it is empty", "beat": 1, "after": 0}
        assert review.repair(st, new, fault)[0] is None
    assert not st.set_picture(new, [loud], "P1", "", "", st.options(), st.source())


def test_the_action_may_come_before_the_first_word(tmp_path, monkeypatch):
    st, plan = story(tmp_path, with_loud((0.0, 6.0)))
    assert st.units[0].get("loud") and st.speech and plan.drop == {}
    by_kind(monkeypatch, story=understood(ending=last(st)))
    new = st.understand(plan)
    doc = board.lay_out(st.look, st.units, new, st.prof)
    assert not doc["waiting"] and doc["beats"][0]["title"] and doc["beats"][0]["at"]["t0"] == 0.0
    assert doc["beats"][0]["heard"]["text"] == "" and doc["beats"][1]["heard"]["text"].startswith("Hello")
    assert board.show(doc) and review.board_text(st, new) and isinstance(review.faults(st, new), list)
    review.tidy(st, new)
