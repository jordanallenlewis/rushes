"""The agent contract: one versioned JSON envelope, a closed set of error kinds and fixed exit codes (ADR 0012).

Every ``--json`` output is one object on stdout; logs go to stderr. ``rushes contract --json`` prints the commands and
flags, generated from the argparse parsers, so docs and agents never depend on a hand-written list.
"""

from __future__ import annotations

import argparse
import contextlib
import contextvars
import errno
import json
import os
import shutil
import sys
from typing import Any

from . import __version__

CONTRACT_VERSION = 1

ERROR_KINDS: frozenset[str] = frozenset(
    {
        "usage",
        "bad_input",
        "profile_invalid",
        "missing_tool",
        "stage_failed",
        "gate_failed",
        "engine_unavailable",
        "licence_blocked",
        "publish_refused",
        "locked",
        "internal",
        "interrupted",
    }
)

# Exit statuses. "outdated" is a status, not an error kind; "interrupted" (Ctrl-C) is both.
EXIT: dict[str, int] = {
    "ok": 0,
    "stage_failed": 1,
    "gate_failed": 1,
    "engine_unavailable": 1,
    "licence_blocked": 1,
    "internal": 1,
    "usage": 2,
    "bad_input": 2,
    "profile_invalid": 2,
    "outdated": 3,
    "publish_refused": 4,
    "locked": 5,
    "missing_tool": 127,
    "interrupted": 130,
}


class RushesError(Exception):
    """A failure with a machine-readable kind and an actionable ``fix``."""

    def __init__(self, kind: str, message: str, *, fix: str = "", stage: str | None = None, file: str | None = None):
        if kind not in ERROR_KINDS:
            raise ValueError(f"unknown error kind {kind!r}; known: {', '.join(sorted(ERROR_KINDS))}")
        super().__init__(message)
        self.kind = kind
        self.envelope_kind = kind  # the kind the JSON envelope and the exit code use (EngineError maps its own)
        self.message = message
        self.fix = fix
        self.stage = stage
        self.file = file

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.envelope_kind, "message": self.message, "stage": self.stage, "file": self.file, "fix": self.fix}


FULL_DISK_B = 1 << 20  # less free space than this where a step wrote: when it failed there, it ran out of it
_FULL = {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}
_FULL_SAID = ("No space left on device", "Disk quota exceeded", "There is not enough space on the disk")
_READ_ONLY_SAID = ("Read-only file system", "The media is write protected")


def storage_error(e: BaseException, folder: str | os.PathLike | None = None) -> RushesError | None:
    """The plain error for a full disk or a place that cannot be written; None for any other failure. ``folder``: where
    the work was written. ffmpeg ends with the number of what went wrong, or only says it; a library may say nothing, so
    the free space there counts too."""
    chain: list[BaseException] = []
    x: BaseException | None = e
    while x is not None and x not in chain:
        chain.append(x)
        x = x.__cause__ or (None if isinstance(x, RushesError) else x.__context__)
    full = read_only = False
    where = ""
    for x in chain:
        if isinstance(x, RushesError) and x.kind != "stage_failed" or hasattr(x, "said"):  # it has its own plain words
            return None
        said = getattr(x, "stderr", None) or ""
        if isinstance(said, bytes):
            said = said.decode("utf-8", "replace")
        code = x.errno if isinstance(x, OSError) else None
        ended = (getattr(x, "returncode", None) or 0) & 0xFF
        is_full = code in _FULL or ended == 256 - errno.ENOSPC or any(t in said for t in _FULL_SAID)
        is_read_only = code == errno.EROFS or ended == 256 - errno.EROFS or any(t in said for t in _READ_ONLY_SAID)
        full, read_only = full or is_full, read_only or is_read_only
        if (is_full or is_read_only) and (file := getattr(x, "filename2", None) or getattr(x, "filename", None)):
            where = where or os.fsdecode(file)
    if not full and not read_only and folder is not None and not isinstance(e, PermissionError):
        with contextlib.suppress(OSError):
            full = shutil.disk_usage(folder).free < FULL_DISK_B
    if full:
        place = str(folder or where)
        return RushesError(
            "stage_failed",
            f"the disk is full ({place})" if place else "the disk is full",
            fix="free some space or choose another disk with --out, then run again",
            file=where or None,
        )
    if read_only:
        place = where or str(folder or "")
        return RushesError(
            "usage",
            f"{place or 'the folder'} cannot be written: it is on a read-only disk",
            fix="copy the recordings to a folder you can write in, or choose an output folder with --out",
            file=where or None,
        )
    if isinstance(e, PermissionError) and e.filename:
        name = os.fsdecode(e.filename)
        return RushesError("bad_input", f"no permission for {name}", fix="check the file and folder permissions", file=name)
    return None


