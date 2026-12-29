"""Subtitle choices change only this video's existing caption keys."""

import json

import pytest

from rushes import edit_log, feedback, profiles
from rushes.contract import RushesError
from rushes.pipeline import Ctx
from rushes.serve import history, start
from rushes.stages import render
from rushes.stages.captions import caption_cfg, captions
from rushes.stages.shorts import short_caption_subs, vertical_captions
from rushes.storyboard.drawn import visible_captions

from .test_publish import short_cut


@pytest.fixture
def take(tmp_path):
    return tmp_path / start.create(tmp_path, "Waves.mp4")["take"]


def context(take, style=None):
    style = style or profiles.load("talking-head")
    return Ctx(take, take / "_rushes" / style.name, style)


def own(take):
    path = take / "edits.json"
    return json.loads(path.read_text()).get("profile", {}) if path.exists() else {}


def master_has_subtitles(ctx, monkeypatch):
    """Run render up to the encoder and inspect the subtitle input it actually receives."""
    read = render.read_artifact
    inputs = {"ingest": {"main": "clip.mp4"}}
    monkeypatch.setattr(render, "load_plan", lambda path, profile: {})
    monkeypatch.setattr(render, "read_artifact", lambda p, k: inputs[k] if k in inputs else read(p, k))
    monkeypatch.setattr(render, "probe", lambda _: {"streams": [{"codec_type": "video"}]})
    monkeypatch.setattr(render, "mezzanine_writer", lambda _: object())

    class Encoding(Exception):
        pass

    def encode(ctx, ing, edl, plan, ass, writer, colour):
        raise Encoding(ass)

    monkeypatch.setattr(render, "window_path", encode)
    with pytest.raises(Encoding) as caught:
        render.render(ctx)
    return caught.value.args[0] is not None


@pytest.mark.parametrize(
    ("shape", "choice", "whole", "short"),
    [
        ("wide", "on", True, True),
        ("wide", "shorts", False, True),
        ("wide", "off", False, False),
        ("upright", "on", True, True),
        ("upright", "off", False, False),
    ],
)
def test_start_through_both_stages(take, shape, choice, whole, short, monkeypatch):
    assert start.view(take)["fresh"]
    start.save(take, {"shape": shape, "subtitles": choice})
    assert not (take / "edits.json").exists()
    start.apply(take, profiles.load("talking-head"))
    ctx = context(take)
    assert start.shape_of(ctx.profile) == shape
    assert own(take).get("captions.burn") == (whole if short else None)
    assert own(take).get("captions.mode") == (None if short else "off")
    short_cut(ctx.work, ["Waves", "roll", "in."])
    captions(ctx)
    for ext in ("srt", "vtt"):
        assert ctx.o(f"captions.{ext}").exists() == short
    cfg = caption_cfg(ctx, 540, 960, vertical_captions(ctx))
    assert bool(short_caption_subs(ctx, 0, 5, cfg, 540, 960, [], 5)) == short
    assert master_has_subtitles(ctx, monkeypatch) == whole


@pytest.mark.parametrize("key", ["captions.mode", "captions.burn"])
def test_either_lock_blocks_the_choice_but_never_the_shape(take, key):
    style = profiles.load("talking-head")
    style.values["locks"] = [key]
    start.save(take, {"shape": "upright", "subtitles": "off"})
    start.apply(take, style)
    assert own(take)["render.height"] == 1920
    assert not {"captions.burn", "captions.mode"} & own(take).keys()


def test_start_makes_no_choice_on_its_own(take):
    style = profiles.load("talking-head")
    style.values["captions.mode"] = "off"
    start.apply(take, style)
    assert not own(take)
    with pytest.raises(RushesError):
        start.save(take, {"subtitles": "sometimes"})


@pytest.mark.parametrize("mode", ["off", "emphasis"])
@pytest.mark.parametrize("choice", ["on", "shorts"])
def test_enable_keeps_the_style_unless_off(take, mode, choice):
    style = profiles.load("talking-head")
    style.values["captions.mode"] = mode
    start.save(take, {"subtitles": choice})
    start.apply(take, style)
    assert own(take) == {"captions.burn": choice == "on", **({"captions.mode": "running"} if mode == "off" else {})}


def test_opening_an_existing_video_and_running_again_preserves_review(take):
    style = profiles.load("talking-head")
    start.save(take, {"subtitles": "shorts"})
    start.apply(take, style)
    ctx = context(take)
    short_cut(ctx.work, ["Hello"])
    feedback.apply_to_run(ctx, style, direction={"schema": "rushes.feedback/1", "profile": {"captions.burn": True}})
    before = (take / "edits.json").read_bytes()
    assert not start.view(take).get("fresh")
    assert history.show(take, ctx.outdir, style.name, [])["captions"]["burn"]
    start.apply(take, style)
    assert (take / "edits.json").read_bytes() == before


