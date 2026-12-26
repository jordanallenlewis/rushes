"""Thumbnails looked at in a list and improved over rounds (rushes.thumbs.rounds)."""

import json
import random

import numpy as np
import pytest
from PIL import Image

from rushes.thumbs import rounds
from rushes.thumbs.draw import Drawn, draw
from rushes.thumbs.rounds import FAULTS, Card, Look, improve, look, passes, prefer, repairs, start

from .test_thumbs_design import pictures  # noqa: F401 - the drawn scenes as files

SIZE = (480, 270)


def _edge(_design, _drawn):  # noqa: ANN001, ANN202
    return None


def _design(p: dict, name: str = "machine", **more) -> dict:  # noqa: ANN003
    return {"format": "statement", "words": ["Boats", "never", "sleep"], "mark": 1, "side": "left", "pictures": [p[name]], **more}


def _idea(number: int = 1, kind: str = "statement", words=("Boats", "never", "sleep")) -> dict:  # noqa: ANN001
    return {"id": f"i{number}", "format": kind, "words": list(words), "promise": "x"}


def _card(p: dict, **more) -> Card:  # noqa: ANN003
    return start(_idea(), _design(p, **more), SIZE, [], _edge)


def test_faults_are_named_in_plain_words(pictures):  # noqa: F811
    small = look(draw(_design(pictures, type=0.3), SIZE))
    assert "small_words" in small.serious and FAULTS["small_words"][0] in small.said()
    dark = Image.fromarray(np.full((270, 480, 3), 6, np.uint8))
    assert "too_dark" in look(Drawn(dark, "", np.zeros((270, 480), np.float32), [], None, None, {"format": "cinematic"})).serious
    grey = np.random.default_rng(0).integers(90, 170, (270, 480, 1), np.uint8).repeat(3, 2)
    assert (
        "grey"
        in look(
            Drawn(Image.fromarray(grey), "", np.zeros((270, 480), np.float32), [], None, None, {"format": "cinematic"})
        ).faults
    )
    corner = draw(_design(pictures), SIZE)
    corner.metrics["ink"] = [[400.0, 240.0, 470.0, 262.0]]
    assert "words_in_corner" in look(corner).serious


def test_a_twin_is_seen_beside_the_others(pictures):  # noqa: F811
    one, other = _card(pictures), draw(_design(pictures, "boat"), SIZE)
    assert "looks_the_same" in look(one.drawn, [draw(_design(pictures, ground=0.01), SIZE)]).serious
    assert "looks_the_same" not in look(one.drawn, [other]).faults


def test_every_fault_has_a_repair_or_starts_again(pictures):  # noqa: F811
    for name in FAULTS:
        card = _card(pictures, over=name == "rough_edge")
        card.look = Look([name], {}, 0.4)
        ways = repairs(card)
        assert ways and ways[0][0] == name, name
        assert all(change for _why, change in ways)


def test_a_change_is_kept_only_when_it_wins(pictures):  # noqa: F811
    card = _card(pictures, type=0.45)
    before = card.look.score
    cards = [card]
    log = improve(cards, [], lambda _idea, design: design, size=SIZE, edge=_edge)
    assert cards[0].look.score > before and "small_words" not in cards[0].look.faults
    assert cards[0].design["type"] > 0.45 or cards[0].design.get("share", 1) != 1
    scores = [log[0]["score"], *(row["score_after"] for row in log)]
    assert scores == sorted(scores), "no round makes it worse"
    for row in log:
        assert row["faults"] is not None and all({"for", "change", "score", "won"} <= set(tried) for tried in row["tried"])
        best = row["score"]
        for tried in row["tried"]:
            assert tried["won"] == (tried["score"] > best + rounds.MARGIN) or tried["score"] < 0 or row["round"] > 1
            best = max(best, tried["score"]) if tried["won"] else best
    assert log[0]["faults"] == [FAULTS["small_words"][0]] or FAULTS["small_words"][0] in log[0]["faults"]


def test_the_comparison_is_blind():
    good, bad, equal = Look([], {}, 0.8), Look([], {}, 0.6), Look([], {}, 0.8)
    assert all(prefer(good, bad, random.Random(seed)) and not prefer(bad, good, random.Random(seed)) for seed in range(20))
    assert not any(prefer(equal, good, random.Random(seed)) for seed in range(20)), "what is there stays when nothing is better"
    orders = set()

    def eyes(swapped: bool) -> str:
        orders.add(swapped)
        return "A"  # always the first one it is shown

    won = [prefer(good, equal, random.Random(seed), eyes) for seed in range(40)]
    assert orders == {True, False} and 5 < sum(won) < 35, "a judge that always says A cannot favour the new picture"


def test_no_model_lets_a_serious_fault_win():
    broken, plain = Look(["words_on_face"], {}, 0.9), Look([], {}, 0.5)
    for seed in range(10):
        assert not prefer(broken, plain, random.Random(seed), lambda swapped: "B" if swapped else "A")