def envelope(
    command: str, ok: bool, data: dict | list | None, error: RushesError | None = None, warnings: list[str] | None = None
) -> dict:
    return {
        "rushes_json": CONTRACT_VERSION,
        "command": command,
        "ok": ok,
        "data": data if data is not None else {},
        "error": error.as_dict() if error else None,
        "warnings": list(warnings or []),
    }


# ``rushes.cli.call`` (the local API) collects the envelope here instead of stdout; per thread / task, never global.
CAPTURE: contextvars.ContextVar[list | None] = contextvars.ContextVar("rushes_capture", default=None)


def emit(env: dict, compact: bool = False) -> int:
    """Print the envelope as the only thing on stdout (``compact``: on one line, the last line after NDJSON events of
    ``rushes run --events -``); return the process exit code. Under ``cli.call`` the envelope is captured instead."""
    sink = CAPTURE.get()
    if sink is not None:
        sink.append(json.loads(json.dumps(env, default=str)))  # exactly what stdout would carry
        return EXIT["ok"] if env["ok"] else EXIT[(env.get("error") or {}).get("kind") or "stage_failed"]
    sys.stdout.write(json.dumps(env, indent=None if compact else 1, default=str) + "\n")
    sys.stdout.flush()
    if env["ok"]:
        return EXIT["ok"]
    err = env.get("error")
    return EXIT[err["kind"]] if err else EXIT["stage_failed"]


STABLE = {"run", "status", "taste", "profile", "doctor", "publish"}


def _input_schema(parser: argparse.ArgumentParser) -> dict | None:
    """Describe flat commands with standard argument types. Nested commands have separate option sets."""
    props = {}
    required = []
    for a in parser._actions:  # noqa: SLF001
        if a.dest == "help" or a.help is argparse.SUPPRESS:
            continue
        if isinstance(a, argparse._SubParsersAction) or a.type not in (None, str, int, float):  # noqa: SLF001
            return None
        flag = next((f for f in a.option_strings if f.startswith("--")), None)
        # A new spelling can lead in help without changing the original JSON name.
        canonical = "--" + a.dest.replace("_", "-")
        key = a.dest if not flag or canonical in a.option_strings else flag[2:].replace("-", "_")
        kind = {int: "integer", float: "number"}.get(a.type, "string")
        if isinstance(a, argparse._StoreTrueAction):  # noqa: SLF001
            kind = "boolean"
        prop: dict[str, Any] = {"type": kind}
        if a.choices:
            prop["enum"] = list(a.choices)
        if isinstance(a, argparse._AppendAction) or a.nargs in ("+", "*"):  # noqa: SLF001
            prop = {"type": "array", "items": prop}
            if a.nargs == "+":
                prop["minItems"] = 1
        if a.help:
            prop["description"] = a.help
        if a.default is not None:
            prop["default"] = a.default
        if a.required and a.nargs != "*":
            required.append(key)
        props[key] = prop
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


def _command_info(p: argparse.ArgumentParser) -> dict:
    flags, positionals = [], []

    def collect(parser: argparse.ArgumentParser) -> None:
        for a in parser._actions:  # noqa: SLF001
            if a.help is argparse.SUPPRESS:
                continue
            if a.option_strings:
                flags.extend(a.option_strings)
            elif a.dest not in ("help", argparse.SUPPRESS):
                positionals.append(a.dest)
            if isinstance(a, argparse._SubParsersAction):  # noqa: SLF001
                for child in a.choices.values():
                    collect(child)

    collect(p)
    return {
        "help": p.description or "",
        "positionals": list(dict.fromkeys(positionals)),
        "flags": sorted(set(flags)),
        "tier": "stable" if p.prog.split()[-1] in STABLE else "beta",
    }


