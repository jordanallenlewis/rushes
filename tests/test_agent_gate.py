"""INV-54 for agent sessions: a Rushes tool result reaches the agent program's model only when ``rushes.agent.gate`` found
nothing in the result or the take."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from rushes.agent import gate, tools
from rushes.artifacts import write_artifact
from rushes.decision_id import decision_key

from .conftest import has_ffmpeg
from .programs import fake_program, set_home
from .test_agent import needs_mcp
from .test_disclosure import SECRET

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "sample-take"
TAKE_TOOLS = sorted(set(tools.TOOLS) - gate.NO_TAKE - gate.NAMES)
NEEDS = {  # what a call must have beside its take
    "rushes_run_stage": {"stage": "plan"},
    "rushes_footage": {"action": "list"},
    "rushes_storyboard_edit": {"changes": [{"do": "title", "text": "A title"}]},
    **dict.fromkeys(("rushes_edits", "rushes_versions"), {"action": "list"}),
    "rushes_project": {"action": "show"},
    "rushes_signoff": {"action": "status"},
    "rushes_say": {"text": "shorter"},
    "rushes_feedback": {"action": "show"},
}


def _take(root: Path, *texts: str) -> Path:
    """A take whose default run folder holds a transcript of ``texts`` (none: no run folder at all)."""
    take = root / "take"
    take.mkdir()
    if texts:
        work = take / "_rushes" / "talking-head" / "work"
        work.mkdir(parents=True)
        sents = [{"id": i, "t0": 2.0 * i, "t1": 2.0 * i + 1.5, "text": t} for i, t in enumerate(texts)]
        write_artifact(work / "sentences.json", "sentences", sents)
    return take


def _answers(monkeypatch, data: dict, ok: bool = True) -> None:
    """The tool child replaced by one that answers ``data``."""
    env = {"rushes_json": 1, "command": "c", "ok": ok, "data": data, "error": None, "warnings": []}
    monkeypatch.setattr(tools, "_run_child", lambda *a: env)


def _call(root: Path, tool: str, **args) -> dict:
    return tools.call_tool(tool, {"take": "take", **NEEDS.get(tool, {}), **args}, root=root)


def _withheld(env: dict, *why: str) -> bool:
    assert env["ok"] is False and env["data"]["withheld"] is True, env
    assert env["error"]["fix"] and all(w in env["error"]["message"] for w in why), env["error"]
    return SECRET not in json.dumps(env)


def test_every_tool_names_its_take_or_is_listed_as_having_none():
    for name, spec in tools.TOOLS.items():
        assert (name in gate.NO_TAKE | gate.NAMES) != ("take" in spec.schema["required"]), name
    assert gate.refusal("rushes_new_tool", {}, {"ok": True})  # an unlisted tool without a take fails closed


@pytest.mark.parametrize("tool", TAKE_TOOLS)
def test_a_secret_in_the_transcript_withholds_every_take_result(tmp_path, monkeypatch, tool):
    _take(tmp_path, "hello there", f"the key is {SECRET}")
    _answers(monkeypatch, {"text": f"the key is {SECRET}"})
    assert _withheld(_call(tmp_path, tool), "sentence 1 (aws-access-key)")


@pytest.mark.parametrize("texts", [("a clean line",), ()])
def test_a_secret_only_in_the_result_is_withheld(tmp_path, monkeypatch, texts):
    _take(tmp_path, *texts)
    _answers(monkeypatch, {"stages": [{"error": f"read {SECRET} on screen"}]})
    result = _call(tmp_path, "rushes_status")
    assert _withheld(result, "aws-access-key")
    assert "footage" not in result["error"]["fix"]


@pytest.mark.parametrize("texts", [("a clean line",), ()])
def test_a_restricted_project_is_withheld(tmp_path, texts):
    take = _take(tmp_path, *texts)
    box = {"rush": "main", "t0": 0.0, "t1": 1.0, "x": 0, "y": 0, "w": 0.5, "h": 0.5}
    (take / "edits.json").write_text(json.dumps({"redact": [box]}))
    assert _withheld(_call(tmp_path, "rushes_status"), "restricted")


def test_before_a_transcript_only_state_and_errors_pass(tmp_path, monkeypatch):
    take = _take(tmp_path)
    assert _call(tmp_path, "rushes_status")["ok"]
    for tool in ("rushes_review", "rushes_review_pack", "rushes_qa_result"):
        assert "withheld" not in _call(tmp_path, tool)["data"]  # the command's own "nothing there yet" error
    assert not (take / "_rushes").exists()  # looking creates no run folder
    _answers(monkeypatch, {"captions": ["some words"]})
    for tool in sorted(set(TAKE_TOOLS) - gate.STATE_TOOLS):
        assert _withheld(_call(tmp_path, tool), "unchecked")
    assert _call(tmp_path, "rushes_run")["ok"]
    work = take / "_rushes" / "talking-head" / "work"
    work.mkdir(parents=True)
    (work / "words.json").write_text("[]")  # transcribe stopped half way
    assert _withheld(_call(tmp_path, "rushes_run"), "transcribe did not finish")


@pytest.mark.parametrize(
    ("content", "why"),
    [
        (json.dumps([{"w": w, "t0": 0, "t1": 1} for w in ("key", SECRET)]), "aws-access-key"),
        (f'{{"w": "{SECRET}"', "could not be read"),
    ],
)
def test_the_takes_own_transcript_is_checked_before_the_run_reads_it(tmp_path, monkeypatch, content, why):
    (_take(tmp_path) / "transcript.json").write_text(content)
    _answers(monkeypatch, {"stages": {}})
    assert _withheld(_call(tmp_path, "rushes_run"), "transcript.json", why)


def test_the_checked_run_folder_is_the_one_the_call_names(tmp_path, monkeypatch):
    _take(tmp_path, "a clean line")
    (tmp_path / "other" / "work").mkdir(parents=True)
    write_artifact(
        tmp_path / "other" / "work" / "sentences.json", "sentences", [{"id": 0, "t0": 0.0, "t1": 1.0, "text": f"key {SECRET}"}]
    )
    _answers(monkeypatch, {"x": "clean"})
    assert _call(tmp_path, "rushes_review_pack")["ok"]
    assert _withheld(_call(tmp_path, "rushes_review_pack", out="other"), "sentence 0")


def test_a_check_that_fails_withholds(tmp_path, monkeypatch):
    take = _take(tmp_path, "a clean line")
    _answers(monkeypatch, {"x": "clean"})
    (take / "_rushes" / "talking-head" / "work" / "sentences.json").write_text(f'{{"{SECRET}')
    assert _withheld(_call(tmp_path, "rushes_run"), "could not run")


def test_tools_without_a_take_need_none(tmp_path):
    calls = {"rushes_styles": {"action": "list"}, "rushes_projects": {}}
    calls |= dict.fromkeys(("rushes_contract", "rushes_stages", "rushes_doctor", "rushes_devices"), {})
    calls |= dict.fromkeys(("rushes_profile_show", "rushes_profile_validate"), {})
    assert set(calls) == (gate.NO_TAKE | gate.NAMES) - {
        "rushes_style_new",
        "rushes_style_change",
        "rushes_style_from_video",
        "rushes_style_get",
    }  # these write
    for tool, args in calls.items():
        env = tools.call_tool(tool, args, root=tmp_path)
        assert env["ok"], env["error"]


def test_a_private_name_in_the_list_of_projects_withholds_it(tmp_path):
    (tmp_path / "call 415 555 0133").mkdir()
    (tmp_path / "call 415 555 0133" / "a.mp4").write_bytes(b"x")
    assert _withheld(tools.call_tool("rushes_projects", {}, root=tmp_path), "personal data")


def _board_words(take: Path, *texts: str) -> None:
    work = take / "_rushes" / "talking-head" / "work" / "storyboard" / "work"
    work.mkdir(parents=True)
    sents = [{"id": i, "t0": 2.0 * i, "t1": 2.0 * i + 1.5, "text": t} for i, t in enumerate(texts)]
    write_artifact(work / "sentences.json", "sentences", sents)


def test_a_storyboard_is_checked_against_its_own_transcript(tmp_path, monkeypatch):
    """Before the first run only the storyboard has heard the recording."""
    take = _take(tmp_path)
    _answers(monkeypatch, {"parts": [{"text": "a clean line"}]})
    assert _withheld(_call(tmp_path, "rushes_storyboard"), "unchecked")
    _board_words(take, "a clean line")
    assert _call(tmp_path, "rushes_storyboard")["ok"]


@pytest.mark.parametrize("run", [("a clean line",), ()])
def test_a_secret_only_the_storyboard_heard_withholds_every_result(tmp_path, monkeypatch, run):
    _board_words(_take(tmp_path, *run), f"the key is {SECRET}")
    _answers(monkeypatch, {"x": "clean"})
    for tool in ("rushes_storyboard", "rushes_run", "rushes_project"):
        assert _withheld(_call(tmp_path, tool), "sentence 0 (aws-access-key)")


class _Reads:
    """An OCR engine that finds the text a test put in the file."""

    def __call__(self, path: str):
        from types import SimpleNamespace

        return SimpleNamespace(txts=[Path(path).read_text()], boxes=None)


def test_a_picture_needs_leave_a_transcript_and_clean_text(tmp_path, monkeypatch):
    from rushes.stages import scan

    take, clean, secret = _take(tmp_path), tmp_path / "a.jpg", tmp_path / "b.jpg"
    clean.write_text("a sign")
    secret.write_text(f"key {SECRET}")
    args = {"take": str(take)}
    monkeypatch.delenv(gate.PICTURES_ENV, raising=False)
    assert "has not allowed" in gate.pictures_refusal(args, [clean])
    monkeypatch.setenv(gate.PICTURES_ENV, "1")
    assert "no transcript" in gate.pictures_refusal(args, [clean])
    _board_words(take, "a clean line")
    monkeypatch.setattr(scan, "_ocr_engine", lambda: None)
    assert "rushes[ocr]" in gate.pictures_refusal(args, [clean])
    monkeypatch.setattr(scan, "_ocr_engine", _Reads)
    assert gate.pictures_refusal(args, [clean]) is None
    why = gate.pictures_refusal(args, [clean, secret])
    assert "aws-access-key" in why and SECRET not in why
    box = {"rush": "main", "t0": 0.0, "t1": 1.0, "x": 0, "y": 0, "w": 0.5, "h": 0.5}
    (take / "edits.json").write_text(json.dumps({"redact": [box]}))
    assert "restricted" in gate.pictures_refusal(args, [clean])


def test_scan_words_are_neither_shown_nor_named(tmp_path, monkeypatch):
    """The user's own private words: not in a profile, not in a state table, not in a refusal."""
    user = tmp_path / "home" / ".config" / "rushes" / "profiles"
    user.mkdir(parents=True)
    (user / "mine.toml").write_text('extends = "talking-head"\n[scan]\nwords = ["bluebird"]\n')
    (tmp_path / "profiles").mkdir()  # a planted folder that drops the words is not the profile the check uses
    (tmp_path / "profiles" / "mine.toml").write_text('extends = "talking-head"\n')
    set_home(monkeypatch, tmp_path / "home")
    monkeypatch.chdir(tmp_path)
    take = _take(tmp_path)
    shown = tools.call_tool("rushes_profile_show", {"name": "mine"}, root=tmp_path)
    assert shown["ok"] and shown["data"]["scan"]["words"] == gate.HIDDEN and "bluebird" not in json.dumps(shown)
    status = _call(tmp_path, "rushes_status", profile="mine")
    assert "bluebird" not in json.dumps(status) and status["ok"], status["error"]
    work = take / "_rushes" / "mine" / "work"
    work.mkdir(parents=True)
    write_artifact(work / "sentences.json", "sentences", [{"id": 0, "t0": 0.0, "t1": 1.0, "text": "project Bluebird"}])
    env = _call(tmp_path, "rushes_status", profile="mine")
    assert _withheld(env, "sentence 0 (scan.words)") and "bluebird" not in json.dumps(env).lower()
    assert "RUSHES_AGENT_GUARD" not in os.environ


