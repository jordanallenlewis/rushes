"""The words of Rushes for somebody who has only its tools: a message that names a terminal command names the tool instead.

A fix is written for a person at a terminal ("rushes version list <take>"). An agent program connected with ``rushes
mcp`` has no terminal, so for it the same command is a tool call (``rushes_versions {"action": "list", ...}``), an option
is an argument, and a command without a tool is something to ask the person for. The commands are read from the parser and
the tools from their table, so a new command is never passed on as if the agent could run it.

Invariants:
- No fix in the code reaches an agent with a command it cannot run. Test: tests/test_agent_next.py::test_every_fix_of_the_code_is_said_in_tools
- Planning a picture never becomes a request to make it. Test: tests/test_agent_next.py::test_storyboard_picture_commands_keep_their_action
"""

from __future__ import annotations

import json
import math
import re
import shlex
from functools import cache
from typing import Any

# (command, its action) -> the tool and what is fixed about the call. ``None`` as action: whatever follows.
TOOL_OF: dict[tuple[str, str | None], tuple[str, dict[str, Any]]] = {
    ("contract", None): ("rushes_contract", {}),
    ("stages", None): ("rushes_stages", {}),
    ("doctor", None): ("rushes_doctor", {}),
    ("run", None): ("rushes_run", {}),
    ("export", None): ("rushes_export_timeline", {}),
    ("status", None): ("rushes_status", {}),
    ("qa", None): ("rushes_qa_result", {}),
    ("review", None): ("rushes_review", {}),
    ("review-pack", None): ("rushes_review_pack", {}),
    ("look", None): ("rushes_look", {}),
    ("style-match", None): ("rushes_style_match", {}),
    ("draft", None): ("rushes_run", {"tier": "draft"}),
    ("mcp --list", None): ("", {}),
    ("project", "overview"): ("rushes_projects", {}),
    ("project", "list"): ("rushes_projects", {}),
    **{("project", a): ("rushes_project", {"action": a}) for a in ("show", "new", "example", "add", "rename", "delete")},
    **{("project", a): ("rushes_project", {"action": a}) for a in ("trash", "restore", "hide", "unhide")},
    ("storyboard", "view"): ("rushes_storyboard", {}),
    ("storyboard", "show"): ("rushes_storyboard", {}),
    ("storyboard", "make"): ("rushes_storyboard_make", {}),
    ("storyboard", "edit"): ("rushes_storyboard_edit", {}),
    ("storyboard", "page"): ("rushes_storyboard_page", {}),
    ("storyboard", "picture"): ("rushes_storyboard_picture", {"action": "make"}),
    ("storyboard", "pictures"): ("rushes_storyboard_picture", {"action": "list"}),
    ("storyboard", "approve"): ("rushes_storyboard_approve", {}),
    ("storyboard", "withdraw"): ("rushes_storyboard_approve", {"action": "withdraw"}),
    **{("footage", a): ("rushes_footage", {"action": a}) for a in ("words", "find", "preview", "save", "use", "list")},
    **{("signoff", a): ("rushes_signoff", {"action": a}) for a in ("status", "cut", "look", "package")},
    **{("edits", a): ("rushes_edits", {"action": a}) for a in ("list", "undo", "redo", "back", "name", "compare", "forget")},
    **{("version", a): ("rushes_versions", {"action": a}) for a in ("list", "compare", "revert")},
    ("thread", "say"): ("rushes_say", {}),
    ("thread", "show"): ("rushes_say", {"action": "show"}),
    ("feedback", "save"): ("rushes_feedback", {}),
    ("feedback", "show"): ("rushes_feedback", {"action": "show"}),
    ("feedback", "parse"): ("rushes_say", {}),
    ("feedback", "apply"): ("rushes_feedback_apply", {}),
    **{("profile", a): ("rushes_styles", {"action": a}) for a in ("list", "explain", "history", "search", "look")},
    ("profile", "show"): ("rushes_profile_show", {}),
    ("profile", "validate"): ("rushes_profile_validate", {}),
    ("profile", "new"): ("rushes_style_new", {}),
    ("profile", "notes"): ("rushes_style_change", {}),
    ("profile", "restore"): ("rushes_style_change", {}),
    ("profile", "get"): ("rushes_style_get", {}),
    ("profile", "suggest"): ("rushes_style_from_video", {}),
    ("worker", "list"): ("rushes_devices", {}),
}
_FAULT = "this is a fault in Rushes or in a file of the project: tell the person what error.message says"
# What a page says to somebody who looks at it.
_PAGE = (
    (re.compile(r"Reload the page and look at it again\."), "Read it again with rushes_storyboard."),
    (re.compile(r"Reload the page to see the newest storyboard\."), "Read it again with rushes_storyboard."),
    (re.compile(r"Reload the (?:page|conversation)[^.]*\."), "Read it again: it changed, or the id is not one of these."),
    (re.compile(r"re-run without --json to see the traceback, or report a bug"), _FAULT),
    (re.compile(r"read the traceback in state\.json, then report a bug"), _FAULT),
    (re.compile(r" or --clear\b[^,;.]*"), ""),
    (re.compile(r"see docs/profile-reference\.md"), "see rushes_styles explain"),
    (re.compile(r"docs/profile-reference\.md"), "rushes_styles explain"),
    (
        re.compile(r"send the rows of the proposal: \[.*?\]"),
        'give `settings` as {"cut.max_pause": 0.5}; rushes_styles explain lists them',
    ),
    (re.compile(r" ?\(docs/[^)]+\)|,? (?:see|as in) docs/\S+"), ""),
    (re.compile(r"Open the latest review\."), "Read rushes_review_pack again."),
    (re.compile(r" \(GET review-pack, or (rushes review-pack[^)]*)\)"), r": \1"),
    (re.compile(r",? or pass --no-signoff"), ""),  # nothing an agent does goes round a sign-off
    (re.compile(r",? or drop --[a-z-]+"), ""),
)
MOST = 6000  # characters of one message: what somebody sent comes back in it, and the patterns below take time
_ARG = r"(?:<[^>]*>|\[[^\]]*\]|\"[^\"]*\"|'[^']*'|\{[^}]*\}|/[^\s,;)`]+|\d+(?![\w.])|\.\.\.|my-[\w<>-]+)"
_FETCH = r"rushes (?:tools install|models fetch) (?!or\b)[\w-]+(?: --[a-z-]+)*|pip install (?:'[^']+'|\"[^\"]+\"|[\w\[\]-]+)"  # what a computer lacks
_OPTION = rf"--?[a-zA-Z][\w-]*(?:[= ](?:{_ARG}|[\w@][\w./=@-]*))?"


