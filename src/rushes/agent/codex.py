"""Codex CLI adapter: runs the user's own `codex exec` one-shot, with the Rushes MCP server and as little else as the
program allows.

Flags as listed by `codex exec --help` (Codex CLI 0.177.3): ``--json`` (one event per line), ``--ephemeral`` (no
session files), ``--ignore-user-config`` (``$CODEX_HOME/config.toml`` is not loaded, so none of the user's own MCP
servers, profiles or approval settings apply; the program still does its own login), ``--ignore-rules`` (no user or
project execpolicy rules), ``--skip-git-repo-check`` (the working folder is not a repository), ``--sandbox
read-only``, ``--color never``, optionally ``--model``, and ``-`` (the prompt is read from stdin).

``exec`` has no dedicated flag for an MCP server or the approval policy, so those go in ``-c key=value`` overrides
(TOML values; the help calls ``-c`` deprecated but it is the only way): ``approval_policy="never"`` (``codex exec``
rejects every approval request it receives, so a tool that needed one would fail), ``project_doc_max_bytes=0`` (no
project instruction files), and ``mcp_servers.rushes.command`` / ``.args`` with
``.default_tools_approval_mode="approve"`` (the Rushes tools run without asking). Key names are from the program's
own config schema.

What cannot be restricted: Codex has no flag that removes its built-in tools. The adapter turns off the features named
in ``DISABLED_FEATURES`` (names from the program's feature list), but does not rely on it: the model may still have a
shell, which runs in the read-only sandbox. That sandbox stops writes and network access, not reads, so a shell
command can read any file the user can. Codex has no turn limit either: ``session.max_turns`` is not passed, and only
``session.timeout_s`` bounds a session. Files in ``$CODEX_HOME`` other than ``config.toml`` (for example the user's
global instructions file) may still load.

The working folder, process group, timeout and environment rules are ``rushes.agent.headless``.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from typing import Any

from . import AgentEvent, AgentSession
from .headless import PREFIX, SERVER, HeadlessCLI, json_lines, mcp_command, text_of

# best effort, see the module docstring: the shell is assumed to stay, inside the read-only sandbox
DISABLED_FEATURES = ("shell_tool", "unified_exec")


def _toml(value: Any) -> str:
    return json.dumps(value)  # a JSON string or list of strings is also a TOML basic string or array


def build_argv(session: AgentSession, exe: str = "codex") -> list[str]:
    cmd = mcp_command(session)
    srv = f"mcp_servers.{SERVER}"
    argv = isolated_argv(exe)
    argv.insert(2, "--json")
    argv += ["--sandbox", "read-only"]
    for key, value in (
        (f"{srv}.command", cmd[0]),
        (f"{srv}.args", list(cmd[1:])),
        (f"{srv}.default_tools_approval_mode", "approve"),
    ):
        argv += ["-c", f"{key}={_toml(value)}"]
    if session.model:
        argv += ["--model", session.model]
    return [*argv, "-"]


def isolated_argv(exe: str) -> list[str]:
    """Start with user configuration, command execution and web search disabled. No Rushes tools."""
    argv = [exe, "exec", "--color", "never", "--ephemeral", "--ignore-user-config", "--ignore-rules"]
    argv += ["--skip-git-repo-check"]
    for f in DISABLED_FEATURES:
        argv += ["--disable", f]
    for key, value in (
        ("approval_policy", "never"),
        ("web_search", "disabled"),  # on by default; the old feature flags no longer turn it off
        ("project_doc_max_bytes", 0),
    ):
        argv += ["-c", f"{key}={_toml(value)}"]
    return argv


def text_argv(exe: str, output: str) -> list[str]:
    # The agent sandbox allows reads outside the workspace. Only grant the empty working folder here.
    return isolated_argv(exe) + [
        "-c",
        'default_permissions="rushes"',
        "-c",
        'permissions.rushes.filesystem={":workspace_roots"="read"}',
        "-c",
        'model_reasoning_effort="low"',
        "-o",
        output,
    ]


def _arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {"raw": raw}
    return raw if isinstance(raw, dict) else {}


def _tool_use(item: dict[str, Any]) -> AgentEvent:
    if item.get("type") == "mcp_tool_call":
        server, tool = item.get("server") or "", item.get("tool") or ""
        name = f"mcp__{server}__{tool}"  # the same naming as the Claude Code adapter
        return AgentEvent(
            "tool_use",
            {
                "id": item.get("id"),
                "name": name,
                "tool": tool if name.startswith(PREFIX) else None,
                "input": _arguments(item.get("arguments")),
            },
        )
    # the built-in shell: reported, so a session that used it says so
    return AgentEvent(
        "tool_use", {"id": item.get("id"), "name": "shell", "tool": None, "input": {"command": item.get("command")}}
    )


def _tool_result(item: dict[str, Any]) -> AgentEvent:
    err = item.get("error")
    if item.get("type") == "mcp_tool_call":
        res = item.get("result") or {}
        text = text_of(res.get("content")) if isinstance(res, dict) else ""
        failed = bool(err) or item.get("status") == "failed" or (isinstance(res, dict) and bool(res.get("is_error")))
        if not text and isinstance(err, dict):
            text = str(err.get("message") or "")
    else:
        text = str(item.get("aggregated_output") or "")
        failed = item.get("status") == "failed" or item.get("exit_code") not in (0, None)
    return AgentEvent("tool_result", {"tool_use_id": item.get("id"), "is_error": failed, "text": text})


def parse_stream(lines: Iterable[str]) -> Iterator[AgentEvent]:
    """`codex exec --json` lines -> events. Blank lines are skipped; a line that is not a JSON object is an ``error``."""
    started: set[Any] = set()
    last_text = ""
    for m in json_lines(lines):
        if isinstance(m, AgentEvent):
            yield m
            continue
        t = m.get("type")
        item = m.get("item") if isinstance(m.get("item"), dict) else {}
        kind = item.get("type")
        if t == "thread.started":
            yield AgentEvent(
                "init", {"session_id": m.get("thread_id"), "model": None, "cwd": None, "tools": [], "mcp_servers": []}
            )
        elif t in ("item.started", "item.completed") and kind in ("mcp_tool_call", "command_execution"):
            if item.get("id") not in started:  # a call may appear only once it completed
                started.add(item.get("id"))
                yield _tool_use(item)
            if t == "item.completed":
                yield _tool_result(item)
        elif t == "item.completed" and kind == "agent_message":
            last_text = str(item.get("text") or "")
            yield AgentEvent("text", {"text": last_text})
        elif t == "turn.completed":
            yield AgentEvent(
                "result", {"subtype": "success", "is_error": False, "num_turns": None, "result": last_text, "duration_ms": None}
            )
        elif t == "turn.failed":
            message = str((m.get("error") or {}).get("message") or "")
            yield AgentEvent(
                "result",
                {
                    "subtype": "turn_failed",
                    "is_error": True,
                    "num_turns": None,
                    "result": last_text,
                    "duration_ms": None,
                    "message": message,
                },
            )
        elif t == "error":
            yield AgentEvent("error", {"message": str(m.get("message") or "")})
        else:
            yield AgentEvent("other", {"type": t, "subtype": kind})


class Codex(HeadlessCLI):
    name = "codex"
    default_exe = "codex"
    label = "Codex CLI"
    install = "install the Codex CLI and log in with `codex login` once"

    def build_argv(self, session: AgentSession, exe: str) -> list[str]:
        return build_argv(session, exe)

    def parse_stream(self, lines: Iterable[str]) -> Iterator[AgentEvent]:
        return parse_stream(lines)
