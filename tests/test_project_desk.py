"""rushes project overview / new / example / add / show: a project from its first file on."""

from __future__ import annotations

import json

import pytest

from rushes import project_desk
from rushes.cli import main
from rushes.contract import RushesError

APPROVED = json.dumps({"parts": [], "unsupported": []})  # an approval, as far as these tests need one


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
        "interrupted": False,
    }  # fmt: skip
    assert "cut failed" in got["next"]
    assert main(["project", "show", str(take), "-p", "talking-head"]) == 0
    assert "no words were heard" in capsys.readouterr().out


def test_what_a_stopped_build_waits_for(tmp_path):
    from rushes.project_desk import stopped, waits_for

    held = {"status": "held", "at": "2026-01-01T10:00:00Z", "error": "The storyboard is waiting for your approval."}
    late = {"status": "failed", "at": "2026-01-01T11:00:00Z", "error": "no space"}
    early = {**late, "at": "2026-01-01T09:00:00Z"}
    assert waits_for({}) is None and waits_for({"cut": {"status": "done"}}) is None
    assert waits_for({"plan": held}) == "storyboard"
    # a check that failed in the build before does not hide what this one waits for, and the other way round
    assert waits_for({"plan": held, "qa": early}) == "storyboard" and stopped({"plan": held, "qa": early})["stage"] == "plan"
    assert waits_for({"plan": held, "cut": late}) is None and stopped({"plan": held, "cut": late})["stage"] == "cut"
    # a storyboard can hold the render too, when only that was asked for
    assert waits_for({"render": held}) == "storyboard"
    assert waits_for({"render": {**held, "error": "review.signoff is on and the final render needs cut signed"}}) == "signoff"
    assert waits_for({"plan": held}, tmp_path) == "storyboard"
    (tmp_path / "storyboard.json").write_text(APPROVED)
    assert waits_for({"plan": held}, tmp_path) is None


def test_a_hold_that_is_over_is_no_wait(tmp_path):
    from rushes import signoff
    from rushes.project_desk import ready, stopped, waits_for

    held = {"status": "held", "at": "2026-01-01T10:00:00Z", "error": "The storyboard is waiting for your approval."}
    done = {"status": "done", "key": "k", "at": "2026-01-01T12:00:00Z"}
    assert waits_for({"plan": held, "cut": done}) is None, "a build went on since"
    assert waits_for({"plan": held, "analyze": done}) == "storyboard", "a light step ends whenever it is done"
    same = {"status": "failed", "at": held["at"], "error": "no space"}
    got = stopped({"plan": held, "cut": same})
    assert waits_for({"plan": held, "cut": same}) is None and got["stage"] == "cut" and got["others"] == ["plan"]
    (tmp_path / "storyboard.json").write_text(APPROVED)
    assert ready({"plan": held}, tmp_path) == "storyboard" and ready({"plan": done}, tmp_path) is None

    stages = {n: done for names in signoff.GROUPS.values() for n in names}
    stages["render"] = {
        **held,
        "at": "2026-01-01T13:00:00Z",
        "error": "review.signoff is on and the final render needs cut signed",
    }
    assert waits_for(stages, tmp_path) == "signoff"
    doc = signoff.load(tmp_path)
    for group in signoff.GROUPS:
        doc = signoff.sign(doc, group, signoff.fingerprints(stages), at="2026-01-01T14:00:00Z")
    signoff.save(tmp_path, doc)
    assert waits_for(stages, tmp_path) is None, "all three are signed: nothing waits for the person"
    assert ready(stages, tmp_path) == "signoff"


def test_stopped_names_the_wait_that_is_on(tmp_path):
    from rushes.project_desk import stopped

    sign = {"status": "held", "at": "2026-01-01T10:00:00Z", "error": "review.signoff is on and the final render needs cut signed"}
    board = {"status": "held", "at": "2026-01-01T11:00:00Z", "error": "The storyboard is waiting for your approval."}
    assert stopped({"render": sign, "plan": board})["stage"] == "plan", "the newest, not the first"
    assert stopped({"plan": board, "cut": {"status": "done", "at": "2026-01-01T12:00:00Z"}}) is None, "the build went on"
    assert stopped({"plan": board}, tmp_path)["stage"] == "plan"
    (tmp_path / "storyboard.json").write_text(APPROVED)
    assert stopped({"plan": board}, tmp_path) is None, "approved since"


