"""AVI files do not say when a picture is shown: they are read from a copy that does (#1008)."""

from __future__ import annotations

import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from rushes import display_times as D
from rushes.artifacts import read_artifact
from rushes.cli import call
from rushes.media import audio_streams, detect_vfr, fps_of, probe, video_stream
from rushes.stages import ingest as ing

from .conftest import SAMPLE

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
REORDERED = ["-c:v", "libx264", "-preset", "ultrafast", "-bf", "3", "-b_strategy", "0", "-pix_fmt", "yuv420p"]


def ff(*args: object) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def pictures(path: Path) -> list[str]:
    """A checksum of each picture, in the order they are shown."""
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "framemd5", "-"]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    return [line.rpartition(",")[2].strip() for line in out.splitlines() if not line.startswith("#")]


def shown_at(path: Path) -> list[float]:
    return [float(r[0]) for r in D._stamps(path, "frame=pts_time")]


@pytest.fixture(scope="module")
def film(tmp_path_factory) -> Path:
    f = tmp_path_factory.mktemp("film") / "film.mp4"
    ff(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=320x180:r=30:d=4",
        "-f",
        "lavfi",
        "-i",
        "sine=300:d=4",
        *REORDERED,
        "-g",
        45,
        "-c:a",
        "aac",
        f,
    )
    return f


def _copied(film: Path, dst: Path) -> None:
    ff("-i", film, "-c:v", "copy", "-c:a", "pcm_s16le", dst)  # how the issue made it: every picture takes two steps of 1/60 s


KINDS = {
    "copied": (_copied, Fraction(30)),
    "made as AVI": (lambda film, dst: ff("-i", film, *REORDERED, "-c:a", "pcm_s16le", dst), Fraction(30)),
    "open groups at 29.97": (
        lambda film, dst: ff(
            "-i", film, *REORDERED, "-x264-params", "open-gop=1:keyint=20", "-r", "30000/1001", "-c:a", "mp3", dst
        ),
        Fraction(30000, 1001),
    ),
    "MPEG-4": (lambda film, dst: ff("-i", film, "-c:v", "mpeg4", "-bf", 2, "-r", 25, "-c:a", "mp3", dst), Fraction(25)),
    "ten bits": (lambda film, dst: ff("-i", film, *REORDERED, "-pix_fmt", "yuv420p10le", "-c:a", "pcm_s16le", dst), Fraction(30)),
    "no sound": (lambda film, dst: ff("-i", film, *REORDERED, "-an", dst), Fraction(30)),
}


@pytest.mark.parametrize("kind", KINDS)
def test_every_picture_gets_its_own_time(tmp_path, film, kind, monkeypatch):
    make, rate = KINDS[kind]
    src = tmp_path / "take.avi"
    make(film, src)
    assert D.missing(src, probe(src)) and D.lateness(src) > 0
    monkeypatch.setattr(D, "_encoded", lambda *_a: pytest.fail("it was encoded again"))
    dst = D.repaired(src, tmp_path / "copy.mkv")
    assert pictures(dst) == pictures(src)  # the same pictures in the same order
    vs = video_stream(probe(dst))
    assert fps_of(vs) == pytest.approx(float(rate), rel=1e-5) and Fraction(vs["r_frame_rate"]) == rate
    assert not detect_vfr(dst)[0]
    at = shown_at(dst)
    assert at == pytest.approx([k / float(rate) for k in range(len(at))], abs=0.0011)  # from the start of the sound
    assert [a["codec_name"] for a in audio_streams(probe(dst))] == [a["codec_name"] for a in audio_streams(probe(src))]


def test_pictures_the_recorder_dropped_leave_their_gap(tmp_path, film):
    src = tmp_path / "take.avi"
    ff("-i", film, "-vf", "select='not(between(n,40,49))'", "-fps_mode", "vfr", *REORDERED, "-an", src)
    at = shown_at(D.repaired(src, tmp_path / "copy.mkv"))
    assert len(at) == 110 and at[-1] == pytest.approx(119 / 30, abs=0.002)
    assert max(b - a for a, b in zip(at, at[1:])) == pytest.approx(11 / 30, abs=0.07)


