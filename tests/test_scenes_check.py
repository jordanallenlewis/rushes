import copy

import pytest

from rushes.scenes import check, doc, plan
from tests.scene_words import TEXTS, made, timed


def parts(name="coffee"):
    words = timed(TEXTS[name])
    s = plan.choose(words)[0]
    m = made(name)
    part = words[s.i0 : s.i1 + 1]
    on = [max(0, round(w.t0 * 30) - m.f0) for w in part]
    on[s.doc["steps"][0]["word"]] = m.score["facts"][0]["f"]  # under way before the scene opens on its word
    return m.score, doc.resolve(s.doc, part), on


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920), (1080, 1080)])
@pytest.mark.parametrize("name", TEXTS)
def test_planned_scenes_pass(name, size):
    assert made(name, size).score["frames"] > 30  # make() raises when a rule is broken


def _text(score):
    return next(n for n in score["nodes"] if check._is_text(n))


def test_each_rule_finds_its_fault():
    score, d, on = parts()
    assert check.problems(score, d, on) == []
    assert check.problems(score, d, [v - 10 for v in on])  # every change is ten frames late
    assert check.problems(score, d, on, text_px=400)  # text under the limit

    pale = copy.deepcopy(score)
    pale["palette"]["ink"] = pale["palette"]["paper"]
    assert check.problems(pale, d, on)

    off = copy.deepcopy(score)
    _text(off)["x"] = [[0, -900.0, "lin"]]
    assert check.problems(off, d, on)

    sudden = copy.deepcopy(score)
    there = {n["id"] for n, _, box in check.boxes(score, score["frames"] - 1) if n["kind"] == "many" and box[2] - box[0] > 300}
    for n in sudden["nodes"]:
        if n["id"] in there:
            n["on"] = [n["on"][0], sudden["frames"] - 20]
    assert check.problems(sudden, d, on)

    struck = copy.deepcopy(score)
    n, _, box = next(x for x in check.boxes(score, score["frames"] - 1) if check._is_text(x[0]))
    y = (box[1] + box[3]) / 2
    one = {"id": "strike", "kind": "line", "points": [box[0] - 50, y, box[2] + 50, y], "width": 9, "colour": "ink"}
    struck["nodes"].insert(0, one | {"a": [[0, 0.0, "lin"]], "b": [[0, 1.0, "lin"]], "on": [0, score["frames"]]})
    assert any("runs through" in p for p in check.problems(struck, d, on))

    twice = copy.deepcopy(score)
    copy_ = copy.deepcopy(_text(twice))
    copy_["id"] += "-again"
    twice["nodes"].append(copy_)
    assert check.problems(twice, d, on)


def test_a_name_beside_another_place_is_found():
    score, d, on = parts("storm")
    assert check.problems(score, d, on) == []
    a, b = [n for n in score["nodes"] if n.get("_text") in ("Miami", "Havana")]
    a["_place"], b["_place"] = b["_place"], a["_place"]
    assert any("nearer to another place" in p for p in check.problems(score, d, on))


def test_a_wrong_count_beside_a_number_is_refused():
    score, d, on = parts("coffee")
    crowd = next(n for n in score["nodes"] if n.get("_says"))
    crowd["_says"] = [[f, n + 7] for f, n in crowd["_says"]]
    assert any("copies of" in p for p in check.problems(score, d, on))


def test_a_ship_over_land_is_refused():
    score, d, on = parts("ship")
    ship = next(n for n in score["nodes"] if "_afloat" in n)
    w, h, (x0, y0, x1, y1) = score["w"], score["h"], score["map"]["view"]
    from rushes.scenes import shapes

    x, y = shapes.flat_map(100.0, 50.0, score["map"]["middle"])  # Siberia
    ship["forms"][-1]["_p"][:, :2] = ((x - x0) / (x1 - x0) * w, (y - y0) / (y1 - y0) * h)
    assert any("over land" in p for p in check.problems(score, d, on))
