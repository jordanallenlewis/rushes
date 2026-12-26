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
    broken.write_bytes(src.read_bytes()[:4] + bytes(4) + src.read_bytes()[8 : src.stat().st_size // 2])
    assert D.cut_off(broken)


@pytest.mark.parametrize("cut", ["index", "sound", "between packets"])
def test_a_cut_outside_a_picture_keeps_every_picture(tmp_path, film, cut):
    src, part = tmp_path / "take.avi", tmp_path / "part.avi"
    _copied(film, src)
    data = src.read_bytes()
    at = data.index(b"01wb", len(data) // 2)
    end = {"index": len(data) - 64, "sound": at + 520, "between packets": at}[cut]
    part.write_bytes(data[:end])
    assert D.cut_off(part)
    dst = D.repaired(part, tmp_path / "copy.mkv")
    assert pictures(dst) == pictures(part)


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
    assert one != two and one.name == two.name == "a.avi" and [D.original(p) for p in (one, two)] == [str(here), str(there)]


@pytest.mark.parametrize("reuse", ["take store", "rename", "move"])
def test_reused_recordings_belong_to_the_new_run(tmp_path, film, reuse):
    from rushes import broll_focus
    from rushes.pipeline import Ctx, load_state, run
    from rushes.profiles import load
    from rushes.stages import broll

    take = tmp_path / "take"
    take.mkdir()
    for name in ("main.avi", "cam.avi", "demo.avi"):
        _copied(film, take / name)
    profile = load("talking-head", hardware="cpu")
    profile.values |= {"ingest.cam": "cam*", "broll.inserts": {"demo": {"file": "demo.avi", "phrases": ["sample"]}}}
    focus = take / "demo.focus.json"
    focus.write_text(json.dumps([{"t": 0, "x": 150, "y": 10, "w": 80, "h": 50}]))
    dest = "other/第二 edit" if reuse == "move" else "second"
    first, second = (Ctx(take=take, outdir=tmp_path / name, profile=profile) for name in ("first", dest))
    assert run(first, stop="ingest")
    if reuse == "take store":
        first.outdir.rename(tmp_path / "old")
    else:
        if reuse == "move":
            state = load_state(first)
            state.pop("outdir", None)
            (first.outdir / "state.json").write_text(json.dumps(state))
        second.outdir.parent.mkdir(exist_ok=True)
        first.outdir.rename(second.outdir)
    assert run(second, stop="analyze")
    assert (load_state(second)["stages"]["ingest"].get("note") == "take store") == (reuse == "take store")
    assert "ingest" not in second._shared["ran"]
    doc = read_artifact(second.w("ingest.json"), "ingest")
    for file in (doc["main"], doc["cam"], doc["broll"]["demo"]["file"]):
        assert Path(file).is_relative_to(second.work) and Path(file).is_file()
        assert D.original(file) == str(take / Path(file).name)
    assert focus in broll._inputs(second)
    assert broll_focus.track(None, Path(doc["broll"]["demo"]["file"])) == broll_focus.track(None, take / "demo.avi")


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


def test_made_up_times_are_not_taken_for_the_files_own(tmp_path, film):
    """With picture timing in the stream FFmpeg gives every packet a time, two pictures late and at twice the rate."""
    hrd, src = tmp_path / "hrd.mp4", tmp_path / "take.avi"
    ff(
        "-i",
        film,
        *REORDERED,
        "-b:v",
        "1M",
        "-maxrate",
        "1M",
        "-bufsize",
        "1M",
        "-x264-params",
        "nal-hrd=vbr",
        "-c:a",
        "copy",
        hrd,
    )
    _copied(hrd, src)
    assert not [r for r in D._stamps(src, "packet=pts_time") if r[0] == "N/A"]  # the trap
    assert D.missing(src, probe(src))
    dst = D.repaired(src, tmp_path / "copy.mkv")
    assert fps_of(video_stream(probe(dst))) == 30 and shown_at(dst)[0] == 0 and pictures(dst) == pictures(src)


def _spoiled(src: Path, dst: Path, chunks: slice) -> None:
    """``src`` with the content of some of its picture chunks overwritten."""
    data = bytearray(src.read_bytes())
    at, found = data.index(b"movi") + 4, []
    while at + 8 < len(data) and data[at : at + 4] in (b"00dc", b"01wb"):
        size = int.from_bytes(data[at + 4 : at + 8], "little")
        if data[at : at + 4] == b"00dc":
            found.append((at + 8, size))
        at += 8 + size + size % 2
    for a, size in found[chunks]:
        data[a : a + size] = b"\xff" * size
    dst.write_bytes(data)


def test_a_damaged_start_does_not_move_the_picture(tmp_path, film):
    """The first picture that can be read comes late because it is a later one, not because the decoder held it back."""
    src, bad = tmp_path / "take.avi", tmp_path / "bad.avi"
    _copied(film, src)
    _spoiled(src, bad, slice(0, 1))
    assert D.lateness(bad) == D.lateness(src) == pytest.approx(2 / 30, abs=1e-3)
    dst = D.repaired(bad, tmp_path / "copy.mkv")
    whole = dict(zip(pictures(film), shown_at(film)))
    seen = [(whole[m], t) for m, t in zip(pictures(dst), shown_at(dst)) if m in whole]
    assert len(seen) > 30 and max(abs(a - b) for a, b in seen) < 0.002


def test_sound_behind_the_last_readable_picture_is_kept(tmp_path, film):
    src, bad = tmp_path / "take.avi", tmp_path / "bad.avi"
    ff(
        "-t",
        2,
        "-i",
        film,
        "-f",
        "lavfi",
        "-i",
        "sine=300:d=4",
        "-map",
        "0:v",
        "-map",
        "1:a",
        *REORDERED,
        "-c:a",
        "pcm_s16le",
        src,
    )
    _spoiled(src, bad, slice(-1, None))
    pr = probe(D.repaired(bad, tmp_path / "copy.mkv"))
    assert float(pr["format"]["duration"]) == pytest.approx(4.0, abs=0.05)


def test_a_file_written_into_a_pipe_is_whole(tmp_path, film):
    src = tmp_path / "take.avi"
    with open(src, "wb") as f:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(film), "-c:v", "copy", "-c:a", "pcm_s16le", "-f", "avi", "-"],
            stdout=f,
            check=True,
        )
    assert int.from_bytes(src.read_bytes()[4:8], "little") in (0, 0xFFFFFFFF) and not D.cut_off(src)
    src.write_bytes(src.read_bytes()[:-3000])
    assert D.cut_off(src)


def test_a_header_that_counts_itself_is_no_cut(tmp_path, film):
    src = tmp_path / "take.avi"
    _copied(film, src)
    data = bytearray(src.read_bytes())
    data[4:8] = len(data).to_bytes(4, "little")  # eight bytes too many
    src.write_bytes(data)
    assert not D.cut_off(src)
    src.write_bytes(data[:-5000])
    assert D.cut_off(src)


def test_a_persons_own_note_beside_a_recording_is_left_alone(tmp_path):
    (tmp_path / D.SOURCE).write_bytes("Größe".encode("latin-1"))
    assert D.original(tmp_path / "take.mov") == str(tmp_path / "take.mov")
    dated = tmp_path / "clips" / "240615"  # a project of June 2024
    dated.mkdir(parents=True)
    (dated / D.SOURCE).write_text("my notes", encoding="utf-8")
    assert D.original(dated / "take.mov") == str(dated / "take.mov")
    ours = tmp_path / "clips" / D.folder_of("/there/take.avi")
    ours.mkdir(parents=True)
    (ours / D.SOURCE).write_text("/there/take.avi", encoding="utf-8")
    assert D.original(ours / "take.avi") == "/there/take.avi"


@pytest.mark.parametrize("order", [("avi", "mov"), ("mov", "avi"), ("mts", "mp4"), ("mp4", "mts")])
def test_an_avi_and_a_mov_are_joined_whole(tmp_path, film, order):
    """Their clocks count in other steps, so their streams cannot simply be put one after the other."""
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    take = tmp_path / "take"
    take.mkdir()
    for k, ext in enumerate(order):
        ff("-i", film, "-c:v", "copy", "-c:a", "copy" if ext in ("mts", "mp4") else "pcm_s16le", take / f"line{k}.{ext}")
    prof = load("talking-head", hardware="cpu")
    prof.values["ingest.clips"] = "line*"
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=prof)
    ctx.stage = "ingest"
    ing.ingest(ctx)
    doc = read_artifact(ctx.w("ingest.json"), "ingest")
    assert doc["duration"] == pytest.approx(8.0, abs=0.15) and [c["file"] for c in doc["clips"]] == [
        f"line{k}.{e}" for k, e in enumerate(order)
    ]
    at = shown_at(Path(doc["main"]))
    assert (
        len(at) == round(30 * doc["clips"][-1]["t1"]) and 240 <= len(at) <= 244 and max(b - a for a, b in zip(at, at[1:])) < 0.05
    )


