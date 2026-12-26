"""HDR recordings come out in ordinary colours, the same ones wherever a picture of them is read (#1006)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from rushes import hdr, media
from rushes.render.compose import run_chain

from .conftest import SAMPLE

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
TAGS = ["-colorspace", "bt2020nc", "-color_primaries", "bt2020", "-color_trc"]
CURVE = {"hlg": "arib-std-b67", "pq": "smpte2084"}
TEN = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le"]


def ff(*args: object) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


# ---------------------------------------------------------------------------------------- the colours, by the standards
def _grey(level: float, kind: str, top: float = hdr.PEAK) -> np.ndarray:
    return hdr.convert(np.array([[level] * 3]), kind, top)[0]


@pytest.mark.parametrize("kind", ["hlg", "pq"])
def test_grey_card_and_white_come_out_where_the_standard_has_them(kind):
    """BT.2408: an 18 % grey card is signal 38 % in both, diffuse white 75 % in HLG and 58 % in PQ. On an ordinary screen
    the card is 26 of 203 cd/m2, white stays bright, and only the lights above it are pressed together."""
    card, white = _grey(0.38, kind), _grey({"hlg": 0.75, "pq": 0.58}[kind], kind)
    assert card == pytest.approx([(26 / 203) ** (1 / 2.4)] * 3, abs=0.01)
    assert 0.88 < white[0] < 0.93
    assert _grey(0.0, kind) == pytest.approx([0, 0, 0], abs=1e-6)
    assert _grey({"hlg": 1.0, "pq": 0.7518}[kind], kind) == pytest.approx([1, 1, 1], abs=0.002)


@pytest.mark.parametrize("top", [1000.0, 4000.0, 10000.0])
def test_grey_stays_grey_and_brighter_stays_brighter(top):
    at = np.linspace(0, 1, 400)
    for kind in ("hlg", "pq"):
        out = hdr.convert(np.repeat(at[:, None], 3, axis=1), kind, top)
        assert np.abs(out - out[:, :1]).max() < 1e-3
        assert (np.diff(out[:, 1]) >= -1e-6).all() and out.max() <= 1


def _hlg_of(shown: np.ndarray) -> np.ndarray:
    """The HLG BT.2020 signal of colours of an ordinary screen (0..1), white at 203 cd/m2: worked out here from BT.2100 and
    BT.2087, not with the module's own functions."""
    to_2020 = np.array([[0.6274, 0.3293, 0.0433], [0.0691, 0.9195, 0.0114], [0.0164, 0.0880, 0.8956]])
    light = shown**2.4 @ to_2020.T * 203
    y = light @ np.array([0.2627, 0.6780, 0.0593])
    scene = light / 1000 * np.maximum(y / 1000, 1e-9)[..., None] ** (1 / 1.2 - 1)
    a, b, c = 0.17883277, 0.28466892, 0.55991073
    return np.where(scene <= 1 / 12, np.sqrt(3 * scene), a * np.log(np.maximum(12 * scene - b, 1e-9)) + c)


PATCHES = np.array(
    [[0.1, 0.1, 0.1], [0.42, 0.42, 0.42], [0.66, 0.52, 0.44], [0.36, 0.25, 0.20], [0.3, 0.4, 0.6], [0.35, 0.5, 0.3], [0.6, 0.3, 0.3], [0.66, 0.6, 0.2]]
)  # fmt: skip


@pytest.fixture(scope="module")
def patches(tmp_path_factory) -> Path:
    """Skin, sky, leaves and greys as an HLG recording has them, 64 px each."""
    f = tmp_path_factory.mktemp("patches") / "patches.mkv"
    rgb = np.repeat(np.repeat(_hlg_of(PATCHES)[None], 64, axis=0), 64, axis=1)
    raw = np.round(rgb * 65535).astype("<u2").tobytes()
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", f"{64 * len(PATCHES)}x64", "-i", "-"]
    cmd += ["-vf", "scale=out_color_matrix=bt2020:out_range=tv,format=yuv420p10le", "-c:v", "ffv1"]
    subprocess.run([*cmd, *TAGS, CURVE["hlg"], "-color_range", "tv", str(f)], input=raw, check=True)
    return f


