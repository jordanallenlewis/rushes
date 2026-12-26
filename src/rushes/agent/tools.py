"""Rushes as agent tools: each tool is one `rushes ... --json` command line, nothing more (parity).

``argv_for`` maps a tool call to the command line a headless caller would type; ``call_tool`` runs it as a child
process and returns its JSON envelope, or an error envelope when ``gate.refusal`` says the agent may not see it (the
rule is in ``rushes.agent.gate``). The MCP server (``rushes mcp``) and every agent adapter use these two
functions, so an agent session and a headless run take the same code path and write the same files. The child's
stdout is captured (it holds only the envelope); its stderr is dropped, because logs can quote the transcript and an
agent program keeps its MCP server's stderr. Nothing a stage or ffmpeg prints can reach the agent.

The tools are narrower than the CLI, because an agent's arguments can come from text it read (a transcript, a tool
result) and so must be treated as untrusted:

- ``--set`` takes only the keys in ``AGENT_SET_KEYS`` (``rushes.setkeys.SAFE_SET_KEYS``), a reviewed allowlist of
  creative and quality keys. Never
  ``llm.*`` (an endpoint plus ``api_key_env`` would send a credential anywhere), ``hardware.*``, ``publish.*``,
  ``plugins.*``, safety gates (``scan.*``, ``qa.*``, ``lint.*``, ``stages.skip``) or any key whose value is a path,
  URL, glob, template name, raw ffmpeg argument or environment variable name.
- ``take`` and ``out`` are resolved (symlinks too) and must lie under the session root (``rushes mcp --root``);
  ``..`` escapes and absolute paths elsewhere are refused, and so is an ``out`` inside another project. A profile or hardware preset is a bare name only, and the
  child (``rushes.agent.child``) searches only the built-in and the user's config profile folders, with a guard that
  refuses network and credential keys from any profile layer that is not built in. No ``profile_path`` argument.
- ``set`` values must be finite (no nan or inf), and a key in the profile's ``locks`` is refused as
  ``blocked_by_lock`` by the child's profile load (``profiles.load`` under ``RUSHES_AGENT_GUARD``).
- Each child runs in its own process group with a timeout (``RUSHES_AGENT_TOOL_TIMEOUT`` seconds, default 7200);
  on timeout or cancel the group gets SIGTERM, then SIGKILL after a grace period (``procs``).
"""

from __future__ import annotations

import difflib
import json
import math
import os
import re
import subprocess
import sys
import tomllib
from copy import deepcopy
from dataclasses import dataclass
from functools import cache, cached_property
from pathlib import Path
from typing import Any, Callable

import jsonschema

from .. import skill_guides
from ..contract import RushesError, contract, envelope
from ..profiles import name_problem
from ..setkeys import SAFE_SET_KEYS
from . import gate, procs, studio_tools

DEFAULT_TOOL_TIMEOUT_S = 7200.0

# The only profile keys an agent may override with `set`: the one reviewed allowlist shared with edits.json and
# `rushes serve` (rushes.setkeys, checked against the schema by tests/test_setkeys.py).
AGENT_SET_KEYS: frozenset[str] = SAFE_SET_KEYS


# Transport flags, unsafe overrides and arguments for other CLI actions stay off the tool surface.
BACKGROUND = frozenset(
    {"rushes_run", "rushes_run_stage", "rushes_export", "rushes_editor_export", "rushes_storyboard_make"}
)  # take `background`
_OMIT = {
    "contract": {"markdown"},
    "export": {"zip", "events", "set", "hardware", "out"},
    "doctor": {"run", "target", "rush", "landmarker", "accel", "profile", "wake_remote"},
    # The profile tools are read-only (show, validate): the arguments of notes/learn/suggest --style/history/restore/
    # export/import (writes, files, confirmations) never reach an agent.
    "profile": {
        "action",
        "other",
        "keys",
        "extends",
        "dir",
        "description",
        "ask",
        "ask_again",
        "as",
        "answers",
        "rows",
        "markdown",
        "more",
        "text",
        "write",
        "yes",
        "accept",
        "reject",
        "takes",
        "min_takes",
        "min_share",
        "style",
        "look",
        "answer",
        "file",
        "output",
        "lock",
        "keep",
        "kind",
        "pace",
        "screen",
        "sort",
        "page",
        "changes",
        "good_for",
        "not_for",
        "stars",
        "aspect",
        "used_for",
        "good",
        "better",
        "reason",
        "note",
    },
    # retry_model is the person's button after a fallback; an agent repeats a step with rushes_run_stage and force
    "run": {"events", "no_signoff", "copilot", "retry_model"},
    "feedback": {"action", "file", "text", "at", "id", "propose"},  # propose asks a second model; the agent is one
}


