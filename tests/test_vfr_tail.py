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
from rushes.media import cfr_filter, conformed_frame_count, count_frames, keyframe_gap_s, picture_end, probe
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


@pytest.mark.parametrize("end_ms", [0, 200, 201])
def test_the_last_picture_is_held_when_eof_is_at_or_before_its_frame(end_ms):
    """The three pictures start at 0, 100 and 200 ms. Change only the end timestamp at 300 ms (#1303)."""
    src = ("-f", "lavfi", "-i", f"color=s={W}x{H}:r=10:d=0.3,geq=lum=30+N*20:cb=128:cr=128")
    first, second, last = grey(*src)
    assert grey(*src, "-vf", cfr_filter(FPS)) == [first] * 3 + [second] * 3 + [last] * 3
    early = f"settb=1/1000,setpts='if(gt(PTS,200),{end_ms},PTS)'"
    vf = f"{early},{cfr_filter(FPS)}:start_time=0,tpad=stop_mode=clone:stop=12,trim=start_pts=2:end_pts=15"
    assert grey(*src, "-vf", vf, "-fps_mode", "passthrough") == [first] + [second] * 3 + [last] * 9


def test_a_faster_recording_keeps_its_length_and_its_last_picture_for_a_hold(tmp_path):
    """At 30 fps picture 5 of the 60 fps recording rounds to frame 3, just outside the three-frame clip."""
    rec = tmp_path / "fast.mp4"
    src = f"color=s={W}x{H}:r=60:d=0.1,geq=lum=30+N*20:cb=128:cr=128"
    _ff("-f", "lavfi", "-i", src, "-c:v", "libx264", rec)
    pictures = grey("-i", rec)
    assert count_frames(rec) == 6
    assert conformed_frame_count(rec, FPS) == 3
    assert window(rec, 0, 5, tmp_path / "held.mkv") == pictures[::2] + [pictures[-1]] * 2


@pytest.mark.parametrize("name", ["screen.mp4", "screen.mkv"])
def test_a_read_that_starts_while_nothing_changes_shows_the_picture_that_stood(tmp_path, name):
    rec = screen(tmp_path / name, 9.3)
    want = wanted(rec, 180, 92)
    assert len(set(want)) == 2  # the old picture until 9.0 s, then the next one
    assert window(rec, 180, 92, tmp_path / "w.mkv") == want


@pytest.mark.parametrize("rate", ["30000/1001", "24000/1001", "25/1", "60000/1001"])
def test_other_frame_rates_read_the_same_pictures(tmp_path, rate):
    a, b = map(int, rate.split("/"))
    rec = screen(tmp_path / "screen.mkv", 13)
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
    for n in range(25, 34):  # around the frame where the planned hold is used up
        assert window(rec, 249, n, tmp_path / "w.mkv") == wanted(rec, 249, n), n
    said.clear()
    late = screen(tmp_path / "late.mkv", 14)
    assert window(late, 330, 60, tmp_path / "w2.mkv") == wanted(late, 330, 60)  # all of it after the last picture


@pytest.mark.parametrize("name", ["screen.mp4", "screen.mkv"])
def test_a_plan_far_past_the_end_of_a_recording_fails(tmp_path, name):
    """A recording replaced by a shorter one: no finished video that shows a still where the rest should be."""
    rec = screen(tmp_path / name, 9.3)
    for f0, n, hold in ((6000, 60, False), (270, 30, False), (6000, 60, True), (0, 6000, False)):
        S = WindowSources(FPS, "30/1", W, H, "yuv420p", [(0, Source(str(rec), f0, n, hold=hold))])
        with pytest.raises(StageFailed, match=f"needs {name} up to .* but it is 9.3 s long") as e:
            compose_window(Window(0, n / FPS, 0, n, ()), S, None, mezzanine_encoder("ffv1", "yuv420p"), tmp_path / "w.mkv")
        assert e.value.kind == "gate_failed" and "ingest" in e.value.fix and not (tmp_path / "w.mkv").exists()