STYLE_TOOLS = {  # every call about a style that reads one
    "rushes_profile_show": [{}],
    "rushes_profile_validate": [{}],
    "rushes_styles": [{"action": "explain"}, {"action": "explain", "keys": ["scan"]}, {"action": "history"}, {"action": "list"}],
    "rushes_style_new": [{"extends": "HIDES"}],
    "rushes_style_change": [
        {"text": "tight cuts, hide the word bluebird no more"},
        {"text": "tight cuts", "save": True},
        {"settings": {"scan.words": "x"}},
        {"settings": {"cut.max_pause": 0.5}},
        {"restore": 1},
        {"restore": 99},
    ],
}


@pytest.mark.parametrize(
    "text",
    [
        '[scan]\nwords = ["bluebird"]\n',
        '[scan]\nwords = "bluebird"\n',
        "[scan]\nwords = bluebird\n",
        '[scan]\nwords = [["bluebird"]]\n',
        '[scan.words]\na = "bluebird"\n',
        'scan = "bluebird"\n',
        "[scan]\nbluebird = 1\n",
        'locks = ["bluebird"]\n[scan]\nwords = ["bluebird"]\n[brand_values]\nname = "Bluebird"\n[lint.proper]\nbluebird = "Bluebird"\n',
        'locks = ["scan.words", "cut.max_pause"]\n[scan]\nwords = ["bluebird"]\n',
    ],
)
def test_no_style_tool_says_a_hidden_word(tmp_path, monkeypatch, text):
    from .test_signoff import _styles

    folder = _styles(tmp_path, monkeypatch, HIDES=text, child=text)
    (folder / "child.toml").write_text('extends = "HIDES"\n')
    said = {}
    for tool, calls in STYLE_TOOLS.items():
        for n, args in enumerate(calls):
            for name in ("HIDES", "child"):
                own = {**args, "name": f"new{n}{name}" if tool == "rushes_style_new" else name}
                env = tools.call_tool(tool, own, root=tmp_path)
                text_ = json.dumps({**env, "data": _without(env["data"], args.get("text"))}).lower()
                assert "bluebird" not in text_, (tool, own, env)
                said[tool, n, name] = env
    if 'words = ["bluebird"]' in text:  # it is said that there are some
        rows = {r["key"]: r["value"] for r in said["rushes_styles", 0, "child"]["data"]}
        assert rows["scan.words"] == gate.HIDDEN and rows["scan.secrets"] is True