def _pixels(path: Path, vf: str, w: int, h: int, at: float = 0.0) -> np.ndarray:
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        *(["-ss", f"{at}"] if at else []),
        "-i",
        str(path),
        "-frames:v",
        "1",
        "-vf",
        f"{vf},format=rgb24",
    ]
    raw = subprocess.run([*cmd, "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(h, w, 3).astype(float)


@needs_ffmpeg
def test_skin_sky_and_leaves_match_a_reference_worked_out_apart(patches):
    out = _pixels(patches, hdr.filters(patches), 64 * len(PATCHES), 64)
    seen = np.array([out[16:48, 64 * k + 16 : 64 * k + 48].mean((0, 1)) for k in range(len(PATCHES))])
    assert np.abs(seen - 255 * PATCHES).max() < 5, np.round(seen - 255 * PATCHES, 1)


def test_the_table_is_fine_enough():
    """Between its points the table is read in a straight line: for colours a camera sees that is under one 8-bit step."""
    from scipy.interpolate import RegularGridInterpolator

    at = np.linspace(0, 1, hdr.SIZE)
    grid = hdr.convert(np.stack(np.meshgrid(at, at, at, indexing="ij"), axis=-1), "hlg")
    some = np.random.default_rng(1).random((20_000, 3))
    signal = _hlg_of(some.mean(1, keepdims=True) + 0.5 * (some - some.mean(1, keepdims=True)))
    off = np.abs(RegularGridInterpolator((at, at, at), grid)(signal) - hdr.convert(signal, "hlg")).max(1) * 255
    assert np.percentile(off, 99) < 1.5


@pytest.mark.parametrize(
    ("said", "peak"),
    [({}, 1000), ({"max_content": 900}, 1000), ({"max_luminance": "40000000/10000"}, 4000), ({"max_content": 0, "max_luminance": "20000000/10000"}, 2000), ({"max_content": 9000}, 10000), ({"max_content": "x/0"}, 1000)],
)  # fmt: skip
def test_the_brightest_light_a_file_was_made_for(said, peak):
    assert hdr.peak({"side_data_list": [said]}) == peak


# ------------------------------------------------------------------------------------------------------- how it is read
@needs_ffmpeg
def test_an_ordinary_recording_is_read_as_before(tmp_path):
    for name, more in (
        ("sdr.mp4", []),
        ("tagged.mp4", ["-colorspace", "bt709", "-color_trc", "bt709", "-color_primaries", "bt709"]),
    ):
        f = tmp_path / name
        ff("-f", "lavfi", "-i", "testsrc2=s=320x180:d=0.2", *TEN, *more, f)
        assert hdr.filters(f) == hdr.then(f) == hdr.first(f) == ""
        col = media.output_colour(media.video_stream(media.probe(f)))
        assert run_chain("0:v", 3, 2, 25.0, "o", col, path=str(f)) == run_chain("0:v", 3, 2, 25.0, "o", col)
    assert hdr.filters("") == hdr.filters(tmp_path / "gone.mov") == ""


def test_an_hdr_recording_is_delivered_as_bt709():
    for trc in CURVE.values():
        got = media.output_colour({"color_transfer": trc, "color_space": "bt2020nc", "color_primaries": "bt2020", "height": 480})
        assert (got.space, got.primaries, got.trc, got.src_range) == ("bt709", "bt709", "bt709", "tv")


@needs_ffmpeg
def test_the_conversion_needs_no_special_ffmpeg(patches, tmp_path, monkeypatch):
    """Not every FFmpeg has zscale. The table is made again when somebody empties the cache."""
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "it's a: cache"))
    chain = hdr.filters(patches)
    names = {part.partition("=")[0] for part in chain.replace(str(tmp_path), "").split(",")}
    assert names == {"scale", "format", "lut3d", "setparams"}
    assert _pixels(patches, chain, 512, 64).max() > 100
    shutil.rmtree(tmp_path / "it's a: cache")
    assert _pixels(patches, hdr.filters(patches), 512, 64).max() > 100