def test_a_copy_goes_by_the_recording_it_was_made_of(tmp_path, film, ctx_factory):
    """The storyboard, the timeline of an editing program and the note that a voice was generated know the person's file."""
    from rushes import hearing, made_facts, nle
    from rushes.storyboard.pins import places

    ctx = ctx_factory()
    src = ctx.take / "take.avi"
    _copied(film, src)
    copy = ing.in_time(ctx, src)
    doc = {"main": str(copy), "cam": None, "offsets": {}}
    assert places(doc) == {"take.avi": 0.0}
    assert D.original(copy) == str(src) and D.original(src) == str(src)
    assert "original(" in Path(nle.__file__).read_text(encoding="utf-8")
    record = {"schema": "rushes.generated/1", "generated": True, "capability": "voice", "provider": "x", "asset": "take.avi"}
    (ctx.take / "take.avi.json").write_text(json.dumps(record), encoding="utf-8")
    assert made_facts.of_recordings(doc, ctx.take).found == made_facts.look(src, ctx.take, heard=True, filmed=True).found
    ctx.w("ingest.json").write_text(
        json.dumps({"schema": "rushes.ingest/2", "duration": 4.0, "width": 320, "height": 180, "fps": 30.0, **doc}), "utf-8"
    )
    assert [str(p) for p, _, _ in hearing.sources(ctx)] == [str(src)]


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
    assert (
        doc["fps"] == 30
        and Path(doc["main"]).name == "take.avi"
        and D.original(doc["main"]) == str(take / "take.avi")
        and not doc["vfr"]
    )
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
    assert len(ticks) >= (3 if part == 1 else 2)  # cut off, the edit ends after one sentence: 2.7 s
    assert [t for t in ticks if abs(t - round(t)) > 0.5 / 30 + 1e-3] == []  # within half a picture of the sound's own second
