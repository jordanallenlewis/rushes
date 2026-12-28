"""The camera, the changes and the frame of a look, on made scenes (#1049). The whole set: `python -m tests.look_set scenes`."""

from __future__ import annotations

import shutil

import numpy as np
import pytest

from rushes.look import frames, picture, shots

from . import look_scenes as C

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


@pytest.fixture(autouse=True, scope="module")
def _folder(tmp_path_factory):
    patch = pytest.MonkeyPatch()
    if not C.folder().is_dir():  # a set that was made before is used again
        patch.setenv("RUSHES_LOOK_SET", str(tmp_path_factory.mktemp("scenes")))
    yield
    patch.undo()


def _scene(name: str) -> C.Scene:
    return next(s for s in C.TUNE if s.name == name)


def _read(name: str) -> tuple[C.Scene, shots.Shots]:
    s = _scene(name)
    return s, shots.read(frames.Video.open(C.make(s)))


@pytest.mark.parametrize(
    "name", ["step-small-numpy-a", "step-mid-ffmpeg-b", "step-big-numpy-a", "step-big-ffmpeg-a", "step-big-numpy-b"]
)
def test_a_step_closer_is_found_at_any_size(name):
    """Steps of 1.28 were called "0 per minute, 100 % sure": they change too little for a scene detector. Of the steps of
    1.6 up to half were missed, more or fewer with another processor: half of the points have to match, and there only
    about half can."""
    s, got = _read(name)
    step = s.steps[1]
    assert len(got.steps) == 6 and all(abs(max(x, 1 / x) / step - 1) < 0.03 for _, x in got.steps)
    assert len(got.cuts) == 7


@pytest.mark.parametrize("name", ["cuts-ffmpeg-a", "dissolve-numpy-a", "long-dissolve-ffmpeg-b", "dip-ffmpeg-a", "dip-numpy-b"])
def test_soft_changes_are_told_from_hard_ones(name):
    s, got = _read(name)
    assert np.allclose(got.changes, s.times, atol=0.25)
    assert {how for _, _, how in got.soft} == ({s.change} if s.change != "cut" else set())
    assert not got.steps


@pytest.mark.parametrize("name,true", [("push-ffmpeg-a", 1.12), ("slow-push-numpy-a", 1.07)])
def test_slow_pushes_are_followed(name, true):
    s, got = _read(name)
    assert len(got.pushes) == len(s.pics) and all(1.03 < x < true + 0.02 for _, _, x in got.pushes)


@pytest.mark.parametrize("name", ["bars-numpy-a", "sides-ffmpeg-a", "border-numpy-b", "border-ffmpeg-a", "split-ffmpeg-a", "stacked-numpy-b", "cuts-numpy-a"])  # fmt: skip
def test_bars_sides_borders_and_splits(name):
    s = _scene(name)
    v = frames.Video.open(C.make(s))
    pics = [picture.small(p) for p in v.each(0, s.seconds, 1.0, v.scaled(frames.SIDE))]
    frame = picture.frame_of(pics)
    assert (frame["across"] > 0) == (s.frame in ("bars", "border")) and (frame["down"] > 0) == (s.frame in ("sides", "border"))
    if s.frame in ("bars", "sides", "border"):
        assert (max(frame["colour"]) > 60) == (s.frame == "border")
    assert picture.split_of(pics, frame)[0] == {"split": "side by side", "stacked": "one over the other"}.get(s.frame, "")


def test_the_order_of_filmed_and_drawn_parts():
    kinds = [(float(t), "drawn" if 6 <= t < 14 or t == 3 else "filmed") for t in range(20)]
    assert picture.parts_of(kinds, 20.0) == [
        {"kind": "filmed", "from": 0.0, "to": 6.0}, {"kind": "drawn", "from": 6.0, "to": 14.0}, {"kind": "filmed", "from": 14.0, "to": 20.0},
    ]  # fmt: skip


def _long(size=(1920, 1080), seconds=3600.0) -> frames.Video:
    return frames.Video(C.make(_scene("cuts-numpy-a")), size, 25.0, seconds, False, "")


def test_a_long_and_tall_video_takes_no_more_memory(monkeypatch):
    """An hour is read in pieces, and a picture ten times as tall as wide is no ten times as large (5 GB were measured)."""
    v = _long()
    assert sum(b - a for a, b in v.windows()) == 120 and round(sum(b - a for a, b in v.windows(frames.SHOTS_S)), 3) == 480
    whole = _long(seconds=400).windows(frames.SHOTS_S)
    assert whole[0][0] == 0 and whole[-1][1] == 400 and max(b - a for a, b in whole) <= 1.5 * frames.SHOTS_S
    assert all(a[1] == b[0] for a, b in zip(whole, whole[1:]))
    for size in ((1080, 10800), (10800, 1080), (720, 1280)):
        w, h = _long(size).scaled(frames.SIDE)
        assert w * h <= frames.LONG * frames.SIDE**2 * 1.01 and abs(w / h / (size[0] / size[1]) - 1) < 0.02
    held = _long(seconds=10).each(0, 10, 5.0, (64, 36))
    assert next(held).shape == (36, 64, 3)  # one at a time, not all at once
    held.close()


def test_a_reading_stops_when_it_is_told_to():
    from rushes.look import read

    asked = []

    def stop() -> bool:
        asked.append(1)
        return len(asked) > 12

    with pytest.raises(frames.Stopped):
        read.read(C.make(_scene("cuts-numpy-a")), stop)
    assert len(asked) < 80


def test_a_name_with_a_colon_is_a_file(tmp_path, monkeypatch):
    shutil.copy(C.make(_scene("cuts-numpy-a")), tmp_path / "10:30 talk.mp4")
    monkeypatch.chdir(tmp_path)
    from pathlib import Path

    v = frames.Video.open(Path("10:30 talk.mp4"))
    assert v.still(0.5, (64, 36)) is not None and v.seconds > 10
