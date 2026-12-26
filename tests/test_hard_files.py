"""Recordings that are no recordings, or only half of one: each ends in one plain sentence that names the file and says what
to do, never in a program's trace."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import soundfile as sf
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import media
from rushes.artifacts import read_artifact
from rushes.contract import RushesError

from .conftest import SAMPLE

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
TAKE = SAMPLE / "take.mp4"


def ff(*args: object) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def _part(whole: Path, share: float, dst: Path) -> None:
    data = whole.read_bytes()
    dst.write_bytes(data[: int(len(data) * share)])


@pytest.fixture(scope="module")
def whole(tmp_path_factory) -> dict[str, Path]:
    """The sample take in three containers that keep their length in the first bytes."""
    d = tmp_path_factory.mktemp("whole")
    ff("-i", TAKE, "-c", "copy", "-movflags", "+faststart", d / "web.mp4")
    ff("-i", TAKE, "-c", "copy", d / "rec.mkv")
    return {"web.mp4": d / "web.mp4", "rec.mkv": d / "rec.mkv"}


def _ingest(take: Path, *settings: str) -> subprocess.CompletedProcess:
    sets = [x for s in settings for x in ("--set", s)]
    cmd = [sys.executable, "-m", "rushes", "run", str(take), "-p", "talking-head", "--to", "ingest", *sets]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)


def _plain(r: subprocess.CompletedProcess, name: str) -> str:
    assert r.returncode == 2, r.stderr
    assert "Traceback" not in r.stderr and "report a bug" not in r.stderr and "ffprobe" not in r.stderr
    line = next(ln for ln in r.stderr.splitlines() if ln.startswith("ingest: ") and name in ln)
    assert "again" in next(ln for ln in r.stderr.splitlines() if ln.startswith("fix: "))
    return line


BROKEN = {
    "a copy that stopped": (lambda dst: _part(TAKE, 0.6, dst), "cannot be opened"),
    "an empty file": (lambda dst: dst.write_bytes(b""), "is empty"),
    "a text": (lambda dst: dst.write_text("this is no video\n" * 50, encoding="utf-8"), "cannot be opened"),
    "nothing but zeros": (lambda dst: dst.write_bytes(bytes(100_000)), "cannot be opened"),
}


@pytest.mark.parametrize("name", BROKEN)
def test_a_file_that_is_no_recording_is_named_in_a_plain_sentence(tmp_path, name):
    make, says = BROKEN[name]
    make(tmp_path / "talk.mp4")
    assert says in _plain(_ingest(tmp_path), "talk.mp4")


@pytest.mark.parametrize("name", ["web.mp4", "rec.mkv"])
def test_a_copy_that_opens_but_lacks_its_end_is_refused(tmp_path, whole, name):
    """Its first bytes still say how long the whole recording was: it used to run, and stop later over "147 analyze
    samples; expected 255"."""
    _part(whole[name], 0.6, tmp_path / name)
    line = _plain(_ingest(tmp_path), name)
    assert "is cut off: only" in line and "of its 51 s are there" in line


@pytest.mark.parametrize("role", ["cam", "audio", "clip", "insert"])
def test_every_file_of_the_edit_is_looked_at(tmp_path, role):
    shutil.copy(TAKE, tmp_path / "a.mp4")
    bad = tmp_path / ("b.wav" if role == "audio" else "b.mp4")
    bad.write_bytes(b"not a recording" * 99)
    settings_ = {
        "cam": ["ingest.cam=b.mp4", "ingest.main=a.mp4"],
        "audio": ["ingest.audio=b.wav"],
        "clip": ["ingest.clips=*.mp4"],
        "insert": ['broll.inserts={hill={file="b.mp4",phrases=["hill"]}}'],
    }[role]
    _plain(_ingest(tmp_path, *settings_), bad.name)


