"""Recordings with uneven frame times (a screen recorder writes a picture only when something changes): every picture
read gives exactly the planned frames, and the ones that stood at that moment (#370)."""

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from rushes.artifacts import write_artifact
from rushes.hardware import mezzanine_encoder
from rushes.media import cfr_filter, count_frames, keyframe_gap_s, picture_end, probe
from rushes.pipeline import Ctx, StageFailed
from rushes.profiles import load
from rushes.render.compose import Source, WindowSources, compose_window
from rushes.render.windows import Window

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg missing")
W, H, FPS = 160, 90, 30.0
TIMES = (0, 0.1, 0.2, 0.5, 1.0, 1.1, 9.0, 9.1, 9.2)  # nothing changes for eight seconds, then again after 9.2 s


def _ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, args)], check=True)


def screen(path: Path, sound: float, times=TIMES) -> Path:
    """A small screen recording: one grey level per picture, pictures at ``times``, ``sound`` seconds of sound."""
    at = "+".join(f"eq(N,{i})*{t:.6f}" for i, t in enumerate(times))
    _ff(
        *("-f", "lavfi", "-i", f"color=s={W}x{H}:r=1000,trim=end_frame={len(times)}"),
        *("-f", "lavfi", "-i", f"sine=d={sound}:sample_rate=48000"),
        *("-vf", f"geq=lum='30+N*20':cb=128:cr=128,setpts='({at})/TB'", "-fps_mode", "vfr", "-enc_time_base", "1/1000"),
        *("-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", path),
    )
    return path


def grey(*args) -> list[int]:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", *map(str, args), "-an", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, W * H).mean(axis=1).round().astype(int).tolist()


def wanted(path: Path, f0: int, n: int) -> list[int]:
    """The pictures of a decode from the very start, the last one held."""
    whole = grey("-i", path, "-vf", cfr_filter(FPS))
    return (whole + [whole[-1]] * (f0 + n))[f0 : f0 + n]


def window(path: Path, f0: int, n: int, dst: Path, tail_clone: int = 2) -> list[int]:
    S = WindowSources(FPS, "30/1", W, H, "yuv420p", [(0, Source(str(path), f0, n, tail_clone))])
    compose_window(Window(0, n / FPS, 0, n, ()), S, None, mezzanine_encoder("ffv1", "yuv420p"), dst)
    return grey("-i", dst)


@pytest.mark.parametrize("name", ["screen.mp4", "screen.mkv"])
def test_a_read_that_starts_while_nothing_changes_shows_the_picture_that_stood(tmp_path, name):
    rec = screen(tmp_path / name, 9.3)
    want = wanted(rec, 180, 92)
    assert len(set(want)) == 2  # the old picture until 9.0 s, then the next one
    assert window(rec, 180, 92, tmp_path / "w.mkv") == want


@pytest.mark.parametrize("rate", ["30000/1001", "24000/1001", "25/1", "60000/1001"])
def test_other_frame_rates_read_the_same_pictures(tmp_path, rate):
    a, b = map(int, rate.split("/"))
    rec = screen(tmp_path / "screen.mkv", 9.3)
    whole = grey("-i", rec, "-vf", cfr_filter(a / b))
    for f0 in (37, 200):
        want = (whole + [whole[-1]] * 900)[f0 : f0 + 90]
        S = WindowSources(a / b, rate, W, H, "yuv420p", [(0, Source(str(rec), f0, 90))])
        compose_window(Window(0, 90 * b / a, 0, 90, ()), S, None, mezzanine_encoder("ffv1", "yuv420p"), tmp_path / "w.mkv")
        assert grey("-i", tmp_path / "w.mkv") == want


def test_the_steps_beside_the_render_read_the_same_pictures(tmp_path):
    """The matte, skin, bokeh and the close-ups lie over the render's frames: they start in the same still stretch."""
    from rushes.engines.matte import decode_range
    from rushes.hardware import mezzanine_pix_fmt
    from rushes.media import output_colour
    from rushes.picture import camoverlay, yuv
    from rushes.stages import bokeh, layout, skin

    rec = screen(tmp_path / "screen.mkv", 9.3)
    want = wanted(rec, 180, 92)

    def near(frames):
        got = [float(np.asarray(f, np.float32).mean()) for f in frames]
        assert len(got) == 92
        assert len({round(g) for g in got}) == 2 and [round(g) for g in got].index(round(got[-1])) == want.index(want[-1])

    near(decode_range(rec, 180, 272, FPS))
    col = output_colour(None, H)
    near(p[0] for p in skin._decode_yuv(rec, 180, 272, FPS, col, mezzanine_pix_fmt(None), (W, H), 1))
    near(p[0] for p in bokeh._planes(rec, 180, 272, FPS, yuv.layout("yuv420p"), (W, H)))
    src = {"path": str(rec), "f0": 180, "frames": 92}
    near(camoverlay._decode(src, (0, 0, W, H), (W, H), FPS, "rgb24"))
    layout.render_face([src], (0, 0, W, H), (W, H), FPS, col, tmp_path / "face.mkv")
    assert len(set(grey("-i", tmp_path / "face.mkv"))) == 2


@pytest.mark.parametrize("name", ["screen.mp4", "screen.mkv"])
def test_the_picture_ends_where_its_last_frame_does(tmp_path, name):
    """Matroska gives no length per stream; ffprobe then answers with the file's, which the sound runs on to."""
    rec = screen(tmp_path / name, 12)
    assert picture_end(probe(rec), rec) == pytest.approx(9.2 + 1 / 30, abs=0.04)


