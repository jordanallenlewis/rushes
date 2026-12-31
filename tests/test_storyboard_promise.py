"""Promise, opening and title: what may open a video, and what may be written over it."""

import pytest

from rushes.storyboard import board, promise, review
from tests.storyboard_look import TEXT, shot, spoken
from tests.test_storyboard_propose import by_kind, last, open_on, story, understood

WALK = [
    "Sorry for the wind on this microphone .",
    "We are walking round the fence instead , past the old crane .",
    "This is where the slipway was .",
    "Nobody thought it would float again .",
    "The hull was eleven years under water and it is still made of oak .",
    "And that is why I bought it .",
    "Tomorrow we go and see the harbour .",
    "And then we paint the deck with my brother .",
]


def test_a_line_that_leans_on_another_is_no_opening(tmp_path):
    for text in (
        "It was the tallest.",
        "But the gate is shut.",
        "Because we had to.",
        "That is why I came.",
        "They left.",
        "The other reason is my brother.",
        "We also sail.",
    ):
        assert promise.leans(text), text
    for text in ("The gate is shut.", "And so we have already lost two boats.", "Nobody came."):
        assert promise.leans(text) is None, text
    st, plan = story(tmp_path, spoken(WALK))
    ways = promise.ways(st, plan, 99.0)
    assert ways[1]["how"] == "as it is" and not {n for n, u in st.by_n.items() if u["text"].startswith("And that")} & set(ways)


def test_a_clause_opens_only_when_its_missing_front_turns_nothing_round():
    def by(a, b):
        return {1: {"text": a, "first": True}, 2: {"text": b, "first": False}}

    assert promise.stands(by("It isn't cheap, but we did find", "the engine my father built."), 2)
    assert not promise.stands(by("I really do not think", "the bridge is safe."), 2)
    assert not promise.stands(by("We drove all night", "because the harbour was closing."), 2)


def test_a_line_the_voice_runs_straight_into_is_no_opening(tmp_path):
    st, plan = story(tmp_path)
    n = next(k for k, way in promise.ways(st, plan, 100.0).items() if way["how"] != "as it is")
    st.by_n[n]["no_start"] = [0, 1, 2, 3]
    assert n not in promise.ways(st, plan, 100.0)


def test_an_answer_does_not_open_before_its_question(tmp_path):
    st, plan = story(tmp_path, spoken(["Welcome to the park .", "What stood here ?", "The tallest tower stood here .", TEXT[3]]))
    assert 3 not in promise.ways(st, plan, 99.0) and 2 in promise.ways(st, plan, 99.0)


def test_a_later_line_plays_first_and_again_in_its_place(tmp_path, monkeypatch):
    st, plan = story(tmp_path, spoken(WALK))
    n = next(k for k, u in st.by_n.items() if u["text"].startswith("The hull"))
    line = [k for k, u in st.by_n.items() if u["sentence"] == st.by_n[n]["sentence"]]
    by_kind(monkeypatch, opening=open_on(st, n), story=understood(ending=last(st), point="The hull is oak."),
            promise={"finds": [{"part": n, "what": "The hull was eleven years under water."}], "best": 1})  # fmt: skip
    new = st.settle(st.understand(plan))
    doc = board.lay_out(st.look, st.units, new, st.prof)
    first, rest = doc["beats"][0], [k for b in doc["beats"][1:] for k in b["units"]]
    assert first["again"] and first["units"] == line and "again" in first["why"] and doc["opening"] == n
    assert set(line) <= set(rest) and rest == sorted(rest) and rest[0] == 1
    assert len({b["id"] for b in doc["beats"]}) == len(doc["beats"]) and first["next"]["why"] == "back to the beginning"
    assert not [b for b in doc["left_out"] if set(b["units"]) & set(line)]
    assert not [f for f in review.faults(st, new) if f["check"] == "repeats"]
    assert "again" not in "".join(st.parts_text(st.units).split("\n")[-1:]) and st.parts_text(st.units).count("The hull was") == 1


