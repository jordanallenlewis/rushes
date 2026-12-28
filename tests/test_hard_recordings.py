"""Recordings as they really come: cut off, out of step, interlaced, stretched, 10-bit, unreadable, on a full disk."""

from __future__ import annotations

import errno
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from rushes import contract, media
from rushes.cli import main
from rushes.contract import RushesError
from rushes.storyboard.bind import places

from .conftest import has_ffmpeg

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
PICTURE = ("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=6")
SOUND = ("-f", "lavfi", "-i", "sine=440:r=48000:d=6")
CODECS = ("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac")


def ff(*args) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, args)], check=True)


def ingest(take: Path, capsys, *more: str) -> tuple[dict, dict | None]:
    """(the JSON answer of ``rushes run --to ingest``, ingest.json)."""
    out = take.parent / "out"
    main(["run", str(take), "--to", "ingest", "--out", str(out), "--json", *more])
    env = json.loads(capsys.readouterr().out)
    made = out / "work" / "ingest.json"
    return env, json.loads(made.read_text()) if env["ok"] else None


@pytest.fixture
def take(tmp_path) -> Path:
    d = tmp_path / "take"
    d.mkdir()
    return d


def first_sound(wav: Path) -> float:
    x, rate = sf.read(wav)
    return float(np.argmax(np.abs(x) > 0.02)) / rate


@pytest.mark.parametrize("name", ["take.mp4", "take.mkv"])
def test_sound_that_starts_late_stays_with_the_picture(take, capsys, name):
    ff(*PICTURE, "-itsoffset", "1.5", *SOUND, *CODECS, take / name)
    env, _ing = ingest(take, capsys)
    assert env["ok"], env["error"]
    assert first_sound(take.parent / "out" / "work" / "voice.wav") == pytest.approx(1.5, abs=0.04)


def test_a_hole_in_the_sound_does_not_pull_the_rest_forward(take, capsys):
    tone = "aevalsrc='0.5*sin(2*PI*440*t)*gte(t,4)':s=48000:d=6"  # the tone starts at 4 s, behind the hole
    ff(*PICTURE, "-f", "lavfi", "-i", tone, *CODECS, "-bsf:a", "noise=drop='between(pts*tb,1,3)'", take / "take.mkv")
    env, _ing = ingest(take, capsys)
    assert env["ok"], env["error"]
    assert first_sound(take.parent / "out" / "work" / "voice.wav") == pytest.approx(4.0, abs=0.06)


def test_the_storyboard_and_edit_hear_the_same_small_gap(tmp_path):
    from rushes.stages.ingest import _sound_of
    from rushes.storyboard.read import voice_files

    src, wav = tmp_path / "gap.mkv", tmp_path / "voice.wav"
    tone = "aevalsrc='0.5*sin(2*PI*440*t)*gte(t,4)':s=48000:d=6"
    ff(*PICTURE, "-f", "lavfi", "-i", tone, "-af", "aselect='not(between(t,1,1.064))'", "-c:a", "pcm_s16le", src)
    _sound_of(src, 0, wav)
    play, hear = voice_files({"dir": tmp_path, "path": src})
    for track in (play, hear):
        assert first_sound(track) == pytest.approx(first_sound(wav), abs=0.001)


