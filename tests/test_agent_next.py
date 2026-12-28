"""Every answer of `rushes mcp` says what to do now, in calls the agent can make (rushes.agent.next_step, tool_words)."""

from __future__ import annotations

import ast
import json
import os
import re
import time
from pathlib import Path

import jsonschema
import pytest

from rushes.agent import gate, next_step, tool_words, tools
from rushes.contract import RushesError, envelope

SRC = Path(__file__).resolve().parents[1] / "src" / "rushes"
SCHEMAS = {t["name"]: t["inputSchema"] for t in tools.tool_table()}


@pytest.fixture
def ways(tmp_path):
    """``ways(jobs, unread)``: the steps of a connection on a folder with one project, ``harbour``."""
    (tmp_path / "harbour").mkdir()
    (tmp_path / "harbour" / "a.mp4").write_bytes(b"x")

    def make(jobs=(), unread=None):  # noqa: ANN001
        return next_step.Guide(tmp_path, next_step.Memory(), lambda task: unread, lambda: list(jobs))

    return make


def _can_be_called(steps: list[dict]) -> None:
    assert steps
    for s in steps:
        if "ask_person" in s:
            assert s["ask_person"].strip()
            continue
        schema, fill = SCHEMAS[s["tool"]], s.get("fill", [])
        assert s["why"].strip() and set(fill) <= set(schema["properties"]) and not set(fill) & set(s["args"])
        need = [k for k in schema.get("required", []) if k not in fill]
        jsonschema.validate(s["args"], {**schema, "required": need})


def _no_command(text: str) -> None:
    """No terminal command that is not marked as the person's, and no option of one."""
    for m in re.finditer(r"`?rushes (?:[a-z][a-z-]*)[^`]*`?", text):
        after = text[m.end() :]
        names = {c for c, _ in tool_words.TOOL_OF}
        if m.group().strip("`").split()[1] in names | set(tools._commands()):
            assert after.startswith(f" ({tool_words.ONLY_THE_PERSON}") or "ask the person" in text.lower(), text


# ------------------------------------------------------------------------------------------------- the words of a fix
def _fixes() -> dict[str, str]:
    """Every ``fix`` and message in the code -> where it is; what is put in at run time is a placeholder."""

    def text(n: ast.AST) -> str:
        if isinstance(n, ast.Constant):
            return n.value if isinstance(n.value, str) else ""
        if isinstance(n, ast.JoinedStr):
            return "".join(v.value if isinstance(v, ast.Constant) else "<x>" for v in n.values)
        if isinstance(n, ast.BinOp):
            return text(n.left) + text(n.right)
        return " ".join((text(n.body), text(n.orelse))) if isinstance(n, ast.IfExp) else ""

    out = {}
    for f in SRC.rglob("*.py"):
        if "vendor" in f.parts:
            continue
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call):
                rows = [k.value for k in n.keywords if k.arg in ("fix", "message")]
                if isinstance(n.func, ast.Name) and n.func.id.endswith("Error"):
                    rows += n.args[1:]
                out |= {t: f"{f.name}:{n.lineno}" for r in rows if (t := text(r))}
    return out


def test_every_fix_of_the_code_is_said_in_tools():
    found = _fixes()
    assert len(found) > 500
    for said, where in found.items():
        new = tool_words.plain(said, {"take": "harbour"})
        _no_command(new)
        for word in ("by hand", "yourself", "in a terminal"):
            assert word not in new or "the person" in new, (where, new)
        assert "eload the page" not in new and "--no-signoff" not in new, where


@pytest.mark.parametrize(
    ("said", "want"),
    [
        ("rushes version list <take> (kept: 1, 2)", 'rushes_versions {"take": "harbour", "action": "list"} (kept: 1, 2)'),
        ("rushes run /x/harbour --profile vlog --to look, then sign", 'rushes_run {"take": "harbour", "profile": "vlog", "to": "look"}, then sign'),
        ("rushes run <take> --only qa", 'rushes_run_stage {"take": "harbour", "stage": "qa"}'),
        ("--seen, from `rushes storyboard view`", '`seen`, from rushes_storyboard {"take": "harbour"}'),
        ("rushes version compare <take> 2 3", 'rushes_versions {"take": "harbour", "action": "compare", "versions": [2, 3]}'),
        (
            "read it again: rushes profile suggest <video> --look --as my-look",
            'read it again: rushes_style_from_video {"video": "<video>", "name": "my-look"}',
        ),
        ("rushes models fetch yunet", "`rushes models fetch yunet` (only the person can run this: ask them)"),
        ('pip install "rushes[ocr]"', '`pip install "rushes[ocr]"` (only the person can run this: ask them)'),
        ("ask the person to start `rushes mcp --sign-off all`", "ask the person to start `rushes mcp --sign-off all`"),
        ("review, then `rushes signoff cut /x`, or pass --no-signoff", 'review, then rushes_signoff {"take": "harbour", "action": "cut"}'),
        ("Reload the page.", "Read it again: it changed, or the id is not one of these."),
        ("nothing to change in rushes itself", "nothing to change in rushes itself"),
    ],
)  # fmt: skip
def test_a_command_is_said_as_a_tool(said, want):
    assert tool_words.plain(said, {"take": "harbour"}) == want


@pytest.mark.parametrize(
    ("command", "action", "more"),
    [
        ("picture <take> --part 2", "make", {"part": "2"}),
        ("picture <take> --part 2 --plan", "plan", {"part": "2"}),
        ("picture <take> --suggest --part 2", "suggest", {"part": "2"}),
        ("pictures", "list", {}),
        ("pictures <take> --stop --job abcdefabcdef", "stop", {"job": "abcdefabcdef"}),
        ("pictures <take> --delete=made-001.png", "delete", {"file": "made-001.png"}),
        ("pictures <take> --restore made-002.mp4", "restore", {"file": "made-002.mp4"}),
    ],
)
def test_storyboard_picture_commands_keep_their_action(command, action, more):
    said = tool_words.plain(f"`rushes storyboard {command}`", {"take": "harbour"})
    tool, raw = said.split(" ", 1)
    assert tool == "rushes_storyboard_picture"
    assert json.loads(raw) == {"take": "harbour", "action": action, **more}


def test_after_a_look_was_read_the_unsure_rows_go_to_the_person(ways):
    rows = [{"id": "letters", "ask": True}, {"id": "ink", "ask": False}]
    args = {"video": "a.mp4"}
    read = ways().after("rushes_style_from_video", args, envelope("profile suggest", True, {"rows": rows}))
    assert "letters" in read[0]["ask_person"] and "ink" not in read[0]["ask_person"]
    assert read[1]["args"] == args and read[1]["fill"] == ["name", "answers"]
    done = {"rows": rows, "saved": {"name": "mine", "open": ["letters"]}}
    saved = ways().after("rushes_style_from_video", {**args, "name": "mine"}, envelope("profile suggest", True, done))
    assert "letters" in saved[0]["ask_person"] and saved[1]["args"]["profile"] == "mine"
    for steps in (read, saved):
        _can_be_called(steps)