def test_a_loose_line_moves_and_is_not_said_twice(tmp_path):
    st, plan = story(tmp_path, spoken([*WALK[:4], WALK[4], WALK[6]]))
    n = next(k for k, u in st.by_n.items() if u["text"].startswith("The hull"))
    way = promise.ways(st, plan, 3.0)[n]
    promise.open_with(st, plan, way)
    said = [k for g in board.group(st.by_n, st.settle(plan)) for k in g]
    assert way["how"] == "move" and said[0] == n and said.count(n) == 1 and sorted(said) == sorted(st.by_n)


def test_a_chapter_does_not_begin_at_the_copy(tmp_path):
    st, plan = story(tmp_path, spoken(WALK))
    way = next(w for w in promise.ways(st, plan, 0.0).values() if w["how"] == "again")
    promise.open_with(st, plan, way)
    plan.chapters[way["first"]] = "The hull"
    doc = board.lay_out(st.look, st.units, st.settle(plan), st.prof)
    assert [c["title"] for c in doc["chapters"]] == ["The hull"] and doc["beats"][0]["id"] != doc["chapters"][0]["beat"]


@pytest.mark.parametrize("wins", [True, False])
def test_a_later_line_must_win_again_to_go_first(tmp_path, monkeypatch, wins):
    st, plan = story(tmp_path, spoken(WALK))
    n = next(k for k, u in st.by_n.items() if u["text"].startswith("The hull"))
    judge = lambda r: {"difference": "d", "better": "1" if ('1: "The hull' in r["user"]) == wins else "2"}  # noqa: E731
    asked = by_kind(monkeypatch, opening=open_on(st, n), story=understood(ending=last(st)), **{"opening again": judge})
    first = st.by_n[board.group(st.by_n, st.understand(plan))[0][0]]
    assert (first.get("again") == n) == wins and len([r for r in asked if "again" in r["label"]]) == (1 if wins else 2)


def test_a_long_sentence_opens_with_its_first_statement(tmp_path):
    long = "The twelve pumps of this old ship do not run at the same speed yet , and we expect to find twelve wet cabins in the morning because nobody has closed the valves so far ."
    st, plan = story(tmp_path, spoken([*WALK, long, TEXT[4]]))
    n = next(k for k, u in st.by_n.items() if u["text"].startswith("The twelve"))
    way = promise.ways(st, plan, 0.0)[n]
    assert way["how"] == "again" and way["units"] == [n] and not st.by_n[n]["last"]
    promise.open_with(st, plan, way)
    assert not [f for f in review.faults(st, st.settle(plan)) if f["check"] in ("opening", "order", "truth")]


def test_the_opening_is_never_cut_away(tmp_path, monkeypatch):
    st, plan = story(tmp_path)
    by_kind(monkeypatch, opening=open_on(st, 2), story=understood(ending=last(st), cut=[{"first": 1, "last": 2, "why": "slow"}]))
    assert board.group(st.by_n, st.understand(plan))[0][0] == 2


def test_no_clear_answer_changes_nothing(tmp_path, monkeypatch):
    st, plan = story(tmp_path)
    by_kind(monkeypatch, opening=None, title=None, story=understood(ending=last(st)))
    new = st.understand(plan)
    assert board.group(st.by_n, new)[0][0] == 1 and new.title == ""
    assert board.show(board.lay_out(st.look, st.units, new, st.prof)).startswith("Storyboard of take")


@pytest.mark.parametrize("bad", ["The next job on the list is", "It took us two summers to get it", "And nobody came", "Boats"])
def test_a_piece_of_speech_is_no_title(tmp_path, monkeypatch, bad):
    st, plan = story(
        tmp_path, spoken([*WALK, TEXT[2], "The next job on the list is paint .", "And nobody came to see the boats ."])
    )
    assert promise.title_problem(st, bad)
    asked = by_kind(monkeypatch, title=lambda r: {"titles": ["Eleven years under water" if "turned down" in r["user"] else bad], "best": 1},
                    story=understood(ending=last(st)))  # fmt: skip
    assert st.understand(plan).title == "Eleven years under water"
    assert len([r for r in asked if r["label"].endswith("title")]) >= 2


