"""The score of an edit against the look it follows (#1049)."""

from __future__ import annotations

import copy

from rushes import profiles
from rushes.look import save
from rushes.look.match import compare, text_report

from .test_look_propose import CAPTIONS, _v

OTHER = copy.deepcopy(CAPTIONS)
OTHER["values"] |= {
    "text.serif": _v(False), "text.pen": _v(0.2), "text.upper": _v(False), "text.size": _v(0.09), "text.y": _v(0.92), "text.outline": _v(0.0),
    "text.entrance": _v("none"), "colour.ink": _v("#40a0ff"), "colour.accent": _v(""), "colour.job": _v("none"), "sound.music": _v(False),
}  # fmt: skip


def test_the_score_is_honest():
    assert compare(CAPTIONS, CAPTIONS)["score"] == 100 and compare(OTHER, OTHER)["score"] == 100
    assert compare(CAPTIONS, OTHER)["score"] < 40 and compare(OTHER, CAPTIONS)["score"] < 40


def test_each_part_moves_the_score_down():
    for k, v in (
        ("text.serif", False),
        ("colour.ink", "#3060ff"),
        ("text.y", 0.95),
        ("text.entrance", "pop"),
        ("text.kind", "large"),
    ):
        d = copy.deepcopy(CAPTIONS)
        d["values"][k]["value"] = v
        assert compare(CAPTIONS, d)["score"] < 95, k


def test_a_difference_kept_on_purpose_is_named_and_not_counted():
    d = copy.deepcopy(CAPTIONS)
    d["values"]["colour.ink"] = _v("#3060ff")
    less = compare(CAPTIONS, d)["score"]
    got = compare(CAPTIONS, d, [{"part": "ink", "what": "Colour of the words", "why": "You chose: #3060ff."}])
    row = next(p for p in got["parts"] if p["part"] == "ink")
    assert less < got["score"] == 100 and row["on_purpose"] and "You chose" in text_report(got)


def test_no_part_is_listed_twice():
    said = text_report(compare(CAPTIONS, CAPTIONS, [{"part": "hits", "what": "Sounds on changes", "why": "Not read."}]))
    assert said.count("Sounds on changes") == 1


def test_what_could_not_be_told_is_not_counted():
    d = copy.deepcopy(CAPTIONS)
    d["values"]["text.outline"] = _v(0.0, sure=0.3)
    got = compare(CAPTIONS, d)
    assert got["score"] == 100 and next(p for p in got["parts"] if p["part"] == "edge")["score"] is None


def _unread(*names: str) -> dict:
    d = copy.deepcopy(CAPTIONS)
    for n in names:
        d["values"][n]["sure"] = 0.5
    return d


def test_a_look_that_could_hardly_be_read_gives_no_score(tmp_path):
    """#1049, MUST 2: questions nobody answered were taken for differences wanted, and any video scored 100."""
    look = _unread(*CAPTIONS["values"])
    save.save(look, "mine", directory=tmp_path)
    kept = save.load(tmp_path / "mine.toml")["kept"]
    none = copy.deepcopy(CAPTIONS)
    none["values"] = {k: v for k, v in none["values"].items() if not k.startswith(("text", "colour"))} | {"text.kind": _v("none")}
    for edit in (OTHER, none, look):
        got = compare(look, edit, kept)
        assert got["score"] is None and got["why"] and "no score" in text_report(got)
        assert not [p for p in got["parts"] if p["on_purpose"]]


def test_an_open_question_is_unknown_and_not_wanted(tmp_path):
    look = _unread("text.serif")
    save.save(look, "mine", directory=tmp_path)
    got = compare(look, CAPTIONS, save.load(tmp_path / "mine.toml")["kept"])
    row = next(p for p in got["parts"] if p["part"] == "letters")
    assert row["score"] is None and not row["on_purpose"] and got["score"] == 100


def test_words_that_are_gone_are_never_praised():
    """Nothing of the words can be alike where the edit has none, however much of the look was wanted differently."""
    d = copy.deepcopy(CAPTIONS)
    d["values"]["text.kind"] = _v("none")
    kept = [
        {"part": p, "what": p, "why": "You chose."}
        for p in ("letters", "ink", "accent", "place", "entrance", "size", "case", "edge")
    ]
    got = compare(CAPTIONS, d, kept)
    assert got["score"] is None or got["score"] < 40
    assert compare(CAPTIONS, d)["score"] < 40