@cache
def _commands() -> dict:
    from ..cli import build_parser  # noqa: PLC0415

    return contract(build_parser())["commands"]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    command: str
    action: str = ""

    @cached_property
    def schema(self) -> dict:
        from ..pipeline import STAGE_NAMES  # noqa: PLC0415

        schema = deepcopy(_commands()[self.command]["inputSchema"])
        props = schema["properties"]
        if self.name in BACKGROUND:
            props["background"] = studio_tools.BACKGROUND
        if self.name == "rushes_run":
            props["hands_on"] = studio_tools.HANDS_ON
        omit = {"json", "profile_path"} | _OMIT.get(self.command, set())
        if self.name in ("rushes_run_stage", "rushes_export"):
            omit.update(("from", "to", "only", "tier", "height"))
            if self.name == "rushes_run_stage":
                props["stage"] = props["only"]["items"]
                schema["required"].append("stage")
        for key in omit:
            props.pop(key, None)
        schema["required"] = [k for k in schema["required"] if k not in omit]

        # Agent-only restrictions and the historical shorthand for a missing profile name.
        for key in ("take", "out", "dest", "name", "profile", "hardware"):
            if key in props:
                props[key].update(minLength=1, pattern="^[^-]")
        if "name" in props:
            props["name"]["default"] = _commands()["run"]["inputSchema"]["properties"]["profile"]["default"]
        for key in ("profile", "name"):
            if key in props:
                props[key]["description"] = "Built-in or user-config profile name"
        if "set" in props:
            props["set"]["items"]["pattern"] = "^[^=-][^=]*=.*$"
        if "frames" in props:
            props["frames"]["minimum"] = 1
        for key in ("from", "to", "stage", "only"):
            if key in props:
                props[key].get("items", props[key])["enum"] = list(STAGE_NAMES)
        return schema

    def argv(self, args: dict) -> list[str]:
        argv = [self.command]
        if self.action:
            argv.append(self.action)
        if "take" in args:
            argv.append(args["take"])
        if self.command == "profile":
            argv.append(args.get("name", self.schema["properties"]["name"]["default"]))
        if self.name == "rushes_export":
            argv += ["--only", "render"]
        if self.name == "rushes_run_stage":
            argv += ["--only", args["stage"]]
        for key in self.schema["properties"]:
            if key not in args or key in ("take", "name", "stage", "background", "hands_on"):
                continue
            value = args[key]
            flag = "--" + key.replace("_", "-")
            if key == "set":
                argv.extend(f"--set={item}" for item in value)
            elif isinstance(value, bool):
                if value:
                    argv.append(flag)
            elif isinstance(value, list):
                argv += [flag, *value]
            else:
                argv += [flag, str(value)]
        if args.get("hands_on"):  # fixed words, so these two keys stay off the list of what `set` takes
            argv += ["--set=review.storyboard=ask", "--set=review.signoff=true"]
        return argv

    def stdin(self, args: dict) -> str | None:
        return None