def contract(parser: argparse.ArgumentParser) -> dict:
    """The contract of ``parser`` (``rushes.cli.build_parser()``). The parser is passed in, never imported here: every
    stage key fingerprints the modules ``pipeline`` imports (this one among them), and the CLI must not be one."""
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))  # noqa: SLF001
    helps = {c.dest: c.help for c in sub._choices_actions}  # noqa: SLF001
    cmds = {}
    for name, p in sub.choices.items():
        info = _command_info(p)
        if schema := _input_schema(p):
            info["inputSchema"] = schema
        info["help"] = helps.get(p.prog.split()[-1]) or info["help"]
        cmds[name] = info
    events = events_contract()
    cmds["status"]["data_properties"] = {"qa_inputs_changed": {"type": "boolean"}}
    for command in ("run", "qa"):
        cmds[command]["data_properties"] = {"failed_checks": events["json_schema"]["properties"]["failed_checks"]}
    cmds["run"]["data_properties"]["storyboard_missing"] = events["json_schema"]["properties"]["storyboard_missing"]
    said = {"type": "object", "required": ["why", "fix"]}
    said["properties"] = {"why": {"type": "string"}, "fix": {"type": "string"}, "run": {"type": "object"}}
    for command in ("run", "status"):
        cmds[command]["data_properties"] |= {"publish_outdated": said, "shorts_outdated": said, "publish_waits": said}
    cmds["publish"]["data_properties"] = {"waits": said}
    return {
        "rushes_json": CONTRACT_VERSION,
        "version": __version__,
        "error_kinds": sorted(ERROR_KINDS),
        "exit_codes": EXIT,
        "commands": cmds,
        "events": events,
        "serve": serve_contract(parser),
    }


def serve_contract(parser: argparse.ArgumentParser) -> dict:
    """``rushes serve``: the local API's endpoints, the CLI command each mirrors, and what this build supports."""
    from .serve.spec import describe  # noqa: PLC0415 (standard library only: no web framework imported)

    return describe(parser)


def events_contract() -> dict:
    """The progress event stream (``rushes.events``): its schema id, types, where it goes and the JSON Schema."""
    from .events import SCHEMA_ID, WORK_FILE, load_schema  # noqa: PLC0415

    s = load_schema()
    return {
        "schema": SCHEMA_ID,
        "types": s["properties"]["type"]["enum"],
        "flag": "rushes run --events -|fd:N|PATH",
        "file": f"work/{WORK_FILE}",
        "json_schema": s,
    }


_EVENT_MEANING = {
    "run_start": "`stages` (in order), `unneeded` (stage to reason), `cut_mode`, `take`, `outdir`, `profile`, `mode` (serial / dag), `deps` (stage -> stages it waits for)",
    "waiting": "a stage cannot start yet: `waits_on` (missing inputs, `slot:<lane>`, `memory` or `placement`), `lane`",
    "start": "a stage starts: `stage`, `layer`, `index` of `of`, `lane` (cpu, gpu:<backend>, remote:<machine>)",
    "progress": "`fraction`, `piece` of `pieces`, `frames`, `fps`, `eta_s`, `message` (each when known)",
    "preview": "a file to look at: `path` (relative to the run folder), `kind` (image / video), `piece`",
    "gate": "one quality gate: `gate`, `ok`, `warn_only`",
    "frame": "a live frame: `path` (work/live/<stage>.jpg), `kind` (frame / matte / overlay), `t_out`, `piece`",
    "device": "where the stage's engine runs: `backend` (cpu, gpu:<backend>, remote:<machine>), `engine`",
    "notice": "the stage goes on degraded: `kind` (warning / notice), `message`, `fix` (one command), `models`, optional output seconds `video_t`",
    "considering": "agent mind: options a stage weighs: `message`, `candidates`, `criteria`, `scores`",
    "decided": "agent mind: the choice: `message`, `reason`, `candidates` (script takes include source, start, duration), `chosen`, `rejected`, `confidence`, `decision_id` (R2 id)",
    "done": "terminal: `secs`, optional `nothing_to_do` (stage to reason), `cache` (`hit`, `miss` or `skip`)",
    "error": "terminal: `kind` (an error kind above), `message`, `fix`, `secs`, optional `failed_checks` or `storyboard_missing`",
    "held": "the stage waits for a person. Fields include `waits_for` (`signoff` or `storyboard`), optional `group` or `storyboard_missing`, `message`, `fix` and `secs`",
    "model": "the local model at the start of a run: `state` (`loading`, `ready` or `down`), `secs` waited so far",
    "run_end": "`ok`, `failed` (the stage, or null), `secs`; a run that waits for a person: `ok` false, `failed` null, `waits_for`, `group`, `message`, `fix`; a run that could not start (`locked`): `kind`, `message`, `fix`",
}


_KIND_MEANING = {
    "usage": "bad arguments or a missing file named on the command line",
    "bad_input": "an input file, manifest or downloaded file failed validation",
    "profile_invalid": "a profile key or value is wrong (the message names it, with a did-you-mean)",
    "missing_tool": "an external program is not installed (ffmpeg, Node for HyperFrames ...)",
    "stage_failed": "a stage could not finish",
    "gate_failed": "a quality gate failed or the run waits for a person (`waits_for`). With `storyboard_missing` in `data`, retry or edit the storyboard",
    "engine_unavailable": "no backend of the chosen engine can run here",
    "licence_blocked": "an engine's licence needs `plugins.allow`",
    "publish_refused": "publishing was refused (public without `--confirm-public`, qa not passed ...)",
    "locked": "another run holds the take's lock",
    "internal": "a bug: please report it",
    "interrupted": "stopped by Ctrl-C",
}


