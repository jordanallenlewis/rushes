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
@pytest.mark.skipif(sys.platform == "win32", reason="a backslash is a folder there")
def test_a_backslash_in_the_cache_folder_is_no_trouble(patches, tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "a\\b"))
    assert _pixels(patches, hdr.filters(patches), 512, 64).max() > 100


@needs_ffmpeg
def test_the_brightest_light_may_stand_only_in_the_pictures(tmp_path):
    f = tmp_path / "camera.mkv"
    light = "log-level=error:hdr10=1:max-cll=4000,400:master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(40000000,50)"
    done = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=gray:s=64x64:d=0.2", "-c:v", "libx265", "-pix_fmt",
                           "yuv420p10le", "-x265-params", light, *TAGS, CURVE["pq"], str(f)], check=False)  # fmt: skip
    if done.returncode:
        pytest.skip("this FFmpeg has no libx265")
    assert "pq-4000" in hdr.filters(f)
    turned = tmp_path / "turned.mov"  # the turn is said in the same place
    ff("-display_rotation", 90, "-i", f, "-c", "copy", "-tag:v", "hvc1", turned)
    assert "pq-4000" in hdr.filters(turned)
    from rushes.serve import media as served

    grey = np.asarray(
        __import__("PIL.Image").Image.open(__import__("io").BytesIO(served._poster_frame(turned, 0.0))).convert("RGB")
    )
    assert grey.mean() == pytest.approx(255 * _grey(0.502, "pq", 4000)[0], abs=4)


@needs_ffmpeg
def test_an_hdr_picture_converted_after_the_fit_has_the_same_colours(patches, tmp_path):
    """A 4K recording is scaled first, then converted; with a look in between it cannot be."""
    from rushes.hardware import mezzanine_encoder
    from rushes.media import Colour
    from rushes.render.compose import Source, WindowSources, compose_window
    from rushes.render.windows import Window

    enc, seen = mezzanine_encoder("ffv1", "yuv420p10le"), []
    for pre in ([], ["null"]):
        sources = WindowSources(fps=25.0, rate="25/1", width=256, height=32, pix_fmt="yuv420p10le", fit="crop", colour=Colour(),
                                base=[(0, Source(str(patches), 0, 1))], pre=pre, read_size=(512, 64))  # fmt: skip
        dst = tmp_path / f"w{len(seen)}.mkv"
        compose_window(Window(0.0, 0.04, 0, 1, ()), sources, None, enc, dst)
        vs = media.video_stream(media.probe(dst))
        assert (vs["color_space"], vs["color_transfer"]) == ("bt709", "bt709")
        seen.append(_pixels(dst, "null", 256, 32)[8:24].reshape(16, 8, 32, 3)[:, :, 8:24].mean((0, 2)))
    assert np.abs(seen[0] - seen[1]).max() < 1.5 and np.abs(seen[0] - 255 * PATCHES).max() < 6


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


@pytest.mark.e2e
@needs_ffmpeg
def test_a_pq_recording_is_finished_in_ordinary_colours(tmp_path):
    from rushes.cli import call

    take = tmp_path / "take"
    take.mkdir()
    grey = "drawbox=0:0:320:200:color=gray:t=fill"
    ff("-f", "lavfi", "-i", f"testsrc2=s=640x360:r=30:d=6,format=yuv420p10le,{grey}", "-i", SAMPLE / "take.mp4", "-t", 6,
       "-map", "0:v", "-map", "1:a", *TEN, *TAGS, CURVE["pq"], "-c:a", "aac", take / "take.mov")  # fmt: skip
    words = json.loads((SAMPLE / "transcript.json").read_text(encoding="utf-8"))["words"]
    (take / "transcript.json").write_text(json.dumps({"words": [w for w in words if w["t1"] < 5.9]}), encoding="utf-8")
    out = tmp_path / "out"
    env, _ = call(["run", str(take), "--profile", "talking-head", "--hardware", "cpu", "--no-report", "--out", str(out)])
    assert env["ok"], env["error"]
    vs = media.video_stream(media.probe(out / "out/master.mp4"))
    assert [vs.get(k) for k in ("color_space", "color_primaries", "color_transfer", "pix_fmt")] == ["bt709"] * 3 + ["yuv420p"]
    want = 255 * _grey(0.502, "pq")[0]
    seen = _pixels(out / "out/master.mp4", "scale=640:360", 640, 360, 0.5)[40:100, 40:140].mean((0, 1))
    assert abs(want - 128) > 30 and seen == pytest.approx([want] * 3, abs=5)
    sheet = _pixels(out / "out/contact.jpg", "crop=320:180:4:4", 320, 180)  # its first picture
    assert sheet[20:50, 20:70].mean((0, 1)) == pytest.approx([want] * 3, abs=8)
    # nothing converted lies about: the work folder is far smaller than a lossless copy (640 x 360 x 1.5 x 180 pictures)
    big = [
        p for p in (out / "work").rglob("*") if p.is_file() and p.suffix in (".mkv", ".mov", ".mp4") and p.stat().st_size > 5e6
    ]
    assert big == []


