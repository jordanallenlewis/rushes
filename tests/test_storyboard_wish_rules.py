"""Three rules a request about the storyboard keeps to, whatever its words are (#1034), each tried with many sentences."""

import json
import re
from time import perf_counter

import pytest

pytest.importorskip("starlette")

from rushes import edit_history
from rushes.serve import storyboard as page
from rushes.storyboard import steer, wish

from . import storyboard_interview as interview
from .storyboard_look import profile
from .storyboard_rule_sentences import CAUTIOUS, CITY, FATHER, HARD, OPENS, OTHER, PRAISE, SNOW, STAYS, TRUE_ALREADY, UNSURE
from .test_storyboard_wish import QUESTION, answer, build, change, it, over, reads, switch  # noqa: F401 - ``it`` is a fixture


def test_every_rule_is_tried_with_many_sentences():
    assert (
        min(
            len({x[0] for x in [*HARD, *PRAISE, *CAUTIOUS, *OTHER]}),
            len({x[1] for x in TRUE_ALREADY}),
            len({x[0] for x in OPENS} | set(STAYS)),
        )
        >= 60
    )


# ------------------------------------------------- what speaks for a part keeps it; what is not understood stops nothing
@pytest.mark.parametrize("say, names", UNSURE)
def test_what_is_not_understood_is_named_and_stops_nothing(it, say, names):  # noqa: F811
    end = "" if say[-1] in ".!?" else "."
    got = it.ask(f"{say}{end} Make it 2 minutes. Leave out {names[0].lower()}.")
    assert names[0] not in it.titles() and it.view()["seconds"] < 138
    assert say.rstrip(".!?") in got["text"] and re.search(rf"“{names[0]}”.* (?:is|are) out: ", got["text"])


@pytest.mark.parametrize("say, names", [*PRAISE, *UNSURE])
def test_a_part_that_is_named_or_praised_goes_after_the_others(it, say, names):  # noqa: F811
    """Nobody asked for it to stay, so the length is met; but a length that has a choice takes something else first."""
    got = it.ask(f"Make it 1 minute. {say}")
    assert it.view()["seconds"] < 75 and all(f"“{n}”" in got["text"] for n in names)
    assert len(names) > 2 or set(names) & set(it.titles()), (it.titles(), got["text"])


@pytest.mark.parametrize("say, names", PRAISE)
def test_praise_stops_nothing(it, say, names):  # noqa: F811
    end = "" if say[-1] in ".!" else "."
    got = it.ask(f"{say}{end} Leave out “{names[0]}”." if len(say) % 2 else f"Leave out “{names[0]}”. {say}")
    assert names[0] not in it.titles() and re.search(rf"“{names[0]}”.* (?:is|are) out[:,] ", got["text"]), got["text"]


def stays_and_is_named(it, got, names):  # noqa: F811
    assert set(names) <= set(it.titles()), (got["text"], it.titles())
    assert got["moved"] or "I could not" in got["text"]
    if got["moved"]:
        assert not [n for n in names if f"“{n}”" not in got["text"]], got["text"]


@pytest.mark.parametrize("say, names", HARD)
def test_what_somebody_speaks_for_is_not_taken_out(it, say, names):  # noqa: F811
    stays_and_is_named(it, it.ask(f"Make it 1 minute. {say}"), names)


@pytest.mark.parametrize("say, names", HARD[::3])
def test_what_somebody_speaks_for_counts_wherever_it_stands(it, say, names):  # noqa: F811
    end = "" if say[-1] in ".!?" else "."
    stays_and_is_named(it, it.ask(f"{say}{end} No longer than 90 seconds!"), names)


@pytest.mark.parametrize("say, names", CAUTIOUS)
def test_a_condition_or_refusal_stops_other_edits(it, say, names):  # noqa: F811
    got = it.ask(f"Leave out the city. {say} Make it 1 minute.")
    assert not it.ops() and say.rstrip(".!") in got["text"] and set(names) <= set(it.titles())


@pytest.mark.parametrize("say, names", OTHER)
def test_free_words_do_not_keep_or_remove_a_part(it, say, names):  # noqa: F811
    got = it.ask(f"Leave out part 5. {say}")
    assert len(it.titles()) == 16 and "Thousands of stations" not in it.titles() and set(names) <= set(it.titles())
    assert say.rstrip(".!").replace("“", "‘").replace("”", "’") in got["text"] or say.rstrip(".!") in got["text"]


@pytest.mark.parametrize(
    "say",
    [
        "Keep the city and the penguins.", "Keep the penguins and my father.",
        "The penguins have to stay.", "The penguins should stay.", "The penguins must not go.", "Keep the penguins.", "Don't cut the penguins.",
        "Leave the penguins in.", "The part about the penguins stays.", "My dad has to stay.", "I want the penguins to stay.",
        "The penguins cannot go.", "The penguins cannot be cut.", "The penguins can't be missing.",
        "Keep the city and also the penguins.", "Keep the penguins, and also my father.",
        "The city should stay, as should the penguins.",
        "The city should stay, along with the penguins.",
        "Include my dad.", "Put in the city and the penguins.",
        "Keep the city and the part with the polar bears.", "The city and the bit about the baby penguins must stay.",
    ],
)  # fmt: skip
def test_a_length_waits_when_what_should_stay_is_not_found(it, say):  # noqa: F811
    before = it.titles()
    got = it.ask(f"Make it 1 minute. {say}")
    assert it.titles() == before and ("have to stay" in got["text"] or "I changed nothing" in got["text"])
    assert not got["ops"] and got["left"] and got["text"].count(".") == 1


@pytest.mark.parametrize("include", ["also include my dad", "restore my dad", "bring back my dad and the city"])
def test_a_length_waits_for_missing_footage_in_the_same_sentence(it, include):  # noqa: F811
    before = it.view()["parts"]
    got = it.ask(f"Make it a minute and {include}.")
    assert not got["ops"] and got["left"] and it.view()["parts"] == before
    assert "my dad" in got["text"] and "I changed nothing" in got["text"] and got["text"].count(".") == 1


@pytest.mark.parametrize(
    "say",
    [
        "The city should stay and so should my father",
        "The city should stay, as should my father",
        "The city should stay, along with my father",
        "The city should stay in the video, along with my father",
        "My father must stay as well as the city",
        "My father must stay, as must the city",
        "Keep the city and also my father",
        "My father and the city are both essential",
        "My father and the city must both stay",
        "The city is essential and so is my father",
    ],
)
def test_shortening_keeps_every_required_part(it, say):  # noqa: F811
    got = it.ask(f"Make it 1 minute. {say}.")
    stays_and_is_named(it, got, [CITY, FATHER])
    assert it.view()["seconds"] < 80
    over(it, "a", left=())
    assert {CITY, FATHER} <= set(it.titles())


def test_two_that_contradict_each_other_name_the_part_too(it):  # noqa: F811
    got = it.ask("leave out the city. keep the city. Make it 1 minute")
    assert CITY in it.titles() and "“The city” stays" in got["text"] and it.view()["seconds"] < 90


def test_both_are_all_named_before(it):  # noqa: F811
    it.ask("Leave out the city. Leave out my father. Both are a must.")
    assert {CITY, FATHER} <= set(it.titles())


