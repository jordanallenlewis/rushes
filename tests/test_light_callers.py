"""The light correction in everything that applies it, on real files (#1101): the colours that come out are the colours
that would come out without it, times the gain. Every reader finds out by itself how the file is meant, so a correction that
loses the tags of its frames shows here as another red or blue; a test that names the matrix itself cannot see it."""

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from rushes.media import output_colour, probe, video_stream
from rushes.render.compose import Source, Window, WindowSources, compose_window
from rushes.render.fastpath import video_graph
from rushes.timeline import frame_pieces

FF = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
FPS, W, H = 10, 1280, 720
GAIN = 1.2
COLOURS = {"red": (170, 50, 45), "skin": (150, 105, 85), "blue": (60, 90, 150), "window": (212, 232, 239)}
BOX = {name: (k * 320, 0) for k, name in enumerate(COLOURS)}
SPACES = {
    "709": ("bt709", ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]),
    "601": (
        "smpte170m",
        ["-colorspace", "smpte170m", "-color_primaries", "smpte170m", "-color_trc", "smpte170m", "-color_range", "tv"],
    ),
    "2020": (
        "bt2020",
        ["-colorspace", "bt2020nc", "-color_primaries", "bt2020", "-color_trc", "bt2020-10", "-color_range", "tv"],
    ),
    "full range": ("bt709", ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "pc"]),
    "no tags": ("bt709", []),
}


@pytest.fixture(scope="module", params=[*SPACES, "709 of 10 bit", "709 of 4:2:2"])
def recording(request, tmp_path_factory):
    """A short recording of four flat colours, encoded as a camera would."""
    space, _, form = request.param.partition(" of ")
    matrix, tags = SPACES[space]
    pix = {"10 bit": "yuv420p10le", "4:2:2": "yuv422p"}.get(form, "yuv420p")
    path = tmp_path_factory.mktemp("light") / "take.mkv"
    fields = "".join(
        f",drawbox={x}:{y}:320:{H}:0x{''.join(f'{c:02x}' for c in COLOURS[name])}:fill" for name, (x, y) in BOX.items()
    )
    rng = "pc" if space == "full range" else "tv"
    params = "setparams=colorspace=unknown:range=unknown" if not tags else "null"
    vf = f"format=rgb24{fields},scale=out_color_matrix={matrix}:out_range={rng},format={pix},{params}"
    codec = ["-c:v", "libx264", "-preset", "ultrafast", "-qp", "0", *tags]
    subprocess.run([*FF, "-f", "lavfi", "-i", f"color=black:s={W}x{H}:r={FPS}:d=1", "-vf", vf, *codec, str(path)], check=True)
    return path


EVEN, CURVE = (0.0, 1.0, 0, 0, GAIN, 1.05), (0.4, 1.0, 0, 0, 1.0, 1.05)


def record(params=EVEN):
    return dict(
        matched=True,
        offset=0,
        stretches=[dict(setup=1, src0=0, src1=1, start=params, end=params)],
        role="main",
        max_match_stops=0.9,
    )


