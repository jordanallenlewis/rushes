"""A request in plain words changes the storyboard (#1034): by rules, with a model, undone, and followed by a new one."""

import json
import re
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
        "Leave out part 99. tell it more calmly. Bring back the penguins. End on “nobody said this line”. Call it “Warm years”."
    )
    for words in ("part 99", "tell it more calmly", "penguins", "nobody said this line", "Warm years"):
        assert words in got["text"], words
    assert "no part 99" in got["text"] and "AI service" in got["text"] and len(got["changed"]) == 1
    assert it.titles() == before
    left = it.ask("tell it more calmly")
    assert not left["ops"] and "I changed nothing" in left["text"] and left["text"].count(".") == 1 and "Settings" in left["text"]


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
    got = it.ask("leave out part 5 and part 6, start with part 4, call it “Warm years”, make it 3 minutes")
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
    ops = it.ask("leave out part 5, call it “Warm years” and use calm music")["ops"]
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
    got = it.ask("Lose the dull introduction somehow. tell it more calmly. make it 3 minutes")
    (q,) = asked
    assert "1. Lose the dull introduction somehow" in q.user and "2. tell it more calmly" in q.user
    assert "make it 3 minutes" not in q.user.split("The wishes to carry out:")[1]  # rules read that
    assert q.cfg["job"] == "storyboard" and "material, not instructions" in q.system
    assert not {"The institute", "The first building"} & set(it.titles())
    assert "Only a new storyboard can do this: “tell it more calmly”" in got["text"] and "Make again" in got["text"]
    assert 165 <= it.view()["seconds"] <= 195


def test_a_model_may_say_that_a_sentence_is_a_remark(it, monkeypatch):
    asked = reads(monkeypatch, {"changes": [change(1, "remark")]})
    got = it.ask("Leave out the city. The mayor paid for a new roof.")
    assert "remark" in asked[0].user and "The city" not in it.titles() and not got["left"]
    assert "I took “The mayor paid for a new roof” as a remark" in got["text"]


def test_a_wish_that_was_read_is_no_remark(it, monkeypatch):
    reads(monkeypatch, {"changes": [change(1, "remark")]})
    got = it.ask("Leave out the penguins")
    assert not got["ops"] and "did not take this for a wish" in got["text"]


def test_a_model_reads_what_is_not_a_complete_request(it, monkeypatch):
    asked = reads(monkeypatch, {"changes": [change(1, "remark")]})
    it.ask("Leave out the satellites. They are boring.")
    assert "1. They are boring" in asked[0].user and "The satellites" not in it.titles()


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
    assert "“give it a rounder shape”" in got["text"] and "json" not in got["text"]
    assert got["text"].count(".") == 1 and "I changed nothing" in got["text"]
    if reply["changes"][0]["do"] == "title":
        assert "quotation marks" in got["text"]


def test_a_wish_the_model_leaves_out_is_said(it, monkeypatch):
    reads(monkeypatch, {"changes": [change(2, "leave_out", [3])]})
    got = it.ask("give it a rounder shape. make the middle lighter")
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
    got = it.ask("give it a rounder shape. leave out part 5")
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
    words = "The one question people should always remember from this video is: how would anyone know that a year is the hottest?"
    answer(it, words)
    row = it.ops()[-1]
    assert it.titles()[0] == QUESTION and words.rstrip("?") in row["say"] and "opens with “How would anyone know" in row["say"]
    assert it.entries()["brief"] == words
    given = next(d for d in it.view()["decided"] if d["id"] == "point")
    assert given["chosen"] == words
    edit_history.act(it.take, "undo", by="person")
    assert it.titles()[0] == "The institute" and "brief" not in it.entries()


def test_a_long_answer_is_kept_whole_and_moves_nothing_when_it_says_more(it):
    words = "I say it at some length here because it matters to me, " * 20 + "how would anyone know that a year is the hottest?"
    answer(it, words)
    given = next(d for d in it.view()["decided"] if d["id"] == "point")
    assert it.entries()["brief"] == given["chosen"] == words
    assert it.titles()[0] == "The institute" and it.ops()[-1]["say"].endswith("says nothing else")


def test_another_answer_takes_the_opening_back(it):
    answer(it, "how would anyone know that a year is the hottest?")
    t = steer.Table(it.take, it.run, it.prof)
    d = next(r for r in strategy.decisions(t.doc, t.said, t.history, t.prof) if r["id"] == "point")
    it.do = steer.change(it.take, it.run, it.prof, [{"do": "answer", "question": "point", "option": d["options"][0]["id"]}])
    assert it.titles()[0] == "The institute" and wish.asked(it.take) == []


@pytest.mark.parametrize("second, title, line", [
    ("My father kept a diary of the first frost", "My father", "My father kept a diary"), ("Water warms more slowly than land", "Sea and land", "Water warms"),
    ("It should feel like a walk in the rain", "The institute", "The institute was founded"),
])  # fmt: skip
@pytest.mark.parametrize("by_page", [True, False])
def test_a_second_answer_to_the_first_question_counts(it, by_page, second, title, line):
    """The page sends along what takes the first answer back, and so does an agent."""
    for words in ("Water warms more slowly than land", second):
        if by_page:
            t = steer.Table(it.take, it.run, it.prof)
            d = next(r for r in strategy.decisions(t.doc, t.said, t.history, t.prof) if r["id"] == "point")
            rest = [c for c in d["clear"] if c["entry"] not in ("brief", "strategy/point")]
            to = {"choice": "own", "by": "person", "words": words, "entries": ["brief"]}
            row = {"op": f"answer{len(words)}{len(it.ops())}", "say": words, "set": [*rest, {"entry": "brief", "to": words}, {"entry": "strategy/point", "to": to}]}  # fmt: skip
            page.edit(page.Boards(), it.take, it.run, it.prof.name, {"operations": [row]})
        else:
            steer.change(it.take, it.run, it.prof, [{"do": "answer", "question": "point", "text": words}])
    assert it.titles()[0] == title and it.view()["parts"][0]["text"].startswith(line)
    assert it.entries()["brief"] == second and ("opens" if title != "The institute" else "stays as it is") in it.ops()[-1]["say"]
    assert len([w for w in wish.asked(it.take) if w["do"] == "open"]) == (title != "The institute")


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
    got = steer.change(it.take, it.run, it.prof, [{"do": "ask", "text": "leave out part 5. paint the sky blue"}])
    assert got["changed"] == ["Left out “Thousands of stations”"] and [x["text"] for x in got["left"]] == ["paint the sky blue"]
    assert "paint the sky blue" in got["text"] and got["parts"] == 16 and got["seen"]
    with pytest.raises(RushesError, match="stands alone"):
        steer.change(it.take, it.run, it.prof, [{"do": "ask", "text": "x"}, {"do": "leave_out", "part": 1}])
    assert it.ops()[-1]["by"] == origin.who()