def test_footage_leads_from_its_words_to_the_picture_on_the_part(ways):
    own, key = {"take": "harbour"}, "0123456789abcdef"
    after = lambda args, d: ways().after("rushes_footage", {**own, **args}, envelope("footage", True, d))  # noqa: E731
    words = after({"action": "words", "part": "2"}, {"words": "old boat"})
    assert words[0]["args"] == {**own, "action": "find", "part": "2", "words": "old boat"}
    found = after(words[0]["args"], {"results": [{"id": key, "preview": True}]})
    assert found[0]["args"] == {**own, "action": "use", "part": "2", "id": key} and "fill" not in found[0]
    assert found[1]["args"] == {**own, "action": "preview", "part": "2", "id": key, "video": True}
    preview = after(found[1]["args"], {"preview": "preview.mp4"})
    assert preview[0]["args"] == {**own, "action": "save", "part": "2", "id": key}
    got = after({**preview[0]["args"], "seconds": 2}, {"stretches": [{"from": 5}, {"from": 0}]})
    assert [s["args"] for s in got] == [{**found[0]["args"], "start": start, "seconds": 2} for start in (5, 0)]
    photo = after(preview[0]["args"], {"stretches": []})
    assert photo[0]["args"] == found[0]["args"]
    loose = after({"action": "find", "words": "boat"}, {"results": [{"id": key}]})
    assert loose[0]["fill"] == ["part"]
    none = after({"action": "words", "part": "2"}, {"words": ""}) + after({"action": "find", "part": "2"}, {"results": []})
    assert [s["fill"] for s in none] == [["words"], ["words"]]
    used = after(found[0]["args"], {"file": "x.mkv"})
    assert used[0]["tool"] == "rushes_look" and used[0]["args"]["part"] == "2"
    for steps in (words, found, preview, got, photo, loose, none, used):
        _can_be_called(steps)


def test_every_tool_named_for_a_command_is_there():
    from rushes.cli import build_parser

    subs = next(a for a in build_parser()._actions if hasattr(a, "_name_parser_map")).choices
    for (command, action), (tool, fixed) in tool_words.TOOL_OF.items():
        if not tool:
            continue
        assert set(fixed) <= set(SCHEMAS[tool]["properties"]), (command, action)
        acts = next((a.choices for a in subs[command]._actions if not a.option_strings and a.choices), None) or ()
        assert action is None or action in acts, (command, action)
    used = {t for t, _ in tool_words.TOOL_OF.values() if t}
    assert set(tools.TOOLS) - used <= {"rushes_run_stage", "rushes_export"}  # reached by --only


def test_only_what_rushes_says_is_reworded():
    env = envelope("run", False, {"text": "say rushes run <take>", "next": "rushes run <take>", "error": "rushes run <take>"},
                   RushesError("usage", "no", fix="rushes run <take>"), ["rushes doctor"])  # fmt: skip
    got = tool_words.outgoing(env, {"take": "harbour"})
    assert got["data"]["text"] == "say rushes run <take>"  # what somebody said in a recording stays as it is
    assert got["error"]["fix"] == got["data"]["next"] == 'rushes_run {"take": "harbour"}' and got["warnings"] == ["rushes_doctor"]


# ------------------------------------------------------------------------------------------------------ the next step
KINDS = ("usage", "bad_input", "profile_invalid", "missing_tool", "stage_failed", "gate_failed", "engine_unavailable", "locked",
         "internal", "interrupted", "licence_blocked")  # fmt: skip
ARGS = {
    "rushes_project": [{"take": "harbour", "action": a} for a in ("show", "new", "example", "add", "rename", "delete", "trash", "restore", "hide", "unhide")],
    "rushes_storyboard_edit": [{"take": "harbour", "changes": [{"do": "title", "text": "x"}]}],
    "rushes_storyboard_picture": [{"take": "harbour", "action": "plan", "part": "2"}],
    "rushes_export_timeline": [{"take": "harbour", "format": "kdenlive"}],
    "rushes_footage": [{"take": "harbour", "action": "find", "words": "old boat"}, {"take": "harbour", "action": "words", "part": "2"},
                       {"take": "harbour", "action": "use", "part": "2", "id": "0123456789abcdef"}, {"take": "harbour", "action": "list"}],
    "rushes_signoff": [{"take": "harbour", "action": a} for a in ("cut", "look", "package", "status")],
    "rushes_edits": [{"take": "harbour", "action": a} for a in ("list", "undo", "back")],
    "rushes_versions": [{"take": "harbour", "action": "list"}, {"take": "harbour", "action": "compare", "versions": [1, 2]}],
    "rushes_say": [{"take": "harbour", "text": "x"}, {"take": "harbour", "action": "show"}],
    "rushes_look": [{"take": "harbour"}, {"take": "harbour", "version": 2}, {"take": "harbour", "of": "storyboard", "part": "1"},
                    {"take": "harbour", "file": "a"}, {"take": "harbour", "at": [1.0]}, {"take": "harbour", "of": "thumbnails"}],
    "rushes_run": [{"take": "harbour"}, {"take": "harbour", "tier": "draft"}, {"take": "harbour", "set": ["cut.max_pause=1"]}],
    "rushes_run_stage": [{"take": "harbour", "stage": "cut"}],
    "rushes_styles": [{"action": "list"}, {"action": "explain", "name": "vlog"}, {"action": "look", "name": "a/b"}, {"action": "search"}],
    "rushes_style_new": [{"name": "mine"}],
    "rushes_style_change": [{"name": "mine", "text": "calm"}, {"name": "mine", "restore": 1}],
    "rushes_style_get": [{"style": "a/b"}],
}  # fmt: skip


@pytest.mark.parametrize("tool", sorted(tools.TOOLS))
def test_every_answer_has_a_next_step_that_can_be_called(ways, tool):
    """Whatever a tool answers, also something nobody expected."""
    takes = "take" in SCHEMAS[tool]["properties"]
    calls = ARGS.get(tool, [{"take": "harbour"} if takes else {}])
    for args in [*calls, *([{**calls[0], "take": "harbor"}] if takes else [])]:
        for unread in (None, "rushes"):
            answers = [envelope(tool, True, {})] + [
                envelope(tool, False, {}, RushesError(k, "no", stage=s)) for k in KINDS for s in (None, "cut")
            ]
            answers.append(gate.withheld(envelope(tool, True, {}), "a phone number"))
            for env in answers:
                _can_be_called(ways(unread=unread).after(tool, args, env))
    for wrong in ({}, {"take": "harbour"}, {"take": 5}, {"tak": "harbour", "action": "sho"}, {"nonsense": True}):
        if not next_step.Guide._valid(tool, wrong):
            _can_be_called(ways().after(tool, wrong, envelope(tool, False, {}, RushesError("usage", "no"))))


