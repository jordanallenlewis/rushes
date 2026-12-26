"""``cli:<name>`` voice provider: a command-line text-to-speech program named in a profile table.

A table ``[generate.providers."cli:<name>"]`` with ``capability = "voice"`` and a ``command`` (an argument list such as
``["tts-program", "--out", "{output}", "{text}"]``) registers one provider per name. The program runs as a separate
process (never imported, so a GPL program is fine), with an argument list and no shell, in a fresh temporary folder, with
a minimal environment and a timeout, like ``ManifestCliProvider``. Rushes sends it only the text and the optional voice
description; it never sends a voice sample.

Invariants:
- Placeholders are whole words in one argument (``{text}``, ``{output}``, ``{voice}``, ``{language}``, ``{workdir}``); the substituted
  value is never parsed as a template, so the text (quotes, braces, a leading ``-``) stays exactly one argument.
- ``available()`` is true only when the command's program is on ``PATH``. On Windows a batch file does not count: its
  interpreter would run parts of the text as commands (``rushes.procs.program_for_text``).
- A failure raises; ``rushes.generate.voice()`` turns it into a notice and ``path = None``.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from ..procs import program_for_text, run_group
from .providers import Capability, Generated, Limits, Provider, ProviderKind, Request, get, register

PLACEHOLDER = re.compile(r"\{(text|output|voice|language|workdir)\}")


def _command(settings: dict[str, Any] | None) -> list[str]:
    command = (settings or {}).get("command")
    return [str(part) for part in command] if isinstance(command, list) else []


def _fill(part: str, values: dict[str, str]) -> str:
    return PLACEHOLDER.sub(lambda m: values[m.group(1)], part)


class CliVoiceProvider(Provider):
    kind = ProviderKind.CLI
    capabilities = frozenset({Capability.VOICE})
    limits = Limits()
    quality_rank = 30
    output_licence = "the terms of the text-to-speech program and its voice model (see their licences)"

    def __init__(self, name: str):
        self.name = name

    def available(self, settings: dict[str, Any] | None = None) -> bool:
        command = _command(settings)
        return bool(command and program_for_text(command[0]))

    def unavailable_reason(self, settings: dict[str, Any] | None = None) -> str | None:
        command = _command(settings)
        if not command:
            return f'set command in [generate.providers."{self.id}"]'
        if program_for_text(command[0]):
            return None
        if shutil.which(command[0]):
            return f"{command[0]} is a batch file, which Windows cannot hand a text safely; name the program it starts"
        return f"{command[0]} is not on PATH"

    def generate(self, request: Request) -> Generated:
        from .builtin import _minimal_env  # noqa: PLC0415 - builtin imports this module

        template = _command(request.settings)
        if not template:
            raise RuntimeError(f'no command in [generate.providers."{self.id}"]')
        voice = str(request.options.get("voice") or request.settings.get("voice") or "")
        with tempfile.TemporaryDirectory(prefix="rushes-voice-", dir=request.output.parent) as temp:
            workdir = Path(temp).resolve()
            output = workdir / f"voice{request.output.suffix or '.wav'}"
            values = {
                "text": request.prompt,
                "output": str(output),
                "voice": voice,
                "language": str(request.options.get("language") or "en"),
                "workdir": str(workdir),
            }
            command = [_fill(part, values) for part in template]
            env = [str(name) for name in request.settings.get("env") or []]
            try:
                done = run_group(
                    command, cwd=workdir, env=_minimal_env(env), timeout=float(request.settings.get("timeout_s", 300))
                )
            except (OSError, subprocess.TimeoutExpired) as e:
                raise RuntimeError(f"command failed: {e}") from e
            if done.returncode:
                detail = (done.stderr or done.stdout).strip()[-500:]
                raise RuntimeError(f"command exited {done.returncode}" + (f": {detail}" if detail else ""))
            if not output.is_file() or output.stat().st_size == 0:
                raise RuntimeError(f"command completed without writing {output.name}")
            shutil.copyfile(output, request.output)
        return Generated(request.output, model=str(request.settings.get("model") or Path(template[0]).name))


def install_configured(providers: dict[str, Any]) -> None:
    """Register a ``CliVoiceProvider`` for each ``cli:<name>`` table that declares ``capability = "voice"``."""
    for provider_id, table in (providers or {}).items():
        if not str(provider_id).startswith("cli:") or not isinstance(table, dict) or table.get("capability") != "voice":
            continue
        current = get(str(provider_id))
        if current is None or isinstance(current, CliVoiceProvider):
            register(CliVoiceProvider(str(provider_id).removeprefix("cli:")), replace=True)
