"""A change of the storyboard in plain words (#1034): what is understood, what is asked about, and what never happens."""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("starlette")

from rushes import conversation, edit_log, origin
from rushes.pipeline import Ctx
from rushes.serve import storyboard as page
from rushes.storyboard import steer, strategy, words

from . import storyboard_interview as interview
from .storyboard_look import profile


def build(root, monkeypatch, doc=None, raw=None):
    monkeypatch.setenv("RUSHES_SETTINGS", str(root / "settings.toml"))
    take, prof = interview.take(root, doc, raw), profile()
    run = take / "_rushes/talking-head"
    view = lambda: steer.view(take, run, prof)  # noqa: E731
    before = {}

    def say(text, **more):
        got = words.say(take, run, prof, text, before=before.get("again"), **more)
        before["again"] = got.get("again")
        return got

    def hand(say_, **entries):
        rows = [{"entry": k.replace("__", "/"), "to": v} for k, v in entries.items()]
        n = len(edit_log.load(take)["operations"])
        page.edit(page.Boards(), take, run, prof.name, {"operations": [{"op": f"hand{n}", "say": say_, "set": rows}]})

    def undo(op):
        page.edit(page.Boards(), take, run, prof.name, {"operations": [{"op": "back", "undo": op}]})

    return SimpleNamespace(
        take=take, run=run, prof=prof, view=view, say=say, hand=hand, undo=undo,
        titles=lambda: [p["title"] for p in view()["parts"]],
        id=lambda title: next(p["id"] for p in [*view()["parts"], *view()["left_out"]] if p["title"] == title),
        entries=lambda: edit_log.snapshot(take), ops=lambda: edit_log.load(take)["operations"],
    )  # fmt: skip


@pytest.fixture
def it(tmp_path, monkeypatch):
    return build(tmp_path, monkeypatch)


@pytest.fixture(scope="module")
def table(tmp_path_factory):
    """One storyboard that is only read."""
    with pytest.MonkeyPatch.context() as mp:
        got = build(tmp_path_factory.mktemp("words"), mp)
        yield steer.Table(got.take, got.run, got.prof)


def asks(table, text, selected=None):
    """What a message would change: the changes without what is said about them; [] when it changes nothing."""
    try:
        changes, _, bad = words.read(words.Reader(table, selected), text)
    except words.Unclear:
        return []
    names = {b["id"]: b["title"] for b in table.beats.values()}
    return [] if bad else [{k: names.get(v, v) for k, v in c.items()} for c, _ in changes]


# --------------------------------------------------------------------------------------------------- what is understood
OUT, BACK = "leave_out", "bring_back"
FIVE = "Thousands of stations"


@pytest.mark.parametrize(
    "text, want",
    [
        # by number
        *((t, [{"do": OUT, "part": FIVE}]) for t in (
            "Leave out part 5.", "Cut part 5", "Remove part five.", "Please drop part 5.", "Could you leave out part 5?",
            "Take out part 5 please.", "Get rid of part 5", "leave out the fifth part", "leave out the 5th part", "Skip part #5",
            "leave part 5 out", "Remove part 5. Thanks!", "Part 5 can go.", "ok, leave out scene 5", "Leave out part 5 now",
        )),
        ("leave out parts 3 to 5", [{"do": OUT, "part": p} for p in ("A warm record", "The hottest year", FIVE)]),
        ("leave out parts 3 and 5", [{"do": OUT, "part": p} for p in ("A warm record", FIVE)]),
        ("leave out part 3, 4 and 5", [{"do": OUT, "part": p} for p in ("A warm record", "The hottest year", FIVE)]),
        ("drop the first two parts", [{"do": OUT, "part": p} for p in ("The institute", "The first building")]),
        ("leave out the last part", [{"do": OUT, "part": "What I would like"}]),
        ("leave out everything after part 15", [{"do": OUT, "part": p} for p in ("Cooler than normal", "What I would like")]),
        # by name, and by what is said
        ("leave out my father", [{"do": OUT, "part": "My father"}]),
        ("cut the part about my father", [{"do": OUT, "part": "My father"}]),
        ("leave out the bit with the newspapers", [{"do": OUT, "part": "Snow in May"}]),
        ("remove “the average of thirty years”", [{"do": OUT, "part": "What a normal is"}]),
        ("leave out the satellites and the models", [{"do": OUT, "part": p} for p in ("The satellites", "The models")]),
        ("I don’t want the city in the video", [{"do": OUT, "part": "The city"}]),
        ("bring back the way home", [{"do": BACK, "part": "The way home"}]),
        ("put the way home back in", [{"do": BACK, "part": "The way home"}]),
        # its ends and its order
        *((t, [{"do": "open_with", "part": "My father", "text": t.rstrip(".")}]) for t in (
            "Start with my father.", "open with part 11", "put my father first", "move part 11 to the start", "My father should come first",
            "start with “My father kept a diary”",
        )),
        *((t, [{"do": "move", "part": "My father", "to": "last"}]) for t in (
            "End on my father", "finish with part 11", "put my father at the end", "move part 11 to the end", "my father should come last",
        )),
        ("move part 3 after part 5", [{"do": "move", "part": "A warm record", "after": FIVE}]),
        ("put my father before the models", [{"do": "move", "part": "My father", "before": "The models"}]),
        ("move part 5 to position 2", [{"do": "move", "part": FIVE, "after": "The institute"}]),
        ("move part 5 up", [{"do": "move", "part": FIVE, "after": "A warm record"}]),
        ("move part 5 two places later", []),
        ("move part 5 later by two places", [{"do": "move", "part": FIVE, "after": "The satellites"}]),
        ("swap parts 2 and 3", [{"do": "move", "part": "A warm record", "before": "The first building"}]),
        # the title
        *((t, [{"do": "title", "text": "First Frost"}]) for t in (
            "Call it First Frost.", 'Call it "First Frost".', "Title it “First Frost”", "Change the title to First Frost", "title: First Frost",
            "Please name it First Frost", 'Use "First Frost" as the title.',
        )),
        ("call it “Leave out part 5, and end on the city”", [{"do": "title", "text": "Leave out part 5, and end on the city"}]),
        # two at once
        ("leave out part 5 and end on my father", [{"do": "move", "part": "My father", "to": "last"}, {"do": OUT, "part": FIVE}]),
        ("call it First Frost and leave out part 5", [{"do": "title", "text": "First Frost"}, {"do": OUT, "part": FIVE}]),
    ],
)  # fmt: skip
def test_plain_requests(table, text, want):
    assert asks(table, text) == want