def test_unknown_tools_and_mistyped_arguments_are_put_right(ways):
    no = envelope("x", False, {}, RushesError("usage", "no"))
    assert ways().after("rushes_storybord", {}, no)[0]["tool"] == "rushes_storyboard"
    assert ways().after("storyboard", {}, no)[0]["tool"] == "rushes_storyboard"
    _can_be_called(ways().after("delete_everything", {}, no))
    (fixed,) = ways().after("rushes_status", {"tak": "harbour"}, no)
    assert fixed["args"] == {"take": "harbour"} and "fill" not in fixed
    first = ways().after("rushes_status", {"take": "harbor"}, no)[0]
    assert first["args"] == {"take": "harbour"} and "Did you mean" in first["why"]


def test_a_withheld_answer_says_only_what_the_agent_knows(ways, tmp_path):
    (tmp_path / "harbour" / "private name.mp4").write_bytes(b"x")
    for tool in sorted(set(tools.TOOLS) - gate.NO_TAKE - gate.NAMES):
        env = gate.withheld(envelope(tool, True, {"text": "secret"}), "local discovery found personal data")
        args = ARGS.get(tool, [{"take": "harbour"}])[0]
        assert next_step.Guide._valid(tool, args), tool  # only a valid call can have a result withheld
        got = json.dumps(ways().after(tool, args, env))
        assert "ask_person" in got and "private name" not in got and "secret" not in got
    for why, first in ((gate.UNREAD, "make"), (gate.HALF_READ + gate.OF_BOARD, "make"), (gate.HALF_READ, "run")):
        env = gate.withheld(envelope("project show", True, {}), why)
        assert env["error"]["fix"] == gate.READ_FIRST[why]
        assert ways().after("rushes_project", {"take": "harbour", "action": "show"}, env)[0]["tool"].endswith(first), why


def test_a_failure_that_stays_goes_to_the_person(ways):
    it, env = ways(), envelope("run", False, {}, RushesError("internal", "broken", fix="look"))
    seen = [it.after("rushes_run", {"take": "harbour"}, env)[0] for _ in range(4)]
    assert "tool" in seen[0] and "ask_person" in seen[2] and "ask_person" in seen[3]
    it.after("rushes_status", {"take": "harbour"}, envelope("status", True, {}))  # to look in between changes nothing
    assert "ask_person" in it.after("rushes_run", {"take": "harbour"}, env)[0]
    it.after("rushes_run", {"take": "harbour"}, envelope("run", True, {}))  # it worked: counted anew
    assert "tool" in it.after("rushes_run", {"take": "harbour"}, env)[0]


def _state(**more) -> dict:
    rows = [{"group": g, "state": "unsigned", "can_sign": g == "cut"} for g in ("cut", "look", "package")]
    base = {"step": "sign", "next": "x", "agent_may_sign": True, "signoff": rows, "draft": {"at": "1", "current": True}}
    return base | {"take": "harbour", "profile": "talking-head", "stopped": None} | more


def test_no_step_leads_back_to_itself(ways, monkeypatch):
    """Following the first step from any state of a project never asks for the same call again."""
    from rushes import project_desk

    stop = lambda stage: {"stage": stage, "state": "failed", "interrupted": False}  # noqa: E731
    states = [_state(step="fix", stopped=stop("cut")), _state(step="fix", stopped=stop("qa")), _state(step="add"), _state(step="done"),
              _state(step="make"), _state(step="approve"), _state(step="draft"), _state(step="run"), _state()]  # fmt: skip
    for state in states:
        monkeypatch.setattr(project_desk, "show", lambda *a, state=state: state)
        first = ways().after("rushes_project", {"take": "harbour", "action": "show"}, envelope("x", True, {}))[0]
        assert (first.get("tool"), first.get("args", {}).get("action")) != ("rushes_project", "show"), state["step"]
    failed = envelope("qa", True, {"pass": False, "current": True, "failed": ["pauses"]})
    first = ways().after("rushes_qa_result", {"take": "harbour"}, failed)[0]
    assert first["tool"] == "rushes_run" and first["fill"] == ["set"]  # never the same run once more


def test_a_refused_argument_is_never_said_again(ways, tmp_path):
    out = {"take": "harbour", "out": "../elsewhere"}
    (tmp_path.parent / "elsewhere").mkdir(exist_ok=True)
    (tmp_path.parent / "elsewhere" / "state.json").write_text(
        json.dumps({"schema": 3, "stages": {"loudness": {"status": "failed"}}})
    )
    for tool in ("rushes_run", "rushes_status", "rushes_look"):
        args = out if tool != "rushes_look" else {"take": "harbour"}
        got = json.dumps(
            ways().after(
                tool, args, envelope(tool, False, {}, RushesError("usage", "out '../elsewhere' is outside the session folder x"))
            )
        )
        assert "elsewhere" not in got and "loudness" not in got
    for bad in ({"hands_on": "yes"}, {"set": "cut.max_pause=1"}, {"hardware": "nope"}, {"set": ["llm.provider=x"]}):
        it, args = ways(), {"take": "harbour", **bad}
        it.after("rushes_run", args, envelope("run", False, {}, RushesError("usage", "no")))
        assert it._run({"take": "harbour"}, "x")["args"] == {"take": "harbour", "hands_on": True, "background": True}


def test_names_on_the_disk_are_checked_before_they_are_said(ways, tmp_path):
    no = envelope("project add", False, {}, RushesError("usage", "add needs --file"))
    add = {"take": "harbour", "action": "add"}
    (tmp_path / "my clip (final).mp4").write_bytes(b"x")  # Rushes takes no such name
    assert ways().after("rushes_project", add, no)[0]["fill"] == ["file"]
    (tmp_path / "wide.mp4").write_bytes(b"x")
    assert ways().after("rushes_project", add, no)[0]["args"]["file"] == ["wide.mp4"]
    (tmp_path / "call Anna 415-555-0132.mp4").write_bytes(b"x")
    assert "Anna" not in json.dumps(ways().after("rushes_project", add, no))
    (tmp_path / "Anna 415-555-0132").mkdir()
    got = ways().after("rushes_status", {"take": "Ana 415-555-0132"}, no)
    assert "Anna" not in json.dumps(got)
    (tmp_path / "link").symlink_to(tmp_path.parent)
    assert "Did you mean" not in json.dumps(ways().after("rushes_status", {"take": "link"}, no))