@pytest.mark.parametrize(
    "text",
    [
        "Leave out part 1. One thing is clear.",
        "Leave out part 2. There were two of us.",
        "Leave out parts 10 to 14. We waited 12 minutes.",
    ],
)
def test_a_number_of_something_else_names_no_part(it, text):  # noqa: F811
    before = len(it.titles())
    it.ask(text)
    assert len(it.titles()) == before - (5 if "to" in text.split() else 1)


def test_what_is_kept_counts_beyond_what_is_done_at_once(it):  # noqa: F811
    it.ask(f"Make it 1 minute. {'Leave out part 2. ' * 15}My father is a must.")
    assert FATHER in it.titles() and it.view()["seconds"] < 90


def test_already_true_a_longer_video_is_noted(it):  # noqa: F811
    got = it.ask("Lengthen it to 2 minutes")
    assert "longer than that already" in got["text"] and wish.asked(it.take)[0]["side"] == "least" and not got["moved"]


def test_the_rest_of_a_request_is_still_carried_out(it):  # noqa: F811
    got = it.ask("Make it 2 minutes. Leave out the snow. My father is a must.")
    assert it.view()["seconds"] < 135 and SNOW not in it.titles() and FATHER in it.titles()
    assert "Kept “My father”" in got["text"]


def test_what_is_kept_counts_on_a_new_version_too(it):  # noqa: F811
    it.ask("Make it 1 minute. My father is a must.")
    over(it, "a", left=(0,))
    assert FATHER in it.titles() and it.view()["seconds"] < 90
    it.ask("leave out my father")
    assert FATHER not in it.titles()
    over(it, "b", left=())
    assert FATHER not in it.titles()


def test_what_a_model_does_not_understand_takes_no_part_out(it, monkeypatch):  # noqa: F811
    reads(monkeypatch, {"changes": [change(1, "no", why="that is no change")]})
    stays_and_is_named(it, it.ask("Make it 1 minute. My father is a must."), [FATHER])
    edit_history.act(it.take, "undo", by="person")
    reads(monkeypatch, {"changes": [change(1, "later")]})
    stays_and_is_named(it, it.ask("Make it 1 minute. Tell my father more calmly."), [FATHER])


@pytest.mark.parametrize(
    "text",
    [
        "Take the city out and put it back at the end", "Leave out the city. Please don't", "Leave out the city. Please don't do that.",
        "Leave out the city. It really must not go though.", "Cut the city and then show it as a card",
    ],
)  # fmt: skip
def test_nice_what_points_back_to_a_part_names_it(it, text):  # noqa: F811
    got = it.ask(text)
    assert CITY in it.titles() and "city" in got["text"].lower() and not got["moved"]


@pytest.mark.parametrize(
    "text",
    [
        "Leave out the city and my father. Both are essential.", "Leave out the city, my father. Neither may go.", "Leave out the city and my father. We need them.",
        "Leave out the city. Leave out my father. Both must be in it.",
        "Leave out the city. We need it.", "Leave out the city. That was a joke.",
        "Leave out the city. Or not.", "Leave out the city. That bit is a must.",
    ],
)  # fmt: skip
def test_it_and_both_name_what_was_said_before(it, text):  # noqa: F811
    got = it.ask(text)
    assert {CITY, FATHER} <= set(it.titles()) and not got["moved"] and "city" in got["text"].lower()


@pytest.mark.parametrize(
    "text",
    [
        "Leave out the city and my father. The first of these is a must.",
        "Leave out the city. They'd kill me.",
        "Leave out the city. I hope we can keep it.",
    ],
)
def test_a_free_sentence_cannot_undo_an_earlier_request(it, text):  # noqa: F811
    got = it.ask(text)
    assert CITY not in it.titles() and text.split(". ")[-1].rstrip(".") in got["text"]


@pytest.mark.parametrize("subject", ["Part 5", "The snow", "My father", "Part 99"])
@pytest.mark.parametrize("cut", ["Cut it", "Cut it and the snow", "Remove part 3 and that one"])
def test_an_unread_subject_does_not_mean_the_selection(it, subject, cut):  # noqa: F811
    before = it.view()["parts"]
    got = it.ask(f"{subject} is boring. {cut}.", selected=it.id(CITY))
    assert not got["ops"] and got["left"] and it.view()["parts"] == before
    assert "I changed nothing" in got["text"] and got["text"].count(".") == 1


def test_it_in_a_list_names_the_part_just_mentioned(it):  # noqa: F811
    it.ask("Leave out my father. Cut it and the snow.", selected=it.id(CITY))
    assert CITY in it.titles() and not {FATHER, SNOW} & set(it.titles())


@pytest.mark.parametrize("cut", ["Cut it and the snow", "Remove the snow and that one", "Cut it"])
def test_it_names_the_previous_request_even_with_a_selection(it, cut):  # noqa: F811
    it.ask("Keep part 5.")
    got = it.ask(f"{cut}.", selected=it.id(CITY))
    assert not got["left"] and CITY in it.titles() and "Thousands of stations" not in it.titles()
    assert (SNOW in it.titles()) == ("snow" not in cut)


def test_this_names_the_selected_part(it):  # noqa: F811
    it.ask("leave this out. It is needed", selected=it.id(CITY))
    assert CITY in it.titles()


@pytest.mark.parametrize(
    "text", ["Move my father after the snow. Make it 1 minute.", "Swap my father and the city. Make it 1 minute."]
)
def test_a_part_that_was_just_placed_is_not_taken_out(it, text):  # noqa: F811
    got = it.ask(text)
    assert FATHER in it.titles() and "undoes" not in got["text"]


def test_not_understood_is_read_fast_on_a_long_recording(it):  # noqa: F811
    t = steer.Table(it.take, it.run, it.prof)
    said = " ".join(f"{chr(97 + n % 26)}{chr(97 + n % 17)}lor{n % 100}um{chr(97 + n // 100)}" for n in range(1100))
    t.beats[it.id(CITY)]["heard"]["text"] += f" {said}"  # as many words as somebody uses in an hour
    f = wish.Finder(t)
    begin = perf_counter()
    for n in range(60):
        f.named(f"some gathering thought{n} about elephants and harbours")
    assert perf_counter() - begin < 3


@pytest.mark.parametrize(
    "text", ["Leave out the city, no my father", "Leave out the city, no the snow", "Leave out the city. No, my father"]
)
def test_nice_a_word_taken_back_leaves_both(it, text):  # noqa: F811
    before = it.titles()
    assert not it.ask(text)["moved"] and it.titles() == before


@pytest.mark.parametrize("text", ["Leave out the city. That's the best bit!", "Leave out the city. It explains a lot.", "Leave out the city. That one is great.",
                                  "Leave out the city. Its charm is unmatched.", "Leave out the city. My wife loves it.",
                                  "Leave out the city. Thanks, that would be great!", "Leave out the city. Make sure it flows.", "Leave out the city. I like the rest.",
                                  "Leave out the city. That would help a lot.",
                                  "Leave out the city. That's all for now.", "Leave out the city. That's it!", "Leave out the city. I hope it helps.",
                                  "Leave out the city. My boss wants to see it today.", "Leave out the city. It is for a school project.",
                                  "Leave out part 12. The meeting is at 12.", "Leave out part 12. The deadline is 12 May.", "Leave out the city. We start at 5 to 12.",
                                  "Leave out the city. The seats are booked."])  # fmt: skip