def test_a_window_past_the_last_picture_holds_it_and_says_so(tmp_path, monkeypatch):
    """A project read by an older version knows nothing of the early end: the planned frames come all the same."""
    said = []
    monkeypatch.setattr("rushes.render.compose.log", said.append)
    rec = screen(tmp_path / "screen.mkv", 9.3)
    assert window(rec, 249, 40, tmp_path / "w.mkv") == wanted(rec, 249, 40)
    assert len(said) == 1 and "WARNING" in said[0] and "screen.mkv" in said[0] and "held for" in said[0]
    late = screen(tmp_path / "late.mkv", 14)
    assert window(late, 330, 60, tmp_path / "w2.mkv") == wanted(late, 330, 60)  # all of it after the last picture


def test_a_recording_that_cannot_be_decoded_still_fails(tmp_path):
    rec = screen(tmp_path / "screen.mkv", 9.3)
    data = bytearray(rec.read_bytes())
    data[len(data) // 6 :] = b"\0" * (len(data) - len(data) // 6)
    rec.write_bytes(data)
    with pytest.raises((StageFailed, subprocess.CalledProcessError)):
        window(rec, 180, 60, tmp_path / "w.mkv")


@pytest.mark.parametrize("path", ["fast", "windows"])
def test_an_edit_to_the_end_of_a_screen_recording_renders(tmp_path, path):
    from rushes import overlays
    from rushes.stages.cut import timeline
    from rushes.stages.ingest import ingest
    from rushes.stages.render import render

    take = tmp_path / "take"
    take.mkdir()
    screen(take / "screen.mkv", 10)
    prof = load("talking-head", hardware="cpu", overrides=[f"render.width={W}", f"render.height={H}"])
    prof.values.update({"matte.enabled": False, "skin.enabled": False, "bokeh.enabled": False, "graphics.enabled": True})
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=prof)
    ctx.stage = "ingest"
    ingest(ctx)
    ing = json.loads(ctx.w("ingest.json").read_text())
    assert ing["vfr"] is True and any("last picture held" in w for w in ing["warnings"])
    fps = 30.0
    pieces = [{"src0": 0.3, "src1": 1.0, "sids": [0]}, {"src0": 5.0, "src1": ing["duration"], "sids": [1]}]
    runtime = timeline(pieces, fps)
    edl = {"engine": "words", "fps": fps, "out_fps": fps, "source": ing["main"], "pieces": pieces, "runtime": runtime}
    edl |= {"source_duration": ing["duration"], "cut_sentences": [], "kept_sentences": [0, 1], "chapters": [], "reject": []}
    write_artifact(ctx.w("edl.json"), "edl", edl | {"warnings": []})
    plan = {"layout": "single", "fit": "pad", "pre": [], "width": W, "height": H, "pip": None, "plugins_skipped": []}
    write_artifact(ctx.w("picture.json"), "picture", plan)
    _ff("-f", "lavfi", "-i", f"sine=f=220:sample_rate=48000:d={runtime}", "-c:a", "pcm_f32le", ctx.w("mix.wav"))
    if path == "windows":
        still = tmp_path / "g.png"
        _ff("-f", "lavfi", "-i", "color=c=white:s=64x64", "-frames:v", "1", still)
        ctx.stage = "graphics"
        overlays.register(ctx, "g", "graphic", 0.3, 0.6, (0.1, 0.1, 0.2, 0.2), still, 0)
    ctx.stage = "render"
    render(ctx)
    master = json.loads(ctx.o("master.json").read_text())
    assert master["path"] == path
    assert count_frames(ctx.o("master.mp4")) == master["frames"] == round(runtime * fps)


@pytest.mark.parametrize(
    "name, codec",
    [("a.mts", "libx264"), ("ts-named.mp4", "libx264"), ("a.mpg", "mpeg2video"), ("a.avi", "mjpeg"), ("a.avi", "libx264")],
)
def test_every_container_gives_the_pictures_of_a_decode_from_the_start(tmp_path, name, codec):
    """An MPEG stream has no index: a seek lands anywhere, and the next keyframe would be shown for every picture before
    it. An AVI file counts in frames, where a whole second is no whole number at 29.97 frames a second."""
    from rushes.engines.matte import decode_range

    rec, fps = tmp_path / name, 30000 / 1001
    _ff("-f", "lavfi", "-i", f"testsrc2=s={W}x{H}:r=30000/1001:d=12", "-pix_fmt", "yuvj420p" if codec == "mjpeg" else "yuv420p",
        *("-g", 60, "-c:v", codec, "-q:v", 3), *(["-f", "mpegts"] if name in ("a.mts", "ts-named.mp4") else []), rec)  # fmt: skip

    def sums(*args):
        cmd = ["ffmpeg", "-v", "error", *map(str, args), "-an", "-pix_fmt", "rgb24", "-f", "framemd5", "-"]
        text = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
        return [line.rpartition(",")[2].strip() for line in text.splitlines() if not line.startswith("#")]

    whole = sums("-copyts", "-start_at_zero", "-i", rec, "-vf", f"{cfr_filter(fps)}:start_time=0")
    assert len(set(whole)) >= 355
    assert keyframe_gap_s(rec) < 3
    for f0 in (30, 31, 90, 100, 200, 301):
        got = [hashlib.md5(f.tobytes()).hexdigest() for f in decode_range(rec, f0, f0 + 25, fps)]
        assert got == whole[f0 : f0 + 25], f0
        if codec != "mjpeg":  # (full range comes out of the render as limited range)
            S = WindowSources(fps, "30000/1001", W, H, "yuv420p", [(0, Source(str(rec), f0, 25))])
            compose_window(Window(0, 25 / fps, 0, 25, ()), S, None, mezzanine_encoder("ffv1", "yuv420p"), tmp_path / "w.mkv")
            assert sums("-i", tmp_path / "w.mkv") == whole[f0 : f0 + 25], f0