_T: list[ToolSpec] = [
    ToolSpec("rushes_contract", "The CLI/JSON contract: commands, flags, error kinds, exit codes.", "contract"),
    ToolSpec(
        "rushes_stages",
        "The pipeline stages in order, with their layer and the profile keys each reads.",
        "stages",
    ),
    ToolSpec(
        "rushes_doctor",
        "What this machine can run: hardware, missing tools, and data.best_tools, the first-choice tool for each editing job "
        "with the command that installs it. Call it before the first run.",
        "doctor",
    ),
    ToolSpec(
        "rushes_run",
        "Run the pipeline on a take (cached: re-runs only what changed). `from`/`to` bound the stages, `only` runs just those.",
        "run",
    ),
    ToolSpec(
        "rushes_run_stage",
        "Run one stage of a take (`rushes run --only <stage>`); its inputs must already exist.",
        "run",
    ),
    ToolSpec(
        "rushes_status",
        "The stage table of a take's run: status, time, cache key per stage.",
        "status",
    ),
    ToolSpec(
        "rushes_profile_show",
        "A profile's resolved keys (after extends, hardware and --set).",
        "profile",
        "show",
    ),
    ToolSpec(
        "rushes_profile_validate",
        "Validate a profile (unknown keys with a did-you-mean, bad values).",
        "profile",
        "validate",
    ),
    ToolSpec(
        "rushes_qa_result",
        "The QA verdict of a take's run (out/qa.json): pass, failed and warned gates.",
        "qa",
    ),
    ToolSpec(
        "rushes_review",
        "Write out/review/ (contact sheet, a filmstrip and waveform at each cut, gate table) and return its index.",
        "review",
    ),
    ToolSpec(
        "rushes_review_pack",
        "Write the review pack (work/draft/review.json + review.md): every decision of the edit with a stable id.",
        "review-pack",
    ),
    ToolSpec(
        "rushes_feedback_apply",
        "Apply decisions from the take's feedback.json to edits.json. Check data.conflicts even on success.",
        "feedback",
        "apply",
    ),
    ToolSpec(
        "rushes_editor_export",
        "Continue in another editor. Use check first to see limits and missing files. Then save the zip in the project. Use background for progress.",
        "export",
    ),
    ToolSpec(
        "rushes_export",
        "Render the local master from existing stage outputs (rushes run --only render).",
        "run",
    ),
]
TOOLS: dict[str, ToolSpec | studio_tools.StudioTool] = {t.name: t for t in _T} | studio_tools.STUDIO


# The guide is served in-process by MCP and has no child command.
GUIDE_TASKS = {
    "edit": ("rushes", "talking-head", *dict.fromkeys(name for group in skill_guides.JOBS.values() for name in group)),
    "feedback": ("rushes", "review-and-apply-notes"),
    "storyboard": ("rushes", *skill_guides.JOBS["storyboard"]),
    "export": ("rushes",),
    "recipes": skill_guides.RECIPES,  # no tool asks for it: read the one for the kind of video
}
GUIDE_TOOL = {
    "name": "rushes_guide",
    "description": "Read bundled skills for storyboard (change), edit (run or stage), feedback (apply) or export before changing an edit. Read one skill per call. Repeat with the returned next skill until next is null. recipes is optional: the one skill for a vlog or a talking head.",
    "inputSchema": {
        "type": "object",
        "properties": {"task": {"type": "string", "enum": list(GUIDE_TASKS)}, "skill": {"type": "string"}},
        "required": ["task"],
        "additionalProperties": False,
    },
}


def required_guide(tool: str, args: dict) -> str | None:
    if tool == "rushes_feedback_apply":
        return None if args.get("dry_run") is True else "feedback"
    if tool == "rushes_storyboard_edit":
        return "storyboard"
    if tool == "rushes_say" and args.get("action", "say") == "say" or tool == "rushes_feedback" and args.get("action") != "show":
        return "feedback"
    if tool == "rushes_export":
        return "export"
    if tool in ("rushes_run", "rushes_run_stage"):
        return "edit"
    return None


def tool_table() -> list[dict[str, Any]]:
    """The tools as MCP lists them: name, description, inputSchema (sorted by name)."""
    entries = [{"name": n, "description": t.description, "inputSchema": t.schema} for n, t in TOOLS.items()]
    return sorted([*entries, GUIDE_TOOL, *studio_tools.SERVER_TOOLS.values()], key=lambda t: t["name"])


def _refuse(msg: str, fix: str) -> RushesError:
    return RushesError("usage", msg, fix=fix)


SHORT = 100
ARG_MOST = 30_000 if os.name == "nt" else 120_000  # bytes of one argument of a command line


def short(value: object) -> str:
    """What a call sent, as an answer repeats it: a name or a path, never a whole text."""
    text = str(value)
    return text if len(text) <= SHORT else f"{text[:SHORT]}... ({len(text)} characters)"


def _inside(value: str, root: Path, what: str) -> str:
    try:
        if len(value) > 4096:
            raise ValueError
        p = Path(value)
        p = (p if p.is_absolute() else root / p).resolve()
    except (ValueError, OSError):
        raise _refuse(f"{what} {short(value)!r} is not a path", fix="use the name of a file or folder") from None
    if not p.is_relative_to(root):
        raise _refuse(
            f"{what} {short(value)!r} is outside the session folder {root}",
            fix="use a path inside the folder the agent session runs in",
        )
    return str(p)