def test_show_says_that_the_build_can_go_on(tmp_path, capsys):
    from rushes.pipeline import STATE_SCHEMA

    take = tmp_path / "take"
    run = take / "_rushes" / "talking-head"
    (run / "out").mkdir(parents=True)
    (take / "a.mp4").write_bytes(b"x")
    (run / "out/master.mp4").write_bytes(b"x")  # the video of an earlier build
    held = {"status": "held", "at": "2026-01-01T10:00:00Z", "error": "The storyboard is waiting for your approval."}
    failed = {"status": "failed", "at": "2026-01-01T09:00:00Z", "error": "pauses"}
    (run / "state.json").write_text(json.dumps({"schema": STATE_SCHEMA, "stages": {"plan": held, "qa": failed}}))
    (run / "storyboard.json").write_text(APPROVED)
    got = _run(capsys, "project", "show", str(take), "-p", "talking-head")["data"]
    assert got["ready"] == "storyboard" and got["next"] == "The storyboard is approved. Run it."


def test_a_damaged_storyboard_does_not_take_the_list_away(tmp_path):
    from rushes.project_desk import waits_for

    run = tmp_path / "take" / "_rushes" / "talking-head"
    (run / "work/storyboard").mkdir(parents=True)
    held = {"plan": {"status": "held", "at": "2026-01-01T10:00:00Z", "error": "waiting for your approval"}}
    for proposal in ("null", "[]", "{", '"x"'):
        for approved in ("[]", "null", "{}"):
            (run / "work/storyboard/proposal.json").write_text(proposal)
            (run / "storyboard.json").write_text(approved)
            assert waits_for(held, run) == "storyboard", "what cannot be read approves nothing"


def test_a_check_of_an_older_video_is_not_why_it_stopped(tmp_path):
    from rushes.project_desk import stopped

    qa = {"status": "failed", "at": "2026-01-01T10:00:00Z", "error": "pauses"}
    render = {"status": "done", "at": "2026-01-01T09:00:00Z"}
    assert stopped({"render": render, "qa": qa})["stage"] == "qa"
    assert stopped({"render": {**render, "at": qa["at"]}, "qa": qa})["stage"] == "qa", "in the same second"
    assert stopped({"render": {**render, "at": "2026-01-01T11:00:00Z"}, "qa": qa}) is None, "a newer video, not checked yet"
    row = {
        "running": False,
        "sources": [1],
        "storyboard": {"state": "none"},
        "asks_first": False,
        "ready": None,
        "signoff": [],
        "changes_waiting": None,
    }
    row |= {"steps": {"render": "done", "qa": "failed"}, "stopped": None, "outputs": [{"path": "out/master.mp4"}]}
    assert "has not been checked" in project_desk._next(row)[1]


def test_a_damaged_state_file_breaks_nothing(tmp_path):
    from rushes.project_desk import _state, stopped, waits_for

    for stages in (
        None,
        3,
        [],
        "x",
        {"plan": None},
        {"plan": 3},
        {"plan": ["held"]},
        {"plan": {"status": "held", "at": 5, "error": 7}},
    ):
        (tmp_path / "state.json").write_text(json.dumps({"stages": stages}))
        got = _state(tmp_path)
        assert waits_for(got, tmp_path) in (None, "storyboard")
        stopped(got, tmp_path)


def test_a_step_that_was_held_by_a_fault_waits_for_nobody(tmp_path):
    from rushes.project_desk import failed_steps, stopped, waits_for

    held = {"status": "held", "at": "2026-01-01T10:00:00Z", "kind": "bad_input", "error": "nothing to build from: no speech"}
    assert waits_for({"plan": held}) is None and failed_steps({"plan": held}) == ["plan"]
    got = stopped({"plan": held}, tmp_path)
    assert got["state"] == "failed" and "nothing to build from" in got["why"]
    for kind in ("needs_answer", "gate_failed"):  # gate_failed: a run of before
        assert waits_for({"plan": {**held, "kind": kind}}) == "storyboard"


