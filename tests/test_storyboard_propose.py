"""The first proposal: rules, then a model whose every word is checked."""

import json
from types import SimpleNamespace

import pytest

from rushes.pipeline import Ctx
from rushes.storyboard import board, propose
from rushes.storyboard.propose import Story, insert_wishes, mend, rules_plan, sentence_case, unsupported
from tests.storyboard_look import TEXT, profile, row, shot, silent, spoken


def answers(monkeypatch, *replies):
    """``ask_tiers`` answers with ``replies`` in turn (a dict, or a callable of the request); -> the requests."""
    asked, left = [], list(replies)

    def ask(cfg, system, user, schema, check=None, *, label="", **kw):
        asked.append({"cfg": cfg, "system": system, "user": user, "schema": schema, "label": label})
        reply = left.pop(0) if left else None
        data = reply(asked[-1]) if callable(reply) else reply
        return SimpleNamespace(data=data, why="" if data is not None else "no model answers", model="m", provider="p")

    monkeypatch.setattr(propose, "ask_tiers", ask)
    return asked


def story(tmp_path, look=None, **values):
    look = look or spoken()
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "o", profile=profile(**values))
    board.number_shots(look)
    units = board.units_of(look, ctx.profile)
    return Story(ctx, look, units, lambda *a, **k: None), rules_plan(look, units, ctx.profile)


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
    answers(monkeypatch, understood(ending=last(st)))
    new = st.understand(plan)
    assert new.point == "The boat floats again." and 1 in new.drop and new.by == "model"
    assert board.group(st.by_n, new)[0][0] == 2


def test_an_unknown_part_changes_nothing_and_is_reported(tmp_path, monkeypatch):
    st, plan = story(tmp_path)
    answers(monkeypatch, understood(opening=1, ending=last(st), cut=[{"first": 5, "last": 3, "why": "?"}]))
    new = st.understand(plan)
    assert new.drop == plan.drop and any("no such parts" in r for r in st.refused)


def test_most_of_the_video_cannot_be_cut(tmp_path, monkeypatch):
    st, plan = story(tmp_path)
    answers(monkeypatch, understood(opening=1, ending=last(st), cut=[{"first": 2, "last": last(st), "why": "dull"}]))
    assert st.understand(plan).drop == plan.drop and any("too little" in r for r in st.refused)


def test_a_text_with_an_invented_fact_is_refused(tmp_path, monkeypatch):
    source = " ".join(TEXT)
    assert unsupported("Raised after 11 years", source) is None
    assert unsupported("Raised after 12 years", source)
    assert unsupported("The harbour of Bergen", source)
    st, plan = story(tmp_path)
    answers(monkeypatch, understood(point="It sank near Bergen.", ending=last(st)))
    assert st.understand(plan).point == "" and any("Bergen" in r for r in st.refused)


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
    assert any("your profile" in (n.get("seen") or {}).get("why", "") for n in plan.notes.values())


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
    answers(monkeypatch, understood(point="It all began here.", opening=1, ending=last(st)))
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
    st, plan = story(tmp_path, silent())
    good = [u["n"] for u in st.units if not u["flag"]]
    answers(monkeypatch, understood(point="It floats.", opening=good[-1], ending=good[0],
                                    ideas=[{"first": n, "title": "The boat"} for n in reversed(good)]))  # fmt: skip
    new = st.understand(plan)
    assert [g[0] for g in board.group(st.by_n, new)] == good[::-1]


def test_one_shot_in_many_pieces_is_not_a_story(tmp_path, monkeypatch):
    look = silent()
    look["files"].append(row("long.mp4", "footage", shots=[shot(0, 60, None)]))
    st, plan = story(tmp_path, look)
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