def test_the_warning_names_the_recording_that_ends_and_the_frames_it_is_held_in(tmp_path, monkeypatch):
    """Two recordings in one window, the one that ends early first: the complete one is not blamed."""
    said, told = [], []
    monkeypatch.setattr("rushes.render.compose.log", said.append)
    early, whole = screen(tmp_path / "early.mkv", 14), tmp_path / "whole.mp4"
    _ff("-f", "lavfi", "-i", f"testsrc2=s={W}x{H}:r=30:d=10", "-c:v", "libx264", "-pix_fmt", "yuv420p", whole)
    base = [(0, Source(str(whole), 200, 100)), (100, Source(str(early), 247, 90)), (190, Source(str(whole), 0, 60))]
    S = WindowSources(FPS, "30/1", W, H, "yuv420p", base, warn=told.append)
    enc = mezzanine_encoder("ffv1", "yuv420p")
    shown = grey("-copyts", "-start_at_zero", "-i", early, "-vf", f"{cfr_filter(FPS)}:start_time=0")
    last = grey("-i", early, "-fps_mode", "passthrough")[-1]
    end = shown.index(last)
    for f0, f1 in ((0, 250), (150, 200)):
        compose_window(Window(f0 / FPS, f1 / FPS, f0, f1, ()), S, None, enc, tmp_path / "w.mkv")
    assert len(said) == 2 and all(f"early.mkv comes at {end / FPS:.2f} s" in s and "whole.mp4" not in s for s in said)
    assert f"held for {(337 - end) / FPS:.2f} s (frames {100 + end - 247}-190)" in said[0] and "(frames 150-190)" in said[1]
    assert len(told) == 1 and "early.mkv" in told[0]  # once for the user, however many windows it touches


def test_the_camera_in_the_corner_is_held_too_and_the_same_in_every_window(tmp_path):
    """Its overlay lets the picture through when it ends, so the frames count right without it: it was gone, unsaid, and
    back again in the windows that touch a dissolve. A camera that stops before the main recording fails no render."""
    main, cam, told = tmp_path / "main.mp4", tmp_path / "cam.mp4", []
    for f, luma, d in ((main, 60, 20), (cam, 200, 10)):
        _ff("-f", "lavfi", "-i", f"color=s={W}x{H}:r=30:d={d},geq=lum={luma}:cb=128:cr=128", "-c:v", "libx264", f)
    base = [(0, Source(str(main), 0, 30)), (30, Source(str(main), 100, 30))]
    enc = mezzanine_encoder("ffv1", "yuv420p")
    for start in (290, 500):  # it ends ten frames into the edit, and long before
        S = WindowSources(FPS, "30/1", W, H, "yuv420p", base, dissolves={30: 3}, warn=told.append)
        S.cam, S.pip = [(0, Source(str(cam), start, 60))], {"size": 0.5, "margin": 0.0, "corner": "top-left"}
        levels = []
        for f0, f1 in ((0, 20), (20, 30), (30, 60)):
            compose_window(Window(f0 / FPS, f1 / FPS, f0, f1, ()), S, None, enc, tmp_path / "w.mkv")
            levels += grey("-i", tmp_path / "w.mkv")
        assert len(levels) == 60 and min(levels) > 85, levels  # a quarter of the picture is the light camera
    assert len(told) == 2 and all("cam.mp4" in t for t in told)


@pytest.mark.parametrize(
    "name, rate, codec",
    [
        ("a.avi", 30, ("libx264", "-bf", 3)),
        ("b.avi", 30, ("libx264", "-bf", 0)),
        ("a.mp4", 10, ("libx264",)),
        ("a.mkv", 24, ("libx264",)),
    ],
)
def test_a_complete_recording_is_not_taken_to_end_early(tmp_path, name, rate, codec):
    """H.264 in AVI says of no picture when it is shown, and a picture of a slow recording lasts several output frames."""
    from rushes.render.compose import runs_past

    rec, told = tmp_path / name, []
    _ff("-f", "lavfi", "-i", f"testsrc2=s={W}x{H}:r={rate}:d=6", "-c:v", *codec, "-pix_fmt", "yuv420p", rec)
    assert not runs_past(str(rec), 180, 2, FPS) and runs_past(str(rec), 300, 2, FPS)
    enc = mezzanine_encoder("ffv1", "yuv420p")
    base = [(0, Source(str(rec), 60, 30)), (30, Source(str(rec), 150, 30))]
    S = WindowSources(FPS, "30/1", W, H, "yuv420p", base, dissolves={30: 3}, warn=told.append)
    S.cam, S.pip = [(0, Source(str(rec), 120, 60))], {"size": 0.5, "margin": 0.0, "corner": "top-left"}
    for f0, f1 in ((0, 30), (30, 60)):
        compose_window(Window(f0 / FPS, f1 / FPS, f0, f1, ()), S, None, enc, tmp_path / "w.mkv")
    assert not told


