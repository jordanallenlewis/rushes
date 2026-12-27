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
        "interrupted": False,
    }  # fmt: skip
    assert "cut failed" in got["next"]
    assert main(["project", "show", str(take), "-p", "talking-head"]) == 0
    assert "no words were heard" in capsys.readouterr().out


def _stand(monkeypatch, run, stages, **more):
    """``show`` of a project in this state: (its step, its sentence)."""
    from rushes.pipeline import STATE_SCHEMA
    from rushes.profiles import load

    run.mkdir(parents=True, exist_ok=True)
    (run / "state.json").write_text(json.dumps({"schema": STATE_SCHEMA, "stages": stages}))
    got = project_desk.show(run.parent.parent, load("talking-head"), run)
    return project_desk._next(got | more)


def test_next_never_asks_for_what_is_done(tmp_path, monkeypatch):
    from rushes import signoff

    take = tmp_path / "take"
    run = take / "_rushes" / "talking-head"
    take.mkdir()
    (take / "a.mp4").write_bytes(b"x")
    board = lambda state: {"storyboard": {"state": state}}  # noqa: E731
    assert _stand(monkeypatch, run, {}, **board("made"))[0] == "approve"  # it is made: never "make" again
    assert _stand(monkeypatch, run, {}, **board("unfinished"))[0] == "make"
    assert _stand(monkeypatch, run, {}, **board("none"), asks_first=True)[0] == "make"
    assert _stand(monkeypatch, run, {}, **board("approved"))[0] == "run"
    ok = board("approved")
    for cut in ({"status": "failed", "kind": "interrupted", "error": "interrupted"}, {"status": "running"}):
        # stopped by somebody, or its process was killed: nothing is there to repair
        assert _stand(monkeypatch, run, {"ingest": {"status": "done"}, "cut": {**cut, "at": "2"}}, **ok)[0] == "run"
    assert _stand(monkeypatch, run, {"cut": {"status": "failed", "error": "x"}, "scan": {"status": "running"}}, **ok)[0] == "fix"

    at = "2026-01-01T00:00:00Z"
    names = [n for g in signoff.GROUPS.values() for n in g]
    held = {n: {"status": "done", "key": n, "at": at} for n in names} | {"render": {"status": "held", "at": at}}
    assert _stand(monkeypatch, run, held, **ok)[0] == "draft"
    draft = lambda when: {"draft": {"at": when, "current": when >= at}}  # noqa: E731
    assert _stand(monkeypatch, run, held, **ok, **draft("2025"))[0] == "draft"  # it shows an older edit
    assert _stand(monkeypatch, run, held, **ok, **draft("2027"))[0] == "sign"
    late = {**held, "qa": {"status": "failed", "error": "x", "at": "2025-12-31T00:00:00Z"}}  # about the video before this one
    assert _stand(monkeypatch, run, late, **ok, **draft("2027"))[0] == "sign"
    assert _stand(monkeypatch, run, {**late, "cut": {"status": "failed", "error": "x"}}, **ok)[0] == "fix"
    signed = [{"group": g, "state": "signed", "can_sign": True} for g in signoff.ORDER]
    assert _stand(monkeypatch, run, held, **ok, signoff=signed)[0] == "run"
    video = {"outputs": [{"path": "out/master.mp4"}]}
    done = {n: {"status": "done"} for n in names}
    assert _stand(monkeypatch, run, done, **ok, **video)[0] == "done"
    assert _stand(monkeypatch, run, done, **ok, **video, changes_waiting={"say": "x", "approve": False})[0] == "run"


def test_a_change_after_the_last_run_comes_before_the_sign_off(tmp_path, monkeypatch):
    import os
    import time

    from rushes import signoff

    take = tmp_path / "take"
    run = take / "_rushes" / "talking-head"
    take.mkdir()
    (take / "a.mp4").write_bytes(b"x")
    (take / "edits.json").write_text("{}")
    names = [n for g in signoff.GROUPS.values() for n in g]
    held = {n: {"status": "done", "key": n, "at": "2026-01-01T00:00:00Z"} for n in names}
    held["render"] = {"status": "held", "at": "2026-01-01T00:00:05Z"}
    ready = {"storyboard": {"state": "approved"}, "draft": {"at": "2027", "current": True}}
    assert _stand(monkeypatch, run, held, **ready)[0] == "run"
    os.utime(take / "edits.json", (time.time(), 1_700_000_000))
    assert _stand(monkeypatch, run, held, **ready)[0] == "sign"
    stages, before = {"cut": {"at": "2026-01-01T00:00:00Z"}}, "2025-12-31T00:00:00Z"
    assert project_desk._newer(take, stages, "2026-01-02T00:00:00Z")  # a storyboard approved since; edits.json is as it was
    assert not project_desk._newer(take, stages, before)