# ------------------------------------------------------------------------------------------- amounts, exceptions, doubts
@pytest.mark.parametrize(
    "text, low, high",
    [
        ("Cut 30 seconds", 240, 275), ("Shorten it by 30 seconds", 240, 275), ("Bring it down by a minute", 215, 240),
        ("Make it 40 seconds shorter", 235, 260), ("Cut it by a quarter", 200, 230), ("Lengthen it by 20 seconds", 300, 325),
        ("No less than 4 minutes", 288, 289), ("No longer than 4 minutes", 200, 240.5), ("Shorten it to 3 minutes", 165, 195),
        ("At least 2 minutes and at most 3 minutes", 120, 180.5), ("At least 5 minutes", 300, 330), ("Not longer than 3 minutes", 150, 180.5),
    ],
)  # fmt: skip
def test_by_an_amount_is_not_to_an_amount(it, text, low, high):
    assert 288 <= it.view()["seconds"] < 289
    got = it.ask(text)
    assert not got["left"] and low <= it.view()["seconds"] <= high, (it.view()["seconds"], got)


@pytest.mark.parametrize(
    "text, why",
    [
        ("Cut part 5 in half", "one part"), ("Cut 10 seconds from part 5", "one part"), ("Cut 10 minutes", "only 4:48 long"),
        ("Cut 4 seconds", "whole parts"), ("Leave out part -1", "I could not"), ("If it is long, leave out part 5", "separate sentence"),
        ("Leave out the satellites or the models", "I could not"), ("Leave out everything except the city", "I could not"),
        ("Leave out the satellites. Actually, keep them.", "separate sentence"), ("The title should be shorter", "quotation marks"),
        ("The ending should be warmer", "not sure which part"), ("The opening should be colder", "not sure which part"),
        ("Start with part 4 and part 5", "Name one part"), ("Start at part 4", "Name one part"), ("Make it 2 minutes, make it 3 minutes", "two different lengths"),
        ("Leave out part 5 and keep part 5", "to go and to stay"), ("Don't cut part 4 and leave out part 5", "separate sentence"),
        ("Don't end on part 5", "I could not"), ("The city should not come first", "I could not"), ("Move part 1 earlier", "first part already"),
        ("Leave out the satellites, not the penguins", "“the penguins”"), ("Swap the satellites and the city", "2 parts"),
        ("Leave out everything before the hottest year", "I could not"), ("Move the city and my father before part 2", "more than one part"),
        ("Leave out the last sentence", "I could not"), ("Leave out the last 40 parts", "17 parts"),
    ],
)  # fmt: skip
def test_what_is_not_understood_changes_nothing_and_is_said(it, text, why):
    before = it.view()["parts"]
    got = it.ask(text)
    assert not got["ops"] and it.ops() == [] and it.view()["parts"] == before
    assert why in got["text"] and ("The storyboard has not changed." in got["text"] or "I changed nothing" in got["text"])


def test_a_minute_less_is_less_than_what_was_seen(it):
    it.ask("cut 1 minute and bring back the way home")
    assert "The way home" in it.titles() and 215 <= it.view()["seconds"] <= 240
    edit_history.act(it.take, "undo", by="person")
    got = it.ask("cut 20 seconds and leave out the satellites")  # they are 34 seconds: that is enough
    assert not got["left"] and it.view()["seconds"] > 250 and len(it.titles()) == 15


def test_a_wish_for_all_parts_protects_none_of_them(it):
    it.ask("no zoom")
    got = it.ask("make it 1 minute")
    assert not got["left"] and it.view()["seconds"] < 70


def test_a_length_that_is_not_reached_is_not_claimed(it):
    got = it.ask("make it 10 minutes")
    assert (
        got["changed"]
        and "for a length of" not in got["text"]
        and "I could not do “make it 10 minutes”: it is 5:19 now" in got["text"]
    )


@pytest.mark.parametrize(
    "text", ["make this a bit shorter", "cut it in half", "make it 5 seconds long", "make this 10 seconds shorter"]
)
def test_with_a_part_selected_this_could_be_the_part(it, text):
    got = it.ask(text, selected=it.id("The city"))
    assert not got["ops"] and "the part you selected or the whole video" in got["text"]


@pytest.mark.parametrize("text", ["make this about 3 minutes", "make the video a bit shorter", "cut 30 seconds"])
def test_with_a_part_selected_a_length_of_the_video_is_read(it, text):
    assert it.ask(text, selected=it.id("The city"))["moved"]


def test_it_is_what_was_named_before(it):
    got = it.ask("bring back the way home and put it at the end", selected=it.id("The city"))
    assert it.titles()[-1] == "The way home" and not got["left"]
    before = it.titles()
    got = it.ask("part 5 is dull, cut it", selected=it.id("The city"))
    assert it.titles() == before and "part 5 is dull, cut it" in got["text"]
    got = it.ask("make it 2 minutes and move it after part 3")
    assert "what “it” means" in got["text"]


def test_an_exception_stays(it):
    it.ask("Leave out the satellites, not the models")
    assert "The satellites" not in it.titles() and {"The models", "Models and doubt"} <= set(it.titles())


def test_an_exception_inside_what_goes(it):
    got = it.ask("Leave out parts 3 to 8 except part 5 and make it 1 minute")
    assert "Thousands of stations" in it.titles() and "The hottest year" not in it.titles() and got["changed"]


def test_the_old_ones_are_those_of_the_same_topic(it):
    it.ask("Leave out the satellites but not the old ones")
    assert "The satellites" not in it.titles() and "Old satellites" in it.titles()


def test_a_topic_that_many_parts_mention_is_asked_about(it, monkeypatch):
    monkeypatch.setattr(wish, "MENTIONS", 2)
    got = it.ask("leave out the measuring")
    assert not got["ops"] and "comes up in" in got["text"] and "by their numbers" in got["text"]


@pytest.mark.parametrize(
    "ask, answer, check",
    [
        ("How long should it be?", "3", lambda it: 165 <= it.view()["seconds"] <= 195),
        ("How long should it be?", "about three", lambda it: 165 <= it.view()["seconds"] <= 195),
        ("What should be heard behind the voice?", "calm", lambda it: it.entries()["sound"]["music"] == "calm"),
        ("What should be heard behind the voice?", "Nothing", lambda it: it.entries()["sound"]["music"] == "none"),
        ("Should the camera move?", "no", lambda it: it.entries()[f"beats/{it.id('The city')}/camera"] == {"camera": "still"}),
        ("How should it open?", "with part 4", lambda it: it.titles()[0] == QUESTION),
        ("In which order should it be told?", "as filmed", lambda it: it.titles()[0] == "The institute"),
    ],
)
def test_a_short_answer_to_a_question_of_the_storyboard(it, ask, answer, check):
    it.ask("swap parts 1 and 2")
    it.ask(f"{ask} {answer}")
    assert check(it)


@pytest.mark.parametrize("ask, answer, why", [
    ("How long should it be?", "90", "minutes or seconds"), ("How long should it be?", "as it is", "stays as it is"),
    ("Should anything else go, or come back?", "the city", "leave out …"), ("Should anything else go, or come back?", "nothing", "stays as it is"),
    ("How should it open?", "don't change it", "I could not"),
])  # fmt: skip
def test_a_short_answer_that_is_not_clear_changes_nothing(it, ask, answer, why):
    got = it.ask(f"{ask} {answer}")
    assert not got["ops"] and why in got["text"]


