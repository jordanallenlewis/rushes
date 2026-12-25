"""Upload details say by themselves that a video or its thumbnail holds generated pictures, clips or a voice (#1063)."""

from __future__ import annotations

import json
import shutil

import pytest

from rushes import generated_media
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load

ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
META = {
    "video": "out/master.mp4",
    "thumbnail": "out/thumbnail_1.jpg",
    "snippet": {"title": "A title", "description": "d"},
    "status": {"privacyStatus": "private", "containsSyntheticMedia": False},
}


def _ctx(tmp_path, asked=None):
    prof = load("talking-head", hardware="cpu")
    if asked is not None:
        prof.values["publish.synthetic_media"] = asked
    take = tmp_path / "take"
    take.mkdir(exist_ok=True)
    ctx = Ctx(take=take, outdir=take / "_rushes" / "t", profile=prof)
    write_artifact(ctx.o("meta.json"), "meta", META)
    ctx.w("ingest.json").write_text(json.dumps({"main": str(take / "talk.mp4"), "duration": 5.0, "fps": 30.0}))
    return ctx


def _broll(ctx, *made):
    """Spans with a clip that was filmed (None) or generated (its record)."""
    spans = [{"id": f"b{k}", "file": str(ctx.take / f"b{k}.mp4"), **({"generated": m} if m else {})} for k, m in enumerate(made)]
    ctx.w("broll.json").write_text(json.dumps({"reason": None, "spans": spans}))


def _scene(ctx, pictures):
    ctx.w("scenes.json").write_text(json.dumps({"reason": None, "skipped": [], "scenes": [{"id": "scene-01", **pictures}]}))


def _thumbs(ctx, *made):
    rows = [{"file": str(ctx.o(f"thumbnail_{k}.jpg")), "generated": m} for k, m in enumerate(made, 1)]
    ctx.o("thumbnails.json").write_text(json.dumps({"items": rows}))


def _spoken(ctx, main="screen.mkv"):
    (ctx.take / "voiceover.json").write_text(json.dumps({"schema": "rushes.voiceover/1", "generated": True}))
    ctx.w("ingest.json").write_text(json.dumps({"main": str(ctx.take / main), "duration": 5.0, "fps": 30.0}))


CLIP, STILL = {"provider": "x", "asset": "a.mp4"}, {"provider": "x", "asset": "a.mp4", "capability": "image"}
SHOWN = {
    "a clip": (lambda c: _broll(c, None, CLIP), "a generated clip"),
    "a still": (lambda c: _broll(c, STILL), "a generated picture"),
    "a scene of made pictures": (
        lambda c: _scene(c, {"pictures": [{"file": "p.png", "generated": True}]}),
        "a generated picture",
    ),
    "a voice": (_spoken, "a generated voice"),
    "the thumbnail": (lambda c: _thumbs(c, True, False), "a generated picture in the thumbnail"),
}
NOT_SHOWN = {
    "nothing": lambda c: None,
    "filmed clips": lambda c: _broll(c, None, None),
    "a scene drawn with icons": lambda c: _scene(c, {"style": "icons"}),
    "a thumbnail that is not the one uploaded": lambda c: _thumbs(c, False, True),
    "a voice-over of another recording": lambda c: _spoken(c, "talk.mp4"),
}


def _done(ctx):
    generated_media.finish(ctx)
    meta = read_artifact(ctx.o("meta.json"), "meta")
    return meta["status"]["containsSyntheticMedia"], (meta.get("generated") or {}).get("text", "")


@pytest.mark.parametrize("case", list(SHOWN))
def test_what_the_video_or_its_thumbnail_shows_is_declared_and_named(tmp_path, case):
    put, name = SHOWN[case]
    ctx = _ctx(tmp_path)
    put(ctx)
    assert _done(ctx) == (True, f"Marked as containing generated media: it has {name}.")


@pytest.mark.parametrize("case", list(NOT_SHOWN))
def test_what_nobody_sees_or_hears_is_not_declared(tmp_path, case):
    ctx = _ctx(tmp_path)
    NOT_SHOWN[case](ctx)
    assert _done(ctx) == (False, "")


