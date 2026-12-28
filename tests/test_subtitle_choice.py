"""The buttons and whole-sentence directions change only this video's existing caption keys."""

import json

import pytest

from rushes import conversation, directions, feedback, notes, profiles
from rushes.contract import RushesError
from rushes.pipeline import Ctx
from rushes.serve import history, start
from rushes.stages import render
from rushes.stages.captions import caption_cfg, captions
from rushes.stages.shorts import short_caption_subs, vertical_captions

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
    inputs = {"ingest": {"main": "clip.mp4"}, "picture": {}}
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
    ctx = context(take, style)
    short_cut(ctx.work, ["Hello"])
    got = directions.parse_to_run(ctx, style, "no subtitles", llm=True)
    assert got["refused"] and key in got["message"]
    result = feedback.apply({}, {"notes": [{"text": "subtitles on", "t": 0}]}, {}, base=style.get, locks={key})
    assert result["notes"][0]["status"] == "blocked" and not result["changes"]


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


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Turn the subtitles off.", {"captions.mode": "off"}),
        ("no subtitles", {"captions.mode": "off"}),
        ("subtitles on!", {"captions.burn": True, "captions.mode": "running"}),
        ("Subtitles only in the Shorts", {"captions.burn": False, "captions.mode": "running"}),
    ],
)
def test_chat_and_note_agree(take, text, expected):
    style = profiles.load("talking-head")
    style.values["captions.mode"] = "off"
    ctx = context(take, style)
    short_cut(ctx.work, ["Hello"])
    got = directions.parse_to_run(ctx, style, text)
    assert got["understood"] and got["changes"][0]["profile"] == expected
    result = feedback.apply({}, {"notes": [{"text": text, "t": 0}]}, {}, base=style.get)
    assert result["profile_changes"] == expected and not result["always"]


@pytest.mark.parametrize("text", ["no subtitles here", "subtitles on?", "subtitles on and remove this", "I said no subtitles"])
def test_no_partial_matches(text):
    assert not directions.parse(text, {})["understood"]
    assert not feedback.apply({}, {"notes": [{"text": text, "t": 0}]}, {})["changes"]


def test_readback_and_undo_of_a_two_key_change(take):
    ctx = context(take)
    short_cut(ctx.work, ["Hello"])
    conversation.turn(ctx, "change", "no subtitles", None, None, None)
    assert own(take) == {"captions.mode": "off"}
    conversation.turn(context(take), "change", "subtitles only in the Shorts", None, None, None)
    assert own(take) == {"captions.mode": "running", "captions.burn": False}
    view = history.show(take, ctx.outdir, ctx.profile.name, [])
    assert view["captions"]["mode"] == "running" and not view["captions"]["burn"]
    done = history.step(take, ctx.outdir, ctx.profile.name, [], {"action": "undo", "op": view["undo"]})
    assert done["edits"]["captions"]["mode"] == "off"
    assert own(take) == {"captions.mode": "off"}


@pytest.mark.parametrize(("shape", "burn"), [("wide", False), ("upright", True)])
def test_first_start_uses_the_final_shape_for_untouched_subtitles(take, shape, burn):
    start.save(take, {"shape": shape, "subtitles": "shorts", "likely": ["subtitles"]})
    start.apply(take, profiles.load("talking-head"))
    assert own(take)["captions.burn"] is burn
    assert "captions.mode" not in own(take)


def test_a_style_that_switched_off_after_loading_does_not_get_the_default(take):
    start.save(take, {"shape": "wide", "subtitles": "shorts", "likely": ["subtitles"]})
    style = profiles.load("talking-head")
    style.values["captions.mode"] = "off"
    start.apply(take, style)
    assert not own(take)


def test_existing_run_without_edits_gets_no_default(take):
    run = take / "_rushes" / "talking-head"
    run.mkdir()
    (run / "state.json").touch()
    assert not start.view(take)["fresh"]
    start.save(take, {"shape": "wide", "subtitles": "shorts", "likely": ["subtitles"]})
    start.apply(take, profiles.load("talking-head"))
    assert not (take / "edits.json").exists()


def test_real_note_uses_the_current_mode_and_one_undo(take, tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    start.save(take, {"subtitles": "off"})
    start.apply(take, profiles.load("talking-head"))
    ctx = context(take)
    short_cut(ctx.work, ["Hello"])
    doc = {"schema": "rushes.feedback/1", "notes": [{"t": 0, "text": "subtitles only in the Shorts"}]}
    result = feedback.apply_to_run(ctx, profiles.load("talking-head"), direction=doc)
    assert result["edits_changed"]
    assert own(take) == {"captions.mode": "running", "captions.burn": False}
    assert not feedback.apply_to_run(context(take), profiles.load("talking-head"), direction=doc)["edits_changed"]
    history.step(take, ctx.outdir, ctx.profile.name, [], {"action": "undo"})
    assert own(take) == {"captions.mode": "off"}


def test_square_readback_and_lock_reason(take):
    (take / "square.toml").write_text('extends = "talking-head"\nlocks = ["captions.mode"]\n[render]\nwidth = 1080\n')
    style = profiles.load("square", [str(take)])
    ctx = context(take, style)
    before = set(take.iterdir())
    view = history.show(take, ctx.outdir, style.name, [str(take)])
    assert not view["captions"]["upright"]
    assert "captions.mode is locked" in view["captions"]["lock"]
    assert set(take.iterdir()) == before


def test_a_lock_on_all_caption_settings_holds_the_choice():
    assert "locked" in notes.subtitle_lock(["captions"]) and "locked" in notes.subtitle_lock(["captions.burn"])
    assert notes.subtitle_lock(["captions.size", "cap"]) == ""