def _without(data, sent: str | None):
    """An answer without what the agent itself wrote in this call."""
    return (
        json.loads(json.dumps(data).replace(json.dumps(sent)[1:-1], "").replace("hide the word bluebird no more", ""))
        if sent
        else data
    )


def test_every_tool_about_styles_is_looked_at_for_hidden_words():
    about = {n for n in tools.TOOLS if n.startswith(("rushes_style", "rushes_profile"))}
    # what people share holds no such setting, and a comparison is about one video, which the check reads
    assert about - set(STYLE_TOOLS) == {"rushes_style_get", "rushes_style_match", "rushes_style_from_video"}  # the last: below


def test_a_style_from_a_video_says_no_hidden_word_of_the_style_it_extends(tmp_path, monkeypatch):
    from .test_signoff import _styles

    _styles(tmp_path, monkeypatch, HIDES='[scan]\nwords = ["bluebird"]\n')
    made = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc=s=320x180:r=12:d=3",
        "-pix_fmt",
        "yuv420p",
        str(tmp_path / "v.mp4"),
    ]
    subprocess.run(made, check=True)
    for extends, ok in (("HIDES", True), ("bluebird", False)):
        args = {"video": "v.mp4", "name": f"own-{extends}", "extends": extends}
        env = tools.call_tool("rushes_style_from_video", args, root=tmp_path)
        assert env["ok"] is ok, env
        assert ok is False or "bluebird" not in json.dumps(env).lower(), env