def test_everything_is_named_in_one_sentence(tmp_path):
    ctx = _ctx(tmp_path)
    _spoken(ctx)
    _broll(ctx, CLIP, STILL, STILL)
    _thumbs(ctx, True)
    assert _done(ctx)[1] == (
        "Marked as containing generated media: it has generated pictures, a generated clip, a generated voice and "
        "a generated picture in the thumbnail."
    )


def test_a_setting_by_hand_comes_first(tmp_path):
    ctx = _ctx(tmp_path, asked=False)
    _broll(ctx, CLIP)
    assert _done(ctx) == (False, "Not marked as containing generated media, because you set it so. It has a generated clip.")
    (tmp_path / "other").mkdir()
    ctx = _ctx(tmp_path / "other", asked=True)
    assert _done(ctx) == (True, "Marked as containing generated media, because you set it so.")


def test_a_later_run_without_it_takes_the_mark_back(tmp_path):
    ctx = _ctx(tmp_path)
    _thumbs(ctx, True)
    assert _done(ctx)[0] is True
    _thumbs(ctx, False)
    assert _done(ctx) == (False, "")
    before = ctx.o("meta.json").stat().st_mtime_ns
    generated_media.finish(ctx)
    assert ctx.o("meta.json").stat().st_mtime_ns == before  # nothing new: the file is left alone


def test_a_step_that_was_switched_off_left_nothing_in_the_video(tmp_path):
    ctx = _ctx(tmp_path)
    _broll(ctx, CLIP)
    (ctx.outdir / "state.json").write_text(json.dumps({"stages": {"broll": {"status": "skipped"}}}))
    assert _done(ctx) == (False, "")


def test_the_upload_is_checked_again_and_a_short_has_no_thumbnail(tmp_path):
    ctx = _ctx(tmp_path)
    _thumbs(ctx, True)
    meta = read_artifact(ctx.o("meta.json"), "meta")
    asked = ctx.p("publish.synthetic_media")
    assert generated_media.declared(meta, ctx.take, ctx.outdir, asked)["status"]["containsSyntheticMedia"] is True
    short = generated_media.declared({**meta, "thumbnail": None}, ctx.take, ctx.outdir, asked)
    assert short["status"]["containsSyntheticMedia"] is False


def test_publish_sends_and_says_it(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    ctx = _ctx(tmp_path)
    _broll(ctx, CLIP)  # made after the last run ended: the file still says no
    monkeypatch.setattr("rushes.publish.gate.check_publishable", lambda _outdir: None)
    args = ["publish", str(ctx.take), "--profile", "talking-head", "--out", str(ctx.outdir), "--dry-run"]
    assert main(args) == 0
    said = capsys.readouterr().out
    assert '"containsSyntheticMedia": true' in said and "it has a generated clip." in said


@ffmpeg_only
def test_a_run_with_a_generated_still_says_so_and_the_next_run_keeps_its_results(tmp_path):
    from rushes.cli import main
    from rushes.generate import providers as GP
    from tests.test_broll_generated_still import FakeIllustrator, _profile
    from tests.test_generate_wangp import _gen_take

    take, out = _gen_take(tmp_path), tmp_path / "out"
    args = ["run", str(take), "--profile", str(_profile(tmp_path)), "--hardware", "cpu", "--out", str(out)]
    for s in ("cut.lead_in=0", "cut.tail=0", "qa.min_lead_s=0", "qa.min_tail_s=0", "thumbnails.count=0", "package.llm=false"):
        args += ["--set", s]
    provider = GP.register(FakeIllustrator(), replace=True)
    try:
        assert main([*args, "--to", "broll"]) == 0
        assert main([*args, "--only", "package"]) == 0
        meta = read_artifact(out / "out" / "meta.json", "meta")
        assert meta["status"]["containsSyntheticMedia"] is True and "a generated picture" in meta["generated"]["text"]
        made_at = json.loads((out / "state.json").read_text())["stages"]["package"]["at"]
        assert main([*args, "--from", "package", "--to", "package"]) == 0
    finally:
        GP.unregister(provider.id)
    state = json.loads((out / "state.json").read_text())
    assert state["stages"]["package"]["at"] == made_at  # completing the file did not make the step run again
    assert read_artifact(out / "out" / "meta.json", "meta")["status"]["containsSyntheticMedia"] is True
