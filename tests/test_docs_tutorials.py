"""The tutorials work word for word: every command of docs/tutorials/ runs as printed, in order, in an empty folder.

A ``text`` block is what the command above it prints. "..." stands for lines, or for a part of a line, left out there.
"""

import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import SMALL_VIDEO, has_ffmpeg

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("docs_check", ROOT / "scripts" / "docs_check.py")
dc = sys.modules["docs_check"] = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dc)
TUTORIALS = sorted(p for p in (ROOT / "docs/tutorials").glob("*.md") if p.name != "README.md")


def shows(printed: str, shown: str) -> str | None:
    """The first shown line that the command did not print, in this order; None when all are there."""
    lines = [x.rstrip() for x in printed.splitlines()]
    at, gap = 0, True  # `printed` may hold the output of earlier commands of the same block
    for want in (x.rstrip() for x in shown.splitlines()):
        if want == "...":
            gap = True
            continue
        form = re.compile(".*".join(re.escape(part.strip()) if "..." in want else re.escape(part) for part in want.split("...")))
        hit = next((i for i in range(at, len(lines) if gap else min(at + 1, len(lines))) if form.fullmatch(lines[i])), None)
        if hit is None:
            return want
        at, gap = hit + 1, False
    return None


def walk(page: Path, home: Path, pack: Path) -> None:
    """Run the page's commands in ``home`` and compare what it says they print."""
    tools = home.parent / "bin"
    tools.mkdir()
    exe = tools / "rushes"  # the code of this checkout, whatever is installed
    exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m rushes "$@"\n')
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    # Run every command as printed. Only the output sizes differ in this user's profile.
    profiles = home.parent / "sizes"
    profiles.mkdir()
    (profiles / "talking-head.toml").write_text(
        'extends = "builtin:talking-head"\n'
        + "".join(f"[{part}]\nwidth = {w}\nheight = {h}\n" for part, (w, h) in SMALL_VIDEO.items())
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("RUSHES_")}
    env |= {
        "PATH": f"{tools}{os.pathsep}{env['PATH']}",
        "HOME": str(home.parent / "user"),
        "XDG_CONFIG_HOME": str(home.parent / "user/config"),
        "XDG_CACHE_HOME": str(home.parent / "user/cache"),
        "RUSHES_CACHE": str(pack.parent.parent),  # this test's copy of the built-in sounds
        "RUSHES_MODELS": str(home.parent / "user/models"),
        "RUSHES_PROFILE_PATH": str(profiles),
        "PYTHONPATH": str(ROOT / "src"),
    }
    (home.parent / "user").mkdir()
    printed = ""
    for block in dc.parse(page.name, page.read_text("utf-8")).blocks:
        where = f"{page.relative_to(ROOT)}:{block.line}"
        if block.lang == "bash":
            r = subprocess.run(
                ["bash", "-euo", "pipefail", "-c", block.text], cwd=home, env=env, capture_output=True, text=True, timeout=900
            )
            assert r.returncode == 0, f"{where} ended with {r.returncode}:\n{block.text}\n{r.stdout[-2000:]}\n{r.stderr[-4000:]}"
            printed = r.stdout
        elif block.lang == "text":
            missing = shows(printed, block.text)
            assert missing is None, f"{where}: not printed: {missing}\n--- printed:\n{printed}"
        else:
            pytest.fail(f"{where}: a {block.lang or 'plain'} block: a tutorial has commands (bash) and what they print (text)")


def edl(run: Path) -> dict:
    return json.loads((run / "work/edl.json").read_text())


def test_every_tutorial_is_walked():
    assert {p.name for p in TUTORIALS} == {"first-video.md", "your-own-style.md"}, "write a test for the new tutorial"


def test_shown_output_is_compared():
    assert shows("a\nb\nc\nd", "a\nb\n...\nd") is None
    assert shows("a\nb\nc\nd", "a\nc") == "c"  # a line is missing between them, and the page does not say so
    assert shows("a\nb", "b\na") == "a"
    assert shows("key   1   from x.toml", "key ... x.toml") is None
    assert shows("", "a") == "a"


@pytest.mark.e2e
@pytest.mark.skipif(
    not has_ffmpeg() or not shutil.which("bash") or os.name == "nt",  # bash there can be the empty one of Windows
    reason="needs ffmpeg and the bash of Linux or macOS",
)
def test_first_video(tmp_path, subprocess_sounds):
    home = tmp_path / "work"
    home.mkdir()
    page = ROOT / "docs/tutorials/first-video.md"
    walk(page, home, subprocess_sounds)
    text = page.read_text("utf-8")
    run = home / "first-video/_rushes/talking-head"
    # What the page says in words: the sentences left out (before the reader takes 8 out as well), and the length.
    said = {int(n) for n in re.findall(r"^- (\d+) is ", text, re.M)}
    now = edl(run)
    assert said | {8} == set(now["cut_sentences"]) and 8 not in said
    made = json.loads((run / "out/master.json").read_text())  # the draft of the last step has a cut of its own
    assert 26.5 < made["runtime"] < 27.5  # "about 27 seconds long"
    assert json.loads((run / "out/qa.json").read_text())["pass"] is True
    assert json.loads((run / "out/meta.json").read_text())["status"]["privacyStatus"] == "private"
    for name in re.findall(r"^\| (`[^|]+) \|", text, re.M):
        for f in re.findall(r"`([^`]+)`", name):
            assert (run / "out" / f).is_file(), f"{f} is in the page's table and not in out/"
    assert (run / "out/review/review.md").is_file()


@pytest.mark.e2e
@pytest.mark.skipif(
    not has_ffmpeg() or not shutil.which("bash") or os.name == "nt",  # bash there can be the empty one of Windows
    reason="needs ffmpeg and the bash of Linux or macOS",
)
def test_your_own_style(tmp_path, subprocess_sounds):
    home = tmp_path / "work"
    home.mkdir()
    walk(ROOT / "docs/tutorials/your-own-style.md", home, subprocess_sounds)
    usual, mine = (home / "style-test/_rushes" / name for name in ("talking-head", "my-style"))
    assert (usual / "work/draft/draft.mp4").is_file() and (mine / "work/draft/draft.mp4").is_file()
    assert 2.5 < edl(usual)["runtime"] - edl(mine)["runtime"] < 3.5  # "about three seconds shorter"
    assert max(p["s"] for p in edl(mine)["pauses"]) <= 0.5  # "no pause is longer than half a second"
    cues = [(run / "work/draft/captions.srt").read_text("utf-8").count("-->") for run in (usual, mine)]
    assert cues[1] > cues[0]  # "its captions change more often"
    assert (mine / "out/master.mp4").is_file()