def _no_project_in(value: str, root: Path, what: str) -> str:
    """``out`` and ``take``: a folder of its own. Inside another project lie its versions, its draft and its trash."""
    p = Path(_inside(value, root, what))
    around = [f for f in p.parents if f != root and f.is_relative_to(root)]
    kept = any(f.parent.name == "_rushes" or (f / "state.json").is_file() for f in around)
    if kept or what == "take" and "_rushes" in p.relative_to(root).parts:
        raise _refuse(
            f"{what} {short(value)!r} is inside another project",
            fix="leave out `out`, or name a folder that belongs to no project"
            if what == "out"
            else "name the folder of the recordings",
        )
    return str(p)


def _bare_name(value: str, what: str) -> str:
    if why := name_problem(value):
        raise _refuse(
            f"{what} {short(value)!r} must be a bare profile name: {why}",
            fix="agent tools take built-in or user-config profiles by name; a profile file is the user's to pass on the CLI",
        )
    return value


def _finite(v: object) -> bool:
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, list):
        return all(_finite(x) for x in v)
    if isinstance(v, dict):
        return all(_finite(x) for x in v.values())
    return True


def _other_key(key: str) -> str:
    near = difflib.get_close_matches(short(key), sorted(AGENT_SET_KEYS), n=3, cutoff=0.6)
    own = sorted(k for k in AGENT_SET_KEYS if k.partition(".")[0] == key.partition(".")[0])[:12]
    said = f"did you mean {' or '.join(near)}? " if near else f"of this section you may set {', '.join(own)}. " if own else ""
    return f"{said}Agents may set only creative and quality keys; every other one belongs in a style the person writes"


def _check_set(items: list[str]) -> None:
    for item in items:
        key = item.split("=", 1)[0].strip()
        if key not in AGENT_SET_KEYS:
            raise _refuse(
                f"set {short(key)!r} is not allowed for agent tools",
                fix=_other_key(key),
            )
        try:  # parsed the way the profile loader parses it
            value = tomllib.loads(f"v = {item.split('=', 1)[1]}")["v"]
        except tomllib.TOMLDecodeError:
            continue  # a plain string
        except (ValueError, RecursionError):  # thousands of digits or brackets
            raise _refuse(f"set {key!r}: this value cannot be read", fix=f"set {key} to a shorter value") from None
        if not _finite(value):
            raise _refuse(f"set {key!r}: values must be finite numbers (no nan or inf)", fix=f"set {key} to a real number")


def confine(args: dict, root: Path) -> dict:
    """Resolve and check every path-like argument against ``root``; refuse ``set`` keys outside the allowlist."""
    a = dict(args)
    if "dest" in a:
        a["dest"] = _inside(a["dest"], root, "dest")
    for k in ("take", "out"):
        if k in a:
            a[k] = _no_project_in(a[k], root, k)
    for k in ("profile", "name", "hardware"):
        if k in a:
            a[k] = _bare_name(a[k], k)
    _check_set(a.get("set", []))
    return a


def refused_args(tool: str, args: dict, root: Path) -> list[str]:
    """The names, paths and styles of a call that the server does not take, each looked at by itself. Nothing is opened."""
    inside = lambda v: _inside(v, root, "path")  # noqa: E731
    bare = lambda v: _bare_name(v, "name")  # noqa: E731

    def shared(value: str) -> None:
        studio_tools.check_shared(value.partition("@")[0])

    checks: dict[str, Callable[[str], object]] = {
        "take": lambda v: _no_project_in(v, root, "take"),
        "out": lambda v: _no_project_in(v, root, "out"),
        "dest": inside,
        "profile": bare,
    }
    checks |= {"hardware": bare, "extends": bare, "style": shared}
    if tool == "rushes_styles" and args.get("action") == "look":
        checks["name"] = shared
    elif (
        tool == "rushes_styles"
        and args.get("action") in ("explain", "history")
        or tool.startswith(("rushes_style_", "rushes_profile_"))
    ):
        checks["name"] = bare  # elsewhere it is words of the agent: a title, what to search for
    if tool == "rushes_project":
        checks["file"] = inside
    out = []
    for k, v in args.items():
        try:
            for one in v if k == "file" and isinstance(v, list) else [v]:
                if k in checks:
                    checks[k](one if isinstance(one, str) else "\0")
        except RushesError:
            out.append(k)
    return out


