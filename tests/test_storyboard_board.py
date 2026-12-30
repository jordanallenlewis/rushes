"""The storyboard document: parts, beats, joins, and how it reads."""

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes.storyboard import board
from rushes.storyboard.board import Plan
from rushes.storyboard.propose import rules_plan, text_problem
from tests.storyboard_look import TEXT, profile, row, shot, silent, spoken, words_of


def _laid(look, plan=None, **values):
    prof = profile(**values)
    board.number_shots(look)
    units = board.units_of(look, prof)
    return units, board.lay_out(look, units, plan or rules_plan(look, units, prof), prof)


def test_same_input_same_bytes():
    a, b = (_laid(spoken())[1] for _ in range(2))
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_the_storyboard_keeps_speech_under_a_filler_mark():
    look = spoken(["It works.", "Um.", "Um, we can do it.", "Uh, you can too."])
    words = look["files"][0]["words"]
    words[2]["word_under_filler"] = words[3]["word_under_filler"] = True
    units = board.units_of(look, profile())
    assert [i for u in units if not u["flag"] for i in u["idx"]] == [i for i in range(len(words)) if i != 8]


def test_the_document_fits_its_schema(tmp_path, monkeypatch):
    from rushes.artifacts import read_artifact, write_artifact

    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    for k, look in enumerate((spoken(), silent())):
        write_artifact(tmp_path / f"{k}.json", "storyboard", _laid(look)[1])
        assert read_artifact(tmp_path / f"{k}.json", "storyboard")["beats"]


def test_speech_nobody_understood_comes_back_in_its_place():
    look = spoken(["We measured it in the morning", "and the numbers were right."])
    words = look["files"][0]["words"]
    for w in words[6:]:
        w["t0"], w["t1"] = w["t0"] + 4, w["t1"] + 4
    a, b = words[5]["t1"], words[6]["t0"]
    look["files"][0] |= {"unclear": [[a, b]], "duration": 20.0}
    units, doc = _laid(look, **{"transcribe.sentence_gap": 20.0})
    assert [u["flag"] for u in units] == [None, "unclear", None]
    before, after = doc["beats"]
    (out,) = doc["left_out"]
    assert before["at"]["t1"] <= out["at"]["t0"] < out["at"]["t1"] <= after["at"]["t0"]
    assert before["rank"] < out["rank"] < after["rank"]


@pytest.mark.parametrize(
    ("loud", "left"),
    [
        ([10.0, 12.3], [(6.0, 10.0), (12.3, 34.5)]),  # a bang in the middle
        ([5.0, 7.0], [(7.0, 34.5)]),  # over its start
        ([6.2, 34.4], []),  # a breath on each side is no part
        ([5.0, 36.0], []),  # all of it is the loud moment
        ([40.0, 42.0], [(6.0, 34.5)]),  # beside it
    ],
)
def test_a_loud_moment_hides_only_itself_in_speech_nobody_understood(loud, left):
    look = spoken(["We measured it in the morning", "and the numbers were right."])
    for w in (words := look["files"][0]["words"])[6:]:
        w["t0"], w["t1"] = w["t0"] + 45, w["t1"] + 45
    assert words[5]["t1"] < 6.0
    look["files"][0] |= {"unclear": [[6.0, 34.5]], "duration": 60.0, "loud": [{"kept": loud, "rest": []}]}
    units, doc = _laid(look, **{"transcribe.sentence_gap": 60.0})
    assert [(u["t0"], u["t1"]) for u in units if u["flag"] == "unclear"] == left
    shown = [b for b in doc["left_out"] if b.get("title") == board.UNCLEAR_TITLE]
    assert [(b["at"]["t0"], b["at"]["t1"]) for b in shown] == left and all(b["why"] for b in shown)


def test_the_rest_of_a_long_loud_moment_is_no_second_part():
    look = spoken(["We measured it in the morning", "and the numbers were right."])
    for w in look["files"][0]["words"][6:]:
        w["t0"], w["t1"] = w["t0"] + 45, w["t1"] + 45
    long = {"kept": [8.0, 16.0], "rest": [[16.0, 20.0, "the rest of the loud moment"]]}
    look["files"][0] |= {"unclear": [[6.0, 34.5]], "duration": 60.0, "loud": [long]}
    units, _ = _laid(look, **{"transcribe.sentence_gap": 60.0})
    silent_ = sorted((u["t0"], u["t1"]) for u in units if not u["text"])
    assert silent_ == [(6.0, 8.0), (8.0, 16.0), (16.0, 20.0), (20.0, 34.5)]


@settings(max_examples=40, deadline=None)
@given(st.lists(st.sampled_from(TEXT), min_size=1, max_size=14), st.floats(0.15, 0.7))
def test_no_beat_over_twelve_seconds_without_a_reason(texts, step):
    look = spoken(texts)
    look["files"][0]["words"] = words_of(texts, step)
    for b in _laid(look, **{"retakes.enabled": False})[1]["beats"]:
        assert b["plays"]["s"] <= board.BEAT_MAX_S or b["long"]