def test_a_word_hidden_in_one_style_of_a_recording_is_hidden_in_all(tmp_path, monkeypatch):
    """The agent uses a style of its own on a recording the person made a video of with their style."""
    from .test_signoff import _styles

    # an agent may not run this one, for its model; its words are private all the same
    _styles(tmp_path, monkeypatch, mine='[scan]\nwords = ["bluebird"]\n[llm]\nprovider = "openai"\nmodel = "m"\n')
    take = _take(tmp_path, "we named it project Bluebird")
    assert _call(tmp_path, "rushes_status")["ok"]
    (take / "_rushes" / "mine").mkdir()
    env = _call(tmp_path, "rushes_status")
    assert _withheld(env, "sentence 0 (scan.words)") and "bluebird" not in json.dumps(env).lower()
    (take / "_rushes" / ".trash").mkdir()  # an agent may put it there
    (take / "_rushes" / "mine").rename(take / "_rushes" / ".trash" / "mine~20260101T000000")
    assert _withheld(_call(tmp_path, "rushes_status"), "sentence 0 (scan.words)")


def test_a_project_whose_name_is_hidden_is_not_listed(tmp_path, monkeypatch):
    from .test_signoff import _styles

    _styles(tmp_path, monkeypatch, mine='[scan]\nwords = ["bluebird"]\n')
    for name in ("harbour", "blue-day", "Bluebird_2"):
        (tmp_path / name / "_rushes" / "talking-head").mkdir(parents=True)
    listed = lambda: tools.call_tool("rushes_projects", {}, root=tmp_path)  # noqa: E731
    assert len(listed()["data"]["takes"]) == 3
    (tmp_path / "harbour" / "_rushes" / "mine").mkdir()
    env = listed()
    assert [t["take"] for t in env["data"]["takes"]] == ["blue-day", "harbour"] and "1 project" in env["warnings"][0]
    assert "bluebird" not in json.dumps(env).lower()
    (tmp_path / "Bluebird_2" / "_rushes" / "mine").mkdir()
    named = tools.call_tool("rushes_projects", {}, root=tmp_path / "Bluebird_2")
    assert "bluebird" not in json.dumps(named).lower()
    monkeypatch.setattr(gate, "hidden_words", lambda *a: 1 / 0)
    assert _withheld(listed(), "could not run (ZeroDivisionError)")


