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

    twice = copy.deepcopy(score)
    copy_ = copy.deepcopy(_text(twice))
    copy_["id"] += "-again"
    twice["nodes"].append(copy_)
    assert check.problems(twice, d, on)