def test_what_stopped_the_newest_build_is_named_not_an_older_check(tmp_path):
    from rushes.project_desk import ready, stopped

    qa = {"status": "failed", "at": "2026-01-01T10:00:00Z", "error": "pauses"}
    full = {"status": "failed", "at": "2026-01-01T11:00:00Z", "error": "no space"}
    assert stopped({"qa": qa, "render": full})["why"] == "no space"
    assert stopped({"qa": qa, "audio": full})["why"] == "no space", "the new build did not come as far as the check"
    assert stopped({"thumbnails": qa, "cut": full})["stage"] == "cut"
    # the hold is over, so nothing stops the project: not the failures of the builds before it either
    (tmp_path / "storyboard.json").write_text(APPROVED)
    stages = {"thumbnails": qa, "plan": {"status": "held", "at": "2026-01-01T12:00:00Z", "error": "waiting for your approval"}}
    assert ready(stages, tmp_path) == "storyboard" and stopped(stages, tmp_path) is None


def test_a_state_file_nested_without_end_is_no_state(tmp_path):
    from rushes.project_desk import _state

    (tmp_path / "state.json").write_text("[" * 200_000)
    assert _state(tmp_path) == {}


def test_a_video_is_done_when_it_was_made_for_the_approved_storyboard(tmp_path):
    from rushes.project_desk import hold
    from rushes.storyboard.approve import said_rev

    rev = said_rev(json.loads(APPROVED))
    at = lambda minute, **more: {"status": "done", "at": f"2026-01-01T10:{minute:02}:00Z", **more}  # noqa: E731
    held = {"status": "held", "at": "2026-01-01T11:00:00Z", "error": "The storyboard changed after you approved it: part 1."}
    made = {"ingest": at(1), "plan": {**held, "before": at(2)}, "cut": at(3), "render": at(9, board=rev), "qa": at(10)}
    nothing, ready = (None, False), ("storyboard", True)
    (tmp_path / "storyboard.json").write_text(APPROVED)
    assert hold(made, tmp_path) == ready, "there is no video"
    (tmp_path / "out").mkdir()
    (tmp_path / "out/master.mp4").write_bytes(b"x")
    assert hold(made, tmp_path) == nothing, "a change that was made and taken back"
    for other in (
        {"render": at(9, board="another")},
        {"render": at(9, board="")},  # made without a storyboard, or of steps of two
        {"render": {**held, "before": None}},
        {"render": {"status": "running", "at": "2026-01-01T10:09:00Z"}},  # its process ended in the middle of it
    ):
        assert hold(made | other, tmp_path) == ready, other
    # the steps before the video are no part of the question: a draft makes them again, and the video is what it was
    for other in ({"cut": at(50)}, {"plan": held}, {"cut": {"status": "running", "at": "2026-01-01T10:50:00Z"}}):
        assert hold(made | other, tmp_path) == nothing, other
    failed = {"status": "failed", "at": "2026-01-01T10:10:00Z", "failed_checks": [{"id": "pauses"}]}
    assert hold(made | {"qa": failed}, tmp_path) == nothing, "the check of this very video failed: that is the news"
    assert hold(made | {"render": {"status": "skipped"}}, tmp_path) == nothing, "the profile makes no video"
    assert hold(made | {"gone": at(1)}, tmp_path) == nothing, "a step this version does not know"
    # no step is held any more
    done = made | {"plan": at(2)}
    assert hold(done, tmp_path) == nothing
    assert hold(done | {"render": at(9, board="another")}, tmp_path) == ready
    broke = {"thumbnails": {"status": "failed", "at": "2026-01-01T10:50:00Z"}}
    assert hold(done | {"render": at(9, board="another")} | broke, tmp_path) == nothing, "a failure counts for more"
    # a video made on its own, by somebody who was not asked, ends no hold while others are still held
    alone = {"plan": held, "render": at(9, board="") | {"at": "2026-01-01T11:30:00Z"}}
    assert hold(alone, tmp_path) == ready
    (tmp_path / "storyboard.json").unlink()
    assert hold(alone, tmp_path) == nothing, "it was made without asking for a storyboard"


