"""What every adapter for a headless agent CLI shares: one one-shot session of the user's own program.

A subclass names the program and supplies ``build_argv`` (the prompt goes on stdin, never in argv) and
``parse_stream`` (output lines -> ``AgentEvent``s, ending with a ``result`` event). This module then:

- runs the program in a fresh, empty temporary folder (removed afterwards), not in the take, so no project file in the
  take (instructions, settings) loads as context; the take reaches the tools only through ``rushes mcp --root``;
- starts it in its own process group with the environment it inherited, untouched: the program does its own login,
  and this module never looks at the environment;
- stops the group past ``session.timeout_s`` (or on an error or Ctrl-C): SIGTERM, then SIGKILL after a grace period.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, Callable

from ..contract import RushesError
from . import AgentEvent, AgentResult, AgentSession, procs

SERVER = "rushes"  # the MCP server's name in the agent's config
PREFIX = f"mcp__{SERVER}__"  # tool_use "name" of a Rushes tool, the same for every adapter


def mcp_command(session: AgentSession) -> list[str]:
    return session.mcp_command or [sys.executable, "-m", "rushes", "mcp", "--root", str(session.cwd)]


def json_lines(lines: Iterable[str]) -> Iterator[dict[str, Any] | AgentEvent]:
    """Each non-blank line as a JSON object, or an ``error`` event for a line that is not one."""
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        try:
            m = json.loads(line)
        except json.JSONDecodeError:
            yield AgentEvent("error", {"message": "not JSON", "line": line[:200]})
            continue
        if not isinstance(m, dict):
            yield AgentEvent("error", {"message": "not a JSON object", "line": line[:200]})
            continue
        yield m


def text_of(content: Any) -> str:
    """The text blocks of MCP-style content (a string, or a list of ``{"type": "text", "text": ...}``)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


class HeadlessCLI:
    name = ""  # the adapter's name in ADAPTERS
    default_exe = ""
    label = ""  # the program as people know it, for messages
    install = ""  # how to install and log in, for the fix of a missing program

    def __init__(self, exe: str | None = None):
        self.exe = exe or self.default_exe

    def build_argv(self, session: AgentSession, exe: str) -> list[str]:
        raise NotImplementedError

    def parse_stream(self, lines: Iterable[str]) -> Iterator[AgentEvent]:
        raise NotImplementedError

    def unavailable(self) -> str | None:
        if shutil.which(self.exe) is None:
            return f"the `{self.exe}` program ({self.label}) is not on PATH"
        return None

    def run(self, session: AgentSession, on_event: Callable[[AgentEvent], None] | None = None) -> AgentResult:
        exe = shutil.which(self.exe)
        if exe is None:
            raise RushesError("missing_tool", self.unavailable() or "", fix=f"{self.install}; Rushes never handles the login")
        workdir = Path(tempfile.mkdtemp(prefix="rushes-agent-"))
        try:
            return self._run(session, exe, workdir, on_event)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _run(self, session: AgentSession, exe: str, workdir: Path, on_event: Callable[[AgentEvent], None] | None) -> AgentResult:
        events: list[AgentEvent] = []
        argv = self.build_argv(session, exe)
        if procs.jobs.batch_misreads(argv):
            raise RushesError(
                "usage",
                f"Windows would misread a folder name on the way to {self.label}: one of the signs & | < > ^ % is in it",
                fix="rename the folder of your projects without these signs, or install the program's own .exe",
            )
        p = procs.popen(
            argv, cwd=workdir, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace"
        )
        assert p.stdin is not None and p.stdout is not None
        expired = threading.Event()

        def expire() -> None:
            expired.set()
            procs.stop_group(p, whole=True)

        watchdog = threading.Timer(session.timeout_s, expire)
        watchdog.daemon = True
        finished = False
        writer = threading.Thread(target=_send, args=(p.stdin, session.prompt), daemon=True)
        try:
            watchdog.start()
            writer.start()  # a thread, so an agent that talks before it has read its whole prompt cannot deadlock us
            for ev in self.parse_stream(p.stdout):
                events.append(ev)
                if on_event:
                    on_event(ev)
            rc = p.wait()
            finished = True
        finally:  # a failing consumer, Ctrl-C or the timeout never leaves the agent (or its MCP server) running
            watchdog.cancel()
            if not finished:
                procs.stop_group(p, whole=True)
            p.stdout.close()
        procs.forget(p)
        writer.join(timeout=5)
        res = result(events, rc)
        if expired.is_set():
            res.ok, res.error = False, f"the agent did not finish within {session.timeout_s:g} s and was stopped"
        return res


def _send(stdin: Any, text: str) -> None:
    """Write the prompt and close stdin; an agent that exits without reading it is not an error here (its output and
    exit code say why). close() after a failed flush still closes the pipe."""
    try:
        stdin.write(text)
    except OSError:  # Windows does not always call it a broken pipe
        pass
    try:
        stdin.close()
    except OSError:  # Windows does not always call it a broken pipe
        pass


def result(events: list[AgentEvent], rc: int) -> AgentResult:
    """The session's outcome from its last ``result`` event (``subtype`` "success" is the only success) and exit code."""
    res = next((e for e in reversed(events) if e.kind == "result"), None)
    calls = [{"tool": e.data["tool"] or e.data["name"], "input": e.data["input"]} for e in events if e.kind == "tool_use"]
    text = (res.data.get("result") if res else None) or "\n".join(e.data["text"] for e in events if e.kind == "text")
    error = None
    if res is None:
        error = f"the agent exited {rc} without a result message"
    elif res.data.get("is_error") or res.data.get("subtype") != "success":
        error = f"the agent stopped: {res.data.get('subtype')}"
        if res.data.get("message"):
            error += f" ({res.data['message']})"
    elif rc != 0:
        error = f"the agent exited {rc}"
    return AgentResult(ok=error is None, text=text or "", tool_calls=calls, events=events, error=error)
