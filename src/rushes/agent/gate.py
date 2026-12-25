"""What a Rushes tool may return to the agent program: its model is usually hosted, so a tool result is a disclosure.

``tools.call_tool`` passes every result of a started command through ``refusal`` after the command ended and before
anything is returned. The rule, by what the result can hold:

1. **Tools without a take** (``NO_TAKE``: contract, stages, doctor, profile show / validate) always pass. They describe
   Rushes, this machine and the user's own profiles. Any other tool must name its take, or its result is withheld.
2. **The run folder has a transcript** (``work/sentences.json``): ``disclosure.refusal``, the check every hosted model
   call passes, over the whole transcript, the text of the result itself and the project's restrictions. One finding
   withholds every result of that take, also a state table.
3. **No transcript yet**: the pipeline must be able to start, so ``run``, ``run_stage`` and ``status`` (stage names,
   states, messages) and the error of any tool pass when their own text is clean, the project is not restricted, and
   the transcript file the take brings along (``transcript.json`` ...), if any, is clean too. Withheld: a successful
   result of any other tool (it is made of take text nobody checked), and everything while a transcribe that did not
   finish has left words behind (``LEFTOVERS``).
4. **The check itself fails** (an unreadable file, gitleaks failing): withheld.

The state looked at is the one after the command, so the run that writes the transcript is judged by that transcript.
A withheld result is an error envelope with the reason (sentence ids and rule names, never the text found); the
command has run, its files are in the run folder and the session goes on. ``scan.words`` entries are themselves words
the user wants kept private, so they are blanked in every result.

Not covered: files the agent program opens by itself (docs/explanation/agent-sessions.md).
"""

from __future__ import annotations

import contextlib
import os
import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ..contract import RushesError, envelope
from .child import AGENT_ENV

NO_TAKE = frozenset({"rushes_contract", "rushes_stages", "rushes_doctor", "rushes_profile_show", "rushes_profile_validate"})
STATE_TOOLS = frozenset({"rushes_run", "rushes_run_stage", "rushes_status"})
LEFTOVERS = ("words.json", "transcript.txt", "whisper*.json")  # transcribe writes these before work/sentences.json

TARGET = "agent program"
HIDDEN = "(kept on this machine)"
FIX = (
    "go on without this result and tell the user; they can run the same `rushes` command in a terminal to read it, "
    "or take the finding out of the footage"
)
# Cache keys and digests: 16 or 64 hex digits with a letter. Their digit runs would read as phone numbers.
_DIGEST = re.compile(r"(?=[0-9]*[a-f])(?:[0-9a-f]{64}|[0-9a-f]{16})")
# A run id (rushes.events: local time, "-", 8 hex digits). Its time and a hex part that starts with digits read as a
# phone or card number (20261221T152738-04717cc9 holds "152738-0471"), so it is not text the take could leak.
_RUN_ID = re.compile(r"\d{8}T\d{6}-(?:[0-9a-f]{8}|unknown)")
# A decision id such as "cut:8ab4769d9f": about one in a hundred has only digits, which reads as a phone number.
_DECISION_ID = re.compile(r"([a-z][a-z_-]*):[0-9a-f]{10}")
_ENV_LOCK = threading.Lock()


@contextlib.contextmanager
def _agent_env() -> Iterator[None]:
    """Profiles resolve here as in the tool child, so a ``./profiles`` folder cannot swap the ``scan.words`` used."""
    with _ENV_LOCK:
        before = {k: os.environ.get(k) for k in AGENT_ENV}
        os.environ.update(AGENT_ENV)
        try:
            yield
        finally:
            for k, v in before.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def _strings(value: Any, field: str = "") -> Iterator[str]:
    if isinstance(value, dict):
        for k, v in value.items():
            # Thumbnail cache paths in state.files use a SHA-256 filename.
            if field == "files" and isinstance(v, dict) and v.get("stage") == "thumbnails":
                yield re.sub(r"^(work/thumbs/candidate-\d+/generated/[\w-]+/)[a-f0-9]{64}(?=\.png(?:\.json)?$)", r"\1", str(k))
            else:
                yield str(k)
            if isinstance(v, str):
                if _RUN_ID.fullmatch(v):
                    continue
                if (
                    field == "inputs" or k in {"key", "planned_key", "asked_key", "qa_inputs", "rev", "digest", "sha256"}
                ) and _DIGEST.fullmatch(v):
                    continue
                if k in {"id", "ref"} and (made := _DECISION_ID.fullmatch(v)):
                    yield made.group(1)
                    continue
                if field == "inputs" or k == "input":
                    prefix, _, digest = v.rpartition(":")
                    if re.fullmatch(r"[\w.-]+(?::[\w-]+)?", prefix) and _DIGEST.fullmatch(digest):
                        yield prefix
                        continue
            yield from _strings(v, k)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)
    elif isinstance(value, str) and not _RUN_ID.fullmatch(value):
        yield value


