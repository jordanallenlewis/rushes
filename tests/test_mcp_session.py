"""A whole video over MCP and nothing else: an agent program that has only `rushes mcp` takes the example from a new project
to a signed-off second version (#1033). No file is written by hand and no command is typed."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from .conftest import has_ffmpeg
from .test_agent import needs_mcp

KEEP = os.environ.get("RUSHES_TEST_TRANSCRIPT")  # a file: write down every call and answer


class Client:
    """One MCP session: a call that fails stops the test unless it was meant to."""

    def __init__(self, session) -> None:
        self.session, self.log = session, []

    async def __call__(self, tool: str, fails: bool = False, **args):
        r = await self.session.call_tool(tool, args)
        env = r.structured_content
        self.log.append({"tool": tool, "args": args, "answer": env, "pictures": sum(c.type == "image" for c in r.content)})
        assert r.is_error == fails, (tool, args, env["error"], env["data"])
        return env if fails else env["data"]

    async def read(self, task: str) -> None:
        skill = None
        while True:
            page = await self("rushes_guide", task=task, **({"skill": skill} if skill else {}))
            if (skill := page["next"]) is None:
                return

    async def job(self, tool: str, **args) -> dict:
        """Start in the background, follow to the end, and give the run's own envelope."""
        job = (await self(tool, background=True, **args))["job"]
        while (now := await self("rushes_progress", job=job, wait=20))["state"] in ("running", "paused"):
            assert "result" not in now
        return now["result"]


async def _look_and_sign(call: Client, run: dict) -> None:
    """The run up to the final video, which waits: first for the cut, before any slow step, then for the look and the
    package. Before each of the two stops a draft and a look at it."""
    take = {"take": run["take"]}
    for group, signs in (("cut", ("cut",)), ("look", ("look", "package"))):
        held = await call.job("rushes_run", **run)
        assert not held["ok"] and held["data"]["waits_for"] == "signoff" and held["data"]["group"] == group, held
        stages = held["data"]["stages"]
        if group == "cut":  # no step after the cut that has work to do has run: not the sound, not the video
            assert stages["audio"] == "held" and stages.get("render") in (None, "held"), stages
        else:
            assert stages["render"] == "held", stages
        assert f"review the {group} before signing off" in (await call("rushes_project", action="show", **take))["next"]
        drawn = await call("rushes_look", of="storyboard", **take)
        assert drawn["pictures"] and all(p["id"] for p in drawn["pictures"])
        draft = await call.job("rushes_run", tier="draft", **run)
        assert draft["ok"], draft["error"]
        seen = await call("rushes_look", of="draft", **take)
        assert len(seen["pictures"][0]["times"]) == 12
        for sign in signs:
            await call("rushes_signoff", action=sign, note="looked at the draft", **take)


async def _a_whole_video(call: Client) -> None:
    take = {"take": "first"}
    assert (await call("rushes_projects"))["takes"] == []
    await call("rushes_project", action="example", **take)
    shown = await call("rushes_project", action="show", **take)
    assert [s["name"] for s in shown["sources"]] == ["take.mp4"] and shown["next"] == "Make the storyboard."

    await call.read("storyboard")
    made = await call.job("rushes_storyboard_make", sketch=True, **take)
    assert made["ok"], made
    board = await call("rushes_storyboard", **take)
    parts = board["parts"]
    assert len(parts) > 1 and all(p["text"] and p["seconds"] > 0 for p in parts)
    last = parts[-1]["id"]
    board = await call(
        "rushes_storyboard_edit", changes=[{"do": "title", "text": "A first look"}, {"do": "leave_out", "part": last}], **take
    )
    board = await call("rushes_storyboard", **take)
    assert last not in [p["id"] for p in board["parts"]] and last in [p["id"] for p in board["left_out"]]
    await call("rushes_edits", action="undo", **take)
    board = await call("rushes_storyboard", **take)
    assert last in [p["id"] for p in board["parts"]]
    await call("rushes_storyboard_approve", fails=True, seen="00000000", **take)  # not the version there is
    await call("rushes_storyboard_approve", seen=board["approval"]["seen"], **take)

    await call.read("edit")
    run = dict(take, hands_on=True, hardware="cpu")
    await _look_and_sign(call, run)
    done = await call.job("rushes_run", **run)
    assert done["ok"], done["error"]
    shown = await call("rushes_project", action="show", **take)
    assert any(o["path"] == "out/master.mp4" for o in shown["outputs"])
    assert {r["by"] for r in shown["signoff"]} == {"agent"}
    seen = await call("rushes_look", at=[1.0], **take)
    assert seen["of"] == "video" and seen["pictures"][0]["at"] == 1.0
    assert "pass" in await call("rushes_qa_result", **take)
    first = await call("rushes_versions", action="list", **take)

    await call.read("feedback")
    pack = await call("rushes_review_pack", **take)
    cut = pack["cuts"][-1]["id"]
    await call("rushes_feedback", decisions=[{"id": cut, "action": "reject"}], **take)
    await call("rushes_feedback_apply", **take)
    await _look_and_sign(call, run)
    done = await call.job("rushes_run", **run)
    assert done["ok"], done["error"]
    after = await call("rushes_versions", action="list", **take)
    assert len(after["versions"]) == len(first["versions"]) + 1
    compared = await call("rushes_versions", action="compare", versions=[1, 2], **take)
    assert compared
    assert await call("rushes_versions", action="revert", versions=[1], **take)
    back = await call("rushes_project", action="show", **take)
    assert back["step"] == "done" and back["changes_waiting"] is None  # its video and its edits are there again
    assert len((await call("rushes_versions", action="list", **take))["versions"]) == 3


@pytest.mark.e2e
@pytest.mark.usefixtures("subprocess_sounds")
@needs_mcp
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_whole_video_over_mcp_alone(tmp_path):
    import anyio
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    root = tmp_path / "videos"
    root.mkdir()

    async def session() -> None:
        env = {**os.environ, "HOME": str(tmp_path / "home")}
        args = ["-m", "rushes", "mcp", "--root", str(root), "--pictures"]
        params = StdioServerParameters(command=sys.executable, args=args, env=env)
        async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
            await s.initialize()
            call = Client(s)
            try:
                await _a_whole_video(call)
            finally:
                if KEEP:
                    Path(KEEP).write_text("\n".join(json.dumps(r) for r in call.log))

    anyio.run(session)
