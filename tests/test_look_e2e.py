"""An edit of the bundled sample follows a look: read from a made video, edited, read again from the finished picture (#1049)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from rushes.cli import main
from rushes.look import match, read, save

from . import look_clips as C

pytestmark = pytest.mark.usefixtures("look_media")

SAMPLE = Path(__file__).parents[1] / "examples" / "sample-take"


@pytest.mark.e2e
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_edit_follows_the_look_it_was_given_and_no_other(tmp_path, capsys):
    look = C.Look(font=C.POSTER, cap=0.085, accent="#ffd400", upper=True, y=0.72, outline=0.1, entrance="pop", seconds=13)
    other = C.Look(font=C.SANS, cap=0.034, ink="#8fd0ff", y=0.92, entrance="fade", seconds=13)
    given, another = (read.read(C.make(tmp_path / f"{n}.mp4", x)) for n, x in (("a", look), ("b", other)))
    save.save(given, "followed", directory=tmp_path / "profiles")
    take = tmp_path / "take"
    take.mkdir()
    for f in ("take.mp4", "transcript.json"):
        shutil.copy(SAMPLE / f, take / f)
    use = ["--profile", "followed", "--profile-path", str(tmp_path / "profiles")]
    assert main(["run", str(take), *use, "--set", 'stages.skip=["thumbnails","shorts","package"]']) == 0
    capsys.readouterr()
    assert main(["style-match", str(take), *use, "--look", "--json"]) == 0
    got = json.loads(capsys.readouterr().out)["data"]
    assert got["has_look"] and got["look"]["score"] >= 80, got["look"]
    edit = read.read(take / "_rushes" / "followed" / "out" / "master.mp4")
    assert match.compare(another, edit)["score"] < 40
    v = {k: x["value"] for k, x in edit["values"].items()}
    assert v["text.narrow"] and v["text.upper"] and v["colour.job"] == "spoken" and v["text.entrance"] == "pop"


@pytest.mark.e2e
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_five_looks_score_full_against_themselves_and_nothing_against_each_other(tmp_path):
    """The promise of #1049, on videos: at least 95 for itself, under 40 for an unrelated one."""
    read_ = {k: read.read(C.make(tmp_path / f"{k}.mp4", x)) for k, x in C.FIVE.items()}
    for a in read_:
        for b in read_:
            score = match.compare(read_[a], read_[b])["score"]
            assert score >= 95 if a == b else score < 40, (a, b, score)