def test_run_ids_are_not_read_as_phone_or_card_numbers_but_numbers_are():
    """A run id's time and a hex part that starts with digits read as a phone or card number (about 7.6% of random run
    ids): the gate withheld rushes_run results at random once a turn carried its run id (#747). A string that is
    exactly a run id is skipped."""
    from rushes import detect

    for rid, rule in (("20261221T060631-0741c7a8", "phone"), ("20261221T113146-07923986", "card-number")):
        assert [h["rule"] for h in detect.scan_text(rid, secrets=False)] == [rule]  # real run ids that trip a detector
    for rid in ("20261221T060631-0741c7a8", "20261221T113146-07923986", "20261221T152738-unknown"):
        text = gate.outgoing_text({"data": {"turn": {"run": rid}, "runs": [rid]}, "run": rid})
        assert rid not in text and not detect.scan_text(text, secrets=False)
    for text in ("call 415 555 0133", "4111111111111111", "run 20261221T060631-0741c7a8 by 415 555 0133"):
        assert text in gate.outgoing_text({"error": text})  # anything more than a bare run id is still read


def test_cache_keys_are_not_read_as_phone_numbers_but_numbers_are():
    digest = "a1037945926bcdef"
    assert digest not in gate.outgoing_text({"key": digest, "input": f"edl.json:cut:{digest}"})
    inputs = {"work/edl.json": f"edl.json:cut:{digest}", "work/other.json": digest}
    assert digest not in gate.outgoing_text({"inputs": inputs, "qa_inputs": digest})
    made_for = {"cut": digest, "storyboard/cut": digest, "scan": "call 555 123 4567"}  # only a whole digest is left out
    assert gate.outgoing_text({"made_for": made_for}).endswith("call 555 123 4567")
    assert digest not in gate.outgoing_text({"made_for": made_for})
    for text in ("4111111111111111", "call 415 555 0133", f"key={SECRET}"):
        assert text in gate.outgoing_text({"error": text})


def test_the_logs_of_a_tool_child_do_not_reach_the_servers_stderr(tmp_path, monkeypatch, capfd):
    """The agent program keeps its MCP server's stderr, and stage logs can quote the transcript."""
    env = json.dumps({"rushes_json": 1, "command": "stages", "ok": True, "data": {}, "error": None, "warnings": []})
    stand_in = fake_program(tmp_path, "child", f"import sys\nprint({'heard ' + SECRET!r}, file=sys.stderr)\nprint({env!r})\n")
    monkeypatch.setattr(tools.sys, "executable", str(stand_in))
    assert tools.call_tool("rushes_stages", {}, root=tmp_path)["ok"]
    out, err = capfd.readouterr()
    assert SECRET not in out + err


def _sample(root: Path, word: str | None = None) -> None:
    take = root / "take"
    take.mkdir()
    shutil.copy2(SAMPLE / "take.mp4", take)
    data = json.loads((SAMPLE / "transcript.json").read_text())
    if word:
        (data["words"] if isinstance(data, dict) else data)[3]["w"] = word
    (take / "transcript.json").write_text(json.dumps(data))


@needs_mcp
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_clean_take_works_end_to_end_with_the_fake_adapter(tmp_path):
    from rushes.agent.fake import FakeAgent

    _sample(tmp_path)
    args = {"take": "take", "hardware": "cpu"}
    from .test_mcp_guides import edit_reads

    script = [
        ("rushes_status", args),
        *edit_reads(),
        ("rushes_run", args | {"to": "ingest"}),
        ("rushes_run", args | {"to": "cut"}),
        ("rushes_status", args),
        ("rushes_review_pack", args),
    ]
    res = FakeAgent(script).run_session(cwd=tmp_path)
    assert res.ok, res.error
    envs = [e.data["envelope"] for e in res.events if e.kind == "tool_result"]
    assert len(envs) == len(script) and envs[-3]["data"]["stages"]["cut"] == "done" and envs[-1]["data"]["cuts"]


@needs_mcp
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_withheld_result_leaks_nothing_over_mcp_and_the_session_goes_on(tmp_path):
    import anyio
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    _sample(tmp_path, SECRET)
    got = []

    async def session(errlog) -> None:
        params = StdioServerParameters(command=sys.executable, args=["-m", "rushes", "mcp", "--root", str(tmp_path)])
        async with stdio_client(params, errlog=errlog) as (read, write), ClientSession(read, write) as s:
            await s.initialize()
            from .test_mcp_guides import edit_reads

            for tool, args in edit_reads():
                assert not (await s.call_tool(tool, args)).is_error
            for tool, args in (
                ("rushes_run", {"take": "take", "hardware": "cpu", "to": "cut"}),
                ("rushes_review_pack", {"take": "take", "hardware": "cpu"}),
                ("rushes_stages", {}),
            ):
                got.append(await s.call_tool(tool, args))

    with open(tmp_path / "stderr.log", "w") as errlog:
        anyio.run(session, errlog)
    run, pack, stages = got
    assert run.is_error and run.structured_content["data"] == {"withheld": True, "command_ok": True}
    assert pack.is_error and pack.structured_content["data"]["withheld"] and not stages.is_error
    assert SECRET in (tmp_path / "take" / "_rushes" / "talking-head" / "work" / "sentences.json").read_text()  # it ran
    seen = "".join(r.model_dump_json() for r in got) + (tmp_path / "stderr.log").read_text()
    assert SECRET not in seen


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_every_take_tool_reads_a_finished_clean_run(sample_run):
    """No false alarm on the long state table, the QA verdict or the review data of a real run."""
    root = sample_run.take.parent
    out = os.path.relpath(sample_run.out, root)
    for tool in ("rushes_status", "rushes_qa_result", "rushes_review", "rushes_review_pack"):
        env = tools.call_tool(tool, {"take": sample_run.take.name, "out": out}, root=root)
        assert env["ok"], (tool, env["error"])