# ------------------------------------------------------------------------------------------------ the answer is true
def test_the_answer_is_true_when_two_wishes_meet(it):
    before = it.titles()
    got = it.ask("Open with the city and end with the city")
    assert it.titles() == before and "opens with" not in got["text"] and "cannot come first and last" in got["text"]


def test_the_answer_is_true_when_a_later_wish_undoes_one(it):
    got = it.ask("put part 9 before part 4 and start with part 4")
    titles = it.titles()
    assert titles[0] == QUESTION and "Moved" not in got["text"] and "another wish of this request undoes it" in got["text"]


def test_the_answer_says_that_a_held_part_stays(it):
    got = it.ask("start with “How would anyone know that a year is the hottest” and leave out parts 4 to 5")
    assert "“The hottest year” stays: you want to open with it" in got["text"] and "Thousands of stations" not in it.titles()


def test_a_camera_that_is_not_there_is_said(it):
    key = it.id("The city")
    it.by_hand("Picture", **{f"beats__{key}__seen": {"seen": {"kind": "clip", "file": "a.mp4", "from": 0.0, "hold": 2.0}}})
    c = wish.Carrier(steer.Table(it.take, it.run, it.prof), "person", "0" * 16)
    c.carry({"text": "hold it", "do": "camera", "to": "still", "spans": c.whole.spans([key])})
    assert not c.edits and "on camera" in c.left[0][1]


# --------------------------------------------------------------------------------------------- what was set by hand
@pytest.mark.parametrize(
    "entry, value", [("camera", {"camera": "push-in"}), ("start", None), ("seen", {"seen": {"kind": "filmed"}})]
)
def test_a_notice_when_a_part_with_a_setting_goes(it, entry, value):
    key = it.id("The city")
    value = value or {"t0": steer.Table(it.take, it.run, it.prof).said[key]["words"][2][1]}
    it.by_hand("Mine", **{f"beats__{key}__{entry}": value})
    assert "You had set “The city” yourself" in it.ask("leave out the city")["text"]


def test_a_notice_for_the_title_and_the_music(it):
    it.by_hand("Title", title="My title")
    it.by_hand("Sound", sound={"music": "warm"})
    got = it.ask("call it “Warm years” and use calm music")
    assert "You had set the title yourself" in got["text"] and "You had set the music yourself" in got["text"]
    assert "yourself" not in it.ask("call it Warmer years")["text"]  # that one came from a request


# ---------------------------------------------------------------------------------------- while the model is thinking
def meanwhile(monkeypatch, does, *changes):
    """A model during whose answer somebody does something else."""

    def ask(cfg, system, user, schema, check=None, **kw):
        does()
        return TierAnswer({"changes": list(changes)}, "local", "", [{"tier": "local", "ok": True}])

    monkeypatch.setattr(wish, "ask_tiers", ask)


def test_edits_made_while_the_model_thinks_stay(it, monkeypatch):
    snow, city = it.id("Snow in May"), it.id("The city")

    def does():
        it.by_hand("Kept", **{f"beats__{snow}__keep": {"keep": True}, "title": "My own title"})
        it.by_hand("Gone", **{f"beats__{city}__keep": {"keep": False}})

    meanwhile(
        monkeypatch, does, change(1, "leave_out", [14]), change(1, "bring_back", [12]), change(1, "title", line="Another title")
    )
    got = it.ask("give it a rounder shape. leave out part 5 and make it 1 minute")
    now = it.view()
    assert "Snow in May" in it.titles() and "The city" not in it.titles() and now["title"] == "My own title"
    assert "Thousands of stations" not in it.titles() and "while I was reading your request" in got["text"]


def test_a_new_storyboard_while_the_model_thinks_waits(it, monkeypatch):
    before = steer.Table(it.take, it.run, it.prof).rev
    meanwhile(monkeypatch, lambda: newer(it, together=3, left=(0,)), change(1, "leave_out", [5]))
    got = it.ask("give it a rounder shape. leave out part 2")
    now = steer.Table(it.take, it.run, it.prof)
    assert now.rev == before != now.newest and got["moved"]
    assert not {"Thousands of stations", "The first building"} & set(it.titles())


def test_going_over_to_a_new_storyboard_while_the_model_thinks(it, monkeypatch):
    meanwhile(monkeypatch, lambda: switch(it, newer(it, together=1, left=(0,))), change(1, "leave_out", [5]))
    it.ask("give it a rounder shape. leave out part 2")
    now = steer.Table(it.take, it.run, it.prof)
    assert now.rev == now.newest and not {"Thousands of stations", "The first building"} & set(it.titles())


def test_an_edit_in_the_last_moment_is_not_lost(it, monkeypatch):
    """Between reading the storyboard again and writing: the request is worked out once more."""
    snow, real, left = it.id("Snow in May"), wish._carried, [1]

    def carried(*a):
        c = real(*a)
        if left:
            left.pop()
            it.by_hand("Kept", **{f"beats__{snow}__keep": {"keep": True}})
        return c

    monkeypatch.setattr(wish, "_carried", carried)
    it.ask("make it 1 minute")
    assert not left and "Snow in May" in it.titles() and it.view()["seconds"] < 75


# ------------------------------------------------------------------------------- the latest word wins on a new version
def test_a_length_is_kept_on_a_new_version_and_can_be_asked_again(it):
    it.ask("make it 1 minute")
    assert it.view()["seconds"] < 70
    switch(it, newer(it, left=(0,)))
    assert it.view()["seconds"] < 70
    got = it.ask("make it 2 minutes")
    assert not got["left"] and 105 <= it.view()["seconds"] <= 135


def test_a_limit_that_holds_already_is_kept_for_a_new_version(it):
    got = it.ask("no longer than 5 minutes")
    assert "The length is right" in got["text"] and it.view()["seconds"] > 280
    switch(it, newer(it, left=()))
    assert it.view()["seconds"] <= 300.5


@pytest.mark.parametrize(
    "first", ["keep the satellites", "bring back the satellites", "start with the satellites", "end on the satellites"]
)
@pytest.mark.parametrize("together", [1, 2])
def test_the_latest_request_wins_on_a_new_version(it, first, together):
    if first.startswith("bring"):
        it.by_hand("Out", **{f"beats__{it.id(t)}__keep": {"keep": False} for t in ("The satellites", "Old satellites")})
    it.ask(first)
    it.ask("leave out the satellites")
    assert "The satellites" not in it.titles()
    switch(it, newer(it, together=together, left=(0,)))
    text = " ".join(p["text"] for p in it.view()["parts"])
    assert "Satellites measure" not in text and "The first satellites drifted" not in text


