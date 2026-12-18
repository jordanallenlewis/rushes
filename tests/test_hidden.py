"""Remove a take's card from the project list without touching its footage (#268)."""

import hashlib

import pytest

from rushes import hidden
from rushes.cli import call


@pytest.fixture(autouse=True)
def _config(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_CONFIG_DIR", str(tmp_path / "cfg"))


def _tree(p):
    return {str(f.relative_to(p)): hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(p.rglob("*")) if f.is_file()}


@pytest.fixture
def take(tmp_path):
    t = tmp_path / "root" / "take1"
    (t / "_rushes" / "talking-head" / "out").mkdir(parents=True)
    (t / "_rushes" / "talking-head" / "out" / "master.mp4").write_bytes(b"\0" * 64)
    (t / "take.mp4").write_bytes(b"\x01" * 32)
    return t


def test_hide_and_unhide_leave_the_take_byte_for_byte_and_write_outside_it(take, tmp_path):
    before = _tree(take)
    assert hidden.hide(take) == {"take": "take1", "hidden": True, "changed": True}
    assert hidden.hide(take)["changed"] is False  # idempotent
    assert hidden.is_hidden(take) and _tree(take) == before
    assert (tmp_path / "cfg" / hidden.INDEX_NAME).is_file()
    assert hidden.unhide(take) == {"take": "take1", "hidden": False, "changed": True}
    assert not hidden.is_hidden(take) and hidden.unhide(take)["changed"] is False
    assert _tree(take) == before


def test_index_survives_garbage_and_keys_by_resolved_path(take, tmp_path):
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / hidden.INDEX_NAME).write_text("{not json")
    assert hidden.hidden_set() == set()
    link = tmp_path / "alias"
    link.symlink_to(take)
    hidden.hide(link)
    assert hidden.is_hidden(take) and hidden.list_hidden(tmp_path / "root") == [str(take.resolve())]
    assert hidden.list_hidden(tmp_path / "elsewhere") == []


def test_cli_hide_unhide_hidden_and_delete_with_hide(take):
    env, rc = call(["project", "hide", str(take)])
    assert rc == 0 and env["data"]["hidden"] is True
    env, _ = call(["project", "hidden", str(take.parent)])
    assert env["data"]["hidden"] == [str(take.resolve())]
    call(["project", "unhide", str(take)])
    env, _ = call(["project", "delete", str(take), "--all", "--dry-run", "--hide"])
    assert "hidden" not in env["data"] and not hidden.is_hidden(take)  # a dry run changes nothing
    env, rc = call(["project", "delete", str(take), "--all", "--hide"])
    assert rc == 0 and env["data"]["hidden"] is True and hidden.is_hidden(take)
    assert (take / "take.mp4").read_bytes() == b"\x01" * 32  # the footage is never touched