def shown(path):
    """The picture as any player shows it: the file says how it is meant."""
    cmd = [*FF, "-i", str(path), "-frames:v", "1", "-vf", "format=rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    size = [int(video_stream(probe(path))[k]) for k in ("height", "width")]
    return np.frombuffer(raw, np.uint8).reshape(*size, 3)


def cover(path, rec, tmp_path, name):
    from PIL import Image

    from rushes.stages.thumbnails import _grab

    return np.asarray(Image.open(_grab(str(path), 0.3, tmp_path / f"{name}.png", rec or "")).convert("RGB"))


def overlay(path, rec, tmp_path, name):
    from rushes.picture.camoverlay import _decode

    col = output_colour(video_stream(probe(path)))
    src = dict(path=str(path), frames=2, f0=1, exposure=rec, matrix=col.matrix, range=col.src_range)
    return list(_decode(src, (0, 0, W, H), (640, 360), FPS, "rgb24"))[1]


def close_up(path, rec, tmp_path, name):
    from rushes.stages.layout import render_face

    dst = tmp_path / f"{name}.mkv"
    col = output_colour(video_stream(probe(path)))
    render_face([dict(path=str(path), frames=3, f0=0)], (0, 0, W, H), (640, 360), FPS, col, dst, rec or "")
    return shown(dst)


def window(path, rec, tmp_path, name):
    from rushes.hardware import mezzanine_encoder

    col = output_colour(video_stream(probe(path)))
    plan = dict(exposure=dict(roles={"main": rec} if rec else {}))
    from rushes.exposure_match import timeline

    spans = timeline(plan, "main", frame_pieces([(0, 1)], FPS), FPS)
    spans = [(3, 10, spans[0][2])] if spans else []  # a part of the window only: the other frames pass beside
    sources = WindowSources(FPS, "10", 640, 360, "yuv420p", [(0, Source(str(path), 0, 10))], match=spans, colour=col)
    whole = tmp_path / f"{name}.mkv"
    compose_window(Window(0, 1, 0, 10, ()), sources, None, mezzanine_encoder("ffv1", "yuv420p"), whole)
    if rec:  # the frames before the correction keep their colours too
        first, plain = shown(whole), window(path, None, tmp_path, name + "0")
        assert np.array_equal(first, plain)
    cut = tmp_path / f"{name}cut.mkv"
    subprocess.run([*FF, "-i", str(whole), "-vf", "trim=start_frame=5", "-c:v", "ffv1", str(cut)], check=True)
    return shown(cut if rec else whole)


def fast(path, rec, tmp_path, name):
    col = output_colour(video_stream(probe(path)))
    plan = dict(pre=[], width=640, height=360, fit="pad", exposure=dict(roles={"main": rec} if rec else {}))
    graph = video_graph(frame_pieces([(0, 1)], FPS), FPS, plan, None, None, False, colour=col)
    dst = tmp_path / f"{name}.mkv"
    subprocess.run(
        [*FF, "-i", str(path), "-filter_complex", graph, "-map", "[v]", "-c:v", "ffv1", *col.args(), str(dst)], check=True
    )
    return shown(dst)


def short(path, rec, tmp_path, name, monkeypatch=None):
    """The one-pass Short, with everything beside the picture taken out."""
    from rushes.stages import shorts

    col = output_colour(video_stream(probe(path)))
    dst = tmp_path / f"{name}.mkv"

    def encode(_ctx, graph, inputs, _audio, _fps, frames, _dst, colour):
        args = [x for i in inputs for x in i]
        cmd = [*FF, *args, "-filter_complex", graph, "-map", "[v]", "-frames:v", str(frames), "-c:v", "ffv1", *colour.args()]
        subprocess.run([*cmd, str(dst)], check=True)

    class Ctx:
        def __init__(self):
            values = dict(shorts=dict(width=640, height=360, fit="pad"))
            self.profile = type("P", (), dict(section=lambda _s, key: values[key]))()

        w = o = staticmethod(lambda x: tmp_path / x)

    edl = dict(pieces=[dict(src0=0.0, src1=1.0, sids=[])], runtime=1.0)
    docs = dict(
        edl=edl,
        ingest=dict(main=str(path), fps=FPS, offsets={}),
        picture=dict(pre=[], exposure=dict(roles={"main": rec} if rec else {})),
    )
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(shorts, "read_artifact", lambda _p, kind: docs[kind])
        mp.setattr(shorts, "encode", encode)
        mp.setattr(shorts, "_check", lambda *_: None)
        mp.setattr(shorts.redact_mod, "load", lambda _c: [])
        mp.setattr(shorts, "output_fps", lambda *_: FPS)
        mp.setattr(shorts, "from_dicts", lambda *_: frame_pieces([(0, 1)], FPS))
        mp.setattr(shorts, "caption_cfg", lambda *_: dict(captions={}))
        mp.setattr(shorts, "vertical_captions", lambda *_: {})
        mp.setattr(shorts, "reading_rules", lambda *_: None)
        mp.setattr(shorts, "short_caption_subs", lambda *_a, **_k: type("S", (), dict(save=lambda *_: None))())
        mp.setattr(shorts, "_intro_run", lambda *_: None)
        mp.setattr(shorts, "ass_filter", lambda *_: "null")
        mp.setattr(shorts, "burn_fontsdir", lambda *_: None)
        shorts.render_fit(Ctx(), 1, 0.0, 1.0, tmp_path / "x.wav")
    assert video_stream(probe(dst)).get("color_space") == col.space
    return shown(dst)


PIP = dict(corner="top-left", size=1.0, margin=0.0, offset=0.0)


def fast_pip(path, rec, tmp_path, name):
    """The camera over a screen recording, here as large as the picture."""
    col = output_colour(video_stream(probe(path)))
    plan = dict(pre=[], width=640, height=360, fit="pad", pip=PIP, exposure=dict(roles={"cam": rec} if rec else {}))
    graph = video_graph(frame_pieces([(0, 1)], FPS), FPS, plan, None, None, True, colour=col)
    dst = tmp_path / f"{name}.mkv"
    cmd = [*FF, "-i", str(path), "-i", str(path), "-filter_complex", graph, "-map", "[v]", "-c:v", "ffv1", *col.args(), str(dst)]
    subprocess.run(cmd, check=True)
    return shown(dst)


def window_pip(path, rec, tmp_path, name):
    from rushes.hardware import mezzanine_encoder

    col = output_colour(video_stream(probe(path)))
    runs = [(0, Source(str(path), 0, 10))]
    match = [(0, 10, rec["stretches"][0]["start"])] if rec else []
    sources = WindowSources(FPS, "10", 640, 360, "yuv420p", runs, cam=runs, pip=PIP, cam_match=match, colour=col)
    dst = tmp_path / f"{name}.mkv"
    compose_window(Window(0, 1, 0, 10, ()), sources, None, mezzanine_encoder("ffv1", "yuv420p"), dst)
    return shown(dst)


CALLERS = dict(cover=cover, overlay=overlay, close_up=close_up, window=window, fast=fast, short=short)
CALLERS |= dict(fast_pip=fast_pip, window_pip=window_pip)


def spots(rgb):
    h, w = rgb.shape[:2]
    return {k: np.median(rgb[h // 4 : h // 2, (x + 80) * w // W : (x + 240) * w // W], axis=(0, 1)) for k, (x, _) in BOX.items()}


@pytest.mark.parametrize("caller", CALLERS)
def test_the_curve_changes_the_brightness_and_no_colour(caller, recording, tmp_path):
    from rushes.exposure_match import _level

    plain, got = (spots(CALLERS[caller](recording, rec, tmp_path, name)) for rec, name in ((None, "a"), (record(CURVE), "b")))
    weights = (
        [0.2627, 0.678, 0.0593]
        if "bt2020" in str(video_stream(probe(recording)).get("color_space"))
        else [0.2126, 0.7152, 0.0722]
    )
    for name in ("red", "skin", "blue"):
        y = 16 + 219 * float(plain[name] @ weights) / 255
        up = (_level(y, CURVE) - y) * 255 / 219
        assert abs(got[name] - plain[name] - up).max() <= 5, name


@pytest.mark.parametrize("caller", CALLERS)
def test_a_corrected_picture_has_the_colours_of_the_recording_times_the_gain(caller, recording, tmp_path):
    plain, got = (spots(CALLERS[caller](recording, rec, tmp_path, name)) for rec, name in ((None, "a"), (record(), "b")))
    for name in ("red", "skin", "blue"):
        assert abs(plain[name] - COLOURS[name]).max() <= 3, "the recording itself is read right"
    print("\n", caller, {k: (plain[k].tolist(), got[k].tolist()) for k in got})
    for name in ("red", "skin", "blue"):
        assert abs(got[name] - plain[name] * GAIN).max() <= 5, name
    assert got["window"].min() >= 250, "the window becomes white"


def test_every_place_that_corrects_light_is_tested_here():
    """A new caller belongs into ``CALLERS`` (the live edit has a test of its own below)."""
    src = Path(__file__).parents[1] / "src" / "rushes"
    uses = {
        p.relative_to(src).as_posix()
        for p in src.rglob("*.py")
        if p.name != "exposure_match.py"
        and any(x in p.read_text(encoding="utf-8") for x in ("source_filter(", "exposure_match.filters("))
    }
    assert uses == {
        "stages/thumbnails.py", "picture/camoverlay.py", "stages/layout.py", "render/compose.py", "render/fastpath.py",
        "stages/shorts.py", "serve/live_plan.py",
    }  # fmt: skip


def test_the_live_edit_shows_the_same_light():
    from rushes.exposure_match import filters
    from rushes.serve.live_plan import RAMP, grade

    got = grade(filters([(0, 1, record()["stretches"][0]["start"])], 0, 1).lstrip(","))
    assert got is not None, "the page can read the chain"
    curves, x = np.array(got["curves"]), np.linspace(0, 1, RAMP)
    middle = (x > 0.1) & (x < 0.75)
    assert abs(curves[:, middle] - x[middle] * GAIN).max() < 0.02 and 0.95 < got["colour"] < 1.05


@pytest.mark.parametrize("fps", [None, FPS])
def test_a_corrected_frame_keeps_everything_else_it_carries(fps, tmp_path):
    """Pixels that are not square, the tags, the time: all as in a frame that is not corrected."""
    from rushes.exposure_match import filters

    path = tmp_path / "wide.mkv"
    tags = "setsar=4/3,setparams=colorspace=bt2020nc:color_primaries=bt2020:color_trc=smpte2084:range=tv,format=yuv420p"
    chain = filters([(3, 7, record()["stretches"][0]["start"])], 0, 10, fps=fps)
    src = f"color=0x906050:s=64x36:r={FPS}:d=1"
    subprocess.run([*FF, "-f", "lavfi", "-i", src, "-vf", tags + chain, "-c:v", "ffv1", str(path)], check=True)
    # Read behind the filter: a file has only one set of tags for all of its frames.
    out = subprocess.run(
        ["ffmpeg", "-v", "info", "-nostdin", "-f", "lavfi", "-i", src, "-vf", f"{tags}{chain},showinfo", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    ).stderr  # fmt: skip
    seen = [line.split("] ", 1)[1] for line in out.splitlines() if " color_range:" in line or " sar:" in line]
    colours = {line.strip() for line in seen if "color_range" in line}
    assert len(colours) == 1 and "color_space:bt2020nc" in next(iter(colours)) and "color_trc:smpte2084" in next(iter(colours))
    assert {line.split("sar:")[1].split()[0] for line in seen if "sar:" in line} == {"4/3"}
    assert json.dumps(video_stream(probe(path)).get("sample_aspect_ratio")) == '"4:3"'