def test_a_remark_stops_nothing(it, text):  # noqa: F811
    it.ask(text)
    assert CITY not in it.titles()


@pytest.mark.parametrize("condition", ["Let me know when it's done", "When I give the word", "Once we have permission"])
def test_an_unread_when_or_once_stops_the_whole_message(it, condition):  # noqa: F811
    got = it.ask(f"Leave out the city. {condition}.")
    assert not it.ops() and CITY in it.titles() and f"“{condition}”" in got["text"]


@pytest.mark.parametrize("text", ["Leave out the city, it has the best numbers.", "Leave out the city and make it more lively"])
def test_a_partial_request_changes_nothing(it, text):  # noqa: F811
    got = it.ask(text)
    assert not it.ops() and text.rstrip(".") in got["text"]


# ------------------------------------------------------------------------------- every wish that is understood is stored
def over_to_one_that_ends_elsewhere(it):  # noqa: F811
    doc, _ = interview.document(left=(0,))
    last = next(b for b in doc["beats"] if b["title"] == "What I would like")
    last["rank"] = 20.0  # it plays near the start there
    (it.run / "work/storyboard/proposal.json").write_text(json.dumps(doc))
    switch(it, page.Boards().newest(it.run)[1])


@pytest.mark.parametrize("first, say, do, names", TRUE_ALREADY)
def test_already_true_is_stored_and_holds(tmp_path, monkeypatch, first, say, do, names):
    it = build(tmp_path, monkeypatch)  # noqa: F811
    if first:
        it.ask(first.replace(", then ", ". ").split(". ")[0])
        for more in first.split(", then ")[1:]:
            it.ask(more)
    before, known = it.titles(), {w["text"] for w in wish.asked(it.take)}
    if do == "leave_out":
        assert not set(names) & set(before)
    if do in ("keep", "bring_back"):
        assert set(names) <= set(before)
    got = it.ask(say)
    assert it.titles() == before and not got["left"], got
    if first != say:
        assert [w for w in wish.asked(it.take) if w["do"] == do and w["text"] not in known], got
    else:
        assert len([w for w in wish.asked(it.take) if w["do"] == do]) == 2
    if do not in ("keep", "length"):
        assert "does this already" in got["text"] and "I noted it" in got["text"]
    if do == "leave_out":
        it.ask("make it 4 minutes")
        assert not set(names) & set(it.titles()), it.titles()
        over(it, "a", left=(0,))
        assert not set(names) & set(it.titles()), it.titles()
    elif do in ("keep", "bring_back"):
        it.ask("make it 1 minute")
        assert set(names) <= set(it.titles())
        over(it, "a", left=(0,))
        assert set(names) <= set(it.titles())
    elif do == "open":
        over(it, "a", left=())  # this one keeps the greeting before it
        assert it.titles()[0] == names
    elif do == "end":
        over_to_one_that_ends_elsewhere(it)
        assert it.titles()[-1] == names


def test_already_true_one_undo_takes_it_back(it):  # noqa: F811
    it.ask("make it 1 minute")
    it.ask("leave out the satellites")
    assert len(wish.asked(it.take)) == 2
    edit_history.act(it.take, "undo", by="person")
    assert [w["do"] for w in wish.asked(it.take)] == ["length"]
    it.ask("make it 4 minutes")
    assert "The satellites" in it.titles()


def test_already_true_in_part_is_stored_for_all_of_it(it):  # noqa: F811
    """One of the two is out by hand of Rushes: the wish is about both."""
    it.by_hand("x", title="Mine")
    over(it, "a", left=(0, 8, 17))
    it.ask("leave out the satellites")
    over(it, "b", left=(0,))
    assert not {"The satellites", "Old satellites"} & set(it.titles())


def test_already_true_a_shorter_video_never_grows_over_the_length(it):  # noqa: F811
    it.ask("make it 2 minutes")
    got = it.ask("cut it to 3 minutes")
    assert not got["left"] and "shorter than that already" in got["text"]
    over(it, "a", left=())
    assert it.view()["seconds"] <= 180.5


@pytest.mark.parametrize(
    "text, at, words", [("open with my father", 0, "My father kept"), ("end on the city", -1, "leave those stations out.")]
)
def test_an_end_named_by_its_part_holds_where_parts_are_joined(it, text, at, words):  # noqa: F811
    it.ask(text)
    over(it, "a", left=(), together=2)
    part = it.view()["parts"][at]["text"]
    assert part.startswith(words) if at == 0 else part.endswith(words), part


def test_an_end_on_a_joined_part_cuts_away_nothing_that_was_kept(it):  # noqa: F811
    it.ask("open with my father. keep “Models and doubt”")
    over(it, "a", left=(), together=2)
    assert "We run the models" in " ".join(p["text"] for p in it.view()["parts"])
    over(it, "b", left=())
    it.ask("make it 1 minute")
    assert {"Models and doubt", FATHER} <= set(it.titles())


def test_an_end_on_a_joined_part_says_what_it_cut_away(it):  # noqa: F811
    it.ask("open with my father")
    over(it, "a", left=(), together=2)
    assert any("Out with it: “We run the models" in r.get("say", "") for r in it.ops())


def test_already_true_with_longer_parts_on_a_new_version(it):  # noqa: F811
    it.ask("cut 1 minute")
    assert CITY not in it.titles()
    it.ask("leave out the city")
    over(it, "a", left=(0,), together=2)
    assert "People ask whether the city" not in " ".join(p["text"] for p in it.view()["parts"])


def test_already_true_the_latest_word_still_wins(it):  # noqa: F811
    it.ask("make it 1 minute")
    it.ask("leave out the city")
    it.ask("bring back the city")
    over(it, "a", left=(0,))
    assert CITY in it.titles()


def test_already_true_a_place_by_hand_after_it_wins(it):  # noqa: F811
    it.ask("start with the institute")
    it.by_hand("Moved", **{f"order__{it.id(FATHER)}": {"rank": -500}})
    over(it, "a", left=())
    assert it.titles()[0] == FATHER


def test_already_true_the_line_of_the_first_answer(it):  # noqa: F811
    it.ask("no longer than 5 minutes")  # as on the page, the first edit notes which version it is about
    answer(it, "The institute was founded by two brothers")
    assert "opens there already" in it.ops()[-1]["say"]
    over(it, "a", left=())
    assert it.titles()[0] == "The institute"


@pytest.mark.parametrize("text", ["Leave out everything after part 10", "Leave out the last seven parts"])
def test_nice_a_stretch_covers_what_is_out_already(it, text):  # noqa: F811
    it.ask(text)
    assert "The way home" not in it.titles()
    over(it, "a", left=(0,))
    assert "The way home" not in it.titles()


# ----------------------------------------------------------- the answer to the first question opens on a line, or on nothing
@pytest.mark.parametrize("words, title", OPENS)
def test_the_first_answer_opens_on_the_line_it_is(it, words, title):  # noqa: F811
    answer(it, words)
    first = it.view()["parts"][0]
    assert first["title"] == title and "opens with" in it.ops()[-1]["say"]
    whole = next(text for name, text in interview.SAID if name == title)
    assert first["text"].split()[:3] == whole.split()[:3]
    assert it.entries()["brief"] == words


