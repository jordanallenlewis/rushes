"""HDR (HLG, PQ) and every recording of more than 8 bits become ordinary BT.709, once, wherever they are read (#1006)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from rushes import media, sdr
from rushes.cli import main

from .conftest import has_ffmpeg

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
W, H = 384, 216
# signal values of six upright bars: the grey card and the white paper of BT.2408, black, and three colours
GREY, PAPER = {"hlg": 0.38, "pq": 0.38}, {"hlg": 0.75, "pq": 0.58}
KINDS = {
    "hlg": ("arib-std-b67", "bt2020", "bt2020nc", "yuv420p10le"),
    "pq": ("smpte2084", "bt2020", "bt2020nc", "yuv420p10le"),
    "wide": ("bt2020-10", "bt2020", "bt2020nc", "yuv420p10le"),
    "ten": ("bt709", "bt709", "bt709", "yuv422p10le"),
}


def bars(kind: str) -> np.ndarray:
    g, p = GREY.get(kind, 0.5), PAPER.get(kind, 0.9)
    return np.array([[g] * 3, [p] * 3, [0] * 3, [0.5, 0.42, 0.36], [0.45, 0.3, 0.3], [0.3, 0.42, 0.3]])


def film(path: Path, kind: str, seconds: float = 2, *more: str) -> Path:
    """A generated recording: the bars, with a tone, stored and tagged as a camera does."""
    trc, primaries, matrix, fmt = KINDS[kind]
    row = np.repeat(bars(kind), W // 6, axis=0)
    raw = np.round(np.repeat(row[None], H, 0) * 65535).astype("<u2").tobytes()
    tags = ("-color_primaries", primaries, "-color_trc", trc, "-colorspace", matrix, "-color_range", "tv")
    vf = f"loop=-1:1,scale=out_color_matrix={matrix.removesuffix('nc')}:out_range=tv,format={fmt}"
    vf += f",setparams=color_primaries={primaries}:color_trc={trc}:colorspace={matrix}:range=tv"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", f"{W}x{H}", "-r", "25", "-i", "-"]
    cmd += ["-f", "lavfi", "-i", "sine=440:r=48000", "-vf", vf, "-t", str(seconds), *tags, *more]
    codec = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "4", "-c:a", "aac"]
    subprocess.run([*cmd, *codec, str(path)], input=raw, check=True)
    assert ordinary(path)[1:] == (matrix, primaries, trc, "tv")
    return path


def shown(path: Path | str, more: str = "null") -> np.ndarray:
    """The six bars as an ordinary player shows them (RGB 0..255)."""
    seek = [] if str(path).endswith(".jpg") else ["-ss", "0.5"]
    cmd = ["ffmpeg", "-v", "error", *seek, "-i", str(path), "-frames:v", "1", "-vf", f"{more},scale={W}:{H},format=rgb24"]
    raw = subprocess.run([*cmd, "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    a = np.frombuffer(raw, np.uint8).reshape(H, W, 3).astype(float)
    return np.array([a[60:150, k * W // 6 + 20 : (k + 1) * W // 6 - 20].mean((0, 1)) for k in range(6)])


# worked out once and written down, so that a fault in the table is seen. The shares of red, green and blue light are those of
# another converter for PQ; for HLG that one bends every colour by itself, where BT.2100 bends the brightness.
HDR = {
    "hlg": [[109] * 3, [230] * 3, [0] * 3, [150, 118, 103], [139, 80, 86], [62, 121, 84]],
    "pq": [[108] * 3, [230] * 3, [0] * 3, [209, 120, 90], [176, 51, 69], [2, 131, 77]],
}


def wanted(kind: str) -> np.ndarray:
    if kind in HDR:
        return np.array(HDR[kind], float)
    if kind == "ten":
        return bars(kind) * 255
    light = np.where(bars(kind) < 0.081, bars(kind) / 4.5, ((bars(kind) + 0.099) / 1.099) ** (1 / 0.45)) @ np.array(sdr.TO_709).T
    return np.where(light < 0.018, light * 4.5, 1.099 * light.clip(1e-9) ** 0.45 - 0.099).clip(0, 1) * 255


def ordinary(path: Path | str) -> tuple:
    v = media.video_stream(media.probe(path))
    return tuple(v.get(k) for k in ("pix_fmt", "color_space", "color_primaries", "color_transfer", "color_range"))


PLAIN = ("yuv420p", "bt709", "bt709", "bt709", "tv")


def ingest(take: Path, capsys, *more: str) -> tuple[dict, dict]:
    out = take.parent / "out"
    main(["run", str(take), "--to", "ingest", "--out", str(out), "--json", *more])
    env = json.loads(capsys.readouterr().out)
    assert env["ok"], env["error"]
    return env, json.loads((out / "work" / "ingest.json").read_text())


@pytest.fixture
def take(tmp_path) -> Path:
    (tmp_path / "take").mkdir()
    return tmp_path / "take"


def test_the_grey_card_and_white_come_out_where_the_standard_has_them():
    """The 18 % card at 26 cd/m2 and white paper at 203 cd/m2 (BT.2408): on an ordinary screen a middle grey and a white
    that is bright and not yet the brightest."""
    for kind in ("hlg", "pq"):
        grey, paper, black, light = (sdr.convert(np.array([[v] * 3]), kind)[0] * 255 for v in (GREY[kind], PAPER[kind], 0, 1))
        assert np.ptp(grey) < 0.1 and np.ptp(paper) < 0.1
        assert 95 < grey[0] < 120 and 220 < paper[0] < 240 and black[0] == 0 and light[0] == pytest.approx(255, abs=0.5)
        ramp = sdr.convert(np.repeat(np.linspace(0, 1, 200)[:, None], 3, 1), kind)[:, 1]
        assert (np.diff(ramp) >= -1e-9).all()  # never darker for more light


@pytest.mark.parametrize("kind", KINDS)
def test_a_recording_becomes_ordinary_once(take, capsys, kind):
    src = film(take / "take.mp4", kind)
    env, ing = ingest(take, capsys)
    copy = Path(ing["main"])
    assert copy.parent.name == "clips" and ing["originals"] == {"main": "take.mp4"}
    assert ordinary(copy) == PLAIN
    assert np.abs(shown(copy) - wanted(kind)).max() < 5
    assert ing["clip_files"] == [str(src)]
    assert ing["clips"] == [{"file": "take.mp4", "t0": 0.0, "t1": pytest.approx(ing["duration"], abs=1e-6)}]
    assert ing["fps"] == 25 and media.count_frames(copy) == 50
    made = copy.stat().st_mtime_ns
    _env, again = ingest(take, capsys, "--force")
    assert again["main"] == str(copy) and copy.stat().st_mtime_ns == made  # not converted a second time


def test_an_ordinary_recording_is_left_alone(take, capsys):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=2", "-pix_fmt", "yuv420p"]
    subprocess.run([*cmd, str(take / "take.mp4")], check=True)
    _env, ing = ingest(take, capsys)
    assert ing["main"] == str(take / "take.mp4") and "originals" not in ing and "clips" not in ing
    assert sdr.filters(take / "take.mp4") == "" and sdr.then(take / "take.mp4") == ""
    for eight in ("yuv420p", "yuvj420p", "nv12", "nv16", "yuv422p", "yuyv422", "gbrp", "yuv410p"):
        assert sdr.ordinary({"pix_fmt": eight, "color_space": "bt709"}), eight
    for more in ("yuv420p10le", "p010le", "yuv422p10le", "yuv444p12le", "gbrp10le", "gray16le", "rgb48be"):
        assert not sdr.ordinary({"pix_fmt": more}), more


def test_the_conversion_needs_no_filter_that_some_ffmpeg_builds_lack():
    for stream in ({"color_transfer": "arib-std-b67"}, {"color_transfer": "smpte2084"}, {"color_primaries": "bt2020"}):
        chain = sdr.chain({"pix_fmt": "yuv420p10le", "color_space": "bt2020nc", **stream})
        assert chain and "zscale" not in chain and "tonemap" not in chain and "libplacebo" not in chain


def test_a_dark_ramp_has_no_bands(tmp_path):
    ramp = np.round(np.repeat(np.linspace(0.3, 0.42, 1920)[None, :, None], 32, 0).repeat(3, 2) * 65535).astype("<u2")
    src, tags = tmp_path / "ramp.mkv", ("-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc")
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", "1920x32", "-i", "-", "-vf"]
    vf = "scale=out_color_matrix=bt2020:out_range=tv,format=yuv420p10le"
    vf += ",setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc:range=tv"
    cmd += [vf, *tags, "-c:v", "ffv1", str(src)]
    subprocess.run(cmd, input=ramp.tobytes(), check=True)
    assert ordinary(src)[1:] == ("bt2020nc", "bt2020", "arib-std-b67", "tv")
    cmd = ["ffmpeg", "-v", "error", "-i", str(src), "-vf", sdr.filters(src), "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    y = np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.uint8).reshape(32, 1920).astype(float)
    assert np.abs(np.diff(y.mean(0)[:1920].reshape(-1, 16).mean(1))).max() < 0.9  # a band would be a step of a whole level


def test_clips_in_hdr_and_ordinary_clips_are_joined_in_ordinary_colours(take, capsys):
    film(take / "line1.mp4", "hlg")
    film(take / "line2.mp4", "ten", 2, "-pix_fmt", "yuv420p", "-profile:v", "high")
    film(take / "line3.mp4", "pq")
    _env, ing = ingest(take, capsys, "--set", "ingest.clips=line*.mp4")
    assert ordinary(ing["main"]) == PLAIN and [c["t0"] for c in ing["clips"]] == [0, 2, 4]
    for k, kind in enumerate(("hlg", "ten", "pq")):
        piece = take.parent / f"{k}.mkv"
        cut = ["ffmpeg", "-v", "error", "-y", "-ss", str(2 * k), "-i", ing["main"], "-t", "2", "-c:v", "ffv1", "-an", str(piece)]
        subprocess.run(cut, check=True)
        assert np.abs(shown(piece) - wanted(kind)).max() < 6, kind


def test_what_is_read_past_ingest_has_the_same_colours(tmp_path):
    """An extra clip, the studio's picture of a file, the storyboard's look at it and the frames of a thumbnail."""
    from io import BytesIO

    from PIL import Image

    from rushes.serve import media as studio
    from rushes.stages import broll, thumbnails
    from rushes.storyboard import read
    from rushes.thumbs import context, pick

    take = tmp_path / "take"
    take.mkdir()
    src = film(take / "phone.mp4", "hlg")
    (tmp_path / "poster.jpg").write_bytes(studio.poster(tmp_path, "take", "phone.mp4", 0))
    row = {"path": str(src), "width": W, "height": H, "fps": 25.0}
    subprocess.run(read.copy_args(row, 0, 2, tmp_path / "light.mp4", 1), check=True, capture_output=True)
    sp = {"id": "x", "file": str(src), "f0": 0, "f1": 25}
    broll.render_clip(sp, 50, 25, "crop", (W, H), media.output_colour({"color_space": "bt709"}), 0.3, tmp_path / "broll.mkv")
    thumbnails._grab(str(src), 0.5, tmp_path / "grab.png")
    (tmp_path / "frame.png").write_bytes(studio.frame_png(src, 0.5, H))
    Image.fromarray(pick.grab_rgb(src, 0.5, W)).save(tmp_path / "pick.png")
    Image.fromarray(next(iter(pick.grab_many(src, [0.5], W)))[1]).save(tmp_path / "many.png")
    Image.fromarray(context._grab_rgb(str(src), 0.5, None)).save(tmp_path / "context.png")
    want = wanted("hlg")
    for name in ("light.mp4", "broll.mkv"):
        assert ordinary(tmp_path / name)[0] == "yuv420p"
        assert np.abs(shown(tmp_path / name) - want).max() < 7, name
    for name in ("poster.jpg", "grab.png", "frame.png", "pick.png", "many.png", "context.png"):
        a = np.asarray(Image.open(BytesIO((tmp_path / name).read_bytes())).convert("RGB")).astype(float)
        got = np.array([a[60:150, k * W // 6 + 20 : (k + 1) * W // 6 - 20].mean((0, 1)) for k in range(6)])
        assert np.abs(got - want).max() < 7, name


@pytest.mark.parametrize("kind", ["wide", "ten", "hlg"])
def test_an_odd_size_is_no_reason_to_stop(take, capsys, kind):
    from rushes.serve import media as studio

    film(take.parent / "even.mkv", kind)
    size = f"crop={W - 1}:{H - 1}:0:0:exact=1"
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(take.parent / "even.mkv"), "-vf", size, "-c:v", "ffv1", "-c:a", "copy"]
    subprocess.run([*cmd, "-pix_fmt", "yuv420p10le", str(take / "take.mkv")], check=True)
    _env, ing = ingest(take, capsys)
    assert ordinary(ing["main"]) == PLAIN and (ing["width"], ing["height"]) == (W - 2, H - 2)
    assert studio.frame_png(take / "take.mkv", 0.5, 100)


@pytest.mark.parametrize("kind", ["hlg", "ten"])
def test_full_range_is_read_once(tmp_path, kind):
    """A picture is made smaller before it is converted: that may change its range already."""
    from io import BytesIO

    from PIL import Image

    from rushes.serve import media as studio
    from rushes.thumbs import pick

    lying, src = film(tmp_path / "tv.mkv", kind), tmp_path / "full.mkv"
    trc, primaries, matrix, _fmt = KINDS[kind]
    tags = ["-color_primaries", primaries, "-color_trc", trc, "-colorspace", matrix, "-color_range", "pc"]
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(lying), "-vf", "scale=out_range=pc,format=yuv420p10le", *tags]
    subprocess.run([*cmd, "-c:v", "ffv1", "-an", str(src)], check=True)
    assert media.video_stream(media.probe(src))["color_range"] == "pc"
    half = np.asarray(Image.open(BytesIO(studio.frame_png(src, 0.5, H // 2))).convert("RGB")).astype(float)
    small = pick.grab_rgb(src, 0.5, W // 2).astype(float)
    for a in (half, small):
        got = np.array([a[30:75, k * W // 12 + 10 : (k + 1) * W // 12 - 10].mean((0, 1)) for k in range(6)])
        assert np.abs(got - wanted(kind)).max() < 6


def test_an_intro_in_hdr_has_ordinary_colours_in_the_video(tmp_path):
    from rushes.hardware import mezzanine_encoder
    from rushes.render.compose import Source, WindowSources, conform_bumper

    intro, part = film(tmp_path / "intro.mp4", "pq"), tmp_path / "part.mkv"
    window = WindowSources(25.0, "25", W, H, "yuv420p", [(0, Source(str(intro), 0, 50))], colour=sdr.ORDINARY)
    conform_bumper(intro, window, mezzanine_encoder("ffv1", "yuv420p"), part)
    assert ordinary(part) == PLAIN and np.abs(shown(part) - wanted("pq")).max() < 5


def started_late(cam: Path, picture: list[str], speech: Path | str) -> None:
    """A camera file whose sound track starts 1.5 s after its picture, with the words at their right times."""
    words, cut = cam.parent.parent / "words.m4a", picture.index("-i") + 2
    cmd = ["ffmpeg", "-v", "error", "-y"]
    subprocess.run([*cmd, "-ss", "1.5", "-t", "6.5", "-i", str(speech), "-vn", "-c:a", "aac", str(words)], check=True)
    both = [*picture[:cut], "-itsoffset", "1.5", "-i", str(words), "-map", "0:v", "-map", "1:a", *picture[cut:]]
    subprocess.run([*cmd, *both, "-c:a", "copy", str(cam)], check=True)
    assert float(media.audio_streams(media.probe(cam))[0]["start_time"]) > 1.4  # it really is late


def test_a_second_camera_in_hdr_with_late_sound_is_converted_and_placed(take, capsys):
    """The camera started its sound 0.5 s after its picture; both files heard the same words."""
    speech = Path(__file__).resolve().parents[1] / "examples" / "sample-take" / "take.mp4"
    quiet = film(take.parent / "cam.mp4", "hlg", 8)
    cmd = ["ffmpeg", "-v", "error", "-y"]
    screen = ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=8", "-t", "8", "-i", str(speech), "-pix_fmt", "yuv420p"]
    subprocess.run([*cmd, *screen, "-map", "0:v", "-map", "1:a", str(take / "screen.mp4")], check=True)
    started_late(take / "cam.mp4", ["-i", str(quiet), "-c:v", "copy"], speech)
    _env, ing = ingest(take, capsys, "--set", "ingest.cam=cam*")
    assert ing["main"] == str(take / "screen.mp4") and ing["originals"] == {"cam": "cam.mp4"}
    assert ordinary(ing["cam"]) == PLAIN and np.abs(shown(ing["cam"]) - wanted("hlg")).max() < 5
    assert ing["offsets"]["cam"] == pytest.approx(0, abs=0.04)


def test_an_ordinary_camera_whose_sound_starts_late_is_placed(take, capsys):
    speech = str(Path(__file__).resolve().parents[1] / "examples" / "sample-take" / "take.mp4")
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=8"]
    out = ["-pix_fmt", "yuv420p"]
    subprocess.run([*cmd, "-t", "8", "-i", speech, "-map", "0:v", "-map", "1:a", *out, str(take / "screen.mp4")], check=True)
    started_late(take / "cam.mp4", ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=8", "-pix_fmt", "yuv420p"], speech)
    _env, ing = ingest(take, capsys, "--set", "ingest.cam=cam*", "--set", "ingest.main=screen*")
    assert ing["cam"] == str(take / "cam.mp4") and ing["offsets"]["cam"] == pytest.approx(0, abs=0.04)


def test_two_odd_clips_are_joined(take, capsys):
    film(take.parent / "even.mkv", "wide", 1)
    size = f"crop={W - 1}:{H - 1}:0:0:exact=1"
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(take.parent / "even.mkv"), "-vf", size, "-c:v", "ffv1", "-c:a", "copy"]
    for name in ("line1.mkv", "line2.mkv"):
        subprocess.run([*cmd, "-pix_fmt", "yuv420p10le", str(take / name)], check=True)
    _env, ing = ingest(take, capsys, "--set", "ingest.clips=line*")
    assert ordinary(ing["main"]) == PLAIN and (ing["width"], ing["height"]) == (W - 2, H - 2)


@pytest.mark.parametrize("kind", ["hlg", "sdr"])
def test_storyboard_brightness_matches_the_render(take, capsys, kind):
    """The shared copies already have ordinary colours. Only the displayed picture gets the take's exposure."""
    from rushes import exposure, profiles
    from rushes.artifacts import write_artifact
    from rushes.serve import storyboard as board
    from rushes.storyboard import read

    src = take / "phone.mp4"
    if kind == "hlg":
        film(src, kind)
    else:
        film(src, "ten", 2, "-pix_fmt", "yuv420p")
        assert ordinary(src) == PLAIN
    row = read.look_at_file(src, take, take / "_rushes/hashes.json", take / "_rushes" / read.LOOK_DIR)
    copy = read.light_copy(row, read.pieces_of(row)[0], 1)
    still = take.parent / "still.jpg"
    still.write_bytes(board.still(take, Path(row["dir"]).name, 0.5))
    _, ing = ingest(take, capsys)
    run = take.parent / "out"
    profile = profiles.load("talking-head")
    files = board.Boards().files(take, profile.name)
    board._colours(run, profile, files)
    assert "colour" not in files[src.name]

    lift = exposure.filter_for({"applied": True, "gain": 2**1.2})
    plan = {"layout": "single", "width": W, "height": H, "pre": [lift]}
    write_artifact(run / "work/picture.json", "picture", plan)
    board._colours(run, profile, files)
    grade = files[src.name]["colour"]
    rendered = shown(ing["main"], lift).mean()
    for path in (copy["file"], still):
        samples = shown(path)
        assert rendered - samples.mean() > 15
        # The player's SVG applies a table per channel, then saturation about the grey of each bar.
        curves = [np.interp(ch, np.linspace(0, 255, len(c)), c) for ch, c in zip(samples.T, grade["curves"])]
        rgb = np.array(curves).T
        grey = (rgb @ [0.213, 0.715, 0.072])[:, None]
        displayed = grey + grade["colour"] * (rgb - grey)
        assert displayed.clip(0, 1).mean() * 255 == pytest.approx(rendered, abs=4)


