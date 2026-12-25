"""Each fault is put into a finished score: the check has to find it there."""

import copy

import pytest

from rushes.scenes.numbers import D, T, check
from tests.number_scenes import TABLES, case, made


@pytest.fixture
def faulty(tmp_path):
    def look(change, name="bars"):
        score = copy.deepcopy(made(tmp_path, name).score)
        _, data = case(name)
        rows = D.resolve(data, T.parse(data["file"], (TABLES / data["file"]).read_bytes()))
        assert check.problems(score, rows, rows) == []
        change({n["id"]: n for n in score["nodes"]}, score)
        return "; ".join(check.problems(score, rows, rows))

    return look


def _of(score, how):
    return next(d["node"] for d in score["_drawn"] if d["how"] == how)


def test_a_wrong_value_is_found(faulty):
    def taller(nodes, score):
        pairs = nodes[_of(score, "bar")]["pairs"]
        pairs[0] = (pairs[0][0], [v - (4 if k % 2 else 0) for k, v in enumerate(pairs[0][1])])

    assert "the file says '-0.17'" in faulty(taller)

    def another(nodes, score):
        nodes[_of(score, "text")]["_text"] = "+1.29 °C"

    assert "'+1.29 °C'" in faulty(another)


def test_the_source_is_on_every_frame(faulty):
    def late(nodes, score):
        nodes[score["_source"]]["on"][0] = 5

    assert "source is not shown on frame 0" in faulty(late)


def test_text_that_cannot_be_read(faulty):
    def small(nodes, score):
        nodes[score["_source"]]["s"][0][1] = 20

    def low(nodes, score):
        nodes[score["_source"]]["y"][0][1] += 40

    def pale(nodes, score):
        score["palette"]["quiet"] = score["palette"]["land"]

    assert "smaller than 30" in faulty(small)
    assert "captions" in faulty(low)
    assert "contrast" in faulty(pale)


def test_a_late_change_is_found(faulty):
    def late(nodes, score):
        score["facts"][-1]["f"] -= 9

    assert "nothing changes within" in faulty(late)


def test_a_counter_that_says_another_value_is_found(faulty):
    def between(nodes, score):
        nodes[_of(score, "counter")]["value"][-1][1] = 1.21

    def running(nodes, score):  # a counter that runs shows values nobody measured
        for key in nodes[_of(score, "counter")]["value"]:
            key[2] = "lin"

    def lower(nodes, score):
        points = nodes[_of(score, "stairs")]["points"]
        points[-1] += 5

    def moved(nodes, score):
        form = nodes[_of(score, "dot")]["forms"][-1]
        form["_p"][0, 1] += 5  # what is painted: the list was read already

    for fault in (between, running, lower, moved):
        assert "the file says" in faulty(fault, "record")


def test_an_average_that_is_not_one_is_found(faulty):
    def higher(nodes, score):
        nodes[_of(score, "level")]["points"][1] -= 5

    def other(nodes, score):
        nodes[_of(score, "mean")]["_text"] = "\u22120.20 °C"

    assert "an average of" in faulty(higher, "averages") and "an average of" in faulty(other, "averages")


def test_a_line_that_leaves_its_values_is_found(faulty):
    def bent(nodes, score):
        nodes[_of(score, "line")]["points"][41] -= 6

    assert "wrong at 1979" in faulty(bent, "lines")


def test_a_dot_in_another_place_is_found(faulty):
    def moved(nodes, score):
        nodes[_of(score, "spot")]["forms"][1]["_p"][7, 0] += 4
        nodes[_of(score, "spot")]["forms"][0]["_p"][7, 0] += 4

    def larger(nodes, score):
        nodes[_of(score, "spot")]["forms"][1]["_p"][7, 2] *= 1.1

    assert "another place" in faulty(moved, "map") and "wide" in faulty(larger, "map")
