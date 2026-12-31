"""One text request through a signed-in adapter. Never expose the prompt in argv or echo program diagnostics."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path

from .. import procs
from ..llm import LLMError, ProviderUnavailable
from . import claude_code, codex, detect


def _with_pictures(command: list[str], prompt: str, images: Sequence[str]) -> tuple[list[str], str]:
    """The request as Claude Code reads pictures: one message on stdin, never a file name it could open."""
    command[command.index("--output-format") + 1] = "stream-json"
    blocks: list[dict] = [{"type": "text", "text": prompt}]
    blocks += [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": i}} for i in images]
    said = json.dumps({"type": "user", "message": {"role": "user", "content": blocks}}) + "\n"
    return [*command, "--input-format", "stream-json", "--verbose"], said


def _answer_in(stream: str) -> str:
    for line in reversed(stream.splitlines()):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") == "result" and not row.get("is_error"):
            return str(row.get("result") or "")
    return ""


def complete(provider: str, prompt: str, timeout: float, model: str = "", images: Sequence[str] = ()) -> tuple[str, str]:
    """The reply and the program's version. ``images``: base64 JPEGs; the caller has checked that it may see them."""
    cli = detect.TEXT_PROGRAMS[provider]
    if reason := detect.off():
        raise ProviderUnavailable(reason)
    if not (exe := shutil.which(cli.exe)):
        raise ProviderUnavailable(f"{cli.exe} executable not found")
    exe = str(Path(exe).absolute())
    deadline = time.monotonic() + timeout
    try:
        with tempfile.TemporaryDirectory(prefix="rushes-text-") as temp:
            row = detect.inspect_program(cli, min(timeout / 3, detect.TIMEOUT_S), cwd=temp, path=exe)
            if row["problem"]:
                raise ProviderUnavailable(row["problem"])
            if row["login"] != "signed-in":
                raise ProviderUnavailable(
                    f"{cli.exe} signed out" if row["login"] == "signed-out" else f"cannot verify {cli.exe} sign-in"
                )
            output = None
            if cli.id == "codex":
                output = Path(temp) / "answer.txt"
                command = codex.text_argv(exe, str(output))
                for k, image in enumerate(images, 1):
                    file = Path(temp) / f"picture-{k}.jpg"
                    file.write_bytes(base64.b64decode(image))
                    command += ["-i", str(file)]
            else:
                command = claude_code.isolated_argv(exe)
            if images and cli.id != "codex":
                command, prompt = _with_pictures(command, prompt, images)
            if model:
                command += ["--model", model]
            if output:
                command.append("-")
            done = procs.run_group(
                command,
                cwd=temp,
                env=detect.minimal_env(),
                input_text=prompt,
                timeout=deadline - time.monotonic(),
                encoding="utf-8",
                errors="replace",
            )
            if done.returncode:
                error = (done.stderr + done.stdout).lower()
                if any(word in error for word in ("limit", "quota", "429", "out of credits")):
                    raise LLMError(f"{cli.exe} plan or rate limit reached")
                if any(word in error for word in ("login", "log in", "sign in", "unauthorized")):
                    raise LLMError(f"{cli.exe} signed out")
                raise LLMError(f"{cli.exe} exited with code {done.returncode}")
            reply = output.read_text(encoding="utf-8") if output else _answer_in(done.stdout) if images else done.stdout
            if not reply.strip():
                raise LLMError(f"{cli.exe} returned empty output")
            return reply, row["version"]
    except subprocess.TimeoutExpired:
        raise LLMError(f"{cli.exe} timed out") from None
    except (OSError, UnicodeError):
        raise LLMError(f"{cli.exe} could not run or returned unreadable output") from None