def test_the_same_failing_call_is_never_the_way_on(ways):
    for tool, args in (
        ("rushes_project", {"take": "harbour", "action": "show"}),
        ("rushes_projects", {}),
        ("rushes_qa_result", {"take": "harbour"}),
    ):
        for kind in ("internal", "usage"):
            (first, *_) = ways().after(tool, args, envelope(tool, False, {}, RushesError(kind, "broken")))
            assert (first.get("tool"), first.get("args")) != (tool, args)
    it = ways()
    wrong = [it.after("rushes_status", {"take": "-x"}, envelope("s", False, {}, RushesError("usage", "no")))[0] for _ in range(3)]
    assert "ask_person" in wrong[2]


def test_a_run_of_somebody_else_is_not_waited_for_without_end(ways, monkeypatch):
    from rushes import project_desk

    monkeypatch.setattr(project_desk, "show", lambda *a: _state(step="wait"))
    monkeypatch.setattr(next_step, "PATIENCE_S", -1)
    it, show = ways(), ("rushes_project", {"take": "harbour", "action": "show"}, envelope("x", True, {}))
    seen = [it.after(*show)[0] for _ in range(next_step.PATIENCE + 1)]
    assert "tool" in seen[0] and "ask_person" in seen[-1]


def test_a_check_that_is_not_there_leads_to_a_run(ways, monkeypatch):
    from rushes import project_desk

    crashed = _state(step="fix", stopped={"stage": "qa", "state": "failed", "interrupted": False}, outputs=[])
    monkeypatch.setattr(project_desk, "show", lambda *a: crashed)
    missing = envelope("qa", False, {}, RushesError("usage", "no QA result yet"))
    assert ways().after("rushes_qa_result", {"take": "harbour"}, missing)[0]["tool"] == "rushes_run"
    assert (
        ways().after("rushes_project", {"take": "harbour", "action": "show"}, envelope("x", True, {}))[0]["tool"] == "rushes_run"
    )


def test_a_value_of_set_that_does_not_fit_is_asked_for_again(ways):
    no = RushesError(
        "profile_invalid", "profile 'talking-head' is invalid:\n  cut.max_pause: 'nope' is not of type 'number' (in --set)"
    )
    (again, *_) = ways().after("rushes_run", {"take": "harbour", "set": ["cut.max_pause=nope"]}, envelope("run", False, {}, no))
    assert again["tool"] == "rushes_run" and again["fill"] == ["set"]


@pytest.mark.parametrize(
    ("said", "own", "want"),
    [
        ("or `rushes storyboard make /v/p --profile a --out /v/p/alt`, then approve it", {"take": "p"},
         'or rushes_storyboard_make {"take": "p", "profile": "a"}, then approve it'),
        ("make your own: rushes profile new my-vlog --extends vlog, then change that", {"name": "vlog"},
         'make your own: rushes_style_new {"extends": "vlog", "name": "my-vlog"}, then change that'),
        ('rushes project rename <take> -p talking-head --name "..."', {"take": "p"},
         'rushes_project {"take": "p", "action": "rename", "profile": "talking-head", "name": "<name>"}'),
    ],
)  # fmt: skip
def test_awkward_fixes(said, own, want):
    assert tool_words.plain(said, own, "/v/p") == want


def test_a_path_with_spaces_and_a_traceback(tmp_path):
    take = "/data/My Videos/my trip"
    fix = f"rushes run {take} --profile talking-head --to scan, review it, then sign"
    assert (
        tool_words.plain(fix, {"take": "my trip"}, take)
        == 'rushes_run {"take": "my trip", "profile": "talking-head", "to": "scan"}, review it, then sign'
    )
    trace = "KeyError: 'x'\nTraceback (most recent call last):\n  File secret.py"
    env = envelope(
        "run",
        False,
        {"stopped": {"why": trace}, "error": trace},
        RushesError("internal", trace, fix="read the traceback in state.json, then report a bug"),
    )
    got = tool_words.outgoing(env, {"take": "x"})
    assert "Traceback" not in json.dumps(got) and "traceback" not in json.dumps(got) and "KeyError" in got["error"]["message"]


@pytest.mark.parametrize("tool", ["rushes_run_stage", "rushes_export"])
def test_a_step_before_its_inputs_says_to_run(tmp_path, monkeypatch, ways, tool):
    args = {"take": "harbour", **({"stage": "render"} if tool == "rushes_run_stage" else {})}
    gone = RushesError(
        "internal", f"FileNotFoundError: [Errno 2] No such file or directory: '{tmp_path}/x/work/edl.json'", stage="render"
    )
    monkeypatch.setattr(tools, "_run_child", lambda *a: envelope("run", False, {}, gone))
    env = tools.call_tool(tool, args, root=tmp_path)
    assert env["error"]["kind"] == "usage" and "have not run" in env["error"]["message"]
    assert ways().after(tool, args, env)[0]["tool"] in ("rushes_storyboard_make", "rushes_run")


REAL = {  # the part of each good answer that the next step is read from, as the commands give it
    "rushes_projects": [({}, {"folder": "v", "takes": [{"take": "harbour", "recordings": 1, "projects": []}]}), ({}, {"folder": "v", "takes": []})],
    "rushes_project": [
        ({"take": "harbour", "action": "trash"}, {"trash": [{"trash_id": "t1", "name": "x", "take": "harbour"}]}),
        ({"take": "harbour", "action": "delete"}, {}), ({"take": "harbour", "action": "hide"}, {}), ({"take": "harbour", "action": "show"}, {}),
    ],
    "rushes_storyboard": [
        ({"take": "harbour"}, {"approval": {"state": s, "seen": "0123abcd"}, "questions": [{"id": "q", "ask": "?", "options": []}]})
        for s in ("none", "approved", "changed")
    ],
    "rushes_storyboard_edit": [({"take": "harbour", "changes": [{"do": "brief", "text": "x"}]}, {"make_again": a}) for a in (True, False)],
    "rushes_storyboard_picture": [
        ({"take": "harbour", "action": "plan", "part": "2"}, {}),
        ({"take": "harbour", "action": "make", "part": "2"}, {"pictures": [{"file": "made-001-boat.mp4"}]}),
    ],
    "rushes_storyboard_page": [({"take": "harbour", "address": "https://example.org/"}, {"id": "0123456789abcdef"})],
    "rushes_storyboard_approve": [({"take": "harbour", "action": "withdraw"}, {}), ({"take": "harbour", "seen": "0123abcd"}, {})],
    "rushes_run": [({"take": "harbour"}, {"stages": {}}), ({"take": "harbour", "tier": "draft"}, {"tier": "draft"})],
    "rushes_look": [({"take": "harbour"}, {"of": of}) for of in ("video", "draft", "storyboard", "recording", "thumbnails", "vertical")],
    "rushes_qa_result": [({"take": "harbour"}, {"pass": p, "current": c, "failed": []}) for p in (True, False) for c in (True, False)],
    "rushes_review_pack": [({"take": "harbour"}, {"cuts": []})],
    "rushes_review": [({"take": "harbour"}, {})],
    "rushes_feedback": [({"take": "harbour", "action": "show"}, {}), ({"take": "harbour", "decisions": [{"id": "cut:0", "action": "reject"}]}, {"decisions": [1]})],
    "rushes_feedback_apply": [({"take": "harbour"}, {"edits_changed": True, "conflicts": [1]}), ({"take": "harbour", "dry_run": True}, {"conflicts": []})],
    "rushes_say": [({"take": "harbour", "text": "x"}, {"reply": {"status": s}}) for s in ("applied", "noted")],
    "rushes_edits": [({"take": "harbour", "action": "undo"}, {"ask": [{"op": "a"}]}), ({"take": "harbour", "action": "list"}, {"changes": [1]})],
    "rushes_versions": [({"take": "harbour", "action": "list"}, {"versions": [{"n": 1}, {"n": 2}]}),
                        ({"take": "harbour", "action": "compare", "versions": [1, 2]}, {}), ({"take": "harbour", "action": "revert", "versions": [1]}, {})],
    "rushes_styles": [({"action": "list"}, [{"name": "vlog"}]), ({"action": "search"}, {"styles": [{"id": "a/b"}]}), ({"action": "look", "name": "a/b"}, {"id": "a/b"}),
                      ({"action": "explain", "name": "vlog"}, [{"key": "x"}]), ({"action": "history", "name": "mine"}, {"versions": []})],
    "rushes_style_new": [({"name": "mine"}, {})],
    "rushes_style_change": [({"name": "mine", "text": "x"}, {"rows": []}), ({"name": "mine", "text": "x"}, {"rows": [1]}), ({"name": "mine", "restore": 1}, {})],
    "rushes_style_get": [({"style": "a/b"}, {"profile": "b"})],
    "rushes_storyboard_make": [({"take": "harbour"}, {})],
}  # fmt: skip


