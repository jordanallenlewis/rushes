"""The ``scenes`` stage on a small take: off, on, by hand, and when something goes wrong."""

import json
import sys
from pathlib import Path

import pytest

from rushes import overlays
from rushes.artifacts import read_artifact, write_artifact
from rushes.media import count_frames
from rushes.stages import scenes as stage
from rushes.stages.cut import timeline
from tests.scene_words import TEXTS, timed


@pytest.fixture
def take(ctx_factory):
    def make(name="coffee", **values):
        ctx = ctx_factory(
            **{
                "scenes.enabled": True, "render.width": 320, "render.height": 180, "platforms": ["youtube"],
                "captions.position": 0.9, "captions.size": 0.05, "llm.provider": "none", **values,
            }
        )  # fmt: skip
        words = timed(TEXTS[name])
        runtime = round(words[-1].t1 + 2)
        pieces = [{"rush": "main", "src0": 0.0, "src1": float(runtime), "sids": [0]}]
        timeline(pieces, 30.0)
        edl = {
            "engine": "words", "fps": 30.0, "out_fps": 30.0, "source": "take.mp4", "pieces": pieces, "runtime": float(runtime),
            "source_duration": float(runtime), "cut_sentences": [], "kept_sentences": [0], "chapters": [], "reject": [], "warnings": [],
        }  # fmt: skip
        write_artifact(ctx.w("edl.json"), "edl", edl)
        rows = [{"i": i, "w": w.text, "t0": w.t0, "t1": w.t1} for i, w in enumerate(words)]
        write_artifact(ctx.w("words.json"), "words", rows)
        ctx.stage = "scenes"
        return ctx

    return make


def result(ctx):
    return read_artifact(ctx.w("scenes.json"), "scenes")


def test_a_scene_is_drawn_and_registered(take):
    ctx = take()
    stage.scenes(ctx)
    (scene,) = result(ctx)["scenes"]
    (over,) = overlays.load(ctx)
    clip = ctx.outdir / scene["clip"]
    assert count_frames(clip) == scene["f1"] - scene["f0"]
    assert over["owner"] == "scenes" and over["layer"] == "base" and over["text_px"] >= 5  # 30 at 1080 lines
    said = [(w.text, round(w.t0 * 30)) for w in timed(TEXTS["coffee"])]
    assert scene["changes"]
    for c in scene["changes"]:
        assert any(text == c["word"] and 0 <= c["f"] - f <= 3 for text, f in said)


def test_the_styles_own_colours_are_drawn(take):
    """The storyboard showed a style's paper and ink, and the video was drawn in the usual ones."""
    ctx = take(**{"scenes.paper": "#102030", "scenes.ink": "#f0e0d0"})
    stage.scenes(ctx)
    colours = result(ctx)["palette"]
    assert (colours["paper"], colours["ink"]) == ("#102030", "#f0e0d0")


def test_off_changes_nothing(take):
    ctx = take(**{"scenes.enabled": False})
    stage.scenes(ctx)
    assert result(ctx)["scenes"] == [] and overlays.load(ctx) == []
    assert not ctx.w("scenes").exists()
    assert stage._inputs(ctx) == [
        ctx.take / "edits.json"
    ]  # an edit can still ask for a scene  # nothing before it can make it run again


def test_a_broken_scene_never_stops_the_edit(take, monkeypatch):
    ctx = take()

    def broken(*a, **k):
        raise ValueError("the pen broke")

    monkeypatch.setattr(stage, "_draw", broken)
    stage.scenes(ctx)
    got = result(ctx)
    assert got["scenes"] == [] and got["skipped"][0]["why"] == "the pen broke" and overlays.load(ctx) == []


def test_a_slow_scene_is_left_out(take, monkeypatch):
    ctx = take()
    monkeypatch.setattr(stage, "START_S", -1000.0)
    stage.scenes(ctx)
    assert "longer than" in result(ctx)["skipped"][0]["why"]
    assert not list(ctx.w("scenes").glob("*"))


@pytest.mark.parametrize("held", [2, 99])
def test_a_slow_scene_says_so_while_its_killed_ffmpeg_still_holds_the_file(take, monkeypatch, held):
    """Windows: the half-written clip could not be removed at once, and that was given as the reason."""
    from rushes import cache

    monkeypatch.setattr(cache, "_on_windows", lambda: True)
    monkeypatch.setattr(cache, "_sleep", lambda s: None)
    monkeypatch.setattr(stage, "START_S", -1000.0)
    real, tries = Path.unlink, []

    def unlink(self, missing_ok=False):
        if self.name.endswith(".part.mkv"):
            tries.append(self)
            if len(tries) <= held:
                raise PermissionError(13, "being used by another process", str(self))
        return real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    ctx = take()
    stage.scenes(ctx)
    assert "longer than" in result(ctx)["skipped"][0]["why"]
    if held == 2 and sys.platform == "win32":  # the real ffmpeg can hold it a little longer still
        assert 3 <= len(tries) <= cache.SHARING_ATTEMPTS
    else:
        assert len(tries) == (3 if held == 2 else cache.SHARING_ATTEMPTS)


def test_scenes_keep_clear_of_other_pictures(take):
    ctx = take()
    ctx.stage = "broll"
    overlays.register(ctx, "b", "broll", 0.0, 60.0, (0.0, 0.0, 1.0, 1.0), None, 5, layer="base")
    ctx.stage = "scenes"
    stage.scenes(ctx)
    assert result(ctx)["scenes"] == []


def test_one_by_hand_with_the_rules_off(take, monkeypatch):
    monkeypatch.setattr(stage, "_draw", lambda ctx, score, clip, *a: clip.write_bytes(b""))  # what is drawn is tested above
    ctx = take()
    stage.scenes(ctx)
    mine = result(ctx)["scenes"][0]
    ctx = take(**{"scenes.enabled": False})
    (ctx.take / "edits.json").write_text(json.dumps({"scenes": [{k: mine[k] for k in ("t", "words", "scene")}]}))
    stage.scenes(ctx)
    (scene,) = result(ctx)["scenes"]
    assert scene["writer"]["by"] == "hand" and overlays.live(ctx, "scenes")


def test_the_lines_of_a_script_are_drawn_as_the_script_says(take):
    """A video from an idea (#904): its lines ask for their drawings, and the rules for long talks do not choose."""
    from rushes.idea import script

    ctx = take()
    said = " ".join(w.text for w in timed(TEXTS["coffee"]))
    word = said.split()[1].strip(".,")
    line = {
        "say": said,
        "picture": {"kind": "drawn", "show": [{"icon": "house", "at": word}, {"icon": "flower", "at": said.split()[-1]}]},
    }
    script.save(ctx.take, script.complete(script.new("Coffee", lines=[line])))
    end = read_artifact(ctx.w("edl.json"), "edl")["runtime"]
    joined = {"main": "joined.mov", "duration": end, "width": 320, "height": 180, "fps": 30.0}
    write_artifact(ctx.w("ingest.json"), "ingest", {**joined, "clips": [{"file": "line-0100.mov", "t0": 0.0, "t1": end}]})
    stage.scenes(ctx)
    (scene,) = result(ctx)["scenes"]
    assert [c["word"].strip(".,") for c in scene["changes"]] == [word, said.split()[-1].strip(".,")]
