"""rushes project overview / new / example / add / show: a project from its first file on."""

from __future__ import annotations

import json

import pytest

from rushes import project_desk
from rushes.cli import main
from rushes.contract import RushesError
from rushes.footage import owed, sources
from rushes.footage.terms import of
from rushes.util import jsave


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


def test_a_copy_keeps_whom_it_owes(tmp_path):
    """A found file, a reel and a Short of another project: each copy says whom to credit, as the original does."""
    found, reel, run = tmp_path / "found", tmp_path / "reel", tmp_path / "old" / "_rushes" / "x"
    for d in (found, reel, run / "out", run / "work"):
        d.mkdir(parents=True)
    clip, wall, short = found / "walk.mkv", reel / "wall.mp4", run / "out" / "short_1.mp4"
    for p in (clip, wall, short):
        p.write_bytes(p.name.encode())
    doc = {"title": "Walk", "maker": "Jane Doe", "page": "https://commons.wikimedia.org/wiki/File:Walk.webm"}
    doc |= {"kind": "video", "licence": of("CC BY 4.0")[0], "sha256": sources.sha256(clip)}
    sources.write(clip, doc)
    jsave(wall.with_suffix(".json"), {"file": "wall.mp4", "sources_shown": {"walk": doc}})
    jsave(
        run / "out" / "shorts.json",
        {"schema": "rushes.shorts/2", "items": [{"file": str(short), "t0": 0.0, "t1": 1.0, "shown": {"walk": doc}}]},
    )
    take = tmp_path / "take"
    take.mkdir()
    got = project_desk.add(take, [str(p) for p in (clip, wall, short)])
    assert [s["name"] for s in got["sources"]] == ["short_1.mp4", "walk.mkv", "wall.mp4"]
    for p in (clip, wall, short):
        (whose,) = owed.of_file(take / p.name).values()
        assert whose and whose["maker"] == "Jane Doe", p.name
    assert sources.read(take / "walk.mkv")["sha256"] == doc["sha256"]


def test_two_files_never_share_one_list(tmp_path):
    take = tmp_path / "take"
    take.mkdir()
    for d, name in (("a", "wall.mp4"), ("b", "wall.mkv")):
        (tmp_path / d).mkdir()
        (tmp_path / d / name).write_bytes(b"x")
        jsave(tmp_path / d / "wall.json", {"file": name, "sources_shown": {"walk": None}})
    with pytest.raises(RushesError, match="two files need it"):
        project_desk.add(take, [str(tmp_path / "a/wall.mp4"), str(tmp_path / "b/wall.mkv")])
    assert not list(take.iterdir())


def test_a_source_beside_a_link_goes_along_and_first(tmp_path, monkeypatch):
    from rushes.serve import home

    clip, link, take = tmp_path / "walk.mkv", tmp_path / "links" / "walk.mkv", tmp_path / "take"
    take.mkdir()
    link.parent.mkdir()
    clip.write_bytes(b"x")
    try:
        link.symlink_to(clip)
    except OSError:
        pytest.skip("no links here")
    doc = {"title": "Walk", "maker": "Jane Doe", "page": "https://commons.wikimedia.org/wiki/File:Walk.webm"}
    sources.write(link, doc | {"kind": "video", "licence": of("CC BY 4.0")[0], "sha256": sources.sha256(clip)})
    real = home.copy_new

    def copies(into, src, name):
        assert (take / "walk.json").is_file()  # a copy never lies there without it
        real(into, src, name)

    monkeypatch.setattr(home, "copy_new", copies)
    project_desk.add(take, [str(link)])
    assert [d["maker"] for d in owed.of_file(take / "walk.mkv").values()] == ["Jane Doe"]


def test_a_copy_that_was_cut_off_can_be_made_again(tmp_path):
    clip, take = tmp_path / "walk.mkv", tmp_path / "take"
    take.mkdir()
    clip.write_bytes(b"x")
    sources.beside(clip).write_text("{}")
    sources.beside(take / "walk.mkv").write_text("{}")  # the first try came this far
    assert project_desk.add(take, [str(clip)])["added"] == ["walk.mkv"]


@pytest.mark.parametrize("stops", ["no space", "somebody else was first", "right after it is there"])
def test_a_note_never_stays_behind_without_its_copy(stops, tmp_path, monkeypatch):
    from rushes.serve import home

    clip, own, take = tmp_path / "walk.mkv", tmp_path / "own.mkv", tmp_path / "take"
    take.mkdir()
    for f in (clip, own):
        f.write_bytes(b"x")
    sources.beside(clip).write_text("{}")
    real = home.copy_new

    def copies(into, src, name):
        if name == "own.mkv":
            return real(into, src, name)
        if stops == "no space":
            raise OSError(28, "No space left on device")
        (take / name).write_bytes(b"x")
        raise home.Exists(name) if stops == "somebody else was first" else KeyboardInterrupt

    monkeypatch.setattr(home, "copy_new", copies)
    with pytest.raises((OSError, home.Exists, KeyboardInterrupt)):
        project_desk.add(take, [str(own), str(clip)])
    left = {p.name for p in take.iterdir()}
    note = sources.beside(clip).name
    assert (
        left
        == {
            "no space": {"own.mkv"},  # the one before it was finished
            "somebody else was first": {"own.mkv", "walk.mkv"},  # and theirs owes nobody what ours does
            "right after it is there": {"own.mkv", "walk.mkv", note},
        }[stops]
    )


def test_a_source_file_is_never_replaced(tmp_path):
    clip, take = tmp_path / "walk.mkv", tmp_path / "take"
    take.mkdir()
    clip.write_bytes(b"x")
    sources.beside(clip).write_text("{}")
    sources.beside(take / "walk.mkv").write_text("mine")
    with pytest.raises(RushesError, match="nothing was copied|already in"):
        project_desk.add(take, [str(clip)])
    assert [p.name for p in take.iterdir()] == ["walk.mkv.source.json"]
    assert sources.beside(take / "walk.mkv").read_text() == "mine"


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