def test_a_joined_clip_that_was_cut_off_is_named(take, capsys):
    for name in ("line1.mkv", "line2.mkv"):
        ff(*PICTURE, *SOUND, *CODECS, take / name)
    data = (take / "line2.mkv").read_bytes()
    (take / "line2.mkv").write_bytes(data[: len(data) // 2])
    env, ing = ingest(take, capsys, "--set", "ingest.clips=line*.mkv")
    assert env["ok"], env["error"]
    assert [w.split(":")[0] for w in ing["warnings"] if "cut off" in w] == ["line2.mkv was cut off"]


def test_a_clip_with_late_sound_or_picture_keeps_them_in_step_when_joined(take, capsys):
    ff(*PICTURE, "-itsoffset", "1", *SOUND, *CODECS, take / "line1.mp4")
    ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=2", *SOUND, "-t", "2", *CODECS, take / "line2.mp4")
    env, _ing = ingest(take, capsys, "--set", "ingest.clips=line*.mp4")
    assert env["ok"], env["error"]
    assert first_sound(take.parent / "out" / "work" / "voice.wav") == pytest.approx(1.0, abs=0.04)


def test_an_avi_without_picture_timestamps_is_whole(take):
    """H.264 in AVI gives its pictures no timestamps."""
    ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=4", "-f", "lavfi", "-i", "sine=440:d=2.5", *CODECS[:-2], "-c:a", "pcm_s16le",
       take / "take.avi")  # fmt: skip
    assert media.real_duration(media.probe(take / "take.avi"), take / "take.avi")[1] is False


@pytest.mark.parametrize("live", ["0", "1"])  # with the old length still in the file, and with none (a crashed recorder)
def test_a_cut_off_recording_is_used_as_far_as_it_goes(take, capsys, live):
    whole = take.parent / "whole.mkv"
    ff(*PICTURE, *SOUND, *CODECS, "-live", live, whole)
    data = whole.read_bytes()
    (take / "take.mkv").write_bytes(data[: len(data) // 2])
    env, ing = ingest(take, capsys)
    assert env["ok"], env["error"]
    assert 2.0 < ing["duration"] < 4.0
    assert ing["picture_end"]["main"] == pytest.approx(ing["duration"], abs=0.1)
    assert ing["originals"] == {"main": "take.mkv"}
    assert ("does not say how long it is" if live == "1" else "cut off") in ing["warnings"][0]
    assert media.conformed_frame_count(ing["main"], 30) == pytest.approx(ing["duration"] * 30, abs=3)


@pytest.mark.parametrize("name", ["take.mp4", "take.mkv"])
@pytest.mark.parametrize("share", [0.4, 0.49, 0.94])
def test_a_cut_off_recording_goes_on_past_ingest(take, capsys, name, share):
    """With the pictures out of their order, as most recorders write them: the last one is half there, and so are those
    that lean on it. At 94 % less than half a second is missing."""
    whole = take.parent / name
    noisy = ("-vf", "noise=alls=12:allf=t", "-c:v", "libx264", "-preset", "veryfast", "-bf", "3", "-pix_fmt", "yuv420p")
    ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=8", "-f", "lavfi", "-i", "sine=440:d=8", *noisy, "-c:a", "aac",
       *(["-movflags", "+faststart"] if name.endswith("mp4") else []), whole)  # fmt: skip
    data = whole.read_bytes()
    (take / name).write_bytes(data[: int(len(data) * share)])
    out = take.parent / "out"
    main(["run", str(take), "--to", "analyze", "--profile", "gameplay", "--out", str(out), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert env["ok"], env["error"]
    ing = json.loads((out / "work" / "ingest.json").read_text())
    assert "cut off" in ing["warnings"][0] and ing["duration"] == pytest.approx(8 * share, abs=1.2)


def test_a_whole_recording_is_read_as_it_is(take, capsys):
    ff(*PICTURE, *SOUND, *CODECS, take / "take.mp4")
    env, ing = ingest(take, capsys)
    assert env["ok"], env["error"]
    assert Path(ing["main"]) == take / "take.mp4"
    assert "originals" not in ing and not ing["warnings"]


def test_an_interlaced_stretched_recording_gets_a_plain_copy(take, capsys):
    fields = "testsrc2=s=720x576:r=50:d=2,tinterlace=interleave_top,fieldorder=tff,setsar=64/45"
    ff("-f", "lavfi", "-i", fields, "-itsoffset", "0.5", *SOUND, "-t", "2", *CODECS, "-flags", "+ilme+ildct", take / "tape.mp4")
    assert media.video_stream(media.probe(take / "tape.mp4"))["field_order"] == "tt"
    env, ing = ingest(take, capsys)
    assert env["ok"], env["error"]
    v = media.video_stream(media.probe(ing["main"]))
    assert (v["width"], v["height"], v["field_order"]) == (1024, 576, "progressive")
    assert (ing["width"], ing["height"], ing["fps"]) == (1024, 576, 25)
    assert ing["originals"] == {"main": "tape.mp4"}
    assert first_sound(take.parent / "out" / "work" / "voice.wav") == pytest.approx(0.5, abs=0.04)  # also in the copy

    def comb(path) -> float:
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", "1", "-i", path, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
            capture_output=True,
        ).stdout
        y = np.frombuffer(raw, np.uint8).reshape(576, -1).astype(float)
        near, far = np.abs(y[1:-1] - y[2:]).mean(), np.abs(y[:-2] - y[2:]).mean()
        return near / far  # lines differ more from their neighbour than from the line after it: comb teeth

    assert comb(ing["main"]) < 0.8 * comb(take / "tape.mp4")


def test_a_matroska_picture_that_ends_before_the_sound_is_known_to(take, capsys):
    ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=3", *SOUND, *CODECS, take / "take.mkv")
    env, ing = ingest(take, capsys)
    assert env["ok"], env["error"]
    assert ing["picture_end"]["main"] == pytest.approx(3.0, abs=0.05)


@pytest.mark.parametrize(
    ("data", "said"),
    [(b"", "is empty"), (b"hello", "is damaged or not a video"), (None, "is not complete")],
)
def test_a_file_that_does_not_open_is_named_in_plain_words(take, capsys, data, said):
    f = take / "take.mp4"
    if data is None:
        ff(*PICTURE, *SOUND, *CODECS, f)
        data = f.read_bytes()[:40000]
    f.write_bytes(data)
    env, _ = ingest(take, capsys)
    assert env["error"]["kind"] == "bad_input"
    assert f"{f.name} {said}" in env["error"]["message"] and str(take) not in env["error"]["message"]
    assert "Traceback" not in env["error"]["message"] and env["error"]["fix"]


@pytest.mark.parametrize(("args", "said"), [(("-frames:v", "2", "-t", "0.07"), "only 0.0"), (("-vn",), "has no picture")])
def test_a_recording_with_nothing_to_edit_says_so(take, capsys, args, said):
    ff(*PICTURE, *SOUND, *CODECS, *args, take / "take.mp4")
    env, _ = ingest(take, capsys)
    assert env["error"]["kind"] == "bad_input"
    assert said in env["error"]["message"] and env["error"]["fix"]
    assert "take.mp4" in env["error"]["message"] and str(take) not in env["error"]["message"]


def test_one_picture_under_a_long_sound_says_so(take, capsys):
    ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=0.03", *SOUND, *CODECS, take / "take.mp4")
    env, _ = ingest(take, capsys)
    assert env["error"]["kind"] == "bad_input" and "take.mp4 has only one picture" in env["error"]["message"]
    assert str(take) not in env["error"]["message"]


def test_a_recording_damaged_in_the_middle_has_a_plain_error(take, capsys):
    film = take / "take.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=12", "-f", "lavfi", "-i", "sine=440:d=12", *CODECS, "-g", "30", film)
    data = bytearray(film.read_bytes())
    data[len(data) // 2 : len(data) * 3 // 4] = b"\x55" * (len(data) * 3 // 4 - len(data) // 2)
    film.write_bytes(data)
    main(["run", str(take), "--to", "analyze", "--profile", "gameplay", "--out", str(take.parent / "out"), "--json"])
    said = json.loads(capsys.readouterr().out)["error"]
    assert "the picture of the recording" in said["message"] and "copy the recording again" in said["fix"]
    assert "Command" not in said["message"] and "Traceback" not in said["message"]


def test_thumbnail_frames_of_ten_bit_footage(tmp_path):
    from rushes.thumbs import pick

    src = tmp_path / "ten.mkv"
    ff(*PICTURE, "-pix_fmt", "yuv420p10le", "-c:v", "ffv1", src)
    got = list(pick.grab_many(src, [0.5, 1.0, 1.5], 160))
    assert len(got) == 3
    for (t,), rgb in got:
        assert np.array_equal(rgb, pick.grab_rgb(src, t, 160))


def test_a_full_disk_and_a_read_only_folder_have_plain_errors(tmp_path, monkeypatch):
    full = contract.storage_error(OSError(errno.ENOSPC, "No space left on device"), tmp_path)
    assert f"disk is full ({tmp_path})" in full.message and "--out" in full.fix
    locked = contract.storage_error(OSError(errno.EROFS, "Read-only file system", "/card/_rushes"))
    assert locked.file == "/card/_rushes" and locked.file in locked.message and "--out" in locked.fix
    failed = subprocess.CalledProcessError(1, ["ffmpeg"])
    assert contract.storage_error(failed, tmp_path) is None
    monkeypatch.setattr(contract.shutil, "disk_usage", lambda _p: SimpleNamespace(free=0))
    assert "disk is full" in contract.storage_error(failed, tmp_path).message
    assert contract.storage_error(RushesError("gate_failed", "QA: too loud"), tmp_path) is None


def test_a_run_on_a_full_disk_says_so(take, capsys, monkeypatch):
    from rushes.stages import ingest as stage

    ff(*PICTURE, *SOUND, *CODECS, take / "take.mp4")

    def full(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(stage, "write_artifact", full)
    env, _ = ingest(take, capsys)
    assert "disk is full" in env["error"]["message"] and "Traceback" not in env["error"]["message"]


def test_an_approved_storyboard_finds_a_recording_by_its_own_name():
    ing = {"main": "/run/work/clips/main.mkv", "originals": {"main": "tape.mts"}, "offsets": {"main": 0.5}}
    assert places(ing)["tape.mts"] == -0.5


def test_full_range_footage_keeps_its_levels_in_the_plain_copy(take, capsys):
    grey = "color=c=0x202020:s=1440x1080:r=25:d=1,scale=out_range=full:out_color_matrix=bt709,setsar=4/3"
    tags = ("-color_range", "pc", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709")
    ff("-f", "lavfi", "-i", grey, *SOUND, "-t", "1", *CODECS, *tags, take / "hdv.mp4")
    env, ing = ingest(take, capsys)
    assert env["ok"], env["error"]
    v = media.video_stream(media.probe(ing["main"]))
    assert (v["width"], v["height"], v["color_range"]) == (1920, 1080, "tv")

    def level(path) -> float:
        cmd = ["ffmpeg", "-v", "error", "-i", path, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        return float(np.frombuffer(subprocess.run(cmd, capture_output=True).stdout, np.uint8).mean())

    assert level(ing["main"]) == pytest.approx(level(take / "hdv.mp4"), abs=2)


@pytest.mark.parametrize("fmt", ["yuv420p", "yuv422p10le"])
def test_full_range_footage_keeps_its_levels_in_the_finished_video(tmp_path, fmt):
    """The conversion every render uses, with a scale behind it as in the render."""
    src, dst = tmp_path / "phone.mkv", tmp_path / "out.mkv"
    tags = ("-color_range", "pc", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709")
    grey = f"color=c=0x202020:s=320x180:r=25:d=0.2,scale=out_range=full:out_color_matrix=bt709,format={fmt}"
    ff("-f", "lavfi", "-i", grey, "-c:v", "libx264", *tags, src)
    colour = media.output_colour(media.video_stream(media.probe(src)))
    assert colour.src_range == "pc"
    ff("-i", src, "-vf", f"{colour.tag()},scale=640:360,format={fmt}", "-c:v", "ffv1", *colour.args(), dst)

    def luma(path) -> float:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "rawvideo", "-"], capture_output=True).stdout
        return float(raw[0]) if fmt == "yuv420p" else float(np.frombuffer(raw[:2], "<u2")[0]) / 4

    assert luma(dst) == pytest.approx(16 + luma(src) * 219 / 255, abs=0.8)


def test_forty_clips_with_short_sound_do_not_drift(take, capsys):
    """Every clip is some milliseconds longer than its sound; put back to back, that made almost half a second (#1145)."""
    for k, sound in enumerate((0.988, 1.015)):
        beep = f"aevalsrc='0.8*sin(2*PI*1500*t)*between(t,0.1,0.13)':s=48000:d={sound}"
        clip = take.parent / f"{k}.mp4"
        flash = "color=c=black:s=160x90:r=30:d=1,drawbox=c=white:t=fill:enable='between(t,0.095,0.14)'"
        ff("-f", "lavfi", "-i", flash, "-f", "lavfi", "-i", beep, *CODECS, clip)
    for name, most in (("line", 20), ("last", 20)):
        for i in range(most):
            (take / f"line{i + (0 if name == 'line' else 20)}.mp4").write_bytes(
                (take.parent / f"{name == 'last':d}.mp4").read_bytes()
            )
    env, ing = ingest(take, capsys, "--set", "ingest.clips=line*.mp4")
    assert env["ok"], env["error"]
    x, rate = sf.read(take.parent / "out" / "work" / "voice.wav")
    assert len(ing["clips"]) == 40 and len(x) == round(ing["clips"][-1]["t1"] * rate)
    for c in ing["clips"]:
        a = round(c["t0"] * rate)
        assert np.argmax(np.abs(x[a : a + rate // 2]) > 0.2) / rate == pytest.approx(0.1, abs=0.004), c["file"]
    got = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        ing["main"],
        "-vf",
        "fps=30:start_time=0,scale=32:18,format=gray",
        "-f",
        "rawvideo",
        "-",
    ]
    seen = np.frombuffer(subprocess.run(got, capture_output=True, check=True).stdout, np.uint8).reshape(-1, 18 * 32).mean(1)
    flash = np.flatnonzero(seen > 200) / 30
    first = flash[np.concatenate([[True], np.diff(flash) > 0.2])]
    assert len(first) == 40 and np.abs(first - [c["t0"] + 0.1 for c in ing["clips"]]).max() < 0.045  # no drift there either


def test_a_second_run_works_when_there_is_space_again(take, capsys, monkeypatch):
    from rushes.stages import ingest as stage

    ff(*PICTURE, *SOUND, *CODECS, take / "take.mp4")
    real, stop = stage.run, [True]

    def run(cmd, **k):
        if stop:
            raise subprocess.CalledProcessError(228, ["ffmpeg"])  # what ffmpeg ends with on a full disk
        return real(cmd, **k)

    monkeypatch.setattr(stage, "run", run)
    env, _ = ingest(take, capsys)
    assert "disk is full" in env["error"]["message"] and "run again" in env["error"]["fix"]
    stop.clear()
    env, _ = ingest(take, capsys)
    assert env["ok"], env["error"]


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (subprocess.CalledProcessError(228, ["ffmpeg"]), "disk is full"),
        (subprocess.CalledProcessError(1, ["ffmpeg"], stderr="x.wav: No space left on device"), "disk is full"),
        (subprocess.CalledProcessError(1, ["ffmpeg"], stderr=b"There is not enough space on the disk"), "disk is full"),
        (subprocess.CalledProcessError(1, ["ffmpeg"], stderr="Disk quota exceeded"), "disk is full"),
        (subprocess.CalledProcessError(226, ["ffmpeg"]), "read-only disk"),
        (OSError(errno.EACCES, "Permission denied", "/card/x"), "no permission for /card/x"),
    ],
)
def test_what_a_program_or_the_system_says_of_a_disk_is_understood(tmp_path, error, said):
    assert said in contract.storage_error(error, tmp_path).message
    wrapped = RushesError("stage_failed", "it failed")
    wrapped.__cause__ = error
    if not isinstance(error, PermissionError):  # a step that names a file it may not read has said it already
        assert said in contract.storage_error(wrapped, tmp_path).message


def test_a_program_that_gives_up_is_one_plain_sentence(take, capsys, monkeypatch):
    from rushes.stages import ingest as stage

    ff(*PICTURE, *SOUND, *CODECS, take / "take.mp4")

    def broken(*_a, **_k):
        raise subprocess.CalledProcessError(69, ["/usr/bin/ffmpeg", "-i", "take.mp4"], stderr=b"\nInvalid data found\n")

    monkeypatch.setattr(stage, "detect_vfr", broken)
    env, _ = ingest(take, capsys)
    assert env["error"]["message"] == "ffmpeg could not finish"
    assert "plays to its end" in env["error"]["fix"]


def test_a_project_of_an_older_version_is_still_read(tmp_path):
    from rushes.artifacts import read_artifact

    old = {"schema": "rushes.ingest/2", "main": "/x/take.mp4", "cam": None, "audio_file": None, "duration": 9.5, "offsets": {},
           "width": 1920, "height": 1080, "fps": 30.0, "codec": "h264", "rotation": 0, "audio_streams": 1, "warnings": []}  # fmt: skip
    (tmp_path / "ingest.json").write_text(json.dumps(old))
    got = read_artifact(tmp_path / "ingest.json", "ingest")
    assert places(got) == {"take.mp4": 0.0} and "originals" not in got


def test_a_read_only_disk_says_in_the_terminal_what_to_do(take, capsys, monkeypatch):
    from rushes import cli

    def locked(*_a, **_k):
        raise OSError(errno.EROFS, "Read-only file system", "/card/_rushes")

    monkeypatch.setattr(cli, "_whose_project", locked)
    ff(*PICTURE, *SOUND, *CODECS, take / "take.mp4")
    assert main(["run", str(take), "--out", str(take.parent / "out")]) != 0
    said = capsys.readouterr().err
    assert "read-only disk" in said and "fix: copy the recordings" in said and "Traceback" not in said


@pytest.mark.parametrize(("rate", "packet"), [(16000, 1024), (48000, 1024), (48000, 4096)])
def test_repeated_timestamps_keep_every_sample(tmp_path, rate, packet):
    from rushes.stages.ingest import _sound_of

    src, wav, reference = tmp_path / "tone.mkv", tmp_path / "voice.wav", tmp_path / "reference.wav"
    ff("-f", "lavfi", "-i", f"sine=440:r={rate}:d=10", "-af", f"asetnsamples=n={packet}:p=0",
       "-c:a", "pcm_s16le", "-bsf:a", f"setts=ts='floor(N/4)*4*{packet}'", src)  # fmt: skip
    ff("-i", src, "-af", "asetpts=N/SR/TB", "-ar", "48000", "-c:a", "pcm_f32le", reference)
    _sound_of(src, 0, wav)
    assert np.array_equal(sf.read(wav)[0], sf.read(reference)[0])


def test_windows_never_replaces_an_open_voice(tmp_path, monkeypatch):
    from rushes import cache
    from rushes.stages.ingest import _sound_of

    src, wav = tmp_path / "late.mkv", tmp_path / "voice.wav"
    ff(*PICTURE, "-itsoffset", "0.8", *SOUND, *CODECS, src)
    opened, sound, replace = [], sf.SoundFile, cache._replace

    def track(path, *args, **kwargs):
        f = sound(path, *args, **kwargs)
        if path == wav:
            opened.append(f)
        return f

    def windows(tmp, path):
        assert path != wav or all(f.closed for f in opened)
        replace(tmp, path)

    monkeypatch.setattr(sf, "SoundFile", track)
    monkeypatch.setattr(cache, "_replace", windows)
    _sound_of(src, 0, wav)
    assert first_sound(wav) == pytest.approx(0.8, abs=0.04)


@pytest.mark.parametrize("offset", [0, 0.8, 1, 1.04, 6])
def test_duration_starts_at_the_first_timestamp(tmp_path, offset):
    src = tmp_path / "late.mkv"
    ff("-itsoffset", offset, "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=2", *CODECS[:-2], "-copyts", src)
    assert media.real_duration(media.probe(src), src) == (2, False)


@pytest.mark.parametrize("gap", [2, 2.1, 86400])
def test_sound_longer_than_twice_the_picture_is_refused_before_decoding(tmp_path, gap):
    src = tmp_path / "jump.mkv"
    ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=2", "-f", "lavfi", "-i", "sine=r=16000:d=2",
       "-af", f"asetpts=PTS+gte(T\\,1)*{gap}/TB", "-c:a", "pcm_s16le", src)  # fmt: skip
    pr = media.probe(src)
    if gap == 2:
        assert media.real_duration(pr, src)[0] == 4
    else:
        with pytest.raises(RushesError, match="twice") as error:
            media.real_duration(pr, src)
        assert error.value.kind == "bad_input" and src.name in error.value.message and str(tmp_path) not in error.value.message
        from rushes.storyboard.read import look_at_file

        row = look_at_file(src, tmp_path, tmp_path / "memo", tmp_path / "look")
        assert "twice" in row["problem"] and row["problem"].count(src.name) == 1 and str(tmp_path) not in row["problem"]


@pytest.mark.parametrize("role", ["main", "cam"])
@pytest.mark.parametrize("descriptors", [False, True], ids=["windows", "posix"])
def test_another_run_makes_its_own_copy(ctx_factory, role, descriptors, monkeypatch):
    import shutil

    from rushes import stage_store
    from rushes.pipeline import Ctx, load_stages, run_stage

    monkeypatch.setattr(stage_store, "_FD", descriptors and stage_store._FD)
    ctx = ctx_factory(**{"ingest.cam": "ten*" if role == "cam" else ""})
    take, stage = ctx.take, load_stages()["ingest"]
    ff(*PICTURE, *SOUND, "-t", "1", "-pix_fmt", "yuv420p10le", "-c:v", "ffv1", "-c:a", "pcm_s16le", take / "ten.mkv")
    if role == "cam":
        ff(*PICTURE, *SOUND, "-t", "1", *CODECS, take / "screen.mp4")
    assert run_stage(ctx, stage)
    assert list((take / "_rushes" / ".stages" / "ingest").glob("*/manifest.json"))
    if not descriptors:
        shutil.rmtree(ctx.outdir)
    other = take.parent / "other"
    assert run_stage(Ctx(take=take, outdir=other, profile=ctx.profile), stage)
    copy = Path(json.loads((other / "work" / "ingest.json").read_text())[role])
    assert copy.is_file() and copy.parent == other / "work" / "clips"


def test_a_filename_is_not_a_disk_error(tmp_path):
    failure = subprocess.CalledProcessError(1, ["ffmpeg", "-i", "No space left on device.mp4"], stderr="Invalid data")
    assert contract.storage_error(failure, tmp_path) is None


@pytest.mark.parametrize("file", [r"C:\clips\video.mov", "/Volumes/clips/video.mov", "video.mov"])
def test_a_program_error_keeps_arguments_and_output_out_of_the_message_and_log(file, monkeypatch):
    from rushes import pipeline

    lines = []
    monkeypatch.setattr(pipeline, "log", lines.append)
    e = subprocess.CalledProcessError(1, ["ffmpeg", "-i", file], stderr=f"Cannot write {file}")
    error = pipeline._program_error(e)
    assert error.reportable and error.message == "ffmpeg could not finish" and "log" not in error.fix
    assert lines == ["program failed (1)"]


def test_broll_leaves_the_voice_decision_on_main(ctx_factory):
    from rushes.decision_id import decision_key
    from rushes.stages.ingest import ingest as run_ingest

    ctx = ctx_factory(**{"broll.inserts": {"sky": {"file": "sky.mp4"}}})
    ctx.work.mkdir(parents=True, exist_ok=True)
    ff(*PICTURE, *SOUND, *CODECS, ctx.take / "take.mp4")
    ff(*PICTURE, *CODECS[:-2], ctx.take / "sky.mp4")
    run_ingest(ctx)
    track = json.loads(ctx.w("ingest.json").read_text())["audio_track"]
    assert track["file"] == "take.mp4" and track["decision_id"] == decision_key("track", ["audio", "take.mp4"])


def test_join_uses_measured_lengths_for_picture_and_boundaries(take, capsys):
    for i in (1, 2):
        ff("-itsoffset", 0.8, "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=2", *CODECS[:-2], "-copyts", take / f"line{i}.mkv")
    env, ing = ingest(take, capsys, "--set", "ingest.clips=line*")
    assert env["ok"], env["error"]
    assert ing["clips"][1]["t0"] == 2 and ing["duration"] == ing["clips"][1]["t1"] == 4


@pytest.mark.parametrize("render_failed", [False, True])
def test_qa_report_keeps_local_paths_private(ctx_factory, monkeypatch, render_failed):
    from rushes.stages import qa, render

    ctx = ctx_factory(**{"qa.contact_sheet": False})
    if render_failed:
        with pytest.raises(RushesError):
            render._gate_fail(ctx, "render.frame_count", "missing frame", 29, 30)
    else:
        monkeypatch.setattr(qa, "GATE_FAMILIES", [])
        monkeypatch.setattr(qa, "probe", lambda _: {})
        monkeypatch.setattr(qa, "_engines", lambda _: {})
        monkeypatch.setattr(qa, "cleanup_after_pass", lambda _: None)
        qa.qa(ctx)
    assert json.loads(ctx.o("qa.json").read_text())["file"] == "master.mp4"


def test_a_long_subtitle_does_not_extend_the_sound(tmp_path):
    src, sub = tmp_path / "film.mkv", tmp_path / "captions.srt"
    sub.write_text("1\n00:00:01,000 --> 00:00:20,000\nWords\n")
    ff(*PICTURE, *SOUND, "-i", sub, *CODECS, "-c:s", "srt", src)
    assert media.real_duration(media.probe(src), src)[0] == pytest.approx(6, abs=0.05)
