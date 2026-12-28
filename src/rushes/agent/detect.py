"""What AI tools this machine already has: agent programs on ``PATH`` and the local model server Rushes would use.

A report only. Nothing is selected, configured or sent anywhere, and no credential file or variable is read. A missing,
slow or broken program is a row in the report, never an error.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from .. import procs
from . import ADAPTERS

TIMEOUT_S = 5.0  # per call: some of these programs start a JavaScript or Python runtime first
DETECT_ENV = "RUSHES_AGENT_DETECT"  # "0" starts no agent program for the process (the test suite sets it)
# A whole token such as 1.2, v1.2.3 or 1.2.3-beta.1; never part of an IP address, a path or a host name.
_VERSION = re.compile(r"(?<![\w.])v?(\d+\.\d+(?:\.\d+)?(?:[-+][0-9A-Za-z]+(?:\.[0-9A-Za-z]+)?)?)(?!\.?\w)")


@dataclass(frozen=True)
class AgentCLI:
    """One known agent program. Adding one is one row in ``KNOWN``."""

    id: str  # the adapter's name when Rushes has one (rushes.agent.ADAPTERS)
    exe: str
    # The program's own documented "am I signed in?" command: exit 0 = yes, 1 = no. Only list a local command and
    # gate it by version if an older program might read it as a prompt. Its output is never read.
    login_args: tuple[str, ...] = ()


KNOWN: tuple[AgentCLI, ...] = (
    AgentCLI("aider", "aider"),
    AgentCLI("claude-code", "claude", login_args=("auth", "status")),
    AgentCLI("codex", "codex", login_args=("login", "status")),
    AgentCLI("copilot", "copilot"),
    AgentCLI("cursor", "cursor-agent"),
    AgentCLI("gemini", "gemini"),
    AgentCLI("goose", "goose"),
    AgentCLI("opencode", "opencode"),
)


TEXT_PROGRAMS = {f"cli:{cli.id}": cli for cli in KNOWN if cli.id in ADAPTERS}


def minimal_env() -> dict[str, str]:
    """Keep program lookup, locale and settings locations. The program handles its own login."""
    keys = {
        "PATH",
        "HOME",
        "USER",
        "LANG",
        "TMPDIR",
        "CODEX_HOME",
        "CLAUDE_CONFIG_DIR",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_CACHE_HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "SYSTEMROOT",
        "TEMP",
        "NODEFAULTCURRENTDIRECTORYINEXEPATH",  # Windows: a .cmd starts its program from PATH, not from the current folder
    }
    return {key: os.environ[key] for key in keys if key in os.environ}


def _version(path: str, timeout: float, cwd: str | None) -> tuple[str | None, str | None]:
    """(version, problem): exactly one is set."""
    try:
        r = procs.run_group(
            [path, "--version"],
            timeout=timeout,
            capture_output=False,
            env=minimal_env(),
            cwd=cwd,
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
    return (m.group(1), None) if m else (None, "`--version` printed no version number")


def _login(path: str, args: tuple[str, ...], timeout: float, cwd: str | None) -> str:
    if not args:
        return "unknown"
    try:
        r = procs.run_group(
            [path, *args],
            timeout=timeout,
            env=minimal_env(),
            cwd=cwd,
            capture_output=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return {0: "signed-in", 1: "signed-out"}.get(r.returncode, "unknown")


def inspect_program(cli: AgentCLI, timeout: float, *, cwd: str | None = None, path: str | None = None) -> dict[str, Any]:
    path = path or shutil.which(cli.exe)
    cwd = cwd or os.path.expanduser("~")  # not the folder of the videos: these programs read settings from where they start
    version, problem = _version(path, timeout, cwd) if path else (None, None)
    args = cli.login_args
    if cli.id == "claude-code":
        # Older releases may interpret "auth status" as a prompt. Require a known stable version.
        if (
            not version
            or not re.fullmatch(r"[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}", version)
            or tuple(map(int, version.split("."))) < (2, 1, 41)
        ):
            args = ()
    return {
        "id": cli.id,
        "command": cli.exe,
        "installed": path is not None,
        "version": version,
        "problem": problem,
        "login": _login(path, args, timeout, cwd) if path and problem is None else "unknown",
        "adapter": cli.id in ADAPTERS,
    }


def off() -> str | None:
    """Why no agent program may be started in this process, or None."""
    if os.environ.get(DETECT_ENV, "1").strip().lower() in ("0", "false", "no", "off"):
        return f"not checked ({DETECT_ENV}=0)"
    if os.environ.get("RUSHES_AGENT_GUARD") == "1":
        return "not checked in agent sessions (RUSHES_AGENT_GUARD=1)"
    return None


def agents(known: tuple[AgentCLI, ...] = KNOWN, timeout: float = TIMEOUT_S) -> list[dict[str, Any]]:
    """One row per known agent program, in table order. They are asked at the same time, so one that hangs costs one
    timeout, not one each. Empty when ``off()``."""
    if not known or off():
        return []
    with ThreadPoolExecutor(max_workers=len(known)) as pool:
        return list(pool.map(lambda c: inspect_program(c, timeout), known))


def _origin(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if not host or parts.scheme not in ("http", "https"):
            return None
        if ":" in host:
            host = f"[{host}]"
        port = f":{parts.port}" if parts.port is not None else ""
        return f"{parts.scheme}://{host}{port}"
    except ValueError:
        return None


def local_model(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """The model server Rushes would use: ``llm.base_url`` for ``openai-compatible``, else the loopback server
    ``auto`` detects. ``cfg`` is the profile's ``llm`` section; None (the profile could not be read) looks for nothing,
    because the opt-out could not be read either."""
    if cfg is None:
        return {"url": None, "model": None, "why": "not checked: the profile could not be read"}
    provider = cfg.get("provider", "auto")
    if provider == "none":
        return {"url": None, "model": None, "why": "local detection off (llm.provider = none)"}
    if provider == "openai-compatible":  # llm.tiers() uses base_url as given and never detects
        url = _origin(cfg.get("base_url") or "")
        return {"url": url, "model": cfg.get("model") or None, "why": "llm.provider = openai-compatible"}
    from ..llm import detect_local  # noqa: PLC0415

    url, model, why = detect_local(cfg, announce=False)
    # Detection explanations can include the full list of probed URLs.
    if url:
        why = "local endpoint answered"
    elif why.startswith("no local endpoint answered"):
        why = "no local endpoint answered"
    return {"url": _origin(url) if url else None, "model": model, "why": why}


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
    server = f"{local['model'] or 'a model'} at {local['url']}" if local["url"] else f"none ({local['why']})"
    return ["agent programs: " + (", ".join(found) or off() or "none found on PATH"), f"local model server: {server}"]