# Functions that hand a file to FFmpeg and do not convert it, because no picture of a recording reaches a person or a
# decision through them.
NOT_A_RECORDING = {
    "the sound only": """audio/chain.py::denoise footage_log.py::transcript look/frames.py::Video.voice media.py::r128 pipeline.py::_sound
        render/compose.py::join_audio render/compose.py::trim_audio render/sound_peaks.py::hold render/sound_peaks.py::hold.heard
        serve/media.py::_base_peaks speech_check.py::transcribe_master stages/audio.py::splice stages/audio.py::loudnorm_2pass
        stages/audio.py::_audio stages/audio.py::lay_music stages/cut.py::silence_pieces stages/ingest.py::_voice_track
        stages/ingest.py::ingest stages/qa.py::sound_gates stages/transcribe.py::align_ctc stages/transcribe.py::transcribe
        storyboard/check.py::Film._wave storyboard/read.py::voice_files sync_probe.py::_audio
        vendor/video_use/timeline_view.py::compute_envelope stages/qa.py::voice_lead_gate""",
    "a test picture, or a question to the graphics card": """bench.py::synthetic_clip devices.py::_check_encode hardware.py::_encoder_works
        hardware.py::gpu_vram_gb hardware.py::gpu_memory_mib hardware.py::gpu_programs engines/graphics.py::fake_engine.run
        serve/live_plan.py::grade.through""",
    "pictures Rushes drew or converted itself, on their way into a file": """engines/graphics.py::conform
        engines/graphics_cinetic.py::render_brief engines/matte.py::write_alpha engines/matte.py::write_rgb generate/__init__.py::_normalise_media
        generate/lumen.py::_child montage.py::_encode picture/camoverlay.py::render_run picture/camoverlay.py::render_morph
        stages/bokeh.py::_encoder stages/broll.py::bake_seams stages/graphics.py::_trim_clip stages/graphics.py::_slot_alpha
        stages/graphics.py::_over_backdrop stages/ingest.py::_generated_still stages/scenes.py::_draw stages/skin.py::_encoder
        stages/spokentype.py::quick_people stages/spokentype.py::faces_at stages/spokentype.py::draw_scene sting.py::render
        storyboard/films.py::paint thumbs/cutout.py::_still_clip thumbs/cutout.py::_still_batch_clip""",
    "a file Rushes made: a piece, a matte, an overlay, the master or a light copy (one also asks whether an intro is plain)": """draft_review.py::sample engines/matte.py::read_alpha
        engines/matte.py::read_rgb montage.py::hold_hashes montage.py::_decoded_frame render/compose.py::soften_part_join
        render/compose.py::hold_frame render/compose.py::encode_delivery risks.py::clips serve/live_plan.py::make_clip
        serve/storyboard.py::still showcase.py::assemble stages/broll.py::clip_rgb stages/qa.py::_qa_gray_frames stages/qa.py::_camera_moves
        stages/qa.py::gray_frames stages/qa.py::_screen_sample stages/qa.py::privacy_reocr_gate stages/qa.py::join_sheet
        stages/qa.py::edges_gates stages/qa.py::_overlay_alphas stages/qa.py::_alpha_health_pictures stages/qa.py::_master_frame
        stages/qa.py::_overlay_frame stages/qa.py::vmaf_scores stages/qa.py::contact_sheet storyboard/check.py::_rgba
        storyboard/read.py::still_of vendor/video_use/timeline_view.py::extract_frames""",
    "a still picture": "montage.py::mask_alpha stages/broll.py::_board_found",
    "times and checksums, or a copy whose colours stay what the file says: whoever reads it converts them": """display_times.py::_in_order
        display_times.py::_encoded media.py::_first_shown media.py::conformed_frame_count media.py::detect_runs render/hwdec.py::_pictures
        serve/looks.py::_start_of source_tags.py::without_source_tags source_tags.py::clean_copy stages/ingest.py::fit_rate
        stages/ingest.py::join_clips""",
    "the command around a filter graph that converts (run_chain) or filters its callers give": """draft.py::render_draft
        render/compose.py::_input render/compose.py::_write_window.add render/fastpath.py::encode stages/render.py::fast_path
        footage_log.py::_raw_frames stages/skin.py::_decode stages/skin.py::_decode_yuv""",
    "somebody else's finished video, looked at for its style": """look/frames.py::Video.each style_reference.py::shot_changes
        style_reference.py::edge_frames""",
}  # fmt: skip