def outgoing_text(env: dict, paths: tuple[str, ...] = ()) -> str:
    """Every string of the envelope (numbers are sizes, times and scores), without digests and without ``paths`` (the folders the agent itself named). The
    separator keeps a pattern from matching across two unrelated strings."""
    text = "\n|\n".join(_strings(env))
    for p in paths:
        text = text.replace(p, "")
    return text


def hide_words(value: Any) -> Any:
    """``value`` with the entries of ``scan.words`` blanked (flat as in state.json, or nested as in profile show)."""
    if isinstance(value, dict):
        out = {k: HIDDEN if k == "scan.words" and v else hide_words(v) for k, v in value.items()}
        if isinstance(out.get("scan"), dict) and out["scan"].get("words"):
            out["scan"] = out["scan"] | {"words": HIDDEN}
        return out
    return [hide_words(v) for v in value] if isinstance(value, list) else value


def refusal(tool: str, args: dict, env: dict) -> str | None:
    """Why the agent may not see ``env``, the result of ``tool`` (None: it may). ``args`` are the confined arguments.
    Never raises: a check that fails refuses, and says only what kind of error it was."""
    if tool in NO_TAKE:
        return None
    if "take" not in args:
        return "the tool names no take, so nothing can be checked"
    try:
        return _take_refusal(tool, args, env)
    except Exception as e:  # noqa: BLE001 - fail closed; the message could quote the take
        return f"the privacy check could not run ({type(e).__name__})"


def _take_refusal(tool: str, args: dict, env: dict) -> str | None:
    from .. import disclosure, profiles  # noqa: PLC0415
    from ..pipeline import Ctx, load_state  # noqa: PLC0415
    from ..privacy import restricted  # noqa: PLC0415

    try:
        with _agent_env():
            prof = profiles.load(args.get("profile", "talking-head"), None, args.get("hardware"), args.get("set"))
    except profiles.ProfileError:
        if (env.get("error") or {}).get("kind") == "profile_invalid":
            return None  # the command stopped at the same profile, before it opened the take
        raise
    take = Path(args["take"])
    outdir = Path(args["out"]) if "out" in args else take / "_rushes" / prof.name
    ctx = Ctx(take=take, outdir=outdir, profile=prof, apply_take_profile=False)
    text = outgoing_text(env, (str(outdir), str(take)))
    work = outdir / "work"  # not ctx.work, which creates the folder
    transcript = (work / "sentences.json").exists()
    if any(next(work.glob(n), None) for n in LEFTOVERS):
        # A failed retry can leave the previous sentences alongside new, unchecked words. The pipeline records
        # "running" before it starts, so a run folder with no transcribe record was not written by a retry.
        status = load_state(ctx)["stages"].get("transcribe", {}).get("status")
        if not transcript or status not in (None, "done"):
            return "transcribe did not finish, so the words it left are unchecked"
    if transcript:
        return disclosure.refusal(TARGET, ctx, text=text)

    if env.get("ok") and tool not in STATE_TOOLS:
        return "there is no work/sentences.json yet, so the take text in this result is unchecked"
    if why := _sidecar_refusal(ctx):
        return why
    rules, state = disclosure._text_hits(ctx, text)  # noqa: SLF001
    if rules or state == "failed":
        return f"the result holds secrets or personal data ({', '.join(rules) or 'gitleaks failed'})"
    boxes = "edits.json has redaction boxes" if ctx.edits().get("redact") else None
    if why := restricted(ctx) if work.is_dir() else boxes:
        return f"the project is restricted ({why})"
    return None


def _sidecar_refusal(ctx: Any) -> str | None:
    from .. import disclosure  # noqa: PLC0415
    from ..stages.transcribe import _sidecar, read_sidecar  # noqa: PLC0415

    side = _sidecar(ctx.take)
    if side is None:
        return None
    try:
        words = read_sidecar(side)
    except Exception:  # noqa: BLE001 - its message could quote the file
        return f"the take's {side.name} could not be read, so it is unchecked"
    rules, state = disclosure._text_hits(ctx, " ".join(w["w"] for w in words))  # noqa: SLF001
    if rules or state == "failed":
        return (
            f"local discovery found secrets or personal data in the take's {side.name} ({', '.join(rules) or 'gitleaks failed'})"
        )
    return None


def withheld(env: dict, why: str) -> dict:
    """The envelope the agent gets instead: whether the command worked, why its result stays here, what to do."""
    err = RushesError("gate_failed", f"result withheld from the agent: {why}", fix=FIX)
    return envelope(str(env.get("command")), False, {"withheld": True, "command_ok": bool(env.get("ok"))}, err)