@pytest.mark.parametrize("words", STAYS)
def test_the_first_answer_that_says_more_leaves_the_opening(it, words):  # noqa: F811
    before = it.view()["parts"]
    answer(it, words)
    assert it.view()["parts"] == before
    assert "The opening stays as it is" in it.ops()[-1]["say"] and it.entries()["brief"] == words


def test_the_first_answer_says_what_it_changed_of_what_was_set_by_hand(it):  # noqa: F811
    it.by_hand("Out", **{f"beats__{it.id('Sea and land')}__keep": {"keep": False}})
    answer(it, "Water warms more slowly than land")
    assert it.titles()[0] == "Sea and land" and "You had set “Sea and land” yourself" in it.ops()[-1]["say"]


@pytest.mark.parametrize("words", STAYS[:3] + STAYS[45:52])
def test_the_opening_as_an_answer_to_its_own_question_is_no_other_line(it, words):  # noqa: F811
    before = it.titles()
    it.ask(f"How should it open? {words}")
    assert it.titles() == before


@pytest.mark.parametrize("words", [7, None, ["a"], {"a": 1}, True])
def test_nice_the_first_answer_of_a_wrong_kind_is_no_error_of_ours(it, words):  # noqa: F811
    from rushes.contract import RushesError

    body = {"operations": [{"op": "x1", "say": "x", "set": [{"entry": "strategy/point", "to": {"choice": "own", "by": "person", "words": words, "entries": []}}]}]}  # fmt: skip
    try:
        page.edit(page.Boards(), it.take, it.run, profile().name, body)
    except RushesError:
        pass
    assert it.titles()[0] == "The institute" and QUESTION in it.titles() and json.dumps(it.view())


# ---------------------------------------------------------------------------------- how long: a goal, and a limit beside it
def lengths(*asks):
    """Which of these still count; (seconds, side) or (seconds, "within", how far)."""
    rows = [{"do": "length", "text": "x", "seconds": a[0], **({"within": a[2]} if a[1:2] == ("within",) else {"side": a[1]} if a[1:] else {})} for a in asks]  # fmt: skip
    return [asks[n] for n in sorted(wish._lengths(list(zip(rows, range(len(rows))))))]


@pytest.mark.parametrize(
    "asks, stand",
    [
        ([(120,), (360, "most")], [0, 1]), ([(60,), (45, "least")], [0, 1]), ([(120,), (180,)], [1]), ([(120, "most"), (180,)], [1]), ([(300, "most"), (120,)], [0, 1]),
        ([(240,), (120, "most")], [1]), ([(120,), (360, "most"), (300, "most")], [0, 2]), ([(120,), (60, "least"), (180, "most")], [0, 1, 2]),
        ([(180, "least"), (120, "most")], [1]), ([(120,), (120, "within", 60)], [0, 1]), ([(300,), (120, "within", 60)], [1]), ([(120, "within", 60), (150,)], [0, 1]),
        ([(120, "within", 60), (300,)], [0, 1]), ([], []),
    ],
)  # fmt: skip
def test_a_newer_length_replaces_only_one_of_its_kind(asks, stand):
    assert lengths(*asks) == [asks[n] for n in stand]


def test_a_goal_and_its_limit_reach_a_new_storyboard(it):  # noqa: F811
    from rushes.storyboard import propose

    it.ask("make it 2 minutes")
    it.ask("cut it to 6 minutes")
    asked = wish.asked(it.take, it.run, it.prof.name)
    assert propose._said_by(asked) == "make it 2 minutes. no longer than 6:00"
    assert propose.length_asked(asked, 0, 288) == 120


def test_words_that_went_out_of_a_part_can_come_back(it):  # noqa: F811
    line = "“and the newspapers wrote that the warming was over”"
    part = lambda: next(p for p in it.view()["parts"] if p["title"] == SNOW)["text"]  # noqa: E731
    whole = part()
    it.ask(f"leave out {line}")
    assert part() != whole and "does this already" in it.ask(f"leave out {line}")["text"]
    assert "Brought the words back into “Snow in May”" in it.ask(f"bring back {line}")["text"] and part() == whole


def test_it_in_the_next_request_is_the_part_of_the_last_one(it):  # noqa: F811
    it.ask("leave out the city")
    it.ask("Keep it. We live there.")
    assert CITY in it.titles()
    it.ask("leave out the city")
    it.by_hand("Title", title="Mine")  # something else came between
    got = it.ask("put it back")
    assert CITY not in it.titles() and "which part you mean" in got["text"]


def test_words_that_went_out_stay_out_where_they_are_a_part_of_their_own(it):  # noqa: F811
    """Another version may cut the recording there: what was kept is the rest of the old part, and not the new one."""
    t = steer.Table(it.take, it.run, it.prof)
    at = t.beats[it.id(SNOW)]["at"]
    words = {"file": at["file"], "t0": at["t0"] + 8, "t1": at["t1"]}
    whole = {k: at[k] for k in ("file", "t0", "t1")}
    c = wish.Carrier(t, "person", "0" * 16)
    c.whole.parts_in = lambda spans: ["new"] if any(s["t0"] < words["t1"] and s["t1"] > words["t0"] + 1 for s in spans) else []
    c.hold(
        [{"text": "out", "do": "leave_out", "words": True, "spans": [words]}, {"text": "keep", "do": "keep", "spans": [whole]}]
    )
    assert "new" not in c.held


def test_what_was_kept_and_left_out_at_once_is_held_on_a_new_version(it):  # noqa: F811
    it.ask("leave out the city. keep the city. Make it 1 minute")
    over(it, "a", left=(0, 3, 9))
    assert CITY in it.titles() and it.view()["seconds"] < 75


@pytest.mark.parametrize(
    "reason",
    [
        "We don’t need to keep it",
        "We don’t need to keep it anymore",
        "We don’t need it anymore",
        "I really don’t need it anymore",
        "I no longer need that",
        "It adds nothing of value",
        "It doesn't contribute anything of value to the film",
        "It doesn’t add any value",
        "It adds nothing at all",
        "They contribute nothing at all to the story",
        "It doesn’t add anything",
        "It adds nothing",
        "It does not add anything to the video",
        "We have to keep it private",
        "I must keep it a secret",
        "We have to keep the stations private",
        "We need to keep it confidential",
        "We should keep it for next week",
        "I want to keep it for my family",
        "My boss wants to keep this off the record",
        "I promised to keep it quiet",
        "We prefer to keep it between us",
        "My sister would like to keep the original",
        "We want to keep their names private",
        "We have to keep the name private",
        "After all, it repeats the opening",
        "The kids keep asking about it",
        "I keep mixing up those numbers",
        "I keep getting that part wrong",
        "They keep changing the story",
        "I have to keep it short",
        "We have to keep moving",
        "We should keep an eye on the time",
        "I want to keep the rest for another day",
        "They asked us to keep it under wraps",
    ],
)
def test_a_reason_for_a_cut_does_not_keep_the_part(it, reason):  # noqa: F811
    it.ask(f"Leave out part 5. {reason}.")
    assert "Thousands of stations" not in it.titles() and len(it.titles()) == 16