@pytest.mark.parametrize(
    "text, seconds",
    [
        *((t, 180) for t in (
            "make it 3 minutes", "Make it about three minutes long.", "a 3-minute version please", "cut it down to 3 minutes", "3 minutes",
            "shorten the video to 3:00", "I want it to be 180 seconds", "Make this about three minutes, not seven and a half.", "aim for 3 min",
        )),
        ("make it a minute and a half", 90), ("make it 1 min 30 s", 90), ("two and a half minutes", 150), ("make it 2,5 minutes", 150),
        ("cut 30 seconds", -30), ("make it 30 seconds shorter", -30), ("shorten it by a minute", -60), ("add 30 seconds", 30),
    ],
)  # fmt: skip
def test_lengths(table, text, seconds):
    (got,) = asks(table, text)
    total = sum(r["s"] for r in table.rows if r["keep"])
    assert got["do"] == "length" and got["seconds"] == pytest.approx(seconds if seconds > 60 else total + seconds)


def test_at_most_is_a_limit(table):
    for text in ("keep it under 4 minutes", "at most 4 minutes", "no longer than 4 minutes", "4 minutes max"):
        (got,) = asks(table, text)
        assert (got["seconds"], got["to"]) == (240, "most"), text


def test_this_is_the_selected_part(table):
    key = next(b["id"] for b in table.beats.values() if b["title"] == "The city")
    assert asks(table, "leave this out") == [] and asks(table, "move this earlier") == []
    assert asks(table, "leave this out", key) == [{"do": OUT, "part": "The city"}]
    assert asks(table, "remove this", key) == asks(table, "cut it", key) == [{"do": OUT, "part": "The city"}]
    assert asks(table, "move this earlier", key) == [{"do": "move", "part": "The city", "after": "Models and doubt"}]
    (got,) = asks(table, "make it 8 seconds", key)
    assert got["do"] == "end_at" and got["part"] == "The city"  # "it" is what is selected, never the whole video
    assert asks(table, "make it 3 minutes", key) == []
    assert asks(table, "make the video 3 minutes", key)[0]["do"] == "length"


# ------------------------------------------------------------------------------------------------- what changes nothing
@pytest.mark.parametrize(
    "text",
    """
Leave out part 5. Hold on, don’t.
Leave out part 5. Actually I love that bit.
Drop part 5. Sorry, wrong number.
Leave out part 5 if it repeats the intro.
Leave out part 5 unless it has the laugh.
Leave out part 5, but only the first word.
Leave out part 5 because of the noise and keep the rest quiet
Leave out part 99.
Leave out part 0
Leave out part -1
Leave out two parts
Leave out the city or my father
Leave out either part 5 or part 6
Leave out everything except the city
Leave out the satellites, not the models
Leave out the boring parts
Leave out the music
Leave out the word city in the title.
Remove the snow from the picture.
Don't leave out part 5.
Never cut the city.
Please don’t put the city back.
Bring back part 5
Bring back the city
Bring back part 5. Don’t put it back yet.
Make it 2 minutes. I don't want the city cut.
Make it 3 minutes if that keeps the story whole.
Make it 2 minutes. Actually, make it 3 minutes.
Make it 2 minutes and make it 3 minutes
Make it two minutes without cutting my father.
Make it 2 minutes per speaker.
Make it 0 seconds
It's too long
Call it First Frost, actually don't.
Call it First Frost. No, that sounds silly.
Call it First Frost if it's free.
Call it Winter, maybe.
Call it "Winter" or "Summer".
Call it something better
Call it "First Frost" for the preview only.
The title is too long
The title should be shorter
Change the title to German
Rename part 5 to Warm years
Start with part 5 of my other video.
Start with part 5 if you can hear her.
Don't start with part 4
I don't want to end on the city
End on part 5 — wait, can I see it first?
Move part 5 before part 2. No, I liked it before.
Move part 5 before part 2 in my notes.
Move part 5 after part 5
Move part 5 to position 40
Swap parts 2 and 2
Cut part 5 in half.
Cut part 5 into three pieces.
Cut part 5 a little tighter.
Cut the first 30 seconds
Leave out 3:00 to 4:00
Leave out part 5?
Should I leave out the satellites?
How do I make it shorter?
He wants to call it Winter.
My notes say make it 2 minutes.
I love how you open with the snow.
Is “Call it Winter” a good line?
Did we leave out part 5 by mistake?
Tell it more calmly
Make the music louder
Make the city a bit louder
Bigger captions
Undo that
Can you undo that and make it 2 minutes?
Scratch the idea of cutting my father.
order: 3, 1, 2
the
…
""".strip().splitlines(),
)
def test_what_is_taken_back_or_in_doubt_changes_nothing(table, text):
    assert asks(table, text) == []


