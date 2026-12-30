"""The storyboard page, terminal and renderer share the exact same decisions."""

import pytest

from rushes.artifacts import read_artifact, write_artifact
from rushes.contract import RushesError
from rushes.engines.ports import EngineError
from rushes.pipeline import StageFailed
from rushes.stages import graphics
from rushes.storyboard import plugin_draw, plugins

from .test_graphics import _ctx
from .test_storyboard_plugins import CINETIC, inventory, operation, sketch  # noqa: F401


@pytest.fixture
def pin(tmp_path, ctx_factory):
    doc, _, _ = sketch(tmp_path)
    beat = doc["beats"][0]
    op = operation(beat)
    plugins.stamp(doc, {}, op, tmp_path)
    choice = plugins.chosen(beat, {op["set"][0]["entry"]: op["set"][0]["to"]})
    ctx = _ctx(ctx_factory, runtime=10, **{"graphics.engine": "auto"})
    ask = {
        "id": beat["id"],
        "key": beat["id"] + "/plugin",
        "kind": choice["kind"],
        "at": 0,
        "words": [],
        "spans": [[0, 5]],
        "plugin": choice,
        "text": choice["params"]["title"],
        "sub": "",
    }
    return ctx, ask


def save(ctx, ask):
    ctx.w("pins").mkdir(exist_ok=True)
    write_artifact(ctx.w("pins/graphics.json"), "pins", {"step": "graphics", "asks": [{"key": "only", "id": ""}, ask]})


@pytest.mark.parametrize("fallback", ["recording", "stop"])
def test_missing_plugin(pin, fallback, inventory):  # noqa: F811
    ctx, ask = pin
    ask["plugin"]["fallback"] = fallback
    save(ctx, ask)
    inventory[CINETIC]["ready"] = False
    if fallback == "stop":
        with pytest.raises(StageFailed, match="unavailable"):
            graphics.graphics(ctx)
    else:
        graphics.graphics(ctx)
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    assert not doc["cues"]
    (result,) = doc["plugins"]
    assert not result["ready"] and result["used"] == ("recording" if fallback == "recording" else "")
    row = read_artifact(ctx.w("followed/graphics.json"), "followed")["rows"][-1]
    assert row["state"] == ("adjusted" if fallback == "recording" else "not_possible")
    assert "unavailable" in row["why"]


@pytest.mark.parametrize("kind", ["protocol", "bad_input", "failed"])
def test_no_silent_substitution(pin, monkeypatch, kind):
    ctx, ask = pin
    save(ctx, ask)

    class Broken:
        manifest = plugins.plugin_catalogue.manifest(CINETIC)

        def attempt(self, req, ctx):
            raise EngineError(kind, "The plugin stopped.")

    monkeypatch.setattr(plugin_draw, "bind", lambda *_: Broken())
    monkeypatch.setattr(graphics, "face_problem", lambda *args, **kw: "")
    if kind == "failed":
        graphics.graphics(ctx)
        (result,) = read_artifact(ctx.w("graphics.json"), "graphics")["plugins"]
        assert result["ready"] and result["used"] == "recording" and result["why"] == "The plugin stopped."
    else:
        with pytest.raises(EngineError, match="stopped"):
            graphics.graphics(ctx)


def test_program_changed_after_approval(pin):
    ctx, ask = pin
    ask["plugin"]["params"]["title"] = "Substituted"
    save(ctx, ask)
    with pytest.raises(RushesError, match="request has changed"):
        graphics.graphics(ctx)


def test_layer_request(ctx_factory, tmp_path, monkeypatch):
    doc, _, _ = sketch(tmp_path, "Use a 3D animation.")
    beat = doc["beats"][0]
    op = operation(beat)
    plugins.stamp(doc, {}, op, tmp_path)
    choice = plugins.chosen(beat, {op["set"][0]["entry"]: op["set"][0]["to"]})
    ctx = _ctx(
        ctx_factory,
        runtime=10,
        **{
            "graphics.enabled": False,
            "graphics.engine": "auto",
            "brand_values.font": "Project",
            "brand_values.font_dir": str(tmp_path),
        },
    )
    ask = {
        "id": beat["id"],
        "key": beat["id"] + "/plugin",
        "kind": choice["kind"],
        "at": 0,
        "words": [],
        "spans": [[0, 5]],
        "plugin": choice,
        "text": "",
        "sub": "",
    }
    save(ctx, ask)
    requests = []

    class Renderer:
        manifest = plugins.plugin_catalogue.manifest("graphics/bloodshot")

        def attempt(self, req, ctx):
            requests.append(req)
            raise EngineError("failed", "Bloodshot ran out of memory.")

    monkeypatch.setattr(plugin_draw, "bind", lambda *_: Renderer())
    graphics.graphics(ctx)
    (req,) = requests
    assert req.params == choice["params"] and not req.assets and not req.typography
    assert req.duration == choice["duration"] and req.fps == 30
    (result,) = read_artifact(ctx.w("graphics.json"), "graphics")["plugins"]
    assert result["suggested"] == "graphics/bloodshot" and result["used"] == "recording"
    assert result["why"] == "Bloodshot ran out of memory."


def test_night_checks_the_words_against_captions_on_the_new_picture():
    cue = {
        "kind": "phrase-card",
        "template": "phrase-card/night",
        "params": {"title": "The hull"},
        "box": {"x": 0, "y": 0, "w": 1, "h": 1},
        "phrase": {"faces": [[0.4, 0.6, 0.2, 0.2]], "band": [0, 0.8, 1, 0.2]},
    }
    assert graphics.phrase_card_gate({"cues": [cue]}) == ({"phrase_cards": True}, {})
    cue["phrase"]["band"][1] = 0.7
    assert graphics.phrase_card_gate({"cues": [cue]})[0] == {"phrase_cards": False}