def test_a_thumbnail_that_stays_bad_starts_again_or_is_left_out(pictures):  # noqa: F811
    def make(idea: dict, design: dict) -> dict | None:
        if idea["id"] == "i1":
            return {**_design(pictures), **design, "type": 0.2}  # nothing helps this one
        return {**_design(pictures, "boat"), **design, "words": idea["words"]}

    bad = start(_idea(), make(_idea(), {}), SIZE, [], _edge)
    waiting = [_idea(2, words=("Rain", "never", "stops"))]
    cards = [bad]
    log = improve(cards, waiting, make, size=SIZE, edge=_edge)
    assert cards[0].idea["id"] == "i2" and passes(cards[0].look) and not waiting
    again = next(row for row in log if row.get("started_again"))
    assert again["started_again"]["idea"] == "i2" and FAULTS["small_words"][0] in again["started_again"]["because"]
    cards = [bad]
    improve(cards, [], make, size=SIZE, edge=_edge)
    assert not passes(cards[0].look), "without another idea it stays bad, and the bar holds it back"


def test_rounds_end_and_keep_to_their_time(pictures):  # noqa: F811
    asked = []
    cards = [_card(pictures), _card(pictures, "boat") if False else start(_idea(2), _design(pictures, "boat"), SIZE, [], _edge)]
    improve(cards, [], lambda _i, d: asked.append(1) or d, size=SIZE, edge=_edge)
    assert len(asked) <= rounds.ROUNDS * rounds.TRIES * len(cards)
    assert improve([_card(pictures)], [], lambda _i, d: d, size=SIZE, edge=_edge, stop=lambda: True) == []


def test_what_changed_nothing_is_not_tried_again(pictures):  # noqa: F811
    asked = []
    bad = start(_idea(), {**_design(pictures), "type": 0.2}, SIZE, [], _edge)

    def make(_idea: dict, design: dict) -> dict:
        asked.append(
            json.dumps({name: value for name, value in design.items() if name != "pictures"}, default=str, sort_keys=True)
        )
        return {**design, "type": 0.2}

    log = improve([bad], [], make, size=SIZE, edge=_edge)
    assert not passes(bad.look) and asked and len(asked) == len(set(asked)), "one try of each repair"
    assert log[-1]["round"] <= 2


def test_a_model_may_name_faults_but_no_serious_ones(pictures):  # noqa: F811
    cards = [_card(pictures)]
    log = improve(
        cards,
        [],
        lambda _i, d: d,
        size=SIZE,
        edge=_edge,
        seen_faults=lambda shown: [["busy_ground", "words_on_face"]] * len(shown),
        rounds=1,
    )
    assert FAULTS["busy_ground"][0] in log[0]["faults"] and FAULTS["words_on_face"][0] not in log[0]["faults"]


@pytest.mark.parametrize(
    ("cfg", "sees"),
    [
        ({}, False),
        ({"thumbnails": {"judge": {"provider": "auto", "send_frames": False}}}, False),
        ({"thumbnails": {"judge": {"provider": "none", "send_frames": True}}}, False),
        ({"thumbnails": {"judge": {"provider": "auto", "send_frames": True}}}, True),
    ],
)
def test_no_picture_leaves_without_the_setting(cfg, sees):
    from rushes.disclosure import FRAMES_KEY
    from rushes.thumbs.judge import sees_faults, sees_pictures, which_is_better

    asked = []

    class Reply:
        data, attempts = None, []

    def ask(job, _system, user, _schema, **_kw):  # noqa: ANN001, ANN003, ANN202
        asked.append((job, user))
        return Reply()

    image = Image.new("RGB", (320, 180), (9, 90, 200))
    assert sees_pictures(cfg) is sees
    assert which_is_better(image, image, "a", "b", cfg, ask=ask) is None and sees_faults([image], cfg, ask=ask) == [[]]
    assert len(asked) == (2 if sees else 0)
    assert all(FRAMES_KEY in user for _job, user in asked)


def test_a_fault_that_no_repair_takes_away_gives_way_to_an_idea_without_one(pictures, monkeypatch):  # noqa: F811
    """A thumbnail that passes but stays restless behind its words is not kept when a clean one is waiting."""
    real = rounds.look

    def seen(drawn, *more):  # noqa: ANN001, ANN002, ANN202
        found = real(drawn, *more)
        restless = "Boats" in drawn.words
        return Look(["busy_ground"], found.marks, 0.7) if restless else Look([], found.marks, 0.8)

    monkeypatch.setattr(rounds, "look", seen)
    cards = [start(_idea(), _design(pictures), SIZE, [], _edge)]
    waiting = [_idea(2, words=("Rain", "never", "stops"))]
    log = improve(cards, waiting, lambda i, d: {**_design(pictures, "boat"), **d, "words": i["words"]}, size=SIZE, edge=_edge)
    assert passes(Look(["busy_ground"], {}, 0.7)) and cards[0].idea["id"] == "i2" and not waiting
    assert log[0]["started_again"]["because"] == [FAULTS["busy_ground"][0]]