@pytest.mark.parametrize("tool", sorted(set(tools.TOOLS)))
def test_every_good_answer_is_understood(ways, tool):
    """Nothing here falls back to the general step because the answer had another shape."""
    for args, data in REAL.get(tool, [({"take": "harbour"} if "take" in SCHEMAS[tool]["properties"] else {}, {})]):
        it = ways()
        _can_be_called(it.after(tool, args, envelope(tool, True, data)))
        assert not it.memory.broken, (args, data)


def test_the_guide_comes_before_what_the_person_answers_with(ways, monkeypatch):
    from rushes import project_desk

    monkeypatch.setattr(project_desk, "show", lambda *a: _state(step="done"))
    it = ways(unread="rushes")
    asked, read, say, *_ = it.after("rushes_status", {"take": "harbour"}, envelope("x", True, {}))
    assert "ask_person" in asked and read["args"] == {"task": "feedback", "skill": "rushes"} and say["tool"] == "rushes_say"
    it.unread = lambda task: None
    (back,) = it.after("rushes_guide", {"task": "feedback"}, envelope("g", True, {"task": "feedback", "next": None}))
    assert back["tool"] == "rushes_say" and back["fill"] == ["text"]


def test_the_open_questions_are_offered_once(ways):
    question = {"id": "look", "ask": "Should the camera move?", "options": [{"id": "as-is", "recommended": True}]}
    board = envelope("view", True, {"approval": {"state": "none", "seen": "0123abcd"}, "questions": [question]})
    it, args = ways(), {"take": "harbour"}
    first = it.after("rushes_storyboard", args, board)[0]
    assert first["args"]["changes"] == [{"do": "answer", "question": "look", "option": "as-is"}]
    assert it.after("rushes_storyboard", args, board)[0]["tool"] == "rushes_storyboard_approve"
    it.after("rushes_storyboard_make", args, envelope("make", True, {}))
    assert it.after("rushes_storyboard", args, board)[0]["tool"] == "rushes_storyboard_edit"


def test_a_project_with_a_style_of_its_own_keeps_it(ways):
    takes = [
        {"take": "harbour", "projects": [{"profile": "vlog"}]},
        {"take": "b", "projects": [{"profile": "vlog"}, {"profile": "talking-head"}]},
    ]
    a, b, *_ = ways().after("rushes_projects", {}, envelope("overview", True, {"takes": takes}))
    assert a["args"]["profile"] == "vlog" and "profile" not in b["args"]


def test_a_call_that_needed_a_guide_comes_back_after_it(ways):
    it = ways(unread="rushes")
    read, then = it.reading("rushes_run", {"take": "harbour"})
    assert read["tool"] == "rushes_guide" and then["args"] == {"take": "harbour"}
    page = {"task": "edit", "next": "talking-head"}
    assert it.after("rushes_guide", {"task": "edit"}, envelope("g", True, page))[0]["args"] == {
        "task": "edit",
        "skill": "talking-head",
    }
    it.unread = lambda task: None
    (back,) = it.after("rushes_guide", {"task": "edit"}, envelope("g", True, page | {"next": None}))
    assert (back["tool"], back["args"]) == ("rushes_run", {"take": "harbour"})


def test_a_project_that_is_busy_names_its_run(ways):
    job = {"job": "job-3", "take": "harbour", "state": "running"}
    env = envelope("signoff", False, {}, RushesError("locked", "another run"))
    args = {"take": "harbour", "action": "cut"}
    assert ways([job]).after("rushes_signoff", args, env)[0]["args"]["job"] == "job-3"
    other = ways().after("rushes_signoff", args, env)[0]  # a run of the studio
    assert other["tool"] == "rushes_project" and "wait" in other["why"].lower()
    assert ways([job | {"state": "paused"}]).after("rushes_status", args | {}, envelope("x", True, {}))[0]["args"]


def test_a_setting_that_is_not_the_agents_is_left_out(ways, tmp_path):
    args = {"take": "harbour", "set": ["cut.max_pause=0.5", "llm.provider=x"]}
    with pytest.raises(RushesError) as e:
        tools.checked_args("rushes_run", args, tmp_path)
    (again,) = ways().after("rushes_run", args, envelope("run", False, {}, e.value))
    assert again["args"]["set"] == ["cut.max_pause=0.5"]
    with pytest.raises(RushesError) as e:
        tools.checked_args("rushes_run", {"take": "harbour", "set": ["cut.max_pose=0.5"]}, tmp_path)
    assert "cut.max_pause" in e.value.fix