def test_a_whole_file_is_never_called_cut_off(tmp_path, whole):
    """Also one whose sound or picture ends seconds before the other, one without an index, one whose clock starts late,
    and a recorder's own file that was never finished (it says no length, and all that is there is used)."""
    ff("-i", TAKE, "-c", "copy", tmp_path / "a.ts")
    ff("-i", TAKE, "-c:v", "copy", "-c:a", "pcm_s16le", tmp_path / "a.avi")
    ff("-i", TAKE, "-c:v", "copy", "-af", "atrim=0:20", tmp_path / "short-sound.mp4")
    ff("-t", 9, "-i", TAKE, "-i", TAKE, "-map", "0:v", "-map", "1:a", "-c", "copy", tmp_path / "long-sound.mkv")
    ff("-i", TAKE, "-c", "copy", "-output_ts_offset", 100, tmp_path / "late.mkv")
    ff("-i", TAKE, "-vn", tmp_path / "sound.mp3")
    ff("-i", TAKE, "-c", "copy", "-live", 1, tmp_path / "live.mkv")
    _part(tmp_path / "live.mkv", 0.5, tmp_path / "switched-off.mkv")
    ff("-f", "lavfi", "-i", "color=s=64x36:r=30:d=0.1,tpad=stop_mode=clone:stop_duration=0", "-vf", "setpts='if(eq(N,2),40/TB,PTS)'",
       "-fps_mode", "vfr", tmp_path / "stands-still.mp4")  # fmt: skip
    for f in [TAKE, *whole.values(), *tmp_path.iterdir()]:
        media.check_whole(f, media.probe(f))


@pytest.mark.parametrize(
    ("name", "how"),
    [
        ("a.aac", ["-c:a", "aac", "-b:a", "96k"]),
        ("a.mp3", ["-q:a", 5, "-write_xing", 0]),
        ("b.mp3", ["-q:a", 5]),
        ("a.flac", []),
        ("a.wav", []),
    ],
)
def test_a_whole_sound_recording_is_never_called_cut_off(tmp_path, name, how):
    """An MP3 or AAC file need not say how long it is. ffprobe then guesses from its first, here quiet, seconds: 1123 s."""
    ff("-i", TAKE, "-vn", "-af", "volume='if(gt(t,3),1,0)':eval=frame", *how, tmp_path / name)
    media.check_whole(tmp_path / name, media.probe(tmp_path / name))


def test_subtitles_that_run_on_behind_the_film_are_no_missing_end(tmp_path):
    (tmp_path / "a.srt").write_text("1\n00:00:14,000 --> 00:00:19,000\nThe end\n")
    ff("-t", 13, "-i", TAKE, "-i", tmp_path / "a.srt", "-map", "0", "-map", "1", "-c", "copy", tmp_path / "subs.mkv")
    media.check_whole(tmp_path / "subs.mkv", media.probe(tmp_path / "subs.mkv"))


@pytest.mark.parametrize("ext", ["avi", "wav"])
def test_a_copy_that_hides_what_it_lacks_is_noticed(tmp_path, ext):
    """ffprobe takes the length of these from what is left of the file."""
    how = ["-vn"] if ext == "wav" else ["-c:v", "copy", "-c:a", "pcm_s16le"]
    ff("-i", TAKE, *how, tmp_path / f"whole.{ext}")
    media.check_whole(tmp_path / f"whole.{ext}", media.probe(tmp_path / f"whole.{ext}"))
    _part(tmp_path / f"whole.{ext}", 0.5, tmp_path / f"half.{ext}")
    with pytest.raises(media.Unreadable, match="is cut off: only 2[56] of its 51 s"):
        media.check_whole(tmp_path / f"half.{ext}", media.probe(tmp_path / f"half.{ext}"))


def test_a_recorder_that_was_switched_off_leaves_a_recording(tmp_path, whole):
    """Its file says no length: all that is there is used, to its end."""
    ff("-i", TAKE, "-c", "copy", "-live", 1, tmp_path / "live.mkv")
    (tmp_path / "take").mkdir()
    _part(tmp_path / "live.mkv", 0.5, tmp_path / "take" / "off.mkv")
    r = _ingest(tmp_path / "take")
    assert r.returncode == 0, r.stderr
    info = read_artifact(tmp_path / "take/_rushes/talking-head/work/ingest.json", "ingest")
    assert 20 < info["duration"] < 32 and info["clips"][0]["file"] == "off.mkv"
    assert sf.info(tmp_path / "take/_rushes/talking-head/work/voice.wav").duration == pytest.approx(info["duration"], abs=0.1)


@settings(max_examples=20, deadline=None)
@given(share=st.floats(0.02, 0.97))
def test_wherever_a_copy_stopped_it_is_noticed(whole, tmp_path_factory, share):
    f = tmp_path_factory.mktemp("part") / "part.mp4"
    _part(whole["web.mp4"], share, f)
    with pytest.raises(RushesError) as e:
        media.check_whole(f, media.probe(f))
    assert e.value.kind == "bad_input" and "part.mp4" in e.value.message