def test_the_storyboards_still_of_a_fast_hdr_recording_is_converted(tmp_path):
    """A light copy leaves out every second picture of 50 a second: the still then comes from the recording itself."""
    from rushes.serve import storyboard as board
    from rushes.storyboard import read

    take = tmp_path / "take"
    take.mkdir()
    src = film(take / "phone.mp4", "hlg", 2, "-r", "50")
    row = read.look_at_file(src, take, take / "_rushes" / "hashes.json", take / "_rushes" / read.LOOK_DIR)
    assert row["fps"] == 50
    (tmp_path / "still.jpg").write_bytes(board.still(take, Path(row["dir"]).name, 0.5))
    assert np.abs(shown(tmp_path / "still.jpg") - wanted("hlg")).max() < 7


def test_an_intro_inside_a_short_is_converted(tmp_path, monkeypatch):
    """Both kinds of Short: the whole picture made to fit, and the windows a reframed one is put together from."""
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.hardware import mezzanine_encoder
    from rushes.render.compose import Window, WindowSources, compose_window
    from rushes.stages import shorts

    from .test_shorts import _take_ctx

    ctx = _take_ctx(tmp_path, fit="pad")
    ctx.profile.values["render.intro"] = str(film(tmp_path / "intro.mp4", "hlg", 2))
    edl = read_artifact(ctx.w("edl.json"), "edl") | {
        "intro": {"place": "after_hook", "requested": "after_hook", "fallback": False, "reason": "x", "at_frame": 0, "frames": 30,
                  "duration": 1.0, "at": 0.0}}  # fmt: skip
    write_artifact(ctx.w("edl.json"), "edl", edl)
    graphs = []
    monkeypatch.setattr(shorts, "encode", lambda _ctx, graph, inputs, *_a: graphs.append((graph, inputs)))
    monkeypatch.setattr(shorts, "_check", lambda *_a: None)
    shorts.render_fit(ctx, 1, 0.0, 1.0, ctx.w("mix.wav"))
    graph, inputs = graphs[0]
    assert inputs[-1][-1].endswith("intro.mp4") and sdr.filters(tmp_path / "intro.mp4") in graph
    _at, src = shorts._intro_run(ctx, edl, 0, 25)
    window = WindowSources(25.0, "25", W, H, "yuv420p", [(0, src)], colour=sdr.ORDINARY)
    encoder = mezzanine_encoder("ffv1", "yuv420p")
    compose_window(Window(0.0, 1.0, 0, 25, ()), window, None, encoder, tmp_path / "part.mkv")
    assert np.abs(shown(tmp_path / "part.mkv") - wanted("hlg")).max() < 5