def takes(tool: str, schema: dict) -> str:
    """What a call of the tool may have, in a sentence."""
    need = schema.get("required", [])
    rest = [k for k in schema["properties"] if k not in need]
    parts = [f"{tool} needs {' and '.join(need)}" if need else f"{tool} needs nothing"]
    return "; ".join([*parts, *([f"it can also have {', '.join(rest)}"] if rest else [])])


def checked_args(tool: str, args: dict | None, root: Path | None = None) -> dict:
    """The call's arguments, checked against the tool's schema and confined to ``root`` (default: the current folder),
    paths resolved; ``usage`` on a bad call."""
    spec = TOOLS.get(tool)
    if spec is None:
        names = sorted({*TOOLS, *studio_tools.SERVER_TOOLS, str(GUIDE_TOOL["name"])})
        tool = short(tool)
        near = difflib.get_close_matches(tool if tool.startswith("rushes_") else f"rushes_{tool}", names, n=3, cutoff=0.5)
        raise RushesError(
            "usage",
            f"there is no tool {tool!r}",
            fix=f"did you mean {' or '.join(near)}?" if near else f"use one of {', '.join(names)}",
        )
    a = dict(args or {})
    try:
        jsonschema.validate(a, spec.schema)
    except jsonschema.ValidationError as e:
        where = "/".join(str(p) for p in e.absolute_path) or "arguments"
        raise RushesError("usage", f"{tool}: {where}: {e.message[:400]}", fix=takes(tool, spec.schema)) from None
    root = (root or Path.cwd()).resolve()
    if tool in studio_tools.STUDIO:
        if not _finite(a):
            raise _refuse(f"{tool}: values must be finite numbers", fix="send real numbers")
        folder = lambda v, what: (_no_project_in if what == "take" else _inside)(v, root, what)  # noqa: E731
        return studio_tools.confine(tool, a, folder, _bare_name)
    return confine(a, root)


def argv_for(tool: str, args: dict | None, root: Path | None = None) -> list[str]:
    """The `rushes` command line (without the program name) a tool call stands for; ``usage`` on a bad call."""
    a = checked_args(tool, args, root)
    return [*TOOLS[tool].argv(a), "--json"]


def tool_timeout() -> float:
    v = os.environ.get("RUSHES_AGENT_TOOL_TIMEOUT", "")
    try:
        return float(v) if v else DEFAULT_TOOL_TIMEOUT_S
    except ValueError:
        return DEFAULT_TOOL_TIMEOUT_S


def call_tool(
    tool: str,
    args: dict | None,
    *,
    root: Path | None = None,
    timeout: float | None = None,
    on_start: Callable[[subprocess.Popen], None] | None = None,
    extra: tuple[str, ...] = (),
) -> dict:
    """Run one tool call as `rushes <argv>` (through ``rushes.agent.child``: the same ``cli.main`` with the agent
    session's profile search and guard) in ``root`` and return its envelope (an error envelope on a bad
    call, a timeout, a child that printed no envelope, or a result the agent may not see: ``rushes.agent.gate``).
    Nothing starts unless the call passes ``checked_args``. ``extra``: options of the server's own (``jobs``)."""
    root = (root or Path.cwd()).resolve()
    try:
        a = checked_args(tool, args, root)
        argv = [*TOOLS[tool].argv(a), *extra, "--json"]
        _check_line(argv)
    except RushesError as e:  # nothing ran: the message is about the agent's own arguments
        return envelope(short(tool), False, {}, e)
    env = gate.hide_words(sendable(_run_child(argv, root, timeout, on_start, TOOLS[tool].stdin(a))))
    if tool in gate.NO_TAKE or (env.get("error") or {}).get("kind") == "profile_invalid":
        env = gate.hide_in_style(env, a)
    if tool in gate.NAMES:
        env = _without_hidden_names(env, root)
    if isinstance(env.get("data"), dict):
        env["data"].pop("utilization", None)  # how busy the processor was: long, and of no use to an agent
    err = env.get("error") or {}
    if tool in ("rushes_run_stage", "rushes_export") and err.get("kind") == "internal" and "No such file" in err["message"]:
        said = f"{err.get('stage') or 'this step'} needs the results of steps that have not run"
        env["error"] = {**err, "kind": "usage", "message": said, "fix": "run the video with rushes_run: it makes them in order"}
    why = gate.refusal(tool, a, env)
    return env if why is None else gate.withheld(env, why)


