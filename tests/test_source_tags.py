"""What a phone or camera wrote into a recording (position, device, owner, time, timecode, chapters) stays out of every
file the user publishes or shares. All values here are invented."""

from __future__ import annotations

import ast
import json
import subprocess
import zipfile
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes import nle, risks, select_compare, showcase
from rushes.hardware import EncoderChoice
from rushes.media import probe
from rushes.render import fastpath
from rushes.render.compose import encode_delivery
from rushes.source_tags import clean_copy

from .conftest import has_ffmpeg

needs_ffmpeg = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
FPS, FRAMES = 30.0, 30
PLACE, OWNER, WHEN = "+12.3456-098.7654/", "Invented Owner", "2001-02-03T04:05:06"
MARKS = [PLACE, OWNER, WHEN[:10], "Invented Model", "Invented Chapter", "04:05:06:07"]
CPU = EncoderChoice("cpu", "libx264", cargs=("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"))


def _ffmpeg(*args) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, args)], check=True)


def _phone_clip(path: Path, *, rotate: int = 0, seconds: float = 2.0) -> Path:
    """A short phone-like recording with everything a phone and a camera write about themselves."""
    plain, meta = path.with_name(f"{path.stem}-plain.mov"), path.with_suffix(".txt")
    _ffmpeg(
        *("-f", "lavfi", "-i", f"testsrc2=s=320x180:r=30:d={seconds}", "-f", "lavfi", "-i", f"sine=d={seconds}:r=48000"),
        *("-c:v", "libx264", "-preset", "ultrafast", "-bf", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", plain),
    )
    tags = {"location": PLACE, "com.apple.quicktime.location.ISO6709": PLACE, "artist": OWNER, "comment": OWNER}
    tags |= {"make": OWNER, "model": "Invented Model", "creation_time": f"{WHEN}Z"}
    lines = [";FFMETADATA1", *(f"{k}={v}" for k, v in tags.items())]
    lines += ["[CHAPTER]", "TIMEBASE=1/1000", "START=0", f"END={round(seconds * 1000)}", "title=Invented Chapter"]
    meta.write_text("\n".join(lines) + "\n")
    _ffmpeg(
        *(("-display_rotation", rotate) if rotate else ()),
        *("-i", plain, "-i", meta, "-map", "0", "-map_metadata", "1", "-map_chapters", "1", "-c", "copy"),
        *("-timecode", "04:05:06:07", "-metadata:s:v", f"handler_name={OWNER}", "-metadata:s:a:0", "language=eng"),
        *("-movflags", "use_metadata_tags", path),
    )
    plain.unlink()
    assert set(_leaks(path)) >= {*MARKS, "data track", "chapters"}  # the clip does carry it all
    return path


def _leaks(path: Path) -> list[str]:
    """Which invented marks are in the file, in what ffprobe reads or in its raw bytes, plus data tracks and chapters."""
    out = ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-show_chapters", "-of", "json", str(path)]
    doc = json.loads(subprocess.run(out, capture_output=True, text=True, check=True).stdout)
    raw = path.read_bytes()
    del doc["format"]["filename"]
    text = json.dumps(doc)
    found = [m for m in MARKS if m in text or m.encode() in raw]
    found += ["data track"] if any(s["codec_type"] == "data" for s in doc["streams"]) else []
    return found + (["chapters"] if doc["chapters"] else [])


def _sound(path: Path, seconds: float = FRAMES / FPS) -> Path:
    sf.write(str(path), np.zeros((round(48000 * seconds), 2), np.float32), 48000)
    return path


@needs_ffmpeg
@pytest.mark.parametrize("rotate", [0, 90])
def test_a_delivery_carries_nothing_the_camera_wrote(ctx_factory, tmp_path, rotate):
    """The single-pass master and the draft (the recording is ffmpeg's first input), and the picture stays upright."""
    src = _phone_clip(tmp_path / "phone.mov", rotate=rotate)
    ctx = ctx_factory(**{"hardware.encode": "cpu"})
    ctx.work.mkdir(parents=True, exist_ok=True)
    dst = ctx.o("master.mp4")
    dst.parent.mkdir(parents=True, exist_ok=True)
    graph = f"[0:v]trim=end_frame={FRAMES},setpts=N/30/TB,format=yuv420p[v]"
    fastpath.encode(ctx, graph, [["-i", str(src)]], _sound(tmp_path / "mix.wav"), FPS, FRAMES, dst, choices=[CPU])
    assert _leaks(dst) == []
    v = probe(dst)["streams"][0]
    assert (v["width"], v["height"]) == ((180, 320) if rotate else (320, 180)) and not v.get("side_data_list")


@needs_ffmpeg
def test_a_joined_delivery_carries_nothing_the_camera_wrote(tmp_path):
    """The window path's encode (master, Shorts, a worker's encode), given a tagged picture file."""
    src, dst = _phone_clip(tmp_path / "phone.mov"), tmp_path / "short_1.mp4"
    encode_delivery(src, _sound(tmp_path / "mix.wav"), CPU, dst, fps=FPS, frames=FRAMES)
    assert _leaks(dst) == []


@needs_ffmpeg
def test_review_clips_and_the_showcase_carry_nothing_the_camera_wrote(tmp_path):
    src = _phone_clip(tmp_path / "phone.mov")
    risks.clips(src, [{"t0": 0.2, "t1": 1.0}], tmp_path / "clips")
    assert _leaks(tmp_path / "clips" / "1.mp4") == []
    assert _leaks(showcase.assemble([src], ["Raw"], tmp_path / "showcase.mp4")) == []


@needs_ffmpeg
def test_compare_cuts_carry_nothing_the_camera_wrote(tmp_path, monkeypatch):
    src, dst = _phone_clip(tmp_path / "phone.mov"), tmp_path / "A.mp4"
    pieces = [{"rush": "main", "src0": 0.0, "src1": 1.0, "out0": 0.0, "out1": 1.0, "f0": 0, "f1": 30, "sids": [0]}]
    kept = []
    monkeypatch.setattr(select_compare.shutil, "rmtree", lambda d: kept.extend(sorted(Path(d).glob("*.mp4"))))
    select_compare.render_proxy(
        {"main": str(src)}, _sound(tmp_path / "voice.wav", 2.0), {"out_fps": FPS, "pieces": pieces}, dst, 90
    )
    assert [_leaks(f) for f in [*kept, dst]] == [[], []]


def _export(ctx_factory, tmp_path, monkeypatch, media: list[Path]) -> tuple[dict, zipfile.ZipFile]:
    clips = [nle.Clip(f.name, str(f), i * FRAMES, FRAMES, 0, {}) for i, f in enumerate(media)]
    tl = nle.Layered(FPS, 320, 180, [nle.Track("V1 cut", "video", clips)], None, [])
    monkeypatch.setattr(nle, "build", lambda ctx, **k: tl)
    info = nle.export_zip(ctx_factory(), "premiere", tmp_path / "edit.zip")
    return info, zipfile.ZipFile(tmp_path / "edit.zip")


def _packets(path: Path, stream: str) -> str:
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:{stream}:0", "-c", "copy", "-f", "streamhash", "-"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip


@needs_ffmpeg
def test_the_recordings_in_an_nle_zip_are_cleaned_without_a_new_encode(ctx_factory, tmp_path, monkeypatch):
    src = _phone_clip(tmp_path / "phone.mov", rotate=90)
    before = src.read_bytes()
    song = tmp_path / "song.flac"  # a music track's artist is its credit
    _ffmpeg("-f", "lavfi", "-i", "sine=d=1", "-metadata", "artist=Some Band", song)
    info, z = _export(ctx_factory, tmp_path, monkeypatch, [src, song])
    z.extractall(tmp_path / "unzipped")
    got = tmp_path / "unzipped" / "media" / "phone.mov"
    assert info["missing"] == info["withheld"] == [] and _leaks(got) == []
    assert [_packets(got, s) for s in "va"] == [_packets(src, s) for s in "va"]  # the same coded picture and sound
    old, new = probe(src)["streams"], probe(got)["streams"]
    assert new[0]["side_data_list"][0]["rotation"] == old[0]["side_data_list"][0]["rotation"] != 0
    assert [(s["start_time"], s["duration"]) for s in new] == [(s["start_time"], s["duration"]) for s in old[:2]]
    assert new[1]["tags"]["language"] == "eng"
    assert z.read("media/song.flac") == song.read_bytes()
    assert src.read_bytes() == before and sorted(p.name for p in tmp_path.glob("*edit.zip*")) == ["edit.zip"]


@needs_ffmpeg
@pytest.mark.parametrize(
    ("name", "codecs"),
    [
        ("camera.mxf", ("-c:v", "mpeg2video", "-c:a", "pcm_s16le")),
        ("camera.mts", ("-c:v", "libx264", "-c:a", "ac3")),
        ("capture.mkv", ("-c:v", "libx264", "-c:a", "flac")),
        ("camera.avi", ("-c:v", "mjpeg", "-c:a", "pcm_s16le")),
    ],
)
def test_every_kind_of_recording_can_be_cleaned(tmp_path, name, codecs):
    src, dst = tmp_path / name, tmp_path / f"clean-{name}"
    # the sound starts later than the picture: that distance is what keeps the lips in sync
    _ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=2", "-itsoffset", "0.2" if name == "capture.mkv" else "0"),
        *("-f", "lavfi", "-i", "sine=d=1.8:r=48000", *codecs, "-pix_fmt", "yuv420p", "-strict", "-1"),
        *("-metadata", f"comment={PLACE}", "-metadata", f"title={OWNER}", src),
    )
    assert clean_copy(src, dst) and _leaks(dst) == []
    assert _packets(src, "v") == _packets(dst, "v")