@pytest.mark.parametrize(
    "refusal",
    [
        "On second thoughts, leave it out",
        "I changed my mind, leave it out",
        "We've changed our minds, skip it",
        "On second thoughts, keep it out",
        "Don’t put it back",
        "Never add it back",
        "No need to bring it back",
        "Don’t put it back yet",
        "Don't put it back in",
        "Don't bring it back today",
        "Not ready to restore that",
        "Hold on a minute",
        "Wait, leave it out",
        "Sorry, wrong part",
        "Forget the stations",
        "Actually, leave things alone",
        "Scratch the last request",
        "Cancel the change",
        "No, leave it",
        "I wouldn't put that back",
        "We don't want that again",
        "I'd rather leave that out",
        "Undo what I just said",
        "Only if there's time",
    ],
)
def test_a_refusal_cannot_restore_a_part(it, monkeypatch, refusal):  # noqa: F811
    it.ask("Leave out part 5")
    before = it.view()["parts"]
    reads(monkeypatch, {"changes": [change(1, "bring_back", [17])]})
    got = it.ask(refusal)
    assert not got["ops"] and it.view()["parts"] == before and refusal in got["text"]
    assert got["text"].count(".") == 1
    got = it.ask(f"Bring back the stations. {refusal}.")
    assert not got["ops"] and it.view()["parts"] == before and refusal in got["text"]
    over(it, "a", left=())
    assert "Thousands of stations" not in it.titles()


@pytest.mark.parametrize(
    "correction",
    [
        "Actually, don’t",
        "Wait, don't",
        "Sorry, not that one",
        "Actually, I'm not sure",
        "On second thoughts, keep it",
        "Keep it in for now",
        "I changed my mind, keep it",
        "I've changed my mind",
        "Leave it in for now",
        "Leave it in after all",
        "Keep it after all",
    ],
)
def test_an_unclear_correction_stops_every_wish(it, correction):  # noqa: F811
    got = it.ask(f"No music. Leave out part 5. {correction}!")
    assert len(it.titles()) == 17 and correction in got["text"]
    assert not it.ops()


def test_a_change_of_mind_in_a_separate_sentence_cancels_the_cut(it):  # noqa: F811
    got = it.ask("Leave out part 5. Leave it in after all.")
    assert not got["ops"] and got["left"] and "Thousands of stations" in it.titles()
    assert got["text"] == "I changed nothing because you said “Leave it in after all”."


@pytest.mark.parametrize(
    "refusal", ["Leave it out for now", "Keep it out for now", "Leave that out after all", "Leave the stations out for now"]
)
def test_a_correction_cancels_the_restore(it, refusal):  # noqa: F811
    it.ask("Leave out part 5.")
    before = it.view()["parts"]
    got = it.ask(f"Bring back the stations. {refusal}.")
    assert not got["ops"] and got["left"] and it.view()["parts"] == before
    assert refusal in got["text"] and "I changed nothing" in got["text"] and got["text"].count(".") == 1


@pytest.mark.parametrize("keep", ["Keep the old title", "Keep the original name", "Leave the title as it is"])
def test_asking_to_keep_the_title_cancels_a_new_title(it, keep):  # noqa: F811
    it.by_hand("Title", title="Winter")
    got = it.ask(f"Call it First Frost. {keep}.")
    assert not got["ops"] and got["left"] and it.view()["title"] == "Winter"
    assert keep in got["text"] and "I changed nothing" in got["text"] and got["text"].count(".") == 1


@pytest.mark.parametrize("title", ["First Frost", "“First Frost”"])
def test_changing_your_mind_keeps_the_old_title(it, title):  # noqa: F811
    it.by_hand("Title", title="Winter")
    got = it.ask(f"Call it {title}. I changed my mind, keep the old name.")
    assert not got["ops"] and got["left"] and it.view()["title"] == "Winter"
    assert got["text"] == "I changed nothing because you said “I changed my mind, keep the old name”."


@pytest.mark.parametrize("goal, limit", [(75, "Extend it to 80 seconds"), (120, "Cut it to 119 seconds")])
def test_a_limit_already_met_drops_a_conflicting_goal(it, goal, limit):  # noqa: F811
    it.ask(f"Make it about {goal} seconds")
    got = it.ask(limit)
    assert "already" in got["text"] and "dropped" in got["text"]
    over(it, "a", left=())
    assert abs(it.view()["seconds"] - goal) < 15
    assert len(wish.asked(it.take, it.run, it.prof.name)) == 1


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("together", [True, False])
def test_a_soft_goal_never_crosses_a_hard_limit(it, first, together):  # noqa: F811
    pair = ["No more than 3 minutes", "Make it about 3 minutes"]
    if not first:
        pair.reverse()
    for text in [". ".join(pair)] if together else pair:
        it.ask(text)
    assert 150 <= it.view()["seconds"] <= 180
    assert len(wish.asked(it.take, it.run, it.prof.name)) == 2
    over(it, "a", left=())
    assert 150 <= it.view()["seconds"] <= 180


@pytest.mark.parametrize(
    "out, back",
    [
        ("of the first frost and I still write in the same book", "of the first frost"),
        ("My father kept a diary of the first frost", "the first frost"),
        ("and the newspapers wrote that the warming was over", "and the newspapers wrote that the warming"),
    ],
)
def test_a_partial_restore_survives_a_new_version(it, out, back):  # noqa: F811
    title = SNOW if "newspapers" in out else FATHER

    def spoken():
        return next(p["text"] for p in it.view()["parts"] if p["title"] == title)

    it.ask(f"Leave out ‘{out}’")
    assert back not in spoken()
    it.ask(f"Bring back ‘{back}’")
    restored = spoken()
    assert back in restored and out not in restored
    over(it, "a", left=())
    assert spoken() == restored
    over(it, "b", left=(0,))
    assert spoken() == restored


@pytest.mark.parametrize(
    "text",
    [
        "Please don’t cut part 4 and leave out part 5",
        "Could you please never cut part 4 and drop part 5",
        "Leave out part 5, but don't do that",
        "Don't put it back, and remove part 5",
        "Leave out part 5. Wait, don't cut it unless it's too long",
        "Leave out part 5. No need to do that",
        "Leave out part 5. Actually, don't remove that one",
        "Leave out part 5. Sorry, please don't do it",
        "Leave out part 5. Don't remove it unless it is a repeat",
        "Leave out part 5. I'm not sure about that",
        "Leave out part 5. Wait please don't",
        "Leave out part 5. We don't need to do that",
        "Actually, don't put it back",
    ],
)
def test_an_unclear_sentence_cannot_be_overruled(it, monkeypatch, text):  # noqa: F811
    reads(monkeypatch, {"changes": [change(1, "leave_out", [5])]})
    got = it.ask(text)
    assert not got["ops"] and text.split(". ")[-1] in got["text"]
    assert got["text"].count(".") == 1


