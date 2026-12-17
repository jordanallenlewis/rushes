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
        ((17, 16), (16, 15), (16, 16)),  # an odd frame side caps at the even size below it, not the odd frame
        ((1921, 1081), (1920, 1080), (1920, 1080)),
        ((641, 481), (640, 480), (640, 480)),
        ((1921, 1081), (1919, 1079), (1920, 1080)),  # still never below the (odd) source
    ],
)
def test_capped_size(frame, src, want):
    w, h = capped_size(*frame, *src)
    assert (w, h) == want
    assert w % 2 == 0 and h % 2 == 0
    assert w <= frame[0] and h <= frame[1]
    if src[0] > 0 and src[1] > 0 and src[0] < frame[0] and src[1] < frame[1]:
        assert w >= src[0] and h >= src[1]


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


def test_an_unprobeable_rush_keeps_the_profile(tmp_path, monkeypatch):
    """A corrupt or truncated video (ffprobe exits non-zero) is ingest's to report: making the run context never
    raises the raw subprocess error, and the profile's size stands."""
    from rushes import canvas

    def broken(_path):
        raise subprocess.CalledProcessError(1, ["ffprobe"])

    monkeypatch.setattr(canvas, "_display_size", broken)
    take = tmp_path / "take"
    take.mkdir()
    (take / "take.mp4").write_bytes(b"\0")
    ctx = _ctx(tmp_path, take)
    assert (ctx.p("render.width"), ctx.p("render.height")) == (1920, 1080)


def test_agent_guard_never_probes_a_rush_outside_the_take(tmp_path, monkeypatch):
    """RUSHES_AGENT_GUARD=1: a media link out of the take is refused by ingest, and the render-size cap applies the
    same guard first, so the outside file is never probed, logged or used to size the render."""
    from rushes import canvas

    probed = []
    monkeypatch.setattr(canvas, "_display_size", lambda path: probed.append(path) or (640, 360))
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.mp4").write_bytes(b"\0")
    take = tmp_path / "take"
    take.mkdir()
    (take / "main.mp4").symlink_to(outside / "private.mp4")
    ctx = _ctx(tmp_path, take)
    assert probed == []
    assert (ctx.p("render.width"), ctx.p("render.height")) == (1920, 1080)
