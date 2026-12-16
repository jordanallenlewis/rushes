"""#76: a source smaller than the profile's frame renders at its own size (render.upscale = false)."""

import shutil
import subprocess

import pytest

from rushes.canvas import SOURCE, capped_size


@pytest.mark.parametrize(
    ("frame", "src", "want"),
    [
        ((1920, 1080), (640, 360), (640, 360)),  # the sample take: same aspect, exact
        ((1920, 1080), (1280, 720), (1280, 720)),
        ((1920, 1080), (1920, 1080), (1920, 1080)),  # same size: unchanged
        ((1920, 1080), (3840, 2160), (1920, 1080)),  # larger source: never grows the frame
        ((1920, 1080), (640, 480), (854, 480)),  # 4:3 into 16:9: the frame's aspect, height not below the source's
        ((1920, 1080), (1080, 1920), (1920, 1080)),  # larger in one direction: not smaller, keep the frame
        ((1080, 1920), (1920, 1080), (1080, 1920)),  # landscape rush, vertical profile: crop, never shrink the short
        ((1080, 1920), (540, 960), (540, 960)),
        ((1920, 1080), (641, 361), (644, 362)),  # both sides even, never below the source
        ((1920, 1080), (0, 0), (1920, 1080)),  # unknown size: keep the frame
    ],
)
def test_capped_size(frame, src, want):
    w, h = capped_size(*frame, *src)
    assert (w, h) == want
    assert w % 2 == 0 and h % 2 == 0
    assert w <= frame[0] and h <= frame[1]


def _ctx(tmp_path, take, **values):
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    prof = load("talking-head", hardware="cpu")
    prof.values.update(values)
    return Ctx(take=take, outdir=tmp_path / "run", profile=prof)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_ctx_caps_the_render_size_at_the_source(tmp_path):
    take = tmp_path / "take"
    take.mkdir()
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:d=0.2", "-f", "lavfi", "-i", "sine=d=0.2"]
        + ["-shortest", str(take / "take.mp4")],
        check=True,
    )
    ctx = _ctx(tmp_path, take)
    assert (ctx.p("render.width"), ctx.p("render.height")) == (640, 360)
    assert ctx.profile.source["render.width"] == SOURCE  # rushes explain names the cap
    up = _ctx(tmp_path, take, **{"render.upscale": True})
    assert (up.p("render.width"), up.p("render.height")) == (1920, 1080)  # a profile can still ask for 1080p


def test_ctx_without_media_keeps_the_profile(tmp_path):
    ctx = _ctx(tmp_path, tmp_path)
    assert (ctx.p("render.width"), ctx.p("render.height")) == (1920, 1080)
