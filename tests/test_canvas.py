"""The source size cap (#76) and the warning when a style crops much of the picture (#1009)."""

import json
import shutil
import subprocess

import pytest

from rushes.canvas import SOURCE, capped_size, crop_notice, crop_warning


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
    assert crop_warning(ctx) is None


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
    assert crop_warning(ctx) is None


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
    assert crop_warning(ctx) is None
    assert probed == []
    assert (ctx.p("render.width"), ctx.p("render.height")) == (1920, 1080)


@pytest.mark.parametrize(
    ("src", "frame", "share", "edges"),
    [
        ((480, 480), (854, 480), "44%", "top and bottom"),
        ((1280, 360), (1280, 720), "50%", "left and right"),
        ((1920, 1080), (1080, 1920), "68%", "left and right"),
        ((640, 480), (1920, 1080), "25%", "top and bottom"),
    ],
)
def test_crop_notice_counts_the_share_lost(src, frame, share, edges):
    message = crop_notice(src, frame)
    assert share in message and edges in message
    assert "--set picture.fit=blur" in message and "short-vertical" not in message


def test_crop_warning_checks_the_effective_style_even_when_upscaling(tmp_path, monkeypatch):
    monkeypatch.setattr("rushes.canvas.source_size", lambda ctx: (360, 640))
    ctx = _ctx(tmp_path, tmp_path, **{"render.upscale": True})
    assert "68%" in crop_warning(ctx)
    for fit in ("pad", "blur"):
        assert crop_warning(_ctx(tmp_path, tmp_path, **{"picture.fit": fit})) is None
    assert crop_notice((360, 640), (1080, 1920)) is None
    assert crop_notice((641, 480), (1920, 1080)) is None  # just under a quarter
    assert crop_notice((0, 0), (1920, 1080)) is None


def test_draft_warns_before_work_and_respects_the_take_fit(tmp_path, monkeypatch, capsys):
    from rushes.artifacts import write_artifact
    from rushes.cli import main

    def draft(ctx, height, force):
        warnings.append(capsys.readouterr().err)
        return {"video": {"file": "draft.mp4", "width": 854, "height": 480}, "seconds": {"total": 0}}

    warnings = []
    monkeypatch.setattr("rushes.util.QUIET", False)
    monkeypatch.setattr("rushes.canvas.source_size", lambda ctx: (480, 480))
    monkeypatch.setattr("rushes.draft.run_draft", draft)
    args = ["run", str(tmp_path), "--tier", "draft", "--json"]
    assert main(args) == 0
    message = next(w for w in json.loads(capsys.readouterr().out)["warnings"] if "44%" in w)
    assert message in warnings[0]
    write_artifact(tmp_path / "edits.json", "edits", {"profile": {"picture.fit": "pad"}})
    assert main(args) == 0
    assert message not in warnings[1] and message not in capsys.readouterr().out


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_qa_reports_the_planned_crop_without_moves(sample_take, tmp_path, monkeypatch, capsys):
    from rushes.cli import main
    from rushes.events import check_sequence
    from rushes.stages.qa import QARun, notice_family

    # The encoded frame fits exactly. Only its display matrix makes this an upright recording.
    source = sample_take / "take.mp4"
    upright = sample_take / "upright.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-display_rotation", "90", "-i", source, "-t", "1", "-c", "copy", upright], check=True
    )
    source.unlink()
    monkeypatch.setattr("rushes.util.QUIET", False)
    ctx = _ctx(tmp_path, sample_take)
    args = ["run", str(sample_take), "--out", str(ctx.outdir), "--hardware", "cpu"]
    args += ["--only", "ingest", "picture", "--events", "-"]
    assert main(args) == 0
    out, err = capsys.readouterr()
    *events, result = [json.loads(line) for line in out.splitlines()]
    assert check_sequence(events) == []
    warning = events[1]
    assert warning["type"] == "notice" and warning["kind"] == "warning" and warning["stage"] == "picture"
    message = warning["message"]
    assert "68%" in message and "360x640 to 1138x640" in message and "top and bottom" in message
    assert "--profile short-vertical" in message and "--set picture.fit=blur" in message
    assert message in result["warnings"] and err.index(message) < err.index("ingest:")

    report = QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    notice_family(report)
    assert report.notices == [message] and not report.gates
    assert message in capsys.readouterr().err

    assert main([*args, "--set", "picture.fit=blur"]) == 0
    out, err = capsys.readouterr()
    assert message not in out + err
    report = QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    notice_family(report)
    assert not report.notices