def contract_markdown(parser: argparse.ArgumentParser) -> str:
    """``docs/reference/cli.md``: the contract of ``parser`` as a page (generated; a test keeps the file in sync)."""
    c = contract(parser)
    L = [
        "# CLI reference",
        "",
        "Generated by `rushes contract --markdown` from the argument parsers; do not edit by hand. Agents read the same",
        "data as JSON with `rushes contract --json`. Every `--json` output is one envelope on stdout",
        f'(`{{"rushes_json": {CONTRACT_VERSION}, "command", "ok", "data", "error", "warnings"}}`); logs go to stderr.',
        "",
        "## Commands",
        "",
        "Stable commands keep their flags and JSON fields within a major version (ADR 0012); beta commands may change in a",
        "minor release.",
        "",
        "Use `rushes taste` for every `rushes profile` action. Both spellings return the same JSON, including",
        "the original `profile` command name. `--taste`, `--taste-path` and `--shared-tastes` also accept the old",
        "spellings `--profile` (or `-p` where shown), `--profile-path` and `--shared-styles`.",
        "",
        "| Command | Tier | Arguments | Flags | What it does |",
        "|---|---|---|---|---|",
    ]
    for name, i in c["commands"].items():
        flags = " ".join(f"`{f}`" for f in i["flags"] if f not in ("-h", "--help"))
        pos = " ".join(f"`{p}`" for p in i["positionals"]) or "-"
        L.append(f"| `{name}` | {i['tier']} | {pos} | {flags} | {(i['help'] or '').replace('|', '/')} |")
    L += [
        "",
        "`rushes run --tier draft --json` is `rushes draft --json` under the `run` command: its `data` is the draft record",
        "(`draft`, `video`, `placeholders`, `seconds`, ...), not the full tier's stage summary (ADR 0012 addendum).",
        "",
        "When final checks fail, `run` and `qa` include `data.failed_checks` in report order. Each entry has an `id`,",
        "a `sentence`, `time` in seconds in the finished video, measured `value`, `limit`, and whether a setting can",
        "help (`fixable`). Follow `fix` and `profile_key` before running `command` from the take folder. The first stage",
        "to repeat is `rerun_from`. Unknown values are null.",
        "For `matte_interior_dips`, `value` and `limit` are fractions of the cut-out's interior. The time marks the",
        "worst failing frame. Optional `engine` and `backend` identify what made that part of the cut-out.",
        "The same list appears on the stage error event. See `commands.run.data_properties` for its schema.",
        "After a failed check, `status` reports `qa_inputs_changed` when a comparison is available.",
        "When the title, the description, the chapters, the captions or the thumbnails do not belong to the finished video, `run`",
        "and `status` have `publish_outdated`: `why`, `fix`, the command that brings them up to date, and `run`, the same as a body",
        "for the studio's run (not when a setting, the storyboard or a damaged file is in the way). `fix` then says first what to do",
        "before that command: approve the storyboard, or delete the damaged file. `publish` refuses until then.",
        "`shorts_outdated` says the same of the Shorts, in the same form: `publish --short` refuses until they are made again.",
        "When changes of the edits wait that no run has made yet, they have `publish_waits` in the same form, and `publish` has it",
        "as `waits`: it goes on, with the video as it was before them.",
    ]
    L += ["", "## Error kinds and exit codes", "", "| Kind | Exit code | Meaning |", "|---|---|---|"]
    for k in c["error_kinds"]:
        L.append(f"| `{k}` | {EXIT[k]} | {_KIND_MEANING.get(k, '')} |")
    L += ["", f"Other exit statuses: `ok` {EXIT['ok']}, `outdated` {EXIT['outdated']} (`rushes deps check --fail-outdated`).", ""]
    ev = c["events"]
    L += [
        "## Event stream",
        "",
        f"`{ev['flag']}` streams `{ev['schema']}` events as JSON lines; every run also writes them to `{ev['file']}`.",
        "With `--events -` stdout holds the events, then the envelope as the last line, on one line. The JSON Schema is",
        "`rushes contract --json` -> `data.events.json_schema`; see [events.md](events.md).",
        "",
        "| Type | Fields |",
        "|---|---|",
        *(f"| `{t}` | {_EVENT_MEANING.get(t, '')} |" for t in ev["types"]),
        "",
    ]
    return "\n".join(L)