def test_a_message_that_is_half_understood_changes_nothing_until_yes(it):
    titles = it.titles()
    got = it.say("Leave out part 5. Paint it blue.")
    assert got["status"] == "unchanged" and "“Leave out part 5”, but not “Paint it blue”" in got["text"]
    assert it.titles() == titles and not it.ops()
    got = it.say("yes")
    assert got["status"] == "applied" and FIVE not in it.titles() and len(it.titles()) == 16


def test_unclear_names_are_asked_about(it):
    got = it.say("leave out the readings")  # said in two parts
    assert "fits 2 parts" in got["text"] and "part 5" in got["text"] and "part 12" in got["text"] and not it.ops()
    assert it.say("12")["status"] == "applied"
    assert "The city" not in it.titles() and FIVE in it.titles()
    got = it.say("leave out the penguins")
    assert "no part about “the penguins”" in got["text"] and len(it.ops()) == 2
    assert it.say("no")["text"] == "All right. Nothing has changed." and len(it.ops()) == 2
    assert it.say("yes")["status"] == "unchanged"  # the question is over


def test_a_word_in_passing_is_asked_about(tmp_path, monkeypatch):
    said = [*interview.SAID]
    long = "We walked for hours along the river and past the mill and over the old bridge until we saw the whole valley with one tractor in it and nobody else around ."
    said[3] = ("A walk", long)
    it = build(tmp_path, monkeypatch, *interview.document(said))
    got = it.say("leave out the tractor")
    assert got["text"].startswith("Do you mean part 3, “A walk”? “the tractor” only turns up in it.") and not it.ops()
    assert it.say("yes")["status"] == "applied" and "A walk" not in it.titles()


def test_an_answer_to_an_old_question_is_refused(it):
    it.say("leave out the readings")
    it.hand("Removed", **{f"beats/{it.id('The institute')}/keep": {"keep": False}})
    got = it.say("12")
    assert "changed since I asked" in got["text"] and "Snow in May" in it.titles() and "The city" in it.titles()


def test_a_storyboard_that_moved_on_is_not_changed(it):
    seen = {"rev": steer.Table(it.take, it.run, it.prof).rev, "ops": 0}
    it.hand("Removed", **{f"beats/{it.id('The institute')}/keep": {"keep": False}})
    titles = it.titles()
    got = it.say("leave out part 5", seen=seen)
    assert "changed while you wrote" in got["text"] and it.titles() == titles
    assert it.say("leave out the city", seen=seen)["status"] == "applied"  # a name means the same part everywhere
    assert it.say("leave out part 5", seen={**seen, "ops": len(it.ops())})["status"] == "applied"


# ------------------------------------------------------------------------------------------------- what it does and says
def test_one_undo_takes_the_whole_request_back(it):
    titles, seconds = it.titles(), it.view()["seconds"]
    got = it.say("make it 3 minutes, call it First Frost, start with my father and end on the city")
    now = it.view()
    assert it.titles()[0] == "My father" and it.titles()[-1] == "The city" and now["title"] == "First Frost"
    assert 153 <= now["seconds"] <= 207 and len(it.titles()) < len(titles)
    for told in (
        "“First Frost”",
        "opens with part 11, “My father”",
        "ends with part 12, “The city”",
        "instead of 4:48",
        "I left out",
    ):
        assert told in got["text"], got["text"]
    it.undo(got["op"])
    assert it.titles() == titles and it.view()["seconds"] == seconds and it.view()["title"] != "First Frost"


def test_the_answer_says_what_it_could_not_do(it):
    got = it.say("make it 10 minutes")
    assert got["status"] == "unchanged" and "“The way home”" in got["text"] and not it.ops()
    assert "4:48 long already" in it.say("make it at most 5 minutes")["text"]


def test_a_length_leaves_alone_what_was_set_by_hand(it):
    mine = ["What a normal is", "The satellites", "Snow in May"]
    it.hand("Shortened", **{f"beats/{it.id(mine[0])}/camera": {"camera": "still"}})
    it.say(f"move {mine[1]} up")
    it.hand("Kept", **{f"beats/{it.id(mine[2])}/keep": {"keep": True}})
    got = it.say("make it 90 seconds")
    assert set(mine) <= set(it.titles()) and it.view()["seconds"] < 125
    assert "I left alone what was set by hand" in got["text"] and all(m in got["text"] for m in mine)


def test_what_the_person_left_out_stays_out_at_every_length(it):
    it.say("make it 2 minutes and leave out the city")
    assert "The city" not in it.titles()
    it.say("make it 3 minutes")
    it.say("make it 4 minutes")
    assert "The city" not in it.titles() and it.view()["seconds"] > 200
    it.say("bring back the city")
    it.say("make it 1 minute")
    assert "The city" in it.titles()  # brought back by name