@needs_ffmpeg
def test_a_recording_that_cannot_be_cleaned_is_left_out_of_the_zip(ctx_factory, tmp_path, monkeypatch):
    src = _phone_clip(tmp_path / "phone.mov")
    monkeypatch.setattr("rushes.nle.clean_copy", lambda src, dst: False)
    info, z = _export(ctx_factory, tmp_path, monkeypatch, [src])
    assert info["withheld"] == [str(src)] and info["media"] == 0 and "media/phone.mov" not in z.namelist()


# Encodes with no recording among their inputs: drawn frames on a pipe and generated silence.
DRAWN = {("montage", "_encode"), ("sting", "render")}
SAFE = {"DROP", "ffmpeg", "delivery_encode"}  # rushes.source_tags.DROP, rushes.render.ff's two functions


def test_every_encoder_of_a_finished_file_drops_the_source_tags():
    """A function that writes AAC sound or a faststart file makes something to share: it must run through
    ``rushes.render.ff`` or add ``source_tags.DROP`` (or be in ``DRAWN``, with no recording as input)."""
    import rushes

    root = Path(rushes.__file__).parent
    seen, bad = set(), []
    for f in sorted(root.rglob("*.py")):
        for fn in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(fn, ast.FunctionDef):
                continue
            nodes = list(ast.walk(fn))
            if not {n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)} & {"aac", "+faststart"}:
                continue
            names = {n.id for n in nodes if isinstance(n, ast.Name)} | {n.attr for n in nodes if isinstance(n, ast.Attribute)}
            where = (f.relative_to(root).with_suffix("").as_posix(), fn.name)
            if where in DRAWN:
                seen.add(where)
            elif "-i" in {n.value for n in nodes if isinstance(n, ast.Constant)} and not names & SAFE:
                bad.append(where)
    assert bad == [] and seen == DRAWN