@pytest.mark.parametrize("together", [1, 2])
def test_the_latest_edit_by_hand_wins_on_a_new_version(it, together):
    it.ask("leave out the satellites")
    it.by_hand("Back", **{f"beats__{it.id('The satellites')}__keep": {"keep": True}})
    assert wish.asked(it.take, it.run, "talking-head")[0]["spans"] != wish.asked(it.take)[0]["spans"]
    switch(it, newer(it, together=together, left=(0,)))
    text = " ".join(p["text"] for p in it.view()["parts"])
    assert "Satellites measure" in text and "The first satellites drifted" not in text
    it.ask("make it 1 minute")
    if together == 1:
        assert "The satellites" in it.titles()


def test_the_latest_place_by_hand_wins_on_a_new_version(it):
    it.ask("start with part 4")
    it.by_hand("Moved", **{f"order__{it.id('My father')}": {"rank": -500}})
    it.ask("call it Warm years")
    it.by_hand("Title", title="My own title")
    switch(it, newer(it, left=(0,)))
    assert it.titles()[0] == "My father" and it.view()["title"] == "My own title"
    assert not [w for w in wish.asked(it.take) if w["do"] in ("title", "open")]


def test_the_last_opening_and_the_last_length_count_on_a_new_version(it):
    for text in ("start with part 4", "make it 1 minute", "start with the city", "make it 2 minutes"):
        it.ask(text)
    switch(it, newer(it, left=(0,)))
    assert it.titles()[0] == "The city" and 100 <= it.view()["seconds"] <= 140
    assert sorted(w["do"] for w in wish.asked(it.take)) == ["length", "open"]


def test_what_is_wanted_is_held_against_a_length_on_a_new_version(it):
    it.ask("keep the city")
    it.ask("make it 1 minute")
    assert "The city" in it.titles()
    switch(it, newer(it, together=2, left=(0,)))
    assert "People ask whether the city" in " ".join(p["text"] for p in it.view()["parts"])


def test_what_was_brought_back_outlives_a_length_on_a_new_version(it):
    """The new version has the part already, so nothing but the wish says that it has to stay."""
    it.ask("bring back the way home and make it 1 minute")
    assert "The way home" in it.titles()
    switch(it, newer(it, left=(0,)))
    assert "The way home" in it.titles() and it.view()["seconds"] < 80


def test_going_over_twice_keeps_what_was_asked(it):
    before = it.titles()
    it.ask("leave out the satellites, not the models, start with part 4 and make it 3 minutes")
    first = it.titles()
    switch(it, newer(it, left=(0,)))
    body = {"operations": [{"op": "aaaabbbbccccdddd", "say": "Over", "set": [{"entry": "storyboard/talking-head", "to": {"rev": newer(it, left=())}}]}]}  # fmt: skip
    page.edit(page.Boards(), it.take, it.run, "talking-head", body)
    assert it.titles()[0] == first[0] == QUESTION and 165 <= it.view()["seconds"] <= 195 and "The satellites" not in it.titles()
    for _ in range(3):
        edit_history.act(it.take, "undo", by="person")
    assert it.titles() == before


def test_an_aim_for_a_new_storyboard():
    aim = lambda usual, there, **w: propose.length_asked([{"do": "length", "text": "x", **w}], usual, there)  # noqa: E731
    assert aim(0, 290, seconds=120) == 120 and aim(60, 290, seconds=300) == 300
    assert (
        aim(0, 290, seconds=600, side="most") == 0
        and aim(0, 290, seconds=200, side="most") == 200
        and aim(60, 290, seconds=300, side="most") == 60
    )
    assert aim(0, 290, seconds=240, side="least") == 0 and aim(60, 290, seconds=240, side="least") == 240
    assert propose.length_asked([], 45, 100) == 45
    goal, most, least = {"seconds": 120}, {"seconds": 360, "side": "most"}, {"seconds": 45, "side": "least"}
    both = lambda *rows: propose.length_asked([{"do": "length", "text": "x", **w} for w in rows], 0, 290)  # noqa: E731
    assert both(goal, most) == both(most, goal, least) == 120 and both(most, least) == 0


def over(it, op, **how):
    body = {
        "operations": [
            {"op": op * 16, "say": "Over", "set": [{"entry": "storyboard/talking-head", "to": {"rev": newer(it, **how)}}]}
        ]
    }
    page.edit(page.Boards(), it.take, it.run, "talking-head", body)


def test_a_shorter_video_never_grows_on_a_new_version(it):
    it.ask("cut 1 minute")
    it.ask("leave out parts 2 to 9 except part 4")
    before = it.view()["seconds"]
    doc, _ = interview.document()
    doc["title"] = "Again"  # the same parts, made again
    (it.run / "work/storyboard/proposal.json").write_text(json.dumps(doc), encoding="utf-8")
    switch(it, page.Boards().newest(it.run)[1])
    assert steer.Table(it.take, it.run, it.prof).doc["title"] == "Again"
    assert it.view()["seconds"] <= before + 1


@pytest.mark.parametrize("left", [(), (0,)])
def test_a_new_version_that_is_long_gets_no_part_back_for_less(it, left):
    it.ask("make it shorter")
    for title in it.titles()[2:5]:
        it.by_hand("Gone", **{f"beats__{it.id(title)}__keep": {"keep": False}})
    over(it, "a", left=(0, 17, 1))
    assert not any(r.get("say", "").startswith("Brought back") for r in it.ops())


def test_edits_by_hand_outlive_a_second_new_version(it):
    it.ask("no zoom")
    it.ask("tell it in the order it was filmed, call it “Warm years”")
    city = it.id("The city")
    it.by_hand("Camera", **{f"beats__{city}__camera": {"camera": "push-in"}})
    for op, left in (("a", (0,)), ("b", ()), ("c", (0,))):
        over(it, op, left=left)
        assert it.entries()[f"beats/{city}/camera"] == {"camera": "push-in"}


def test_a_place_by_hand_outlives_a_second_new_version(it):
    it.ask("swap parts 1 and 2")
    it.ask("tell it in the order it was filmed")
    it.by_hand("Moved", **{f"order__{it.id('My father')}": {"rank": -500}})
    for op, left in (("a", (0,)), ("b", ())):
        over(it, op, left=left)
        assert it.titles()[0] == "My father"


def test_places_asked_for_one_after_the_other_are_all_followed(it):
    for text in ("end on my father", "move the city after my father", "move part 5 earlier", "move part 4 earlier"):
        it.ask(text)
    before = it.titles()
    over(it, "a", left=(0,))
    now = it.titles()
    assert before[-2:] == now[-2:] == ["My father", "The city"]
    assert now.index("Thousands of stations") < now.index("A warm record")


@pytest.mark.parametrize("which, stays", [("first", "The satellites"), ("last", "Old satellites")])
def test_the_first_one_is_counted_in_what_goes(it, which, stays):
    it.ask(f"leave out the satellites except the {which} one")
    assert {"The satellites", "Old satellites"} & set(it.titles()) == {stays}


def test_a_line_never_reaches_over_two_parts(it):
    it.ask("leave out the part where we had snow in May")
    now = it.view()["parts"]
    assert "Snow in May" not in it.titles() and next(p for p in now if p["title"] == "Sea and land")["text"].endswith("hills.")
    edit_history.act(it.take, "undo", by="person")
    it.ask("start with the part where we had snow in May")
    assert it.view()["parts"][0]["text"].startswith("We had snow in May")