def test_an_avi_whose_sound_runs_on_holds_its_last_picture(tmp_path):
    rec, told = tmp_path / "a.avi", []
    _ff("-f", "lavfi", "-i", f"testsrc2=s={W}x{H}:r=30:d=6", "-f", "lavfi", "-i", "sine=d=9", "-c:v", "libx264",
        "-pix_fmt", "yuv420p", rec)  # fmt: skip
    S = WindowSources(FPS, "30/1", W, H, "yuv420p", [(0, Source(str(rec), 150, 100))], warn=told.append)
    compose_window(Window(0, 100 / FPS, 0, 100, ()), S, None, mezzanine_encoder("ffv1", "yuv420p"), tmp_path / "w.mkv")
    assert len(told) == 1 and "a.avi" in told[0]


def test_a_camera_that_ends_early_leaves_the_fast_path(tmp_path):
    from rushes.stages.render import _picture_ends_early

    for name, d in (("main.mp4", 6), ("cam.mp4", 3)):
        _ff("-f", "lavfi", "-i", f"testsrc2=s={W}x{H}:r=30:d={d}", "-c:v", "libx264", tmp_path / name)
    ing = {"main": str(tmp_path / "main.mp4"), "cam": str(tmp_path / "cam.mp4"), "duration": 6.0, "fps": 30.0, "offsets": {}}
    edl = {"fps": 30.0, "out_fps": 30.0, "pieces": [{"src0": 1.0, "src1": 5.0, "out0": 0.0, "out1": 4.0, "sids": [0]}]}
    assert _picture_ends_early(ing, edl, {"pip": {"offset": 0.0}}) and not _picture_ends_early(ing, edl, {"pip": None})


def test_a_window_beside_a_dissolve_holds_the_picture_the_dissolve_needs(tmp_path):
    """The window ends at the cut, but it reads on to the end of the mix, where the next recording has no picture."""
    early = screen(tmp_path / "early.mkv", 14)
    base = [(0, Source(str(early), 0, 60)), (60, Source(str(early), 330, 60))]
    S = WindowSources(FPS, "30/1", W, H, "yuv420p", base, dissolves={60: 6})
    enc = mezzanine_encoder("ffv1", "yuv420p")
    compose_window(Window(0, 2, 0, 60, ()), S, None, enc, tmp_path / "a.mkv")
    compose_window(Window(0, 4, 0, 120, ()), S, None, enc, tmp_path / "all.mkv")
    assert grey("-i", tmp_path / "a.mkv") == grey("-i", tmp_path / "all.mkv")[:60]


def test_a_recording_that_cannot_be_decoded_still_fails(tmp_path):
    rec = screen(tmp_path / "screen.mkv", 9.3)
    data = bytearray(rec.read_bytes())
    data[len(data) // 6 :] = b"\0" * (len(data) - len(data) // 6)
    rec.write_bytes(data)
    with pytest.raises((StageFailed, subprocess.CalledProcessError)):
        window(rec, 180, 60, tmp_path / "w.mkv")


@pytest.mark.parametrize("path", ["fast", "windows"])
def test_an_edit_to_the_end_of_a_screen_recording_renders(tmp_path, monkeypatch, path):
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
    noticed = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **k: noticed.append(message))
    ingest(ctx)
    assert len([m for m in noticed if "last picture held" in m]) == 1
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
    assert not [m for m in noticed if "the edit needs it for longer" in m]  # planned by the ingest, and said there
    # an older version's project does not know where the picture ends
    ctx.w("ingest.json").write_text(json.dumps({k: v for k, v in ing.items() if k != "picture_end"}))
    render(ctx)
    assert count_frames(ctx.o("master.mp4")) == round(runtime * fps)
    assert len([m for m in noticed if "screen.mkv comes at 9.2" in m]) == 1
    screen(take / "screen.mkv", 5, TIMES[:6])  # replaced by a shorter one behind the project's back
    with pytest.raises(StageFailed, match="needs screen.mkv up to 10.0 s, but it is 5.0 s long"):
        render(ctx)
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
