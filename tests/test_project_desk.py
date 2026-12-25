"""rushes project overview / new / example / add / show: a project from its first file on."""

from __future__ import annotations

import json

import pytest

from rushes import project_desk
from rushes.cli import main
from rushes.contract import RushesError


def _run(capsys, *argv: str) -> dict:
    rc = main([*argv, "--json"])
    env = json.loads(capsys.readouterr().out)
    assert (rc == 0) == env["ok"]
    return env


def test_new_and_example(tmp_path, capsys):
    assert _run(capsys, "project", "new", str(tmp_path / "one"))["data"] == {"take": "one", "sources": []}
    got = _run(capsys, "project", "example", str(tmp_path / "two"))
    assert [s["name"] for s in got["data"]["sources"]] == ["take.mp4"]
    for name in ("one", "two", "profiles", "example", ".hidden", "a:b"):
        env = _run(capsys, "project", "new", str(tmp_path / name))
        assert env["error"]["kind"] == "usage", name
    assert _run(capsys, "project", "new", str(tmp_path / "no" / "where"))["error"]["kind"] == "usage"
    over = _run(capsys, "project", "overview", str(tmp_path))["data"]["takes"]
    assert over == [{"take": "two", "recordings": 1, "projects": []}]  # an empty folder is no project yet


def test_footage_is_copied_and_never_replaces(tmp_path):
    take, card = tmp_path / "take", tmp_path / "card"
    take.mkdir()
    card.mkdir()
    for n in ("a.mp4", "b.wav", "notes.txt"):
        (card / n).write_text(n)
    got = project_desk.add(take, [str(card / "a.mp4"), str(card / "b.wav")])
    assert got["added"] == ["a.mp4", "b.wav"] and (card / "a.mp4").read_text() == "a.mp4"
    (take / "a.mp4").write_text("mine")
    for files in ([], [str(card / "a.mp4")], [str(card / "notes.txt")], [str(card / "gone.mp4")], [str(card)]):
        with pytest.raises(RushesError) as e:
            project_desk.add(take, files)
        assert e.value.kind == "usage"
    assert (take / "a.mp4").read_text() == "mine" and sorted(p.name for p in take.iterdir()) == ["a.mp4", "b.wav"]


def test_all_files_are_looked_at_before_one_is_copied(tmp_path):
    take = tmp_path / "take"
    take.mkdir()
    (tmp_path / "a.mp4").write_text("a")
    with pytest.raises(RushesError):
        project_desk.add(take, [str(tmp_path / "a.mp4"), str(tmp_path / "gone.mp4")])
    assert not list(take.iterdir())


def test_show_says_why_a_build_stopped(tmp_path, capsys):
    take = tmp_path / "take"
    run = take / "_rushes" / "talking-head"
    run.mkdir(parents=True)
    (take / "a.mp4").write_bytes(b"x")
    fresh = _run(capsys, "project", "show", str(take), "-p", "talking-head")["data"]
    assert fresh["next"] == "Make the storyboard." and fresh["stopped"] is None and fresh["outputs"] == []
    stages = {
        "ingest": {"status": "done", "at": "1"},
        "cut": {"status": "failed", "at": "2", "error": "no words were heard", "fix": "add a transcript"},
        "render": {"status": "failed", "at": "3", "error": "the cut is missing"},
    }
    (run / "state.json").write_text(json.dumps({"schema": 3, "stages": stages}))
    from rushes.pipeline import STATE_SCHEMA

    (run / "state.json").write_text(json.dumps({"schema": STATE_SCHEMA, "stages": stages}))
    got = _run(capsys, "project", "show", str(take), "-p", "talking-head")["data"]
    assert got["stopped"] == {
        "stage": "cut", "state": "failed", "why": "no words were heard", "fix": "add a transcript", "others": ["render"],
    }  # fmt: skip
    assert "cut failed" in got["next"]
    assert main(["project", "show", str(take), "-p", "talking-head"]) == 0
    assert "no words were heard" in capsys.readouterr().out