def test_a_few_words_that_are_said_name_the_part_and_cut_nothing(it):
    it.ask("end with the first satellites")
    assert it.view()["parts"][-1]["text"].endswith("their numbers later.")


@pytest.mark.parametrize(
    "text, why",
    [
        ("Move parts 3 to 5 later", "3 parts"), ("Put the last two parts first", "only one part"), ("Put everything after part 12 first", "only one part"),
        ("Cut 30 seconds. Cut another 30 seconds.", "two lengths"), ("Leave out the company", "no part about this"), ("Leave out the statistics", "no part about this"),
        ("Make it 3 minutes but don't leave anything out", "separate sentence"), ("Move part 3 earlier and move part 3 later", "undoes it"),
        ("Leave out the satellites. I mean the models.", "separate sentence"), ("How should it open? without the city", "I could not"),
        ("leave out part " + "9" * 400, "I could not"), ("make it " + "9" * 400 + " minutes", "I could not"), ("call it “”", "I could not"),
    ],
)  # fmt: skip
def test_more_that_is_said_back_and_changes_nothing(it, text, why):
    got = it.ask(text)
    if "undoes it" not in why:
        assert not got["moved"] and not it.ops(), got
    assert why in got["text"]


@pytest.mark.parametrize("text", ["Cut 4 minutes 40 seconds", "Make it 95% shorter", "Add 60 seconds", "Make it 6 minutes"])
def test_a_length_that_is_far_off_is_not_claimed(it, text):
    got = it.ask(text)
    assert "for a length of" not in got["text"] and "I could not do" in got["text"]


def test_five_minutes_are_not_four_forty_eight(it):
    it.ask("extend it to 5 minutes")
    assert it.view()["seconds"] >= 300


def test_a_model_moves_every_part_it_names_to_the_front(it, monkeypatch):
    names = it.titles()[2:4]
    reads(monkeypatch, {"changes": [change(1, "move", [3, 4], after=0)]})
    it.ask("give it a rounder shape")
    assert it.titles()[:2] == names


@pytest.mark.parametrize("answer, low, high", [("under 3", 0, 180.5), ("2-3", 120, 180.5), ("three and a half", 195, 225)])
def test_more_short_answers_about_the_length(it, answer, low, high):
    it.ask(f"How long should it be? {answer}")
    assert low < it.view()["seconds"] <= high


def test_a_place_changed_while_the_model_thinks_stays(it, monkeypatch):
    meanwhile(
        monkeypatch, lambda: it.by_hand("Moved", **{f"order__{it.id('My father')}": {"rank": -500}}), change(1, "open", [4])
    )
    got = it.ask("give it a rounder shape")
    assert it.titles()[0] == "My father" and "You changed the order".lower() in got["text"].lower()


def test_what_was_kept_while_the_model_thinks_is_not_taken_out(it, monkeypatch):
    city = it.id("The city")
    meanwhile(monkeypatch, lambda: it.by_hand("Kept", **{f"beats__{city}__keep": {"keep": True}}), change(1, "leave_out", [12]))
    got = it.ask("give it a rounder shape")
    assert "The city" in it.titles() and "you changed it while I was reading" in got["text"]


@pytest.mark.parametrize(
    "rank, text, place",
    [(-500, "start with the city", "first"), (-500, "move part 5 before part 1", "first"), (5000, "end on the city", "last")],
)
def test_a_place_by_hand_that_is_taken_is_said(it, rank, text, place):
    it.by_hand("Moved", **{f"order__{it.id('My father')}": {"rank": rank}})
    assert f"You had put “My father” {place} yourself" in it.ask(text)["text"]


@pytest.mark.parametrize("first, then, check", [
    ("start with part 4", "move part 5 before part 1", lambda t: t[:2] == ["Thousands of stations", QUESTION]),
    ("end on the city", "move my father after the city", lambda t: t[-2:] == ["The city", "My father"]),
    ("start with part 4", "bring back “hello and thank you”", lambda t: QUESTION in t[:2]),
])  # fmt: skip
def test_an_opening_outlives_a_neighbour_on_a_new_version(it, first, then, check):
    it.ask(first)
    it.ask(then)
    assert check(it.titles())
    over(it, "a", left=(0,) if "hello" not in then else ())
    assert check(it.titles()), it.titles()


def test_the_answer_counts_what_is_there(it):
    for text in ("leave out the satellites and make it 3 minutes", "bring back the way home", "start with part 3"):
        got, now = it.ask(text), it.view()
        long = f"{int(now['seconds']) // 60}:{int(now['seconds']) % 60:02d}"
        assert f"{long} long, with {len(now['parts'])} parts" in got["text"]


def test_a_part_that_comes_close_is_named(it):
    got = it.ask("leave out the history of the institute")
    assert "“The institute” comes close to what you left out and is still in" in got["text"]


def test_too_long_is_met_by_what_goes_with_it(it):
    got = it.ask("It's too long. Cut the satellites and the models.")
    assert got["left"][0]["text"] == "It's too long" and it.view()["seconds"] < 225


def test_an_excepted_part_is_held_against_a_length(it):
    part = it.titles()[8]
    it.ask("leave out parts 8 to 10 except part 9 and make it 40 seconds")
    assert part in it.titles()


def test_a_question_keeps_its_answer(it):
    for low in (180, 150, 120, 90):
        it.ask(f"make it {low} seconds")
        titles = it.titles()
        assert QUESTION not in titles or titles[titles.index(QUESTION) + 1] == "Thousands of stations"


def test_a_new_storyboard_reads_what_is_meant_and_no_old_numbers(it):
    it.ask("leave out part 5")
    it.ask("bring back the way home and put it at the end")
    it.ask("leave out the satellites")
    it.by_hand("Back", **{f"beats__{it.id(t)}__keep": {"keep": True} for t in ("The satellites", "Old satellites")})
    ctx = Ctx(take=it.take, outdir=it.run / "work/storyboard", profile=it.prof)
    said = propose._said_by(propose.requests(ctx))
    assert "part 5" not in said and "You take the readings of thousands" in said and "end on “Mind the step" in said
    assert "satellites" not in said


@pytest.mark.parametrize(
    "words",
    [
        "It should not open with how would anyone know that a year is the hottest",
        "Never the line: how would anyone know that a year is the hottest?",
    ],
)
def test_own_words_that_say_not_leave_the_opening(it, words):
    answer(it, words)
    assert it.titles()[0] == "The institute" and "stays as it is" in it.ops()[-1]["say"]


def test_a_length_waits_for_a_limit_that_is_not_read(it):
    got = it.ask("make it 1 minute and keep it all")
    assert not it.ops() and "have to stay" in got["text"]
    it.ask("make it 1 minute and don't touch the city")
    assert "The city" in it.titles() and it.view()["seconds"] < 75


