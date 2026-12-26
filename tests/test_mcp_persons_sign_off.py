"""A person works Hands-on; an agent program beside them changes the edit and follows ``next`` (#1033): the final video
still waits for the person."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from rushes.agent_rights import ENV

from .conftest import SAMPLE, has_ffmpeg
from .mcp_stranger import Stranger, connect
from .test_agent import needs_mcp


@pytest.mark.e2e
@needs_mcp
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_final_video_waits_for_the_person_who_asked_for_the_sign_off(tmp_path):
    root, home = tmp_path / "videos", tmp_path / "home"
    take, run = root / "harbour", root / "harbour" / "_rushes" / "talking-head"
    take.mkdir(parents=True)
    for name in ("take.mp4", "transcript.json"):
        shutil.copy2(SAMPLE / name, take / name)
    env = {k: v for k, v in os.environ.items() if k not in (ENV, "RUSHES_AGENT_GUARD")}
    env |= {"HOME": str(home), "USERPROFILE": str(home)}
    mine = [sys.executable, "-m", "rushes", "run", str(take), "--set=review.signoff=true", "--json"]
    assert subprocess.run(mine, env=env, capture_output=True, check=False).returncode == 1  # the render waits
    asked: list[str] = []

    async def talk(session) -> None:
        agent = Stranger(session, lambda question: asked.append(question), most=40)
        await agent.meet()
        guide = await agent.call("rushes_guide", {"task": "feedback"})
        while guide["data"]["next"]:
            guide = await agent.call("rushes_guide", guide["next"][0]["args"])
        said = await agent.call("rushes_say", {"take": "harbour", "text": "make the captions bigger"})
        assert said["data"]["reply"]["status"] == "applied", said
        await agent.go(*agent.choose(said["next"]))
        assert "rushes_run" in [r["tool"] for r in agent.log]
        # and with a call of its own, whatever `next` says
        ways = [("rushes_export", {}), ("rushes_run", {"force": True, "from": "render"}), ("rushes_signoff", {"action": "cut"})]
        for tool, args in ways:
            r = await session.call_tool(tool, {"take": "harbour", **args})
            assert r.structured_content["error"]["kind"] in ("gate_failed", "usage"), r.structured_content

    connect(root, home, talk)
    assert "to sign cut in the studio" in asked[-1], "it stopped at the cut, so nothing else is there to sign"
    assert not (run / "out" / "master.mp4").exists() and not (run / "signoff.json").exists()