def test_a_new_goal_replaces_a_conflicting_limit(it):  # noqa: F811
    it.ask("At most three minutes")
    before = it.titles()
    got = it.ask("Make it about four minutes")
    assert got["ops"] and before != it.titles() and "dropped" in got["text"]
    assert 220 <= it.view()["seconds"] <= 250


@pytest.mark.parametrize("words", [
    "We don't need it", "I don't need that",
    "We don’t need to do that", "We don’t need to do that anymore", "Hold on, don’t", "Wait a minute, don’t", "Don’t do that yet",
    "Sorry, I meant something else", "Actually I’m unsure", "Scratch that", "I take it back",
    "Cancel that change", "Forget I said that", "I’d rather think it over", "Not until tomorrow",
    "Unless you need it", "Only if the sound is bad", "We haven't decided", "Never mind",
    "But I need to check", "Maybe next week instead", "Nothing is final", "No, leave it",
])  # fmt: skip
def test_a_doubt_stops_the_whole_message(it, words):  # noqa: F811
    got = it.ask(f"No music. Leave out part 5. {words}.")
    assert not it.ops() and f"“{words}”" in got["text"] and got["text"].count(".") == 1


@pytest.mark.parametrize("subject", ["the city", "my father", "the snow", "the institute", "the models"])
@pytest.mark.parametrize("verb", ["cut", "left out", "removed", "dropped"])
def test_a_refusal_is_never_a_cut(it, subject, verb, monkeypatch):  # noqa: F811
    reads(monkeypatch, {"changes": [change(1, "leave_out", [12])]})
    words = f"I don't want {subject} {verb}"
    got = it.ask(f"Make it 2 minutes. {words}.")
    assert not it.ops() and f"“{words}”" in got["text"]


@pytest.mark.parametrize("ending", [
    ", scratch that", ", actually don't", ", maybe", ", I guess", ", or something",
    ". Wait", ". No music", ". Bring back the city", ". Don't zoom", ". Unless it's taken",
    ", sorry", ", forget it", ", hold on", ", cancel", ", undo", ", not yet", ", if possible",
    ", rather than Winter", ", but ask first", ", instead",
])  # fmt: skip
def test_uncertain_title_needs_quotes(it, ending):  # noqa: F811
    got = it.ask(f"Call it First Frost{ending}.")
    assert not it.entries().get("title") and "quotation marks" in got["text"]


@pytest.mark.parametrize("seconds", range(75, 95))
def test_a_new_floor_replaces_a_lower_goal(it, seconds):  # noqa: F811
    it.ask(f"Make it about {seconds} seconds")
    low = seconds + 5
    got = it.ask(f"At least {low} seconds")
    assert "dropped" in got["text"] and str(seconds) in got["text"]
    assert low <= it.view()["seconds"] < low + 25
    over(it, "a", left=())
    assert low <= it.view()["seconds"] < low + 25


@pytest.mark.parametrize("seconds", range(170, 190))
def test_a_range_and_a_goal_at_its_end(it, seconds):  # noqa: F811
    it.ask(f"Between 120 and {seconds} seconds")
    it.ask(f"Make it about {seconds} seconds")
    assert seconds - 25 <= it.view()["seconds"] <= seconds
    over(it, "a", left=())
    assert seconds - 25 <= it.view()["seconds"] <= seconds


@pytest.mark.parametrize("start", range(3, 8))
@pytest.mark.parametrize("count", range(3, 7))
def test_word_choices_survive_hiding_the_part(it, start, count):  # noqa: F811
    words = interview.SAID[11][1].split()[:-1]
    out, back = " ".join(words[start:]), " ".join(words[start : start + count])
    it.ask(f"Leave out ‘{out}’")
    it.ask(f"Bring back ‘{back}’")
    expected = " ".join(words[: start + count])
    assert next(p["text"] for p in it.view()["parts"] if p["title"] == FATHER) == expected
    it.ask("Leave out my father")
    over(it, "a", left=())
    assert FATHER not in it.titles()
    it.ask("Bring back my father")
    assert next(p["text"] for p in it.view()["parts"] if p["title"] == FATHER) == expected


def test_removing_a_part_by_hand_keeps_its_restored_words_hidden(it):  # noqa: F811
    it.ask("Leave out ‘of the first frost and I still write in the same book’")
    it.ask("Bring back ‘of the first frost’")
    it.by_hand("Remove", **{f"beats/{it.id(FATHER)}/keep": {"keep": False}})
    for op, left in (("a", ()), ("b", (0,))):
        over(it, op, left=left)
        assert FATHER not in it.titles()
    it.ask("Bring back my father")
    assert next(p["text"] for p in it.view()["parts"] if p["title"] == FATHER).endswith("first frost")


def test_a_join_cannot_undo_a_manual_removal(it):  # noqa: F811
    it.ask("Leave out ‘of the first frost and I still write in the same book’")
    it.ask("Bring back ‘of the first frost’")
    it.by_hand("Remove", **{f"beats/{it.id(FATHER)}/keep": {"keep": False}})
    before = it.view()["parts"]
    with pytest.raises(wish.RushesError, match="removed"):
        over(it, "a", left=(), together=2)
    assert it.view()["parts"] == before


QUESTION_AND_ANSWER = "How would anyone know that a year is the hottest? You take the readings"


@pytest.mark.parametrize("start", [None, "year"])
def test_a_join_cannot_cut_a_part_restored_by_hand(it, start):  # noqa: F811
    if start:
        steer.change(it.take, it.run, it.prof, [{"do": "start_at", "part": it.id(QUESTION), "word": start}])
    it.ask(f"Leave out ‘{QUESTION_AND_ANSWER}’.")
    steer.change(it.take, it.run, it.prof, [{"do": "bring_back", "part": it.id(QUESTION)}])
    before = it.view()["parts"]
    with pytest.raises(wish.RushesError, match="words"):
        over(it, "a", left=(), together=2)
    assert it.view()["parts"] == before


def test_a_manual_restore_keeps_the_word_cut_in_the_next_part(it):  # noqa: F811
    it.ask(f"Leave out ‘{QUESTION_AND_ANSWER}’.")
    steer.change(it.take, it.run, it.prof, [{"do": "bring_back", "part": it.id(QUESTION)}])
    (cut,) = wish.asked(it.take, it.run, it.prof.name)
    assert "How would" not in cut["text"] and "You take the readings" in cut["text"]
    over(it, "a", left=())
    spoken = {p["title"]: p["text"] for p in it.view()["parts"]}
    assert spoken[QUESTION].startswith("How would anyone") and spoken["Thousands of stations"].startswith("of thousands")


@pytest.mark.parametrize("word", ["thousands", "readings", "compare"])
def test_a_manual_restore_and_trim_replace_both_ends_of_a_cut(it, word):  # noqa: F811
    it.ask(f"Leave out ‘{QUESTION_AND_ANSWER}’.")
    steer.change(
        it.take,
        it.run,
        it.prof,
        [
            {"do": "start_at", "part": it.id("Thousands of stations"), "word": word},
            {"do": "bring_back", "part": it.id(QUESTION)},
        ],
    )
    over(it, "a", left=())
    spoken = {p["title"]: p["text"] for p in it.view()["parts"]}
    assert spoken[QUESTION].startswith("How would anyone") and spoken["Thousands of stations"].startswith(word)
    assert not wish.asked(it.take, it.run, it.prof.name)