@needs_ffmpeg
def test_an_hdr_camera_beside_an_older_recording_gets_its_colours(patches):
    """The main recording is SD video (BT.601): the camera's pictures go on into that matrix."""
    sd = media.output_colour({"height": 480})
    chain = run_chain("0:v", 0, 1, 25.0, "o", sd, path=str(patches))
    assert sd.matrix == "smpte170m" and chain.endswith("range=tv[o]")
    vf = chain.removeprefix("[0:v]").removesuffix("[o]") + ",scale=in_color_matrix=smpte170m:in_range=tv"
    out = _pixels(patches, vf, 512, 64)
    assert out[32, 64 * 2 + 32] == pytest.approx(255 * PATCHES[2], abs=5)


# ----------------------------------------------------------------------------------------------------------- a whole run
SHIM = """#!/bin/sh
{ prev=; for a in "$@"; do printf '%s\\037' "$a"
  case "$prev" in -filter_complex_script|-/filter_complex|-filter_script:v|-/vf) tr '\\n' ' ' < "$a"; printf '\\037';; esac
  prev=$a; done; printf '\\036'; } >> "$FFLOG"
exec "$REAL_FFMPEG" "$@"
"""


def _picture_reads(log: Path, *files: str) -> tuple[list[str], list[str]]:
    """The commands that read a picture of ``files``: those that convert it, and those that do not."""
    good, bad = [], []
    for args in (c.split("\x1f") for c in log.read_text(encoding="utf-8", errors="replace").split("\x1e")):
        inputs = [b for a, b in zip(args, args[1:]) if a == "-i"]
        maps = [b for a, b in zip(args, args[1:]) if a == "-map"]
        if not any(i.endswith(f) for i in inputs for f in files) or "-vn" in args:
            continue
        if maps and all(":a" in m for m in maps) or ("-af" in args and "-vf" not in args):
            continue
        text = " ".join(args)
        (good if "lut3d=" in text else bad).append(text)
    return good, bad


