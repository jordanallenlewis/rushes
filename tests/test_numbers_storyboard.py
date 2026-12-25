"""Numbers on a part of the storyboard: the command line, an agent and the page write one row, which the build draws."""

import json

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import edit_log
from rushes.agent import tools
from rushes.artifacts import read_artifact
from rushes.cli import main
from rushes.contract import RushesError
from rushes.edit_log import settle
from rushes.scenes import numbers
from rushes.storyboard import approve
from tests.number_scenes import folder

from .test_serve_storyboard import A, C, client, send, show, take  # noqa: F401 - the fixtures
from .test_storyboard_steer import it  # noqa: F401

DATA = {"kind": "bars", "file": "temperature.csv", "title": "It is getting warmer", "source": "NASA GISTEMP v4"}
CHANGE = {"do": "numbers", "part": 1, "data": DATA}


@pytest.fixture
def board(it):  # noqa: F811
    folder(it.take)
    return it


def rows(take):  # noqa: F811
    state = edit_log.add_up(**edit_log.load(take))["entries"]
    return {k: v for k, v in state.items() if k.startswith("scenes/")}


def test_numbers_come_change_and_go(board):
    board.do(CHANGE)
    ((entry, row),) = rows(board.take).items()
    assert row["file"] == "harbour.mov" and row["scene"]["data"]["sha256"] and entry.startswith('scenes/{"file":"harbour.mov"')
    (shown,) = board.view()["parts"][0]["numbers"]
    assert shown["data"]["title"] == DATA["title"] and shown["problem"] == ""
    assert [t["file"] for t in board.view()["tables"]] == [
        "carbon-dioxide.csv", "earthquakes.csv", "hurricane.csv", "temperature.csv"]  # fmt: skip
    board.do({**CHANGE, "data": {**DATA, "title": "Warmer every year"}, "word": "boat"})
    ((_, row),) = rows(board.take).items()  # one picture on a part: the new one stands in for the old one
    assert row["scene"]["data"]["title"] == "Warmer every year"
    board.do({"do": "no_numbers", "part": 1})
    assert rows(board.take) == {} and "numbers" not in board.view()["parts"][0]


@pytest.mark.parametrize(
    "data, says",
    [
        ({"file": "none.csv"}, "no none.csv"),
        ({"file": "../harbour.mov"}, "not the name of a table"),
        ({"kind": "pie"}, "pie"),
        ({"marks": [{"x": 2024, "word": "sailor"}]}, "not said"),
        ({"title": "Up by 7 degrees"}, "7"),
        ({"marks": [{"x": 2024, "t": 9999.0}]}, "is not said while"),
        ({"title": "Extraordinarilyunbreakablelongheadlineword"}, "cannot be drawn"),
    ],
)
def test_what_cannot_be_drawn_changes_nothing(board, data, says):
    with pytest.raises(RushesError) as e:
        board.do({"do": "title", "text": "Other"}, {**CHANGE, "data": {**DATA, **data}})
    assert says in e.value.message and not (board.take / "edit-log.ndjson").exists()


def test_one_document_everywhere(board, client, capsys):  # noqa: F811
    argv = ["storyboard", "edit", str(board.take), f"--do={json.dumps([CHANGE])}", "--json"]
    assert main(argv) == 0, capsys.readouterr().out
    capsys.readouterr()
    ((entry, by_hand),) = rows(board.take).items()
    mcp = tools.argv_for("rushes_storyboard_edit", {"take": str(board.take), "changes": [CHANGE]}, board.take.parent)
    assert json.loads(next(a for a in mcp if a.startswith("--do=")).removeprefix("--do=")) == [CHANGE]
    got = show(client)
    (scene,) = got["scenes"]
    assert scene["part"] == A and scene["entry"] == entry and scene["score"]["nodes"]
    assert got["numbers"]["parts"][A][0]["data"] == by_hand["scene"]["data"] and got["numbers"]["parts"][A][0]["problem"] == ""
    # the page takes it away and puts the same one back
    assert send(client, {"op": "x1", "say": "x", "set": [{"entry": entry, "drop": True}]}).status_code == 200
    assert show(client)["scenes"] == []
    assert send(client, {"op": "x2", "say": "x", "set": [{"entry": entry, "to": by_hand}]}).status_code == 200
    settle(board.take)
    assert read_artifact(board.take / "edits.json", "edits")["scenes"] == [by_hand]
    assert edit_log.load(board.take)["operations"][-1]["op"] == "x2"  # the file says what the log says: no change of its own


def test_the_page_sends_nothing_else(board, client):  # noqa: F811
    board.do(CHANGE)
    ((entry, row),) = rows(board.take).items()
    for bad in (
        {**row, "t": 5000.0, "until": 5001.0},
        {**row, "file": "x"},
        {"t": 1.0, "hide": True},
        {**row, "scene": {"data": {}}},
    ):
        assert send(client, {"op": "bad", "say": "x", "set": [{"entry": entry, "to": bad}]}).status_code == 400


def test_a_file_that_was_changed_is_said(board, client):  # noqa: F811
    board.do(CHANGE)
    path = board.take / "data" / "temperature.csv"
    stamp = show(client)["stamp"]
    path.write_text(path.read_text().replace("1.28", "1.29"))
    got = show(client, stamp=stamp)
    assert got["scenes"] == [] and "was changed" in got["numbers"]["parts"][A][0]["problem"]
    assert any("was changed" in n for n in board.view()["notices"])


def test_an_approval_is_about_the_numbers_too(board):
    approve.approve(board.take, board.run, "talking-head", seen=board.view()["approval"]["seen"], profile=board.prof)
    board.do(CHANGE)
    got = board.view()["approval"]
    assert got["state"] == "changed" and [c["id"] for c in got["changes"]] == [A]
    approve.approve(board.take, board.run, "talking-head", seen=got["seen"], profile=board.prof)
    assert board.view()["approval"]["state"] == "approved"


def test_a_look_at_the_part_shows_them(board):
    from PIL import Image

    from rushes import looks

    board.do(CHANGE)
    got = looks._storyboard(board.take, board.run, board.prof, "1")[0]
    assert got[3]["drawn"] and got[3]["file"] == "temperature.csv" and Image.open(got[0]).size == (1920, 1080)


def test_two_recordings_with_a_word_at_the_same_second():
    row = {"file": "a.mp4", "t": 12.0}
    assert edit_log.key_of("scenes", row) == 'scenes/{"file":"a.mp4","t":12.0}'.removeprefix("scenes/")
    assert edit_log.key_of("scenes", {"t": 12.0}) == "12" != edit_log.key_of("scenes", row)
    assert numbers.is_one({"data": {}}) and not numbers.is_one({"steps": []}) and C