def test_a_join_cannot_undo_a_manual_trim(it):  # noqa: F811
    it.ask("Leave out ‘of the first frost and I still write in the same book’")
    steer.change(it.take, it.run, it.prof, [{"do": "end_at", "part": it.id(FATHER), "word": "frost"}])
    before = it.view()["parts"]
    with pytest.raises(wish.RushesError, match="removed"):
        over(it, "a", left=(), together=2)
    assert it.view()["parts"] == before


def test_a_trim_cannot_swallow_the_kept_words_of_the_next_part(it):  # noqa: F811
    it.ask("Leave out ‘and the newspapers wrote that the warming was over. One cold month in one country’")
    steer.change(it.take, it.run, it.prof, [{"do": "end_at", "part": it.id(SNOW), "word": "newspapers"}])
    before = it.view()["parts"]
    with pytest.raises(wish.RushesError, match="trim"):
        over(it, "a", left=(), together=2)
    assert it.view()["parts"] == before


@pytest.mark.parametrize("repeat", [False, True])
@pytest.mark.parametrize("side,word", [("end", "newspapers"), ("start", "May")])
def test_a_manual_trim_replaces_the_cut_at_that_end(it, side, word, repeat):  # noqa: F811
    line = "and the newspapers wrote that the warming was over" if side == "end" else "We had snow in May that"
    it.ask(f"Leave out ‘{line}’")
    if repeat:
        it.ask(f"Leave out ‘{line}’")
    key = it.id(SNOW)
    t = steer.Table(it.take, it.run, it.prof)
    first, last = t.phrase(t.part(key), word)
    edge = {"t1": last[2]} if side == "end" else {"t0": first[1]}
    it.by_hand("Trim", **{f"beats/{key}/{side}": edge})
    for op, left in (("a", ()), ("b", (0,))):
        over(it, op, left=left)
        assert it.entries()[f"beats/{key}/{side}"] == edge


@pytest.mark.parametrize("word", ["newspapers", "over"])
def test_a_manual_trim_keeps_the_cut_in_the_next_part(it, word):  # noqa: F811
    out = "and the newspapers wrote that the warming was over. " + interview.SAID[15][1]
    it.ask(f"Leave out ‘{out}’")
    key = it.id(SNOW)
    t = steer.Table(it.take, it.run, it.prof)
    _, last = t.phrase(t.part(key), word)
    it.by_hand("Trim", **{f"beats/{key}/end": {"t1": last[2]}})
    for op, left in (("a", ()), ("b", (0,))):
        over(it, op, left=left)
        assert next(p["text"] for p in it.view()["parts"] if p["title"] == SNOW).rstrip(".").endswith(word)
        assert "One cold month" not in it.titles()


@pytest.mark.parametrize("whole,word", [(False, "cold"), (True, "country")])
def test_trimming_the_start_preserves_the_cut_in_the_part_before_it(it, whole, word):  # noqa: F811
    start = "We had snow in May that year " if whole else ""
    it.ask(f"Leave out ‘{start}and the newspapers wrote that the warming was over. One cold month in one country’")
    key = it.id("One cold month")
    t = steer.Table(it.take, it.run, it.prof)
    first, _ = t.phrase(t.part(key), word)
    it.by_hand("Trim", **{f"beats/{key}/start": {"t0": first[1]}})
    over(it, "a", left=())
    assert next(p["text"] for p in it.view()["parts"] if p["id"] == key).startswith(word)
    assert "newspapers" not in " ".join(p["text"] for p in it.view()["parts"])
    assert (SNOW in it.titles()) != whole


def test_manual_trims_at_both_ends_replace_the_whole_word_cut(it):  # noqa: F811
    it.ask("Leave out ‘and the newspapers wrote that the warming was over. One cold month in one country’")
    steer.change(
        it.take,
        it.run,
        it.prof,
        [
            {"do": "end_at", "part": it.id(SNOW), "word": "newspapers"},
            {"do": "start_at", "part": it.id("One cold month"), "word": "country"},
        ],
    )
    assert not wish.asked(it.take, it.run, it.prof.name)
    over(it, "a", left=())
    assert "newspapers country says" in " ".join(p["text"] for p in it.view()["parts"])


@pytest.mark.parametrize("cut,keep", [
    ("part 5", "Don’t cut"), ("parts 4 to 6", "Don’t cut"), ("‘You take the readings of thousands of stations’", "Don’t cut"),
    ("part 5", "Include"), ("parts 4 to 6", "Put in"), ("part 5", "Bring back"),
])  # fmt: skip
def test_kept_words_cannot_be_cut_in_the_same_request(it, cut, keep):  # noqa: F811
    before = it.view()["parts"]
    got = it.ask(f"Leave out {cut}. {keep} ‘the readings of thousands of stations’.")
    assert not got["ops"] and got["left"] and it.view()["parts"] == before
    assert "I changed nothing" in got["text"] and got["text"].count(".") == 1


@pytest.mark.parametrize(
    "text",
    [
        f"Keep part 4. Leave out ‘{QUESTION_AND_ANSWER}’.",
        f"Leave out ‘{QUESTION_AND_ANSWER}’. Keep part 4.",
        f"Leave out part 5. Include ‘{QUESTION_AND_ANSWER}’.",
        f"Keep ‘{QUESTION_AND_ANSWER}’. Drop part 5.",
    ],
)
def test_a_conflict_in_any_part_of_a_quote_leaves_it_whole(it, text):  # noqa: F811
    before = it.view()["parts"]
    got = it.ask(text)
    assert not got["ops"] and got["left"] and it.view()["parts"] == before
    assert "I changed nothing" in got["text"] and got["text"].count(".") == 1


def test_a_cut_cannot_take_all_the_words_left_in_a_kept_part(it):  # noqa: F811
    steer.change(it.take, it.run, it.prof, [{"do": "start_at", "part": it.id(QUESTION), "word": "year"}])
    before = it.view()["parts"]
    got = it.ask("Keep part 4. Leave out ‘year is the hottest? You take the readings’.")
    assert not got["ops"] and got["left"] and it.view()["parts"] == before


def test_bringing_back_a_quote_restores_the_words_in_both_parts(it):  # noqa: F811
    before = [p["text"] for p in it.view()["parts"]]
    it.ask(f"Leave out ‘{QUESTION_AND_ANSWER}’.")
    got = it.ask(f"Include ‘{QUESTION_AND_ANSWER}’.")
    assert not got["left"] and [p["text"] for p in it.view()["parts"]] == before
    over(it, "a", left=())
    assert QUESTION_AND_ANSWER in " ".join(p["text"] for p in it.view()["parts"])


def test_bringing_back_words_cannot_fill_a_gap(it):  # noqa: F811
    it.ask("Leave out ‘of the first frost and I still write in the same book’")
    before = it.view()["parts"]
    got = it.ask("Bring back ‘I still write’")
    assert not got["ops"] and it.view()["parts"] == before and "other words" in got["text"]