def test_the_storyboards_check_compares_ordinary_colours(tmp_path):
    from rushes.storyboard.check import _still

    a = _still(film(tmp_path / "clip.mp4", "pq"), 0.5, (W, H)).astype(float)
    got = np.array([a[60:150, k * W // 6 + 20 : (k + 1) * W // 6 - 20].mean((0, 1)) for k in range(6)])
    assert np.abs(got - wanted("pq")).max() < 7


def test_other_looks_at_a_file_have_ordinary_colours_too(tmp_path, monkeypatch):
    """The page of looks, a picture wall and the search for a shot."""
    from rushes import footage_log, looks, montage

    src = film(tmp_path / "phone.mp4", "hlg", 3)
    want = wanted("hlg")
    assert np.abs(shown(looks._frame(src, 0.5, tmp_path / "a")) - want).max() < 7
    assert np.abs(shown(looks._sheet(src, 1, tmp_path / "b")[0]) - want).max() < 7
    tile = np.asarray(montage._frame_of(str(src), 0.5, W, H).convert("RGB")).astype(float)
    assert np.abs(tile[100, [k * W // 6 + 30 for k in range(6)]] - want).max() < 7
    seen: list[np.ndarray] = []
    monkeypatch.setattr(footage_log, "_shot_scorer", lambda _d: lambda batch: (seen.extend(batch), [0.5] * len(batch))[1])
    footage_log.find_shot(tmp_path, "bars")
    assert np.abs(seen[0][100, [k * 224 // 6 + 18 for k in range(6)]].astype(float) - want).max() < 9


def test_the_camera_behind_a_plain_copy_is_still_known(tmp_path):
    from rushes.footage import owed
    from rushes.made_facts import camera_file

    ing = {"main": "/x/screen.mp4", "cam": "/x/_rushes/s/work/clips/cam-1.mov", "originals": {"cam": "cam.mp4"}}
    assert camera_file(ing, tmp_path) == str(tmp_path / "cam.mp4")
    assert camera_file({"cam": "/x/cam.mp4"}, tmp_path) == "/x/cam.mp4"
    run = tmp_path / "_rushes" / "style"
    (run / "work").mkdir(parents=True)
    (run / "work" / "ingest.json").write_text(json.dumps(ing))
    assert tmp_path / "cam.mp4" in owed._recordings(run) and tmp_path / "cam.mp4" in owed._recordings(run, "cam")


def test_a_pq_recording_says_how_bright_it_was_made_for():
    assert sdr.peak({}) == 1000
    assert sdr.peak({"side_data_list": [{"max_luminance": "40000000/10000"}]}) == 4000
    assert sdr.peak({"side_data_list": [{"max_content": 0}, {"max_luminance": "6000/1"}]}) == 10000
    assert sdr.peak({"side_data_list": [{"max_content": "x"}]}) == 1000


def test_a_turned_recording_with_named_tracks_keeps_both(take, capsys):
    """A phone held upright stores a lying picture and a turn; a recorder names its sound tracks."""
    film(take.parent / "lying.mkv", "hlg", 2, "-map", "0:v", "-map", "1:a", "-map", "1:a", "-metadata:s:a:0", "title=Mix",
         "-metadata:s:a:1", "title=Raw mic")  # fmt: skip
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-display_rotation",
        "90",
        "-i",
        str(take.parent / "lying.mkv"),
        "-map",
        "0",
        "-c",
        "copy",
    ]
    subprocess.run([*cmd, str(take / "take.mkv")], check=True)
    _env, ing = ingest(take, capsys)
    assert (ing["width"], ing["height"]) == (H, W)
    assert ing["audio_track"]["title"] == "Raw mic" and ing["audio_track"]["file"] == "take.mkv"


@pytest.mark.e2e
def test_an_hdr_film_is_finished_with_its_thumbnails_in_ordinary_colours(take, capsys):
    trc = "smpte2084"
    src = Path(__file__).resolve().parents[1] / "examples" / "sample-take"
    words = json.loads((src / "transcript.json").read_text(encoding="utf-8"))
    words["words"] = [w for w in words["words"] if w["t1"] < 11]
    (take / "transcript.json").write_text(json.dumps(words), encoding="utf-8")
    tags = ("-color_primaries", "bt2020", "-color_trc", trc, "-colorspace", "bt2020nc", "-color_range", "tv")
    vf = "eq=contrast=0.6:brightness=-0.08,scale=out_color_matrix=bt2020:out_range=tv,format=yuv420p10le"
    # A neutral PQ patch at 0.58 (203 nits) should be near 230 in the finished SDR picture.
    vf += ",drawbox=x=iw/10:y=ih/10:w=iw/5:h=ih/5:color=0x949494:t=fill"
    vf += ",setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc:range=tv"
    cmd = ["ffmpeg", "-v", "error", "-y", "-t", "12", "-i", str(src / "take.mp4"), "-vf", vf, *tags, "-c:a", "copy"]
    subprocess.run([*cmd, "-c:v", "libx264", "-preset", "ultrafast", str(take / "take.mp4")], check=True)
    assert ordinary(take / "take.mp4")[1:] == ("bt2020nc", "bt2020", trc, "tv")
    out = take.parent / "out"
    assert main(["run", str(take), "--profile", "gameplay", "--out", str(out), "--json"]) == 0, capsys.readouterr().out
    assert ordinary(out / "out" / "master.mp4") == PLAIN
    from PIL import Image

    sheet = np.asarray(Image.open(out / "out" / "contact.jpg").convert("RGB")).astype(float)[14:174, 14:314]  # its first picture
    raw = ["ffmpeg", "-v", "error", "-ss", "1", "-i", str(out / "out" / "master.mp4"), "-frames:v", "1", "-vf", "scale=320:180"]
    film_ = subprocess.run([*raw, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    same = np.frombuffer(film_, np.uint8).reshape(180, 320, 3).astype(float)[10:170, 10:310]
    assert np.abs(same[18:35, 30:55].mean((0, 1)) - HDR["pq"][1]).max() < 7
    assert np.abs(np.median(sheet, (0, 1)) - np.median(same, (0, 1))).max() < 10

    thumb = np.asarray(Image.open(out / "out" / "thumbnail_1.jpg").convert("RGB")).astype(float).mean((0, 1))
    cmd = ["ffmpeg", "-v", "error", "-ss", "3", "-i", str(out / "out" / "master.mp4"), "-frames:v", "1", "-f", "rawvideo"]
    raw = subprocess.run([*cmd, "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    assert np.abs(np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(float).mean(0) - thumb).max() < 25


def test_camera_credit_with_custom_output(take):
    from types import SimpleNamespace

    from rushes.footage import owed, sources
    from rushes.footage.terms import named
    from rushes.stages import qa

    cam = take / "second.mp4"
    cam.write_bytes(b"camera")
    doc = {"title": "Clip", "maker": "Archive", "page": "https://example.org/clip", "licence": named()}
    sources.write(cam, {**doc, "sha256": sources.sha256(cam)})
    run = take.parent / "build" / "second"
    (run / "work").mkdir(parents=True)
    (run / "state.json").write_text(json.dumps({"take": str(take)}))
    ing = {"cam": str(run / "work" / "clips" / "cam.mov"), "originals": {"cam": cam.name}}
    (run / "work" / "ingest.json").write_text(json.dumps(ing))
    assert cam in owed._recordings(run, "cam")
    assert owed.others(run, {}.get)[cam.name]["maker"] == "Archive"

    r = qa.QARun(SimpleNamespace(outdir=run, p={}.get), {}, run / "out" / "master.mp4", {})
    qa.picture_sources_gate(r)
    assert r.info["picture_sources"]["known"][0]["file"] == cam.name
    assert str(take) not in json.dumps(r.info)
    assert r.info["picture_sources"]["known"][0]["maker"] == "Archive"


def test_studio_shows_the_original_role_and_offset(take, monkeypatch):
    from rushes.serve import app

    src, record = take / "take.mp4", take / "ingest.json"
    src.touch()
    record.write_text(json.dumps({"main": "copy.mov", "originals": {"main": src.name}, "offsets": {"main": 0.2}}))
    monkeypatch.setattr(app, "_probe", lambda _: {})
    row = app._sources([src], record)[0]
    assert row["role"] == "main" and row["offset"] == 0.2


def test_looks_follow_the_colour_recipe(tmp_path, monkeypatch):
    from rushes import looks

    src = film(tmp_path / "phone.mp4", "hlg")
    frame = looks._frame(src, 0.5, tmp_path)
    sheet = looks._sheet(src, 1, tmp_path)[0]
    monkeypatch.setattr(sdr, "RECIPE", sdr.RECIPE + 1)
    assert looks._frame(src, 0.5, tmp_path) != frame
    assert looks._sheet(src, 1, tmp_path)[0] != sheet