def test_a_setting_changed_later_is_named(tmp_path):
    save.save(CAPTIONS, "mine", directory=tmp_path)
    file = tmp_path / "mine.toml"
    assert not save.load(file, _settings(file))["kept"]
    file.write_text(file.read_text().replace('text_color = "#ffeecc"', 'text_color = "#3060ff"'))
    kept = save.load(file, _settings(file))["kept"]
    assert [k["part"] for k in kept] == ["ink"] and "changed" in kept[0]["why"]
    d = copy.deepcopy(CAPTIONS)
    d["values"]["colour.ink"] = _v("#3060ff")
    assert compare(CAPTIONS, d, kept)["score"] == 100


def _settings(file):
    return profiles.load(file.stem, [str(file.parent)]).get


def test_the_look_of_a_deleted_profile_does_not_come_back(tmp_path):
    save.save(CAPTIONS, "mine", directory=tmp_path)
    assert save.load(tmp_path / "mine.toml")
    (tmp_path / "mine.toml").write_text('extends = "talking-head"\nchangelog = ["a new one"]\n')
    assert save.load(tmp_path / "mine.toml") is None


def test_a_box_of_another_colour_is_another_look():
    """Black words in a yellow box and black words in a white one scored 100."""
    a, b = copy.deepcopy(CAPTIONS), copy.deepcopy(CAPTIONS)
    for d, plate in ((a, "#ffe14a"), (b, "#2456d6")):
        d["values"] |= {"text.box": _v(1.0), "text.outline": _v(0.0), "text.plate": _v(plate)}
    parts = {p["part"]: p["score"] for p in compare(a, b)["parts"]}
    assert parts["edge"] <= 30 and compare(a, a)["score"] == 100


def test_strangers_that_share_only_what_most_videos_have_score_nothing():
    """Plain white words at the bottom of a wide, silent video, and nothing else alike."""
    a = copy.deepcopy(CAPTIONS)
    a["values"] |= {"text.serif": _v(False), "text.bold": _v(True), "text.pen": _v(0.2), "text.upper": _v(False), "text.y": _v(0.88), "text.size": _v(0.05),
                    "colour.ink": _v("#ffffff"), "colour.accent": _v(""), "colour.job": _v("none"), "text.outline": _v(0.1), "text.entrance": _v("none"), "sound.music": _v(False)}  # fmt: skip
    b = copy.deepcopy(a)
    b["values"] |= {"text.pen": _v(0.1), "text.size": _v(0.09), "text.y": _v(0.5), "text.outline": _v(0.0), "colour.accent": _v("#ff3060"), "colour.job": _v("spoken"),
                    "rhythm.cuts_per_min": _v(40.0), "text.entrance": _v("pop")}  # fmt: skip
    assert compare(a, b)["score"] <= 15
    c = copy.deepcopy(a)
    c["values"]["colour.ink"] = _v("#ffd400")  # one of the parts is off: most of the look is there
    assert 45 <= compare(a, c)["score"] <= 75


def test_captions_flush_left_are_not_where_captions_in_the_middle_are():
    b = copy.deepcopy(CAPTIONS)
    b["values"]["text.side"] = _v("left")
    assert next(p for p in compare(CAPTIONS, b)["parts"] if p["part"] == "place")["score"] == 50


def test_an_answer_that_confirms_the_guess_counts(tmp_path):
    look = _unread("text.serif")
    save.save(look, "mine", answers={"letters": "serif"}, directory=tmp_path)
    held = save.load(tmp_path / "mine.toml")
    got = compare(held["reading"], CAPTIONS, held["kept"])
    assert next(p for p in got["parts"] if p["part"] == "letters")["score"] == 100


