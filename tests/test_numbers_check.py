"""Each fault is put into a finished score: the check has to find it there."""

import copy
import functools

import pytest

from rushes.scenes.numbers import D, T, check
from tests.number_scenes import TABLES, case, made


@pytest.fixture(scope="module")
def sound(tmp_path_factory):
    """Each kind drawn once for all its faults."""
    return functools.cache(lambda name: made(tmp_path_factory.mktemp(name), name).score)


@pytest.fixture
def faulty(sound):
    def look(change, name="bars"):
        score = copy.deepcopy(sound(name))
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


def test_a_reach_that_is_not_the_file_s_is_found(faulty):
    def further(nodes, score):
        nodes[_of(score, "ball")]["spots"]["reach"][5] += 10

    def elsewhere(nodes, score):
        nodes[_of(score, "ball")]["spots"]["lon"][5] += 1

    assert "a reach of" in faulty(further, "globe") and "another place" in faulty(elsewhere, "globe")


def test_a_text_under_the_globe_is_found(tmp_path):
    score = made(tmp_path, "globe").score
    assert check._covered(check.play.ready(score)) == []
    globe = score["nodes"].pop(0)
    globe["x"] = [[0, 400, "lin"]]  # over the words, and painted after them
    score["nodes"].append(globe)
    assert "lies under the globe" in check._covered(score)[0]


def test_a_dot_that_comes_before_its_year_is_found(faulty):
    def early(nodes, score):  # every dot is there as soon as the first one leaves
        form = nodes[_of(score, "spot")]["forms"][2]
        form["_w"][:] = 0

    assert "before its time" in faulty(early, "map")


@pytest.mark.parametrize("kind", ["bars", "averages"])
def test_bars_stand_over_their_own_rows(faulty, kind):
    def swap(nodes, score):
        a, b, *_ = [nodes[d["node"]] for d in score["_drawn"] if d["how"] == "bar"]
        for left, right in zip(a["pairs"][0], b["pairs"][0]):
            left[::2], right[::2] = right[::2], left[::2]

    assert "another row" in faulty(swap, kind)


@pytest.mark.parametrize("years", [True, False])
def test_dark_bars_hold_real_readings_with_the_row_that_arrived(tmp_path, years):
    from rushes.scenes import make, play
    from tests.number_scenes import folder, row

    folder(tmp_path)
    # Selected intervals from the four NASA recordings in the example manifest.
    file = "excerpts.csv"
    labels = ["Adapter", "Welding", "Globe", "Washcloth"]
    values = [70.2, 53.4, 82.0, 71.6]
    raw = "row,seconds\n" + "".join(f"{label},{v}\n" for label, v in zip(labels, values))
    if years:
        file = "temperature.csv"
        raw = (TABLES / file).read_text()
    else:
        (tmp_path / "data" / file).write_text(raw)
    words, data = case(
        "bars",
        **(
            {}
            if years
            else {
                "file": file,
                "title": "NASA example footage",
                "marks": None,
                "note": None,
                "unit": " s",
                "source": "Rushes example manifest",
            }
        ),
    )
    plans, _ = make.plans(words, [w.t0 for w in words], [row(words, data)], [], False, 3, 20, tmp_path)
    score = make.make(
        plans[0], words, 30.0, words[-1].t1 + 8, make.style_of({}, chart={}), (1920, 1080), 0.8, take=tmp_path
    ).score
    rows = D.resolve(data, T.parse(file, raw.encode()))
    bars = [n for n in score["nodes"] if n.get("fill") == "column"]
    assert len(bars) == len(rows.rows)
    read = next(n for n in score["nodes"] if n["id"] == _of(score, "reading"))
    for frame, value, mode in read["value"]:
        assert mode == "hold"
        assert play.value(read["value"], frame) == value
        if years:
            year = next(n for n in score["nodes"] if n["kind"] == "number" and n is not read)
            name = str(int(play.value(year["value"], frame)))
        else:
            name = next(n["_text"] for n in score["nodes"] if n.get("_text") in labels and n["on"][0] <= frame < n["on"][1])
        k = rows.names.index(name)
        assert value == rows.value(k)
        assert play.value(bars[k]["u"], frame) == 1.0
    if years:
        cue = score["facts"][1]["f"]
        assert play.value(year["value"], cue) == 2024
        assert any("1951 to 1980" in n.get("_text", "") for n in score["nodes"])
    read["value"][0][1] += 1
    assert any("reading outside the table" in s for s in check.values(score, rows, rows))
