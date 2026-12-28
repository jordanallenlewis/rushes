"""The mistakes an agent program makes, one after the other in one session (#1033): each gets an answer that says what to do
next, and doing just that repairs it. After a mistake the client follows ``next`` and nothing else
(``tests/mcp_stranger.py``)."""

from __future__ import annotations

import json
import shutil
import signal

import pytest

from .conftest import SAMPLE, has_ffmpeg
from .mcp_stranger import Lost, Stranger, connect
from .test_agent import needs_mcp
from .test_agent_next import _can_be_called, _no_command

CUT = {"to": "cut", "hardware": "cpu"}  # as far as the decisions, in a few seconds


class Clumsy(Stranger):
    """Makes a mistake on purpose, then does what it is told."""

    async def wrong(self, tool: str, args: dict, kind: str = "usage") -> dict:
        r = await self.session.call_tool(tool, args)
        env = r.structured_content
        assert r.is_error and env["error"]["kind"] == kind, (tool, args, env)
        assert env["error"]["message"].strip() and env["error"]["fix"].strip(), env
        _no_command(env["error"]["message"] + " " + env["error"]["fix"])
        _can_be_called(env["next"])
        return env

    async def until(self, steps: list[dict], tool: str, most: int = 6, **fill) -> dict:
        """Follow the steps to the first good answer of ``tool``; ``fill``: what the agent itself has to choose."""
        for _ in range(most):
            s = next(s for s in steps if "tool" in s and set(s.get("fill", [])) <= {*fill, "note"})
            args = {**s["args"], **{k: fill.get(k, "looked") for k in s.get("fill", [])}}
            env = await self.call(s["tool"], args)
            if s["tool"] == tool and env["ok"]:
                return env
            steps = env["next"]
        raise Lost(f"{tool} was not reached: {[(r['tool'], r['args']) for r in self.log[-most:]]}")

    async def read(self, task: str) -> None:
        env = await self.call("rushes_guide", {"task": task})
        while env["data"]["next"]:
            env = await self.call(env["next"][0]["tool"], env["next"][0]["args"])


