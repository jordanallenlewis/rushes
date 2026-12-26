"""The ``scenes`` stage with made pictures, end to end on a small take."""

import json

import pytest

from rushes import overlays
from rushes.generate import register, unregister
from rushes.media import count_frames
from rushes.scenes.tableau import pictures as P
from rushes.stages import scenes as stage
from tests.scene_pictures import Service
from tests.test_scenes_stage import result, take  # noqa: F401

ON = {"scenes.style": "paper", "generate.enabled": True, "generate.provider": "local:scene-test"}


@pytest.fixture
def service():
    s = Service()
    register(s, replace=True)
    yield s
    unregister(s.id)


def test_a_made_scene_is_drawn_and_its_pictures_are_named(take, service):  # noqa: F811
    ctx = take(**ON)
    stage.scenes(ctx)
    (scene,) = result(ctx)["scenes"]
    assert scene["style"] == "paper" and "style_why" not in scene
    assert [p["id"] for p in scene["pictures"]] == ["tree", "cherries", "coffee_bean"]
    for p in scene["pictures"]:
        assert p["generated"] is True and p["sha256"] and (ctx.take / p["file"]).is_file()
    assert count_frames(ctx.outdir / scene["clip"]) == scene["f1"] - scene["f0"]
    (over,) = overlays.load(ctx)
    assert round(over["out0"] * 30) == scene["f0"] and over["text_px"] >= 5
    made = json.loads(ctx.w("decisions.json").read_text())["decisions"]
    assert sum(bool(d.get("generated")) for d in made) == 3
    # a run of its own later: the same pictures, nobody asked, and named again
    asked = len(service.prompts)
    ctx.w("decisions.json").unlink()
    stage.scenes(ctx)
    assert len(service.prompts) == asked and result(ctx)["scenes"][0]["pictures"] == scene["pictures"]
    assert len(json.loads(ctx.w("decisions.json").read_text())["decisions"]) >= 3


def test_a_picture_that_is_no_good_twice_means_icons_for_the_whole_scene(take, service):  # noqa: F811
    service.bad = lambda thing, n: "beans" in thing
    ctx = take(**ON)
    stage.scenes(ctx)
    (scene,) = result(ctx)["scenes"]
    assert scene["style"] == "icons" and "no good twice" in scene["style_why"] and "pictures" not in scene
    assert count_frames(ctx.outdir / scene["clip"]) == scene["f1"] - scene["f0"]


def test_without_a_service_icons_are_drawn_and_it_says_so(take, monkeypatch):  # noqa: F811
    ctx = take(**{"scenes.style": "ink"})
    told = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **kw: told.append((message, kw.get("video_t"))))
    stage.scenes(ctx)
    (scene,) = result(ctx)["scenes"]
    assert scene["style"] == "icons" and "no service that makes pictures is ready" in scene["style_why"]
    assert len(told) == 1 and "icons" in told[0][0] and told[0][1] == round(scene["f0"] / 30, 3)  # and where
    assert not P.folder(ctx.take).exists()


def test_icons_that_fail_too_are_not_said_to_be_there(take, monkeypatch):  # noqa: F811
    ctx = take(**{"scenes.style": "ink"})
    told = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **kw: told.append((message, kw.get("video_t"))))

    def broken(*a, **k):
        raise OSError("no room")

    monkeypatch.setattr(stage, "_draw", broken)
    stage.scenes(ctx)
    ((message, at),) = told
    assert message == "One drawn scene was left out." and at is not None and not result(ctx)["scenes"]  # and where


def test_icons_by_choice_say_nothing(take, service, monkeypatch):  # noqa: F811
    ctx = take(**(ON | {"scenes.style": "icons"}))
    monkeypatch.setattr(ctx.events, "notice", lambda *a, **kw: pytest.fail("a choice is no news"))
    stage.scenes(ctx)
    (scene,) = result(ctx)["scenes"]
    assert scene["style"] == "icons" and "style_why" not in scene and service.prompts == []


def test_the_service_joins_the_key_only_where_it_is_asked(take):  # noqa: F811
    values = {"scenes.enabled": True, "scenes.style": "paper", "generate.provider": "x", "llm.provider": "y"}
    ctx = take()
    assert "generate.provider" in stage._key_values(ctx, values)
    assert "generate.provider" not in stage._key_values(ctx, values | {"scenes.style": "icons"})
    assert "generate.provider" not in stage._key_values(ctx, values | {"scenes.enabled": False})
