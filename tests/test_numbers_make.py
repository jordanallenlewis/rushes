import copy

import pytest

from rushes.scenes import make as M
from rushes.scenes import numbers
from tests.number_scenes import case, folder, made, row
from tests.scene_words import timed


def plans(take, words, took, r, busy=()):
    return M.plans(words, took, [r], busy, False, 3, 20, folder(take))


def test_same_words_same_score(tmp_path):
    a, b = (made(tmp_path, "bars").score for _ in range(2))
    assert a["nodes"] == b["nodes"] and a["facts"] == b["facts"]


def test_the_picture_follows_its_words(tmp_path):
    words, data = case("bars")
    took = [w.t0 for w in words]
    r = row(words, data)
    k = next(i for i, w in enumerate(words) if w.text.startswith("2024"))
    # three words before the marked one are cut: everything after them comes earlier
    gone = words[k - 5].t0 - words[k - 8].t0
    left = [
        type(w)(w.t0 - gone * (i >= k - 5), w.t1 - gone * (i >= k - 5), w.text)
        for i, w in enumerate(words) if not k - 8 <= i < k - 5
    ]  # fmt: skip
    kept = [t for i, t in enumerate(took) if not k - 8 <= i < k - 5]
    (s,), none = plans(tmp_path, left, kept, r)
    score = M.make(s, left, 30.0, 60.0, M.style_of({}), (1920, 1080), 0.8, take=tmp_path).score
    assert not none and score["facts"][-1]["f"] == round(left[k - 3].t0 * 30) - round(left[0].t0 * 30)
    # the marked word itself is cut: the next one that is still there
    (s,), _ = plans(tmp_path, words[:k] + words[k + 1 :], took[:k] + took[k + 1 :], r)
    assert s.doc["on"] == [k]
    # all of them are cut
    got, why = plans(tmp_path, words, [t + 500 for t in took], r)
    assert not got and "not in the video" in why[0]["why"]


def test_the_end_can_be_read(tmp_path):
    words, data = case("bars", marks=[{"x": 2024, "word": "measured"}])
    (s,), _ = plans(tmp_path, words, [w.t0 for w in words], row(words, data))
    assert s.t1 > words[-1].t1 + 1  # it stays a little longer than its words
    with pytest.raises(M.Refused, match="too short to read"):
        M.make(s, words, 30.0, words[-1].t1 + 0.1, M.style_of({}), (1920, 1080), take=tmp_path)
    (s,), _ = plans(tmp_path, words, [w.t0 for w in words], row(words, data), [(words[-1].t1 + 0.2, 99.0)])
    with pytest.raises(M.Refused, match="too short to read"):  # a clip needs the frame
        M.make(s, words, 30.0, 60.0, M.style_of({}), (1920, 1080), take=tmp_path)


def test_a_mark_that_comes_too_soon(tmp_path):
    words, data = case("bars", marks=[{"x": 2024, "word": "one"}])
    (s,), _ = plans(tmp_path, words, [w.t0 for w in words], row(words, data))
    with pytest.raises(M.Refused, match="too soon"):
        M.make(s, words, 30.0, 60.0, M.style_of({}), (1920, 1080), take=tmp_path)


def test_a_file_that_was_changed_is_not_drawn(tmp_path):
    words, data = case("bars", sha256=numbers.read(folder(tmp_path), case("bars")[1]).sha256)
    r = row(words, data)
    assert plans(tmp_path, words, [w.t0 for w in words], r)[0]
    path = tmp_path / "data" / "temperature.csv"
    raw = path.read_text().replace("2024,1.28", "2024,9.99")
    (tmp_path / "data").mkdir(exist_ok=True)
    path.write_text(raw)
    _, left = M.plans(words, [w.t0 for w in words], [r], [], False, 3, 20, tmp_path)
    assert "was changed" in left[0]["why"]