@pytest.mark.parametrize("pictures", [1, 3])
def test_a_video_of_one_picture_is_refused_plainly(tmp_path, pictures):
    ff("-f", "lavfi", "-i", "testsrc=s=320x180:r=30", "-i", TAKE, "-map", "0:v", "-map", "1:a", "-frames:v", pictures,
       "-c:v", "libx264", "-c:a", "copy", "-t", 6, tmp_path / "cover.mp4")  # fmt: skip
    r = _ingest(tmp_path)
    assert r.returncode == 2 and "Traceback" not in r.stderr and "ffprobe" not in r.stderr
    assert ("cover.mp4 holds only one picture" if pictures == 1 else "cover.mp4 lasts only 0.10 s") in r.stderr


@pytest.mark.parametrize("ext", ["mkv", "mts", "mov", "avi"])
@pytest.mark.parametrize("lasts", [0.04, 5], ids=["a moment", "for seconds"])
def test_one_picture_is_named_in_every_container(tmp_path, ext, lasts):
    """Some of them call the length of the sound that of the picture, and one long picture could not be rendered either."""
    f = tmp_path / f"cover.{ext}"
    ff("-f", "lavfi", "-i", f"testsrc=s=320x180:r={1 / lasts}:d={lasts}", "-i", TAKE, "-map", "0:v", "-map", "1:a",
       "-frames:v", 1, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "ac3", f)  # fmt: skip
    r = _ingest(tmp_path)
    assert r.returncode == 2 and f"cover.{ext} holds only one picture" in r.stderr and "Traceback" not in r.stderr


def test_a_few_pictures_under_a_long_sound_are_too_short_in_matroska_too(tmp_path):
    """There ffprobe gives the picture the length of the sound; only a tag says how long it is."""
    ff("-f", "lavfi", "-i", "testsrc=s=320x180:r=30", "-t", 6, "-i", TAKE, "-map", "0:v", "-map", "1:a", "-frames:v", 3,
       "-c:v", "libx264", "-c:a", "copy", tmp_path / "three.mkv")  # fmt: skip
    with pytest.raises(RushesError, match="three.mkv lasts only 0.1"):
        media.check_moves(tmp_path / "three.mkv", media.probe(tmp_path / "three.mkv"))


@pytest.mark.parametrize("says", [0, 0x7FFFF000, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0xB0000000])
def test_a_size_nobody_wrote_down_is_no_missing_end(tmp_path, says):
    ff("-t", 5, "-i", TAKE, "-vn", tmp_path / "a.wav")
    data = bytearray((tmp_path / "a.wav").read_bytes())
    data[4:8] = says.to_bytes(4, "little")
    (tmp_path / "a.wav").write_bytes(data)
    if says == 0xB0000000:  # three gigabytes are a size like any other
        with pytest.raises(media.Unreadable, match="cut off"):
            media.check_whole(tmp_path / "a.wav", media.probe(tmp_path / "a.wav"))
    else:
        media.check_whole(tmp_path / "a.wav", media.probe(tmp_path / "a.wav"))


def test_a_file_that_went_away_or_may_not_be_read_says_so(tmp_path, monkeypatch):
    with pytest.raises(media.Unreadable, match="is not there any more"):
        media.probe(tmp_path / "gone.mp4")
    (tmp_path / "own.mp4").write_bytes(b"x")

    def refused(*_a, **_k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("builtins.open", refused)
    with pytest.raises(media.Unreadable, match="cannot be read"):
        media.probe(tmp_path / "own.mp4")


def test_what_reads_many_files_goes_on_with_the_next(tmp_path):
    """They pass over a ``ValueError``: a broken file must stay one."""
    from rushes.storyboard.read import look_at_file

    (tmp_path / "bad.mp4").write_bytes(b"no" * 99)
    row = look_at_file(tmp_path / "bad.mp4", tmp_path, tmp_path / "memo.json", tmp_path / "look")
    assert row["kind"] == "unreadable"
    assert row["problem"] == "bad.mp4 cannot be opened: it is damaged, cut off or not a recording. It is left out."
    assert issubclass(media.Unreadable, ValueError)
