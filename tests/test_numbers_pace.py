"""How a picture of numbers moves: values on its first frame, as long as the words, never still, and time to read the end."""

import copy

import numpy as np
import pytest

from rushes.scenes import draw, play
from rushes.scenes import make as M
from rushes.scenes.numbers import check
from tests.number_scenes import CASES, folder, made, row
from tests.scene_words import timed

TALK = (
    "This is what we have measured for a very long time and it took many people to do it. Look at how it begins and look at "
    "where it goes from there because nobody expected that when they set out to write it down day after day. "
)


def speech(seconds, last="finally here it stands today."):
    """About so many seconds of somebody speaking, which end on ``last``."""
    words = timed(TALK * 12)
    end = next(k for k, w in enumerate(words) if w.t1 > seconds - 2.5)
    gap = words[end - 1].t1 + 0.1
    return words[:end] + [type(w)(round(w.t0 + gap, 2), round(w.t1 + gap, 2), w.text) for w in timed(last, 0.0)]


def told(take, name, words, marks=False, **change):
    data = copy.deepcopy(CASES[name]["data"]) | change
    if name == "averages":  # each one on a word: a third in, and near the end
        for g, k in zip(data["groups"], (len(words) // 2, len(words) - 2)):
            g |= {"word": words[k].text, "t": words[k].t0}
    elif marks:
        data["marks"] = [{**{k: v for k, v in m.items() if k != "word"}, "t": words[-3].t0} for m in data.get("marks", [])]
    else:
        data.pop("marks", None)
    folder(take)
    plans, left = M.plans(words, [w.t0 for w in words], [row(words, data)], [], False, 3, 20, take)
    assert not left, left
    return M.make(plans[0], words, 30.0, words[-1].t1 + 8, M.style_of({}), (1920, 1080), 0.8, take=take).score


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("paper", ["#f4efe4", "#101418", "#0b1d3a", "#000000"])
def test_the_first_frame_has_values(tmp_path, name, paper):
    style = {"paper": paper, "ink": "#f2efe8" if paper != "#f4efe4" else "#1b1813"}
    score = made(tmp_path, name, style=style).score
    bare = copy.deepcopy(score)
    stands = {d["node"] for d in score["_drawn"]}
    bare["nodes"] = [n for n in bare["nodes"] if n["id"] not in stands]
    full, empty = (draw.Painter(s, 960, 540).frame(0).astype(int) for s in (score, bare))
    marked = [draw.rgb(score["palette"][role]) for role in ("mark", "cool", "rest", "ink")]
    seen = np.abs(full - empty).max(2) > 24
    near = np.min([np.abs(full - c).max(2) for c in marked], axis=0) < 90
    assert (seen & near).sum() > 60, "only a title and an axis"


def test_an_axis_alone_is_found(tmp_path):
    score = made(tmp_path, "bars").score
    stands = {d["node"] for d in score["_drawn"]}
    for n in score["nodes"]:
        if n["id"] in stands:
            n["on"][0] = max(5, n["on"][0])
    assert not check._values_there(play.ready(score), 0) and check._values_there(score, score["frames"] - 1)
    from rushes.scenes.numbers import D, T
    from tests.number_scenes import TABLES, case

    rows = D.resolve(case("bars")[1], T.parse("temperature.csv", (TABLES / "temperature.csv").read_bytes()))
    assert "the first values cannot be seen" in " ".join(check.problems(score, rows, rows))


@pytest.mark.parametrize("name", ["lines", "record", "bars", "map", "globe"])
def test_a_short_title_and_source_are_enough(tmp_path, name):
    made(tmp_path, name, title="CO2", source="NOAA", note=None)


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("seconds", [6, 20, 60])
def test_the_drawing_takes_as_long_as_the_words(tmp_path, name, seconds):
    words = speech(seconds)
    score = told(tmp_path, name, words)
    done, said = check.last_change(score) / 30, words[-1].t0 - words[0].t0
    assert done > 0.85 * min(said, score["frames"] / 30 - 2.4)  # not in the first seconds, and then nothing
    assert score["frames"] / 30 - done >= 1.2  # and the last value stands


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("seconds", [6, 30])
def test_it_never_stands_still(tmp_path, name, seconds):
    """Something of the picture itself moves in every second, the slow push of the page not counted."""
    score = told(tmp_path, name, speech(seconds), marks=True)
    score["camera"] = {k: [t[0]] for k, t in score["camera"].items()}
    paint = draw.Painter(score, 960, 540)
    frames = [paint.frame(f).astype(int) for f in range(0, score["frames"], 24)]
    still = [24 * k for k, (a, b) in enumerate(zip(frames, frames[1:])) if (np.abs(a - b).max(2) > 5).sum() < 12]
    assert not still, f"nothing moves after {[round(f / 30, 1) for f in still]} s"


def test_numbers_that_wait_for_a_word_do_not_stand_still(tmp_path):
    words = speech(20)
    for name in ("bars", "lines", "record", "map", "globe"):
        score = told(tmp_path, name, words, start={"word": words[20].text, "t": words[20].t0})
        assert score["facts"][0]["f"] == round(words[20].t0 * 30) - round(words[0].t0 * 30)
        paint = draw.Painter({**score, "camera": {k: [t[0]] for k, t in score["camera"].items()}}, 960, 540)
        a, b, c = (paint.frame(f).astype(int) for f in (0, 20, 45))
        assert min((np.abs(p - q).max(2) > 5).sum() for p, q in ((a, b), (b, c))) >= 12, name


def test_rows_after_the_last_mark_share_the_words_that_are_left(tmp_path):
    words = speech(30)
    k = len(words) // 3
    score = told(tmp_path, "bars", words, marks=False) and told_with(tmp_path, words, k)
    done = [n["u"][-1][0] for n in score["nodes"] if n["id"].startswith("bar")]
    f = round(words[k].t0 * 30) - round(words[0].t0 * 30)
    assert max(done[:71]) <= f < min(done[72:]) and done[-1] > 0.8 * score["frames"] - 72  # 1950 is row 70


def told_with(take, words, k):
    data = {**CASES["bars"]["data"], "marks": [{"x": 1950, "word": words[k].text, "t": words[k].t0}]}
    plans, _ = M.plans(words, [w.t0 for w in words], [row(words, data)], [], False, 3, 20, take)
    return M.make(plans[0], words, 30.0, words[-1].t1 + 8, M.style_of({}), (1920, 1080), 0.8, take=take).score


def test_no_date_contradicts_what_is_pointed_out(tmp_path):
    """The large date is the one of the row that is pointed out when that is the last one; otherwise every row is still in
    sight, and the time they cover stands there while the row says its own date."""
    for name, change, big, said in (
        ("globe", {}, "29 October 2012", "on its widest side"),
        ("globe", {"to": None}, "22 October to 31 October 2012", "29 October 2012"),
        ("map", {}, "1905 to 2025", "Chile, 1960"),
    ):
        score = made(tmp_path, name, **change).score
        last = score["frames"] - 1
        there = [n for n in score["nodes"] if n["on"][0] <= last < n["on"][1]]
        assert not [n for n in there if n["kind"] == "number"]  # no year is left standing
        texts = [n["_text"] for n in there if "_text" in n]
        assert big in texts and said in " ".join(texts)
        assert not [t for t in texts if t.endswith("2012") and t[0].isdigit() and t not in (big, said) and " to " not in t]


def test_somebody_who_speaks_fast(tmp_path):
    """Four words in half a second: the mark comes on its own word, not on the one before."""
    words = speech(8)
    k = len(words) - 4
    fast = [type(w)(round(w.t0 - 0.0, 2), w.t1, w.text) for w in words]
    for i in range(1, 4):
        fast[k - i] = type(words[0])(round(fast[k].t0 - 0.13 * i, 2), round(fast[k].t0 - 0.13 * i + 0.1, 2), fast[k - i].text)
    data = {**CASES["bars"]["data"], "marks": [{"x": 2024, "word": fast[k].text, "t": fast[k].t0}]}
    folder(tmp_path)
    (s,), _ = M.plans(fast, [w.t0 for w in fast], [row(fast, data)], [], False, 3, 20, tmp_path)
    assert s.doc["on"] == [k]
    # heard again, everything a little earlier: still its own word, by what it is
    moved = [w.t0 - 0.12 for w in fast]  # by then the word after it stands nearer
    (s,), _ = M.plans(fast, moved, [row(fast, data)], [], False, 3, 20, tmp_path)
    assert fast[s.i0 + s.doc["on"][0]].text == fast[k].text
    # and the picture begins on its own first word, not on the one before it
    late = {**row(fast, data), "t": fast[k - 2].t0}
    (s,), _ = M.plans(
        fast, [w.t0 for w in fast], [{**late, "scene": {"data": {**data, "marks": []}}}], [], False, 3, 20, tmp_path
    )
    assert s.i0 == k - 2


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("size, floor", [((1920, 1080), 0.8), ((1080, 1920), 0.65)])
def test_the_captions_have_their_strip(tmp_path, name, size, floor):
    """With captions on, no text and no mark of the picture is painted where they stand, on any frame."""
    score = made(tmp_path, name, size, floor).score
    assert score["area"][3] < floor * score["h"]
    for f in (0, score["frames"] // 2, score["frames"] - 1):
        for n, _, box in check.C.boxes(score, f):
            cy, z = score["h"] / 2, play.camera(score, f)[2]
            if n["kind"] == "number" or "_text" in n or n["id"].startswith(("bar", "line", "dots")):
                assert (box[3] - cy) * z + cy <= floor * score["h"], (n.get("_text") or n["id"], f)
