"""An agent that knows only what the server tells it makes the example into a signed-off video, and then a second version
(#1033). The client is ``tests/mcp_stranger.py``; what is checked here is what is on the disk afterwards."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from rushes import media
from rushes.signoff import GROUPS

from .conftest import has_ffmpeg
from .mcp_stranger import Stranger, connect
from .test_agent import needs_mcp


def test_the_client_knows_no_tool():
    """Otherwise it would prove nothing."""
    text = Path(__file__).with_name("mcp_stranger.py").read_text(encoding="utf-8")
    assert not re.findall(r"rushes_[a-z]+", text)


@pytest.mark.e2e
@needs_mcp
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_stranger_makes_the_example_into_a_signed_off_video_and_a_second_version(tmp_path):
    root = tmp_path / "videos"
    root.mkdir()
    wishes = iter(["take out the word sample at 0:01", None])
    asked: list[str] = []

    def person(question: str) -> str | None:
        asked.append(question)
        return next(wishes)

    log: list[dict] = []

    async def talk(session) -> None:
        client = Stranger(session, person, likes="sample recording")
        log.append(client.log)
        await client.go(await client.meet())

    connect(root, tmp_path / "home", talk, "--pictures")

    (take,) = [p for p in root.iterdir() if p.is_dir()]
    run = take / "_rushes" / "talking-head"
    assert [q.startswith("The video is ready") for q in asked] == [True, True]
    assert json.loads((run / "out/qa.json").read_text())["pass"] is True
    signed = json.loads((run / "signoff.json").read_text())
    assert {g: s["by"] for g, s in signed["signoffs"].items()} == {"cut": "agent", "look": "agent", "package": "agent"}
    assert len(signed["history"]) == 6  # three for each version
    assert json.loads((run / "storyboard.json").read_text())["by"] == "agent"

    calls = [(r["tool"], r["args"]) for r in log[0]]
    assert all(r["env"]["ok"] for r in log[0]), [r for r in log[0] if not r["env"]["ok"]]
    answers = [a["changes"] for t, a in calls if t == "rushes_storyboard_edit"]
    assert answers and {c["do"] for c in answers[0]} == {"answer"}  # it read the open questions and answered them
    boards = [r["env"]["data"]["questions"] for r in log[0] if r["tool"] == "rushes_storyboard"]
    assert boards[0] and not boards[-1]
    notes = {signed["signoffs"][g]["note"] for g in ("look", "package")}
    drafts = [r["pictures"] for r in log[0] if r["tool"] == "rushes_look" and r["args"].get("of") == "draft"]
    assert all(drafts) or all("saw no picture" in n for n in notes)  # what it could not see it does not claim
    lengths = [media.format_duration(media.probe(f), f) for f in (run / f"versions/{n}/out/master.mp4" for n in (1, 2))]
    assert lengths[0] > 20 and 0.2 < lengths[0] - lengths[1] < 2  # one word shorter
    looks = [a.get("of") for t, a in calls if t == "rushes_look"]
    assert looks.count("draft") == 4 and "video" in looks  # both times: before it signed the cut, and before the other two
    # each version the same way: a run stops after the cut, a draft, the cut signed, a run, a draft, the look, the package, a run
    run_of = lambda a: a.get("tier", "run")  # noqa: E731
    steps = [run_of(a) if t == "rushes_run" else a["action"] for t, a in calls if t in ("rushes_run", "rushes_signoff")]
    assert steps == ["run", "draft", "cut", "run", "draft", "look", "package", "run"] * 2
    ends = [r["env"]["data"]["result"]["data"] for r in log[0] if (r["env"]["data"].get("result") or {}).get("command") == "run"]
    first = next(d["stages"] for d in ends if d.get("waits_for"))
    assert {n for n, state in first.items() if state == "done"} == set(GROUPS["cut"]), "nothing worked after the cut"
    assert [d["group"] for d in ends if d.get("waits_for")] == ["cut", "look"] * 2
    srt = [(run / f"versions/{n}/out/captions.srt").read_text().lower().splitlines() for n in (1, 2)]
    said = [" ".join(line for line in text if line and "-->" not in line and not line.isdigit()) for text in srt]
    assert "short sample take" in said[0] and "short sample take" not in said[1] and "short take" in said[1]
    assert len(list((run / "versions").glob("[0-9]*"))) == 2