def test_a_part_is_shortened_at_a_word(it):
    was = next(p for p in it.view()["parts"] if p["title"] == "The city")
    got = it.say("shorten the city to 9 seconds")
    now = next(p for p in it.view()["parts"] if p["title"] == "The city")
    assert now["seconds"] < was["seconds"] and abs(now["seconds"] - 9) < 2 and was["text"].startswith(now["text"])
    assert f"{now['seconds']:.1f} s now" in got["text"]
    assert "How long should it be" in it.say("shorten my father")["text"]
    it.say("end part 4 at “a year”")
    assert it.view()["parts"][3]["text"].endswith("a year")


def test_pictures_by_name(it, monkeypatch):
    real = page.Boards.pictures
    more = [
        {"file": n, "kind": "still", "seconds": 0.0, "of": "this take"} for n in ("river-map.png", "old-map.png", "garden.jpg")
    ]
    monkeypatch.setattr(page.Boards, "pictures", lambda self, *a: [*real(self, *a), *more])
    shows = lambda: [s["file"] for s in next(p for p in it.view()["parts"] if p["title"] == "The city")["pictures"]]  # noqa: E731
    assert "fits 2 pictures: river-map.png, old-map.png" in it.say("show the map on the city")["text"] and not shows()
    it.say("river-map.png")
    assert shows() == ["river-map.png"]
    got = it.say("swap the picture of part 12 for the garden")
    assert shows() == ["garden.jpg"] and "instead of river-map.png" in got["text"]
    assert "Which picture should part 12" in it.say("change the picture of part 12")["text"]
    it.say("remove the picture from part 12")
    assert not shows()


def test_the_order_it_was_filmed_in(it):
    titles = it.titles()
    it.say("swap parts 2 and 6")
    assert it.titles()[1] == titles[5] and it.titles()[5] == titles[1] and sorted(it.titles()) == sorted(titles)
    it.say("order: 3, 1, 2, " + ", ".join(map(str, range(4, 18))))
    assert it.titles()[:3] == [titles[2], titles[0], titles[5]]


# ------------------------------------------------------------------------------------------- in the conversation (#1034)
def talk(it, text, selected="board:", **more):
    return conversation.turn(Ctx(it.take, it.run, it.prof), "change", text, None, selected, None, **more)


def test_there_is_no_cut_yet_and_the_board_changes(it):
    """The sentence of the report: a storyboard of several minutes, and a wish for about three."""
    got = talk(it, "Make this about three minutes", selected=None)
    assert "no cut to edit" not in got["reply"]["text"] and got["reply"]["status"] == "applied" and got["next"] is None
    assert it.view()["seconds"] < 207 and it.ops()[-1]["by"] == origin.PERSON
    assert got["reply"]["op"] == it.ops()[-1]["op"]
    talk(it, "leave out the readings")
    talk(it, "the second one")
    assert "The city" not in it.titles() and FIVE in it.titles()
    saved = conversation.history(it.take)["messages"]
    assert [m["from"] for m in saved] == ["you", "rushes"] * 3 and saved[3]["again"]["text"] == "leave out {}"


def test_a_wish_for_the_cut_goes_to_the_cut(it):
    (it.run / "work/edl.json").write_text("{}")
    got = talk(it, "bigger captions")
    assert got["elsewhere"] and not (it.take / "thread.json").exists()
    assert talk(it, "leave out part 5")["reply"]["status"] == "applied"


def test_without_ai_the_answer_names_what_would_help(it):
    got = talk(it, "tell it more calmly")["reply"]
    assert got["status"] == "unchanged" and "That needs an AI service" in got["text"] and "leave parts out" in got["text"]


def test_an_answer_to_the_opening_question(it):
    got = talk(it, "How should it open? with my father", words="with my father")
    assert got["reply"]["status"] == "applied" and it.titles()[0] == "My father"


# ------------------------------------------------------------------------------- the first question, and make it again
LINE = "how would anyone know that a year is the hottest?"


def answer(it, text):
    steer.change(it.take, it.run, it.prof, [{"do": "answer", "question": "point", "text": text}])


@pytest.mark.parametrize("text", [LINE, "“How would anyone know that a year is the hottest?”", f"People should remember: {LINE}"])
def test_an_answer_that_names_a_line_opens_with_it(it, text):
    titles = it.titles()
    answer(it, text)
    assert it.titles() == ["The hottest year", *(t for t in titles if t != "The hottest year")]
    kept = it.entries()
    assert kept["brief"] == text and kept["strategy/point"]["words"] == text
    it.undo(it.ops()[-1]["op"])
    assert it.titles() == titles


def test_a_long_answer_is_kept_whole_and_another_one_takes_the_opening_back(it):
    titles = it.titles()
    answer(it, LINE)
    long = " ".join(["It matters to me that people hear how carefully this was measured, year after year, by hand."] * 6)
    answer(it, long)
    assert it.titles() == titles and it.entries()["strategy/point"]["words"] == long == it.entries()["brief"]
    decided = next(d for d in it.view()["decided"] if d["id"] == "point")
    assert decided["chosen"] == long


@pytest.mark.parametrize(
    "text", ["a year", "Not how anyone would know that a year is the hottest", f"I doubt it: {LINE}", "We had snow in May"]
)
def test_any_other_answer_leaves_the_opening(it, text):
    titles = it.titles()
    answer(it, text)
    assert it.titles() == titles


def test_an_opening_chosen_by_hand_stays(it):
    it.say("start with my father")
    answer(it, LINE)
    assert it.titles()[0] == "My father"


