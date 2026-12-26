"""Whatever a client sends or a folder is called, `rushes mcp` answers, and answers the next call too (#1033)."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
import time

import pytest

from .mcp_stranger import connect
from .test_agent import needs_mcp

LONG = 1_000_000


@needs_mcp
def test_every_call_gets_an_answer(tmp_path):
    root = tmp_path / "videos"
    (root / "harbour").mkdir(parents=True)
    calls = [
        ("`rushes version revert a ²`", {}),
        ("rushes_status", {"take": "`rushes version revert a ²`"}),
        ("rushes_status", {"take": "a\0b"}),
        ("x" * LONG, {}),
        ("rushes " * (LONG // 7), {}),
        ("rushes_status", {"take": "<" * LONG}),
        ("rushes_guide", {"task": "y" * LONG}),
        ("rushes_guide", {"task": "edit", "skill": "y" * LONG}),
        ("rushes_job", {"job": "y" * LONG, "do": "stop"}),
        ("rushes_job", {"job": "job-1", "do": "y" * LONG}),
    ]
    slow = []

    async def talk(session) -> None:
        await session.initialize()
        for tool, args in calls:
            t = time.monotonic()
            r = await session.call_tool(tool, args)
            env, what = r.structured_content, (tool[:60], str(args)[:60])
            assert r.is_error and env and env["error"]["message"] and env["next"], (what, str(r)[:500])
            assert len(r.content[0].text) < 60_000, what
            if time.monotonic() - t > 10:
                slow.append((what, time.monotonic() - t))
        assert (await session.call_tool("rushes_projects", {})).structured_content["ok"]

    connect(root, tmp_path / "home", talk)
    assert not slow


@needs_mcp
def test_half_a_character_does_not_end_the_connection(tmp_path):
    """JSON can say it, UTF-8 cannot: the protocol library drops such a message, and the next call is answered."""
    hello = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}}
    call = lambda k, name, args: {"id": k, "method": "tools/call", "params": {"name": name, "arguments": args}}  # noqa: E731
    say = [
        {"id": 0, "method": "initialize", "params": hello},
        {"method": "notifications/initialized"},
        call(1, "rushes_\ud800", {}),
        call(2, "rushes_status", {"take": "\ud800"}),
        call(3, "rushes_projects", {}),
    ]
    env = {**os.environ, "HOME": str(tmp_path / "home"), "USERPROFILE": str(tmp_path / "home")}
    said = tmp_path / "stderr"
    with open(said, "wb") as err:
        server = subprocess.Popen(
            [sys.executable, "-m", "rushes", "mcp", "--root", str(tmp_path)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, env=env,
        )  # fmt: skip
    watch = threading.Timer(60, server.kill)
    watch.start()
    try:
        with contextlib.suppress(OSError):  # a server that ended reads nothing: its error is shown below
            for m in say:
                server.stdin.write(json.dumps({"jsonrpc": "2.0", **m}).encode() + b"\n")
            server.stdin.flush()
        while line := server.stdout.readline():
            if (answer := json.loads(line)).get("id") == 3:
                break
        assert line, f"the server ended ({server.wait(60)}): {said.read_text(errors='replace')[-3000:]}"
        assert answer["result"]["structuredContent"]["ok"]
    finally:
        watch.cancel()
        server.kill()
        server.wait()


@needs_mcp
@pytest.mark.skipif(sys.platform != "linux", reason="only here a name may be any bytes")
def test_a_folder_whose_name_is_no_text_stops_nothing(tmp_path):
    root = tmp_path / "videos"
    odd = os.path.join(os.fsencode(root), b"caf\xe9")
    for folder in (odd, os.path.join(os.fsencode(root), b"harbour")):
        os.makedirs(folder)
        for name in (b"take.mp4", b"\xff.mp4"):
            with open(os.path.join(folder, name), "wb") as f:
                f.write(b"x")

    async def talk(session) -> None:
        await session.initialize()
        got = (await session.call_tool("rushes_projects", {})).structured_content
        assert got["ok"] and "harbour" in [t["take"] for t in got["data"]["takes"]]
        assert not any("caf" in str(s["args"]) for s in got["next"])  # nobody can call it by that name
        shown = (await session.call_tool("rushes_project", {"take": "harbour", "action": "show"})).structured_content
        assert shown["ok"] and len(shown["data"]["sources"]) == 2

    connect(root, tmp_path / "home", talk)


@needs_mcp
def test_an_answer_that_cannot_be_reworded_is_an_answer(tmp_path, monkeypatch):
    """A fault in the words of an answer never takes the answer away."""
    import anyio

    from rushes.agent import mcp_server, next_step, tool_words

    async def talk() -> None:
        from mcp import ClientSession
        from mcp.shared.memory import create_client_server_memory_streams

        server = mcp_server.build_server(tmp_path)
        async with create_client_server_memory_streams() as (mine, theirs), anyio.create_task_group() as tg:
            tg.start_soon(lambda: server.run(*theirs, server.create_initialization_options()))
            async with ClientSession(*mine) as session:
                await session.initialize()
                env = (await session.call_tool("rushes_projects", {})).structured_content
                assert env["ok"] and env["next"]
                tg.cancel_scope.cancel()

    def broken(*_a, **_k):
        raise RuntimeError("x")

    monkeypatch.setattr(tool_words, "outgoing", broken)
    monkeypatch.setattr(next_step.Guide, "after", broken)
    anyio.run(talk)