@cache
def _command() -> re.Pattern[str]:
    """A command line in a sentence: in backticks, or the command, its action and what looks like its arguments."""
    from ..cli import build_parser  # noqa: PLC0415

    subs: Any = next(a.choices for a in build_parser()._actions if hasattr(a, "_name_parser_map"))  # noqa: SLF001
    one = []
    for name in sorted(subs, key=len, reverse=True):
        acts = next((a.choices for a in subs[name]._actions if not a.option_strings and a.choices), None) or ()  # noqa: SLF001
        words = "|".join(re.escape(str(a)) for a in sorted(acts, key=lambda a: -len(str(a))))
        one.append(rf"{re.escape(str(name))}(?![\w-])" + (rf"(?: (?:{words})(?:\|[a-z|]+)?(?![\w-]))?" if words else ""))
    line = rf"(?:{_FETCH}|rushes (?:{'|'.join(one)})(?: (?:{_OPTION}|{_ARG}))*)"
    return re.compile(rf"`(rushes [^`]+|pip install [^`]+)`|(?<![\w`/.\[-])({line})")


_NAMES = {"write": "save", "do": "changes"}  # an option whose argument has another name


def _known(tool: str) -> dict:
    from .tools import TOOLS  # noqa: PLC0415

    return TOOLS[tool].schema["properties"]