def test_make_again_follows_the_requests_made_so_far(it):
    from rushes.storyboard import fit_length, propose

    it.say("make it 2 minutes, leave out the city, end on my father and call it First Frost")
    assert fit_length.wanted(it.prof, True, it.take) == 120 and fit_length.wanted(it.prof, True) == 0
    raw = interview.look()
    from rushes.storyboard import board

    board.number_shots(raw)
    units = board.units_of(raw, it.prof)
    whole, fitted = (propose.rules_plan(raw, units, it.prof, take=t) for t in (None, it.take))
    by_n = {u["n"]: u for u in units}
    long, short = (fit_length.seconds(p, by_n) for p in (whole, fitted))
    assert long > 60 and long == pytest.approx(short, abs=1)  # shorter than asked: as long as there is
    it.say("make it 30 seconds")
    assert abs(fit_length.seconds(propose.rules_plan(raw, units, it.prof, take=it.take), by_n) - 30) < 6
    it.say("make it 2 minutes")
    # a new version in which more is told, and nothing of this is asked for yet
    doc, _ = interview.document(left=(0,))
    (it.run / "work/storyboard/proposal.json").write_text(json.dumps(doc))
    was = it.ops()
    steer.change(it.take, it.run, it.prof, [{"do": "use_newest"}])
    now = it.view()
    assert it.titles()[-1] == "My father" and "The city" not in it.titles() and now["title"] == "First Frost"
    assert 100 <= now["seconds"] <= 140
    it.undo(it.ops()[-1]["op"])
    assert (
        steer.Table(it.take, it.run, it.prof).rev != steer.Table(it.take, it.run, it.prof).newest
        and len(it.ops()) == len(was) + 2
    )
    assert strategy.decisions(*_parts(it))  # the answer still reads as the person's


def _parts(it):
    t = steer.Table(it.take, it.run, it.prof)
    return t.doc, t.said, t.history, it.prof


def test_an_agent_can_ask_for_a_length_and_an_opening(it):
    got = steer.change(it.take, it.run, it.prof, [{"do": "open_with", "part": 11}, {"do": "length", "seconds": 120}])
    assert it.titles()[0] == "My father" and abs(got["seconds"] - 120) < 20
    asked = {d["id"]: d["chosen"] for d in it.view()["decided"]}
    assert asked["length"] == "About 2:00"


# ------------------------------------------------------------------------------------- what an independent reader broke
def test_an_answer_belongs_to_the_question(it):
    """A length after "How long should it be?" is the part's, and "the second one" is the second of those that were named."""
    whole = it.titles()
    assert "How long should it be" in it.say("shorten my father")["text"]
    it.say("5 seconds")
    assert it.titles() == whole and next(p for p in it.view()["parts"] if p["title"] == "My father")["seconds"] < 7
    it.say("leave out the readings")
    assert "part 5" in it.say("2")["text"] and it.titles() == whole  # not one of the two
    it.say("leave out the readings")
    it.say("the second one")
    assert it.titles() == [t for t in whole if t != "The city"]
    it.say("bring back the city")
    it.say("leave out the readings")
    it.say("both, please")
    assert it.titles() == [t for t in whole if t not in ("The city", FIVE)]


@pytest.mark.parametrize(
    "answer, gone", [("the first one", FIVE), ("the last one", "The city"), ("no, 12", "The city"), ("Part 5!", FIVE)]
)
def test_short_answers(it, answer, gone):
    whole = it.titles()
    it.say("leave out the readings")
    it.say(answer)
    assert it.titles() == [t for t in whole if t != gone]


@pytest.mark.parametrize(
    "text",
    """
the title is really bad
the title is fine as it is
the title should be in German
the title should be about my father
change the title to lower case
set the title to bold white
rename it to match the file name
call it quits
call it whatever
call it in German
name it after my father
title: I have no idea yet
give me a minute
I need a minute
Just a minute
one second
1 sec please
take a minute
take 5 seconds
make it 1 second
make it 9:16
call it off
name it later
delete the numbers
end on my father and end on the city
start with my father and open with the city
move part 5 up and move part 5 down
make my father 9 seconds and make my father 6 seconds
open with part 5 and leave out part 5
I don't want just part 5
I don't want only part 5
remove the numbers
remove the light
cut the line
leave out the long part
start with the first
start with the last
leave out the first
cut the last
""".strip().splitlines(),
)
def test_remarks_and_contradictions_change_nothing(table, text):
    assert asks(table, text) == []


def test_a_title_is_kept_whole(it):
    for name in ("Apocalypse Now", "Everything Then"):
        it.say(f"call it {name}")
        assert it.view()["title"] == name
    assert "Should the title be “warm years”" in it.say("call it warm years")["text"]
    it.say("yes")
    assert it.view()["title"] == "warm years"


def test_the_whole_order_moves_what_was_moved_by_hand_and_stays_free_for_a_length(it):
    titles = it.titles()
    it.say("move part 5 to the end")
    it.say("swap parts 1 and 2")
    it.say("open with the city")
    assert "in the order you filmed them now" in it.say("put the parts in the order they were filmed")["text"]
    assert it.titles() == titles
    assert it.say("make it 2 minutes")["status"] == "applied" and it.view()["seconds"] < 150


def test_what_a_length_left_out_stays_out_when_the_person_says_so(it):
    it.say("make it 2 minutes")
    assert "The city" not in it.titles()
    assert "stays out" in it.say("leave out the city")["text"]
    it.say("make it 4 minutes")
    assert "The city" not in it.titles()


