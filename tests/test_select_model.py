"""rushes.direct.select model: signed value, relations, the executable objective and the drop set."""

import json

import jsonschema
import pytest

from rushes.artifacts import SCHEMA_DIR, read_artifact, write_artifact
from rushes.direct.select import (
    INFORMATION_FIRST,
    Choice,
    Evidence,
    Facts,
    Redundant,
    Requires,
    Section,
    TakeGroup,
    Unit,
    check,
    distance,
    net_value,
    objective,
    qualification,
    rank,
    selection,
    setup,
    take_group,
    take_groups,
    ticks,
)


def u(id, sentence=0, words=(), t=1, v=0, fixed=None):
    return Unit(id, sentence, tuple(words), t, v, fixed)


def test_net_value_is_signed_and_screen_time_costs():
    strong = Facts(emotion=0.9, story=0.8)
    assert net_value(strong, 2.0, density=0.05) == round((0.51 * 0.9 + 0.23 * 0.8 - 0.1) * 1000)
    tangent = Facts(story=0.1, tangent=0.9)
    assert net_value(tangent, 4.0, density=0.05) < 0  # pays less than its seconds cost: worth dropping
    assert net_value(Facts(), 0.0, density=0.0) == 0
    # the same facts are worth more where information leads
    info = Facts(information=0.9)
    assert net_value(info, 1.0, density=0.0, weights=INFORMATION_FIRST) > net_value(info, 1.0, density=0.0)
    assert ticks(1.26, 0.1) == 13 and ticks(0, 0.1) == 0


@pytest.mark.parametrize(
    "call",
    [
        lambda: net_value(Facts(emotion=1.5), 1.0, density=0.1),
        lambda: net_value(Facts(tangent=-0.1), 1.0, density=0.1),
        lambda: net_value(Facts(story=float("nan")), 1.0, density=0.1),
        lambda: net_value(Facts(), -1.0, density=0.1),
        lambda: net_value(Facts(), 1.0, density=float("inf")),
        lambda: ticks(1.0, 0),
    ],
)
def test_value_inputs_out_of_range_are_rejected(call):
    with pytest.raises(ValueError):
        call()


@pytest.mark.parametrize(
    "build",
    [
        lambda: Section((u("a"), u("a"))),  # duplicate id
        lambda: Section((u("a", words=(1, 2)), u("b", words=(2,)))),  # shared word
        lambda: Section((u("a", 0), u("b", 1), u("c", 0))),  # sentence split by another
        lambda: Section((Unit("a", 0, (), -1, 0),)),  # negative duration
        lambda: Section((Unit("a", 0, (), 1, 0.5),)),  # float value
        lambda: Section((u("a"),), (Requires("a", "zz"),)),  # unknown unit
        lambda: Section((u("a"),), (Requires("a", "a"),)),  # self relation
        lambda: Section((u("a"), u("b")), (Redundant("a", "b", 0),)),
        lambda: Section((u("a"), u("b")), (Evidence("a", "b", -1),)),
        lambda: Section((u("a"), u("b")), (TakeGroup((("a",),)),)),  # one take
        lambda: Section((u("a"), u("b")), (TakeGroup((("a",), ("a", "b"))),)),  # overlapping takes
        lambda: Section((u("a"),), min_ticks=5, max_ticks=2),
    ],
)
def test_section_rejects_malformed_input(build):
    with pytest.raises(ValueError):
        build()


def test_inv48_qualification_setup_and_antecedent_are_hard():
    sec = Section(
        (u("claim"), u("qual"), u("setup"), u("reveal")),
        (qualification("claim", "qual"), setup("reveal", "setup")),
    )
    assert check(sec, [True, True, True, True]) == []
    assert check(sec, [False, False, False, False]) == []  # dropping the claim frees its qualification
    assert check(sec, [True, False, True, True]) == ["claim is kept without its qualification qual"]
    assert check(sec, [True, True, False, True]) == ["reveal is kept without its setup setup"]
    assert check(sec, [False, True, True, False]) == []  # a qualification may stay without its claim


