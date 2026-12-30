"""Only an approved picture that failed can be tried again."""

import shutil

import pytest

from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import StageFailed
from rushes.stages import broll
from rushes.storyboard import bind, check, pins

from .conftest import has_ffmpeg
from .test_broll_stage import _screen
from .test_graphics import _ctx
from .test_storyboard_bind import approved, part


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("failure", ["once", "twice", "source", "tool", "cancelled"])
def test_retry_only_the_failed_picture(ctx_factory, monkeypatch, failure):
    ctx = _ctx(ctx_factory, runtime=6.0, **{"render.width": 320, "render.height": 180})
    ctx.stage = "broll"
    main = _screen(ctx.take / "take.mp4", 4)
    parts = []
    names = ["one.mp4", "two.mp4"] + (["three.mp4"] if failure == "twice" else [])
    for n, name in enumerate(names, 1):
        shutil.copy(main, ctx.take / name)
        seen = {"kind": "clip", "file": name, "otherwise": {"kind": "speaker"}}
        parts.append(part(n, 2 * n - 2, 2 * n, seen=seen))
    board = approved(parts, [])
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", board)
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    pins.write(ctx.work, bind.pins_of(board, bind.fit(board, [], ing), ing))
    tried, render = [], broll.render_clip

    def attempt(span, *args):
        tried.append(span["insert"])
        if len(tried) == 2 or failure == "twice" and len(tried) == 3:
            if failure == "source":
                (ctx.take / "two.mp4").unlink()
            elif failure == "tool":
                monkeypatch.setattr(shutil, "which", lambda name: None)
            elif failure == "cancelled":
                ctx._shared["cancelled"] = True
            raise StageFailed("drawing stopped")
        render(span, *args)

    monkeypatch.setattr(broll, "render_clip", attempt)
    if failure == "cancelled":
        with pytest.raises(StageFailed):
            broll.broll(ctx)
    else:
        broll.broll(ctx)
        missing = check.missing(ctx, "broll", board)
        assert bool(missing) == (failure != "once")
        if missing:
            assert "Part 2" in missing[0] and "two.mp4" in missing[0]
            assert [s["insert"] for s in broll.load_spans(ctx)] == ["one.mp4"]
    assert tried == ["one.mp4", "two.mp4"] + (["two.mp4"] if failure in ("once", "twice") else [])


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("failure", ["once", "twice", "then_draw"])
def test_still_preparation_shares_the_picture_retry(ctx_factory, monkeypatch, failure):
    from types import SimpleNamespace

    from PIL import Image

    ctx = _ctx(ctx_factory, runtime=4.0, **{"render.width": 320, "render.height": 180})
    ctx.stage = "broll"
    _screen(ctx.take / "take.mp4", 4)
    seen = {"kind": "still", "file": "photo.png", "otherwise": {"kind": "speaker"}}
    Image.new("RGB", (320, 180), "red").save(ctx.take / "photo.png")
    board = approved([part(1, 0, 4, seen=seen)], [])
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", board)
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    pins.write(ctx.work, bind.pins_of(board, bind.fit(board, [], ing), ing))
    calls, ffmpeg = [], broll.ff.ffmpeg

    def prepare(cmd, *args, **kwargs):
        if str(ctx.take / "photo.png") in cmd:
            calls.append("prepare")
            if len(calls) == 1 or failure == "twice":
                return SimpleNamespace(returncode=1, stderr="temporary failure")
        return ffmpeg(cmd, *args, **kwargs)

    def fail(*args):
        calls.append("draw")
        raise StageFailed("drawing failed")

    monkeypatch.setattr(broll.ff, "ffmpeg", prepare)
    if failure == "then_draw":
        monkeypatch.setattr(broll, "render_clip", fail)
    broll.broll(ctx)
    assert calls == ["prepare", "prepare"] + (["draw"] if failure == "then_draw" else [])
    problems = check.missing(ctx, "broll", board)
    assert bool(problems) == (failure != "once")
    assert not problems or "FFmpeg" in problems[0]


@pytest.mark.parametrize("key", [None, "beat/picture"])
def test_only_an_approved_item_gets_a_second_try(ctx_factory, key):
    ctx, calls = ctx_factory(), []
    making = pins.Making(ctx)

    def fail():
        calls.append(1)
        raise OSError("first")

    for _ in range(2):  # reading it, then drawing it: one second try in all
        with pytest.raises(pins.Impossible if key else OSError):
            making(key, fail, "The picture could not be read")
    assert len(calls) == (3 if key else 2)
