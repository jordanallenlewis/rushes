"""What AI tools this machine already has: agent programs on ``PATH`` and the local model server Rushes would use.

A report only. Nothing is selected, configured or sent anywhere, and no credential file or variable is read. A missing,
slow or broken program is a row in the report, never an error.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from .. import procs
from . import ADAPTERS

TIMEOUT_S = 5.0  # per call: some of these programs start a JavaScript or Python runtime first
_VERSION = re.compile(r"\d+\.\d+(?:\.\d+)?(?:[-+.][0-9A-Za-z.-]+)?")


@dataclass(frozen=True)
class AgentCLI:
    """One known agent program. Adding one is one row in ``KNOWN``."""

    id: str  # the adapter's name when Rushes has one (rushes.agent.ADAPTERS)
    exe: str
    # The program's own documented "am I signed in?" command: exit 0 = yes, 1 = no. Only list one that is local, and that
    # an older version refuses with another exit code rather than reading it as a prompt. Its output is never read.
    login_args: tuple[str, ...] = ()


KNOWN: tuple[AgentCLI, ...] = (
    AgentCLI("aider", "aider"),
    AgentCLI("claude-code", "claude"),
    AgentCLI("codex", "codex", login_args=("login", "status")),
    AgentCLI("copilot", "copilot"),
    AgentCLI("cursor", "cursor-agent"),
    AgentCLI("gemini", "gemini"),
    AgentCLI("goose", "goose"),
    AgentCLI("opencode", "opencode"),
)


def _version(path: str, timeout: float) -> tuple[str | None, str | None]:
    """(version, problem): exactly one is set."""
    try:
        r = procs.run_group(
            [path, "--version"],
            timeout=timeout,
            capture_output=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        return None, f"`--version` did not answer within {timeout:g} s"
    except OSError as e:
        return None, f"could not start: {e.strerror or type(e).__name__}"
    if r.returncode != 0:
        return None, f"`--version` exited with code {r.returncode}"
    m = _VERSION.search(r.stdout or "")
    return (m.group(0), None) if m else (None, "`--version` printed no version number")


def _login(path: str, args: tuple[str, ...], timeout: float) -> str:
    if not args:
        return "unknown"
    try:
        r = procs.run_group(
            [path, *args], timeout=timeout, capture_output=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return {0: "signed-in", 1: "signed-out"}.get(r.returncode, "unknown")


def _inspect(cli: AgentCLI, timeout: float) -> dict[str, Any]:
    path = shutil.which(cli.exe)
    version, problem = _version(path, timeout) if path else (None, None)
    return {
        "id": cli.id,
        "command": cli.exe,
        "installed": path is not None,
        "version": version,
        "problem": problem,
        "login": _login(path, cli.login_args, timeout) if path and problem is None else "unknown",
        "adapter": cli.id in ADAPTERS,
    }


def agents(known: tuple[AgentCLI, ...] = KNOWN, timeout: float = TIMEOUT_S) -> list[dict[str, Any]]:
    """One row per known agent program, in table order. They are asked at the same time, so one that hangs costs one
    timeout, not one each."""
    if not known:
        return []
    with ThreadPoolExecutor(max_workers=len(known)) as pool:
        return list(pool.map(lambda c: _inspect(c, timeout), known))


def local_model(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """The loopback model server ``llm.provider = "auto"`` would use. ``cfg`` is the profile's ``llm`` section; None
    (the profile could not be read) looks for nothing, because the opt-out could not be read either."""
    if cfg is None:
        return {"url": None, "model": None, "why": "not checked: the profile could not be read"}
    if cfg.get("provider", "auto") == "none":
        return {"url": None, "model": None, "why": "local detection off (llm.provider = none)"}
    from ..llm import detect_local  # noqa: PLC0415

    url, model, why = detect_local(cfg, announce=False)
    return {"url": url, "model": model, "why": why}


def lines(rows: list[dict[str, Any]], local: dict[str, Any]) -> list[str]:
    """The two lines ``rushes doctor`` prints."""
    found = []
    for r in rows:
        if not r["installed"]:
            continue
        notes = [r["problem"]] if r["problem"] else []
        notes += [r["login"].replace("-", " ")] if r["login"] != "unknown" else []
        notes += [] if r["adapter"] else ["not usable by `rushes agent` yet"]
        found.append(" ".join(x for x in (r["id"], r["version"]) if x) + (f" ({', '.join(notes)})" if notes else ""))
    server = f"{local['model']} at {local['url']}" if local["url"] else f"none ({local['why']})"
    return ["agent programs: " + (", ".join(found) or "none found on PATH"), f"local model server: {server}"]