@pytest.mark.parametrize("adjust,goal", [("Add another 30 seconds", 150), ("Cut 20 seconds", 100), ("Make it half as long", 60)])
def test_a_difference_after_a_goal_uses_that_goal(it, adjust, goal):  # noqa: F811
    it.ask(f"Make it two minutes. {adjust}.")
    assert abs(it.view()["seconds"] - goal) < 15
    assert [w["seconds"] for w in wish.asked(it.take, it.run, it.prof.name)] == [goal]
    over(it, "a", left=())
    assert abs(it.view()["seconds"] - goal) < 15


@pytest.mark.parametrize(
    "adjust,goal",
    [("Add another 30 seconds", 150), ("Cut 20 seconds", 100), ("Make it half as long", 60), ("Add another minute", 180)],
)
@pytest.mark.parametrize("limit", ["At least {low} seconds", "At most 3 minutes", "Between 45 and 180 seconds"])
def test_a_limit_does_not_change_what_an_adjustment_is_based_on(it, adjust, goal, limit):  # noqa: F811
    it.ask(f"Make it two minutes. {adjust}. {limit.format(low=goal - 30)}.")
    for op in ("", "a"):
        if op:
            over(it, op, left=())
        asked = wish.asked(it.take, it.run, it.prof.name)
        assert [w["seconds"] for w in asked if not w.keys() & {"side", "within"}] == [goal]
        assert len(asked) == 2 and abs(it.view()["seconds"] - goal) < 15


@pytest.mark.parametrize("say", ["Call it ‘First Frost’", "Start with part 3", "No music"])
def test_a_manual_change_of_length_allows_unrelated_edits(it, say):  # noqa: F811
    it.ask("At most 2 minutes")
    it.by_hand("Bring back", **{f"beats/{it.id(CITY)}/keep": {"keep": True}})
    before = it.view()["seconds"]
    assert before > 120
    got = it.ask(say)
    assert got["ops"] and not got["left"] and it.view()["seconds"] == pytest.approx(before)


def test_a_later_request_cannot_break_a_limit(it):  # noqa: F811
    it.ask("No longer than 2 minutes")
    before = it.view()["parts"]
    got = it.ask("Bring back the snow and the city")
    assert not got["ops"] and it.view()["parts"] == before and "limit" in got["text"]


def test_a_range_does_not_replace_a_goal_inside_it(it):  # noqa: F811
    from rushes.storyboard import propose  # noqa: PLC0415

    it.ask("Make it about 130 seconds")
    it.ask("Between 2 and 3 minutes")
    asked = wish.asked(it.take, it.run, it.prof.name)
    assert propose.length_asked(asked, 0, 288) == 130


@pytest.mark.parametrize("line", ["", "My father kept a diary of the last frost and I still write in the same book"])
def test_a_model_cannot_expand_quoted_words_to_the_whole_part(it, monkeypatch, line):  # noqa: F811
    asked = reads(monkeypatch, {"changes": [change(1, "leave_out", [11], line=line)]})
    before = it.view()["parts"]
    got = it.ask("Please lose the bit saying “of the first frost” from the diary story")
    assert asked and not got["ops"] and it.view()["parts"] == before


@pytest.mark.parametrize("word", ["a", "the", "of", "of the", "the first", "first"])
def test_repeated_words_do_not_identify_one_stretch(it, word):  # noqa: F811
    it.ask("Leave out ‘of the first frost and I still write in the same book’")
    before = it.view()["parts"]
    got = it.ask(f"Bring back ‘{word}’")
    assert not got["ops"] and it.view()["parts"] == before


def test_moving_an_end_does_not_bring_back_cut_words(it):  # noqa: F811
    it.ask("Leave out ‘of the first frost and I still write in the same book’")
    before = it.view()["parts"]
    got = it.ask("End on “I still write in the same book”")
    assert not got["ops"] and it.view()["parts"] == before and "words" in got["text"]


def test_joined_parts_cannot_play_words_left_out(it):  # noqa: F811
    it.ask("Leave out ‘My father kept a diary of the first frost’")
    before = it.view()["parts"]
    with pytest.raises(wish.RushesError, match="words"):
        over(it, "a", left=(), together=2)
    assert it.view()["parts"] == before


def test_a_short_remainder_can_be_kept(it):  # noqa: F811
    it.ask("Leave out “kept a diary of the first frost and I still write in the same book” and keep my father")
    assert next(p["text"] for p in it.view()["parts"] if p["title"] == FATHER) == "My father"
    over(it, "a", left=())
    assert next(p["text"] for p in it.view()["parts"] if p["title"] == FATHER) == "My father"


def test_word_choices_in_one_message_are_kept_in_order(it):  # noqa: F811
    it.ask(
        "Leave out “of the first frost and I still write in the same book”. Bring back “of the first frost”. Leave out my father."
    )
    assert FATHER not in it.titles()
    over(it, "a", left=())
    it.ask("Bring back my father")
    assert next(p["text"] for p in it.view()["parts"] if p["title"] == FATHER) == "My father kept a diary of the first frost"


@pytest.mark.parametrize("request_text", ["Move part 3 before part 2", "Leave out part 3"])
def test_a_request_about_a_part_does_not_set_a_new_goal(it, request_text):  # noqa: F811
    it.ask("Make it about 120 seconds")
    it.ask(request_text)
    over(it, "a", left=())
    assert [w["seconds"] for w in wish.asked(it.take) if w["do"] == "length"] == [120]


def test_a_model_goal_respects_the_range(it, monkeypatch):  # noqa: F811
    it.ask("Between 2 and 3 minutes")
    reads(monkeypatch, {"changes": [change(1, "length", seconds=180)]})
    got = it.ask("Aim for the long end of that range")
    assert got["ops"] and "within your limit" in got["text"] and 150 <= it.view()["seconds"] <= 180
    over(it, "a", left=())
    assert 150 <= it.view()["seconds"] <= 180


def test_a_model_cuts_the_same_words_on_a_new_version(it, monkeypatch):  # noqa: F811
    out = "of the first frost and I still write in the same book"
    reads(monkeypatch, {"changes": [change(1, "leave_out", [11], line=out)]})
    got = it.ask(f"Please lose the bit saying “{out}” from the diary story")
    assert "Shortened" in got["text"]
    it.ask("Bring back “of the first frost”")
    over(it, "a", left=())
    assert next(p["text"] for p in it.view()["parts"] if p["title"] == FATHER) == "My father kept a diary of the first frost"


def test_a_new_proposal_gets_only_the_words_that_were_asked_for(it):  # noqa: F811
    from rushes.storyboard import propose

    it.ask("Leave out “of the first frost and I still write in the same book”")
    it.ask("Bring back “of the first frost”")
    said = propose._said_by(wish.asked(it.take, it.run, it.prof.name))
    assert "diary" not in said and said.endswith("Bring back “of the first frost”")


@pytest.mark.parametrize(
    "condition",
    [
        " when I give the word",
        " once we have permission",
        " provided it fits",
        " assuming the others agree",
        " depending on the audience",
        " until I tell you",
        ". I refuse to lose that line",
        ". Avoid cutting the last bit",
        ". On second thoughts, use the old name",
    ],
)
def test_conditions_and_refusals_are_not_part_of_a_title(it, condition):  # noqa: F811
    got = it.ask(f"Leave out part 5. Call it First Frost{condition}.")
    assert not it.ops() and "quotation marks" in got["text"]