def test_a_persons_project_is_theirs_to_sign(ways, monkeypatch):
    from rushes import project_desk

    rows = [{"group": g, "state": "unsigned", "can_sign": g == "cut"} for g in ("cut", "look", "package")]
    base = {
        "step": "sign",
        "next": "x",
        "agent_may_sign": False,
        "signoff": rows,
        "draft": {"at": "1", "current": True},
        "take": "harbour",
    }
    monkeypatch.setattr(project_desk, "show", lambda *a: base)
    (only,) = ways().after("rushes_status", {"take": "harbour"}, envelope("x", True, {}))
    assert "studio" in only["ask_person"]
    monkeypatch.setattr(project_desk, "show", lambda *a: {**base, "agent_may_sign": True})
    it = ways()
    first = it.after("rushes_status", {"take": "harbour"}, envelope("x", True, {}))[0]
    assert first["tool"] == "rushes_look"  # never a sign-off before the look
    seen = it.after("rushes_look", {"take": "harbour", "of": "draft"}, envelope("look", True, {"of": "draft"}))[0]
    assert (seen["tool"], seen["args"]["action"]) == ("rushes_signoff", "cut")
    kept = envelope("look", True, {"of": "draft"}, warnings=["the pictures stay on this computer: no leave"])
    assert ways().after("rushes_look", {"take": "harbour", "of": "draft"}, kept)[0]["tool"] == "rushes_review_pack"


# ------------------------------------------------------------------------- what was refused, hidden or cannot be read
def _refuse(it, tool: str, args: dict, root: Path) -> list[dict]:
    """The steps after a call the server refuses, as the server gives them."""
    with pytest.raises(RushesError) as e:
        tools.checked_args(tool, args, root)
    return it.after(tool, args, envelope(tool, False, {}, e.value))


OUTSIDE = "/outside/evil"
REFUSED = [
    ("rushes_status", {"take": "harbour", "profile": f"{OUTSIDE}.toml"}),
    ("rushes_status", {"take": "harbour", "profile": f"{OUTSIDE}.toml", "nonsense": 1}),
    ("rushes_run", {"take": "harbour", "hardware": f"{OUTSIDE}.toml"}),
    ("rushes_run", {"take": "harbour", "out": OUTSIDE, "profile": OUTSIDE}),
    ("rushes_review_pack", {"take": "harbour", "dest": OUTSIDE}),
    ("rushes_project", {"take": OUTSIDE, "action": "new"}),
    ("rushes_project", {"take": OUTSIDE, "action": "show"}),
    ("rushes_project", {"take": "harbour", "action": "add", "file": [OUTSIDE]}),
    ("rushes_project", {"take": "harbour", "action": "add", "file": [OUTSIDE], "profile": OUTSIDE}),
    ("rushes_profile_show", {"name": OUTSIDE}),
    ("rushes_styles", {"action": "explain", "name": OUTSIDE}),
    ("rushes_styles", {"action": "look", "name": OUTSIDE}),
    ("rushes_style_new", {"name": "mine", "extends": OUTSIDE}),
    ("rushes_style_new", {"name": OUTSIDE}),
    ("rushes_style_change", {"name": OUTSIDE, "text": "calm"}),
    ("rushes_style_change", {"name": OUTSIDE, "restore": 1}),
    ("rushes_style_get", {"style": OUTSIDE}),
]


@pytest.mark.parametrize(("tool", "args"), REFUSED)
def test_what_was_refused_is_neither_opened_nor_said_again(ways, tmp_path, monkeypatch, tool, args):
    from rushes import profiles

    real = profiles.load
    monkeypatch.setattr(profiles, "load", lambda name, *a, **k: pytest.fail(name) if "evil" in name else real(name, *a, **k))
    it = ways()
    got = _refuse(it, tool, args, tmp_path)
    _can_be_called(got)
    assert not it.memory.broken
    assert OUTSIDE not in json.dumps([{**s, "why": ""} for s in got])  # it may say what it means, never to call it


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs a named pipe")
def test_a_refused_path_that_never_ends_holds_nobody_up(ways, tmp_path):
    import threading

    pipe = tmp_path / "pipe.toml"
    os.mkfifo(pipe)
    got: list = []
    it, args = ways(), {"take": "harbour", "profile": str(pipe)}
    t = threading.Thread(target=lambda: got.append(_refuse(it, "rushes_status", args, tmp_path)), daemon=True)
    t.start()
    t.join(20)
    assert got and "pipe" not in json.dumps(got)


def test_a_name_the_person_hid_is_never_said(ways, tmp_path, monkeypatch):
    from rushes import profiles

    real = profiles.load

    def load(name, *a, **k):
        prof = real("talking-head" if name == "mine" else name, *a, **k)
        if name == "mine":
            prof.name, prof.values["scan.words"] = "mine", ["nightingale", r"\bblue heron\b"]
        return prof

    monkeypatch.setattr(profiles, "load", load)
    (tmp_path / "harbour" / "a.mp4").unlink()
    show = {"take": "harbour", "action": "show"}
    ok = envelope("project show", True, {})
    clip = tmp_path / "Nightingale interview.mp4"
    for name in ("Nightingale interview.mp4", "blue_heron-2.mp4"):
        clip = clip.rename(tmp_path / name) if clip.exists() else (clip.write_bytes(b"x"), clip)[1]
        assert ways().after("rushes_project", show, ok)[0]["args"]["file"] == [name]  # this style hides nothing
        mine = ways().after("rushes_project", {**show, "profile": "mine"}, ok)
        assert mine[0]["fill"] == ["file"] and name[:5] not in json.dumps(mine)
    (tmp_path / "harbour" / "_rushes" / "mine").mkdir(parents=True)
    assert "heron" not in json.dumps(ways().after("rushes_project", show, ok))  # a project of the same recordings hides it
    (tmp_path / "nightingale").mkdir()
    no = envelope("status", False, {}, RushesError("usage", "no"))
    assert "Did you mean" in json.dumps(ways().after("rushes_status", {"take": "nightingal"}, no))
    assert "Did you mean" not in json.dumps(ways().after("rushes_status", {"take": "nightingal", "profile": "mine"}, no))


def _kept_back(stage: str | None = "transcribe", why: str = gate.HALF_READ) -> dict:
    err = RushesError("engine_unavailable", "secret words", stage=stage)
    return gate.withheld(envelope("run", False, {}, err), why)


def test_a_withheld_failure_that_stays_goes_to_the_person_with_its_step(ways):
    it, env = ways(), _kept_back()
    assert env["data"]["failed_step"] == "transcribe" and "secret" not in json.dumps(env)
    calls = [{"take": "harbour"}, {"take": "harbour", "background": True}, {"take": "harbour", "force": True}]
    seen = [it.after("rushes_run", args, env)[0] for args in calls]  # said a little differently each time
    assert seen[0]["tool"] == "rushes_run" and "transcribe" in seen[0]["why"]
    assert "transcribe" in seen[2]["ask_person"] and "secret" not in json.dumps(seen)
    odd = gate.withheld(envelope("run", False, {}, RushesError("internal", "x", stage="Anna 415-555-0132")), gate.HALF_READ)
    assert "Anna" not in json.dumps(odd)  # only the name of a step is one