def test_inv48_evidence_stays_within_its_gap_of_the_narration():
    sec = Section((u("say", t=2), u("x", t=3), u("y", t=2), u("show", t=1)), (Evidence("say", "show", 3),))
    assert check(sec, [True, True, False, True]) == []  # 3 ticks between
    assert check(sec, [True, True, True, True]) == ["show is 5 ticks from say (at most 3)"]
    assert check(sec, [False, True, True, True]) == []  # one side dropped: no constraint


def test_fixed_units_and_take_groups():
    sec = Section(
        (u("keep", fixed="keep"), u("cut", fixed="drop"), u("t1a", 1), u("t1b", 1), u("t2", 2)),
        (TakeGroup((("t1a", "t1b"), ("t2",))),),
    )
    assert check(sec, [True, False, True, True, False]) == []
    assert check(sec, [False, True, False, False, False]) == ["keep is keep but was dropped", "cut is drop but was kept"]
    assert check(sec, [True, False, False, True, True]) == ["2 takes of one line are kept: t1a, t2"]


def test_objective_charges_redundant_pairs_once_both_are_kept():
    sec = Section((u("a", v=10), u("b", v=7), u("c", v=-3)), (Redundant("a", "b", 8),))
    assert objective(sec, [True, True, True]) == 6
    assert objective(sec, [True, False, False]) == 10
    assert objective(sec, [False, True, False]) == 7


def test_distance_and_rank_order_window_then_value_then_earlier_kept():
    sec = Section((u("a", t=4, v=10), u("b", t=5, v=9), u("c", t=5, v=10)), min_ticks=10, max_ticks=10)
    assert distance(sec, [True, False, True]) == 1 and distance(sec, [False, True, True]) == 0
    assert distance(sec, [True, True, True]) == 4
    assert rank(sec, [False, True, True]) > rank(sec, [True, False, True])  # in the window beats more value
    tie = Section((u("a", v=5), u("b", v=5)))
    assert rank(tie, [True, False]) > rank(tie, [False, True])  # equal value: the earlier unit wins
    assert distance(Section((u("a", t=3),)), [True]) == 0  # no window


def _choice(keep):
    return Choice(tuple(keep), "optimal", 0, 0, 0, 1)


def test_selection_separates_sentence_drops_from_word_drops():
    s1 = Section((u("s0a", 0, (0, 1)), u("s0b", 0, (2, 3)), u("s1", 1, (4, 5))))
    s2 = Section((u("s2", 2, (6,)), u("s3a", 3, (7,)), u("s3b", 3, (8, 9))))
    sel = selection([s1, s2], [_choice([True, False, False]), _choice([False, False, False])])
    assert sel.drop_sentences == (1, 2, 3)
    assert sel.drop_words == (2, 3)  # sentence 0 stays, so its dropped clause is a word drop


def test_selection_json_validates_against_its_schema(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    sec = Section((u("a", 0, (0,)), u("b", 1, (1,))))
    ch = Choice((True, False), "exhausted", 5, 1, 0, 42, "budget")
    payload = selection([sec], [ch]).to_json()
    assert payload["drop_sentences"] == [1] and payload["sections"][0]["reason"] == "budget"
    write_artifact(tmp_path / "selection.json", "selection", payload)
    assert json.loads((tmp_path / "selection.json").read_text())["schema"] == "rushes.selection/1"
    assert read_artifact(tmp_path / "selection.json", "selection")["drop_sentences"] == [1]
    bad = {**payload, "schema": "rushes.selection/1", "drop_sentences": ["1"]}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, json.loads((SCHEMA_DIR / "selection.json").read_text()))


def test_take_groups_chain_restarts_and_map_to_units():
    sents = [
        {"id": 0, "text": "So the thing about caching is"},
        {"id": 1, "text": "So the thing about caching is that it lies."},
        {"id": 2, "text": "Unrelated sentence here."},
        {"id": 3, "text": "We measured it twice"},
        {"id": 4, "text": "um"},
        {"id": 5, "text": "We measured it twice and got the same."},
    ]
    assert take_groups(sents) == [(0, 1), (3, 5)]
    units = [u("0a", 0), u("1a", 1), u("1b", 1), u("2a", 2)]
    assert take_group(units, (0, 1)) == TakeGroup((("0a",), ("1a", "1b")))
    assert take_groups([{"id": 0, "text": "one two three"}, {"id": 1, "text": "one two four"}]) == []