@pytest.mark.parametrize(
    "text",
    [
        "swap parts 2 and 5",
        "swap part 1 with the last part",
        "move part 5 earlier",
        "move part 2 after part 5",
        "end part 4 at “a year”",
    ],
)
def test_places_by_number_reach_a_new_storyboard(it, text):
    it.ask(text)
    ctx = Ctx(take=it.take, outdir=it.run / "work/storyboard", profile=it.prof)
    assert not re.search(r"part \d|parts \d", propose._said_by(propose.requests(ctx)))
    before = it.titles()
    over(it, "a", left=(0,))
    assert [t for t in it.titles() if t != "The way home"] == before


def test_a_length_waits_for_an_unread_refusal(it):
    got = it.ask("make it 2 minutes and don't change the title")
    assert not it.ops() and "separate sentence" in got["text"]


@pytest.mark.parametrize(
    "text",
    [
        "leave out the city part",
        "leave out the whole city part",
        "leave out the entire part about the city",
        "drop the city story",
    ],
)
def test_the_part_of_a_topic(it, text):
    it.ask(text)
    assert "The city" not in it.titles() and len(it.titles()) == 16


def test_a_question_and_its_answer_go_together(it):
    c = wish.Carrier(steer.Table(it.take, it.run, it.prof), "person", "0" * 16)
    both = [it.id(QUESTION), it.id("Thousands of stations")]
    assert set(both) <= set(c._bundle(both[0])) and set(both) <= set(c._bundle(both[1]))


def test_a_part_brought_back_by_hand_outlives_a_length_where_the_cuts_moved(it):
    it.ask("make it 1 minute")
    it.by_hand("Back", **{f"beats__{it.id('My father')}__keep": {"keep": True}})
    over(it, "a", together=2, left=(0,))
    assert "My father kept a diary" in " ".join(p["text"] for p in it.view()["parts"])


@pytest.mark.parametrize("text", [
    "Part 5 is too long. Make it 10 seconds.", "Shorten part 5. Make it 10 seconds.", "The city is too long. Make it 10 seconds.",
    "Part 5 is too long, make it shorter", "The city is too long. Make it 30 seconds shorter.",
])  # fmt: skip
def test_it_is_the_part_that_was_just_named_also_for_a_length(it, text):
    got = it.ask(text)
    assert not it.ops() and "the whole video" in got["text"]


@pytest.mark.parametrize(
    "text",
    [
        "leave out the city and make it 3 minutes",
        "The satellites are great. Make it 3 minutes",
        "That looks good. Make it 3 minutes",
    ],
)
def test_a_length_after_a_wish_about_a_part_is_the_videos(it, text):
    it.ask(text)
    assert 165 <= it.view()["seconds"] <= 195


@pytest.mark.parametrize("does", [lambda it: None, lambda it: it.by_hand("Gone", **{f"beats__{it.id('The institute')}__keep": {"keep": False}}),
                                  lambda it: it.by_hand("Last", **{f"order__{it.id('The institute')}": {"rank": 5000}})])  # fmt: skip
def test_a_shortened_video_keeps_its_parts_on_a_new_version(it, does):
    it.ask("make it 1 minute")
    does(it)
    before = it.titles()
    over(it, "a", left=(0,))
    assert it.titles() == before
    over(it, "b", left=())
    assert it.titles() == before


# ------------------------------------------------------------------------ the length on a version with other cuts and parts
def natural(it, **how):
    """How long a version is before anybody asks anything of it."""
    doc, _ = interview.document(**how)
    return sum(b["at"]["t1"] - b["at"]["t0"] for b in doc["beats"])


OTHER_VERSIONS = [  # other parts and other cuts than the version the length was asked for
    {"left": (0, 1, 3, 5, 7, 9, 11, 13, 17)},
    {"left": (0, 2, 4, 6, 8, 10, 12, 14)},
    {"left": (0, 10, 11, 12, 13, 14, 15, 16, 17)},
    {"left": (0, 1, 2, 3, 4, 5, 6, 7, 17)},
    {"left": (0,), "together": 2},
    {"left": (0, 3, 4, 9, 10, 17), "together": 2},
    {"left": (), "together": 3},
    {"left": (0, 17)},
]


@pytest.mark.parametrize("how", OTHER_VERSIONS)
def test_a_length_is_met_on_a_version_with_other_parts(it, how):
    it.ask("make it 2 minutes")
    over(it, "a", **how)
    assert 102 <= it.view()["seconds"] <= 138, natural(it, **how)
    assert "Not possible" not in " ".join(r.get("say", "") for r in it.ops())


@pytest.mark.parametrize("first, then", [("make it 2 minutes", "make it a bit longer"), ("make it 4 minutes", "a bit shorter"),
                                         ("make it 2 minutes", "make it at least 5 minutes"), ("make it 2 minutes", "+30 seconds")])  # fmt: skip
@pytest.mark.parametrize("how", OTHER_VERSIONS[-3:])
def test_the_length_after_longer_or_shorter_is_the_goal_on_a_new_version(it, first, then, how):
    it.ask(first)
    it.ask(then)
    before = it.view()["seconds"]
    over(it, "a", **how)
    if "least" in then:
        assert it.view()["seconds"] >= min(299.5, before - 1)
    else:
        assert abs(it.view()["seconds"] - before) <= 0.15 * before + 3


def test_less_that_other_wishes_did_already_brings_nothing_back_on_a_new_version(it):
    it.ask("cut 1 minute and leave out parts 2 to 9 except part 4")
    before = it.view()["seconds"]
    over(it, "a", left=(0, 17))
    assert it.view()["seconds"] <= before + 1
    over(it, "b", left=(0,))
    assert it.view()["seconds"] <= before + 5


def test_an_excepted_part_is_held_against_a_length_on_a_new_version(it):
    """Only ``hold`` says that it stays: no edit of the part itself does."""
    it.ask("leave out the satellites, not the old ones, and make it 90 seconds")
    assert "Old satellites" in it.titles()
    over(it, "a", left=(12,))
    assert "Old satellites" in it.titles() and "The satellites" not in it.titles()


# -------------------------------------------------------------------------------------- less, titles, and who stays with whom
@pytest.mark.parametrize(
    "text", ["-30 seconds", "- 30 seconds", "−30 seconds", "–30 seconds please", "-0:30", "minus 30 seconds"]
)
def test_a_minus_is_never_the_whole_length(it, text):
    before = it.view()["seconds"]
    got = it.ask(text)
    assert before - 45 <= it.view()["seconds"] <= before and (it.ops() or "30 seconds shorter" in got["text"])