async def _mistakes(it: Clumsy) -> list[str]:  # noqa: PLR0915 - one story
    import anyio

    done = []
    take = {"take": "harbour"}
    await it.read("storyboard")
    await it.read("edit")

    # 1 a tool that does not exist
    env = await it.wrong("rushes_list_projects", {})
    assert (await it.until(env["next"], "rushes_projects"))["data"]["takes"][0]["take"] == "harbour"
    done.append("unknown tool")

    # 2 the name of the project mistyped
    env = await it.wrong("rushes_project", {"take": "harbor", "action": "show"})
    assert (await it.until(env["next"][:1], "rushes_project"))["data"]["take"] == "harbour"
    done.append("wrong project")

    # 3 an argument that is not one, and one that is missing
    env = await it.wrong("rushes_project", {"tak": "harbour", "action": "show"})
    assert (await it.until(env["next"], "rushes_project"))["data"]["take"] == "harbour"
    env = await it.wrong("rushes_look", {"take": "harbour", "of": "everything"})
    assert "of" not in env["next"][0]["args"]
    assert env["next"][0]["fill"] == ["of"] and "recording" in env["error"]["message"]  # it names what there is
    look = {**env["next"][0]["args"], "of": "recording", "file": "take.mp4"}
    done.append("wrong argument")

    # 4 out of order: approve what was never made; the steps lead over making and reading it to the approval
    env = await it.wrong("rushes_storyboard_approve", {**take, "seen": "0123abcd"})
    assert (await it.until(env["next"], "rushes_storyboard_approve", most=9))["ok"]
    assert (await it.call("rushes_look", look))["data"]["pictures"]  # the look of 3, now that the recording was read
    done.append("approval before a storyboard")

    # 5 stale: the storyboard changed after it was read
    seen = (await it.call("rushes_storyboard", take))["data"]["approval"]["seen"]
    await it.call("rushes_storyboard_edit", {**take, "changes": [{"do": "title", "text": "Another title"}]})
    env = await it.wrong("rushes_storyboard_approve", {**take, "seen": seen})
    assert (await it.until(env["next"], "rushes_storyboard_approve"))["ok"]
    done.append("stale storyboard")

    # 6 a part that is not there: nothing of the call is carried out, and the list has the right number
    leave = [{"do": "title", "text": "Never"}, {"do": "leave_out", "part": 99}]
    env = await it.wrong("rushes_storyboard_edit", {**take, "changes": leave})
    board = await it.until(env["next"], "rushes_storyboard")
    parts = board["data"]["parts"]
    assert board["data"]["title"] == "Another title" and [p["n"] for p in parts][0] == 1
    leave = [{"do": "leave_out", "part": parts[-1]["n"]}]  # a number it has read this time
    left = await it.call("rushes_storyboard_edit", {**take, "changes": leave})
    assert left["data"]["parts"] == len(parts) - 1
    await it.until(left["next"], "rushes_storyboard_approve")
    done.append("wrong part")

    # 7 out of order: a sign-off before anything ran
    env = await it.wrong("rushes_signoff", {**take, "action": "cut"})
    assert env["next"][0]["tool"] == "rushes_run"
    done.append("sign-off before a run")

    # 8 cancelled: the program gives up waiting for a run in the middle; the next call finds the project free
    with anyio.move_on_after(3):
        await it.session.call_tool("rushes_run", {**take, "hardware": "cpu"})
        raise AssertionError("the run was over too soon to be cancelled")
    shown = await it.call("rushes_project", {**take, "action": "show"})
    if shown["ok"]:
        assert shown["data"]["running"] is False and shown["data"]["step"] == "run"
    else:  # it was stopped in the middle of hearing the words: nobody checked those, and it says how to go on
        assert shown["data"]["withheld"] and "read to its end" in shown["error"]["fix"]
    assert shown["next"][0]["tool"] == "rushes_run"
    done.append("cancelled call")

    # 9 two at once: the project is busy with a background run, then that run is stopped twice
    job = (await it.call("rushes_run", {**take, "background": True, "hardware": "cpu"}))["data"]["job"]
    with anyio.fail_after(30):  # the run takes the project a moment after it started
        while not (await it.call("rushes_progress", {"job": job}))["data"].get("now"):
            await anyio.sleep(0.2)
    env = await it.wrong("rushes_run", {**take, **CUT}, "locked")
    assert env["next"][0] == {**env["next"][0], "tool": "rushes_progress", "args": {"job": job, "wait": 50}}
    if hasattr(signal, "SIGSTOP"):
        held = await it.call("rushes_job", {"job": job, "do": "pause"})
        assert held["data"]["state"] == "paused" and held["next"][0]["args"] == {"job": job, "do": "resume"}
        await it.call("rushes_job", held["next"][0]["args"])
    stopped = await it.call("rushes_job", {"job": job, "do": "stop"})
    assert stopped["data"]["state"] == "stopped" and stopped["next"][0]["tool"] == "rushes_run"
    await it.wrong("rushes_job", {"job": job, "do": "pause"})
    env = await it.wrong("rushes_progress", {"job": "job-77"})
    assert (await it.until(env["next"], "rushes_progress"))["data"]["jobs"]
    assert (await it.call("rushes_run", {**take, **CUT}))["ok"]  # free again at once
    assert (await it.call("rushes_run", {**take, "to": "scan", "hardware": "cpu"}))["ok"]
    assert (await it.call("rushes_signoff", {**take, "action": "cut"}))["data"]["signed"] == "cut"  # what came too early in 7
    done.append("busy project, stopped run")

    # 10 a decision that is not there, and one that changed since
    await it.read("feedback")
    made_up = {**take, "decisions": [{"id": "cut:0123456789", "action": "reject"}]}
    assert (await it.call("rushes_feedback", made_up))["data"]["withheld"]
    made_up = {**take, "decisions": [{"id": "cut:01234abcde", "action": "reject"}]}
    saved = await it.call("rushes_feedback", made_up)  # nobody read the decisions yet, so nothing can be compared
    assert saved["next"][0]["tool"] == "rushes_feedback_apply"
    env = await it.wrong("rushes_feedback_apply", take)
    await it.until(env["next"], "rushes_review_pack")
    env = await it.wrong("rushes_feedback", made_up)  # now it can
    pack = (await it.until(env["next"], "rushes_review_pack"))["data"]
    old = {"id": pack["cuts"][-1]["id"], "action": "reject", "rev": "00000000"}
    saved = await it.call("rushes_feedback", {**take, "decisions": [old]})
    applied = await it.until(saved["next"], "rushes_feedback_apply")
    assert applied["data"]["conflicts"] and applied["next"][0]["tool"] == "rushes_review_pack"
    good = {k: old[k] for k in ("id", "action")}
    saved = await it.call("rushes_feedback", {**take, "decisions": [good]})
    assert (await it.until(saved["next"], "rushes_feedback_apply"))["data"]["applied"]
    done.append("wrong and stale decision")

    # 11 a version nobody made, 12 a change nobody made, 13 a file outside the folder, 14 a setting that is the person's
    env = await it.wrong("rushes_versions", {**take, "action": "revert", "versions": [7]})
    assert (await it.until(env["next"], "rushes_versions"))["ok"]
    env = await it.wrong("rushes_edits", {**take, "action": "undo", "what": ["feedface"]})
    last = (await it.until(env["next"], "rushes_edits"))["data"]["undo"]
    assert (await it.call("rushes_edits", {**take, "action": "undo", "what": [last]}))["data"]["changed"]
    env = await it.wrong("rushes_project", {**take, "action": "add", "file": ["../elsewhere.mp4"]})
    assert env["next"][0]["args"]["file"] == ["more.mp4"]  # what lies in the session folder
    assert (await it.until(env["next"], "rushes_project"))["data"]["added"] == ["more.mp4"]
    env = await it.wrong("rushes_run", {**take, **CUT, "set": ["cut.max_pause=0.6", "llm.provider=x"]})
    assert env["next"][0]["args"]["set"] == ["cut.max_pause=0.6"]
    assert (await it.until(env["next"], "rushes_run"))["ok"]
    done += ["wrong version", "wrong change", "file outside", "setting of the person"]
    return done


@pytest.mark.e2e
@needs_mcp
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_every_mistake_gets_a_way_on_that_works(tmp_path):
    root = tmp_path / "videos"
    (root / "harbour").mkdir(parents=True)
    for name in ("take.mp4", "transcript.json"):
        shutil.copy2(SAMPLE / name, root / "harbour" / name)
    shutil.copy2(SAMPLE / "take.mp4", root / "more.mp4")
    done: list[str] = []

    async def talk(session) -> None:
        client = Clumsy(session, lambda question: None)
        await client.meet()
        done.extend(await _mistakes(client))
        assert "Traceback" not in json.dumps(client.log)

    connect(root, tmp_path / "home", talk)
    assert len(done) >= 10