def _unconverted() -> set[str]:
    import ast

    src, found = Path(hdr.__file__).parent, set()
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef)

    def own(node: ast.AST) -> list[ast.AST]:
        out, todo = [], list(ast.iter_child_nodes(node))
        while todo:
            x = todo.pop()
            if not isinstance(x, kinds):
                out.append(x)
                todo += ast.iter_child_nodes(x)
        return out

    def walk(node: ast.AST, text: str, rel: str, path: tuple[str, ...]) -> None:
        for c in ast.iter_child_nodes(node):
            here = (*path, c.name) if isinstance(c, (*kinds, ast.ClassDef)) else path
            if isinstance(c, kinds) and any(isinstance(x, ast.Constant) and x.value == "-i" for x in own(c)):
                if "hdr." not in str(ast.get_source_segment(text, c)):
                    found.add(f"{rel}::{'.'.join(here)}")
            walk(c, text, rel, here)

    for f in src.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        if '"-i"' in text:
            walk(ast.parse(text), text, f.relative_to(src).as_posix(), ())
    return found


def test_every_function_that_reads_pictures_converts_them_or_says_why_not():
    known = {name for names in NOT_A_RECORDING.values() for name in names.split()}
    found = _unconverted()
    assert len(found) > 50
    assert not (new := sorted(found - known)), (
        f"{new}: put hdr.then(path) into the filters, or say above why it reads no recording"
    )
    assert not (gone := sorted(known - found)), f"{gone} are gone, or convert now: take them out of the list"


@needs_ffmpeg
def test_the_storyboard_check_compares_an_hdr_recording_as_the_video_shows_it(patches):
    from rushes.storyboard.check import _still

    seen = _still(patches, 0.0, None)
    assert seen[32, 64 * 2 + 32] == pytest.approx(255 * PATCHES[2], abs=5)


@needs_ffmpeg
def test_the_search_in_the_footage_sees_ordinary_colours(tmp_path, monkeypatch):
    """`footage_log` hands its filters to one reader, so the list above cannot vouch for them."""
    from rushes import footage_log

    f, asked = tmp_path / "phone.mp4", []
    ff("-f", "lavfi", "-i", "color=gray:s=320x180:r=10:d=2,format=yuv420p10le", *TEN, *TAGS, CURVE["hlg"], f)
    want = 255 * _grey(0.502, "hlg")[0]
    assert next(footage_log._frames(f, (320, 180))).mean() == pytest.approx(want, abs=3)
    monkeypatch.setattr(footage_log, "_shot_scorer", lambda _d: lambda batch: asked.extend(batch) or [0.0] * len(batch))
    footage_log.find_shot(tmp_path, "a wall")
    assert asked and asked[0].mean() == pytest.approx(want, abs=3)