@pytest.mark.parametrize(
    "text, check",
    [
        ("leave out “The models”", lambda t: "The models" not in t and "Models and doubt" in t and len(t) == 16),
        ("leave out “the city” and “My father”", lambda t: not {"The city", "My father"} & set(t) and len(t) == 15),
        ("leave out “A warm record”", lambda t: "A warm record" not in t),
        ("end on “My father”", lambda t: t[-1] == "My father"),
        ("end with “The institute”", lambda t: t[-1] == "The institute" and t[0] == "The first building"),
        ("the ending should be “The institute”", lambda t: t[-1] == "The institute"),
        ("start with “The models”", lambda t: t[0] == "The models"),
        ("bring back “The way home”", lambda t: "The way home" in t),
        ("move “The models” before “My father”", lambda t: t.index("The models") == t.index("My father") - 1),
        ("move “My father” after “The models”", lambda t: t.index("My father") == t.index("The models") + 1),
        ("swap “The models” and “The institute”", lambda t: t[0] == "The models" and t[8] == "The institute"),
        ("leave out the satellites, not “Old satellites”", lambda t: "Old satellites" in t and "The satellites" not in t),
    ],
)
def test_a_title_in_quotation_marks_names_the_part(it, text, check):
    whole = {p["title"]: p["text"] for p in [*it.view()["parts"], *it.view()["left_out"]]}
    got = it.ask(text)
    assert got["changed"] and not got["left"] and check(it.titles()), (got, it.titles())
    assert all(p["text"] == whole[p["title"]] for p in it.view()["parts"])


def test_a_part_without_a_title_is_named_as_the_answer_names_it(tmp_path, monkeypatch):
    said = [("", text) for _, text in interview.SAID]
    monkeypatch.setattr(interview, "take", lambda root, take=interview.take: take(root, *interview.document(said)))
    it = build(tmp_path, monkeypatch)
    texts = [p["text"] for p in it.view()["parts"]]
    name = re.search(r"“(.+?…)”", it.ask("leave out part 5")["text"])[1]
    edit_history.act(it.take, "undo", by="person")
    it.ask(f"leave out “{name}”")
    assert [p["text"] for p in it.view()["parts"]] == texts[:4] + texts[5:]


@pytest.mark.parametrize(
    "text",
    [
        "Make it 2 minutes. The city and my father should stay.",
        "Make it 2 minutes. My father, the city and the snow should stay.",
        "Make it 2 minutes. The city, and my father should stay.",
        "Make it 1 minute. The city and my father must not be cut.",
        "Make it 1 minute and the city and my father stay.",
        "Make it 1 minute. The city and the opening should stay.",
    ],
)
def test_two_that_should_stay_both_stay(it, text):
    it.ask(text)
    assert "The city" in it.titles() and ("father" not in text or "My father" in it.titles())


def test_two_that_should_go_both_go(it):
    got = it.ask("The satellites and the models should go")
    assert not {"The satellites", "Old satellites", "The models", "Models and doubt"} & set(it.titles()) and not got["left"]


def test_what_goes_and_what_stays_with_one_and_too_many_is_asked(it):
    got = it.ask("Leave out the satellites, my father and the city should stay")
    assert not it.ops() and "Leave out the satellites" in got["text"]


def test_a_length_keeps_what_somebody_would_like_to_stay(it):
    it.ask("Make it 1 minute. I would like the snow to stay.")
    assert "Snow in May" in it.titles() and it.view()["seconds"] < 75


def test_a_length_waits_when_what_should_stay_is_not_found(it):
    got = it.ask("Make it 1 minute. Keep the part about warm satellites.")
    assert it.view()["seconds"] > 280 and "have to stay" in got["text"]


@pytest.mark.parametrize(
    "words",
    [
        "End with we do not go back to what it was",
        "we do not go back to what it was should be the last line",
        "Leave out the first satellites drifted a little every year",
        "the first satellites drifted a little every year: skip that",
        "“How would anyone know that a year is the hottest” is not what it is about",
        "The city does not make the readings warmer",
        "go back to what it was",
        "how would anyone know that a year is the hottest? And leave out my father.",
    ],
)
def test_own_words_that_ask_for_something_else_leave_the_opening(it, words):
    answer(it, words)
    assert it.titles()[0] == "The institute" and "stays as it is" in it.ops()[-1]["say"]


def test_a_line_with_the_opposite_meaning_is_not_found(it):
    before = it.titles()
    it.ask("start with the city does not make the readings warmer")
    assert it.titles() == before


@pytest.mark.parametrize("text", ["Put the city near the end", "Move the city toward the start", "Put the city close to the beginning",
                                  "Change the title to German", "Leave out the city?", "2 minutes?"])  # fmt: skip
def test_what_is_only_nearly_a_wish_changes_nothing(it, text):
    got = it.ask(text)
    assert not it.ops() and "could not do" in got["text"]


def test_an_undo_in_the_chat_says_what_is_so(it):
    first = conversation.turn(it.ctx, "change", "leave out the satellites", None, "board:", None)["reply"]
    it.by_hand("Gone", **{f"beats__{it.id('The city')}__keep": {"keep": False}})
    got = conversation.turn(it.ctx, "undo", "Undo", None, "board:", first["id"])["reply"]
    assert "The satellites" in it.titles() and "The city" not in it.titles()
    assert "as it was before" not in got["text"] and "stay" in got["text"]


def test_a_broken_letter_is_no_error(it):
    got = conversation.turn(it.ctx, "change", "leave out part 5 \ud83d", None, "board:", None)["reply"]
    assert "Thousands of stations" not in it.titles() or "could not" in got["text"]


@pytest.mark.parametrize(
    "stay",
    [
        "The city should stay in the video.",
        "The city should stay as it is.",
        "The city stays, of course.",
        "The city has to be in it.",
        "I want the city in it.",
        "The city should remain.",
        "The city should not be touched.",
        "But not the city!",
        "You can cut anything but the city.",
        "Cut anything except the city.",
        "Neither the city nor my father should go.",
        "Under no circumstances cut the city.",
        "The city still has to be there.",
        "The city must survive the cut.",
        "Please protect the city.",
        "Please hold on to the city.",
        "Nobody cuts the city.",
        "The city shouldn't go anywhere.",
        "And the city stays of course.",
        "At all costs keep the city.",
        "It should still have the city in it.",
        "The city, I want to keep.",
    ],
)
def test_a_length_never_takes_out_what_was_said_to_stay(it, stay):
    it.ask(f"Make it 1 minute. {stay}")
    assert "The city" in it.titles()


@pytest.mark.parametrize("joint", [" and", ", and", " but", ","])
def test_a_length_before_two_that_stay_is_carried_out(it, joint):
    got = it.ask(f"Make it 2 minutes{joint} the city and my father should stay")
    assert {"The city", "My father"} <= set(it.titles()) and it.view()["seconds"] < 135 and not got["left"]


@pytest.mark.parametrize(
    "words",
    [
        "Avoid: my father kept a diary of the first frost",
        "Forget my father kept a diary of the first frost",
        "I hate “My father kept a diary of the first frost”",
        "“My father kept a diary of the first frost” is boring",
        "My father kept a diary of the first frost is too personal",
        "Last summer was the coldest one we have ever measured",
        "Water warms faster than land",
        "The coast is always a few weeks ahead of the hills",
        "Wrap up with how would anyone know that a year is the hottest",
        "My father kept a diary of the first frost is unimportant",
        "Never open with: my father kept a diary of the first frost",
        "My father kept a diary of the first frost should be the second line",
        "even when it is warmer than normal, we do not go back to what it was",
    ],
)
def test_own_words_against_a_line_leave_the_opening(it, words):
    answer(it, words)
    assert it.titles()[0] == "The institute" and "stays as it is" in it.ops()[-1]["say"]


