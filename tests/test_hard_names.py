"""File and folder names as they come from cameras, chats, old disks and other languages."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes.artifacts import read_artifact
from rushes.cli import call
from rushes.contract import RushesError, name_error
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.stages.ingest import ingest

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
old_names = pytest.mark.skipif(sys.platform != "linux", reason="only Linux keeps such names")


@pytest.fixture(scope="module")
def video(tmp_path_factory) -> Path:
    f = tmp_path_factory.mktemp("video") / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=2", "-f", "lavfi", "-i",
                    "sine=300:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", f], check=True)  # fmt: skip
    return f


def _taken(video: Path, take: Path, name: str) -> Path:
    take.mkdir(parents=True, exist_ok=True)
    shutil.copy(video, take / name)
    ctx = Ctx(take=take, outdir=take / "_rushes" / "p", profile=load("talking-head", hardware="cpu"))
    ctx.stage = "ingest"
    ingest(ctx)
    return Path(read_artifact(ctx.w("ingest.json"), "ingest")["main"])


NAMES = ["it's a \"take\"", "two\nlines", "\U0001f3ac caf\u00e9 \u65e5\u672c", "100% %d %05d", "take:2, [x];y=1", "-i", "  spaces  ",
         "$HOME `id`", "take*?[1]", "a\\b", "cafe\u0301", "\u202eevil", "\r", "~", "file:x", "concat:a|b", "#1", "&amp;<b>"]  # fmt: skip


@pytest.mark.skipif(sys.platform == "win32", reason="Windows allows few of these names")
@pytest.mark.parametrize("name", NAMES)
def test_every_name_a_disk_can_hold_is_read(tmp_path, video, name):
    assert _taken(video, tmp_path / f"folder {name}", f"{name}.mp4").name == f"{name}.mp4"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows allows few of these names")
@settings(deadline=None, max_examples=15)
@given(name=st.text(st.characters(exclude_characters="/\0", exclude_categories=["Cs"]), min_size=1, max_size=40))
def test_any_name_is_read(tmp_path_factory, video, name):
    assert _taken(video, tmp_path_factory.mktemp("any"), f"{name}.mp4").is_file()


def _old(folder: Path) -> Path:
    return Path(os.fsdecode(os.fsencode(folder) + b"/caf\xe9"))


@old_names
def test_a_file_name_in_an_old_encoding_is_named_in_plain_words(tmp_path, video):
    with pytest.raises(RushesError, match="caf\\?.mp4 is written in an old text encoding") as e:
        _taken(video, tmp_path / "take", _old(tmp_path).name + ".mp4")
    assert e.value.kind == "usage" and "new name" in e.value.fix


@old_names
@pytest.mark.parametrize("command", ["run", "draft", "review", "status"])
def test_a_folder_name_in_an_old_encoding_is_named_in_plain_words(tmp_path, video, command):
    take = _old(tmp_path)
    take.mkdir()
    shutil.copy(video, take / "take.mp4")
    env, _ = call([command, str(take)])
    assert env["ok"] or env["error"]["kind"] != "internal", env["error"]


def test_only_such_a_name_is_an_error():
    assert name_error("/a/caf\u00e9 \U0001f3ac.mp4") is None


@pytest.mark.skipif(sys.platform == "win32", reason="Windows allows few of these names")
def test_clips_with_every_kind_of_name_are_joined(tmp_path, video):
    take = tmp_path / "two\nlines"
    take.mkdir()
    names = ["clip1 it's.mp4", "clip2\nx.mp4", "clip3 %d \U0001f3ac.mp4", "clip4 \\ 'a' .mp4"]
    for name in names:
        shutil.copy(video, take / name)
    ctx = Ctx(take=take, outdir=take / "_rushes" / "p", profile=load("talking-head", hardware="cpu"))
    ctx.profile.values["ingest.clips"] = "clip*"
    ctx.stage = "ingest"
    ingest(ctx)
    info = read_artifact(ctx.w("ingest.json"), "ingest")
    assert [c["file"] for c in info["clips"]] == names
    assert info["duration"] == pytest.approx(8.0, abs=0.3)