def _value(text: str, prop: dict) -> Any:
    if text.startswith(("<", "[")) or text == "...":
        return None  # a placeholder says nothing
    if (want := prop.get("pattern")) and not re.search(want, text):
        return None
    if prop.get("type") in ("integer", "number"):
        try:
            number = int(text) if prop["type"] == "integer" else float(text)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    if prop.get("type") == "array":
        got = _value(text, prop.get("items", {}))
        return None if got is None else [got]
    return text


def _call(words: list[str], own: dict) -> tuple[str, dict] | None:
    """The tool call a command line stands for; None: an agent has none."""
    if not words:
        return None
    if words[:2] == ["mcp", "--list"]:
        return "", {}
    action = words[1].partition("|")[0] if len(words) > 1 else None
    found = TOOL_OF.get((words[0], action)) if action else None
    rest = words[2:]
    if found is None:
        found, rest = TOOL_OF.get((words[0], None)), words[1:]
    if found is None:
        return None
    tool, args = found[0], dict(found[1])
    props = _known(tool)
    free: list[str] = []
    k = 0
    while k < len(rest):
        w = rest[k]
        k += 1
        if not w.startswith("-") or re.fullmatch(r"-\d.*", w):
            free.append(w)
            continue
        name, eq, value = w.lstrip("-").partition("=")
        name = ({"p": "profile"} | _NAMES).get(name, name).replace("-", "_")
        if tool == "rushes_storyboard_picture":
            if action == "picture" and name in ("plan", "suggest"):
                args["action"] = name
                continue
            if action == "pictures" and name in ("stop", "delete", "restore"):
                args["action"] = name
                if name == "stop":
                    continue
                name = "file"
        prop = props.get(name)
        if prop is None:
            if not eq and k < len(rest) and not rest[k].startswith("-"):
                k += 1  # the value of an option the tool does not have
            continue
        if prop.get("type") == "boolean":
            args[name] = True
            continue
        if not eq:
            value, k = (rest[k], k + 1) if k < len(rest) else ("", k)
        got = _value(value, prop)
        if (
            got is None
            and prop.get("type") == "string"
            and "enum" not in prop
            and name not in ("take", "profile", "out", "extends")
        ):
            got = f"<{name}>"  # what goes here is for the agent to say
        if got is not None:
            args[name] = [*args.get(name, []), *got] if isinstance(got, list) else got
    if tool == "rushes_run" and len(args.get("only") or []) == 1:
        tool, args = "rushes_run_stage", {k: v for k, v in args.items() if k != "only"} | {"stage": args["only"][0]}
        props = _known(tool)
    if "take" in props:
        args["take"] = own.get("take") or "<take>"
        if own.get("profile") and "profile" in props:
            args["profile"] = own["profile"]
        free = free[1:]
    numbers = [int(w) for w in free if re.fullmatch(r"[0-9]{1,9}", w)]
    if tool == "rushes_versions" and numbers:
        args["versions"] = numbers
    if tool == "rushes_run" and args.get("tier") != "draft":
        args |= {k: own[k] for k in ("hands_on", "hardware") if k in own}
    if "name" in props and tool != "rushes_project" and free and not free[0].startswith(("<", "[")):
        args.setdefault("name", free[0].partition("@")[0])
    if tool == "rushes_style_from_video":
        given = dict(zip(rest, rest[1:])).get("--as")
        return tool, {"video": free[0] if free else "<video>", **({"name": given} if given else {})}
    if tool == "rushes_style_new":
        args.setdefault("name", "my-style")
        if "name" in own and "extends" not in args:
            args["extends"] = own["name"]
    if "name" in own and "name" in props and not own.get("take"):
        args.setdefault("name", own["name"])
    first = {k: args[k] for k in ("take", "action") if k in args}
    return tool, first | args