def test_a_video_of_a_version_that_did_not_say_it(tmp_path):
    from rushes.project_desk import hold
    from rushes.storyboard.approve import said_rev

    approved = json.loads(APPROVED) | {"at": "2026-01-01T09:00:00Z"}
    rev, nothing, ready = said_rev(approved), (None, False), ("storyboard", True)
    (tmp_path / "out").mkdir()
    (tmp_path / "out/master.mp4").write_bytes(b"x")
    held = {"status": "held", "at": "2026-01-01T11:00:00Z", "error": "The storyboard is waiting for your approval."}
    render = {"status": "done", "at": "2026-01-01T10:00:00Z"}
    check = lambda of, at="2026-01-01T10:01:00Z": {"status": "done", "at": at, "inputs": {"storyboard.json": of}}  # noqa: E731

    def stands(when="2026-01-01T09:00:00Z", **stages):
        (tmp_path / "storyboard.json").write_text(json.dumps(approved | {"at": when}))
        both = {hold({"render": render, **stages, **more}, tmp_path) for more in ({}, {"plan": held})}
        assert len(both) == 1, "held for a change that was taken back, or not held at all: the same"
        return both.pop()

    late = "2026-01-01T10:30:00Z"
    assert stands() == nothing, "nobody can say that it is another one"
    assert stands(late) == ready, "approved after the video was made"
    assert stands(late, qa=check(f"storyboard.json:{rev}")) == nothing, "approved again as it was: the check compared them"
    assert stands(qa=check("storyboard.json:another")) == ready
    assert stands(qa=check("storyboard.json:another", at="2026-01-01T09:30:00Z")) == nothing, "a check of the video before"
    assert stands(render={**render, "board": 3}) == nothing, "a damaged record"
    for odd in (3, [], None):
        assert stands(qa={**check(""), "inputs": odd}) == nothing


def test_the_next_step_is_to_make_a_storyboard_that_is_not_there():
    row = {"running": False, "sources": [1], "asks_first": True, "ready": None, "signoff": [], "stopped": None, "outputs": []}
    held = {"stopped": {"state": "held", "stage": "plan", "interrupted": False}, "steps": {"plan": "held"}}
    board = lambda state: {"storyboard": {"state": state}}  # noqa: E731
    assert project_desk._next(row | held | board("none")) == ("make", "Make the storyboard.")
    assert project_desk._next(row | held | board("unreadable")) == ("make", "Make the storyboard.")
    look = ("approve", "Look at the storyboard, change it, then approve it.")
    assert project_desk._next(row | held | board("made")) == look
    assert project_desk._next(row | {"steps": {}, "asks_first": False} | board("made")) == look, "it is made already"
    # approved, and the proposal was cleaned away since: what was approved stands
    ready = ("run", "The storyboard is approved. Run it.")
    assert project_desk._next(row | {"steps": held["steps"], "ready": "storyboard"} | board("approved")) == ready


def test_show_knows_whether_there_is_a_storyboard(tmp_path, capsys):
    from rushes.pipeline import STATE_SCHEMA

    run = tmp_path / "take" / "_rushes" / "talking-head"
    run.mkdir(parents=True)
    (tmp_path / "take/a.mp4").write_bytes(b"x")
    (run.parent / "storyboard-modes.json").write_text('{"talking-head": "ask"}')
    held = {"status": "held", "kind": "needs_answer", "at": "2026-01-01T10:00:00Z", "error": "There is no storyboard yet."}
    (run / "state.json").write_text(json.dumps({"schema": STATE_SCHEMA, "stages": {"plan": held}}))
    show = lambda: _run(capsys, "project", "show", str(tmp_path / "take"), "-p", "talking-head")["data"]  # noqa: E731
    assert show()["next"] == "Make the storyboard."
    (run / "storyboard.json").write_text(APPROVED)
    assert show()["next"] == "The storyboard is approved. Run it."
    # a finished video whose proposal was cleaned away: there is nothing to look at but the video
    done = {"status": "done", "at": "2026-01-01T10:00:00Z"}
    (run / "state.json").write_text(json.dumps({"schema": STATE_SCHEMA, "stages": {"render": done}}))
    (run / "out").mkdir()
    (run / "out/master.mp4").write_bytes(b"x")
    assert show()["storyboard"]["state"] == "approved" and "The video is there" in show()["next"]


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


def test_a_storyboard_the_style_approves_is_no_question(tmp_path, monkeypatch):
    held = {"status": "held", "at": "2026-01-01T10:00:00Z", "error": "review.signoff is on and the final render needs cut signed"}
    monkeypatch.setattr(project_desk, "_approved", lambda run, take: False)  # it changed since
    for by, waits in (("person", "storyboard"), ("profile", "signoff")):
        (tmp_path / "storyboard.json").write_text(json.dumps(json.loads(APPROVED) | {"by": by, "seconds": len(by)}))
        assert project_desk.waits_for({"render": held}, tmp_path) == waits