def test_the_clock_of_a_recording():
    words, data = case("bars")
    r = row(words, data, file="b.mp4")
    before = copy.deepcopy(r)
    got = numbers.clock(r, 100.0)
    assert got["t"] == r["t"] + 100 and got["scene"]["data"]["marks"][0]["t"] == data["marks"][0]["t"] + 100
    assert r == before and got["scene"]["data"]["marks"][0]["x"] == 2024


def test_two_at_once_and_a_drawn_scene_beside(tmp_path):
    words, data = case("bars")
    more = [*words, *(type(w)(w.t0 + 40, w.t1 + 40, w.text) for w in timed("And here is something else to say after it."))]
    took = [w.t0 for w in more]
    r = row(words, data)
    got, left = M.plans(more, took, [r, {**r, "t": words[1].t0}], [], False, 3, 20, folder(tmp_path))
    assert len(got) == 1 and "same time" in left[0]["why"]


def test_words_that_start_together_stay_together(tmp_path):
    """A transcript can give two short words one start: the picture still covers all of its words."""
    words, data = case("bars")
    took = [w.t0 for w in words]
    took[7] = took[6]
    (s,), _ = plans(tmp_path, words, took, row(words, data))
    assert (s.i0, s.i1) == (0, len(words) - 1)


def _marked_on(take, moved=0.0, gone=(), other=(), t=None):
    """Which word a mark on the second "two" falls on, in fast speech that was heard again."""
    from rushes.scenes.say import Word

    said = "here is how it went one two two three and then it all went up again for a good while until now and on".split()
    at = [round(0.4 + 0.15 * k, 3) for k in range(len(said))]
    first = [Word(a, a + 0.12, w) for a, w in zip(at, said)]
    data = {
        "kind": "bars", "file": "temperature.csv", "title": "Warmer", "source": "NASA",
        "marks": [{"x": 2024, "word": "two", "t": at[7] if t is None else t}],
    }  # fmt: skip
    r = row(first, data)
    now = [k for k in range(len(said)) if k not in gone]
    words = [Word(at[k], at[k] + 0.12, dict(other).get(k, said[k])) for k in now]
    took = [at[k] + (moved if k >= 5 else 0.0) for k in now]
    (s,), _ = plans(take, words, took, {**r, "until": r["until"] + 1})
    return now[s.doc["on"][0]]


def test_a_mark_finds_its_own_word_again(tmp_path):
    assert _marked_on(tmp_path) == 7  # the nearer one of two that are the same
    assert _marked_on(tmp_path, moved=0.05) == 7  # heard again a little later
    assert _marked_on(tmp_path, moved=-0.06) == 7
    assert _marked_on(tmp_path, gone={7}) == 6  # the same word right beside it stands in for it
    assert _marked_on(tmp_path, gone={6, 7}) == 8  # both are cut: the next word that is there
    assert _marked_on(tmp_path, gone={7}, other={6: "to"}) == 8  # another word a moment before is not the one
    assert _marked_on(tmp_path, gone={6, 7}, other={9: "two"}) == 8  # the same word 0.3 s later is another one


def test_the_numbers_wait_for_their_word(tmp_path):
    score = made(tmp_path, "bars", start={"word": "decades"}).score
    words, _ = case("bars")
    said = next(w.t0 for w in words if w.text == "decades")
    on = [n["on"][0] for n in score["nodes"] if n["id"].startswith("bar")]
    assert on.count(0) == 22  # the first of them stand from the start: an axis alone says nothing
    assert min(f for f in on if f) == round(said * 30) - round(words[0].t0 * 30) == score["facts"][0]["f"]


def test_a_file_that_changes_while_it_is_drawn(tmp_path, monkeypatch):
    words, data = case("bars")
    (s,), _ = plans(tmp_path, words, [w.t0 for w in words], row(words, data))
    other = numbers.T.parse("temperature.csv", (tmp_path / "data" / "temperature.csv").read_bytes() + b"2026,1.1\n")
    monkeypatch.setattr(numbers.T, "fresh", lambda take, name: other)
    with pytest.raises(M.Refused, match="was changed just now"):
        M.make(s, words, 30.0, 60.0, M.style_of({}), (1920, 1080), take=tmp_path)