def call_text(tool: str, args: dict) -> str:
    return f"{tool} {json.dumps(args, ensure_ascii=False)}" if args else tool


FOR_THEM = "that is for the person: ask them"
_THEIRS = re.compile(r"\b(?:by hand|yourself|terminal)\b|\bRUSHES_[A-Z]")  # what takes a keyboard on this computer
ONLY_THE_PERSON = "only the person can run this: ask them"


def _said(command: str, own: dict) -> str:
    if not command.startswith("rushes "):
        return f"`{command}` ({ONLY_THE_PERSON})"
    try:
        words = shlex.split(command)[1:]
    except ValueError:
        words = command.split()[1:]
    got = _call(words, own)
    if got is None:
        return f"`{command}` ({ONLY_THE_PERSON})"
    return call_text(*got) if got[0] else "the tool list of this server"


def plain(text: str, own: dict | None = None, take: str = "") -> str:
    """``text`` with every command as a tool call, every option as an argument and nothing about a page. ``own``: the
    arguments of the call it answers, so the calls it names are about the same project. ``take``: the path of that project."""
    own = own or {}
    text = text.partition("\nTraceback (most recent call last)")[0]
    if len(text) > MOST:
        text = f"{text[: MOST // 2]} ... {text[-MOST // 2 :]}"
    if take and len(take) < MOST:  # its path may hold spaces, which would end the word it is
        text = re.sub(rf"(rushes [a-z-]+(?: [a-z-]+)?) {re.escape(take)}(?![\w/])", r"\1 <take>", text)
        text = re.sub(rf"--out {re.escape(take)}[^\s`,;)]*", "--out <out>", text)
    for was, to in _PAGE:
        text = was.sub(to, text)
    asked = "ask the person" in text.lower()
    out, at = [], 0
    for m in _command().finditer(text):
        out += [_options(text[at : m.start()]), _said((m.group(1) or m.group(2)).strip(), own)]
        at = m.end()
    out.append(_options(text[at:]))
    said = "".join(out)
    if _THEIRS.search(text) and not asked:
        said += f" ({FOR_THEM})"
    return said.replace(f" ({ONLY_THE_PERSON})", "") if asked else said


def _options(text: str) -> str:
    """Options named by themselves ("add --force") as arguments."""
    if "uv sync" in text:
        return text
    text = re.sub(r"(?<![\w-])-p(?= )", "`profile`", text)
    return re.sub(r"(?<![\w-])--([a-z][a-z-]*)", lambda m: f"`{_NAMES.get(m.group(1), m.group(1).replace('-', '_'))}`", text)


def _no_trace(value: Any) -> Any:
    """Without where in the code of Rushes something went wrong: that is in state.json, for the person."""
    if isinstance(value, dict):
        return {k: _no_trace(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_no_trace(v) for v in value]
    return value.partition("\nTraceback (most recent call last)")[0] if isinstance(value, str) else value


def outgoing(env: dict, own: dict, take: str = "") -> dict:
    """The envelope an agent gets, with its messages in tools. Only what Rushes itself says is touched: the error, the
    warnings, and the command that comes next."""
    env = {**env, "data": _no_trace(env.get("data"))}
    if isinstance(err := env.get("error"), dict):
        env["error"] = {**err, **{k: plain(err[k], own, take) for k in ("message", "fix") if err.get(k)}}
    if env.get("warnings"):
        env["warnings"] = [plain(w, own, take) if isinstance(w, str) else w for w in env["warnings"]]
    data = env.get("data")
    if isinstance(data, dict):
        new: dict[str, Any] = {
            k: plain(data[k], own, take) for k in ("next", "error") if isinstance(data.get(k), str) and "rushes " in data[k]
        }
        stop = data.get("stopped")
        if isinstance(stop, dict):
            new["stopped"] = {**stop, **{k: plain(stop[k], own, take) for k in ("why", "fix") if stop.get(k)}}
        if new:
            env["data"] = {**data, **new}
    return env