def test_a_long_storyboard(tmp_path, monkeypatch):
    said = [
        (f"Thing {n}", f"Here is the thing with the name {word} that we wanted to show ,and it is good .")
        for n, word in enumerate(["x"] * 60)
    ]
    it = build(tmp_path, monkeypatch, *interview.document(said, left=()))
    assert len(it.titles()) == 60
    it.say("order: 2, 1, " + ", ".join(map(str, range(3, 61))))
    assert it.titles()[:3] == ["Thing 1", "Thing 0", "Thing 2"]
    it.say("leave out everything after part 5")
    assert len(it.titles()) == 5


def test_shorter_means_shorter_than_what_was_shown(it):
    seen = {"rev": steer.Table(it.take, it.run, it.prof).rev, "ops": 0}
    it.say("make it shorter", seen=seen)
    now = it.titles()
    assert "changed while you wrote" in it.say("make it shorter", seen=seen)["text"] and it.titles() == now


def test_the_order_of_the_wishes_does_not_matter(it):
    it.say("leave out part 4 and swap parts 2 and 5")
    assert it.titles()[:4] == ["The institute", FIVE, "A warm record", "The first building"]
    got = it.say("leave out the satellites and make it 3 minutes")
    assert "set by hand: part 7" not in got["text"]


def test_a_number_without_end_is_no_length(it):
    assert it.say("make it " + "1" * 400 + " minutes")["status"] == "unchanged"


def test_a_length_leaves_alone_every_kind_of_change_by_hand(it):
    names = ["What a normal is", "The satellites", "Snow in May", "Models and doubt"]
    ids = [it.id(n) for n in names]
    part = {p["title"]: p for p in it.view()["parts"]}
    at = part[names[0]]["source"]
    it.hand("Shortened", **{f"beats/{ids[0]}/end": {"t1": at["to"] - 1}})
    at = part[names[1]]["source"]
    it.hand("Shortened", **{f"beats/{ids[1]}/start": {"t0": at["from"] + 1}})
    picture = {"kind": "clip", "file": "interview.mp4", "from": 0.0, "hold": 2.0}
    it.hand("Another picture", **{f"beats/{ids[2]}/seen": {"seen": picture}})
    ms = round(part[names[3]]["source"]["from"] * 1000)
    it.hand("Large words", **{f"beats/{ids[3]}/type@{ms}": {"type": {"words": 2, "text": "The models"}}})
    it.say("make it 90 seconds")
    assert set(names) <= set(it.titles()) and len(it.titles()) < 12


def test_the_server_refuses_a_number_from_an_older_storyboard(it):
    from .test_serve_api import AUTH, make_client

    client, url = make_client(it.take.parent), "/api/takes/interview/thread?profile=talking-head"
    client.headers.update(AUTH)
    seen = {"rev": steer.Table(it.take, it.run, it.prof).rev, "ops": 0}
    say = lambda text, **more: client.post(url, json={"text": text, "mode": "change", "id": "board:", "board": seen} | more)  # noqa: E731
    first = say("leave out part 1").json()["data"]
    assert first["reply"]["status"] == "applied" and first["run"] is None and it.ops()[-1]["by"] == "person"
    titles = it.titles()
    assert "changed while you wrote" in say("leave out part 1").json()["data"]["reply"]["text"] and it.titles() == titles
    assert say("leave out part 1", board={"rev": 3}).status_code == 400


# ------------------------------------------------------------------------------------------------------ the second round
def seconds_of_part(it, title):
    return next((p["seconds"] for p in it.view()["parts"] if p["title"] == title), None)


@pytest.mark.parametrize(
    "answer",
    [
        "make it 10 seconds",
        "it should be 10 seconds",
        "trim it to 10 seconds",
        "10 seconds",
        "“the first frost”",
        "the first frost",
    ],
)
def test_the_answer_to_how_long_is_about_that_part(it, answer):
    whole = it.titles()
    it.say("leave out part 5 and shorten my father")
    assert it.say(answer)["status"] == "applied"
    assert it.titles() == [t for t in whole if t != FIVE]  # the rest of the message is not forgotten, and nothing else goes
    assert seconds_of_part(it, "My father") < 14


@pytest.mark.parametrize("answer", ["much shorter", "shorter", "a bit shorter", "at most 12 seconds", "10 seconds video"])
def test_a_length_that_may_be_of_the_part_is_asked_about(it, answer):
    it.say("shorten my father")
    it.say(answer)
    assert not it.ops()


@pytest.mark.parametrize(
    "text",
    [
        "start part 3 with “summer” and make it 12 seconds",
        "move my father to the end and make it shorter",
        "open with the city and make it a bit shorter",
    ],
)
def test_it_after_a_part_is_asked_about(it, text):
    got = it.say(text)
    assert "the whole video, or" in got["text"] and got["again"]["options"][0] == "the video" and not it.ops()
    assert it.say("the video")["status"] == "applied"


def test_it_in_the_next_message_is_asked_about_too(it):
    it.say("shorten my father to 14 seconds")
    titles = it.titles()
    assert "the whole video, or part 11" in it.say("make it 12 seconds")["text"] and it.titles() == titles
    it.say("part 11")
    assert it.titles() == titles and seconds_of_part(it, "My father") < 13.5
    assert it.say("make it 3 minutes")["status"] == "applied"  # longer than the part: only the video can be meant


@pytest.mark.parametrize(
    "text", ["just half a minute", "this should take 2 minutes", "the title is Really Bad", "THE TITLE IS REALLY BAD"]
)
def test_more_remarks_change_nothing(table, text):
    assert asks(table, text) == []


