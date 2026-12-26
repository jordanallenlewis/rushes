"""The connected agent as the director of a video without a recording (#904): it writes, Rushes checks, the person keeps the say."""

import json
import os
import sys

import pytest

from rushes.agent import gate, tools
from rushes.contract import RushesError

from .conftest import has_ffmpeg
from .test_agent import needs_mcp
from .test_mcp_session import Client

SCRIPT = {
    "title": "Rain for the garden",
    "lines": [
        {
            "say": "Rain falls on the roof.",
            "why": "where it begins",
            "picture": {"kind": "drawn", "show": [{"icon": "house", "at": "roof"}]},
        },
        {"say": "It runs into a barrel, and nobody pays for it."},
        {"say": "And the garden drinks it all summer."},
    ],
}


def test_the_script_goes_in_as_it_is_and_never_as_an_option(tmp_path):
    args = {"take": "rain", "action": "new", "idea": "--script=/etc/passwd", "script": SCRIPT}
    argv = tools.argv_for("rushes_idea", args, tmp_path)
    assert "--idea=--script=/etc/passwd" in argv and "--script=-" in argv and "--level=guided" in argv
    assert json.loads(tools.TOOLS["rushes_idea"].stdin(args)) == SCRIPT


def test_no_file_outside_the_session(tmp_path):
    (tmp_path / "s").mkdir()
    for take, file in (("../x", "a.wav"), ("rain", "../a.wav"), ("rain", "/etc/hostname")):
        with pytest.raises(RushesError):
            tools.argv_for(
                "rushes_idea",
                {"take": take, "action": "change", "changes": [{"do": "record", "line": 1, "file": file}]},
                tmp_path / "s",
            )


def test_the_privacy_check_looks_at_the_style_the_command_works_with(tmp_path):
    assert tools.checked_args("rushes_idea", {"take": "rain", "action": "show"}, tmp_path)["profile"] == "idea"
    assert "rushes_idea" in gate.STATE_TOOLS


def test_the_guides_come_first():
    assert (
        tools.required_guide("rushes_idea", {"action": "new"})
        == tools.required_guide("rushes_idea", {"action": "change"})
        == "storyboard"
    )
    assert tools.required_guide("rushes_idea", {"action": "show"}) is None


async def _direct(call: Client) -> None:
    rain = {"take": "rain"}
    await call.read("storyboard")
    lie = {**SCRIPT, "lines": [*SCRIPT["lines"], {"say": "That is 500 litres a day."}]}
    no = await call("rushes_idea", fails=True, action="new", idea="How rain keeps a garden alive", script=lie, **rain)
    assert "500" in no["error"]["message"]
    assert (no["next"][0]["tool"], no["next"][0]["args"]["action"]) == ("rushes_idea", "change")
    fix = [{"do": "say", "line": 4, "text": "That is 500 litres a day.", "source": "the weather station's year book, page 12"}]
    assert (await call("rushes_idea", action="change", changes=fix, **rain))["ready"]
    made = await call.job("rushes_idea", action="make", **rain)
    assert made["ok"], made["error"]
    board = await call("rushes_storyboard", profile="idea", **rain)
    assert [p["text"] for p in board["parts"]] == [ln["say"] for ln in lie["lines"]] and "year book" in board["parts"][3]["why"]
    no = await call("rushes_idea", fails=True, action="film", **rain)
    assert "waiting for your approval" in no["error"]["message"]
    show = await call("rushes_project", action="show", profile="idea", **rain)
    assert show["asks_first"] and show["agent_may_sign"]  # the agent began it, and nobody asked to keep the say
    board = await call("rushes_storyboard", profile="idea", **rain)
    await call("rushes_storyboard_approve", profile="idea", seen=board["approval"]["seen"], **rain)
    show = await call("rushes_project", action="show", profile="idea", **rain)
    assert (show["storyboard"]["state"], show["storyboard"]["by"], show["step"]) == ("approved", "agent", "run")


@needs_mcp
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg and ffprobe")
def test_an_agent_directs_over_the_connection(tmp_path):
    import anyio
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    (tmp_path / "ses").mkdir()
    env = {
        **os.environ,
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "home/.config"),
        "RUSHES_AGENT_DETECT": "0",
    }
    params = StdioServerParameters(command=sys.executable, args=["-m", "rushes", "mcp", "--root", str(tmp_path / "ses")], env=env)

    async def main() -> None:
        with anyio.fail_after(240):
            async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                await _direct(Client(session))

    anyio.run(main)


def test_every_answer_leads_from_the_sentence_to_the_film(tmp_path, monkeypatch):
    """An agent that has only the tools finds its way by ``next``."""
    from rushes import project_desk
    from rushes.agent import next_step
    from rushes.contract import envelope
    from rushes.idea import film, script
    from rushes.storyboard import approve

    from .idea_help import profile

    prof = profile(tmp_path)
    monkeypatch.setattr("rushes.profiles.load", lambda name, *a, **k: prof)
    root = tmp_path / "ses"
    take, run, rain = root / "rain", root / "rain" / "_rushes" / "idea", {"take": "rain"}
    root.mkdir()
    guide = next_step.Guide(root, next_step.Memory(), lambda task: None, list)

    def then(action, data, tool="rushes_idea", **args):
        s = guide.after(tool, {**rain, **({"action": action} if action else {}), **args}, envelope("idea", True, data))
        assert not guide.memory.broken
        return s[0]["tool"], s[0]["args"].get("action"), s[0]["args"].get("profile")

    begin = guide.after("rushes_projects", {}, envelope("project list", True, {"takes": []}))
    assert ["idea", "script"] in [s.get("fill") for s in begin]
    take.mkdir()
    script.save(take, script.new("Rain", lines=[{"say": "Rain falls down here."}, {"say": "It runs into a barrel."}]))
    seen = lambda: {"script": script.view(script.load(take), take, "en")}  # noqa: E731
    assert then("new", {"script": {"ready": False}}) == ("rushes_idea", "change", "idea")
    assert then("new", seen()) == ("rushes_idea", "make", "idea")
    film.board(take, run, prof)
    assert then("make", seen()) == ("rushes_storyboard", None, "idea")
    approve.approve(take, run, "idea", profile=prof)
    assert then(None, {}, "rushes_storyboard_approve", profile="idea", seen="0123abcd") == ("rushes_idea", "film", "idea")
    assert then("show", {}, "rushes_project") == ("rushes_idea", "film", "idea")  # also where the style was not named
    assert then("film", {"film": {"video": "x"}}) == ("rushes_qa_result", None, "idea")
    script.change(doc := script.load(take), [{"do": "say", "line": 1, "text": "Snow falls down here."}])
    script.save(take, doc)
    assert then("change", script.view(doc, take, "en")) == ("rushes_idea", "make", "idea")
    assert "script" in project_desk.show(take, prof, run)["next"]
