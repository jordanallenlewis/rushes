"""rushes look: small pictures of a video, its draft, an older version, a recording or the storyboard."""

from __future__ import annotations

import pytest

from rushes import looks
from rushes.contract import RushesError
from rushes.profiles import load

from .conftest import has_ffmpeg

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


@pytest.fixture
def look(tmp_path, sample_take):
    take = sample_take
    run = take / "_rushes" / "talking-head"
    (run / "out").mkdir(parents=True)
    (run / "out" / "master.mp4").write_bytes((take / "take.mp4").read_bytes())
    return take, run, lambda **kw: looks.take_look(take, run, load("talking-head"), **kw)


def test_a_sheet_and_single_frames(look):
    from PIL import Image

    _, run, at = look
    sheet = at()
    assert sheet["of"] == "video" and len(sheet["pictures"][0]["times"]) == 12
    with Image.open(run / sheet["pictures"][0]["path"]) as im:
        assert im.format == "JPEG" and im.width == 1920
    two = at(of="recording", file="take.mp4", at=[1.0, 2.5])
    assert [p["at"] for p in two["pictures"]] == [1.0, 2.5]
    assert all((run / p["path"]).stat().st_size > 1000 for p in two["pictures"])


def test_thumbnails_and_vertical_cuts(look):
    import json

    from PIL import Image

    take, run, at = look
    for of in ("thumbnails", "vertical"):
        with pytest.raises(RushesError, match="yet"):
            at(of=of)
    for n in (1, 2):
        Image.new("RGB", (1280, 720), (90 * n, 0, 0)).save(run / "out" / f"thumbnail_{n}.jpg")
    (run / "out" / "short_1.mp4").write_bytes((take / "take.mp4").read_bytes())
    (run / "out" / "shorts.json").write_text(json.dumps({"items": [{"file": str(run / "out" / "short_1.mp4"), "dur": 3.0}]}))
    assert [(p["part"], p["file"]) for p in at(of="thumbnails")["pictures"]] == [(1, "thumbnail_1.jpg"), (2, "thumbnail_2.jpg")]
    assert len(at(of="thumbnails", part="2")["pictures"]) == 1
    assert len(at(of="vertical")["pictures"][0]["times"]) == 12
    for bad in ({"of": "thumbnails", "part": "3"}, {"of": "vertical", "part": "2"}):
        with pytest.raises(RushesError, match="there is no"):
            at(**bad)


def test_the_vertical_cut_of_an_older_version(look):
    """shorts.json names its files by their whole path; in a kept version, and in a project that was moved, they lie elsewhere."""
    import json
    import shutil

    from rushes import history

    take, run, at = look
    (run / "out" / "short_1.mp4").write_bytes((take / "take.mp4").read_bytes())
    (run / "out" / "shorts.json").write_text(json.dumps({"items": [{"file": str(run / "out" / "short_1.mp4"), "dur": 3.0}]}))
    history.record(run, take)
    (run / "out" / "short_1.mp4").unlink()
    assert at(of="vertical", version=1)["pictures"]
    moved = run.with_name("moved")
    shutil.copytree(run / "versions" / "1" / "out", moved / "out")
    assert [c["path"] for c in history.outputs(moved) if c["kind"] == "vertical"] == ["out/short_1.mp4"]
    for bad in ("..", ".", "/", "../../short_1.mp4/..", 7):
        (moved / "out" / "shorts.json").write_text(json.dumps({"items": [{"file": bad}]}))
        assert not [c for c in history.outputs(moved) if c["kind"] == "vertical"]


def test_only_known_files_are_read(look, tmp_path):
    take, run, at = look
    (tmp_path / "secret.mp4").write_bytes((take / "take.mp4").read_bytes())
    (take / "link.mp4").symlink_to(tmp_path / "secret.mp4")
    for file in ("../secret.mp4", str(tmp_path / "secret.mp4"), "link.mp4", "gone.mp4", ".hidden"):
        with pytest.raises(RushesError) as e:
            at(file=file)
        assert e.value.kind == "usage", file
    for bad in ({"of": "draft"}, {"at": [9999.0]}, {"at": [-1.0]}, {"at": [1.0] * 13}, {"frames": 0}, {"frames": 99}):
        with pytest.raises(RushesError):
            at(**bad)


def test_old_pictures_go(look, monkeypatch):
    _, run, at = look
    monkeypatch.setattr(looks, "KEEP", 2)
    for t in (1.0, 2.0, 3.0, 4.0):
        last = at(at=[t])
    left = {p.name for p in (run / "work" / "looks").iterdir()}
    assert len(left) == 2 and last["pictures"][0]["path"].rpartition("/")[2] in left