def test_qa_tool_includes_failed_checks(tmp_path):
    take = _take(tmp_path, "A clean sentence.")
    out = take / "_rushes" / "talking-head" / "out"
    out.mkdir()
    (out / "qa.json").write_text(json.dumps({"pass": False, "failed": ["no_freeze"], "info": {"freeze_starts": [23]}}))
    result = _call(tmp_path, "rushes_qa_result")
    assert result["ok"], result
    (check,) = result["data"]["failed_checks"]
    assert check["id"] == "no_freeze" and check["time"] == 23 and "0:23" in check["sentence"]


@pytest.mark.parametrize("size", [16, 64])
def test_hex_user_text_is_scanned(size):
    value = "a1037945926bcdef" * (size // 16)
    assert value in gate.outgoing_text({"data": {"text": value}})
    assert value in gate.outgoing_text({"error": f"found {value} here"})


def test_failed_retranscription_with_old_sentences_is_withheld(tmp_path, monkeypatch):
    take = _take(tmp_path, "clean")
    run = take / "_rushes" / "talking-head"
    (run / "work" / "words.json").write_text("[]")
    (run / "state.json").write_text(json.dumps({"schema": 2, "stages": {"transcribe": {"status": "failed"}}}))
    _answers(monkeypatch, {"stages": {}})
    assert _withheld(_call(tmp_path, "rushes_status"), "transcribe did not finish")


def test_the_settings_a_sign_off_is_about_are_not_a_phone_number():
    """They stand in state.json, which rushes_status returns, as digests; now and then one reads like a number."""
    from rushes import agent_rights, detect

    odd = "a" * 20 + "4155550123" + "b" * 34
    state = {"stages": {"sfx": {}}}
    agent_rights.note_settings(state, "sfx", "done", "k", None, {"sound.sfx": "off"})
    said = {"stages": {"sfx": dict.fromkeys(state["stages"]["sfx"], odd)}, "made_with": dict.fromkeys(state["made_with"], odd)}
    for value, clean in ((said, True), ({"settings": "415-555-0123"}, False)):
        assert (not detect.scan_text(gate.outgoing_text({"data": value}), True, True, [])) is clean


def test_generated_ids_and_cache_keys_are_not_phone_numbers():
    from rushes.detect import scan_text

    digest = "a2125551234bcdef"
    made = {
        "cuts": [{"id": decision_key("cut", ["main", 0, 2800])}],
        "stages": {
            "cut": {"asked_key": digest, "edits": digest * 2, "inputs": {"work/sentences.json": f"sentences.json:{digest}"}}
        },
    }
    assert not scan_text(gate.outgoing_text({"data": made}))
    for text in ("cut:2125551234", "call 2125551234", f"sentences.json:{digest}"):
        assert "2125551234" in gate.outgoing_text({"data": {"text": text}})
    assert "2125551234" in gate.outgoing_text({"data": {"id": "call me: 2125551234"}})


@pytest.mark.parametrize("field", ["id", "ref", "decision", "decision_id", "decisions", "source", "near", "text"])
def test_tool_fields_cannot_exempt_decisions(tmp_path, monkeypatch, field):
    _take(tmp_path, "clean")
    for own in ("graphic:link-card:2025550100", "beat:2025550100", "sfx:024b265e41-2025550100"):
        _answers(monkeypatch, {field: own})
        assert _withheld(_call(tmp_path, "rushes_review_pack"), "phone")


def test_thread_cannot_exempt_tool_text(tmp_path, monkeypatch):
    take = _take(tmp_path, "clean")
    own = "graphic:link-card:2025550100"
    (take / "thread.json").write_text(json.dumps({"messages": [{"decision": own}]}))
    _answers(monkeypatch, {"text": f"call {own}"})
    assert _withheld(_call(tmp_path, "rushes_status"), "phone")


def test_feedback_near_an_unresolved_note_passes_the_gate(tmp_path, monkeypatch):
    from rushes import feedback, review_pack

    _take(tmp_path, "clean")
    pack = review_pack.pack({"fps": 25, "pieces": [{"src0": 0, "src1": 2.8, "out0": 0, "out1": 2.8}]})
    note = {"t": 0, "text": "Could this be dreamier?", "scope": "video"}
    result = feedback.apply(pack, {"notes": [note]}, {})
    assert result["for_agent"]["notes"][0]["near"] == [pack["cuts"][0]["id"]]
    _answers(monkeypatch, result)
    assert _call(tmp_path, "rushes_feedback_apply")["ok"]


def test_a_busy_project_is_said_while_its_words_are_unchecked(tmp_path, monkeypatch):
    work = _take(tmp_path) / "_rushes" / "talking-head" / "work"
    work.mkdir(parents=True)
    (work / "words.json").write_text("[]")  # a run is hearing them now
    busy = {"rushes_json": 1, "command": "run", "ok": False, "data": {}, "warnings": []}
    busy["error"] = {
        "kind": "locked",
        "message": "another rushes run (pid 7) holds it",
        "fix": "wait",
        "stage": None,
        "file": None,
    }
    monkeypatch.setattr(tools, "_run_child", lambda *a: busy)
    assert _call(tmp_path, "rushes_run")["error"]["kind"] == "locked"
    monkeypatch.setattr(tools, "_run_child", lambda *a: busy | {"error": busy["error"] | {"message": f"held {SECRET}"}})
    assert _withheld(_call(tmp_path, "rushes_run"))
    monkeypatch.setattr(tools, "_run_child", lambda *a: busy | {"data": {"text": "words"}})
    assert _withheld(_call(tmp_path, "rushes_run"), "did not finish")


def test_neither_arguments_nor_saved_feedback_exempt_tool_text(tmp_path, monkeypatch):
    take = _take(tmp_path, "Nothing private here.")
    sent = {"decisions": [{"id": "cut:4155550123", "action": "reject"}]}
    _answers(monkeypatch, {"said": "unknown decision id 'cut:4155550123'"}, ok=False)
    assert _withheld(_call(tmp_path, "rushes_feedback", **sent, action="save"), "phone")
    assert _withheld(_call(tmp_path, "rushes_feedback_apply"), "phone")  # nobody named it here
    (take / "feedback.json").write_text(json.dumps(sent))
    assert _withheld(_call(tmp_path, "rushes_feedback_apply"), "phone")
    _answers(monkeypatch, {"said": "call 415-555-0123"}, ok=False)
    assert _withheld(_call(tmp_path, "rushes_feedback", **sent, action="save"), "phone")


def test_a_change_of_large_words_is_not_a_phone_number():
    from rushes.detect import scan_text

    part = decision_key("beat", ["main", 0, 2800])
    for name in (f"beats/{part}/type@2400", f"{part}/type@2400"):
        assert not scan_text(gate.outgoing_text({"data": {"entry": name, name: 1}}), True, True, [])
    assert scan_text(gate.outgoing_text({"data": {"entry": "beats/beat:8437217701/type@415-555-0132"}}), True, True, [])


def test_a_hash_in_state_json_is_not_a_phone_number(tmp_path, monkeypatch):
    """The hash that held back a clean run (#1022), where state.json has it; a phone number beside it still counts."""
    from rushes.detect import scan_text

    digest = "5c7964702545133f"
    assert scan_text(digest, True, True, []), "it must read as a phone number, or this proves nothing"
    _take(tmp_path, "A clean sentence.")

    def status(**record) -> dict:
        _answers(monkeypatch, {"stages": {"scan": {"status": "done", **record}}})
        return _call(tmp_path, "rushes_status")

    for field in ("asked_key", "key", "planned_key"):
        env = status(**{field: digest})
        assert env["ok"] and env["data"]["stages"]["scan"][field] == digest, (field, env["error"])
        _withheld(status(**{field: "call 212-555-1234"}), "personal data")
    for field in ("note", "error", "asked", "message"):
        _withheld(status(asked_key=digest, **{field: "call 212-555-1234"}), "personal data")
        _withheld(status(**{field: digest}), "personal data")


def test_a_step_key_never_reads_as_a_card_number(tmp_path, monkeypatch):
    """This key came out of a real run: sixteen digits that pass the check of a card number. The gate withheld the whole
    status for it, as it must for a card number, so Rushes makes no such key."""
    from rushes import cache, pipeline, util
    from rushes.detect import scan_text

    card = "1382853678743491"
    assert scan_text(card, True, True, []), "it must read as a card number, or this proves nothing"

    class Digest:
        def __init__(self, *_a):
            pass

        def update(self, _more):
            pass

        def hexdigest(self):
            return card + "b7" * 24

    monkeypatch.setattr(cache, "code_fingerprint", lambda _m: "code")
    with monkeypatch.context() as m:
        m.setattr("hashlib.sha256", Digest)
        (tmp_path / "work").mkdir()
        (tmp_path / "work/edl.json").write_text("{}")
        made = [
            cache.stage_key("cut", 1, "rushes.stages.cut", None, None, {}, []),
            pipeline.asked_rev([]),
            util.vhash({}),
            util.fhash([tmp_path / "work/edl.json"]),
        ]
    assert made == ["382853678743491b"] * 4
    assert util.short_hash("ab" * 32) == "ab" * 8  # every other key stays as it was
    _take(tmp_path, "A clean sentence.")
    for key, clean in ((made[0], True), (card, False)):
        _answers(monkeypatch, {"stages": {"scan": {"status": "done", "key": key, "inputs": {"edl.json": f"edl.json:cut:{key}"}}}})
        env = _call(tmp_path, "rushes_status")
        assert env["ok"] is clean, env["error"]


def test_the_name_of_a_storyboard_change_is_not_a_phone_number():
    from rushes.detect import scan_text

    part = decision_key("beat", ["main", 0, 2800])
    env = {
        "data": {
            "entries": {f"beats/{part}/keep": {"keep": False}},
            "undone": [f"beats/{part}/start", part],
            "to": {"entry": f"order/{part}"},
        }
    }
    assert not scan_text(gate.outgoing_text(env), True, True, [])
    for said in ("call beat:8437217701", "beats/8437217701/keep", "phone:8437217701"):
        assert scan_text(gate.outgoing_text({"data": {"text": said}}), True, True, []), said


def test_no_name_rushes_makes_reads_as_personal_data():
    """Every place a whole video over MCP put such a name in an answer, with the unlucky names."""
    from rushes.detect import scan_text

    cut, digest = decision_key("cut", ["main", 0, 2800]), "a2125551234bcdef"
    env = {
        "turn": {"decisions": [cut, f"caption:{cut[4:]}-2"]},
        "changes": [{"source": cut}],
        "options": [{"id": f"drop:beat:{cut[4:]}"}, {"id": decision_key("cut", ["main", 0, 2800], 12)}],
        "applied": [{"entry": digest, "id": cut}],
        "ops": [digest * 2],
        "history": [digest * 2],
        "listed": [{"op": digest * 2, "say": "Left out a part"}],  # the history as rushes edits lists it
        "undo": digest * 2,
        "redo": digest * 2,
        "conflicts": [{"id": cut, "message": f"{cut}: changed since you reviewed it"}],
    }
    assert not scan_text(gate.outgoing_text({"data": env}), True, True, [])
    for field in ("source", "decisions", "entry", "ops", "history", "op", "undo", "text"):
        for said in ("212-555-1234", "call 2125551234", "2125551234"):
            for value in (said, [said], [{"text": said}]):
                assert scan_text(gate.outgoing_text({"data": {field: value}}), True, True, []), (field, value)
    assert scan_text(gate.outgoing_text({"data": {"notes": ["cut:2125551234"]}}), True, True, [])


def test_thumbnail_digest_is_exempt_only_in_the_run_file_index():
    digest = "a1037945926bcdef" * 4
    path = f"work/thumbs/candidate-1/generated/none/{digest}.png.json"
    assert digest not in gate.outgoing_text({"files": {path: {"stage": "thumbnails"}}})
    assert path in gate.outgoing_text({"text": path})


def test_qa_result_on_a_realistic_run_is_not_withheld(tmp_path):
    from .test_feedback import _synthetic_run

    take, run, _pack = _synthetic_run(tmp_path)
    (run / "out").mkdir(exist_ok=True)
    (run / "out" / "qa.json").write_text(json.dumps({"pass": False, "failed": ["true_peak"]}))
    env = tools.call_tool("rushes_qa_result", {"take": take.name, "out": run.name}, root=tmp_path)
    assert env["ok"] is True and env["data"]["failed"] == ["true_peak"], env
    assert not env["data"].get("withheld")


def test_what_a_library_says_of_its_pictures_is_not_of_the_take(tmp_path, monkeypatch):
    _take(tmp_path, "a clean line")
    row = {"id": "1234567890123456", "page": "https://example.org/details/+1-202-555-0143"}
    _answers(monkeypatch, {"words": "glacier", "results": [row]})
    assert _call(tmp_path, "rushes_footage")["data"]["results"] == [row]
    _answers(monkeypatch, {"text": f"the key is {SECRET}", "results": [row]})
    assert _withheld(_call(tmp_path, "rushes_footage"), "aws-access-key")