def test_a_look_file_somebody_changed_is_no_look(tmp_path):
    import json

    save.save(CAPTIONS, "mine", directory=tmp_path)
    file, held = tmp_path / "mine.toml", tmp_path / "mine.look.json"
    good = json.loads(held.read_text())
    assert save.load(file, _settings(file))
    for change in (
        {"kept": None},
        {"set": []},
        {"set": {"ink": {}}},
        {"reading": []},
        {"reading": {"values": {}}},
        {"reading": {"values": {"text.kind": "x"}}},
        {"id": ""},
    ):
        held.write_text(json.dumps(good | change))
        assert save.load(file, _settings(file)) is None, change


def test_one_word_at_a_time_is_another_look_than_whole_lines():
    word, two = copy.deepcopy(CAPTIONS), copy.deepcopy(CAPTIONS)
    word["values"]["text.single"], two["values"]["text.lines"] = _v(True), _v(2)
    assert compare(CAPTIONS, word)["score"] < 90 and compare(CAPTIONS, two)["score"] < compare(CAPTIONS, CAPTIONS)["score"]
    assert next(p for p in compare(CAPTIONS, word)["parts"] if p["part"] == "amount")["score"] == 0


def test_a_look_that_is_mostly_unknown_gives_no_score_though_its_words_are_known():
    """`ENOUGH`: that the words stand as captions and are cream says too little to give 100."""
    look = _unread(*(k for k in CAPTIONS["values"] if k not in ("text.kind", "colour.ink")))
    got = compare(look, CAPTIONS)
    assert {p["part"] for p in got["parts"] if p["score"] is not None} == {"words", "ink", "shape"}
    assert got["score"] is None and "Too little" in got["why"]
    most = _unread("text.entrance", "colour.accent", "sound.music")
    assert compare(most, CAPTIONS)["score"] == 100


def test_no_damage_to_a_look_file_stops_the_comparison(tmp_path):
    """Wrong types and a missing `part` stopped it with an error of the program. Whatever stands there: no look, or a score."""
    import json

    save.save(CAPTIONS, "mine", answers={"ink": "#3060ff"}, directory=tmp_path)
    file, held = tmp_path / "mine.toml", tmp_path / "mine.look.json"
    good, now = json.loads(held.read_text()), _settings(file)
    good["reading"]["values"] |= {"text.plate": _v("#ffe14a"), "text.edge_colour": _v("#101010"), "text.big.pen": _v(0.2)}
    assert good["kept"] and good["set"]
    odd = [None, True, 7, -1.5, float("nan"), float("inf"), 10**400, "", "x", "#12", "#zzzzzz", "\ud800", [], [1], {}, {"a": 1}]

    def tried(doc) -> None:
        held.write_text(json.dumps(doc))
        look = save.load(file, now)
        if look is not None:
            for a, b in ((look["reading"], CAPTIONS), (look["reading"], OTHER)):
                assert text_report(compare(a, b, look["kept"])).encode()

    def spots(node, way=()):
        yield way
        for k in list(node) if isinstance(node, dict) else range(len(node)) if isinstance(node, list) else ():
            yield from spots(node[k], (*way, k))

    ways = [w for w in spots(good) if w]
    assert len(ways) > 200
    for *way, last in ways:
        for new in [*odd, KeyError]:
            doc = copy.deepcopy(good)
            node = doc
            for k in way:
                node = node[k]
            if new is KeyError:
                del node[last]
            else:
                node[last] = new
            try:
                tried(doc)
            except Exception as e:  # noqa: BLE001 - the test says where
                raise AssertionError(f"{[*way, last]} = {str(new)[:20]}: {e!r}") from e
    for text in ("", "[]", "7", "null", "[" * 100_000, '{"schema"'):
        held.write_text(text)
        assert save.load(file, now) is None


def test_a_damaged_look_file_is_named_as_such(tmp_path):
    import pytest

    from rushes import cli
    from rushes.contract import RushesError

    save.save(CAPTIONS, "mine", directory=tmp_path)
    prof = profiles.load("mine", [str(tmp_path)])
    held = tmp_path / "mine.look.json"
    held.write_text(held.read_text()[:200])
    with pytest.raises(RushesError, match="damaged"):
        cli._look_match(tmp_path, prof, None)
    held.unlink()
    with pytest.raises(RushesError, match="not made from the look"):
        cli._look_match(tmp_path, prof, None)
