import json
import shutil
import sys
from contextlib import asynccontextmanager

import pytest

from rushes import skill_guides, skills_install
from rushes.agent import AgentSession
from rushes.agent.fake import FakeAgent

EDIT = ("rushes", "talking-head", *dict.fromkeys(n for names in skill_guides.JOBS.values() for n in names))


def edit_reads():
    return [("rushes_guide", {"task": "edit", "skill": n}) for n in EDIT]


def test_offer_and_check(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    plan = skills_install.install([], dry_run=True)
    assert "title-craft" in plan["offered"] and "auto-editor" not in plan["offered"]
    skills_install.install(["rushes", "title-craft"])
    root = skills_install.destination()
    (root / "rushes" / "SKILL.md").write_text("old")
    (root / "title-craft" / "SHORT.md").unlink()
    issues = skills_install.check_installed()["claude"]
    assert "rushes" in issues["outdated"]
    assert "title-craft" in issues["outdated"]
    assert "talking-head" in issues["missing"]


@pytest.fixture
def transport(tmp_path, monkeypatch):
    """Use one server for multiple SDK connections. Execute its real CLI children synchronously."""
    pytest.importorskip("mcp")
    import anyio
    from mcp.shared.memory import create_client_server_memory_streams

    from rushes.agent.mcp_server import build_server

    server = build_server(tmp_path)

    @asynccontextmanager
    async def connect(params):
        async with create_client_server_memory_streams() as (client, service), anyio.create_task_group() as group:
            group.start_soon(server.run, *service, server.create_initialization_options())
            try:
                yield client
            finally:
                group.cancel_scope.cancel()

    async def inline(fn, *args, **kwargs):
        return fn(*args)

    monkeypatch.setattr(anyio.to_thread, "run_sync", inline)
    monkeypatch.setattr("mcp.client.stdio.stdio_client", connect)


def test_fake_session(tmp_path, transport):
    pytest.importorskip("mcp")
    take = tmp_path / "take"
    take.mkdir()
    shutil.copy("examples/sample-take/take.mp4", take)
    run = ("rushes_run", {"take": "take", "only": ["ingest"], "hardware": "cpu"})
    refused = FakeAgent([("rushes_stages", {}), run]).run_session(tmp_path)
    assert not refused.ok and "rushes_guide" in str(refused.error)
    assert not (take / "_rushes").exists()
    partial = FakeAgent([*edit_reads()[:-1], edit_reads()[0], run]).run_session(tmp_path)
    assert not partial.ok and EDIT[-1] in str(partial.error)
    result = FakeAgent([*edit_reads(), run]).run_session(tmp_path)
    assert result.ok, result.error
    assert result.tool_calls[0]["tool"] == "rushes_guide"
    assert not FakeAgent([run]).run_session(tmp_path).ok


def test_resources(tmp_path, transport):
    pytest.importorskip("mcp")
    import anyio
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    async def session():
        params = StdioServerParameters(command=sys.executable, args=["-m", "rushes", "mcp", "--root", str(tmp_path)])
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            resources = await client.list_resources()
            uri = next(r.uri for r in resources.resources if str(r.uri) == "rushes://guide/edit")
            response = await client.read_resource(uri)
            data = json.loads(response.contents[0].text)
            assert data["parts"] == list(EDIT)
            assert list(data["skills"]) == ["rushes"]
            incomplete = await client.call_tool("rushes_run_stage", {"stage": "ingest", "take": "missing"})
            assert incomplete.is_error and "talking-head" in incomplete.structured_content["error"]["fix"]
            for part in EDIT[1:]:
                uri = next(r.uri for r in resources.resources if str(r.uri) == f"rushes://guide/edit/{part}")
                page = json.loads((await client.read_resource(uri)).contents[0].text)
                assert page["skills"] == {part: skill_guides.full_form(part)[0]}
            assert page["next"] is None
            for task in ("feedback", "export"):
                name = "rushes_feedback_apply" if task == "feedback" else "rushes_export"
                blocked = await client.call_tool(name, {"take": "missing"})
                assert blocked.is_error and f'"task":"{task}"' in blocked.structured_content["error"]["fix"]
            preview = await client.call_tool("rushes_feedback_apply", {"take": "missing", "dry_run": True})
            assert "rushes_guide" not in str(preview.structured_content["error"])
            allowed = await client.call_tool("rushes_run_stage", {"stage": "ingest", "take": "missing"})
            assert allowed.is_error and "rushes_guide" not in str(allowed.structured_content["error"])
            guide = await client.call_tool("rushes_guide", {"task": "edit"})
            assert guide.structured_content["data"]["skills"] == data["skills"]

    anyio.run(session)


def test_cli_offers_and_reports(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    monkeypatch.setenv("HOME", str(tmp_path))
    assert main(["skills", "install", "--agent", "cursor"]) == 0
    offer = capsys.readouterr().out
    assert "title-craft" in offer and "--agent cursor" in offer
    assert main(["doctor", "--json"]) == 0
    status = json.loads(capsys.readouterr().out)["data"]["skills"]["cursor"]
    assert "title-craft" in status["missing"] and not status["outdated"]


def test_stdio_guide_session(tmp_path):
    pytest.importorskip("mcp")
    take = tmp_path / "take"
    take.mkdir()
    shutil.copy("examples/sample-take/take.mp4", take)
    run = ("rushes_run", {"take": "take", "only": ["ingest"], "hardware": "cpu"})
    # The fake stops at the first tool error. Start a fresh child after that refusal.
    session = AgentSession(prompt="", cwd=tmp_path, timeout_s=45)
    rejected = FakeAgent([run]).run(session)
    assert not rejected.ok and "rushes_guide" in str(rejected.error)
    assert not (take / "_rushes").exists()
    result = FakeAgent([*edit_reads(), run]).run(session)
    assert result.ok, result.error
    assert [r["input"]["skill"] for r in result.tool_calls[:-1]] == list(EDIT)
    assert result.tool_calls[-1]["tool"] == "rushes_run"
    assert (take / "_rushes").is_dir()
