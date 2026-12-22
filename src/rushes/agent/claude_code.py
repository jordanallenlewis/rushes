"""Claude Code adapter: runs the user's own `claude` CLI headless, with the Rushes MCP tools and no built-in tools.

Flags as listed by `claude --help` (Claude Code 2.1.340; ``--max-turns`` is accepted there but not shown in the
help): ``-p`` (print mode), ``--output-format stream-json`` with ``--verbose`` (one JSON message per line),
``--mcp-config`` (inline JSON) with ``--strict-mcp-config`` (no other MCP server), ``--setting-sources user`` (no
project or local settings, so a ``.claude/`` folder or settings file in a take folder never loads without trust),
``--tools ""`` (no built-in tools such as the shell or file edits), ``--allowedTools mcp__rushes`` (the Rushes tools run
without a permission prompt), ``--max-turns``, ``--no-session-persistence`` and optionally ``--model``. The prompt
goes on stdin, because the variadic flags would swallow a positional prompt.

What still runs: the user's own user-level settings, including their hooks and user-level memory file, apply as in
any `claude` session the user starts. So the model has no built-in tools, but it is not a sandbox: user-level hooks
act with the user's rights.

The working folder, process group, timeout and environment rules are ``rushes.agent.headless``.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from typing import Any

from . import AgentEvent, AgentSession
from .headless import PREFIX, SERVER, HeadlessCLI, json_lines, mcp_command, text_of


def mcp_config(session: AgentSession) -> dict[str, Any]:
    cmd = mcp_command(session)
    return {"mcpServers": {SERVER: {"type": "stdio", "command": cmd[0], "args": list(cmd[1:])}}}


def isolated_argv(exe: str) -> list[str]:
    """Print one text response without built-ins, MCP servers, project settings or saved sessions."""
    return [
        exe,
        "-p",
        "--output-format",
        "text",
        "--tools",
        "",
        "--strict-mcp-config",
        "--mcp-config",
        '{"mcpServers":{}}',
        "--setting-sources",
        "",
        "--no-session-persistence",
        "--disable-slash-commands",
        "--max-turns",
        "1",
    ]


def build_argv(session: AgentSession, exe: str = "claude") -> list[str]:
    argv = [exe, "-p", "--output-format", "stream-json", "--verbose"]
    argv += ["--mcp-config", json.dumps(mcp_config(session)), "--strict-mcp-config", "--setting-sources", "user"]
    argv += ["--tools", "", "--allowedTools", f"mcp__{SERVER}"]
    argv += ["--max-turns", str(int(session.max_turns)), "--no-session-persistence"]
    if session.model:
        argv += ["--model", session.model]
    return argv


def parse_stream(lines: Iterable[str]) -> Iterator[AgentEvent]:
    """stream-json lines -> events. Blank lines are skipped; a line that is not a JSON object is an ``error`` event."""
    for m in json_lines(lines):
        if isinstance(m, AgentEvent):
            yield m
            continue
        t = m.get("type")
        if t == "system" and m.get("subtype") == "init":
            yield AgentEvent(
                "init",
                {k: m.get(k) for k in ("session_id", "model", "cwd")}
                | {"tools": list(m.get("tools") or []), "mcp_servers": list(m.get("mcp_servers") or [])},
            )
        elif t in ("assistant", "user"):
            for block in (m.get("message") or {}).get("content") or []:
                if not isinstance(block, dict):
                    continue
                b = block.get("type")
                if b == "text" and t == "assistant":
                    yield AgentEvent("text", {"text": block.get("text", "")})
                elif b == "tool_use":
                    name = block.get("name", "")
                    tool = name[len(PREFIX) :] if name.startswith(PREFIX) else None
                    yield AgentEvent(
                        "tool_use", {"id": block.get("id"), "name": name, "tool": tool, "input": block.get("input") or {}}
                    )
                elif b == "tool_result":
                    yield AgentEvent(
                        "tool_result",
                        {
                            "tool_use_id": block.get("tool_use_id"),
                            "is_error": bool(block.get("is_error")),
                            "text": text_of(block.get("content")),
                        },
                    )
        elif t == "result":
            yield AgentEvent("result", {k: m.get(k) for k in ("subtype", "is_error", "num_turns", "result", "duration_ms")})
        else:
            yield AgentEvent("other", {"type": t, "subtype": m.get("subtype")})


class ClaudeCode(HeadlessCLI):
    name = "claude-code"
    default_exe = "claude"
    label = "Claude Code"
    install = "install Claude Code and log in with `claude` once"

    def build_argv(self, session: AgentSession, exe: str) -> list[str]:
        return build_argv(session, exe)

    def parse_stream(self, lines: Iterable[str]) -> Iterator[AgentEvent]:
        return parse_stream(lines)
