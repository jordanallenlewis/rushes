"""`rushes edits leave-out`: a stretch of the recording leaves the video as one change."""

import json

import pytest

from rushes import edit_history, edit_log
from rushes.cli import main
from rushes.contract import RushesError
from rushes.leave_out import leave_out, stretch

SAID = [dict(id=i, t0=a, t1=b, text="x") for i, (a, b) in enumerate([(0.5, 3), (3.4, 6.5), (7, 12), (13, 15)])]


@pytest.mark.parametrize(
    ("text", "want"),
    [("0:05-0:12", (5, 12)), ("5-12.5", (5, 12.5)), ("1:02:03-1:02:04", (3723, 3724)), ("0:00-0:06.4", (0, 6.4))],
)
def test_a_stretch_is_written_as_people_write_times(text, want):
    assert stretch(text) == want


@pytest.mark.parametrize(
    "text", ["", "5", "12-5", "5-5", "a-b", "1-2-3", "0-0.0002", "1:00.001-1:00.002", "0-" + "9" * 400, "9" * 30 + ":00-1"]
)
def test_anything_else_is_refused_with_an_example(text):
    with pytest.raises(RushesError) as e:
        stretch(text)
    assert "0:05-0:12" in e.value.fix


@pytest.mark.parametrize("dash", "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d")
def test_a_dash_from_a_text_program_or_a_phone_is_a_dash(dash):
    assert stretch(f"0:05{dash}0:12") == stretch(f"0:05 {dash} 0:12") == (5, 12)
    with pytest.raises(RushesError):
        stretch(f"0:05{dash}{dash}0:12")


def test_only_what_lies_in_the_stretch_goes(tmp_path):
    (tmp_path / "edits.json").write_text(json.dumps({"keep": [1, 3], "cut": [3]}))
    got = leave_out(tmp_path, SAID, "0:00-0:06", "person")
    assert got["changed"] and got["sentences"] == [0, 1]
    doc = json.loads((tmp_path / "edits.json").read_text())
    assert doc["cut"] == [0, 1, 3] and doc["keep"] == [3]
    assert doc["cut_spans"] == ["main:0-6000"]
    assert "stays" not in got["say"]
    again = leave_out(tmp_path, SAID, "0:00-0:06", "person")
    assert not again["changed"] and "already" in again["say"]


def test_a_sentence_that_runs_over_the_end_is_named(tmp_path):
    got = leave_out(tmp_path, SAID, "0:00-0:09", "person")
    assert got["sentences"] == [0, 1] and "The sentence at 0:07-0:12 lies mostly outside it and stays" in got["say"]


def test_one_undo_takes_it_back(tmp_path):
    (tmp_path / "edits.json").write_text(json.dumps({"keep": [1]}))
    assert not leave_out(tmp_path, SAID, "0:00-0:06", "person", dry=True)["changed"]
    assert json.loads((tmp_path / "edits.json").read_text()) == {"keep": [1]}
    leave_out(tmp_path, SAID, "0:00-0:06", "person")
    assert len(edit_history.view(edit_log.load(tmp_path))["changes"]) == 1
    edit_history.act(tmp_path, "undo", by="person")
    doc = json.loads((tmp_path / "edits.json").read_text())
    assert doc["keep"] == [1] and not doc.get("cut") and not doc.get("cut_spans")


def test_the_command_says_what_it_did(tmp_path, capsys):
    assert main(["edits", "leave-out", str(tmp_path), "0:01-0:02", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert "Left out 0:01-0:02 of the recording" in json.dumps(data)
    assert json.loads((tmp_path / "edits.json").read_text())["cut_spans"] == ["main:1000-2000"]


def test_a_stretch_after_the_end_is_refused(tmp_path):
    with pytest.raises(RushesError, match="ends at 0:15"):
        leave_out(tmp_path, SAID, "9:00-9:10", "person", length=15.0)
    assert not (tmp_path / "edits.json").exists()


def test_a_stretch_that_was_put_in_by_hand_goes_out_whole(tmp_path):
    (tmp_path / "edits.json").write_text(
        json.dumps({"schema": "rushes.edits/2", "keep_spans": ["main:1000-2000", "main:8000-9000"]})
    )
    leave_out(tmp_path, [], "0:00-0:06", "person")
    doc = json.loads((tmp_path / "edits.json").read_text())
    assert doc["keep_spans"] == ["main:8000-9000"]
    held = sorted(tuple(map(int, s.split(":")[1].split("-"))) for s in doc["cut_spans"])
    assert held[0][0] == 0 and held[-1][1] == 6000 and all(a[1] == b[0] for a, b in zip(held, held[1:]))
    edit_history.act(tmp_path, "undo", by="person")
    doc = json.loads((tmp_path / "edits.json").read_text())
    assert doc["keep_spans"] == ["main:1000-2000", "main:8000-9000"] and not doc.get("cut_spans")
