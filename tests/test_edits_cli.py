"""rushes edits: the history from the command line (#850)."""

import json

import pytest

from rushes import edit_history, edit_log
from rushes.cli import main

WORDS = {"t": 4, "text": "Hi"}


@pytest.fixture
def take(tmp_path):
    t = tmp_path / "take"
    t.mkdir()
    (t / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [1]}))
    return t


def change(take, say, entry, to, **more):
    row = edit_history.row("person", say=say, set=[{"entry": entry, "to": to}], **more)
    edit_log.write(take, [row])
    return row["op"]


@pytest.fixture
def edits(take, capsys):
    def call(action, *what, code=0, text=False):
        args = ["edits", action, str(take), *what, *([] if text else ["--json"])]
        assert main(args) == code
        out = capsys.readouterr().out
        return out if text else json.loads(out)["data" if code == 0 else "error"]

    return call


def now(take):
    return {k: v for k, v in json.loads((take / "edits.json").read_text()).items() if k != "schema"}


def test_list_undo_redo_by_the_start_of_an_id(take, edits):
    a = change(take, "Cut the second sentence", "cut/2", 2)
    change(take, "Other caption", "captions/4", WORDS)
    text = edits("list", text=True)
    assert a[:8] in text and "Cut the second sentence" in text and "person" in text
    assert "Undone: Cut the second sentence." in edits("undo", a[:8], text=True)
    assert now(take) == {"cut": [1], "captions": [WORDS]}
    assert edits("redo")["changed"] and now(take)["cut"] == [1, 2]


def test_a_later_change_that_needs_it_is_named_first(take, edits):
    a = change(take, "Bring the sentence back", "keep/3", 3)
    b = change(take, "Its caption", "captions/4", WORDS, needs=["keep/3"])
    said = edits("undo", a, text=True)
    assert "Its caption" in said and "--together" in said and now(take)["keep"] == [3]
    trial = edits("undo", a, "--together", "--dry-run")
    assert not trial["changed"] and now(take)["keep"] == [3]
    assert edits("undo", a, "--together")["changed"] and now(take) == {"cut": [1]}
    assert b in edit_log.add_up(**edit_log.load(take))["undone"]


def test_undo_only_this_one(take, edits):
    a = change(take, "First words", "captions/4", WORDS)
    b = change(take, "Second words", "captions/4", WORDS | {"text": "Ho"})
    assert "--only" in edits("undo", a, text=True)
    assert edits("undo", a, "--only")["changed"] and now(take)["captions"][0]["text"] == "Ho"
    edits("undo", b)
    assert "captions" not in now(take), "the first words stay undone"


def test_name_compare_back_forget(take, edits):
    edits("name", "First", "try")
    change(take, "Cut the second sentence", "cut/2", 2)
    (first,) = edits("list")["versions"]
    assert first["name"] == "First try"
    assert [r["say"] for r in edits("compare", first["op"])["differences"]] == ["A cut: only in the second"]
    edits("back", first["op"][:8])
    assert now(take) == {"cut": [1]}
    assert edits("compare", first["op"], text=True).strip() == "the same edits"
    edits("forget", first["op"])
    assert edits("list")["versions"] == []


def test_wrong_use_is_said(edits):
    for action in ("back", "name", "forget", "compare"):
        assert edits(action, code=2)["kind"] == "usage"
    assert edits("undo", "nothing-like-it", code=2)["kind"] == "usage"


def test_an_option_that_does_nothing_here_is_refused(take, edits):
    """``back --only`` would undo everything all the same: it is said, and nothing is done."""
    change(take, "Cut the second sentence", "cut/2", 2)
    before = now(take)
    for action, *what in (["back", "start"], ["redo"], ["name", "x"], ["list"], ["forget", "x"], ["compare", "start"]):
        for option in ("--only", "--together"):
            assert option in edits(action, *what, option, code=2)["message"]
    for action, *what in (["list"], ["compare", "start"]):
        for option in ("--dry-run", "--markdown"):
            assert option in edits(action, *what, option, code=2)["message"]
    assert "junk" in edits("list", "junk", code=2)["message"]
    assert "--only" in edits("undo", "--only", "--together", code=2)["message"]
    assert now(take) == before and edits("list")["versions"] == []


def test_the_table_is_printed(capsys):
    assert main(["edits", "table"]) == 0
    assert capsys.readouterr().out.startswith("# What each edit makes again")
