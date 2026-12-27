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
    """The run up to the final video, which waits; a draft, a look at it, and the three sign-offs."""
    take = {"take": run["take"]}
    held = await call.job("rushes_run", **run)
    assert not held["ok"] and held["data"]["stages"]["render"] == "held", held["error"]
    assert (await call("rushes_signoff", action="status", **take))["enforced"]
    assert "sign it off" in (await call("rushes_project", action="show", **take))["next"]
    drawn = await call("rushes_look", of="storyboard", **take)
    assert drawn["pictures"] and all(p["id"] for p in drawn["pictures"])
    draft = await call.job("rushes_run", tier="draft", **run)
    assert draft["ok"], draft["error"]
    seen = await call("rushes_look", of="draft", **take)
    assert len(seen["pictures"][0]["times"]) == 12
    for group in ("cut", "look", "package"):
        await call("rushes_signoff", action=group, note="looked at the draft", **take)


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
    seconds = next(o["duration_s"] for o in first["versions"][-1]["outputs"] if o["kind"] == "main")
    assert made["data"]["seconds"] == pytest.approx(seconds, rel=0.08)
    assert board["estimated"] and board["seconds"] == pytest.approx(seconds, rel=0.08)
    finished = await call("rushes_storyboard", **take)
    assert not finished["estimated"] and finished["seconds"] == seconds

    await call.read("feedback")
    pack = await call("rushes_review_pack", **take)
    await call("rushes_say", text="Leave out this sentence: Thanks for watching.", **take)
    shorter = await call("rushes_storyboard", **take)
    assert shorter["estimated"] and shorter["seconds"] < seconds
    text = " ".join(p["text"] for p in shorter["parts"])
    assert "Thanks for watching" not in text and "That is the whole idea" in text
    await call("rushes_edits", action="undo", **take)
    assert (await call("rushes_storyboard", **take))["parts"] == finished["parts"]
    cut = pack["cuts"][-1]["id"]
    await call("rushes_feedback", decisions=[{"id": cut, "action": "reject"}], **take)
    await call("rushes_feedback_apply", **take)
    await _look_and_sign(call, run)
    done = await call.job("rushes_run", **run)
    assert done["ok"], done["error"]
    after = await call("rushes_versions", action="list", **take)
    assert len(after["versions"]) == len(first["versions"]) + 1
    compared = await call("rushes_versions", action="compare", versions=[1, 2], **take)
    assert "Thanks for watching." in [s["text"] for s in compared["left_out"]]
    assert await call("rushes_versions", action="revert", versions=[1], **take)
    back = await call("rushes_project", action="show", **take)
    assert back["step"] == "done" and back["changes_waiting"] is None  # its video and its edits are there again
    assert (await call("rushes_storyboard", **take))["seconds"] == seconds
    assert len((await call("rushes_versions", action="list", **take))["versions"]) == 3


@pytest.mark.e2e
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