def test_the_order_goes_before_what_is_moved(it):
    it.say("swap parts 1 and 2")
    it.say("start with my father and put everything in the order it was filmed")
    assert it.titles()[:2] == ["My father", "The institute"]
    it.say("bring back the way home and put everything in the order it was filmed")
    assert "The way home" in it.titles() and it.titles()[0] == "The institute"
    it.say("move part 5 to the end and put the parts in the order they were filmed")
    assert it.titles()[-1] == FIVE


def test_an_answer_keeps_the_rest_of_the_message(it):
    it.say("leave out part 5 and call it winter light")
    it.say("yes")
    assert FIVE not in it.titles() and it.view()["title"] == "winter light"
    it.say("leave out part 5 and make it 5 seconds")
    it.say("2 minutes")
    assert "What a normal is" not in it.titles() and it.view()["seconds"] < 140


@pytest.mark.parametrize("answer", ["“First Frost”", "First Frost"])
def test_the_title_is_the_answer(it, answer):
    it.say("the title is really bad")
    it.say(answer)
    assert it.view()["title"] == "First Frost"
    it.say("change the title")
    assert it.view()["title"] == "First Frost"


def test_more_answers(it, monkeypatch):
    whole = it.titles()
    it.say("leave out the penguins")
    assert "fits 2 parts" in it.say("the readings")["text"]
    it.say("the first one")
    assert it.titles() == [t for t in whole if t != FIVE]
    it.say("leave out the newspapers")
    it.say("no, that one")
    assert "Snow in May" in it.titles()
    it.say("leave out parts 2 and 99")
    it.say("9")
    assert len(it.titles()) == 16  # which one was meant is not known: nothing goes
    more = [{"file": n, "kind": "still", "seconds": 0.0, "of": "this take"} for n in ("river-map.png", "old-map.png")]
    real = page.Boards.pictures
    monkeypatch.setattr(page.Boards, "pictures", lambda self, *a: [*real(self, *a), *more])
    it.say("change the picture of the city to map")
    assert it.say("river-map.png")["status"] == "applied"


def test_a_word_in_passing_of_what_a_length_left_out(it):
    it.say("make it 2 minutes")
    assert "Snow in May" not in it.titles()
    assert "Do you mean “Snow in May”" in it.say("leave out the newspapers")["text"]
    assert "stays out" in it.say("yes")["text"]
    it.say("make it 4 minutes")
    assert "Snow in May" not in it.titles()


@pytest.mark.parametrize(
    "first, then",
    [
        ("shorten my father to 9 seconds", "make it 12 seconds"),
        ("shorten my father to 9 seconds", "it should be 12 seconds"),
        ("start part 3 with “summer”", "make it 12 seconds"),
        ("bring back the way home", "make it 10 seconds"),
        ("move my father up", "make it shorter"),
        ("move my father up", "12 seconds"),
        ("move my father up", "cut 5 seconds"),
        ("move my father up", "half as long"),
    ],
)
def test_it_after_any_change_of_one_part_is_asked_about(it, first, then):
    it.say(first)
    titles, ops = it.titles(), len(it.ops())
    it.say("undo that")  # not understood: what was talked about stays known
    got = it.say(then)
    assert "the whole video, or" in got["text"] and got["again"]["options"][0] == "the video" and len(it.ops()) == ops
    it.say(got["again"]["options"][1])
    assert it.titles() == titles
    if then in ("cut 5 seconds", "half as long"):
        assert len(it.ops()) == ops + 1


def test_nothing_is_asked_where_only_the_video_can_be_meant(it):
    assert it.say("leave out part 5 and cut 30 seconds")["status"] == "applied" and FIVE not in it.titles()
    it.say("move my father up")
    assert it.say("make it 3 minutes")["status"] == "applied"
    assert it.say("leave out part 2 and cut it in half")["status"] == "applied" and it.view()["seconds"] < 100


def test_it_beside_a_selected_part(it):
    city, titles = it.id("The city"), it.titles()
    for text in ("move my father to the end and make it 12 seconds", "shorten my father to 9 seconds and move it up"):
        got = it.say(text, selected=city)
        assert "The city" in got["text"] and "My father" in got["text"] and it.titles() == titles, got["text"]
    it.say("move this up and shorten my father", selected=city)
    it.say("9 seconds", selected=city)
    assert it.titles().index("The city") == titles.index("The city") - 1 and seconds_of_part(it, "My father") < 11


def test_an_answer_with_more_in_the_message(it):
    whole = it.titles()
    it.say("leave out the readings")
    it.say("12, and move my father up")
    assert "The city" not in it.titles() and it.titles().index("My father") == whole.index("My father") - 1
    it.say("shorten my father")
    it.say("9 seconds and leave out the snow")
    assert seconds_of_part(it, "My father") < 11 and "Snow in May" not in it.titles()
    it.say("make it 3 minutes and shorten the city")  # it is out
    it.say("shorten part 1 and make the video 2 minutes")
    it.say("what?")
    assert it.say("9 seconds")["status"] == "applied" and it.view()["seconds"] < 140


@pytest.mark.parametrize(
    "reply",
    ["Leave it as it is", "Forget it", "Undo", "Nah", "Thanks", "Fine", "Ok then", "Yes it should", "12", "Part 5", "Cut it"],
)
def test_a_reply_is_no_title(it, reply):
    it.say("call it winter light")
    it.say(reply)
    assert not it.view()["title"]


