"""The blind comparison of two sets of storyboards counts for the right side."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from rushes.llm import TierAnswer

spec = importlib.util.spec_from_file_location("pairs", Path(__file__).parents[1] / "scripts/bench_storyboard_pairs.py")
pairs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pairs)


@pytest.mark.parametrize(("flip", "pick", "vote"), [(False, "first", -1), (False, "second", 1), (True, "first", 1), (True, "second", -1), (True, "equal", 0)])  # fmt: skip
def test_an_answer_counts_for_the_one_it_names(monkeypatch, flip, pick, vote):
    asked = []

    def ask(cfg, system, user, schema, **kw):
        asked.append(user)
        return TierAnswer({"reason": "r", "pick": pick}, "hosted", "")

    monkeypatch.setattr(pairs.llm, "ask_tiers", ask)
    monkeypatch.setattr(pairs, "bound", lambda ctx: __import__("contextlib").nullcontext())
    assert pairs.ask(SimpleNamespace(), {}, "", "friend", "OLDVIDEO", "NEWVIDEO", "", flip)[0] == vote
    first, second = asked[0].split("FIRST")[1].split("SECOND")
    assert ("NEWVIDEO" in first) == flip and ("OLDVIDEO" in second) == flip
    assert not any(w in asked[0].replace("OLDVIDEO", "").replace("NEWVIDEO", "").lower() for w in ("newer", "older", "version"))


def test_who_won():
    assert pairs.verdict([1, 1, 1, 1, -1, -1]) == "new" and pairs.verdict([-1] * 5 + [1]) == "old"
    assert pairs.verdict([1, 1, 1, -1, -1, 1]) == "new" and pairs.verdict([1, 1, 1, -1, -1, -1]) == "tie"
    assert pairs.verdict([1, 1, 0, 0, 0, 0]) == "tie" and pairs.verdict([1, None]) == "?"
    assert pairs.chance(5, 0) == pytest.approx(1 / 32) and pairs.chance(0, 0) == 1.0


def test_a_recording_with_one_storyboard_is_named(tmp_path, capsys):
    for side, names in (("old", ("a", "b")), ("new", ("a",))):
        (tmp_path / side).mkdir()
        for n in names:
            (tmp_path / side / f"{n}.json").write_text(json.dumps({"ok": False}))
    got, missing = pairs.both(tmp_path / "old", tmp_path / "new")
    assert got == {} and missing == ["a", "b"]


def test_the_judges_read_what_a_picture_really_shows(tmp_path):
    slide = {"kind": "still", "file": "Slide1.png", "until_then": {"kind": "clip", "file": "x.mp4"}}
    doc = {"beats": [{"seen": slide}, {"seen": {"kind": "speaker"}}]}
    assert pairs.truly(doc, tmp_path) is doc
    (tmp_path / "pictures.json").write_text(json.dumps({"Slide1.png": "only a title", "x.mp4": "a dog"}))
    got = pairs.truly(doc, tmp_path)["beats"][0]["seen"]
    from rushes.storyboard import board

    later = {"kind": "clip", "file": "y.mp4", "more": [{"file": "Slide1.png", "start": {"word": "x"}, "shows": "only a title"}]}
    assert "then only a title (Slide1.png)" in board.seen_text(later).lower().replace("slide1", "Slide1")
    assert got["shows"] == "only a title" and got["until_then"]["shows"] == "a dog" and "shows" not in slide