def test_one_damaged_project_hides_no_other(tmp_path, capsys):
    for name, state in (("bad", '{"stages": {"cut": "done"}}'), ("good", "{}")):
        run = tmp_path / name / "_rushes" / "talking-head"
        run.mkdir(parents=True)
        (tmp_path / name / "a.mp4").write_bytes(b"x")
        (run / "state.json").write_text(state)
    assert [t["take"] for t in _run(capsys, "project", "overview", str(tmp_path))["data"]["takes"]] == ["bad", "good"]


def test_a_version_put_back_waits_for_nothing(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from rushes import edit_effects, history

    run = tmp_path / "run"
    (run / "versions" / "1").mkdir(parents=True)
    for p in (tmp_path / "edits.json", run / "versions" / "1" / "edits.json"):
        p.write_text('{"cut": [3]}')
    turns = [
        {"n": 1, "version": "versions/1"},
        {"n": 2, "version": "versions/2"},
        {"n": 3, "reverted_to": 1, "at": "2026-01-01T00:00:00Z"},
    ]
    monkeypatch.setattr(history, "load", lambda run: {"turns": turns})
    monkeypatch.setattr(edit_effects, "waiting", lambda *a: {"say": "Makes 14 steps again.", "approve": False})
    ctx = SimpleNamespace(take=tmp_path, outdir=run)
    assert project_desk._waiting(ctx) is None
    (run / "storyboard.json").write_text('{"at": "2026-01-02T00:00:00Z"}')  # approved after it was put back
    assert project_desk._waiting(ctx)["say"]
    (run / "storyboard.json").unlink()
    (tmp_path / "edits.json").write_text('{"cut": [4]}')
    assert project_desk._waiting(ctx)["say"]
    # a list somebody emptied, as going back writes it, says the same as no list
    (tmp_path / "edits.json").write_text('{"schema": "rushes.edits/2", "cut": [3], "cut_words": [], "profile": {}}')
    assert project_desk._waiting(ctx) is None
    (tmp_path / "edits.json").write_text("{}")
    assert project_desk._waiting(ctx)["say"]
    (tmp_path / "edits.json").unlink()
    (run / "versions" / "1" / "edits.json").unlink()  # that version had no edits
    (tmp_path / "edit-log.ndjson").write_text("")
    assert project_desk._waiting(ctx) is None


def test_going_back_for_real_is_done(tmp_path, monkeypatch):
    from rushes import edit_effects, history
    from rushes.pipeline import STATE_SCHEMA
    from rushes.profiles import load

    take, run = tmp_path / "take", tmp_path / "take" / "_rushes" / "talking-head"
    (run / "out").mkdir(parents=True)
    (take / "a.mp4").write_bytes(b"x")
    monkeypatch.setattr(edit_effects, "waiting", lambda *a: {"say": "Makes 14 steps again.", "approve": False})

    def step(at: str = "2025-01-01T00:00:00Z") -> str:
        held = {"status": "held", "error": "waits", "at": at}
        (run / "state.json").write_text(
            json.dumps({"schema": STATE_SCHEMA, "stages": {"cut": {"status": "done"}, "render": held}})
        )
        return project_desk.show(take, load("talking-head"), run)["step"]

    for n, edits in enumerate(({"cut": [1]}, {"cut": [1], "cut_words": ["word:a:150-190"]}), 1):
        (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", **edits}))
        (run / "out" / "master.mp4").write_bytes(b"v" * n)
        history.record(run, take)
    assert step() == "run"
    history.revert(run, take, 1)
    assert step() == "done"
    assert step("2999-01-01T00:00:00Z") != "done"  # something ran since
    stopped = {"cut": {"status": "done"}, "shorts": {"status": "running", "at": "2025-01-01T00:00:00Z"}}
    (run / "state.json").write_text(json.dumps({"schema": STATE_SCHEMA, "stages": stopped}))
    assert project_desk.show(take, load("talking-head"), run)["step"] == "run"  # an undo that was stopped since


def test_a_version_put_back_asks_for_no_new_sign_off(tmp_path, monkeypatch):
    """The newer version was still waiting for its sign-offs when somebody went back."""
    take, run = tmp_path / "take", tmp_path / "take" / "_rushes" / "talking-head"
    take.mkdir()
    (take / "a.mp4").write_bytes(b"x")
    held = {"render": {"status": "held", "at": "2026-01-01T00:00:00Z", "error": "waits"}}
    there = {"storyboard": {"state": "approved"}, "outputs": [{"path": "out/master.mp4"}]}
    assert _stand(monkeypatch, run, held, **there)[0] == "run"
    assert _stand(monkeypatch, run, held, **there, put_back=True)[0] == "done"
    failed = {"cut": {"status": "failed", "error": "x"}}
    assert _stand(monkeypatch, run, failed, **there, put_back=True)[0] == "done"