@pytest.mark.e2e
@needs_ffmpeg
@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in for ffmpeg is a shell script")
def test_every_picture_read_of_a_run_is_converted(tmp_path):
    """A talk and a clip over it, both HDR: the storyboard, the edit, thumbnails, the contact sheet and a Short. A stand-in
    for ffmpeg writes every command down, so a read somebody adds later without the conversion fails here."""
    take = tmp_path / "take"
    take.mkdir()
    seconds = 14
    grey = "drawbox=0:0:320:200:color=gray:t=fill"  # signal 50 %: 143 of 255 on an ordinary screen, 128 unconverted
    ff("-f", "lavfi", "-i", f"testsrc2=s=640x360:r=30:d={seconds},format=yuv420p10le,{grey}", "-i", SAMPLE / "take.mp4", "-t", seconds,
       "-map", "0:v", "-map", "1:a", *TEN, *TAGS, CURVE["hlg"], "-c:a", "aac", take / "take.mov")  # fmt: skip
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=5,format=yuv420p10le", *TEN, *TAGS, CURVE["pq"], take / "city.mov")
    words = json.loads((SAMPLE / "transcript.json").read_text(encoding="utf-8"))["words"]
    side = {"words": [w for w in words if w["t1"] < seconds - 0.5]}
    (take / "transcript.json").write_text(json.dumps(side), encoding="utf-8")
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "shorts": [{"from": 1, "to": 2}]}), encoding="utf-8")
    style = tmp_path / "style.toml"
    style.write_text(
        'description = "t"\nextends = "talking-head"\n[broll.inserts.city]\nfile = "city*"\nphrases = ["sample"]\n', "utf-8"
    )
    shim, log = tmp_path / "bin", tmp_path / "ffmpeg.log"
    shim.mkdir()
    (shim / "ffmpeg").write_text(SHIM, encoding="utf-8")
    (shim / "ffmpeg").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{shim}{os.pathsep}{os.environ['PATH']}",
        "FFLOG": str(log),
        "REAL_FFMPEG": str(shutil.which("ffmpeg")),
    }

    def rushes(*args: object) -> str:
        done = subprocess.run(
            [sys.executable, "-m", "rushes", *map(str, args)], env=env, capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, done.stderr[-3000:]
        return done.stdout + done.stderr

    out = tmp_path / "out"
    alone = tmp_path / "alone"  # one recording: its transcript is known, so nothing has to listen to it
    alone.mkdir()
    for name in ("take.mov", "transcript.json"):
        shutil.copy(take / name, alone / name)
    board = rushes("storyboard", "make", alone, "--sketch", "--profile", style, "--out", tmp_path / "board")
    assert "was recorded in HDR" in board
    rushes("run", take, "--profile", style, "--hardware", "cpu", "--out", out)
    shutil.copytree(out, tmp_path / "blur", symlinks=True)
    blur = ("--set", "shorts.fit=blur", "--from", "shorts")
    rushes("run", take, "--profile", style, "--hardware", "cpu", "--out", tmp_path / "blur", *blur)
    good, bad = _picture_reads(log, "take.mov", "city.mov")
    assert bad == []
    assert len(good) >= 20

    master = media.video_stream(media.probe(out / "out/master.mp4"))
    assert [master.get(k) for k in ("color_space", "color_primaries", "color_transfer", "pix_fmt")] == ["bt709"] * 3 + ["yuv420p"]
    want = 255 * _grey(0.502, "hlg")[0]
    light = next((alone / "_rushes/.look").glob("*/light/000.mp4"))
    looks = {p: _pixels(p, "scale=640:360", 640, 360, 0.5)[40:100, 40:140].mean((0, 1)) for p in (out / "out/master.mp4", light)}
    looks[out / "out/thumbnail_1.jpg"] = _pixels(out / "out/thumbnail_1.jpg", "scale=640:360", 640, 360)[60:90, 60:100].mean(
        (0, 1)
    )
    short = _pixels(tmp_path / "blur/out/short_1.mp4", "scale=540:960", 540, 960, 0.5)
    looks[Path("short")] = short[960 // 2 - 120 : 960 // 2 - 60, 40:200].mean((0, 1))
    for path, seen in looks.items():
        assert seen == pytest.approx([want] * 3, abs=6), (path, seen)
    assert not [p for p in (out / "work").rglob("*") if p.suffix in (".mkv", ".mov") and p.name.startswith("take")]  # no copy


@needs_ffmpeg
def test_the_steps_that_need_a_model_see_the_same_colours(tmp_path):
    """Skin, cut-out, blur, the close-up and the light meter read a grey of 50 % as every other step does; no model is
    needed to read a picture."""
    from rushes.engines.matte import decode_range
    from rushes.exposure import decode_frame
    from rushes.media import output_colour, probe, video_stream
    from rushes.stages import bokeh, skin
    from rushes.stages.layout import render_face
    from rushes.sync_probe import _frames

    f, size = tmp_path / "phone.mp4", (320, 180)
    ff("-f", "lavfi", "-i", "color=gray:s=320x180:r=30:d=1,format=yuv420p10le", *TEN, *TAGS, CURVE["hlg"], f)
    col = output_colour(video_stream(probe(f)))
    want = 255 * _grey(0.502, "hlg")[0]
    luma = 64 + 876 * want / 255
    seen = {
        "skin": next(skin._decode(f, 5, 6, 30.0, col, "rgb24", size)),
        "cut-out": next(decode_range(f, 5, 6, 30.0)),
        "light": decode_frame(f, 0.2),
        "lips": next(_frames(f, 0.0, 0.5)),
    }
    for name, rgb in seen.items():
        assert rgb.mean((0, 1)) == pytest.approx([want] * 3, abs=3), name  # 128 unconverted; 10 bits to RGB rounds a step or two
    planes = {
        "skin": next(skin._decode_yuv(f, 5, 6, 30.0, col, "yuv420p10le", size)),
        "blur": next(bokeh._planes(f, 5, 6, 30.0, bokeh.layout(bokeh.planar_fmt("yuv420p10le")), size)),
    }
    for name, yuv in planes.items():
        assert yuv[0].mean() == pytest.approx(luma, abs=3) and yuv[1].mean() == pytest.approx(512, abs=2), name
    render_face([{"path": str(f), "f0": 5, "frames": 2}], (0, 0, 160, 90), (160, 90), 30.0, col, tmp_path / "face.mkv")
    assert _pixels(tmp_path / "face.mkv", "null", 160, 90)[45, 80] == pytest.approx([want] * 3, abs=2)
