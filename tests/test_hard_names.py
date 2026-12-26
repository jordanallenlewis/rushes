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


CAMERA_NAMES = ["clip (1).mp4", "it's.mp4", "caf\u00e9.mov", "\u65e5\u672c.mkv", "\u05e9\u05dc\u05d5\u05dd.mp4", "\U0001f3ac take.mp4",
                "Take, final & best #2 100%.mp4", "[HD] a+b=c.webm", "Screen Recording 2026-12-25 at 10.30.15\u202fPM.mov",
                "\u200eVideo 2026-12-25 at 10.30.15.mp4", "\u200f\u05e9\u05dc\u05d5\u05dd.mp4", "\U0001f1e9\U0001f1ea trip.mp4",
                "\U0001f3f4\U000e0067\U000e0062\U000e0073\U000e0063\U000e0074\U000e007f hills.mp4"]  # fmt: skip


@pytest.fixture
def studio(tmp_path, monkeypatch):
    pytest.importorskip("starlette")
    from .test_serve_api import make_client

    monkeypatch.setenv("RUSHES_CONFIG_DIR", str(tmp_path / "cfg"))
    (tmp_path / "root" / "take1").mkdir(parents=True)
    return make_client(tmp_path / "root")


@pytest.mark.parametrize("name", CAMERA_NAMES)
def test_the_studio_takes_and_plays_a_recording_under_its_own_name(tmp_path, studio, video, name):
    from urllib.parse import quote

    from .test_serve_api import AUTH

    url, data = f"/api/takes/take1/upload/{quote(name, safe='')}", video.read_bytes()
    half = len(data) // 2
    for a, b, status in ((0, half, 202), (half, len(data), 201)):  # in two parts, as over a bad connection
        part = {**AUTH, "Content-Range": f"bytes {a}-{b - 1}/{len(data)}"}
        assert studio.put(url, content=data[a:b], headers=part).status_code == status
    assert (tmp_path / "root" / "take1" / name).read_bytes() == data
    files = studio.get("/api/takes/take1/files", headers=AUTH).json()["data"]["files"]
    assert [f["name"] for f in files] == [name]
    assert studio.get("/api/takes", headers=AUTH).json()["data"][0]["videos"] == [name]
    seen = studio.get(f"/media/take1/source/{quote(name, safe='')}", headers=AUTH)
    assert seen.status_code == 200 and seen.content == data


@pytest.mark.parametrize(
    "name",
    ["a:b.mp4", "a*.mp4", "a?.mp4", 'a"b.mp4', "a|b.mp4", "a<b>.mp4", "a\nb.mp4", "a\u202eb.mp4", "a\u200bb.mp4", "x" * 300 + ".mp4", "nul.mp4",
     "\udce9.mp4", ".a.mp4", "-a.mp4", "a.mp4 ", "a/b.mp4", "a\\b.mp4", ""],
)  # fmt: skip
def test_a_name_some_computer_cannot_store_is_refused(name):
    from rushes.serve.guard import media_name_ok

    assert not media_name_ok(name)


@given(name=st.text(max_size=300))
def test_a_name_that_is_taken_is_one_plain_part_of_a_path(name):
    from rushes.serve.guard import media_name_ok

    if media_name_ok(name):
        assert Path(name).name == name and name not in (".", "..") and len(os.fsencode(name)) <= 200
        assert not any(c < " " or "\x7f" <= c <= "\x9f" or "\u202a" <= c <= "\u202e" or "\u2066" <= c <= "\u2069" for c in name)


def test_a_refused_upload_says_what_is_wrong(studio):
    from .test_serve_api import AUTH

    why = lambda n: studio.put(f"/api/takes/take1/upload/{n}", content=b"x", headers=AUTH).json()["error"]["message"]  # noqa: E731
    assert "is not a video or audio file Rushes reads" in why("notes.txt")
    assert "Rushes cannot use the file name 'a:b.mp4'" in why("a%3Ab.mp4")
    assert "Rushes cannot use the file name '_a.mp4'" in why("_a.mp4")


def test_the_desk_gives_the_same_advice(tmp_path, video):
    from rushes import project_desk

    (tmp_path / "take").mkdir()
    shutil.copy(video, tmp_path / "a\u00adb.mp4")
    with pytest.raises(RushesError) as e:
        project_desk.add(tmp_path / "take", [str(tmp_path / "a\u00adb.mp4")])
    assert "nobody can see (U+00AD)" in e.value.fix


@pytest.mark.parametrize(
    ("name", "says"),
    [
        ("a\u00adb.mp4", "a character nobody can see (U+00AD)"),
        ("a\u202eb.mp4", "a character nobody can see (U+202E)"),
        ("a\U000e0061b.mp4", "a character nobody can see (U+E0061)"),
        ("\U0001f3f4\U000e0067\U000e0062.mp4", "a character nobody can see (U+E0067)"),
        ("what?.mp4", "without /"),
        ("_a.mp4", "underscore or space in front"),
        ("\u200e.a.mp4", "underscore or space in front"),
        ("a.mp4 ", "a space at its end"),
        ("x" * 300 + ".mp4", "a shorter name"),
        ("nul.mp4", "Windows keeps the name nul"),
        ("caf\udce9.mp4", "an old text encoding"),
        ("\u200e", "in front"),
    ],
)
def test_the_advice_fits_what_is_wrong_with_a_name(name, says):
    from rushes.serve.guard import media_name_problem

    assert says in media_name_problem(name)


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


@pytest.mark.skipif(sys.platform == "win32", reason="Windows allows few of these names")
@pytest.mark.parametrize("name", ["aux.wav", "_DSC0001.MOV", "-1.mp4", "Interview 3:4.mp4", "What's next?.mp4", "\u200ea.mp4"])
def test_a_file_that_is_already_there_is_shown_whatever_its_name(tmp_path, studio, video, name):
    from urllib.parse import quote

    from .test_serve_api import AUTH

    shutil.copy(video, tmp_path / "root" / "take1" / name)
    files = studio.get("/api/takes/take1/files", headers=AUTH).json()["data"]["files"]
    assert [f["name"] for f in files] == [name]
    source = f"/media/take1/source/{quote(name, safe='')}"
    assert studio.get(source, headers=AUTH).status_code == 200
    still = studio.get(f"{source}/poster.jpg", headers=AUTH)
    assert still.status_code == 200 and still.content[:2] == b"\xff\xd8"
    from rushes.serve.media import source_audio

    assert source_audio(tmp_path / "root", "take1", "talking-head", {})[2] == name