def test_reading_that_goes_on_is_no_failure(ways, monkeypatch):
    from rushes import project_desk

    show, env = {"take": "harbour", "action": "show"}, _kept_back(None)
    mine = ways([{"job": "job-1", "take": "harbour", "state": "running"}])
    assert {mine.after("rushes_project", show, env)[0]["tool"] for _ in range(6)} == {"rushes_progress"}
    monkeypatch.setattr(project_desk, "show", lambda *a: _state(step="wait", running=True))
    other = ways()  # a run of the studio
    assert {other.after("rushes_project", show, env)[0].get("tool") for _ in range(6)} == {"rushes_project"}


def test_a_run_that_waits_for_the_person_is_said_without_a_claim_to_sign(ways, monkeypatch):
    from rushes import project_desk

    for may, asks in ((False, None), (True, True), (None, True)):  # None: nobody has worked on it yet
        monkeypatch.setattr(project_desk, "show", lambda *a, may=may: _state(step="run", agent_may_sign=may))
        assert ways()._run({"take": "harbour"}, "x")["args"].get("hands_on") is asks


def test_every_text_gets_an_answer_in_time():
    """Whatever stands in a message, also what an agent sent itself."""
    digits = "9" * 5000
    for odd in ("²", "٣", digits, "1" + "²", "nan", "\ud800"):
        said = f"`rushes version revert a {odd}` or rushes run a --frames {odd}"
        assert tool_words.plain(said, {"take": "harbour"})
    assert '"versions"' not in tool_words.plain("`rushes version revert a ²`", {"take": "harbour"})
    assert '"versions": [2]' in tool_words.plain("`rushes version revert a 2`", {"take": "harbour"})
    t = time.monotonic()
    for unit in (
        "rushes ",
        "<",
        "`",
        "'",
        "/a",
        "--",
        "send the rows of the proposal: [",
        "Reload the page",
        "(docs/",
        " ",
        "a",
        "[",
        "\\'",
    ):
        text = unit * (1_000_000 // len(unit))
        assert len(tool_words.plain(text, {"take": text}, text)) < 100_000, unit
    assert time.monotonic() - t < 20


def test_a_long_name_is_answered_at_once(ways, tmp_path):
    t, long = time.monotonic(), "rushes_storybord" * 60_000
    for tool, args in (
        (long, {}),
        ("rushes_status", {"take": long}),
        ("rushes_status", {long: 1}),
        ("rushes_status", {"take": "harbour", "profile": long}),
        ("rushes_run", {"take": "harbour", "set": [long]}),
        ("rushes_run", {"take": "harbour", "set": [f"{long}=1"]}),
        ("rushes_styles", {"action": "look", "name": long}),
        ("rushes_style_get", {"style": long}),
        ("rushes_look", {"take": "harbour", "of": long}),
        ("rushes_job", {"job": long, "do": "stop"}),
    ):
        if tool == "rushes_job" or not (tool == "rushes_status" and args.get("take") == long):
            with pytest.raises(RushesError) as e:
                if tool == "rushes_job":
                    from rushes.agent.jobs import Jobs

                    Jobs(tmp_path, lambda *a: "").call(tool, args)
                tools.checked_args(tool, args, tmp_path)
            err = e.value
        else:
            err = RushesError("usage", "no")
        assert len(err.message) < 2000 and len(err.fix) < 5000, tool[:40]
        got = ways().after(tool, args, envelope(tool[:80], False, {}, err))
        assert len(json.dumps(got)) < 20_000, (tool[:40], got[0].get("why", "")[:200])
    assert time.monotonic() - t < 30


def test_the_project_that_is_the_session_folder_itself(tmp_path):
    (tmp_path / "a.mp4").write_bytes(b"x")
    it = next_step.Guide(tmp_path, next_step.Memory(), lambda task: None, list)
    here = it.after("rushes_projects", {}, envelope("overview", True, {"folder": "x", "takes": []}))
    mine = [s for s in here if s["args"].get("take") == "."]
    assert mine and here[0]["args"]["action"] == "new"  # loose recordings are first of all for a new project
    (tmp_path / "_rushes" / "talking-head").mkdir(parents=True)
    first = it.after("rushes_projects", {}, envelope("overview", True, {"folder": "x", "takes": []}))[0]
    assert first["args"] == {"take": ".", "action": "show"}
    for take in (".", "./", str(tmp_path)):
        got = it.after("rushes_project", {"take": take, "action": "show"}, envelope("show", True, {}))
        assert got[0]["tool"] == "rushes_storyboard_make" and got[0]["args"]["take"] == take


@pytest.mark.parametrize("text", ["a\0b", "\ud800", "x" * 400_000])
def test_what_no_command_line_holds_is_a_wrong_call(tmp_path, text):
    (tmp_path / "harbour").mkdir()
    env = tools.call_tool("rushes_say", {"take": "harbour", "text": text}, root=tmp_path)
    assert env["error"]["kind"] == "usage" and env["error"]["fix"]


@pytest.mark.parametrize("value", ["9" * 5000, "[" * 5000])
def test_a_value_nobody_can_read_is_a_wrong_call(tmp_path, value):
    (tmp_path / "harbour").mkdir()
    with pytest.raises(RushesError, match="cannot be read") as e:
        tools.checked_args("rushes_run", {"take": "harbour", "set": [f"cut.max_pause={value}"]}, tmp_path)
    assert e.value.kind == "usage"


def test_a_busy_project_is_no_failure_however_often_one_asks(ways):
    env = envelope("run", False, {}, RushesError("locked", "another run"))
    it = ways()
    assert {it.after("rushes_run", {"take": "harbour"}, env)[0].get("tool") for _ in range(6)} == {"rushes_project"}


def test_one_failure_read_again_is_one_failure(ways):
    failed = envelope("run", False, {}, RushesError("internal", "broken"))
    ended = lambda job: {"job": job, "state": "failed", "result": failed}  # noqa: E731
    it, started = ways(), lambda job: ("rushes_run", {"take": "harbour"})
    assert all("tool" in it.progress({}, ended("job-1"), started)[0] for _ in range(5))
    it.progress({}, ended("job-2"), started)
    assert "ask_person" in it.progress({}, ended("job-3"), started)[0]


def test_a_held_run_that_only_runs_again_goes_to_the_person(ways, monkeypatch):
    from rushes import project_desk

    monkeypatch.setattr(project_desk, "show", lambda *a: _state(step="run"))
    held, it = envelope("run", False, {"stages": {"render": "held"}}, RushesError("gate_failed", "x", stage="render")), ways()
    seen = [it.after("rushes_run", {"take": "harbour"}, held)[0] for _ in range(3)]
    assert "tool" in seen[0] and "ask_person" in seen[2]


def test_a_hidden_project_name_is_not_offered(ways, tmp_path, monkeypatch):
    from rushes import profiles

    real = profiles.load

    def load(name, *a, **k):
        prof = real("talking-head", *a, **k)
        prof.values["scan.words"] = ["blue heron"] if name == "hush" else []
        return prof

    monkeypatch.setattr(profiles, "load", load)
    (tmp_path / "blue_heron" / "_rushes" / "hush").mkdir(parents=True)
    takes = [{"take": t, "projects": [{"profile": "hush"}]} for t in ("blue_heron", "harbour")]
    got = ways().after("rushes_projects", {}, envelope("overview", True, {"takes": takes}))
    assert "heron" not in json.dumps(got) and got[0]["args"]["take"] == "harbour"


def test_a_name_that_makes_no_project_is_asked_for_again(ways, tmp_path):
    (first, *_) = ways().after(
        "rushes_project", {"take": "x\ny", "action": "new"}, envelope("new", False, {}, RushesError("usage", "no name"))
    )
    assert first["args"] == {"action": "new"} and first["fill"] == ["take"]


def test_a_refused_argument_has_advice_of_its_own(ways, tmp_path):
    def steps(tool: str, args: dict) -> list[dict]:
        return _refuse(ways(), tool, args, tmp_path)

    (only,) = steps("rushes_review_pack", {"take": "harbour", "dest": OUTSIDE})
    assert only["args"] == {"take": "harbour"} and "dest" in only["why"] and "fill" not in only
    (only,) = steps("rushes_run", {"take": "harbour", "hardware": OUTSIDE})
    assert "hardware" not in only["args"] and "Rushes chooses" in only["why"]
    names, again = steps("rushes_style_new", {"name": "mine", "extends": OUTSIDE})
    assert names["args"] == {"action": "list"} and again["args"] == {"name": "mine"} and again["fill"] == ["extends"]
    names, again = steps("rushes_style_get", {"style": OUTSIDE})
    assert names["args"] == {"action": "search"} and again["fill"] == ["style"]
    names, again = steps("rushes_styles", {"action": "history", "name": OUTSIDE})
    assert names["args"] == {"action": "list"} and again["args"] == {"action": "history"}


def test_a_style_that_cannot_be_read_hides_every_name(ways, tmp_path, monkeypatch):
    from rushes import profiles

    (tmp_path / "wide.mp4").write_bytes(b"x")
    assert ways()._sayable(["wide.mp4"], {"take": "harbour"})

    def broken(*_a, **_k):
        raise profiles.ProfileError("x")

    monkeypatch.setattr(profiles, "load", broken)
    assert not ways()._sayable(["wide.mp4"], {"take": "harbour"})


def test_the_same_failure_in_the_background_is_counted_with_it(ways):
    it, env = ways(), envelope("run", False, {}, RushesError("internal", "broken"))
    seen = [it.after("rushes_run", {"take": "harbour", **more}, env)[0] for more in ({}, {"background": True}, {})]
    assert "ask_person" in seen[2]


def test_an_empty_session_folder_is_no_project(tmp_path):
    it = next_step.Guide(tmp_path, next_step.Memory(), lambda task: None, list)
    assert it._folder({"take": "."}) is None


def _good(data: dict) -> dict:
    return envelope("c", True, data)


def test_a_lock_on_the_sign_off_gets_no_hands_on(tmp_path, monkeypatch):
    from rushes import agent_rights

    from .test_signoff import _folder, _styles

    monkeypatch.delenv(agent_rights.ENV, raising=False)
    root = tmp_path / "videos"
    _styles(tmp_path, monkeypatch, mine='locks = ["review.signoff"]\n[review]\nsignoff = false\n')
    run = root / "harbour" / "_rushes" / "mine"
    run.mkdir(parents=True)
    (root / "harbour" / "a.mp4").write_bytes(b"x")
    agent_rights._save(run, {"started_by": "agent", "profile": "mine"})
    _folder(run)
    it = next_step.Guide(root.resolve(), next_step.Memory(), lambda task: None, lambda: [])
    own = {"take": "harbour", "profile": "mine"}
    for steps in (it.after("rushes_project", {**own, "action": "show"}, _good({})), it._stand(own)):
        assert steps[0]["tool"] == "rushes_run" and "hands_on" not in steps[0]["args"]
    it.memory.run_args[it._key(own)] = {**own, "hands_on": True}  # the lock is newer than the last run
    assert "hands_on" not in it._run(own, "")["args"]
    refused = tools.call_tool("rushes_run", {**own, "hands_on": True}, root=root)
    assert refused["error"]["kind"] == "profile_invalid"
    steps = it.after("rushes_run", {**own, "hands_on": True, "tier": "full"}, refused)
    assert steps[0]["args"] == {**own, "tier": "full"} and "locked" in steps[0]["why"]


def test_a_run_with_other_settings_than_signed_says_so():
    rows = [{"group": "cut", "state": "signed"}, {"group": "package", "state": "stale", "changed": ["settings"]}]
    say = lambda rows: next_step.Guide._person_signs({"signoff": rows})["ask_person"]  # noqa: E731
    assert "without settings of your own" in say(rows)
    rows[1]["changed"] = ["captions", "settings"]
    assert "sign package in the studio" in say(rows)


def test_a_run_held_for_its_settings_goes_on_without_them(ways):
    data = {"stages": {"render": "held"}, "error": "... package (stale: settings changed)"}
    env = {**envelope("run", False, data), "error": {"kind": "gate_failed", "message": "...", "stage": "render", "fix": "x"}}
    args = {"take": "harbour", "set": ["captions.burn=false"]}
    first = next(s for s in ways().after("rushes_run", args, env) if s.get("tool") == "rushes_run")
    assert "set" not in first["args"] and "they signed" in first["why"]


def test_only_the_person_goes_back_to_what_they_did_not_sign(ways, monkeypatch):
    compared = {k: {"n": n, "may_go_back": n == 2} for k, n in (("a", 1), ("b", 2))}
    steps = ways().after("rushes_versions", {"take": "harbour", "action": "compare", "versions": [1, 2]}, _good(compared))
    assert any("version 1" in s.get("ask_person", "") for s in steps)
    assert not any(s.get("args", {}).get("action") == "revert" for s in steps)
    compared["a"]["may_go_back"] = True
    steps = ways().after("rushes_versions", {"take": "harbour", "action": "compare", "versions": [1, 2]}, _good(compared))
    assert any(s.get("args", {}).get("action") == "revert" for s in steps)


def test_being_content_with_what_one_read_leads_to_the_persons_sign_off(ways, monkeypatch):
    from rushes import project_desk

    monkeypatch.setattr(project_desk, "show", lambda *a: _state(agent_may_sign=False))
    it = ways(unread="rushes")
    it.after("rushes_review_pack", {"take": "harbour"}, envelope("pack", True, {}))
    it.unread = lambda task: None
    judge, theirs = it.after("rushes_guide", {"task": "feedback"}, envelope("g", True, {"task": "feedback", "next": None}))
    assert judge["tool"] == "rushes_feedback" and "studio" in theirs["ask_person"]