@pytest.mark.parametrize(("shape", "burn"), [("wide", False), ("upright", True)])
def test_first_start_uses_the_final_shape_for_untouched_subtitles(take, shape, burn):
    start.save(take, {"shape": shape})
    start.apply(take, profiles.load("talking-head"))
    assert own(take)["captions.burn"] is burn
    assert "captions.mode" not in own(take)


def test_a_style_that_switched_off_after_loading_does_not_get_the_default(take):
    start.save(take, {"shape": "wide"})
    style = profiles.load("talking-head")
    style.values["captions.mode"] = "off"
    start.apply(take, style)
    assert not own(take)


def test_existing_run_without_edits_gets_no_default(take):
    run = take / "_rushes" / "talking-head"
    run.mkdir()
    (run / "state.json").touch()
    assert not start.view(take)["fresh"]
    start.save(take, {"shape": "wide"})
    start.apply(take, profiles.load("talking-head"))
    assert not (take / "edits.json").exists()


def test_subtitles_are_never_a_guess_in_start(take):
    with pytest.raises(RushesError):
        start.save(take, {"subtitles": "shorts", "likely": ["subtitles"]})
    start.save(take, {"subtitles": "off"})
    start.save(take, {"style": "vlog", "likely": ["style"]})
    assert start.view(take)["subtitles"] == "off"


@pytest.mark.parametrize("lock", ["captions", "captions.mode", "captions.burn"])
@pytest.mark.parametrize("choice", ["off", "shorts"])
def test_change_to_a_locked_style_after_saving(take, lock, choice):
    start.save(take, {"subtitles": choice})
    start.apply(take, profiles.load("talking-head"))
    (take / "fixed.toml").write_text(f'extends = "talking-head"\nlocks = ["{lock}"]\n')
    style = profiles.load("fixed", [str(take)])
    ctx = context(take, style)
    assert not ctx.own
    assert ctx.p("captions.mode") == "running" and ctx.p("captions.burn")
    assert visible_captions(style, edit_log.snapshot(take)) is not None
    seen = history.show(take, ctx.outdir, style.name, [str(take)])["captions"]
    assert seen["mode"] == "running" and seen["burn"] and seen["lock"]
    assert own(take)  # switching back can still use the pick


def test_skip_wins_over_the_style_and_the_pick(take):
    (take / "quiet.toml").write_text('extends = "talking-head"\n[stages]\nskip = ["captions"]\n')
    style = profiles.load("quiet", [str(take)])
    start.save(take, {"subtitles": "on"})
    start.apply(take, style)
    seen = history.show(take, context(take, style).outdir, style.name, [str(take)])["captions"]
    assert (seen["mode"], seen["lock"]) == ("off", "This taste makes no subtitles.")
    assert not own(take)


def test_square_readback_and_lock_reason(take):
    (take / "square.toml").write_text('extends = "talking-head"\nlocks = ["captions.mode"]\n[render]\nwidth = 1080\n')
    style = profiles.load("square", [str(take)])
    ctx = context(take, style)
    before = set(take.iterdir())
    view = history.show(take, ctx.outdir, style.name, [str(take)])
    assert not view["captions"]["upright"]
    assert view["captions"]["lock"] == "Choose another taste to change subtitles."
    assert set(take.iterdir()) == before


@pytest.mark.parametrize("lock", ["captions", "captions.mode", "captions.burn"])
@pytest.mark.parametrize("choice", [{"captions.mode": "off"}, {"captions.burn": True, "captions.mode": "running"}])
def test_review_rechecks_the_whole_choice_and_keeps_other_feedback(lock, choice):
    other = {"captions.position": 0.75}
    saved = {"profile": {**choice, **other}}
    result = feedback.apply({}, saved, {}, locks={lock})
    assert result["profile_changes"] == other
    assert result["warnings"] == ["Choose another taste to change subtitles."]
    assert [item["reason"] for item in result["for_agent"]["unmapped"]] == result["warnings"]
    assert feedback.apply({}, saved, {}, locks={"captions.size"})["profile_changes"] == saved["profile"]


def test_a_damaged_start_record_cannot_set_subtitles(take):
    start._write(take, {**start.read(take), "fresh": "false", "subtitles": "off"})
    assert not start.view(take)["fresh"]
    start.apply(take, profiles.load("talking-head"))
    assert not own(take)


@pytest.mark.parametrize("value", [r"C:\Media\clip.mov", "/Volumes/Media/clip.mov"])
def test_invalid_subtitles_do_not_repeat_the_input(take, value):
    with pytest.raises(RushesError) as error:
        start.save(take, {"subtitles": value})
    assert error.value.message == "Choose On, Only in Shorts or Off."
    start._write(take, {**start.read(take), "subtitles": value})
    assert start.view(take)["subtitles"] is None