@settings(max_examples=40, deadline=None)
@given(st.permutations(range(1, 7)), st.sets(st.integers(1, 6), max_size=4))
def test_words_are_never_invented_or_reordered(order, drop):
    look = spoken()
    board.number_shots(look)
    units = board.units_of(look, profile(**{"retakes.enabled": False}))
    ids = [u["n"] for u in units]
    plan = Plan(order=[n for n in order if n in ids] + ids[6:], drop=dict.fromkeys(drop, "x"))
    said = " ".join(w["w"] for w in look["files"][0]["words"]).lower()
    doc = board.lay_out(look, units, plan, profile())
    for b in doc["beats"]:
        for u in b["units"]:
            assert units[u - 1]["text"].lower().rstrip(".") in said
        assert b["units"] == sorted(b["units"])
    assert sorted(n for b in [*doc["beats"], *doc["left_out"]] for n in b["units"]) == ids


def test_a_long_sentence_is_split_at_a_turn_and_never_after_a_small_word():
    units, _ = _laid(
        spoken(["We drove the whole night through the rain and the snow because the harbour was going to close at noon ."])
    )
    assert len(units) >= 2
    for u in units[:-1]:
        assert u["text"].split()[-1].lower().strip(",") not in {"the", "a", "because", "and", "to", "was"}


def test_a_new_picture_starts_a_beat():
    look = spoken(
        [
            "This boat was under water for eleven long years before anybody came .",
            "Now it is standing here in front of the old shed by the road .",
        ]
    )
    turn = look["files"][0]["words"][12]["t0"]
    look["files"][0]["shots"] = [shot(0, turn - 0.3), shot(turn - 0.3, 60, 0.0)]
    doc = _laid(look)[1]
    assert [b["seen"]["kind"] for b in doc["beats"]] == ["speaker", "scene"]
    assert doc["beats"][0]["next"]["join"] == "cut"


def test_a_moved_beat_ranks_between_its_neighbours():
    look = spoken()
    units, _ = _laid(look)
    ids = [u["n"] for u in units]
    doc = _laid(look, Plan(order=[ids[-1], *ids[:-1]], starts=set(ids), fixed=True))[1]
    ranks = [b["rank"] for b in doc["beats"]]
    assert ranks == sorted(ranks) and [b.get("moved", False) for b in doc["beats"]] == [True] + [False] * (len(ids) - 1)


def test_shots_without_speech_become_beats_of_their_own():
    doc = _laid(silent())[1]
    assert all(b["seen"]["kind"] == "clip" and 1.0 <= b["plays"]["s"] <= board.LOOK_MAX_S for b in doc["beats"])
    assert {b["why"] for b in doc["left_out"]} >= {board.FLAG_WHY["empty"], board.FLAG_WHY["short"]}


@pytest.mark.parametrize(
    "why",
    ["Hooks the viewer.", "Keeps the pace up.", "Provides context.", "This beat is under 9 seconds.", "Shows the boat.", ""],
)
def test_a_rule_is_not_a_reason(why):
    assert text_problem(why, " ".join(TEXT), 120)


def test_a_reason_about_the_thing_stands():
    assert text_problem("Eleven years under water, and it still looks like a boat.", " ".join(TEXT), 120) is None


def test_it_reads_as_a_page():
    look = spoken(extra=[row("harbour view.mp4", "footage", shots=[shot(0, 5, None)], duration=5.0)])
    units, _ = _laid(look)
    plan = Plan(order=[u["n"] for u in units], drop={1: "a greeting"}, title="The boat", point="It floats.", by="model")
    plan.notes = {2: {"title": "Eleven years", "why": "So long, and it was given up."}}
    text = board.show(_laid(look, plan)[1])
    for part in ("The boat", "It floats.", "Heard", "Seen", "Why    So long", "LEFT OUT", "a greeting", "harbour view.mp4"):
        assert part in text
    assert max(map(len, text.splitlines())) <= 92 and board.RULES_NOTE[:20] not in text


def test_the_comma_of_a_stumble_goes_with_it():
    look = spoken(["The boat was , um , under water for eleven years ."])
    words = look["files"][0]["words"]
    assert (
        board._clean(words, [i for i, w in enumerate(words) if "um" not in w["w"]])
        == "The boat was under water for eleven years."
    )


def test_a_turn_of_the_camera_inside_a_beat_is_told():
    look = spoken(["The boat stands over there , and that is the shed ."])
    turn = look["files"][0]["words"][6]["t0"]
    look["files"][0]["shots"] = [shot(0, turn - 0.1, shows="A man by the road"), shot(turn - 0.1, 60, 0.0, shows="A red shed")]
    units, _ = _laid(look)
    doc = _laid(look, Plan(order=[u["n"] for u in units], starts={1}, fixed=True))[1]
    assert len(units) == 2
    assert "A man by the road" in doc["beats"][0]["seen"]["shows"] and doc["beats"][0]["seen"]["then"] == ["A red shed"]
    assert "then the camera turns: a red shed" in board.show(doc)


def test_speech_alone_does_not_identify_the_picture():
    look = spoken()
    look["files"][0]["shots"][0]["face"] = None
    seen = _laid(look)[1]["beats"][0]["seen"]
    assert seen["kind"] == "scene"
    assert board.seen_text(seen) == "The picture has not been checked"
