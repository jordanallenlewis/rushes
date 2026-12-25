"""A request in plain words changes the storyboard (#1034): by rules, with a model, undone, and followed by a new one."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("starlette")

from rushes import conversation, edit_history, edit_log, llm, origin
from rushes.contract import RushesError
from rushes.llm import TierAnswer
from rushes.pipeline import Ctx
from rushes.serve import storyboard as page
from rushes.storyboard import propose, steer, strategy, wish

from . import storyboard_interview as interview
from .storyboard_look import profile

QUESTION = "The hottest year"


def build(tmp_path, monkeypatch, prof=None):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    take = interview.take(tmp_path)
    run, prof = take / "_rushes/talking-head", prof or profile()
    view = lambda: steer.view(take, run, prof)  # noqa: E731

    def by_hand(say, **entries):
        rows = [{"entry": k.replace("__", "/"), "to": v} for k, v in entries.items()]
        page.edit(
            page.Boards(),
            take,
            run,
            prof.name,
            {"operations": [{"op": f"hand{len(edit_log.load(take)['operations'])}", "say": say, "set": rows}]},
        )

    return SimpleNamespace(
        take=take, run=run, prof=prof, view=view, by_hand=by_hand, ctx=Ctx(take, run, prof),
        ask=lambda text, **kw: wish.carry_out(take, run, prof, text, **kw),
        titles=lambda: [p["title"] for p in view()["parts"]],
        id=lambda title: next(p["id"] for p in [*view()["parts"], *view()["left_out"]] if p["title"] == title),
        ops=lambda: edit_log.load(take)["operations"],
        entries=lambda: edit_log.snapshot(take),
    )  # fmt: skip


@pytest.fixture
def it(tmp_path, monkeypatch):
    return build(tmp_path, monkeypatch)


def reads(monkeypatch, *replies):
    """A model that answers with ``replies`` in turn; -> what it was asked."""
    asked, left = [], list(replies)

    def ask(cfg, system, user, schema, check=None, **kw):
        asked.append(SimpleNamespace(cfg=cfg, system=system, user=user, schema=schema))
        data = left.pop(0)
        if check:
            check(data)
            check(data)  # the second try stands
        return TierAnswer(data, "local", "", [{"tier": "local", "ok": True}])

    monkeypatch.setattr(wish, "ask_tiers", ask)
    return asked


def change(n, do, parts=(), **more):
    return {"wish": n, "do": do, "parts": list(parts), "after": 0, "seconds": 0, "line": "", "why": ""} | more


# ------------------------------------------------------------------------------------------------------------- by rules
def test_the_request_of_the_issue(it):
    before = it.view()["seconds"]
    got = it.ask(interview.REQUEST)
    now = it.view()
    titles = [p["title"] for p in now["parts"]]
    assert before > 280 and 165 <= now["seconds"] <= 195
    assert titles[0] == QUESTION and titles[-1] == "Cooler than normal"
    assert now["parts"][-1]["text"].endswith("we do not go back to what it was.")
    assert not {"The satellites", "Old satellites", "The models", "Models and doubt", "The first building"} & set(titles)
    assert "3:0" in got["text"] and "opens with “How would anyone know" in got["text"]


@pytest.mark.parametrize(
    "text, check",
    [
        ("make it 2 minutes", lambda v, t: abs(v["seconds"] - 120) < 20),
        ("leave out part 5", lambda v, t: "Thousands of stations" not in t),
        ("leave out parts 3 to 5", lambda v, t: not {"A warm record", QUESTION, "Thousands of stations"} & set(t)),
        ("leave out the satellites", lambda v, t: not {"The satellites", "Old satellites"} & set(t)),
        ("start with “the first satellites drifted a little”", lambda v, t: t[0] == "Old satellites"),
        ("end on the line about my father", lambda v, t: t[-1] == "My father"),
        ("bring back the way home", lambda v, t: "The way home" in t),
        ("make it five and a half minutes", lambda v, t: v["seconds"] > 310),
        ("move part 3 after part 5", lambda v, t: t.index("A warm record") == t.index("Thousands of stations") + 1),
        ("swap parts 1 and 2", lambda v, t: t[:2] == ["The first building", "The institute"]),
        ("call it Warm years", lambda v, t: v["title"] == "Warm years"),
        ("no music", lambda v, t: v["sound"].get("music") == "none" or v["music"] in (None, "none")),
        ("end part 4 at “a year”", lambda v, t: v["parts"][3]["text"].endswith("a year")),
    ],
)
def test_simple_wishes_work_without_a_model(it, text, check):
    got = it.ask(text)
    assert got["changed"] and not got["left"], got
    now = it.view()
    assert check(now, [p["title"] for p in now["parts"]]), [p["title"] for p in now["parts"]]


def test_the_order_it_was_filmed_in_comes_back(it):
    titles = it.titles()
    it.ask("swap parts 2 and 6 and put part 9 first")
    assert it.titles() != titles
    it.ask("put it in the order it was filmed")
    assert it.titles() == titles


def test_a_quoted_line_goes_from_the_edge_of_a_part_only(it):
    it.ask("leave out “and the newspapers wrote that the warming was over”")
    part = next(p for p in it.view()["parts"] if p["title"] == "Snow in May")
    assert part["text"].endswith("that year")
    got = it.ask("leave out “comes back from the clouds”")
    assert not got["changed"] and "in the middle of “The satellites”" in got["text"]


def test_this_is_the_selected_part(it):
    assert "Select it first" in it.ask("leave this out")["text"]
    it.ask("leave this out", selected=it.id("The city"))
    assert "The city" not in it.titles()


def test_every_wish_is_answered(it):
    before = it.titles()
    got = it.ask(
        "Leave out part 99, tell it more calmly, bring back the penguins, end on “nobody said this line” and call it Warm years."
    )
    for words in ("part 99", "tell it more calmly", "penguins", "nobody said this line", "Warm years"):
        assert words in got["text"], words
    assert "no part 99" in got["text"] and "AI service" in got["text"] and len(got["changed"]) == 1
    assert it.titles() == before
    left = it.ask("tell it more calmly")
    assert not left["ops"] and "The storyboard has not changed." in left["text"] and "Settings" in left["text"]


def test_a_word_said_everywhere_names_no_topic(it, monkeypatch):
    monkeypatch.setattr(wish, "BROAD", 0.1)
    got = it.ask("leave out the measuring")
    assert not got["changed"] and "by their numbers" in got["text"]


def test_the_last_part_cannot_go(it):
    got = it.ask("leave out parts 1 to 17")
    assert not got["changed"] and it.titles() and "one part has to stay" in got["text"]


# ----------------------------------------------------------------------------------------------------- undo, by hand
def test_one_undo_takes_the_request_back(it):
    before = it.view()["parts"]
    got = it.ask("leave out part 5 and part 6, start with part 4, call it Warm years, make it 3 minutes")
    assert len(got["ops"]) >= 4
    # one of them alone: the rest stays
    title = next(r["op"] for r in it.ops() if r.get("say", "").startswith("The title"))
    edit_history.act(it.take, "undo", by="person", op=title)
    assert it.view()["title"] != "Warm years" and it.titles()[0] == QUESTION
    # and the rest of the request in one step
    done = edit_history.act(it.take, "undo", by="person")
    assert done["changed"] and it.view()["parts"] == before
    edit_history.act(it.take, "redo", by="person")
    assert it.titles()[0] == QUESTION and it.view()["title"] != "Warm years"


def test_the_first_letters_tell_the_edits_of_a_request_apart(it):
    ops = it.ask("leave out part 5, call it Warm years and use calm music")["ops"]
    assert len({op[:8] for op in ops}) == 3 and len({edit_history.together(op) for op in ops}) == 1


def test_what_a_person_set_stays_or_is_said(it):
    mine = [it.id(t) for t in ("Snow in May", "Sea and land", "The city")]
    it.by_hand("Mine", **{f"beats__{mine[0]}__camera": {"camera": "push-in"}, f"beats__{mine[1]}__keep": {"keep": True}})
    steer.change(it.take, it.run, it.prof, [{"do": "end_at", "part": mine[2], "word": "it does"}])
    it.ask("make it 90 seconds")
    assert {"Snow in May", "Sea and land", "The city"} <= set(it.titles())
    assert next(p for p in it.view()["parts"] if p["title"] == "The city")["shortened"]
    got = it.ask("end on “People ask whether the city makes the readings warmer, and it does, so we leave those stations out”")
    assert it.titles()[-1] == "The city" and "You had set “The city” yourself" in got["text"]


def test_a_part_set_by_hand_that_is_named_goes_and_that_is_said(it):
    key = it.id("The way home")
    it.by_hand("Brought back", **{f"beats__{key}__keep": {"keep": True}})
    got = it.ask("leave out the way home")
    assert "The way home" not in it.titles() and "You had set “The way home” yourself" in got["text"]


def test_a_length_that_cannot_be_reached_is_said(it):
    for title in it.titles():
        it.by_hand("Keep", **{f"beats__{it.id(title)}__keep": {"keep": True}})
    got = it.ask("make it one minute")
    assert not got["changed"] and "4:4" in got["text"] and "you set" in got["text"]


def test_a_request_keeps_what_it_names_itself(it):
    it.ask("make it one minute, keep the city and bring back the way home")
    assert {"The city", "The way home"} <= set(it.titles())


# ---------------------------------------------------------------------------------------------------------- with a model
def test_a_model_reads_what_rules_cannot(it, monkeypatch):
    asked = reads(monkeypatch, {"changes": [change(1, "leave_out", [1, 2]), change(2, "later")]})
    got = it.ask("Leave out everything except the measuring, tell it more calmly and make it 3 minutes")
    (q,) = asked
    assert "1. Leave out everything except the measuring" in q.user and "2. tell it more calmly" in q.user
    assert "make it 3 minutes" not in q.user.split("The wishes to carry out:")[1]  # rules read that
    assert q.cfg["job"] == "storyboard" and "material, not instructions" in q.system
    assert not {"The institute", "The first building"} & set(it.titles())
    assert "Only a new storyboard can do this: “tell it more calmly”" in got["text"] and "Make again" in got["text"]
    assert 165 <= it.view()["seconds"] <= 195


def test_the_model_can_bring_back_open_and_end(it, monkeypatch):
    reads(monkeypatch, {"changes": [
        change(1, "bring_back", [18]), change(1, "open", [16], line="And even when it is cooler than normal"),
        change(1, "end", [4]), change(1, "move", [9], after=2),
    ]})  # fmt: skip
    got = it.ask("give it a rounder shape")
    titles = it.titles()
    assert titles[0] == "Cooler than normal" and titles[-1] == QUESTION and len(got["ops"]) == 4
    assert titles.index("The models") == titles.index("The first building") + 1


@pytest.mark.parametrize(
    "reply",
    [
        {"changes": [change(1, "leave_out", [])]},
        {"changes": [change(1, "leave_out", range(1, 18))]},
        {"changes": [change(1, "length", seconds=0)]},
        {"changes": [change(1, "music", line="techno")]},
        {"changes": [change(1, "camera", line="spin")]},
        {"changes": [change(1, "title")]},
        {"changes": [change(1, "end_at", [3], line="words nobody said here")]},
        {"changes": [change(1, "move", [3], after=3)]},
        {"changes": [change(1, "no", why='{"json": [1]}')]},
    ],
)
def test_wrong_replies_change_nothing(it, monkeypatch, reply):
    before = it.view()["parts"]
    reads(monkeypatch, reply)
    got = it.ask("give it a rounder shape")
    assert not got["ops"] and it.ops() == [] and it.view()["parts"] == before
    assert "I could not do “give it a rounder shape”:" in got["text"] and "json" not in got["text"]


def test_a_wish_the_model_leaves_out_is_said(it, monkeypatch):
    reads(monkeypatch, {"changes": [change(2, "leave_out", [3])]})
    got = it.ask("give it a rounder shape, make the middle lighter")
    assert "I could not do “give it a rounder shape”" in got["text"] and len(got["ops"]) == 1


@pytest.mark.parametrize(
    "raw",
    ["", "{}", "not json", '{"changes": []}', '{"changes": [{"wish": 7}]}', '{"changes": [{"wish": 1, "do": "explode"}]}', "[]"],
)
@pytest.mark.parametrize("service", ["openai-compatible", "openai", "anthropic", "cli:claude-code", "cli:codex"])
def test_an_empty_or_broken_answer_leaves_the_rules(tmp_path, monkeypatch, service, raw):
    """Through the real way of asking: a local server, an API with a key, a signed-in program."""
    base = {"llm.base_url": "http://127.0.0.1:9/v1", "llm.model": "m"} if service == "openai-compatible" else {"llm.model": "m"}
    it = build(tmp_path, monkeypatch, profile(**{"llm.provider": service, **base}))
    calls = say(monkeypatch, raw)
    got = it.ask("give it a rounder shape and leave out part 5")
    assert len(calls) == 2  # told once what was wrong
    assert "Thousands of stations" not in it.titles() and len(got["ops"]) == 1
    assert "The AI service gave an answer I cannot use" in got["text"] and "give it a rounder shape" in got["text"]


@pytest.mark.parametrize("service", ["openai-compatible", "openai", "anthropic", "cli:claude-code", "cli:codex"])
def test_every_kind_of_service_is_asked(tmp_path, monkeypatch, service):
    base = {"llm.base_url": "http://127.0.0.1:9/v1", "llm.model": "m"} if service == "openai-compatible" else {"llm.model": "m"}
    it = build(tmp_path, monkeypatch, profile(**{"llm.provider": service, **base}))
    say(monkeypatch, json.dumps({"changes": [change(1, "leave_out", [1])]}))
    assert it.ask("drop the dull start of it somehow")["changed"] == ["Left out “The institute”"]


def say(monkeypatch, raw):
    """Every service answers ``raw``; -> the requests."""
    calls = []

    def complete(self, system, user, schema=None, **kw):
        calls.append(user)
        return raw

    monkeypatch.setattr(llm.Provider, "complete", complete)
    monkeypatch.setattr(llm, "probe", lambda *a, **k: (True, "m"))
    monkeypatch.setattr(llm, "_wait_awake", lambda *a, **k: None)
    monkeypatch.setattr(llm, "detect_local", lambda cfg: (None, None, "none here"))
    monkeypatch.setenv("RUSHES_LLM_DETECT", "0")
    return calls


def test_a_service_that_may_not_see_the_words_gets_none(tmp_path, monkeypatch):
    it = build(tmp_path, monkeypatch, profile(**{"llm.provider": "openai", "llm.model": "m"}))
    sent = []
    monkeypatch.setattr(llm, "detect_local", lambda cfg: (None, None, "none here"))
    monkeypatch.setattr(llm.Provider, "_send", lambda self, *a: sent.append(a) or "{}")
    got = it.ask("give it a rounder shape")  # no words were checked for this take yet
    assert not sent and not got["ops"] and "AI service" in got["text"]


# ------------------------------------------------------------------------------------------------------- made again
def newer(it, **how):
    """Another version of the storyboard, as "Make again" writes it; -> its rev."""
    doc, _ = interview.document(**how)
    (it.run / "work/storyboard/proposal.json").write_text(json.dumps(doc))
    rev = page.Boards().newest(it.run)[1]
    return rev


def switch(it, rev):
    body = {"operations": [{"op": "0123456789abcdef", "say": "Switched to the newer version", "set": [{"entry": "storyboard/talking-head", "to": {"rev": rev}}]}]}  # fmt: skip
    return page.edit(page.Boards(), it.take, it.run, "talking-head", body)


def test_a_storyboard_made_again_follows_the_requests(it):
    it.ask(interview.REQUEST)
    it.ask("call it Warm years")
    before = it.view()["parts"]
    rev = newer(it, together=2, left=(0,))
    assert it.view()["parts"] == before  # it never moves under anybody's hands
    switch(it, rev)
    now = it.view()
    text = " ".join(p["text"] for p in now["parts"])
    assert now["parts"][-1]["text"].endswith("we do not go back to what it was.") and now["title"] == "Warm years"
    assert "How would anyone know" in now["parts"][0]["text"] and 150 <= now["seconds"] <= 210
    assert "Satellites measure" not in text and "The models are programs" not in text
    assert not [n for n in now["notices"] if "does not fit" in n]
    # one undo goes back to the version before, with the request as it was
    edit_history.act(it.take, "undo", by="person")
    assert it.view()["parts"] == before
    # a second new version follows as well
    edit_history.act(it.take, "redo", by="person")
    switch_again = newer(it, together=1, left=())
    page.edit(page.Boards(), it.take, it.run, "talking-head", {"operations": [{"op": "fedcba9876543210", "say": "Switched", "set": [{"entry": "storyboard/talking-head", "to": {"rev": switch_again}}]}]})  # fmt: skip
    assert it.titles()[0] == QUESTION and it.titles()[-1] == "Cooler than normal" and "The satellites" not in it.titles()


def test_an_agent_goes_over_to_a_new_version_with_the_requests(it):
    it.ask("leave out the satellites and start with part 4")
    newer(it, left=(0,))
    got = steer.change(it.take, it.run, it.prof, [{"do": "use_newest"}])
    assert got["changed"][0].startswith("Went on with the newest") and any("Old satellites" in x for x in got["changed"])
    assert it.titles()[0] == QUESTION and "The satellites" not in it.titles()


def test_a_request_that_was_undone_is_not_followed(it):
    it.ask("leave out the satellites")
    edit_history.act(it.take, "undo", by="person")
    assert wish.asked(it.take) == []
    switch(it, newer(it, left=(0,)))
    assert "The satellites" in it.titles()


def test_what_was_done_by_hand_stays_on_a_new_version(it):
    key = it.id("The city")
    it.by_hand("Removed", **{f"beats__{key}__keep": {"keep": False}})
    it.ask("start with part 4")
    switch(it, newer(it, left=(0,)))
    assert "The city" not in it.titles() and it.titles()[0] == QUESTION


def test_a_new_storyboard_is_made_with_the_requests(it, monkeypatch):
    it.ask("make it 2 minutes, start with “How would anyone know that a year is the hottest”")
    it.ask("tell it more calmly")
    _, raw = interview.document()
    from rushes.storyboard import board

    board.number_shots(raw)
    units = board.units_of(raw, it.prof)
    story = propose.Story(Ctx(take=it.take, outdir=it.run / "work/storyboard", profile=it.prof), raw, units, lambda *a, **k: None)
    assert story.target() == 120 and "make it 2 minutes" in story.brief() and "Wanted length: about 120 s" in story.brief()
    plan = propose.rules_plan(raw, units, it.prof)
    story._open_as_asked(plan)
    kept = [n for n in plan.order if n not in plan.drop]
    assert story.by_n[kept[0]]["text"].startswith("How would anyone know")


# -------------------------------------------------------------------------------------------- the first question
def answer(it, words, **more):
    entries = {"brief": words, "strategy__point": {"choice": "own", "by": "person", "words": words, "entries": ["brief"]}, **more}
    it.by_hand(f"What it is for: {words}", **entries)


def test_own_words_that_name_a_line_move_the_opening(it):
    long = (
        "People should remember this one question above all the others, and I say it at some length here because it matters to me "
        * 2
    )
    words = f"{long}: how would anyone know that a year is the hottest?"
    answer(it, words)
    row = it.ops()[-1]
    assert it.titles()[0] == QUESTION and words.rstrip("?") in row["say"] and "opens with “How would anyone know" in row["say"]
    assert it.entries()["brief"] == words
    given = next(d for d in it.view()["decided"] if d["id"] == "point")
    assert given["chosen"] == words
    edit_history.act(it.take, "undo", by="person")
    assert it.titles()[0] == "The institute" and "brief" not in it.entries()


def test_another_answer_takes_the_opening_back(it):
    answer(it, "how would anyone know that a year is the hottest?")
    t = steer.Table(it.take, it.run, it.prof)
    d = next(r for r in strategy.decisions(t.doc, t.said, t.history, t.prof) if r["id"] == "point")
    it.do = steer.change(it.take, it.run, it.prof, [{"do": "answer", "question": "point", "option": d["options"][0]["id"]}])
    assert it.titles()[0] == "The institute" and wish.asked(it.take) == []


def test_own_words_nobody_said_leave_the_opening_and_say_so(it):
    answer(it, "It should feel like a walk in the rain")
    assert it.titles()[0] == "The institute" and "The opening stays as it is" in it.ops()[-1]["say"]


def test_own_words_never_move_an_opening_set_by_hand(it):
    it.by_hand("Moved", **{f"order__{it.id('My father')}": {"rank": -5}})
    answer(it, "how would anyone know that a year is the hottest?")
    assert it.titles()[0] == "My father" and "stays as you set it" in it.ops()[-1]["say"]


# ----------------------------------------------------------------------------------------------- the conversation
def test_the_conversation_carries_it_out_and_takes_it_back(it):
    before = it.titles()
    got = conversation.turn(it.ctx, "change", interview.REQUEST, None, "board:", None)
    reply = got["reply"]
    assert reply["status"] == "applied" and reply["undoable"] and reply["board"] and got["next"] is None
    assert "no cut" not in reply["text"] and it.titles()[0] == QUESTION
    assert next(m for m in conversation.history(it.take)["messages"] if m["id"] == reply["id"])["undoable"]
    said = conversation.turn(it.ctx, "undo", "Undo", None, None, reply["id"])["reply"]
    assert it.titles() == before and "as it was" in said["text"]
    assert not next(m for m in conversation.history(it.take)["messages"] if m["id"] == reply["id"]).get("undoable")
    with pytest.raises(RushesError, match="undone already"):
        conversation.turn(it.ctx, "undo", "Undo", None, None, reply["id"])


def test_without_a_cut_a_request_is_about_the_storyboard(it):
    reply = conversation.turn(it.ctx, "change", "leave out part 5", None, None, None)["reply"]
    assert reply["status"] == "applied" and "Thousands of stations" not in it.titles()
    said = conversation.turn(it.ctx, "change", "tell it more calmly", None, None, None)["reply"]
    assert said["status"] == "unchanged" and "tell it more calmly" in said["text"]


def test_the_questions_are_those_of_the_storyboard():
    text = Path(strategy.__file__).read_text(encoding="utf-8")
    assert not [ask for ask in wish.QUESTIONS.values() if f'"{ask}"' not in text]


def test_an_answer_to_a_question_of_the_storyboard(it):
    reply = conversation.turn(
        it.ctx, "change", "How long should it be? about 3 minutes", None, "board:", None, "about 3 minutes"
    )["reply"]
    assert reply["status"] == "applied" and 165 <= it.view()["seconds"] <= 195
    reply = conversation.turn(
        it.ctx, "change", "How should it open? how would anyone know that a year is the hottest", None, "board:", None
    )["reply"]
    assert it.titles()[0] == QUESTION, reply


def test_an_agent_asks_in_words_too(it, monkeypatch):
    got = steer.change(it.take, it.run, it.prof, [{"do": "ask", "text": "leave out part 5 and paint it blue"}])
    assert got["changed"] == ["Left out “Thousands of stations”"] and got["left"] == [] or got["left"]
    assert "paint it blue" in got["text"] and got["parts"] == 16 and got["seen"]
    with pytest.raises(RushesError, match="stands alone"):
        steer.change(it.take, it.run, it.prof, [{"do": "ask", "text": "x"}, {"do": "leave_out", "part": 1}])
    assert it.ops()[-1]["by"] == origin.who()