def test_a_file_that_says_its_times_is_left_alone(tmp_path, film):
    jpeg = tmp_path / "old-camera.avi"  # a picture each, nothing out of order
    ff("-i", film, "-c:v", "mjpeg", "-c:a", "pcm_s16le", jpeg)
    for f in (film, jpeg):
        assert not D.missing(f, probe(f))


def test_an_avi_that_was_cut_off_is_told_from_a_whole_one(tmp_path, film):
    src, part = tmp_path / "take.avi", tmp_path / "part.avi"
    _copied(film, src)
    part.write_bytes(src.read_bytes()[: src.stat().st_size * 6 // 10])
    assert D.cut_off(part) and not D.cut_off(src)
    assert D.missing(part, probe(part))
    dst = D.repaired(part, tmp_path / "copy.mkv")
    got, whole = pictures(dst), pictures(src)
    assert 40 < len(got) < len(whole) and got[:40] == whole[:40]
    broken = tmp_path / "live.avi"  # a recorder that stopped before it wrote how long the file is
    broken.write_bytes(src.read_bytes()[:4] + bytes(4) + src.read_bytes()[8:])
    assert D.cut_off(broken)


def test_a_cut_off_motion_jpeg_file_is_read_up_to_its_last_whole_picture(tmp_path, film, ctx_factory):
    """It says its times, but it ends in the middle of a picture: the step that looks at it stops at the first error."""
    src, part = tmp_path / "take.avi", tmp_path / "part.avi"
    ff("-i", film, "-c:v", "mjpeg", "-c:a", "pcm_s16le", src)
    whole = ing.in_time(ctx_factory(), src)
    assert whole == src  # an ordinary one is read as it is
    part.write_bytes(src.read_bytes()[: src.stat().st_size * 6 // 10])
    copy = ing.in_time(ctx_factory(), part)
    assert copy != part
    strict = ["ffmpeg", "-v", "error", "-xerror", "-i", str(copy), "-map", "0:v:0", "-f", "null", "-"]
    done = subprocess.run(strict, capture_output=True, text=True)
    assert done.returncode == 0 and done.stderr == ""
    assert pictures(copy) == pictures(src)[: len(pictures(copy))] and len(pictures(copy)) > 60


def test_a_file_whose_blocks_cannot_be_put_right_is_encoded_again(tmp_path, film, monkeypatch):
    src = tmp_path / "take.avi"
    _copied(film, src)
    monkeypatch.setattr(D, "_write_times", lambda *_a: (_ for _ in ()).throw(ValueError("a kind of block nobody knows")))
    dst = D.repaired(src, tmp_path / "copy.mkv")
    assert "h264" in str(video_stream(probe(dst))) and pictures(dst) != pictures(src)
    assert fps_of(video_stream(probe(dst))) == 30 and shown_at(dst)[0] == 0
    small = lambda p: subprocess.run(  # noqa: E731
        ["ffmpeg", "-v", "error", "-ss", "2", "-i", str(p), "-frames:v", "1", "-vf", "scale=32:18,format=gray", "-f", "rawvideo", "-"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    assert np.abs(np.frombuffer(small(dst), np.uint8).astype(int) - np.frombuffer(small(film), np.uint8)).mean() < 3


def test_two_recordings_of_one_name_get_two_copies(tmp_path, film, ctx_factory):
    ctx = ctx_factory()
    here, there = ctx.take / "a.avi", tmp_path / "library" / "a.avi"
    there.parent.mkdir()
    for f in (here, there):
        _copied(film, f)
    one, two = ing.in_time(ctx, here), ing.in_time(ctx, there)
    assert one != two and one.parent == two.parent == ctx.w("clips") and one.name.startswith("a.avi")


def test_the_storyboard_shows_an_avi_recording_in_step(tmp_path, film):
    """Its light copy stood two pictures behind the sound, at twice the rate."""
    from rushes.storyboard import read

    src = tmp_path / "take.avi"
    _copied(film, src)
    (tmp_path / "_rushes").mkdir()
    row = read.look_at_file(src, tmp_path, tmp_path / "_rushes/hashes.json", tmp_path / "_rushes/.look")
    assert row["fps"] == 30 and row["late"] == pytest.approx(2 / 30, abs=0.001)
    copy = read.light_copy(row, read.pieces_of(row)[0], 1)["file"]
    grey = lambda p: subprocess.run(  # noqa: E731
        ["ffmpeg", "-v", "error", "-i", str(p), "-vf", "scale=64:36,format=gray", "-f", "rawvideo", "-"], capture_output=True, check=True
    ).stdout  # fmt: skip
    a, b = (np.frombuffer(grey(p), np.uint8).reshape(-1, 36, 64).astype(float) for p in (film, copy))
    apart = [np.abs(a[30:90] - b[30 + k : 90 + k]).mean() for k in range(4)]
    assert int(np.argmin(apart)) == 0, apart


@pytest.mark.e2e
@pytest.mark.parametrize("part", [1.0, 0.6])
def test_a_run_keeps_the_rate_and_the_step_of_an_avi_recording(tmp_path, part):
    """The picture is a clock: a grey field that says the second it was filmed in. Whole, and cut off at 60 %."""
    take, seconds, step = tmp_path / "take", 14, 14
    take.mkdir()
    film = tmp_path / "film.mp4"
    graph = (
        f"testsrc2=s=320x180:r=30:d={seconds}[s];nullsrc=s=160x80:r=30:d={seconds},format=gray,geq=lum='30+{step}*floor(T)',"
        "format=yuv420p[c];[s][c]overlay=80:50"
    )
    ff(
        "-f",
        "lavfi",
        "-i",
        graph,
        "-i",
        SAMPLE / "take.mp4",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-t",
        seconds,
        *REORDERED,
        "-crf",
        8,
        film,
    )
    _copied(film, take / "take.avi")
    if part < 1:
        data = (take / "take.avi").read_bytes()
        (take / "take.avi").write_bytes(data[: round(len(data) * part)])
        seconds = 8
    words = [w for w in json.loads((SAMPLE / "transcript.json").read_text(encoding="utf-8"))["words"] if w["t1"] < seconds - 0.2]
    (take / "transcript.json").write_text(json.dumps({"words": words}), encoding="utf-8")
    sets = ["--set", "moves.style=off", "--set", "captions.burn=false"]
    env, _ = call(["run", str(take), "--profile", "talking-head", "--hardware", "cpu", "--no-report", "--out", str(tmp_path / "out"), "--to", "qa", *sets])  # fmt: skip
    assert env["ok"], env["error"]
    doc, edl = (read_artifact(tmp_path / f"out/work/{n}.json", n) for n in ("ingest", "edl"))
    assert doc["fps"] == 30 and doc["originals"] == {"main": "take.avi"} and not doc["vfr"]
    master = tmp_path / "out/out/master.mp4"
    assert video_stream(probe(master))["r_frame_rate"] == "30/1"
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(master),
        "-vf",
        "crop=iw/8:ih/8,scale=1:1:flags=area,format=gray",
        "-f",
        "rawvideo",
        "-",
    ]
    grey = np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.uint8).astype(float)
    lead = round(float(edl.get("lead_pad_s") or 0) * 30)
    ticks = [
        p["src0"] + k / 30
        for p in edl["pieces"]
        for k in range(1, p["f1"] - p["f0"])
        if grey[p["f0"] + lead + k] - grey[p["f0"] + lead + k - 1] > step / 2
    ]
    assert len(ticks) >= 3
    assert [t for t in ticks if abs(t - round(t)) > 0.5 / 30 + 1e-3] == []  # within half a picture of the sound's own second