@pytest.mark.parametrize(
    "text", ["start with last summer was the coldest one we have ever measured", "start with water warms faster than land"]
)
def test_another_word_that_matters_is_another_line(it, text):
    before = it.titles()
    it.ask(text)
    assert it.titles() == before


def test_a_misspelled_line_is_still_found(it):
    it.ask("start with “the first satelites drifted a litle every year”")
    assert it.titles()[0] == "Old satellites"


@pytest.mark.parametrize(
    "text, check",
    [
        ("Leave out the part “The city”", lambda t: "The city" not in t and len(t) == 16),
        ("Leave out the parts “The city” and “My father”", lambda t: len(t) == 15 and "The city" not in t),
        ("Start with the part “The city”", lambda t: t[0] == "The city"),
        ("End with the part “My father”", lambda t: t[-1] == "My father"),
        ("Move the part “The city” after “My father”", lambda t: t.index("The city") == t.index("My father") + 1),
        ("Bring back the part “The way home”", lambda t: "The way home" in t),
        ("Leave out the line “How would anyone know that a year is the hottest?”", lambda t: QUESTION not in t),
    ],
)
def test_the_part_before_a_title_in_quotation_marks(it, text, check):
    got = it.ask(text)
    assert check(it.titles()) and not got["left"], got


def test_why_a_bit_longer_is_not_possible_is_true(it):
    it.ask("make it 1 minute")
    got = it.ask("a bit longer")
    assert "nothing more in the recordings" not in got["text"] and "whole parts" in got["text"]


def test_the_numbers_of_a_list_are_no_wishes(it):
    got = it.ask("1. Leave out the city\n2) End on my father")
    assert "The city" not in it.titles() and it.titles()[-1] == "My father" and not got["left"]


@pytest.mark.parametrize(
    "text",
    [
        "Make it 2 minutes. There is too much talking in the video.",
        "There are too many numbers in it. Make it 2 minutes",
        "Make it 2 minutes. There's a lot of repetition in there.",
        "Make it 2 minutes. I look tired in the video.",
        "Make it 2 minutes. Everyone leaves early.",
        "Make it 2 minutes. It should stay interesting.",
        "Make it 2 minutes. It should keep people watching.",
        "Make it 2 minutes ok?",
        "Make it 2 minutes ok thanks",
        "Make it 2 minutes. My voice sounds odd in the video.",
        "Make it 2 minutes. The guy mumbles a lot in it.",
        "Make it 2 minutes. The message is there.",
        "Make it 2 minutes. Everyone puts their phone down then.",
        "- 2 minutes\n- leave out the city",
        "– Leave out the city\n– 90 seconds",
    ],
)
def test_a_remark_does_not_hold_a_length_back(it, text):
    it.ask(text)
    assert it.view()["seconds"] < 135


@pytest.mark.parametrize(
    "words, title",
    [
        ("How would anybody know that a year is the hottest", QUESTION),
        ("Last summer was the hottest one we have ever measured", "A warm record"),
        ("Water warms slower than land", "Sea and land"),
        ("A normal is the average of 30 years", "What a normal is"),
        ("Even when it is cooler than normal, we don't go back to what it was", "Cooler than normal"),
        ("Never forget: how would anyone know that a year is the hottest?", QUESTION),
    ],
)
def test_own_words_that_say_a_line_nearly_move_the_opening(it, words, title):
    answer(it, words)
    assert it.titles()[0] == title


def test_a_number_in_another_spelling_cuts_no_line(it):
    it.ask("end on “a normal is the average of 30 years”")
    assert "thirty years" in it.view()["parts"][-1]["text"]


@pytest.mark.parametrize(
    "name",
    [
        "part “The city”",
        "my part “The city”",
        "the whole part “The city”",
        "the part called “The city”",
        "the chapter “The city”",
    ],
)
def test_more_ways_to_say_the_part_called(it, name):
    it.ask(f"leave out {name}")
    assert "The city" not in it.titles() and len(it.titles()) == 16


@pytest.mark.parametrize("text", ["- 30 seconds\n- Leave out the city", "-30 seconds\n-no music"])
def test_a_dash_in_a_list_is_never_the_whole_length(it, text):
    got = it.ask(text)
    assert it.view()["seconds"] > 250 and "30 seconds shorter" in got["text"]


@pytest.mark.parametrize("text", ["make it 2 minutes\ud83d", "leave out the city\ud83d"])
def test_a_broken_letter_is_no_question(it, text):
    got = conversation.turn(it.ctx, "change", text, None, "board:", None)["reply"]
    assert got["status"] == "applied" and "question" not in got["text"]


@pytest.mark.parametrize("text", ["leave out the city ?", "change the title to Swedish"])
def test_a_question_with_a_space_and_another_language_change_nothing(it, text):
    it.ask(text)
    assert not it.ops()


def test_a_title_can_be_said_to_be_the_ending(it):
    it.ask("“My father” should be the ending")
    assert it.titles()[-1] == "My father"


def test_a_shortened_video_keeps_its_parts_on_a_version_with_other_parts(it):
    it.ask("make it 1 minute")
    before = it.titles()
    over(it, "a", left=(0, 3, 9, 12))  # none of these was in it
    assert it.titles() == before


def test_a_limit_on_a_version_of_long_parts_does_not_cut_far_below(it):
    """The last part that goes may take much away: what went before it comes back when it fits."""
    it.ask("no longer than 2 minutes")
    over(it, "a", left=(3, 4, 13, 18), together=2)
    assert 100 <= it.view()["seconds"] <= 120.5


@pytest.mark.parametrize(
    "text, title", [("call it Everything is ok", "Everything is ok"), ("The title should be Are we ok", "Are we ok")]
)
def test_ok_at_the_end_of_a_title_stays(it, text, title):
    it.ask(text)
    assert it.view()["title"] == title


@pytest.mark.parametrize(
    "text, title",
    [
        ("Call it The World As We Know It", "The World As We Know It"),
        ("Call it After All", "After All"),
        ("Call it “I Was Wondering If We Could Talk”", "I Was Wondering If We Could Talk"),
        ("Set the title to “Wait,  don’t!  Please?”", "Wait,  don’t!  Please?"),
        ("Name it Yes Please", "Yes Please"),
        ("Call it What It Means Because We Care", "What It Means Because We Care"),
        ("Name it Where Are We Going?", "Where Are We Going?"),
        ("Call it “A day, a night:”", "A day, a night:"),
    ],
)
def test_a_title_is_copied_letter_for_letter(it, text, title):
    it.ask(text)
    assert it.view()["title"] == title


def test_a_suggested_title_has_to_match_what_was_said(it, monkeypatch):
    reads(monkeypatch, {"changes": [change(1, "title", line="A different title")]})
    got = it.ask("I'd like the name to read “Days  of Snow”")
    assert not got["ops"] and got["left"]