def test_what_comes_back_is_not_offered_before_it_is_there(it):
    got = it.say("bring back the way home and cut it to 12 seconds")
    assert got["again"]["options"] == ["the video"] and "bring it back first" in got["text"]


def test_a_share_of_a_part(it):
    whole = it.titles()
    it.say("shorten the city")
    it.say("half as long")
    assert it.titles() == whole and seconds_of_part(it, "The city") < 12
    before = seconds_of_part(it, "My father")
    it.say("make my father half as long")
    assert 0.35 * before < seconds_of_part(it, "My father") < 0.65 * before


def test_nearly_everything_goes_only_after_a_yes(it):
    whole = it.titles()
    assert "The whole video in 12 s?" in it.say("make it 12 seconds")["text"] and it.titles() == whole
    assert it.say("yes")["status"] == "applied" and len(it.titles()) < 4


@pytest.mark.parametrize(
    "chain",
    [
        ("the title is really bad", "Forget it", "ok"),
        ("leave out the newspapers", "leave it as it is", "ok, thanks"),
        ("Leave out part 5. Paint it blue.", "make the music louder", "ok"),
        ("make it 20 seconds", "paint it blue", "ok"),
        ("make it 20 seconds", "what?", "ok"),
        ("shorten my father", "skip it"),
        ("shorten my father", "drop that"),
        ("shorten my father", "the end"),
        ("shorten my father", "the opening"),
        ("the title is too long", "shorten it"),
        ("call it winter light", "make it shorter"),
        ("the title is too long", "shorten it", "“the video”"),
        ("leave out part 5 and call it winter light", "make it 3 minutes", "yes"),
    ],
)
def test_a_question_that_was_not_answered_does_nothing_later(it, chain):
    for text in chain:
        it.say(text)
    assert not it.ops()


def test_a_new_request_while_a_question_is_open(it):
    it.say("shorten my father")
    assert "part 12, “The city” is one sentence" in it.say("make the city shorter")["text"].replace("Part", "part")
    it.say("8 seconds")
    assert seconds_of_part(it, "The city") < 10 and len(it.titles()) == 17


def test_what_a_no_leaves_undone_is_said(it):
    it.say("leave out part 5 and call it winter light")
    got = it.say("no, and make it 3 minutes")
    assert got["status"] == "applied" and "I did not do the rest of the message before: “leave out part 5”" in got["text"]


def test_answers_say_what_is_so(it):
    assert "no number" not in it.say("shorten my father to 9 seconds and leave it out")["text"]
    assert "Name the one that should come back" in it.say("put it back")["text"]
    assert "How long should it be?" in it.say("make it 5 seconds")["text"]
    assert "gets no nearer to that" in it.say("cut 5 seconds")["text"]
    assert "nothing I left out for its length can come back" in it.say("make it 5 seconds longer")["text"]
    assert "has to be back first" in it.say("bring back the way home and put it first")["text"] and not it.ops()


def test_a_part_can_be_shortened_from_its_start(it):
    whole = it.titles()
    it.say("shorten my father")
    it.say("start it with “diary”")
    part = next(p for p in it.view()["parts"] if p["title"] == "My father")
    assert part["text"].startswith("diary") and it.titles() == whole


def test_two_questions_in_one_message(it):
    it.say("leave out the penguins and shorten my father")
    assert "How long should it be" in it.say("the city")["text"]
    it.say("9 seconds")
    assert "The city" not in it.titles() and seconds_of_part(it, "My father") < 11


def test_make_again_without_and_with_a_service_is_told_the_length(it, monkeypatch):
    """What is made anew asks the edit log itself: nobody hands the length on."""
    from rushes.storyboard import propose

    it.say("make it 30 seconds")
    look = interview.look()
    monkeypatch.setattr("rushes.storyboard.read.give_roles", lambda rows: None)
    monkeypatch.setattr(propose, "library", lambda ctx: [])
    maker = propose.Maker(it.take, it.prof, it.take / "new", lambda kind, **d: None, 1)
    _, _, story, doc = maker.sketch(look)
    assert story.target() == 30 and "about 30 s" in story.brief()
    assert abs(sum(b["plays"]["s"] for b in doc["beats"]) - 30) < 6
    it.undo(it.ops()[-1]["op"])
    _, _, story, doc = maker.sketch(interview.look())
    assert story.target() == 0 and sum(b["plays"]["s"] for b in doc["beats"]) > 60


def test_numbers_shown_on_a_part_are_set_by_hand(it):
    from rushes.storyboard import numbers

    t = steer.Table(it.take, it.run, it.prof)
    key = it.id("The city")
    at = t.beats[key]["at"]
    entry = f"scenes/{at['file']}@{round((at['t0'] + 1) * 1000)}"
    row = {"file": at["file"], "t": at["t0"] + 1, "until": at["t0"] + 4, "scene": {"data": {}}}
    op = {
        "schema": edit_log.SCHEMA,
        "op": "chart",
        "by": "person",
        "at": "2026-01-01T00:00:00Z",
        "set": [{"entry": entry, "to": row}],
    }
    s = strategy.Sheet(t.doc, t.said, {"start": {}, "operations": [op]})
    assert numbers.of_part(s.entries, t.beats[key])
    assert s.touched_by_hand(key) and not s.touched_by_hand(it.id("My father"))
    assert key in strategy.stays(s)