def _without_hidden_names(env: dict, root: Path) -> dict:
    try:
        return gate.hide_names(env, root)
    except Exception as e:  # noqa: BLE001 - fail closed; the message could quote a style
        return gate.withheld(env, f"the privacy check could not run ({type(e).__name__})")


_HALF = re.compile("[\ud800-\udfff]")
NO_TEXT = "\ufffd"


def sendable(value: Any) -> Any:
    """``value`` without what is no text: half a character an agent sent, or a file name that is no UTF-8. One of them
    would end the connection."""
    if isinstance(value, dict):
        return {sendable(k): sendable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sendable(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return _HALF.sub(NO_TEXT, value) if isinstance(value, str) and not value.isascii() else value


def _check_line(argv: list[str]) -> None:
    """What no command line can hold is a wrong call, not a fault of the server."""
    for item in argv:
        try:
            size = len(os.fsencode(item))  # a folder above the session may have a name that is no text
        except UnicodeEncodeError:
            size = -1
        if size < 0 or "\0" in item:
            raise _refuse("an argument has a character that is no text", fix="write it with letters, digits and signs")
        if size > ARG_MOST:
            raise _refuse(f"an argument is {size} bytes long, {ARG_MOST} is the most", fix="send less in one call")


def _run_child(
    argv: list[str],
    root: Path,
    timeout: float | None,
    on_start: Callable[[subprocess.Popen], None] | None,
    stdin: str | None = None,
) -> dict:
    limit = timeout if timeout is not None else tool_timeout()
    child = [sys.executable, "-m", "rushes.agent.child", "--parent", str(os.getpid()), *argv]
    p = procs.popen(
        child,
        cwd=root,
        stdout=subprocess.PIPE,
        stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        if on_start:
            on_start(p)
        try:
            out, _ = p.communicate(stdin, timeout=limit)
            procs.reap_group(p)  # the leader exited: nothing it left running in its group outlives the call
        except subprocess.TimeoutExpired:
            procs.stop_group(p)
            p.communicate()
            err = RushesError(
                "stage_failed",
                f"`rushes {' '.join(argv)}` did not finish within {limit:g} s and was stopped",
                fix="start it with background, which has no such limit, or run fewer stages per call (from, to, only)",
            )
            return envelope(argv[0], False, {}, err)
    except BaseException:
        procs.stop_group(p)
        raise
    finally:
        procs.forget(p)
    try:
        env = json.loads(out)
        if isinstance(env, dict) and "rushes_json" in env:
            return env
    except json.JSONDecodeError:
        pass
    err = RushesError(
        "internal",
        f"`rushes {' '.join(argv)}` exited {p.returncode} without a JSON envelope",
        fix="try it once more; if it stays, tell the person",
    )
    return envelope(argv[0], False, {}, err)


def draft_tool(name: str, ctx, profile, *, decisions: list[dict] | None = None) -> dict:
    """Two MCP commands in process for a draft already held by Rushes.

    Supply the take and profile ourselves. Only a scoped batch can be applied, so pending
    feedback never has to be swapped out on disk. The caller releases the draft lock before apply.
    """
    from .. import feedback, review_pack  # noqa: PLC0415
    from ..overlays import live  # noqa: PLC0415

    args = checked_args(name, {"take": ".", "out": str(ctx.outdir), "profile": profile.name}, ctx.take)
    if name == "rushes_review_pack":
        return review_pack.build(
            Path(args["out"]),
            take=Path(args["take"]),
            draft=True,
            max_chars=int(ctx.p("captions.max_chars", 32)),
            lines=int(ctx.p("captions.lines", 1)),
            live=lambda owner: live(ctx, owner),
        )
    if name == "rushes_feedback_apply" and decisions:
        return feedback.apply_to_run(ctx, profile, decisions=decisions)
    raise _refuse("unexpected draft tool", "use the review pack or scoped feedback")