def test_a_superlative_keeps_its_exception(tmp_path):
    st, _ = story(tmp_path, spoken(["They had the biggest crane in the country , apart from the one in the capital .", TEXT[0]]))
    assert promise.title_problem(st, "The biggest crane in the country")
    assert promise.title_problem(st, "Almost the biggest crane in the country") is None
    assert promise.title_problem(st, "The biggest crane outside the capital") is None
    assert promise.overclaims("It landed exactly there", st.units) and promise.overclaims("The oldest crane", st.units)
    assert promise.card_problem("biggest crane", st.units[0]["text"] + " apart from one") and not promise.card_problem(
        "the crane", ""
    )


def test_a_thumbnail_is_a_still_of_the_light_read(tmp_path, monkeypatch):
    look = spoken()
    end = look["files"][0]["duration"]
    look["files"][0]["shots"] = [shot(0.0, end, still="one.jpg", still_t=1.25)]
    for n, idea in ((1, "The boat, big, with the sky left empty."), (99, "")):
        st, plan = story(tmp_path, look)
        by_kind(monkeypatch, story=understood(ending=last(st)),
                title={"titles": ["Eleven years under water"], "best": 1, "thumbnail": {"shot": n, "idea": "The boat, big, with the sky left empty."}})  # fmt: skip
        doc = board.lay_out(look, st.units, st.understand(plan), st.prof)
        assert doc["thumbnail"] == {"shot": 1, "file": "talk.mp4", "time": 1.25, "idea": idea}


def test_a_thumbnail_comes_from_a_recording_its_step_uses():
    """The step makes it of the recording that speaks, never of what is laid over it (#1326)."""
    row = lambda role, **k: {"file": f"{role}.mp4", "role": role, "still": "a.jpg", "still_t": 1.0, "empty": False, **k}  # noqa: E731
    shots = {1: row("footage"), 2: row("talk"), 3: row("still"), 4: row("talk", still_t=None)}
    assert set(board.stills(shots)) == {2}
    assert set(board.stills({k: shots[k] for k in (1, 3)})) == {1}, "nobody speaks: the footage itself"
    plan = board.Plan()
    plan.thumbnail = {"shot": 1, "idea": "The lake"}
    assert board._thumbnail(plan, shots, [], {})["file"] == "talk.mp4"


def test_a_title_joins_the_first_line_and_the_promise(tmp_path, monkeypatch):
    st, plan = story(tmp_path)
    asked = by_kind(monkeypatch, story=understood(ending=last(st)),
                    title=lambda r: {"titles": ["The boat with an oak hull" if "join the two" in r["user"] else "A hull of oak"], "best": 1})  # fmt: skip
    new = st.understand(plan)
    assert new.title == "The boat with an oak hull" and new.alternative_titles == ["A hull of oak"]
    assert len([r for r in asked if r["label"].endswith("title")]) == 2


def test_a_title_the_video_does_not_keep_is_a_fault(tmp_path):
    st, plan = story(tmp_path)
    st.settle(plan)
    plan.title = "Eleven years under water"
    assert promise.mismatch(st, plan) is None
    plan.title = "Why the keel is not original"
    assert "first two beats" in promise.mismatch(st, plan) or "little" in promise.mismatch(st, plan)


def test_a_reason_cut_off_by_its_length_limit_is_not_shown_half():
    assert promise.whole("Names the place. It is a slow start ona", 39) == "Names the place."
    assert promise.whole("Names the place but not why it matt", 35) == ""
    assert promise.whole("Short and without a full stop", 160) == "Short and without a full stop"


def test_another_way_to_open_shows_whole_sentences(tmp_path):
    st, plan = story(tmp_path, spoken(WALK))
    doc = board.lay_out(st.look, st.units, plan, st.prof)
    rows = [
        {"first": 2, "heard": h, "how": "move", "why": "Clear."} for h in ("The hull was painted red. And a", "We went out one")
    ]
    text = " ".join(board.show({**doc, "openings": rows, "opening": 1}).split())
    assert '"The hull was painted red.": Clear.' in text and '"We went out one ...": Clear.' in text
